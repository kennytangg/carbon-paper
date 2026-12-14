import type { Metadata } from "next";
import { MapPage } from "@/components/map/MapPage";

export const metadata: Metadata = { title: "Map" };

/** Same map lab as /, kept at /map/ for links made before it became the landing page. */
export default function MapAlias() {
  return <MapPage />;
}
