export type ZoneType = "clean" | "avoid";
export type IrBackend = "sim" | "homeassistant" | "esp32";
export type MissionLifecycle = "running" | "paused" | "completed" | "aborted" | "error";

export type Point2 = [number, number];

export interface Zone {
  id: string;
  name: string;
  type: ZoneType;
  color: string;
  points: Point2[];
}

export interface ZoneLite {
  id: string;
  name: string;
  color: string;
  area_m2?: number;
}

export interface Pose {
  x: number;
  y: number;
  yaw_deg: number;
}

export interface CameraState {
  kind: "sim" | "webcam" | "stream";
  label: string;
  is_sim: boolean;
  online: boolean;
  error: string | null;
  fps: number;
  width: number;
  height: number;
  stream_id: number;
  last_frame_age_s: number | null;
}

export interface PowerState {
  enabled: boolean;
  sleeping: boolean;
  wake_reason: string | null;
  idle_seconds_left: number | null;
  stream_clients: number;
}

export interface TrackingState {
  detected: boolean;
  pose: Pose | null;
  age_s: number | null;
  marker_px: number | null;
}

export interface AdapterState {
  backend: IrBackend;
  label: string;
  ready: boolean;
}

export interface RouteStats {
  distance_m: number;
  coverage_distance_m: number;
  travel_distance_m: number;
  lanes: number;
  zones: number;
  estimated_seconds: number;
  area_m2: number;
}

export interface SkippedZone {
  id: string;
  name: string;
  reason: string;
}

export interface LaneSegment {
  x1: number;
  y1: number;
  x2: number;
  y2: number;
  zone_id: string;
  lane: number;
  length_m: number;
}

export interface RouteWaypoint {
  x: number;
  y: number;
  kind: "lane" | "travel";
}

export interface RouteDoc {
  id: string;
  active: boolean;
  mission_id?: number;
  zone_ids: string[];
  included_zone_ids: string[];
  zones: ZoneLite[];
  skipped_zones: SkippedZone[];
  start: { x: number; y: number };
  start_source: string;
  stats: RouteStats;
  created_at: string;
  waypoints: RouteWaypoint[];
  cumulative_m: number[];
  lane_segments: LaneSegment[];
  connectors: { x: number; y: number }[][];
  floor: { width_m: number; height_m: number };
}

export interface RouteSummary {
  id: string;
  active: boolean;
  zone_ids: string[];
  included_zone_ids: string[];
  zones: ZoneLite[];
  skipped_zones: SkippedZone[];
  stats: RouteStats;
  start: { x: number; y: number };
  start_source: string;
  waypoints_total: number;
  created_at: string;
}

export interface MissionState {
  id: number;
  mode: "route" | "auto_guard" | "spot";
  state: MissionLifecycle;
  active: boolean;
  pause_reason: string | null;
  message: string;
  source: string;
  started_at: string;
  ended_at: string | null;
  zones: ZoneLite[];
  zone_ids: string[];
  waypoint_index: number;
  waypoints_total: number;
  lanes_done: number;
  lanes_total: number;
  progress_pct: number;
  coverage_pct: number;
  distance_total_m: number;
  distance_done_m: number;
  distance_travelled_m: number;
  coverage_total_m: number;
  coverage_done_m: number;
  elapsed_s: number;
  eta_s: number | null;
  target: { x: number; y: number } | null;
  auto_dock: boolean;
  dock_status: string | null;
  waiting_for_marker?: boolean;
  last_action: string | null;
  last_error: string | null;
  // Campos extra de las estrategias supervisadas (AUTO y Punto)
  duration_s?: number;
  guard_interventions?: number;
  avoid_zones_total?: number;
  avoid_zones?: ZoneLite[];
}

export type CommandStatus = "sent" | "cooldown" | "unknown_action" | "error";

export interface CommandResult {
  action: string;
  status: CommandStatus;
  ok: boolean;
  source: string;
  detail: string;
  retry_after: number;
  backend: string;
  at: string;
}

export interface CommandLogEntry {
  id: number;
  at: string;
  action: string;
  source: string;
  status: string;
  ok: boolean;
  detail: string;
  backend: string;
}

export interface AlertResult {
  ok: boolean;
  detail: string;
  sent: number;
  failed: number;
  errors?: string[];
}

