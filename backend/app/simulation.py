"""Mundo simulado: cámara cenital sintética + cinemática de la barredora.

La cámara simulada dibuja una habitación vista desde arriba y un marcador ArUco
real sobre la barredora. El tracker y el planificador trabajan exactamente igual
que con una cámara física, así que toda la app se puede probar sin hardware.
"""

from __future__ import annotations

import math
import threading
import time
from dataclasses import dataclass
from typing import Any, Sequence

import cv2
import numpy as np

from .calibration import (
    SIM_CORNERS_PX,
    SIM_FRAME_HEIGHT,
    SIM_FRAME_WIDTH,
    SIM_ROOM_HEIGHT_M,
    SIM_ROOM_WIDTH_M,
)
from .geometry import clamp, normalize_deg, point_in_polygon, wrap_deg
from .tracker import ARUCO_DICTIONARY_NAME, generate_marker_bitmap

PX_PER_M = 120
CANVAS_W = int(round(SIM_ROOM_WIDTH_M * PX_PER_M))  # 600
CANVAS_H = int(round(SIM_ROOM_HEIGHT_M * PX_PER_M))  # 360
STICKER_SIZE_M = 0.25
ROBOT_RADIUS_M = 0.17


def hx(value: str) -> tuple[int, int, int]:
    """Convierte #RRGGBB a BGR (OpenCV)."""
    value = value.lstrip("#")
    r, g, b = int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16)
    return (b, g, r)


@dataclass
class _Step:
    start_time: float
    duration: float
    x0: float
    y0: float
    yaw0: float
    x1: float
    y1: float
    yaw1: float
    kind: str


