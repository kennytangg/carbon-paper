"use client";

import { useState } from "react";
import { CourseTag } from "@/components/CourseTag";
import { DetailsToggle } from "@/components/Details";
import { Btn, IconBtn, fmt, workerColor } from "./bits";
import { TaskGrid } from "./TaskGrid";
import { Timeline } from "./Timeline";
import type { Act, KillMark, Line, Notice, TaskGrid as Grid } from "./useLab";
import type { ClusterView, Snapshot, WorkerView } from "./types";

const POLICIES = [
  { value: "affinity", tip: "Consistent-hash home queues; an idle worker steals half of the busiest queue's tail" },
  { value: "queue", tip: "One shared FIFO: perfect balance, no scene locality" },
  { value: "lpt", tip: "Longest processing time first, each bucket placed once on the least loaded worker" },
  { value: "ring", tip: "Consistent-hash ring, 64 virtual nodes, static" },
  { value: "tile", tip: "Whole 0.5 degree tiles by consistent hashing, never split" },
] as const;
export type Policy = (typeof POLICIES)[number]["value"];

type WState = { cls: "ok" | "idle" | "warn" | "bad" | "plain"; label: string; sub?: string };

function workerState(w: WorkerView, k: KillMark | undefined, now: number, job: boolean): WState {
  if (w.process_alive && w.coordinator_alive) return w.leases > 0 || (job && (w.running ?? 0) > 0) ? { cls: "ok", label: "running" } : { cls: "idle", label: "idle" };
  if (!w.process_alive && w.coordinator_alive) return { cls: "warn", label: "killed", sub: k ? `not detected ${(now - k.t_kill).toFixed(1)}s` : "not detected" };
  if (!w.process_alive) {
    return { cls: "bad", label: "dead", sub: k?.detect_s != null ? `detected in ${k.detect_s.toFixed(2)} s` : "declared dead" };
  }
  return { cls: "plain", label: "starting" };
}

function Kpi({ k, v, tip, wide }: { k: string; v: string; tip?: string; wide?: boolean }) {
  return (
    <div className={`kp${wide ? " wide" : ""}`} title={tip}>
      <span className="lbl">{k}</span>
      <b>{v}</b>
    </div>
  );
}

