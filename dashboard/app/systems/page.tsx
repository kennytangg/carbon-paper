import type { Metadata } from "next";
import { TopBar } from "@/components/TopBar";
import { HealthReadout } from "@/components/HealthReadout";
import { Systems, type SystemsData } from "@/components/systems";
import raw from "@/data/systems.json";

export const metadata: Metadata = {
  title: "Benchmarks",
  description: "Measured results of the NusaCarbon job engine (leases, failure detection, write-ahead log, scheduling) and the Raft-replicated signed ledger (commits, failover, chaos safety, tamper detection).",
};

export default function SystemsPage() {
  return (
    <>
      <TopBar active="systems" readout={<HealthReadout />} />
      <Systems data={raw as unknown as SystemsData} />
    </>
  );
}
