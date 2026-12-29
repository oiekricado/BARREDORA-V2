import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link } from "react-router-dom";
import {
  AlertTriangle,
  CheckCircle2,
  CircleStop,
  Clock,
  Crosshair,
  Home,
  Info,
  Layers,
  Loader2,
  MapPin,
  Pause,
  Play,
  RefreshCw,
  Route,
  Ruler,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  Timer,
  XCircle,
} from "lucide-react";
import { errorMessage, pauseMission, planRoute, resumeMission, abortMission, startMission } from "../api";
import { useApp } from "../AppContext";
import { useToast } from "../toast";
import type { MissionState, RouteSummary, Zone } from "../types";
import {
  cx,
  fmtClock,
  fmtDistance,
  fmtDuration,
  fmtNumber,
  missionStateLabel,
  zoneArea,
} from "../utils";

function ZoneDots({ zones, selected, disabled, onToggle }: {
  zones: Zone[];
  selected: string[];
  disabled: boolean;
  onToggle: (id: string) => void;
}) {
  return (
    <div className="zone-chip-row">
      {zones.map((zone) => {
        const isSelected = selected.includes(zone.id);
        return (
          <button
            key={zone.id}
            type="button"
            className={cx("zone-chip", isSelected && "selected", disabled && "is-disabled")}
            style={{ "--zone-color": zone.color } as React.CSSProperties}
            onClick={() => onToggle(zone.id)}
            disabled={disabled}
            aria-pressed={isSelected}
          >
            <span className="zone-chip-dot" style={{ background: zone.color }} />
            <span className="zone-chip-name">{zone.name}</span>
            <span className="zone-chip-area">{fmtNumber(zoneArea(zone))} m²</span>
          </button>
        );
      })}
    </div>
  );
}

