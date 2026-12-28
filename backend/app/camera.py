"""Captura de cámara real (webcam USB, RTSP o HTTP) con reconexión automática."""

from __future__ import annotations

import logging
import os
import re
import threading
import time
from dataclasses import dataclass
from typing import Any

import cv2

log = logging.getLogger(__name__)

_DEVICE_RE = re.compile(r"^/dev/video(\d+)$")
_INDEX_RE = re.compile(r"^\d+$")


def normalize_camera_source(source: str) -> str:
    value = (source or "").strip()
    if value.lower() == "sim":
        return "sim"
    if _DEVICE_RE.match(value):
        return value
    return value


def camera_kind(source: str) -> str:
    value = normalize_camera_source(source)
    if value.lower() == "sim":
        return "sim"
    if _DEVICE_RE.match(value) or _INDEX_RE.match(value):
        return "webcam"
    return "stream"


def camera_label(source: str) -> str:
    kind = camera_kind(source)
    return {"sim": "Cámara simulada", "webcam": "Webcam USB", "stream": "Cámara IP / URL"}[kind]


def _open_capture(source: str) -> cv2.VideoCapture:
    value = normalize_camera_source(source)
    match = _DEVICE_RE.match(value)
    if match:
        index = int(match.group(1))
        backend = cv2.CAP_V4L2 if os.name == "posix" else cv2.CAP_ANY
        return cv2.VideoCapture(index, backend)
    if _INDEX_RE.match(value):
        index = int(value)
        backend = cv2.CAP_V4L2 if os.name == "posix" else cv2.CAP_DSHOW
        capture = cv2.VideoCapture(index, backend)
        if not capture.isOpened():
            capture.release()
            capture = cv2.VideoCapture(index)
        return capture
    # RTSP / HTTP / archivo de vídeo
    params: list[int] = []
    if value.lower().startswith("rtsp://"):
        try:
            params = [cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, 5000, cv2.CAP_PROP_READ_TIMEOUT_MSEC, 5000]
        except Exception:  # pragma: no cover
            params = []
    if params:
        return cv2.VideoCapture(value, cv2.CAP_FFMPEG, params)
    return cv2.VideoCapture(value)


