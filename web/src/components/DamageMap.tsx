import AlignMenu from "./AlignMenu";
import { useEffect, useMemo, useRef, useState } from "react";
import L from "leaflet";
import { ImageOverlay, MapContainer, useMap } from "react-leaflet";
import { api, Assessment, Context, CLASS_COLOUR, CLASS_LABEL, CLASSES, Feature, FOOTPRINT_COLOUR, NOT_DETECTED_COLOUR, Reviews } from "../api";
import type { Focus, Mode } from "../App";
import type { Scene } from "../api";
import GeoMap from "./GeoMap";

export interface MapOptions {
  phase: "pre" | "post"; damage: boolean; compare: boolean; mismatches: boolean; zones: boolean; pixelMap: boolean;
  satellite: boolean;   // geographic view only: draw the satellite image over the street map
  satelliteOpacity: number;
  maskOpacity: number;  // fill of the structures and the pixel damage map: lower it to see the roofs underneath
  facilities: boolean;  // geographic view only: hospitals, schools, ... from OpenStreetMap
}

const LABELLED_ZONES = 5;
export const pixelMapOpacity = (o: MapOptions) => Math.min(1, o.maskOpacity + 0.35);
// Image pixels (x right, y down) -> Leaflet CRS.Simple coordinates (lat up), for an image `h` pixels tall.
type ToLatLng = (x: number, y: number) => L.LatLng;
const simple = (h: number): ToLatLng => (x, y) => L.latLng(h - y, x);

interface Props {
  assessment: Assessment | null; loading: boolean; error: string | null;
  options: MapOptions; onOptions: (o: MapOptions) => void;
  selected: string | null; onSelect: (id: string | null) => void; focus: Focus; mode: Mode;
  scenes: Scene[]; onScene: (id: string) => void; message?: string;
  reviews: Reviews | null; alertId: string | null; context: Context | null; onAssessment: (a: Assessment) => void;
}

function Buildings({ features, options, selected, onSelect, toLatLng }: { features: Feature[]; options: MapOptions; selected: string | null; onSelect: (id: string) => void; toLatLng: ToLatLng }) {
  const map = useMap();
  useEffect(() => {
    const shown = options.mismatches
      ? features.filter((f) => f.properties.true_class && f.properties.predicted_class !== f.properties.true_class)
      : features;
    const layer = L.geoJSON(shown as unknown as GeoJSON.Feature[], {
      coordsToLatLng: (c) => toLatLng(c[0], c[1]),
      style: (f) => {
        const feat = f as unknown as Feature;
        const p = feat.properties;
        const isSel0 = feat.id === selected;
        if (options.phase === "pre") {
          return { color: isSel0 ? "#FFFFFF" : FOOTPRINT_COLOUR, weight: isSel0 ? 3 : 1.5, fillColor: FOOTPRINT_COLOUR,
                   fillOpacity: options.damage ? options.maskOpacity / 3 : 0, opacity: options.damage || isSel0 ? 1 : 0 };
        }
        const fill = p.predicted_class ? CLASS_COLOUR[p.predicted_class] : NOT_DETECTED_COLOUR;
        const edge = options.compare ? (p.true_class ? CLASS_COLOUR[p.true_class] : "#FFFFFF") : fill;
        const isSel = feat.id === selected;
        return {
          color: isSel ? "#FFFFFF" : edge, weight: isSel ? 3 : options.compare ? 2 : 1,
          fillColor: fill, fillOpacity: options.damage ? options.maskOpacity : 0, opacity: options.damage || options.compare || isSel ? 1 : 0,
          dashArray: p.review_status === "needs_review" ? "3 3" : undefined,
        };
      },
      onEachFeature: (f, l) => {
        const p = (f as unknown as Feature).properties;
        l.on("click", () => onSelect((f as unknown as Feature).id));
        l.bindTooltip(
          options.phase === "pre" ? "Building found by the model" :
          `${p.predicted_class ? CLASS_LABEL[p.predicted_class] : "Not detected"} (${Math.round(p.confidence * 100)}%)` +
          (p.true_class ? ` · xBD ${CLASS_LABEL[p.true_class]}` : ""), { sticky: true, direction: "top" },
        );
      },
    }).addTo(map);
    return () => { layer.remove(); };
  }, [map, features, options, selected, onSelect, toLatLng]);
  return null;
}

