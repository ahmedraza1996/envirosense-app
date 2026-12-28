// Typed client for the FastAPI backend (app/api/main.py).

export type DamageClass = "no-damage" | "minor-damage" | "major-damage" | "destroyed";
export const CLASSES: DamageClass[] = ["no-damage", "minor-damage", "major-damage", "destroyed"];
export const CLASS_LABEL: Record<DamageClass, string> = {
  "no-damage": "No damage", "minor-damage": "Minor", "major-damage": "Major", destroyed: "Destroyed",
};
// Ordinal damage ramp; the only saturated colours in the UI (kept in sync with styles.css).
export const CLASS_COLOUR: Record<DamageClass, string> = {
  "no-damage": "#3F8F5F", "minor-damage": "#D9A520", "major-damage": "#D9622B", destroyed: "#B3261E",
};
export const NOT_DETECTED_COLOUR = "#8F8C84";
// "Before" view: footprints the model found, drawn neutrally. Damage is only read, and only coloured, on the After image.
export const FOOTPRINT_COLOUR = "#2457A6";

export interface ModelInfo { id: string; label: string; kind: "classifier" | "unet"; run: string; test_score: number | null; approved_default?: boolean }

/** Default full-image model for area alerts and uploads: the approved one (governance/approved_model.json); the best xView2 test
 *  score is used only when no approval exists. */
export const bestUnet = (models: ModelInfo[]) =>
  models.find((m) => m.kind === "unet" && m.approved_default)
  ?? models.filter((m) => m.kind === "unet").sort((a, b) => (b.test_score ?? 0) - (a.test_score ?? 0))[0];

/** An example before/after pair the upload dialog offers (api/examples.py). */
export interface Example { id: string; name: string; disaster_type: string; event_date: string; about: string; after: string; before: string | null; source: string; licence: string }

export interface Scene {
  pair_id: string; split: string; disaster: string; disaster_type: string; buildings: number;
  true_none: number; true_minor: number; true_major: number; true_destroyed: number; true_unclassified: number;
  severe_true: number; pre_date?: string; post_date?: string;
  centre_lat?: number; centre_lon?: number; pixel_size_m?: number; geotransform?: number[]; size_px?: number;
  // uploads only
  source?: "upload"; name?: string; width_px?: number; height_px?: number; event_date?: string | null;
  before?: BeforeInfo; notes?: string[];
  geo_bounds?: [[number, number], [number, number]] | null;   // rotated geotransform: bounds of the north-up copies
  geo_fit_error_m?: number;
  geo_offset_m?: GeoOffset | null;           // placement on the street map moved by hand or from OpenStreetMap
}

export interface GeoOffset { east: number; north: number; method: string | null; note?: string }
export interface GeoSuggestion {
  east_m: number; north_m: number; buildings: number; sharpness: number; before_after_disagree_m: number; clear: boolean; note: string;
}

export interface BeforeInfo {
  kind: "archive" | "upload"; archive?: string; file?: string;
  tiles?: { tile: string; capture_date: string; covers: number }[];
  coverage: number; shift_px: [number, number] | null; shift_m: number | null; response: number | null; corrected: boolean;
  method?: string | null; rotation_deg?: number; scale?: number; matches?: number | null; inliers?: number | null;
}

export interface InputQuality {
  stats?: Record<string, number>; reference?: Record<string, [number, number]>; outside?: string[]; unusual?: boolean; empty_share?: number; level?: CheckLevel;
}
export interface Upload {
  id: string; name: string; disaster_type: string; event_date: string | null; model_id: string; created_utc: string;
  after_file: string; before_file: string | null; source?: string | null; licence?: string | null; rights_confirmed_by?: string | null;
  input_quality?: InputQuality; privacy?: { removed: string[]; kept: string };
  status: { state: "queued" | "running" | "review" | "done" | "failed"; step?: string; error?: string; assessment_id?: string; alerts?: number };
  event_id?: string | null;
}

export type AlignChoice = "auto" | "manual" | "placed" | "after_only";
export type CheckLevel = "ok" | "warn" | "fail";
export interface Alignment {
  state: "review" | "confirmed"; choice: AlignChoice; version: number;
  source: BeforeInfo | { kind: string; tiles?: { tile: string; capture_date: string; covers: number }[]; file?: string };
  auto: BeforeInfo & { rms_px?: number | null };
  auto_notes: string[]; notes: string[];
  quality: { level: "good" | "check" | "poor" | "none"; text: string };
  manual: null | { pairs: number[][]; rotation_deg: number; scale: number; shift_m: number; residuals_m: number[]; rms_m: number; coverage: number; by: string; utc: string };
  checks: { name: string; level: CheckLevel; text: string }[];
  pixel_size_m: number; preview: { scale: number; width: number; height: number };
  confirmed_by: string | null; confirmed_utc: string | null;
}

export type ReviewStatus = "pending" | "proposed" | "confirmed" | "dismissed" | "needs_info" | "retracted";
export const REVIEW_LABEL: Record<ReviewStatus, string> = {
  pending: "Draft", proposed: "Awaiting approval", confirmed: "Confirmed", dismissed: "Dismissed", needs_info: "Needs information", retracted: "Retracted",
};
export interface ReviewHistoryItem { status: ReviewStatus; note: string; by: string; utc: string; role?: string }
export interface AbstainReason { code: string; message: string }
export interface ReviewEntry { status: ReviewStatus; note: string; reviewed_by: string | null; reviewed_utc: string | null; history?: ReviewHistoryItem[]; proposed_by?: string | null }
export interface Gate { code: string; level: "info" | "warn"; message: string }

export interface Reviews { alerts: Record<string, ReviewEntry>; counts: Record<ReviewStatus, number> }

export interface AlertContext {
  inside: { kind: string; name: string | null }[];
  within_1km: Record<string, number>;
  nearest_hospital: { name: string | null; distance_m: number } | null;
  nearest_main_road: { class: string; name: string | null; distance_m: number } | null;
  flags: string[];
}
export interface Facility { kind: string; name: string | null; lat: number; lon: number; id: string }
export interface Context {
  available: boolean | null; state?: string; error?: string; source?: string; fetched_utc?: string;
  facilities: Facility[]; alerts: Record<string, AlertContext>;
}

/** Dispatch: a confirmed alert sent to the responders, and what they reported back (api/dispatch.py). */
export type DispatchStatus = "sent" | "received" | "team_sent" | "confirmed_ground" | "not_as_described" | "stood_down";
export interface Dispatch {
  id: number; assessment_id: string; alert_id: string; unit_id: string; event_id: string | null; severity: "high" | "medium"; name: string;
  lat: number | null; lon: number | null; sent_by: string; status: DispatchStatus; level: number; sent_utc: string; due_utc: string;
  acknowledged_utc: string | null; ack_minutes: number | null; overdue: boolean; facts: { severe?: number; structures?: number; event?: string | null };
}
export interface DispatchDetail extends Dispatch { timeline: { at: string; actor: string; via: "link" | "app" | "system"; action: string; note: string }[]; lines: string[] }
export interface DispatchBoard { dispatches: Dispatch[]; counts: Record<string, number>; field: FieldPrecision }
export interface FieldView {
  name: string; alert_id: string; severity: string; lat: number | null; lon: number | null; status: DispatchStatus; facts: string[]; due: string; sent: string;
  open: boolean; expired: boolean; responses: Record<string, string>; timeline: { at: string; what: string; note: string }[]; limits: string; crops: boolean;
}
export interface EventReport { event: string; name: string; body: string; confirmed: number; last_issued: { issued_by: string; at: string } | null; issued?: number; emails?: number }

