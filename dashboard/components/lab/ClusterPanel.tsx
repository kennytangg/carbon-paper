"use client";

import { useState } from "react";
import { Segmented } from "@/components/charts";
import { Badge, Bar, Btn, Concept, Fact, NoticeLine, fmt, type Tone } from "./bits";
import { Timeline } from "./Timeline";
import type { Act, Notice } from "./useLab";
import type { ClusterView, Snapshot, WorkerView } from "./types";

const POLICIES = [
  { value: "affinity", label: "affinity + stealing", kind: "dynamic", text: "Home queues by consistent hashing, so a worker keeps seeing the same scenes. An idle worker steals half of the most loaded queue, from its tail." },
  { value: "queue", label: "shared queue", kind: "dynamic", text: "One FIFO for everybody: any idle worker takes the next task. Perfect balance, no scene locality." },
  { value: "lpt", label: "LPT", kind: "static", text: "Graham's longest-processing-time rule: buckets sorted by expected cost, each placed on the least loaded worker, once." },
  { value: "ring", label: "hash ring", kind: "static", text: "Buckets on a consistent-hash ring with 64 virtual nodes. Stable placement; a dead worker's buckets move to its ring successors only." },
  { value: "tile", label: "whole tiles", kind: "static", text: "Whole 0.5 degree tiles by consistent hashing, never split: best locality, and one hot tile can keep one worker busy long after the others finish." },
] as const;
type Policy = (typeof POLICIES)[number]["value"];

function workerState(w: WorkerView): { tone: Tone; label: string } {
  if (w.process_alive && w.coordinator_alive) return { tone: "good", label: w.leases > 0 ? "working" : "idle" };
  if (!w.process_alive && w.coordinator_alive) return { tone: "warn", label: "killed, not detected yet" };
  if (!w.process_alive) return { tone: "bad", label: "declared dead" };
  return { tone: "info", label: "registering" };
}