class CameraStream:
    """Hilo lector que conserva siempre el último frame disponible."""

    def __init__(self, source: str, width: int = 960, height: int = 540, fps: float = 10.0) -> None:
        self.source = normalize_camera_source(source)
        self.width = int(width)
        self.height = int(height)
        self.fps = float(fps)
        self._interval = 1.0 / max(1.0, float(fps))
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._cap: cv2.VideoCapture | None = None
        self._latest: Any = None
        self._seq = 0
        self._ts: float | None = None
        self._online = False
        self._error: str | None = None
        self._restarts = 0

    # -------------------------------------------------------------- ciclo de vida
    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="camera-reader", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        cap = self._cap
        if cap is not None:
            try:
                cap.release()
            except Exception:
                pass
        thread = self._thread
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=3.0)
        self._thread = None
        with self._lock:
            self._online = False

    # ------------------------------------------------------------------ lectura
    def _run(self) -> None:
        backoff = 1.0
        while not self._stop.is_set():
            cap = None
            try:
                cap = _open_capture(self.source)
                self._cap = cap
                if not cap.isOpened():
                    with self._lock:
                        self._online = False
                        self._error = (
                            "No se pudo abrir la cámara. Verifica la fuente, que el dispositivo "
                            "esté mapeado en Docker o que la URL sea accesible."
                        )
                    cap.release()
                    self._cap = None
                    self._wait(backoff)
                    backoff = min(8.0, backoff * 1.8)
                    continue

                try:
                    cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
                except Exception:
                    pass
                # Las webcams USB entregan mucho menos ancho de banda en YUYV
                # (sin comprimir). Pedir MJPG antes de fijar tamaño/FPS permite
                # 720p/1080p fluidos en la mayoría de cámaras; si no lo soporta,
                # el driver simplemente lo ignora.
                is_webcam = camera_kind(self.source) == "webcam"
                # Capturamos a más FPS de los que procesamos: la cámara acorta
                # la exposición y el desenfoque de movimiento cuando la
                # barredora va rápida. El lector sigue descartando frames con
                # grab() para emitir solo a self.fps.
                capture_fps = max(float(self.fps), 15.0) if is_webcam else float(self.fps)
                if is_webcam:
                    try:
                        cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
                    except Exception:
                        pass
                try:
                    cap.set(cv2.CAP_PROP_FRAME_WIDTH, self.width)
                    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, self.height)
                    cap.set(cv2.CAP_PROP_FPS, capture_fps)
                except Exception:
                    pass
                try:
                    actual_w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
                    actual_h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
                    actual_fps = float(cap.get(cv2.CAP_PROP_FPS) or 0.0)
                    raw_fourcc = int(cap.get(cv2.CAP_PROP_FOURCC) or 0)
                    fourcc = "".join(chr((raw_fourcc >> (8 * i)) & 0xFF) for i in range(4)).strip("\x00 ")
                    log.info(
                        "Cámara abierta: %dx%d, captura %.1f fps, emisión %.1f fps, real %dx%d @ %.1f fps, formato %s",
                        self.width,
                        self.height,
                        capture_fps,
                        self.fps,
                        actual_w,
                        actual_h,
                        actual_fps,
                        fourcc or "?",
                    )
                except Exception:
                    pass

                backoff = 1.0
                self._restarts += 1
                last_emit = 0.0
                while not self._stop.is_set():
                    # Descartamos los frames que sobran con grab() (barato) y solo
                    # decodificamos/redimensionamos a la frecuencia configurada.
                    if not cap.grab():
                        with self._lock:
                            self._online = False
                            self._error = "Se perdió la señal de la cámara. Reconectando…"
                        break
                    read_at = time.monotonic()
                    if last_emit and (read_at - last_emit) < (self._interval - 0.004):
                        continue
                    ok, frame = cap.retrieve()
                    if not ok or frame is None or getattr(frame, "size", 0) == 0:
                        with self._lock:
                            self._online = False
                            self._error = "Se perdió la señal de la cámara. Reconectando…"
                        break
                    last_emit = read_at
                    if frame.shape[1] != self.width or frame.shape[0] != self.height:
                        frame = cv2.resize(frame, (self.width, self.height), interpolation=cv2.INTER_AREA)
                    with self._lock:
                        self._latest = frame
                        self._seq += 1
                        self._ts = time.monotonic()
                        self._online = True
                        self._error = None
            except Exception as exc:  # pragma: no cover - errores de driver/red
                log.warning("Error en el lector de cámara: %s", type(exc).__name__)
                with self._lock:
                    self._online = False
                    self._error = "Error leyendo la cámara. Reconectando…"
                self._wait(min(backoff, 5.0))
                backoff = min(8.0, backoff * 1.8)
            finally:
                if cap is not None:
                    try:
                        cap.release()
                    except Exception:
                        pass
                self._cap = None
                with self._lock:
                    self._online = False

    def _wait(self, seconds: float) -> None:
        self._stop.wait(max(0.05, seconds))

    # ------------------------------------------------------------------ consulta
    def latest(self) -> tuple[Any, int, float | None]:
        with self._lock:
            ts = self._ts
            fresh = self._online and ts is not None and (time.monotonic() - ts) < 3.0
            if not fresh:
                return None, self._seq, ts
            return self._latest, self._seq, ts

    @property
    def seq(self) -> int:
        with self._lock:
            return self._seq

    @property
    def online(self) -> bool:
        with self._lock:
            ts = self._ts
            return bool(self._online and ts is not None and (time.monotonic() - ts) < 3.0)

    @property
    def error(self) -> str | None:
        with self._lock:
            return self._error

    def status(self) -> dict[str, Any]:
        with self._lock:
            ts = self._ts
            fresh = bool(self._online and ts is not None and (time.monotonic() - ts) < 3.0)
            return {
                "online": fresh,
                "error": self._error,
                "last_frame_age_s": None if ts is None else round(time.monotonic() - ts, 2),
                "restarts": self._restarts,
            }
