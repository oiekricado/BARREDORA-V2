import { useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import { useLocation } from "react-router-dom";
import {
  AlertTriangle,
  Bell,
  Camera,
  Check,
  Clock,
  Cloud,
  Compass,
  Cpu,
  Crosshair,
  Download,
  Info,
  Loader2,
  MapPin,
  Moon,
  Radio,
  Route as RouteIcon,
  Save,
  Send,
  ShieldCheck,
  SlidersHorizontal,
  Undo2,
  Wifi,
} from "lucide-react";
import { errorMessage, markerSheetUrl, saveSettings, sendTestAlert } from "../api";
import { useApp } from "../AppContext";
import { CalibrationPanel } from "../components/CalibrationPanel";
import { useToast } from "../toast";
import type { IrBackend, SettingsData } from "../types";
import { cameraSourceMode, cx, fmtTime } from "../utils";

const TIMEZONES = [
  "America/Mexico_City",
  "America/Cancun",
  "America/Merida",
  "America/Monterrey",
  "America/Tijuana",
  "America/Chihuahua",
  "America/Bogota",
  "America/Lima",
  "America/Santiago",
  "America/Argentina/Buenos_Aires",
  "America/Caracas",
  "America/Panama",
  "America/Los_Angeles",
  "America/New_York",
  "Europe/Madrid",
  "UTC",
];

const IR_BACKENDS: Array<{ id: IrBackend; title: string; description: string; icon: typeof Cpu }> = [
  {
    id: "sim",
    title: "Simulación",
    description: "No envía IR real. Mueve la barredora virtual para probar toda la app.",
    icon: Cpu,
  },
  {
    id: "homeassistant",
    title: "Home Assistant",
    description: "Reutiliza tu control IR de Smart Life mediante scripts o servicios de Home Assistant.",
    icon: Cloud,
  },
  {
    id: "esp32",
    title: "Puente ESP32 IR",
    description: "Emisor IR local por Wi-Fi. Máxima velocidad y sin nube para el lazo cerrado.",
    icon: Radio,
  },
];

interface Baseline {
  snapshot: string;
}

function makeSnapshot(
  form: SettingsData,
  commandsText: string,
  haToken: string,
  esp32Token: string,
  evolutionKey: string,
  clearHaToken: boolean,
  clearEsp32Token: boolean,
  clearEvolutionKey: boolean,
): string {
  const { ha_commands: _commands, ...rest } = form;
  return JSON.stringify({
    ...rest,
    __commandsText: commandsText,
    __haToken: haToken,
    __esp32Token: esp32Token,
    __evolutionKey: evolutionKey,
    __clearHa: clearHaToken,
    __clearEsp: clearEsp32Token,
    __clearEvolution: clearEvolutionKey,
  });
}

function buildPayload(
  form: SettingsData,
  commandsText: string,
  haToken: string,
  esp32Token: string,
  evolutionKey: string,
  clearHaToken: boolean,
  clearEsp32Token: boolean,
  clearEvolutionKey: boolean,
): Record<string, unknown> {
  let commands: unknown;
  try {
    commands = JSON.parse(commandsText);
  } catch (error) {
    throw new Error(`El mapa de comandos no es JSON válido: ${error instanceof Error ? error.message : "error de sintaxis"}.`);
  }
  if (!commands || typeof commands !== "object" || Array.isArray(commands)) {
    throw new Error("El mapa de comandos debe ser un objeto JSON con una entrada por acción.");
  }
  const {
    ha_token: _haToken,
    esp32_token: _esp32Token,
    evolution_api_key: _evolutionKey,
    ha_token_set: _haTokenSet,
    esp32_token_set: _esp32TokenSet,
    evolution_api_key_set: _evolutionKeySet,
    camera_kind: _cameraKind,
    camera_width: _cameraWidth,
    camera_height: _cameraHeight,
    auth_enabled: _authEnabled,
    version: _version,
    ...editable
  } = form;
  const payload: Record<string, unknown> = { ...editable, ha_commands: commands };
  if (clearHaToken) payload.ha_token = "__CLEAR__";
  else if (haToken.trim()) payload.ha_token = haToken.trim();
  if (clearEsp32Token) payload.esp32_token = "__CLEAR__";
  else if (esp32Token.trim()) payload.esp32_token = esp32Token.trim();
  if (clearEvolutionKey) payload.evolution_api_key = "__CLEAR__";
  else if (evolutionKey.trim()) payload.evolution_api_key = evolutionKey.trim();
  return payload;
}

export function SettingsPage() {
  const app = useApp();
  const { settings, state, calibration, syncState, refreshBootstrap } = app;
  const toast = useToast();
  const location = useLocation();

  const [form, setForm] = useState<SettingsData>(settings);
  const [commandsText, setCommandsText] = useState(() => JSON.stringify(settings.ha_commands ?? {}, null, 2));
  const [haToken, setHaToken] = useState("");
  const [esp32Token, setEsp32Token] = useState("");
  const [evolutionKey, setEvolutionKey] = useState("");
  const [clearHaToken, setClearHaToken] = useState(false);
  const [clearEsp32Token, setClearEsp32Token] = useState(false);
  const [clearEvolutionKey, setClearEvolutionKey] = useState(false);
  const [testingAlert, setTestingAlert] = useState(false);
  const [savedUrl, setSavedUrl] = useState(() => (cameraSourceMode(settings.camera_source) === "url" ? settings.camera_source : ""));
  const [baseline, setBaseline] = useState<Baseline>(() => ({
    snapshot: makeSnapshot(
      settings,
      JSON.stringify(settings.ha_commands ?? {}, null, 2),
      "",
      "",
      "",
      false,
      false,
      false,
    ),
  }));
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [sheetNonce, setSheetNonce] = useState(0);
  const [markerSizeCm, setMarkerSizeCm] = useState(15);
  const topRef = useRef<HTMLFormElement | null>(null);

  const cameraMode = cameraSourceMode(form.camera_source);
  const initialCameraMode = cameraSourceMode(settings.camera_source);
  const cameraChanged = form.camera_source.trim() !== settings.camera_source.trim();
  const currentSnapshot = useMemo(
    () =>
      makeSnapshot(
        form,
        commandsText,
        haToken,
        esp32Token,
        evolutionKey,
        clearHaToken,
        clearEsp32Token,
        clearEvolutionKey,
      ),
    [form, commandsText, haToken, esp32Token, evolutionKey, clearHaToken, clearEsp32Token, clearEvolutionKey],
  );
  const dirty = currentSnapshot !== baseline.snapshot;
  const isSim = cameraMode === "sim";
  const markerPreviewKey = `${form.marker_id}-${markerSizeCm}-${sheetNonce}`;

  useEffect(() => {
    if (location.hash === "#calibracion") {
      const timer = window.setTimeout(() => {
        document.getElementById("calibracion")?.scrollIntoView({ behavior: "smooth", block: "start" });
      }, 120);
      return () => window.clearTimeout(timer);
    }
  }, [location.hash]);

  useEffect(() => {
    if (!dirty) return;
    const handler = (event: BeforeUnloadEvent) => {
      event.preventDefault();
      event.returnValue = "";
    };
    window.addEventListener("beforeunload", handler);
    return () => window.removeEventListener("beforeunload", handler);
  }, [dirty]);

  function update<K extends keyof SettingsData>(key: K, value: SettingsData[K]) {
    setForm((prev) => ({ ...prev, [key]: value }));
    setError(null);
  }

  function updateNumber(key: keyof SettingsData, value: string) {
    const parsed = value === "" ? 0 : Number(value);
    if (Number.isNaN(parsed)) return;
    setForm((prev) => ({ ...prev, [key]: parsed }));
    setError(null);
  }

  function selectCameraMode(mode: "sim" | "webcam" | "url") {
    if (mode === "sim") update("camera_source", "sim");
    else if (mode === "webcam") update("camera_source", "0");
    else update("camera_source", savedUrl);
  }

  function selectBackend(backend: IrBackend) {
    update("ir_backend", backend);
  }

  async function handleTestAlert() {
    setTestingAlert(true);
    try {
      const result = await sendTestAlert();
      if (result.ok) toast.success(result.detail);
      else toast.error(result.detail);
      await syncState();
    } catch (err) {
      toast.error(errorMessage(err));
    } finally {
      setTestingAlert(false);
    }
  }

  function discardChanges() {
    setForm(settings);
    const text = JSON.stringify(settings.ha_commands ?? {}, null, 2);
    setCommandsText(text);
    setHaToken("");
    setEsp32Token("");
    setEvolutionKey("");
    setClearHaToken(false);
    setClearEsp32Token(false);
    setClearEvolutionKey(false);
    setSavedUrl(cameraSourceMode(settings.camera_source) === "url" ? settings.camera_source : "");
    setBaseline({ snapshot: makeSnapshot(settings, text, "", "", "", false, false, false) });
    setError(null);
  }

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    if (saving || !dirty) return;
    setError(null);
    if (cameraMode === "url" && (!form.camera_source.trim() || form.camera_source.trim() === "rtsp://" || form.camera_source.trim() === "http://" || form.camera_source.trim() === "https://")) {
      const message = "Escribe una URL válida de cámara (RTSP, HTTP o archivo de video).";
      setError(message);
      toast.error(message);
      topRef.current?.scrollIntoView({ behavior: "smooth", block: "start" });
      return;
    }
    setSaving(true);
    try {
      const payload = buildPayload(
        form,
        commandsText,
        haToken,
        esp32Token,
        evolutionKey,
        clearHaToken,
        clearEsp32Token,
        clearEvolutionKey,
      );
      const updated = await saveSettings(payload);
      const text = JSON.stringify(updated.ha_commands ?? {}, null, 2);
      setForm(updated);
      setCommandsText(text);
      setHaToken("");
      setEsp32Token("");
      setEvolutionKey("");
      setClearHaToken(false);
      setClearEsp32Token(false);
      setClearEvolutionKey(false);
      setSavedUrl(cameraSourceMode(updated.camera_source) === "url" ? updated.camera_source : "");
      setBaseline({ snapshot: makeSnapshot(updated, text, "", "", "", false, false, false) });
      setSheetNonce((value) => value + 1);
      await refreshBootstrap();
      await syncState();
      toast.success(
        cameraChanged
          ? "Ajustes guardados. La cámara se reinició y la calibración se restableció."
          : "Ajustes guardados. El controlador ya usa la nueva configuración.",
      );
    } catch (err) {
      const message = errorMessage(err);
      setError(message);
      toast.error(message);
      topRef.current?.scrollIntoView({ behavior: "smooth", block: "start" });
    } finally {
      setSaving(false);
    }
  }

  const timezoneOptions = TIMEZONES.includes(form.timezone) ? TIMEZONES : [form.timezone, ...TIMEZONES];
  const cameraWarning = cameraChanged || (initialCameraMode === "sim" && cameraMode !== "sim");

  return (
    <form className="settings-page" onSubmit={handleSubmit} ref={topRef}>
      {error && (
        <div className="page-alert danger" role="alert">
          <span className="page-alert-icon">
            <AlertTriangle size={20} />
          </span>
          <div>
            <strong>No se pudieron guardar los ajustes</strong>
            <span>{error}</span>
          </div>
        </div>
      )}

      {/* ------------------------------------------------------------- Cámara */}
      <section className="card settings-card">
        <div className="card-head">
          <div className="card-title-wrap">
            <span className="icon-badge orange">
              <Camera size={19} />
            </span>
            <div>
              <h2>Cámara</h2>
              <p>Elige de dónde viene la imagen que usa OpenCV para localizar la barredora.</p>
            </div>
          </div>
          <span className={cx("badge", state.camera.online ? "badge-green" : "badge-red")}>
            <span className="badge-dot" />
            {state.reconfiguring ? "Reiniciando…" : state.camera.online ? `En línea · ${state.camera.fps.toFixed(1)} fps` : "Sin señal"}
          </span>
        </div>

        <div className="option-cards three">
          <button
            type="button"
            className={cx("option-card", cameraMode === "sim" && "selected")}
            onClick={() => selectCameraMode("sim")}
          >
            <span className="option-icon">
              <Cpu size={20} />
            </span>
            <strong>Simulación</strong>
            <span>Cámara cenital sintética con barredora y marcador ArUco virtuales. Ideal para probar sin hardware.</span>
          </button>
          <button
            type="button"
            className={cx("option-card", cameraMode === "webcam" && "selected")}
            onClick={() => selectCameraMode("webcam")}
          >
            <span className="option-icon">
              <Camera size={20} />
            </span>
            <strong>Webcam USB del servidor</strong>
            <span>Usa el dispositivo de video conectado al servidor (normalmente /dev/video0 dentro del contenedor).</span>
          </button>
          <button
            type="button"
            className={cx("option-card", cameraMode === "url" && "selected")}
            onClick={() => selectCameraMode("url")}
          >
            <span className="option-icon">
              <Wifi size={20} />
            </span>
            <strong>Cámara IP o URL</strong>
            <span>Stream RTSP, MJPEG/HTTP o archivo de video accesible desde el servidor.</span>
          </button>
        </div>

        <div className="field-grid two">
          {cameraMode === "url" && (
            <div className="form-field span-two">
              <label className="field-label" htmlFor="camera-url">
                URL de la cámara
              </label>
              <input
                id="camera-url"
                className="input"
                type="text"
                value={form.camera_source}
                placeholder="rtsp://usuario:clave@192.168.1.50:554/stream1  ·  http://192.168.1.60:8080/video"
                spellCheck={false}
                autoCapitalize="off"
                onChange={(event) => {
                  update("camera_source", event.target.value);
                  setSavedUrl(event.target.value);
                }}
              />
              <span className="field-help">
                Para una webcam USB deja la opción «Webcam USB». Si el dispositivo del host no es /dev/video0, mapéalo en
                Docker (se explica en el README).
              </span>
            </div>
          )}
          <div className="form-field">
            <label className="field-label" htmlFor="camera-fps">
              FPS de procesamiento
            </label>
            <input
              id="camera-fps"
              className="input"
              type="number"
              min={2}
              max={20}
              step={1}
              value={form.camera_fps}
              onChange={(event) => updateNumber("camera_fps", event.target.value)}
            />
            <span className="field-help">
              6–8 fps ahorra CPU en el servidor. Si la barredora va rápida y pierde el marcador, usa
              10–12 fps y comprueba que el panel mantenga esos fps.
            </span>
          </div>
          <div className="form-field">
            <span className="field-label">Resolución de trabajo actual</span>
            <div className="readonly-pill">
              {state.camera.width} × {state.camera.height} px · {state.camera.label}
            </div>
            <span className="field-help">
              {isSim
                ? "La simulación usa siempre 960 × 540 px."
                : "Las cámaras reales se redimensionan a CAMERA_WIDTH × CAMERA_HEIGHT. Para detectar el marcador de lejos, usa 1280 × 720 o 1920 × 1080 en las variables de Coolify y redespliega (la calibración se reescala sola)."}
            </span>
          </div>
        </div>

        {cameraWarning && (
          <div className="inline-alert warning compact">
            <AlertTriangle size={16} />
            <span>
              Al cambiar la fuente de cámara se reinicia la calibración (la simulación vuelve a 5 × 3 m y una cámara real
              queda sin calibrar) y se descarta la vista previa de ruta.
            </span>
          </div>
        )}
        {cameraMode === "webcam" && (
          <div className="inline-alert info compact">
            <Info size={16} />
            <span>
              En Coolify con Docker Compose, descomenta el bloque <code>devices</code> del servicio y mapea{" "}
              <code>/dev/video0:/dev/video0</code>. Dentro del contenedor la webcam se abre como índice 0.
            </span>
          </div>
        )}
        {state.camera.error && !state.camera.online && (
          <div className="inline-alert danger compact">
            <AlertTriangle size={16} />
            <span>{state.camera.error}</span>
          </div>
        )}
      </section>

      {/* -------------------------------------------------------------- ArUco */}
      <section className="card settings-card">
        <div className="card-head">
          <div className="card-title-wrap">
            <span className="icon-badge teal">
              <Crosshair size={19} />
            </span>
            <div>
              <h2>Marcador ArUco</h2>
              <p>El marcador sobre la barredora permite estimar su posición y orientación en metros reales.</p>
            </div>
          </div>
          <span className={cx("badge", state.tracking.detected ? "badge-green" : "badge-amber")}>
            <span className="badge-dot" />
            {state.tracking.detected ? "Detectado" : "No visible"}
          </span>
        </div>

        <div className="aruco-layout">
          <div className="field-grid two grow">
            <div className="form-field">
              <label className="field-label" htmlFor="marker-id">
                ID del marcador (0–49)
              </label>
              <input
                id="marker-id"
                className="input"
                type="number"
                min={0}
                max={49}
                step={1}
                value={form.marker_id}
                onChange={(event) => updateNumber("marker_id", event.target.value)}
              />
              <span className="field-help">Diccionario DICT_4X4_50. Un solo marcador por barredora.</span>
            </div>
            <div className="form-field">
              <label className="field-label" htmlFor="marker-offset">
                Ajuste de orientación (°)
              </label>
              <input
                id="marker-offset"
                className="input"
                type="number"
                min={-180}
                max={180}
                step={1}
                value={form.marker_offset_deg}
                onChange={(event) => updateNumber("marker_offset_deg", event.target.value)}
              />
              <span className="field-help">Solo si la flecha de la hoja no apunta al frente real del robot.</span>
            </div>
            <div className="form-field">
              <label className="field-label" htmlFor="marker-min-px">
                Tamaño mínimo en pantalla (px)
              </label>
              <input
                id="marker-min-px"
                className="input"
                type="number"
                min={5}
                max={300}
                step={1}
                value={form.marker_min_px}
                onChange={(event) => updateNumber("marker_min_px", event.target.value)}
              />
              <span className="field-help">
                Descarta detecciones demasiado lejanas o borrosas. Para marcadores lejanos o que parpadean
                usa 8-10 px; la última pose se conserva 0.6 s para absorber fallos aislados.
              </span>
            </div>
            <div className="form-field">
              <label className="field-label" htmlFor="marker-alpha">
                Suavizado de pose (0.05–1.0)
              </label>
              <input
                id="marker-alpha"
                className="input"
                type="number"
                min={0.05}
                max={1}
                step={0.05}
                value={form.smoothing_alpha}
                onChange={(event) => updateNumber("smoothing_alpha", event.target.value)}
              />
              <span className="field-help">Más alto = reacciona antes; más bajo = pose más estable.</span>
            </div>
            <div className="form-field span-two">
              <span className="field-label">Tamaño del marcador al imprimir (A4)</span>
              <div className="size-picker" role="group" aria-label="Tamaño del marcador">
                {[12, 15, 18].map((cm) => (
                  <button
                    key={cm}
                    type="button"
                    className={cx("day-chip", markerSizeCm === cm && "selected")}
                    onClick={() => {
                      setMarkerSizeCm(cm);
                      setSheetNonce((value) => value + 1);
                    }}
                    aria-pressed={markerSizeCm === cm}
                  >
                    {cm} cm
                  </button>
                ))}
              </div>
              <span className="field-help">
                Si la barredora se aleja y deja de detectarse, imprime el marcador más grande (15–18 cm) y/o sube la
                resolución de la cámara a 1280×720 o 1920×1080 en Coolify. El tamaño físico no cambia las medidas.
              </span>
            </div>
            <div className="span-two inline-alert info compact">
              <Info size={16} />
              <span>
                El borde superior del marcador (la flecha naranja de la hoja) debe apuntar al frente real de la
                barredora. Pégalo plano, en papel mate y sin brillos.
              </span>
            </div>
          </div>

          <div className="marker-preview">
            <img
              key={markerPreviewKey}
              src={markerSheetUrl(form.marker_id, markerPreviewKey, markerSizeCm)}
              alt={`Hoja imprimible del marcador ArUco ID ${form.marker_id} de ${markerSizeCm} cm`}
            />
            <div className="marker-preview-actions">
              <a
                className="btn btn-secondary btn-sm"
                href={markerSheetUrl(form.marker_id, undefined, markerSizeCm)}
                download={`marcador-aruco-${form.marker_id}-${markerSizeCm}cm.png`}
                target="_blank"
                rel="noreferrer"
              >
                <Download size={15} />
                Descargar hoja A4
              </a>
              <button type="button" className="btn btn-ghost btn-sm" onClick={() => setSheetNonce((v) => v + 1)}>
                Actualizar
              </button>
            </div>
            <p>
              Imprime al 100 % sin ajustar a la página. La hoja incluye una barra de escala de 5 cm para comprobar que
              el marcador mide realmente {markerSizeCm} cm.
            </p>
          </div>
        </div>
      </section>

      {/* ----------------------------------------------------------- Control IR */}
      <section className="card settings-card">
        <div className="card-head">
          <div className="card-title-wrap">
            <span className="icon-badge blue">
              <Radio size={19} />
            </span>
            <div>
              <h2>Control IR</h2>
              <p>Define cómo se envían las órdenes (avanzar, girar, pausa, base…) a la barredora.</p>
            </div>
          </div>
          <span className={cx("badge", state.adapter.ready ? "badge-green" : "badge-amber")}>
            <span className="badge-dot" />
            {state.adapter.label} · {state.adapter.ready ? "listo" : "sin configurar"}
          </span>
        </div>

        <div className="option-cards three">
          {IR_BACKENDS.map((backend) => {
            const Icon = backend.icon;
            return (
              <button
                key={backend.id}
                type="button"
                className={cx("option-card", form.ir_backend === backend.id && "selected")}
                onClick={() => selectBackend(backend.id)}
              >
                <span className="option-icon">
                  <Icon size={20} />
                </span>
                <strong>{backend.title}</strong>
                <span>{backend.description}</span>
              </button>
            );
          })}
        </div>

        {form.ir_backend === "sim" && (
          <div className="inline-alert info compact">
            <Info size={16} />
            <span>
              En modo simulación los comandos mueven la barredora virtual y no se envía ninguna señal IR real. Puedes
              practicar rutas, pausas y paradas de emergencia sin riesgo.
            </span>
          </div>
        )}

        {form.ir_backend === "homeassistant" && (
          <div className="ir-config">
            <div className="field-grid two">
              <div className="form-field">
                <label className="field-label" htmlFor="ha-url">
                  URL de Home Assistant
                </label>
                <input
                  id="ha-url"
                  className="input"
                  type="url"
                  placeholder="http://192.168.1.10:8123"
                  value={form.ha_url}
                  onChange={(event) => update("ha_url", event.target.value)}
                />
                <span className="field-help">Sin /api al final. Debe ser accesible desde el contenedor de Coolify.</span>
              </div>
              <div className="form-field">
                <label className="field-label" htmlFor="ha-token">
                  Token de larga duración
                </label>
                <input
                  id="ha-token"
                  className="input"
                  type="password"
                  autoComplete="new-password"
                  placeholder={form.ha_token_set && !clearHaToken ? "•••••••••••• (token guardado)" : "Pega aquí el token de Home Assistant"}
                  value={haToken}
                  onChange={(event) => {
                    setHaToken(event.target.value);
                    if (event.target.value) setClearHaToken(false);
                  }}
                />
                <div className="field-inline-actions">
                  <span className="field-help">
                    {clearHaToken ? "El token guardado se borrará al guardar." : form.ha_token_set ? "Déjalo vacío para conservar el token actual." : "Perfil → Seguridad → Tokens de acceso de larga duración."}
                  </span>
                  {form.ha_token_set && !clearHaToken && (
                    <button
                      type="button"
                      className="link-btn danger"
                      onClick={() => {
                        setClearHaToken(true);
                        setHaToken("");
                      }}
                    >
                      Borrar token
                    </button>
                  )}
                </div>
              </div>
            </div>

            <label className="switch-row compact">
              <span>
                <strong>Verificar certificado TLS</strong>
                <small>Desactívalo solo si usas Home Assistant con HTTPS y certificado autofirmado.</small>
              </span>
              <span className="switch">
                <input type="checkbox" checked={form.ha_verify_tls} onChange={(event) => update("ha_verify_tls", event.target.checked)} />
                <span className="switch-track" />
              </span>
            </label>

            <div className="form-field">
              <div className="field-block-head">
                <label className="field-label" htmlFor="ha-commands">
                  Mapa de comandos (JSON)
                </label>
                <span className="field-help">Acciones válidas: forward, backward, turn_left, turn_right, pause, dock, auto, spot, edge.</span>
              </div>
              <textarea
                id="ha-commands"
                className="input textarea mono"
                rows={14}
                spellCheck={false}
                value={commandsText}
                onChange={(event) => {
                  setCommandsText(event.target.value);
                  setError(null);
                }}
              />
            </div>

            <details className="advanced-details">
              <summary>¿Cómo conecto mi control IR de Smart Life con Home Assistant?</summary>
              <div className="details-body">
                <p>
                  La forma más fiable es crear en Home Assistant un <code>script</code> por cada acción (por ejemplo{" "}
                  <code>script.barredora_adelante</code>) que envíe el botón correspondiente a tu control IR. Después
                  asígnalo en el mapa JSON:
                </p>
                <pre>{`{
  "forward": {
    "domain": "script",
    "service": "turn_on",
    "data": { "entity_id": "script.barredora_adelante" }
  },
  "pause": {
    "domain": "script",
    "service": "turn_on",
    "data": { "entity_id": "script.barredora_pausa" }
  }
}`}</pre>
                <p>
                  También puedes usar directamente un servicio como{" "}
                  <code>{`{"domain": "remote", "service": "send_command", "data": {"entity_id": "remote.barredora", "command": "adelante"}}`}</code>
                  . Prueba cada botón desde el panel manual antes de lanzar una misión.
                </p>
              </div>
            </details>

            <div className="field-grid two">
              <div className="form-field">
                <label className="field-label" htmlFor="ha-cooldown">
                  Espera entre comandos (s)
                </label>
                <input
                  id="ha-cooldown"
                  className="input"
                  type="number"
                  min={0}
                  max={30}
                  step={0.05}
                  value={form.command_cooldown_s}
                  onChange={(event) => updateNumber("command_cooldown_s", event.target.value)}
                />
                <span className="field-help">Con Home Assistant en la nube suele necesitar 0.6–1.5 s. En local o ESP32, 0.25–0.5 s.</span>
              </div>
              <label className="switch-row compact align-end">
                <span>
                  <strong>Enviar pausa antes de cada misión</strong>
                  <small>Detiene cualquier limpieza AUTO y deja la barredora lista para recibir flechas.</small>
                </span>
                <span className="switch">
                  <input type="checkbox" checked={form.pause_before_mission} onChange={(event) => update("pause_before_mission", event.target.checked)} />
                  <span className="switch-track" />
                </span>
              </label>
            </div>
          </div>
        )}

        {form.ir_backend === "esp32" && (
          <div className="ir-config">
            <div className="field-grid two">
              <div className="form-field">
                <label className="field-label" htmlFor="esp32-url">
                  URL del puente ESP32
                </label>
                <input
                  id="esp32-url"
                  className="input"
                  type="url"
                  placeholder="http://192.168.1.60"
                  value={form.esp32_url}
                  onChange={(event) => update("esp32_url", event.target.value)}
                />
                <span className="field-help">Dirección del ESP32 en tu red local (con firmware/esp32_ir_bridge).</span>
              </div>
              <div className="form-field">
                <label className="field-label" htmlFor="esp32-token">
                  Token del puente (opcional)
                </label>
                <input
                  id="esp32-token"
                  className="input"
                  type="password"
                  autoComplete="new-password"
                  placeholder={form.esp32_token_set && !clearEsp32Token ? "•••••••••••• (token guardado)" : "Debe coincidir con AUTH_TOKEN del firmware"}
                  value={esp32Token}
                  onChange={(event) => {
                    setEsp32Token(event.target.value);
                    if (event.target.value) setClearEsp32Token(false);
                  }}
                />
                <div className="field-inline-actions">
                  <span className="field-help">
                    {clearEsp32Token ? "El token guardado se borrará al guardar." : form.esp32_token_set ? "Déjalo vacío para conservar el token actual." : "Se envía en la cabecera X-Auth-Token."}
                  </span>
                  {form.esp32_token_set && !clearEsp32Token && (
                    <button
                      type="button"
                      className="link-btn danger"
                      onClick={() => {
                        setClearEsp32Token(true);
                        setEsp32Token("");
                      }}
                    >
                      Borrar token
                    </button>
                  )}
                </div>
              </div>
            </div>
            <div className="inline-alert info compact">
              <Info size={16} />
              <span>
                El firmware del puente y las instrucciones para aprender los códigos de tu control remoto están en{" "}
                <code>firmware/esp32_ir_bridge/</code> del repositorio. Es la opción recomendada para el control en lazo
                cerrado por su baja latencia.
              </span>
            </div>
            <div className="field-grid two">
              <div className="form-field">
                <label className="field-label" htmlFor="esp32-cooldown">
                  Espera entre comandos (s)
                </label>
                <input
                  id="esp32-cooldown"
                  className="input"
                  type="number"
                  min={0}
                  max={30}
                  step={0.05}
                  value={form.command_cooldown_s}
                  onChange={(event) => updateNumber("command_cooldown_s", event.target.value)}
                />
                <span className="field-help">Empieza con 0.25–0.4 s y ajústalo según el movimiento real de tu barredora.</span>
              </div>
              <label className="switch-row compact align-end">
                <span>
                  <strong>Enviar pausa antes de cada misión</strong>
                  <small>Detiene cualquier limpieza AUTO y deja la barredora lista para recibir flechas.</small>
                </span>
                <span className="switch">
                  <input type="checkbox" checked={form.pause_before_mission} onChange={(event) => update("pause_before_mission", event.target.checked)} />
                  <span className="switch-track" />
                </span>
              </label>
            </div>
          </div>
        )}
      </section>

      {/* ---------------------------------------------------------- Navegación */}
      <section className="card settings-card">
        <div className="card-head">
          <div className="card-title-wrap">
            <span className="icon-badge teal">
              <Compass size={19} />
            </span>
            <div>
              <h2>Limpieza, navegación y seguridad</h2>
              <p>Elige cómo limpia la barredora, cómo se protegen las zonas de evitar y ajusta los márgenes.</p>
            </div>
          </div>
        </div>

        <div className="field-block">
          <span className="field-label">Estrategia de limpieza</span>
          <div className="option-cards three">
            <button
              type="button"
              className={cx("option-card", form.cleaning_mode === "auto_guard" && "selected")}
              onClick={() => update("cleaning_mode", "auto_guard")}
            >
              <span className="option-icon">
                <ShieldCheck size={20} />
              </span>
              <strong>AUTO supervisado</strong>
              <span>
                La barredora limpia con su función AUTO. La app solo envía izquierda/derecha/atrás cuando se acerca a
                una zona de evitar y, al terminar el tiempo, envía volver a la base.
              </span>
            </button>
            <button
              type="button"
              className={cx("option-card", form.cleaning_mode === "spot" && "selected")}
              onClick={() => update("cleaning_mode", "spot")}
            >
              <span className="option-icon">
                <MapPin size={20} />
              </span>
              <strong>Limpieza por punto (PIN)</strong>
              <span>
                La barredora limpia con su función Punto. La app vigila las zonas de evitar durante el tiempo
                configurado y al terminar la envía a la base.
              </span>
            </button>
            <button
              type="button"
              className={cx("option-card", form.cleaning_mode === "route" && "selected")}
              onClick={() => update("cleaning_mode", "route")}
            >
              <span className="option-icon">
                <RouteIcon size={20} />
              </span>
              <strong>Ruta por zonas (personalizada)</strong>
              <span>
                La app calcula franjas paralelas en cada zona de limpieza y conduce la barredora con las flechas durante
                toda la misión.
              </span>
            </button>
          </div>
        </div>

        <div className="field-grid three">
          {form.cleaning_mode !== "route" ? (
            <>
              <div className="form-field">
                <label className="field-label" htmlFor="direct-duration">
                  Duración de {form.cleaning_mode === "spot" ? "Punto" : "AUTO"} (min)
                </label>
                <input
                  id="direct-duration"
                  className="input"
                  type="number"
                  min={1}
                  max={240}
                  step={1}
                  value={form.cleaning_mode === "spot" ? form.spot_clean_duration_min : form.auto_clean_duration_min}
                  onChange={(event) =>
                    updateNumber(
                      form.cleaning_mode === "spot" ? "spot_clean_duration_min" : "auto_clean_duration_min",
                      event.target.value,
                    )
                  }
                />
                <span className="field-help">
                  Tiempo de limpieza {form.cleaning_mode === "spot" ? "por punto (PIN)" : "AUTO"} antes de completar la
                  misión y enviar «Volver a la base».
                </span>
              </div>
              <div className="form-field">
                <label className="field-label" htmlFor="guard-margin">
                  Margen de guardia (m)
                </label>
                <input
                  id="guard-margin"
                  className="input"
                  type="number"
                  min={0.05}
                  max={0.5}
                  step={0.01}
                  value={form.guard_margin_m}
                  onChange={(event) => updateNumber("guard_margin_m", event.target.value)}
                />
                <span className="field-help">
                  Distancia extra (además del radio + margen de evitar) a la que la app empieza a girar a la barredora
                  para alejarla de una zona de evitar. Recomendado: 0.20 m.
                </span>
              </div>
            </>
          ) : (
            <>
              <div className="form-field">
                <label className="field-label" htmlFor="lane-spacing">
                  Separación entre franjas (m)
                </label>
                <input id="lane-spacing" className="input" type="number" min={0.1} max={1.5} step={0.01} value={form.lane_spacing_m} onChange={(event) => updateNumber("lane_spacing_m", event.target.value)} />
                <span className="field-help">Ancho efectivo de limpieza. Menor = más pasadas y mejor cobertura.</span>
              </div>
              <div className="form-field">
                <label className="field-label" htmlFor="wall-margin">
                  Margen interior de zona (m)
                </label>
                <input id="wall-margin" className="input" type="number" min={0} max={1.5} step={0.01} value={form.wall_margin_m} onChange={(event) => updateNumber("wall_margin_m", event.target.value)} />
                <span className="field-help">Distancia que la barredora mantiene hacia dentro desde el borde de la zona.</span>
              </div>
            </>
          )}
          <div className="form-field">
            <label className="field-label" htmlFor="robot-radius">
              Radio de la barredora (m)
            </label>
            <input id="robot-radius" className="input" type="number" min={0.05} max={0.8} step={0.01} value={form.robot_radius_m} onChange={(event) => updateNumber("robot_radius_m", event.target.value)} />
            <span className="field-help">
              {form.cleaning_mode !== "route"
                ? "Se suma a los márgenes para decidir cuándo intervenir cerca de una zona de evitar."
                : "Se usa para rodear las zonas de evitar. Ej.: 0.16 m para una barredora de 32 cm."}
            </span>
          </div>
          <div className="form-field">
            <label className="field-label" htmlFor="avoid-margin">
              Margen extra en zonas de evitar (m)
            </label>
            <input id="avoid-margin" className="input" type="number" min={0} max={0.8} step={0.01} value={form.avoid_margin_m} onChange={(event) => updateNumber("avoid_margin_m", event.target.value)} />
            <span className="field-help">Colchón adicional alrededor de mascotas, cables o plantas.</span>
          </div>
          {form.cleaning_mode === "route" && (
            <>
              <div className="form-field">
                <label className="field-label" htmlFor="wp-tolerance">
                  Tolerancia de waypoint (m)
                </label>
                <input id="wp-tolerance" className="input" type="number" min={0.03} max={0.6} step={0.01} value={form.waypoint_tolerance_m} onChange={(event) => updateNumber("waypoint_tolerance_m", event.target.value)} />
                <span className="field-help">Distancia a la que se considera alcanzado un punto de la ruta.</span>
              </div>
              <div className="form-field">
                <label className="field-label" htmlFor="heading-tolerance">
                  Tolerancia de rumbo (°)
                </label>
                <input id="heading-tolerance" className="input" type="number" min={3} max={45} step={1} value={form.heading_tolerance_deg} onChange={(event) => updateNumber("heading_tolerance_deg", event.target.value)} />
                <span className="field-help">Si el error de orientación supera este valor, la barredora gira antes de avanzar.</span>
              </div>
            </>
          )}
          <div className="form-field">
            <label className="field-label" htmlFor="lost-timeout">
              Tiempo antes de pausar si se pierde el ArUco (s)
            </label>
            <input id="lost-timeout" className="input" type="number" min={0.2} max={30} step={0.1} value={form.lost_timeout_s} onChange={(event) => updateNumber("lost_timeout_s", event.target.value)} />
            <span className="field-help">Al superarlo se envía Play/Pausa y la misión queda en pausa de seguridad.</span>
          </div>
          <div className="form-field">
            <label className="field-label" htmlFor="dock-x">
              Base · coordenada X (m)
            </label>
            <input id="dock-x" className="input" type="number" step={0.05} value={form.dock_x} onChange={(event) => updateNumber("dock_x", event.target.value)} />
            <span className="field-help">Posición de la base en el sistema de coordenadas calibrado.</span>
          </div>
          <div className="form-field">
            <label className="field-label" htmlFor="dock-y">
              Base · coordenada Y (m)
            </label>
            <input id="dock-y" className="input" type="number" step={0.05} value={form.dock_y} onChange={(event) => updateNumber("dock_y", event.target.value)} />
            <span className="field-help">Origen (0,0) = esquina superior izquierda del área calibrada.</span>
          </div>
        </div>

        {form.cleaning_mode !== "route" && (
          <div className="inline-alert info compact">
            <Info size={16} />
            <span>
              <strong>{form.cleaning_mode === "spot" ? "Limpieza por punto:" : "AUTO supervisado:"}</strong> las escenas
              de avanzar/retroceder/girar solo se usan como guardia de las zonas de evitar (y para el control manual). La
              limpieza la hace la función {form.cleaning_mode === "spot" ? "Punto (PIN)" : "AUTO"} de la barredora. Las
              flechas del mando deben responder mientras la barredora está limpiando; pruébalo primero con supervisión.
            </span>
          </div>
        )}

        <label className="switch-row compact">
          <span>
            <strong>Permitir iniciar sin ver el marcador ArUco</strong>
            <small>
              Si está activo, puedes iniciar AUTO, Punto o Ruta aunque el marcador no esté visible. La misión esperará a
              detectarlo para vigilar zonas de evitar o conducir la ruta; si se pierde después de haberlo visto, se
              pausa por seguridad. Desactívalo si prefieres exigir el marcador para arrancar.
            </small>
          </span>
          <span className="switch">
            <input
              type="checkbox"
              checked={form.allow_start_without_marker}
              onChange={(event) => update("allow_start_without_marker", event.target.checked)}
            />
            <span className="switch-track" />
          </span>
        </label>

        <div className="field-grid two">
          <label className="switch-row compact">
            <span>
              <strong>Volver a la base al terminar</strong>
              <small>
                {form.cleaning_mode === "auto_guard"
                  ? "Al agotarse el tiempo de AUTO se envía la escena «Volver a la base»."
                  : form.cleaning_mode === "spot"
                    ? "Al agotarse el tiempo de Punto se envía la escena «Volver a la base»."
                    : "Al completar todas las franjas se envía el comando «Volver a la base»."}
              </small>
            </span>
            <span className="switch">
              <input type="checkbox" checked={form.auto_dock_on_complete} onChange={(event) => update("auto_dock_on_complete", event.target.checked)} />
              <span className="switch-track" />
            </span>
          </label>
          <div className="form-field">
            <label className="field-label" htmlFor="dock-yaw">
              Base · orientación (grados)
            </label>
            <input id="dock-yaw" className="input" type="number" min={-180} max={180} step={1} value={form.dock_yaw_deg} onChange={(event) => updateNumber("dock_yaw_deg", event.target.value)} />
            <span className="field-help">Solo se usa en simulación para orientar la barredora en la base.</span>
          </div>
        </div>

        <details className="advanced-details">
          <summary>Parámetros de la simulación (avanzado)</summary>
          <div className="details-body">
            <p>
              Definen cuánto avanza o gira la barredora virtual con cada pulsación IR simulada. No afectan a una barredora
              real.
            </p>
            <div className="field-grid three">
              <div className="form-field">
                <label className="field-label" htmlFor="sim-forward">Avance por pulsación (m)</label>
                <input id="sim-forward" className="input" type="number" min={0.02} max={0.6} step={0.01} value={form.sim_forward_step_m} onChange={(event) => updateNumber("sim_forward_step_m", event.target.value)} />
              </div>
              <div className="form-field">
                <label className="field-label" htmlFor="sim-backward">Retroceso por pulsación (m)</label>
                <input id="sim-backward" className="input" type="number" min={0.02} max={0.6} step={0.01} value={form.sim_backward_step_m} onChange={(event) => updateNumber("sim_backward_step_m", event.target.value)} />
              </div>
              <div className="form-field">
                <label className="field-label" htmlFor="sim-turn">Giro por pulsación (°)</label>
                <input id="sim-turn" className="input" type="number" min={3} max={60} step={1} value={form.sim_turn_step_deg} onChange={(event) => updateNumber("sim_turn_step_deg", event.target.value)} />
              </div>
              <div className="form-field">
                <label className="field-label" htmlFor="sim-duration">Duración del movimiento (s)</label>
                <input id="sim-duration" className="input" type="number" min={0.05} max={3} step={0.01} value={form.sim_step_duration_s} onChange={(event) => updateNumber("sim_step_duration_s", event.target.value)} />
              </div>
            </div>
          </div>
        </details>
      </section>

      {/* -------------------------------------- Alertas WhatsApp Evolution API */}
      <section className="card settings-card" id="alertas">
        <div className="card-head">
          <div className="card-title-wrap">
            <span className="icon-badge teal">
              <Bell size={19} />
            </span>
            <div>
              <h2>Alertas por WhatsApp (Evolution API)</h2>
              <p>Envía un mensaje cuando la limpieza se pausa manualmente o por pérdida del marcador ArUco.</p>
            </div>
          </div>
          <span
            className={cx(
              "badge",
              form.evolution_enabled
                ? state.alerts?.configured
                  ? "badge-green"
                  : "badge-amber"
                : "badge-slate",
            )}
          >
            <span className="badge-dot" />
            {form.evolution_enabled ? (state.alerts?.configured ? "Activo" : "Falta configurar") : "Desactivado"}
          </span>
        </div>

        <label className="switch-row compact">
          <span>
            <strong>Enviar alerta cuando se pause la limpieza</strong>
            <small>
              Se dispara con «Pausar» o cuando la misión se pausa sola por perder el marcador. No se envía al cancelar
              ni al completar. Guarda los ajustes antes de probar.
            </small>
          </span>
          <span className="switch">
            <input
              type="checkbox"
              checked={form.evolution_enabled}
              onChange={(event) => update("evolution_enabled", event.target.checked)}
            />
            <span className="switch-track" />
          </span>
        </label>

        <div className="field-grid two">
          <div className="form-field">
            <label className="field-label" htmlFor="evolution-url">
              URL de Evolution API
            </label>
            <input
              id="evolution-url"
              className="input"
              type="url"
              placeholder="https://evolution.midominio.com"
              value={form.evolution_url}
              onChange={(event) => update("evolution_url", event.target.value)}
            />
            <span className="field-help">
              Sin / al final. La app llama a <code>/message/sendText/&#123;instancia&#125;</code>.
            </span>
          </div>
          <div className="form-field">
            <label className="field-label" htmlFor="evolution-instance">
              Instancia
            </label>
            <input
              id="evolution-instance"
              className="input"
              type="text"
              placeholder="barredora"
              value={form.evolution_instance}
              onChange={(event) => update("evolution_instance", event.target.value)}
            />
            <span className="field-help">Nombre de la instancia de WhatsApp en Evolution API.</span>
          </div>
          <div className="form-field">
            <label className="field-label" htmlFor="evolution-key">
              API key
            </label>
            <input
              id="evolution-key"
              className="input"
              type="password"
              autoComplete="new-password"
              placeholder={
                form.evolution_api_key_set && !clearEvolutionKey
                  ? "•••••••••••• (API key guardada)"
                  : "Pega aquí la API key de Evolution API"
              }
              value={evolutionKey}
              onChange={(event) => {
                setEvolutionKey(event.target.value);
                if (event.target.value) setClearEvolutionKey(false);
              }}
            />
            <div className="field-inline-actions">
              <span className="field-help">
                {clearEvolutionKey
                  ? "La API key guardada se borrará al guardar."
                  : form.evolution_api_key_set
                    ? "Déjala vacía para conservar la API key actual."
                    : "Se envía en la cabecera apikey."}
              </span>
              {form.evolution_api_key_set && !clearEvolutionKey && (
                <button
                  type="button"
                  className="link-btn danger"
                  onClick={() => {
                    setClearEvolutionKey(true);
                    setEvolutionKey("");
                  }}
                >
                  Borrar API key
                </button>
              )}
            </div>
          </div>
          <div className="form-field">
            <label className="field-label" htmlFor="evolution-recipients">
              Destinatarios
            </label>
            <input
              id="evolution-recipients"
              className="input"
              type="text"
              placeholder="5215512345678, 521..."
              value={form.evolution_recipients}
              onChange={(event) => update("evolution_recipients", event.target.value)}
            />
            <span className="field-help">
              Uno o varios números separados por coma, con código de país (México 521..., Argentina 549...). Sin código
              de país Evolution API suele responder 400. También acepta IDs de grupo (@g.us).
            </span>
          </div>
        </div>

        <div className="field-inline-actions">
          <button
            type="button"
            className="btn btn-secondary"
            onClick={() => void handleTestAlert()}
            disabled={testingAlert || dirty || saving}
            title={dirty ? "Guarda los cambios antes de enviar una prueba." : undefined}
          >
            {testingAlert ? <Loader2 size={16} className="spin" /> : <Send size={16} />}
            Enviar alerta de prueba
          </button>
          <span className="field-help">
            {dirty
              ? "Guarda los cambios para probar con la configuración nueva."
              : state.alerts?.last
                ? `${state.alerts.last.ok ? "Última alerta: enviada" : "Última alerta: error"} · ${state.alerts.last.detail}`
                : "La prueba envía un mensaje de confirmación a los destinatarios configurados."}
          </span>
        </div>
      </section>

      {/* ---------------------------------------------------- Ahorro de energía */}
      <section className="card settings-card" id="ahorro">
        <div className="card-head">
          <div className="card-title-wrap">
            <span className="icon-badge blue">
              <Moon size={19} />
            </span>
            <div>
              <h2>Ahorro de energía</h2>
              <p>Hiberna la cámara y el detector ArUco cuando no hay actividad para reducir el consumo del servidor.</p>
            </div>
          </div>
          <span className={cx("badge", form.power_save_enabled ? "badge-teal" : "badge-slate")}>
            <span className="badge-dot" />
            {form.power_save_enabled ? "Activo" : "Desactivado"}
          </span>
        </div>

        <label className="switch-row compact">
          <span>
            <strong>Hibernar cuando no haya actividad</strong>
            <small>
              Al cerrar u ocultar la app, tras el tiempo de espera se detienen la cámara, el detector y el stream. Se
              despierta al abrir/usar la app, enviar comandos o antes de un horario. Una misión activa nunca se duerme.
            </small>
          </span>
          <span className="switch">
            <input
              type="checkbox"
              checked={form.power_save_enabled}
              onChange={(event) => update("power_save_enabled", event.target.checked)}
            />
            <span className="switch-track" />
          </span>
        </label>

        <div className="field-grid three">
          <div className="form-field">
            <label className="field-label" htmlFor="idle-sleep">
              Espera antes de hibernar (s)
            </label>
            <input
              id="idle-sleep"
              className="input"
              type="number"
              min={1}
              max={3600}
              step={1}
              value={form.idle_sleep_after_s}
              disabled={!form.power_save_enabled}
              onChange={(event) => updateNumber("idle_sleep_after_s", event.target.value)}
            />
            <span className="field-help">
              Segundos sin actividad de la app ni misiones activas antes de apagar la cámara. Recomendado: 20–60 s.
            </span>
          </div>
          <div className="form-field">
            <label className="field-label" htmlFor="prewake">
              Anticipación de horarios (s)
            </label>
            <input
              id="prewake"
              className="input"
              type="number"
              min={5}
              max={300}
              step={5}
              value={form.schedule_prewake_s}
              disabled={!form.power_save_enabled}
              onChange={(event) => updateNumber("schedule_prewake_s", event.target.value)}
            />
            <span className="field-help">
              La cámara despierta este tiempo antes de cada horario para abrir el dispositivo y detectar el marcador.
            </span>
          </div>
          <div className="form-field">
            <span className="field-label">Comportamiento</span>
            <div className="readonly-pill ok">Hibernación automática + despertar por actividad</div>
            <span className="field-help">
              Abrir el panel, calibrar, editar zonas o usar el control manual mantiene el sistema despierto mientras
              trabajas. Si la pestaña queda en segundo plano, el video se pausa solo.
            </span>
          </div>
        </div>
        <div className="inline-alert info compact">
          <Info size={16} />
          <span>
            En una webcam USB, hibernar también libera el dispositivo. El primer frame al despertar puede tardar 1–3 s;
            durante ese momento verás «Conectando con la cámara…».
          </span>
        </div>
      </section>

      {/* --------------------------------------------------------- Calibración */}
      <section className="card settings-card" id="calibracion">
        <div className="card-head">
          <div className="card-title-wrap">
            <span className="icon-badge orange">
              <Crosshair size={19} />
            </span>
            <div>
              <h2>Calibración de cámara</h2>
              <p>Convierte píxeles de la imagen en metros reales del piso con una homografía de 4 puntos.</p>
            </div>
          </div>
          <span className={cx("badge", calibration.calibration ? "badge-green" : "badge-amber")}>
            <span className="badge-dot" />
            {calibration.calibration
              ? `Calibrada · ${calibration.calibration.width_m.toFixed(2)} × ${calibration.calibration.height_m.toFixed(2)} m`
              : "Sin calibrar"}
          </span>
        </div>
        <CalibrationPanel
          calibration={calibration}
          camera={state.camera}
          locked={state.busy || state.reconfiguring}
          refreshBootstrap={refreshBootstrap}
          syncState={syncState}
        />
      </section>

      {/* ------------------------------------------------------------- Sistema */}
      <section className="card settings-card">
        <div className="card-head">
          <div className="card-title-wrap">
            <span className="icon-badge slate">
              <SlidersHorizontal size={19} />
            </span>
            <div>
              <h2>Sistema</h2>
              <p>Zona horaria de los horarios y datos de seguridad del servidor.</p>
            </div>
          </div>
        </div>
        <div className="field-grid three">
          <div className="form-field">
            <label className="field-label" htmlFor="timezone">
              <Clock size={14} /> Zona horaria
            </label>
            <select id="timezone" className="input select" value={form.timezone} onChange={(event) => update("timezone", event.target.value)}>
              {timezoneOptions.map((zone) => (
                <option key={zone} value={zone}>
                  {zone}
                </option>
              ))}
            </select>
            <span className="field-help">Se usa para ejecutar los horarios. Hora actual del servidor: {fmtTime(state.now)}.</span>
          </div>
          <div className="form-field">
            <span className="field-label">
              <ShieldCheck size={14} /> Acceso
            </span>
            <div className={cx("readonly-pill", form.auth_enabled ? "ok" : "warn")}>
              {form.auth_enabled ? "Protegido con contraseña" : "Sin contraseña (auth desactivada)"}
            </div>
            <span className="field-help">
              La contraseña se define con la variable de entorno <code>APP_PASSWORD</code> en Coolify. No se edita desde aquí.
            </span>
          </div>
          <div className="form-field">
            <span className="field-label">Versión y persistencia</span>
            <div className="readonly-pill">Barredora OS v{app.version} · SQLite en /app/data</div>
            <span className="field-help">Zonas, ajustes, horarios e historial sobreviven a reinicios y despliegues.</span>
          </div>
        </div>
      </section>

      <div className={cx("save-bar", dirty && "is-dirty")}>
        <div className="save-bar-inner">
          <div className="save-state-label">
            {dirty ? (
              <>
                <span className="dirty-dot" />
                <span>
                  <strong>Cambios sin guardar</strong>
                  <small>Al guardar se reinicia la cámara y el controlador.</small>
                </span>
              </>
            ) : (
              <>
                <Check size={16} />
                <span>
                  <strong>Todo guardado</strong>
                  <small>La configuración coincide con el servidor.</small>
                </span>
              </>
            )}
          </div>
          <div className="save-bar-actions">
            <button type="button" className="btn btn-secondary" onClick={discardChanges} disabled={!dirty || saving}>
              <Undo2 size={17} />
              Descartar
            </button>
            <button type="submit" className="btn btn-primary btn-lg" disabled={!dirty || saving}>
              {saving ? <Loader2 size={18} className="spin" /> : <Save size={18} />}
              {saving ? "Guardando…" : "Guardar cambios"}
            </button>
          </div>
        </div>
      </div>
    </form>
  );
}
