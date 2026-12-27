"""Utilidades geométricas 2D.

Sistema de coordenadas del piso (metros):
  - x crece hacia la derecha de la imagen/vista.
  - y crece hacia abajo.
  - yaw en grados: 0 => +X, 90 => +Y. Girar a la izquierda RESTA yaw.
"""

from __future__ import annotations

import math
from typing import Iterable, Sequence

Point = tuple[float, float]


def clamp(value: float, lo: float, hi: float) -> float:
    return lo if value < lo else hi if value > hi else value


def normalize_deg(angle: float) -> float:
    """Normaliza un ángulo a [-180, 180)."""
    return (float(angle) + 180.0) % 360.0 - 180.0


def wrap_deg(angle: float) -> float:
    """Diferencia angular mínima con signo en (-180, 180]."""
    return (float(angle) + 180.0) % 360.0 - 180.0


def angle_difference_deg(target: float, current: float) -> float:
    """Ángulo que falta para pasar de `current` a `target` (izquierda = negativo)."""
    return wrap_deg(float(target) - float(current))


def heading_deg(dx: float, dy: float) -> float:
    if abs(dx) < 1e-12 and abs(dy) < 1e-12:
        return 0.0
    return normalize_deg(math.degrees(math.atan2(dy, dx)))


def distance(a: Sequence[float], b: Sequence[float]) -> float:
    return math.hypot(float(a[0]) - float(b[0]), float(a[1]) - float(b[1]))


def move_point(x: float, y: float, yaw_deg: float, dist: float) -> Point:
    rad = math.radians(yaw_deg)
    return (x + math.cos(rad) * dist, y + math.sin(rad) * dist)


def polygon_area(points: Sequence[Sequence[float]]) -> float:
    """Área absoluta del polígono (fórmula del cordón)."""
    n = len(points)
    if n < 3:
        return 0.0
    total = 0.0
    for i in range(n):
        x1, y1 = float(points[i][0]), float(points[i][1])
        x2, y2 = float(points[(i + 1) % n][0]), float(points[(i + 1) % n][1])
        total += x1 * y2 - x2 * y1
    return abs(total) / 2.0


def point_in_polygon(x: float, y: float, points: Sequence[Sequence[float]]) -> bool:
    """Ray casting (incluye borde aproximado)."""
    inside = False
    n = len(points)
    if n < 3:
        return False
    j = n - 1
    for i in range(n):
        xi, yi = float(points[i][0]), float(points[i][1])
        xj, yj = float(points[j][0]), float(points[j][1])
        if ((yi > y) != (yj > y)) and (
            x < (xj - xi) * (y - yi) / ((yj - yi) or 1e-15) + xi
        ):
            inside = not inside
        j = i
    return inside


def polyline_lengths(points: Sequence[Sequence[float]]) -> tuple[list[float], float]:
    """Devuelve (distancias acumuladas por punto, longitud total)."""
    if not points:
        return [], 0.0
    cumulative = [0.0]
    for i in range(1, len(points)):
        cumulative.append(cumulative[-1] + distance(points[i - 1], points[i]))
    return cumulative, cumulative[-1]


def centroid(points: Iterable[Sequence[float]]) -> Point:
    pts = [(float(p[0]), float(p[1])) for p in points]
    if not pts:
        return (0.0, 0.0)
    return (sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts))