export interface AppState {
  now: string;
  server_timezone: string;
  reconfiguring: boolean;
  camera: CameraState;
  calibrated: boolean;
  power: PowerState;
  tracking: TrackingState;
  adapter: AdapterState;
  mission: MissionState | null;
  route: RouteSummary | null;
  last_command: CommandResult | null;
  command_log: CommandLogEntry[];
  cooldown_remaining_s: number;
  busy: boolean;
  alerts?: {
    enabled: boolean;
    configured: boolean;
    last: (AlertResult & { kind?: string; at?: string }) | null;
  };
  can_edit: boolean;
  sim_pose: { x: number; y: number } | null;
}

export interface CalibrationDoc {
  corner_pixels: Point2[];
  width_m: number;
  height_m: number;
  frame_width: number;
  frame_height: number;
  updated_at: string;
  homography_floor_to_pixel: number[][];
  homography_pixel_to_floor: number[][];
  corner_labels: string[];
}

export interface CalibrationResponse {
  calibration: CalibrationDoc | null;
  is_sim: boolean;
}

export interface HaCommand {
  domain?: string;
  service_domain?: string;
  service: string;
  entity_id?: string;
  data?: Record<string, unknown>;
}

export interface SettingsData {
  camera_source: string;
  camera_fps: number;
  marker_id: number;
  marker_offset_deg: number;
  marker_min_px: number;
  smoothing_alpha: number;
  ir_backend: IrBackend;
  ha_url: string;
  ha_token: string;
  ha_commands: Record<string, HaCommand>;
  ha_verify_tls: boolean;
  esp32_url: string;
  esp32_token: string;
  evolution_enabled: boolean;
  evolution_url: string;
  evolution_api_key: string;
  evolution_api_key_set: boolean;
  evolution_instance: string;
  evolution_recipients: string;
  command_cooldown_s: number;
  pause_before_mission: boolean;
  allow_start_without_marker: boolean;
  cleaning_mode: "route" | "auto_guard" | "spot";
  auto_clean_duration_min: number;
  spot_clean_duration_min: number;
  guard_margin_m: number;
  lost_timeout_s: number;
  lane_spacing_m: number;
  wall_margin_m: number;
  robot_radius_m: number;
  avoid_margin_m: number;
  waypoint_tolerance_m: number;
  heading_tolerance_deg: number;
  auto_dock_on_complete: boolean;
  dock_x: number;
  dock_y: number;
  dock_yaw_deg: number;
  sim_forward_step_m: number;
  sim_backward_step_m: number;
  sim_turn_step_deg: number;
  sim_step_duration_s: number;
  power_save_enabled: boolean;
  idle_sleep_after_s: number;
  schedule_prewake_s: number;
  timezone: string;
  ha_token_set: boolean;
  esp32_token_set: boolean;
  camera_kind: string;
  camera_width: number;
  camera_height: number;
  auth_enabled: boolean;
  version: string;
}

export interface Schedule {
  id: number;
  name: string;
  time: string;
  days: number[];
  zone_ids: string[];
  enabled: boolean;
  last_run_at: string | null;
  created_at: string;
  updated_at: string;
  zones: ZoneLite[];
  missing_zone_ids: string[];
  next_run: string | null;
}

export interface ScheduleInput {
  name: string;
  time: string;
  days: number[];
  zone_ids: string[];
  enabled: boolean;
}

export interface HistoryRow {
  id: number;
  started_at: string;
  ended_at: string | null;
  status: string;
  source: string;
  zone_ids: string[];
  zones: ZoneLite[];
  distance_m: number;
  coverage_m: number;
  planned_distance_m: number;
  duration_s: number | null;
  waypoints: number;
  message: string | null;
}

export interface HistoryStats {
  total: number;
  completed: number;
  total_distance_m: number;
  total_duration_s: number;
  last_started_at: string | null;
}

export interface HistoryResponse {
  items: HistoryRow[];
  stats: HistoryStats;
}

export interface Bootstrap {
  version: string;
  auth_required: boolean;
  settings: SettingsData;
  state: AppState;
  calibration: CalibrationResponse;
  zones: Zone[];
  route: RouteDoc | null;
  schedules: Schedule[];
  history: HistoryResponse;
}

export interface AuthStatus {
  auth_required: boolean;
  authenticated: boolean;
}

export interface HistoryRowStatusMap {
  [key: string]: string;
}