export function JobEngine({
  snap,
  act,
  pending,
  notice,
  grid,
  kills,
  line,
  policy,
  setPolicy,
}: {
  snap: Snapshot | null;
  act: Act;
  pending: string | null;
  notice: Notice | null;
  grid: Grid;
  kills: Record<string, KillMark>;
  line: Line | null;
  policy: Policy;
  setPolicy: (p: Policy) => void;
}) {
  const [open, setOpen] = useState(false);
  const c = snap?.cluster ?? null;
  const job = c?.job ?? null;
  const running = job?.state === "running";
  const cool = snap?.guards.destructive_cooldown_s ?? 0;
  const coordUp = !!c && c.coordinator.alive && c.coordinator.restart_in_s == null;
  const n = job?.n_tasks ?? (grid.keys.length || c?.settings.tasks || 203);
  const killed = new Set<number>();
  c?.workers.forEach((w, i) => {
    if (!w.process_alive) killed.add(i);
  });
  const tps = job ? job.throughput_tasks_per_s ?? (job.elapsed_s > 0 ? job.done / job.elapsed_s : null) : null;
  const status = statusLine(notice, line, c);

  return (
    <section className="col col-jobs" aria-label="Job engine">
      <div className="phead">
        <span className="lbl col-title">Job engine</span>
        <DetailsToggle open={open} onToggle={() => setOpen(!open)} />
        <CourseTag course="ds" />
      </div>
      {open && <JobDetails c={c} />}
      <div className="ctrl">
        <div className="seg" role="group" aria-label="Scheduling policy">
          {POLICIES.map((p) => (
            <button key={p.value} type="button" aria-pressed={p.value === policy} title={p.tip} onClick={() => setPolicy(p.value)}>
              {p.value}
            </button>
          ))}
        </div>
        <Btn kind="primary" busy={pending === "cluster:submit"} disabled={!c || running || !coordUp || c.busy || pending != null} onClick={() => act("cluster:submit", "/cluster/jobs", { policy })} title={`Run ${n} tasks with ${policy}`}>
          Run job
        </Btn>
        <Btn kind="danger" busy={pending === "cluster:coord"} disabled={!coordUp || cool > 0 || pending != null} onClick={() => act("cluster:coord", "/cluster/coordinator/kill")} title="SIGKILL the coordinator; it restarts on the same data directory and replays its write-ahead log">
          Kill coordinator
        </Btn>
        <Coordinator c={c} />
      </div>

      <div className={`kpis${snap ? " reveal" : ""}`}>
        <div className="kp done" title="Tasks stored">
          <span className="lbl">Done</span>
          <b>
            {job ? job.done : 0}
            <small>/{n}</small>
          </b>
          <div className="pbar">
            <div style={{ width: `${job ? (100 * job.done) / Math.max(1, job.n_tasks) : 0}%` }} className={job && !running ? "fin" : ""} />
          </div>
        </div>
        <Kpi k={running || !job ? "Elapsed" : "Makespan"} v={job ? fmt.s(running ? job.elapsed_s : job.makespan_s ?? job.elapsed_s) : "n/a"} />
        <Kpi k="Tasks/s" v={tps != null ? tps.toFixed(2) : "n/a"} />
        <Kpi k="Busy max/mean" wide v={job?.lambda_busy != null ? job.lambda_busy.toFixed(2) : "n/a"} tip="Load imbalance: busiest worker's busy time over the mean; 1.00 is perfectly even" />
        <Kpi k="Scene hits" v={fmt.pct(job?.scene_hit_rate)} tip="Tasks whose satellite scene was already open on that worker" />
        <Kpi k="Re-issued" v={job ? String(job.counters.reissued_leases ?? 0) : "n/a"} tip="Leases handed out again after an expiry or a worker death" />
        <Kpi k="Dup/conflict" wide v={job ? `${job.counters.duplicate_uploads ?? 0}/${job.counters.duplicate_conflicts ?? 0}` : "n/a"} tip="Late uploads of a stored task, compared digest to digest; conflicts must stay 0" />
      </div>

      <p className={`sline ${status.tone}`} role="status">
        {status.text}
      </p>

      <div className="tg-head">
        <span className="lbl">Tasks{job ? <span className="mono"> {job.id}</span> : null}</span>
        <span className="tg-legend">
          {(c?.workers ?? [0, 1, 2, 3].map((i) => ({ id: `w0${i}` }))).map((w, i) => (
            <span key={w.id}>
              <i style={{ background: workerColor(i) }} />
              {w.id}
            </span>
          ))}
          <span>
            <i className="lg-p" />
            pending
          </span>
          <span>
            <i className="lg-l" />
            leased
          </span>
          <span>
            <i className="lg-r" />
            re-issued
          </span>
        </span>
      </div>
      <TaskGrid grid={grid} killed={killed} placeholder={n || 203} />

      <div className="workers">
        {c
          ? c.workers.map((w, i) => <WorkerTile key={w.id} w={w} i={i} c={c} now={snap!.now} kill={kills[w.id]} act={act} pending={pending} cool={cool} running={running} />)
          : [0, 1, 2, 3].map((i) => <div key={i} className="wt sk-tile" />)}
      </div>

      <div className="tl-row">
        <div className="tl-box">
          <div className="tl-head">
            <span className="lbl">Done over time</span>
            <span className="tl-legend">
              <span>
                <i className="mk kill" />
                kill
              </span>
              <span>
                <i className="mk dead" />
                declared dead
              </span>
              <span>
                <i className="mk relet" />
                re-lease
              </span>
              <span>
                <i className="mk done" />
                done
              </span>
            </span>
          </div>
          <Timeline job={job} />
        </div>
        <Recent c={c} />
      </div>
    </section>
  );
}

function JobDetails({ c }: { c: ClusterView | null }) {
  const co = c?.coordinator;
  const ttl = co?.lease_ttl_s ?? 3;
  const hb = co?.heartbeat_s ?? 1;
  const sweep = co?.sweep_s ?? 0.1;
  return (
    <div className="dtl-body">
      <p>
        A coordinator hands each task to a worker as a lease valid for {ttl} s. Workers heartbeat every {hb} s; a worker silent for {ttl} s is declared
        dead, so a kill is detected {(ttl - hb).toFixed(1)} to {(ttl + sweep).toFixed(1)} s later, and its leases go to the survivors.
      </p>
      <p>A lease can be re-issued while its holder is only slow (at-least-once); uploads are content-addressed, so a duplicate never conflicts.</p>
      <p>Every transition is written to a write-ahead log before it is answered; a killed coordinator replays it and the job carries on.</p>
      <p>Squares: one per task, coloured by the worker that ran it. Policies: affinity = hashed home queues plus work stealing; queue = one shared FIFO; lpt = longest first; ring and tile = static consistent hashing.</p>
    </div>
  );
}

function statusLine(notice: Notice | null, line: Line | null, c: ClusterView | null): { text: string; tone: string } {
  if (notice && notice.key.startsWith("cluster") && !notice.ok && Date.now() - notice.at < 8000) return { text: notice.text, tone: "bad" };
  if (c && c.coordinator.restart_in_s != null) return { text: `coordinator down, restart in ${Math.ceil(c.coordinator.restart_in_s)} s`, tone: "bad" };
  if (line) return { text: line.text, tone: line.tone };
  if (c?.job) return { text: `${c.job.id}: ${c.job.policy}, ${c.job.state}`, tone: "plain" };
  return { text: c ? "ready" : "connecting", tone: "plain" };
}

