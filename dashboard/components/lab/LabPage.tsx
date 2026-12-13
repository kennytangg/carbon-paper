"use client";

import { ClusterPanel } from "./ClusterPanel";
import { EventLog } from "./EventLog";
import { LedgerPanel } from "./LedgerPanel";
import { Btn, NoticeLine } from "./bits";
import { useLab } from "./useLab";

export function LabPage() {
  const { snap, log, conn, notice, pending, act } = useLab();
  const g = snap?.guards;
  return (
    <>
      <div className="lab-strip">
        <div className="wrap wide">
          <span className={`conn ${conn}`}>{conn === "live" ? "Connected: live" : conn === "connecting" ? "Connecting..." : "Reconnecting..."}</span>
          {snap && (
            <span className="muted">
              {snap.viewers} viewer{snap.viewers === 1 ? "" : "s"} · actions are shared by everyone on this page
              {g && g.destructive_cooldown_s > 0 ? ` · next kill allowed in ${Math.ceil(g.destructive_cooldown_s)} s` : ""}
            </span>
          )}
          <span className="spacer" />
          <a className="jump" href="#event-log">
            Event log
          </a>
          <Btn
            busy={pending === "demo:reset"}
            disabled={!snap || pending != null || (g?.reset_available_in_s ?? 0) > 0 || g?.resetting}
            onClick={() => act("demo:reset", "/reset")}
            title="Fresh coordinator data, fresh workers and a new ledger (at most once a minute)"
          >
            {g && g.reset_available_in_s > 0 ? `Reset demo (in ${Math.ceil(g.reset_available_in_s)} s)` : "Reset demo"}
          </Btn>
        </div>
      </div>
      <main className="wrap wide">
        <NoticeLine notice={notice} prefix="demo" />
        <div className="card guide">
          <h3>How to use this page</h3>
          <ol className="steps">
            <li>
              <b>Run a job</b> with a scheduling policy. While it runs, <b>kill a worker</b>: its card turns amber (killed, not yet detected), then red when the
              coordinator&apos;s failure detector declares it dead; the timeline marks the detection and the re-issued lease.
            </li>
            <li>
              <b>Kill the coordinator</b> mid-job: it comes back on the same data directory, replays its write-ahead log and the job finishes with no task lost or
              stored twice.
            </li>
            <li>
              In the ledger, <b>write entries</b>, then <b>kill the leader</b> and watch a follower win the next term. Kill two replicas to lose the quorum.
            </li>
            <li>
              <b>Tamper with a follower</b>: Raft keeps committing, and the audit names the replica and the entry that were edited.
            </li>
          </ol>
          <p className="note">
            Killed processes restart by themselves after about 20 s (sooner when most ledger replicas are down), a tampered ledger resets itself after a few
            minutes, and actions are rate limited per visitor with a short shared cooldown on kills. Nothing here touches NusaCarbon production.
          </p>
        </div>
        <div className="lab-layout">
          <div className="lab-main">
            {snap ? (
              <>
                <ClusterPanel snap={snap} act={act} pending={pending} notice={notice} />
                <LedgerPanel snap={snap} act={act} pending={pending} notice={notice} />
              </>
            ) : (
              <div className="card skeleton">
                <h3>Connecting to the lab...</h3>
                <p className="sub">
                  The live demo needs its controller (<code>python -m lab.controller</code>). If this stays empty, the lab is restarting or this copy of the site
                  is static only; the measured results are on the Systems page.
                </p>
              </div>
            )}
          </div>
          <aside className="lab-side">
            <EventLog log={log} conn={conn} />
          </aside>
        </div>
      </main>
    </>
  );
}
