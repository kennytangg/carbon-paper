import type { Metadata } from "next";
import { TopBar } from "@/components/TopBar";
import { HealthReadout } from "@/components/HealthReadout";
import { CourseTag } from "@/components/CourseTag";

export const metadata: Metadata = { title: "Map" };

export default function MapPage() {
  return (
    <>
      <TopBar active="map" readout={<HealthReadout />} />
      <main className="page placeholder">
        <div className="page-tag">
          <CourseTag course="ds" />
        </div>
        <p className="ph-line">Map lab: coming next</p>
      </main>
    </>
  );
}
