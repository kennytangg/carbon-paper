"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { isChatter, statusOf, type Tone } from "./describe";
import type { GridWire, LabEvent, Snapshot } from "./types";

export const API = "/lab-api";
const MAX_LOG = 300;
const FLUSH_MS = 200;

export type Conn = "connecting" | "live" | "reconnecting";
export type Notice = { ok: boolean; text: string; at: number; key: string };
export type Act = (key: string, path: string, body?: Record<string, unknown>) => Promise<Record<string, unknown> | null>;
export type Line = { text: string; tone: Tone; at: number };

/** Task states in the grid. */
export const PENDING = 0;
export const LEASED = 1;
export const DONE = 2;
export const FAILED = 3;

/** The job's tasks, one slot per task in drawing order; mutated in place and re-rendered through a version counter. */
export type TaskGrid = {
  job: string | null;
  keys: string[];
  pos: Map<string, number>;
  s: Uint8Array;
  w: Int8Array;
  r: Uint8Array;
  flash: Float64Array; // client time (ms) of the last requeue or re-issue of the task
  workers: string[];
  at: number; // server time the loaded picture describes
  ready: boolean;
};

/** One point per snapshot for the ledger chart: each replica's commit index (null while down) and the leader. */
export type LedgerPoint = { t: number; c: (number | null)[]; lead: number };
const HIST_MAX = 600;

/** The four demo steps, marked once they have happened while this page was open, with a short result each. */
export type StepKey = "job" | "kill" | "leader" | "audit";
export type Steps = Record<StepKey, { done: boolean; result: string | null }>;
const noSteps = (): Steps => ({ job: { done: false, result: null }, kill: { done: false, result: null }, leader: { done: false, result: null }, audit: { done: false, result: null } });

/** Measured kills per worker, from the controller's kill event and the coordinator's death declaration. */
export type KillMark = { t_kill: number; detect_s: number | null };

function emptyGrid(): TaskGrid {
  return { job: null, keys: [], pos: new Map(), s: new Uint8Array(0), w: new Int8Array(0), r: new Uint8Array(0), flash: new Float64Array(0), workers: [], at: 0, ready: false };
}

function fromWire(g: GridWire): TaskGrid {
  const n = g.keys.length;
  const out: TaskGrid = {
    job: g.job,
    keys: g.keys,
    pos: new Map(g.keys.map((k, i) => [k, i])),
    s: new Uint8Array(n),
    w: new Int8Array(n).fill(-1),
    r: new Uint8Array(n),
    flash: new Float64Array(n),
    workers: g.workers,
    at: g.at,
    ready: true,
  };
  for (let i = 0; i < n; i++) {
    const c = g.s[i];
    out.s[i] = c === "l" ? LEASED : c === "d" ? DONE : c === "f" ? FAILED : PENDING;
    out.w[i] = g.w[i] ?? -1;
  }
  for (const i of g.r) if (i >= 0 && i < n) out.r[i] = 1;
  return out;
}

function workerIndex(g: TaskGrid, w: unknown): number {
  const id = String(w ?? "");
  const i = g.workers.indexOf(id);
  if (i >= 0) return i;
  const m = /^w(\d+)$/.exec(id);
  return m ? Number(m[1]) : -1;
}

/** Applies one coordinator event to the grid. Returns "changed", "refetch" (an unknown job) or null. */
function applyToGrid(g: TaskGrid, ev: LabEvent, nowMs: number): "changed" | "refetch" | null {
  if (ev.src !== "cluster" || !g.ready) return null;
  const e = ev as Record<string, unknown>;
  if (ev.type === "job_created") {
    if (e.job === g.job) return null;
    g.job = String(e.job);
    g.s.fill(PENDING);
    g.w.fill(-1);
    g.r.fill(0);
    g.flash.fill(0);
    return "changed";
  }
  if (ev.type !== "lease" && ev.type !== "done" && ev.type !== "requeue" && ev.type !== "failed") return null;
  if (e.job !== g.job) return ev.t > g.at ? "refetch" : null;
  const i = g.pos.get(String(e.key ?? ""));
  if (i == null) return null;
  const st = g.s[i];
  if (st === DONE || st === FAILED) return null; // terminal within a job, whatever order events arrive in
  switch (ev.type) {
    case "lease":
      g.s[i] = LEASED;
      g.w[i] = workerIndex(g, e.worker);
      if (e.reissue) {
        g.r[i] = 1;
        g.flash[i] = nowMs;
      }
      return "changed";
    case "done":
      g.s[i] = DONE;
      g.w[i] = workerIndex(g, e.worker);
      return "changed";
    case "requeue":
      g.s[i] = PENDING;
      g.flash[i] = nowMs;
      return "changed";
    case "failed":
      g.s[i] = FAILED;
      g.w[i] = workerIndex(g, e.worker);
      return "changed";
  }
  return null;
}

