"""Misiones directas supervisadas: AUTO y Punto.

La barredora limpia con su propia función nativa (escena `auto` o `spot`). La
app solo interviene con las escenas direccionales (girar/retroceder) cuando la
pose ArUco indica que se acerca a una zona de evitar. Al agotarse el tiempo
configurado se envía la orden de volver a la base (si está activada).
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Any, Callable

from shapely.geometry import Point, Polygon
from shapely.ops import nearest_points

from .adapters import CommandGateway
from .config import IR_ACTION_LABELS, Settings
from .db import Database, utc_now_iso
from .geometry import angle_difference_deg, distance, heading_deg, normalize_deg
from .tracker import Pose

log = logging.getLogger(__name__)

TERMINAL_STATES = ("completed", "aborted", "error")

# Estrategias que delegan la limpieza a una función nativa de la barredora y
# solo usan las flechas como guardia de zonas de evitar.
DIRECT_MODES: dict[str, dict[str, str]] = {
    "auto_guard": {
        "action": "auto",
        "label": "AUTO",
        "task": "Limpieza AUTO",
        "duration_setting": "auto_clean_duration_min",
    },
    "spot": {
        "action": "spot",
        "label": "Punto",
        "task": "Limpieza por punto",
        "duration_setting": "spot_clean_duration_min",
    },
}


class AutoGuardMission:
    def __init__(
        self,
        *,
        mission_id: int,
        zones: list[dict[str, Any]],
        zones_info: list[dict[str, Any]],
        settings: Settings,
        gateway: CommandGateway,
        db: Database,
        source: str = "web",
        started_mono: float | None = None,
        started_at: str | None = None,
        mode: str = "auto_guard",
        waiting_for_marker: bool = False,
        on_pause: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        if mode not in DIRECT_MODES:
            raise ValueError(f"Estrategia de misión directa desconocida: {mode!r}")
        self.id = int(mission_id)
        self.route: dict[str, Any] | None = None
        self.mode = mode
        meta = DIRECT_MODES[mode]
        self._action = meta["action"]
        self._label = meta["label"]
        self._task = meta["task"]
        self.settings = settings
        self.gateway = gateway
        self.db = db
        self.source = source
        self._on_pause = on_pause
        self.started_mono = time.monotonic() if started_mono is None else float(started_mono)
        self.started_at = started_at or utc_now_iso()
        self._zones_info = list(zones_info)

        self._avoid: list[dict[str, Any]] = []
        for zone in zones:
            if zone.get("type") != "avoid":
                continue
            pts = [(float(p[0]), float(p[1])) for p in zone.get("points", [])]
            if len(pts) < 3:
                continue
            try:
                poly = Polygon(pts)
                if not poly.is_valid:
                    poly = poly.buffer(0)
                if poly.is_empty:
                    continue
            except Exception:
                continue
            self._avoid.append(
                {
                    "id": str(zone.get("id", "")),
                    "name": str(zone.get("name") or "Zona de evitar"),
                    "color": str(zone.get("color") or "#ef4444"),
                    "poly": poly,
                }
            )

        r = float(settings.robot_radius_m)
        avoid_margin = float(settings.avoid_margin_m)
        guard_margin = float(settings.guard_margin_m)
        self._buffer_base = r + avoid_margin
        self._trigger = self._buffer_base + guard_margin
        self._danger = r + max(0.03, avoid_margin * 0.5)
        duration_min = float(getattr(settings, meta["duration_setting"]))
        self._duration_s = max(1.0, duration_min * 60.0)
        self._base_message = (
            f"{self._task} en curso; vigilando zonas de evitar."
            if self._avoid
            else f"{self._task} en curso."
        )
        self._waiting_message = (
            f"{self._task} en curso; esperando marcador ArUco para vigilar zonas de evitar."
            if self._avoid
            else f"{self._task} en curso; esperando marcador ArUco."
        )

        self._lock = threading.RLock()
        self._state = "running"
        self._pause_reason: str | None = None
        self._waiting_for_marker = bool(waiting_for_marker)
        self._message = self._waiting_message if self._waiting_for_marker else self._base_message
        self._ended_at: str | None = None
        self._active_accum = 0.0
        self._running_since = self.started_mono
        self._final_elapsed: float | None = None
        self._prev_pose: Pose | None = None
        self._last_pose_mono = self.started_mono
        self._prev_avoid_dist: dict[int, float] = {}
        self._distance_travelled_m = 0.0
        self._guard_interventions = 0
        self._last_action: str | None = None
        self._last_error: str | None = None
        self._dock_status: str | None = None
        self._finished = False
        self._pending_db: dict[str, Any] | None = None

    # ------------------------------------------------------------------ estado
    @property
    def state(self) -> str:
        with self._lock:
            return self._state

    @property
    def is_active(self) -> bool:
        with self._lock:
            return self._state in ("running", "paused")

    @property
    def is_running(self) -> bool:
        with self._lock:
            return self._state == "running"

    @property
    def avoid_count(self) -> int:
        return len(self._avoid)

    def _elapsed_locked(self, now_mono: float) -> float:
        if self._final_elapsed is not None:
            return self._final_elapsed
        if self._state == "running":
            return self._active_accum + max(0.0, now_mono - self._running_since)
        return self._active_accum

    def snapshot(self, now_mono: float | None = None) -> dict[str, Any]:
        now_mono = time.monotonic() if now_mono is None else float(now_mono)
        with self._lock:
            state = self._state
            elapsed = self._elapsed_locked(now_mono)
            progress = max(0.0, min(100.0, 100.0 * elapsed / self._duration_s))
            remaining = max(0.0, self._duration_s - elapsed)
            if state == "completed":
                progress = 100.0
                eta_s: float | None = 0.0
            elif state == "running":
                eta_s = round(remaining, 1)
            else:
                eta_s = None
            return {
                "id": self.id,
                "mode": self.mode,
                "state": state,
                "active": state in ("running", "paused"),
                "pause_reason": self._pause_reason,
                "message": self._message,
                "source": self.source,
                "started_at": self.started_at,
                "ended_at": self._ended_at,
                "zones": self._zones_info,
                "zone_ids": [str(z.get("id")) for z in self._zones_info],
                "waypoint_index": 0,
                "waypoints_total": 0,
                "lanes_done": 0,
                "lanes_total": 0,
                "progress_pct": round(progress, 1),
                "coverage_pct": 0.0,
                "distance_total_m": 0.0,
                "distance_done_m": round(self._distance_travelled_m, 2),
                "distance_travelled_m": round(self._distance_travelled_m, 2),
                "coverage_total_m": 0.0,
                "coverage_done_m": 0.0,
                "elapsed_s": round(elapsed, 1),
                "eta_s": eta_s,
                "duration_s": round(self._duration_s, 1),
                "guard_interventions": self._guard_interventions,
                "avoid_zones_total": len(self._avoid),
                "avoid_zones": [
                    {"id": z["id"], "name": z["name"], "color": z["color"]} for z in self._avoid
                ],
                "target": None,
                "auto_dock": self.settings.auto_dock_on_complete,
                "dock_status": self._dock_status,
                "waiting_for_marker": self._waiting_for_marker,
                "last_action": self._last_action,
                "last_error": self._last_error,
            }

    # ------------------------------------------------------------- finalización
    def _finish_locked(self, status: str, message: str, now_mono: float) -> None:
        self._final_elapsed = self._elapsed_locked(now_mono)
        self._state = status
        self._message = message
        self._ended_at = utc_now_iso()
        self._prev_avoid_dist = {}
        if not self._finished:
            self._finished = True
            self._pending_db = {
                "status": status,
                "ended_at": self._ended_at,
                "distance_m": self._distance_travelled_m,
                "coverage_m": 0.0,
                "duration_s": self._final_elapsed,
                "message": message,
            }

    def _flush_db(self) -> None:
        with self._lock:
            pending = self._pending_db
            self._pending_db = None
        if pending:
            try:
                self.db.finish_mission(self.id, **pending)
            except Exception:  # pragma: no cover
                log.exception("No se pudo guardar el fin de la misión %s", self.id)

    def _handle_completion(self) -> None:
        with self._lock:
            if self._dock_status is not None or self._state != "completed":
                return
            should_dock = bool(self.settings.auto_dock_on_complete)
            self._dock_status = "sending" if should_dock else "not_requested"
            if not should_dock:
                self._message = f"{self._task} completada."
                return
            self._message = f"{self._task} completada. Enviando orden de regreso a la base…"
        result = self.gateway.send("dock", source="mission", force=True)
        with self._lock:
            if result.ok:
                self._dock_status = "sent"
                self._message = f"{self._task} completada. Regresando a la base."
            else:
                self._dock_status = "error"
                self._message = (
                    f"{self._task} completada, pero no se pudo enviar «Volver a la base»: {result.detail}"
                )
                self._last_error = result.detail

    # ------------------------------------------------------------------ acciones
    def _emit_pause_alert(self, snapshot: dict[str, Any]) -> None:
        callback = self._on_pause
        if callback is None:
            return
        try:
            callback(snapshot)
        except Exception:  # pragma: no cover - una alerta nunca debe tumbar la misión
            log.exception("No se pudo notificar la pausa de la misión %s", self.id)

    def pause(
        self,
        reason: str = "user",
        message: str | None = None,
        now_mono: float | None = None,
    ) -> dict[str, Any]:
        now_mono = time.monotonic() if now_mono is None else float(now_mono)
        with self._lock:
            if self._state != "running":
                raise ValueError("La misión no está en marcha.")
            self._active_accum = self._elapsed_locked(now_mono)
            self._state = "paused"
            self._pause_reason = reason
            self._message = message or f"{self._task} en pausa."
            self._prev_pose = None
            self._prev_avoid_dist = {}
        result = self.gateway.send("pause", source="safety", force=True)
        with self._lock:
            if not result.ok:
                self._last_error = result.detail
        snapshot = self.snapshot(now_mono)
        self._emit_pause_alert(snapshot)
        return snapshot

    def _pause_for_lost_marker(self, now_mono: float) -> None:
        with self._lock:
            if self._state != "running":
                return
            self._active_accum = self._elapsed_locked(now_mono)
            self._state = "paused"
            self._pause_reason = "marker_lost"
            self._message = f"Marcador ArUco perdido: {self._label} en pausa por seguridad."
            self._prev_pose = None
            self._prev_avoid_dist = {}
        result = self.gateway.send("pause", source="safety", force=True)
        with self._lock:
            if not result.ok:
                self._last_error = result.detail
        self._emit_pause_alert(self.snapshot(now_mono))

    def resume(self, *, pose_available: bool, now_mono: float | None = None) -> dict[str, Any]:
        now_mono = time.monotonic() if now_mono is None else float(now_mono)
        with self._lock:
            if self._state != "paused":
                raise ValueError("La misión no está pausada.")
            if not pose_available and not self._waiting_for_marker:
                raise ValueError("El marcador ArUco aún no es visible. Acerca la barredora a la cámara.")
            self._waiting_for_marker = self._waiting_for_marker and not pose_available
            self._prev_pose = None
            self._prev_avoid_dist = {}
            self._last_pose_mono = now_mono
            self._last_error = None

        # Para reanudar se vuelve a activar la función nativa de la barredora.
        result = self.gateway.send(self._action, source="mission", force=True)
        if not result.ok:
            with self._lock:
                self._last_error = result.detail
            raise ValueError(f"No se pudo reanudar {self._label} en la barredora: {result.detail}")

        with self._lock:
            if self._state != "paused":
                return self.snapshot(now_mono)
            self._state = "running"
            self._pause_reason = None
            self._running_since = now_mono
            self._message = self._waiting_message if self._waiting_for_marker else self._base_message
            return self.snapshot(now_mono)

    def abort(
        self,
        message: str = "Misión cancelada",
        *,
        source: str = "user_abort",
        now_mono: float | None = None,
    ) -> bool:
        now_mono = time.monotonic() if now_mono is None else float(now_mono)
        cancel_dock = source == "user_abort"
        base_message = message.rstrip().rstrip(".")
        with self._lock:
            if self._state in TERMINAL_STATES:
                return False
            if cancel_dock:
                self._dock_status = "sending"
                self._finish_locked("aborted", f"{base_message}. Regresando a la base.", now_mono)
            else:
                self._finish_locked("aborted", message, now_mono)
        self._flush_db()
        # Cancelar una limpieza manda la barredora a la base. La parada de
        # emergencia y el apagado del servidor mantienen la pausa de seguridad.
        action = "dock" if cancel_dock else "pause"
        result = self.gateway.send(action, source=source, force=True)
        with self._lock:
            if cancel_dock:
                if result.ok:
                    self._dock_status = "sent"
                    self._message = f"{base_message}. Regresando a la base."
                else:
                    self._dock_status = "error"
                    self._last_error = result.detail
                    self._message = (
                        f"{base_message}, pero no se pudo enviar «Volver a la base»: {result.detail}"
                    )
            elif not result.ok:
                self._last_error = result.detail
        return True

    # -------------------------------------------------------------------- guardia
    def _evaluate_guard_locked(self, pose: Pose) -> tuple[str, str] | None:
        if not self._avoid:
            return None
        point = Point(pose.x, pose.y)
        best: tuple[float, str, str] | None = None
        new_dists: dict[int, float] = {}
        for idx, entry in enumerate(self._avoid):
            poly: Polygon = entry["poly"]
            d = float(poly.distance(point))
            new_dists[idx] = d
            if d > self._trigger:
                continue
            prev_d = self._prev_avoid_dist.get(idx)
            approaching = prev_d is not None and d < prev_d - 0.001
            action: str | None = None
            if d <= self._danger or poly.contains(point):
                action = "backward"
            else:
                nearest = nearest_points(poly, point)[0]
                ax, ay = pose.x - float(nearest.x), pose.y - float(nearest.y)
                desired = normalize_deg(pose.yaw_deg + 180.0) if (abs(ax) < 1e-9 and abs(ay) < 1e-9) else heading_deg(ax, ay)
                err = angle_difference_deg(desired, pose.yaw_deg)
                if abs(err) > 40.0:
                    action = "turn_right" if err > 0 else "turn_left"
                elif approaching and d <= self._buffer_base:
                    action = "backward"
            if action is not None and (best is None or d < best[0]):
                best = (d, action, entry["name"])
        self._prev_avoid_dist = new_dists
        if best is None:
            return None
        return best[1], best[2]

    # -------------------------------------------------------------------- tick
    def tick(self, pose: Pose | None, now_mono: float | None = None) -> None:
        now_mono = time.monotonic() if now_mono is None else float(now_mono)
        if pose is None:
            due = False
            finished_without_pose = False
            with self._lock:
                if self._state != "running":
                    return
                self._prev_pose = None
                if self._elapsed_locked(now_mono) >= self._duration_s:
                    self._finish_locked("completed", f"{self._task} completada", now_mono)
                    finished_without_pose = True
                elif not self._waiting_for_marker:
                    due = (now_mono - self._last_pose_mono) >= self.settings.lost_timeout_s
            if finished_without_pose:
                self._flush_db()
                self._handle_completion()
                return
            if due:
                self._pause_for_lost_marker(now_mono)
            return

        finished_now = False
        threat: tuple[str, str] | None = None
        with self._lock:
            if self._state != "running":
                return
            if self._waiting_for_marker:
                self._waiting_for_marker = False
                self._message = self._base_message
            self._last_pose_mono = now_mono
            if self._prev_pose is not None:
                step = distance((self._prev_pose.x, self._prev_pose.y), (pose.x, pose.y))
                if 0.0 < step < 0.6:
                    self._distance_travelled_m += step
            self._prev_pose = pose

            if self._elapsed_locked(now_mono) >= self._duration_s:
                self._finish_locked("completed", f"{self._task} completada", now_mono)
                finished_now = True
            else:
                # Evaluamos siempre para mantener actualizadas las distancias;
                # solo se envía comando cuando el cooldown global lo permite.
                threat = self._evaluate_guard_locked(pose)

        if finished_now:
            self._flush_db()
            self._handle_completion()
            return

        if threat is None:
            return
        if self.gateway.remaining_cooldown() > 1e-6:
            return
        action, zone_name = threat
        result = self.gateway.send(action, source="guard")
        with self._lock:
            if self._state == "running":
                if result.ok:
                    self._guard_interventions += 1
                    self._last_action = action
                    self._last_error = None
                    label = IR_ACTION_LABELS.get(action, action).lower()
                    self._message = f"{self._label} en curso · {label} por zona de evitar «{zone_name}»"
                elif result.status != "cooldown":
                    self._last_error = result.detail
