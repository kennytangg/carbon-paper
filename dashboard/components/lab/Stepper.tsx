"use client";

import type { Act, StepKey, Steps } from "./useLab";
import type { Snapshot } from "./types";

type Step = { key: StepKey; n: number; label: string; tip: string; run: () => void; disabled: boolean; busy: boolean };

/** Four numbered steps across the top of the live page; each one performs its action and is ticked once it has
 *  happened while the page was open. */
export function Stepper({ snap, act, pending, steps, policy, onHide }: { snap: Snapshot | null; act: Act; pending: string | null; steps: Steps; policy: string; onHide: () => void }) {
  const c = snap?.cluster;
  const l = snap?.ledger;
  const cool = snap?.guards.destructive_cooldown_s ?? 0;
  const running = c?.job?.state === "running";
  const coordUp = !!c && c.coordinator.alive && c.coordinator.restart_in_s == null;
  const alive = c?.workers.filter((w) => w.process_alive) ?? [];
  const victim = [...alive].sort((a, b) => b.leases - a.leases || b.done - a.done)[0];
  const leader = l?.leader ?? null;
  const busy = pending != null;

  const list: Step[] = [
    {
      key: "job",
      n: 1,
      label: "Run a job",
      tip: `Run ${c?.settings.tasks ?? 203} tasks with ${policy}`,
      run: () => act("cluster:submit", "/cluster/jobs", { policy }),
      disabled: !c || running || !coordUp || c.busy || busy,
      busy: pending === "cluster:submit",
    },
    {
      key: "kill",
      n: 2,
      label: "Kill a worker",
      tip: victim ? `SIGKILL ${victim.id}${running ? "" : " (run a job first to see its tasks move)"}` : "No worker to kill",
      run: () => victim && act(`cluster:kill:${victim.id}`, `/cluster/workers/${victim.id}/kill`),
      disabled: !victim || alive.length <= 1 || cool > 0 || busy,
      busy: !!victim && pending === `cluster:kill:${victim.id}`,
    },
    {
      key: "leader",
      n: 3,
      label: "Kill the leader",
      tip: leader ? `SIGKILL the Raft leader ${leader}` : "No leader right now",
      run: () => leader && act(`ledger:kill:${leader}`, `/ledger/nodes/${leader}/kill`),
      disabled: !leader || (l?.alive ?? 0) <= 1 || cool > 0 || busy,
      busy: !!leader && pending === `ledger:kill:${leader}`,
    },
    {
      key: "audit",
      n: 4,
      label: "Tamper and audit",
      tip: l?.tamper ? "Run the audit again" : "Edit a follower's disk, then audit",
      run: () => (l?.tamper ? act("ledger:audit", "/ledger/audit") : act("ledger:tamper", "/ledger/tamper")),
      disabled: !l || !l.leader || busy || (!l.tamper && cool > 0),
      busy: pending === "ledger:tamper" || pending === "ledger:audit",
    },
  ];
  const next = list.find((s) => !steps[s.key].done)?.key;

  return (
    <nav className="stepper" aria-label="Demo steps">
      <ol>
        {list.map((s) => {
          const st = steps[s.key];
          return (
            <li key={s.key} className={`${st.done ? "done" : ""}${s.key === next ? " next" : ""}`}>
              <button type="button" onClick={s.run} disabled={s.disabled} aria-busy={s.busy || undefined} title={s.tip}>
                <span className="num" aria-hidden>
                  {st.done ? (
                    <svg width="12" height="12" viewBox="0 0 16 16">
                      <path d="M3 8.5l3.2 3L13 4.5" fill="none" stroke="currentColor" strokeWidth="2" />
                    </svg>
                  ) : (
                    s.n
                  )}
                </span>
                <span className="lab">{s.label}</span>
                {st.result && <span className="res">{st.result}</span>}
                <span className="sr-only">{st.done ? ", done" : ""}</span>
              </button>
            </li>
          );
        })}
      </ol>
      <button type="button" className="icon-btn hide-steps" onClick={onHide} aria-label="Hide the steps" title="Hide the steps">
        <svg width="14" height="14" viewBox="0 0 16 16" aria-hidden>
          <path d="M4 4l8 8M12 4l-8 8" fill="none" stroke="currentColor" strokeWidth="1.5" />
        </svg>
      </button>
    </nav>
  );
}
