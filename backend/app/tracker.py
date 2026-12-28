"""Detección de marcador ArUco y pose 2D en coordenadas del piso."""

from __future__ import annotations

import math
from dataclasses import dataclass

import cv2
import numpy as np

from .calibration import Calibration
from .geometry import normalize_deg

ARUCO_DICTIONARY_NAME = "DICT_4X4_50"


@dataclass(frozen=True)
class Pose:
    x: float
    y: float
    yaw_deg: float

    def to_dict(self) -> dict[str, float]:
        return {"x": round(self.x, 4), "y": round(self.y, 4), "yaw_deg": round(self.yaw_deg, 2)}


@dataclass(frozen=True)
class TrackerResult:
    detected: bool
    pose: Pose | None
    raw_pose: Pose | None
    last_seen: float | None
    marker_px: float | None
    age_s: float | None
    method: str = "none"  # native | roi | roi_enhanced | hold | none


def get_aruco_dictionary() -> cv2.aruco.Dictionary:
    if not hasattr(cv2, "aruco"):
        raise RuntimeError(
            "OpenCV no incluye el módulo aruco. Instala opencv-contrib-python-headless>=4.10."
        )
    return cv2.aruco.getPredefinedDictionary(getattr(cv2.aruco, ARUCO_DICTIONARY_NAME))


def generate_marker_bitmap(marker_id: int, pixels: int = 240, border_bits: int = 1) -> np.ndarray:
    """Genera la imagen binaria (0/255) de un marcador ArUco DICT_4X4_50."""
    dictionary = get_aruco_dictionary()
    marker_id = int(marker_id)
    if not (0 <= marker_id < dictionary.bytesList.shape[0]):
        raise ValueError(f"ID de marcador fuera de rango para {ARUCO_DICTIONARY_NAME}: {marker_id}")
    if hasattr(cv2.aruco, "generateImageMarker"):
        img = cv2.aruco.generateImageMarker(dictionary, marker_id, int(pixels), borderBits=border_bits)
    else:  # pragma: no cover - compatibilidad con versiones antiguas
        img = cv2.aruco.drawMarker(dictionary, marker_id, int(pixels), borderBits=border_bits)
    return np.asarray(img, dtype=np.uint8)


