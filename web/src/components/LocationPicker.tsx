import { useEffect, useRef, useState } from "react";
import { MapContainer, Rectangle, TileLayer, useMap, useMapEvents } from "react-leaflet";
import type { LatLngBoundsExpression, LatLngTuple } from "leaflet";
import { ArrowLeftRight, MapPin, Pencil } from "lucide-react";

export const CORNERS = ["west", "south", "east", "north"] as const;
export type Corners = Record<string, string>;

const num = (v: string | undefined) => (v === undefined || v.trim() === "" ? NaN : Number(v));
export const cornersComplete = (c: Corners) => CORNERS.every((k) => Number.isFinite(num(c[k])))
  && num(c.west) < num(c.east) && num(c.south) < num(c.north) && Math.abs(num(c.south)) <= 90 && Math.abs(num(c.north)) <= 90;

const NUM = /-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?/g;
const numbers = (t: string) => (t.match(NUM) ?? []).map(Number);
const box = (w: number, s: number, e: number, n: number): Corners =>
  Object.fromEntries(CORNERS.map((k, i) => [k, String(+[Math.min(w, e), Math.min(s, n), Math.max(w, e), Math.max(s, n)][i].toFixed(7))]));

/** A GDAL geotransform [x0, dx, 0, y0, 0, dy] (north-up) and the image size give the corners. */
const isGeotransform = (a: unknown): a is number[] => Array.isArray(a) && a.length === 6 && a.every((v) => typeof v === "number")
  && a[2] === 0 && a[4] === 0 && a[1] > 0 && a[5] < 0;
const fromGeotransform = (g: number[], w: number, h: number) => box(g[0], g[3] + h * g[5], g[0] + w * g[1], g[3]);

function walk(v: unknown, visit: (v: unknown, key?: string) => boolean, key?: string): boolean {
  if (visit(v, key)) return true;
  if (Array.isArray(v)) return v.some((x) => walk(x, visit));
  if (v && typeof v === "object") return Object.entries(v).some(([k, x]) => walk(x, visit, k));
  return false;
}

/** Pixel and map positions of the same building corners (xBD label files: features.xy and features.lng_lat) give the affine map
 *  lon = a·x + b·y + c, lat = d·x + e·y + f by least squares; the image corners follow. */
function fromLabelFile(j: { features?: { xy?: { wkt: string }[]; lng_lat?: { wkt: string }[] }; metadata?: { width?: number; height?: number } },
                       w: number, h: number): Corners | null {
  const xy = j.features?.xy ?? [], ll = j.features?.lng_lat ?? [];
  const P: number[][] = [], G: number[][] = [];
  for (let i = 0; i < Math.min(xy.length, ll.length); i++) {
    const a = numbers(xy[i].wkt), b = numbers(ll[i].wkt);
    for (let k = 0; k + 1 < Math.min(a.length, b.length); k += 2) { P.push([a[k], a[k + 1]]); G.push([b[k], b[k + 1]]); }
  }
  if (P.length < 3) return null;
  const solve = (col: number) => {           // normal equations for [x y 1]·[p q r] = target
    let sxx = 0, sxy = 0, sx = 0, syy = 0, sy = 0, n = 0, tx = 0, ty = 0, t1 = 0;
    P.forEach(([x, y], i) => { const t = G[i][col]; sxx += x * x; sxy += x * y; sx += x; syy += y * y; sy += y; n++; tx += x * t; ty += y * t; t1 += t; });
    const M = [[sxx, sxy, sx], [sxy, syy, sy], [sx, sy, n]], r = [tx, ty, t1];
    const det = (m: number[][]) => m[0][0] * (m[1][1] * m[2][2] - m[1][2] * m[2][1]) - m[0][1] * (m[1][0] * m[2][2] - m[1][2] * m[2][0]) + m[0][2] * (m[1][0] * m[2][1] - m[1][1] * m[2][0]);
    const D = det(M);
    return [0, 1, 2].map((c) => det(M.map((row, i) => row.map((v, k) => (k === c ? r[i] : v)))) / D);
  };
  const [a, b, c] = solve(0), [d, e, f] = solve(1);
  const lon = (x: number, y: number) => a * x + b * y + c, lat = (x: number, y: number) => d * x + e * y + f;
  const xs = [lon(0, 0), lon(w, 0), lon(0, h), lon(w, h)], ys = [lat(0, 0), lat(w, 0), lat(0, h), lat(w, h)];
  return box(Math.min(...xs), Math.min(...ys), Math.max(...xs), Math.max(...ys));
}