function ActiveMission({
  mission,
  markerDetected,
  onPause,
  onResume,
  onAbort,
  pendingAction,
}: {
  mission: MissionState;
  markerDetected: boolean;
  onPause: () => void;
  onResume: () => void;
  onAbort: () => void;
  pendingAction: string | null;
}) {
  const running = mission.state === "running";
  const markerLost = mission.pause_reason === "marker_lost";
  const canResume = markerDetected || Boolean(mission.waiting_for_marker);
  return (
    <div className="mission-active">
      <div className="mission-progress-head">
        <div>
          <span className="section-kicker">{running ? "Limpiando ahora" : "Misión en pausa"}</span>
          <div className="mission-percent">
            <strong>{Math.round(mission.progress_pct)}%</strong>
            <span>de la ruta completada</span>
          </div>
        </div>
        <div className="mission-progress-ring" aria-hidden="true">
          <svg viewBox="0 0 72 72" width="72" height="72">
            <circle cx="36" cy="36" r="30" fill="none" stroke="rgba(148,163,184,0.16)" strokeWidth="7" />
            <circle
              cx="36"
              cy="36"
              r="30"
              fill="none"
              stroke={running ? "#ff8a3d" : "#fbbf24"}
              strokeWidth="7"
              strokeLinecap="round"
              strokeDasharray={`${(mission.progress_pct / 100) * 188.5} 188.5`}
              transform="rotate(-90 36 36)"
            />
          </svg>
          <span>{Math.round(mission.coverage_pct)}%</span>
        </div>
      </div>

      <div className="progress-track" role="progressbar" aria-valuenow={Math.round(mission.progress_pct)} aria-valuemin={0} aria-valuemax={100}>
        <span style={{ width: `${Math.max(2, mission.progress_pct)}%` }} />
      </div>

      <div className="mission-message">
        {running ? <Sparkles size={16} /> : markerLost ? <AlertTriangle size={16} /> : <Pause size={16} />}
        <span>{mission.message}</span>
      </div>

      {markerLost && !running && (
        <div className="inline-alert warning">
          <Crosshair size={16} />
          <span>
            El marcador ArUco dejó de verse y la barredora se detuvo. Vuelve a colocarla dentro de la vista de la
            cámara para reanudar.
          </span>
        </div>
      )}
      {!running && !markerLost && (
        <div className="inline-alert info">
          <Pause size={15} />
          <span>La barredora está detenida. Puedes reanudar cuando quieras.</span>
        </div>
      )}

      <div className="metric-grid four">
        <div className="metric">
          <Timer size={16} />
          <span>Transcurrido</span>
          <strong>{fmtDuration(mission.elapsed_s)}</strong>
        </div>
        <div className="metric">
          <Clock size={16} />
          <span>Restante aprox.</span>
          <strong>{fmtDuration(mission.eta_s)}</strong>
        </div>
        <div className="metric">
          <Layers size={16} />
          <span>Franjas</span>
          <strong>
            {mission.lanes_done} <small>/ {mission.lanes_total}</small>
          </strong>
        </div>
        <div className="metric">
          <Ruler size={16} />
          <span>Recorrido</span>
          <strong>
            {fmtNumber(mission.distance_done_m)} <small>/ {fmtNumber(mission.distance_total_m)} m</small>
          </strong>
        </div>
      </div>

      <div className="mission-zones-readonly">
        {mission.zones.map((zone) => (
          <span key={zone.id} className="zone-tag" style={{ "--zone-color": zone.color } as React.CSSProperties}>
            <span style={{ background: zone.color }} />
            {zone.name}
          </span>
        ))}
      </div>

      <div className="mission-actions">
        {running ? (
          <button className="btn btn-secondary btn-lg" onClick={onPause} disabled={pendingAction !== null}>
            {pendingAction === "pause" ? <Loader2 size={18} className="spin" /> : <Pause size={18} />}
            Pausar
          </button>
        ) : (
          <button
            className="btn btn-primary btn-lg"
            onClick={onResume}
            disabled={pendingAction !== null || !canResume}
            title={!canResume ? "El marcador ArUco debe ser visible para reanudar" : undefined}
          >
            {pendingAction === "resume" ? <Loader2 size={18} className="spin" /> : <Play size={18} />}
            Reanudar
          </button>
        )}
        <button className="btn btn-danger-ghost btn-lg" onClick={onAbort} disabled={pendingAction !== null}>
          {pendingAction === "abort" ? <Loader2 size={18} className="spin" /> : <CircleStop size={18} />}
          Cancelar y volver a la base
        </button>
      </div>
      {!running && !canResume && (
        <p className="hint-line">
          <Crosshair size={14} /> Reanudar se habilita cuando el marcador vuelve a detectarse.
        </p>
      )}
      <p className="hint-line">
        <Home size={14} /> Cancelar envía la barredora a la base; la parada de emergencia la detiene en el sitio.
      </p>
    </div>
  );
}

