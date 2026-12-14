import type { LabEvent } from "./types";

export type Tone = "ok" | "bad" | "warn" | "info" | "plain";
export type Area = "cluster" | "ledger" | "demo";

const s = (v: unknown) => (v == null ? "" : String(v));
const n = (v: unknown, nd = 2) => (typeof v === "number" ? v.toFixed(nd) : s(v));
const list = (v: unknown) => ((v as string[]) ?? []).join(", ");

export function areaOf(ev: LabEvent): Area {
  if (ev.src === "cluster") return "cluster";
  if (ev.src === "ledger") return "ledger";
  const a = (ev as Record<string, unknown>).area;
  return a === "cluster" || a === "ledger" ? a : "demo";
}

/** Per-task chatter the grid and the replica tiles already show; kept out of the log. */
export function isChatter(ev: LabEvent): boolean {
  const e = ev as Record<string, unknown>;
  if (ev.type === "lease") return !e.reissue;
  return ev.type === "done" || ev.type === "commit" || ev.type === "leader" || ev.type === "term" || ev.type === "kill_reported";
}

/** Events that happen on purpose around every job (fresh worker processes), shown faintly. */
export function isPlanned(ev: LabEvent): boolean {
  const e = ev as Record<string, unknown>;
  return !!e.planned || ev.type === "workers_retiring" || ev.type === "workers_refreshed";
}

