import { FormEvent, useEffect, useRef, useState } from "react";
import { FileJson, ImageUp, ShieldCheck, Sparkles, X } from "lucide-react";
import LocationPicker, { CORNERS, Corners, cornersComplete } from "./LocationPicker";
import { api, bestUnet, DISASTER_TYPES, Example, ModelInfo, titleCase, Upload } from "../api";

interface Props { models: ModelInfo[]; onClose: () => void; onCreated: (u: Upload) => void }

const isGeoTiff = (f: File | null) => !!f && /\.tiff?$/i.test(f.name);
const sentence = (t?: string | null) => t ? t.charAt(0).toUpperCase() + t.slice(1).replace(/[.\s]*$/, ".") : "";
const fmtSize = (b: number) => b >= 1048576 ? `${(b / 1048576).toFixed(1)} MB` : `${Math.max(1, Math.round(b / 1024))} KB`;

/** A file picker drawn as a drop zone: click or drop a file; shows the chosen file with its size and a button to clear it. */
function FilePick({ label, optional, hint, file, from, accept, required, onFile }: {
  label: string; optional?: boolean; hint: string; file: File | null; from?: string; accept: string; required?: boolean; onFile: (f: File | null) => void;
}) {
  const input = useRef<HTMLInputElement>(null);
  const [over, setOver] = useState(false);
  return (
    <div className="pick-field">
      <span className="pick-label">{label}{optional && <em>optional</em>}</span>
      <label className={`dropzone${file ? " has-file" : ""}${over ? " over" : ""}`}
        onDragOver={(e) => { e.preventDefault(); setOver(true); }} onDragLeave={() => setOver(false)}
        onDrop={(e) => { e.preventDefault(); setOver(false); const f = e.dataTransfer.files?.[0]; if (f) onFile(f); }}>
        <input ref={input} type="file" accept={accept} required={required && !file} className="visually-hidden"
          onChange={(e) => onFile(e.target.files?.[0] ?? null)} />
        <ImageUp size={20} aria-hidden />
        {file ? (
          <span className="dz-text"><strong title={file.name}>{file.name}</strong><small>{fmtSize(file.size)}{from ? ` · ${from}` : ""}</small></span>
        ) : (
          <span className="dz-text"><strong>Choose a file</strong><small>or drop it here</small></span>
        )}
        {file && (
          <button type="button" className="icon-btn dz-clear" aria-label={`Remove ${label.toLowerCase()}`}
            onClick={(e) => { e.preventDefault(); if (input.current) input.current.value = ""; onFile(null); }}><X size={16} aria-hidden /></button>
        )}
      </label>
      <small className="pick-hint">{hint}</small>
    </div>
  );
}

const asCorners = (o: Record<string, number> | undefined): Corners | null =>
  o && CORNERS.every((c) => typeof o[c] === "number") ? Object.fromEntries(CORNERS.map((c) => [c, String(o[c])])) : null;

