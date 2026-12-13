import type { Metadata } from "next";
import { SiteNav } from "@/components/SiteNav";
import { Systems, type SystemsData } from "@/components/systems";
import raw from "@/data/systems.json";

export const metadata: Metadata = {
  title: "NusaCarbon Systems: measured distributed systems results",
  description:
    "Measured results of the NusaCarbon job engine (leases, failure detection, write-ahead log, scheduling policies) and the Raft-replicated signed ledger (commit latency, failover, chaos safety, tamper detection).",
};

const NAV = [
  ["overview", "Overview"],
  ["jobs", "Job engine"],
  ["ledger", "Replicated ledger"],
] as const;

export default function SystemsPage() {
  const data = raw as unknown as SystemsData;
  return (
    <>
      <header className="top">
        <div className="wrap">
          <SiteNav active="systems" />
          <div className="eyebrow">NusaCarbon · BINUS research · COMP6705001 Distributed Systems</div>
          <h1>Distributed systems results</h1>
          <p className="lede">
            How fast the job engine spreads satellite feature extraction over workers and survives their deaths, and how the replicated ledger commits, elects a
            new leader and exposes a tampered replica. Every number comes from the raw benchmark files in the repository.
          </p>
        </div>
      </header>
      <nav className="nav" aria-label="Sections">
        <div className="wrap">
          {NAV.map(([id, label]) => (
            <a key={id} href={`#${id}`}>
              {label}
            </a>
          ))}
        </div>
      </nav>
      <Systems data={data} />
      <footer>
        <div className="wrap">
          <div>
            Code and raw results:{" "}
            <a href="https://github.com/kennytangg/carbon-paper" target="_blank" rel="noreferrer">
              github.com/kennytangg/carbon-paper
            </a>{" "}
            (<code>distributed/</code>, <code>data/estimation/results/ds/</code>).
          </div>
        </div>
      </footer>
    </>
  );
}