/** An event: a disaster an analyst recorded, and the image pairs uploaded for it (api/events.py). */
export interface EventAlerts { alerts: number; high: number; medium: number; pending: number; proposed: number; confirmed: number; dismissed: number; needs_info: number; retracted: number }
export interface EventSummary {
  id: string; name: string; disaster_type: string; event_date: string | null; place: string; source: string; licence: string; unit: string;
  created_by: string; rights_confirmed_by: string; created_utc: string; pairs: number; processing: number; states: Record<string, number>; alerts: EventAlerts;
}
export interface EventItem { id: string; name: string; status: Upload["status"]; created_utc: string; created_by: string; reviews: Partial<EventAlerts> }
export interface EventDetail extends EventSummary { items: EventItem[] }
export interface EventSample { id: string; name: string; about: string; pairs: number | null; disaster_type: string; event_date: string; place: string; source: string; licence: string; mb: number }
export interface NewEvent { name: string; disaster_type: string; event_date: string; place: string; source: string; licence: string; rights_confirmed: boolean }

export const DISASTER_TYPES = ["earthquake", "fire", "flooding", "wind", "tsunami", "volcano", "other"];

export interface BuildingProps {
  building_id: string; predicted_class: DamageClass | null; class_probabilities: Record<DamageClass, number>;
  confidence: number; review_status: "auto" | "needs_review"; reason_codes: string[]; true_class: DamageClass | null;
  model_id: string; inference_mode: string; centroid_px: [number, number]; centroid_lnglat: [number, number] | null;
  localized_fraction: number | null; area_m2?: number;
}

export interface Feature {
  type: "Feature"; id: string; properties: BuildingProps;
  geometry: { type: "Polygon"; coordinates: number[][][] } | { type: "MultiPolygon"; coordinates: number[][][][] };
}

export interface Zone {
  zone_id: string; buildings: number; counts: Record<DamageClass, number>; priority: number;
  centroid_px: [number, number]; centroid_lat: number; centroid_lon: number; hull_px: [number, number][];
  member_ids: string[];
}

export interface Summary {
  buildings: number; assessed: number; needs_review: number; coverage: number;
  predicted: Record<DamageClass | "not-detected", number>; truth: Record<DamageClass | "un-classified", number>;
  severe_assessed: number; severe_share: number;
  vs_truth: { buildings_compared?: number; accuracy?: number; macro_f1_present_classes?: number; confusion?: number[][] };
}

export interface Alert {
  alert_id: string; severity: "high" | "medium"; status: string; rule: string;
  severe_area_m2: number; building_area_m2: number; severe_share: number; structures: number; severe: number;
  counts: Record<DamageClass, number>; centroid_px: [number, number]; centroid_lat: number; centroid_lon: number;
  area_m2: number; hull_px: [number, number][]; member_ids: string[];
  low_confidence_structures?: number; low_confidence_share?: number;
}

export interface Benchmark {
  xbd_buildings: number; xbd_found: number; recall: number; detections: number; detections_on_buildings: number;
  precision: number; note: string;
}

export interface Assessment {
  id: string; kind?: "area"; pair_id: string; created_utc: string; scene: Scene;
  alerts?: Alert[]; alert_rule?: string; benchmark?: Benchmark; below_threshold?: unknown[];
  model: { id: string; label: string; kind: string; mode: string; run: string; checkpoint: string; git_commit: string; epoch: number; arch: string };
  review_confidence_threshold: number; summary: Summary; zones: Zone[];
  isolated_severe: { building_id: string; predicted_class: DamageClass; centroid_px: [number, number]; centroid_lat: number; centroid_lon: number }[];
  scene_metrics: { xview2?: { score: number; loc_f1: number; dmg_f1: number } };
  has_damage_map: boolean; features: Feature[]; gates?: Gate[];
  abstained?: boolean; abstain_reasons?: AbstainReason[]; withheld_alerts?: Alert[]; alert_rule_version?: number | null; low_confidence_share?: number;
  provenance?: { app_commit?: string | null; checkpoint?: { run: string; sha256: string | null }; inputs?: Record<string, { sha256?: string | null; source?: string }>;
    thresholds?: Record<string, unknown> };
}

async function json<T>(r: Response): Promise<T> {
  if (r.status === 401) window.dispatchEvent(new Event("auth-expired"));
  if (!r.ok) {
    const text = await r.text();
    let detail = text;
    try { detail = JSON.parse(text).detail ?? text; } catch { /* plain text */ }
    throw new Error(String(detail).slice(0, 300));
  }
  return r.json() as Promise<T>;
}

