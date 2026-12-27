"""Planificador de rutas de cobertura por zonas.

Genera un recorrido tipo boustrofedón (franjas paralelas alternadas) dentro de
cada zona de limpieza, respetando las zonas de evitación y conectando todo con
A* sobre una rejilla de ocupación. El resultado es una lista de waypoints en
metros que el controlador sigue con realimentación visual (ArUco).
"""

from __future__ import annotations

import heapq
import math
from dataclasses import dataclass
from typing import Any, Callable, Iterable, Sequence

from shapely import make_valid
from shapely.affinity import rotate
from shapely.geometry import LineString, MultiPolygon, Point, Polygon, box
from shapely.ops import unary_union
from shapely.prepared import prep

from .geometry import distance, polyline_lengths


class PlanningError(ValueError):
    """Error de planificación con mensaje apto para el usuario."""


@dataclass
class _Lane:
    index: int
    segments: list[dict[str, Any]]


def _polygon_parts(geom: Any) -> list[Polygon]:
    if geom is None or geom.is_empty:
        return []
    if geom.geom_type == "Polygon":
        return [geom]
    if geom.geom_type in ("MultiPolygon", "GeometryCollection"):
        parts: list[Polygon] = []
        for sub in geom.geoms:
            parts.extend(_polygon_parts(sub))
        return parts
    return []


def _line_parts(geom: Any) -> list[LineString]:
    if geom is None or geom.is_empty:
        return []
    if geom.geom_type == "LineString":
        return [geom] if geom.length > 0 else []
    if geom.geom_type in ("MultiLineString", "GeometryCollection"):
        parts: list[LineString] = []
        for sub in geom.geoms:
            parts.extend(_line_parts(sub))
        return parts
    return []


def _clean_polygon(points: Sequence[Sequence[float]]) -> Polygon | None:
    try:
        poly = Polygon([(float(p[0]), float(p[1])) for p in points])
        if not poly.is_valid:
            poly = make_valid(poly)
        parts = _polygon_parts(poly)
        if not parts:
            return None
        parts.sort(key=lambda p: p.area, reverse=True)
        return parts[0].buffer(0)
    except Exception:
        return None


