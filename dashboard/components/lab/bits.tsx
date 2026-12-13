"use client";

import type { ReactNode } from "react";
import type { Notice } from "./useLab";

export type Tone = "good" | "bad" | "warn" | "info" | "plain";

export function Badge({ tone = "plain", children, title }: { tone?: Tone; children: ReactNode; title?: string }) {
  return (
    <span className={`badge ${tone}`} title={title}>
      <i aria-hidden />
      {children}
    </span>
  );
}

export function Btn({
  children,
  onClick,
  disabled,
  kind = "plain",
  busy,
  title,
}: {
  children: ReactNode;
  onClick: () => void;
  disabled?: boolean;
  kind?: "plain" | "primary" | "danger";
  busy?: boolean;
  title?: string;
}) {
  return (
    <button type="button" className={`btn ${kind}`} onClick={onClick} disabled={disabled || busy} aria-busy={busy || undefined} title={title}>
      {busy ? "Working..." : children}
    </button>
  );
}

/** A labelled value in a compact grid of facts. */
export function Fact({ label, value, hint }: { label: string; value: ReactNode; hint?: string }) {
  return (
    <div className="fact" title={hint}>
      <span>{label}</span>
      <b>{value}</b>
    </div>
  );
}

/** "What this shows" box: the distributed systems idea behind a panel, written for a lecturer. */
export function Concept({ title, children }: { title: string; children: ReactNode }) {
  return (
    <details className="concept" open>
      <summary>{title}</summary>
      <div>{children}</div>
    </details>
  );
}

export function NoticeLine({ notice, prefix }: { notice: Notice | null; prefix: string }) {
  if (!notice || !notice.key.startsWith(prefix)) return null;
  return (
    <p className={`notice ${notice.ok ? "ok" : "err"}`} role="status">
      {notice.text}
    </p>
  );
}

export function Bar({ value, max, tone = "info", label }: { value: number; max: number; tone?: Tone; label?: string }) {
  const pct = max > 0 ? Math.max(0, Math.min(100, (value / max) * 100)) : 0;
  return (
    <div className={`bar ${tone}`} role="img" aria-label={label ?? `${Math.round(pct)}%`}>
      <div style={{ width: `${pct}%` }} />
    </div>
  );
}

export const fmt = {
  s: (v: number | null | undefined, nd = 1) => (v == null ? "n/a" : `${v.toFixed(nd)} s`),
  ms: (v: number | null | undefined, nd = 0) => (v == null ? "n/a" : `${v.toFixed(nd)} ms`),
  pct: (v: number | null | undefined) => (v == null ? "n/a" : `${Math.round(v * 100)}%`),
  n: (v: number | null | undefined) => (v == null ? "n/a" : v.toLocaleString("en-US")),
  hash: (h: string | null | undefined, n = 10) => (h ? h.slice(0, n) : "n/a"),
  time: (t: number) => {
    const d = new Date(t * 1000);
    return d.toLocaleTimeString("en-GB", { hour12: false });
  },
  bytes: (b: number | null | undefined) =>
    b == null ? "n/a" : b < 1024 ? `${b} B` : b < 1024 * 1024 ? `${(b / 1024).toFixed(1)} KB` : `${(b / 1024 / 1024).toFixed(1)} MB`,
};
