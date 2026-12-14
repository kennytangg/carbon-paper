"use client";

import { HBarChart } from "./charts";
import { KV, Section } from "./sections";
import { Card, Tile } from "./ui";
import { D } from "@/lib/data";

const P = D.production;
const p0 = (v: number) => `${v.toFixed(0)}%`;
const p1 = (v: number) => `${v.toFixed(1)}%`;
const FIX = Object.fromEntries(P.fixes.map((f) => [f.key, f]));
const DZ = Object.fromEntries(P.danum.map((d) => [d.estimate, d]));
const TILE_KV = { marginTop: 6 };

const FIX_ROWS: [string, string][] = [
  ["paper", "Paper's map (E2 + canopy height + GEDI)"],
  ["map_pct", "Embeddings + canopy height + GEDI"],
  ["map_mu_realm_pct", "… × realm bias correction (the estimate)"],
  ["local3_pct", "… + 3 local plots, plain ratio"],
  ["local3_shrunk_realm_pct", "… + 3 local plots, shrunk"],
  ["local10_shrunk_realm_pct", "… + 10 local plots, shrunk"],
];
const HEIGHT_NAMES: Record<string, string> = {
  "Jucker 2018 Eq 10": "Jucker 2018 (Sabah lidar)",
  "Coomes 2017": "Coomes 2017 (Sepilok lidar)",
  "app as coded": "NusaCarbon formula, as coded",
  "app read as carbon": "NusaCarbon formula ÷ 0.47 (read as carbon)",
};

