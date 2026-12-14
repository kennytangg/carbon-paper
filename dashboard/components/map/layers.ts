import type { ExpressionSpecification, GeoJSONSource, Map as MLMap, StyleSpecification } from "maplibre-gl";
import { CELL, ring, type BBox } from "./grid";
import type { PlotRow, Scan } from "./types";

/* Satellite basemap: EOX Sentinel-2 cloudless 2023 (CC BY-NC-SA 4.0; this lab is an academic, non-commercial demo). */
export const EOX_TILES = "https://tiles.maps.eox.at/wmts/1.0.0/s2cloudless-2023_3857/default/g/{z}/{y}/{x}.jpg";
export const ATTRIBUTION =
  '<a href="https://s2maps.eu" target="_blank" rel="noopener">Sentinel-2 cloudless 2023</a> by ' +
  '<a href="https://eox.at" target="_blank" rel="noopener">EOX IT Services GmbH</a> (contains modified Copernicus Sentinel data), ' +
  '<a href="https://creativecommons.org/licenses/by-nc-sa/4.0/" target="_blank" rel="noopener">CC BY-NC-SA 4.0</a>';

/** Worker colours on the imagery: the dark-theme tokens --w0..--w3 (bright enough on forest in either UI theme). */
export const WORKER_HEX = ["#33b1ff", "#08bdba", "#a56eff", "#ff7eb6"];
export const FLASH_HEX = "#f1c21b";

/** Estimated carbon, tC/ha: one hue (Carbon green 10..60), light to dark, binned. Validated as an ordered ramp:
 *  lightness monotone, adjacent steps >= 0.06 apart, darkest step 2.66:1 on dark forest imagery (#26331f). */
export const CARBON_STEPS = [
  { from: 0, color: "#defbe6" },
  { from: 40, color: "#a7f0ba" },
  { from: 80, color: "#6fdc8c" },
  { from: 120, color: "#42be65" },
  { from: 160, color: "#24a148" },
  { from: 200, color: "#198038" },
];
/** Field plots, |map - field| / field: one hue (Carbon orange 20..60), light to dark, validated the same way. */
export const ERROR_STEPS = [
  { from: 0, color: "#ffd9be", label: "0" },
  { from: 0.1, color: "#ffb784", label: "10" },
  { from: 0.25, color: "#ff832b", label: "25" },
  { from: 0.5, color: "#eb6200", label: "50" },
  { from: 1.0, color: "#ba4e00", label: "100+" },
];

function step(prop: string, steps: { from: number; color: string }[]): ExpressionSpecification {
  const out: unknown[] = ["step", ["get", prop], steps[0].color];
  for (const s of steps.slice(1)) out.push(s.from, s.color);
  return out as ExpressionSpecification;
}

const workerColor: ExpressionSpecification = ["match", ["get", "w"], 0, WORKER_HEX[0], 1, WORKER_HEX[1], 2, WORKER_HEX[2], 3, WORKER_HEX[3], "#f4f4f4"];

export function baseStyle(): StyleSpecification {
  return {
    version: 8,
    sources: {
      s2: { type: "raster", tiles: [EOX_TILES], tileSize: 256, minzoom: 0, maxzoom: 15, attribution: ATTRIBUTION },
    },
    layers: [
      { id: "bg", type: "background", paint: { "background-color": "#1c1c1c" } },
      { id: "s2", type: "raster", source: "s2", paint: { "raster-fade-duration": 120 } },
    ],
  };
}

const EMPTY = { type: "FeatureCollection" as const, features: [] };