function Coordinator({ c }: { c: ClusterView | null }) {
  if (!c) return <span className="coord sk-text" />;
  const co = c.coordinator;
  if (co.restart_in_s != null) return <span className="coord bad">coordinator down, back in {Math.ceil(co.restart_in_s)} s</span>;
  if (!co.alive || !co.reachable) return <span className="coord warn">coordinator starting</span>;
  const replay = co.boot && co.boot.replayed_records > 0 && (co.uptime_s ?? 99) < 60;
  return (
    <span className={`coord ${replay ? "ok" : ""}`} title={`pid ${co.pid}, lease TTL ${co.lease_ttl_s} s, heartbeat ${co.heartbeat_s} s, sweep ${co.sweep_s} s`}>
      {replay ? (
        <>
          WAL replay <b>{co.boot!.replayed_records}</b> rec, <b>{(co.boot!.replay_s * 1000).toFixed(1)}</b> ms
        </>
      ) : (
        <>
          coordinator <b>pid {co.pid}</b> WAL <b>{fmt.n(co.wal.records)}</b>
        </>
      )}
    </span>
  );
}

function WorkerTile({
  w,
  i,
  c,
  now,
  kill,
  act,
  pending,
  cool,
  running,
}: {
  w: WorkerView;
  i: number;
  c: ClusterView;
  now: number;
  kill: KillMark | undefined;
  act: Act;
  pending: string | null;
  cool: number;
  running: boolean;
}) {
  const s = workerState(w, kill, now, running);
  const age = w.last_heartbeat_age_s;
  const dead = c.coordinator.dead_after_s;
  const alive = c.workers.filter((x) => x.process_alive).length;
  const pct = age == null ? (w.process_alive ? 0 : 100) : Math.min(100, (age / dead) * 100);
  const hbTone = age == null ? (w.process_alive ? "ok" : "bad") : age > dead ? "bad" : age > c.coordinator.heartbeat_s * 1.6 ? "warn" : "ok";
  return (
    <div className={`wt ${s.cls}`} title={w.heal_in_s != null ? `Restarts by itself in ${Math.ceil(w.heal_in_s)} s` : undefined}>
      <div className="wt-top">
        <i className="sw" style={{ background: workerColor(i) }} />
        <b className="mono">{w.id}</b>
        <span className="wt-btns">
          <IconBtn icon="kill" tone="bad" label={`Kill ${w.id} (SIGKILL)`} busy={pending === `cluster:kill:${w.id}`} disabled={!w.process_alive || alive <= 1 || cool > 0 || pending != null} onClick={() => act(`cluster:kill:${w.id}`, `/cluster/workers/${w.id}/kill`)} />
          <IconBtn icon={w.process_alive ? "restart" : "start"} label={w.process_alive ? `Restart ${w.id}` : `Start ${w.id}`} busy={pending === `cluster:restart:${w.id}`} disabled={cool > 0 || pending != null} onClick={() => act(`cluster:restart:${w.id}`, `/cluster/workers/${w.id}/restart`)} />
        </span>
      </div>
      <div className="wt-sub">
        <span className="wt-state">{s.label}</span> {s.sub ?? (age != null ? `hb ${age.toFixed(1)} s ago` : w.pid ? `pid ${w.pid}` : "")}
      </div>
      <div className={`hb ${hbTone}`} title={`Heartbeat age ${age != null ? age.toFixed(1) : "n/a"} s; declared dead after ${dead} s`}>
        <div style={{ width: `${pct}%` }} />
      </div>
      <div className="wt-nums">
        <span title="Leases held now">
          lease <b>{w.leases}</b>
        </span>
        <span title="Tasks stored by this worker in this job">
          done <b>{w.done}</b>
        </span>
        <span title={`${w.hits} scene cache hits, ${w.misses} misses`}>
          hit <b>{fmt.pct(w.hit_rate)}</b>
        </span>
      </div>
    </div>
  );
}

function Recent({ c }: { c: ClusterView | null }) {
  const rows = (c?.history ?? []).slice(0, 5);
  return (
    <div className="recent">
      <span className="lbl">Recent jobs</span>
      <table>
        <thead>
          <tr>
            <th>policy</th>
            <th className="num">makespan</th>
            <th className="num" title="busy max / mean">λ</th>
            <th className="num">hits</th>
            <th className="num" title="worker / coordinator kills">kills</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((h) => (
            <tr key={h.id} title={h.id}>
              <td>{h.label === "scan" ? "map scan" : h.policy}</td>
              <td className="num">{fmt.s(h.makespan_s)}</td>
              <td className="num">{h.lambda_busy?.toFixed(2) ?? "n/a"}</td>
              <td className="num">{fmt.pct(h.scene_hit_rate)}</td>
              <td className="num">
                {h.worker_kills}/{h.coordinator_kills}
              </td>
            </tr>
          ))}
          {rows.length === 0 && (
            <tr>
              <td colSpan={5} className="muted">
                none yet
              </td>
            </tr>
          )}
        </tbody>
      </table>
    </div>
  );
}
