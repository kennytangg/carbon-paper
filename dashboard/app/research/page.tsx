import type { Metadata } from "next";
import { Accuracy, Clouds, Confidence, Crediting, GroundTruth, Method, Overview, Sequestration } from "@/components/sections";
import { HowItWorks, Simulations, Trees } from "@/components/trees";
import { Production } from "@/components/production";
import { TopBar } from "@/components/TopBar";
import { HealthReadout } from "@/components/HealthReadout";

export const metadata: Metadata = {
  title: "Research",
  description: "Satellite-only forest carbon estimates against field ground truth: accuracy, clouds, confidence and crediting, on 475 plots.",
};

const NAV = [
  ["overview", "Overview"],
  ["how", "How it works"],
  ["accuracy", "Accuracy"],
  ["trees", "Trees"],
  ["simulations", "Projects"],
  ["production", "Production"],
  ["ground-truth", "Ground truth"],
  ["clouds", "Clouds"],
  ["confidence", "Confidence"],
  ["crediting", "Crediting"],
  ["sequestration", "Growth"],
  ["method", "Method"],
] as const;

export default function Research() {
  return (
    <>
      <TopBar active="research" readout={<HealthReadout />} />
      <nav className="sec-nav" aria-label="Sections">
        {NAV.map(([id, label]) => (
          <a key={id} href={`#${id}`}>
            {label}
          </a>
        ))}
      </nav>
      <main className="page">
        <Overview />
        <HowItWorks />
        <Accuracy />
        <Trees />
        <Simulations />
        <Production />
        <GroundTruth />
        <Clouds />
        <Confidence />
        <Crediting />
        <Sequestration />
        <Method />
        <footer className="page-foot">
          <span>Kenny Tang, Riki Awal Syahputra, Richard Hans, BINUS University</span>
          <a href="https://github.com/kennytangg/carbon-paper" target="_blank" rel="noreferrer">
            github.com/kennytangg/carbon-paper
          </a>
          <span>
            data: <code>data/estimation/results/</code>
          </span>
        </footer>
      </main>
    </>
  );
}