export function ClusterPanel({ snap, act, pending, notice }: { snap: Snapshot; act: Act; pending: string | null; notice: Notice | null }) {
  const c = snap.cluster;
  const [policy, setPolicy] = useState<Policy>("affinity");
  const job = c.job;
  const running = job?.state === "running";
  const cool = snap.guards.destructive_cooldown_s;
  const coordUp = c.coordinator.alive && c.coordinator.restart_in_s == null;
  const alive = c.workers.filter((w) => w.process_alive).length;
  const bound = { lo: c.coordinator.lease_ttl_s - c.coordinator.heartbeat_s, hi: c.coordinator.dead_after_s + c.coordinator.sweep_s };
  const pol = POLICIES.find((p) => p.value === policy)!;

  return (
    <section className="lab-section" aria-labelledby="jobs-h">
      <div className="lab-head">
        <h2 id="jobs-h">Job engine: leases, failure detection, write-ahead log</h2>
        <p className="section-sub">
          A coordinator and {c.settings.workers} worker processes from <code>distributed/cluster</code>. A job is {c.settings.tasks} satellite
          feature-extraction tasks whose durations are drawn from the measured Planetary Computer latencies (trace workload, durations x
          {c.settings.time_scale}, no external calls). Workers pull leases over HTTP; every kill below is a real <code>SIGKILL</code> of a real process.
        </p>
      </div>

      <div className="grid lab-two">
        <div className="card">
          <h3>Run a job</h3>
          <p className="sub">Pick how tasks are placed on workers, then start. One job runs at a time; each job gets fresh worker processes (cold caches).</p>
          <Segmented label="Scheduling policy" value={policy} onChange={(v) => setPolicy(v as Policy)} options={POLICIES.map((p) => ({ value: p.value, label: p.label }))} />
          <p className="policy-note">
            <Badge tone={pol.kind === "dynamic" ? "info" : "plain"}>{pol.kind}</Badge> {pol.text}
          </p>
          <div className="btn-row">
            <Btn kind="primary" busy={pending === "cluster:submit"} disabled={running || !coordUp || c.busy || pending != null} onClick={() => act("cluster:submit", "/cluster/jobs", { policy })}>
              Run job ({pol.label})
            </Btn>
            <Btn kind="danger" busy={pending === "cluster:coord"} disabled={!coordUp || cool > 0 || pending != null} onClick={() => act("cluster:coord", "/cluster/coordinator/kill")}
              title="SIGKILL the coordinator; it restarts on the same data directory and replays its write-ahead log">
              Kill coordinator
            </Btn>
          </div>
          <NoticeLine notice={notice} prefix="cluster" />
          {job ? (
            <div className="job-box">
              <div className="job-line">
                <b>{job.id}</b> <Badge tone={running ? "info" : "good"}>{running ? "running" : "finished"}</Badge> <span className="muted">policy {job.policy}</span>
              </div>
              <Bar value={job.done} max={job.n_tasks} tone={running ? "info" : "good"} label={`${job.done} of ${job.n_tasks} tasks done`} />
              <div className="facts">
                <Fact label="done" value={`${job.done} / ${job.n_tasks}`} />
                <Fact label={running ? "elapsed" : "makespan"} value={fmt.s(running ? job.elapsed_s : job.makespan_s ?? job.elapsed_s)} />
                <Fact label="leased now" value={job.leased} />
                <Fact label="re-issued leases" value={job.counters.reissued_leases ?? 0} hint="leases handed out again after an expiry or a death (at-least-once delivery)" />
                <Fact label="duplicates / conflicts" value={`${job.counters.duplicate_uploads ?? 0} / ${job.counters.duplicate_conflicts ?? 0}`} hint="late uploads of a task already stored, compared digest to digest; conflicts must stay 0" />
                <Fact label="steals" value={`${job.steal_events ?? 0} (${job.stolen_tasks ?? 0} tasks)`} />
                <Fact label="scene cache hits" value={fmt.pct(job.scene_hit_rate)} />
                <Fact label="busy max / mean" value={job.lambda_busy?.toFixed(2) ?? "n/a"} hint="load imbalance: 1.00 means every worker was busy equally long" />
              </div>
            </div>
          ) : (
            <p className="muted">No job yet. Start one, then kill a worker while it runs.</p>
          )}
        </div>

        <CoordinatorCard c={c} />
      </div>

      <div className="worker-grid">
        {c.workers.map((w) => (
          <WorkerCard key={w.id} w={w} c={c} act={act} pending={pending} cool={cool} lastAlive={alive <= 1} />
        ))}
      </div>

      {job && (
        <div className="card">
          <h3>Timeline of {job.id}</h3>
          <p className="sub">
            Tasks stored over time. A kill shows as a red mark; the shaded part is the silence before the failure detector declares the worker dead
            (bound {bound.lo.toFixed(1)} to {bound.hi.toFixed(1)} s); the dashed blue mark is the first lease handed to another worker.
          </p>
          <Timeline job={job} bound={bound} />
        </div>
      )}

      {c.history.length > 0 && <History c={c} />}

      <div className="grid lab-two">
        <Concept title="Leases and the failure detection bound">
          <p>
            A task is handed out as a <b>lease</b> valid for {c.coordinator.lease_ttl_s} s. Each worker heartbeats every {c.coordinator.heartbeat_s} s on its own
            coroutine and the coordinator renews exactly the leases it lists. A sweeper runs every {c.coordinator.sweep_s} s: a worker silent for longer than{" "}
            {c.coordinator.dead_after_s} s is declared dead, its leases are voided and its queued tasks re-placed. After a kill the last heartbeat is between 0 and{" "}
            {c.coordinator.heartbeat_s} s old, so detection lands between {bound.lo.toFixed(1)} and {bound.hi.toFixed(1)} s. The kill is never reported to the
            scheduler; the coordinator has to notice the silence on its own.
          </p>
        </Concept>
        <Concept title="At-least-once delivery, idempotent results">
          <p>
            An expired lease is handed out again even if its holder was only slow, so a task can run twice (<b>at-least-once</b>). Results are{" "}
            <b>idempotent</b>: the worker uploads the canonical bytes and their SHA-256, the coordinator re-hashes them, writes the file under the task&apos;s
            content address with an atomic rename, and only then logs <code>done</code>. The first verified upload wins; a later one is counted as a duplicate and
            compared digest to digest. The store therefore sees each task exactly once in effect.
          </p>
        </Concept>
        <Concept title="Write-ahead log and recovery">
          <p>
            Every transition (job, lease, requeue, done, worker death) is appended to <code>wal.jsonl</code> before the request that caused it is answered. A
            SIGKILL loses nothing that was flushed. On restart the coordinator replays the log, reconciles it with the result store (the ground truth for
            completion), re-places pending work and gives outstanding leases one grace window, while workers keep finished results in memory and retry the upload.
          </p>
        </Concept>
        <Concept title="Consistent hashing vs LPT vs work stealing">
          <p>
            Static policies decide placement once. <b>Consistent hashing</b> (ring, tile) keeps a scene on the same worker (cache hits) and moves only a dead
            worker&apos;s share, but cannot react to uneven task sizes. <b>LPT</b> balances expected cost (within 4/3 of optimal in theory) but its estimates are
            per sensor, not per task. <b>Work stealing</b> (affinity) starts from the hashed placement for locality and lets idle workers take work from the
            tail of the busiest queue, so it keeps locality and balance. Compare the makespans in the table above.
          </p>
        </Concept>
      </div>
    </section>
  );
}

