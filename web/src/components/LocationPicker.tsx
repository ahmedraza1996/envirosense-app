import { useEffect, useState } from "react";
import { MapContainer, Rectangle, TileLayer, useMap, useMapEvents } from "react-leaflet";
import type { LatLngBoundsExpression, LatLngTuple } from "leaflet";
import { ArrowLeftRight, MapPin, Pencil } from "lucide-react";

export const CORNERS = ["west", "south", "east", "north"] as const;
export type Corners = Record<string, string>;

const num = (v: string | undefined) => (v === undefined || v.trim() === "" ? NaN : Number(v));
export const cornersComplete = (c: Corners) => CORNERS.every((k) => Number.isFinite(num(c[k])))
  && num(c.west) < num(c.east) && num(c.south) < num(c.north) && Math.abs(num(c.south)) <= 90 && Math.abs(num(c.north)) <= 90;

/** Four numbers in any common form ("w, s, e, n", with spaces, semicolons or brackets, as bboxfinder, geojson.io and GIS tools give them).
 *  If the 2nd and 4th cannot be latitudes but the 1st and 3rd can, the box was written latitude first and is swapped. */
export function parseBox(text: string): Corners | null {
  const n = (text.match(/-?\d+(?:\.\d+)?/g) ?? []).map(Number);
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
  const [mode, setMode] = useState<"none" | "map" | "corners">("none");
  const size = useImageSize(image);
  useEffect(() => { if (parseBox(text) === null || asText(parseBox(text)!) !== asText(value)) setText(asText(value)); }, [value]);  // eslint-disable-line react-hooks/exhaustive-deps

  const ok = cornersComplete(value);
  const ext = ok ? extentM(value) : null;
  const px = ext && size ? Math.max(ext.x / size.w, ext.y / size.h) : null;
  const typed = text.trim() !== "" && parseBox(text) === null;

  return (
    <fieldset className="loc">
      <legend>{legend}</legend>
      <div className="loc-row">
        <input type="text" value={text} spellCheck={false} aria-label={`${legend}: west, south, east, north`}
          placeholder="Paste west, south, east, north, e.g. 67.0011, 24.8607, 67.0102, 24.8691"
          onChange={(e) => { setText(e.target.value); const b = parseBox(e.target.value); if (b) onChange(b); }} />
        <button type="button" className={`button${mode === "map" ? " active" : ""}`} onClick={() => setMode(mode === "map" ? "none" : "map")}>
          <MapPin size={15} aria-hidden />Pick on map
        </button>
      </div>
      {typed ? <small className="loc-bad">Needs four numbers: west, south, east, north (decimal degrees).</small>
        : ok ? (
          <small className="loc-ok">
            {fmtDeg(num(value.south), "N", "S")} to {fmtDeg(num(value.north), "N", "S")}, {fmtDeg(num(value.west), "E", "W")} to {fmtDeg(num(value.east), "E", "W")}
            {" · "}{fmtLen(ext!.x)} × {fmtLen(ext!.y)}
            {px != null && <> · <span className={px < 0.2 || px > 1.2 ? "loc-bad" : undefined}>about {px.toFixed(2)} m per pixel{px > 1.2 ? " (coarser than the model expects; check the corners)" : px < 0.2 ? " (finer than expected; check the corners)" : ""}</span></>}
          </small>
        ) : <small>Longitude first (west, south, east, north), image north-up. Copy the box from a GIS, bboxfinder.com or geojson.io, or pick it on the map.</small>}
      {mode === "map" && <PickOnMap value={value} onChange={(c) => { onChange(c); setText(asText(c)); }} />}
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
