"use client";

import { useEffect, useState } from "react";
import { CourseTag } from "@/components/CourseTag";
import { Details } from "@/components/Details";
import type { Snapshot, WorkerView } from "@/components/lab/types";
import type { Notice } from "./useScan";
import type { PlotsFile, Scan } from "./types";

const CO2 = 44 / 12;

const n0 = (v: number) => Math.round(v).toLocaleString("en-US");
const n1 = (v: number) => v.toLocaleString("en-US", { minimumFractionDigits: 1, maximumFractionDigits: 1 });

type Totals = { valued: number; tc: number; credit: number; mean: number | null; done: number; store: number; leased: number; blocks: number };

export function totals(scan: Scan | null): Totals {
  const t: Totals = { valued: 0, tc: 0, credit: 0, mean: null, done: 0, store: 0, leased: 0, blocks: 0 };
  if (!scan) return t;
  for (const c of scan.cells) {
    if (c.v && c.v.estimate_tC_ha != null) {
      t.valued += 1;
      t.tc += c.v.estimate_tC_ha; // one cell = 1 ha
      t.credit += c.v.credit_tCO2e_ha ?? 0;
    }
  }
  t.mean = t.valued ? t.tc / t.valued : null;
  for (const b of scan.blocks.values()) {
    t.blocks += 1;
    if (b.status === "done") t.done += 1;
    else if (b.status === "store") t.store += 1;
    else if (b.status === "leased") t.leased += 1;
  }
  return t;
}

function wState(w: WorkerView): { cls: string; label: string } {
  if (w.process_alive && w.coordinator_alive) return w.leases > 0 ? { cls: "ok", label: "busy" } : { cls: "idle", label: "idle" };
  if (!w.process_alive && w.coordinator_alive) return { cls: "warn", label: "killed" };
  if (!w.process_alive) return { cls: "bad", label: "dead" };
  return { cls: "plain", label: "starting" };
}

function Kpi({ k, u, v, sub, tip, sk }: { k: string; u?: string; v: string | null; sub?: string; tip?: string; sk?: boolean }) {
  return (
    <div className="mkp" title={tip}>
      <span className="lbl">
        {k}
        {u ? <i className="u">{u}</i> : null}
      </span>
      {sk ? <span className="sk mkp-sk" /> : <b className={`mono${v == null ? " na" : ""}`}>{v ?? "n/a"}</b>}
      {!sk ? <small className="mono">{v != null && sub ? sub : " "}</small> : null}
    </div>
  );
}