export const api = {
  models: () => fetch("/api/models").then(json<ModelInfo[]>),
  scene: (pair_id: string) => fetch(`/api/scenes/${pair_id}`).then(json<Scene>),
  scenes: (split = "hold") => fetch(`/api/scenes?split=${split}`).then(json<{ disasters: string[]; scenes: Scene[]; dataset?: boolean }>),
  assess: async (pair_id: string, model_id: string): Promise<Assessment> => {
    const r = await fetch("/api/assess", {
      method: "POST", headers: { "Content-Type": "application/json", }, body: JSON.stringify({ pair_id, model_id }),
    }).then(json<{ id: string }>);
    return fetch(`/api/assessments/${r.id}`).then(json<Assessment>);
  },
  assessArea: async (pair_id: string, model_id: string): Promise<Assessment> => {
    const r = await fetch("/api/assess-area", {
      method: "POST", headers: { "Content-Type": "application/json", }, body: JSON.stringify({ pair_id, model_id }),
    }).then(json<{ id: string }>);
    return fetch(`/api/assessments/${r.id}`).then(json<Assessment>);
  },
  setGeoOffset: (aid: string, east_m: number, north_m: number, method: string, note?: string) =>
    fetch(`/api/assessments/${aid}/geo-offset`, { method: "PUT", headers: { "Content-Type": "application/json", }, body: JSON.stringify({ east_m, north_m, method, note }) }).then(json<GeoOffset>),
  measureGeoOffset: (aid: string) => fetch(`/api/assessments/${aid}/geo-offset/measure`, { method: "POST" }).then(json<GeoSuggestion>),
  assessment: (aid: string) => fetch(`/api/assessments/${aid}`).then(json<Assessment>),
  policy: () => fetch("/api/policy").then(json<{ upload_retention_days: number | null; notice: string }>),
  uploads: () => fetch("/api/uploads").then(json<Upload[]>),
  upload: (form: FormData) => fetch("/api/uploads", { method: "POST", body: form }).then(json<Upload>),
  examples: () => fetch("/api/examples").then(json<Example[]>),
  exampleFile: async (id: string, name: string) => {
    const r = await fetch(`/api/examples/${encodeURIComponent(id)}/${encodeURIComponent(name)}`);
    if (!r.ok) throw new Error(`${name}: ${r.status}`);
    return new File([await r.blob()], name, { type: r.headers.get("content-type") ?? "" });
  },
  reviews: (aid: string) => fetch(`/api/assessments/${aid}/reviews`).then(json<Reviews>),
  review: (aid: string, alertId: string, status: ReviewStatus, note: string, seconds?: number, evidence_viewed?: boolean) =>
    fetch(`/api/assessments/${aid}/alerts/${alertId}/review`, {
      method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ status, note, seconds, evidence_viewed }),
    }).then(json<ReviewEntry & { counts: Record<ReviewStatus, number> }>),
  context: (aid: string) => fetch(`/api/assessments/${aid}/context`).then(json<Context>),
  exportUrl: (aid: string, kind: "alerts.geojson" | "structures.geojson" | "csv", include?: string) =>
    kind === "csv" ? `/api/assessments/${aid}/export.csv${include ? `?include=${include}` : ""}`
      : `/api/assessments/${aid}/export.geojson?layer=${kind.split(".")[0]}${include ? `&include=${include}` : ""}`,
  editUpload: (id: string, patch: { name?: string; disaster_type?: string; event_date?: string }) =>
    fetch(`/api/uploads/${id}`, { method: "PATCH", headers: { "Content-Type": "application/json", }, body: JSON.stringify(patch) }).then(json<Upload>),
  deleteUpload: (id: string) => fetch(`/api/uploads/${id}`, { method: "DELETE" }).then(json<{ deleted: string }>),
  alignment: (id: string) => fetch(`/api/uploads/${id}/alignment`).then(json<Alignment>),
  previewUrl: (id: string, which: "after" | "before_placed" | "before_auto" | "before_manual", v: number) => `/api/uploads/${id}/preview/${which}?v=${v}`,
  alignManually: (id: string, pairs: number[][]) =>
    fetch(`/api/uploads/${id}/alignment/manual`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ pairs }) }).then(json<Alignment>),
  chooseAlignment: (id: string, choice: AlignChoice) =>
    fetch(`/api/uploads/${id}/alignment/choose`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ choice }) }).then(json<Alignment>),
  confirmAlignment: (id: string) => fetch(`/api/uploads/${id}/alignment/confirm`, { method: "POST" }).then(json<Upload>),
  events: () => fetch("/api/events").then(json<EventSummary[]>),
  event: (id: string) => fetch(`/api/events/${id}`).then(json<EventDetail>),
  eventReport: (id: string) => fetch(`/api/events/${id}/report`).then(json<EventReport>),
  issueEventReport: (id: string) => fetch(`/api/events/${id}/report`, { method: "POST" }).then(json<EventReport>),
  dispatchBoard: () => fetch("/api/dispatch").then(json<DispatchBoard>),
  dispatch: (id: number) => fetch(`/api/dispatch/${id}`).then(json<DispatchDetail>),
  dispatchUpdate: (id: number, action: string, note: string) =>
    fetch(`/api/dispatch/${id}/update`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ action, note }) }).then(json<DispatchDetail>),
  field: (token: string) => fetch(`/api/field/${encodeURIComponent(token)}`, { credentials: "omit" }).then(json<FieldView>),
  fieldRespond: (token: string, action: string, note: string, who: string) =>
    fetch(`/api/field/${encodeURIComponent(token)}`, { method: "POST", credentials: "omit", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ action, note, who }) }).then(json<FieldView>),
  fieldCropUrl: (token: string, phase: "pre" | "post") => `/api/field/${encodeURIComponent(token)}/crop/${phase}`,
  eventSamples: () => fetch("/api/events/samples").then(json<EventSample[]>),
  createEvent: (e: NewEvent) => fetch("/api/events", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(e) }).then(json<EventDetail>),
  addEventPairs: (id: string, zip: File | null, sample?: string) => {
    const f = new FormData();
    if (zip) f.append("archive", zip);
    if (sample) f.append("sample", sample);
    return fetch(`/api/events/${id}/pairs`, { method: "POST", body: f }).then(json<{ added: string[]; skipped: { pair: string; why: string }[]; event: EventDetail }>);
  },
  imageUrl: (pair_id: string, phase: "pre" | "post") => `/api/scenes/${pair_id}/image/${phase}`,
  cropUrl: (aid: string, fid: string, phase: "pre" | "post") => `/api/assessments/${aid}/features/${fid}/crop/${phase}`,
  geoUrl: (id: string, layer: "pre" | "post" | "damage") => `/api/assessments/${id}/geo/${layer}`,
  damageMapUrl: (id: string) => `/api/assessments/${id}/damage-map`,
  reportUrl: (id: string, fmt: "html" | "md") => `/api/assessments/${id}/report.${fmt}`,
};

export const pct = (x: number | undefined, d = 0) => (x === undefined ? "–" : `${(x * 100).toFixed(d)}%`);

/** "hurricane-harvey" -> "Hurricane Harvey" */
export const titleCase = (s: string) => s.split("-").map((w) => w.charAt(0).toUpperCase() + w.slice(1)).join(" ");
/** "hurricane-harvey_00000149" -> "00000149" */
export const tileNo = (pairId: string) => pairId.split("_").pop() ?? pairId;


// ---- accounts ---------------------------------------------------------------------------------------------------
export type Role = string;   // a role key: the four built-in roles or one an administrator created
export interface User {
  username: string; name: string; role: Role; role_label: string; unit: string; unit_name: string; unit_path: string; active: boolean;
  must_change_password: boolean; created_utc?: string; last_login_utc?: string | null; permissions: string[]; temporary_password?: string | null;
  two_step?: boolean; two_step_expected?: boolean; email?: string | null;
}
export interface RoleInfo { key: string; label: string; description: string; builtin: boolean; permissions: string[]; users: number }
export interface PermissionInfo { key: string; description: string; sensitive: boolean }
export interface PermissionCatalogue { permissions: PermissionInfo[]; conflicts: { a: string; b: string; reason: string }[] }
export interface UnitInfo { id: string; name: string; parent: string | null; path: string; users: number }
export interface AuditEntry { seq: number; utc: string; action: string; actor: string; assessment: string | null; detail: Record<string, unknown> }
export interface ApprovalOutcome { status: "pending" | "applied"; id: number; approvers: number }
export interface ApprovalRequest {
  id: number; kind: string; subject: string; payload: Record<string, unknown>; state: string; requested_by: string; decided_by: string | null; decision_note: string | null;
  self_approved: boolean; requested_utc: string; expires_utc: string; decided_utc: string | null; description: string; can_decide: boolean; can_withdraw: boolean;
  approvers_needed?: number; endorse_permission?: string | null; policy_notes?: PolicyNote[]; endorsements?: { username: string; note: string; at_utc: string }[];
  can_endorse?: boolean; waiting_for_cosign?: boolean;
}
export interface PolicyNote { policy: string; version: number; name: string; mode: PolicyMode; message: string; risks: string[]; endorse_permission: string | null }
export type PolicyMode = "block" | "warn" | "cosign" | "notify";
export interface PolicyBody {
  name: string; point: string; mode: PolicyMode; message: string; enabled: boolean; endorse_permission?: string | null; notify_permission?: string | null;
  match?: { method?: string; path?: string; tool?: string } | null;
  condition: { risk?: { category: string | null; component: string | null; min_band: string; names_subject: boolean; statuses: string[] }; trust?: { below: number; min_runs: number };
    behaviour?: { metric: "fast_approvals"; seconds: number; share_above: number; min_n: number; days: number } };
}
export interface Policy extends PolicyBody { id: string; version: number; set_by: string; approved_by: string | null; decision_ref: string | null; set_at: string; hits_30d: number; pending: number | null }
export interface PolicyHit { id: number; policy_id: string; policy_version: number; point: string; subject: string; outcome: "blocked" | "warned" | "cosign_required" | "notified"; actor: string; risks: string[]; detail: Record<string, unknown>; at_utc: string }
export interface AgentTrust { agent: string; score: number | null; runs: number; passed: number | null; accepted: number | null; decided?: number; refused: number; window: number }
export interface PoliciesInfo { policies: Policy[]; points: Record<string, string>; modes: Record<string, string>; permissions: string[]; statuses: string[]; hits: PolicyHit[]; trust: AgentTrust[] }
export interface ApprovedModel { approval?: ApprovalOutcome; gate?: unknown; default_model: string | null; approved_utc?: string; approved_by?: string; reason?: string; previous?: string | null; available?: { id: string; label: string }[] }
export const can = (u: User, perm: string) => u.permissions.includes(perm);
export interface DemoAccounts { password: string; accounts: { username: string; name: string; role: string; role_label: string; unit: string }[] }

const send = (method: string, url: string, body?: unknown) =>
  fetch(url, { method, headers: body === undefined ? undefined : { "Content-Type": "application/json" }, body: body === undefined ? undefined : JSON.stringify(body) });

