"use client";

import type { ReactNode } from "react";
import { ColumnChart, HBarChart, LineChart } from "./charts";
import { TableView, type Col } from "./ui";
import { CourseTag } from "./CourseTag";
import { Chevron, Details } from "./Details";

/* Shapes written by scripts/export_systems.py. Every experiment may be null (file not there yet) or {error}. */
type MS = { mean: number | null; sd: number | null; n: number; min?: number; max?: number };
type Stat = { n?: number; mean?: number; sd?: number; p50?: number; p95?: number; max?: number } | null;
type GridRow = {
  policy: string;
  workers: number;
  trials: number;
  makespan_s: MS;
  throughput: MS;
  lambda_busy: MS;
  scene_hit_rate: MS;
  steal_events: MS;
  stolen_tasks: MS;
  makespan_over_lower_bound: MS;
  failed: MS;
};
type E2Row = {
  policy: string;
  scenario: string;
  ttl: number | null;
  fsync: string;
  trials: number;
  kills: number;
  makespan_s: MS;
  extra_makespan_pct: MS;
  detect_s: MS;
  first_relet_s: MS;
  downtime_s: MS;
  replay_s: MS;
  replayed_records: MS;
  duplicate_executions: MS;
  duplicate_completions: MS;
  bit_identical: boolean | null;
  tasks_compared: number;
};
type E4Row = { policy: string; trials: number; n_tasks: number; makespan_s: MS; throughput: MS; lambda_busy: MS; done_pc: MS; done_laptop: MS; failed: MS; auth_enforced: boolean };
type L1Row = {
  nodes: number;
  clients: number;
  trials: number;
  requests_measured: number;
  failed_requests: number;
  trials_with_leader_change: number;
  throughput_ops_s_mean: number;
  throughput_ops_s_sd: number;
  latency_ms_mean: number;
  latency_ms_p50: number;
  latency_ms_p95: number;
  netem_delay_ms: number | null;
};
type L2Row = {
  run: string;
  nodes: number;
  trials: number;
  heartbeat_ms: number;
  election_min_ms: number;
  election_max_ms: number;
  time_to_leader_ms: Stat;
  time_to_commit_ms: Stat;
  commits_failed: number;
  term_gap_counts: Record<string, number>;
  inside_range: number;
  above_range: number;
  below_range: number;
};
type Maybe<T> = T | null | { error: string };

export type SystemsData = {
  generated_utc: string;
  files: string[];
  jobs: {
    calibration: Maybe<{
      n_tasks: number;
      workers: number;
      makespan_s: number;
      done: number;
      failed: number;
      scene_hit_rate: number;
      pooled: Record<string, number>;
      per_sensor: { sensor: string; n: number; mean_s: number; median_s: number; p90_s: number; max_s: number; median_warm_s: number; median_cold_s: number; n_warm: number; n_cold: number }[];
    }>;
    e1: Maybe<{ scale: number; n_tasks: number; rows: GridRow[]; paired_vs_affinity: { policy: string; workers: number; ratio: MS }[] }>;
    e2: Maybe<Record<string, { scale: number; kill_method: string; workers: number; rows: E2Row[] }>>;
    e3: Maybe<{ scale: number; n_tasks: number; rows: GridRow[]; scaling: { policy: string; workers: number; speedup: number; efficiency: number; karp_flatt: number | null }[] }>;
    e3_real: Maybe<{ n_tasks: number; rows: GridRow[] }>;
    e4: Maybe<Record<string, { scale: number; nodes: Record<string, unknown>; rows: E4Row[] }>>;
  };
  ledger: Maybe<{
    l1: Record<string, L1Row[]>;
    l2: L2Row[];
    l3: Record<string, { chaos_s: number; majority_down_s: number; clients: number; counts: Record<string, number | number[]>; ack_latency_ms: Stat; audit_ok: boolean; audit_findings: number; audit_entries: number; audit_offline_ok: boolean }>;
    l4: {
      A: { attack: string; trials: number; raft_noticed: number; commits_continued: number; attributed: number; signature_valid: string[]; audit_ms: Stat }[];
      B: { trials: number; attributed: number; period_s: number; detection_ms: Stat; single_audit_ms: Stat };
      C: Record<string, Record<string, unknown>> | null;
      C_trials: number;
      D: { log_entries: number; online_ms: number; online_sd: number; offline_ms: number; offline_sd: number }[];
    };
    l5: {
      run: string;
      latency: { leader: string; leader_on: string; clients: number; trials: number; trials_with_leader_change: number; throughput_ops_s_mean: number; throughput_ops_s_sd: number; latency_ms_mean: number; latency_ms_p50: number; latency_ms_p95: number }[];
      failover_trials: number;
      failover_leader_ms: Stat;
      failover_commit_ms: Stat;
      by_location: Record<string, Stat>;
      final_audit: { ok: boolean; entries_replayed: number; n_findings: number; duration_ms: number } | null;
    };
  }>;
};

function ok<T>(v: Maybe<T>): v is T {
  return v != null && !(typeof v === "object" && "error" in (v as object));
}

