"""Controlador central: cámara, ArUco, planificador, misiones, horarios y estado."""

from __future__ import annotations

import copy
import json
import logging
import os
import re
import threading
import time
import uuid
from collections import deque
from datetime import datetime, time as dt_time, timedelta, timezone
from typing import Any, Callable
from zoneinfo import ZoneInfo

import cv2
from pydantic import ValidationError
from shapely.geometry import Polygon

from . import __version__
from .adapters import AdapterError, CommandGateway, CommandResult, build_adapter
from .alerts import EvolutionNotifier, format_pause_alert, format_test_alert
from .auto_mission import AutoGuardMission, DIRECT_MODES
from .calibration import (
    SIM_FRAME_HEIGHT,
    SIM_FRAME_WIDTH,
    Calibration,
    calibration_from_payload,
    sim_calibration,
    utc_now_iso,
)
from .camera import CameraStream, camera_kind, camera_label, normalize_camera_source
from .config import EnvConfig, IR_ACTIONS, Settings, initial_settings
from .db import Database
from .errors import ConflictError, NotFoundError
from .geometry import normalize_deg
from .mission import MissionEngine
from .overlay import render_overlay
from .planner import PlanningError, RoutePlanner
from .simulation import SimWorld
from .tracker import ArucoTracker, Pose

log = logging.getLogger(__name__)

ZONE_COLORS = ("#ff8a3d", "#2dd4bf", "#60a5fa", "#f472b6", "#facc15", "#a78bfa", "#fb7185", "#34d399")
AVOID_COLOR = "#ef4444"
_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,40}$")
_HEX_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
_TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")

DEMO_ZONES: list[dict[str, Any]] = [
    {
        "id": "sala",
        "name": "Sala",
        "type": "clean",
        "color": "#ff8a3d",
        "points": [[0.65, 0.35], [2.35, 0.35], [2.35, 2.65], [0.65, 2.65]],
    },
    {
        "id": "comedor",
        "name": "Comedor",
        "type": "clean",
        "color": "#2dd4bf",
        "points": [[2.65, 0.45], [4.65, 0.45], [4.65, 1.75], [2.65, 1.75]],
    },
    {
        "id": "planta",
        "name": "Planta",
        "type": "avoid",
        "color": AVOID_COLOR,
        "points": [[3.85, 2.0], [4.7, 2.0], [4.7, 2.75], [3.85, 2.75]],
    },
]


def _next_schedule_occurrence(sched: dict[str, Any], now_local: datetime, tz: ZoneInfo) -> datetime | None:
    """Próxima fecha/hora local en la que debe ejecutarse un horario (hasta 8 días)."""
    if not sched.get("enabled") or not sched.get("days"):
        return None
    try:
        hh, mm = (int(part) for part in str(sched.get("time", "")).split(":"))
    except (TypeError, ValueError):
        return None
    for offset in range(0, 8):
        day = (now_local + timedelta(days=offset)).date()
        if day.weekday() not in sched["days"]:
            continue
        candidate = datetime.combine(day, dt_time(hh, mm), tzinfo=tz)
        if candidate > now_local:
            return candidate
    return None


