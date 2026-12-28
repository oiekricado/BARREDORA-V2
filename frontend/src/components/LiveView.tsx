import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import {
  AlertTriangle,
  Camera,
  CameraOff,
  Compass,
  Crosshair,
  Loader2,
  MapPin,
  Moon,
  Radio,
} from "lucide-react";
import type { AppState } from "../types";
import { streamUrl } from "../api";
import { useApp } from "../AppContext";
import { cx } from "../utils";

export function LiveView({ state }: { state: AppState }) {
  const { settings } = useApp();
  const [nonce, setNonce] = useState(0);
  const [loaded, setLoaded] = useState(false);
  const [failed, setFailed] = useState(false);
  const [visible, setVisible] = useState(() => document.visibilityState !== "hidden");
  const imgRef = useRef<HTMLImageElement | null>(null);
  const { camera, tracking, adapter, power } = state;
  const sleeping = Boolean(power?.sleeping);
  // tracking.marker_px se muestra junto al estado para ajustar tamaño/umbral.

  useEffect(() => {
    setLoaded(false);
    setFailed(false);
  }, [camera.stream_id, nonce]);

  // Pausar la transmisión cuando la pestaña queda oculta: así el servidor deja
  // de codificar/enviar MJPEG y puede entrar en ahorro de energía.
  useEffect(() => {
    const onVisibility = () => {
      const nowVisible = document.visibilityState !== "hidden";
      setVisible(nowVisible);
      if (nowVisible) {
        setFailed(false);
        setLoaded(false);
        setNonce((value) => value + 1);
      }
    };
    document.addEventListener("visibilitychange", onVisibility);
    return () => document.removeEventListener("visibilitychange", onVisibility);
  }, []);

  useEffect(() => {
    if (!visible || sleeping || (camera.online && !failed)) return;
    const timer = window.setTimeout(() => {
      setFailed(false);
      setNonce((value) => value + 1);
    }, 3200);
    return () => window.clearTimeout(timer);
  }, [failed, camera.online, visible, sleeping]);

  const showImage = camera.online && !failed && visible && !sleeping;

  // Al ocultar la pestaña o pausar, retiramos el src del <img> para abortar la
  // conexión MJPEG y no dejar transferencia de red residual.
  useEffect(() => {
    const img = imgRef.current;
    if (img && !showImage) {
      img.removeAttribute("src");
    }
  }, [showImage]);

  const pose = tracking.pose;
  const markerPx =
    tracking.detected && typeof tracking.marker_px === "number"
      ? ` · ${Math.round(tracking.marker_px)} px`
      : "";
  const markerLabel = sleeping
    ? "En reposo"
    : tracking.detected
      ? `Detectado${markerPx}`
      : pose
        ? "Señal débil"
        : camera.online
          ? "Buscando…"
          : "—";
  const pillMode = !visible ? "paused" : sleeping ? "rest" : camera.online ? "live" : "off";

  return (
    <section className="camera-card card">
      <div className="camera-frame" style={{ aspectRatio: `${camera.width} / ${camera.height}` }}>
        {(camera.online || showImage) && (
          <img
            ref={imgRef}
            key={`${camera.stream_id}-${nonce}`}
            className={cx("camera-img", showImage && loaded && "is-loaded")}
            src={showImage ? streamUrl(camera.stream_id, nonce, true) : undefined}
            alt="Vista en vivo de la cámara con el recorrido y las zonas"
            onLoad={() => setLoaded(true)}
            onError={() => {
              setFailed(true);
              setLoaded(false);
            }}
          />
        )}

        {(!showImage || !loaded) && (
          <div className="camera-placeholder">
            {!visible ? (
              <>
                <Moon size={32} />
                <strong>Transmisión pausada</strong>
                <span>La cámara se reanudará automáticamente al volver a esta pestaña.</span>
              </>
            ) : sleeping ? (
              <>
                <Moon size={32} />
                <strong>Cámara en reposo</strong>
                <span>El servidor está en ahorro de energía. Se activa al usar la app o al llegar un horario.</span>
              </>
            ) : camera.online && !failed ? (
              <>
                <Loader2 size={30} className="spin" />
                <span>Conectando con la cámara…</span>
              </>
            ) : camera.error ? (
              <>
                <CameraOff size={34} />
                <strong>Sin señal de la cámara</strong>
                <span>{camera.error}</span>
                <Link to="/configuracion" className="btn btn-ghost btn-sm">
                  Revisar cámara
                </Link>
              </>
            ) : (
              <>
                <Loader2 size={30} className="spin" />
                <span>Conectando con la cámara…</span>
              </>
            )}
          </div>
        )}

        <div className="camera-overlay-top">
          {pillMode === "live" ? (
            <span className={cx("live-pill", state.mission?.active && "live-pill-mission")}>
              <span className="live-dot" />
              {state.mission?.active ? "MISIÓN EN VIVO" : "EN VIVO"}
            </span>
          ) : (
            <span className="live-pill live-pill-off">
              <span className="live-dot" />
              {pillMode === "paused" ? "EN PAUSA" : pillMode === "rest" ? "EN REPOSO" : "SIN SEÑAL"}
            </span>
          )}
          <span className="glass-pill">
            <Camera size={13} />
            {camera.label}
          </span>
        </div>

        <div className="camera-overlay-bottom">
          {camera.online && !sleeping && !tracking.detected && (
            <span className="camera-alert">
              <AlertTriangle size={15} />
              {pose ? "Marcador ArUco inestable" : "Marcador ArUco no visible"}
            </span>
          )}
          <span className="glass-pill camera-fps">
            {camera.fps.toFixed(1)} fps · {camera.width}×{camera.height}
          </span>
        </div>
      </div>

      <div className="camera-meta">
        <div className={cx("meta-chip", tracking.detected ? "ok" : "warn")}>
          <span className="meta-icon">
            <Crosshair size={17} />
          </span>
          <div>
            <span>Marcador #{settings.marker_id}</span>
            <strong>{markerLabel}</strong>
          </div>
        </div>
        <div className="meta-chip">
          <span className="meta-icon">
            <MapPin size={17} />
          </span>
          <div>
            <span>Posición</span>
            <strong>{pose ? `${pose.x.toFixed(2)}, ${pose.y.toFixed(2)} m` : "—"}</strong>
          </div>
        </div>
        <div className="meta-chip">
          <span className="meta-icon">
            <Compass size={17} />
          </span>
          <div>
            <span>Orientación</span>
            <strong>{pose ? `${Math.round(pose.yaw_deg) || 0}°` : "—"}</strong>
          </div>
        </div>
        <div className="meta-chip">
          <span className="meta-icon">
            <Radio size={17} />
          </span>
          <div>
            <span>Salida IR</span>
            <strong>{adapter.label}</strong>
          </div>
        </div>
      </div>
    </section>
  );
}