const pm = (d: MS | null | undefined, nd = 2) => (!d || d.mean == null ? "n/a" : `${d.mean.toFixed(nd)} ± ${(d.sd ?? 0).toFixed(nd)}`);
const st = (d: Stat, nd = 0) => (!d || d.mean == null ? "n/a" : `${d.mean.toFixed(nd)} ± ${(d.sd ?? 0).toFixed(nd)}`);
const POLICY_ORDER = ["affinity", "queue", "lpt", "ring", "tile"];
type LedgerData = NonNullable<Extract<SystemsData["ledger"], { l1: unknown }>>;

/** A chart card: a one-line title with its units, the visual, and optionally the numbers behind a disclosure. */
function Chart({ title, unit, wide, details, children }: { title: string; unit?: string; wide?: 1 | 2; details?: ReactNode; children: ReactNode }) {
  return (
    <div className={`card${wide === 2 ? " wide2" : wide === 1 ? " wide" : ""}`}>
      <h3>
        {title}
        {unit && <span className="unit">{unit}</span>}
      </h3>
      {children}
      {details && (
        <Details>
          <p>{details}</p>
        </Details>
      )}
    </div>
  );
}

function Missing({ title, file }: { title: string; file: string }) {
  return (
    <div className="card pending" title={`Fills in when ${file} exists and the page is rebuilt`}>
      <h3>
        {title}
        <span className="unit">not run yet</span>
      </h3>
    </div>
  );
}

const gridCols: Col<GridRow>[] = [
  { key: "w", label: "workers", num: true, get: (r) => r.workers },
  { key: "p", label: "policy", get: (r) => r.policy },
  { key: "n", label: "trials", num: true, get: (r) => r.trials },
  { key: "m", label: "makespan s", num: true, get: (r) => pm(r.makespan_s) },
  { key: "t", label: "tasks/s", num: true, get: (r) => pm(r.throughput, 1) },
  { key: "l", label: "busy max/mean", num: true, get: (r) => pm(r.lambda_busy, 3) },
  { key: "h", label: "scene hits", num: true, get: (r) => pm(r.scene_hit_rate, 3) },
  { key: "lb", label: "makespan / lower bound", num: true, get: (r) => pm(r.makespan_over_lower_bound, 3) },
  { key: "s", label: "steals", num: true, get: (r) => pm(r.steal_events, 1) },
];

/* ------------------------------------------------------------------ headline numbers */