export const accounts = {
  me: () => fetch("/api/auth/me").then(json<User>),
  demo: () => fetch("/api/auth/demo-accounts").then((r) => (r.ok ? r.json() as Promise<DemoAccounts> : null)).catch(() => null),
  login: async (username: string, password: string, code?: string): Promise<User> => {
    const r = await send("POST", "/api/auth/login", { username, password, code: code || undefined });
    if (r.status === 401) {
      const body = await r.json().catch(() => ({}));
      if (body?.detail?.two_step) throw new TwoStepNeeded(body.detail.message);
      throw new Error(typeof body?.detail === "string" ? body.detail : "wrong username or password");
    }
    return json<User>(r);
  },
  twoStepSetup: () => send("POST", "/api/auth/two-step/setup").then(json<{ secret: string; uri: string }>),
  twoStepEnable: (code: string) => send("POST", "/api/auth/two-step/enable", { code }).then(json<User>),
  twoStepDisable: (password: string) => send("POST", "/api/auth/two-step/disable", { password }).then(json<User>),
  logout: () => send("POST", "/api/auth/logout").then(json<{ ok: boolean }>),
  changePassword: (current: string, next: string) => send("POST", "/api/auth/password", { current, new: next }).then(json<{ ok: boolean }>),
  users: () => fetch("/api/admin/users").then(json<User[]>),
  addUser: (u: { username: string; name: string; role: Role; unit: string; password?: string }) => send("POST", "/api/admin/users", u).then(json<User>),
  editUser: (username: string, patch: { name?: string; role?: Role; unit?: string; active?: boolean }) => send("PATCH", `/api/admin/users/${username}`, patch).then(json<User>),
  resetPassword: (username: string) => send("POST", `/api/admin/users/${username}/reset-password`).then(json<{ username: string; temporary_password: string }>),
  roles: () => fetch("/api/admin/roles").then(json<RoleInfo[]>),
  permissions: () => fetch("/api/admin/permissions").then(json<PermissionCatalogue>),
  addRole: (r: { key: string; label: string; description: string; permissions: string[]; based_on?: string }) => send("POST", "/api/admin/roles", r).then(json<RoleInfo>),
  setRolePermissions: (key: string, permissions: string[], reason: string) => send("PUT", `/api/admin/roles/${key}/permissions`, { permissions, reason }).then(json<{ approval: ApprovalOutcome }>),
  approvals: (state?: string) => fetch(`/api/approvals${state ? `?state=${state}` : ""}`).then(json<ApprovalRequest[]>),
  decideApproval: (id: number, approve: boolean, note: string) => send("POST", `/api/approvals/${id}/${approve ? "approve" : "reject"}`, { note }).then(json<ApprovalRequest>),
  withdrawApproval: (id: number) => send("POST", `/api/approvals/${id}/withdraw`).then(json<ApprovalRequest>),
  endorseApproval: (id: number, note: string) => send("POST", `/api/approvals/${id}/endorse`, { note }).then(json<ApprovalRequest>),
  deleteRole: (key: string) => send("DELETE", `/api/admin/roles/${key}`).then(json<{ deleted: string }>),
  units: () => fetch("/api/admin/units").then(json<UnitInfo[]>),
  addUnit: (name: string, parent: string) => send("POST", "/api/admin/units", { name, parent }).then(json<UnitInfo>),
  editUnit: (id: string, patch: { name?: string; parent?: string }) => send("PATCH", `/api/admin/units/${id}`, patch).then(json<UnitInfo>),
  audit: (limit = 300, assessment?: string) => fetch(`/api/audit?limit=${limit}${assessment ? `&assessment=${encodeURIComponent(assessment)}` : ""}`).then(json<AuditEntry[]>),
  auditVerify: () => fetch("/api/audit/verify").then(json<{ ok: boolean; entries: number; first_bad_line: number | null; reason: string }>),
  approvedModel: () => fetch("/api/approved-model").then(json<ApprovedModel>),
  approveModel: (model_id: string, reason: string, exception?: string) =>
    send("PUT", "/api/admin/approved-model", { model_id, reason, exception: exception || undefined }).then(json<ApprovedModel>),
  thresholds: () => fetch("/api/semantic/thresholds").then(json<Threshold[]>),
  thresholdHistory: (key: string) => fetch(`/api/semantic/thresholds/${key}/history`).then(json<ThresholdVersion[]>),
  setThreshold: (key: string, value: number, reason: string) => send("PUT", `/api/admin/thresholds/${key}`, { value, reason }).then(json<{ approval: ApprovalOutcome }>),
};

export class TwoStepNeeded extends Error {}

// ---- governance ---------------------------------------------------------------------------------------------------
export interface Threshold { version: number; key: string; value: number; effective_utc: string; set_by: string; decision_ref: string | null; note: string | null;
  min?: number; max?: number; description?: string; origin: "initial" | "approved"; owner: string | null; rationale: string | null; source: string | null;
  used_by: string | null; reviewed_by: string | null; reviewed_utc: string | null; review_note: string | null; needs_review: boolean; versions: number }
export interface ThresholdVersion { value: number; effective_utc: string; set_by: string; decision_ref: string | null; note: string | null }
export type EvidenceStatus = "ok" | "fail" | "not measured";
export interface Evidence { type: "test" | "live" | "file" | "file_contains" | "record"; ref?: string; check?: string; status: EvidenceStatus; detail: string; how: string }
export type ControlStatus = "met" | "partly met" | "not met" | "not measured";
export interface Control { id: string; stage: string; name: string; rule: string; owner: string; evidence: Evidence[]; frameworks: Record<string, string[]>; status: ControlStatus; rulebook_version?: number;
  weak: boolean; problem: string | null; next_action: string | null }
export interface Requirement { id: string; title: string; controls: string[]; status: "met" | "partly met" | "not met" }
export interface Framework { key: string; name: string; role: string; how: string; requirements: Requirement[]; met: number; partly: number; total: number; score: number | null }
export interface Followups { incidents_overdue: number; incidents_unassigned: number; thresholds_unreviewed: number; risks_overdue: number; proposals_pending: number;
  approvals_pending: number }
export interface ComplianceHistory { days: { day: string; counts: Record<ControlStatus, number>; frameworks: Record<string, number | null>; rulebook: Record<string, number> }[];
  changes: { day: string; control: string; from: string; to: string }[];
  rulebook: { part: string; version: number; set_by: string; set_at: string; decision_ref: string; reason: string }[] }
export interface ComplianceFinding { id: number; run_id: number; skill: string; kind: string; control_ids: string[]; framework: string | null; article: string | null;
  quote: string | null; statement: string; action: string | null; owner: string | null; state: string; created_at: string; decided_by: string | null; note: string | null }
export interface CorrectiveAction { id: number; control_id: string; finding_id: number | null; action: string; owner: string; assigned_to: string | null;
  due_at: string; state: string; overdue: boolean; created_by: string; created_at: string; closed_by: string | null; closed_at: string | null; note: string | null;
  control_status: string | null }
export interface ComplianceGains {
  evidence: { controls: number; live: number; tested: number; document_only: number; share_live: number | null };
  findings: { filed: number; decided: number; accepted_or_acted: number; open: number; gaps_confirmed: number; share_accepted: number | null; by_skill: Record<string, number> };
  speed: { median_hours_finding_to_decision: number | null; median_hours_change_to_review: number | null; n_change_reviews: number };
  actions: { opened: number; open: number; overdue: number; closed_by_evidence: number; median_days_open: number | null; median_days_to_close: number | null };
  agent: { runs: number; passed: number; tokens: number; tokens_per_useful_finding: number | null };
  history: { days_kept: number; since: string | null; rulebook_changes: number }; about: string }
export interface ControlRegister { checked_utc: string; tests_run_utc: string | null; stages: string[]; controls: Control[]; counts: Record<ControlStatus, number>; frameworks: Framework[];
  followups?: Followups }
