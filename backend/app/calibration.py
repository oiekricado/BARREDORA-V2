"""Calibración cámara → piso mediante homografía de 4 puntos.

El usuario marca en la imagen las 4 esquinas del área de trabajo en este orden:
  1) superior izquierda, 2) superior derecha, 3) inferior derecha, 4) inferior izquierda.
Esas esquinas se corresponden con el rectángulo (0,0) → (ancho_m, alto_m) del piso.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import Any, Sequence

import cv2
import numpy as np

from .geometry import distance

# Marco fijo de la cámara simulada y su calibración de demostración.
SIM_FRAME_WIDTH = 960
SIM_FRAME_HEIGHT = 540
SIM_ROOM_WIDTH_M = 5.0
SIM_ROOM_HEIGHT_M = 3.0
SIM_CORNERS_PX: tuple[tuple[float, float], ...] = (
    (70.0, 44.0),
    (890.0, 44.0),
    (890.0, 496.0),
    (70.0, 496.0),
)

CORNER_ORDER_LABELS = (
    "Superior izquierda",
    "Superior derecha",
    "Inferior derecha",
    "Inferior izquierda",
)


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _homography_apply(h: np.ndarray, x: float, y: float) -> tuple[float, float]:
    vec = h @ np.array([x, y, 1.0], dtype=np.float64)
    w = float(vec[2])
    if abs(w) < 1e-12:
        raise ValueError("La transformación de perspectiva no es válida en ese punto.")
    return (float(vec[0]) / w, float(vec[1]) / w)


@dataclass(frozen=True)
class Calibration:
    corner_pixels: tuple[tuple[float, float], ...]
    width_m: float
    height_m: float
    frame_width: int
    frame_height: int
    updated_at: str = ""

    # ------------------------------------------------------------------ básicos
    def __post_init__(self) -> None:
        if len(self.corner_pixels) != 4:
            raise ValueError("La calibración necesita exactamente 4 esquinas.")
        if not (0.2 <= float(self.width_m) <= 100.0) or not (
            0.2 <= float(self.height_m) <= 100.0
        ):
            raise ValueError("El ancho y alto del área deben estar entre 0.2 y 100 metros.")
        if int(self.frame_width) < 32 or int(self.frame_height) < 32:
            raise ValueError("Las dimensiones del frame no son válidas.")
        pts = np.asarray(self.corner_pixels, dtype=np.float64)
        if pts.shape != (4, 2) or not np.all(np.isfinite(pts)):
            raise ValueError("Las esquinas deben ser 4 pares (x, y) finitos.")
        if self._polygon_area(pts) < 100.0:
            raise ValueError("Las 4 esquinas deben delimitar un área visible suficientemente grande.")
        # Orden horario (en coordenadas de imagen, y hacia abajo) => producto cruzado > 0.
        crosses = []
        for i in range(4):
            a, b, c = pts[i], pts[(i + 1) % 4], pts[(i + 2) % 4]
            ab = b - a
            bc = c - b
            crosses.append(float(ab[0] * bc[1] - ab[1] * bc[0]))
        if not all(v > 1e-6 for v in crosses):
            raise ValueError(
                "Las esquinas están en orden incorrecto o forman una figura no convexa. "
                "Usa el orden: sup. izquierda, sup. derecha, inf. derecha, inf. izquierda."
            )
        frame_area = float(self.frame_width * self.frame_height)
        if self._polygon_area(pts) > frame_area * 4.0:
            raise ValueError("Las esquinas están demasiado separadas para el tamaño del frame.")

    @staticmethod
    def _polygon_area(pts: np.ndarray) -> float:
        x = pts[:, 0]
        y = pts[:, 1]
        return float(abs(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1))) / 2.0)

    # ------------------------------------------------------------- persistencia
    def to_dict(self) -> dict[str, Any]:
        return {
            "corner_pixels": [[float(x), float(y)] for x, y in self.corner_pixels],
            "width_m": float(self.width_m),
            "height_m": float(self.height_m),
            "frame_width": int(self.frame_width),
            "frame_height": int(self.frame_height),
            "updated_at": self.updated_at or utc_now_iso(),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Calibration":
        corners_raw = data.get("corner_pixels")
        if not isinstance(corners_raw, list) or len(corners_raw) != 4:
            raise ValueError("corner_pixels debe contener 4 puntos.")
        corners: list[tuple[float, float]] = []
        for point in corners_raw:
            if not isinstance(point, (list, tuple)) or len(point) != 2:
                raise ValueError("Cada esquina debe ser [x, y].")
            corners.append((float(point[0]), float(point[1])))
        return cls(
            corner_pixels=tuple(corners),
            width_m=float(data.get("width_m", 0.0)),
            height_m=float(data.get("height_m", 0.0)),
            frame_width=int(data.get("frame_width", 0)),
            frame_height=int(data.get("frame_height", 0)),
            updated_at=str(data.get("updated_at") or utc_now_iso()),
        )

    def with_timestamp(self, updated_at: str | None = None) -> "Calibration":
        return replace(self, updated_at=updated_at or utc_now_iso())

    def scaled_to(self, frame_width: int, frame_height: int) -> "Calibration":
        if int(frame_width) == self.frame_width and int(frame_height) == self.frame_height:
            return self
        sx = float(frame_width) / float(self.frame_width)
        sy = float(frame_height) / float(self.frame_height)
        corners = tuple((x * sx, y * sy) for x, y in self.corner_pixels)
        return replace(self, corner_pixels=corners, frame_width=int(frame_width), frame_height=int(frame_height))

    # -------------------------------------------------------------- homografías
    @property
    def _src_px(self) -> np.ndarray:
        return np.asarray(self.corner_pixels, dtype=np.float32)

    @property
    def _dst_m(self) -> np.ndarray:
        w, h = float(self.width_m), float(self.height_m)
        return np.asarray([[0.0, 0.0], [w, 0.0], [w, h], [0.0, h]], dtype=np.float32)

    @property
    def h_pixel_to_floor(self) -> np.ndarray:
        return cv2.getPerspectiveTransform(self._src_px, self._dst_m).astype(np.float64)

    @property
    def h_floor_to_pixel(self) -> np.ndarray:
        return cv2.getPerspectiveTransform(self._dst_m, self._src_px).astype(np.float64)

    # ------------------------------------------------------------- conversiones
    def pixel_to_floor(self, x: float, y: float) -> tuple[float, float]:
        return _homography_apply(self.h_pixel_to_floor, x, y)

    def floor_to_pixel(self, x: float, y: float) -> tuple[float, float]:
        return _homography_apply(self.h_floor_to_pixel, x, y)

    def floor_to_pixel_float(self, x: float, y: float) -> tuple[float, float]:
        return self.floor_to_pixel(x, y)

    def transform_pixels_to_floor(self, points: Sequence[Sequence[float]]) -> list[tuple[float, float]]:
        h = self.h_pixel_to_floor
        out: list[tuple[float, float]] = []
        for p in points:
            out.append(_homography_apply(h, float(p[0]), float(p[1])))
        return out

    def transform_floor_to_pixels(self, points: Sequence[Sequence[float]]) -> list[tuple[float, float]]:
        h = self.h_floor_to_pixel
        return [_homography_apply(h, float(p[0]), float(p[1])) for p in points]

    def pixels_per_meter_near(self, x_m: float, y_m: float) -> float:
        """Escala aproximada (px por metro) cerca de un punto del piso."""
        c = self.floor_to_pixel(x_m, y_m)
        ax = self.floor_to_pixel(x_m + 0.1, y_m)
        ay = self.floor_to_pixel(x_m, y_m + 0.1)
        px_per_m = (distance(c, ax) + distance(c, ay)) / 0.2
        return max(1.0, float(px_per_m))

    # -------------------------------------------------------------------- API
    def to_api(self) -> dict[str, Any]:
        return {
            "corner_pixels": [[float(x), float(y)] for x, y in self.corner_pixels],
            "width_m": float(self.width_m),
            "height_m": float(self.height_m),
            "frame_width": int(self.frame_width),
            "frame_height": int(self.frame_height),
            "updated_at": self.updated_at,
            "homography_floor_to_pixel": self.h_floor_to_pixel.tolist(),
            "homography_pixel_to_floor": self.h_pixel_to_floor.tolist(),
            "corner_labels": list(CORNER_ORDER_LABELS),
        }


def sim_calibration() -> Calibration:
    return Calibration(
        corner_pixels=SIM_CORNERS_PX,
        width_m=SIM_ROOM_WIDTH_M,
        height_m=SIM_ROOM_HEIGHT_M,
        frame_width=SIM_FRAME_WIDTH,
        frame_height=SIM_FRAME_HEIGHT,
    ).with_timestamp()


def calibration_from_payload(data: dict[str, Any]) -> Calibration:
    """Crea una calibración desde el payload del navegador (sin updated_at)."""
    corners_raw = data.get("corner_pixels")
    if not isinstance(corners_raw, (list, tuple)) or len(corners_raw) != 4:
        raise ValueError("Debes marcar exactamente 4 esquinas.")
    corners: list[tuple[float, float]] = []
    for point in corners_raw:
        if not isinstance(point, (list, tuple)) or len(point) != 2:
            raise ValueError("Cada esquina debe ser [x, y].")
        x, y = float(point[0]), float(point[1])
        if not (math.isfinite(x) and math.isfinite(y)):
            raise ValueError("Las coordenadas de las esquinas deben ser números finitos.")
        corners.append((x, y))
    cal = Calibration(
        corner_pixels=tuple(corners),
        width_m=float(data.get("width_m", 0.0)),
        height_m=float(data.get("height_m", 0.0)),
        frame_width=int(data.get("frame_width", 0)),
        frame_height=int(data.get("frame_height", 0)),
    )
    return cal.with_timestamp()