/**
 * One live connection to the lab: the latest snapshot (sent every second), the event log, the job's task grid,
 * per-worker kill measurements and a one-line status for each system.
 * The stream is read with fetch rather than EventSource so reconnects resume from the last id (Last-Event-ID).
 */
export function useLab() {
  const [snap, setSnap] = useState<Snapshot | null>(null);
  const [log, setLog] = useState<LabEvent[]>([]);
  const [conn, setConn] = useState<Conn>("connecting");
  const [notice, setNotice] = useState<Notice | null>(null);
  const [pending, setPending] = useState<string | null>(null);
  const [gridVer, setGridVer] = useState(0);
  const [lines, setLines] = useState<{ cluster: Line | null; ledger: Line | null }>({ cluster: null, ledger: null });
  const grid = useRef<TaskGrid>(emptyGrid());
  const kills = useRef<Record<string, KillMark>>({});
  const hist = useRef<LedgerPoint[]>([]);
  const t0 = useRef<number | null>(null);
  const [steps, setSteps] = useState<Steps>(noSteps);
  const histGen = useRef<number | null>(null);
  const queue = useRef<LabEvent[]>([]);
  const preGrid = useRef<LabEvent[]>([]);
  const latest = useRef<Snapshot | null>(null);
  const gridDirty = useRef(false);
  const loading = useRef<Promise<void> | null>(null);
  const lastLoad = useRef(0);

  const loadGrid = useCallback(() => {
    if (loading.current) return loading.current;
    lastLoad.current = Date.now();
    loading.current = fetch(`${API}/cluster/tasks`, { cache: "no-store" })
      .then((r) => (r.ok ? (r.json() as Promise<GridWire>) : null))
      .then((w) => {
        if (!w || !Array.isArray(w.keys)) return;
        const g = fromWire(w);
        const now = Date.now();
        // events that reached the page before the picture: replay only those newer than what it describes
        for (const ev of preGrid.current) if (ev.t > g.at - 1.2) applyToGrid(g, ev, now);
        preGrid.current = [];
        grid.current = g;
        gridDirty.current = true;
      })
      .catch(() => undefined)
      .finally(() => {
        loading.current = null;
      });
    return loading.current;
  }, []);

  useEffect(() => {
    let stop = false;
    let lastId: string | null = null;
    let ctrl: AbortController | null = null;
    let wasLive = false;

    fetch(`${API}/state`, { cache: "no-store" })
      .then((r) => (r.ok ? r.json() : null))
      .then((s) => {
        if (s && s.cluster) latest.current = latest.current ?? (s as Snapshot);
      })
      .catch(() => undefined);
    loadGrid();

    const handle = (frame: string) => {
      let data = "";
      let id: string | null = null;
      for (const line of frame.split("\n")) {
        if (line.startsWith("data:")) data += line.slice(5).trimStart();
        else if (line.startsWith("id:")) id = line.slice(3).trim();
      }
      if (!data) return;
      if (id) lastId = id;
      try {
        const ev = JSON.parse(data);
        if (ev.type === "snapshot") latest.current = ev as Snapshot;
        else queue.current.push(ev as LabEvent);
      } catch {
        /* a frame that is not JSON: ignore */
      }
    };

    const run = async () => {
      let delay = 1000;
      while (!stop) {
        ctrl = new AbortController();
        try {
          const headers: Record<string, string> = { Accept: "text/event-stream" };
          if (lastId) headers["Last-Event-ID"] = lastId;
          const res = await fetch(`${API}/events`, { headers, signal: ctrl.signal, cache: "no-store" });
          if (!res.ok || !res.body) throw new Error(`HTTP ${res.status}`);
          setConn("live");
          if (wasLive) loadGrid();
          wasLive = true;
          delay = 1000;
          const reader = res.body.getReader();
          const dec = new TextDecoder();
          let buf = "";
          while (!stop) {
            const { value, done } = await reader.read();
            if (done) break;
            buf += dec.decode(value, { stream: true }).replace(/\r\n/g, "\n");
            let i: number;
            while ((i = buf.indexOf("\n\n")) >= 0) {
              handle(buf.slice(0, i));
              buf = buf.slice(i + 2);
            }
          }
        } catch {
          /* dropped: reconnect below */
        }
        if (stop) break;
        setConn("reconnecting");
        await new Promise((r) => setTimeout(r, delay));
        delay = Math.min(8000, delay * 1.6);
      }
    };
    run();

    const flush = setInterval(() => {
      if (latest.current) {
        const sn = latest.current;
        if (t0.current == null) t0.current = sn.now;
        if (histGen.current !== sn.ledger.generation) {
          hist.current = [];
          histGen.current = sn.ledger.generation;
        }
        const h = hist.current;
        if (!h.length || sn.now > h[h.length - 1].t) {
          h.push({ t: sn.now, c: sn.ledger.nodes.map((x) => (x.alive ? x.commit_index : null)), lead: sn.ledger.nodes.findIndex((x) => x.id === sn.ledger.leader) });
          if (h.length > HIST_MAX) h.splice(0, h.length - HIST_MAX);
        }
        setSnap(sn);
        latest.current = null;
      }
      if (queue.current.length) {
        const evs = queue.current;
        queue.current = [];
        const now = Date.now();
        let refetch = false;
        let cl: Line | null = null;
        let lg: Line | null = null;
        const stp: Partial<Steps> = {};
        for (const ev of evs) {
          const e = ev as Record<string, unknown>;
          if (t0.current != null && ev.t > t0.current) {
            const ty = ev.type;
            if (ty === "job_created") stp.job = { done: true, result: String(e.job ?? "") };
            else if (ty === "job_done") stp.job = { done: true, result: `done in ${Number(e.makespan_s).toFixed(1)} s` };
            else if (ty === "worker_killed") stp.kill = { done: true, result: `${e.worker} killed` };
            else if (ty === "worker_dead" && !e.planned) {
              const k = kills.current[String(e.worker)];
              const at = Number(e.at ?? ev.t);
              const det = k && at >= k.t_kill ? at - k.t_kill : null;
              stp.kill = { done: true, result: det != null ? `${e.worker} detected in ${det.toFixed(2)} s` : `${e.worker} declared dead` };
            } else if (ty === "ledger_node_killed" && e.was_leader) stp.leader = { done: true, result: `${e.node} killed` };
            else if (ty === "ledger_new_leader") stp.leader = { done: true, result: `${e.new} elected in ${Number(e.ms).toFixed(0)} ms` };
            else if (ty === "ledger_tampered") stp.audit = { done: false, result: `${e.node} entry ${e.index} edited` };
            else if (ty === "ledger_audit" && e.ok === false) stp.audit = { done: true, result: `${((e.tampered_replicas as string[]) ?? []).join(", ")} flagged` };
          }
          if (!grid.current.ready) preGrid.current.push(ev);
          else {
            const r = applyToGrid(grid.current, ev, now);
            if (r === "changed") gridDirty.current = true;
            else if (r === "refetch") refetch = true;
          }
          if (ev.type === "worker_killed") kills.current[String(e.worker)] = { t_kill: Number(e.t_kill ?? ev.t), detect_s: null };
          if (ev.type === "worker_dead" && !e.planned) {
            const k = kills.current[String(e.worker)];
            const at = Number(e.at ?? ev.t);
            if (k && k.detect_s == null && at >= k.t_kill) k.detect_s = at - k.t_kill;
          }
          if (ev.type === "demo_reset" || ev.type === "cluster_rotated") refetch = true;
          const st = statusOf(ev);
          if (st) {
            const line = { text: st.text, tone: st.tone, at: ev.t };
            if (st.area === "cluster") cl = line;
            else lg = line;
          }
        }
        if (preGrid.current.length > 2000) preGrid.current = preGrid.current.slice(-1000);
        if (refetch && Date.now() - lastLoad.current > 1500) loadGrid();
        if (cl || lg) setLines((p) => ({ cluster: cl ?? p.cluster, ledger: lg ?? p.ledger }));
        if (Object.keys(stp).length)
          setSteps((p) => {
            const out = { ...p };
            for (const k of Object.keys(stp) as StepKey[]) out[k] = { done: p[k].done || stp[k]!.done, result: stp[k]!.result ?? p[k].result };
            return out;
          });
        const add = evs.filter((e) => !isChatter(e)).reverse();
        setLog((prev) => add.concat(prev).slice(0, MAX_LOG));
      }
      if (gridDirty.current) {
        gridDirty.current = false;
        setGridVer((v) => v + 1);
      }
    }, FLUSH_MS);

    return () => {
      stop = true;
      ctrl?.abort();
      clearInterval(flush);
    };
  }, [loadGrid]);

  const act: Act = useCallback(async (key, path, body = {}) => {
    setPending(key);
    try {
      const res = await fetch(`${API}${path}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      const j = (await res.json().catch(() => ({}))) as Record<string, unknown>;
      const ok = res.ok && j.ok !== false;
      const wait = typeof j.retry_after_s === "number" ? `, retry in ${Math.ceil(j.retry_after_s)} s` : "";
      const text = ok ? String(j.message ?? "done") : `${String(j.error ?? `HTTP ${res.status}`)}${wait}`;
      setNotice({ ok, text, at: Date.now(), key });
      return j;
    } catch {
      setNotice({ ok: false, text: "the lab did not answer", at: Date.now(), key });
      return null;
    } finally {
      setPending(null);
    }
  }, []);

  return { snap, log, conn, notice, pending, act, grid: grid.current, gridVer, kills: kills.current, lines, hist: hist.current, steps };
}
