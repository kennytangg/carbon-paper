"use client";

import { useMemo, useState } from "react";
import { Segmented } from "@/components/charts";
import { fmt, type Tone } from "./bits";
import type { LabEvent } from "./types";

const NOISY = new Set(["lease", "done", "commit", "leader", "term"]);

type Filter = "all" | "cluster" | "ledger" | "lab";

const s = (v: unknown) => (v == null ? "" : String(v));
const n = (v: unknown, nd = 2) => (typeof v === "number" ? v.toFixed(nd) : s(v));

/** One line of plain English per event, and how loudly to show it. */
export function describe(ev: LabEvent): { text: string; tone: Tone } {
  const e = ev as Record<string, unknown>;
  switch (ev.type) {
    // coordinator
    case "worker_registered":
      if (e.planned) return { text: `${s(e.worker)} registered as a fresh process for the new job`, tone: "plain" };
      return { text: `${s(e.worker)} registered${e.restarted ? " as a new incarnation (its old leases are requeued)" : ""}`, tone: "plain" };
    case "worker_dead": {
      if (e.planned) return { text: `retired ${s(e.worker)} declared dead after ${n(e.silent_s)} s, as expected (it was replaced for the new job)`, tone: "plain" };
      const moved = Object.values((e.moved as Record<string, number>) ?? {}).reduce((a, b) => a + b, 0);
      return { text: `${s(e.worker)} DECLARED DEAD after ${n(e.silent_s)} s without a heartbeat; ${moved} queued task(s) re-placed`, tone: "warn" };
    }
    case "job_created":
      return { text: `${s(e.job)} created: ${s(e.n)} tasks, policy ${s(e.policy)}, workers ${((e.workers as string[]) ?? []).join(", ")}`, tone: "info" };
    case "lease":
      return { text: `lease ${s(e.key)} to ${s(e.worker)}${e.reissue ? " (RE-ISSUED)" : ""}`, tone: e.reissue ? "info" : "plain" };
    case "done":
      return { text: `${s(e.worker)} stored ${s(e.key)} (${s(e.done)}/${s(e.n)})${e.hit ? ", cache hit" : ""}`, tone: "plain" };
    case "duplicate":
      return { text: `duplicate upload of ${s(e.key)} by ${s(e.worker)}: ${e.identical ? "identical digest, ignored" : "DIFFERENT digest"}`, tone: e.identical ? "info" : "bad" };
    case "requeue":
      return { text: `${s(e.key)} back to pending (${s(e.reason)}), was held by ${s(e.worker)}`, tone: "warn" };
    case "retry":
      return { text: `${s(e.key)} failed on ${s(e.worker)}, retrying (attempt ${s(e.attempts)})`, tone: "warn" };
    case "failed":
      return { text: `${s(e.key)} failed for good: ${s(e.error)}`, tone: "bad" };
    case "steal":
      return { text: `${s(e.thief)} stole ${s(e.n)} task(s) from the busiest queue`, tone: "info" };
    case "job_done":
      return { text: `${s(e.job)} finished in ${n(e.makespan_s, 1)} s: ${s(e.done)} stored, ${s(e.failed)} failed`, tone: "good" };
    case "kill_reported":
      return { text: `kill of ${s(e.target)} recorded for the measurement only (the scheduler never reads it)`, tone: "plain" };
    case "coordinator_ready": {
      const rec = (e.reconcile as { lost?: number; found?: number }) ?? {};
      return {
        text: `coordinator ready (pid ${s(e.pid)}): replayed ${s(e.replayed_records)} WAL records in ${(Number(e.replay_s ?? 0) * 1000).toFixed(1)} ms; store reconcile: ${rec.lost ?? 0} lost, ${rec.found ?? 0} found`,
        tone: Number(e.replayed_records) > 0 ? "good" : "plain",
      };
    }
    // ledger replicas
    case "node_online":
      return { text: `${s(e.node)} online as ${s(e.role)} in term ${s(e.term)} (log ${s(e.log_length)})`, tone: "plain" };
    case "role":
      return { text: `${s(e.node)} is now ${String(e.role).toUpperCase()} in term ${s(e.term)}`, tone: e.role === "leader" ? "info" : e.role === "candidate" ? "warn" : "plain" };
    case "leader":
      return { text: `${s(e.node)} follows leader ${s(e.leader) || "none"} (term ${s(e.term)})`, tone: "plain" };
    case "term":
      return { text: `${s(e.node)} in term ${s(e.term)} as ${s(e.role)}`, tone: "plain" };
    case "commit":
      return { text: `${s(e.node)} commit index ${s(e.commit_index)}, chain length ${s(e.chain_length)}`, tone: "plain" };
    case "tamper":
      return { text: `${s(e.node)}: entry ${s(e.index)} rewritten on disk (${s(e.path)})`, tone: "bad" };
    case "audit":
      return { text: `${s(e.node)} background audit: ${e.ok ? "ok" : `flagged ${((e.tampered_replicas as string[]) ?? []).join(", ")}`}`, tone: e.ok ? "good" : "bad" };
    // controller
    case "job_submitted":
      return { text: `job submitted: ${s(e.n)} tasks, policy ${s(e.policy)}`, tone: "info" };
    case "workers_retiring":
      return { text: `retiring the previous worker processes so the new job starts with cold scene caches; the coordinator will declare each one dead about ${s(e.ttl_s)} s later, which is expected`, tone: "plain" };
    case "workers_refreshed":
      return { text: "fresh worker processes for the new job (cold scene caches)", tone: "plain" };
    case "worker_killed":
      return { text: `SIGKILL ${s(e.worker)} (pid ${s(e.pid)}); the coordinator was not told`, tone: "bad" };
    case "worker_restarted":
      return { text: `${s(e.worker)} started again as pid ${s(e.pid)}`, tone: "good" };
    case "auto_heal":
      return { text: `auto-heal: ${s(e.worker ?? e.node)} restarted after ${s(e.after_s)} s down`, tone: "good" };
    case "coordinator_killed":
      return { text: `SIGKILL coordinator (pid ${s(e.pid)}); restart in ${s(e.restart_in_s)} s on the same data directory`, tone: "bad" };
    case "coordinator_restarted":
      return { text: `coordinator process started again (pid ${s(e.pid)}), replaying its log`, tone: "good" };
    case "coordinator_exited":
      return { text: `coordinator exited by itself (code ${s(e.exit)}); restarting`, tone: "warn" };
    case "cluster_rotated":
      return { text: `job cluster on a fresh data directory: ${s(e.reason)}`, tone: "plain" };
    case "ledger_node_killed":
      return { text: `SIGKILL ${s(e.node)}${e.was_leader ? " (the LEADER)" : ""}; ${s(e.alive)} replica(s) up, quorum ${s(e.quorum)}`, tone: "bad" };
    case "ledger_node_started":
    case "ledger_node_restarted":
      return { text: `${s(e.node)} ${ev.type === "ledger_node_started" ? "started" : "restarted"}; it replays its log from disk`, tone: "good" };
    case "ledger_new_leader":
      return { text: `NEW LEADER ${s(e.new)} in term ${s(e.term)}, ${n(e.ms, 0)} ms after ${s(e.old)} was killed`, tone: "info" };
    case "ledger_write": {
      const errs = Object.keys((e.errors as Record<string, number>) ?? {});
      return {
        text: `wrote ${s(e.accepted)} signed entries (epoch ${s(e.epoch)}), median ${s(e.p50_ms)} ms${Number(e.failed) ? `; ${s(e.failed)} not committed (${errs.join(", ")})` : ""}`,
        tone: Number(e.failed) ? "warn" : "good",
      };
    }
    case "ledger_tampered":
      return { text: `TAMPER: ${s(e.node)} entry ${s(e.index)} digest ${s(e.old)}... changed to ${s(e.new)}... on disk`, tone: "bad" };
    case "ledger_audit":
      return {
        text: e.ok
          ? `audit ok: ${s(e.entries_checked)} entries, no divergence (${n(e.duration_ms, 0)} ms)`
          : `audit FLAGGED ${((e.tampered_replicas as string[]) ?? []).join(", ")}: ${s(e.n_findings)} finding(s)`,
        tone: e.ok ? "good" : "bad",
      };
    case "ledger_reset":
      return { text: `new ledger (genesis ${s(e.generation)}): ${s(e.reason)}`, tone: "plain" };
    case "launcher_restarted":
      return { text: "ledger launcher restarted; replicas recover from their disks", tone: "warn" };
    case "demo_reset":
      return { text: `demo reset: ${s(e.reason)}`, tone: "info" };
    case "controller_started":
      return { text: "lab controller started", tone: "plain" };
    default:
      return { text: ev.type.replace(/_/g, " "), tone: "plain" };
  }
}

