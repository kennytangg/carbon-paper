"use client";

import { useEffect, useState } from "react";

type Health = {
  cluster?: { workers_alive?: number; workers?: number; coordinator_alive?: boolean };
  ledger?: { nodes_alive?: number; nodes?: number; leader?: string | null };
};

/** The live system's health on the static pages: one small read every 10 s, hidden when the lab is not reachable. */
export function HealthReadout() {
  const [h, setH] = useState<Health | null>(null);
  useEffect(() => {
    let stop = false;
    const read = () =>
      fetch("/lab-api/health", { cache: "no-store" })
        .then((r) => (r.ok ? r.json() : null))
        .then((j) => !stop && setH(j && j.cluster ? (j as Health) : null))
        .catch(() => !stop && setH(null));
    read();
    const t = setInterval(read, 10000);
    return () => {
      stop = true;
      clearInterval(t);
    };
  }, []);
  if (!h) return null;
  return (
    <Readout
      dot="ok"
      workers={[h.cluster?.workers_alive ?? 0, h.cluster?.workers ?? 0]}
      replicas={[h.ledger?.nodes_alive ?? 0, h.ledger?.nodes ?? 0]}
      leader={h.ledger?.leader ?? null}
    />
  );
}

export function Readout({
  dot,
  viewers,
  workers,
  replicas,
  leader,
}: {
  dot: "ok" | "warn" | "off";
  viewers?: number;
  workers: [number, number];
  replicas: [number, number];
  leader: string | null;
}) {
  const wTone = workers[0] === workers[1] ? "" : "warn";
  const rTone = replicas[0] === replicas[1] ? "" : replicas[0] * 2 > replicas[1] ? "warn" : "bad";
  return (
    <div className="readout" role="status">
      <span className={`live-dot ${dot}`} title={dot === "ok" ? "Live" : dot === "warn" ? "Reconnecting" : "Offline"} />
      {viewers != null && (
        <span className="ro-viewers" title="People watching this page now">
          {viewers} <small>{viewers === 1 ? "viewer" : "viewers"}</small>
        </span>
      )}
      <span className={`ro-item ${wTone}`} title="Worker processes up">
        {workers[0]}/{workers[1]} <small>workers</small>
      </span>
      <span className={`ro-item ${rTone}`} title="Raft replicas up">
        {replicas[0]}/{replicas[1]} <small>replicas</small>
      </span>
      <span className={`ro-item ${leader ? "" : "bad"}`} title="Current Raft leader">
        <small>leader</small> {leader ?? "none"}
      </span>
    </div>
  );
}
