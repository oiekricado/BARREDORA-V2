from __future__ import annotations

import math
import time

import cv2
import numpy as np
import pytest

from app.calibration import (
    Calibration,
    calibration_from_payload,
    sim_calibration,
)
from app.simulation import SimWorld
from app.tracker import ArucoTracker, generate_marker_bitmap


def test_sim_calibration_roundtrip_and_homography():
    cal = sim_calibration()
    assert cal.width_m == 5.0 and cal.height_m == 3.0
    for floor in [(0.0, 0.0), (5.0, 0.0), (5.0, 3.0), (0.0, 3.0), (2.5, 1.5), (1.2, 2.7)]:
        px = cal.floor_to_pixel(*floor)
        back = cal.pixel_to_floor(*px)
        assert back == pytest.approx(floor, abs=1e-6)
    # Esquinas exactas
    assert cal.floor_to_pixel(0.0, 0.0) == pytest.approx(cal.corner_pixels[0], abs=1e-6)
    assert cal.floor_to_pixel(5.0, 3.0) == pytest.approx(cal.corner_pixels[2], abs=1e-6)


def test_calibration_rejects_bad_input():
    with pytest.raises(ValueError):
        Calibration(
            corner_pixels=((0, 0), (10, 0), (10, 10)),  # type: ignore[arg-type]
            width_m=2,
            height_m=2,
            frame_width=100,
            frame_height=100,
        )
    # Orden incorrecto (zigzag)
    with pytest.raises(ValueError):
        calibration_from_payload(
            {
                "corner_pixels": [[10, 10], [90, 10], [10, 80], [90, 80]],
                "width_m": 2,
                "height_m": 2,
                "frame_width": 100,
                "frame_height": 100,
            }
        )
    with pytest.raises(ValueError):
        calibration_from_payload(
            {
                "corner_pixels": [[10, 10], [90, 10], [90, 80], [10, 80]],
                "width_m": 0,
                "height_m": 2,
                "frame_width": 100,
                "frame_height": 100,
            }
        )


def test_calibration_scaled_to_preserves_floor_mapping():
    cal = sim_calibration()
    scaled = cal.scaled_to(1920, 1080)
    assert scaled.corner_pixels[2] == pytest.approx((1780.0, 992.0))
    assert scaled.pixel_to_floor(1780.0, 992.0) == pytest.approx((5.0, 3.0), abs=1e-6)


def test_tracker_detects_simulated_robot_pose_and_heading():
    sim = SimWorld(marker_id=0)
    cal = sim_calibration()
    tracker = ArucoTracker(marker_id=0, smoothing_alpha=1.0, min_marker_px=10)
    now = time.monotonic()
    frame = sim.render(now)
    assert frame.shape == (540, 960, 3)
    result = tracker.detect(frame, cal, now)
    assert result.detected is True
    assert result.pose is not None
    assert result.pose.x == pytest.approx(0.45, abs=0.03)
    assert result.pose.y == pytest.approx(1.5, abs=0.03)
    assert abs(result.pose.yaw_deg) < 3.0
    assert result.marker_px and result.marker_px > 20

    # Avanzar y girar a la izquierda: la pose debe reflejarlo.
    sim.command("forward", now + 0.01)
    f2 = sim.render(now + 0.5)
    r2 = tracker.detect(f2, cal, now + 0.5)
    assert r2.detected and r2.pose is not None
    assert r2.pose.x > 0.55

    sim.command("turn_left", now + 0.6)
    f3 = sim.render(now + 1.1)
    r3 = tracker.detect(f3, cal, now + 1.1)
    assert r3.detected and r3.pose is not None
    assert r3.pose.yaw_deg < -10.0


def test_tracker_ignores_other_marker_ids_and_lost_frames():
    sim = SimWorld(marker_id=0)
    cal = sim_calibration()
    tracker = ArucoTracker(marker_id=3, smoothing_alpha=1.0, min_marker_px=10, reset_after_seconds=0.2)
    now = time.monotonic()
    res = tracker.detect(sim.render(now), cal, now)
    assert res.detected is False and res.pose is None

    blank = np.full((540, 960, 3), 240, dtype=np.uint8)
    tracker0 = ArucoTracker(
        marker_id=0, smoothing_alpha=1.0, min_marker_px=10, reset_after_seconds=0.2, hold_seconds=0.0
    )
    assert tracker0.detect(sim.render(now), cal, now).detected
    stale = tracker0.detect(blank, cal, now + 0.1)
    assert stale.detected is False and stale.pose is not None
    gone = tracker0.detect(blank, cal, now + 0.4)
    assert gone.detected is False and gone.pose is None


def test_tracker_holds_pose_briefly_to_avoid_flicker():
    sim = SimWorld(marker_id=0)
    cal = sim_calibration()
    blank = np.full((540, 960, 3), 240, dtype=np.uint8)
    tracker = ArucoTracker(marker_id=0, smoothing_alpha=1.0, min_marker_px=10, hold_seconds=0.6)
    now = time.monotonic()
    first = tracker.detect(sim.render(now), cal, now)
    assert first.detected and first.pose is not None
    # Un fallo aislado mantiene "detectado" con la última pose (sin parpadeo).
    held = tracker.detect(blank, cal, now + 0.2)
    assert held.detected is True and held.method == "hold"
    assert held.pose is not None and first.pose is not None
    assert (held.pose.x, held.pose.y, held.pose.yaw_deg) == pytest.approx(
        (first.pose.x, first.pose.y, first.pose.yaw_deg)
    )
    assert held.age_s == pytest.approx(0.2, abs=0.05)
    # Pasado el margen de gracia ya se informa como pérdida real.
    lost = tracker.detect(blank, cal, now + 0.7)
    assert lost.detected is False and lost.pose is not None


