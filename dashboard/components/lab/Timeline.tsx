"use client";

import { useEffect, useRef, useState } from "react";
import type { JobView, KillRecord } from "./types";

function useWidth(initial = 640) {
  const ref = useRef<HTMLDivElement>(null);
  const [w, setW] = useState(initial);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const ro = new ResizeObserver((entries) => setW(Math.max(260, Math.floor(entries[0]?.contentRect.width ?? initial))));
    ro.observe(el);
    return () => ro.disconnect();
  }, [initial]);
  return [ref, w] as const;
}

function step(span: number) {
  const raw = span / 6;
  const mag = Math.pow(10, Math.floor(Math.log10(raw)));
  const n = raw / mag;
  return (n >= 5 ? 10 : n >= 2 ? 5 : n >= 1 ? 2 : 1) * mag;
}

type Mark = { t: number; color: string; label: string; dash?: boolean };

/** Progress of the job over time with every kill, its detection, the re-leasing and the completion marked on it. */
export function Timeline({ job, bound }: { job: JobView; bound: { lo: number; hi: number } }) {
  const [ref, width] = useWidth();
  const height = 210;
  const m = { l: 40, r: 14, t: 18, b: 34 };
  const pw = width - m.l - m.r;
  const ph = height - m.t - m.b;
  const end = job.state === "finished" ? job.makespan_s ?? job.elapsed_s : job.elapsed_s;
  const span = Math.max(10, end * (job.state === "running" ? 1.1 : 1.0));
  const X = (t: number) => m.l + (Math.max(0, Math.min(span, t)) / span) * pw;
  const Y = (d: number) => m.t + ph - (d / Math.max(1, job.n_tasks)) * ph;
  const pts = job.series.length ? job.series : [[0, 0] as [number, number]];
  const line = pts.map(([t, d], i) => `${i ? "L" : "M"}${X(t).toFixed(1)},${Y(d).toFixed(1)}`).join("");
  const area = `${line}L${X(pts[pts.length - 1][0]).toFixed(1)},${Y(0)}L${X(0)},${Y(0)}Z`;

  const kills = job.kills ?? [];
  const bands: { a: number; b: number; color: string; label: string }[] = [];
  const marks: Mark[] = [];
  for (const k of kills) {
    const t0 = k.t_kill - job.created_at;
    if (k.target === "coordinator") {
      if (k.downtime_s != null) bands.push({ a: t0, b: t0 + k.downtime_s, color: "var(--critical)", label: "coordinator down" });
      marks.push({ t: t0, color: "var(--critical)", label: "coordinator killed" });
      if (k.downtime_s != null) marks.push({ t: t0 + k.downtime_s, color: "var(--good)", label: "WAL replayed, ready" });
    } else {
      if (k.detect_s != null) bands.push({ a: t0, b: t0 + k.detect_s, color: "var(--warning)", label: `${k.target} silent` });
      marks.push({ t: t0, color: "var(--critical)", label: `${k.target} killed` });
      if (k.declared_dead_s != null) marks.push({ t: t0 + k.declared_dead_s, color: "var(--warning)", label: `${k.target} declared dead` });
      if (k.first_relet_s != null) marks.push({ t: t0 + k.first_relet_s, color: "var(--series-1)", label: "lease re-issued", dash: true });
    }
  }
  if (job.state === "finished" && job.makespan_s != null) marks.push({ t: job.makespan_s, color: "var(--good)", label: "job done" });
  const st = step(span);
  const ticks: number[] = [];
  for (let v = 0; v <= span + 1e-9; v += st) ticks.push(+v.toFixed(6));

  return (
    <div>
      <div className="chart" ref={ref}>
        <svg width={width} height={height} role="img" aria-label={`Tasks done over time for ${job.id}, with kills and detections marked`}>
          <text x={0} y={11} fontSize={11} fill="var(--text-muted)">
            tasks done
          </text>
          {[0, 0.5, 1].map((f) => (
            <g key={f}>
              <line x1={m.l} x2={width - m.r} y1={Y(f * job.n_tasks)} y2={Y(f * job.n_tasks)} stroke="var(--grid)" />
              <text x={m.l - 6} y={Y(f * job.n_tasks) + 4} fontSize={11} fill="var(--axis-text)" textAnchor="end">
                {Math.round(f * job.n_tasks)}
              </text>
            </g>
          ))}
          {bands.map((b, i) => (
            <rect key={`b${i}`} x={X(b.a)} y={m.t} width={Math.max(1, X(b.b) - X(b.a))} height={ph} fill={b.color} opacity={0.14}>
              <title>{b.label}</title>
            </rect>
          ))}
          <path d={area} fill="var(--series-1)" opacity={0.1} />
          <path d={line} fill="none" stroke="var(--series-1)" strokeWidth={2} strokeLinejoin="round" />
          {marks.map((mk, i) => (
            <g key={`m${i}`}>
              <line x1={X(mk.t)} x2={X(mk.t)} y1={m.t} y2={m.t + ph} stroke={mk.color} strokeWidth={2} strokeDasharray={mk.dash ? "4 3" : undefined} />
              <circle cx={X(mk.t)} cy={m.t - 6} r={4} fill={mk.color}>
                <title>{`${mk.label} at ${mk.t.toFixed(2)} s`}</title>
              </circle>
            </g>
          ))}
          {ticks.map((t) => (
            <text key={t} x={X(t)} y={height - 16} fontSize={11} fill="var(--axis-text)" textAnchor="middle">
              {t}
            </text>
          ))}
          <text x={width - m.r} y={height - 2} fontSize={11} fill="var(--text-muted)" textAnchor="end">
            seconds since the job started
          </text>
        </svg>
      </div>
      <div className="legend">
        <span><i style={{ background: "var(--critical)" }} />kill (SIGKILL)</span>
        <span><i style={{ background: "var(--warning)" }} />declared dead (shaded: silence before detection)</span>
        <span><i style={{ background: "var(--series-1)" }} />first lease re-issued</span>
        <span><i style={{ background: "var(--good)" }} />recovered / done</span>
      </div>
      {kills.length > 0 && (
        <ol className="kill-list">
          {kills.map((k, i) => (
            <KillLine key={i} k={k} created={job.created_at} bound={bound} />
          ))}
        </ol>
      )}
    </div>
  );
}