class RoutePlanner:
    def __init__(
        self,
        *,
        lane_spacing_m: float = 0.32,
        wall_margin_m: float = 0.26,
        robot_radius_m: float = 0.16,
        avoid_margin_m: float = 0.08,
        min_segment_m: float = 0.08,
    ) -> None:
        self.lane_spacing_m = max(0.08, float(lane_spacing_m))
        self.wall_margin_m = max(0.0, float(wall_margin_m))
        self.robot_radius_m = max(0.03, float(robot_radius_m))
        self.avoid_margin_m = max(0.0, float(avoid_margin_m))
        self.min_segment_m = max(0.03, float(min_segment_m))

    # ------------------------------------------------------------------ público
    def plan(
        self,
        zones: Sequence[dict[str, Any]],
        zone_ids: Sequence[str],
        start: tuple[float, float],
        room_width: float,
        room_height: float,
    ) -> dict[str, Any]:
        room_w = float(room_width)
        room_h = float(room_height)
        if room_w <= 0.2 or room_h <= 0.2:
            raise PlanningError("Las dimensiones del área calibrada no son válidas.")
        requested = [str(z) for z in zone_ids]
        if not requested:
            raise PlanningError("Selecciona al menos una zona de limpieza.")

        zones_by_id = {str(z["id"]): z for z in zones}
        clean_zones: list[dict[str, Any]] = []
        for zid in requested:
            zone = zones_by_id.get(zid)
            if zone is None:
                raise PlanningError(f"La zona {zid!r} ya no existe.")
            if zone.get("type") != "clean":
                raise PlanningError(f"La zona {zone.get('name', zid)!r} no es una zona de limpieza.")
            if zone not in clean_zones:
                clean_zones.append(zone)
        if not clean_zones:
            raise PlanningError("Selecciona al menos una zona de limpieza válida.")

        room_box = box(0.0, 0.0, room_w, room_h)
        obstacles: list[Polygon] = []
        for zone in zones:
            if zone.get("type") != "avoid":
                continue
            poly = _clean_polygon(zone.get("points", []))
            if poly is None:
                continue
            buffered = poly.buffer(self.robot_radius_m + self.avoid_margin_m, join_style=1)
            if not buffered.is_empty:
                obstacles.append(buffered)
        obstacle_union = unary_union(obstacles) if obstacles else Polygon()
        allowed = room_box.difference(obstacle_union) if not obstacle_union.is_empty else room_box
        if allowed.is_empty:
            raise PlanningError("Las zonas de evitación bloquean toda el área de trabajo.")

        start_pt = (float(start[0]), float(start[1]))
        if not room_box.covers(Point(start_pt)):
            raise PlanningError(
                "La barredora está fuera del área calibrada. Revisa la calibración o su posición."
            )
        if (not obstacle_union.is_empty) and obstacle_union.contains(Point(start_pt)):
            raise PlanningError(
                "La barredora está dentro de una zona de evitación o demasiado cerca de ella. "
                "Muévela a una zona libre antes de planificar."
            )
        if not allowed.covers(Point(start_pt)):
            raise PlanningError("La barredora no está en una zona libre del área de trabajo.")

        # ---------------------------------------------------- geometría por zona
        zone_infos: dict[str, dict[str, Any]] = {}
        skipped: list[dict[str, str]] = []
        for zone in clean_zones:
            zid = str(zone["id"])
            name = str(zone.get("name", zid))
            poly = _clean_polygon(zone.get("points", []))
            if poly is None:
                skipped.append({"id": zid, "name": name, "reason": "Polígono no válido"})
                continue
            cleanable = poly.intersection(room_box)
            if not obstacle_union.is_empty:
                cleanable = cleanable.difference(obstacle_union)
            if self.wall_margin_m > 0:
                cleanable = cleanable.buffer(-self.wall_margin_m, join_style=1)
            parts = [p for p in _polygon_parts(cleanable) if p.area >= 0.04]
            if not parts:
                skipped.append(
                    {
                        "id": zid,
                        "name": name,
                        "reason": "No queda superficie limpiable con los márgenes actuales",
                    }
                )
                continue
            geometry = MultiPolygon(parts) if len(parts) > 1 else parts[0]
            angle = self._lane_angle(geometry)
            lanes = self._build_lanes(geometry, angle)
            if not lanes or not any(lane.segments for lane in lanes):
                skipped.append(
                    {"id": zid, "name": name, "reason": "La zona es demasiado estrecha para trazar franjas"}
                )
                continue
            zone_infos[zid] = {
                "id": zid,
                "name": name,
                "color": zone.get("color", "#ff8a3d"),
                "geometry": geometry,
                "lanes": lanes,
                "area_m2": float(sum(p.area for p in parts)),
            }

        if not zone_infos:
            reasons = "; ".join(f"{s['name']}: {s['reason']}" for s in skipped)
            raise PlanningError(
                "No hay superficie limpiable en las zonas seleccionadas. "
                "Amplía las zonas, reduce el margen de pared o revisa las zonas de evitación."
                + (f" ({reasons})" if reasons else "")
            )

        # --------------------------------------------------- corredores / A*
        corridor_raw = allowed.buffer(-0.004)
        corridor = corridor_raw if not corridor_raw.is_empty else allowed
        prepared_corridor = prep(corridor)
        grid = _Grid(corridor, prepared_corridor, room_w, room_h)

        def line_ok(a: tuple[float, float], b: tuple[float, float]) -> bool:
            if distance(a, b) < 1e-9:
                return True
            try:
                return bool(prepared_corridor.covers(LineString([a, b])))
            except Exception:
                return False

        def nearest_point_in_safe(point: tuple[float, float]) -> tuple[float, float]:
            if prepared_corridor.covers(Point(point)):
                return point
            try:
                from shapely.ops import nearest_points

                np_on_safe = nearest_points(corridor, Point(point))[0]
                return (float(np_on_safe.x), float(np_on_safe.y))
            except Exception:
                return point

        def connector(a: tuple[float, float], b: tuple[float, float]) -> list[tuple[float, float]]:
            if distance(a, b) < 1e-6:
                return []
            a2 = nearest_point_in_safe(a)
            b2 = nearest_point_in_safe(b)
            if line_ok(a2, b2):
                return [a, b]
            cells = grid.astar(a2, b2)
            centers = grid.cells_to_points(cells)
            raw = [a] + centers + [b]
            smoothed = grid.smooth(raw, line_ok)
            # Eliminar duplicados consecutivos.
            cleaned: list[tuple[float, float]] = []
            for pt in smoothed:
                if not cleaned or distance(cleaned[-1], pt) > 1e-5:
                    cleaned.append(pt)
            if len(cleaned) == 1:
                cleaned.append(b)
            return cleaned

        # ----------------------------------------------------- ensamblar ruta
        remaining = dict(zone_infos)
        current = start_pt
        all_lane_segments: list[dict[str, Any]] = []
        all_connectors: list[list[dict[str, float]]] = []
        waypoints: list[dict[str, Any]] = []
        included_zone_ids: list[str] = []
        lanes_count = 0

        while remaining:
            # Elegir la siguiente zona cuya entrada esté más cerca.
            best_id: str | None = None
            best_dist = float("inf")
            best_reverse = False
            for zid, info in remaining.items():
                lanes: list[_Lane] = [lane for lane in info["lanes"] if lane.segments]
                if not lanes:
                    continue
                first_start = lanes[0].segments[0]["p1"]
                last_start = lanes[-1].segments[0]["p1"]
                d_first = distance(current, first_start)
                d_last = distance(current, last_start)
                if d_first <= d_last:
                    candidate_dist, reverse = d_first, False
                else:
                    candidate_dist, reverse = d_last, True
                if candidate_dist < best_dist:
                    best_dist = candidate_dist
                    best_id = zid
                    best_reverse = reverse

            if best_id is None:
                break
            info = remaining.pop(best_id)
            lanes = [lane for lane in info["lanes"] if lane.segments]
            if best_reverse:
                lanes = list(reversed(lanes))
            included_zone_ids.append(best_id)

            for lane in lanes:
                for seg in lane.segments:
                    seg_start = seg["p1"]
                    seg_end = seg["p2"]
                    conn = connector(current, seg_start)
                    if len(conn) > 1:
                        all_connectors.append([{"x": round(px, 4), "y": round(py, 4)} for px, py in conn])
                        for px, py in conn[1:]:
                            waypoints.append({"x": round(px, 4), "y": round(py, 4), "kind": "travel"})
                    all_lane_segments.append(
                        {
                            "x1": round(seg_start[0], 4),
                            "y1": round(seg_start[1], 4),
                            "x2": round(seg_end[0], 4),
                            "y2": round(seg_end[1], 4),
                            "zone_id": best_id,
                            "lane": lane.index,
                            "length_m": round(float(seg["length"]), 4),
                        }
                    )
                    lanes_count += 1
                    waypoints.append({"x": round(seg_end[0], 4), "y": round(seg_end[1], 4), "kind": "lane"})
                    current = seg_end

        if not all_lane_segments:
            raise PlanningError("No se pudo generar ninguna franja de limpieza.")

        # Eliminar waypoints duplicados consecutivos (conservando 'lane' si aplica).
        deduped: list[dict[str, Any]] = []
        prev: tuple[float, float] | None = start_pt
        for wp in waypoints:
            p = (wp["x"], wp["y"])
            if prev is not None and distance(prev, p) < 1e-4:
                if wp["kind"] == "lane" and deduped:
                    deduped[-1]["kind"] = "lane"
                continue
            deduped.append(wp)
            prev = p
        waypoints = deduped

        cumulative, total = polyline_lengths([start_pt] + [(w["x"], w["y"]) for w in waypoints])
        coverage_distance = sum(seg["length_m"] for seg in all_lane_segments)
        coverage_distance = min(coverage_distance, total) if total > 0 else coverage_distance
        travel_distance = max(0.0, total - coverage_distance)
        estimated_seconds = total / 0.20 + lanes_count * 1.2 + 1.2

        return {
            "zone_ids": [str(z["id"]) for z in clean_zones],
            "included_zone_ids": included_zone_ids,
            "zones": [
                {
                    "id": info["id"],
                    "name": info["name"],
                    "color": info["color"],
                    "area_m2": round(info["area_m2"], 3),
                }
                for info in zone_infos.values()
            ],
            "skipped_zones": skipped,
            "start": {"x": round(start_pt[0], 4), "y": round(start_pt[1], 4)},
            "floor": {"width_m": room_w, "height_m": room_h},
            "waypoints": waypoints,
            "cumulative_m": [round(v, 4) for v in cumulative],
            "lane_segments": all_lane_segments,
            "connectors": all_connectors,
            "stats": {
                "distance_m": round(total, 3),
                "coverage_distance_m": round(coverage_distance, 3),
                "travel_distance_m": round(travel_distance, 3),
                "lanes": lanes_count,
                "zones": len(included_zone_ids),
                "estimated_seconds": int(round(estimated_seconds)),
                "area_m2": round(sum(info["area_m2"] for info in zone_infos.values()), 3),
            },
        }

    # -------------------------------------------------------------- franjas
    def _lane_angle(self, geometry: Any) -> float:
        parts = _polygon_parts(geometry)
        target = max(parts, key=lambda p: p.area) if parts else geometry
        try:
            rect = target.minimum_rotated_rectangle
            coords = list(rect.exterior.coords)
        except Exception:
            return 0.0
        if len(coords) < 4:
            return 0.0
        best_len = -1.0
        best_angle = 0.0
        for i in range(len(coords) - 1):
            x1, y1 = coords[i]
            x2, y2 = coords[i + 1]
            dx, dy = x2 - x1, y2 - y1
            length = math.hypot(dx, dy)
            if length > best_len:
                best_len = length
                best_angle = math.atan2(dy, dx)
        # Las franjas no tienen sentido de avance: normalizamos a [-90°, 90°).
        while best_angle >= math.pi / 2:
            best_angle -= math.pi
        while best_angle < -math.pi / 2:
            best_angle += math.pi
        return best_angle

    def _build_lanes(self, geometry: Any, angle: float) -> list[_Lane]:
        angle_deg = math.degrees(angle)
        rotated = rotate(geometry, -angle_deg, origin=(0.0, 0.0))
        minx, miny, maxx, maxy = rotated.bounds
        span = maxy - miny
        if span <= 1e-6:
            return []
        n = max(1, int(math.ceil(span / self.lane_spacing_m - 1e-9)))
        step = span / n
        dir_x, dir_y = math.cos(angle), math.sin(angle)

        lanes: list[_Lane] = []
        for i in range(n):
            y = miny + step * (i + 0.5)
            scan = LineString([(minx - 1.0, y), (maxx + 1.0, y)])
            intersection = rotated.intersection(scan)
            pieces: list[tuple[float, float, tuple[float, float], tuple[float, float]]] = []
            for line in _line_parts(intersection):
                if line.length < self.min_segment_m:
                    continue
                c0 = line.coords[0]
                c1 = line.coords[-1]
                a_rot = (float(c0[0]), float(c0[1]))
                b_rot = (float(c1[0]), float(c1[1]))
                a_world = rotate(Point(a_rot), angle_deg, origin=(0.0, 0.0))
                b_world = rotate(Point(b_rot), angle_deg, origin=(0.0, 0.0))
                pa = (float(a_world.x), float(a_world.y))
                pb = (float(b_world.x), float(b_world.y))
                proj_a = pa[0] * dir_x + pa[1] * dir_y
                proj_b = pb[0] * dir_x + pb[1] * dir_y
                if proj_a <= proj_b:
                    low, high = pa, pb
                    low_proj, high_proj = proj_a, proj_b
                else:
                    low, high = pb, pa
                    low_proj, high_proj = proj_b, proj_a
                pieces.append((low_proj, high_proj, low, high))

            if not pieces:
                continue
            # Franjas pares avanzan en +dirección; impares en sentido contrario.
            forward = i % 2 == 0
            pieces.sort(
                key=lambda item: item[2][0] * dir_x + item[2][1] * dir_y,
                reverse=not forward,
            )
            segments: list[dict[str, Any]] = []
            for _low_proj, _high_proj, low, high in pieces:
                if forward:
                    p1, p2 = low, high
                else:
                    p1, p2 = high, low
                segments.append(
                    {
                        "p1": (round(p1[0], 4), round(p1[1], 4)),
                        "p2": (round(p2[0], 4), round(p2[1], 4)),
                        "length": distance(p1, p2),
                    }
                )
            if segments:
                lanes.append(_Lane(index=i, segments=segments))
        return lanes


