"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import type { LabEvent, Snapshot } from "@/components/lab/types";
import type { BBox } from "./grid";
import type { BlockStatus, BlockWire, CellWire, Scan, ScanBlock, ScanWire, SubmitWire } from "./types";

export const API = "/lab-api";
const FLUSH_MS = 150;
const POLL_MS = 1500;

export type Conn = "connecting" | "live" | "reconnecting";
export type Notice = { ok: boolean; text: string; at: number; key: string };
export type SubmitResult = { ok: boolean; status: number; error?: string; code?: string; retry?: number };

const terminal = (s: BlockStatus) => s === "done" || s === "store" || s === "failed";

function fromGeometry(job: string, g: { bbox: BBox; nx: number; ny: number; area_ha: number; n_cells: number; blocks: BlockWire[]; cells: CellWire[] }, createdAt: number): Scan {
  const blocks = new Map<string, ScanBlock>();
  const byId = new Map<string, string>();
  for (const b of g.blocks) {
    blocks.set(b.key, {
      key: b.key,
      id: b.id,
      bbox: b.bbox,
      cells: b.cells,
      status: b.status ?? "pending",
      worker: b.worker ?? null,
      exec_s: b.exec_s ?? null,
      relet: b.relet ?? [],
      dups: b.dups ?? 0,
      eventAt: 0,
      flashAt: 0,
    });
    byId.set(b.id, b.key);
  }
  return {
    job,
    state: "running",
    createdAt,
    elapsed: 0,
    elapsedAt: Date.now(),
    makespan: null,
    bbox: g.bbox,
    nx: g.nx,
    ny: g.ny,
    area: g.area_ha,
    nCells: g.n_cells,
    counters: {},
    kills: [],
    blocks,
    byId,
    cells: g.cells.map((c) => ({ ...c, v: c.v ?? null })),
    loaded: false,
  };
}

/** Fold a /cells picture into the scan. Terminal states never regress, and a block a live event moved in the last
 *  two seconds keeps that newer state over a picture that may have been read just before the event. */
function merge(sc: Scan | null, w: ScanWire, nowMs: number): Scan {
  if (!sc || sc.job !== w.job) sc = fromGeometry(w.job, w, w.created_at);
  sc.state = w.state;
  sc.createdAt = w.created_at;
  sc.elapsed = w.elapsed_s;
  sc.elapsedAt = nowMs;
  sc.makespan = w.makespan_s;
  sc.counters = w.counters ?? {};
  sc.kills = w.kills ?? [];
  sc.loaded = true;
  for (const b of w.blocks) {
    const cur = sc.blocks.get(b.key);
    if (!cur) continue;
    const st = b.status ?? "pending";
    const keep = (terminal(cur.status) && !terminal(st)) || (!terminal(st) && nowMs - cur.eventAt < 2000);
    if (!keep) {
      cur.status = st;
      cur.worker = b.worker ?? (st === "pending" ? null : cur.worker);
    }
    if (b.exec_s != null) cur.exec_s = b.exec_s;
    cur.relet = b.relet ?? cur.relet;
    cur.dups = b.dups ?? cur.dups;
  }
  const vals = new Map(w.cells.filter((c) => c.v).map((c) => [c.id, c.v!]));
  for (const c of sc.cells) {
    const v = vals.get(c.id);
    if (v) c.v = v;
  }
  return sc;
}

/** Apply one live coordinator event. Returns "changed", "fetch" (values to read) or null. */
function applyEvent(sc: Scan, ev: LabEvent, nowMs: number, fresh: boolean): "changed" | "fetch" | null {
  const e = ev as Record<string, unknown>;
  if (ev.src !== "cluster" || e.job !== sc.job) return null;
  if (ev.type === "job_done") return "fetch";
  if (ev.type === "duplicate") return "fetch";
  const b = sc.blocks.get(String(e.key ?? ""));
  if (!b) return null;
  if (terminal(b.status)) return null;
  switch (ev.type) {
    case "lease":
      b.status = "leased";
      b.worker = String(e.worker ?? "") || null;
      b.eventAt = nowMs;
      if (e.reissue && fresh) b.flashAt = nowMs;
      return "changed";
    case "done":
      b.status = "done";
      b.worker = String(e.worker ?? "") || null;
      if (typeof e.exec_s === "number") b.exec_s = Math.round(e.exec_s * 100) / 100;
      b.eventAt = nowMs;
      return "fetch";
    case "requeue":
      b.status = "pending";
      b.worker = null;
      b.eventAt = nowMs;
      if (fresh) b.flashAt = nowMs;
      return "changed";
    case "failed":
      b.status = "failed";
      b.eventAt = nowMs;
      return "fetch";
  }
  return null;
}

/**
 * The map page's one live connection: cluster events and the 1 s snapshot over SSE (resumed with Last-Event-ID),
 * the latest scan merged from those events and from /lab-api/scan/{job}/cells, and the two actions (scan, and the
 * worker kill/restart the Live page uses).
 */