export function Panel({
  open,
  setOpen,
  scan,
  ver,
  snap,
  act,
  pending,
  notice,
  busy,
  onRescan,
  onLocate,
  model,
  workerHex,
}: {
  open: boolean;
  setOpen: (o: boolean) => void;
  scan: Scan | null;
  ver: number;
  snap: Snapshot | null;
  act: (key: string, path: string) => Promise<unknown>;
  pending: string | null;
  notice: Notice | null;
  busy: boolean;
  onRescan: () => void;
  onLocate: () => void;
  model: PlotsFile["model"];
  workerHex: string[];
}) {
  const running = scan?.state === "running";
  const [, tick] = useState(0);
  useEffect(() => {
    if (!running) return;
    const t = setInterval(() => tick((x) => x + 1), 250);
    return () => clearInterval(t);
  }, [running]);
  void ver;
  const t = totals(scan);
  const c = snap?.cluster ?? null;
  const cool = snap?.guards.destructive_cooldown_s ?? 0;
  // while running: the server's elapsed time plus the local time since it arrived (no clock comparison)
  const elapsed = !scan ? null : running ? scan.elapsed + Math.max(0, Date.now() - scan.elapsedAt) / 1000 : scan.makespan ?? scan.elapsed;
  const finished = scan?.state === "finished";
  const pct = scan && t.blocks ? (100 * (t.done + t.store)) / t.blocks : 0;
  const loading = !!scan && !scan.loaded && t.valued === 0;
  const alive = c?.workers.filter((w) => w.process_alive).length ?? 0;
  const reissued = scan?.counters.reissued_leases ?? 0;
  const dup = scan?.counters.duplicate_uploads ?? 0;
  const conflicts = scan?.counters.duplicate_conflicts ?? 0;
  const status = statusLine(scan, notice, t);
  const kill = scan?.kills[scan.kills.length - 1];

  return (
    <aside className={`panel${open ? " open" : ""}`} aria-label="Scan">
      <div className="p-head">
        <button type="button" className="p-toggle" onClick={() => setOpen(!open)} aria-expanded={open} aria-label={open ? "Collapse the panel" : "Open the panel"} title={open ? "Collapse" : "Open"}>
          <svg width="14" height="14" viewBox="0 0 16 16" aria-hidden className="p-chev">
            <path d="M6 3.5L10.5 8 6 12.5" fill="none" stroke="currentColor" strokeWidth="1.5" />
          </svg>
        </button>
        <span className="lbl p-title">Scan</span>
        {scan ? (
          <button type="button" className="p-job mono" onClick={onLocate} title="Zoom to this scan">
            {scan.job}
            <svg width="12" height="12" viewBox="0 0 16 16" aria-hidden>
              <circle cx="8" cy="8" r="4.5" fill="none" stroke="currentColor" strokeWidth="1.25" />
              <path d="M8 1v3M8 12v3M1 8h3M12 8h3" stroke="currentColor" strokeWidth="1.25" />
            </svg>
          </button>
        ) : (
          <span className="p-job muted">no scan yet</span>
        )}
        <span className="p-mini mono" aria-hidden>
          {scan ? `${Math.round(pct)}%` : ""}
        </span>
      </div>
      <div className="pbar p-bar" aria-hidden>
        <div style={{ width: `${pct}%` }} className={finished ? "fin" : ""} />
      </div>

      <section className="p-sec">
        <div className="p-sec-h">
          <span className="lbl">Carbon</span>
          <CourseTag course="rm" />
        </div>
        <div className="mkpis">
          <Kpi k="Area" u="ha" v={scan ? n1(scan.area) : null} />
          <Kpi k="Cells" v={scan ? `${t.valued}/${scan.nCells}` : null} sub={scan ? `${scan.nx} x ${scan.ny} of 1 ha` : undefined} />
          <Kpi k="Elapsed" u="s" v={elapsed != null ? elapsed.toFixed(1) : null} />
          <Kpi k="Carbon" u="tC" v={t.valued ? n0(t.tc) : null} sub={`${n0(t.tc * CO2)} tCO2e`} sk={loading} tip="Estimate summed over the cells, 1 ha each" />
          <Kpi k="Credit" u="tCO2e" v={t.valued ? n0(t.credit) : null} sub="10% risk" sk={loading} tip="Conformal credit: at most 10% over-crediting risk (delta 0.1)" />
          <Kpi k="Mean" u="tC/ha" v={t.mean != null ? n1(t.mean) : null} sk={loading} />
        </div>
      </section>

      <section className="p-sec">
        <div className="p-sec-h">
          <span className="lbl">Workers</span>
          <CourseTag course="ds" />
        </div>
        <div className="wchips">
          {c
            ? c.workers.map((w, i) => {
                const s = wState(w);
                const mine = scan ? [...scan.blocks.values()].filter((b) => b.worker === w.id && b.status === "done").length : 0;
                return (
                  <div key={w.id} className={`wchip ${s.cls}`} title={w.heal_in_s != null ? `${w.id} restarts by itself in ${Math.ceil(w.heal_in_s)} s` : undefined}>
                    <i className="sw" style={{ background: workerHex[i % 4] }} aria-hidden />
                    <b className="mono">{w.id}</b>
                    <span className="ws">{s.label}</span>
                    <span className="wn mono" title="Blocks this worker computed in this scan">
                      {mine}
                    </span>
                    <span className="wb">
                      <button type="button" className="ibtn bad" aria-label={`Kill ${w.id} (SIGKILL)`} title={`Kill ${w.id} (SIGKILL)`} disabled={!w.process_alive || alive <= 1 || cool > 0 || pending != null} onClick={() => act(`cluster:kill:${w.id}`, `/cluster/workers/${w.id}/kill`)}>
                        <svg width="12" height="12" viewBox="0 0 16 16" aria-hidden fill="none" stroke="currentColor" strokeWidth="1.5">
                          <path d="M4 4l8 8M12 4l-8 8" />
                        </svg>
                      </button>
                      <button type="button" className="ibtn" aria-label={w.process_alive ? `Restart ${w.id}` : `Start ${w.id}`} title={w.process_alive ? `Restart ${w.id}` : `Start ${w.id}`} disabled={cool > 0 || pending != null} onClick={() => act(`cluster:restart:${w.id}`, `/cluster/workers/${w.id}/restart`)}>
                        {w.process_alive ? (
                          <svg width="12" height="12" viewBox="0 0 16 16" aria-hidden fill="none" stroke="currentColor" strokeWidth="1.5">
                            <path d="M12.5 8a4.5 4.5 0 1 1-1.3-3.2" />
                            <path d="M12 2.5v2.8H9.2" />
                          </svg>
                        ) : (
                          <svg width="12" height="12" viewBox="0 0 16 16" aria-hidden fill="currentColor">
                            <path d="M5 3.5v9l7-4.5z" />
                          </svg>
                        )}
                      </button>
                    </span>
                  </div>
                );
              })
            : [0, 1, 2, 3].map((i) => <div key={i} className="wchip sk" />)}
        </div>
        <div className="counters">
          <span title="Leases handed out again after an expiry or a worker death">
            Re-issued <b className={`mono${reissued ? " warn" : ""}`}>{scan ? reissued : "n/a"}</b>
          </span>
          <span title="Late uploads of a stored block, compared digest to digest; conflicts must stay 0">
            Dup/conflict{" "}
            <b className={`mono${conflicts ? " bad" : ""}`}>
              {scan ? `${dup}/${conflicts}` : "n/a"}
            </b>
          </span>
          <span title="Blocks served from the content-addressed result store, not computed">
            From store <b className="mono">{scan ? `${t.store}/${t.blocks}` : "n/a"}</b>
          </span>
          {kill && kill.detect_s != null ? (
            <span title={`${kill.target} was killed during this scan: the coordinator declared it dead, then leased its block to another worker`}>
              {kill.target} dead <b className="mono warn">{kill.detect_s.toFixed(2)} s</b>
              {kill.first_relet_s != null ? (
                <>
                  , re-leased <b className="mono warn">{kill.first_relet_s.toFixed(2)} s</b>
                </>
              ) : null}
            </span>
          ) : null}
        </div>
      </section>

      <p className={`sline ${status.tone}`} role="status">
        {status.text}
      </p>

      <div className="p-actions">
        <button type="button" className="btn ghost" disabled={!scan || busy || pending != null} onClick={onRescan} title={scan ? "Scan the same box again: it comes from the store" : "No scan yet"}>
          Scan again
        </button>
      </div>

      <Details>
        <p>
          Frozen method of the paper (Section IV-D), per 1 ha cell (a circle of radius 56.42 m at the centre of a 0.0009 degree cell): a LightGBM map on
          AlphaEarth embeddings, canopy height and GEDI ({model.n_features} features, {model.n_train} training plots).
        </p>
        <p>
          Estimate = map x e<sup>-mu</sup>, mu = {model.mu} (Indo-Malayan realm bias). Credit = map x e<sup>-q</sup>, q = {model.q} (conformal, delta 0.1: at
          most 10% over-crediting risk). Carbon = AGB x {model.carbon_fraction}; CO2e = C x 44/12.
        </p>
        <p>
          Blind per-plot error: about 21% on 1 ha plots outside Indonesia, about 100% on 0.05 ha Indonesian plots. Totals over many cells are more reliable than a
          single cell. Not a certified credit.
        </p>
        <p>
          Inputs read in Earth Engine: Google Satellite Embedding V1 (2024), Meta/WRI 1 m canopy height, ETH 10 m canopy height 2020, GEDI L4A and L2A (2019-04 to
          2023-03), GEDI L4B.
        </p>
        <p>
          One task = one block of 2 x 2 cells, leased to a worker (3 s lease, 1 s heartbeats). Results are content-addressed, so the same box is served from the
          store; at most 400 new cells an hour for everybody.
        </p>
      </Details>
    </aside>
  );
}

