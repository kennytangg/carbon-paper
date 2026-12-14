"use client";

import "maplibre-gl/dist/maplibre-gl.css";
import "@/components/lab/lab.css";
import "./map.css";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import type { LngLat, Map as MLMap, MapMouseEvent, MapTouchEvent, Popup } from "maplibre-gl";
import { TopBar } from "@/components/TopBar";
import { Readout } from "@/components/HealthReadout";
import plotsFile from "@/data/plots.json";
import { blockLines, snapBox, type BBox, type Snap } from "./grid";
import { addLayers, baseStyle, setGrid, setPlots, setScan, setSelection, WORKER_HEX } from "./layers";
import { Legend } from "./Legend";
import { Panel } from "./Panel";
import { CellPop, PlotPop } from "./Popovers";
import type { PlotsFile, Scan } from "./types";
import { useScan } from "./useScan";

const DATA = plotsFile as unknown as PlotsFile;
const BASE = process.env.NEXT_PUBLIC_BASE_PATH || "";
/** Borneo and Sumatra. */
const START: [[number, number], [number, number]] = [
  [95.0, -6.2],
  [119.4, 7.2],
];
/** Forested places beside the paper's field plots (high-density forest HCSA plots; the Danum plots). */
const PLACES = [
  { name: "Danum Valley", sub: "Sabah", c: [117.795, 4.965] },
  { name: "Central Kalimantan", sub: "", c: [113.99, -1.844] },
  { name: "Riau", sub: "", c: [101.784, 0.276] },
  { name: "Jambi", sub: "", c: [101.894, -2.536] },
  { name: "West Papua", sub: "", c: [134.083, -2.42] },
] as const;
const GUIDE_KEY = "nc-map-guide-hidden";

type Pop = { kind: "cell"; id: string; at: LngLat } | { kind: "plot"; i: number; at: LngLat };
type Msg = { text: string; tone: "bad" | "warn" | "info" | "ok"; at: number };
type Draft = { snap: Snap; x: number; y: number };

const reduced = () => typeof window !== "undefined" && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

function problemText(s: Snap): string {
  if (s.problem === "too_big") return `max 10 x 10 cells (${s.nx} x ${s.ny})`;
  if (s.problem === "outside_realm") return "outside Indo-Malaya";
  return `${s.nx} x ${s.ny} = ${s.cells} cells`;
}