function Areas({ assessment, mode, toLatLng, reviews, alertId }: { assessment: Assessment; mode: Mode; toLatLng: ToLatLng; reviews: Reviews | null; alertId: string | null }) {
  const map = useMap();
  useEffect(() => {
    // Area mode: every alert area that is not dismissed, numbered as in the alert list; confirmed ones with a solid outline.
    // Building mode: the top priority areas.
    const all = mode === "area" ? (assessment.alerts ?? []) : assessment.zones.slice(0, LABELLED_ZONES);
    const group = L.layerGroup(all.map((z, i) => {
      const id = "alert_id" in z ? (z as { alert_id: string }).alert_id : null;
      const status = id ? reviews?.alerts[id]?.status ?? "pending" : "pending";
      if (status === "dismissed" || status === "retracted") return null;
      const sel = id !== null && id === alertId;
      return L.polygon(z.hull_px.map(([x, y]) => toLatLng(x, y)),
        { color: "#1C1B19", weight: sel ? 4 : status === "confirmed" ? 3 : 1.5, dashArray: status === "confirmed" ? undefined : "5 4",
          fill: sel, fillOpacity: 0.12, interactive: false })
        .bindTooltip(String(i + 1), { permanent: true, direction: "center", className: "zone-label" });
    }).filter((x): x is L.Polygon => x !== null)).addTo(map);
    return () => { group.remove(); };
  }, [map, assessment, mode, toLatLng, reviews, alertId]);
  return null;
}

function Controller({ focus, pairId, bounds, toLatLng }: { focus: Focus; pairId?: string; bounds: L.LatLngBoundsExpression; toLatLng: ToLatLng }) {
  const map = useMap();
  useEffect(() => { map.fitBounds(bounds, { padding: [24, 24] }); }, [map, pairId]);
  useEffect(() => { if (focus) map.flyTo(toLatLng(focus.x, focus.y), focus.zoom, { duration: 0.5 }); }, [map, focus]);
  return null;
}

function LayersMenu({ options, set, hasPixelMap, mode, geo, context }: { options: MapOptions; set: (p: Partial<MapOptions>) => void; hasPixelMap: boolean; mode: Mode; geo: boolean; context: Context | null }) {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const close = (e: MouseEvent) => { if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false); };
    document.addEventListener("mousedown", close);
    return () => document.removeEventListener("mousedown", close);
  }, []);
  const item = (key: keyof MapOptions, label: string, disabled = false) => (
    <label className={disabled ? "disabled" : ""}>
      <input type="checkbox" checked={Boolean(options[key])} disabled={disabled} onChange={(e) => set({ [key]: e.target.checked })} />
      {label}
    </label>
  );
  return (
    <div className="layers" ref={ref}>
      <button className="button panel-float" aria-expanded={open} onClick={() => setOpen(!open)}>Layers</button>
      {open && (
        <div className="layers-menu panel-float">
          {item("damage", mode === "area" ? "Detected structures" : "Predicted damage")}
          {mode === "building" && item("compare", "Compare with xBD labels")}
          {mode === "building" && item("mismatches", "Show disagreements only")}
          {item("zones", mode === "area" ? "Alert areas" : "Priority areas")}
          {item("pixelMap", "Pixel damage map", !hasPixelMap)}
          {geo && item("satellite", "Satellite image")}
          {geo && options.satellite && (
            <label className="slider">
              Image opacity
              <input type="range" min={0.1} max={1} step={0.05} value={options.satelliteOpacity}
                onChange={(e) => set({ satelliteOpacity: Number(e.target.value) })} aria-label="Satellite image opacity" />
            </label>
          )}
          {geo && mode === "area" && item("facilities", context?.available === null ? "Facilities (loading…)" : "Facilities (OpenStreetMap)", !context?.available)}
        </div>
      )}
    </div>
  );
}

