from __future__ import annotations

import sys
import time
from dataclasses import replace
from pathlib import Path

import pytest

# Permite ejecutar `pytest` desde backend/ o desde la raíz.
BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.config import EnvConfig  # noqa: E402
from app.controller import Controller  # noqa: E402


def make_env(tmp_path: Path, **overrides) -> EnvConfig:
    base = EnvConfig(
        data_dir=tmp_path / "data",
        web_dir=tmp_path / "web",
        app_password="",
        session_secret="test-secret",
        camera_width=640,
        camera_height=360,
        default_timezone="America/Mexico_City",
        log_level="WARNING",
    )
    return replace(base, **overrides) if overrides else base


@pytest.fixture
def env(tmp_path: Path) -> EnvConfig:
    return make_env(tmp_path)


@pytest.fixture
def controller(env: EnvConfig):
    ctrl = Controller(env)
    ctrl.start()
    try:
        yield ctrl
    finally:
        ctrl.stop()


def wait_until(predicate, timeout: float = 5.0, interval: float = 0.05) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return bool(predicate())


def fast_sim_settings() -> dict:
    return {
        "sim_step_duration_s": 0.05,
        "sim_turn_step_deg": 25,
        "sim_forward_step_m": 0.22,
        "command_cooldown_s": 0.01,
        "heading_tolerance_deg": 12,
        "waypoint_tolerance_m": 0.16,
    }
