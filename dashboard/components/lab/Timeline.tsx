"use client";

import { useEffect, useRef, useState } from "react";
import type { JobView } from "./types";

function useSize() {
  const ref = useRef<HTMLDivElement>(null);
  const [s, setS] = useState({ w: 600, h: 120 });
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const ro = new ResizeObserver((e) => {
      const r = e[0]?.contentRect;
      if (r) setS({ w: Math.max(240, Math.floor(r.width)), h: Math.max(80, Math.floor(r.height)) });
    });
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  return [ref, s] as const;
}

function step(span: number) {
  const raw = span / 6;
  const mag = Math.pow(10, Math.floor(Math.log10(raw)));
  const n = raw / mag;
  return (n >= 5 ? 10 : n >= 2 ? 5 : n >= 1 ? 2 : 1) * mag;
}

type Mark = { t: number; color: string; label: string; dash?: string; w?: number };

/** Tasks done over time, with every kill, its detection, the first re-lease and the end of the job marked. */
export function Timeline({ job }: { job: JobView | null }) {
  const [ref, { w: width, h: height }] = useSize();
  const m = { l: 32, r: 8, t: 6, b: 18 };
  const pw = width - m.l - m.r;
  const ph = height - m.t - m.b;
  if (!job) {
    return (
      <div className="tl" ref={ref}>
        <svg width={width} height={height} aria-hidden>
          <line x1={m.l} x2={width - m.r} y1={m.t + ph} y2={m.t + ph} stroke="var(--hair-strong)" />
          <line x1={m.l} x2={m.l} y1={m.t} y2={m.t + ph} stroke="var(--hair)" />
        </svg>
      </div>
    );
  }
  const end = job.state === "finished" ? job.makespan_s ?? job.elapsed_s : job.elapsed_s;
  const span = Math.max(10, end * (job.state === "running" ? 1.08 : 1.0));
  const X = (t: number) => m.l + (Math.max(0, Math.min(span, t)) / span) * pw;
  const Y = (d: number) => m.t + ph - (d / Math.max(1, job.n_tasks)) * ph;
  const pts = job.series.length ? job.series : [[0, 0] as [number, number]];
  const line = pts.map(([t, d], i) => `${i ? "L" : "M"}${X(t).toFixed(1)},${Y(d).toFixed(1)}`).join("");
  const area = `${line}L${X(pts[pts.length - 1][0]).toFixed(1)},${Y(0)}L${X(0)},${Y(0)}Z`;

  const bands: { a: number; b: number; color: string; label: string }[] = [];
  const marks: Mark[] = [];
  for (const k of job.kills ?? []) {
    const t0 = k.t_kill - job.created_at;
    if (k.target === "coordinator") {
      if (k.downtime_s != null) bands.push({ a: t0, b: t0 + k.downtime_s, color: "var(--bad)", label: `coordinator down ${k.downtime_s.toFixed(2)} s` });
      marks.push({ t: t0, color: "var(--bad)", label: "coordinator killed", dash: "3 2" });
      if (k.downtime_s != null) marks.push({ t: t0 + k.downtime_s, color: "var(--ok)", label: "coordinator back, WAL replayed" });
    } else {
      if (k.detect_s != null) bands.push({ a: t0, b: t0 + k.detect_s, color: "var(--warn)", label: `${k.target} silent ${k.detect_s.toFixed(2)} s` });
      marks.push({ t: t0, color: "var(--bad)", label: `${k.target} killed`, dash: "3 2" });
      if (k.declared_dead_s != null) marks.push({ t: t0 + k.declared_dead_s, color: "var(--bad)", label: `${k.target} declared dead after ${k.declared_dead_s.toFixed(2)} s`, w: 2 });
      if (k.first_relet_s != null) marks.push({ t: t0 + k.first_relet_s, color: "var(--warn)", label: `first re-lease after ${k.first_relet_s.toFixed(2)} s`, w: 2 });
    }
  }
  if (job.state === "finished" && job.makespan_s != null) marks.push({ t: job.makespan_s, color: "var(--ok)", label: `done in ${job.makespan_s.toFixed(1)} s` });
  const st = step(span);
  const ticks: number[] = [];
  for (let v = 0; v <= span + 1e-9; v += st) ticks.push(+v.toFixed(6));

  return (
    <div className="tl" ref={ref}>
      <svg width={width} height={height} role="img" aria-label={`Tasks done over time for ${job.id}, kills and detections marked`}>
        {[0, 0.5, 1].map((f) => (
          <g key={f}>
            <line x1={m.l} x2={width - m.r} y1={Y(f * job.n_tasks)} y2={Y(f * job.n_tasks)} stroke={f === 0 ? "var(--hair-strong)" : "var(--hair)"} />
            <text x={m.l - 6} y={Y(f * job.n_tasks) + 4} fontSize={11} fill="var(--text-3)" textAnchor="end">
              {Math.round(f * job.n_tasks)}
            </text>
          </g>
        ))}
        {bands.map((b, i) => (
          <rect key={`b${i}`} x={X(b.a)} y={m.t} width={Math.max(1, X(b.b) - X(b.a))} height={ph} fill={b.color} opacity={0.16}>
            <title>{b.label}</title>
          </rect>
        ))}
        <path d={area} fill="var(--text)" opacity={0.07} />
        <path d={line} fill="none" stroke="var(--text)" strokeWidth={1.5} strokeLinejoin="round" />
        {marks.map((mk, i) => (
          <line key={`m${i}`} x1={X(mk.t)} x2={X(mk.t)} y1={m.t} y2={m.t + ph} stroke={mk.color} strokeWidth={mk.w ?? 1.5} strokeDasharray={mk.dash}>
            <title>{`${mk.label} (t = ${mk.t.toFixed(2)} s)`}</title>
          </line>
        ))}
        {ticks.map((t, i) => (
          <text key={t} x={X(t)} y={height - 4} fontSize={11} fill="var(--text-3)" textAnchor={i === 0 ? "start" : "middle"}>
            {i === ticks.length - 1 ? `${t} s` : t}
          </text>
        ))}
      </svg>
    </div>
  );
}