/** Sources and layers of the page, bottom to top: field plots, cells, block outlines, store marks, the box. */
export function addLayers(map: MLMap) {
  map.addSource("plots", { type: "geojson", data: EMPTY });
  map.addSource("cells", { type: "geojson", data: EMPTY, promoteId: "id" });
  map.addSource("blocks", { type: "geojson", data: EMPTY, promoteId: "key" });
  map.addSource("marks", { type: "geojson", data: EMPTY });
  map.addSource("sel", { type: "geojson", data: EMPTY });
  map.addSource("grid", { type: "geojson", data: EMPTY });

  map.addLayer({
    id: "plots",
    type: "circle",
    source: "plots",
    layout: { visibility: "none" },
    paint: {
      "circle-color": step("ae", ERROR_STEPS),
      "circle-radius": ["interpolate", ["linear"], ["zoom"], 3, 3, 8, 5, 13, 7.5, 16, 9],
      "circle-stroke-color": "#ffffff",
      "circle-stroke-width": ["case", ["get", "ho"], 2, 1],
      "circle-opacity": 0.95,
    },
  });
  map.addLayer({ id: "grid", type: "line", source: "grid", paint: { "line-color": "#ffffff", "line-opacity": 0.22, "line-width": 0.75 } });
  map.addLayer({
    id: "cells-fill",
    type: "fill",
    source: "cells",
    filter: ["has", "tc"],
    paint: { "fill-color": step("tc", CARBON_STEPS), "fill-opacity": 0.86 },
  });
  map.addLayer({ id: "cells-hit", type: "fill", source: "cells", paint: { "fill-color": "#000000", "fill-opacity": 0.01 } });
  map.addLayer({
    id: "cells-line",
    type: "line",
    source: "cells",
    paint: { "line-color": "#ffffff", "line-opacity": ["case", ["has", "tc"], 0.18, 0.34], "line-width": 0.6 },
  });
  map.addLayer({
    id: "blocks-flash",
    type: "fill",
    source: "blocks",
    paint: { "fill-color": FLASH_HEX, "fill-opacity": ["*", 0.75, ["coalesce", ["feature-state", "flash"], 0]] },
  });
  map.addLayer({
    id: "blocks-pending",
    type: "line",
    source: "blocks",
    filter: ["==", ["get", "s"], "pending"],
    paint: { "line-color": "#ffffff", "line-opacity": 0.8, "line-width": 1.25, "line-dasharray": [2, 2] },
  });
  map.addLayer({
    id: "blocks-store",
    type: "line",
    source: "blocks",
    filter: ["==", ["get", "s"], "store"],
    paint: { "line-color": "#ffffff", "line-opacity": 0.9, "line-width": 1.25 },
  });
  map.addLayer({
    id: "blocks-done",
    type: "line",
    source: "blocks",
    filter: ["==", ["get", "s"], "done"],
    paint: { "line-color": workerColor, "line-width": 2, "line-offset": 1 },
  });
  map.addLayer({
    id: "blocks-failed",
    type: "line",
    source: "blocks",
    filter: ["==", ["get", "s"], "failed"],
    paint: { "line-color": "#fa4d56", "line-width": 2, "line-dasharray": [1, 1.5] },
  });
  map.addLayer({
    id: "blocks-leased",
    type: "line",
    source: "blocks",
    filter: ["==", ["get", "s"], "leased"],
    paint: { "line-color": workerColor, "line-width": 3.5, "line-offset": 1.75 },
  });
  map.addLayer({
    id: "marks",
    type: "circle",
    source: "marks",
    paint: {
      "circle-color": "#ffffff",
      "circle-radius": ["interpolate", ["linear"], ["zoom"], 13, 1.6, 15, 2.6, 16, 3.2],
      "circle-stroke-color": "#161616",
      "circle-stroke-width": 1,
    },
  });
  map.addLayer({
    id: "cell-pick",
    type: "line",
    source: "cells",
    filter: ["==", ["get", "id"], ""],
    paint: { "line-color": "#ffffff", "line-width": 2.5 },
  });
  map.addLayer({
    id: "sel-fill",
    type: "fill",
    source: "sel",
    paint: { "fill-color": ["case", ["get", "bad"], "#fa4d56", "#ffffff"], "fill-opacity": ["case", ["get", "bad"], 0.16, 0.08] },
  });
  map.addLayer({
    id: "sel-line",
    type: "line",
    source: "sel",
    paint: { "line-color": ["case", ["get", "bad"], "#fa4d56", "#ffffff"], "line-width": 2, "line-dasharray": [3, 2] },
  });
}

export function setPlots(map: MLMap, plots: PlotRow[]) {
  (map.getSource("plots") as GeoJSONSource | undefined)?.setData({
    type: "FeatureCollection",
    features: plots.map((p, i) => ({
      type: "Feature",
      id: i,
      geometry: { type: "Point", coordinates: [p.lon, p.lat] },
      properties: { i, ae: Math.abs(p.e), ho: !!p.held_out },
    })),
  });
}

function poly(b: BBox) {
  return { type: "Polygon" as const, coordinates: [ring(b)] };
}

/** Repaint the scan: cells (filled once computed), block outlines by state and worker, store marks. */
export function setScan(map: MLMap, scan: Scan | null, workers: string[]) {
  const cells = map.getSource("cells") as GeoJSONSource | undefined;
  const blocks = map.getSource("blocks") as GeoJSONSource | undefined;
  const marks = map.getSource("marks") as GeoJSONSource | undefined;
  if (!cells || !blocks || !marks) return;
  if (!scan) {
    cells.setData(EMPTY);
    blocks.setData(EMPTY);
    marks.setData(EMPTY);
    return;
  }
  const wix = (w: string | null) => {
    if (!w) return -1;
    const i = workers.indexOf(w);
    if (i >= 0) return i;
    const m = /^w(\d+)$/.exec(w);
    return m ? Number(m[1]) : -1;
  };
  cells.setData({
    type: "FeatureCollection",
    features: scan.cells.map((c) => {
      const props: Record<string, unknown> = { id: c.id, block: c.block };
      if (c.v && c.v.estimate_tC_ha != null) props.tc = c.v.estimate_tC_ha;
      return { type: "Feature", geometry: poly(c.bbox), properties: props };
    }),
  });
  blocks.setData({
    type: "FeatureCollection",
    features: [...scan.blocks.values()].map((b) => ({
      type: "Feature",
      geometry: poly(b.bbox),
      properties: { key: b.key, s: b.status, w: wix(b.worker) },
    })),
  });
  const inset = CELL * 0.17;
  const store = new Set([...scan.blocks.values()].filter((b) => b.status === "store").map((b) => b.id));
  marks.setData({
    type: "FeatureCollection",
    features: scan.cells
      .filter((c) => store.has(c.block))
      .map((c) => ({ type: "Feature", geometry: { type: "Point", coordinates: [c.bbox[2] - inset, c.bbox[3] - inset] }, properties: {} })),
  });
}

/** The box being drawn or chosen (null clears it). */
export function setSelection(map: MLMap, box: BBox | null, bad: boolean) {
  (map.getSource("sel") as GeoJSONSource | undefined)?.setData(
    box ? { type: "FeatureCollection", features: [{ type: "Feature", geometry: poly(box), properties: { bad } }] } : EMPTY,
  );
}

export function setGrid(map: MLMap, lines: [number, number][][] | null) {
  (map.getSource("grid") as GeoJSONSource | undefined)?.setData(
    lines ? { type: "FeatureCollection", features: lines.map((l) => ({ type: "Feature", geometry: { type: "LineString", coordinates: l }, properties: {} })) } : EMPTY,
  );
}
