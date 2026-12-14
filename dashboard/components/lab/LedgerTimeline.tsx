"use client";

import { useEffect, useRef, useState } from "react";
import type { LedgerPoint } from "./useLab";
import type { LabEvent } from "./types";

const WINDOW_S = 180;
const DASH = [undefined, "5 3", "1.5 3"];
const SHADE = ["var(--text)", "var(--text-2)", "var(--text-3)"];

function useSize() {
  const ref = useRef<HTMLDivElement>(null);
  const [s, setS] = useState({ w: 400, h: 100 });
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const ro = new ResizeObserver((e) => {
      const r = e[0]?.contentRect;
      if (r) setS({ w: Math.max(200, Math.floor(r.width)), h: Math.max(60, Math.floor(r.height)) });
    });
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  return [ref, s] as const;
}

/** Each replica's commit index over the last three minutes, the leader along the top, and kills, elections,
 *  tampering and audits marked. A killed replica's line stops; when it returns it catches up in one step. */
export function LedgerTimeline({ hist, log, ids }: { hist: LedgerPoint[]; log: LabEvent[]; ids: string[] }) {
  const [ref, { w: width, h: height }] = useSize();
  const m = { l: 40, r: 8, t: 10, b: 16 };
  const pw = width - m.l - m.r;
  const ph = height - m.t - m.b;
  const last = hist.length ? hist[hist.length - 1].t : 0;
  const t0 = Math.max(hist.length ? hist[0].t : last, last - WINDOW_S);
  const span = Math.max(30, last - t0);
  const pts = hist.filter((p) => p.t >= t0);
  const vals = pts.flatMap((p) => p.c.filter((x): x is number => x != null));
  let lo = vals.length ? Math.min(...vals) : 0;
  let hi = vals.length ? Math.max(...vals) : 1;
  if (hi - lo < 4) {
    hi = lo + 4;
    lo = Math.max(0, lo - 0);
  }
  const X = (t: number) => m.l + ((t - (last - span)) / span) * pw;
  const Y = (v: number) => m.t + 4 + (ph - 4) - ((v - lo) / (hi - lo)) * (ph - 4);

  const paths = ids.map((_, i) => {
    let d = "";
    let pen = false;
    for (const p of pts) {
      const v = p.c[i];
      if (v == null) {
        pen = false;
        continue;
      }
      d += `${pen ? "L" : "M"}${X(p.t).toFixed(1)},${Y(v).toFixed(1)}`;
      pen = true;
    }
    return d;
  });

  // leader strip: one blue run per leadership period, red where there is none
  const runs: { a: number; b: number; lead: number }[] = [];
  for (const p of pts) {
    const r = runs[runs.length - 1];
    if (r && r.lead === p.lead) r.b = p.t;
    else {
      if (r) r.b = p.t;
      runs.push({ a: p.t, b: p.t, lead: p.lead });
    }
  }

  const marks: { t: number; color: string; dash?: string; label: string }[] = [];
  for (const e of log) {
    if (e.t < last - span) break;
    const x = e as Record<string, unknown>;
    if (e.type === "ledger_node_killed") marks.push({ t: e.t, color: "var(--bad)", dash: "3 2", label: `${x.node} killed` });
    else if (e.type === "ledger_new_leader") marks.push({ t: e.t, color: "var(--info)", label: `${x.new} elected in ${Number(x.ms).toFixed(0)} ms` });
    else if (e.type === "ledger_tampered") marks.push({ t: e.t, color: "var(--bad)", label: `${x.node} entry ${x.index} edited` });
    else if (e.type === "ledger_audit") marks.push({ t: e.t, color: x.ok ? "var(--ok)" : "var(--bad)", dash: "1.5 2", label: x.ok ? "audit ok" : "audit flagged" });
  }

  return (
    <div className="ledger-tl">
      <div className="tl-head">
        <span className="lbl">Commit index</span>
        <span className="ltl-legend">
          {ids.map((id, i) => (
            <span key={id}>
              <i style={{ borderTopStyle: i === 0 ? "solid" : i === 1 ? "dashed" : "dotted", borderTopColor: SHADE[i] }} />
              {id}
            </span>
          ))}
          <span>
            <i style={{ borderTopColor: "var(--info)", borderTopWidth: 4 }} />
            leader
          </span>
        </span>
      </div>
      <div className="tl" ref={ref}>
        <svg width={width} height={height} role="img" aria-label="Commit index of each replica over the last three minutes">
          {[lo, hi].map((v) => (
            <g key={v}>
              <line x1={m.l} x2={width - m.r} y1={Y(v)} y2={Y(v)} stroke="var(--hair)" />
              <text x={m.l - 6} y={Y(v) + 4} fontSize={11} fill="var(--text-3)" textAnchor="end">
                {v}
              </text>
            </g>
          ))}
          {runs.map((r, i) => (
            <rect key={`r${i}`} x={X(r.a)} y={m.t - 6} width={Math.max(1, X(r.b) - X(r.a))} height={3} fill={r.lead >= 0 ? "var(--info)" : "var(--bad)"}>
              <title>{r.lead >= 0 ? `leader ${ids[r.lead]}` : "no leader"}</title>
            </rect>
          ))}
          {marks.map((mk, i) => (
            <line key={`m${i}`} x1={X(mk.t)} x2={X(mk.t)} y1={m.t} y2={m.t + ph} stroke={mk.color} strokeWidth={1.5} strokeDasharray={mk.dash}>
              <title>{mk.label}</title>
            </line>
          ))}
          {paths.map((d, i) => (
            <path key={ids[i]} d={d} fill="none" stroke={SHADE[i]} strokeWidth={1.75} strokeDasharray={DASH[i]} strokeLinejoin="round" />
          ))}
          <text x={m.l} y={height - 3} fontSize={11} fill="var(--text-3)">
            {`-${Math.round(span)} s`}
          </text>
          <text x={width - m.r} y={height - 3} fontSize={11} fill="var(--text-3)" textAnchor="end">
            now
          </text>
        </svg>
      </div>
    </div>
  );
}
