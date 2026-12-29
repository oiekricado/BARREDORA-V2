import { Link } from "react-router-dom";
import {
  Activity,
  AlertTriangle,
  ArrowUpRight,
  CameraOff,
  CheckCircle2,
  Cpu,
  Crosshair,
  Layers,
  Moon,
  Route as RouteIcon,
  ShieldAlert,
  ShieldCheck,
  Target,
  XCircle,
} from "lucide-react";
import { LiveView } from "../components/LiveView";
import { ManualControl } from "../components/ManualControl";
import { MissionCard } from "../components/MissionCard";
import { useApp } from "../AppContext";
import {
  ACTION_LABELS,
  SOURCE_LABELS,
  cx,
  fmtDuration,
  fmtNumber,
  fmtTime,
  missionStateLabel,
} from "../utils";

function StatCards() {
  const { state, settings } = useApp();
  const mission = state.mission;
  const route = state.route;
  const activeMode = mission ? mission.mode : settings.cleaning_mode;
  const directStrategy = activeMode !== "route";
  const strategyLabel = activeMode === "spot" ? "Punto" : "AUTO";

  const stateTone = !mission
    ? "neutral"
    : mission.state === "running"
      ? "orange"
      : mission.state === "paused"
        ? "amber"
        : mission.state === "completed"
          ? "green"
          : "red";
  const stateSub = !mission
    ? directStrategy
      ? `Lista para iniciar ${strategyLabel}`
      : "Lista para una nueva ruta"
    : mission.active
      ? mission.state === "paused"
        ? mission.pause_reason === "marker_lost"
          ? "Esperando el marcador ArUco"
          : "Pausada por el usuario"
        : mission.waiting_for_marker
          ? "Esperando el marcador ArUco"
          : directStrategy
            ? mission.avoid_zones_total
              ? `Vigilando ${mission.avoid_zones_total} zona${mission.avoid_zones_total === 1 ? "" : "s"} de evitar`
              : `${strategyLabel} sin zonas de evitar`
            : mission.zones.map((z) => z.name).join(" + ") || "En curso"
      : mission.message;

  const coverage = mission ? mission.coverage_pct : 0;
  const lanesDone = mission ? mission.lanes_done : 0;
  const lanesTotal = mission ? mission.lanes_total : route?.stats.lanes ?? 0;

  const distanceValue =
    mission && mission.active
      ? `${fmtNumber(mission.distance_done_m)} / ${fmtNumber(mission.distance_total_m)} m`
      : route
        ? `${fmtNumber(route.stats.distance_m)} m`
        : mission && mission.state === "completed"
          ? `${fmtNumber(mission.distance_travelled_m)} m`
          : "—";
  const distanceSub = route
    ? `${route.stats.lanes} franjas · ${fmtNumber(route.stats.area_m2)} m²`
    : "Sin ruta planificada";

  return (
    <div className="stat-grid">
      <div className={cx("stat-card", `tone-${stateTone}`)}>
        <div className="stat-head">
          <span className="stat-icon">
            <Activity size={18} />
          </span>
          <span>Estado</span>
          {mission?.active && <span className="pulse-dot" />}
        </div>
        <strong className="stat-value">{mission ? missionStateLabel(mission.state) : "En espera"}</strong>
        <span className="stat-sub">{stateSub}</span>
      </div>

      {directStrategy ? (
        <div className="stat-card tone-blue">
          <div className="stat-head">
            <span className="stat-icon">
              <ShieldCheck size={18} />
            </span>
            <span>Guardia</span>
            <span className="stat-aside">{mission?.guard_interventions ?? 0}</span>
          </div>
          <strong className="stat-value">{mission ? mission.guard_interventions ?? 0 : "—"}</strong>
          <div className="mini-progress">
            <span style={{ width: `${Math.min(100, Math.max(mission ? mission.progress_pct : 0, mission ? 2 : 0))}%` }} />
          </div>
          <span className="stat-sub">
            {mission
              ? `${mission.avoid_zones_total ?? 0} zona${(mission.avoid_zones_total ?? 0) === 1 ? "" : "s"} de evitar · progreso ${Math.round(mission.progress_pct)}%`
              : "Solo si se acerca a una zona de evitar"}
          </span>
        </div>
      ) : (
        <div className="stat-card tone-teal">
          <div className="stat-head">
            <span className="stat-icon">
              <Target size={18} />
            </span>
            <span>Cobertura</span>
            <span className="stat-aside">{Math.round(coverage)}%</span>
          </div>
          <strong className="stat-value">{mission ? `${Math.round(coverage)}%` : "—"}</strong>
          <div className="mini-progress">
            <span style={{ width: `${Math.min(100, Math.max(coverage, mission ? 2 : 0))}%` }} />
          </div>
          <span className="stat-sub">
            {lanesTotal > 0 ? `${lanesDone} de ${lanesTotal} franjas completadas` : "Sin franjas todavía"}
          </span>
        </div>
      )}

      {directStrategy ? (
        <div className="stat-card tone-blue">
          <div className="stat-head">
            <span className="stat-icon">
              <RouteIcon size={18} />
            </span>
            <span>Tiempo {strategyLabel}</span>
          </div>
          <strong className="stat-value stat-value-sm">
            {mission && mission.duration_s ? `${fmtDuration(mission.elapsed_s)} / ${fmtDuration(mission.duration_s)}` : "—"}
          </strong>
          <span className="stat-sub">
            {mission
              ? `Duración programada · ${fmtNumber(mission.distance_travelled_m)} m recorridos`
              : `${fmtDuration(
                  Number(
                    settings.cleaning_mode === "spot"
                      ? settings.spot_clean_duration_min
                      : settings.auto_clean_duration_min,
                  ) * 60,
                )} programados`}
          </span>
        </div>
      ) : (
        <div className="stat-card tone-blue">
          <div className="stat-head">
            <span className="stat-icon">
              <RouteIcon size={18} />
            </span>
            <span>Ruta</span>
          </div>
          <strong className="stat-value stat-value-sm">{distanceValue}</strong>
          <span className="stat-sub">{distanceSub}</span>
        </div>
      )}

      <div className={cx("stat-card", state.camera.online ? "tone-green" : "tone-red")}>
        <div className="stat-head">
          <span className="stat-icon">
            <Cpu size={18} />
          </span>
          <span>Visión y control</span>
        </div>
        <strong className="stat-value stat-value-sm">
          {state.camera.online ? `${state.camera.fps.toFixed(1)} fps` : "Sin señal"}
        </strong>
        <span className="stat-sub">
          {state.camera.label} · {state.adapter.label}
        </span>
      </div>
    </div>
  );
}