export default function UploadDialog({ models, onClose, onCreated }: Props) {
  const unets = models.filter((m) => m.kind === "unet");
  const [after, setAfter] = useState<File | null>(null);
  const [before, setBefore] = useState<File | null>(null);
  const [name, setName] = useState("");
  const [type, setType] = useState("other");
  const [policy, setPolicy] = useState("");
  useEffect(() => { api.policy().then((p) => setPolicy(p.notice)).catch(() => undefined); }, []);
  const [date, setDate] = useState("");
  const [source, setSource] = useState("");
  const [licence, setLicence] = useState("");
  const [rights, setRights] = useState(false);
  const [model, setModel] = useState(bestUnet(models)?.id ?? "");
  const [corners, setCorners] = useState<Corners>({});
  const [beforeCorners, setBeforeCorners] = useState<Corners>({});
  const [sameArea, setSameArea] = useState(true);
  const [loaded, setLoaded] = useState<string | null>(null);
  const [examples, setExamples] = useState<Example[]>([]);
  const [example, setExample] = useState<Example | null>(null);
  useEffect(() => { api.examples().then(setExamples).catch(() => undefined); }, []);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const dialog = useRef<HTMLDialogElement>(null);
  const needCorners = !!after && !isGeoTiff(after);
  const needBeforeCorners = !!before && !isGeoTiff(before);
  const beforeUsesAfter = needBeforeCorners && needCorners && sameArea;
  const locationMissing = (needCorners && !cornersComplete(corners)) || (needBeforeCorners && !beforeUsesAfter && !cornersComplete(beforeCorners));

  // metadata.json (from the demo set, or written by hand): fills the form
  const loadMetadata = async (f: File | null) => {
    if (!f) return;
    try {
      const m = JSON.parse(await f.text());
      if (m.name) setName(String(m.name));
      if (DISASTER_TYPES.includes(m.disaster_type)) setType(m.disaster_type);
      if (m.event_date) setDate(String(m.event_date).slice(0, 10));
      if (m.source) setSource(String(m.source));
      if (m.licence) setLicence(String(m.licence));
      const a = asCorners(m.after_corners), b = asCorners(m.before_corners);
      if (a) setCorners(a);
      if (b) setBeforeCorners(b);
      setSameArea(!b || !a || CORNERS.every((c) => Number(a[c]) === Number(b[c])));
      setLoaded(`${f.name}: ${[m.name && "name", m.disaster_type && "type", m.event_date && "date", a && "after corners", b && "before corners"].filter(Boolean).join(", ")}`);
      setError(null);
    } catch {
      setLoaded(null);
      setError(`${f.name} is not valid JSON`);
    }
  };

  // an example pair: its images and metadata.json are fetched from the server and go through the same upload as any other imagery
  const loadExample = async (id: string) => {
    const ex = examples.find((x) => x.id === id) ?? null;
    if (!ex) {                                            // back to own images: drop what the example filled in
      if (example) { setAfter(null); setBefore(null); setLoaded(null); }
      setExample(null);
      return;
    }
    setExample(null);
    setBusy(true);
    try {
      const [meta, a, b] = await Promise.all([api.exampleFile(ex.id, "metadata.json"), api.exampleFile(ex.id, ex.after),
                                              ex.before ? api.exampleFile(ex.id, ex.before) : Promise.resolve(null)]);
      await loadMetadata(meta);
      setAfter(a);
      setBefore(b);
      setExample(ex);
    } catch (err) {
      setError(`Could not load the example: ${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setBusy(false);
    }
  };

  useEffect(() => { dialog.current?.showModal(); }, []);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!after) return;
    const form = new FormData();
    form.append("after", after);
    if (before) form.append("before", before);
    form.append("name", name.trim() || after.name.replace(/\.[^.]+$/, ""));
    form.append("disaster_type", type);
    form.append("event_date", date);
    form.append("model_id", model);
    form.append("review_alignment", "true");
    form.append("source", source.trim());
    form.append("licence", licence.trim());
    form.append("rights_confirmed", rights ? "true" : "false");
    if (needCorners) CORNERS.forEach((c) => form.append(c, corners[c] ?? ""));
    if (needBeforeCorners) CORNERS.forEach((c) => form.append(`before_${c}`, (beforeUsesAfter ? corners : beforeCorners)[c] ?? ""));
    setBusy(true);
    setError(null);
    try {
      onCreated(await api.upload(form));
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
      setBusy(false);
    }
  };

  return (
    <dialog ref={dialog} className="dialog upload-dialog" onClose={onClose} onCancel={onClose}>
      <form onSubmit={submit}>
        <header>
          <div className="ud-title">
            <h1>New assessment</h1>
            <button type="button" className="icon-btn" aria-label="Close" onClick={onClose} disabled={busy}><X size={18} aria-hidden /></button>
          </div>
          <ol className="ud-steps" aria-label="Progress">
            <li className="current"><span>1</span>Upload</li><li><span>2</span>Check alignment</li><li><span>3</span>Assess</li><li><span>4</span>Review alerts</li>
          </ol>
        </header>

        <div className="ud-body">
          {unets.length === 0 && (
            <p className="form-error" role="alert">No damage model was found on the server, so nothing can be assessed yet. An administrator downloads
              the models with <code>sh scripts/get_models.sh</code>, or sets <code>ENVIROSENSE_MODELS_DIR</code> in <code>app/.env</code> to the folder
              that holds them, and restarts the app.</p>
          )}

          {examples.length > 0 && (
            <div className={`ud-example${example ? " active" : ""}`}>
              <Sparkles size={18} aria-hidden />
              <label className="ud-example-pick">
                <span>Try an example</span>
                <select value={example?.id ?? ""} onChange={(e) => loadExample(e.target.value)} disabled={busy}>
                  <option value="">Use my own images</option>
                  {examples.map((x) => <option key={x.id} value={x.id}>{x.name} · {titleCase(x.disaster_type)}</option>)}
                </select>
                <small>{example ? `${sentence(example.about) || "Images and details are filled in below."} Confirm your right to use them and start.`
                  : "A before/after pair from the xBD dataset with every field filled in."}</small>
              </label>
            </div>
          )}

          <section className="ud-section">
            <h2>Images</h2>
            <div className="ud-grid">
              <FilePick label="After image" file={after} from={example ? "example" : undefined} required accept=".tif,.tiff,.png,.jpg,.jpeg"
                hint="Assessed for damage. GeoTIFF, or PNG/JPEG with corner coordinates; about 0.3 to 1 m per pixel."
                onFile={(f) => { setExample(null); setAfter(f); }} />
              <FilePick label="Before image" optional file={before} from={example ? "example" : undefined} accept=".tif,.tiff,.png,.jpg,.jpeg"
                hint="Shows where buildings stood. Left empty, one is looked for in the archive."
                onFile={(f) => { setExample(null); setBefore(f); }} />
            </div>
            {needCorners && <LocationPicker legend="Where the after image lies" value={corners} onChange={setCorners} image={after} />}
            {needBeforeCorners && needCorners && (
              <label className="inline-check ud-same">
                <input type="checkbox" checked={sameArea} onChange={(e) => setSameArea(e.target.checked)} />
                The before image covers the same area
              </label>
            )}
            {needBeforeCorners && !beforeUsesAfter && (
              <LocationPicker legend="Where the before image lies" value={beforeCorners} onChange={setBeforeCorners} image={before}
                extra={needCorners && cornersComplete(corners) ? <button type="button" className="link" onClick={() => setBeforeCorners(corners)}>Copy from the after image</button> : undefined} />
            )}
            <label className="ud-meta">
              <FileJson size={16} aria-hidden />
              <input type="file" accept=".json,application/json" className="visually-hidden" onChange={(e) => loadMetadata(e.target.files?.[0] ?? null)} />
              <span>{loaded ? <>Filled in from {loaded}</> : <><span className="link">Fill in from a metadata.json</span> (name, type, date, corners, source)</>}</span>
            </label>
          </section>

          <section className="ud-section">
            <h2>Details</h2>
            <div className="ud-grid">
              <label className="field">
                <span>Name</span>
                <input type="text" value={name} placeholder={after?.name.replace(/\.[^.]+$/, "") ?? "e.g. Lahaina, west side"}
                  onChange={(e) => setName(e.target.value)} />
              </label>
              <label className="field">
                <span>Disaster type</span>
                <select value={type} onChange={(e) => setType(e.target.value)}>
                  {DISASTER_TYPES.map((t) => <option key={t} value={t}>{titleCase(t)}</option>)}
                </select>
              </label>
              <label className="field">
                <span>Event date <em>optional</em></span>
                <input type="date" value={date} onChange={(e) => setDate(e.target.value)} />
                <small>The before image must be older.</small>
              </label>
              <label className="field">
                <span>Model</span>
                <select value={model} onChange={(e) => setModel(e.target.value)}>
                  {unets.map((m) => <option key={m.id} value={m.id}>{m.label}{m.test_score != null ? ` · test ${m.test_score.toFixed(2)}` : ""}</option>)}
                </select>
              </label>
            </div>
          </section>

          <section className="ud-section">
            <h2>Source and rights</h2>
            <div className="ud-grid">
              <label className="field">
                <span>Source</span>
                <input type="text" required value={source} placeholder="e.g. Maxar Open Data, SUPARCO" onChange={(e) => setSource(e.target.value)} />
              </label>
              <label className="field">
                <span>Licence or agreement</span>
                <input type="text" required value={licence} placeholder="e.g. CC BY-NC 4.0" onChange={(e) => setLicence(e.target.value)} />
              </label>
            </div>
            <label className={`ud-consent${rights ? " checked" : ""}`}>
              <input type="checkbox" checked={rights} onChange={(e) => setRights(e.target.checked)} />
              <span><strong>I have the right to process these images for damage assessment.</strong>
                <small>Camera and device details are removed on upload; the location is kept.</small></span>
            </label>
            <details className="ud-policy">
              <summary><ShieldCheck size={14} aria-hidden />How uploaded images are handled</summary>
              <p>{policy || "Uploaded images and their results stay on the project server and are used only for the assessment you ask for."}</p>
              <p>Next you will see the two images on top of each other and confirm that they line up. Results are drafts for review,
                not for dispatch or safety decisions.</p>
            </details>
          </section>
        </div>

        {error && <p className="form-error" role="alert">{error}</p>}
        <footer>
          <span className="ud-missing">{busy ? "" : !after ? "Add the after image" : source.trim().length < 3 || licence.trim().length < 2 ? "Add the source and licence"
            : locationMissing ? "Add where the images lie" : !rights ? "Confirm your right to use the images" : ""}</span>
          <button type="button" className="button" onClick={onClose} disabled={busy}>Cancel</button>
          <button type="submit" className="button primary" disabled={busy || !after || !model || locationMissing || source.trim().length < 3 || licence.trim().length < 2 || !rights}>
            {busy ? "Working…" : "Upload and check alignment"}
          </button>
        </footer>
      </form>
    </dialog>
  );
}
