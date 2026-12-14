import type { Metadata } from "next";
import { LabPage } from "@/components/lab/LabPage";

export const metadata: Metadata = {
  title: "Live",
  description: "A job engine and a Raft-replicated signed ledger running live: kill workers, the coordinator and replicas, tamper with a replica, and watch detection, re-leasing, election and the audit.",
};

/** Same live page as /, kept at /lab/ because the papers and the slides link here. */
export default function Lab() {
  return <LabPage />;
}
