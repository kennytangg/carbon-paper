"use client";

import type { ReactNode } from "react";
import { ColumnChart, HBarChart, LineChart } from "./charts";
import { Card, TableView, Tile, type Col } from "./ui";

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

function Pending({ what, file }: { what: string; file: string }) {
  return (
    <div className="card pending">
      <h3>{what}</h3>
      <p className="sub">
        Not in the repository yet: this card fills in when <code>{file}</code> exists and the page is rebuilt (<code>python dashboard/scripts/export_systems.py</code>,
        then <code>npm run build</code>).
      </p>
    </div>
  );
}

function Section({ id, title, sub, children }: { id: string; title: string; sub: ReactNode; children: ReactNode }) {
  return (
    <section className="block" id={id}>
      <div className="wrap">
        <h2>{title}</h2>
        <p className="section-sub">{sub}</p>
        {children}
      </div>
    </section>
  );
}

/* ------------------------------------------------------------------ overview */

function Overview({ d }: { d: SystemsData }) {
  const L = ok(d.ledger) ? d.ledger : null;
  const l1 = L?.l1?.l1_proc_r2?.find((r) => r.nodes === 3 && r.clients === 1) ?? L?.l1?.l1_proc?.find((r) => r.nodes === 3 && r.clients === 1);
  const l2 = L?.l2?.find((r) => r.run === "l2_lan_r2" && r.nodes === 3) ?? L?.l2?.find((r) => r.nodes === 3);
  const a = L?.l4?.A ?? [];
  const attributed = a.reduce((s, x) => s + (x.attributed ?? 0), 0) + (L?.l4?.B?.attributed ?? 0);
  const trials = a.reduce((s, x) => s + (x.trials ?? 0), 0) + (L?.l4?.B?.trials ?? 0);
  const e2 = ok(d.jobs.e2) ? d.jobs.e2 : null;
  const kill1 = e2?.procs?.rows.find((r) => r.scenario === "kill1");
  const e1 = ok(d.jobs.e1) ? d.jobs.e1 : null;
  const w4 = e1?.rows.filter((r) => r.workers === 4) ?? [];
  const best = w4.reduce<GridRow | null>((b, r) => (r.makespan_s.mean != null && (!b || r.makespan_s.mean < (b.makespan_s.mean ?? 1e9)) ? r : b), null);
  const worst = w4.reduce<GridRow | null>((b, r) => (r.makespan_s.mean != null && (!b || r.makespan_s.mean > (b.makespan_s.mean ?? -1)) ? r : b), null);
  return (
    <div className="grid tiles">
      <Tile label="Raft commit latency, 3 replicas, 1 client" value={l1 ? `${l1.latency_ms_p50.toFixed(2)} ms` : "n/a"} detail={l1 ? `median, fsync on; ${l1.throughput_ops_s_mean.toFixed(0)} commits/s` : undefined} />
      <Tile label="Leader failover, 3 replicas" value={l2?.time_to_leader_ms?.mean != null ? `${l2.time_to_leader_ms.mean.toFixed(0)} ms` : "n/a"} detail={l2 ? `mean of ${l2.trials} SIGKILLs; timeout ${l2.election_min_ms} to ${l2.election_max_ms} ms` : undefined} />
      <Tile label="Tampered replica named by the audit" value={trials ? `${attributed} of ${trials}` : "n/a"} detail="edits while stopped and while running" status={trials && attributed === trials ? "good" : undefined} statusText="every trial" />
      {kill1 ? (
        <Tile label="Dead worker detected" value={kill1.detect_s.mean != null ? `${kill1.detect_s.mean.toFixed(2)} s` : "n/a"} detail={`after SIGKILL, ${kill1.detect_s.n} kills; results bit-identical: ${kill1.bit_identical ? "yes" : "no"}`} />
      ) : (
        <Tile label="Best vs worst policy, 4 workers" value={best && worst ? `${best.makespan_s.mean?.toFixed(0)} s vs ${worst.makespan_s.mean?.toFixed(0)} s` : "n/a"} detail={best && worst ? `${best.policy} vs ${worst.policy}` : undefined} />
      )}
    </div>
  );
}

