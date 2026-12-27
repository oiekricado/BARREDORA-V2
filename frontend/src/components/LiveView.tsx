import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import {
  AlertTriangle,
  Camera,
  CameraOff,
  Compass,
  Crosshair,
  Loader2,
  MapPin,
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
  const { camera, tracking, adapter } = state;

  useEffect(() => {
    setLoaded(false);
    setFailed(false);
  }, [camera.stream_id, nonce]);

  useEffect(() => {
    if (camera.online && !failed) return;
    const timer = window.setTimeout(() => {
      setFailed(false);
      setNonce((value) => value + 1);
    }, 3200);
    return () => window.clearTimeout(timer);
  }, [failed, camera.online]);

  const showImage = camera.online && !failed;
  const pose = tracking.pose;
  const markerLabel = tracking.detected ? "Detectado" : pose ? "Señal débil" : "Buscando…";

  return (
    <section className="camera-card card">
      <div className="camera-frame" style={{ aspectRatio: `${camera.width} / ${camera.height}` }}>
        {showImage && (
          <img
            key={`${camera.stream_id}-${nonce}`}
            className={cx("camera-img", loaded && "is-loaded")}
            src={streamUrl(camera.stream_id, nonce, true)}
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
            {camera.online && !failed ? (
              <>
                <Loader2 size={30} className="spin" />
                <span>Conectando con la cámara…</span>
              </>
            ) : (
              <>
                <CameraOff size={34} />
                <strong>Sin señal de la cámara</strong>
                <span>{camera.error ?? "Comprueba la conexión o cambia la fuente en Configuración."}</span>
                {camera.error && (
                  <Link to="/configuracion" className="btn btn-ghost btn-sm">
                    Revisar cámara
                  </Link>
                )}
              </>
            )}
          </div>
        )}

        <div className="camera-overlay-top">
          {camera.online ? (
            <span className={cx("live-pill", state.mission?.active && "live-pill-mission")}>
              <span className="live-dot" />
              {state.mission?.active ? "MISIÓN EN VIVO" : "EN VIVO"}
            </span>
          ) : (
            <span className="live-pill live-pill-off">
              <span className="live-dot" />
              SIN SEÑAL
            </span>
          )}
          <span className="glass-pill">
            <Camera size={13} />
            {camera.label}
          </span>
        </div>

        <div className="camera-overlay-bottom">
          {camera.online && !tracking.detected && (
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