export default function DamageMap({ assessment, loading, error, options, onOptions, selected, onSelect, focus, mode, scenes, onScene, message, reviews, alertId, context, onAssessment }: Props) {
  const set = (patch: Partial<MapOptions>) => onOptions({ ...options, ...patch });
  const features = useMemo(() => assessment?.features ?? [], [assessment]);
  const w = assessment?.scene.width_px ?? 1024;
  const h = assessment?.scene.height_px ?? 1024;
  const toLatLng = useMemo(() => simple(h), [h]);
  const bounds = useMemo<L.LatLngBoundsExpression>(() => [[0, 0], [h, w]], [h, w]);
  const [view, setView] = useState<"image" | "geo">("image");
  const gt = assessment?.scene.geotransform;
  return (
    <main className="map">
      {view === "geo" && assessment && gt ? (
        <GeoMap assessment={assessment} gt={gt} options={options} selected={selected} onSelect={onSelect}
          focus={focus} mode={mode} scenes={scenes} onScene={onScene} reviews={reviews} alertId={alertId} context={context} />
      ) : (
      <MapContainer crs={L.CRS.Simple} bounds={bounds} minZoom={-2} maxZoom={4} zoomSnap={0.25} preferCanvas attributionControl={false}
        style={{ height: "100%" }}>
        {assessment && (
          <>
            <ImageOverlay key={assessment.pair_id + options.phase} url={api.imageUrl(assessment.pair_id, options.phase)} bounds={bounds} />
            {options.pixelMap && assessment.has_damage_map && (
              <ImageOverlay key={"pm" + assessment.id} url={api.damageMapUrl(assessment.id)} bounds={bounds} opacity={pixelMapOpacity(options)} />
            )}
            <Buildings features={features} options={options} selected={selected} onSelect={onSelect} toLatLng={toLatLng} />
            {options.zones && options.phase === "post" && <Areas assessment={assessment} mode={mode} toLatLng={toLatLng} reviews={reviews} alertId={alertId} />}
          </>
        )}
        <Controller focus={focus} pairId={assessment?.pair_id} bounds={bounds} toLatLng={toLatLng} />
      </MapContainer>
      )}

      {assessment && (
        <div className="map-toolbar">
          <div className="toolbar-group">
            <div className="segmented panel-float" role="group" aria-label="View">
              <button aria-pressed={view === "image"} onClick={() => setView("image")}>Image</button>
              <button aria-pressed={view === "geo"} onClick={() => setView("geo")} disabled={!gt}>Map</button>
            </div>
            <div className="segmented panel-float" role="group" aria-label="Imagery">
              <button aria-pressed={options.phase === "pre"} onClick={() => set({ phase: "pre" })}>Before</button>
              <button aria-pressed={options.phase === "post"} onClick={() => set({ phase: "post" })}>After</button>
            </div>
          </div>
          <div className="toolbar-group">
            {view === "geo" && <AlignMenu assessment={assessment} onAssessment={onAssessment} />}
            <LayersMenu options={options} set={set} hasPixelMap={assessment.has_damage_map} mode={mode} geo={view === "geo"} context={context} />
          </div>
        </div>
      )}

      {assessment && (
        <div className="legend panel-float">
          {options.phase === "pre" ? (
            <>
              <span><i className="swatch footprint" />Building found by the model</span>
              <span className="subtle">Damage is read from the After image</span>
            </>
          ) : (
            <>
              {CLASSES.map((c) => <span key={c}><i className="swatch" style={{ background: CLASS_COLOUR[c] }} />{CLASS_LABEL[c]}</span>)}
              <span><i className="swatch dashed" />Needs review</span>
              {options.compare && <span className="subtle">Fill: model · outline: xBD</span>}
            </>
          )}
          {(options.damage || options.pixelMap) && (
            <label className="mask-slider" title="How strongly the damage colours cover the image. Lower it to see the roofs underneath; outlines stay.">
              Colour
              <input type="range" min={0} max={1} step={0.05} value={options.maskOpacity}
                onChange={(e) => set({ maskOpacity: Number(e.target.value) })} aria-label="Opacity of the damage colours" />
              <output>{Math.round(options.maskOpacity * 100)}%</output>
            </label>
          )}
        </div>
      )}

      {(loading || error || !assessment || message) && (
        <div className={`map-status ${error || message?.startsWith("Upload failed") ? "error" : ""}`}>
          <div>{error ? error : message ? message : loading ? (mode === "area" ? "Detecting damage…" : "Assessing tile…") : "Select a tile"}</div>
        </div>
      )}
    </main>
  );
}