/* ------------------------------------------------------------------ job engine */

function Calibration({ d }: { d: SystemsData }) {
  const c = d.jobs.calibration;
  if (!ok(c)) return <Pending what="Calibration on the real API" file="data/estimation/results/ds/calibration_real.json" />;
  const ps = c.per_sensor;
  return (
    <Card
      wide
      title="What a task costs: calibration on the real API"
      sub={`${c.n_tasks} real tasks against Microsoft Planetary Computer, ${c.workers} worker processes, makespan ${c.makespan_s.toFixed(0)} s, ${c.done} done, ${c.failed} failed. Median seconds per task, by sensor, when the scene was already open on that worker (warm) and when it was not (cold).`}
      takeaway="Cold scenes cost more for most sensors, which is why placement that keeps a scene on the same worker (consistent hashing) pays off. The trace workload replays exactly these measured distributions."
      note={`Real workload (labelled "real"). Pooled median ${c.pooled.median_s ?? "n/a"} s, mean ${c.pooled.mean_s ?? "n/a"} s, p90 ${c.pooled.p90_s ?? "n/a"} s. Scene cache hit rate in this run: ${Math.round(c.scene_hit_rate * 100)}%.`}
    >
      <HBarChart
        categories={ps.map((p) => p.sensor)}
        series={[
          { label: "warm (scene already open)", values: ps.map((p) => p.median_warm_s) },
          { label: "cold", values: ps.map((p) => p.median_cold_s) },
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
          { key: "w", label: "median warm (n)", num: true, get: (r) => `${r.median_warm_s} (${r.n_warm})` },
          { key: "c", label: "median cold (n)", num: true, get: (r) => `${r.median_cold_s} (${r.n_cold})` },
        ]}
      />
    </Card>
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

function Scheduling({ d }: { d: SystemsData }) {
  const e = d.jobs.e1;
  if (!ok(e)) return <Pending what="E1: five scheduling policies" file="data/estimation/results/ds/e1_scheduling.json" />;
  const workers = Array.from(new Set(e.rows.map((r) => r.workers))).sort((a, b) => a - b);
  const policies = POLICY_ORDER.filter((p) => e.rows.some((r) => r.policy === p));
  const val = (p: string, w: number, f: (r: GridRow) => number | null) => {
    const r = e.rows.find((x) => x.policy === p && x.workers === w);
    return r ? f(r) : null;
  };
  return (
    <>
      <Card
        wide
        title="E1: how placement decides the makespan"
        sub={`${e.n_tasks} tasks (trace workload, durations x${e.scale}), the same task sizes for every policy within a trial. Mean makespan in seconds; lower is better.`}
        takeaway="Static consistent hashing (ring, whole tiles) keeps locality but cannot rebalance, so one hot tile or an unlucky ring arc sets the makespan. Work stealing (affinity) keeps the hashed placement for locality and lets idle workers take the busiest queue's tail: the shortest makespan at every size."
      >
        <ColumnChart
          categories={policies}
          series={workers.map((w) => ({ label: `${w} workers`, values: policies.map((p) => val(p, w, (r) => r.makespan_s.mean)) }))}
          format={(v) => `${v.toFixed(0)}`}
          yLabel="makespan (s)"
          ariaLabel="Makespan by scheduling policy and number of workers"
        />
        <TableView rows={e.rows} cols={gridCols} />
      </Card>
      <Card
        title="Load balance and locality"
        sub="Busy time of the most loaded worker over the mean (1.00 = perfectly even), and the share of tasks whose scene was already open on the worker."
        note="The shared queue balances as well as stealing but loses locality, so its tasks run cold more often."
      >
        <h4 className="chart-label">Busy max / mean, {workers[workers.length - 1]} workers</h4>
        <HBarChart
          categories={policies}
          series={[{ label: `busy max / mean, ${workers[workers.length - 1]} workers`, values: policies.map((p) => val(p, workers[workers.length - 1], (r) => r.lambda_busy.mean)) }]}
          format={(v) => v.toFixed(2)}
          ariaLabel="Load imbalance by policy"
        />
        <h4 className="chart-label">Scene cache hit rate, {workers[workers.length - 1]} workers</h4>
        <HBarChart
          categories={policies}
          series={[{ label: `scene cache hit rate, ${workers[workers.length - 1]} workers`, values: policies.map((p) => val(p, workers[workers.length - 1], (r) => r.scene_hit_rate.mean)) }]}
          format={(v) => `${Math.round(v * 100)}%`}
          max={1}
          ariaLabel="Scene cache hit rate by policy"
        />
      </Card>
      <Card title="Paired against affinity" sub="Makespan of each policy divided by affinity's in the same trial (same seed, same task sizes). Above 1 means slower.">
        <HBarChart
          categories={e.paired_vs_affinity.map((r) => `${r.policy}, ${r.workers} workers`)}
          series={[{ label: "makespan ratio", values: e.paired_vs_affinity.map((r) => r.ratio.mean) }]}
          refs={[{ value: 1, label: "affinity" }]}
          format={(v) => `${v.toFixed(2)}x`}
          ariaLabel="Makespan ratio to affinity, paired by trial"
        />
      </Card>
    </>
  );
}

function Faults({ d }: { d: SystemsData }) {
  const e = d.jobs.e2;
  if (!ok(e)) return <Pending what="E2: process kills, coordinator restart, lease TTL" file="data/estimation/results/ds/e2_faults_*.json" />;
  const parts = Object.entries(e);
  return (
    <Card
      wide
      title="E2: failures during a job"
      sub="Workers and the coordinator killed mid-job with SIGKILL (and docker kill), then the finished store compared with a fault-free reference, task by task."
      takeaway="Detection stays inside the lease bound, every killed task is re-leased and finished, and the stored results are bit-identical to the fault-free run: duplicates happen (at-least-once) but never conflict."
    >
      {parts.map(([part, p]) => (
        <div key={part} className="subtable">
          <h4>
            {part}: {p.workers} workers, {p.kill_method}, durations x{p.scale}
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
                    <td>{r.bit_identical == null ? "n/a" : r.bit_identical ? `yes (${r.tasks_compared} tasks)` : "NO"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      ))}
    </Card>
  );
}

function Scaling({ d }: { d: SystemsData }) {
  const e = d.jobs.e3;
  const real = d.jobs.e3_real;
  return (
    <>
      {ok(e) ? (
        <Card
          title="E3: speedup with more workers"
          sub={`Speedup T(1) / T(m) per policy (trace workload, durations x${e.scale}). The dashed line is ideal linear speedup.`}
          note="Efficiency and the Karp-Flatt serial fraction are in the table."
        >
          <LineChart
            series={Array.from(new Set(e.scaling.map((s) => s.policy))).map((p) => ({
              label: p,
              points: e.scaling.filter((s) => s.policy === p).map((s) => ({ x: s.workers, y: s.speedup })),
            }))}
            diagonal="ideal (linear)"
            xLabel="workers"
            yLabel="speedup"
            yFormat={(v) => v.toFixed(0)}
            ariaLabel="Speedup versus number of workers"
          />
          <TableView
            rows={e.scaling}
            cols={[
              { key: "p", label: "policy", get: (r) => r.policy },
              { key: "w", label: "workers", num: true, get: (r) => r.workers },
              { key: "s", label: "speedup", num: true, get: (r) => r.speedup },
              { key: "e", label: "efficiency", num: true, get: (r) => r.efficiency },
              { key: "k", label: "Karp-Flatt", num: true, get: (r) => r.karp_flatt ?? "" },
            ]}
          />
        </Card>
      ) : (
        <Pending what="E3: scaling from 1 to 16 workers" file="data/estimation/results/ds/e3_scaling.json" />
      )}
      {ok(real) ? (
        <Card title="E3 on the real API" sub={`${real.n_tasks} tasks against Planetary Computer (real workload): whether the trace's scaling holds once the network and the external API are shared.`}>
          <TableView rows={real.rows} cols={gridCols} open />
        </Card>
      ) : (
        <Pending what="E3 confirmatory run on the real API" file="data/estimation/results/ds/e3_real.json" />
      )}
    </>
  );
}

function MultiNode({ d }: { d: SystemsData }) {
  const e = d.jobs.e4;
  if (!ok(e)) return <Pending what="E4: coordinator and workers on two machines" file="data/estimation/results/ds/e4_multinode_trace.json" />;
  return (
    <>
      {Object.entries(e).map(([kind, v]) => (
        <Card
          key={kind}
          wide
          title={`E4: two machines over Tailscale (${kind})`}
          sub={`Coordinator on the home PC, ${String(v.nodes.pc_workers ?? "")} workers there and ${String(v.nodes.laptop_workers ?? "")} on the laptop, bearer token on every request. Tasks completed by each machine.`}
          note="Leases and heartbeats cross a real network here; the laptop's workers pay the Tailscale round trip on every lease and upload."
        >
          <ColumnChart
            categories={v.rows.map((r) => r.policy)}
            series={[
              { label: "done on PC", values: v.rows.map((r) => r.done_pc.mean) },
              { label: "done on laptop", values: v.rows.map((r) => r.done_laptop.mean) },
            ]}
            format={(x) => x.toFixed(0)}
            yLabel="tasks"
            ariaLabel="Tasks done per machine by policy"
          />
          <TableView
            rows={v.rows}
            cols={[
              { key: "p", label: "policy", get: (r) => r.policy },
              { key: "n", label: "trials", num: true, get: (r) => r.trials },
              { key: "t", label: "tasks", num: true, get: (r) => r.n_tasks },
              { key: "m", label: "makespan s", num: true, get: (r) => pm(r.makespan_s) },
              { key: "th", label: "tasks/s", num: true, get: (r) => pm(r.throughput, 1) },
              { key: "l", label: "busy max/mean", num: true, get: (r) => pm(r.lambda_busy, 3) },
              { key: "f", label: "failed", num: true, get: (r) => pm(r.failed, 0) },
              { key: "a", label: "auth enforced", get: (r) => (r.auth_enforced ? "yes" : "no") },
            ]}
          />
        </Card>
      ))}
    </>
  );
}

/* ------------------------------------------------------------------ ledger */

function L1({ L }: { L: NonNullable<Extract<SystemsData["ledger"], { l1: unknown }>> }) {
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
      <Card
        title="L1: commit throughput as clients are added"
        sub="Separate processes on one machine, fsync on, a fresh cluster per trial. A commit needs a majority to write the entry to disk."
        note="Throughput grows with clients because requests that arrive during one replication round trip leave together in the next batch (group commit)."
      >
        <LineChart
          series={ns.map((n) => ({ label: `${n} replicas`, points: proc.filter((r) => r.nodes === n).map((r) => ({ x: r.clients, y: r.throughput_ops_s_mean })) }))}
          xLabel="concurrent clients"
          yLabel="commits per second"
          ariaLabel="Commit throughput versus clients"
        />
        <TableView rows={proc} cols={l1cols} />
      </Card>
      <Card
        title="L1 in docker, with network delay"
        sub="Each replica in its own container; tc netem adds delay on every container's egress, so a commit costs at least 3 x the delay more."
        note="With 10 ms of delay the median sits near the 30 ms floor; more clients raise throughput, not latency, because they share batches."
      >
        <ColumnChart
          categories={clients.map((c) => `${c} client${c > 1 ? "s" : ""}`)}
          series={[
            { label: "0 ms delay", values: clients.map((c) => d0.find((r) => r.nodes === 3 && r.clients === c)?.latency_ms_p50 ?? null) },
            { label: "10 ms delay", values: clients.map((c) => d10.find((r) => r.nodes === 3 && r.clients === c)?.latency_ms_p50 ?? null) },
          ]}
          format={(v) => v.toFixed(1)}
          yLabel="median commit latency, 3 replicas (ms)"
          ariaLabel="Median commit latency in docker with and without network delay"
        />
        <TableView rows={[...d0, ...d10]} cols={[{ key: "d", label: "delay ms", num: true, get: (r: L1Row) => r.netem_delay_ms ?? 0 }, ...l1cols]} />
      </Card>
    </>
  );
}

function L2({ L }: { L: NonNullable<Extract<SystemsData["ledger"], { l2: unknown }>> }) {
  const rows = L.l2.filter((r) => r.run.endsWith("_r2"));
  const use = rows.length ? rows : L.l2;
  const label = (r: L2Row) => `${r.nodes} replicas, timeout ${r.election_min_ms} to ${r.election_max_ms} ms`;
  return (
    <Card
      title="L2: electing a new leader after a SIGKILL"
      sub="Time from killing the leader to the new leader's own record of winning, and to the next committed write from a client that still believed in the old leader."
      takeaway="Failover is one election timeout plus one vote round trip. Shorter timeouts fail over faster but split votes more often, which costs another full timeout."
    >
      <HBarChart
        categories={use.map(label)}
        series={[
          { label: "new leader, mean ms", values: use.map((r) => r.time_to_leader_ms?.mean ?? null) },
          { label: "next commit, p95 ms", values: use.map((r) => r.time_to_commit_ms?.p95 ?? null) },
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
    </Card>
  );
}

function L3({ L }: { L: NonNullable<Extract<SystemsData["ledger"], { l3: unknown }>> }) {
  const keys = Object.keys(L.l3).sort().reverse();
  const row = (label: string, f: (v: (typeof L.l3)[string]) => ReactNode) => (
    <tr key={label}>
      <td>{label}</td>
      {keys.map((k) => (
        <td key={k} className="num">
          {f(L.l3[k])}
        </td>
      ))}
    </tr>
  );
  const c = (v: (typeof L.l3)[string], k: string) => {
    const x = v.counts[k];
    return Array.isArray(x) ? x.join(", ") : x ?? "";
  };
  return (
    <Card
      wide
      title="L3: safety under chaos"
      sub="Minutes of random SIGKILLs and restarts (at most f replicas down at once, leaders included) under constant client load, then 30 s with a majority down."
      takeaway="Not one acknowledged write was lost or changed. With a majority down nothing was acknowledged; the survivors' commit index stood still, and writes resumed within a second of the majority returning."
    >
      <div className="table-scroll">
        <table>
          <thead>
            <tr>
              <th />
              {keys.map((k) => (
                <th key={k} className="num">
                  {k.replace("N", "")} replicas
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {row("chaos phase (s)", (v) => v.chaos_s)}
            {row("SIGKILLs (of the leader)", (v) => `${c(v, "kills")} (${c(v, "leader_kills")})`)}
            {row("requests / acknowledged", (v) => `${c(v, "requests_total")} / ${c(v, "acknowledged")}`)}
            {row("acknowledged writes missing or changed", (v) => <b>{c(v, "acknowledged_writes_missing_or_changed")}</b>)}
            {row("(party, nonce) twice in the chain", (v) => c(v, "party_nonce_appearing_twice_in_chain"))}
            {row("retries answered as duplicates", (v) => c(v, "duplicate_answers"))}
            {row("replicas with identical chain head", (v) => c(v, "replicas_with_identical_chain_head"))}
            {row("majority down: requests sent / acknowledged", (v) => `${c(v, "majority_down_requests_sent")} / ${c(v, "majority_down_requests_sent_and_acked_before_recovery")}`)}
            {row("first ack after the majority returned (s)", (v) => (typeof v.counts.first_ack_after_recovery_s === "number" ? v.counts.first_ack_after_recovery_s.toFixed(2) : ""))}
            {row("final term", (v) => c(v, "final_term"))}
            {row("audit afterwards: entries replayed, findings", (v) => `${v.audit_entries}, ${v.audit_findings}`)}
          </tbody>
        </table>
      </div>
    </Card>
  );
}

function L4({ L }: { L: NonNullable<Extract<SystemsData["ledger"], { l4: unknown }>> }) {
  const A = L.l4.A;
  const B = L.l4.B;
  const C = L.l4.C;
  const names: Record<string, string> = { flip: "flip one hex digit of a signed digest", swap: "swap two validly signed entries", resign: "insider re-signs its own entry" };
  const outcome = (k: string) => {
    const v = C?.[k] as Record<string, unknown> | undefined;
    if (!v) return "";
    if ("http" in v) return `${v.http}${v.error ? ` ${v.error}` : ""}${v.state_machine_result ? `, state machine: ${v.state_machine_result}` : ""}`;
    return JSON.stringify(v).slice(0, 80);
  };
  return (
    <>
      <Card
        wide
        title="L4: tampering that Raft cannot see, and the audit that does"
        sub="A follower's log edited on disk, keeping each entry's Raft index and term (all that Raft's consistency check compares). Then 10 new writes, then the audit."
        takeaway="Raft never noticed and kept committing in every trial; the audit named exactly the edited replica and entries every time, including the two edits whose signatures still verify."
      >
        <div className="table-scroll">
          <table>
            <thead>
              <tr>
                <th>attack (follower stopped, edited, restarted)</th>
                <th className="num">trials</th>
                <th className="num">Raft noticed</th>
                <th className="num">commits continued</th>
                <th className="num">audit named replica and index</th>
                <th>signature of edited copy</th>
                <th className="num">audit ms</th>
              </tr>
            </thead>
            <tbody>
              {A.map((a) => (
                <tr key={a.attack}>
                  <td>{names[a.attack] ?? a.attack}</td>
                  <td className="num">{a.trials}</td>
                  <td className="num">{a.raft_noticed}</td>
                  <td className="num">{a.commits_continued}</td>
                  <td className="num">
                    <b>{a.attributed}</b>
                  </td>
                  <td>{(a.signature_valid ?? []).map((x) => (x === "True" ? "valid" : "invalid")).join(", ")}</td>
                  <td className="num">{st(a.audit_ms, 1)}</td>
                </tr>
              ))}
              <tr>
                <td>edit while the follower runs, auditor every {B.period_s} s</td>
                <td className="num">{B.trials}</td>
                <td className="num">0</td>
                <td className="num">{B.trials}</td>
                <td className="num">
                  <b>{B.attributed}</b>
                </td>
                <td>invalid</td>
                <td className="num">detected after {st(B.detection_ms)}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </Card>
      <Card title="Forgery and protocol rules" sub={`Requests that break a rule, ${L.l4.C_trials} trials with identical outcomes. HTTP status and the refusal code.`}>
        <dl className="kv">
          <dt>request signed with an unregistered key</dt>
          <dd>{outcome("forged_via_api")}</dd>
          <dt>body edited after signing</dt>
          <dd>{outcome("edited_after_signing_via_api")}</dd>
          <dt>forged request injected by a leader into the Raft log</dt>
          <dd>{outcome("forged_injected_by_leader")}</dd>
          <dt>reveal with a wrong digest</dt>
          <dd>{outcome("reveal_wrong_digest")}</dd>
          <dt>commit after the reveal</dt>
          <dd>{outcome("commit_after_reveal")}</dd>
          <dt>model owner tries to seal</dt>
          <dd>{outcome("model_owner_tries_to_seal")}</dd>
        </dl>
        <p className="note">An injected forgery is committed by Raft but refused by every replica&apos;s state machine, so it never enters the chain.</p>
      </Card>
      <Card title="Audit cost grows with the log" sub="Wall time of one full audit of 3 replicas (hash every line, compare, replay every signature), online over HTTP and offline from the data directories.">
        <LineChart
          series={[
            { label: "online", points: L.l4.D.map((x) => ({ x: x.log_entries, y: x.online_ms })) },
            { label: "offline", points: L.l4.D.map((x) => ({ x: x.log_entries, y: x.offline_ms })) },
          ]}
          xFormat={(v) => v.toLocaleString("en-US")}
          yFormat={(v) => `${(v / 1000).toFixed(1)} s`}
          xLabel="log entries"
          yLabel="audit wall time"
          ariaLabel="Audit wall time versus log length"
        />
      </Card>
    </>
  );
}

function L5({ L }: { L: NonNullable<Extract<SystemsData["ledger"], { l5: unknown }>> }) {
  const l = L.l5;
  return (
    <Card
      wide
      title="L5: one ledger across two machines"
      sub="Two replicas on the home PC, one on the laptop, over Tailscale. Where the leader sits decides what a commit costs: a PC leader finds its majority without leaving the PC."
      note={
        l.final_audit
          ? `Final cross-machine audit: ${l.final_audit.entries_replayed.toLocaleString("en-US")} entries replayed, ${l.final_audit.n_findings} findings, ok = ${l.final_audit.ok}.`
          : undefined
      }
    >
      <div className="table-scroll">
        <table>
          <thead>
            <tr>
              <th>leader on</th>
              <th className="num">clients</th>
              <th className="num">windows</th>
              <th className="num">with leader change</th>
              <th className="num">commits/s</th>
              <th className="num">p50 ms</th>
              <th className="num">p95 ms</th>
            </tr>
          </thead>
          <tbody>
            {l.latency.map((r, i) => (
              <tr key={i}>
                <td>
                  {r.leader_on} ({r.leader})
                </td>
                <td className="num">{r.clients}</td>
                <td className="num">{r.trials}</td>
                <td className="num">{r.trials_with_leader_change}</td>
                <td className="num">
                  {r.throughput_ops_s_mean.toFixed(1)} ± {r.throughput_ops_s_sd.toFixed(1)}
                </td>
                <td className="num">{r.latency_ms_p50.toFixed(2)}</td>
                <td className="num">{r.latency_ms_p95.toFixed(2)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="note">
        Failover across machines ({l.failover_trials} leader kills): new leader seen after {st(l.failover_leader_ms)} ms, next commit after {st(l.failover_commit_ms)} ms
        (p50 after a laptop-leader kill {l.by_location.laptop?.p50?.toFixed(0) ?? "n/a"} ms, after a PC-leader kill {l.by_location.pc?.p50?.toFixed(0) ?? "n/a"} ms).
      </p>
    </Card>
  );
}

export function Systems({ data }: { data: SystemsData }) {
  const L = ok(data.ledger) ? data.ledger : null;
  return (
    <main>
      <Section
        id="overview"
        title="Overview"
        sub={
          <>
            Two distributed systems carry the research: a job engine that farms the satellite feature extraction out to many worker processes, and a replicated,
            signed ledger that keeps the blind benchmark honest. These are their measured results; the <a href="../lab/">live lab</a> lets you break them yourself.
          </>
        }
      >
        <Overview d={data} />
      </Section>
      <Section
        id="jobs"
        title="Job engine"
        sub="A coordinator hands out task leases over HTTP, a failure detector re-queues the work of silent workers, a write-ahead log survives a coordinator kill, and five scheduling policies place the tasks. Trace runs replay the measured latencies faster (no network calls); real runs call the external API."
      >
        <div className="grid two">
          <Calibration d={data} />
          <Scheduling d={data} />
          <Faults d={data} />
          <Scaling d={data} />
          <MultiNode d={data} />
        </div>
      </Section>
      <Section
        id="ledger"
        title="Replicated ledger"
        sub="Raft (written for this project) orders Ed25519-signed protocol steps across replicas; accepted entries form a SHA-256 hash chain; a cross-replica audit catches content edits that Raft cannot see. All replicas and clients were separate OS processes."
      >
        {L ? (
          <div className="grid two">
            <L1 L={L} />
            <L2 L={L} />
            <L3 L={L} />
            <L4 L={L} />
            <L5 L={L} />
          </div>
        ) : (
          <Pending what="Ledger experiments L1 to L5" file="data/estimation/results/ds/ledger/summary.json" />
        )}
      </Section>
      <section className="block">
        <div className="wrap">
          <p className="note">
            Numbers exported {data.generated_utc} from {data.files.length} files in <code>data/estimation/results/ds/</code> by{" "}
            <code>dashboard/scripts/export_systems.py</code>. Mean ± SD over trials unless marked.
          </p>
        </div>
      </section>
    </main>
  );
}