export interface Criterion { id: string; group: string; text: string; metric: string; op: string; value: number | boolean; measured: number | boolean | null; status: "pass" | "fail" | "not measured" }
export interface Scorecard { model: string; criteria: Criterion[]; passed: number; failed: string[]; missing: string[]; gate_open: boolean }
export interface RegistryModel { id: string; label: string; run: string; status: "approved" | "candidate" | "retired"; approved_by: string | null; approved_utc: string | null;
  checkpoint_sha256: string | null; test_score: number | null; hold_score: number | null; passed: number; failed: string[]; missing: string[]; gate_open: boolean; card_saved: boolean }
export interface Precision { decided: number; confirmed: number; dismissed: number; retracted: number; precision: number | null }
export interface FieldPrecision { results: number; confirmed_ground: number; not_as_described: number; precision: number | null; window: number }
export interface Monitoring {
  field_precision: FieldPrecision;
  live_precision: { window: number; floor: number; overall: Precision; by_model: Record<string, Precision>; by_hazard: Record<string, Precision>;
    dismissal_reasons: { note: string; reviewed_by: string; utc: string }[]; below_floor: boolean; enough_data: boolean };
  abstention: { days: number; total: number; abstained: number; rate: number | null; reasons: { reason: string; n: number }[] };
  drift: { ratio: number; last_30_days: { n: number; unusual: number; share: number | null }; previous_30_days: { n: number; unusual: number; share: number | null };
    rising: boolean; months: { month: string; uploads: number; unusual: number; empty_share: number | null; brightness: number | null }[] };
  review_behaviour: { seconds: number; confirmations: number; measured: number; quick: number; no_evidence: number; flagged: number; median_seconds: number | null;
    share_flagged: number | null; by_reviewer: { actor: string; confirmations: number; flagged: number }[] };
  agents?: AgentMonitoring;
  incidents: { open: number; urgent: number; overdue: number; unassigned: number; total: number }; pending_approvals: number;
  checks: CheckStatus[]; scheduler: { interval_s: number; enabled?: boolean; last_run_utc?: string | null };
}
export interface CheckStatus { key: string; label: string; what: string; ok: boolean | null; measured: string | null; last_utc: string | null; passing_since_utc: string | null;
  incident_id: number | null; incident_state: string | null; incident_assignee: string | null; incident_title: string | null; incident_severity: string | null;
  thresholds: { key: string; value: number }[] }
export interface IncidentEvent { actor: string; action: string; note: string; utc: string }
export type IncidentState = "open" | "assessed" | "investigating" | "resolved" | "closed";
export interface Incident { id: number; kind: string; severity: "low" | "medium" | "high" | "serious"; title: string; description?: string; source: "person" | "check";
  state: IncidentState; opened_by: string; unit_id: string | null; links: Record<string, string>; opened_utc: string; closed_utc: string | null;
  cause?: string | null; resolution?: string | null; closed_by?: string | null; events?: IncidentEvent[]; assignee: string | null; assigned_utc: string | null;
  due_utc: string | null; overdue: boolean; risk_id: string | null; risk_text: string | null; resolved_by: string | null; resolved_utc: string | null;
  next_step: string; handlers?: string[]; dedup_key: string | null;
  ai?: { runs: { id: number; state: RunState; task: string; started_how: string; outcome: string; next: string; started_utc: string }[]; not_automatic: string | null } }
export interface Risk { id: string; stage: string; category: string | null; subcategory: string | null; component: string | null; risk: string; cause: string; likelihood: number; severity: number; score: number; controls: string[]; planned: string;
  owner: string; residual: string; status: "open" | "reduced" | "accepted" | "closed"; next_review: string; overdue: boolean; updated_by: string; updated_utc: string;
  origin: "initial" | "person" | "agent" | "system"; created_by: string | null; incidents: number; open_incidents: number; pending_proposals: number; pending_changes: number;
  linked?: { id: number; title: string; severity: string; state: string; opened: string }[]; approval?: { status: string; id: number; approvers: number } }
export type ProposalKind = "rescore" | "new_risk" | "new_cause" | "not_a_risk";
export interface RiskProposal { id: number; kind: ProposalKind; risk_id: string | null; risk_text: string | null; proposal: Record<string, unknown>; evidence: string;
  proposed_by: string; state: "pending" | "accepted" | "rejected"; decided_by: string | null; note: string | null; at_utc: string; decided_utc: string | null;
  source: "process" | "signal" | "person" | "agent"; signal_ids: number[]; run_id?: number | null; card?: TriageCard; outcome?: ProposalKind | null;
  result_risk?: string | null }
export interface TriageCard { skill?: string; run_id?: number; ref?: string; outcome?: ProposalKind; statement?: string; evidence?: string; beyond_normal?: string;
  reaches?: "nobody" | "analyst" | "officer" | "responders" | "people"; covered_by?: string[]; links?: string[]; link_reasons?: { risk_id: string; why: string }[];
  category?: string; subcategory?: string | null; component?: string;
  suggested?: { likelihood: number; severity: number; reason: string }; assessor?: { likelihood: number; severity: number; reason: string; run_id: number } | null }
export interface TriageItem extends RiskProposal { card: TriageCard; category: string | null; component: string | null;
  signals: { id: number; sensor_id: string; sensor_name: string; severity: string; summary: string; measured: number | null; limit_value: number | null;
    baseline: number | null; n: number | null; state: string; occurrences: number }[];
  covered: { id: string; risk: string; score: number; named: boolean }[]; score: number | null; band: FwBand | null }

// ---- the risk engine: framework, sensors, signals -------------------------------------------------------------------
export interface FwCategory { id: string; name: string; question: string; subcategories: { id: string; name: string }[] }
export interface FwStep { level: number; name: string; meaning: string }
export interface FwBand { band: string; name: string; min: number; max: number; may_accept: boolean; act_within_days: number | null; requires: string }
export interface FrameworkBody { categories: FwCategory[]; components: { id: string; name: string }[]; likelihood: FwStep[]; severity: FwStep[]; appetite: FwBand[] }
export interface RiskFramework extends FrameworkBody { version: number; set_by: string; set_utc: string; decision_ref: string; reason: string }
export interface FrameworkInfo { framework: RiskFramework; history: { version: number; set_by: string; set_utc: string; decision_ref: string; reason: string;
  categories: number; components: number }[]; pending: { id: number; requested_by: string; reason: string } | null }
export type Num = number | { threshold: string };
export interface MeasureRule { op: "above" | "at_least" | "below" | "at_most"; compare: "fixed" | "previous" | "rest"; limit?: Num; factor?: Num; segment?: string;
  min_n?: Num; window?: Num; when_no_baseline?: Num; auto_resolve?: boolean }
export interface EventRule { match: { field: string; op: string; value?: string | number }[]; count: number; within_minutes?: number; group_by?: string }
export interface SensorDef { id: string; name: string; description: string; component: string; category: string; subcategory: string | null; kind: "measure" | "event";
  source: string; rule: MeasureRule | EventRule; severity: "low" | "medium" | "high" | "serious"; action: "signal" | "incident"; enabled: boolean }
export interface Sensor extends SensorDef { version: number; set_by: string; set_utc: string; decision_ref: string; reason: string; origin: "initial" | "approved";
  last_utc: string | null; ok: boolean | null; measured: string | null; value: number | null; n: number | null; incident_id: number | null; open_signals: number;
  signals: number; pending_change: number | null; pending_by: string | null }
export interface SensorCatalogue { measures: { key: string; label: string; component: string; unit: string; what: string; segments: string[]; baseline: boolean; window: boolean }[];
  events: { key: string; label: string; component: string; fields: Record<string, "text" | "number" | "bool"> }[]; measure_ops: string[]; event_ops: string[]; compare: string[] }