function ActiveAutoMission({
  mission,
  markerDetected,
  avoidZones,
  onPause,
  onResume,
  onAbort,
  pendingAction,
}: {
  mission: MissionState;
  markerDetected: boolean;
  avoidZones: Zone[];
  onPause: () => void;
  onResume: () => void;
  onAbort: () => void;
  pendingAction: string | null;
}) {
  const running = mission.state === "running";
  const markerLost = mission.pause_reason === "marker_lost";
  const canResume = markerDetected || Boolean(mission.waiting_for_marker);
  const spot = mission.mode === "spot";
  const shortLabel = spot ? "Punto" : "AUTO";
  const taskLabel = spot ? "Limpieza por punto" : "AUTO supervisado";
  const progress = Math.min(100, Math.max(0, mission.progress_pct));
  const zones = mission.avoid_zones ?? avoidZones;
  return (
    <div className="mission-active">
      <div className="mission-progress-head">
        <div>
          <span className="section-kicker">
            {running ? taskLabel : markerLost ? `${shortLabel} en pausa de seguridad` : `${shortLabel} en pausa`}
          </span>
          <div className="mission-percent">
            <strong>{fmtClock(mission.elapsed_s)}</strong>
            <span>de {fmtDuration(mission.duration_s)}</span>
          </div>
        </div>
        <div className="mission-progress-ring" aria-hidden="true">
          <svg viewBox="0 0 72 72" width="72" height="72">
            <circle cx="36" cy="36" r="30" fill="none" stroke="rgba(148,163,184,0.16)" strokeWidth="7" />
            <circle
              cx="36"
              cy="36"
              r="30"
              fill="none"
              stroke={running ? "#ff8a3d" : "#fbbf24"}
              strokeWidth="7"
              strokeLinecap="round"
              strokeDasharray={`${(progress / 100) * 188.5} 188.5`}
              transform="rotate(-90 36 36)"
            />
          </svg>
          <span>{Math.round(progress)}%</span>
        </div>
      </div>

      <div className="progress-track" role="progressbar" aria-valuenow={Math.round(progress)} aria-valuemin={0} aria-valuemax={100}>
        <span style={{ width: `${Math.max(2, progress)}%` }} />
      </div>

      <div className="mission-message">
        {running ? <ShieldCheck size={16} /> : markerLost ? <AlertTriangle size={16} /> : <Pause size={16} />}
        <span>{mission.message}</span>
      </div>

      {markerLost && !running && (
        <div className="inline-alert warning">
          <Crosshair size={16} />
          <span>
            El marcador ArUco dejó de verse y la barredora se detuvo. Vuelve a colocarla en cámara y pulsa Reanudar:
            se enviará de nuevo la función {shortLabel}.
          </span>
        </div>
      )}
      {!running && !markerLost && (
        <div className="inline-alert info">
          <Pause size={15} />
          <span>La barredora está detenida. Al reanudar se vuelve a enviar la función {shortLabel}.</span>
        </div>
      )}

      <div className="metric-grid four">
        <div className="metric">
          <Timer size={16} />
          <span>Transcurrido</span>
          <strong>{fmtDuration(mission.elapsed_s)}</strong>
        </div>
        <div className="metric">
          <Clock size={16} />
          <span>Restante</span>
          <strong>{fmtDuration(mission.eta_s)}</strong>
        </div>
        <div className="metric">
          <ShieldCheck size={16} />
          <span>Intervenciones</span>
          <strong>{mission.guard_interventions ?? 0}</strong>
        </div>
        <div className="metric">
          <Layers size={16} />
          <span>Zonas de evitar</span>
          <strong>{mission.avoid_zones_total ?? zones.length}</strong>
        </div>
      </div>

      <div className="mission-zones-readonly">
        {zones.length > 0 ? (
          zones.map((zone) => (
            <span key={zone.id} className="zone-tag" style={{ "--zone-color": zone.color || "#ef4444" } as React.CSSProperties}>
              <span style={{ background: zone.color || "#ef4444" }} />
              {zone.name}
            </span>
          ))
        ) : (
          <span className="hint-line">
            <Info size={14} /> Sin zonas de evitar: la barredora limpia en {shortLabel} sin intervenciones de la app.
          </span>
        )}
      </div>

      <div className="mission-actions">
        {running ? (
          <button className="btn btn-secondary btn-lg" onClick={onPause} disabled={pendingAction !== null}>
            {pendingAction === "pause" ? <Loader2 size={18} className="spin" /> : <Pause size={18} />}
            Pausar
          </button>
        ) : (
          <button
            className="btn btn-primary btn-lg"
            onClick={onResume}
            disabled={pendingAction !== null || !canResume}
            title={!canResume ? "El marcador ArUco debe ser visible para reanudar" : undefined}
          >
            {pendingAction === "resume" ? <Loader2 size={18} className="spin" /> : <Play size={18} />}
            Reanudar
          </button>
        )}
        <button className="btn btn-danger-ghost btn-lg" onClick={onAbort} disabled={pendingAction !== null}>
          {pendingAction === "abort" ? <Loader2 size={18} className="spin" /> : <CircleStop size={18} />}
          Cancelar y volver a la base
        </button>
      </div>
      {!running && !canResume && (
        <p className="hint-line">
          <Crosshair size={14} /> Reanudar se habilita cuando el marcador vuelve a detectarse.
        </p>
      )}
      <p className="hint-line">
        <Home size={14} /> Cancelar envía la barredora a la base; la parada de emergencia la detiene en el sitio.
      </p>
    </div>
  );
}

