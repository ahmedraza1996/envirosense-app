// Typed client for the training module (app/api/training_routes.py): datasets, training runs, the runner.

export interface ParamSpec {
  type: "int" | "float" | "choice"; min?: number; max?: number; choices?: (string | number)[]; default: string | number; arg: string; label?: string; hint?: string;
}
export interface Recipe {
  label: string; about: string; smoke: boolean; needs_gpu: boolean; needs_splits: string[]; needs_targets: boolean; base_run: boolean; max_hours: number | null;
  script: string; fixed_args: string[]; params: Record<string, ParamSpec>;
}
export interface TrainingCaps { gpu_mem_frac: number; min_free_ram_gb: number; min_free_gpu_frac: number; one_run_at_a_time: boolean; automatic_retry: boolean }
export interface RunnerStatus { active: boolean; last_seen_utc: string | null; host?: string | null; state?: string; run?: number | null }
export interface TrainingOverview {
  recipes: Record<string, Recipe>; caps: TrainingCaps; runner: RunnerStatus; runs: Record<string, number>; datasets: Record<string, number>;
  approver_permission: string; can_request: boolean; other_approvers: number; data_roots: string[];
}
export interface SplitCounts { pairs: number; images: number; labels: number; targets: number; with_targets: number }
export interface SplitsInfo { file: string | null; uncovered_training_pairs: number | null }
export type DatasetState = "checking" | "ready" | "failed" | "approved" | "retired";
export interface Dataset {
  id: string; name: string; path: string; layout: string; source: string; licence: string; rights_note: string; splits_file: string | null;
  registered_by: string; registered_utc: string; state: DatasetState; counts: Record<string, SplitCounts | SplitsInfo>; notes: string[]; files: number | null;
  manifest_sha256: string | null; checked_utc: string | null; error: string | null; approved_by: string | null; approved_utc: string | null;
  approval_ref: string | null; approved_manifest: string | null; self_approved: boolean; usable: boolean; datasheet?: Record<string, string>;
  pending_approval: { id: number; requested_by: string; requested_utc: string } | null;
}
export type RunState = "historical" | "queued" | "running" | "completed" | "failed" | "cancelled";
export interface Epoch { epoch: number; loss: number | null; lr: number | null; val: Record<string, number> | null; gpu_peak_gb: number | null; minutes: number | null }
export interface TrainingRun {
  id: number; name: string; recipe: string; recipe_label: string; smoke: boolean; origin: "historical" | "app"; dataset_id: string | null; base_run: string | null;
  params: Record<string, unknown>; argv: string[]; reason: string; requested_by: string; approved_by: string | null; approval_id: number | null; self_approved: boolean;
  state: RunState; pid: number | null; host: string | null; log_path: string | null; run_dir: string | null; exit_code: number | null; error: string | null;
  note: string | null; cancel_requested_by: string | null; val_best: number | null; test_score: number | null; candidate: Record<string, unknown> | null;
  queued_utc: string | null; started_utc: string | null; finished_utc: string | null; heartbeat_utc: string | null; epochs_done: number; has_last: boolean; has_best: boolean;
}
export interface TrainingRunDetail extends TrainingRun {
  epochs: Epoch[]; log_tail: string[]; config: Record<string, unknown> | null; test_metrics: Record<string, Record<string, number> | boolean> | null;
}
export interface PendingRun {
  request: number; name: string; requested_by: string; requested_utc: string; recipe: string; dataset_id: string; params: Record<string, unknown>;
  base_run: string | null; reason: string;
}
export interface TrainingApproval { status: "pending" | "applied"; id: number; approvers: number }
export interface NewDataset { id: string; name: string; path: string; source: string; licence: string; rights_note: string }
export interface LayoutGuide { tree: string; rules: string[]; datasheet: Record<string, string>; datasheet_required: string[]; archive_limit_gb: number }
export interface NewRun { recipe: string; dataset_id: string; name: string; reason: string; base_run?: string | null; params: Record<string, string | number> }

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

const send = (method: string, url: string, body?: unknown) =>
  fetch(url, { method, headers: body === undefined ? undefined : { "Content-Type": "application/json" }, body: body === undefined ? undefined : JSON.stringify(body) });

const enc = encodeURIComponent;

export const training = {
  overview: () => fetch("/api/training/overview").then(json<TrainingOverview>),
  datasets: () => fetch("/api/training/datasets").then(json<Dataset[]>),
  dataset: (id: string) => fetch(`/api/training/datasets/${enc(id)}`).then(json<Dataset>),
  registerDataset: (d: NewDataset) => send("POST", "/api/training/datasets", d).then(json<Dataset>),
  layout: () => fetch("/api/training/layout").then(json<LayoutGuide>),
  setDatasheet: (id: string, datasheet: Record<string, string>) => send("POST", `/api/training/datasets/${enc(id)}/datasheet`, { datasheet }).then(json<Dataset>),
  feedbackDataset: (id: string, name: string) => send("POST", "/api/training/datasets/feedback", { id, name }).then(json<Dataset>),
  uploadDataset: (d: Omit<NewDataset, "path">, file: File) => {
    const f = new FormData();
    Object.entries(d).forEach(([k, v]) => f.append(k, v));
    f.append("file", file);
    return fetch("/api/training/datasets/upload", { method: "POST", body: f }).then(json<Dataset>);
  },
  checkDataset: (id: string) => send("POST", `/api/training/datasets/${enc(id)}/check`).then(json<Dataset>),
  requestDatasetApproval: (id: string, reason: string) =>
    send("POST", `/api/training/datasets/${enc(id)}/request-approval`, { reason }).then(json<{ approval: TrainingApproval }>),
  retireDataset: (id: string, reason: string) => send("POST", `/api/training/datasets/${enc(id)}/retire`, { reason }).then(json<Dataset>),
  runs: () => fetch("/api/training/runs").then(json<{ runs: TrainingRun[]; pending: PendingRun[] }>),
  run: (id: number | string) => fetch(`/api/training/runs/${enc(String(id))}`).then(json<TrainingRunDetail>),
  requestRun: (r: NewRun) => send("POST", "/api/training/runs", r).then(json<{ approval: TrainingApproval }>),
  cancelRun: (id: number, reason: string) => send("POST", `/api/training/runs/${id}/cancel`, { reason }).then(json<TrainingRunDetail>),
  importHistory: () => send("POST", "/api/training/import-history").then(json<{ imported: string[]; already: number }>),
};