export function Production() {
  const est = FIX.map_mu_realm_pct;
  const cr = FIX.credit_region_q;
  return (
    <Section id="production" title="Toward production">
      <div className="grid tiles" style={{ marginBottom: 16 }}>
        <Tile
          label="Projects within ±25% of the field"
          value={p1(est.within_25pct_all)}
          detail={
            <KV
              style={TILE_KV}
              rows={[
                ["Paper's map", p0(FIX.paper.within_25pct_all)],
                ["Indonesian projects", `${p0(FIX.paper.within_25pct_hcsa)} → ${p0(est.within_25pct_hcsa!)}`],
              ]}
            />
          }
          status="good"
          statusText="Embeddings + realm bias correction"
          meter={est.within_25pct_all}
        />
        <Tile
          label="Unseen test: 35 Danum plots"
          value={p0(DZ.estimate.total_pct_of_field)}
          detail={
            <>
              of the field carbon, frozen method
              <KV
                style={TILE_KV}
                rows={[
                  ["Map alone", p0(DZ.map.total_pct_of_field)],
                  ["10-plot projects within ±25%", p0(DZ.estimate.draws10_within_25pct)],
                ]}
              />
            </>
          }
          status="good"
          statusText="Blind: sealed, committed, revealed"
          meter={DZ.estimate.total_pct_of_field}
        />
        <Tile
          label="Credit above the field amount"
          value={p1(cr.above_field_pct_all!)}
          detail={
            <KV
              style={TILE_KV}
              rows={[
                ["Target", "10%"],
                ["Was (one score per project)", p1(FIX.credit_project_q.above_field_pct_all!)],
                ["Median credit, % of field", p0(cr.median_pct_all)],
                ["Danum credit, % of field", p0(DZ.credit.total_pct_of_field)],
                ["Danum 10-plot projects above field", p0(DZ.credit.draws10_above_field_pct)],
              ]}
            />
          }
          status="good"
          statusText="One score per region"
          meter={cr.median_pct_all}
        />
        <Tile
          label="Tree count on the 2026 canopy map"
          value={p0(P.e4.v2.pct)}
          detail={
            <>
              of the field carbon
              <KV
                style={TILE_KV}
                rows={[
                  ["2024 map", p0(P.e4.v1.pct)],
                  ["Trees per ha, 2026 vs 2024", `${P.e4.v2.trees_ha.toFixed(0)} vs ${P.e4.v1.trees_ha.toFixed(0)}`],
                  ["Field stems per ha", `about ${D.trees_summary.stems_ha_median.toFixed(0)}`],
                ]}
              />
            </>
          }
          status="warning"
          statusText="Still blind to the understorey"
          meter={P.e4.v2.pct}
        />
      </div>
      <div className="grid two">
        <Card title="Effect of each fix" sub="% of 1,000 projects within ±25%; exploratory, post-reveal">
          <HBarChart
            ariaLabel="Share of projects within 25 percent of the field carbon for each fix"
            categories={FIX_ROWS.map(([, l]) => l)}
            series={[
              { label: "All projects", values: FIX_ROWS.map(([k]) => FIX[k].within_25pct_all) },
              { label: "Indonesian projects", values: FIX_ROWS.map(([k]) => FIX[k].within_25pct_hcsa) },
            ]}
            colors={["var(--series-1)", "var(--series-3)"]}
            format={p0}
            max={100}
          />
        </Card>
        <Card title="Unseen test: Danum" sub="Total carbon found, % of field" note="The map saturates in this tall forest.">
          <HBarChart
            ariaLabel="Carbon found on the unseen Danum plots"
            categories={["Map alone", "Estimate: map × realm bias", "Credit: map × safety factor"]}
            series={[{ label: "% of field", values: [DZ.map.total_pct_of_field, DZ.estimate.total_pct_of_field, DZ.credit.total_pct_of_field] }]}
            colors={["var(--series-1)"]}
            format={p0}
            refs={[{ value: 100, label: "Field = 100%" }]}
            max={110}
          />
          <KV
            rows={[
              ["Plots", `${DZ.estimate.plots} × 0.28 ha`],
              ["Measured", "2020"],
              ["Live stems", "4,201"],
              ["Mean biomass", "366 Mg/ha"],
            ]}
          />
        </Card>
        <Card title="Height equations, no training" sub="% of field total, 475 plots; Danum post-reveal">
          <HBarChart
            ariaLabel="Carbon found by published canopy height equations"
            categories={P.heights.map((h) => HEIGHT_NAMES[h.name] ?? h.name)}
            series={[
              { label: "2024 map", values: P.heights.map((h) => h.v1) },
              { label: "2026 map", values: P.heights.map((h) => h.v2) },
              { label: "Danum, 2026 map", values: P.heights.map((h) => h.danum) },
            ]}
            colors={["var(--series-2)", "var(--series-1)", "var(--series-4)"]}
            format={p0}
            refs={[{ value: 100, label: "Field = 100%" }]}
          />
        </Card>
        <Card title="Frozen method" sub="Committed before the Danum seal was opened">
          <KV
            style={{ marginTop: 0 }}
            rows={[
              ["Features, per 1 ha cell (Earth Engine)", "AlphaEarth embedding, canopy height (Meta, ETH), GEDI within 500 m and 1 km"],
              ["Map: LightGBM, log biomass, plot error", `${P.rrmse_prod.toFixed(1)}% (was ${P.rrmse_paper.toFixed(1)}%)`],
              ["Gain, 95% CI", `${(-P.rrmse_gain).toFixed(1)} pts (${(-P.rrmse_gain_hi).toFixed(1)} to ${(-P.rrmse_gain_lo).toFixed(1)})`, "Error points removed"],
              [
                "Estimate",
                <>
                  map × e<sup>−μ</sup>, μ = realm bias
                </>,
                "μ: mean bias of the other regions of the same realm",
              ],
              [
                "Credit",
                <>
                  map × e<sup>−q</sup>, δ = 0.1
                </>,
                "q: conformal quantile of one score per field-verified region",
              ],
              ["Growth, primary forest", "0.7 t/ha/yr", "IPCC 2019 default, Asian rainforest"],
              ["Growth, older secondary", "2.7 t/ha/yr", "IPCC 2019 default, Asian rainforest"],
              ["Growth, young secondary", "3.4 t/ha/yr", "IPCC 2019 default, Asian rainforest"],
              ["Field plots, if any", "0.25 to 1 ha, shrunk to the realm prior"],
            ]}
          />
        </Card>
      </div>
    </Section>
  );
}