function TerminalMission({ mission, onDismiss }: { mission: MissionState; onDismiss: () => void }) {
  const completed = mission.state === "completed";
  const aborted = mission.state === "aborted";
  const direct = mission.mode !== "route";
  const spot = mission.mode === "spot";
  const title = completed
    ? spot
      ? "¡Limpieza por punto completada!"
      : mission.mode === "auto_guard"
        ? "¡Limpieza AUTO completada!"
        : "¡Limpieza completada!"
    : aborted
      ? "Misión cancelada"
      : "La misión no pudo completarse";
  const Icon = completed ? CheckCircle2 : aborted ? XCircle : ShieldAlert;
  return (
    <div className={cx("mission-terminal", completed ? "is-success" : aborted ? "is-aborted" : "is-error")}>
      <div className="terminal-head">
        <span className="terminal-icon">
          <Icon size={26} />
        </span>
        <div>
          <h3>{title}</h3>
          <p>{mission.message}</p>
        </div>
      </div>

      <div className="metric-grid four">
        <div className="metric">
          <Timer size={16} />
          <span>Duración</span>
          <strong>{fmtDuration(mission.elapsed_s)}</strong>
        </div>
        <div className="metric">
          <Route size={16} />
          <span>Recorrido</span>
          <strong>{fmtDistance(mission.distance_travelled_m)}</strong>
        </div>
        {direct ? (
          <>
            <div className="metric">
              <ShieldCheck size={16} />
              <span>Intervenciones</span>
              <strong>{mission.guard_interventions ?? 0}</strong>
            </div>
            <div className="metric">
              <Layers size={16} />
              <span>Zonas de evitar</span>
              <strong>{mission.avoid_zones_total ?? 0}</strong>
            </div>
          </>
        ) : (
          <>
            <div className="metric">
              <Crosshair size={16} />
              <span>Cobertura</span>
              <strong>{Math.round(mission.coverage_pct)}%</strong>
            </div>
            <div className="metric">
              <Layers size={16} />
              <span>Franjas</span>
              <strong>
                {mission.lanes_done} <small>/ {mission.lanes_total}</small>
              </strong>
            </div>
          </>
        )}
      </div>

      {mission.dock_status && mission.dock_status !== "not_requested" && (
        <div className={cx("dock-note", mission.dock_status === "error" && "error")}>
          <Home size={16} />
          {mission.dock_status === "sent" || mission.dock_status === "sending"
            ? "Orden de regreso a la base enviada."
            : mission.dock_status === "error"
              ? "No se pudo enviar la orden de regreso a la base."
              : ""}
        </div>
      )}
      {mission.last_error && !completed && (
        <div className="inline-alert warning compact">
          <AlertTriangle size={15} />
          <span>{mission.last_error}</span>
        </div>
      )}
      <button className="btn btn-primary btn-lg btn-full" onClick={onDismiss}>
        <Sparkles size={18} />
        Preparar otra limpieza
      </button>
    </div>
  );
}