class _Grid:
    """Rejilla de ocupación + A* octal + suavizado por línea de visión."""

    def __init__(self, corridor: Any, prepared: Any, room_w: float, room_h: float, resolution: float | None = None) -> None:
        self.corridor = corridor
        self.prepared = prepared
        self.res = float(resolution or max(0.05, min(0.08, min(room_w, room_h) / 50.0)))
        self.nx = max(2, int(math.ceil(room_w / self.res)))
        self.ny = max(2, int(math.ceil(room_h / self.res)))
        self._free: dict[tuple[int, int], bool] = {}

    def center(self, cell: tuple[int, int]) -> tuple[float, float]:
        return ((cell[0] + 0.5) * self.res, (cell[1] + 0.5) * self.res)

    def is_free(self, cell: tuple[int, int]) -> bool:
        if not (0 <= cell[0] < self.nx and 0 <= cell[1] < self.ny):
            return False
        cached = self._free.get(cell)
        if cached is None:
            cached = bool(self.prepared.contains(Point(self.center(cell))))
            self._free[cell] = cached
        return cached

    def _cell_of(self, point: tuple[float, float]) -> tuple[int, int]:
        return (
            min(self.nx - 1, max(0, int(point[0] / self.res))),
            min(self.ny - 1, max(0, int(point[1] / self.res))),
        )

    def nearest_free(self, point: tuple[float, float]) -> tuple[int, int] | None:
        base = self._cell_of(point)
        if self.is_free(base):
            return base
        best: tuple[float, tuple[int, int]] | None = None
        max_radius = max(self.nx, self.ny)
        for radius in range(1, max_radius + 1):
            cx, cy = base
            for dx in range(-radius, radius + 1):
                for dy in range(-radius, radius + 1):
                    if max(abs(dx), abs(dy)) != radius:
                        continue
                    cell = (cx + dx, cy + dy)
                    if self.is_free(cell):
                        d = distance(self.center(cell), point)
                        if best is None or d < best[0]:
                            best = (d, cell)
            if best is not None:
                return best[1]
        return None

    def astar(self, start_pt: tuple[float, float], goal_pt: tuple[float, float]) -> list[tuple[int, int]]:
        start = self.nearest_free(start_pt)
        goal = self.nearest_free(goal_pt)
        if start is None or goal is None:
            raise PlanningError("No hay una ruta libre entre la posición actual y la zona de limpieza.")
        if start == goal:
            return [start]

        def heuristic(cell: tuple[int, int]) -> float:
            dx = abs(cell[0] - goal[0])
            dy = abs(cell[1] - goal[1])
            return (dx + dy) + (math.sqrt(2.0) - 2.0) * min(dx, dy)

        neighbors = (
            (1, 0, 1.0),
            (-1, 0, 1.0),
            (0, 1, 1.0),
            (0, -1, 1.0),
            (1, 1, math.sqrt(2.0)),
            (1, -1, math.sqrt(2.0)),
            (-1, 1, math.sqrt(2.0)),
            (-1, -1, math.sqrt(2.0)),
        )
        open_heap: list[tuple[float, int, tuple[int, int]]] = [(heuristic(start), 0, start)]
        counter = 1
        came_from: dict[tuple[int, int], tuple[int, int]] = {}
        g_score: dict[tuple[int, int], float] = {start: 0.0}
        closed: set[tuple[int, int]] = set()

        while open_heap:
            _f, _c, current = heapq.heappop(open_heap)
            if current in closed:
                continue
            if current == goal:
                path = [current]
                while current in came_from:
                    current = came_from[current]
                    path.append(current)
                path.reverse()
                return path
            closed.add(current)
            cx, cy = current
            for dx, dy, cost in neighbors:
                nxt = (cx + dx, cy + dy)
                if nxt in closed or not self.is_free(nxt):
                    continue
                if dx != 0 and dy != 0:
                    # Evitar cortar esquinas en diagonal.
                    if not self.is_free((cx + dx, cy)) or not self.is_free((cx, cy + dy)):
                        continue
                tentative = g_score[current] + cost
                if tentative < g_score.get(nxt, float("inf")) - 1e-12:
                    came_from[nxt] = current
                    g_score[nxt] = tentative
                    counter += 1
                    heapq.heappush(open_heap, (tentative + heuristic(nxt), counter, nxt))

        raise PlanningError("No se encontró una ruta libre hasta la zona de limpieza seleccionada.")

    def cells_to_points(self, cells: Iterable[tuple[int, int]]) -> list[tuple[float, float]]:
        return [self.center(cell) for cell in cells]

    def smooth(
        self,
        points: list[tuple[float, float]],
        line_ok: Callable[[tuple[float, float], tuple[float, float]], bool],
    ) -> list[tuple[float, float]]:
        if len(points) <= 2:
            return list(points)
        out: list[tuple[float, float]] = [points[0]]
        i = 0
        n = len(points)
        while i < n - 1:
            j = n - 1
            chosen = i + 1
            # Si el primer punto está fuera del corredor seguro, no se puede saltar
            # directamente al final; se prueba desde el siguiente nodo.
            while j > i + 1:
                if line_ok(points[i], points[j]):
                    chosen = j
                    break
                j -= 1
            out.append(points[chosen])
            i = chosen
        return out