/** One short line per event. */
export function describe(ev: LabEvent): { text: string; tone: Tone } {
  const e = ev as Record<string, unknown>;
  switch (ev.type) {
    case "worker_registered":
      return { text: `${s(e.worker)} registered${e.restarted && !e.planned ? ", new incarnation" : ""}`, tone: "plain" };
    case "worker_dead": {
      if (e.planned) return { text: `retired ${s(e.worker)} declared dead after ${n(e.silent_s)} s`, tone: "plain" };
      const moved = Object.values((e.moved as Record<string, number>) ?? {}).reduce((a, b) => a + b, 0);
      return { text: `${s(e.worker)} declared dead, silent ${n(e.silent_s)} s, ${moved} queued moved`, tone: "bad" };
    }
    case "job_created":
      return { text: `${s(e.job)} created: ${s(e.n)} tasks, ${s(e.policy)}`, tone: "info" };
    case "lease":
      return { text: `${s(e.key)} re-issued to ${s(e.worker)}`, tone: "warn" };
    case "done":
      return { text: `${s(e.worker)} stored ${s(e.key)}`, tone: "plain" };
    case "duplicate":
      return { text: `duplicate ${s(e.key)} from ${s(e.worker)}: ${e.identical ? "identical, ignored" : "DIFFERENT digest"}`, tone: e.identical ? "plain" : "bad" };
    case "requeue":
      return { text: `${s(e.key)} requeued (${s(e.reason)}), held by ${s(e.worker)}`, tone: "warn" };
    case "retry":
      return { text: `${s(e.key)} failed on ${s(e.worker)}, attempt ${s(e.attempts)}`, tone: "warn" };
    case "failed":
      return { text: `${s(e.key)} failed: ${s(e.error)}`, tone: "bad" };
    case "steal":
      return { text: `${s(e.thief)} stole ${s(e.n)} tasks`, tone: "plain" };
    case "job_done":
      return { text: `${s(e.job)} done in ${n(e.makespan_s, 1)} s: ${s(e.done)} stored, ${s(e.failed)} failed`, tone: "ok" };
    case "kill_reported":
      return { text: `kill of ${s(e.target)} recorded for measurement`, tone: "plain" };
    case "coordinator_ready": {
      const rec = (e.reconcile as { lost?: number; found?: number }) ?? {};
      return {
        text: `coordinator ready, pid ${s(e.pid)}: ${s(e.replayed_records)} WAL records replayed in ${(Number(e.replay_s ?? 0) * 1000).toFixed(1)} ms, ${rec.lost ?? 0} lost`,
        tone: Number(e.replayed_records) > 0 ? "ok" : "plain",
      };
    }
    case "node_online":
      return { text: `${s(e.node)} online as ${s(e.role)}, term ${s(e.term)}`, tone: "plain" };
    case "role":
      return { text: `${s(e.node)} ${String(e.role).toUpperCase()}, term ${s(e.term)}`, tone: e.role === "leader" ? "info" : e.role === "candidate" ? "warn" : "plain" };
    case "leader":
      return { text: `${s(e.node)} follows ${s(e.leader) || "none"}, term ${s(e.term)}`, tone: "plain" };
    case "term":
      return { text: `${s(e.node)} term ${s(e.term)} as ${s(e.role)}`, tone: "plain" };
    case "commit":
      return { text: `${s(e.node)} commit ${s(e.commit_index)}`, tone: "plain" };
    case "tamper":
      return { text: `${s(e.node)}: entry ${s(e.index)} rewritten on disk`, tone: "bad" };
    case "audit":
      return { text: `${s(e.node)} background audit: ${e.ok ? "ok" : `flagged ${list(e.tampered_replicas)}`}`, tone: e.ok ? "ok" : "bad" };
    case "job_submitted":
      return { text: `job submitted: ${s(e.policy)}, ${s(e.n)} tasks`, tone: "info" };
    case "scan_submitted":
      return { text: `map scan ${s(e.job)}: ${s(e.cells)} cells in ${s(e.blocks)} blocks, ${s(e.from_store)} from the store`, tone: "info" };
    case "workers_retiring":
      return { text: "fresh worker processes for the new job", tone: "plain" };
    case "workers_refreshed":
      return { text: "workers ready, cold scene caches", tone: "plain" };
    case "worker_killed":
      return { text: `SIGKILL ${s(e.worker)}, pid ${s(e.pid)}; coordinator not told`, tone: "bad" };
    case "worker_restarted":
      return { text: `${s(e.worker)} started, pid ${s(e.pid)}`, tone: "ok" };
    case "auto_heal":
      return { text: `auto-heal: ${s(e.worker ?? e.node)} back after ${s(e.after_s)} s`, tone: "ok" };
    case "coordinator_killed":
      return { text: `SIGKILL coordinator, pid ${s(e.pid)}; restart in ${s(e.restart_in_s)} s`, tone: "bad" };
    case "coordinator_restarted":
      return { text: `coordinator started, pid ${s(e.pid)}, replaying WAL`, tone: "ok" };
    case "coordinator_exited":
      return { text: `coordinator exited, code ${s(e.exit)}`, tone: "warn" };
    case "cluster_rotated":
      return { text: `fresh coordinator data directory: ${s(e.reason)}`, tone: "plain" };
    case "ledger_node_killed":
      return { text: `SIGKILL ${s(e.node)}${e.was_leader ? " (leader)" : ""}; ${s(e.alive)} up, quorum ${s(e.quorum)}`, tone: "bad" };
    case "ledger_node_started":
    case "ledger_node_restarted":
      return { text: `${s(e.node)} ${ev.type === "ledger_node_started" ? "started" : "restarted"}, replaying its log`, tone: "ok" };
    case "ledger_new_leader":
      return { text: `${s(e.new)} elected in ${n(e.ms, 0)} ms (term ${s(e.term)})`, tone: "info" };
    case "ledger_write": {
      const errs = Object.keys((e.errors as Record<string, number>) ?? {});
      return {
        text: `${s(e.accepted)} signed entries committed, epoch ${s(e.epoch)}, median ${s(e.p50_ms)} ms${Number(e.failed) ? `; ${s(e.failed)} not committed (${errs.join(", ")})` : ""}`,
        tone: Number(e.failed) ? "warn" : "ok",
      };
    }
    case "ledger_tampered":
      return { text: `TAMPER ${s(e.node)} entry ${s(e.index)}: ${s(e.old).slice(0, 8)} to ${s(e.new).slice(0, 8)} on disk`, tone: "bad" };
    case "ledger_audit":
      return {
        text: e.ok ? `audit ok, ${s(e.entries_checked)} entries, ${n(e.duration_ms, 0)} ms` : `audit flagged ${list(e.tampered_replicas)}: ${s(e.n_findings)} finding${Number(e.n_findings) === 1 ? "" : "s"}`,
        tone: e.ok ? "ok" : "bad",
      };
    case "ledger_reset":
      return { text: `new ledger, genesis ${s(e.generation)}: ${s(e.reason)}`, tone: "plain" };
    case "launcher_restarted":
      return { text: "ledger launcher restarted", tone: "warn" };
    case "demo_reset":
      return { text: `demo reset: ${s(e.reason)}`, tone: "info" };
    case "controller_started":
      return { text: "lab controller started", tone: "plain" };
    case "controller_error":
      return { text: `controller error: ${s(e.error)}`, tone: "warn" };
    default:
      return { text: ev.type.replace(/_/g, " "), tone: "plain" };
  }
}

/** The events worth a system's one-line status, with the line. */
export function statusOf(ev: LabEvent): { area: "cluster" | "ledger"; text: string; tone: Tone } | null {
  const e = ev as Record<string, unknown>;
  const area = areaOf(ev);
  const keep: Record<string, true> = {
    job_submitted: true,
    job_done: true,
    worker_killed: true,
    worker_restarted: true,
    auto_heal: true,
    coordinator_killed: true,
    coordinator_ready: true,
    duplicate: true,
    failed: true,
    ledger_node_killed: true,
    ledger_node_started: true,
    ledger_node_restarted: true,
    ledger_new_leader: true,
    ledger_write: true,
    ledger_tampered: true,
    ledger_audit: true,
    ledger_reset: true,
  };
  if (ev.type === "worker_dead" && !e.planned) {
    return { area: "cluster", ...describe(ev) };
  }
  if (ev.type === "coordinator_ready" && !Number(e.replayed_records)) return null;
  if (!keep[ev.type]) return null;
  if (area === "demo") return null;
  return { area: ev.type === "auto_heal" ? (e.node ? "ledger" : "cluster") : area, ...describe(ev) };
}