export function useScan() {
  const [snap, setSnap] = useState<Snapshot | null>(null);
  const [conn, setConn] = useState<Conn>("connecting");
  const [ver, setVer] = useState(0);
  const [notice, setNotice] = useState<Notice | null>(null);
  const [pending, setPending] = useState<string | null>(null);
  const scanRef = useRef<Scan | null>(null);
  const latest = useRef<Snapshot | null>(null);
  const queue = useRef<LabEvent[]>([]);
  const dirty = useRef(false);
  const want = useRef(false);
  const inflight = useRef(false);
  const lastFetch = useRef(0);
  const skew = useRef(0); // server seconds minus client seconds

  const serverNow = useCallback(() => Date.now() / 1000 + skew.current, []);

  const load = useCallback(async (job: string) => {
    if (inflight.current) {
      want.current = true;
      return;
    }
    inflight.current = true;
    lastFetch.current = Date.now();
    want.current = false;
    try {
      const r = await fetch(`${API}/scan/${encodeURIComponent(job)}/cells`, { cache: "no-store" });
      if (!r.ok) return;
      const w = (await r.json()) as ScanWire;
      const cur = scanRef.current;
      if (cur && cur.job !== job) return; // a newer scan replaced this one meanwhile
      scanRef.current = merge(cur, w, Date.now());
      dirty.current = true;
    } catch {
      /* the next poll tries again */
    } finally {
      inflight.current = false;
    }
  }, []);

  useEffect(() => {
    let stop = false;
    let lastId: string | null = null;
    let ctrl: AbortController | null = null;

    const adopt = (s: Snapshot) => {
      skew.current = s.now - Date.now() / 1000;
      const sc = s.cluster?.scan;
      if (sc && (!scanRef.current || scanRef.current.job !== sc.job) && sc.created_at >= (scanRef.current?.createdAt ?? 0)) {
        scanRef.current = null;
        load(sc.job);
      }
    };

    fetch(`${API}/state`, { cache: "no-store" })
      .then((r) => (r.ok ? r.json() : null))
      .then((s) => {
        if (s && s.cluster && !latest.current) {
          latest.current = s as Snapshot;
          adopt(s as Snapshot);
        }
      })
      .catch(() => undefined);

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
        /* not JSON: ignore */
      }
    };

    const run = async () => {
      let delay = 1000;
      while (!stop) {
        ctrl = new AbortController();
        try {
          const headers: Record<string, string> = { Accept: "text/event-stream" };
          if (lastId) headers["Last-Event-ID"] = lastId;
          const res = await fetch(`${API}/cluster/events`, { headers, signal: ctrl.signal, cache: "no-store" });
          if (!res.ok || !res.body) throw new Error(`HTTP ${res.status}`);
          setConn("live");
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
        const s = latest.current;
        latest.current = null;
        adopt(s);
        setSnap(s);
      }
      const sc = scanRef.current;
      if (queue.current.length) {
        const evs = queue.current;
        queue.current = [];
        const now = Date.now();
        const sNow = now / 1000 + skew.current;
        for (const ev of evs) {
          const e = ev as Record<string, unknown>;
          if (ev.type === "scan_submitted" && e.job && (!sc || sc.job !== e.job)) {
            const t = Number(e.at ?? ev.t);
            if (!sc || t >= sc.createdAt) {
              scanRef.current = null;
              load(String(e.job));
            }
            continue;
          }
          if (!sc) continue;
          const at = Number(e.at ?? ev.t);
          const r = applyEvent(sc, ev, now, sNow - at < 4);
          if (r === "changed") dirty.current = true;
          else if (r === "fetch") {
            dirty.current = true;
            want.current = true;
          }
        }
      }
      const cur = scanRef.current;
      if (cur) {
        const since = Date.now() - lastFetch.current;
        const incomplete = cur.state !== "finished" || !cur.loaded || cur.cells.some((c) => !c.v && isComputed(cur, c.block));
        if ((want.current && since > 500) || (incomplete && cur.state !== "dropped" && since > POLL_MS)) load(cur.job);
      }
      if (dirty.current) {
        dirty.current = false;
        setVer((v) => v + 1);
      }
    }, FLUSH_MS);

    return () => {
      stop = true;
      ctrl?.abort();
      clearInterval(flush);
    };
  }, [load]);

  const submit = useCallback(
    async (bbox: BBox): Promise<SubmitResult> => {
      setPending("scan");
      try {
        const res = await fetch(`${API}/scan`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ bbox }) });
        const j = (await res.json().catch(() => ({}))) as Partial<SubmitWire> & { error?: string; code?: string; retry_after_s?: number };
        if (res.ok && j.ok && j.job_id && j.blocks && j.cells) {
          const sc = fromGeometry(j.job_id, j as SubmitWire, Date.now() / 1000 + skew.current);
          if (j.from_store_blocks === j.n_blocks) for (const b of sc.blocks.values()) b.status = "store";
          scanRef.current = sc;
          setVer((v) => v + 1);
          load(j.job_id);
          return { ok: true, status: res.status };
        }
        return { ok: false, status: res.status, error: j.error ?? `HTTP ${res.status}`, code: j.code, retry: j.retry_after_s };
      } catch {
        return { ok: false, status: 0, error: "the lab did not answer" };
      } finally {
        setPending(null);
      }
    },
    [load],
  );

  const act = useCallback(async (key: string, path: string) => {
    setPending(key);
    try {
      const res = await fetch(`${API}${path}`, { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" });
      const j = (await res.json().catch(() => ({}))) as Record<string, unknown>;
      const ok = res.ok && j.ok !== false;
      const wait = typeof j.retry_after_s === "number" ? `, retry in ${Math.ceil(j.retry_after_s)} s` : "";
      setNotice({ ok, text: ok ? String(j.message ?? "done") : `${String(j.error ?? `HTTP ${res.status}`)}${wait}`, at: Date.now(), key });
      return j;
    } catch {
      setNotice({ ok: false, text: "the lab did not answer", at: Date.now(), key });
      return null;
    } finally {
      setPending(null);
    }
  }, []);

  return { snap, conn, scan: scanRef.current, ver, submit, act, pending, notice, serverNow };
}

function isComputed(sc: Scan, blockId: string): boolean {
  const k = sc.byId.get(blockId);
  const b = k ? sc.blocks.get(k) : undefined;
  return !!b && (b.status === "done" || b.status === "store");
}
