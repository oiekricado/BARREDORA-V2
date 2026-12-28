import type { CalibrationDoc, Point2, Zone } from "./types";

export function cx(...parts: Array<string | false | null | undefined>): string {
  return parts.filter(Boolean).join(" ");
}

export function applyHomography(H: number[][], x: number, y: number): Point2 {
  const w = H[2][0] * x + H[2][1] * y + H[2][2];
  if (Math.abs(w) < 1e-12) return [0, 0];
  return [
    (H[0][0] * x + H[0][1] * y + H[0][2]) / w,
    (H[1][0] * x + H[1][1] * y + H[1][2]) / w,
  ];
}

export function floorToPixel(cal: CalibrationDoc, x: number, y: number): Point2 {
  return applyHomography(cal.homography_floor_to_pixel, x, y);
}

export function pixelToFloor(cal: CalibrationDoc, x: number, y: number): Point2 {
  return applyHomography(cal.homography_pixel_to_floor, x, y);
}

export function polygonArea(points: Point2[]): number {
  if (points.length < 3) return 0;
  let sum = 0;
  for (let i = 0; i < points.length; i += 1) {
    const [x1, y1] = points[i];
    const [x2, y2] = points[(i + 1) % points.length];
    sum += x1 * y2 - x2 * y1;
  }
  return Math.abs(sum) / 2;
}

export function polygonCentroid(points: Point2[]): Point2 {
  if (!points.length) return [0, 0];
  const sx = points.reduce((acc, p) => acc + p[0], 0);
  const sy = points.reduce((acc, p) => acc + p[1], 0);
  return [sx / points.length, sy / points.length];
}

export function pointInPolygon(x: number, y: number, points: Point2[]): boolean {
  let inside = false;
  for (let i = 0, j = points.length - 1; i < points.length; j = i, i += 1) {
    const [xi, yi] = points[i];
    const [xj, yj] = points[j];
    if ((yi > y) !== (yj > y) && x < ((xj - xi) * (y - yi)) / (yj - yi || 1e-12) + xi) {
      inside = !inside;
    }
  }
  return inside;
}

export function zoneArea(zone: Zone): number {
  return polygonArea(zone.points);
}

export function round(value: number, digits = 2): number {
  const factor = 10 ** digits;
  return Math.round(value * factor) / factor;
}

export function clamp(value: number, min: number, max: number): number {
  return Math.min(max, Math.max(min, value));
}

export function hexToRgba(hex: string, alpha: number): string {
  let raw = (hex || "#ff8a3d").replace("#", "");
  if (raw.length === 3) raw = raw.split("").map((c) => c + c).join("");
  const r = parseInt(raw.slice(0, 2), 16) || 255;
  const g = parseInt(raw.slice(2, 4), 16) || 138;
  const b = parseInt(raw.slice(4, 6), 16) || 61;
  return `rgba(${r}, ${g}, ${b}, ${alpha})`;
}

// ------------------------------------------------------------------ formatos
const dateTimeFmt = new Intl.DateTimeFormat("es-MX", {
  day: "2-digit",
  month: "short",
  hour: "2-digit",
  minute: "2-digit",
  hourCycle: "h23",
});

const timeFmt = new Intl.DateTimeFormat("es-MX", {
  hour: "2-digit",
  minute: "2-digit",
  second: "2-digit",
  hourCycle: "h23",
});

const shortDateFmt = new Intl.DateTimeFormat("es-MX", {
  day: "numeric",
  month: "short",
});

const longDateFmt = new Intl.DateTimeFormat("es-MX", {
  weekday: "short",
  day: "numeric",
  month: "short",
  hour: "2-digit",
  minute: "2-digit",
  hourCycle: "h23",
});

function parseDate(iso: string | null | undefined): Date | null {
  if (!iso) return null;
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? null : d;
}

export function fmtTime(iso: string | null | undefined): string {
  const d = parseDate(iso);
  return d ? timeFmt.format(d) : "—";
}

export function fmtDateTime(iso: string | null | undefined): string {
  const d = parseDate(iso);
  return d ? dateTimeFmt.format(d) : "—";
}

export function fmtShortDate(iso: string | null | undefined): string {
  const d = parseDate(iso);
  return d ? shortDateFmt.format(d) : "—";
}

export function fmtLongDateTime(iso: string | null | undefined): string {
  const d = parseDate(iso);
  return d ? longDateFmt.format(d) : "—";
}