def test_tracker_predicts_pose_during_brief_loss_when_moving_fast():
    sim = SimWorld(marker_id=0, forward_step=0.20, step_duration_s=0.2)
    cal = sim_calibration()
    tracker = ArucoTracker(marker_id=0, smoothing_alpha=1.0, min_marker_px=10, hold_seconds=0.6)
    now = time.monotonic()
    first = tracker.detect(sim.render(now), cal, now)
    assert first.detected and first.pose is not None
    sim.command("forward", now + 0.01)
    moving = tracker.detect(sim.render(now + 0.11), cal, now + 0.11)
    assert moving.detected and moving.pose is not None
    blank = np.full((540, 960, 3), 240, dtype=np.uint8)
    held = tracker.detect(blank, cal, now + 0.21)
    assert held.detected and held.method == "hold" and held.pose is not None
    # Se extrapola el movimiento (~0.9 m/s durante 0.1 s) en vez de congelar la pose.
    assert held.pose.x > moving.pose.x + 0.05
    assert held.pose.y == pytest.approx(moving.pose.y, abs=0.02)
    assert tracker._vx > 0.7


def test_tracker_min_px_hysteresis_after_recent_detection():
    sim = SimWorld(marker_id=0)
    cal = sim_calibration()
    tracker = ArucoTracker(marker_id=0, smoothing_alpha=1.0, min_marker_px=12)
    now = time.monotonic()
    assert tracker._effective_min_px(now) == pytest.approx(12.0)
    assert tracker.detect(sim.render(now), cal, now).detected
    assert tracker._effective_min_px(now + 0.5) == pytest.approx(9.0)
    assert tracker._effective_min_px(now + 2.0) == pytest.approx(12.0)


def test_tracker_detects_small_distant_marker():
    """Un marcador de ~14 px (barredora lejos) debe seguir detectándose."""
    sim = SimWorld(marker_id=0)
    cal = sim_calibration()
    frame = sim.render(time.monotonic())
    small = cv2.resize(frame, (432, 243), interpolation=cv2.INTER_AREA)
    small_cal = cal.scaled_to(432, 243)
    tracker = ArucoTracker(marker_id=0, smoothing_alpha=1.0, min_marker_px=12)
    result = tracker.detect(small, small_cal, time.monotonic())
    assert result.detected is True and result.pose is not None
    assert result.marker_px and 10.0 < result.marker_px < 20.0
    assert result.pose.x == pytest.approx(0.45, abs=0.04)
    assert result.pose.y == pytest.approx(1.5, abs=0.04)
    # Si el mínimo configurado es mayor que el tamaño real, se descarta.
    strict = ArucoTracker(marker_id=0, smoothing_alpha=1.0, min_marker_px=25)
    assert strict.detect(small, small_cal, time.monotonic()).detected is False


def test_tracker_lost_marker_avoids_full_frame_upscale(monkeypatch):
    """Sin marcador no se reescala el frame completo (evita caídas de FPS)."""
    import app.tracker as tracker_module

    calls: list[tuple[int, ...]] = []
    real_resize = cv2.resize

    def counting_resize(src, dsize, *args, **kwargs):
        calls.append(tuple(src.shape[:2]))
        return real_resize(src, dsize, *args, **kwargs)

    monkeypatch.setattr(tracker_module.cv2, "resize", counting_resize)
    sim = SimWorld(marker_id=0)
    cal = sim_calibration()
    blank = np.full((720, 1280, 3), 32, dtype=np.uint8)
    big_cal = cal.scaled_to(1280, 720)
    tracker = ArucoTracker(marker_id=0, smoothing_alpha=1.0, min_marker_px=12, hold_seconds=0.0)
    # Nunca se ha visto el marcador: no hay ROI que buscar ni reescalado masivo.
    assert tracker.detect(blank, big_cal, time.monotonic()).detected is False
    assert calls == []
    # Tras una detección sí se permite el ROI 2x pequeño para reenganchar.
    frame = cv2.resize(sim.render(time.monotonic()), (1280, 720), interpolation=cv2.INTER_LINEAR)
    assert tracker.detect(frame, big_cal, time.monotonic()).detected is True
    calls.clear()
    assert tracker.detect(blank, big_cal, time.monotonic()).detected is False
    assert calls and all(shape[0] < 720 and shape[1] < 1280 for shape in calls)


def test_marker_bitmap_is_black_and_white_square():
    img = generate_marker_bitmap(7, 120)
    assert img.shape == (120, 120)
    assert set(np.unique(img)).issubset({0, 255})
    # El borde del marcador es negro.
    assert img[0, 0] == 0 and img[-1, -1] == 0
