"""Dibujo del overlay sobre el frame: zonas, ruta, base, robot y objetivo.

Optimizado para resoluciones altas (720p/1080p): las zonas se pintan solo en su
rectángulo delimitador (ROI) y el resto de elementos se dibujan directamente
sobre la imagen, sin copias ni mezclas a pantalla completa por elemento. Así el
overlay no resta FPS al stream en servidores modestos.
"""

from __future__ import annotations

import math
import unicodedata
from typing import Any, Sequence

import cv2
import numpy as np

from .calibration import Calibration

# Paleta BGR
WHITE = (244, 244, 244)
BLACK = (16, 16, 16)
ORANGE = (61, 138, 255)  # #ff8a3d
TEAL = (191, 212, 45)  # #2dd4bf
GREEN = (116, 226, 112)  # #70e270
BLUE = (250, 165, 96)  # #60a5fa
RED = (80, 80, 239)  # #ef5050
AMBER = (60, 176, 255)  # #ffb03c
GRAY = (150, 150, 150)
OUTLINE = (18, 22, 28)


def _ascii(text: str) -> str:
    normalized = unicodedata.normalize("NFKD", str(text))
    return normalized.encode("ascii", "ignore").decode("ascii") or str(text)


def _hex_to_bgr(value: str, fallback: tuple[int, int, int] = ORANGE) -> tuple[int, int, int]:
    try:
        raw = value.lstrip("#")
        if len(raw) != 6:
            return fallback
        r, g, b = int(raw[0:2], 16), int(raw[2:4], 16), int(raw[4:6], 16)
        return (b, g, r)
    except Exception:
        return fallback


def _to_px(points: Sequence[Sequence[float]], calibration: Calibration) -> np.ndarray:
    pts = calibration.transform_floor_to_pixels(points)
    return np.asarray([[int(round(x)), int(round(y))] for x, y in pts], dtype=np.int32)


def _label(
    img: np.ndarray,
    text: str,
    org: tuple[int, int],
    color: tuple[int, int, int] = WHITE,
    scale: float = 0.48,
    thickness: int = 1,
) -> None:
    font = cv2.FONT_HERSHEY_SIMPLEX
    x, y = org
    cv2.putText(img, text, (x + 1, y + 1), font, scale, BLACK, thickness + 2, cv2.LINE_AA)
    cv2.putText(img, text, (x, y), font, scale, color, thickness, cv2.LINE_AA)


def _label_pill(
    img: np.ndarray,
    text: str,
    x: int,
    y: int,
    color: tuple[int, int, int] = WHITE,
    scale: float = 0.46,
) -> None:
    """Etiqueta con fondo oscuro semitransparente (solo se mezcla su pequeño ROI)."""
    font = cv2.FONT_HERSHEY_SIMPLEX
    thickness = 1
    (tw, th), _base = cv2.getTextSize(text, font, scale, thickness)
    pad_x, pad_y = 7, 4
    h, w = img.shape[:2]
    x0 = int(max(4, min(w - tw - 2 * pad_x - 4, x)))
    y0 = int(max(4, min(h - th - 2 * pad_y - 4, y - th - 2 * pad_y)))
    x1 = x0 + tw + 2 * pad_x
    y1 = y0 + th + 2 * pad_y
    roi = img[y0:y1, x0:x1]
    tint = np.full_like(roi, (28, 22, 18))
    blended = cv2.addWeighted(roi, 0.28, tint, 0.72, 0)
    img[y0:y1, x0:x1] = blended
    cv2.putText(img, text, (x0 + pad_x, y1 - pad_y - 1), font, scale, color, thickness, cv2.LINE_AA)


def _dashed_polyline(
    img: np.ndarray,
    points: Sequence[tuple[float, float]],
    color: tuple[int, int, int],
    thickness: int = 2,
    dash: float = 9.0,
    gap: float = 7.0,
    offset: float = 0.0,
) -> None:
    if len(points) < 2:
        return
    period = dash + gap
    carry = offset % period
    for i in range(1, len(points)):
        x0, y0 = points[i - 1]
        x1, y1 = points[i]
        length = math.hypot(x1 - x0, y1 - y0)
        if length < 1e-6:
            continue
        ux, uy = (x1 - x0) / length, (y1 - y0) / length
        pos = 0.0
        while pos < length:
            phase = (carry + pos) % period
            if phase < dash:
                seg = min(dash - phase, length - pos)
                a = (int(round(x0 + ux * pos)), int(round(y0 + uy * pos)))
                b = (int(round(x0 + ux * (pos + seg))), int(round(y0 + uy * (pos + seg))))
                cv2.line(img, a, b, color, thickness, cv2.LINE_AA)
                pos += seg
            else:
                pos += min(period - phase, length - pos)
        carry = (carry + length) % period