export interface SensorListing { sensors: Sensor[]; proposed: (Partial<SensorDef> & { id: string; pending_change: number; pending_by: string; reason?: string })[];
  catalogue: SensorCatalogue }
export interface DryRun { ok: boolean | null; text: string; value: number | null; n: number | null; limit: number | null; baseline: number | null;
  would_raise: { segment: string | null; summary: string }[]; period: string }
export interface RiskSignal { id: number; sensor_id: string; sensor_version: number; sensor_name: string; sensor_kind: "measure" | "event"; component: string; category: string;
  subcategory: string | null; segment: string | null; severity: "low" | "medium" | "high" | "serious"; occurrences: number; summary: string; measured: number | null;
  limit_value: number | null; baseline: number | null; n: number | null; evidence: Record<string, unknown> & { entries?: Record<string, unknown>[] }; incident_id: number | null;
  state: "open" | "proposed" | "dismissed"; decided_by: string | null; note: string | null; proposal_id: number | null; first_utc: string; last_utc: string; decided_utc: string | null }
export interface SignalCounts { open: number; urgent: number; total: number }
export type ApprovalResult = { status: "pending" | "applied"; id: number; approvers: number }
export interface Decision { id: number; utc: string; kind: string; decision: string; reason: string; decided_by: string; approved_by: string | null; ref: string | null;
  origin: "historical" | "app"; approval_id: number | null }
export interface DataUpload { id: string; name: string; unit_id: string; created_by: string; disaster_type: string; source: string | null; licence: string | null;
  rights_confirmed_by: string | null; created: string; unusual: boolean | null; empty_share: number | null; metadata_removed: string[] | null; assessments: number;
  alerts: number; confirmed: number; abstained: boolean | null; delete_after: string | null; days_left: number | null;
  issues: { severity: "high" | "medium" | "low"; text: string; who: string }[] }
export interface DataRegister {
  datasets: { name: string; use: string; pairs: number; source: string; licence: string; verified: string; hashes: string; datasheet: string }[];
  training_sets: { id: number; name: string; layout: string; source: string | null; licence: string | null; state: string; registered_by: string; approved_by: string | null;
    approved: string | null; has_datasheet: boolean; manifest: string | null; runs: number; runs_done: number }[];
  uploads: DataUpload[];
  retention_days: number | null; notice: string;
  attention: { severity: "high" | "medium" | "low"; subject: string; text: string; who: string }[];
  summary: { uploads: number; rights_confirmed: number; metadata_removed: number; unusual: number; due_30: number; overdue: number; deleted_90: number;
    deleted_by_rule_90: number; datasets: number; datasets_approved: number; licences: Record<string, number> };
}
export interface AccessRow { username: string; name: string; role: string; unit: string; active: boolean; last_login_utc: string | null; two_step: boolean;
  last_review: { decision: string; note: string; reviewed_by: string; reviewed: string; current: boolean } | null; due: boolean }

export const gov = {
  controls: () => fetch("/api/gov/controls").then(json<ControlRegister>),
  complianceHistory: () => fetch("/api/gov/compliance/history").then(json<ComplianceHistory>),
  complianceFindings: (state = "open") => fetch(`/api/gov/compliance/findings?state=${state}`).then(json<{ findings: ComplianceFinding[] }>),
  decideFinding: (id: number, decision: string, note = "") => send("POST", `/api/gov/compliance/findings/${id}/decide`, { decision, note }).then(json<{ action?: number; control_change_requests?: number[] }>),
  complianceGains: () => fetch("/api/gov/compliance/gains").then(json<ComplianceGains>),
  correctiveActions: (state = "open") => fetch(`/api/gov/compliance/actions?state=${state}`).then(json<{ actions: CorrectiveAction[] }>),
  closeAction: (id: number, note: string) => send("POST", `/api/gov/compliance/actions/${id}/close`, { note }).then(json<{ state: string }>),
  askAnalyst: (body: { skill: string; control_id?: string; framework?: string; article?: string; text?: string }) =>
    send("POST", "/api/gov/compliance/analyst", body).then(json<{ id: number }>),
  proposeControl: (id: string, control: Record<string, unknown> | null, reason: string) => send("POST", "/api/gov/controls", { id, control, reason }).then(json<ApprovalResult>),
  technicalFileUrl: "/api/gov/technical-file.md",
  runChecks: () => send("POST", "/api/gov/checks").then(json<{ raised: Incident[] }>),
  models: () => fetch("/api/gov/models").then(json<{ models: RegistryModel[]; criteria: { criteria: Criterion[]; written_utc: string } }>),
  model: (id: string) => fetch(`/api/gov/models/${id}`).then(json<{ id: string; label: string; scorecard: Scorecard; config: Record<string, unknown> }>),
  card: (id: string) => fetch(`/api/gov/models/${id}/card`).then(json<{ model: string; draft: boolean; markdown: string }>),
  data: () => fetch("/api/gov/data").then(json<DataRegister>),
  decisions: () => fetch("/api/gov/decisions").then(json<Decision[]>),
  monitoring: () => fetch("/api/gov/monitoring").then(json<Monitoring>),
  incidents: (state?: string) => fetch(`/api/gov/incidents${state ? `?state=${state}` : ""}`).then(json<Incident[]>),
  incident: (id: number) => fetch(`/api/gov/incidents/${id}`).then(json<Incident>),
  openIncident: (b: { kind: string; severity: string; title: string; description: string; assessment?: string; alert_id?: string }) =>
    send("POST", "/api/gov/incidents", b).then(json<Incident>),
  incidentAction: (id: number, action: "assess" | "note" | "close" | "reopen" | "resolve" | "assign" | "decline" | "link-risk",
    b: { note?: string; severity?: string; cause?: string; resolution?: string; risk_id?: string; to?: string }) =>
    send("POST", `/api/gov/incidents/${id}/${action}`, b).then(json<Incident>),
  risks: () => fetch("/api/gov/risks").then(json<Risk[]>),
  risk: (id: string) => fetch(`/api/gov/risks/${id}`).then(json<Risk>),
  riskOptions: () => fetch("/api/gov/risk-options").then(json<{ id: string; risk: string }[]>),
  proposals: (state = "pending") => fetch(`/api/gov/risk-proposals?state=${state}`).then(json<RiskProposal[]>),
  decideProposal: (id: number, accept: boolean, note: string) => send("POST", `/api/gov/risk-proposals/${id}/${accept ? "accept" : "reject"}`, { note }).then(json<unknown>),
  reviewThreshold: (key: string, note: string) => send("POST", `/api/gov/thresholds/${key}/review`, { note }).then(json<Threshold>),
  updateRisk: (id: string, b: Partial<Risk> & { reason: string }) => send("PUT", `/api/gov/risks/${id}`, b).then(json<Risk>),
  addRisk: (b: Partial<Risk> & { reason: string }) => send("POST", "/api/gov/risks", b).then(json<Risk>),
  framework: () => fetch("/api/gov/risk-framework").then(json<FrameworkInfo>),
  proposeFramework: (framework: FrameworkBody, reason: string) => send("POST", "/api/gov/risk-framework", { framework, reason }).then(json<ApprovalResult>),
  sensors: () => fetch("/api/gov/sensors").then(json<SensorListing>),
  sensor: (id: string) => fetch(`/api/gov/sensors/${id}`).then(json<Sensor & { versions: Sensor[] }>),
  proposeSensor: (sensor: SensorDef, reason: string) => send("POST", "/api/gov/sensors", { sensor, reason }).then(json<ApprovalResult>),
  testSensor: (sensor: SensorDef) => send("POST", "/api/gov/sensors/test", { sensor }).then(json<DryRun>),
  runSensors: () => send("POST", "/api/gov/sensors/run").then(json<{ incidents: number[]; signals: SignalCounts }>),
  signals: (state = "open") => fetch(`/api/gov/risk-signals?state=${state}`).then(json<{ signals: RiskSignal[]; counts: SignalCounts }>),
  dismissSignal: (id: number, note: string) => send("POST", `/api/gov/risk-signals/${id}/dismiss`, { note }).then(json<RiskSignal>),
  proposeFromSignal: (id: number, b: { signal_ids?: number[]; note: string; risk_id?: string; risk?: string; cause?: string; category?: string; subcategory?: string;
    component?: string; likelihood?: number; severity?: number; owner?: string }) =>
    send("POST", `/api/gov/risk-signals/${id}/propose`, b).then(json<{ proposal: number; signals: number[] }>),
  policies: () => fetch("/api/gov/policies").then(json<PoliciesInfo>),
  proposePolicy: (id: string | null, policy: PolicyBody, reason: string) => send("POST", "/api/gov/policies", { id, policy, reason }).then(json<{ status: string; id: number }>),
  checkPolicy: (policy: PolicyBody) => send("POST", "/api/gov/policies/check", policy).then(json<{ summary: string; risks?: Risk[]; agents?: AgentTrust[] }>),
  riskGains: () => fetch("/api/gov/risk-gains").then(json<RiskGains>),
  triage: () => fetch("/api/gov/risk-triage").then(json<{ pending: TriageItem[]; decided: RiskProposal[] }>),
  triageDecide: (id: number, b: { accept: boolean; outcome?: ProposalKind; note: string; fields?: Record<string, unknown> }) =>
    send("POST", `/api/gov/risk-proposals/${id}/decide`, b).then(json<{ proposal: number; state: string; outcome: ProposalKind | null; risk: Risk | null }>),
  accessReviews: () => fetch("/api/gov/access-reviews").then(json<AccessRow[]>),
  reviewAccess: (username: string, decision: "keep" | "disable", note: string) => send("POST", "/api/gov/access-reviews", { username, decision, note }).then(json<unknown>),
};