/** What the location field accepts. Returns the corners and how they were read. `size` is the image's pixel size when known. */
export function parseLocation(text: string, size: { w: number; h: number } | null): { corners: Corners; how: string } | null {
  const t = text.trim();
  if (!t) return null;
  if (/^[[{"]/.test(t)) {
    let j: unknown = null;
    for (const cand of [t, `{${t}}`, `{${t.replace(/,\s*$/, "")}}`]) { try { j = JSON.parse(cand); break; } catch { /* next form */ } }
    if (j !== null) {
      const meta = (j as { metadata?: { width?: number; height?: number } }).metadata;
      const w = size?.w ?? meta?.width ?? 1024, h = size?.h ?? meta?.height ?? 1024;
      const sz = size ? `${w} × ${h} px image` : meta?.width ? `${w} × ${h} px from the metadata` : "assumed 1024 × 1024 px (xBD tile size); choose the image to use its real size";
      let out: { corners: Corners; how: string } | null = null;
      walk(j, (v, key) => {
        if (isGeotransform(v)) { out = { corners: fromGeotransform(v, w, h), how: `geotransform, ${sz}` }; return true; }
        if (key === "bbox" && Array.isArray(v) && v.length >= 4 && v.every((x) => typeof x === "number")) {
          const [a, b, c, d] = v.length === 6 ? [v[0], v[1], v[3], v[4]] : v; out = { corners: box(a, b, c, d), how: "bbox" }; return true;
        }
        if (v && typeof v === "object" && !Array.isArray(v) && CORNERS.every((k) => typeof (v as Record<string, unknown>)[k] === "number")) {
          const o = v as Record<string, number>; out = { corners: box(o.west, o.south, o.east, o.north), how: key ? `${key} in the JSON` : "corners in the JSON" }; return true;
        }
        return false;
      });
      if (!out && (j as { features?: unknown }).features) {
        const c = fromLabelFile(j as never, w, h);
        if (c) out = { corners: c, how: `building outlines of an xBD label file, ${sz}` };
      }
      if (!out) {                                              // GeoJSON: the extent of every coordinate
        const pts: number[][] = [];
        walk(j, (v, key) => { if (key === "coordinates") walk(v, (x) => { if (Array.isArray(x) && x.length >= 2 && x.every((n) => typeof n === "number")) { pts.push(x as number[]); return false; } return false; }); return false; });
        if (pts.length >= 2) out = { corners: box(Math.min(...pts.map((p) => p[0])), Math.min(...pts.map((p) => p[1])), Math.max(...pts.map((p) => p[0])), Math.max(...pts.map((p) => p[1]))), how: "GeoJSON extent" };
      }
      if (out) return out;
    }
  }
  const n = numbers(t.replace(/"(?:[^"\\]|\\.)*"/g, " "));     // numbers outside quoted text (file names, WKT)
  if (n.length >= 6 && isGeotransform(n.slice(0, 6))) {
    const w = size?.w ?? 1024, h = size?.h ?? 1024;
    return { corners: fromGeotransform(n.slice(0, 6), w, h), how: `geotransform, ${size ? `${w} × ${h} px image` : "assumed 1024 × 1024 px; choose the image to use its real size"}` };
  }
  if (n.length === 4) { const b = parseBox(t); return b ? { corners: b, how: "" } : null; }
  return null;
}

/** Four numbers in any common form ("w, s, e, n", with spaces, semicolons or brackets, as bboxfinder, geojson.io and GIS tools give them).
 *  If the 2nd and 4th cannot be latitudes but the 1st and 3rd can, the box was written latitude first and is swapped. */
export function parseBox(text: string): Corners | null {
  const n = numbers(text);
  if (n.length !== 4) return null;
  let [a, b, c, d] = n;
  if ((Math.abs(b) > 90 || Math.abs(d) > 90) && Math.abs(a) <= 90 && Math.abs(c) <= 90) [a, b, c, d] = [b, a, d, c];
  const box = { west: Math.min(a, c), east: Math.max(a, c), south: Math.min(b, d), north: Math.max(b, d) };
  return Object.fromEntries(CORNERS.map((k) => [k, String(+box[k].toFixed(7))]));
}

const asText = (c: Corners) => (cornersComplete(c) ? CORNERS.map((k) => c[k]).join(", ") : "");

/** Width and height of the box on the ground, in metres. */
function extentM(c: Corners) {
  const w = num(c.west), e = num(c.east), s = num(c.south), n = num(c.north);
  const lat = ((s + n) / 2) * Math.PI / 180;
  return { x: (e - w) * 111_320 * Math.cos(lat), y: (n - s) * 110_540 };
}
const fmtLen = (m: number) => (m >= 1000 ? `${(m / 1000).toFixed(1)} km` : `${Math.round(m)} m`);
const fmtDeg = (v: number, pos: string, neg: string) => `${Math.abs(v).toFixed(4)}°${v >= 0 ? pos : neg}`;

/** Pixel size of a PNG/JPEG, to show the ground resolution the corners imply. */
function useImageSize(file: File | null | undefined) {
  const [size, setSize] = useState<{ w: number; h: number } | null>(null);
  useEffect(() => {
    setSize(null);
    if (!file || /\.tiff?$/i.test(file.name)) return;
    let live = true;
    createImageBitmap(file).then((b) => { if (live) setSize({ w: b.width, h: b.height }); b.close(); }).catch(() => undefined);
    return () => { live = false; };
  }, [file]);
  return size;
}

function FitTo({ bounds }: { bounds: LatLngBoundsExpression | null }) {
  const map = useMap();
  useEffect(() => { if (bounds) map.fitBounds(bounds, { padding: [24, 24], maxZoom: 17 }); }, [map, bounds]);
  return null;
}

/** Click one corner, then the opposite one. */
function TwoClicks({ onBox }: { onBox: (a: LatLngTuple, b: LatLngTuple) => void }) {
  const [first, setFirst] = useState<LatLngTuple | null>(null);
  const [hover, setHover] = useState<LatLngTuple | null>(null);
  useMapEvents({
    click(e) {
      const p: LatLngTuple = [e.latlng.lat, e.latlng.lng];
      if (!first) { setFirst(p); return; }
      onBox(first, p); setFirst(null); setHover(null);
    },
    mousemove(e) { if (first) setHover([e.latlng.lat, e.latlng.lng]); },
  });
  return first && hover ? <Rectangle bounds={[first, hover]} pathOptions={{ color: "#2563EB", weight: 2, dashArray: "4 4", fillOpacity: 0.08 }} /> : null;
}

function PickOnMap({ value, onChange }: { value: Corners; onChange: (c: Corners) => void }) {
  const box: LatLngBoundsExpression | null = cornersComplete(value)
    ? [[num(value.south), num(value.west)], [num(value.north), num(value.east)]] : null;
  return (
    <div className="loc-map">
      <MapContainer center={[30.4, 69.3]} zoom={5} scrollWheelZoom style={{ height: 280 }} attributionControl={false}>
        <TileLayer url="https://tile.openstreetmap.org/{z}/{x}/{y}.png" maxNativeZoom={19} maxZoom={20} />
        <FitTo bounds={box} />
        {box && <Rectangle bounds={box} pathOptions={{ color: "#2563EB", weight: 2, fillOpacity: 0.12 }} />}
        <TwoClicks onBox={(a, b) => onChange(parseBox(`${a[1]} ${a[0]} ${b[1]} ${b[0]}`)!)} />
      </MapContainer>
      <small>Zoom to the area, then click one corner of the image and the opposite corner. © OpenStreetMap contributors</small>
    </div>
  );
}

/** Where a PNG/JPEG lies: paste the four numbers, draw the box on a map, or type each corner. */
export default function LocationPicker({ legend, value, onChange, image, extra }: {
  legend: string; value: Corners; onChange: (c: Corners) => void; image?: File | null; extra?: React.ReactNode;
}) {
  const [text, setText] = useState(asText(value));
  const [how, setHow] = useState("");
  const [mode, setMode] = useState<"none" | "map" | "corners">("none");
  const size = useImageSize(image);
  const fromText = useRef("");                                   // the corners the text last produced
  useEffect(() => { if (asText(value) !== fromText.current) { setText(asText(value)); setHow(""); fromText.current = asText(value); } }, [value]);
  const read = (raw: string) => {
    setText(raw);
    const r = parseLocation(raw, size);
    if (!r) return;
    fromText.current = asText(r.corners);
    setHow(r.how);
    onChange(r.corners);
    if (r.how) setText(asText(r.corners));                       // JSON or a geotransform: show the four numbers it gave
  };
  useEffect(() => { if (size && how.startsWith("geotransform, assumed")) setHow(""); }, [size, how]);

  const ok = cornersComplete(value);
  const ext = ok ? extentM(value) : null;
  const px = ext && size ? Math.max(ext.x / size.w, ext.y / size.h) : null;
  const typed = text.trim() !== "" && parseLocation(text, size) === null;

  return (
    <fieldset className="loc">
      <legend>{legend}</legend>
      <div className="loc-row">
        <input type="text" value={text} spellCheck={false} aria-label={`${legend}: west, south, east, north`}
          placeholder="Paste west, south, east, north, a geotransform, a bbox or GeoJSON"
          onChange={(e) => read(e.target.value)} onPaste={(e) => { const t = e.clipboardData.getData("text"); if (t.includes("\n")) { e.preventDefault(); read(t); } }} />
        <button type="button" className={`button${mode === "map" ? " active" : ""}`} onClick={() => setMode(mode === "map" ? "none" : "map")}>
          <MapPin size={15} aria-hidden />Pick on map
        </button>
      </div>
      {typed ? <small className="loc-bad">Not recognised. Paste four numbers (west, south, east, north), a geotransform, a STAC item, GeoJSON or an xBD label file.</small>
        : ok ? (
          <small className="loc-ok">
            {fmtDeg(num(value.south), "N", "S")} to {fmtDeg(num(value.north), "N", "S")}, {fmtDeg(num(value.west), "E", "W")} to {fmtDeg(num(value.east), "E", "W")}
            {" · "}{fmtLen(ext!.x)} × {fmtLen(ext!.y)}
            {px != null && <> · <span className={px < 0.2 || px > 1.2 ? "loc-bad" : undefined}>about {px.toFixed(2)} m per pixel{px > 1.2 ? " (coarser than the model expects; check the corners)" : px < 0.2 ? " (finer than expected; check the corners)" : ""}</span></>}
            {how && <> · read from the {how}</>}
          </small>
        ) : <small>Longitude first (west, south, east, north), image north-up. Copy the box from a GIS, bboxfinder.com or geojson.io, or pick it on the map.</small>}
      {mode === "map" && <PickOnMap value={value} onChange={(c) => { fromText.current = asText(c); setHow(""); onChange(c); setText(asText(c)); }} />}
      <div className="loc-foot">
        <button type="button" className="link" onClick={() => setMode(mode === "corners" ? "none" : "corners")}>
          <Pencil size={12} aria-hidden /> {mode === "corners" ? "Hide the corners" : "Edit each corner"}
        </button>
        {ok && Math.abs(num(value.west)) <= 90 && Math.abs(num(value.east)) <= 90 && (
          <button type="button" className="link" title="For a box written latitude first"
            onClick={() => { const b = parseBox(`${value.south} ${value.west} ${value.north} ${value.east}`); if (b) { onChange(b); setText(asText(b)); } }}>
            <ArrowLeftRight size={12} aria-hidden /> Swap latitude and longitude
          </button>
        )}
        {extra}
      </div>
      {mode === "corners" && (
        <div className="loc-corners">
          {CORNERS.map((c) => (
            <label key={c}>
              <span>{c[0].toUpperCase() + c.slice(1)}</span>
              <input type="number" step="any" value={value[c] ?? ""} placeholder={c === "west" || c === "east" ? "longitude" : "latitude"}
                onChange={(e) => onChange({ ...value, [c]: e.target.value })} />
            </label>
          ))}
        </div>
      )}
    </fieldset>
  );
}