function CoordinatorCard({ c }: { c: ClusterView }) {
  const co = c.coordinator;
  const tone: Tone = co.alive && co.reachable ? "good" : co.restart_in_s != null ? "bad" : "warn";
  const label = co.alive && co.reachable ? "running" : co.restart_in_s != null ? `down: restarting in ${Math.ceil(co.restart_in_s)} s` : co.alive ? "starting" : "down";
  return (
    <div className={`card node-card ${tone === "bad" ? "is-bad" : ""}`}>
      <div className="card-top">
        <h3>Coordinator</h3>
        <Badge tone={tone}>{label}</Badge>
      </div>
      <p className="sub">Holds jobs, leases and the failure detector. One process; its state survives a kill through the write-ahead log.</p>
      <div className="facts">
        <Fact label="pid" value={co.pid ?? "none"} />
        <Fact label="uptime" value={co.uptime_s != null ? fmt.s(co.uptime_s, 0) : "n/a"} />
        <Fact label="WAL appends" value={fmt.n(co.wal.records)} hint="records this process has appended since it started (the replayed ones are in the box below)" />
        <Fact label="WAL size" value={fmt.bytes(co.wal.bytes)} />
        <Fact label="fsync policy" value={co.wal.fsync ?? "batch"} hint="write + flush per record; fsync every 50 ms when dirty" />
        <Fact label="restarts" value={co.restarts} />
      </div>
      {co.boot && (
        <p className={`boot ${co.boot.replayed_records > 0 ? "replayed" : ""}`}>
          Last start: replayed <b>{co.boot.replayed_records}</b> log records in {(co.boot.replay_s * 1000).toFixed(1)} ms
          {co.boot.torn_lines ? `, ${co.boot.torn_lines} torn line skipped` : ""}; reconciliation with the result store: {co.boot.reconcile.lost} lost,{" "}
          {co.boot.reconcile.found} found.
        </p>
      )}
      <p className="muted small">
        Lease TTL {co.lease_ttl_s} s · heartbeat {co.heartbeat_s} s · dead after {co.dead_after_s} s · sweep {co.sweep_s} s · data generation {co.generation} (
        {co.jobs_in_generation} jobs)
      </p>
    </div>
  );
}

