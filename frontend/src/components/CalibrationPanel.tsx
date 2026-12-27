import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type CSSProperties,
  type PointerEvent as ReactPointerEvent,
} from "react";
import { Check, Crosshair, Info, Loader2, RefreshCw, RotateCcw, Ruler, Save } from "lucide-react";
import { errorMessage, saveCalibration, snapshotUrl } from "../api";
import { useToast } from "../toast";
import type { CalibrationResponse, CameraState, Point2 } from "../types";
import { clamp, cx, round } from "../utils";

const CORNER_LABELS = ["Superior izquierda", "Superior derecha", "Inferior derecha", "Inferior izquierda"];

interface Props {
  calibration: CalibrationResponse;
  camera: CameraState;
  locked: boolean;
  refreshBootstrap: () => Promise<void>;
  syncState: () => Promise<void>;
}

function clientToPixel(event: { clientX: number; clientY: number }, svg: SVGSVGElement | null, w: number, h: number): Point2 | null {
  if (!svg) return null;
  const rect = svg.getBoundingClientRect();
  if (rect.width <= 0 || rect.height <= 0) return null;
  return [((event.clientX - rect.left) / rect.width) * w, (event.clientY - rect.top) / rect.height * h];
}

export function CalibrationPanel({ calibration, camera, locked, refreshBootstrap, syncState }: Props) {
  const toast = useToast();
  const calDoc = calibration.calibration;
  const isSim = calibration.is_sim;
  const frameW = camera.width;
  const frameH = camera.height;
  const online = camera.online;

  const [corners, setCorners] = useState<Point2[]>(() => (calDoc ? calDoc.corner_pixels.map((p) => [p[0], p[1]] as Point2) : []));
  const [widthM, setWidthM] = useState<string>(calDoc ? String(calDoc.width_m) : "4.0");
  const [heightM, setHeightM] = useState<string>(calDoc ? String(calDoc.height_m) : "3.0");
  const [drag, setDrag] = useState<number | null>(null);
  const [nonce, setNonce] = useState(0);
  const [imageLoaded, setImageLoaded] = useState(false);
  const [imageError, setImageError] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const svgRef = useRef<SVGSVGElement | null>(null);

  useEffect(() => {
    const doc = calibration.calibration;
    setCorners(doc ? doc.corner_pixels.map((p) => [p[0], p[1]] as Point2) : []);
    setWidthM(doc ? String(doc.width_m) : "4.0");
    setHeightM(doc ? String(doc.height_m) : "3.0");
    setError(null);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [calibration.calibration?.updated_at, calibration.is_sim, camera.kind]);

  const imageKey = `${camera.stream_id}-${nonce}`;
  useEffect(() => {
    setImageLoaded(false);
    setImageError(false);
  }, [imageKey]);

  useEffect(() => {
    if (!imageError || !online) return;
    const timer = window.setTimeout(() => setNonce((value) => value + 1), 1600);
    return () => window.clearTimeout(timer);
  }, [imageError, online]);

  const interactive = !isSim && !locked && !saving;
  const snapshotReady = online && imageLoaded && !imageError;

  const handleSvgPointerDown = useCallback(
    (event: ReactPointerEvent<SVGSVGElement>) => {
      if (!interactive || !snapshotReady) return;
      if (corners.length >= 4) return;
      const pixel = clientToPixel(event, svgRef.current, frameW, frameH);
      if (!pixel) return;
      const point: Point2 = [round(clamp(pixel[0], 0, frameW), 1), round(clamp(pixel[1], 0, frameH), 1)];
      setCorners((prev) => [...prev, point]);
      setError(null);
    },
    [interactive, snapshotReady, corners.length, frameW, frameH],
  );

  function startDrag(event: ReactPointerEvent<SVGGElement>, index: number) {
    if (!interactive) return;
    event.stopPropagation();
    event.preventDefault();
    try {
      svgRef.current?.setPointerCapture(event.pointerId);
    } catch {
      // sin captura
    }
    setDrag(index);
  }

  function handlePointerMove(event: ReactPointerEvent<SVGSVGElement>) {
    if (drag === null || !interactive) return;
    const pixel = clientToPixel(event, svgRef.current, frameW, frameH);
    if (!pixel) return;
    const point: Point2 = [round(clamp(pixel[0], 0, frameW), 1), round(clamp(pixel[1], 0, frameH), 1)];
    setCorners((prev) => prev.map((p, index) => (index === drag ? point : p)));
  }

  function handlePointerUp(event: ReactPointerEvent<SVGSVGElement>) {
    if (drag === null) return;
    setDrag(null);
    try {
      svgRef.current?.releasePointerCapture(event.pointerId);
    } catch {
      // sin captura activa
    }
  }

  async function handleSave() {
    if (saving) return;
    setError(null);
    if (corners.length !== 4) {
      setError("Marca las 4 esquinas del área de trabajo antes de guardar.");
      return;
    }
    const width = Number(widthM);
    const height = Number(heightM);
    if (!Number.isFinite(width) || !Number.isFinite(height) || width < 0.2 || height < 0.2 || width > 100 || height > 100) {
      setError("El ancho y el alto deben estar entre 0.2 y 100 metros.");
      return;
    }
    setSaving(true);
    try {
      await saveCalibration({ corner_pixels: corners, width_m: width, height_m: height });
      await refreshBootstrap();
      await syncState();
      toast.success("Calibración guardada. Las zonas y rutas ya usan las nuevas medidas.");
    } catch (err) {
      const message = errorMessage(err);
      setError(message);
      toast.error(message);
    } finally {
      setSaving(false);
    }
  }

  const pixelStyle = (point: Point2): CSSProperties => ({ left: `${(point[0] / frameW) * 100}%`, top: `${(point[1] / frameH) * 100}%` });

  return (
    <div className="calibration-panel">
      <div className="calibration-stage-wrap">
        <div className="editor-stage calibration-stage" style={{ aspectRatio: `${frameW} / ${frameH}` }}>
          {online && (
            <img
              key={imageKey}
              className={cx("editor-img", snapshotReady && "is-loaded")}
              src={snapshotUrl(false, `cal-${imageKey}`)}
              alt="Vista de la cámara para calibrar"
              draggable={false}
              onLoad={() => setImageLoaded(true)}
              onError={() => {
                setImageLoaded(false);
                setImageError(true);
              }}
            />
          )}
          {online && snapshotReady && (
            <svg
              ref={svgRef}
              className={cx("editor-svg", interactive ? (corners.length < 4 ? "cursor-cross" : "cursor-select") : "cursor-default", drag !== null && "cursor-dragging")}
              viewBox={`0 0 ${frameW} ${frameH}`}
              preserveAspectRatio="none"
              onPointerDown={handleSvgPointerDown}
              onPointerMove={handlePointerMove}
              onPointerUp={handlePointerUp}
              onPointerCancel={handlePointerUp}
            >
              {corners.length >= 2 && (
                <polyline
                  points={[...corners, ...(corners.length === 4 ? [corners[0]] : [])].map(([x, y]) => `${x},${y}`).join(" ")}
                  fill={corners.length === 4 ? "rgba(45,212,191,0.10)" : "none"}
                  stroke="#2dd4bf"
                  strokeWidth={2.4}
                  strokeDasharray={corners.length === 4 ? undefined : "9 7"}
                  strokeLinejoin="round"
                  pointerEvents="none"
                />
              )}
              {corners.length === 4 && (
                <polygon
                  points={corners.map(([x, y]) => `${x},${y}`).join(" ")}
                  fill="rgba(45,212,191,0.08)"
                  stroke="#2dd4bf"
                  strokeWidth={2.4}
                  pointerEvents="none"
                />
              )}
              {corners.map(([x, y], index) => (
                <g
                  key={index}
                  className={cx("calibration-handle", interactive && "interactive")}
                  onPointerDown={(event) => startDrag(event, index)}
                >
                  <circle cx={x} cy={y} r={20} fill="transparent" />
                  <circle cx={x} cy={y} r={drag === index ? 15 : 13} fill="#2dd4bf" stroke="#071016" strokeWidth={3} />
                  <text x={x} y={y + 5} textAnchor="middle" className="calibration-number">
                    {index + 1}
                  </text>
                </g>
              ))}
            </svg>
          )}
          {online && snapshotReady && interactive && corners.length < 4 && (
            <div className="draw-banner" style={{ pointerEvents: "none" }}>
              <Crosshair size={15} />
              Marca la esquina {corners.length + 1}: {CORNER_LABELS[corners.length]}
            </div>
          )}
          {!online && (
            <div className="stage-empty">
              <span className="empty-icon">
                <Crosshair size={26} />
              </span>
              <strong>Sin imagen de la cámara</strong>
              <span>{camera.error ?? "Activa la cámara para poder calibrar."}</span>
            </div>
          )}
          {online && !snapshotReady && (
            <div className="stage-empty subtle">
              <Loader2 size={26} className="spin" />
              <span>Cargando imagen de la cámara…</span>
            </div>
          )}
          {snapshotReady && isSim && corners.length === 4 && (
            <div className="sim-cal-badge">
              <Info size={14} /> Calibración fija de simulación
            </div>
          )}
        </div>
        <div className="calibration-stage-foot">
          <span>
            {camera.label} · {frameW}×{frameH} px{calDoc?.updated_at ? ` · Actualizada ${new Date(calDoc.updated_at).toLocaleString("es-MX")}` : ""}
          </span>
          <button
            type="button"
            className="btn btn-ghost btn-sm"
            onClick={() => {
              setImageError(false);
              setNonce((value) => value + 1);
            }}
            disabled={!online || saving}
          >
            <RefreshCw size={15} className={cx(online && !imageLoaded && "spin")} />
            Capturar imagen
          </button>
        </div>
      </div>

      <div className="calibration-side">
        {isSim && (
          <div className="inline-alert info compact">
            <Info size={16} />
            <span>
              Estás en modo simulación: el área de trabajo mide <strong>5.0 × 3.0 m</strong> y la calibración es fija.
              Cambia a una cámara real para calibrar tu espacio.
            </span>
          </div>
        )}
        {locked && (
          <div className="inline-alert warning compact">
            <AlertTriangleIcon />
            <span>Hay una misión activa. La calibración se desbloquea cuando termina o se cancela.</span>
          </div>
        )}

        <div className="calibration-steps">
          <span className="field-label">Marca las 4 esquinas en orden</span>
          <ol>
            {CORNER_LABELS.map((label, index) => {
              const placed = index < corners.length;
              const active = interactive && index === corners.length;
              return (
                <li key={label} className={cx("cal-step", placed && "done", active && "active")}>
                  <span className="cal-step-num">{placed ? <Check size={15} /> : index + 1}</span>
                  <div>
                    <strong>{label}</strong>
                    <span>{placed ? "Esquina marcada" : active ? "Haz clic en la imagen" : "Pendiente"}</span>
                  </div>
                </li>
              );
            })}
          </ol>
          {!isSim && (
            <div className="calibration-step-actions">
              <button type="button" className="btn btn-ghost btn-sm" onClick={() => { setCorners([]); setError(null); }} disabled={!interactive || corners.length === 0}>
                <RotateCcw size={15} />
                Reiniciar puntos
              </button>
              <span className="field-help">Puedes arrastrar los puntos para ajustarlos con precisión.</span>
            </div>
          )}
        </div>

        <div className="calibration-size-grid">
          <div>
            <label className="field-label" htmlFor="cal-width">
              <Ruler size={14} /> Ancho real del área (m)
            </label>
            <input
              id="cal-width"
              className="input"
              type="number"
              min={0.2}
              max={100}
              step={0.1}
              value={widthM}
              onChange={(event) => {
                setWidthM(event.target.value);
                setError(null);
              }}
              disabled={!interactive}
            />
          </div>
          <div>
            <label className="field-label" htmlFor="cal-height">
              <Ruler size={14} /> Alto real del área (m)
            </label>
            <input
              id="cal-height"
              className="input"
              type="number"
              min={0.2}
              max={100}
              step={0.1}
              value={heightM}
              onChange={(event) => {
                setHeightM(event.target.value);
                setError(null);
              }}
              disabled={!interactive}
            />
          </div>
        </div>
        <p className="field-help">
          Mide con cinta métrica el ancho y el alto del rectángulo delimitado por las 4 esquinas. La cámara debe estar
          fija y con vista cenital (desde arriba) para que las distancias sean precisas.
        </p>

        {error && (
          <div className="inline-alert danger" role="alert">
            <Info size={16} />
            <span>{error}</span>
          </div>
        )}

        {!isSim && (
          <div className="calibration-actions">
            <button
              type="button"
              className="btn btn-primary btn-lg"
              onClick={() => void handleSave()}
              disabled={!interactive || corners.length !== 4}
            >
              {saving ? <Loader2 size={18} className="spin" /> : <Save size={18} />}
              {saving ? "Guardando…" : "Guardar calibración"}
            </button>
          </div>
        )}
        <ul className="tips-list">
          <li>Coloca la cámara lo más alto posible, mirando hacia abajo y sin moverla después.</li>
          <li>Las esquinas deben formar un rectángulo real sobre el piso, no sobre muebles.</li>
          <li>Al cambiar de cámara o de resolución, la calibración se reinicia.</li>
        </ul>
      </div>
    </div>
  );
}

function AlertTriangleIcon() {
  return (
    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3" />
      <path d="M12 9v4" />
      <path d="M12 17h.01" />
    </svg>
  );
}