def _draw_zone(img: np.ndarray, zone: dict[str, Any], calibration: Calibration) -> None:
    raw_points = zone.get("points") or []
    if len(raw_points) < 3:
        return
    pts = _to_px(raw_points, calibration)
    is_avoid = zone.get("type") == "avoid"
    color = RED if is_avoid else _hex_to_bgr(str(zone.get("color") or "#ff8a3d"), ORANGE)
    h, w = img.shape[:2]

    bx, by, bw, bh = cv2.boundingRect(pts)
    pad = 3
    x0, y0 = max(0, bx - pad), max(0, by - pad)
    x1, y1 = min(w, bx + bw + pad), min(h, by + bh + pad)
    if x1 <= x0 or y1 <= y0:
        return
    roi = img[y0:y1, x0:x1]
    pts_roi = pts - np.array([x0, y0], dtype=np.int32)
    mask = np.zeros((y1 - y0, x1 - x0), dtype=np.uint8)
    cv2.fillPoly(mask, [pts_roi], 255, cv2.LINE_AA)
    inside = mask > 0
    if not np.any(inside):
        return

    alpha = 0.30 if is_avoid else 0.12
    tint = np.full_like(roi, color)
    blended = cv2.addWeighted(roi, 1.0 - alpha, tint, alpha, 0)
    roi[inside] = blended[inside]

    if is_avoid:
        pattern = roi.copy()
        span = max(bw, bh)
        for offset in range(-bh, bw + bh, 14):
            p1 = (bx - x0 + offset, by + bh - y0)
            p2 = (bx - x0 + offset + span, by - y0)
            cv2.line(pattern, p1, p2, RED, 1, cv2.LINE_AA)
        blended2 = cv2.addWeighted(roi, 0.74, pattern, 0.26, 0)
        roi[inside] = blended2[inside]

    cv2.polylines(img, [pts], True, BLACK, 4, cv2.LINE_AA)
    cv2.polylines(img, [pts], True, color if not is_avoid else RED, 2, cv2.LINE_AA)

    text = _ascii(f"Evitar - {zone.get('name') or 'Zona'}" if is_avoid else str(zone.get("name") or "Zona"))
    scale = max(0.42, min(0.54, w / 1900.0))
    _label_pill(
        img,
        text,
        bx + 8,
        by + 8 + 24,
        (240, 240, 240) if not is_avoid else (255, 214, 214),
        scale,
    )


def _draw_connectors(img: np.ndarray, route: dict[str, Any], calibration: Calibration) -> None:
    for idx, conn in enumerate(route.get("connectors") or []):
        if len(conn) < 2:
            continue
        floor_pts = [(float(p["x"]), float(p["y"])) for p in conn]
        pixels = [(float(x), float(y)) for x, y in calibration.transform_floor_to_pixels(floor_pts)]
        _dashed_polyline(img, pixels, BLUE, 2, dash=8.0, gap=7.0, offset=idx * 3.0)


def _zone_color(route: dict[str, Any], zone_id: Any, fallback: str) -> str:
    for zone in route.get("zones") or []:
        if str(zone.get("id")) == str(zone_id):
            return str(zone.get("color") or fallback)
    return fallback


def _draw_route(
    img: np.ndarray,
    route: dict[str, Any],
    calibration: Calibration,
    *,
    is_active: bool,
    completed_lanes: int,
    target: tuple[float, float] | None,
    now: float,
) -> None:
    _draw_connectors(img, route, calibration)

    # Punto de inicio de la ruta.
    start = route.get("start")
    if start:
        sx, sy = calibration.floor_to_pixel(float(start["x"]), float(start["y"]))
        center = (int(round(sx)), int(round(sy)))
        cv2.circle(img, center, 6, BLACK, -1, cv2.LINE_AA)
        cv2.circle(img, center, 4, WHITE, -1, cv2.LINE_AA)

    for idx, seg in enumerate(route.get("lane_segments") or []):
        p1 = calibration.floor_to_pixel(float(seg["x1"]), float(seg["y1"]))
        p2 = calibration.floor_to_pixel(float(seg["x2"]), float(seg["y2"]))
        a = (int(round(p1[0])), int(round(p1[1])))
        b = (int(round(p2[0])), int(round(p2[1])))
        if is_active and idx < completed_lanes:
            color = GREEN
            thickness = 3
        elif is_active:
            color = AMBER if idx != completed_lanes else ORANGE
            thickness = 4 if idx == completed_lanes else 3
        else:
            color = _hex_to_bgr(str(_zone_color(route, seg.get("zone_id"), "#ffb03c")), AMBER)
            thickness = 3
        cv2.line(img, a, b, OUTLINE, thickness + 4, cv2.LINE_AA)
        cv2.line(img, a, b, color, thickness, cv2.LINE_AA)
        for pt in (a, b):
            cv2.circle(img, pt, 5, OUTLINE, -1, cv2.LINE_AA)
            cv2.circle(img, pt, 3, color, -1, cv2.LINE_AA)

    # Objetivo actual de la misión.
    if is_active and target is not None:
        tx, ty = calibration.floor_to_pixel(target[0], target[1])
        pulse = 0.5 + 0.5 * math.sin(now * 5.0)
        radius = int(round(11 + 4 * pulse))
        center = (int(round(tx)), int(round(ty)))
        cv2.circle(img, center, radius + 3, BLACK, 3, cv2.LINE_AA)
        cv2.circle(img, center, radius, WHITE, 2, cv2.LINE_AA)
        cv2.line(img, (center[0] - 16, center[1]), (center[0] + 16, center[1]), WHITE, 2, cv2.LINE_AA)
        cv2.line(img, (center[0], center[1] - 16), (center[0], center[1] + 16), WHITE, 2, cv2.LINE_AA)
        cv2.circle(img, center, 3, ORANGE, -1, cv2.LINE_AA)


