"use client";

import type { ReactNode } from "react";

export type { Tone } from "./describe";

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
  kind?: "plain" | "primary" | "danger" | "ghost";
  busy?: boolean;
  title?: string;
}) {
  return (
    <button type="button" className={`btn ${kind}`} onClick={onClick} disabled={disabled || busy} aria-busy={busy || undefined} title={title}>
      {children}
    </button>
  );
}

const PATHS: Record<string, ReactNode> = {
  kill: <path d="M4 4l8 8M12 4l-8 8" />,
  restart: (
    <>
      <path d="M12.5 8a4.5 4.5 0 1 1-1.3-3.2" />
      <path d="M12 2.5v2.8H9.2" />
    </>
  ),
  start: <path d="M5 3.5v9l7-4.5z" />,
};

/** Square icon button; the label is the tooltip and the accessible name. The 44px hit area is a pseudo-element. */
export function IconBtn({ icon, label, onClick, disabled, busy, tone }: { icon: "kill" | "restart" | "start"; label: string; onClick: () => void; disabled?: boolean; busy?: boolean; tone?: "bad" }) {
  return (
    <button type="button" className={`ibtn ${tone ?? ""}`} onClick={onClick} disabled={disabled || busy} aria-busy={busy || undefined} aria-label={label} title={label}>
      <svg width="14" height="14" viewBox="0 0 16 16" aria-hidden fill={icon === "start" ? "currentColor" : "none"} stroke="currentColor" strokeWidth="1.5">
        {PATHS[icon]}
      </svg>
    </button>
  );
}

export const fmt = {
  s: (v: number | null | undefined, nd = 1) => (v == null ? "n/a" : `${v.toFixed(nd)} s`),
  ms: (v: number | null | undefined, nd = 0) => (v == null ? "n/a" : `${v.toFixed(nd)} ms`),
  pct: (v: number | null | undefined) => (v == null ? "n/a" : `${Math.round(v * 100)}%`),
  n: (v: number | null | undefined) => (v == null ? "n/a" : v.toLocaleString("en-US")),
  hash: (h: string | null | undefined, k = 8) => (h ? h.slice(0, k) : "n/a"),
  time: (t: number) => new Date(t * 1000).toLocaleTimeString("en-GB", { hour12: false }),
};

export const WORKER_VAR = ["var(--w0)", "var(--w1)", "var(--w2)", "var(--w3)"];
export const workerColor = (i: number) => WORKER_VAR[((i % 4) + 4) % 4];