function WorkerCard({ w, c, act, pending, cool, lastAlive }: { w: WorkerView; c: ClusterView; act: Act; pending: string | null; cool: number; lastAlive: boolean }) {
  const s = workerState(w);
  const age = w.last_heartbeat_age_s;
  const dead = c.coordinator.dead_after_s;
  return (
    <div className={`card wcard tone-${s.tone}`}>
      <div className="card-top">
        <h3>{w.id}</h3>
        <Badge tone={s.tone}>{s.label}</Badge>
      </div>
      <div className="hb">
        <span>heartbeat age</span>
        <b>{age != null ? `${age.toFixed(1)} s` : "n/a"}</b>
      </div>
      <Bar value={age ?? 0} max={dead} tone={age != null && age > dead ? "bad" : age != null && age > c.coordinator.heartbeat_s * 1.5 ? "warn" : "good"} label={`heartbeat age ${age ?? "unknown"} s of ${dead} s`} />
      <div className="facts">
        <Fact label="pid" value={w.pid ?? "none"} />
        <Fact label="leases held" value={w.leases} />
        <Fact label="queue" value={w.queue ?? (c.job?.queues?.shared != null ? "shared" : "n/a")} />
        <Fact label="tasks done" value={w.done} />
        <Fact label="cache hit rate" value={fmt.pct(w.hit_rate)} hint={`${w.hits} hits, ${w.misses} misses in this job`} />
        <Fact label="times killed" value={w.deaths} />
      </div>
      {w.heal_in_s != null && <p className="muted small">Auto-restart in {Math.ceil(w.heal_in_s)} s if nobody restarts it.</p>}
      <div className="btn-row">
        <Btn kind="danger" busy={pending === `cluster:kill:${w.id}`} disabled={!w.process_alive || lastAlive || cool > 0 || pending != null} onClick={() => act(`cluster:kill:${w.id}`, `/cluster/workers/${w.id}/kill`)}>
          Kill
        </Btn>
        <Btn busy={pending === `cluster:restart:${w.id}`} disabled={cool > 0 || pending != null} onClick={() => act(`cluster:restart:${w.id}`, `/cluster/workers/${w.id}/restart`)}>
          {w.process_alive ? "Restart" : "Start"}
        </Btn>
      </div>
    </div>
  );
}

function History({ c }: { c: ClusterView }) {
  return (
    <div className="card">
      <h3>Recent jobs</h3>
      <p className="sub">Same {c.settings.tasks} tasks and the same task sizes in every job (seed fixed), so the policies can be compared directly. Kills lengthen a job.</p>
      <div className="table-scroll">
        <table>
          <thead>
            <tr>
              <th>job</th>
              <th>policy</th>
              <th className="num">makespan</th>
              <th className="num">tasks/s</th>
              <th className="num">cache hits</th>
              <th className="num">busy max/mean</th>
              <th className="num">re-issued</th>
              <th className="num">duplicates</th>
              <th className="num">kills (w / c)</th>
            </tr>
          </thead>
          <tbody>
            {c.history.map((h) => (
              <tr key={h.id}>
                <td>{h.id}</td>
                <td>{h.policy}</td>
                <td className="num">{fmt.s(h.makespan_s)}</td>
                <td className="num">{h.throughput?.toFixed(2) ?? "n/a"}</td>
                <td className="num">{fmt.pct(h.scene_hit_rate)}</td>
                <td className="num">{h.lambda_busy?.toFixed(2) ?? "n/a"}</td>
                <td className="num">{h.reissued_leases ?? 0}</td>
                <td className="num">
                  {h.duplicate_uploads ?? 0}
                  {h.duplicate_conflicts ? ` (${h.duplicate_conflicts} conflicts)` : ""}
                </td>
                <td className="num">
                  {h.worker_kills} / {h.coordinator_kills}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