class Controller:
    def __init__(self, env: EnvConfig) -> None:
        self.env = env
        try:
            cv2.setNumThreads(max(1, int(os.environ.get("CV2_NUM_THREADS", "1"))))
        except (TypeError, ValueError):
            cv2.setNumThreads(1)
        self._lock = threading.RLock()
        self._lifecycle_lock = threading.RLock()
        self._start_lock = threading.Lock()
        self._frame_cond = threading.Condition()
        self._schedule_attempts: dict[int, str] = {}
        self._scheduler_stop = threading.Event()
        self._loop_stop: threading.Event | None = None
        self._loop_thread: threading.Thread | None = None
        self._scheduler_thread: threading.Thread | None = None
        self._closing = False
        self._reconfiguring = False
        self._stream_id = 0
        self._frame_seq = 0
        self._frame_time: float | None = None
        self._last_raw_frame: Any = None
        self._last_overlay_frame: Any = None
        self._overlay_frame_seq = 0
        self._jpeg_cache: dict[str, tuple[int, bytes]] = {}
        self._encode_lock = threading.Lock()
        # Ahorro de energía / hibernación
        self._wake_event = threading.Event()
        self._stream_clients = 0
        self._power_sleeping = False
        self._wake_requested = False
        self._wake_reason: str | None = None
        self._wake_until: float = time.monotonic() + 30.0
        self._last_alert: dict[str, Any] | None = None

        self.db = Database(env.data_dir / "barredora.db")

        self.settings: Settings = self._load_settings()
        self.calibration: Calibration | None = self._load_calibration()
        self.zones: list[dict[str, Any]] = self._load_zones()

        # Atributos de runtime (se crean en _build_runtime_locked).
        self._sim: SimWorld | None = None
        self._camera: CameraStream | None = None
        self._tracker: ArucoTracker | None = None
        self._gateway: CommandGateway | None = None
        self._planner: RoutePlanner | None = None
        self._mission: MissionEngine | None = None
        self._preview_route: dict[str, Any] | None = None
        self._telemetry: dict[str, Any] = {}
        self._frame_w = SIM_FRAME_WIDTH
        self._frame_h = SIM_FRAME_HEIGHT

        with self._lock:
            self._build_runtime_locked()

    # =====================================================================
    # Carga / siembra inicial
    # =====================================================================
    def _load_settings(self) -> Settings:
        base = initial_settings(self.env)
        saved = self.db.get_kv("settings")
        if isinstance(saved, dict):
            merged = base.model_dump()
            for key, value in saved.items():
                if key in Settings.model_fields and key not in (
                    "ha_token",
                    "esp32_token",
                    "evolution_api_key",
                ):
                    merged[key] = value
            # Los tokens guardados mandan; si no existen, se usan los del entorno.
            merged["ha_token"] = saved.get("ha_token") or base.ha_token
            merged["esp32_token"] = saved.get("esp32_token") or base.esp32_token
            merged["evolution_api_key"] = saved.get("evolution_api_key") or base.evolution_api_key
            try:
                settings = Settings.model_validate(merged)
            except ValidationError as exc:
                log.warning("Configuración guardada inválida (%s); usando valores por defecto.", exc)
                settings = base
        else:
            settings = base
            self.db.set_kv("settings", settings.model_dump())
        return settings

    def _default_calibration(self) -> Calibration | None:
        if camera_kind(self.settings.camera_source) == "sim":
            return sim_calibration()
        return None

    def _load_calibration(self) -> Calibration | None:
        raw = self.db.get_kv("calibration")
        if isinstance(raw, dict):
            try:
                cal = Calibration.from_dict(raw)
                return cal
            except ValueError as exc:
                log.warning("Calibración guardada inválida: %s", exc)
        if camera_kind(self.settings.camera_source) == "sim":
            cal = sim_calibration()
            self.db.set_kv("calibration", cal.to_dict())
            return cal
        return None

    def _default_zones(self) -> list[dict[str, Any]]:
        if camera_kind(self.settings.camera_source) == "sim":
            return copy.deepcopy(DEMO_ZONES)
        return []

    def _load_zones(self) -> list[dict[str, Any]]:
        raw = self.db.get_kv("zones")
        if isinstance(raw, list):
            try:
                zones = self._validate_zones(raw, self.calibration, allow_empty=True)
                return zones
            except ValueError as exc:
                log.warning("Zonas guardadas inválidas (%s); se reinician.", exc)
        zones = self._default_zones()
        try:
            self.db.set_kv("zones", zones)
        except Exception:
            log.exception("No se pudieron guardar las zonas iniciales")
        return zones

    # =====================================================================
    # Validaciones de zonas / horarios
    # =====================================================================
    @staticmethod
    def _validate_zones(
        raw_zones: Any, calibration: Calibration | None, *, allow_empty: bool = True
    ) -> list[dict[str, Any]]:
        if not isinstance(raw_zones, list):
            raise ValueError("Las zonas deben enviarse como una lista.")
        if len(raw_zones) > 40:
            raise ValueError("Demasiadas zonas (máximo 40).")
        if not raw_zones and not allow_empty:
            raise ValueError("Añade al menos una zona.")
        normalized: list[dict[str, Any]] = []
        used_ids: set[str] = set()
        clean_polys: list[tuple[str, Polygon]] = []
        clean_count = 0

        for idx, raw in enumerate(raw_zones):
            if not isinstance(raw, dict):
                raise ValueError(f"La zona #{idx + 1} no es un objeto válido.")
            ztype = str(raw.get("type") or "clean").strip().lower()
            if ztype not in ("clean", "avoid"):
                raise ValueError(f"Zona #{idx + 1}: tipo inválido {ztype!r} (usa 'clean' o 'avoid').")
            name = str(raw.get("name") or "").strip()
            if not name:
                clean_count += 1 if ztype == "clean" else 0
                name = ("Zona " + str(clean_count)) if ztype == "clean" else "Zona de evitación"
            if len(name) > 48:
                raise ValueError(f"El nombre de la zona «{name[:20]}…» es demasiado largo (máx. 48).")
            zone_id = str(raw.get("id") or "").strip()
            if not _ID_RE.match(zone_id) or zone_id in used_ids:
                zone_id = uuid.uuid4().hex[:10]
            used_ids.add(zone_id)

            pts_raw = raw.get("points")
            if not isinstance(pts_raw, list) or len(pts_raw) < 3:
                raise ValueError(f"La zona «{name}» necesita al menos 3 vértices.")
            if len(pts_raw) > 64:
                raise ValueError(f"La zona «{name}» tiene demasiados vértices (máx. 64).")
            pts: list[list[float]] = []
            for p in pts_raw:
                if not isinstance(p, (list, tuple)) or len(p) != 2:
                    raise ValueError(f"La zona «{name}» contiene un vértice inválido.")
                try:
                    x, y = float(p[0]), float(p[1])
                except (TypeError, ValueError) as exc:
                    raise ValueError(f"La zona «{name}» contiene coordenadas no numéricas.") from exc
                if not (abs(x) < 1000 and abs(y) < 1000):
                    raise ValueError(f"La zona «{name}» está fuera de rango.")
                if calibration is not None:
                    if not (-0.05 <= x <= calibration.width_m + 0.05 and -0.05 <= y <= calibration.height_m + 0.05):
                        raise ValueError(
                            f"La zona «{name}» sale del área calibrada "
                            f"({calibration.width_m:g} × {calibration.height_m:g} m)."
                        )
                pts.append([round(x, 4), round(y, 4)])

            poly = Polygon(pts)
            if (not poly.is_valid) or poly.area < 0.05:
                raise ValueError(
                    f"La zona «{name}» no es un polígono válido o es demasiado pequeña (mín. 0.05 m²)."
                )
            if ztype == "clean":
                for other_name, other_poly in clean_polys:
                    try:
                        overlap = poly.intersection(other_poly).area
                    except Exception:
                        overlap = 0.0
                    if overlap > 0.015:
                        raise ValueError(
                            f"Las zonas de limpieza «{other_name}» y «{name}» se solapan. "
                            "Ajusta sus vértices para que no compartan superficie."
                        )
                clean_polys.append((name, poly))
                color = str(raw.get("color") or "").strip()
                if not _HEX_RE.match(color):
                    color = ZONE_COLORS[(len(normalized)) % len(ZONE_COLORS)]
            else:
                color = AVOID_COLOR

            normalized.append(
                {
                    "id": zone_id,
                    "name": name,
                    "type": ztype,
                    "color": color.lower(),
                    "points": pts,
                }
            )
        return normalized

    @staticmethod
    def _validate_schedule_payload(
        payload: Any,
        zones: list[dict[str, Any]],
        current: dict[str, Any] | None = None,
        *,
        require_zones: bool = True,
    ) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise ValueError("Datos de horario inválidos.")
        base = dict(current or {})
        name = str(payload.get("name", base.get("name", "")) or "").strip()
        if not name:
            raise ValueError("El horario necesita un nombre.")
        if len(name) > 60:
            raise ValueError("El nombre del horario es demasiado largo (máx. 60).")
        time_str = str(payload.get("time", base.get("time", "")) or "").strip()
        if not _TIME_RE.match(time_str):
            raise ValueError("La hora debe tener el formato HH:MM (24 h).")
        days_raw = payload.get("days", base.get("days", []))
        if not isinstance(days_raw, list):
            raise ValueError("Los días deben ser una lista (0=lunes … 6=domingo).")
        try:
            days = sorted({int(d) for d in days_raw})
        except (TypeError, ValueError) as exc:
            raise ValueError("Días inválidos.") from exc
        if not days or any(d < 0 or d > 6 for d in days):
            raise ValueError("Selecciona al menos un día de la semana.")
        zone_ids_raw = payload.get("zone_ids", base.get("zone_ids", []))
        if not isinstance(zone_ids_raw, list):
            raise ValueError("Las zonas del horario deben ser una lista.")
        if require_zones and not zone_ids_raw:
            raise ValueError("Selecciona al menos una zona de limpieza para el horario.")
        clean_ids = {str(z["id"]) for z in zones if z.get("type") == "clean"}
        zone_ids: list[str] = []
        for zid in zone_ids_raw:
            zid = str(zid)
            if zid not in clean_ids:
                if require_zones:
                    raise ValueError("El horario incluye una zona de limpieza que no existe.")
                continue
            if zid not in zone_ids:
                zone_ids.append(zid)
        enabled = payload.get("enabled", base.get("enabled", True))
        return {
            "name": name,
            "time": time_str,
            "days": days,
            "zone_ids": zone_ids,
            "enabled": bool(enabled),
        }

    # =====================================================================
    # Runtime: construcción / arranque / parada
    # =====================================================================
    def _frame_dimensions(self) -> tuple[int, int]:
        if camera_kind(self.settings.camera_source) == "sim":
            return SIM_FRAME_WIDTH, SIM_FRAME_HEIGHT
        return int(self.env.camera_width), int(self.env.camera_height)

    def _align_calibration_locked(self) -> None:
        if self.calibration is None:
            return
        fw, fh = self._frame_dimensions()
        if self.calibration.frame_width != fw or self.calibration.frame_height != fh:
            self.calibration = self.calibration.scaled_to(fw, fh)
            self.db.set_kv("calibration", self.calibration.to_dict())

    def _build_runtime_locked(self) -> None:
        settings = self.settings
        source = normalize_camera_source(settings.camera_source)
        kind = camera_kind(source)
        self._frame_w, self._frame_h = self._frame_dimensions()
        self._align_calibration_locked()

        self._sim = None
        self._camera = None
        if kind == "sim":
            self._sim = SimWorld(
                marker_id=settings.marker_id,
                dock=(settings.dock_x, settings.dock_y, settings.dock_yaw_deg),
                forward_step=settings.sim_forward_step_m,
                backward_step=settings.sim_backward_step_m,
                turn_step_deg=settings.sim_turn_step_deg,
                step_duration_s=settings.sim_step_duration_s,
            )
            self._sim.set_avoid_zones(self.zones)
        else:
            # El lector va ligeramente por delante del bucle para que siempre haya
            # un frame fresco, pero sin decodificar a los FPS nativos de la cámara.
            reader_fps = min(15.0, max(2.0, float(settings.camera_fps) * 1.25))
            self._camera = CameraStream(
                source,
                width=self._frame_w,
                height=self._frame_h,
                fps=reader_fps,
            )

        self._tracker = ArucoTracker(
            marker_id=settings.marker_id,
            angle_offset_deg=settings.marker_offset_deg,
            smoothing_alpha=settings.smoothing_alpha,
            min_marker_px=settings.marker_min_px,
            reset_after_seconds=max(0.5, settings.lost_timeout_s * 2.0),
        )
        adapter = build_adapter(settings, self._sim)
        self._gateway = CommandGateway(
            adapter,
            cooldown_seconds=settings.command_cooldown_s,
            on_result=self._on_command_result,
        )
        self._planner = RoutePlanner(
            lane_spacing_m=settings.lane_spacing_m,
            wall_margin_m=settings.wall_margin_m,
            robot_radius_m=settings.robot_radius_m,
            avoid_margin_m=settings.avoid_margin_m,
        )
        self._mission = None
        self._preview_route = None
        self._telemetry = {
            "detected": False,
            "pose": None,
            "raw_pose": None,
            "marker_px": None,
            "last_seen_mono": None,
            "last_tick_mono": None,
            "fps": 0.0,
            "method": "none",
        }
        with self._frame_cond:
            self._last_raw_frame = None
            self._last_overlay_frame = None
            self._overlay_frame_seq = 0
            self._frame_seq = 0
            self._frame_time = None
            self._jpeg_cache = {}
            self._frame_cond.notify_all()
        now = time.monotonic()
        self._power_sleeping = False
        self._wake_requested = False
        self._wake_reason = None
        self._wake_event.clear()
        self._wake_until = now + max(1.0, float(settings.idle_sleep_after_s))

    def _on_command_result(self, result: CommandResult) -> None:
        log.debug(
            "Comando %s [%s] → %s%s",
            result.action,
            result.source,
            result.status,
            f" ({result.detail})" if not result.ok else "",
        )

    # --------------------------------------------------------- alertas Evolution
    def _build_notifier(self, settings: Settings) -> EvolutionNotifier:
        return EvolutionNotifier(
            settings.evolution_url,
            settings.evolution_api_key,
            settings.evolution_instance,
            settings.evolution_recipients,
        )

    def _record_alert(self, result: Any, *, kind: str) -> None:
        data = result.to_dict() if hasattr(result, "to_dict") else dict(result)
        data["kind"] = kind
        data["at"] = utc_now_iso()
        self._last_alert = data

    def _handle_mission_paused(self, snapshot: dict[str, Any]) -> None:
        """Callback de los motores de misión: envía alerta sin bloquear el bucle."""
        with self._lock:
            settings = self.settings
        if not settings.evolution_enabled:
            return
        notifier = self._build_notifier(settings)
        if not notifier.ready:
            log.warning(
                "Alerta de pausa no enviada: faltan URL, API key, instancia o destinatarios de Evolution API."
            )
            notifier.close()
            return
        text = format_pause_alert(snapshot, timezone_name=settings.timezone)

        def worker() -> None:
            try:
                result = notifier.send_text(text)
                self._record_alert(result, kind="pause")
                if result.ok:
                    log.info("Alerta de pausa enviada por Evolution API (%s destinatario(s)).", result.sent)
                else:
                    log.warning("No se pudo enviar la alerta de pausa: %s", result.detail)
            except Exception:
                log.exception("Error enviando alerta de pausa por Evolution API")
                self._last_alert = {
                    "ok": False,
                    "detail": "Error inesperado enviando la alerta.",
                    "kind": "pause",
                    "at": utc_now_iso(),
                }
            finally:
                notifier.close()

        threading.Thread(target=worker, name="barredora-alert", daemon=True).start()

    def send_test_alert(self) -> dict[str, Any]:
        with self._lock:
            settings = self.settings
        if not settings.evolution_enabled:
            raise ValueError("Activa las alertas de Evolution API y guarda los ajustes antes de probar.")
        notifier = self._build_notifier(settings)
        try:
            if not notifier.ready:
                raise ValueError(
                    "Completa URL, API key, instancia y al menos un destinatario de Evolution API."
                )
            text = format_test_alert(timezone_name=settings.timezone)
            result = notifier.send_text(text)
            self._record_alert(result, kind="test")
            return result.to_dict()
        finally:
            notifier.close()

    def _start_loop_entities(self) -> None:
        with self._lifecycle_lock:
            with self._lock:
                self._wake_until = time.monotonic() + max(1.0, float(self.settings.idle_sleep_after_s))
            if self._camera is not None:
                self._camera.start()
            loop_stop = threading.Event()
            self._loop_stop = loop_stop
            self._loop_thread = threading.Thread(
                target=self._loop_main, args=(loop_stop,), name="barredora-control-loop", daemon=True
            )
            self._loop_thread.start()

    def _stop_loop_entities(self) -> None:
        with self._lifecycle_lock:
            stop = self._loop_stop
            if stop is not None:
                stop.set()
            # Despierta al bucle si estaba hibernando para que pueda salir.
            self._wake_event.set()
            thread = self._loop_thread
            if thread is not None and thread.is_alive() and thread is not threading.current_thread():
                thread.join(timeout=9.0)
                if thread.is_alive():
                    log.warning("El bucle de control tardó demasiado en detenerse.")
            self._loop_thread = None
            self._loop_stop = None
            camera = self._camera
            if camera is not None:
                camera.stop()

    # ------------------------------------------------------ ahorro de energía
    def wake(self, reason: str = "manual", hold_s: float | None = None) -> bool:
        """Solicita salir de la hibernación y mantiene el sistema despierto `hold_s` segundos.

        Devuelve True si el sistema estaba durmiendo cuando se solicitó el wake.
        El hilo de control es el único que arranca/detiene la cámara.
        """
        now = time.monotonic()
        with self._lock:
            if self._closing:
                return False
            hold = float(self.settings.idle_sleep_after_s if hold_s is None else hold_s)
            self._wake_until = max(self._wake_until, now + max(0.5, hold))
            self._wake_reason = reason
            was_sleeping = self._power_sleeping
            self._wake_requested = True
            self._wake_event.set()
        if was_sleeping:
            log.info("Ahorro de energía: activación solicitada (%s).", reason)
        return was_sleeping

    def note_activity(self, reason: str = "api", hold_s: float | None = None) -> bool:
        """Reinicia el temporizador de inactividad (y despierta si hace falta)."""
        with self._lock:
            if self._closing or not self.settings.power_save_enabled:
                return False
        return self.wake(reason, hold_s)

    def stream_started(self) -> None:
        with self._lock:
            self._stream_clients += 1

    def stream_stopped(self) -> None:
        with self._lock:
            self._stream_clients = max(0, self._stream_clients - 1)

    def _enter_sleep_if_due(self) -> bool:
        """Si no hay actividad ni misión activa, detiene cámara y bucle (hibernación)."""
        now = time.monotonic()
        with self._lock:
            if not self.settings.power_save_enabled or self._closing or self._reconfiguring:
                return False
            if self._mission is not None and self._mission.is_active:
                return False
            # Nota: la hibernación se gobierna por actividad de la API (la UI
            # sondea /api/state mientras está visible), no por conexiones MJPEG:
            # un <img> oculto o huérfano en el navegador no debe impedir dormir.
            if now < self._wake_until:
                return False
            self._power_sleeping = True
            self._wake_requested = False
            self._wake_reason = None
            self._wake_event.clear()
            self._stream_id += 1
            camera = self._camera
            self._telemetry.update(
                {
                    "detected": False,
                    "pose": None,
                    "raw_pose": None,
                    "marker_px": None,
                    "last_seen_mono": None,
                    "last_tick_mono": None,
                    "fps": 0.0,
                    "method": "none",
                }
            )
            with self._frame_cond:
                self._last_raw_frame = None
                self._last_overlay_frame = None
                self._overlay_frame_seq = 0
                self._frame_seq = 0
                self._frame_time = None
                self._jpeg_cache = {}
                self._frame_cond.notify_all()
        if camera is not None:
            camera.stop()
        log.info("Ahorro de energía: cámara y detector en reposo (sin actividad).")
        return True

    def start(self) -> None:
        with self._lifecycle_lock:
            if self._closing:
                return
            if self._loop_thread is not None and self._loop_thread.is_alive():
                return
            self._start_loop_entities()
            if self._scheduler_thread is None or not self._scheduler_thread.is_alive():
                self._scheduler_stop.clear()
                self._scheduler_thread = threading.Thread(
                    target=self._scheduler_loop, name="barredora-scheduler", daemon=True
                )
                self._scheduler_thread.start()
        log.info(
            "Barredora OS %s iniciado (cámara=%s, backend IR=%s).",
            __version__,
            camera_label(self.settings.camera_source),
            self._gateway.backend_label if self._gateway else "?",
        )

    def stop(self) -> None:
        with self._lifecycle_lock:
            if self._closing:
                return
            self._closing = True
        self._scheduler_stop.set()
        self._stop_loop_entities()
        with self._lock:
            mission = self._mission
            gateway = self._gateway
        if mission is not None and mission.is_active and gateway is not None:
            try:
                mission.abort("Servidor detenido", source="shutdown")
            except Exception:
                log.exception("No se pudo cerrar la misión activa")
        if gateway is not None:
            gateway.close()
        if self._camera is not None:
            self._camera.stop()
        sched = self._scheduler_thread
        if sched is not None and sched.is_alive() and sched is not threading.current_thread():
            sched.join(timeout=2.0)
        self.db.close()
        log.info("Barredora OS detenido.")

    def _restart_runtime(self) -> None:
        """Reinicia cámara, tracker, adaptador y bucle con la configuración actual."""
        with self._lifecycle_lock:
            with self._lock:
                self._reconfiguring = True
            self._stop_loop_entities()
            with self._lock:
                old_gateway = self._gateway
            if old_gateway is not None:
                old_gateway.close()
            with self._lock:
                self._build_runtime_locked()
                self._stream_id += 1
            self._start_loop_entities()
            with self._lock:
                self._reconfiguring = False
        log.info("Runtime reiniciado: cámara=%s, backend=%s.", self.settings.camera_source, self.settings.ir_backend)

    # =====================================================================
    # Bucle de control
    # =====================================================================
    def _loop_main(self, stop_event: threading.Event) -> None:
        last_seq = -1
        while not stop_event.is_set():
            # ------------------------------------------------------ hibernación
            with self._lock:
                sleeping = self._power_sleeping
                wake_requested = self._wake_requested
                wake_reason = self._wake_reason
            if sleeping:
                if not wake_requested:
                    self._wake_event.wait(0.5)
                    continue
                with self._lock:
                    self._power_sleeping = False
                    self._wake_requested = False
                    self._wake_event.clear()
                    self._stream_id += 1
                    self._telemetry.update(
                        {
                            "detected": False,
                            "pose": None,
                            "raw_pose": None,
                            "marker_px": None,
                            "last_seen_mono": None,
                            "last_tick_mono": None,
                            "fps": 0.0,
                            "method": "none",
                        }
                    )
                    camera = self._camera
                if camera is not None:
                    camera.start()
                last_seq = -1
                log.info("Ahorro de energía: despertando (%s).", wake_reason or "actividad")
                continue
            if self._enter_sleep_if_due():
                last_seq = -1
                continue

            t0 = time.monotonic()
            fps_target = max(2, int(self.settings.camera_fps))
            interval = 1.0 / fps_target
            frame = None
            camera_waiting = False
            sim = self._sim
            camera = self._camera
            try:
                if sim is not None:
                    frame = sim.render(t0)
                elif camera is not None:
                    candidate, seq, _ts = camera.latest()
                    if candidate is not None and seq != last_seq:
                        frame = candidate
                        last_seq = seq
                    elif candidate is not None:
                        # La cámara sigue en línea, pero el lector aún no ha
                        # entregado un frame nuevo (su ritmo puede ser algo
                        # menor que camera_fps). No debemos marcar el marcador
                        # como perdido por esperar unos milisegundos.
                        camera_waiting = True
            except Exception:
                log.exception("Error obteniendo frame de cámara")
                frame = None

            if frame is None:
                if camera_waiting:
                    stop_event.wait(0.01)
                    continue
                self._no_frame_tick()
                stop_event.wait(0.04)
                continue

            try:
                self._process_frame(frame, t0)
            except Exception:
                log.exception("Error procesando frame; el bucle continúa")
            elapsed = time.monotonic() - t0
            remaining = interval - elapsed
            if remaining > 0 and stop_event.wait(remaining):
                break

    def _no_frame_tick(self) -> None:
        now = time.monotonic()
        with self._lock:
            mission = self._mission
        if mission is not None:
            try:
                mission.tick(None, now)
            except Exception:
                log.exception("Error en tick de misión sin frame")
        with self._lock:
            self._telemetry["detected"] = False
            self._telemetry["pose"] = None
            self._telemetry["raw_pose"] = None
            self._telemetry["marker_px"] = None
            self._telemetry["method"] = "none"
            fps = float(self._telemetry.get("fps") or 0.0)
            self._telemetry["fps"] = max(0.0, fps * 0.75 - 0.05)

    def _process_frame(self, frame: Any, t0: float) -> None:
        now = time.monotonic()
        with self._lock:
            cal_for_detect = self.calibration
            tracker = self._tracker
        if tracker is None:
            return
        result = tracker.detect(frame, cal_for_detect, now)
        engine_pose: Pose | None = result.pose if result.detected else None

        with self._lock:
            mission = self._mission
        if mission is not None:
            try:
                mission.tick(engine_pose, now)
            except Exception:
                log.exception("Error en tick de misión")

        with self._lock:
            self._telemetry.update(
                {
                    "detected": bool(result.detected),
                    "pose": result.pose.to_dict() if result.pose else None,
                    "raw_pose": result.raw_pose.to_dict() if result.raw_pose else None,
                    "marker_px": round(result.marker_px, 2) if result.marker_px is not None else None,
                    "last_seen_mono": result.last_seen,
                    "method": result.method,
                }
            )
            settings = self.settings
            cal = self.calibration
            zones = self.zones
            mission = self._mission
            mission_snap = mission.snapshot(now) if mission is not None else None
            preview = self._preview_route
            overlay_route: dict[str, Any] | None = None
            overlay_active = False
            completed_lanes = 0
            target: tuple[float, float] | None = None
            if (
                mission is not None
                and mission_snap is not None
                and getattr(mission, "route", None) is not None
            ):
                state = mission_snap["state"]
                if state in ("running", "paused"):
                    overlay_route = mission.route
                    overlay_active = True
                    completed_lanes = int(mission_snap["lanes_done"])
                    if mission_snap.get("target"):
                        target = (float(mission_snap["target"]["x"]), float(mission_snap["target"]["y"]))
                elif state == "completed":
                    overlay_route = mission.route
                    overlay_active = True
                    completed_lanes = len(mission.route.get("lane_segments") or [])
                elif preview is not None:
                    overlay_route = preview
            elif mission is not None and mission_snap is not None and mission_snap["state"] in ("running", "paused"):
                # AUTO supervisado: sin ruta; solo zonas, robot y objetivo actual.
                overlay_route = preview
                overlay_active = False
            elif preview is not None:
                overlay_route = preview
            dock = (settings.dock_x, settings.dock_y, settings.dock_yaw_deg)
            robot_radius = settings.robot_radius_m

        overlay = render_overlay(
            frame,
            calibration=cal,
            pose=result.pose.to_dict() if result.pose else None,
            detected=result.detected,
            zones=zones,
            route=overlay_route,
            route_is_active=overlay_active,
            completed_lanes=completed_lanes,
            target=target,
            dock=dock,
            robot_radius_m=robot_radius,
            now=now,
        )

        # Guardamos los frames y codificamos JPEG bajo demanda (en los hilos de
        # stream/snapshot). Así el bucle no gasta CPU codificando si nadie mira.
        with self._frame_cond:
            self._last_raw_frame = frame
            self._last_overlay_frame = overlay
            self._overlay_frame_seq = self._frame_seq + 1
            self._frame_seq = self._overlay_frame_seq
            self._frame_time = now
            self._frame_cond.notify_all()

        with self._lock:
            last = self._telemetry.get("last_tick_mono")
            if last is not None:
                dt = max(0.02, now - float(last))
                inst = min(30.0, 1.0 / dt)
                prev = float(self._telemetry.get("fps") or 0.0)
                self._telemetry["fps"] = inst if prev <= 0 else prev * 0.82 + inst * 0.18
            self._telemetry["last_tick_mono"] = now

    # ------------------------------------------------------------------ stream
    def _encode_cached(self, overlay: bool) -> tuple[bytes | None, int]:
        """Codifica el último frame como JPEG solo cuando alguien lo pide (con caché)."""
        key = "overlay" if overlay else "raw"
        quality = 82 if overlay else 80
        with self._encode_lock:
            with self._frame_cond:
                seq = self._frame_seq
                frame = self._last_overlay_frame if overlay else self._last_raw_frame
                cached = self._jpeg_cache.get(key)
            if frame is None or seq <= 0:
                return None, 0
            if cached is not None and cached[0] >= seq:
                return cached[1], cached[0]
            try:
                ok, buf = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), quality])
            except Exception:
                log.exception("Error codificando JPEG")
                return None, seq
            if not ok:
                return None, seq
            data = bytes(buf)
            with self._frame_cond:
                self._jpeg_cache[key] = (seq, data)
            return data, seq

    def wait_for_jpeg(self, last_seq: int, overlay: bool, timeout: float = 2.0) -> tuple[bytes | None, int]:
        with self._frame_cond:
            if self._frame_seq <= last_seq or self._frame_seq <= 0:
                self._frame_cond.wait(timeout=timeout)
            seq = self._frame_seq
        if seq <= 0:
            return None, seq
        return self._encode_cached(overlay)

    def snapshot_jpeg(self, overlay: bool = True, wait: float = 1.5) -> bytes | None:
        with self._frame_cond:
            if self._frame_seq <= 0 and wait > 0:
                self._frame_cond.wait(timeout=wait)
        jpeg, _seq = self._encode_cached(overlay)
        return jpeg

    # =====================================================================
    # Estado
    # =====================================================================
    def _is_busy_locked(self) -> bool:
        return bool(self._mission is not None and self._mission.is_active)

    def _route_summary(self, route: dict[str, Any] | None, *, active: bool) -> dict[str, Any] | None:
        if route is None:
            return None
        return {
            "id": route.get("id"),
            "active": bool(active),
            "zone_ids": list(route.get("zone_ids") or []),
            "included_zone_ids": list(route.get("included_zone_ids") or []),
            "zones": copy.deepcopy(route.get("zones") or []),
            "skipped_zones": copy.deepcopy(route.get("skipped_zones") or []),
            "stats": copy.deepcopy(route.get("stats") or {}),
            "start": copy.deepcopy(route.get("start")),
            "start_source": route.get("start_source", "robot"),
            "waypoints_total": len(route.get("waypoints") or []),
            "created_at": route.get("created_at"),
        }

    def get_state(self) -> dict[str, Any]:
        now = time.monotonic()
        with self._lock:
            settings = self.settings
            telemetry = dict(self._telemetry)
            mission = self._mission
            preview = self._preview_route
            gateway = self._gateway
            camera = self._camera
            sim = self._sim
            reconfiguring = self._reconfiguring
            stream_id = self._stream_id
            frame_w, frame_h = self._frame_w, self._frame_h
            kind = camera_kind(settings.camera_source)
            busy = self._is_busy_locked()
            calibrated = self.calibration is not None
            phys_sleeping = self._power_sleeping
            wake_requested = self._wake_requested
            wake_reason = self._wake_reason
            wake_until = self._wake_until
            stream_clients = self._stream_clients
        sleeping = bool(phys_sleeping and not wake_requested)
        if kind == "sim":
            cam_online = not phys_sleeping
            cam_error = None
            cam_age = None if (self._frame_time is None or not cam_online) else round(max(0.0, now - self._frame_time), 2)
        elif phys_sleeping:
            cam_online = False
            cam_error = None
            cam_age = None
        else:
            cam_status = camera.status() if camera is not None else {"online": False, "error": "Cámara no inicializada", "last_frame_age_s": None}
            cam_online = bool(cam_status.get("online"))
            cam_error = cam_status.get("error")
            cam_age = cam_status.get("last_frame_age_s")

        mission_snap = mission.snapshot(now) if mission is not None else None
        route_summary: dict[str, Any] | None = None
        if (
            mission is not None
            and mission_snap is not None
            and mission_snap["active"]
            and getattr(mission, "route", None) is not None
        ):
            route_summary = self._route_summary(mission.route, active=True)
        elif preview is not None:
            route_summary = self._route_summary(preview, active=False)

        last_seen = telemetry.get("last_seen_mono")
        age_s = None if last_seen is None else round(max(0.0, now - float(last_seen)), 2)
        fps = round(float(telemetry.get("fps") or 0.0), 1)
        if fps < 0.2:
            fps = 0.0

        return {
            "now": utc_now_iso(),
            "server_timezone": settings.timezone,
            "reconfiguring": reconfiguring,
            "camera": {
                "kind": kind,
                "label": camera_label(settings.camera_source),
                "is_sim": kind == "sim",
                "online": cam_online,
                "error": cam_error,
                "fps": fps,
                "width": frame_w,
                "height": frame_h,
                "stream_id": stream_id,
                "last_frame_age_s": cam_age,
            },
            "calibrated": calibrated,
            "power": {
                "enabled": bool(settings.power_save_enabled),
                "sleeping": sleeping,
                "wake_reason": wake_reason if not phys_sleeping else None,
                "idle_seconds_left": (
                    0.0
                    if sleeping or not settings.power_save_enabled
                    else round(max(0.0, wake_until - now), 1)
                ),
                "stream_clients": stream_clients,
            },
            "tracking": {
                "detected": bool(telemetry.get("detected")),
                "pose": telemetry.get("pose"),
                "age_s": age_s,
                "marker_px": telemetry.get("marker_px"),
                "method": telemetry.get("method", "none"),
            },
            "adapter": {
                "backend": settings.ir_backend,
                "label": gateway.backend_label if gateway else "?",
                "ready": gateway.ready if gateway else False,
            },
            "mission": mission_snap,
            "route": route_summary,
            "last_command": gateway.last_result() if gateway else None,
            "command_log": gateway.log()[:12] if gateway else [],
            "cooldown_remaining_s": round(gateway.remaining_cooldown(), 2) if gateway else 0.0,
            "busy": busy,
            "alerts": {
                "enabled": bool(settings.evolution_enabled),
                "configured": bool(
                    settings.evolution_url
                    and settings.evolution_api_key
                    and settings.evolution_instance
                    and settings.evolution_recipients.strip()
                ),
                "last": copy.deepcopy(self._last_alert),
            },
            "can_edit": (not busy) and (not reconfiguring),
            "sim_pose": (
                {"x": round(sim.pose[0], 3), "y": round(sim.pose[1], 3)} if sim is not None else None
            ),
        }

    def health(self) -> dict[str, Any]:
        st = self.get_state()
        camera = st["camera"]
        loop_alive = bool(self._loop_thread is not None and self._loop_thread.is_alive())
        # El contenedor sigue sano aunque la cámara esté caída o hibernando: la UI
        # debe poder avisar y permitir cambiar la fuente sin que Docker lo reinicie.
        healthy = loop_alive and not st["reconfiguring"]
        sleeping = bool(st["power"]["sleeping"])
        if healthy and camera["online"]:
            status = "ok"
        elif healthy and sleeping:
            status = "sleeping"
        elif healthy:
            status = "degraded"
        else:
            status = "unhealthy"
        return {
            "status": status,
            "healthy": healthy,
            "version": __version__,
            "camera": {"online": camera["online"], "kind": camera["kind"], "error": camera["error"]},
            "power": {"sleeping": sleeping, "enabled": st["power"]["enabled"]},
            "loop_alive": loop_alive,
            "calibrated": st["calibrated"],
            "backend": st["adapter"]["backend"],
        }

    # =====================================================================
    # Configuración
    # =====================================================================
    def _settings_public_base(self) -> dict[str, Any]:
        data = self.settings.public_dict()
        data["camera_kind"] = camera_kind(self.settings.camera_source)
        data["camera_width"] = int(self._frame_w)
        data["camera_height"] = int(self._frame_h)
        data["auth_enabled"] = bool(self.env.app_password)
        data["version"] = __version__
        return data

    def get_settings_public(self) -> dict[str, Any]:
        with self._lock:
            return self._settings_public_base()

    def update_settings(self, patch: Any) -> dict[str, Any]:
        if not isinstance(patch, dict):
            raise ValueError("Los ajustes deben enviarse como un objeto JSON.")
        ignored = {
            "ha_token_set",
            "esp32_token_set",
            "evolution_api_key_set",
            "camera_kind",
            "camera_width",
            "camera_height",
            "auth_enabled",
            "version",
        }
        unknown = [k for k in patch if k not in Settings.model_fields and k not in ignored]
        if unknown:
            raise ValueError(f"Ajustes desconocidos: {', '.join(sorted(unknown))}")

        with self._start_lock:
            with self._lock:
                if self._is_busy_locked():
                    raise ConflictError("Detén o completa la misión activa antes de cambiar la configuración.")
                current = self.settings
                data = current.model_dump()
                for key, value in patch.items():
                    if key in ignored:
                        continue
                    if key in ("ha_token", "esp32_token", "evolution_api_key"):
                        if value in (None, ""):
                            continue  # conservar el secreto guardado
                        if value == "__CLEAR__":
                            data[key] = ""
                        else:
                            data[key] = str(value)
                    else:
                        data[key] = value
                try:
                    new_settings = Settings.model_validate(data)
                except ValidationError as exc:
                    parts = []
                    for err in exc.errors()[:5]:
                        loc = ".".join(str(p) for p in err.get("loc", [])) or "config"
                        parts.append(f"{loc}: {err.get('msg', 'valor inválido')}")
                    raise ValueError("Configuración inválida → " + "; ".join(parts)) from exc

                camera_changed = normalize_camera_source(current.camera_source) != normalize_camera_source(
                    new_settings.camera_source
                )
                if camera_changed:
                    new_cal = sim_calibration() if camera_kind(new_settings.camera_source) == "sim" else None
                    self.calibration = new_cal
                    self.db.set_kv("calibration", new_cal.to_dict() if new_cal else None)
                self.db.set_kv("settings", new_settings.model_dump())
                self.settings = new_settings

            self._restart_runtime()
            return self.get_settings_public()

    # =====================================================================
    # Calibración
    # =====================================================================
    def _calibration_public_locked(self) -> dict[str, Any]:
        return {
            "calibration": self.calibration.to_api() if self.calibration is not None else None,
            "is_sim": camera_kind(self.settings.camera_source) == "sim",
        }

    def get_calibration_public(self) -> dict[str, Any]:
        with self._lock:
            return self._calibration_public_locked()

    def update_calibration(self, payload: Any) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise ValueError("Datos de calibración inválidos.")
        with self._start_lock:
            with self._lock:
                if self._is_busy_locked():
                    raise ConflictError("Detén o completa la misión activa antes de calibrar.")
                frame_w, frame_h = self._frame_w, self._frame_h
            data = dict(payload)
            data.setdefault("frame_width", frame_w)
            data.setdefault("frame_height", frame_h)
            data["frame_width"] = int(data["frame_width"])
            data["frame_height"] = int(data["frame_height"])
            if data["frame_width"] != frame_w or data["frame_height"] != frame_h:
                raise ValueError("Las dimensiones del frame no coinciden con la cámara actual. Vuelve a capturar la imagen.")
            cal = calibration_from_payload(data)
            for x, y in cal.corner_pixels:
                if not (-2.0 <= x <= frame_w + 2.0 and -2.0 <= y <= frame_h + 2.0):
                    raise ValueError("Cada esquina debe estar dentro de la imagen de la cámara.")
            with self._lock:
                self.calibration = cal
                self.db.set_kv("calibration", cal.to_dict())
                self._preview_route = None
                result = self._calibration_public_locked()
            log.info("Calibración actualizada: %.2f × %.2f m.", cal.width_m, cal.height_m)
            return result

    # =====================================================================
    # Zonas
    # =====================================================================
    def get_zones(self) -> list[dict[str, Any]]:
        with self._lock:
            return copy.deepcopy(self.zones)

    def get_zones_response(self) -> dict[str, Any]:
        with self._lock:
            return {"zones": copy.deepcopy(self.zones), "locked": self._is_busy_locked()}

    def update_zones(self, payload: Any) -> dict[str, Any]:
        raw_zones = payload.get("zones") if isinstance(payload, dict) else payload
        with self._start_lock:
            with self._lock:
                if self._is_busy_locked():
                    raise ConflictError("Detén o completa la misión activa antes de editar las zonas.")
                zones = self._validate_zones(raw_zones, self.calibration, allow_empty=True)
                self.zones = zones
                self.db.set_kv("zones", zones)
                self._preview_route = None
                if self._sim is not None:
                    self._sim.set_avoid_zones(zones)
                locked = self._is_busy_locked()
            return {"zones": copy.deepcopy(zones), "locked": locked}

    # =====================================================================
    # Planificación y misiones
    # =====================================================================
    def _current_start(self, settings: Settings) -> tuple[tuple[float, float], str]:
        with self._lock:
            detected = bool(self._telemetry.get("detected"))
            pose = self._telemetry.get("pose")
        if detected and isinstance(pose, dict):
            return (float(pose["x"]), float(pose["y"])), "robot"
        return (float(settings.dock_x), float(settings.dock_y)), "dock"

    def _plan_route(self, zone_ids: list[str]) -> dict[str, Any]:
        with self._lock:
            settings = self.settings
            calibration = self.calibration
            zones = copy.deepcopy(self.zones)
            planner = self._planner
        if calibration is None:
            raise ValueError("Primero calibra la cámara en Ajustes → Cámara y calibración.")
        if not isinstance(zone_ids, list) or not zone_ids:
            raise ValueError("Selecciona al menos una zona de limpieza.")
        start, start_source = self._current_start(settings)
        assert planner is not None
        route = planner.plan(
            zones,
            [str(z) for z in zone_ids],
            start,
            calibration.width_m,
            calibration.height_m,
        )
        route["id"] = uuid.uuid4().hex[:10]
        route["created_at"] = utc_now_iso()
        route["start_source"] = start_source
        route["active"] = False
        return route

    def plan_route(self, zone_ids: Any) -> dict[str, Any]:
        with self._lock:
            if self._reconfiguring:
                raise ConflictError("El sistema se está reiniciando; inténtalo de nuevo en un momento.")
            if self._is_busy_locked():
                raise ConflictError("Hay una misión activa. Termínala o cancélala antes de planificar otra ruta.")
            cleaning_mode = self.settings.cleaning_mode
        if cleaning_mode != "route":
            label = "AUTO supervisado" if cleaning_mode == "auto_guard" else "Limpieza por punto"
            raise ValueError(
                f"La estrategia {label} no usa rutas planificadas: inicia la limpieza directamente."
            )
        if not isinstance(zone_ids, list):
            raise ValueError("zone_ids debe ser una lista.")
        try:
            route = self._plan_route(zone_ids)
        except Exception:
            # Si la nueva planificación falla, no dejamos una vista previa antigua.
            with self._lock:
                self._preview_route = None
            raise
        with self._lock:
            self._preview_route = route
        return copy.deepcopy(route)

    def get_route_public(self) -> dict[str, Any] | None:
        with self._lock:
            mission = self._mission
            preview = self._preview_route
            mission_route = getattr(mission, "route", None) if mission is not None else None
            if mission is not None and mission.is_active and mission_route is not None:
                route = copy.deepcopy(mission_route)
                route["active"] = True
                route["mission_id"] = mission.id
                return route
            if preview is not None:
                route = copy.deepcopy(preview)
                route["active"] = False
                return route
            return None

    def get_route_response(self) -> dict[str, Any]:
        return {"route": self.get_route_public()}

    def start_mission(self, zone_ids: Any, source: str = "web") -> dict[str, Any]:
        if not isinstance(zone_ids, list):
            raise ValueError("zone_ids debe ser una lista.")
        with self._start_lock:
            with self._lock:
                if self._reconfiguring:
                    raise ConflictError("El sistema se está reiniciando; espera un momento.")
                if self._is_busy_locked():
                    raise ConflictError("Ya hay una misión en curso.")
                settings = self.settings
                calibration = self.calibration
                detected = bool(self._telemetry.get("detected"))
                pose = self._telemetry.get("pose")
                gateway = self._gateway
                db = self.db
            if calibration is None:
                raise ValueError("Primero calibra la cámara en Ajustes → Cámara y calibración.")
            pose_available = detected and isinstance(pose, dict)
            if not pose_available and not settings.allow_start_without_marker:
                raise ValueError(
                    "No veo el marcador ArUco. Coloca la barredora dentro de la vista de la cámara e inténtalo de nuevo."
                )
            waiting_for_marker = not pose_available
            # Aunque la API ya despertó el runtime al recibir la petición, los
            # horarios y llamadas internas también deben salir de hibernación.
            self.wake(
                f"mission_start:{source}",
                hold_s=max(120.0, float(settings.idle_sleep_after_s) + 60.0),
            )
            if settings.cleaning_mode in DIRECT_MODES:
                assert gateway is not None
                return self._start_auto_mission(
                    zone_ids,
                    source,
                    settings,
                    gateway,
                    db,
                    waiting_for_marker=waiting_for_marker,
                )
            if not zone_ids:
                raise ValueError("Selecciona al menos una zona de limpieza.")
            # Planificar desde la pose actual o, si no se ve el marcador, desde la base.
            route = self._plan_route([str(z) for z in zone_ids])
            route["start_source"] = route.get("start_source", "robot")
            now_mono = time.monotonic()
            started_at = utc_now_iso()
            mission_id = db.create_mission(
                {
                    "started_at": started_at,
                    "status": "running",
                    "source": source,
                    "zone_ids": route.get("included_zone_ids") or route.get("zone_ids") or [],
                    "zones": route.get("zones") or [],
                    "planned_distance_m": (route.get("stats") or {}).get("distance_m", 0.0),
                    "waypoints": len(route.get("waypoints") or []),
                }
            )
            if settings.pause_before_mission:
                assert gateway is not None
                result = gateway.send("pause", source="mission", force=True)
                if not result.ok:
                    db.finish_mission(
                        mission_id,
                        status="error",
                        ended_at=utc_now_iso(),
                        message=f"No se pudo enviar la pausa inicial: {result.detail}",
                    )
                    raise AdapterError(
                        f"No se pudo iniciar la misión porque falló el comando de pausa inicial: {result.detail}"
                    )
            assert gateway is not None
            engine = MissionEngine(
                mission_id=mission_id,
                route=route,
                settings=settings,
                gateway=gateway,
                db=db,
                source=source,
                started_mono=now_mono,
                started_at=started_at,
                waiting_for_marker=waiting_for_marker,
                on_pause=self._handle_mission_paused,
            )
            with self._lock:
                self._mission = engine
                self._preview_route = None
            log.info(
                "Misión #%s iniciada (%s): %s zonas, %s m, %s franjas.%s",
                mission_id,
                source,
                route["stats"].get("zones"),
                route["stats"].get("distance_m"),
                route["stats"].get("lanes"),
                " En espera del marcador ArUco." if waiting_for_marker else "",
            )
            return engine.snapshot(now_mono)

    def _start_auto_mission(
        self,
        zone_ids: list[Any],
        source: str,
        settings: Settings,
        gateway: CommandGateway,
        db: Database,
        *,
        waiting_for_marker: bool = False,
    ) -> dict[str, Any]:
        """Inicia una limpieza directa supervisada (AUTO o Punto, sin ruta)."""
        mode = settings.cleaning_mode if settings.cleaning_mode in DIRECT_MODES else "auto_guard"
        meta = DIRECT_MODES[mode]
        with self._lock:
            zones_copy = copy.deepcopy(self.zones)
        clean_by_id = {str(z["id"]): z for z in zones_copy if z.get("type") == "clean"}
        zones_info: list[dict[str, Any]] = []
        seen: set[str] = set()
        for raw_id in zone_ids:
            zid = str(raw_id)
            zone = clean_by_id.get(zid)
            if zone is None:
                raise ValueError(f"La zona {raw_id!r} no es una zona de limpieza válida.")
            if zid in seen:
                continue
            seen.add(zid)
            zones_info.append(
                {"id": zid, "name": str(zone.get("name", zid)), "color": str(zone.get("color", "#ff8a3d"))}
            )
        now_mono = time.monotonic()
        started_at = utc_now_iso()
        mission_id = db.create_mission(
            {
                "started_at": started_at,
                "status": "running",
                "source": source,
                "zone_ids": [z["id"] for z in zones_info],
                "zones": zones_info,
                "planned_distance_m": 0.0,
                "waypoints": 0,
            }
        )
        # Arranque de la función nativa de la barredora (AUTO o Punto/PIN).
        result = gateway.send(meta["action"], source="mission", force=True)
        if not result.ok:
            db.finish_mission(
                mission_id,
                status="error",
                ended_at=utc_now_iso(),
                message=f"No se pudo iniciar {meta['task']} en la barredora: {result.detail}",
            )
            raise AdapterError(f"No se pudo iniciar {meta['task'].lower()}: {result.detail}")
        engine = AutoGuardMission(
            mission_id=mission_id,
            zones=zones_copy,
            zones_info=zones_info,
            settings=settings,
            gateway=gateway,
            db=db,
            source=source,
            started_mono=now_mono,
            started_at=started_at,
            mode=mode,
            waiting_for_marker=waiting_for_marker,
            on_pause=self._handle_mission_paused,
        )
        with self._lock:
            self._mission = engine
            self._preview_route = None
        duration_min = float(getattr(settings, meta["duration_setting"]))
        log.info(
            "Misión #%s iniciada (%s): %s, %s s de duración, %s zonas de evitar.%s",
            mission_id,
            source,
            meta["task"],
            int(duration_min * 60),
            engine.avoid_count,
            " En espera del marcador ArUco." if waiting_for_marker else "",
        )
        return engine.snapshot(now_mono)

    def _require_mission(self) -> Any:
        with self._lock:
            mission = self._mission
        if mission is None:
            raise ConflictError("No hay ninguna misión.")
        return mission

    def pause_mission(self) -> dict[str, Any]:
        mission = self._require_mission()
        try:
            return mission.pause()
        except ValueError as exc:
            raise ConflictError(str(exc)) from exc

    def resume_mission(self) -> dict[str, Any]:
        mission = self._require_mission()
        with self._lock:
            pose_available = bool(self._telemetry.get("detected"))
        try:
            return mission.resume(pose_available=pose_available)
        except ValueError as exc:
            if "No se pudo reanudar" in str(exc):
                raise AdapterError(str(exc)) from exc
            raise ConflictError(str(exc)) from exc

    def abort_mission(self, message: str = "Misión cancelada") -> dict[str, Any]:
        with self._lock:
            mission = self._mission
        if mission is None:
            return {"aborted": False, "mission": None}
        changed = mission.abort(message, source="user_abort")
        snap = mission.snapshot()
        if changed:
            log.info("Misión #%s cancelada por el usuario; enviando volver a la base.", mission.id)
        return {"aborted": bool(changed), "mission": snap}

    def emergency_stop(self) -> dict[str, Any]:
        with self._lock:
            mission = self._mission
            gateway = self._gateway
        aborted = False
        if mission is not None and mission.is_active:
            aborted = mission.abort("Parada de emergencia", source="emergency")
        else:
            if gateway is not None:
                gateway.send("pause", source="emergency", force=True)
        snap = mission.snapshot() if mission is not None else None
        last = gateway.last_result() if gateway is not None else None
        log.warning("Parada de emergencia ejecutada (misión abortada=%s).", aborted)
        return {"aborted": aborted, "mission": snap, "command": last}

    # =====================================================================
    # Comandos manuales
    # =====================================================================
    def send_manual_command(self, action: Any) -> CommandResult:
        if not isinstance(action, str) or action.strip().lower() not in IR_ACTIONS:
            return CommandResult(
                action=str(action),
                status="unknown_action",
                ok=False,
                source="manual",
                detail=f"Acción desconocida: {action!r}",
            )
        action_norm = action.strip().lower()
        with self._lock:
            if self._reconfiguring:
                raise ConflictError("El sistema se está reiniciando; espera un momento.")
            gateway = self._gateway
            mission = self._mission
        assert gateway is not None

        def last_as_result() -> CommandResult | None:
            last = gateway.last_result()
            return CommandResult(**last) if last is not None else None

        if mission is not None and mission.is_active:
            if action_norm == "dock":
                # Volver a la base manualmente también cierra la misión activa.
                try:
                    mission.abort("Misión cancelada desde control manual", source="user_abort")
                except Exception:
                    log.exception("No se pudo cerrar la misión antes del comando manual dock")
                return last_as_result() or gateway.send("dock", source="manual", force=True)
            if action_norm == "pause" and mission.is_running:
                # El botón de pausa del control manual no debe enviar dos veces
                # la escena toggle: solo pausa la misión (que ya envía pause).
                try:
                    mission.pause(reason="manual", message="Limpieza pausada desde control manual.")
                except ValueError:
                    pass
                return last_as_result() or gateway.send("pause", source="manual", force=True)
            auto_paused = False
            if mission.is_running:
                # Si la limpieza estaba corriendo, se pausa antes de ceder el
                # control manual para evitar comandos en conflicto.
                try:
                    mission.pause(reason="manual", message="Limpieza pausada por control manual.")
                    auto_paused = True
                except ValueError:
                    pass
            return gateway.send(action_norm, source="manual", force=auto_paused)

        return gateway.send(action_norm, source="manual")

    # =====================================================================
    # Horarios
    # =====================================================================
    def _schedule_public(
        self,
        sched: dict[str, Any],
        now_local: datetime,
        tz: ZoneInfo,
        zones: list[dict[str, Any]],
        *,
        direct_mode: bool = False,
    ) -> dict[str, Any]:
        zones_by_id = {str(z["id"]): z for z in zones}
        valid_ids = [zid for zid in sched["zone_ids"] if zid in zones_by_id and zones_by_id[zid].get("type") == "clean"]
        missing = [zid for zid in sched["zone_ids"] if zid not in valid_ids]
        zone_infos = [
            {
                "id": zid,
                "name": zones_by_id[zid]["name"],
                "color": zones_by_id[zid].get("color", "#ff8a3d"),
            }
            for zid in valid_ids
        ]
        next_run: str | None = None
        if (direct_mode or valid_ids) and sched.get("days"):
            candidate = _next_schedule_occurrence(sched, now_local, tz)
            if candidate is not None:
                next_run = candidate.isoformat(timespec="seconds")
        return {
            **sched,
            "zones": zone_infos,
            "missing_zone_ids": missing,
            "next_run": next_run,
        }

    def list_schedules(self) -> list[dict[str, Any]]:
        with self._lock:
            settings = self.settings
            zones = copy.deepcopy(self.zones)
        tz = ZoneInfo(settings.timezone)
        now_local = datetime.now(tz)
        direct_mode = settings.cleaning_mode != "route"
        return [
            self._schedule_public(s, now_local, tz, zones, direct_mode=direct_mode)
            for s in self.db.list_schedules()
        ]

    def create_schedule(self, payload: Any) -> dict[str, Any]:
        with self._lock:
            settings = self.settings
            zones = copy.deepcopy(self.zones)
        data = self._validate_schedule_payload(
            payload, zones, require_zones=settings.cleaning_mode == "route"
        )
        created = self.db.create_schedule(data)
        return self._get_schedule_public(created["id"])

    def _get_schedule_public(self, schedule_id: int) -> dict[str, Any]:
        sched = self.db.get_schedule(schedule_id)
        if sched is None:
            raise NotFoundError("Horario no encontrado.")
        with self._lock:
            settings = self.settings
            zones = copy.deepcopy(self.zones)
        tz = ZoneInfo(settings.timezone)
        direct_mode = settings.cleaning_mode != "route"
        return self._schedule_public(sched, datetime.now(tz), tz, zones, direct_mode=direct_mode)

    def update_schedule(self, schedule_id: int, payload: Any) -> dict[str, Any]:
        current = self.db.get_schedule(schedule_id)
        if current is None:
            raise NotFoundError("Horario no encontrado.")
        with self._lock:
            settings = self.settings
            zones = copy.deepcopy(self.zones)
        data = self._validate_schedule_payload(
            payload,
            zones,
            current=current,
            require_zones=settings.cleaning_mode == "route",
        )
        updated = self.db.update_schedule(schedule_id, data)
        if updated is None:
            raise NotFoundError("Horario no encontrado.")
        return self._get_schedule_public(schedule_id)

    def delete_schedule(self, schedule_id: int) -> None:
        if not self.db.delete_schedule(schedule_id):
            raise NotFoundError("Horario no encontrado.")
        self._schedule_attempts.pop(int(schedule_id), None)

    def run_schedule_now(self, schedule_id: int) -> dict[str, Any]:
        sched = self.db.get_schedule(schedule_id)
        if sched is None:
            raise NotFoundError("Horario no encontrado.")
        with self._lock:
            settings = self.settings
            zones = copy.deepcopy(self.zones)
        clean_ids = {str(z["id"]) for z in zones if z.get("type") == "clean"}
        valid_ids = [zid for zid in sched["zone_ids"] if zid in clean_ids]
        if settings.cleaning_mode == "route":
            if not valid_ids:
                raise ValueError("El horario apunta a zonas que ya no existen.")
            zone_ids: list[str] = valid_ids
        else:
            zone_ids = []
        mission = self.start_mission(zone_ids, source="schedule")
        self.db.mark_schedule_run(schedule_id, utc_now_iso())
        return mission

    def _scheduler_loop(self) -> None:
        while not self._scheduler_stop.wait(5.0):
            try:
                self._scheduler_tick()
            except Exception:
                log.exception("Error en el planificador de horarios")

    def _scheduler_tick(self) -> None:
        with self._lock:
            if self._reconfiguring or self._is_busy_locked():
                return
            settings = self.settings
            zones = copy.deepcopy(self.zones)
        direct_mode = settings.cleaning_mode != "route"
        tz = ZoneInfo(settings.timezone)
        now_local = datetime.now(tz)
        clean_ids = {str(z["id"]) for z in zones if z.get("type") == "clean"}
        prewake_s = float(settings.schedule_prewake_s)
        for sched in self.db.list_schedules():
            if not sched.get("enabled"):
                continue
            valid_ids = [zid for zid in sched["zone_ids"] if zid in clean_ids]
            # Despertar anticipado: si hay un horario cerca, salimos de la
            # hibernación unos segundos antes para que la cámara detecte el ArUco.
            if settings.power_save_enabled and (direct_mode or valid_ids):
                next_dt = _next_schedule_occurrence(sched, now_local, tz)
                if next_dt is not None:
                    secs_until = (next_dt - now_local).total_seconds()
                    if 0.0 < secs_until <= prewake_s + 1.0:
                        self.wake("schedule_prewake", hold_s=secs_until + 120.0)
            hh, mm = (int(part) for part in sched["time"].split(":"))
            if now_local.weekday() not in sched["days"]:
                continue
            sched_dt = datetime.combine(now_local.date(), dt_time(hh, mm), tzinfo=tz)
            delta = (now_local - sched_dt).total_seconds()
            if not (0.0 <= delta < 50.0):
                continue
            occurrence = sched_dt.strftime("%Y-%m-%d %H:%M")
            if self._schedule_attempts.get(int(sched["id"])) == occurrence:
                continue
            last = sched.get("last_run_at")
            if last:
                try:
                    if datetime.fromisoformat(last).astimezone(tz) >= sched_dt:
                        continue
                except ValueError:
                    pass
            if not direct_mode and not valid_ids:
                log.warning("Horario «%s» omitido: sus zonas ya no existen.", sched["name"])
                self._schedule_attempts[int(sched["id"])] = occurrence
                continue
            zone_ids = valid_ids if not direct_mode else []
            try:
                # Aunque el prewake no haya llegado a tiempo, el horario debe
                # despertar la cámara antes de lanzar la misión.
                self.wake(
                    "schedule",
                    hold_s=max(120.0, float(settings.idle_sleep_after_s) + 60.0),
                )
                mission = self.start_mission(zone_ids, source="schedule")
                self._schedule_attempts[int(sched["id"])] = occurrence
                self.db.mark_schedule_run(int(sched["id"]), utc_now_iso())
                log.info("Horario «%s» iniciado (misión #%s).", sched["name"], mission["id"])
                return  # una misión por tick
            except Exception as exc:
                # No marcamos el intento como hecho: se reintenta en el
                # siguiente tick mientras siga dentro de la ventana.
                log.warning("Horario «%s» no pudo iniciarse: %s", sched["name"], exc)

    # =====================================================================
    # Historial y bootstrap
    # =====================================================================
    def list_history(self, limit: int = 50) -> dict[str, Any]:
        return {"items": self.db.list_missions(limit=limit), "stats": self.db.mission_stats()}

    def get_bootstrap(self) -> dict[str, Any]:
        return {
            "version": __version__,
            "auth_required": bool(self.env.app_password),
            "settings": self.get_settings_public(),
            "state": self.get_state(),
            "calibration": self.get_calibration_public(),
            "zones": self.get_zones(),
            "route": self.get_route_public(),
            "schedules": self.list_schedules(),
            "history": self.list_history(limit=40),
        }
