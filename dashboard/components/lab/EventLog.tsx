"use client";

import { useMemo, useState } from "react";
import { CourseTag } from "@/components/CourseTag";
import { fmt } from "./bits";
import { areaOf, describe, isChatter, isPlanned } from "./describe";
import type { LabEvent } from "./types";

type Filter = "all" | "cluster" | "ledger";
const FILTERS: [Filter, string][] = [
  ["all", "All"],
  ["cluster", "Jobs"],
  ["ledger", "Ledger"],
];
const TAG: Record<string, string> = { cluster: "job", ledger: "raft", lab: "lab" };

/** Bottom strip: the merged event stream, newest first, scrolling inside its own box. */
export function EventLog({ log, ready }: { log: LabEvent[]; ready: boolean }) {
  const [filter, setFilter] = useState<Filter>("all");
  const rows = useMemo(() => log.filter((e) => !isChatter(e) && (filter === "all" || areaOf(e) === filter)).slice(0, 150), [log, filter]);
  return (
    <section className="evlog" aria-label="Event log">
      <div className="ev-head">
        <span className="lbl col-title">Events</span>
        <div className="chips" role="group" aria-label="Event source">
          {FILTERS.map(([v, label]) => (
            <button key={v} type="button" aria-pressed={filter === v} onClick={() => setFilter(v)}>
              {label}
            </button>
          ))}
        </div>
        <CourseTag course="ds" />
      </div>
      <ol className="ev-list" aria-live="off">
        {!ready && rows.length === 0
          ? Array.from({ length: 4 }, (_, i) => (
              <li key={i} className="ev">
                <span className="sk sk-line" />
              </li>
            ))
          : rows.map((e) => {
              const d = describe(e);
              return (
                <li key={`${e.id}-${e.type}`} className={`ev ${d.tone}${isPlanned(e) ? " planned" : ""}`}>
                  <time>{fmt.time(e.t)}</time>
                  <span className={`src ${e.src}`}>{TAG[e.src] ?? e.src}</span>
                  <span className="txt">{d.text}</span>
                </li>
              );
            })}
      </ol>
    </section>
  );
}
