import { useCallback, useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import {
  AlertTriangle,
  CheckCircle2,
  History as HistoryIcon,
  ListChecks,
  Loader2,
  RefreshCw,
  Route as RouteIcon,
  Timer,
} from "lucide-react";
import { errorMessage, fetchHistory } from "../api";
import { useApp } from "../AppContext";
import type { HistoryResponse, HistoryRow } from "../types";
import { SOURCE_LABELS, cx, fmtDateTime, fmtDistance, fmtDuration, fmtNumber } from "../utils";

const STATUS_LABEL: Record<string, string> = {
  completed: "Completada",
  aborted: "Cancelada",
  interrupted: "Interrumpida",
  error: "Error",
  running: "En curso",
  paused: "En pausa",
};

const STATUS_TONE: Record<string, string> = {
  completed: "badge-green",
  aborted: "badge-slate",
  interrupted: "badge-amber",
  error: "badge-red",
  running: "badge-orange",
  paused: "badge-amber",
};

function sourceLabel(source: string): string {
  if (source === "web") return "Panel";
  return SOURCE_LABELS[source] ?? source;
}

function RowStatus({ row }: { row: HistoryRow }) {
  return (
    <span className={cx("badge", STATUS_TONE[row.status] ?? "badge-slate")}>
      <span className="badge-dot" />
      {STATUS_LABEL[row.status] ?? row.status}
    </span>
  );
}

export function HistoryPage() {
  const { state } = useApp();
  const [data, setData] = useState<HistoryResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const missionStamp = `${state.mission?.id ?? "none"}:${state.mission?.state ?? ""}:${state.mission?.ended_at ?? ""}`;

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const result = await fetchHistory(100);
      setData(result);
      setError(null);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load, missionStamp]);

  const stats = useMemo(
    () =>
      data?.stats ?? {
        total: 0,
        completed: 0,
        total_distance_m: 0,
        total_duration_s: 0,
        last_started_at: null,
      },
    [data],
  );
  const rows = data?.items ?? [];

  return (
    <div className="history-page">
      <div className="stat-grid history-stats">
        <div className="stat-card tone-blue">
          <div className="stat-head">
            <span className="stat-icon">
              <ListChecks size={18} />
            </span>
            <span>Misiones totales</span>
          </div>
          <strong className="stat-value">{stats.total}</strong>
          <span className="stat-sub">
            {stats.last_started_at ? `Última: ${fmtDateTime(stats.last_started_at)}` : "Aún no hay actividad"}
          </span>
        </div>
        <div className="stat-card tone-green">
          <div className="stat-head">
            <span className="stat-icon">
              <CheckCircle2 size={18} />
            </span>
            <span>Completadas</span>
          </div>
          <strong className="stat-value">{stats.completed}</strong>
          <span className="stat-sub">
            {stats.total > 0 ? `${Math.round((stats.completed / stats.total) * 100)}% del total` : "Sin misiones todavía"}
          </span>
        </div>
        <div className="stat-card tone-teal">
          <div className="stat-head">
            <span className="stat-icon">
              <RouteIcon size={18} />
            </span>
            <span>Distancia recorrida</span>
          </div>
          <strong className="stat-value">{fmtDistance(stats.total_distance_m)}</strong>
          <span className="stat-sub">Suma de misiones completadas</span>
        </div>
        <div className="stat-card tone-orange">
          <div className="stat-head">
            <span className="stat-icon">
              <Timer size={18} />
            </span>
            <span>Tiempo de limpieza</span>
          </div>
          <strong className="stat-value">{fmtDuration(stats.total_duration_s)}</strong>
          <span className="stat-sub">Tiempo acumulado en misiones completadas</span>
        </div>
      </div>

      <section className="card history-card">
        <div className="card-head">
          <div className="card-title-wrap">
            <span className="icon-badge slate">
              <HistoryIcon size={19} />
            </span>
            <div>
              <h2>Registro de misiones</h2>
              <p>Se guardan automáticamente al terminar, cancelarse o interrumpirse.</p>
            </div>
          </div>
          <button className="btn btn-ghost btn-sm" onClick={() => void load()} disabled={loading}>
            <RefreshCw size={15} className={loading ? "spin" : undefined} />
            Actualizar
          </button>
        </div>

        {error && (
          <div className="inline-alert danger">
            <AlertTriangle size={16} />
            <span>{error}</span>
          </div>
        )}

        {loading && !data ? (
          <div className="loading-card">
            <Loader2 size={24} className="spin" />
            <span>Cargando historial…</span>
          </div>
        ) : rows.length === 0 ? (
          <div className="empty-state">
            <span className="empty-icon">
              <HistoryIcon size={28} />
            </span>
            <h3>Aún no hay misiones registradas</h3>
            <p>Cuando lances una limpieza desde el panel o un horario, verás aquí su resultado, duración y cobertura.</p>
            <Link to="/" className="btn btn-primary">
              Ir al panel de control
            </Link>
          </div>
        ) : (
          <div className="table-wrap">
            <table className="history-table">
              <thead>
                <tr>
                  <th>Estado</th>
                  <th>Inicio</th>
                  <th>Zonas</th>
                  <th>Duración</th>
                  <th>Recorrido</th>
                  <th>Cobertura</th>
                  <th>Origen</th>
                  <th>Detalle</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((row) => (
                  <tr key={row.id}>
                    <td data-label="Estado">
                      <RowStatus row={row} />
                    </td>
                    <td data-label="Inicio">
                      <div className="cell-stack">
                        <strong>#{row.id} · {fmtDateTime(row.started_at)}</strong>
                        <span>{row.ended_at ? `Fin: ${fmtDateTime(row.ended_at)}` : "Sin finalizar"}</span>
                      </div>
                    </td>
                    <td data-label="Zonas">
                      <div className="zone-tags-cell">
                        {row.zones.length > 0 ? (
                          row.zones.map((zone) => (
                            <span key={zone.id} className="zone-tag" style={{ "--zone-color": zone.color } as React.CSSProperties}>
                              <span style={{ background: zone.color }} />
                              {zone.name}
                            </span>
                          ))
                        ) : (
                          <span className="muted">—</span>
                        )}
                      </div>
                    </td>
                    <td data-label="Duración">{fmtDuration(row.duration_s)}</td>
                    <td data-label="Recorrido">
                      <div className="cell-stack">
                        <strong>{fmtDistance(row.distance_m)}</strong>
                        <span>Plan: {fmtDistance(row.planned_distance_m)}</span>
                      </div>
                    </td>
                    <td data-label="Cobertura">
                      <div className="cell-stack">
                        <strong>{fmtNumber(row.coverage_m)} m</strong>
                        <span>{row.waypoints} tramos</span>
                      </div>
                    </td>
                    <td data-label="Origen">
                      <span className="badge badge-slate">{sourceLabel(row.source)}</span>
                    </td>
                    <td data-label="Detalle">
                      <span className="cell-message">{row.message ?? "—"}</span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}