class ArucoTracker:
    """Detecta el marcador configurado y calcula su pose (x, y, yaw) en metros.

    Convención: el borde SUPERIOR del marcador apunta hacia el frente del robot.
    Si el marcador está girado físicamente, ajusta `angle_offset_deg`.
    """

    def __init__(
        self,
        marker_id: int = 0,
        angle_offset_deg: float = 0.0,
        smoothing_alpha: float = 0.55,
        min_marker_px: float = 12.0,
        reset_after_seconds: float = 2.0,
        hold_seconds: float = 0.6,
    ) -> None:
        if not (0.0 < float(smoothing_alpha) <= 1.0):
            raise ValueError("smoothing_alpha debe estar en (0, 1].")
        self.marker_id = int(marker_id)
        self.angle_offset_deg = float(angle_offset_deg)
        self.alpha = float(smoothing_alpha)
        self.min_marker_px = float(min_marker_px)
        self.reset_after_seconds = max(0.1, float(reset_after_seconds))
        # Si un frame aislado no detecta el marcador, se mantiene la última
        # pose como "detectado" durante este tiempo para evitar parpadeo en la
        # UI y en la misión (si falta más tiempo, se marca como perdido).
        self.hold_seconds = max(0.0, float(hold_seconds))

        dictionary = get_aruco_dictionary()

        params = cv2.aruco.DetectorParameters()
        try:
            params.cornerRefinementMethod = cv2.aruco.CORNER_REFINE_SUBPIX
        except Exception:  # pragma: no cover
            pass
        # Parámetros algo más tolerantes que los de OpenCV por defecto para
        # marcadores pequeños/lejanos o con algo de desenfoque.
        try:
            params.minMarkerPerimeterRate = 0.015
            params.adaptiveThreshConstant = 6.0
            params.minOtsuStdDev = 4.0
            params.polygonalApproxAccuracyRate = 0.04
            params.errorCorrectionRate = 0.65
        except Exception:  # pragma: no cover
            pass
        self._detector = cv2.aruco.ArucoDetector(dictionary, params)

        # Segunda pasada para el ROI: sin refinamiento de esquinas (más rápido
        # y tolerante) y umbrales aún más flexibles.
        fallback_params = cv2.aruco.DetectorParameters()
        try:
            fallback_params.cornerRefinementMethod = cv2.aruco.CORNER_REFINE_NONE
            fallback_params.minMarkerPerimeterRate = 0.012
            fallback_params.adaptiveThreshConstant = 5.0
            fallback_params.minOtsuStdDev = 3.0
            fallback_params.polygonalApproxAccuracyRate = 0.05
            fallback_params.errorCorrectionRate = 0.8
        except Exception:  # pragma: no cover
            pass
        self._fallback_detector = cv2.aruco.ArucoDetector(dictionary, fallback_params)
        self._clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))

        self._pose: Pose | None = None
        self._last_raw: Pose | None = None
        self._last_seen: float | None = None
        # Reenganche eficiente de marcadores pequeños/lejanos: si la detección
        # nativa falla, se reintenta con un ROI 2x alrededor de la última
        # posición conocida. Es barato y no bloquea el bucle de cámara cuando el
        # marcador desaparece (antes se reescalaba el frame completo en cada
        # intento, hundiendo los FPS en servidores modestos).
        self._last_center_px: tuple[float, float] | None = None
        self.last_detection_path: str = "none"

    def reset(self) -> None:
        self._pose = None
        self._last_raw = None
        self._last_seen = None
        self._last_center_px = None
        self.last_detection_path = "none"

    # ------------------------------------------------------------------ detección
    def _extract_raw(
        self,
        corners: object,
        ids: object,
        calibration: Calibration,
        *,
        scale: float = 1.0,
        offset: tuple[float, float] = (0.0, 0.0),
    ) -> tuple[Pose, float] | None:
        if ids is None or corners is None:
            return None
        ids_array = np.asarray(ids).reshape(-1)
        matches = np.nonzero(ids_array == self.marker_id)[0]
        if matches.size == 0:
            return None

        best: tuple[float, np.ndarray] | None = None
        offset_arr = np.asarray(offset, dtype=np.float64)
        for index in matches:
            pts = np.asarray(corners[int(index)], dtype=np.float64).reshape(4, 2) / float(scale) + offset_arr
            side_a = float(np.linalg.norm(pts[1] - pts[0]))
            side_b = float(np.linalg.norm(pts[2] - pts[1]))
            side_c = float(np.linalg.norm(pts[3] - pts[2]))
            side_d = float(np.linalg.norm(pts[0] - pts[3]))
            marker_px = (side_a + side_b + side_c + side_d) / 4.0
            if best is None or marker_px > best[0]:
                best = (marker_px, pts)
        if best is None:
            return None

        marker_px, pts = best
        center = pts.mean(axis=0)
        top_mid = (pts[0] + pts[1]) / 2.0
        bottom_mid = (pts[3] + pts[2]) / 2.0
        direction = top_mid - bottom_mid
        norm = float(np.linalg.norm(direction))
        if norm < 1e-9:
            return None
        fwd_px = center + direction / norm * 30.0
        try:
            cx, cy = calibration.pixel_to_floor(float(center[0]), float(center[1]))
            fx, fy = calibration.pixel_to_floor(float(fwd_px[0]), float(fwd_px[1]))
        except ValueError:
            return None
        dx, dy = fx - cx, fy - cy
        if abs(dx) < 1e-12 and abs(dy) < 1e-12:
            return None
        yaw = normalize_deg(math.degrees(math.atan2(dy, dx)) + self.angle_offset_deg)
        if not (math.isfinite(cx) and math.isfinite(cy) and math.isfinite(yaw)):
            return None
        return Pose(x=cx, y=cy, yaw_deg=yaw), marker_px

    def _try_detect(
        self,
        image: np.ndarray,
        calibration: Calibration,
        *,
        detector: cv2.aruco.ArucoDetector | None = None,
        scale: float = 1.0,
        offset: tuple[float, float] = (0.0, 0.0),
        min_px: float | None = None,
    ) -> tuple[Pose, float] | None:
        active_detector = detector if detector is not None else self._detector
        try:
            corners, ids, _rejected = active_detector.detectMarkers(image)
        except cv2.error:
            return None
        candidate = self._extract_raw(corners, ids, calibration, scale=scale, offset=offset)
        limit = self.min_marker_px if min_px is None else float(min_px)
        if candidate is None or candidate[1] < limit:
            return None
        return candidate

    def _enhance(self, gray: np.ndarray) -> np.ndarray:
        """Realza contraste local y bordes para marcadores pequeños o borrosos."""
        enhanced = self._clahe.apply(gray)
        blurred = cv2.GaussianBlur(enhanced, (0, 0), 1.0)
        return cv2.addWeighted(enhanced, 1.6, blurred, -0.6, 0)

    def _effective_min_px(self, now: float) -> float:
        # Histéresis: si el marcador se estaba viendo hace poco, se aceptan
        # lecturas algo más pequeñas para no encender/apagar la detección en
        # cada frame cuando el tamaño está justo en el umbral.
        if self._last_seen is not None and (now - self._last_seen) <= 1.0:
            return max(4.0, self.min_marker_px * 0.75)
        return self.min_marker_px

    def detect(self, frame_bgr: np.ndarray, calibration: Calibration | None, now: float) -> TrackerResult:
        if frame_bgr is None or getattr(frame_bgr, "size", 0) == 0 or calibration is None:
            return self._miss(now)

        gray = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY) if frame_bgr.ndim == 3 else frame_bgr
        height, width = gray.shape[:2]
        extracted: tuple[Pose, float] | None = None
        method = "none"
        min_px = self._effective_min_px(now)

        # 1) Resolución nativa: camino normal cuando el marcador es suficientemente grande.
        extracted = self._try_detect(gray, calibration, scale=1.0, min_px=min_px)
        if extracted is not None:
            method = "native"
        else:
            # 2) ROI alrededor de la última posición conocida. Solo durante
            #    unos segundos tras la última detección; si el marcador lleva
            #    mucho tiempo ausente, no gastamos CPU en ROI cada frame.
            roi: np.ndarray | None = None
            bounds: tuple[int, int, int, int] | None = None
            recent = (
                self._last_seen is not None
                and (now - self._last_seen) <= max(0.8, min(self.reset_after_seconds, 3.0))
            )
            if self._last_center_px is not None and recent:
                cx, cy = self._last_center_px
                half = int(max(96, min(192, 0.20 * max(width, height))))
                x0 = int(max(0, round(cx - half)))
                y0 = int(max(0, round(cy - half)))
                x1 = int(min(width, round(cx + half)))
                y1 = int(min(height, round(cy + half)))
                if (x1 - x0) >= 64 and (y1 - y0) >= 64:
                    roi = gray[y0:y1, x0:x1]
                    bounds = (x0, y0, x1, y1)
                    upscaled_roi = cv2.resize(roi, None, fx=2.0, fy=2.0, interpolation=cv2.INTER_CUBIC)
                    extracted = self._try_detect(
                        upscaled_roi,
                        calibration,
                        scale=2.0,
                        offset=(float(x0), float(y0)),
                        min_px=min_px,
                    )
                    if extracted is not None:
                        method = "roi"

            # 3) Segunda pasada sobre el ROI con contraste/bordes mejorados y
            #    detector tolerante (marcador pequeño, borroso o con poca luz).
            if extracted is None and roi is not None and bounds is not None:
                x0, y0, _x1, _y1 = bounds
                enhanced_roi = cv2.resize(
                    self._enhance(roi), None, fx=2.0, fy=2.0, interpolation=cv2.INTER_CUBIC
                )
                extracted = self._try_detect(
                    enhanced_roi,
                    calibration,
                    detector=self._fallback_detector,
                    scale=2.0,
                    offset=(float(x0), float(y0)),
                    min_px=min_px,
                )
                if extracted is not None:
                    method = "roi_enhanced"

        if extracted is None:
            self.last_detection_path = "none"
            return self._miss(now)

        raw_pose, marker_px = extracted
        self._last_center_px = calibration.floor_to_pixel(raw_pose.x, raw_pose.y)
        self.last_detection_path = method
        previous = self._pose
        reacquired = (
            previous is None
            or self._last_seen is None
            or (now - self._last_seen) > self.reset_after_seconds
        )
        if reacquired:
            smoothed = raw_pose
        else:
            assert previous is not None
            a = self.alpha
            dx = raw_pose.x - previous.x
            dy = raw_pose.y - previous.y
            dyaw = normalize_deg(raw_pose.yaw_deg - previous.yaw_deg)
            smoothed = Pose(
                x=previous.x + a * dx,
                y=previous.y + a * dy,
                yaw_deg=normalize_deg(previous.yaw_deg + a * dyaw),
            )

        self._pose = smoothed
        self._last_raw = raw_pose
        self._last_seen = float(now)
        return TrackerResult(
            detected=True,
            pose=smoothed,
            raw_pose=raw_pose,
            last_seen=self._last_seen,
            marker_px=float(marker_px),
            age_s=0.0,
            method=method,
        )

    def _miss(self, now: float) -> TrackerResult:
        if self._last_seen is None:
            return TrackerResult(False, None, None, None, None, None)
        age = max(0.0, float(now) - self._last_seen)
        if age > self.reset_after_seconds:
            self._pose = None
            self._last_raw = None
            return TrackerResult(False, None, None, self._last_seen, None, age)
        # Mantener la última pose durante un instante para absorber fallos
        # aislados de detección (parpadeo) sin ocultar una pérdida real.
        if age <= self.hold_seconds and self._pose is not None:
            return TrackerResult(
                True,
                self._pose,
                self._last_raw,
                self._last_seen,
                None,
                age,
                "hold",
            )
        return TrackerResult(False, self._pose, None, self._last_seen, None, age)