// ---- notifications --------------------------------------------------------------------------------------------------
export interface Notification {
  id: number; event: string; severity: string; unit_id: string | null; ref: Record<string, unknown>; recipient_username: string | null;
  recipient_email: string | null; channel: "inbox" | "email"; subject: string; body: string; link: string | null;
  status: "queued" | "sent" | "failed" | "skipped" | "delivered"; transport: string | null; attempts: number; error: string | null;
  created_utc: string; sent_utc: string | null; read: boolean;
}
export interface NotifyRule { event: string; audience: string; target: string; channel: string; min_severity: string; note: string }
export interface Outbox {
  items: Notification[]; counts: Record<string, number>; rules: NotifyRule[];
  lists: { unit_id: string; unit: string; kind: string; name: string; addresses: number }[];
  transport: { transport: "smtp" | "file"; smtp_host: string | null; smtp_port: number | null; sender: string; default_recipient_set: boolean; outbox_dir: string | null };
  scheduler: { enabled: boolean; interval_s: number | null; last_run_utc: string | null; last_result: Record<string, unknown> | null };
}
export const notifications = {
  inbox: () => fetch("/api/notifications").then(json<{ unread: number; items: Notification[] }>),
  read: (id: number) => send("POST", `/api/notifications/${id}/read`).then(json<{ read: number }>),
  readAll: () => send("POST", "/api/notifications/read-all").then(json<{ read: number }>),
  test: () => send("POST", "/api/notifications/test").then(json<{ email: Notification | null; transport: Outbox["transport"] }>),
  setEmail: (email: string | null) => send("PUT", "/api/auth/email", { email }).then(json<{ email: string | null }>),
  outbox: () => fetch("/api/gov/notifications").then(json<Outbox>),
  runNow: () => send("POST", "/api/gov/scheduler/run").then(json<Record<string, unknown>>),
};

// ---- agents ---------------------------------------------------------------------------------------------------------
export type AgentKey = "report_drafter" | "incident_investigator" | "audit_assistant" | "risk_identifier" | "risk_assessor" | "compliance_analyst" | (string & {});   // agents made in the agent studio have their own keys
export interface AgentConfigBody { skills_on: string[]; wake: Record<string, unknown>; limits: { max_tool_calls?: number; max_seconds?: number } }
export interface AgentConfigInfo { agent: AgentKey; current: { version: number; config: AgentConfigBody; set_by?: string; approved_by?: string | null; reason?: string; set_utc?: string };
  skills: { id: string; name: string; description: string }[]; max_limits: { max_tool_calls: number; max_seconds: number }; wake_options: Record<string, string>;
  change_kinds: string[]; severities: string[]; history: { version: number; config: AgentConfigBody; set_by: string; approved_by: string | null; reason: string; set_utc: string }[];
  pending: { id: number; requested_by: string; requested_utc: string } | null; approvers: number }
export type RunState = "submitted" | "working" | "completed" | "checks_failed" | "failed" | "rejected" | "canceled";
export interface AgentGate { open: boolean; failed: string[]; missing: string[]; evaluated_utc?: string | null }
export interface AgentCriterion { id: string; text: string; target: string; measured: number | string | null; result: "pass" | "fail" | "not measured" }
export interface AgentVersion { id: number; agent_key: AgentKey; version: string; model: string; prompt_sha256: string; tools_sha256: string; schema_sha256: string;
  card_sha256: string; limits: Record<string, number | string>; status: "candidate" | "approved" | "retired"; approved_by: string | null; approved_utc: string | null;
  created_utc: string; scorecard: { evaluated_utc?: string; criteria?: AgentCriterion[]; summary?: Record<string, unknown> }; gate: AgentGate }
export interface AgentSpecInfo { rev: number; authored_by: string; ai_drafted: boolean; approved_by: string | null; created_utc: string; released_rev: number | null }
export interface AgentSpec { agent_key: string; rev: number; label: string; description: string; prompt: string; tools: string[]; limits: { max_tool_calls: number; max_seconds: number };
  extra: { practice?: string[]; pass_mark?: number }; authored_by: string; ai_drafted: boolean; approved_by: string | null; request_id: number | null; reason: string; created_utc: string }
export interface SpecBody { label: string; description: string; prompt: string; tools: string[]; limits: { max_tool_calls: number; max_seconds: number }; reason: string;
  practice?: string[]; pass_mark?: number }
export interface AgentInfo { key: AgentKey; label: string; description: string; port: number | null; kind: "built_in" | "template"; ask_permission: string | null;
  created_by: string | null; spec: AgentSpecInfo | null; suspended: boolean; suspended_by: string | null; suspend_reason: string | null;
  suspended_utc: string | null; versions: AgentVersion[]; approved: AgentVersion | null; tools: { tool_name: string; effect: string; description: string }[];
  stats: { runs: number; passed: number; checks_failed: number; failed: number; tokens: number }; config: (AgentConfigBody & { version: number }) | null;
  trust?: AgentTrust;
  skills: { id: string; name: string }[] }