function KillLine({ k, created, bound }: { k: KillRecord; created: number; bound: { lo: number; hi: number } }) {
  const at = (k.t_kill - created).toFixed(1);
  if (k.target === "coordinator") {
    return (
      <li>
        <b>Coordinator</b> killed at {at} s.{" "}
        {k.downtime_s != null ? (
          <>
            Back after <b>{k.downtime_s.toFixed(2)} s</b>: replayed <b>{k.replayed_records}</b> write-ahead log records in{" "}
            {((k.replay_s ?? 0) * 1000).toFixed(1)} ms
            {k.first_done_after_restart_s != null && <>; first result stored {k.first_done_after_restart_s.toFixed(2)} s after the kill</>}.
          </>
        ) : (
          "Waiting for it to come back..."
        )}
      </li>
    );
  }
  const inside = k.detect_s != null && k.detect_s >= bound.lo - 0.05 && k.detect_s <= bound.hi + 0.05;
  return (
    <li>
      <b>{k.target}</b> killed at {at} s.{" "}
      {k.detect_s != null ? (
        <>
          Declared dead after <b>{k.detect_s.toFixed(2)} s</b> ({inside ? "inside" : "outside"} the bound {bound.lo.toFixed(1)} to {bound.hi.toFixed(1)} s)
          {k.first_relet_s != null && (
            <>
              ; its lease re-issued after <b>{k.first_relet_s.toFixed(2)} s</b>
            </>
          )}
          ; {k.orphaned_leases ?? 0} lease(s) voided and {k.orphaned_queued_moved ?? 0} queued task(s) re-placed on the survivors.
        </>
      ) : (
        "Not detected yet: the coordinator is still waiting for its heartbeat."
      )}
    </li>
  );
}
