"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import type { LabEvent, Snapshot } from "./types";

export const API = "/lab-api";
const MAX_LOG = 400;

export type Conn = "connecting" | "live" | "reconnecting";
export type Notice = { ok: boolean; text: string; at: number; key: string };
export type Act = (key: string, path: string, body?: Record<string, unknown>) => Promise<Record<string, unknown> | null>;

/**
 * One live connection to the lab: the latest snapshot (sent every second) and the event log.
 * The stream is read with fetch rather than EventSource because events carry their own type names and every one of
 * them is wanted; reconnects resume from the last id (Last-Event-ID), so nothing in the server's buffer is lost.
 */
export function useLab() {
  const [snap, setSnap] = useState<Snapshot | null>(null);
  const [log, setLog] = useState<LabEvent[]>([]);
  const [conn, setConn] = useState<Conn>("connecting");
  const [notice, setNotice] = useState<Notice | null>(null);
  const [pending, setPending] = useState<string | null>(null);
  const queue = useRef<LabEvent[]>([]);
  const latest = useRef<Snapshot | null>(null);

  useEffect(() => {
    let stop = false;
    let lastId: string | null = null;
    let ctrl: AbortController | null = null;

    fetch(`${API}/state`, { cache: "no-store" })
      .then((r) => (r.ok ? r.json() : null))
      .then((s) => {
        if (s && s.cluster) latest.current = latest.current ?? (s as Snapshot);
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
        setSnap(latest.current);
        latest.current = null;
      }
      if (queue.current.length) {
        const add = queue.current.reverse();
        queue.current = [];
        setLog((prev) => add.concat(prev).slice(0, MAX_LOG));
      }
    }, 250);

    return () => {
      stop = true;
      ctrl?.abort();
      clearInterval(flush);
    };
  }, []);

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
      const wait = typeof j.retry_after_s === "number" ? ` Try again in ${Math.ceil(j.retry_after_s)} s.` : "";
      const text = ok ? String(j.message ?? "Done.") : `${String(j.error ?? `HTTP ${res.status}`)}.${wait}`.replace("..", ".");
      setNotice({ ok, text, at: Date.now(), key });
      return j;
    } catch {
      setNotice({ ok: false, text: "The lab did not answer. Check your connection and try again.", at: Date.now(), key });
      return null;
    } finally {
      setPending(null);
    }
  }, []);

  return { snap, log, conn, notice, pending, act };
}
