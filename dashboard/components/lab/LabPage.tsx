"use client";

import "./lab.css";
import { useEffect, useState } from "react";
import { TopBar } from "@/components/TopBar";
import { Readout } from "@/components/HealthReadout";
import { EventLog } from "./EventLog";
import { JobEngine, type Policy } from "./JobEngine";
import { Ledger } from "./Ledger";
import { Stepper } from "./Stepper";
import { useLab } from "./useLab";

const STEPS_KEY = "nc-steps-hidden";

/** The live showcase: demo steps on top, job engine on the left, Raft ledger on the right, events along the bottom. */
export function LabPage() {
  const { snap, log, conn, notice, pending, act, grid, gridVer, kills, lines, hist, steps } = useLab();
  const [policy, setPolicy] = useState<Policy>("affinity");
  const [hidden, setHidden] = useState(false);
  useEffect(() => {
    try {
      setHidden(localStorage.getItem(STEPS_KEY) === "1");
    } catch {
      /* storage unavailable */
    }
  }, []);
  const toggleSteps = (h: boolean) => {
    setHidden(h);
    try {
      if (h) localStorage.setItem(STEPS_KEY, "1");
      else localStorage.removeItem(STEPS_KEY);
    } catch {
      /* ignore */
    }
  };
  const g = snap?.guards;
  const resetIn = g?.reset_available_in_s ?? 0;
  const readout = snap ? (
    <Readout
      dot={conn === "live" ? "ok" : "warn"}
      viewers={snap.viewers}
      workers={[snap.cluster.workers.filter((w) => w.process_alive).length, snap.cluster.workers.length]}
      replicas={[snap.ledger.alive, snap.ledger.nodes.length]}
      leader={snap.ledger.leader}
    />
  ) : (
    <div className="readout">
      <span className={`live-dot ${conn === "reconnecting" ? "warn" : "off"}`} />
      <span className="sk sk-ro" />
    </div>
  );
  const actions = (
    <>
      {hidden && (
        <button type="button" className="btn ghost" onClick={() => toggleSteps(false)} title="Show the four demo steps">
          Steps
        </button>
      )}
      <button
        type="button"
        className="btn ghost"
        disabled={!snap || pending != null || resetIn > 0 || g?.resetting}
        onClick={() => act("demo:reset", "/reset")}
        title="Fresh coordinator data, fresh workers and a new ledger (at most once a minute)"
      >
        {resetIn > 0 ? `Reset ${Math.ceil(resetIn)} s` : "Reset"}
      </button>
    </>
  );
  return (
    <div className="live-app">
      <TopBar active="live" readout={readout} actions={actions} />
      {!hidden && <Stepper snap={snap} act={act} pending={pending} steps={steps} policy={policy} onHide={() => toggleSteps(true)} />}
      <main className="live" data-ver={gridVer}>
        <JobEngine snap={snap} act={act} pending={pending} notice={notice} grid={grid} kills={kills} line={lines.cluster} policy={policy} setPolicy={setPolicy} />
        <Ledger snap={snap} act={act} pending={pending} notice={notice} line={lines.ledger} hist={hist} log={log} />
        <EventLog log={log} ready={!!snap} />
      </main>
    </div>
  );
}