function CommandLog() {
  const { state } = useApp();
  const entries = state.command_log.slice(0, 8);
  return (
    <section className="card log-card">
      <div className="card-head">
        <div className="card-title-wrap">
          <span className="icon-badge slate">
            <Activity size={18} />
          </span>
          <div>
            <h2>Actividad reciente</h2>
            <p>Últimos comandos enviados a la barredora.</p>
          </div>
        </div>
        <span className="badge badge-slate">{entries.length} eventos</span>
      </div>
      {entries.length === 0 ? (
        <div className="log-empty">
          <span className="empty-icon small">
            <Activity size={20} />
          </span>
          <span>Todavía no se ha enviado ningún comando. Usa el control manual o inicia una limpieza.</span>
        </div>
      ) : (
        <ul className="log-list">
          {entries.map((entry) => (
            <li key={entry.id} className={cx("log-row", !entry.ok && "log-error")}>
              <span className={cx("log-dot", entry.ok ? "ok" : "fail")}>
                {entry.ok ? <CheckCircle2 size={14} /> : <XCircle size={14} />}
              </span>
              <div className="log-main">
                <strong>{ACTION_LABELS[entry.action] ?? entry.action}</strong>
                <span className="log-tag">{SOURCE_LABELS[entry.source] ?? entry.source}</span>
                {!entry.ok && <span className="log-detail">{entry.detail}</span>}
              </div>
              <time className="log-time" title={entry.at}>
                {fmtTime(entry.at)}
              </time>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

export function Dashboard() {
  const { state, calibration } = useApp();
  const calibrated = calibration.calibration !== null;

  return (
    <div className="dashboard">
      {!calibrated && (
        <div className="page-alert">
          <span className="page-alert-icon">
            <Crosshair size={20} />
          </span>
          <div>
            <strong>La cámara aún no está calibrada</strong>
            <span>Marca las cuatro esquinas del área de trabajo para que la barredora sepa moverse en metros reales.</span>
          </div>
          <Link to="/configuracion" className="btn btn-secondary btn-sm">
            Calibrar ahora <ArrowUpRight size={15} />
          </Link>
        </div>
      )}
      {state.power?.sleeping && (
        <div className="page-alert">
          <span className="page-alert-icon">
            <Moon size={20} />
          </span>
          <div>
            <strong>Modo ahorro de energía</strong>
            <span>La cámara y el detector están en reposo. Se activan con tu próxima interacción o al llegar un horario.</span>
          </div>
        </div>
      )}
      {!state.camera.online && Boolean(state.camera.error) && !state.power?.sleeping && (
        <div className="page-alert danger">
          <span className="page-alert-icon">
            <CameraOff size={20} />
          </span>
          <div>
            <strong>La cámara no está entregando imagen</strong>
            <span>{state.camera.error}</span>
          </div>
          <Link to="/configuracion" className="btn btn-secondary btn-sm">
            Revisar cámara <ArrowUpRight size={15} />
          </Link>
        </div>
      )}
      {state.mission?.active && state.mission.pause_reason === "marker_lost" && (
        <div className="page-alert warning">
          <span className="page-alert-icon">
            <AlertTriangle size={20} />
          </span>
          <div>
            <strong>Marcador ArUco perdido</strong>
            <span>La misión está en pausa por seguridad. Vuelve a colocar la barredora en cámara y pulsa Reanudar.</span>
          </div>
        </div>
      )}

      <div className="dashboard-grid">
        <div className="dash-main">
          <LiveView state={state} />
          <StatCards />
          <CommandLog />
        </div>
        <aside className="dash-side">
          <MissionCard />
          <ManualControl />
        </aside>
      </div>
    </div>
  );
}