export function EventLog({ log, conn }: { log: LabEvent[]; conn: string }) {
  const [filter, setFilter] = useState<Filter>("all");
  const [noisy, setNoisy] = useState(false);
  const rows = useMemo(
    () => log.filter((e) => (filter === "all" || e.src === filter) && (noisy || !NOISY.has(e.type))).slice(0, 200),
    [log, filter, noisy],
  );
  return (
    <div className="card evlog-card" id="event-log">
      <div className="card-top">
        <h3>Live event log</h3>
        <span className={`conn ${conn}`}>{conn === "live" ? "live" : conn === "connecting" ? "connecting" : "reconnecting"}</span>
      </div>
      <p className="sub">Server-Sent Events from the coordinator, the three replicas and the controller, merged in arrival order (newest first).</p>
      <div className="controls">
        <Segmented
          label="Event source"
          value={filter}
          onChange={(v) => setFilter(v as Filter)}
          options={[
            { value: "all", label: "All" },
            { value: "cluster", label: "Jobs" },
            { value: "ledger", label: "Ledger" },
            { value: "lab", label: "Actions" },
          ]}
        />
        <label className="check">
          <input type="checkbox" checked={noisy} onChange={(e) => setNoisy(e.target.checked)} /> every lease, result and commit
        </label>
      </div>
      <ol className="evlog" aria-live="off">
        {rows.length === 0 && <li className="muted">Waiting for events...</li>}
        {rows.map((e) => {
          const d = describe(e);
          return (
            <li key={`${e.id}-${e.type}`} className={`ev ${d.tone}`}>
              <time>{fmt.time(e.t)}</time>
              <span className={`src ${e.src}`}>{e.src === "cluster" ? "job" : e.src}</span>
              <span className="txt">{d.text}</span>
            </li>
          );
        })}
      </ol>
    </div>
  );
}
