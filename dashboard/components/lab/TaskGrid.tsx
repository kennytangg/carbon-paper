"use client";

import { useEffect, useRef, useState } from "react";
import { DONE, FAILED, LEASED, type TaskGrid as Grid } from "./useLab";

const GAP = 3;
const FLASH_MS = 1100;
const FIXED = "(min-width: 1280px) and (min-height: 800px)";
const TL_MIN = 132; // smallest height of the timeline row in the one-screen layout (lab.css .tl-row)

type Fit = { cols: number; size: number | null };

/** Largest square that fits n squares into w x h, or (flowing layouts) a comfortable size that fills the width. */
function fit(n: number, w: number, h: number, fixed: boolean): Fit {
  if (w <= 0 || n <= 0) return { cols: 20, size: null };
  if (!fixed || h < 40) {
    const target = w < 560 ? 14 : 20;
    return { cols: Math.max(8, Math.floor((w + GAP) / (target + GAP))), size: null };
  }
  for (let s = 44; s >= 6; s--) {
    const cols = Math.floor((w + GAP) / (s + GAP));
    if (cols < 1) continue;
    const rows = Math.ceil(n / cols);
    if (rows * (s + GAP) - GAP <= h) return { cols, size: s };
  }
  return { cols: Math.floor((w + GAP) / (6 + GAP)), size: 6 };
}

/**
 * One square per task of the job: outline while pending, the worker's colour (pulsing) while leased, solid once
 * stored, a yellow flash when its lease is voided or re-issued, yellow while held by a worker that was killed and
 * not yet declared dead, red if it failed. A small yellow corner marks a task that was re-issued.
 */
export function TaskGrid({ grid, killed, placeholder = 203 }: { grid: Grid; killed: Set<number>; placeholder?: number }) {
  const box = useRef<HTMLDivElement>(null);
  const [dim, setDim] = useState({ w: 0, h: 0, fixed: false });
  const n = grid.ready ? grid.keys.length : placeholder;

  useEffect(() => {
    const el = box.current;
    if (!el) return;
    const col = el.parentElement;
    const mq = window.matchMedia(FIXED);
    // On one-screen layouts the grid gets the column's height minus its siblings, with the timeline row counted at
    // its minimum; whatever the squares leave over goes to the timeline, so there is never a gap under the grid.
    const read = () => {
      let h = 0;
      if (mq.matches && col) {
        const cs = getComputedStyle(col);
        const gap = parseFloat(cs.rowGap) || 0;
        let others = 0;
        const kids = Array.from(col.children) as HTMLElement[];
        for (const ch of kids) {
          if (ch === el) continue;
          const mt = parseFloat(getComputedStyle(ch).marginTop) || 0;
          const mb = parseFloat(getComputedStyle(ch).marginBottom) || 0;
          others += (ch.classList.contains("tl-row") ? TL_MIN : ch.getBoundingClientRect().height) + mt + mb;
        }
        h = col.clientHeight - parseFloat(cs.paddingTop) - parseFloat(cs.paddingBottom) - others - gap * (kids.length - 1) - 1;
      }
      setDim({ w: el.clientWidth, h, fixed: mq.matches });
    };
    const ro = new ResizeObserver(read);
    ro.observe(el);
    if (col) {
      ro.observe(col);
      for (const ch of Array.from(col.children)) if (ch !== el && !ch.classList.contains("tl-row")) ro.observe(ch);
    }
    mq.addEventListener("change", read);
    read();
    return () => {
      ro.disconnect();
      mq.removeEventListener("change", read);
    };
  }, []);

  const f = fit(n, dim.w, dim.h, dim.fixed);
  const style = f.size
    ? { gridTemplateColumns: `repeat(${f.cols}, ${f.size}px)`, gridAutoRows: `${f.size}px` }
    : { gridTemplateColumns: `repeat(${f.cols}, minmax(0, 1fr))` };
  const now = Date.now();

  return (
    <div className="tg-box" ref={box}>
      <div className={`tg ${f.size ? "sized" : "fluid"}`} style={{ ...style, gap: GAP }} role="img" aria-label={grid.ready ? `${grid.keys.length} tasks of ${grid.job ?? "no job"}` : "tasks loading"}>
        {grid.ready
          ? grid.keys.map((k, i) => {
              const st = grid.s[i];
              const w = grid.w[i];
              let cls = "tq";
              if (st === DONE) cls += ` d c${w}`;
              else if (st === LEASED) cls += killed.has(w) ? " o" : ` l c${w}`;
              else if (st === FAILED) cls += " f";
              if (grid.r[i]) cls += " ri";
              if (grid.flash[i] && now - grid.flash[i] < FLASH_MS) cls += " fl";
              const label = st === DONE ? "done" : st === LEASED ? "leased" : st === FAILED ? "failed" : "pending";
              return <i key={k} className={cls} title={`${k} ${label}${w >= 0 && st !== 0 ? ` ${grid.workers[w] ?? `w${w}`}` : ""}${grid.r[i] ? ", re-issued" : ""}`} />;
            })
          : Array.from({ length: n }, (_, i) => <i key={i} className="tq sk" />)}
      </div>
    </div>
  );
}