export function MapPage() {
  const { snap, conn, scan, ver, submit, act, pending, notice } = useScan();
  const box = useRef<HTMLDivElement>(null);
  const mapRef = useRef<MLMap | null>(null);
  const popupRef = useRef<Popup | null>(null);
  const popNode = useRef<HTMLDivElement | null>(null);
  const [ready, setReady] = useState(false);
  const [draw, setDraw] = useState(false);
  const drawRef = useRef(false);
  const [sel, setSel] = useState<Snap | null>(null);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [plotsOn, setPlotsOn] = useState(true);
  const [msg, setMsg] = useState<Msg | null>(null);
  const [pop, setPop] = useState<Pop | null>(null);
  const [guideHidden, setGuideHidden] = useState(false);
  const [panelOpen, setPanelOpen] = useState(true);
  const [zoom, setZoom] = useState(5);
  const [steps, setSteps] = useState({ drew: false, scanned: false, killed: false });
  const scanRef = useRef<Scan | null>(null);
  scanRef.current = scan;
  const drewAt = useRef(0);
  const workers = useMemo(() => snap?.cluster.workers.map((w) => w.id) ?? ["w00", "w01", "w02", "w03"], [snap]);

  const say = useCallback((text: string, tone: Msg["tone"] = "bad") => setMsg({ text, tone, at: Date.now() }), []);

  useEffect(() => {
    try {
      setGuideHidden(localStorage.getItem(GUIDE_KEY) === "1");
    } catch {
      /* storage unavailable */
    }
    if (window.matchMedia("(max-width: 760px)").matches) setPanelOpen(false);
  }, []);
  const hideGuide = (h: boolean) => {
    setGuideHidden(h);
    try {
      if (h) localStorage.setItem(GUIDE_KEY, "1");
      else localStorage.removeItem(GUIDE_KEY);
    } catch {
      /* ignore */
    }
  };

  // ------------------------------------------------------------------ the map
  useEffect(() => {
    let map: MLMap | null = null;
    let cancelled = false;
    import("maplibre-gl").then((ml) => {
      if (cancelled || !box.current) return;
      ml.setWorkerUrl(new URL(`${BASE}/maplibre/maplibre-gl-worker.mjs`, window.location.href).href);
      const phone = window.matchMedia("(max-width: 760px)").matches;
      map = new ml.Map({
        container: box.current,
        style: baseStyle(),
        bounds: START,
        fitBoundsOptions: { padding: phone ? { top: 120, bottom: 140, left: 12, right: 12 } : { top: 110, bottom: 40, left: 24, right: 400 } },
        minZoom: 2.5,
        maxZoom: 16,
        boxZoom: false,
        dragRotate: false,
        pitchWithRotate: false,
        touchPitch: false,
        renderWorldCopies: false,
        attributionControl: false,
        canvasContextAttributes: { preserveDrawingBuffer: false },
      });
      map.touchZoomRotate.disableRotation();
      map.keyboard.disableRotation();
      map.addControl(new ml.AttributionControl({ compact: true }), "bottom-right");
      map.addControl(new ml.ScaleControl({ maxWidth: 100, unit: "metric" }), "bottom-left");
      mapRef.current = map;
      const m = map;
      m.on("load", () => {
        if (phone) box.current?.querySelector(".maplibregl-ctrl-attrib")?.classList.remove("maplibregl-compact-show");
        addLayers(m);
        setPlots(m, DATA.plots);
        setReady(true);
      });
      m.on("zoomend", () => setZoom(m.getZoom()));
      const node = document.createElement("div");
      popNode.current = node;
      popupRef.current = new ml.Popup({ closeButton: false, closeOnClick: false, maxWidth: "300px", offset: 12, className: "nc-pop", focusAfterOpen: false }).setDOMContent(node);
    });
    return () => {
      cancelled = true;
      popupRef.current?.remove();
      map?.remove();
      mapRef.current = null;
    };
  }, []);

  // ------------------------------------------------------------------ drawing a box
  useEffect(() => {
    drawRef.current = draw;
    const m = mapRef.current;
    if (!m || !ready) return;
    if (draw) {
      m.dragPan.disable();
      m.getCanvas().style.cursor = "crosshair";
    } else {
      m.dragPan.enable();
      m.getCanvas().style.cursor = "";
    }
  }, [draw, ready]);

  useEffect(() => {
    const m = mapRef.current;
    if (!m || !ready) return;
    let start: LngLat | null = null;
    let last: LngLat | null = null;
    let lastPx: { x: number; y: number } | null = null;

    const update = () => {
      if (!start || !last) return;
      const s = snapBox(start.lng, start.lat, last.lng, last.lat);
      setSelection(m, s.bbox, !!s.problem);
      setDraft({ snap: s, x: lastPx?.x ?? 0, y: lastPx?.y ?? 0 });
    };
    const down = (e: MapMouseEvent | MapTouchEvent) => {
      const oe = e.originalEvent as MouseEvent | TouchEvent;
      const touch = "touches" in oe;
      if (touch && (oe as TouchEvent).touches.length !== 1) return;
      if (!touch && (oe as MouseEvent).button !== 0) return;
      const shift = !touch && (oe as MouseEvent).shiftKey;
      if (!drawRef.current && !shift) return;
      e.preventDefault();
      m.dragPan.disable();
      start = last = e.lngLat;
      lastPx = { x: e.point.x, y: e.point.y };
      setPop(null);
      update();
    };
    const move = (e: MapMouseEvent | MapTouchEvent) => {
      if (!start) return;
      last = e.lngLat;
      lastPx = { x: e.point.x, y: e.point.y };
      update();
    };
    const up = () => {
      if (!start || !last) return;
      const s = snapBox(start.lng, start.lat, last.lng, last.lat);
      start = last = null;
      setDraft(null);
      setSel(s);
      setSelection(m, s.bbox, !!s.problem);
      drawRef.current = false;
      drewAt.current = Date.now();
      setDraw(false);
      m.dragPan.enable();
      m.getCanvas().style.cursor = "";
      if (s.problem) say(s.problem === "too_big" ? `Too big: ${s.nx} x ${s.ny} cells, at most 10 x 10 (1 km x 1 km)` : "Outside Indo-Malaya: mu is calibrated for that realm only");
      else {
        setMsg(null);
        setSteps((p) => ({ ...p, drew: true }));
      }
    };
    const winUp = () => up();
    m.on("mousedown", down);
    m.on("touchstart", down);
    m.on("mousemove", move);
    m.on("touchmove", move);
    m.on("mouseup", up);
    m.on("touchend", up);
    window.addEventListener("mouseup", winUp);
    const key = (ev: KeyboardEvent) => {
      if (ev.key === "Escape") {
        start = last = null;
        setDraft(null);
        setDraw(false);
        setPop(null);
      }
    };
    window.addEventListener("keydown", key);
    return () => {
      m.off("mousedown", down);
      m.off("touchstart", down);
      m.off("mousemove", move);
      m.off("touchmove", move);
      m.off("mouseup", up);
      m.off("touchend", up);
      window.removeEventListener("mouseup", winUp);
      window.removeEventListener("keydown", key);
    };
  }, [ready, say]);

  // the block grid while drawing, when zoomed in enough to see it
  useEffect(() => {
    const m = mapRef.current;
    if (!m || !ready) return;
    const paint = () => {
      if (!drawRef.current || m.getZoom() < 12.5) return setGrid(m, null);
      const b = m.getBounds();
      setGrid(m, blockLines(b.getWest(), b.getSouth(), b.getEast(), b.getNorth()));
    };
    paint();
    m.on("moveend", paint);
    return () => {
      m.off("moveend", paint);
    };
  }, [draw, ready]);

  // ------------------------------------------------------------------ layers follow the data
  useEffect(() => {
    const m = mapRef.current;
    if (!m || !ready) return;
    m.setLayoutProperty("plots", "visibility", plotsOn ? "visible" : "none");
  }, [plotsOn, ready]);

  useEffect(() => {
    const m = mapRef.current;
    if (!m || !ready) return;
    setScan(m, scan, workers);
  }, [scan, ver, ready, workers]);

  useEffect(() => {
    const m = mapRef.current;
    if (!m || !ready || draft) return;
    const same = sel && scan && sel.bbox.every((v, i) => Math.abs(v - scan.bbox[i]) < 1e-7);
    setSelection(m, sel && !same ? sel.bbox : null, !!sel?.problem);
  }, [sel, scan, ready, draft]);

  // pulse of leased blocks and the yellow flash of re-issued ones
  useEffect(() => {
    const m = mapRef.current;
    if (!m || !ready) return;
    let raf = 0;
    const lit = new Set<string>();
    const still = reduced();
    const frame = () => {
      const sc = scanRef.current;
      const now = Date.now();
      if (m.getLayer("blocks-leased")) m.setPaintProperty("blocks-leased", "line-opacity", still ? 1 : 0.5 + 0.5 * Math.abs(Math.sin((now / 1000) * Math.PI * 0.9)));
      if (sc) {
        for (const b of sc.blocks.values()) {
          const age = (now - b.flashAt) / 1000;
          if (b.flashAt && age < 1.8) {
            m.setFeatureState({ source: "blocks", id: b.key }, { flash: still ? 1 : Math.max(0, 1 - age / 1.8) });
            lit.add(b.key);
          } else if (lit.has(b.key)) {
            m.setFeatureState({ source: "blocks", id: b.key }, { flash: 0 });
            lit.delete(b.key);
          }
        }
      }
      raf = requestAnimationFrame(frame);
    };
    raf = requestAnimationFrame(frame);
    return () => cancelAnimationFrame(raf);
  }, [ready]);

  // ------------------------------------------------------------------ clicks: popovers
  useEffect(() => {
    const m = mapRef.current;
    if (!m || !ready) return;
    const click = (e: MapMouseEvent) => {
      if (drawRef.current || Date.now() - drewAt.current < 400) return; // the click that ends a drag
      const f = m.queryRenderedFeatures(e.point, { layers: ["cells-hit", "plots"].filter((l) => m.getLayer(l) && m.getLayoutProperty(l, "visibility") !== "none") });
      const cell = f.find((x) => x.layer.id === "cells-hit");
      const plot = f.find((x) => x.layer.id === "plots");
      if (cell) setPop({ kind: "cell", id: String(cell.properties.id), at: e.lngLat });
      else if (plot) setPop({ kind: "plot", i: Number(plot.properties.i), at: e.lngLat });
      else setPop(null);
    };
    const hover = (e: MapMouseEvent) => {
      if (drawRef.current) return;
      const f = m.queryRenderedFeatures(e.point, { layers: ["cells-hit", "plots"].filter((l) => m.getLayer(l) && m.getLayoutProperty(l, "visibility") !== "none") });
      m.getCanvas().style.cursor = f.length ? "pointer" : "";
    };
    m.on("click", click);
    m.on("mousemove", hover);
    return () => {
      m.off("click", click);
      m.off("mousemove", hover);
    };
  }, [ready]);

  useEffect(() => {
    const m = mapRef.current;
    const p = popupRef.current;
    if (!m || !p) return;
    if (m.getLayer("cell-pick")) m.setFilter("cell-pick", ["==", ["get", "id"], pop?.kind === "cell" ? pop.id : ""]);
    if (!pop) {
      p.remove();
      return;
    }
    if (pop.kind === "plot") {
      const r = DATA.plots[pop.i];
      p.setLngLat([r.lon, r.lat]);
    } else p.setLngLat(pop.at);
    if (!p.isOpen()) p.addTo(m);
  }, [pop]);

  // ------------------------------------------------------------------ actions
  const fly = (c: readonly [number, number]) => {
    const m = mapRef.current;
    if (!m) return;
    setPop(null);
    m.flyTo({ center: [c[0], c[1]], zoom: 14.4, duration: reduced() ? 0 : 1800, essential: true });
  };
  const locate = () => {
    const m = mapRef.current;
    if (!m || !scan) return;
    const [w, s, e, n] = scan.bbox;
    const phone = window.matchMedia("(max-width: 760px)").matches;
    m.fitBounds(
      [
        [w, s],
        [e, n],
      ],
      { padding: phone ? { top: 130, bottom: 200, left: 40, right: 40 } : { top: 140, bottom: 80, left: 80, right: panelOpen ? 440 : 80 }, maxZoom: 15.6, duration: reduced() ? 0 : 1400 },
    );
  };

  const c = snap?.cluster ?? null;
  const jobRunning = c?.job?.state === "running";
  const coordUp = !!c && c.coordinator.alive && c.coordinator.restart_in_s == null;
  const busy = !c || jobRunning || !!c.busy || !coordUp;

  const runScan = async (bbox: BBox) => {
    setPop(null);
    const r = await submit(bbox);
    if (r.ok) {
      setSel(null);
      setMsg(null);
      setSteps((p) => ({ ...p, scanned: true }));
      if (!panelOpen && !window.matchMedia("(max-width: 760px)").matches) setPanelOpen(true);
      return;
    }
    const wait = r.retry ? ` (retry in ${Math.ceil(r.retry)} s)` : "";
    say(`${r.error ?? "refused"}${wait}`, r.status === 429 || r.status === 409 ? "warn" : "bad");
  };

  const victim = useMemo(() => {
    if (!c) return null;
    const alive = c.workers.filter((w) => w.process_alive);
    if (alive.length <= 1) return null;
    return [...alive].sort((a, b) => b.leases - a.leases || b.done - a.done)[0] ?? null;
  }, [c]);
  const cool = snap?.guards.destructive_cooldown_s ?? 0;
  const scanRunning = !!scan && scan.state === "running" && !!c?.job && c.job.id === scan.job && c.job.state === "running";
  const killNow = async () => {
    if (!victim) return;
    const r = await act(`cluster:kill:${victim.id}`, `/cluster/workers/${victim.id}/kill`);
    if (r && r.ok !== false && scanRunning) setSteps((p) => ({ ...p, killed: true }));
  };
  useEffect(() => {
    if (notice && notice.key.startsWith("cluster:kill") && notice.ok && scanRunning) setSteps((p) => ({ ...p, killed: true }));
  }, [notice, scanRunning]);

  // a message fades after 8 s
  useEffect(() => {
    if (!msg) return;
    const t = setTimeout(() => setMsg((m) => (m && m.at === msg.at ? null : m)), 8000);
    return () => clearTimeout(t);
  }, [msg]);

  const scanLabel = sel && !sel.problem ? `Scan ${sel.cells} cells` : "Scan";
  const canScan = !!sel && !sel.problem && !busy && pending == null;
  const scanTip = !sel ? "Draw a box first" : sel.problem ? problemText(sel) : busy ? (jobRunning ? "A job is running: one at a time" : "The cluster is not ready") : `Run the frozen method on ${sel.cells} cells`;

  const readout = snap ? (
    <Readout
      dot={conn === "live" ? "ok" : "warn"}
      viewers={snap.viewers}
      workers={[snap.cluster.workers.filter((w) => w.process_alive).length, snap.cluster.workers.length]}
      replicas={[snap.ledger.alive, snap.ledger.nodes.length]}
      leader={snap.ledger.leader}
    />
  ) : (
    <div className="readout">
      <span className={`live-dot ${conn === "reconnecting" ? "warn" : "off"}`} />
      <span className="sk sk-ro" />
    </div>
  );
  const actions = guideHidden ? (
    <button type="button" className="btn ghost" onClick={() => hideGuide(false)} title="Show the three steps">
      Steps
    </button>
  ) : null;

  const stepNext = !steps.drew && !sel ? 1 : !steps.scanned ? 2 : !steps.killed ? 3 : 0;
  const popCell = pop?.kind === "cell" && scan ? scan.cells.find((x) => x.id === pop.id) : undefined;

  return (
    <div className="map-shell">
      <TopBar active="map" readout={readout} actions={actions} />
      <main className={`map-main${panelOpen ? " panel-open" : ""}`} data-ver={ver}>
        <div ref={box} className={`map-canvas${ready ? " ready" : ""}`} aria-label="Satellite map" role="application" />
        {!ready && <div className="map-skeleton sk" aria-hidden />}

        <div className="map-top">
          <div className="toolbar" role="toolbar" aria-label="Map tools">
            <button type="button" className={`tb-btn draw${draw ? " on" : ""}`} aria-pressed={draw} onClick={() => setDraw(!draw)} title="Drag a box on the map (or hold Shift and drag)">
              <svg width="16" height="16" viewBox="0 0 16 16" aria-hidden>
                <rect x="2.5" y="3.5" width="11" height="9" fill="none" stroke="currentColor" strokeWidth="1.25" strokeDasharray="2 1.6" />
              </svg>
              <span>Draw box</span>
            </button>
            <button type="button" className="tb-btn primary" disabled={!canScan} aria-busy={pending === "scan" || undefined} onClick={() => sel && runScan(sel.bbox)} title={scanTip}>
              <svg width="16" height="16" viewBox="0 0 16 16" aria-hidden>
                <path d="M5 3.5v9l7-4.5z" fill="currentColor" />
              </svg>
              <span>{scanLabel}</span>
            </button>
            <span className="tb-sep" aria-hidden />
            <div className="jumps" role="group" aria-label="Go to">
              {PLACES.map((p) => (
                <button key={p.name} type="button" className="chip" onClick={() => fly(p.c)} title={`Fly to ${p.name}${p.sub ? `, ${p.sub}` : ""}`}>
                  {p.name}
                </button>
              ))}
            </div>
            <span className="tb-sep" aria-hidden />
            <button type="button" className={`chip layer${plotsOn ? " on" : ""}`} aria-pressed={plotsOn} onClick={() => setPlotsOn(!plotsOn)} title="Field plots of the paper, coloured by the blind map's error">
              <i className="sw-plot" aria-hidden />
              Field plots
            </button>
          </div>
          {!guideHidden && (
            <ol className="guide" aria-label="Steps">
              <li className={`${steps.drew || sel ? "done" : ""}${stepNext === 1 ? " next" : ""}`}>
                <button type="button" onClick={() => setDraw(true)} title="Turn on drawing, then drag on the map">
                  <span className="num">{steps.drew || sel ? <Tick /> : 1}</span>Draw a box
                </button>
              </li>
              <li className={`${steps.scanned ? "done" : ""}${stepNext === 2 ? " next" : ""}`}>
                <button type="button" disabled={!canScan} onClick={() => sel && runScan(sel.bbox)} title={scanTip}>
                  <span className="num">{steps.scanned ? <Tick /> : 2}</span>Scan
                </button>
              </li>
              <li className={`${steps.killed ? "done" : ""}${stepNext === 3 ? " next" : ""}`}>
                <button type="button" disabled={!scanRunning || !victim || cool > 0 || pending != null} onClick={killNow} title={victim ? `SIGKILL ${victim.id} while the scan runs` : "Start a scan first"}>
                  <span className="num">{steps.killed ? <Tick /> : 3}</span>
                  <span>
                    Kill a worker<span className="g-long"> while it scans</span>
                  </span>
                </button>
              </li>
              <li className="note">Same box again: served from the store</li>
              <li className="close">
                <button type="button" className="x" onClick={() => hideGuide(true)} aria-label="Hide the steps" title="Hide the steps">
                  <svg width="12" height="12" viewBox="0 0 16 16" aria-hidden>
                    <path d="M4 4l8 8M12 4l-8 8" fill="none" stroke="currentColor" strokeWidth="1.5" />
                  </svg>
                </button>
              </li>
            </ol>
          )}
          {(msg || (draw && zoom < 11.5)) && (
            <p className={`map-msg ${msg?.tone ?? "info"}`} role="status">
              {msg ? msg.text : "Zoom in to draw: pick a place above"}
            </p>
          )}
        </div>

        {draft && (
          <div className={`draft-tip${draft.snap.problem ? " bad" : ""}`} style={{ left: draft.x + 14, top: draft.y + 14 }} aria-hidden>
            {problemText(draft.snap)}
          </div>
        )}

        <Legend scan={scan} plotsOn={plotsOn} data={DATA} />

        <Panel
          open={panelOpen}
          setOpen={setPanelOpen}
          scan={scan}
          ver={ver}
          snap={snap}
          act={act}
          pending={pending}
          notice={notice}
          busy={busy}
          onRescan={() => scan && runScan(scan.bbox)}
          onLocate={locate}
          model={DATA.model}
          workerHex={WORKER_HEX}
        />
      </main>
      {popNode.current &&
        pop &&
        createPortal(
          pop.kind === "cell" && popCell && scan ? (
            <CellPop cell={popCell} scan={scan} workers={workers} onClose={() => setPop(null)} />
          ) : pop.kind === "plot" ? (
            <PlotPop plot={DATA.plots[pop.i]} onClose={() => setPop(null)} />
          ) : null,
          popNode.current,
        )}
    </div>
  );
}

function Tick() {
  return (
    <svg width="12" height="12" viewBox="0 0 16 16" aria-hidden>
      <path d="M3 8.5l3.2 3L13 4.5" fill="none" stroke="currentColor" strokeWidth="2" />
    </svg>
  );
}
