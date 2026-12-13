import type { Metadata } from "next";
import { SiteNav } from "@/components/SiteNav";
import { LabPage } from "@/components/lab/LabPage";

export const metadata: Metadata = {
  title: "NusaCarbon Lab: live distributed systems demo",
  description:
    "Kill workers, the coordinator and Raft replicas of the NusaCarbon research systems, live: leases, failure detection, write-ahead log recovery, leader election, quorum and a tamper-evident hash chain.",
};

export default function Lab() {
  return (
    <>
      <header className="top">
        <div className="wrap wide">
          <SiteNav active="lab" />
          <div className="eyebrow">NusaCarbon · BINUS research · COMP6705001 Distributed Systems</div>
          <h1>Live distributed systems lab</h1>
          <p className="lede">
            The two distributed systems behind the paper, running for real on a small server: a job engine that farms satellite feature extraction out to
            worker processes, and a Raft-replicated, signed ledger for the blind benchmark protocol. Break them and watch them recover.
          </p>
        </div>
      </header>
      <LabPage />
      <footer>
        <div className="wrap wide">
          <div>
            Code: <code>distributed/cluster</code> (job engine), <code>distributed/ledger</code> (Raft ledger) and <code>lab/</code> (this controller) in{" "}
            <a href="https://github.com/kennytangg/carbon-paper" target="_blank" rel="noreferrer">
              github.com/kennytangg/carbon-paper
            </a>
            .
          </div>
          <div>
            Every process here is a real OS process in one container; kills are real SIGKILLs. Task durations follow the measured Planetary Computer latencies,
            sped up, and no external service is called.
          </div>
        </div>
      </footer>
    </>
  );
}