function Kpis({ d }: { d: SystemsData }) {
  const e1 = ok(d.jobs.e1) ? d.jobs.e1 : null;
  const e3 = ok(d.jobs.e3) ? d.jobs.e3 : null;
  const e2 = ok(d.jobs.e2) ? d.jobs.e2 : null;
  const L = ok(d.ledger) ? d.ledger : null;
  const wMax = e1 ? Math.max(...e1.rows.map((r) => r.workers)) : null;
  const best = e1?.rows.find((r) => r.policy === "affinity" && r.workers === wMax);
  const sMax = e3 ? Math.max(...e3.scaling.map((r) => r.workers)) : null;
  const speed = e3?.scaling.find((r) => r.policy === "affinity" && r.workers === sMax);
  const kill1 = e2?.procs?.rows.find((r) => r.policy === "affinity" && r.scenario === "kill1");
  const l3 = L ? Object.values(L.l3).reduce<(typeof L.l3)[string] | null>((b, v) => (!b || Number(v.counts.acknowledged) > Number(b.counts.acknowledged) ? v : b), null) : null;
  const l2 = L?.l2.find((r) => r.run === "l2_lan_r2" && r.nodes === 3) ?? L?.l2.find((r) => r.nodes === 3);
  const a = L?.l4.A ?? [];
  const found = a.reduce((s, x) => s + (x.attributed ?? 0), 0);
  const trials = a.reduce((s, x) => s + (x.trials ?? 0), 0);
  const lost = l3 ? Number(l3.counts.acknowledged_writes_missing_or_changed) : null;
  return (
    <div className="kpi-row">
      <div className="kpi" title={best ? `${pm(best.makespan_s)} s over ${best.trials} trials` : undefined}>
        <span className="v">
          {best?.makespan_s.mean != null ? best.makespan_s.mean.toFixed(1) : "n/a"}
          <small>s</small>
        </span>
        <span className="k">Makespan, affinity, {wMax ?? "n/a"} workers</span>
      </div>
      <div className="kpi" title={speed ? `efficiency ${speed.efficiency}` : undefined}>
        <span className="v">
          {speed ? speed.speedup.toFixed(1) : "n/a"}
          <small>x</small>
        </span>
        <span className="k">Speed-up on {sMax ?? "n/a"} workers</span>
      </div>
      <div className="kpi" title={kill1 ? `${pm(kill1.detect_s, 3)} s over ${kill1.detect_s.n} SIGKILLs` : undefined}>
        <span className="v">
          {kill1?.detect_s.mean != null ? kill1.detect_s.mean.toFixed(2) : "n/a"}
          <small>s</small>
        </span>
        <span className="k">Mean failure detection</span>
      </div>
      <div className={`kpi${lost === 0 ? " ok" : ""}`} title={l3 ? `${l3.counts.kills} SIGKILLs, ${l3.counts.leader_kills} of the leader` : undefined}>
        <span className="v">
          {lost ?? "n/a"}
          <small>/ {l3 ? Number(l3.counts.acknowledged).toLocaleString("en-US") : "n/a"}</small>
        </span>
        <span className="k">Acknowledged writes lost</span>
      </div>
      <div className="kpi" title={l2 ? `${st(l2.time_to_leader_ms)} ms over ${l2.trials} leader kills` : undefined}>
        <span className="v">
          {l2?.time_to_leader_ms?.mean != null ? (l2.time_to_leader_ms.mean / 1000).toFixed(2) : "n/a"}
          <small>s</small>
        </span>
        <span className="k">Leader failover</span>
      </div>
      <div className={`kpi${trials && found === trials ? " ok" : ""}`} title="Disk edits that keep the Raft index and term">
        <span className="v">
          {found}
          <small>/ {trials}</small>
        </span>
        <span className="k">Tampered replicas found by the audit</span>
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ job engine */

function Calibration({ d }: { d: SystemsData }) {
  const c = d.jobs.calibration;
  if (!ok(c)) return <Missing title="Calibration" file="calibration_real.json" />;
  const ps = c.per_sensor;
  return (
    <Chart title="Task cost per sensor" unit={`median s, ${c.n_tasks} real tasks`}>
      <HBarChart
        categories={ps.map((p) => p.sensor)}
        series={[
          { label: "warm scene", values: ps.map((p) => p.median_warm_s) },
          { label: "cold scene", values: ps.map((p) => p.median_cold_s) },
        ]}
        format={(v) => `${v.toFixed(1)} s`}
        ariaLabel="Median task duration per sensor, warm versus cold scene"
      />
      <TableView
        rows={ps}
        cols={[
          { key: "s", label: "sensor", get: (r) => r.sensor },
          { key: "n", label: "tasks", num: true, get: (r) => r.n },
          { key: "mean", label: "mean s", num: true, get: (r) => r.mean_s },
          { key: "med", label: "median s", num: true, get: (r) => r.median_s },
          { key: "p90", label: "p90 s", num: true, get: (r) => r.p90_s },
          { key: "w", label: "warm (n)", num: true, get: (r) => `${r.median_warm_s} (${r.n_warm})` },
          { key: "c", label: "cold (n)", num: true, get: (r) => `${r.median_cold_s} (${r.n_cold})` },
        ]}
      />
    </Chart>
  );
}

function Scheduling({ d }: { d: SystemsData }) {
  const e = d.jobs.e1;
  if (!ok(e)) return <Missing title="E1 scheduling" file="e1_scheduling.json" />;
  const workers = Array.from(new Set(e.rows.map((r) => r.workers))).sort((a, b) => a - b);
  const policies = POLICY_ORDER.filter((p) => e.rows.some((r) => r.policy === p));
  const wMax = workers[workers.length - 1];
  const val = (p: string, w: number, f: (r: GridRow) => number | null) => {
    const r = e.rows.find((x) => x.policy === p && x.workers === w);
    return r ? f(r) : null;
  };
  return (
    <>
      <Chart
        title="E1 makespan by policy"
        unit={`s, ${e.n_tasks.toLocaleString("en-US")} tasks`}
        wide={2}
        details="Static consistent hashing (ring, whole tiles) keeps locality but cannot rebalance, so one hot tile sets the makespan. Work stealing (affinity) keeps the hashed placement and lets idle workers take the busiest queue's tail: the shortest makespan at every size."
      >
        <ColumnChart
          categories={policies}
          series={workers.map((w) => ({ label: `${w} workers`, values: policies.map((p) => val(p, w, (r) => r.makespan_s.mean)) }))}
          format={(v) => v.toFixed(0)}
          height={240}
          ariaLabel="Makespan by scheduling policy and number of workers"
        />
        <TableView rows={e.rows} cols={gridCols} />
      </Chart>
      <Chart title="E1 load balance" unit={`busy max / mean, ${wMax} workers`} details="The busiest worker's busy time over the mean busy time: 1.00 is perfectly even. Static hashing (ring, tile) cannot rebalance, so one worker keeps running long after the others.">
        <HBarChart
          categories={policies}
          series={[{ label: "busy max / mean", values: policies.map((p) => val(p, wMax, (r) => r.lambda_busy.mean)) }]}
          refs={[{ value: 1, label: "even" }]}
          format={(v) => v.toFixed(2)}
          ariaLabel="Load imbalance by policy"
        />
      </Chart>
      <Chart title="E1 scene cache hits" unit={`${wMax} workers`} details="Share of tasks whose satellite scene was already open on that worker. The shared queue balances as well as stealing but loses locality.">
        <HBarChart
          categories={policies}
          series={[{ label: "scene cache hit rate", values: policies.map((p) => val(p, wMax, (r) => r.scene_hit_rate.mean)) }]}
          format={(v) => `${Math.round(v * 100)}%`}
          max={1}
          colors={["var(--series-2)"]}
          ariaLabel="Scene cache hit rate by policy"
        />
      </Chart>
      <Chart title="E1 makespan vs affinity" unit={`ratio, paired trials, ${wMax} workers`}>
        <HBarChart
          categories={e.paired_vs_affinity.filter((r) => r.workers === wMax).map((r) => r.policy)}
          series={[{ label: "makespan ratio", values: e.paired_vs_affinity.filter((r) => r.workers === wMax).map((r) => r.ratio.mean) }]}
          refs={[{ value: 1, label: "affinity" }]}
          format={(v) => `${v.toFixed(2)}x`}
          ariaLabel="Makespan ratio to affinity, paired by trial"
        />
        <TableView
          rows={e.paired_vs_affinity}
          cols={[
            { key: "p", label: "policy", get: (r) => r.policy },
            { key: "w", label: "workers", num: true, get: (r) => r.workers },
            { key: "r", label: "makespan / affinity", num: true, get: (r) => pm(r.ratio, 3) },
          ]}
        />
      </Chart>
    </>
  );
}

function Scaling({ d }: { d: SystemsData }) {
  const e = d.jobs.e3;
  if (!ok(e)) return <Missing title="E3 scaling" file="e3_scaling.json" />;
  const pols = Array.from(new Set(e.scaling.map((s) => s.policy)));
  const xs = Array.from(new Set(e.scaling.map((s) => s.workers))).sort((a, b) => a - b);
  return (
    <>
      <Chart title="E3 speed-up" unit="T(1) / T(m)" details="Speed-up is the makespan on one worker over the makespan on m workers; the dashed line is linear speed-up. Trace workload: the measured Planetary Computer latencies replayed faster, with no network calls.">
        <LineChart
          series={pols.map((p) => ({ label: p, points: e.scaling.filter((s) => s.policy === p).map((s) => ({ x: s.workers, y: s.speedup })) }))}
          diagonal="linear"
          xTicks={xs.filter((x) => x === 1 || x >= 8)}
          xLabel="workers"
          yFormat={(v) => v.toFixed(0)}
          height={240}
          ariaLabel="Speed-up versus number of workers"
        />
      </Chart>
      <Chart title="E3 efficiency" unit="speed-up / workers">
        <LineChart
          series={pols.map((p) => ({ label: p, points: e.scaling.filter((s) => s.policy === p).map((s) => ({ x: s.workers, y: s.efficiency })) }))}
          xTicks={xs.filter((x) => x === 1 || x >= 8)}
          yMin={0.5}
          yMax={1}
          xLabel="workers"
          yFormat={(v) => v.toFixed(2)}
          height={240}
          ariaLabel="Parallel efficiency versus number of workers"
        />
        <TableView
          rows={e.scaling}
          cols={[
            { key: "p", label: "policy", get: (r) => r.policy },
            { key: "w", label: "workers", num: true, get: (r) => r.workers },
            { key: "s", label: "speed-up", num: true, get: (r) => r.speedup },
            { key: "e", label: "efficiency", num: true, get: (r) => r.efficiency },
            { key: "k", label: "Karp-Flatt", num: true, get: (r) => r.karp_flatt ?? "" },
          ]}
        />
      </Chart>
    </>
  );
}

function ScalingReal({ d }: { d: SystemsData }) {
  const real = d.jobs.e3_real;
  if (!ok(real)) return <Missing title="E3 on the real API" file="e3_real.json" />;
  const pols = POLICY_ORDER.filter((p) => real.rows.some((r) => r.policy === p));
  const ws = Array.from(new Set(real.rows.map((r) => r.workers))).sort((a, b) => a - b);
  return (
    <Chart title="E3 on the real API" unit={`makespan s, ${real.n_tasks} tasks`}>
      <ColumnChart
        categories={pols}
        series={ws.map((w) => ({ label: `${w} workers`, values: pols.map((p) => real.rows.find((r) => r.policy === p && r.workers === w)?.makespan_s.mean ?? null) }))}
        format={(v) => v.toFixed(0)}
        height={240}
        ariaLabel="Makespan on the real API by policy and workers"
      />
      <TableView rows={real.rows} cols={gridCols} />
    </Chart>
  );
}

function Faults({ d }: { d: SystemsData }) {
  const e = d.jobs.e2;
  if (!ok(e)) return <Missing title="E2 faults" file="e2_faults_*.json" />;
  const procs = e.procs?.rows.filter((r) => r.kills > 0) ?? [];
  const parts = Object.entries(e);
  const ident = parts.every(([, p]) => p.rows.every((r) => r.bit_identical !== false));
  return (
    <Chart
      title="E2 detection and re-lease"
      unit="s after SIGKILL"
      wide={2}
      details="Workers and the coordinator were killed mid-job, then the stored results were compared with a fault-free run, task by task. Detection stays inside the lease bound, every killed task is re-leased and finished, and duplicates (at-least-once) never conflict."
    >
      <HBarChart
        categories={procs.map((r) => `${r.policy}, ${r.scenario === "kill1" ? "1 kill" : "25% killed"}`)}
        series={[
          { label: "declared dead", values: procs.map((r) => r.detect_s.mean) },
          { label: "first re-lease", values: procs.map((r) => r.first_relet_s.mean) },
        ]}
        colors={["var(--bad)", "var(--warn)"]}
        format={(v) => `${v.toFixed(2)} s`}
        ariaLabel="Failure detection and first re-lease time after a worker SIGKILL"
      />
      <div className="mini-facts">
        <span>
          results bit-identical to fault-free<b>{ident ? "yes" : "NO"}</b>
        </span>
        {e.coord?.rows.filter((r) => r.scenario === "coord").map((r) => (
          <span key={r.policy}>
            coordinator downtime<b>{pm(r.downtime_s, 2)} s</b>
          </span>
        ))}
        {e.docker?.rows.filter((r) => r.scenario === "coord").map((r) => (
          <span key={r.policy}>
            in docker<b>{pm(r.downtime_s, 2)} s</b>
          </span>
        ))}
      </div>
      <details className="table-view">
        <summary>
          <Chevron />
          Show the numbers
        </summary>
        {parts.map(([part, p]) => (
          <div key={part} className="subtable">
            <h4>
              {part}: {p.workers} workers, {p.kill_method}
            </h4>
            <div className="table-scroll">
              <table>
                <thead>
                  <tr>
                    <th>policy</th>
                    <th>scenario</th>
                    {part === "ttl" && <th className="num">TTL s</th>}
                    {part === "fsync" && <th>fsync</th>}
                    <th className="num">trials</th>
                    <th className="num">kills</th>
                    <th className="num">extra makespan %</th>
                    <th className="num">detect s</th>
                    <th className="num">first re-lease s</th>
                    <th className="num">coord. downtime s</th>
                    <th className="num">WAL replay s</th>
                    <th className="num">dup. executions</th>
                    <th className="num">dup. completions</th>
                    <th>bit-identical</th>
                  </tr>
                </thead>
                <tbody>
                  {p.rows.map((r, i) => (
                    <tr key={i}>
                      <td>{r.policy}</td>
                      <td>{r.scenario}</td>
                      {part === "ttl" && <td className="num">{r.ttl ?? ""}</td>}
                      {part === "fsync" && <td>{r.fsync}</td>}
                      <td className="num">{r.trials}</td>
                      <td className="num">{r.kills}</td>
                      <td className="num">{pm(r.extra_makespan_pct, 1)}</td>
                      <td className="num">{pm(r.detect_s, 3)}</td>
                      <td className="num">{pm(r.first_relet_s, 3)}</td>
                      <td className="num">{pm(r.downtime_s, 3)}</td>
                      <td className="num">{pm(r.replay_s, 4)}</td>
                      <td className="num">{pm(r.duplicate_executions, 1)}</td>
                      <td className="num">{pm(r.duplicate_completions, 1)}</td>
                      <td>{r.bit_identical == null ? "n/a" : r.bit_identical ? `yes (${r.tasks_compared})` : "NO"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        ))}
      </details>
    </Chart>
  );
}

function DetectVsTtl({ d }: { d: SystemsData }) {
  const e = d.jobs.e2;
  const rows = ok(e) ? (e.ttl?.rows ?? []).filter((r) => r.kills > 0 && r.ttl != null && r.detect_s.mean != null).sort((a, b) => (a.ttl ?? 0) - (b.ttl ?? 0)) : [];
  if (!rows.length) return <Missing title="Detection vs lease TTL" file="e2_faults_ttl.json" />;
  return (
    <Chart title="Detection vs lease TTL" unit="s" details="A worker is declared dead once it has been silent for one lease TTL; its last heartbeat is up to one heartbeat old, so detection lands just under the TTL.">
      <LineChart
        series={[
          { label: "declared dead", points: rows.map((r) => ({ x: r.ttl as number, y: r.detect_s.mean as number })) },
          { label: "first re-lease", points: rows.map((r) => ({ x: r.ttl as number, y: r.first_relet_s.mean ?? 0 })) },
        ]}
        diagonal="TTL"
        xTicks={rows.map((r) => r.ttl as number)}
        xLabel="lease TTL (s)"
        xFormat={(v) => String(v)}
        yFormat={(v) => v.toFixed(1)}
        height={240}
        ariaLabel="Failure detection time versus lease TTL"
      />
    </Chart>
  );
}

function MultiNode({ d }: { d: SystemsData }) {
  const e = d.jobs.e4;
  if (!ok(e)) return <Missing title="E4 two machines" file="e4_multinode_trace.json" />;
  const rows = Object.entries(e).flatMap(([kind, v]) => v.rows.map((r) => ({ ...r, kind })));
  return (
    <Chart title="E4 two machines" unit="tasks done per machine">
      <ColumnChart
        categories={rows.map((r) => `${r.policy} ${r.kind}`)}
        series={[
          { label: "home PC", values: rows.map((r) => r.done_pc.mean) },
          { label: "laptop", values: rows.map((r) => r.done_laptop.mean) },
        ]}
        format={(x) => x.toFixed(0)}
        height={240}
        ariaLabel="Tasks done per machine by policy"
      />
      <TableView
        rows={rows}
        cols={[
          { key: "k", label: "workload", get: (r) => r.kind },
          { key: "p", label: "policy", get: (r) => r.policy },
          { key: "n", label: "trials", num: true, get: (r) => r.trials },
          { key: "t", label: "tasks", num: true, get: (r) => r.n_tasks },
          { key: "m", label: "makespan s", num: true, get: (r) => pm(r.makespan_s) },
          { key: "th", label: "tasks/s", num: true, get: (r) => pm(r.throughput, 1) },
          { key: "l", label: "busy max/mean", num: true, get: (r) => pm(r.lambda_busy, 3) },
          { key: "f", label: "failed", num: true, get: (r) => pm(r.failed, 0) },
          { key: "a", label: "auth", get: (r) => (r.auth_enforced ? "yes" : "no") },
        ]}
      />
    </Chart>
  );
}

/* ------------------------------------------------------------------ ledger */

function L1({ L }: { L: LedgerData }) {
  const proc = L.l1.l1_proc_r2 ?? L.l1.l1_proc ?? [];
  const ns = Array.from(new Set(proc.map((r) => r.nodes))).sort();
  const d0 = L.l1.l1_docker_netem0 ?? [];
  const d10 = L.l1.l1_docker_netem10 ?? [];
  const clients = Array.from(new Set(d0.map((r) => r.clients))).sort((a, b) => a - b);
  const l1cols: Col<L1Row>[] = [
    { key: "n", label: "replicas", num: true, get: (r) => r.nodes },
    { key: "c", label: "clients", num: true, get: (r) => r.clients },
    { key: "t", label: "trials", num: true, get: (r) => r.trials },
    { key: "q", label: "requests", num: true, get: (r) => r.requests_measured.toLocaleString("en-US") },
    { key: "th", label: "commits/s", num: true, get: (r) => `${r.throughput_ops_s_mean.toFixed(1)} ± ${r.throughput_ops_s_sd.toFixed(1)}` },
    { key: "p50", label: "p50 ms", num: true, get: (r) => r.latency_ms_p50.toFixed(2) },
    { key: "p95", label: "p95 ms", num: true, get: (r) => r.latency_ms_p95.toFixed(2) },
    { key: "f", label: "failed", num: true, get: (r) => r.failed_requests },
  ];
  return (
    <>
      <Chart title="L1 commit throughput" unit="commits/s, fsync on">
        <LineChart
          series={ns.map((n) => ({ label: `${n} replicas`, points: proc.filter((r) => r.nodes === n).map((r) => ({ x: r.clients, y: r.throughput_ops_s_mean })) }))}
          xTicks={Array.from(new Set(proc.map((r) => r.clients))).sort((a, b) => a - b)}
          xLabel="clients"
          height={240}
          ariaLabel="Commit throughput versus clients"
        />
        <TableView rows={proc} cols={l1cols} />
      </Chart>
      <Chart title="L1 latency with network delay" unit="p50 ms, 3 replicas, docker">
        <ColumnChart
          categories={clients.map((c) => `${c} client${c > 1 ? "s" : ""}`)}
          series={[
            { label: "0 ms delay", values: clients.map((c) => d0.find((r) => r.nodes === 3 && r.clients === c)?.latency_ms_p50 ?? null) },
            { label: "10 ms delay", values: clients.map((c) => d10.find((r) => r.nodes === 3 && r.clients === c)?.latency_ms_p50 ?? null) },
          ]}
          format={(v) => v.toFixed(1)}
          height={240}
          ariaLabel="Median commit latency in docker with and without network delay"
        />
        <TableView rows={[...d0, ...d10]} cols={[{ key: "d", label: "delay ms", num: true, get: (r: L1Row) => r.netem_delay_ms ?? 0 }, ...l1cols]} />
      </Chart>
    </>
  );
}

function L2({ L }: { L: LedgerData }) {
  const rows = L.l2.filter((r) => r.run.endsWith("_r2"));
  const use = rows.length ? rows : L.l2;
  return (
    <Chart title="L2 leader failover" unit="ms after SIGKILL of the leader" details="Failover is one election timeout plus one vote round trip. Shorter timeouts fail over faster but split votes more often, which costs another full timeout.">
      <HBarChart
        categories={use.map((r) => `${r.nodes} replicas, ${r.election_min_ms} to ${r.election_max_ms} ms`)}
        series={[
          { label: "new leader, mean", values: use.map((r) => r.time_to_leader_ms?.mean ?? null) },
          { label: "next commit, p95", values: use.map((r) => r.time_to_commit_ms?.p95 ?? null) },
        ]}
        format={(v) => `${v.toFixed(0)} ms`}
        ariaLabel="Leader failover time by configuration"
      />
      <TableView
        rows={L.l2}
        cols={[
          { key: "r", label: "run", get: (r) => r.run },
          { key: "n", label: "replicas", num: true, get: (r) => r.nodes },
          { key: "hb", label: "heartbeat / timeout ms", get: (r) => `${r.heartbeat_ms} / ${r.election_min_ms} to ${r.election_max_ms}` },
          { key: "t", label: "trials", num: true, get: (r) => r.trials },
          { key: "l", label: "to leader ms", num: true, get: (r) => st(r.time_to_leader_ms, 1) },
          { key: "lp", label: "p95", num: true, get: (r) => r.time_to_leader_ms?.p95?.toFixed(1) ?? "" },
          { key: "c", label: "to commit ms", num: true, get: (r) => st(r.time_to_commit_ms, 1) },
          { key: "s", label: "terms used", get: (r) => Object.entries(r.term_gap_counts ?? {}).map(([k, v]) => `${k}: ${v}`).join(", ") },
          { key: "f", label: "failed commits", num: true, get: (r) => r.commits_failed },
        ]}
      />
    </Chart>
  );
}

function L3({ L }: { L: LedgerData }) {
  const keys = Object.keys(L.l3).sort();
  const c = (v: (typeof L.l3)[string], k: string) => {
    const x = v.counts[k];
    return Array.isArray(x) ? x.join(", ") : typeof x === "number" ? x.toLocaleString("en-US") : x ?? "";
  };
  return (
    <Chart title="L3 safety under chaos" unit="random SIGKILLs under load" details="Minutes of random SIGKILLs and restarts, leaders included, with at most f replicas down at once, under constant client load; then 30 s with a majority down. No acknowledged write was lost or changed, and with a majority down nothing was acknowledged.">
      <ColumnChart
        categories={keys.map((k) => `${k.replace("N", "")} replicas`)}
        series={[
          { label: "SIGKILLs", values: keys.map((k) => Number(L.l3[k].counts.kills)) },
          { label: "of the leader", values: keys.map((k) => Number(L.l3[k].counts.leader_kills)) },
          { label: "writes lost", values: keys.map((k) => Number(L.l3[k].counts.acknowledged_writes_missing_or_changed)) },
        ]}
        colors={["var(--series-1)", "var(--series-2)", "var(--bad)"]}
        format={(v) => v.toFixed(0)}
        height={200}
        ariaLabel="Kills during the chaos phase and acknowledged writes lost"
      />
      <dl className="kv">
        {keys.map((k) => (
          <div key={k} style={{ display: "contents" }}>
            <dt>{k.replace("N", "")} replicas: acknowledged</dt>
            <dd>
              {c(L.l3[k], "acknowledged")} / {c(L.l3[k], "requests_total")}
            </dd>
            <dt>{k.replace("N", "")} replicas: lost or changed</dt>
            <dd>{c(L.l3[k], "acknowledged_writes_missing_or_changed")}</dd>
            <dt>{k.replace("N", "")} replicas: identical chain heads</dt>
            <dd>{c(L.l3[k], "replicas_with_identical_chain_head")}</dd>
          </div>
        ))}
      </dl>
    </Chart>
  );
}

function L4({ L }: { L: LedgerData }) {
  const A = L.l4.A;
  const B = L.l4.B;
  const C = L.l4.C;
  const names: Record<string, string> = { flip: "flip a digit", swap: "swap entries", resign: "re-sign own" };
  const outcome = (k: string) => {
    const v = C?.[k] as Record<string, unknown> | undefined;
    if (!v) return "";
    if ("http" in v) return `${v.http}${v.error ? ` ${v.error}` : ""}`;
    return JSON.stringify(v).slice(0, 60);
  };
  const cats = [...A.map((a) => names[a.attack] ?? a.attack), "live edit"];
  return (
    <>
      <Chart title="L4 tampering: Raft vs audit" unit="trials" details="A follower's log was edited on disk, keeping each entry's Raft index and term, which is all Raft's consistency check compares. Raft never noticed and kept committing; the audit compares content across replicas and named the edited replica and entry every time.">
        <ColumnChart
          categories={cats}
          series={[
            { label: "Raft noticed", values: [...A.map((a) => a.raft_noticed), 0] },
            { label: "audit named replica", values: [...A.map((a) => a.attributed), B.attributed] },
          ]}
          colors={["var(--bad)", "var(--ok)"]}
          format={(v) => v.toFixed(0)}
          height={220}
          ariaLabel="Tampered replicas noticed by Raft and named by the audit"
        />
        <TableView
          rows={[...A.map((a) => ({ attack: names[a.attack] ?? a.attack, trials: a.trials, raft: a.raft_noticed, found: a.attributed, ms: st(a.audit_ms, 1) })), { attack: `live edit, audit every ${B.period_s} s`, trials: B.trials, raft: 0, found: B.attributed, ms: st(B.detection_ms) }]}
          cols={[
            { key: "a", label: "attack", get: (r) => r.attack },
            { key: "t", label: "trials", num: true, get: (r) => r.trials },
            { key: "r", label: "Raft noticed", num: true, get: (r) => r.raft },
            { key: "f", label: "audit named", num: true, get: (r) => r.found },
            { key: "m", label: "audit / detection ms", num: true, get: (r) => r.ms },
          ]}
        />
      </Chart>
      <Chart title="Audit cost vs log length" unit="wall time, 3 replicas">
        <LineChart
          series={[
            { label: "online", points: L.l4.D.map((x) => ({ x: x.log_entries, y: x.online_ms })) },
            { label: "offline", points: L.l4.D.map((x) => ({ x: x.log_entries, y: x.offline_ms })) },
          ]}
          xFormat={(v) => v.toLocaleString("en-US")}
          yFormat={(v) => `${(v / 1000).toFixed(1)} s`}
          xLabel="log entries"
          height={240}
          ariaLabel="Audit wall time versus log length"
        />
      </Chart>
      <Chart title="Forged and out-of-order requests" unit={`HTTP status, ${L.l4.C_trials} trials`}>
        <dl className="kv">
          <dt>unregistered key</dt>
          <dd>{outcome("forged_via_api")}</dd>
          <dt>edited after signing</dt>
          <dd>{outcome("edited_after_signing_via_api")}</dd>
          <dt title="Committed by Raft, refused by every replica's state machine">forgery injected by a leader</dt>
          <dd>{outcome("forged_injected_by_leader")}</dd>
          <dt>reveal, wrong digest</dt>
          <dd>{outcome("reveal_wrong_digest")}</dd>
          <dt>commit after reveal</dt>
          <dd>{outcome("commit_after_reveal")}</dd>
          <dt>model owner seals</dt>
          <dd>{outcome("model_owner_tries_to_seal")}</dd>
        </dl>
      </Chart>
    </>
  );
}

function L5({ L }: { L: LedgerData }) {
  const l = L.l5;
  const locs = Array.from(new Set(l.latency.map((r) => r.leader_on)));
  const clients = Array.from(new Set(l.latency.map((r) => r.clients))).sort((a, b) => a - b);
  return (
    <Chart title="L5 one ledger, two machines" unit="p50 ms by leader location">
      <ColumnChart
        categories={locs.map((x) => `leader on ${x}`)}
        series={clients.map((c) => ({ label: `${c} client${c > 1 ? "s" : ""}`, values: locs.map((x) => l.latency.find((r) => r.leader_on === x && r.clients === c)?.latency_ms_p50 ?? null) }))}
        format={(v) => v.toFixed(1)}
        height={220}
        ariaLabel="Commit latency by leader location"
      />
      <div className="mini-facts">
        <span>
          failover<b>{st(l.failover_leader_ms)} ms</b>
        </span>
        <span>
          next commit<b>{st(l.failover_commit_ms)} ms</b>
        </span>
        {l.final_audit && (
          <span>
            final audit<b>{l.final_audit.entries_replayed.toLocaleString("en-US")} entries, {l.final_audit.n_findings} findings</b>
          </span>
        )}
      </div>
      <TableView
        rows={l.latency}
        cols={[
          { key: "o", label: "leader on", get: (r) => `${r.leader_on} (${r.leader})` },
          { key: "c", label: "clients", num: true, get: (r) => r.clients },
          { key: "t", label: "windows", num: true, get: (r) => r.trials },
          { key: "x", label: "leader changes", num: true, get: (r) => r.trials_with_leader_change },
          { key: "th", label: "commits/s", num: true, get: (r) => `${r.throughput_ops_s_mean.toFixed(1)} ± ${r.throughput_ops_s_sd.toFixed(1)}` },
          { key: "p50", label: "p50 ms", num: true, get: (r) => r.latency_ms_p50.toFixed(2) },
          { key: "p95", label: "p95 ms", num: true, get: (r) => r.latency_ms_p95.toFixed(2) },
        ]}
      />
    </Chart>
  );
}

export function Systems({ data }: { data: SystemsData }) {
  const L = ok(data.ledger) ? data.ledger : null;
  return (
    <main className="page">
      <div className="page-tag">
        <CourseTag course="ds" />
      </div>
      <Kpis d={data} />
      <div className="group-h" id="jobs">
        <h2>Job engine</h2>
        <span className="lbl">leases, failure detection, write-ahead log, five policies</span>
        <CourseTag course="ds" />
      </div>
      <div className="chart-grid">
        <Scheduling d={data} />
        <Scaling d={data} />
        <ScalingReal d={data} />
        <Faults d={data} />
        <DetectVsTtl d={data} />
        <Calibration d={data} />
        <MultiNode d={data} />
      </div>
      <div className="group-h" id="ledger">
        <h2>Replicated ledger</h2>
        <span className="lbl">Raft, signed hash chain, cross-replica audit</span>
        <CourseTag course="ds" />
      </div>
      {L ? (
        <div className="chart-grid">
          <L1 L={L} />
          <L2 L={L} />
          <L3 L={L} />
          <L4 L={L} />
          <L5 L={L} />
        </div>
      ) : (
        <Missing title="Ledger experiments" file="ledger/summary.json" />
      )}
      <footer className="page-foot">
        <span>
          exported <span className="mono">{data.generated_utc}</span> from {data.files.length} files in <code>data/estimation/results/ds/</code>
        </span>
        <span>mean ± SD over trials</span>
        <a href="https://github.com/kennytangg/carbon-paper" target="_blank" rel="noreferrer">
          github.com/kennytangg/carbon-paper
        </a>
      </footer>
    </main>
  );
}
