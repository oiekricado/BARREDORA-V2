import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router-dom";
import {
  AlertTriangle,
  CalendarClock,
  Clock,
  Info,
  Loader2,
  Pencil,
  Play,
  Plus,
  RefreshCw,
  Save,
  Trash2,
  X,
} from "lucide-react";
import {
  createSchedule,
  deleteSchedule,
  errorMessage,
  fetchSchedules,
  runScheduleNow,
  updateSchedule,
} from "../api";
import { useApp } from "../AppContext";
import { useToast } from "../toast";
import type { Schedule, ScheduleInput } from "../types";
import { DAY_LABELS, cx, fmtDateTime, fmtDays, fmtLongDateTime, fmtTime, zoneArea, fmtNumber } from "../utils";

const QUICK_DAYS = [0, 1, 2, 3, 4];
const ALL_DAYS = [0, 1, 2, 3, 4, 5, 6];

function daysSummaryClient(days: number[]): string {
  return fmtDays(days);
}

function defaultForm(zoneIds: string[]): ScheduleInput {
  return {
    name: "",
    time: "09:00",
    days: [...QUICK_DAYS],
    zone_ids: [...zoneIds],
    enabled: true,
  };
}

export function SchedulesPage() {
  const { zones, state, syncState, settings } = useApp();
  const directMode = settings.cleaning_mode !== "route";
  const directLabel = settings.cleaning_mode === "spot" ? "Punto" : "AUTO";
  const toast = useToast();
  const navigate = useNavigate();
  const cleanZones = useMemo(() => zones.filter((z) => z.type === "clean"), [zones]);
  const cleanKey = cleanZones.map((z) => z.id).join("|");

  const [schedules, setSchedules] = useState<Schedule[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [form, setForm] = useState<ScheduleInput>(() => defaultForm(cleanZones.map((z) => z.id)));
  const [editingId, setEditingId] = useState<number | null>(null);
  const [formError, setFormError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [busyId, setBusyId] = useState<number | null>(null);
  const [confirmDeleteId, setConfirmDeleteId] = useState<number | null>(null);
  const formRef = useRef<HTMLDivElement | null>(null);
  const zonesKeyRef = useRef(cleanKey);

  const loadSchedules = useCallback(async () => {
    setLoadError(null);
    try {
      const data = await fetchSchedules();
      setSchedules(data);
      setLoading(false);
    } catch (error) {
      setLoading(false);
      setLoadError(errorMessage(error));
    }
  }, []);

  useEffect(() => {
    void loadSchedules();
  }, [loadSchedules]);

  // Si cambian las zonas disponibles, ajusta la selección del formulario.
  useEffect(() => {
    if (zonesKeyRef.current === cleanKey) return;
    zonesKeyRef.current = cleanKey;
    if (editingId === null) {
      setForm((prev) => ({
        ...prev,
        zone_ids: prev.zone_ids.filter((id) => cleanZones.some((z) => z.id === id)),
      }));
    }
    void loadSchedules();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [cleanKey]);

  useEffect(() => {
    if (confirmDeleteId === null) return;
    const timer = window.setTimeout(() => setConfirmDeleteId(null), 3500);
    return () => window.clearTimeout(timer);
  }, [confirmDeleteId]);

  function resetForm() {
    setForm(defaultForm(cleanZones.map((z) => z.id)));
    setEditingId(null);
    setFormError(null);
  }

  function toggleDay(day: number) {
    setForm((prev) => ({
      ...prev,
      days: prev.days.includes(day) ? prev.days.filter((d) => d !== day) : [...prev.days, day].sort((a, b) => a - b),
    }));
    setFormError(null);
  }

  function toggleZone(zoneId: string) {
    setForm((prev) => ({
      ...prev,
      zone_ids: prev.zone_ids.includes(zoneId) ? prev.zone_ids.filter((id) => id !== zoneId) : [...prev.zone_ids, zoneId],
    }));
    setFormError(null);
  }

  function startEdit(schedule: Schedule) {
    const validIds = schedule.zone_ids.filter((id) => cleanZones.some((z) => z.id === id));
    setEditingId(schedule.id);
    setForm({
      name: schedule.name,
      time: schedule.time,
      days: [...schedule.days],
      zone_ids: validIds,
      enabled: schedule.enabled,
    });
    setFormError(null);
    setConfirmDeleteId(null);
    formRef.current?.scrollIntoView({ behavior: "smooth", block: "start" });
  }

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    if (saving) return;
    const name = form.name.trim();
    if (!name) {
      setFormError("Escribe un nombre para el horario.");
      return;
    }
    if (!/^([01]\d|2[0-3]):[0-5]\d$/.test(form.time)) {
      setFormError("Indica una hora válida en formato HH:MM.");
      return;
    }
    if (form.days.length === 0) {
      setFormError("Selecciona al menos un día de la semana.");
      return;
    }
    if (!directMode && form.zone_ids.length === 0) {
      setFormError("Selecciona al menos una zona de limpieza.");
      return;
    }
    setSaving(true);
    setFormError(null);
    try {
      const payload: ScheduleInput = {
        name,
        time: form.time,
        days: [...form.days].sort((a, b) => a - b),
        zone_ids: form.zone_ids,
        enabled: form.enabled,
      };
      if (editingId === null) {
        await createSchedule(payload);
        toast.success(`Horario «${name}» creado.`);
      } else {
        await updateSchedule(editingId, payload);
        toast.success(`Horario «${name}» actualizado.`);
      }
      await loadSchedules();
      resetForm();
    } catch (error) {
      setFormError(errorMessage(error));
    } finally {
      setSaving(false);
    }
  }

  async function handleToggleEnabled(schedule: Schedule) {
    if (busyId !== null) return;
    setBusyId(schedule.id);
    try {
      await updateSchedule(schedule.id, { enabled: !schedule.enabled });
      await loadSchedules();
    } catch (error) {
      toast.error(errorMessage(error));
    } finally {
      setBusyId(null);
    }
  }

  async function handleDelete(schedule: Schedule) {
    if (busyId !== null) return;
    if (confirmDeleteId !== schedule.id) {
      setConfirmDeleteId(schedule.id);
      return;
    }
    setBusyId(schedule.id);
    setConfirmDeleteId(null);
    try {
      await deleteSchedule(schedule.id);
      if (editingId === schedule.id) resetForm();
      toast.info(`Horario «${schedule.name}» eliminado.`);
      await loadSchedules();
    } catch (error) {
      toast.error(errorMessage(error));
    } finally {
      setBusyId(null);
    }
  }

  async function handleRunNow(schedule: Schedule) {
    if (busyId !== null) return;
    if (state.busy) {
      toast.warning("Ya hay una misión activa. Espera a que termine antes de lanzar otra.");
      return;
    }
    setBusyId(schedule.id);
    try {
      const result = await runScheduleNow(schedule.id);
      await syncState();
      toast.success(`Misión #${result.mission.id} iniciada con «${schedule.name}».`);
      navigate("/");
    } catch (error) {
      toast.error(errorMessage(error));
    } finally {
      setBusyId(null);
    }
  }

  const validZonesSelected = form.zone_ids.filter((id) => cleanZones.some((z) => z.id === id));

  return (
    <div className="schedules-page">
      <div className="schedules-grid">
        <section className="card schedule-form-card" ref={formRef}>
          <div className="card-head">
            <div className="card-title-wrap">
              <span className={cx("icon-badge", editingId === null ? "orange" : "teal")}>
                {editingId === null ? <Plus size={19} /> : <Pencil size={18} />}
              </span>
              <div>
                <h2>{editingId === null ? "Nuevo horario" : "Editar horario"}</h2>
                <p>
                  {editingId === null
                    ? "Elige cuándo y qué zonas debe limpiar la barredora."
                    : "Ajusta la programación y guarda los cambios."}
                </p>
              </div>
            </div>
          </div>

          <form className="schedule-form" onSubmit={handleSubmit}>
            <div className="form-row">
              <label className="field-label" htmlFor="schedule-name">
                Nombre
              </label>
              <input
                id="schedule-name"
                className="input"
                type="text"
                value={form.name}
                maxLength={60}
                placeholder="Ej. Limpieza de la mañana"
                onChange={(event) => {
                  setForm({ ...form, name: event.target.value });
                  setFormError(null);
                }}
              />
            </div>

            <div className="form-row">
              <label className="field-label" htmlFor="schedule-time">
                Hora de inicio
              </label>
              <input
                id="schedule-time"
                className="input input-time"
                type="time"
                value={form.time}
                onChange={(event) => {
                  setForm({ ...form, time: event.target.value });
                  setFormError(null);
                }}
              />
              <span className="field-help">
                Hora local del servidor ({state.server_timezone}). La barredora debe estar visible para la cámara.
              </span>
            </div>

            <div className="form-row">
              <div className="field-block-head">
                <span className="field-label">Días de la semana</span>
                <span className="quick-links">
                  <button type="button" onClick={() => setForm({ ...form, days: [...QUICK_DAYS] })}>
                    Lun a Vie
                  </button>
                  <button type="button" onClick={() => setForm({ ...form, days: [...ALL_DAYS] })}>
                    Todos
                  </button>
                  <button type="button" onClick={() => setForm({ ...form, days: [] })}>
                    Ninguno
                  </button>
                </span>
              </div>
              <div className="day-row" role="group" aria-label="Días de la semana">
                {DAY_LABELS.map((label, index) => (
                  <button
                    key={label}
                    type="button"
                    className={cx("day-chip", form.days.includes(index) && "selected")}
                    onClick={() => toggleDay(index)}
                    aria-pressed={form.days.includes(index)}
                  >
                    {label}
                  </button>
                ))}
              </div>
            </div>

            <div className="form-row">
              <div className="field-block-head">
                <span className="field-label">Zonas de limpieza</span>
                <span className="field-help">
                  {directMode
                    ? `La estrategia ${directLabel} no usa zonas de limpieza`
                    : `${validZonesSelected.length} de ${cleanZones.length} seleccionadas`}
                </span>
              </div>
              {directMode ? (
                <div className="inline-alert info compact">
                  <Info size={15} />
                  <span>
                    El horario usará la función {directLabel} y vigilará las zonas de evitar configuradas. Puedes
                    crearlo aunque no existan zonas de limpieza.
                  </span>
                </div>
              ) : cleanZones.length === 0 ? (
                <div className="inline-alert warning compact">
                  <AlertTriangle size={15} />
                  <span>
                    No hay zonas de limpieza. <Link to="/zonas">Créalas primero</Link>.
                  </span>
                </div>
              ) : (
                <div className="zone-chip-row">
                  {cleanZones.map((zone) => {
                    const selected = form.zone_ids.includes(zone.id);
                    return (
                      <button
                        key={zone.id}
                        type="button"
                        className={cx("zone-chip", selected && "selected")}
                        style={{ "--zone-color": zone.color } as React.CSSProperties}
                        onClick={() => toggleZone(zone.id)}
                        aria-pressed={selected}
                      >
                        <span className="zone-chip-dot" style={{ background: zone.color }} />
                        <span className="zone-chip-name">{zone.name}</span>
                        <span className="zone-chip-area">{fmtNumber(zoneArea(zone))} m²</span>
                      </button>
                    );
                  })}
                </div>
              )}
            </div>

            <label className="switch-row">
              <span>
                <strong>Horario activo</strong>
                <small>Si lo desactivas, se conserva pero no se ejecutará.</small>
              </span>
              <span className="switch">
                <input
                  type="checkbox"
                  checked={form.enabled}
                  onChange={(event) => setForm({ ...form, enabled: event.target.checked })}
                />
                <span className="switch-track" />
              </span>
            </label>

            {formError && (
              <div className="inline-alert danger" role="alert">
                <AlertTriangle size={16} />
                <span>{formError}</span>
              </div>
            )}

            <div className="form-actions">
              <button type="submit" className="btn btn-primary btn-lg" disabled={saving || cleanZones.length === 0}>
                {saving ? <Loader2 size={18} className="spin" /> : <Save size={18} />}
                {saving ? "Guardando…" : editingId === null ? "Crear horario" : "Guardar cambios"}
              </button>
              {editingId !== null && (
                <button type="button" className="btn btn-secondary btn-lg" onClick={resetForm} disabled={saving}>
                  <X size={18} />
                  Cancelar
                </button>
              )}
            </div>
          </form>
        </section>

        <section className="schedules-list-wrap">
          <div className="list-head">
            <div>
              <h2>Horarios programados</h2>
              <p>
                {schedules.length === 0
                  ? "Todavía no hay ninguno"
                  : schedules.length === 1
                    ? "1 horario configurado"
                    : `${schedules.length} horarios configurados`}
              </p>
            </div>
            <button className="btn btn-ghost btn-sm" onClick={() => void loadSchedules()} disabled={loading}>
              <RefreshCw size={15} className={loading ? "spin" : undefined} />
              Actualizar
            </button>
          </div>

          {loading ? (
            <div className="card loading-card">
              <Loader2 size={24} className="spin" />
              <span>Cargando horarios…</span>
            </div>
          ) : loadError ? (
            <div className="card">
              <div className="inline-alert danger">
                <AlertTriangle size={16} />
                <span>{loadError}</span>
              </div>
              <button className="btn btn-secondary btn-sm" onClick={() => void loadSchedules()}>
                Reintentar
              </button>
            </div>
          ) : schedules.length === 0 ? (
            <div className="card empty-state">
              <span className="empty-icon">
                <CalendarClock size={28} />
              </span>
              <h3>Automatiza tu primera limpieza</h3>
              <p>
                Crea un horario para que la barredora limpie las zonas que elijas un día y hora determinados. Solo
                necesita estar dentro de la vista de la cámara.
              </p>
            </div>
          ) : (
            <div className="schedule-cards">
              {schedules.map((schedule) => {
                const busy = busyId === schedule.id;
                const hasZones = directMode || (schedule.zone_ids.length > 0 && schedule.missing_zone_ids.length === 0);
                return (
                  <article key={schedule.id} className={cx("card schedule-card", !schedule.enabled && "is-disabled", editingId === schedule.id && "is-editing")}>
                    <div className="schedule-card-top">
                      <div className="schedule-time-box">
                        <strong>{schedule.time}</strong>
                        <span>hrs</span>
                      </div>
                      <div className="schedule-title">
                        <h3>{schedule.name}</h3>
                        <span>{daysSummaryClient(schedule.days)}</span>
                      </div>
                      <label className="switch" title={schedule.enabled ? "Desactivar horario" : "Activar horario"}>
                        <input
                          type="checkbox"
                          checked={schedule.enabled}
                          onChange={() => void handleToggleEnabled(schedule)}
                          disabled={busy}
                          aria-label={`Activar o desactivar horario ${schedule.name}`}
                        />
                        <span className="switch-track" />
                      </label>
                    </div>

                    <div className="schedule-zones">
                      {directMode ? (
                        <span className="zone-tag" style={{ "--zone-color": "#60a5fa" } as React.CSSProperties}>
                          <span style={{ background: "#60a5fa" }} />
                          {directLabel} supervisado
                        </span>
                      ) : schedule.zones.length > 0 ? (
                        schedule.zones.map((zone) => (
                          <span key={zone.id} className="zone-tag" style={{ "--zone-color": zone.color } as React.CSSProperties}>
                            <span style={{ background: zone.color }} />
                            {zone.name}
                          </span>
                        ))
                      ) : (
                        <span className="zone-tag muted-tag">Zonas eliminadas</span>
                      )}
                      {!directMode && schedule.missing_zone_ids.length > 0 && schedule.zones.length > 0 && (
                        <span className="zone-tag muted-tag">+{schedule.missing_zone_ids.length} eliminada{schedule.missing_zone_ids.length === 1 ? "" : "s"}</span>
                      )}
                    </div>

                    <div className="schedule-info-grid">
                      <div>
                        <span>
                          <Clock size={14} /> Próxima ejecución
                        </span>
                        <strong>
                          {schedule.enabled
                            ? hasZones && schedule.next_run
                              ? fmtLongDateTime(schedule.next_run)
                              : "Sin próxima ejecución"
                            : "Desactivado"}
                        </strong>
                      </div>
                      <div>
                        <span>Última ejecución</span>
                        <strong>{schedule.last_run_at ? fmtDateTime(schedule.last_run_at) : "Aún no se ha ejecutado"}</strong>
                      </div>
                    </div>

                    {!hasZones && schedule.enabled && (
                      <div className="inline-alert warning compact">
                        <AlertTriangle size={15} />
                        <span>Este horario apunta a zonas que ya no existen. Edítalo para elegir zonas válidas.</span>
                      </div>
                    )}

                    <div className="schedule-actions">
                      <button
                        className="btn btn-secondary btn-sm"
                        onClick={() => void handleRunNow(schedule)}
                        disabled={busy || state.busy || state.reconfiguring}
                        title={state.busy ? "Hay una misión activa" : "Ejecutar este horario ahora"}
                      >
                        {busy ? <Loader2 size={15} className="spin" /> : <Play size={15} />}
                        Ejecutar ahora
                      </button>
                      <div className="schedule-actions-right">
                        <button className="btn btn-ghost btn-sm" onClick={() => startEdit(schedule)} disabled={busy}>
                          <Pencil size={15} />
                          Editar
                        </button>
                        <button
                          className={cx("btn btn-ghost btn-sm btn-delete", confirmDeleteId === schedule.id && "confirm")}
                          onClick={() => void handleDelete(schedule)}
                          disabled={busy}
                        >
                          {busy ? <Loader2 size={15} className="spin" /> : <Trash2 size={15} />}
                          {confirmDeleteId === schedule.id ? "¿Confirmar?" : "Eliminar"}
                        </button>
                      </div>
                    </div>
                  </article>
                );
              })}
            </div>
          )}

          <div className="schedules-note">
            <Info size={15} />
            <span>
              Los horarios se ejecutan en la zona horaria del servidor ({state.server_timezone}) sin necesidad de tener
              la web abierta. La app despierta la cámara automáticamente {Math.round(settings.schedule_prewake_s)} s
              antes y lanza la limpieza a la hora indicada; si el marcador no está visible, la misión espera a
              detectarlo (o exige verlo si desactivaste «Permitir iniciar sin ver el marcador ArUco»).
            </span>
          </div>
        </section>
      </div>
    </div>
  );
}
