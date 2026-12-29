import type {
  AuthStatus,
  Bootstrap,
  CalibrationResponse,
  AlertResult,
  CommandResult,
  HistoryResponse,
  MissionState,
  RouteDoc,
  Schedule,
  ScheduleInput,
  SettingsData,
  Zone,
  AppState,
} from "./types";

export class ApiError extends Error {
  status: number;
  retryAfter?: number;
  payload?: unknown;

  constructor(message: string, status: number, retryAfter?: number, payload?: unknown) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.retryAfter = retryAfter;
    this.payload = payload;
  }
}

function detailFromPayload(payload: unknown, fallback: string): string {
  if (payload && typeof payload === "object") {
    const detail = (payload as { detail?: unknown }).detail;
    if (typeof detail === "string" && detail.trim()) return detail;
    if (Array.isArray(detail) && detail.length) {
      const first = detail[0] as { msg?: string; loc?: unknown[] };
      if (first && typeof first.msg === "string") {
        const loc = Array.isArray(first.loc) ? first.loc.slice(1).join(".") : "";
        return loc ? `${loc}: ${first.msg}` : first.msg;
      }
    }
  }
  return fallback;
}

function notifyUnauthorized(path: string): void {
  if (path.startsWith("/api/auth/login") || path.startsWith("/api/auth/status")) return;
  window.dispatchEvent(new CustomEvent("barredora:unauthorized"));
}

export async function api<T>(path: string, options: RequestInit = {}): Promise<T> {
  const headers = new Headers(options.headers || {});
  if (options.body && !headers.has("Content-Type")) headers.set("Content-Type", "application/json");
  let response: Response;
  try {
    response = await fetch(path, { credentials: "same-origin", ...options, headers });
  } catch {
    throw new ApiError("No se pudo conectar con el servidor. Revisa la red e inténtalo de nuevo.", 0);
  }
  const contentType = response.headers.get("content-type") || "";
  let payload: unknown = null;
  if (contentType.includes("json")) {
    payload = await response.json().catch(() => null);
  } else {
    const text = await response.text().catch(() => "");
    payload = text ? { detail: text } : null;
  }
  if (!response.ok) {
    if (response.status === 401) notifyUnauthorized(path);
    const retryHeader = response.headers.get("Retry-After");
    const retryAfter = retryHeader ? Number(retryHeader) : undefined;
    throw new ApiError(
      detailFromPayload(payload, `El servidor respondió con error ${response.status}.`),
      response.status,
      Number.isFinite(retryAfter) ? retryAfter : undefined,
      payload,
    );
  }
  return payload as T;
}

export function errorMessage(error: unknown): string {
  if (error instanceof ApiError) return error.message;
  if (error instanceof Error) return error.message;
  return "Ocurrió un error inesperado.";
}

// --------------------------------------------------------------------- auth
export function authStatus(): Promise<AuthStatus> {
  return api<AuthStatus>("/api/auth/status");
}

export async function login(password: string): Promise<AuthStatus> {
  return api<AuthStatus>("/api/auth/login", {
    method: "POST",
    body: JSON.stringify({ password }),
  });
}

export async function logout(): Promise<void> {
  await api("/api/auth/logout", { method: "POST" });
}

// ------------------------------------------------------------------ lectura
export function fetchBootstrap(): Promise<Bootstrap> {
  return api<Bootstrap>("/api/bootstrap");
}

export function fetchState(): Promise<AppState> {
  return api<AppState>("/api/state");
}

// ----------------------------------------------------------------- acciones
export function planRoute(zoneIds: string[]): Promise<{ route: RouteDoc }> {
  return api<{ route: RouteDoc }>("/api/route/plan", {
    method: "POST",
    body: JSON.stringify({ zone_ids: zoneIds }),
  });
}

export function startMission(zoneIds: string[]): Promise<{ mission: MissionState; route: RouteDoc | null }> {
  return api<{ mission: MissionState; route: RouteDoc | null }>("/api/missions", {
    method: "POST",
    body: JSON.stringify({ zone_ids: zoneIds }),
  });
}

export function pauseMission(): Promise<{ mission: MissionState }> {
  return api<{ mission: MissionState }>("/api/missions/pause", { method: "POST" });
}

