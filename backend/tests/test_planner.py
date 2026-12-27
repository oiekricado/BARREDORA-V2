from __future__ import annotations

import pytest
from shapely.geometry import LineString, Point, Polygon

from app.planner import PlanningError, RoutePlanner

DEMO_ZONES = [
    {"id": "sala", "name": "Sala", "type": "clean", "color": "#ff8a3d", "points": [[0.65, 0.35], [2.35, 0.35], [2.35, 2.65], [0.65, 2.65]]},
    {"id": "comedor", "name": "Comedor", "type": "clean", "color": "#2dd4bf", "points": [[2.65, 0.45], [4.65, 0.45], [4.65, 1.75], [2.65, 1.75]]},
    {"id": "planta", "name": "Planta", "type": "avoid", "color": "#ef4444", "points": [[3.85, 2.0], [4.7, 2.0], [4.7, 2.75], [3.85, 2.75]]},
]


def test_demo_route_has_alternating_lanes_in_both_zones():
    planner = RoutePlanner(lane_spacing_m=0.32, wall_margin_m=0.26, robot_radius_m=0.16, avoid_margin_m=0.08)
    route = planner.plan(DEMO_ZONES, ["sala", "comedor"], (0.45, 1.5), 5.0, 3.0)
    assert route["stats"]["zones"] == 2
    assert route["stats"]["lanes"] == 7
    assert route["included_zone_ids"] == ["sala", "comedor"]
    assert route["skipped_zones"] == []
    assert route["stats"]["coverage_distance_m"] > 10.0
    assert route["stats"]["distance_m"] >= route["stats"]["coverage_distance_m"]
    assert len(route["cumulative_m"]) == len(route["waypoints"]) + 1
    assert route["cumulative_m"][-1] == pytest.approx(route["stats"]["distance_m"], abs=0.01)
    for wp in route["waypoints"]:
        assert 0.0 <= wp["x"] <= 5.0 and 0.0 <= wp["y"] <= 3.0
    # Las franjas de la sala son verticales (eje largo Y) y alternan sentido.
    sala = [s for s in route["lane_segments"] if s["zone_id"] == "sala"]
    assert len(sala) == 4
    for a, b in zip(sala, sala[1:]):
        assert abs(a["x1"] - a["x2"]) < 1e-6
        assert abs(b["x1"] - b["x2"]) < 1e-6
        assert (a["y2"] - a["y1"]) * (b["y2"] - b["y1"]) < 0  # sentidos opuestos
    # Las franjas del comedor son horizontales.
    comedor = [s for s in route["lane_segments"] if s["zone_id"] == "comedor"]
    assert len(comedor) == 3
    assert all(abs(s["y1"] - s["y2"]) < 1e-6 for s in comedor)
    # Las franjas nunca pisan la zona de evitación (con margen).
    avoid = Polygon(DEMO_ZONES[2]["points"]).buffer(0.16 + 0.08 + 0.01)
    for seg in route["lane_segments"]:
        line = LineString([(seg["x1"], seg["y1"]), (seg["x2"], seg["y2"])])
        assert not line.intersects(avoid)


def test_route_goes_around_avoid_zone_and_splits_lanes():
    zone = {"id": "z", "name": "Zona", "type": "clean", "points": [[0.3, 0.3], [3.7, 0.3], [3.7, 1.7], [0.3, 1.7]]}
    avoid = {"id": "a", "name": "Obstaculo", "type": "avoid", "points": [[1.75, 0.9], [2.25, 0.9], [2.25, 1.1], [1.75, 1.1]]}
    planner = RoutePlanner(lane_spacing_m=0.3, wall_margin_m=0.2, robot_radius_m=0.15, avoid_margin_m=0.05)
    route = planner.plan([zone, avoid], ["z"], (0.45, 1.0), 4.0, 2.0)
    buffer_m = 0.15 + 0.05
    obstacle = Polygon(avoid["points"]).buffer(buffer_m + 0.005)
    # Ningún waypoint (incluidos los de los conectores) entra en el obstáculo ampliado.
    for wp in route["waypoints"]:
        assert not obstacle.contains(Point(wp["x"], wp["y"]))
    # Las franjas horizontales centrales quedan partidas y los conectores rodean el obstáculo.
    assert any(len(c) > 2 for c in route["connectors"])
    assert route["stats"]["lanes"] >= 6
    assert route["stats"]["coverage_distance_m"] > 6.0


def test_planning_rejects_start_inside_avoid_buffer_or_outside_room():
    zone = {"id": "z", "name": "Zona", "type": "clean", "points": [[0.3, 0.3], [3.7, 0.3], [3.7, 1.7], [0.3, 1.7]]}
    avoid = {"id": "a", "name": "Obstaculo", "type": "avoid", "points": [[0.9, 0.8], [1.4, 0.8], [1.4, 1.2], [0.9, 1.2]]}
    planner = RoutePlanner(lane_spacing_m=0.3, wall_margin_m=0.2, robot_radius_m=0.15, avoid_margin_m=0.05)
    with pytest.raises(PlanningError, match="zona de evitación"):
        planner.plan([zone, avoid], ["z"], (1.1, 1.0), 4.0, 2.0)
    with pytest.raises(PlanningError, match="fuera del área"):
        planner.plan([zone], ["z"], (9.0, 1.0), 4.0, 2.0)


def test_planning_rejects_empty_or_fully_obstructed_zones():
    zone = {"id": "z", "name": "Zona", "type": "clean", "points": [[0.3, 0.3], [1.5, 0.3], [1.5, 1.5], [0.3, 1.5]]}
    avoid = {"id": "a", "name": "Obstaculo", "type": "avoid", "points": [[0.1, 0.1], [2.0, 0.1], [2.0, 2.0], [0.1, 2.0]]}
    planner = RoutePlanner(lane_spacing_m=0.3, wall_margin_m=0.2, robot_radius_m=0.15, avoid_margin_m=0.05)
    with pytest.raises(PlanningError):
        planner.plan([zone], [], (0.2, 0.2), 4.0, 2.0)
    with pytest.raises(PlanningError, match="No hay superficie limpiable"):
        planner.plan([zone, avoid], ["z"], (3.5, 1.5), 4.0, 2.0)
    with pytest.raises(PlanningError, match="no es una zona de limpieza"):
        planner.plan([zone, avoid], ["a"], (3.5, 1.5), 4.0, 2.0)


def test_concave_zone_produces_valid_route_without_crossing_outside():
    # Forma en L (cóncava).
    zone = {"id": "l", "name": "L", "type": "clean", "points": [[0.3, 0.3], [3.5, 0.3], [3.5, 0.95], [1.5, 0.95], [1.5, 1.7], [0.3, 1.7]]}
    planner = RoutePlanner(lane_spacing_m=0.3, wall_margin_m=0.2, robot_radius_m=0.15)
    route = planner.plan([zone], ["l"], (0.5, 1.4), 4.0, 2.0)
    inset = Polygon(zone["points"]).buffer(-0.2 - 1e-3)
    for seg in route["lane_segments"]:
        line = LineString([(seg["x1"], seg["y1"]), (seg["x2"], seg["y2"])])
        assert inset.buffer(0.02).covers(line)
    assert route["stats"]["lanes"] >= 3