export function fmtDuration(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined || Number.isNaN(seconds)) return "—";
  const total = Math.max(0, Math.round(seconds));
  if (total < 60) return `${total} s`;
  const minutes = Math.floor(total / 60);
  const secs = total % 60;
  if (minutes < 60) return secs ? `${minutes} min ${secs} s` : `${minutes} min`;
  const hours = Math.floor(minutes / 60);
  const remMin = minutes % 60;
  return remMin ? `${hours} h ${remMin} min` : `${hours} h`;
}

export function fmtClock(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined || Number.isNaN(seconds)) return "–:––";
  const total = Math.max(0, Math.round(seconds));
  const minutes = Math.floor(total / 60);
  const secs = total % 60;
  return `${minutes}:${String(secs).padStart(2, "0")}`;
}

export function fmtDistance(meters: number | null | undefined, digits = 1): string {
  if (meters === null || meters === undefined || Number.isNaN(meters)) return "—";
  return `${Number(meters).toFixed(digits)} m`;
}

export function fmtNumber(value: number | null | undefined, digits = 1): string {
  if (value === null || value === undefined || Number.isNaN(value)) return "—";
  return Number(value).toFixed(digits);
}

export function fmtSigned(value: number, digits = 0): string {
  const n = Number(value).toFixed(digits);
  return value > 0 ? `+${n}` : n;
}

export function capitalize(text: string): string {
  return text ? text.charAt(0).toUpperCase() + text.slice(1) : text;
}

export function relativeAge(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined) return "sin lecturas";
  if (seconds < 1) return "ahora";
  if (seconds < 60) return `hace ${Math.round(seconds)} s`;
  return `hace ${Math.round(seconds / 60)} min`;
}

// --------------------------------------------------------------- etiquetas
export const ACTION_LABELS: Record<string, string> = {
  forward: "Avanzar",
  backward: "Retroceder",
  turn_left: "Girar a la izquierda",
  turn_right: "Girar a la derecha",
  pause: "Play / Pausa",
  dock: "Volver a la base",
  auto: "Limpieza AUTO",
  spot: "Limpieza por punto",
  edge: "Limpieza de borde",
};

export const ACTION_SHORT: Record<string, string> = {
  forward: "Avanzar",
  backward: "Retroceder",
  turn_left: "Izquierda",
  turn_right: "Derecha",
  pause: "Pausa",
  dock: "Base",
  auto: "AUTO",
  spot: "Punto",
  edge: "Borde",
};

export const SOURCE_LABELS: Record<string, string> = {
  manual: "Manual",
  mission: "Misión",
  safety: "Seguridad",
  emergency: "Emergencia",
  user_abort: "Usuario",
  guard: "Guardia",
  schedule: "Horario",
  shutdown: "Apagado",
};

export const MISSION_STATE_LABELS: Record<string, string> = {
  running: "Limpiando",
  paused: "En pausa",
  completed: "Completada",
  aborted: "Cancelada",
  error: "Error",
};

export function missionStateLabel(state: string | null | undefined): string {
  if (!state) return "Sin misión";
  return MISSION_STATE_LABELS[state] ?? state;
}

export const DAY_LABELS = ["Lun", "Mar", "Mié", "Jue", "Vie", "Sáb", "Dom"];
export const DAY_LONG = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"];

export function fmtDays(days: number[]): string {
  if (!days.length) return "Sin días";
  if (days.length === 7) return "Todos los días";
  const sorted = [...days].sort((a, b) => a - b);
  if (sorted.join(",") === "0,1,2,3,4") return "Lunes a viernes";
  if (sorted.join(",") === "5,6") return "Fines de semana";
  return sorted.map((d) => DAY_LABELS[d] ?? "?").join(", ");
}

export const ZONE_PALETTE = [
  "#ff8a3d",
  "#2dd4bf",
  "#60a5fa",
  "#f472b6",
  "#facc15",
  "#a78bfa",
  "#fb7185",
  "#34d399",
];

export const AVOID_COLOR = "#ef4444";

export function cameraSourceMode(source: string): "sim" | "webcam" | "url" {
  const value = (source || "").trim();
  if (value.toLowerCase() === "sim") return "sim";
  if (/^\/dev\/video\d+$/.test(value) || /^\d+$/.test(value)) return "webcam";
  return "url";
}

export function nextZoneColor(zones: Zone[]): string {
  const used = new Set(zones.map((z) => z.color.toLowerCase()));
  return ZONE_PALETTE.find((c) => !used.has(c)) ?? ZONE_PALETTE[zones.length % ZONE_PALETTE.length];
}

export function scheduleDaySummary(days: number[]): string {
  return fmtDays(days);
}