export interface A2ASkill { id: string; name: string; description?: string; tags?: string[]; examples?: string[]; inputModes?: string[]; outputModes?: string[] }
export interface A2ACard {
  name: string; description?: string; version?: string; provider?: { organization?: string; url?: string };
  supportedInterfaces?: { url: string; protocolBinding?: string; protocolVersion?: string }[]; capabilities?: Record<string, boolean>;
  securitySchemes?: Record<string, { httpAuthSecurityScheme?: { scheme?: string; bearerFormat?: string; description?: string } }>;
  defaultInputModes?: string[]; defaultOutputModes?: string[]; skills?: A2ASkill[]; signatures?: { protected: string; signature: string }[];
}
export interface AgentCards {
  agent: string; live: boolean; error: string | null; url: string; card: A2ACard; card_sha256: string;
  signature: { present: boolean; valid: boolean; error: string | null; alg: string | null; kid: string | null };
  released: { version: string; matches: boolean } | null; newest: { version: string; matches: boolean } | null;
  governance_card: string | null; prompt: string | null; governance_card_ai_drafted: boolean;
  definition: { rev: number; authored_by: string; ai_drafted: boolean; approved_by: string | null; created_utc: string; reason: string } | null;
}
export interface AgentRegistry { agents: AgentInfo[]; enabled: boolean; tokens_today: number; token_cap: number; trace_ui: string | null }
export interface AgentChecks { passed?: boolean; errors?: string[]; numbers?: number; claims_total?: number; claims_verified?: number; privacy_errors?: number;
  rule_errors?: number; attempts?: number; stop_reason?: string; seconds?: number }
export interface AgentRunRow { id: number; agent_key: AgentKey; agent_label: string; version: string; purpose: "use" | "evaluation"; trigger: string; state: RunState;
  requested_by: string; subject: Record<string, unknown>; checks: AgentChecks; tokens: number; llm_calls: number; tool_calls: number; model_used: string | null;
  parent_run_id: number | null; started_utc: string; finished_utc: string | null; seconds: number; decision: string | null; decided_by: string | null;
  task: string; started_how: string; outcome: string; next: string }
export interface AgentStep { id: number; kind: "llm_call" | "tool_call" | "a2a_call" | "guard"; source: string; name: string; input: unknown; output: unknown; ok: boolean;
  error: string | null; ms: number | null; prompt_tokens: number | null; completion_tokens: number | null; sha256: string; utc: string }
export interface AgentClaim { claim_no: number; text: string; value: string; step_id: number | null; field_path: string; recorded: string | null; verified: boolean; reason: string }
export interface AgentRun extends Omit<AgentRunRow, "decision" | "decided_by" | "tokens"> {
  agent_label: string; output: unknown; output_md: string | null; error: string | null; trace_id: string | null; steps_sha256: string | null; prompt_tokens: number;
  completion_tokens: number; version_model: string; version_status: string; steps: AgentStep[]; steps_verified: { ok: boolean; bad_steps: number[] };
  claims: AgentClaim[]; children: { id: number; agent_key: string; state: RunState }[]; pseudonyms: Record<string, string>; can_decide: boolean;
  decision: { decision: string; reason: string; edited_md: string | null; edit_chars: number; seconds_to_decide: number | null; decided_by: string; decided_utc: string } | null;
  effect?: Record<string, unknown> | null }
export interface AgentMonitoring { window: number; runs: number; checks_failed: number; fail_rate: number | null; fail_floor: number;
  decisions: { n: number; unedited: number; quick: number; rejected: number }; unedited_share: number | null; unedited_floor: number; quick_seconds: number;
  guard_flags_today: number; tokens_today: number; token_cap: number }

export const agents = {
  registry: () => fetch("/api/agents").then(json<AgentRegistry>),
  cards: (key: string) => fetch(`/api/agents/${key}/card`).then(json<AgentCards>),
  specs: (key: string) => fetch(`/api/agents/${key}/specs`).then(json<AgentSpec[]>),
  studioTools: () => fetch("/api/agents/studio/tools").then(json<{ name: string; description: string }[]>),
  proposeSpec: (key: string, body: SpecBody) => send("POST", `/api/agents/${key}/spec`, body).then(json<{ status: string; id: number }>),
  newAgent: (body: SpecBody & { key: string; ask_permission: string }) => send("POST", "/api/agents/new", body).then(json<{ status: string; id: number }>),
  evaluate: (key: string) => send("POST", `/api/agents/${key}/evaluate`, {}).then(json<{ version: string; runs: number[]; questions: number; pass_mark: number }>),
  ask: (key: string, question: string) => send("POST", `/api/agents/${key}/ask`, { question }).then(json<{ id: number }>),
  runs: (agent?: string) => fetch(`/api/agents/runs${agent ? `?agent=${agent}` : ""}`).then(json<AgentRunRow[]>),
  run: (id: number) => fetch(`/api/agents/runs/${id}`).then(json<AgentRun>),
  draftReport: (assessment_id: string) => send("POST", "/api/agents/report-drafts", { assessment_id }).then(json<{ id: number }>),
  investigate: (incident_id: number) => send("POST", "/api/agents/investigations", { incident_id }).then(json<{ id: number }>),
  prepareAudit: (traceability_sample = 20) => send("POST", "/api/agents/audits", { traceability_sample }).then(json<{ id: number }>),
  decide: (id: number, b: { decision: "accepted" | "edited" | "rejected"; reason?: string; edited_md?: string; seconds?: number }) =>
    send("POST", `/api/agents/runs/${id}/decision`, b).then(json<AgentRun>),
  suspend: (key: string, reason: string) => send("POST", `/api/agents/${key}/suspend`, { reason }).then(json<AgentRegistry>),
  release: (key: string, reason: string, exception: string) => send("POST", `/api/agents/${key}/release`, { reason, exception }).then(json<ApprovalOutcome>),
  resume: (key: string, reason: string) => send("POST", `/api/agents/${key}/resume`, { reason }).then(json<ApprovalOutcome>),
  config: (key: string) => fetch(`/api/agents/${key}/config`).then(json<AgentConfigInfo>),
  proposeConfig: (key: string, config: AgentConfigBody, reason: string) => send("POST", `/api/agents/${key}/config`, { config, reason }).then(json<ApprovalOutcome>),
  scan: (component: string) => send("POST", "/api/agents/risk-scans", { component }).then(json<{ id: number }>),
  identify: () => send("POST", "/api/agents/risk-scans", { skill: "identify_from_signals" }).then(json<{ id: number }>),
  reviewRegister: (origin = "initial") => send("POST", "/api/agents/risk-scans", { skill: "review_register", origin }).then(json<{ id: number }>),
  registerReview: (origin = "initial") => fetch(`/api/agents/register-review?origin=${origin}`).then(json<RegisterReview>),
};
export interface RegisterReview { origin: string; total: number; reviewed: Record<string, { run: number; at: string }>; left: string[]; next: string[]; days: number }

/** Ask the shell to open the Agent runs page at one run (used by the in-context agent buttons). */
export const openAgentRun = (id: number) => window.dispatchEvent(new CustomEvent("open-agent-run", { detail: id }));

export const NO_XBD = "The benchmark tiles come from the xBD dataset, which is not installed here. Uploads work without it; to add it, see the README (Train and evaluate).";

export interface RiskGains {
  register: { initial: number; added: number; by_origin: Record<string, number>; new_from_evidence: number; existing_changed_by_evidence: number };
  signals: { total: number; by_state: Record<string, number>; by_category: Record<string, number>; share_proposed: number | null; share_dismissed: number | null };
  proposals: { filed: number; decided: number; pending: number; accepted: number; share_accepted: number | null;
    by_source: Record<string, { filed: number; decided: number; accepted: number }>; outcomes: Record<string, number> };
  speed: { median_hours_signal_to_decision: number | null; median_hours_proposal_to_decision: number | null; median_hours_to_dismiss_a_signal: number | null; n_signal_decisions: number };
  policies: { hits: number; by_outcome: Record<string, number>; by_policy: { policy_id: string; outcome: string; n: number }[] };
  agents: { runs: number; completed: number; tokens: number; accepted_proposals: number; tokens_per_accepted_proposal: number | null; by_agent: Record<string, Record<string, number>> };
  about: string;
}

export interface WorkItem { key: string; title: string; count: number; detail: string; section: string; action: string; tone: "red" | "amber" | "neutral" }
export const myWork = () => fetch("/api/my-work").then(json<{ role_line: string; items: WorkItem[] }>);
