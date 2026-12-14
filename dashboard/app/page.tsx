import type { Metadata } from "next";
import { MapPage } from "@/components/map/MapPage";

export const metadata: Metadata = {
  title: { absolute: "NusaCarbon Lab: map" },
  description: "Draw a box on real satellite imagery and the paper's frozen carbon method runs on it, computed live by a cluster of workers with leases, failure detection and a content-addressed result store.",
};

/** The landing page: the map lab. The live distributed systems page is at /lab/. */
export default function Home() {
  return <MapPage />;
}