export function resumeMission(): Promise<{ mission: MissionState }> {
  return api<{ mission: MissionState }>("/api/missions/resume", { method: "POST" });
}

export function abortMission(): Promise<{ aborted: boolean; mission: MissionState | null }> {
  return api<{ aborted: boolean; mission: MissionState | null }>("/api/missions/abort", { method: "POST" });
}

export function emergencyStop(): Promise<{ aborted: boolean; mission: MissionState | null; command: CommandResult | null }> {
  return api<{ aborted: boolean; mission: MissionState | null; command: CommandResult | null }>("/api/emergency-stop", {
    method: "POST",
  });
}

export async function sendCommand(action: string): Promise<CommandResult> {
  let response: Response;
  try {
    response = await fetch("/api/commands", {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ action }),
    });
  } catch {
    throw new ApiError("No se pudo conectar con el servidor.", 0);
  }
  const payload = await response.json().catch(() => null);
  if (payload && typeof payload === "object" && "status" in payload && "action" in payload) {
    return payload as CommandResult;
  }
  if (response.status === 401) notifyUnauthorized("/api/commands");
  throw new ApiError(detailFromPayload(payload, `Error ${response.status} al enviar el comando.`), response.status);
}

// -------------------------------------------------------------------- zonas
export function saveZones(zones: Zone[]): Promise<{ zones: Zone[]; locked: boolean }> {
  return api<{ zones: Zone[]; locked: boolean }>("/api/zones", {
    method: "PUT",
    body: JSON.stringify({ zones }),
  });
}

// -------------------------------------------------------------- calibración
export function saveCalibration(payload: {
  corner_pixels: [number, number][];
  width_m: number;
  height_m: number;
}): Promise<CalibrationResponse> {
  return api<CalibrationResponse>("/api/calibration", {
    method: "PUT",
    body: JSON.stringify(payload),
  });
}

// ------------------------------------------------------------------ ajustes
export function saveSettings(payload: Record<string, unknown>): Promise<SettingsData> {
  return api<SettingsData>("/api/settings", {
    method: "PUT",
    body: JSON.stringify(payload),
  });
}

export function sendTestAlert(): Promise<AlertResult> {
  return api<AlertResult>("/api/alerts/test", { method: "POST" });
}

// ---------------------------------------------------------------- horarios
export async function fetchSchedules(): Promise<Schedule[]> {
  const data = await api<{ schedules: Schedule[] }>("/api/schedules");
  return data.schedules;
}

export function createSchedule(payload: ScheduleInput): Promise<Schedule> {
  return api<Schedule>("/api/schedules", { method: "POST", body: JSON.stringify(payload) });
}

export function updateSchedule(id: number, payload: Partial<ScheduleInput>): Promise<Schedule> {
  return api<Schedule>(`/api/schedules/${id}`, { method: "PUT", body: JSON.stringify(payload) });
}

export function deleteSchedule(id: number): Promise<{ ok: boolean }> {
  return api<{ ok: boolean }>(`/api/schedules/${id}`, { method: "DELETE" });
}

export function runScheduleNow(id: number): Promise<{ mission: MissionState }> {
  return api<{ mission: MissionState }>(`/api/schedules/${id}/run`, { method: "POST" });
}

// ----------------------------------------------------------------- historial
export function fetchHistory(limit = 100): Promise<HistoryResponse> {
  return api<HistoryResponse>(`/api/history?limit=${limit}`);
}

// -------------------------------------------------------------------- URLs
export function snapshotUrl(overlay: boolean, version: string | number): string {
  return `/api/snapshot?overlay=${overlay ? 1 : 0}&v=${encodeURIComponent(String(version))}`;
}

export function streamUrl(streamId: number, nonce: number, overlay = true): string {
  return `/api/stream?overlay=${overlay ? 1 : 0}&s=${streamId}&n=${nonce}`;
}

export function markerSheetUrl(markerId: number, version?: string | number, sizeCm?: number): string {
  let url = `/api/marker/sheet.png?marker_id=${markerId}`;
  if (sizeCm !== undefined) url += `&size_cm=${encodeURIComponent(String(sizeCm))}`;
  if (version !== undefined) url += `&v=${encodeURIComponent(String(version))}`;
  return url;
}
