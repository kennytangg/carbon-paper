import type { Metadata } from "next";
import { LabPage } from "@/components/lab/LabPage";

export const metadata: Metadata = {
  title: { absolute: "NusaCarbon Lab: live distributed systems" },
  description: "A job engine and a Raft-replicated signed ledger running live: kill workers, the coordinator and replicas, tamper with a replica, and watch detection, re-leasing, election and the audit.",
};

export default function Home() {
  return <LabPage />;
}
