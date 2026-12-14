"use client";

import type { ReactNode } from "react";
import { WORKER_HEX } from "./layers";
import type { CellWire, PlotRow, Scan } from "./types";

const f1 = (v: number | null | undefined) => (v == null ? "n/a" : v.toLocaleString("en-US", { minimumFractionDigits: 1, maximumFractionDigits: 1 }));
const pct = (v: number | null | undefined) => (v == null ? "n/a" : `${v >= 0 ? "+" : ""}${Math.round(v * 100)}%`);

function Close({ onClose }: { onClose: () => void }) {
  return (
    <button type="button" className="pop-x" onClick={onClose} aria-label="Close" title="Close">
      <svg width="12" height="12" viewBox="0 0 16 16" aria-hidden>
        <path d="M4 4l8 8M12 4l-8 8" fill="none" stroke="currentColor" strokeWidth="1.5" />
      </svg>
    </button>
  );
}

function Row({ k, v, u }: { k: string; v: string; u?: string }) {
  return (
    <>
      <dt>{k}</dt>
      <dd>
        {v}
        {u ? <small>{u}</small> : null}
      </dd>
    </>
  );
}

const wIndex = (workers: string[], w: string | null) => {
  if (!w) return -1;
  const i = workers.indexOf(w);
  if (i >= 0) return i;
  const m = /^w(\d+)$/.exec(w);
  return m ? Number(m[1]) : -1;
};

export function CellPop({ cell, scan, workers, onClose }: { cell: CellWire; scan: Scan; workers: string[]; onClose: () => void }) {
  const key = scan.byId.get(cell.block);
  const b = key ? scan.blocks.get(key) : undefined;
  const v = cell.v;
  const wi = wIndex(workers, b?.worker ?? null);
  let how: ReactNode = "pending";
  if (b?.status === "store") how = "from store (computed once)";
  else if (b?.status === "done") how = b.worker === "reconcile" ? "recovered from the log" : `computed by ${b.worker} in ${b.exec_s != null ? b.exec_s.toFixed(1) : "?"} s`;
  else if (b?.status === "leased") how = `leased by ${b.worker}`;
  else if (b?.status === "failed") how = "failed";
  return (
    <div className="pop">
      <div className="pop-h">
        <span className="mono">{cell.id}</span>
        <Close onClose={onClose} />
      </div>
      {v ? (
        <dl className="pop-kv">
          <Row k="Estimate AGB" v={f1(v.estimate_agb_Mg_ha)} u="Mg/ha" />
          <Row k="Carbon" v={f1(v.estimate_tC_ha)} u="tC/ha" />
          <Row k="Credit" v={f1(v.credit_tCO2e_ha)} u="tCO2e/ha" />
          <Row k="Canopy height" v={f1(v.canopy_height_m)} u="m" />
          <Row k="GEDI AGBD" v={f1(v.gedi_agbd)} u="Mg/ha" />
          {v.features_missing ? <Row k="Features missing" v={String(v.features_missing)} /> : null}
        </dl>
      ) : (
        <div className="pop-sk">
          <span className="sk" />
          <span className="sk" />
          <span className="sk" />
        </div>
      )}
      <div className={`pop-how ${b?.status ?? ""}`}>
        {wi >= 0 && (b?.status === "done" || b?.status === "leased") ? <i style={{ background: WORKER_HEX[wi % 4] }} aria-hidden /> : null}
        {b?.status === "store" ? <i className="mark" aria-hidden /> : null}
        <span>{how}</span>
        {b && b.relet.length ? <span className="relet">re-issued</span> : null}
      </div>
    </div>
  );
}

const NAMES: Record<PlotRow["d"], string> = { HCSA: "HCSA Indonesia", "GEO-TREES": "GEO-TREES", Labriere: "Labriere 2018", Danum: "Danum, held out" };

export function PlotPop({ plot, onClose }: { plot: PlotRow; onClose: () => void }) {
  return (
    <div className="pop">
      <div className="pop-h">
        <span className="mono">{plot.id}</span>
        <Close onClose={onClose} />
      </div>
      <div className="pop-sub">
        {NAMES[plot.d]} <span className="mono">{plot.r}</span>
        {plot.ha != null ? <span className="mono"> {plot.ha} ha</span> : null}
      </div>
      <dl className="pop-kv">
        <Row k="Field AGB" v={f1(plot.f)} u="Mg/ha" />
        <Row k="Map, blind" v={f1(plot.p)} u="Mg/ha" />
        <Row k="Error" v={pct(plot.e)} />
        {plot.est != null ? <Row k="Estimate" v={f1(plot.est)} u="Mg/ha" /> : null}
        {plot.ee != null ? <Row k="Estimate error" v={pct(plot.ee)} /> : null}
        {plot.cr != null ? <Row k="Credit" v={f1(plot.cr)} u="Mg/ha" /> : null}
      </dl>
    </div>
  );
}