def _draw_dock(img: np.ndarray, dock: tuple[float, float, float], calibration: Calibration, robot_radius_m: float) -> None:
    try:
        px, py = calibration.floor_to_pixel(float(dock[0]), float(dock[1]))
        ppm = calibration.pixels_per_meter_near(float(dock[0]), float(dock[1]))
    except (ValueError, IndexError):
        return
    radius = max(8, int(round(robot_radius_m * ppm)))
    center = (int(round(px)), int(round(py)))
    cv2.circle(img, center, radius, TEAL, 2, cv2.LINE_AA)
    for angle in range(0, 360, 30):
        rad = math.radians(angle)
        a = (int(round(px + math.cos(rad) * (radius + 4))), int(round(py + math.sin(rad) * (radius + 4))))
        b = (int(round(px + math.cos(rad) * (radius + 9))), int(round(py + math.sin(rad) * (radius + 9))))
        cv2.line(img, a, b, TEAL, 2, cv2.LINE_AA)
    cv2.circle(img, center, 3, TEAL, -1, cv2.LINE_AA)
    _label(img, "BASE", (center[0] - 18, center[1] + radius + 22), TEAL, 0.42, 1)


def _draw_robot(
    img: np.ndarray,
    pose: dict[str, float],
    calibration: Calibration,
    robot_radius_m: float,
    detected: bool,
) -> None:
    x, y, yaw = float(pose["x"]), float(pose["y"]), float(pose["yaw_deg"])
    try:
        px, py = calibration.floor_to_pixel(x, y)
        ppm = calibration.pixels_per_meter_near(x, y)
    except (ValueError, IndexError):
        return
    radius = max(8.0, robot_radius_m * ppm)
    rad = math.radians(yaw)
    fx, fy = math.cos(rad), math.sin(rad)
    center = (int(round(px)), int(round(py)))
    color = ORANGE if detected else GRAY
    arrow_color = WHITE if detected else (190, 190, 190)

    ring_r = int(round(radius + 5))
    cv2.circle(img, center, ring_r, color, 2, cv2.LINE_AA)

    # Flecha de orientación (desde el borde del robot hacia afuera).
    start = (int(round(px + fx * (radius * 0.85))), int(round(py + fy * (radius * 0.85))))
    end = (int(round(px + fx * (radius * 1.85))), int(round(py + fy * (radius * 1.85))))
    cv2.arrowedLine(img, start, end, OUTLINE, 5, cv2.LINE_AA, tipLength=0.32)
    cv2.arrowedLine(img, start, end, arrow_color, 3, cv2.LINE_AA, tipLength=0.32)

    if not detected:
        for angle in range(0, 360, 24):
            cv2.ellipse(img, center, (ring_r, ring_r), 0, angle, angle + 12, GRAY, 2, cv2.LINE_AA)


def render_overlay(
    frame: np.ndarray,
    *,
    calibration: Calibration | None,
    pose: dict[str, float] | None,
    detected: bool,
    zones: Sequence[dict[str, Any]],
    route: dict[str, Any] | None,
    route_is_active: bool,
    completed_lanes: int,
    target: tuple[float, float] | None,
    dock: tuple[float, float, float],
    robot_radius_m: float = 0.16,
    now: float = 0.0,
) -> np.ndarray:
    """Devuelve una copia del frame con el overlay dibujado."""
    img = frame.copy()
    if calibration is None:
        _label(img, "Sin calibracion", (16, 30), WHITE, 0.6, 1)
        return img

    for zone in zones:
        _draw_zone(img, zone, calibration)

    _draw_dock(img, dock, calibration, robot_radius_m)

    if route:
        _draw_route(
            img,
            route,
            calibration,
            is_active=bool(route_is_active),
            completed_lanes=int(completed_lanes),
            target=target,
            now=now,
        )

    if pose is not None:
        _draw_robot(img, pose, calibration, robot_radius_m, bool(detected))

    return img