export function MissionCard() {
  const { state, zones, calibration, settings, syncState } = useApp();
  const toast = useToast();
  const cleanZones = useMemo(() => zones.filter((z) => z.type === "clean"), [zones]);
  const avoidZones = useMemo(() => zones.filter((z) => z.type === "avoid"), [zones]);
  const zonesKey = cleanZones.map((z) => z.id).join("|");

  const [selected, setSelected] = useState<string[]>(() => cleanZones.map((z) => z.id));
  const [dismissedId, setDismissedId] = useState<number | null>(null);
  const [planning, setPlanning] = useState(false);
  const [starting, setStarting] = useState(false);
  const [pendingAction, setPendingAction] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const planTimer = useRef<number | null>(null);

  const mission = state.mission;
  const active = Boolean(mission?.active);
  const showTerminal = Boolean(mission && !mission.active && mission.id !== dismissedId);
  const calibrated = calibration.calibration !== null;
  const autoMode = settings.cleaning_mode === "auto_guard";
  const spotMode = settings.cleaning_mode === "spot";
  const directMode = autoMode || spotMode;
  const directLabel = spotMode ? "Punto" : "AUTO";
  const directTask = spotMode ? "Limpieza por punto" : "Limpieza AUTO";
  const activeDirectLabel = mission?.mode === "spot" ? "Punto" : "AUTO";

  useEffect(() => {
    setSelected((prev) => {
      const next = cleanZones.map((z) => z.id);
      return prev.join("|") === next.join("|") ? prev : next;
    });
    if (!cleanZones.length) setError(null);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [zonesKey]);

  const requestPlan = useCallback(
    async (ids: string[], notifyError: boolean) => {
      if (directMode || !calibration.calibration || ids.length === 0 || active || state.busy) return;
      setPlanning(true);
      if (notifyError) setError(null);
      try {
        await planRoute(ids);
        setError(null);
        await syncState();
      } catch (err) {
        const message = errorMessage(err);
        setError(message);
        if (notifyError) toast.error(message);
      } finally {
        setPlanning(false);
      }
    },
    [directMode, calibration.calibration, active, state.busy, syncState, toast],
  );

  const selectedKey = selected.join("|");
  useEffect(() => {
    if (directMode || active || !calibrated || selected.length === 0) return;
    if (planTimer.current) window.clearTimeout(planTimer.current);
    planTimer.current = window.setTimeout(() => {
      void requestPlan(selected, false);
    }, 260);
    return () => {
      if (planTimer.current) window.clearTimeout(planTimer.current);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedKey, zonesKey, calibrated, active, state.busy, state.tracking.detected, calibration.calibration?.updated_at, directMode]);

  const preview: RouteSummary | null =
    !directMode && !active && state.route && !state.route.active ? state.route : null;
  const previewMatches = Boolean(
    preview && [...(preview.zone_ids ?? [])].sort().join("|") === [...selected].sort().join("|"),
  );
  const canStart =
    calibrated &&
    (state.tracking.detected || Boolean(settings.allow_start_without_marker)) &&
    state.adapter.ready &&
    !starting &&
    !state.busy &&
    !state.reconfiguring &&
    (directMode || (!planning && selected.length > 0));
  const directDurationS = Math.max(
    0,
    Number(spotMode ? settings.spot_clean_duration_min : settings.auto_clean_duration_min) * 60,
  );

  function toggleZone(id: string) {
    if (active || state.busy) return;
    if (selected.includes(id)) {
      if (selected.length <= 1) {
        toast.info("Debe haber al menos una zona de limpieza seleccionada.");
        return;
      }
      setSelected(selected.filter((z) => z !== id));
    } else {
      setSelected([...selected, id]);
    }
    setError(null);
  }

  async function handleStart() {
    if (!canStart) return;
    setStarting(true);
    setError(null);
    try {
      const ids = directMode ? (spotMode ? [] : cleanZones.map((z) => z.id)) : selected;
      const result = await startMission(ids);
      setDismissedId(null);
      await syncState();
      const waiting = "Sin marcador visible: la misión esperará a detectarlo.";
      if (directMode) {
        toast.success(
          `${directTask} iniciada · ${fmtDuration(directDurationS)}.${result.mission.waiting_for_marker ? ` ${waiting}` : ""}`,
        );
      } else {
        toast.success(
          `Limpieza iniciada · ${result.mission.waypoints_total} tramos planificados.${result.mission.waiting_for_marker ? ` ${waiting}` : ""}`,
        );
      }
    } catch (err) {
      const message = errorMessage(err);
      setError(message);
      toast.error(message);
    } finally {
      setStarting(false);
    }
  }

  async function handlePause() {
    setPendingAction("pause");
    try {
      await pauseMission();
      await syncState();
    } catch (err) {
      toast.error(errorMessage(err));
    } finally {
      setPendingAction(null);
    }
  }

  async function handleResume() {
    setPendingAction("resume");
    try {
      await resumeMission();
      await syncState();
      toast.success(
        activeDirectLabel && mission?.mode !== "route"
          ? `${activeDirectLabel === "Punto" ? "Limpieza por punto" : "Limpieza AUTO"} reanudada.`
          : "Misión reanudada.",
      );
    } catch (err) {
      toast.error(errorMessage(err));
    } finally {
      setPendingAction(null);
    }
  }

  async function handleAbort() {
    setPendingAction("abort");
    try {
      const result = await abortMission();
      await syncState();
      if (result.aborted) toast.info("Misión cancelada. Enviando la barredora a la base.");
    } catch (err) {
      toast.error(errorMessage(err));
    } finally {
      setPendingAction(null);
    }
  }

  const badge = active ? (
    <span className={cx("badge", mission?.state === "paused" ? "badge-amber" : "badge-orange")}>
      <span className="badge-dot" />
      {mission?.state === "running" && mission.mode !== "route"
        ? mission.waiting_for_marker
          ? "Esperando marcador"
          : `${mission.mode === "spot" ? "Punto" : "AUTO"} en curso`
        : missionStateLabel(mission?.state)}
    </span>
  ) : showTerminal && mission ? (
    <span className={cx("badge", mission.state === "completed" ? "badge-green" : mission.state === "aborted" ? "badge-slate" : "badge-red")}>
      {missionStateLabel(mission.state)}
    </span>
  ) : (
    <span className="badge badge-slate">{directMode ? (spotMode ? "Punto" : "AUTO") : "Vista previa"}</span>
  );

  return (
    <section className="card mission-card">
      <div className="card-head">
        <div className="card-title-wrap">
          <span className={cx("icon-badge", directMode ? "blue" : "teal")}>
            {spotMode ? <MapPin size={19} /> : autoMode ? <ShieldCheck size={19} /> : <Route size={19} />}
          </span>
          <div>
            <h2>
              {spotMode ? "Limpieza por punto" : autoMode ? "Limpieza AUTO supervisada" : "Misión de limpieza"}
            </h2>
            <p>
              {spotMode
                ? "La barredora limpia en modo Punto; las flechas solo la alejan de las zonas de evitar."
                : autoMode
                  ? "La barredora limpia en modo AUTO; las flechas solo la alejan de las zonas de evitar."
                  : "Ruta en franjas paralelas, zona por zona, con regreso a la base."}
            </p>
          </div>
        </div>
        {badge}
      </div>

      {!calibrated ? (
        <div className="empty-state">
          <span className="empty-icon">
            <Crosshair size={26} />
          </span>
          <h3>Calibra la cámara para empezar</h3>
          <p>
            Marca las cuatro esquinas del área de trabajo y define sus medidas reales. A partir de ahí podrás
            delimitar zonas y planificar rutas.
          </p>
          <Link to="/configuracion" className="btn btn-primary">
            Ir a calibración
          </Link>
        </div>
      ) : active && mission ? (
        mission.mode !== "route" ? (
          <ActiveAutoMission
            mission={mission}
            markerDetected={state.tracking.detected}
            avoidZones={avoidZones}
            onPause={handlePause}
            onResume={handleResume}
            onAbort={handleAbort}
            pendingAction={pendingAction}
          />
        ) : (
          <ActiveMission
            mission={mission}
            markerDetected={state.tracking.detected}
            onPause={handlePause}
            onResume={handleResume}
            onAbort={handleAbort}
            pendingAction={pendingAction}
          />
        )
      ) : showTerminal && mission ? (
        <TerminalMission mission={mission} onDismiss={() => setDismissedId(mission.id)} />
      ) : directMode ? (
        <div className="mission-setup">
          <div className="auto-intro">
            <span className="auto-intro-icon">
              {spotMode ? <MapPin size={22} /> : <ShieldCheck size={22} />}
            </span>
            <div>
              <strong>
                {spotMode
                  ? "La barredora limpia con su propia función Punto (PIN)"
                  : "La barredora limpia con su propia función AUTO"}
              </strong>
              <span>
                La app no la conduce por una ruta: activa la función {directLabel}, vigila las zonas de evitar y la
                regresa a la base al terminar el tiempo.
              </span>
            </div>
          </div>

          <div className="field-block">
            <div className="field-block-head">
              <span className="field-label">Zonas de evitar vigiladas</span>
              <span className="field-help">
                {avoidZones.length > 0
                  ? `${avoidZones.length} zona${avoidZones.length === 1 ? "" : "s"} · las flechas solo se usan aquí`
                  : "Sin zonas de evitar configuradas"}
              </span>
            </div>
            {avoidZones.length > 0 ? (
              <div className="zone-chip-row">
                {avoidZones.map((zone) => (
                  <span
                    key={zone.id}
                    className="zone-chip static"
                    style={{ "--zone-color": zone.color || "#ef4444" } as React.CSSProperties}
                  >
                    <span className="zone-chip-dot" style={{ background: zone.color || "#ef4444" }} />
                    <span className="zone-chip-name">{zone.name}</span>
                    <span className="zone-chip-area">{fmtNumber(zoneArea(zone))} m²</span>
                  </span>
                ))}
              </div>
            ) : (
              <div className="inline-alert info compact">
                <Info size={15} />
                <span>
                  No hay zonas de evitar: la barredora limpiará en {directLabel} sin que la app envíe flechas. Puedes
                  dibujarlas en <Link to="/zonas">Zonas y rutas</Link>.
                </span>
              </div>
            )}
          </div>

          <div className="route-preview">
            <div className="route-preview-head">
              <span className="section-kicker">
                {spotMode ? "Plan de limpieza por punto" : "Plan de limpieza AUTO"}
              </span>
              <span className="route-origin">
                <ShieldCheck size={13} /> Guardia de zonas de evitar
              </span>
            </div>
            <div className="auto-stats">
              <div>
                <span>Duración programada</span>
                <strong>{fmtDuration(directDurationS)}</strong>
              </div>
              <div>
                <span>Zonas de evitar</span>
                <strong>{avoidZones.length}</strong>
              </div>
              <div>
                <span>Direccionales</span>
                <strong>Solo guardia</strong>
              </div>
              <div>
                <span>Al terminar</span>
                <strong>{settings.auto_dock_on_complete ? "Volver a la base" : "Se queda donde esté"}</strong>
              </div>
            </div>
          </div>

          {error && (
            <div className="inline-alert danger">
              <AlertTriangle size={16} />
              <span>{error}</span>
            </div>
          )}
          {!state.tracking.detected &&
            (settings.allow_start_without_marker ? (
              <div className="inline-alert info compact">
                <Crosshair size={16} />
                <span>
                  No veo el marcador ArUco. Puedes iniciar igualmente: la misión esperará a detectarlo para vigilar las
                  zonas de evitar; si se pierde después de verlo, se pausa por seguridad.
                </span>
              </div>
            ) : (
              <div className="inline-alert warning compact">
                <Crosshair size={16} />
                <span>No veo el marcador ArUco. Coloca la barredora dentro de la vista de la cámara para arrancar.</span>
              </div>
            ))}
          {!state.adapter.ready && (
            <div className="inline-alert warning compact">
              <AlertTriangle size={16} />
              <span>
                El control IR no está listo. Configura Home Assistant o el puente ESP32 en{" "}
                <Link to="/configuracion">Configuración</Link>.
              </span>
            </div>
          )}

          <div className="mission-actions">
            <button className="btn btn-primary btn-lg" onClick={handleStart} disabled={!canStart}>
              {starting ? <Loader2 size={19} className="spin" /> : <Play size={19} />}
              {starting
                ? "Iniciando…"
                : spotMode
                  ? "Iniciar limpieza por punto"
                  : "Iniciar AUTO supervisado"}
            </button>
          </div>
          <p className="hint-line">
            <Info size={14} />
            La barredora debe estar despierta. Se enviará la escena {directLabel}; izquierda/derecha/atrás solo se usarán
            si se acerca a una zona de evitar. Si el marcador no está visible, la misión espera a detectarlo; si se
            pierde después de haberlo visto, se pausa automáticamente.
          </p>
        </div>
      ) : cleanZones.length === 0 ? (
        <div className="empty-state">
          <span className="empty-icon">
            <Layers size={26} />
          </span>
          <h3>No hay zonas de limpieza</h3>
          <p>Dibuja al menos una zona de limpieza sobre la vista de la cámara para calcular una ruta.</p>
          <Link to="/zonas" className="btn btn-primary">
            Dibujar zonas
          </Link>
        </div>
      ) : (
        <div className="mission-setup">
          <div className="field-block">
            <div className="field-block-head">
              <span className="field-label">Zonas a limpiar</span>
              <span className="field-help">
                {selected.length} de {cleanZones.length} seleccionadas
                {avoidZones.length > 0 && ` · ${avoidZones.length} zona${avoidZones.length > 1 ? "s" : ""} de evitar`}
              </span>
            </div>
            <ZoneDots zones={cleanZones} selected={selected} disabled={state.busy || state.reconfiguring} onToggle={toggleZone} />
          </div>

          <div className={cx("route-preview", planning && "is-loading")}>
            <div className="route-preview-head">
              <span className="section-kicker">Ruta inteligente</span>
              {previewMatches && preview && (
                <span className="route-origin">
                  {preview.start_source === "dock" ? <Home size={13} /> : <Crosshair size={13} />}
                  {preview.start_source === "dock" ? "Inicio desde la base" : "Inicio desde la posición actual"}
                </span>
              )}
            </div>
            {planning ? (
              <div className="planning-row">
                <Loader2 size={18} className="spin" />
                <span>Calculando la mejor ruta…</span>
              </div>
            ) : previewMatches && preview ? (
              <>
                <div className="preview-stats">
                  <div>
                    <span>Distancia total</span>
                    <strong>{fmtNumber(preview.stats.distance_m)} m</strong>
                  </div>
                  <div>
                    <span>Franjas</span>
                    <strong>{preview.stats.lanes}</strong>
                  </div>
                  <div>
                    <span>Tiempo estimado</span>
                    <strong>{fmtDuration(preview.stats.estimated_seconds)}</strong>
                  </div>
                  <div>
                    <span>Superficie</span>
                    <strong>{fmtNumber(preview.stats.area_m2)} m²</strong>
                  </div>
                </div>
                {preview.skipped_zones.length > 0 && (
                  <div className="inline-alert warning compact">
                    <AlertTriangle size={15} />
                    <span>
                      Sin superficie limpiable en:{" "}
                      {preview.skipped_zones.map((z) => `${z.name} (${z.reason.toLowerCase()})`).join(", ")}.
                    </span>
                  </div>
                )}
              </>
            ) : (
              <div className="planning-row muted">
                <Info size={17} />
                <span>La vista previa de la ruta aparecerá aquí en unos instantes.</span>
              </div>
            )}
          </div>

          {error && (
            <div className="inline-alert danger">
              <AlertTriangle size={16} />
              <span>{error}</span>
            </div>
          )}

          {!state.tracking.detected &&
            (settings.allow_start_without_marker ? (
              <div className="inline-alert info compact">
                <Crosshair size={16} />
                <span>
                  No veo el marcador ArUco. Puedes iniciar igualmente: la ruta se calculará desde la base y la misión
                  esperará a detectar el marcador para empezar a conducir; si se pierde después de verlo, se pausa.
                </span>
              </div>
            ) : (
              <div className="inline-alert warning compact">
                <Crosshair size={16} />
                <span>No veo el marcador ArUco. Coloca la barredora dentro de la vista de la cámara para arrancar.</span>
              </div>
            ))}
          {!state.adapter.ready && (
            <div className="inline-alert warning compact">
              <AlertTriangle size={16} />
              <span>
                El control IR no está listo. Configura Home Assistant o el puente ESP32 en{" "}
                <Link to="/configuracion">Configuración</Link>.
              </span>
            </div>
          )}

          <div className="mission-actions">
            <button className="btn btn-primary btn-lg" onClick={handleStart} disabled={!canStart}>
              {starting ? <Loader2 size={19} className="spin" /> : <Play size={19} />}
              {starting ? "Iniciando…" : "Iniciar limpieza"}
            </button>
            <button
              className="btn btn-secondary btn-icon btn-lg"
              onClick={() => void requestPlan(selected, true)}
              disabled={planning || starting || state.busy || state.reconfiguring || selected.length === 0}
              title="Recalcular ruta"
              aria-label="Recalcular ruta"
            >
              <RefreshCw size={18} className={planning ? "spin" : undefined} />
            </button>
          </div>
          <p className="hint-line">
            <Info size={14} />
            La barredora sigue la ruta con visión ArUco. Si no se ve el marcador al iniciar, la misión espera a
            detectarlo; si lo pierde después, se pausa automáticamente.
          </p>
        </div>
      )}
    </section>
  );
}