def _rounded_rect(
    img: np.ndarray,
    p1: tuple[int, int],
    p2: tuple[int, int],
    radius: int,
    color: tuple[int, int, int],
    thickness: int = -1,
) -> None:
    x1, y1 = p1
    x2, y2 = p2
    r = max(0, min(radius, abs(x2 - x1) // 2, abs(y2 - y1) // 2))
    if r == 0:
        cv2.rectangle(img, p1, p2, color, thickness, cv2.LINE_AA)
        return
    if thickness < 0:
        cv2.rectangle(img, (x1 + r, y1), (x2 - r, y2), color, -1, cv2.LINE_AA)
        cv2.rectangle(img, (x1, y1 + r), (x2, y2 - r), color, -1, cv2.LINE_AA)
        for cx, cy in ((x1 + r, y1 + r), (x2 - r, y1 + r), (x1 + r, y2 - r), (x2 - r, y2 - r)):
            cv2.circle(img, (cx, cy), r, color, -1, cv2.LINE_AA)
    else:
        cv2.line(img, (x1 + r, y1), (x2 - r, y1), color, thickness, cv2.LINE_AA)
        cv2.line(img, (x1 + r, y2), (x2 - r, y2), color, thickness, cv2.LINE_AA)
        cv2.line(img, (x1, y1 + r), (x1, y2 - r), color, thickness, cv2.LINE_AA)
        cv2.line(img, (x2, y1 + r), (x2, y2 - r), color, thickness, cv2.LINE_AA)
        for cx, cy, a0 in (
            (x1 + r, y1 + r, 180),
            (x2 - r, y1 + r, 270),
            (x2 - r, y2 - r, 0),
            (x1 + r, y2 - r, 90),
        ):
            cv2.ellipse(img, (cx, cy), (r, r), 0, a0, a0 + 90, color, thickness, cv2.LINE_AA)


def _blend_rect(
    img: np.ndarray,
    p1: tuple[int, int],
    p2: tuple[int, int],
    radius: int,
    color: tuple[int, int, int],
    alpha: float,
) -> None:
    x1, y1 = max(0, p1[0]), max(0, p1[1])
    x2, y2 = min(img.shape[1], p2[0]), min(img.shape[0], p2[1])
    if x2 <= x1 or y2 <= y1:
        return
    roi = img[y1:y2, x1:x2].astype(np.float32)
    roicol = np.empty_like(roi)
    roicol[:] = color
    if radius > 0:
        mask = np.zeros((y2 - y1, x2 - x1), dtype=np.float32)
        cv2.rectangle(mask, (0, 0), (x2 - x1, y2 - y1), 1.0, -1)
        mask = cv2.GaussianBlur(mask, (0, 0), sigmaX=max(1.0, radius / 2.0))
        mask = np.clip(mask, 0, 1)[..., None] * alpha
    else:
        mask = alpha
    img[y1:y2, x1:x2] = np.clip(roi * (1.0 - mask) + roicol * mask, 0, 255).astype(np.uint8)


class SimWorld:
    """Mundo de demostración thread-safe."""

    def __init__(
        self,
        marker_id: int = 0,
        dock: tuple[float, float, float] = (0.45, 1.5, 0.0),
        forward_step: float = 0.14,
        backward_step: float = 0.10,
        turn_step_deg: float = 15.0,
        step_duration_s: float = 0.28,
    ) -> None:
        self._lock = threading.RLock()
        self._frame_w = SIM_FRAME_WIDTH
        self._frame_h = SIM_FRAME_HEIGHT
        self._room_w = SIM_ROOM_WIDTH_M
        self._room_h = SIM_ROOM_HEIGHT_M
        self._robot_radius = ROBOT_RADIUS_M
        self._marker_id = int(marker_id)
        self._dock = (float(dock[0]), float(dock[1]), float(dock[2]))
        self._forward_step = float(forward_step)
        self._backward_step = float(backward_step)
        self._turn_step = float(turn_step_deg)
        self._step_duration = float(step_duration_s)

        self._x, self._y, self._yaw = self._dock
        self._step: _Step | None = None
        self._avoid_polygons: list[list[tuple[float, float]]] = []
        self._last_result: tuple[bool, str] = (True, "ok")
        self._activity_mode: str | None = None
        self._auto_cleaning = False
        self._auto_speed = 0.13  # m/s
        self._last_sync = time.monotonic()

        src = np.asarray([[0, 0], [CANVAS_W, 0], [CANVAS_W, CANVAS_H], [0, CANVAS_H]], dtype=np.float32)
        dst = np.asarray(SIM_CORNERS_PX, dtype=np.float32)
        self._canvas_to_frame = cv2.getPerspectiveTransform(src, dst)
        self._frame_to_canvas = cv2.getPerspectiveTransform(dst, src)
        self._background = self._build_background()
        self._canvas_to_frame = cv2.getPerspectiveTransform(src, dst)
        self._vignette = self._build_vignette()
        self._sticker, self._sticker_w, self._sticker_h = self._build_sticker(self._marker_id)

    # ------------------------------------------------------------- configuración
    def configure(
        self,
        *,
        marker_id: int | None = None,
        dock: tuple[float, float, float] | None = None,
        forward_step: float | None = None,
        backward_step: float | None = None,
        turn_step_deg: float | None = None,
        step_duration_s: float | None = None,
    ) -> None:
        with self._lock:
            if marker_id is not None and int(marker_id) != self._marker_id:
                self._marker_id = int(marker_id)
                self._sticker, self._sticker_w, self._sticker_h = self._build_sticker(self._marker_id)
            if dock is not None:
                self._dock = (float(dock[0]), float(dock[1]), float(dock[2]))
            if forward_step is not None:
                self._forward_step = float(forward_step)
            if backward_step is not None:
                self._backward_step = float(backward_step)
            if turn_step_deg is not None:
                self._turn_step = float(turn_step_deg)
            if step_duration_s is not None:
                self._step_duration = float(step_duration_s)

    def reset(self) -> None:
        with self._lock:
            self._x, self._y, self._yaw = self._dock
            self._step = None
            self._activity_mode = None
            self._auto_cleaning = False
            self._last_sync = time.monotonic()
            self._last_result = (True, "ok")

    def set_avoid_zones(self, zones: Sequence[dict[str, Any]]) -> None:
        polys: list[list[tuple[float, float]]] = []
        for zone in zones:
            if zone.get("type") != "avoid":
                continue
            pts = [(float(p[0]), float(p[1])) for p in zone.get("points", [])]
            if len(pts) >= 3:
                polys.append(pts)
        with self._lock:
            self._avoid_polygons = polys

    @property
    def pose(self) -> tuple[float, float, float]:
        with self._lock:
            self._sync(time.monotonic())
            return self._x, self._y, self._yaw

    @property
    def last_result(self) -> tuple[bool, str]:
        with self._lock:
            return self._last_result

    # ------------------------------------------------------------- cinemática
    def _sync(self, now: float) -> None:
        now = float(now)
        if self._step is not None:
            step = self._step
            t = clamp((now - step.start_time) / max(step.duration, 1e-6), 0.0, 1.0)
            self._x = step.x0 + (step.x1 - step.x0) * t
            self._y = step.y0 + (step.y1 - step.y0) * t
            self._yaw = normalize_deg(step.yaw0 + wrap_deg(step.yaw1 - step.yaw0) * t)
            if t >= 1.0:
                self._x, self._y, self._yaw = step.x1, step.y1, step.yaw1
                self._step = None
                self._last_sync = now
            return
        if not self._auto_cleaning:
            self._last_sync = now
            return
        # Movimiento autónomo tipo AUTO: avanza y gira al chocar con la pared.
        dt = clamp(now - self._last_sync, 0.0, 0.5)
        self._last_sync = now
        if dt <= 0.0:
            return
        rad = math.radians(self._yaw)
        nx = self._x + math.cos(rad) * self._auto_speed * dt
        ny = self._y + math.sin(rad) * self._auto_speed * dt
        r = self._robot_radius
        if not (r <= nx <= self._room_w - r and r <= ny <= self._room_h - r):
            self._step = _Step(
                start_time=now,
                duration=0.4,
                x0=self._x,
                y0=self._y,
                yaw0=self._yaw,
                x1=self._x,
                y1=self._y,
                yaw1=normalize_deg(self._yaw + 90.0),
                kind="auto_turn",
            )
            return
        self._x, self._y = nx, ny

    def _translation_blocked(self, x0: float, y0: float, x1: float, y1: float) -> tuple[bool, str]:
        r = self._robot_radius
        # Límites de la habitación.
        if not (r <= x1 <= self._room_w - r and r <= y1 <= self._room_h - r):
            return True, "Pared de la habitación"
        # Zonas de evitación (se comprueban varios puntos del trayecto).
        for i in range(1, 7):
            t = i / 6.0
            px = x0 + (x1 - x0) * t
            py = y0 + (y1 - y0) * t
            for poly in self._avoid_polygons:
                if point_in_polygon(px, py, poly):
                    return True, "Zona de evitación"
        return False, "ok"

    def command(self, action: str, now: float | None = None) -> tuple[bool, str]:
        """Aplica una pulsación IR simulada. Devuelve (ok, detalle)."""
        now = time.monotonic() if now is None else float(now)
        with self._lock:
            self._sync(now)
            kind = (action or "").strip().lower()
            if kind == "forward":
                rad = math.radians(self._yaw)
                tx = self._x + math.cos(rad) * self._forward_step
                ty = self._y + math.sin(rad) * self._forward_step
                blocked, why = self._translation_blocked(self._x, self._y, tx, ty)
                if blocked:
                    self._last_result = (False, why)
                    return self._last_result
                self._activity_mode = None
                self._step = _Step(
                    start_time=now,
                    duration=self._step_duration,
                    x0=self._x,
                    y0=self._y,
                    yaw0=self._yaw,
                    x1=tx,
                    y1=ty,
                    yaw1=self._yaw,
                    kind="forward",
                )
                self._last_result = (True, "ok")
                return self._last_result
            if kind == "backward":
                rad = math.radians(self._yaw)
                tx = self._x - math.cos(rad) * self._backward_step
                ty = self._y - math.sin(rad) * self._backward_step
                blocked, why = self._translation_blocked(self._x, self._y, tx, ty)
                if blocked:
                    self._last_result = (False, why)
                    return self._last_result
                self._activity_mode = None
                self._step = _Step(
                    start_time=now,
                    duration=self._step_duration,
                    x0=self._x,
                    y0=self._y,
                    yaw0=self._yaw,
                    x1=tx,
                    y1=ty,
                    yaw1=self._yaw,
                    kind="backward",
                )
                self._last_result = (True, "ok")
                return self._last_result
            if kind in ("turn_left", "turn_right"):
                delta = -self._turn_step if kind == "turn_left" else self._turn_step
                target_yaw = normalize_deg(self._yaw + delta)
                self._activity_mode = None
                self._step = _Step(
                    start_time=now,
                    duration=self._step_duration,
                    x0=self._x,
                    y0=self._y,
                    yaw0=self._yaw,
                    x1=self._x,
                    y1=self._y,
                    yaw1=target_yaw,
                    kind=kind,
                )
                self._last_result = (True, "ok")
                return self._last_result
            if kind == "pause":
                self._step = None
                self._auto_cleaning = False
                self._last_sync = now
                self._activity_mode = None
                self._last_result = (True, "ok")
                return self._last_result
            if kind == "dock":
                dx, dy, dyaw = self._dock
                dist = math.hypot(dx - self._x, dy - self._y)
                adyaw = abs(wrap_deg(dyaw - self._yaw))
                self._auto_cleaning = False
                self._activity_mode = None
                if dist < 0.02 and adyaw < 1.0:
                    self._x, self._y, self._yaw = dx, dy, dyaw
                    self._step = None
                    self._last_result = (True, "Ya está en la base")
                    return self._last_result
                duration = max(0.9, min(8.0, dist / 0.55 + adyaw / 120.0))
                self._step = _Step(
                    start_time=now,
                    duration=duration,
                    x0=self._x,
                    y0=self._y,
                    yaw0=self._yaw,
                    x1=dx,
                    y1=dy,
                    yaw1=dyaw,
                    kind="dock",
                )
                self._last_result = (True, "ok")
                return self._last_result
            if kind == "auto":
                self._auto_cleaning = True
                self._activity_mode = "auto"
                self._last_result = (True, "ok")
                return self._last_result
            if kind in ("spot", "edge"):
                self._activity_mode = kind
                self._last_result = (True, "ok")
                return self._last_result
            self._last_result = (False, f"Acción desconocida: {action!r}")
            return self._last_result

    # ------------------------------------------------------------------ render
    def _build_vignette(self) -> np.ndarray:
        h, w = self._frame_h, self._frame_w
        yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
        nx = (xx - w / 2.0) / (w / 2.0)
        ny = (yy - h / 2.0) / (h / 2.0)
        r2 = nx * nx + ny * ny
        mask = 1.0 - 0.16 * np.clip((r2 - 0.35) / 1.4, 0.0, 1.0)
        gray = np.clip(mask * 255.0, 0, 255).astype(np.uint8)
        return cv2.merge([gray, gray, gray])

    def _build_sticker(self, marker_id: int) -> tuple[np.ndarray, int, int]:
        outer = 240
        inner = 200
        margin = (outer - inner) // 2
        canvas = np.full((outer, outer, 3), 246, dtype=np.uint8)
        # Esquinas redondeadas del adhesivo blanco.
        mask = np.zeros((outer, outer), dtype=np.uint8)
        _rounded_rect(mask, (0, 0), (outer - 1, outer - 1), 18, 255, -1)
        marker = generate_marker_bitmap(marker_id, inner, border_bits=1)
        marker_bgr = cv2.cvtColor(marker, cv2.COLOR_GRAY2BGR)
        canvas[margin : margin + inner, margin : margin + inner] = marker_bgr
        alpha = np.where(mask > 0, 255, 0).astype(np.uint8)
        sticker = np.dstack([canvas, alpha])
        return sticker, outer, outer

    def _build_background(self) -> np.ndarray:
        img = np.zeros((CANVAS_H, CANVAS_W, 3), dtype=np.uint8)
        # ---------- suelo de madera clara ----------
        base = hx("#d7c2a3")
        img[:] = base
        plank_h = int(round(0.18 * PX_PER_M))
        rng = np.random.default_rng(7)
        row = 0
        for y in range(0, CANVAS_H, plank_h):
            tone = int(rng.integers(-9, 10))
            color = tuple(int(clamp(c + tone, 0, 255)) for c in base)
            cv2.rectangle(img, (0, y), (CANVAS_W, min(CANVAS_H, y + plank_h)), color, -1)
            # veta suave
            for _ in range(4):
                gy = y + int(rng.integers(3, max(4, plank_h - 2)))
                gx0 = int(rng.integers(0, CANVAS_W))
                gx1 = min(CANVAS_W, gx0 + int(rng.integers(40, 160)))
                gcol = tuple(max(0, c - int(rng.integers(4, 12))) for c in color)
                cv2.line(img, (gx0, gy), (gx1, gy), gcol, 1, cv2.LINE_AA)
            cv2.line(img, (0, y), (CANVAS_W, y), tuple(c - 28 for c in base), 1, cv2.LINE_AA)
            offset = int(rng.integers(0, 120))
            for x in range(offset + (60 if row % 2 else 0), CANVAS_W, 160):
                cv2.line(img, (x, y), (x, min(CANVAS_H, y + plank_h)), tuple(c - 24 for c in base), 1, cv2.LINE_AA)
            row += 1

        def m(v: float) -> int:
            return int(round(v * PX_PER_M))

        def rect_m(x1: float, y1: float, x2: float, y2: float, color: tuple[int, int, int], r: int = 0, thick: int = -1) -> None:
            _rounded_rect(img, (m(x1), m(y1)), (m(x2), m(y2)), r, color, thick)

        # ---------- alfombra de la sala ----------
        _blend_rect(img, (m(0.78), m(0.52)), (m(2.22), m(2.48)), 10, hx("#3b2a1d"), 0.22)
        rect_m(0.80, 0.50, 2.20, 2.44, hx("#b7c4c9"), r=m(0.03))
        rect_m(0.86, 0.56, 2.14, 2.38, hx("#cbd6d8"), r=m(0.025), thick=2)
        rect_m(0.92, 0.62, 2.08, 2.32, hx("#8fa5ad"), r=m(0.02), thick=2)
        # patrón geométrico sutil
        for i in range(4):
            cx = 1.10 + i * 0.27
            pts = np.array(
                [[m(cx), m(1.05)], [m(cx + 0.09), m(1.47)], [m(cx), m(1.89)], [m(cx - 0.09), m(1.47)]],
                dtype=np.int32,
            )
            cv2.polylines(img, [pts], True, hx("#a9bcc1"), 1, cv2.LINE_AA)
            cv2.circle(img, (m(cx), m(1.47)), m(0.035), hx("#e8ecec"), -1, cv2.LINE_AA)
        # borlas
        for xx in np.linspace(0.86, 2.14, 18):
            cv2.line(img, (m(xx), m(2.455)), (m(xx), m(2.49)), hx("#e6ded2"), 1, cv2.LINE_AA)

        # ---------- sofá (pared superior derecha) ----------
        _blend_rect(img, (m(2.84), m(0.09)), (m(4.50), m(0.46)), 12, (20, 20, 20), 0.20)
        rect_m(2.86, 0.06, 4.46, 0.43, hx("#3d4f58"), r=m(0.035))
        rect_m(2.92, 0.09, 4.40, 0.20, hx("#4b606b"), r=m(0.025))
        for i in range(3):
            x1 = 2.95 + i * 0.475
            rect_m(x1, 0.21, x1 + 0.445, 0.41, hx("#566d78"), r=m(0.022))
            rect_m(x1 + 0.06, 0.24, x1 + 0.385, 0.30, hx("#66808c"), r=m(0.015))
        rect_m(2.86, 0.10, 2.955, 0.43, hx("#34444c"), r=m(0.022))
        rect_m(4.365, 0.10, 4.46, 0.43, hx("#34444c"), r=m(0.022))
        # cojines decorativos
        cv2.circle(img, (m(3.12), m(0.30)), m(0.065), hx("#d98a4e"), -1, cv2.LINE_AA)
        cv2.circle(img, (m(4.20), m(0.30)), m(0.065), hx("#c9b458"), -1, cv2.LINE_AA)

        # ---------- mueble de TV (pared inferior izquierda) ----------
        _blend_rect(img, (m(0.86), m(2.80)), (m(2.48), m(2.96)), 6, (20, 20, 20), 0.20)
        rect_m(0.88, 2.79, 2.44, 2.94, hx("#4a3a30"), r=m(0.015))
        rect_m(0.95, 2.805, 2.37, 2.83, hx("#6b5647"), r=m(0.008))
        rect_m(1.25, 2.81, 2.08, 2.837, hx("#1d2328"), r=m(0.007))
        cv2.circle(img, (m(0.98), m(2.868)), m(0.016), hx("#2dd4bf"), -1, cv2.LINE_AA)

        # ---------- zona de la planta / mascotas (zona de evitación) ----------
        rect_m(3.92, 2.04, 4.64, 2.70, hx("#c8b6a0"), r=m(0.04))
        rect_m(3.96, 2.08, 4.60, 2.66, hx("#d8c8b3"), r=m(0.03), thick=1)
        # maceta
        cv2.circle(img, (m(4.28), m(2.34)), m(0.165), hx("#8a4b33"), -1, cv2.LINE_AA)
        cv2.circle(img, (m(4.28), m(2.34)), m(0.125), hx("#a45d3d"), -1, cv2.LINE_AA)
        cv2.circle(img, (m(4.28), m(2.34)), m(0.085), hx("#3a2d25"), -1, cv2.LINE_AA)
        for ang, ln in ((-150, 0.17), (-110, 0.20), (-65, 0.18), (-25, 0.16), (-180, 0.13), (10, 0.14)):
            rad = math.radians(ang)
            ex = 4.28 + math.cos(rad) * ln
            ey = 2.34 + math.sin(rad) * ln
            cv2.line(img, (m(4.28), m(2.34)), (m(ex), m(ey)), hx("#3f7d4a"), 3, cv2.LINE_AA)
            cv2.ellipse(img, (m(ex), m(ey)), (m(0.070), m(0.038)), ang, 0, 360, hx("#4f9a5c"), -1, cv2.LINE_AA)
            cv2.ellipse(img, (m(ex), m(ey)), (m(0.062), m(0.030)), ang, 0, 360, hx("#63b06e"), -1, cv2.LINE_AA)
        # platos de mascota
        cv2.circle(img, (m(4.07), m(2.54)), m(0.070), hx("#6f8fa8"), -1, cv2.LINE_AA)
        cv2.circle(img, (m(4.07), m(2.54)), m(0.050), hx("#d8e2e8"), -1, cv2.LINE_AA)
        cv2.circle(img, (m(4.07), m(2.54)), m(0.030), hx("#7fa7c4"), -1, cv2.LINE_AA)

        # ---------- base de carga (pared izquierda) ----------
        _blend_rect(img, (m(0.02), m(1.30)), (m(0.38), m(1.70)), 8, (15, 15, 15), 0.22)
        rect_m(0.035, 1.305, 0.36, 1.695, hx("#20262c"), r=m(0.03))
        rect_m(0.055, 1.33, 0.32, 1.67, hx("#2f3942"), r=m(0.025))
        rect_m(0.075, 1.40, 0.30, 1.60, hx("#3d4a55"), r=m(0.02))
        cv2.circle(img, (m(0.10), m(1.50)), m(0.022), hx("#2dd4bf"), -1, cv2.LINE_AA)
        rect_m(0.27, 1.42, 0.305, 1.58, hx("#d7b24d"), r=m(0.008))

        # ---------- paredes / zócalo ----------
        wall = hx("#3c4148")
        t = m(0.045)
        cv2.rectangle(img, (0, 0), (CANVAS_W, t), wall, -1)
        cv2.rectangle(img, (0, CANVAS_H - t), (CANVAS_W, CANVAS_H), wall, -1)
        cv2.rectangle(img, (0, 0), (t, CANVAS_H), wall, -1)
        cv2.rectangle(img, (CANVAS_W - t, 0), (CANVAS_W, CANVAS_H), wall, -1)
        inner = hx("#8a8f96")
        cv2.rectangle(img, (t, t), (CANVAS_W - t, t + 2), inner, -1)
        cv2.rectangle(img, (t, CANVAS_H - t - 2), (CANVAS_W - t, CANVAS_H - t), inner, -1)
        cv2.rectangle(img, (t, t), (t + 2, CANVAS_H - t), inner, -1)
        cv2.rectangle(img, (CANVAS_W - t - 2, t), (CANVAS_W - t, CANVAS_H - t), inner, -1)
        # puerta (hueco en la pared inferior)
        cv2.rectangle(img, (m(2.35), CANVAS_H - t), (m(3.05), CANVAS_H), hx("#9b7b58"), -1)
        cv2.line(img, (m(2.35), CANVAS_H - t), (m(3.05), CANVAS_H - t), hx("#6e5a44"), 2, cv2.LINE_AA)
        return img

    def _draw_robot(self, canvas: np.ndarray, cx: float, cy: float, yaw_deg: float) -> None:
        r_px = self._robot_radius * PX_PER_M
        cxi, cyi = int(round(cx)), int(round(cy))
        rad = math.radians(yaw_deg)
        fx, fy = math.cos(rad), math.sin(rad)
        rx, ry = -fy, fx  # vector "derecha" del robot en coordenadas de imagen

        # sombra
        shadow = canvas.copy()
        cv2.circle(shadow, (cxi + 4, cyi + 5), int(round(r_px * 1.04)), (25, 22, 20), -1, cv2.LINE_AA)
        canvas[:] = cv2.addWeighted(shadow, 0.30, canvas, 0.70, 0)

        # cuerpo
        cv2.circle(canvas, (cxi, cyi), int(round(r_px)), hx("#22272d"), -1, cv2.LINE_AA)
        cv2.circle(canvas, (cxi, cyi), int(round(r_px * 0.94)), hx("#303840"), -1, cv2.LINE_AA)
        cv2.circle(canvas, (cxi, cyi), int(round(r_px * 0.80)), hx("#3a444e"), -1, cv2.LINE_AA)
        # aro naranja
        cv2.circle(canvas, (cxi, cyi), int(round(r_px * 0.86)), hx("#f08a3c"), 2, cv2.LINE_AA)
        # luz frontal
        led = (int(round(cx + fx * r_px * 0.86)), int(round(cy + fy * r_px * 0.86)))
        cv2.circle(canvas, led, 2, hx("#80f0e0"), -1, cv2.LINE_AA)
        # parachoques delantero
        bumper = (int(round(cx + fx * r_px * 0.95)), int(round(cy + fy * r_px * 0.95)))
        cv2.circle(canvas, bumper, 3, hx("#171b1f"), -1, cv2.LINE_AA)

        # adhesivo ArUco (el borde superior del marcador = frente del robot)
        half = STICKER_SIZE_M * PX_PER_M / 2.0
        tl = (cx + fx * half - rx * half, cy + fy * half - ry * half)
        tr = (cx + fx * half + rx * half, cy + fy * half + ry * half)
        br = (cx - fx * half + rx * half, cy - fy * half + ry * half)
        bl = (cx - fx * half - rx * half, cy - fy * half - ry * half)
        dst = np.asarray([tl, tr, br, bl], dtype=np.float32)
        src = np.asarray(
            [[0, 0], [self._sticker_w - 1, 0], [self._sticker_w - 1, self._sticker_h - 1], [0, self._sticker_h - 1]],
            dtype=np.float32,
        )
        matrix = cv2.getPerspectiveTransform(src, dst)
        warped = cv2.warpPerspective(
            self._sticker,
            matrix,
            (CANVAS_W, CANVAS_H),
            flags=cv2.INTER_LINEAR,
            borderMode=cv2.BORDER_CONSTANT,
            borderValue=(0, 0, 0, 0),
        )
        alpha = (warped[:, :, 3:4].astype(np.float32) / 255.0)
        blended = canvas.astype(np.float32) * (1.0 - alpha) + warped[:, :, :3].astype(np.float32) * alpha
        canvas[:] = np.clip(blended, 0, 255).astype(np.uint8)

    def render(self, now: float | None = None) -> np.ndarray:
        now = time.monotonic() if now is None else float(now)
        with self._lock:
            self._sync(now)
            canvas = self._background.copy()
            self._draw_robot(canvas, self._x * PX_PER_M, self._y * PX_PER_M, self._yaw)
            frame = cv2.warpPerspective(
                canvas,
                self._canvas_to_frame,
                (self._frame_w, self._frame_h),
                flags=cv2.INTER_LINEAR,
                borderMode=cv2.BORDER_CONSTANT,
                borderValue=(30, 27, 25),
            )
            frame = cv2.multiply(frame, self._vignette, scale=1.0 / 255.0)
            return frame