function statusLine(scan: Scan | null, notice: Notice | null, t: Totals): { text: string; tone: string } {
  if (notice && Date.now() - notice.at < 4000) return { text: notice.text, tone: notice.ok ? "ok" : "bad" };
  if (!scan) return { text: "Draw a box, then scan", tone: "plain" };
  if (scan.state === "dropped") return { text: "dropped with a fresh coordinator generation", tone: "warn" };
  if (scan.state === "finished") {
    if (t.store === t.blocks) return { text: `all ${t.blocks} blocks from the store, 0 computed`, tone: "ok" };
    const re = scan.counters.reissued_leases ?? 0;
    return { text: `done in ${(scan.makespan ?? scan.elapsed).toFixed(1)} s${re ? `, ${re} re-issued` : ""}${t.store ? `, ${t.store} from store` : ""}`, tone: "ok" };
  }
  const k = scan.kills[scan.kills.length - 1];
  if (k && k.detect_s != null)
    return {
      text: `${k.target} declared dead in ${k.detect_s.toFixed(2)} s${k.first_relet_s != null ? `, re-leased in ${k.first_relet_s.toFixed(2)} s` : ""}`,
      tone: "warn",
    };
  return { text: `${t.leased} leased, ${t.done + t.store} of ${t.blocks} blocks stored`, tone: "info" };
}
