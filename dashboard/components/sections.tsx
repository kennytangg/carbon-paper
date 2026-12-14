"use client";

import { Fragment, useState, type CSSProperties, type ReactNode } from "react";
import { CourseTag } from "./CourseTag";
import { Details } from "./Details";
import { ColumnChart, HBarChart, LineChart, RangeChart, ScatterChart, Segmented } from "./charts";
import { Card, TableView, Tile } from "./ui";
import { D, H, DATASET_SHORT, accuracy, pct, share } from "@/lib/data";

type Metric = "acc" | "err";
const metricOpts: { value: Metric; label: string }[] = [
  { value: "acc", label: "Accuracy" },
  { value: "err", label: "Error" },
];
const asMetric = (m: Metric, err: number) => (m === "acc" ? accuracy(err) : err);
const range = (a: number, b: number, nd = 0) => {
  const [lo, hi] = [Math.min(a, b), Math.max(a, b)];
  return lo.toFixed(nd) === hi.toFixed(nd) ? `${lo.toFixed(nd)}%` : `${lo.toFixed(nd)} to ${hi.toFixed(nd)}%`;
};
/** A difference in points with its 95% interval. */
const pts = (v: number, lo: number, hi: number) => `${v.toFixed(1)} pts (${lo.toFixed(1)} to ${hi.toFixed(1)})`;

const ACC_TIP =
  "Accuracy = 100 minus relative RMSE against the field value (Chave 2014 allometry, × 0.47 carbon fraction, × 44/12 for CO₂). The satellite model never saw the field values of the region it was scored on.";

export function Section({ id, title, tip, children }: { id: string; title: string; tip?: string; children: ReactNode }) {
  return (
    <section className="block" id={id}>
      <div className="wrap">
        <div className="sec-h">
          <h2>{title}</h2>
          <CourseTag course="rm" />
        </div>
        {tip && (
          <div className="sec-dtl">
            <Details>
              <p>{tip}</p>
            </Details>
          </div>
        )}
        {children}
      </div>
    </section>
  );
}

/** Label and value pairs: the home for any figure that used to sit in a sentence. Third item is a tooltip. */
export type KVRow = [label: string, value: ReactNode, tip?: string];
export function KV({ rows, style }: { rows: (KVRow | false | null | undefined)[]; style?: CSSProperties }) {
  return (
    <dl className="kv" style={{ marginTop: 10, ...style }}>
      {rows
        .filter((r): r is KVRow => !!r)
        .map(([label, value, tip]) => (
          <Fragment key={label}>
            <dt title={tip}>{label}</dt>
            <dd>{value}</dd>
          </Fragment>
        ))}
    </dl>
  );
}
const TILE_KV: CSSProperties = { marginTop: 6 };

/* ================================================================== overview */

export function Overview() {
  const acc1ha = accuracy(H.plot_1ha_best);
  const proj = [accuracy(H.project_k0_labriere), accuracy(H.project_k0_geotrees)];
  const avg20 = [accuracy(H.avg20_labriere), accuracy(H.avg20_geotrees)];
  const simMap = D.simulations_summary.find((r) => r.estimate === "map")!;
  const e4All = D.tree_benchmark.find((r) => r.subset === "All" && r.estimator === "E4 count + formula (as is)")!;
  return (
    <Section id="overview" title="Overview" tip={ACC_TIP}>
      <div className="hero">
        <div className="card">
          <div className="eyebrow" title={ACC_TIP}>
            1&nbsp;ha Labrière plots, satellite only
          </div>
          <div className="hero-figure">{acc1ha.toFixed(0)}%</div>
          <div className="meter" aria-hidden>
            <div style={{ width: `${acc1ha}%` }} />
          </div>
          <KV
            rows={[
              ["Error (relative RMSE)", pct(H.plot_1ha_best)],
              ["Sentinel, Landsat, PALSAR only", `${accuracy(H.plot_1ha_base).toFixed(0)}%`],
            ]}
          />
        </div>
        <div className="card">
          <h3>Accuracy by area</h3>
          <KV
            rows={[
              ["0.05 ha plot (HCSA Indonesia)", `${accuracy(H.hcsa_best).toFixed(0)}%`],
              ["1 ha plot (Labrière)", `${acc1ha.toFixed(0)}%`],
              ["Project total, no plots (Labrière, GEO-TREES)", range(proj[0], proj[1])],
              ["Average of 20 plots (Labrière, GEO-TREES)", range(avg20[0], avg20[1])],
            ]}
          />
        </div>
      </div>
      <div className="grid tiles">
        <Tile
          label="Project total, no field plots, outside Indonesia"
          value={range(proj[0], proj[1])}
          detail={
            <KV
              style={TILE_KV}
              rows={[
                ["Error, Labrière", pct(H.project_k0_labriere)],
                ["Error, GEO-TREES", pct(H.project_k0_geotrees)],
              ]}
            />
          }
          status="good"
          statusText="Usable for screening"
          meter={Math.min(...proj)}
        />
        <Tile
          label="Average of 20 plots"
          value={range(avg20[0], avg20[1])}
          detail={
            <KV
              style={TILE_KV}
              rows={[
                ["Error, Labrière", pct(H.avg20_labriere)],
                ["Error, GEO-TREES", pct(H.avg20_geotrees)],
              ]}
            />
          }
          status="good"
          statusText="Errors cancel out"
          meter={Math.min(...avg20)}
        />
        <Tile
          label="All 475 plots, per plot"
          value={`${accuracy(H.all_best).toFixed(0)}%`}
          detail={
            <KV
              style={TILE_KV}
              rows={[
                ["Error", `${pct(H.all_best)} (was ${pct(H.all_base)})`],
                ["Gain, 95% CI", pts(-H.gain_all, -H.gain_all_hi, -H.gain_all_lo)],
              ]}
            />
          }
          status="warning"
          statusText="Mixed plot sizes"
          meter={accuracy(H.all_best)}
        />
        <Tile
          label="Indonesia, 0.05 ha, per plot"
          value={`${accuracy(H.hcsa_best).toFixed(0)}%`}
          detail={
            <KV
              style={TILE_KV}
              rows={[
                ["Error", pct(H.hcsa_best)],
                ["Province total", `${accuracy(H.project_k0_hcsa).toFixed(0)}% (error ${pct(H.project_k0_hcsa)})`],
              ]}
            />
          }
          status="critical"
          statusText="Not usable per plot"
          meter={accuracy(H.hcsa_best)}
        />
        <Tile
          label="Clear Sentinel-2 views, Indonesia"
          value={share(H.idn_clear_share)}
          detail={<KV style={TILE_KV} rows={[["Lost to a 30% scene filter", share(H.idn_scene30_clear_rejected)]]} />}
          status="warning"
          statusText="Mask per plot, not per scene"
        />
        <Tile
          label="Over-credited, conformal crediting"
          value={share(H.sat_conformal_over)}
          detail={
            <KV
              style={TILE_KV}
              rows={[
                ["Test projects", String(H.n_projects)],
                ["Target", "10%"],
                ["Credit kept, satellite only", share(H.sat_conformal_yield)],
                ["Credit kept, + canopy height + GEDI", share(H.gee_conformal_yield)],
                ["VM0047, 5 to 10 field plots", range(H.vm0047_field_over_min * 100, H.vm0047_field_over_max * 100)],
              ]}
            />
          }
          status="good"
          statusText="Meets its target"
        />
        <Tile
          label="Carbon found, median of 1,000 projects"
          value={`${simMap.median_pct.toFixed(0)}%`}
          detail={
            <KV
              style={TILE_KV}
              rows={[
                ["Project size", "1,000 ha"],
                ["Projects within ±25%", `${simMap.within_25pct.toFixed(0)}%`],
              ]}
            />
          }
          status="good"
          statusText="Close at project scale"
          meter={simMap.within_25pct}
        />
        <Tile
          label="Field stems found from space"
          value={`${D.trees_summary.count_sat_share_of_stems_pct.toFixed(0)}%`}
          detail={<KV style={TILE_KV} rows={[["Carbon found, count + formula", `${e4All.sat_pct_of_field_total.toFixed(0)}%`]]} />}
          status="critical"
          statusText="Canopy, not stems"
          meter={D.trees_summary.count_sat_share_of_stems_pct}
        />
      </div>
    </Section>
  );
}

/* ================================================================== accuracy */

const GEE_LABELS: Record<string, string> = {
  "baseline E2": "Sentinel-1/2 + Landsat + PALSAR (baseline)",
  "+ canopy height": "+ 1 m canopy height map",
  "+ GEDI": "+ GEDI lidar",
  "+ CCI": "+ ESA CCI biomass map",
  "+ canopy height + GEDI": "+ canopy height + GEDI (best)",
  "+ all new inputs": "+ all new inputs",
  "canopy height + GEDI only (no optical/radar)": "Canopy height + GEDI only",
  "height only, power law (1 m CHM)": "Canopy height only, power law",
  "product: GEDI L4A 1 km": "GEDI L4A biomass, as published",
  "product: GEDI L4B": "GEDI L4B biomass, as published",
  "product: ESA CCI": "ESA CCI biomass, as published",
  "product: Chloris (earlier E0)": "Chloris biomass, as published",
};
const LADDER_LABELS: Record<string, string> = {
  "optical only (S2 + Landsat)": "Optical only (Sentinel-2 + Landsat)",
  "radar only (S1 + PALSAR)": "Radar only (Sentinel-1 + PALSAR)",
  "optical + radar": "Optical + radar",
  "optical + radar + terrain (E2)": "Optical + radar + terrain",
  "E2 + Chloris product as feature": "+ Chloris map as an input",
  "E2 + Chloris + plot footprint": "+ Chloris + plot size",
  "Ensemble: mean(E2, Chloris)": "Average of model and Chloris",
  "E0 Chloris (reference)": "Chloris map alone",
};
type Subset = "All" | "Labriere2018" | "GEO-TREES" | "HCSA_Indonesia";
const subsetOpts: { value: Subset; label: string }[] = [
  { value: "All", label: "All plots" },
  { value: "Labriere2018", label: "Labrière 1 ha" },
  { value: "GEO-TREES", label: "GEO-TREES" },
  { value: "HCSA_Indonesia", label: "HCSA 0.05 ha" },
];
const DS3 = ["Labriere2018", "GEO-TREES", "HCSA_Indonesia"] as const;

function logDomain(vals: number[]): [number, number] {
  const steps = (e: number) => [1, 2, 5].map((m) => m * Math.pow(10, e));
  const mn = Math.min(...vals);
  const mx = Math.max(...vals);
  let lo = 1;
  for (let e = -1; e < 5; e++) for (const s of steps(e)) if (s <= mn) lo = s;
  let up = 10000;
  for (let e = 4; e >= -1; e--) for (const s of [...steps(e)].reverse()) if (s >= mx) up = s;
  return [lo, up];
}

export function Accuracy() {
  const [subset, setSubset] = useState<Subset>("Labriere2018");
  const [metric, setMetric] = useState<Metric>("acc");
  const [model, setModel] = useState<"g" | "b">("g");
  const [psModel, setPsModel] = useState<"best" | "base">("best");

  const gee = Object.keys(GEE_LABELS).map((k) => D.accuracy_gee.find((r) => r.model_name === k && r.subset === subset));
  const ladder = Object.keys(LADDER_LABELS).map((k) => D.ladder.find((r) => r.model_name === k && r.subset === subset));
  const fmt = (v: number) => `${v.toFixed(metric === "acc" ? 0 : 1)}%`;
  const accMax = metric === "acc" ? 100 : undefined;

  const scatter = D.scatter
    .filter((p) => p.y > 0 && p[model] > 0)
    .map((p) => ({ x: p.y, y: p[model], s: DS3.indexOf(p.d as (typeof DS3)[number]) }))
    .filter((p) => p.s >= 0);
  const domain = logDomain(D.scatter.flatMap((p) => [p.y, p.b, p.g]).filter((v) => v > 0));

  const psName = psModel === "best" ? "+ canopy height + GEDI" : "baseline E2";
  const ps = DS3.map((d) => D.project_scale.find((r) => r.model === psName && r.dataset === d)!);
  const boot = D.accuracy_gee_bootstrap;
  const seeds = D.seed_stability;
  const seedRange = (k: string) => {
    const v = seeds.map((s) => s[k]);
    return `${Math.min(...v).toFixed(1)} to ${Math.max(...v).toFixed(1)}%`;
  };

  return (
    <Section
      id="accuracy"
      title="Accuracy"
      tip={`${ACC_TIP} LightGBM, leave-one-region-out: each plot is predicted by a model trained only on the other regions.`}
    >
      <div className="controls">
        <Segmented label="Dataset" options={subsetOpts} value={subset} onChange={setSubset} />
        <Segmented label="Show as" options={metricOpts} value={metric} onChange={setMetric} />
      </div>
      <div className="grid two">
        <Card title="Satellite inputs" sub={`${DATASET_SHORT[subset]}, ${gee[0]?.n_samples ?? ""} plots`}>
          <HBarChart
            ariaLabel="Accuracy by satellite input set"
            categories={Object.values(GEE_LABELS)}
            series={[{ label: metric === "acc" ? "Accuracy" : "Error", values: gee.map((r) => (r ? asMetric(metric, r.rrmse_pct) : null)) }]}
            format={fmt}
            max={accMax}
            emphasize={[4]}
            tipExtra={(ci) => {
              const r = gee[ci];
              return r
                ? [
                    { label: "Relative RMSE", value: pct(r.rrmse_pct) },
                    { label: "Bias", value: pct(r.relative_bias_pct) },
                    { label: "R²", value: r.r2_score.toFixed(2) },
                    { label: "Plots", value: String(r.n_samples) },
                  ]
                : [];
            }}
          />
          <KV
            rows={boot.map(
              (b): KVRow => [
                `Gain from canopy height + GEDI, ${DATASET_SHORT[b.subset] ?? b.subset}`,
                pts(-b.diff_points, -b.ci_hi, -b.ci_lo),
                "Error points removed; region-bootstrap 95% CI",
              ],
            )}
          />
          <TableView
            rows={gee.filter((r): r is NonNullable<typeof r> => !!r)}
            cols={[
              { key: "m", label: "Inputs", get: (r) => GEE_LABELS[r.model_name] },
              { key: "n", label: "Plots", num: true, get: (r) => r.n_samples },
              { key: "e", label: "rRMSE", num: true, get: (r) => pct(r.rrmse_pct) },
              { key: "a", label: "Accuracy", num: true, get: (r) => pct(accuracy(r.rrmse_pct)) },
              { key: "b", label: "Bias", num: true, get: (r) => pct(r.relative_bias_pct) },
              { key: "r2", label: "R²", num: true, get: (r) => r.r2_score.toFixed(2) },
            ]}
          />
        </Card>
        <Card title="Satellite vs field">
          <div className="controls">
            <Segmented
              label="Model"
              options={[
                { value: "g", label: "+ canopy height + GEDI" },
                { value: "b", label: "Baseline sensors" },
              ]}
              value={model}
              onChange={setModel}
            />
          </div>
          <ScatterChart
            ariaLabel="Observed versus predicted biomass per plot"
            points={scatter}
            labels={DS3.map((d) => DATASET_SHORT[d])}
            domain={domain}
            xLabel="Field ground truth (Mg/ha, log scale)"
            yLabel="Satellite estimate (Mg/ha, log scale)"
            unit=" Mg/ha"
            height={440}
          />
        </Card>
        <Card title="By scale">
          <div className="controls">
            <Segmented
              label="Model"
              options={[
                { value: "best", label: "+ canopy height + GEDI" },
                { value: "base", label: "Baseline sensors" },
              ]}
              value={psModel}
              onChange={setPsModel}
            />
          </div>
          <ColumnChart
            ariaLabel="Accuracy by aggregation scale"
            categories={DS3.map((d) => DATASET_SHORT[d].replace(", ", "\n"))}
            series={[
              { label: "One plot", values: ps.map((r) => asMetric(metric, r.agg_n1)) },
              { label: "Average of 10", values: ps.map((r) => asMetric(metric, r.agg_n10)) },
              { label: "Average of 20", values: ps.map((r) => asMetric(metric, r.agg_n20)) },
              { label: "Region total, no plots", values: ps.map((r) => asMetric(metric, r.kshot_k0)) },
            ]}
            format={fmt}
            yMax={metric === "acc" ? 100 : undefined}
          />
          <KV
            rows={[
              [
                "Region total error, no plots, outside Indonesia",
                range(H.project_k0_labriere, H.project_k0_geotrees, 1),
                "With canopy height + GEDI; Labrière and GEO-TREES",
              ],
            ]}
          />
          <TableView
            rows={D.project_scale}
            cols={[
              { key: "m", label: "Model", get: (r) => (r.model === "baseline E2" ? "Baseline" : "+ CHM + GEDI") },
              { key: "d", label: "Dataset", get: (r) => DATASET_SHORT[r.dataset] },
              { key: "1", label: "1 plot", num: true, get: (r) => pct(r.agg_n1) },
              { key: "10", label: "Avg 10", num: true, get: (r) => pct(r.agg_n10) },
              { key: "20", label: "Avg 20", num: true, get: (r) => pct(r.agg_n20) },
              { key: "k0", label: "Total, 0 plots", num: true, get: (r) => pct(r.kshot_k0) },
              { key: "k10", label: "Total, 10 plots", num: true, get: (r) => pct(r.kshot_k10) },
              { key: "k20", label: "Total, 20 plots", num: true, get: (r) => pct(r.kshot_k20) },
            ]}
            summary="Show the numbers (errors, %)"
          />
        </Card>
        <Card title="Sensor ladder, earlier inputs" sub={DATASET_SHORT[subset]}>
          <HBarChart
            ariaLabel="Accuracy by sensor combination"
            categories={Object.values(LADDER_LABELS)}
            series={[{ label: metric === "acc" ? "Accuracy" : "Error", values: ladder.map((r) => (r ? asMetric(metric, r.rrmse_pct) : null)) }]}
            format={fmt}
            max={accMax}
            tipExtra={(ci) => {
              const r = ladder[ci];
              return r ? [{ label: "Relative RMSE", value: pct(r.rrmse_pct) }, { label: "R²", value: r.r2_score.toFixed(2) }] : [];
            }}
          />
          <KV
            rows={[
              ["Error over 5 seeds, all plots", seedRange("All")],
              ["Error over 5 seeds, Labrière", seedRange("Labriere2018")],
            ]}
          />
        </Card>
      </div>
    </Section>
  );
}

/* ================================================================== ground truth */

const RHO_TIP = "ρ: correlation between the two censuses of the same trees (VM0047 Eq. 28)";

export function GroundTruth() {
  const plots = D.gt_plots;
  const hw = [...plots.map((p) => p.rel_hw95_pct)].sort((a, b) => a - b);
  const medHw = hw[Math.floor(hw.length / 2)];
  const gp = D.gt_project;
  const blocks = D.gt_safe_blocks;
  const region = (r: string) => r.replace("IDN_", "").replace(/([a-z])([A-Z])/g, "$1 $2");
  const sniMeets = gp.filter((r) => r.SNI7724_meets_20pct).length;
  return (
    <Section
      id="ground-truth"
      title="Ground truth uncertainty"
      tip="The field value is also a model: diameter, height and wood density through Chave 2014. Errors propagated by Monte Carlo (IPCC Approach 2); provinces scored against SNI 7724, VM0047, AR-TOOL14, Gold Standard and VMD0017."
    >
      <div className="grid two">
        <Card title="Field value per plot" sub={`${plots.length} HCSA plots, Monte Carlo 95% range`}>
          <RangeChart
            ariaLabel="Ground truth biomass per plot with 95% interval"
            items={plots.map((p) => ({
              v: p.agb_mc_median,
              lo: p.agb_lo95,
              hi: p.agb_hi95,
              title: region(p.region),
              extra: String(p.n_trees),
            }))}
            domain={logDomain(plots.flatMap((p) => [p.agb_lo95, p.agb_hi95]).filter((v) => v > 0))}
            yLabel="Above-ground biomass (Mg/ha, log scale)"
            unit=" Mg/ha"
          />
          <KV rows={[["Median 95% half-width, one plot", `±${medHw.toFixed(0)}%`]]} />
        </Card>
        <Card title="Province uncertainty" sub="U90 of the province mean, sampling + measurement">
          <HBarChart
            ariaLabel="Province uncertainty"
            categories={gp.map((r) => region(r.region))}
            series={[{ label: "90% uncertainty", values: gp.map((r) => r.u90_total_pct) }]}
            format={(v) => `${v.toFixed(0)}%`}
            refs={[
              { value: 10, label: "VM0047 10%" },
              { value: 20, label: "SNI 20%" },
            ]}
            tipExtra={(ci) => [
              { label: "Plots", value: String(gp[ci].n_plots) },
              { label: "Plots for ±10%", value: String(gp[ci].n_needed_10pct_90) },
              { label: "VM0047 deduction", value: pct(gp[ci].deduct_VM0047_pct) },
            ]}
          />
          <KV
            rows={[
              ["Meet SNI 7724 (U90 ≤ 20%)", `${sniMeets} of ${gp.length} provinces`],
              ["VM0047: no deduction below", "10%"],
              ...gp
                .filter((r) => !r.SNI7724_meets_20pct)
                .map((r): KVRow => [`${region(r.region)}: plots for ±10%`, `${r.n_needed_10pct_90} (has ${r.n_plots})`]),
            ]}
          />
          <TableView
            rows={gp}
            cols={[
              { key: "r", label: "Province", get: (r) => region(r.region) },
              { key: "n", label: "Plots", num: true, get: (r) => r.n_plots },
              { key: "u", label: "U90", num: true, get: (r) => pct(r.u90_total_pct) },
              { key: "v", label: "VM0047", num: true, get: (r) => pct(r.deduct_VM0047_pct) },
              { key: "a", label: "AR-TOOL14", num: true, get: (r) => pct(r.deduct_ARTOOL14_pct) },
              { key: "g", label: "Gold Std.", num: true, get: (r) => pct(r.deduct_GS_pct) },
              { key: "d", label: "VMD0017", num: true, get: (r) => pct(r.deduct_VMD0017_pct) },
              { key: "s", label: "SNI ≤20%", get: (r) => (r.SNI7724_meets_20pct ? "meets" : "fails") },
              { key: "k", label: "Plots for ±10%", num: true, get: (r) => r.n_needed_10pct_90 },
            ]}
            summary="Show deductions under each standard"
          />
        </Card>
        <Card wide title="Growth uncertainty, SAFE" sub="U90 of yearly biomass change per block, Sabah">
          <ColumnChart
            ariaLabel="Growth uncertainty by block"
            categories={blocks.map((b) => b.block)}
            series={[
              { label: "Ignoring ρ", values: blocks.map((b) => b.U90_rho0_pct) },
              { label: "With measured ρ", values: blocks.map((b) => b.U90_rho_pct) },
            ]}
            format={(v) => `${v.toFixed(0)}%`}
            refs={[{ value: 100, label: "100%: whole credit deducted" }]}
            height={240}
            yLabel="U90 (%)"
          />
          <KV
            rows={[
              ["Blocks fully deducted, ρ ignored", `${blocks.filter((b) => b.deduct_rho0_pct >= 100).length} of ${blocks.length}`, RHO_TIP],
              ["Blocks fully deducted, measured ρ", `${blocks.filter((b) => b.deduct_rho_pct >= 100).length} of ${blocks.length}`, RHO_TIP],
            ]}
          />
          <TableView
            rows={blocks}
            cols={[
              { key: "b", label: "Block", get: (r) => r.block },
              { key: "n", label: "Plots", num: true, get: (r) => r.n_plots },
              { key: "g", label: "ΔAGB (Mg/ha/yr)", num: true, get: (r) => r.dagb_Mg_ha_yr.toFixed(2) },
              { key: "rho", label: "ρ", num: true, get: (r) => r.rho_t0_t1.toFixed(2) },
              { key: "u0", label: "U90, ρ=0", num: true, get: (r) => pct(r.U90_rho0_pct, 0) },
              { key: "u1", label: "U90, ρ", num: true, get: (r) => pct(r.U90_rho_pct, 0) },
              { key: "d0", label: "Deduct, ρ=0", num: true, get: (r) => pct(r.deduct_rho0_pct, 0) },
              { key: "d1", label: "Deduct, ρ", num: true, get: (r) => pct(r.deduct_rho_pct, 0) },
            ]}
          />
        </Card>
      </div>
    </Section>
  );
}

/* ================================================================== clouds */

const GROUPS = ["Indonesia (HCSA)", "Borneo, Sabah (SAFE)", "Asia, other", "Africa", "Americas"];
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const STRATEGY: Record<string, string> = {
  naive: "Leave gaps to the model",
  dropout: "Train with optical dropped",
  switch: "Switch to a radar-only model",
  impute: "Fill gaps with averages",
};

export function Clouds() {
  const [grp, setGrp] = useState<"Indonesia (HCSA)" | "all">("Indonesia (HCSA)");
  const scene = D.cloud_scene.filter((r) => r.group === grp);
  const sc30 = scene.find((r) => r.scene_threshold_pct === 30);
  const rob = D.cloud_robustness.filter((r) => r.subset === "all");
  const nLoc = D.cloud_group.reduce((a, r) => a + r.n_locations, 0);
  const win90 = Math.min(...D.cloud_group.map((r) => r.P_win90_emp));
  const kept = rob.filter((r) => r.strategy !== "impute").map((r) => r.rrmse_pct);
  const impute = rob.filter((r) => r.strategy === "impute");
  const imputeWorst = impute.length ? impute.reduce((a, r) => (r.q > a.q ? r : a)) : null;
  return (
    <Section
      id="clouds"
      title="Clouds"
      tip="Sentinel-2 scene classification read at each plot, every pass. A scene is 100 km across; what counts is whether the plot itself is clear."
    >
      <div className="grid two">
        <Card title="Clear passes by month" sub={`Sentinel-2, 2021 to 2023, ${nLoc} locations`}>
          <LineChart
            ariaLabel="Monthly clear-sky share by region"
            series={GROUPS.map((g) => ({ label: g, points: D.cloud_month.map((r) => ({ x: r.month, y: r[g] })) }))}
            xFormat={(v) => MONTHS[v - 1]}
            yFormat={(v) => `${(v * 100).toFixed(0)}%`}
            yMax={0.7}
            yLabel="Clear share of passes"
          />
        </Card>
        <Card title="Clear share by region">
          <HBarChart
            ariaLabel="Clear-sky share by region"
            categories={GROUPS}
            series={[{ label: "Clear share", values: GROUPS.map((g) => D.cloud_group.find((r) => r.group === g)?.p_clear ?? null) }]}
            format={(v) => `${(v * 100).toFixed(0)}%`}
            max={0.5}
            tipExtra={(ci) => {
              const r = D.cloud_group.find((x) => x.group === GROUPS[ci]);
              return r
                ? [
                    { label: "Median gap between clear views", value: `${r.median_gap_days.toFixed(0)} days` },
                    { label: "Longest gap", value: `${r.max_gap_days.toFixed(0)} days` },
                    { label: "Clear view within 30 days", value: share(r.P_win30_emp) },
                    { label: "Locations", value: String(r.n_locations) },
                  ]
                : [];
            }}
          />
          <KV rows={[["Clear view within 90 days, every region", share(win90)]]} />
        </Card>
        <Card title="Scene cloud filter" sub="100 km scene cover vs the plot's own pixels">
          <div className="controls">
            <Segmented
              label="Region"
              options={[
                { value: "Indonesia (HCSA)", label: "Indonesia" },
                { value: "all", label: "All regions" },
              ]}
              value={grp}
              onChange={setGrp}
            />
          </div>
          <LineChart
            ariaLabel="Scene filter trade-off"
            series={[
              { label: "Clear plot views thrown away", points: scene.map((r) => ({ x: r.scene_threshold_pct, y: r.clear_plots_rejected })) },
              { label: "Kept scenes cloudy over the plot", points: scene.map((r) => ({ x: r.scene_threshold_pct, y: r.plot_cloudy_given_pass })) },
            ]}
            xFormat={(v) => `${v}%`}
            yFormat={(v) => `${(v * 100).toFixed(0)}%`}
            yMax={1}
            xLabel="Scene cloud-cover threshold"
          />
          {sc30 && (
            <KV
              rows={[
                ["Clear views thrown away, 30% filter", share(sc30.clear_plots_rejected)],
                ["Kept scenes cloudy at the plot, 30% filter", share(sc30.plot_cloudy_given_pass)],
              ]}
            />
          )}
        </Card>
        <Card title="Missing optical data" sub={`All ${rob[0]?.n ?? ""} plots`}>
          <LineChart
            ariaLabel="Error as more plots lose optical data"
            series={Object.keys(STRATEGY).map((s) => ({
              label: STRATEGY[s],
              points: rob.filter((r) => r.strategy === s).map((r) => ({ x: r.q, y: r.rrmse_pct })),
            }))}
            xFormat={(v) => `${(v * 100).toFixed(0)}%`}
            yFormat={(v) => `${v.toFixed(0)}%`}
            xLabel="Share of plots with optical data removed"
            yLabel="Relative RMSE"
            yMax={100}
          />
          <KV
            rows={[
              kept.length > 0 && ["Error, the other three strategies", range(Math.min(...kept), Math.max(...kept))],
              imputeWorst && [`Error, fill with averages, ${(imputeWorst.q * 100).toFixed(0)}% removed`, `${imputeWorst.rrmse_pct.toFixed(0)}%`],
            ]}
          />
        </Card>
      </div>
    </Section>
  );
}

/* ================================================================== confidence */

const METHODS: Record<string, string> = {
  split: "Split conformal",
  mondrian: "Mondrian (per dataset)",
  normalized: "Normalized conformal",
  cqr: "Conformal quantile regression",
};
type CSub = "all" | "Labriere2018" | "GEO-TREES" | "HCSA_Indonesia" | "optical missing";

export function Confidence() {
  const [sub, setSub] = useState<CSub>("all");
  const [caSub, setCaSub] = useState<"all" | "HCSA_Indonesia" | "GEO-TREES" | "Labriere2018">("all");
  const rows = Object.keys(METHODS).map((m) => D.interval_methods.find((r) => r.method === m && r.subset === sub));
  const ca = (cond: string, method: string) => D.cloud_aware.find((r) => r.condition === cond && r.subset === caSub && r.method === method)?.coverage ?? null;
  const caRow = (subset: string, method: string) => D.cloud_aware.find((r) => r.condition === "fully clouded" && r.subset === subset && r.method === method);
  const caBoot = D.bootstrap_ci.find((r) => r.metric.startsWith("coverage cloud-aware - plain"));
  const cqrAll = D.interval_methods.find((r) => r.method === "cqr" && r.subset === "all");
  const hcsaCov = D.interval_methods.filter((r) => r.subset === "HCSA_Indonesia").map((r) => r.coverage);
  const [pAll, aAll, pH, aH] = [caRow("all", "plain"), caRow("all", "aware"), caRow("HCSA_Indonesia", "plain"), caRow("HCSA_Indonesia", "aware")];
  return (
    <Section
      id="confidence"
      title="Confidence intervals"
      tip="A 90% interval should contain the field value 9 times out of 10. Coverage: share of plots whose field value fell inside the interval, on plots the model never saw."
    >
      <div className="grid two">
        <Card title="90% interval coverage">
          <div className="controls">
            <Segmented
              label="Plots"
              options={[
                { value: "all", label: "All" },
                { value: "Labriere2018", label: "Labrière" },
                { value: "GEO-TREES", label: "GEO-TREES" },
                { value: "HCSA_Indonesia", label: "HCSA" },
                { value: "optical missing", label: "Cloud-hit" },
              ]}
              value={sub}
              onChange={setSub}
            />
          </div>
          <HBarChart
            ariaLabel="Interval coverage by method"
            categories={Object.values(METHODS)}
            series={[{ label: "Coverage", values: rows.map((r) => r?.coverage ?? null) }]}
            format={(v) => `${(v * 100).toFixed(0)}%`}
            max={1}
            refs={[{ value: 0.9, label: "90% target" }]}
            tipExtra={(ci) => {
              const r = rows[ci];
              return r
                ? [
                    { label: "Plots", value: String(r.n) },
                    { label: "Median width (upper ÷ lower)", value: `${r.median_ratio_hi_lo.toFixed(1)}×` },
                  ]
                : [];
            }}
          />
          <KV
            rows={[
              cqrAll && ["CQR coverage, all plots", share(cqrAll.coverage)],
              cqrAll && ["CQR width (upper ÷ lower), all plots", `${cqrAll.median_ratio_hi_lo.toFixed(1)}×`],
              hcsaCov.length > 0 && ["Best coverage, HCSA 0.05 ha", share(Math.max(...hcsaCov))],
            ]}
          />
        </Card>
        <Card title="Cloud-aware intervals">
          <div className="controls">
            <Segmented
              label="Plots"
              options={[
                { value: "all", label: "All" },
                { value: "Labriere2018", label: "Labrière" },
                { value: "GEO-TREES", label: "GEO-TREES" },
                { value: "HCSA_Indonesia", label: "HCSA" },
              ]}
              value={caSub}
              onChange={setCaSub}
            />
          </div>
          <ColumnChart
            ariaLabel="Coverage of plain and cloud-aware intervals"
            categories={["As observed", "Fully clouded"]}
            series={[
              { label: "Plain CQR", values: [ca("as observed", "plain"), ca("fully clouded", "plain")] },
              { label: "Cloud-aware CQR", values: [ca("as observed", "aware"), ca("fully clouded", "aware")] },
            ]}
            format={(v) => `${(v * 100).toFixed(0)}%`}
            yMax={1}
            refs={[{ value: 0.9, label: "90% target" }]}
            height={240}
          />
          <KV
            rows={[
              pAll && aAll && ["All plots, fully clouded", `${share(pAll.coverage)} plain, ${share(aAll.coverage)} aware`],
              caBoot && ["Gain, 95% CI", pts(caBoot.value, caBoot.ci_lo, caBoot.ci_hi)],
              pAll && aAll && ["Width (upper ÷ lower)", `${pAll.median_ratio_hi_lo.toFixed(1)}× plain, ${aAll.median_ratio_hi_lo.toFixed(1)}× aware`],
              pH && aH && ["HCSA 0.05 ha, fully clouded", `${share(pH.coverage)} plain, ${share(aH.coverage)} aware`],
            ]}
          />
        </Card>
      </div>
    </Section>
  );
}

/* ================================================================== crediting */

const FRONTIER_RULES: Record<string, string> = {
  "satellite: conformal plain": "Conformal crediting",
  "satellite: conformal Mondrian + studentized": "Conformal, per plot size",
  "satellite: parametric two-component bound": "Parametric lower bound",
};
const BOUNDS: Record<string, string> = {
  "parametric, independent": "Parametric, independent errors",
  "parametric, two-component": "Parametric, two-component",
  conformal: "Conformal crediting",
};
const RULES_K: Record<string, string> = {
  "VM0047 (U-10%)": "VM0047 deduction",
  "conformal plain": "Conformal crediting",
  "design lower bound T - t SE": "Design lower bound",
};
const MAP_TRIO = ["E2 (blind LightGBM)", "E2 x 1.1 (over-predicting)", "E2 x 1.2 (over-predicting)"];

export function Crediting() {
  const [fm, setFm] = useState<"over" | "yield">("over");
  const [setting, setSetting] = useState<"field only" | "ratio (satellite + k)">("ratio (satellite + k)");
  const [delta, setDelta] = useState<"0.1" | "0.2">("0.1");
  const fr = D.frontier;
  const cats: { k: number; design: string; label: string }[] = [
    { k: 5, design: "srs", label: "5 plots\nrandom" },
    { k: 10, design: "srs", label: "10 plots\nrandom" },
    { k: 5, design: "ranked", label: "5 plots\nranked" },
    { k: 10, design: "ranked", label: "10 plots\nranked" },
  ];
  const cc = (rule: string, k: number, design: string) =>
    D.conformal_crediting.find((r) => r.setting === setting && r.rule === rule && r.k === k && r.design === design && r.delta === 0.1)?.over_rate ?? null;
  const estimators = Array.from(new Set(D.crediting_robustness.map((r) => r.estimator)));
  const rob = (est: string, bound: string) => D.crediting_robustness.find((r) => r.estimator === est && r.bound === bound && r.delta === Number(delta));
  const trio = (bound: string) =>
    MAP_TRIO.map((e) => rob(e, bound))
      .map((r) => (r ? share(r.realised_over) : "n/a"))
      .join(", ");
  const chl = rob("Chloris product", "conformal");
  const vmSat = fr.find((r) => r.rule === "satellite: VM0047 deduction");
  return (
    <Section
      id="crediting"
      title="Crediting"
      tip="Conformal crediting: credit = estimate × exp(−q·r), with q learned from how far the satellite over-estimated other regions' projects. At most a share δ of projects is over-credited, and inflating the map does not change the credit."
    >
      <div className="grid two">
        <Card title="Target vs realised" sub={`Satellite only, no field plots, ${H.n_projects} projects`}>
          <div className="controls">
            <Segmented
              label="Measure"
              options={[
                { value: "over", label: "Over-credited share" },
                { value: "yield", label: "Credit kept" },
              ]}
              value={fm}
              onChange={setFm}
            />
          </div>
          <LineChart
            ariaLabel="Crediting frontier"
            series={Object.keys(FRONTIER_RULES).map((k) => ({
              label: FRONTIER_RULES[k],
              points: fr.filter((r) => r.rule === k && r.delta != null).map((r) => ({ x: r.delta as number, y: fm === "over" ? r.over : r.yield })),
            }))}
            xFormat={(v) => `${+(v * 100).toFixed(1)}%`}
            xTicks={[0.05, 0.1, 0.2, 0.3, 0.4, 0.5]}
            yFormat={(v) => `${(v * 100).toFixed(0)}%`}
            yMax={fm === "over" ? 0.6 : 1.1}
            diagonal={fm === "over" ? "Realised = target" : undefined}
            xLabel="Target over-crediting share δ"
          />
          <KV
            rows={[
              ["Conformal, δ = 10%: over-credited", share(H.sat_conformal_over, 1)],
              ["Conformal, δ = 10%: credit kept", share(H.sat_conformal_yield)],
              vmSat && ["VM0047 deduction: over-credited", share(vmSat.over)],
              vmSat && ["VM0047 deduction: credit kept", share(vmSat.yield)],
            ]}
          />
        </Card>
        <Card title="With field plots" sub="Over-credited share, δ = 10%">
          <div className="controls">
            <Segmented
              label="Estimator"
              options={[
                { value: "field only", label: "Field plots only" },
                { value: "ratio (satellite + k)", label: "Satellite + plots" },
              ]}
              value={setting}
              onChange={setSetting}
            />
          </div>
          <ColumnChart
            ariaLabel="Over-crediting with field plots"
            categories={cats.map((c) => c.label)}
            series={Object.keys(RULES_K).map((rule) => ({ label: RULES_K[rule], values: cats.map((c) => cc(rule, c.k, c.design)) }))}
            format={(v) => `${(v * 100).toFixed(0)}%`}
            yMax={0.4}
            refs={[{ value: 0.1, label: "10% target" }]}
            height={250}
          />
          <KV
            rows={[
              ["VM0047, satellite + 5 to 10 random plots", range(H.vm0047_field_over_min * 100, H.vm0047_field_over_max * 100)],
              ["Conformal, worst design", share(H.conformal_field_over_max, 1)],
            ]}
          />
        </Card>
        <Card title="Inflated or weaker maps" sub={`Over-credited share, ${estimators.length} maps`}>
          <div className="controls">
            <Segmented
              label="Target"
              options={[
                { value: "0.1", label: "δ = 10%" },
                { value: "0.2", label: "δ = 20%" },
              ]}
              value={delta}
              onChange={setDelta}
            />
          </div>
          <HBarChart
            ariaLabel="Over-crediting by map and rule"
            categories={estimators}
            series={Object.keys(BOUNDS).map((b) => ({ label: BOUNDS[b], values: estimators.map((e) => rob(e, b)?.realised_over ?? null) }))}
            format={(v) => `${(v * 100).toFixed(0)}%`}
            max={0.5}
            refs={[{ value: Number(delta), label: `${Number(delta) * 100}% target` }]}
            tipExtra={(ci, si) => {
              const r = rob(estimators[ci], Object.keys(BOUNDS)[si]);
              return r
                ? [
                    { label: "95% CI", value: `${share(r.ci_lo)} to ${share(r.ci_hi)}` },
                    { label: "Credit kept", value: share(r.yield) },
                  ]
                : [];
            }}
          />
          <KV
            rows={[
              ["Conformal: map, ×1.1, ×1.2", trio("conformal")],
              ["Parametric, independent: map, ×1.1, ×1.2", trio("parametric, independent")],
              chl && [
                "Chloris, conformal",
                `${share(chl.realised_over)} (${chl.realised_over >= Number(delta) ? "+" : ""}${((chl.realised_over - Number(delta)) * 100).toFixed(1)} pts vs target)`,
              ],
            ]}
          />
        </Card>
        <Card title="Calibration bank">
          <TableView
            rows={D.bank_stress}
            open
            summary="Calibration-bank stress test"
            cols={[
              { key: "s", label: "Calibration pool", get: (r) => r.scheme },
              { key: "d", label: "Target δ", num: true, get: (r) => share(r.delta) },
              { key: "o", label: "Over-credited", num: true, get: (r) => share(r.over, 1) },
              { key: "y", label: "Credit kept", num: true, get: (r) => share(r.yld) },
              { key: "n", label: "Min. projects", num: true, get: (r) => r.n_cal_min },
            ]}
          />
          <KV rows={[["Smallest bank for the quantile, δ = 10%", "9 projects", "Smallest n with ceil((n + 1)(1 − δ)) ≤ n"]]} />
        </Card>
      </div>
    </Section>
  );
}

/* ================================================================== sequestration */

export function Sequestration() {
  const [level, setLevel] = useState<"block mean" | "plot">("block mean");
  const items: { label: string; mae: number | undefined; rmse: number | undefined }[] = [
    { label: "No change (zero growth)", ...pickSeq("gain", "no change") },
    { label: "Regional default growth rate", ...pickSeq("gain", "regional default rate") },
    { label: "Landsat gain-loss (dNBR)", ...pickSeq("gain", "gain-loss (d_nbr)") },
    { label: "Landsat gain-loss (dNDVI)", ...pickSeq("gain", "gain-loss (d_ndvi)") },
    { label: "Change model, Earth Engine inputs", ...pickSeq("gee", "change model with GEE inputs (LOBO)") },
    { label: "Change model, earlier inputs", ...pickSeq("imp", "S3_change_lobo") },
    { label: "Chloris map difference", ...pickSeq("imp", "S0_chloris") },
    { label: "Stock difference, consistent sensors", ...pickSeq("imp", "S2c_consistent") },
    { label: "Stock difference, LightGBM", ...pickSeq("imp", "S2_lgbm") },
  ];
  function pickSeq(src: "gain" | "gee" | "imp", key: string) {
    if (src === "gain") {
      const r = D.seq_gain_loss.find((x) => x.level === level && x.estimator === key);
      return { mae: r?.mae, rmse: r?.rmse };
    }
    if (src === "gee") {
      const r = D.seq_gee.find((x) => x.level === level && x.estimator === key);
      return { mae: r?.mae, rmse: r?.rmse };
    }
    const r = D.seq_improvement.find((x) => x.level === level && x.model_name === key);
    return { mae: r?.mae, rmse: r?.rmse };
  }
  const nPlots = D.seq_improvement.find((r) => r.level === "plot")?.n;
  const satMae = items
    .slice(2)
    .map((i) => i.mae)
    .filter((v): v is number => v != null);
  return (
    <Section id="sequestration" title="Growth">
      <div className="grid two">
        <Card title="Growth error by method" sub={`MAE, Mg/ha/yr; ${nPlots ?? ""} SAFE plots (Sabah), no oil palm`}>
          <div className="controls">
            <Segmented
              label="Level"
              options={[
                { value: "block mean", label: "Block average" },
                { value: "plot", label: "Single plot" },
              ]}
              value={level}
              onChange={setLevel}
            />
          </div>
          <HBarChart
            ariaLabel="Growth estimate error"
            categories={items.map((i) => i.label)}
            series={[{ label: "Mean absolute error", values: items.map((i) => i.mae ?? null) }]}
            format={(v) => v.toFixed(2)}
            emphasize={[1]}
            tipExtra={(ci) => (items[ci].rmse != null ? [{ label: "RMSE", value: (items[ci].rmse as number).toFixed(2) }] : [])}
          />
          <KV
            rows={[
              items[1].mae != null && ["Regional default rate, MAE", items[1].mae.toFixed(2)],
              satMae.length > 0 && ["Best satellite method, MAE", Math.min(...satMae).toFixed(2)],
            ]}
          />
        </Card>
      </div>
    </Section>
  );
}

/* ================================================================== method */

const TIERS = [
  {
    tier: "Under canopy",
    sensor: "Drone swarm + laser scanner (to be built)",
    role: "Stem diameter and position on 1 ha plots; new ground truth",
    evidence: "UAV laser scanning: DBH error 0.6 to 0.9 cm (boreal); autonomous flight 3.8 to 22% by stand complexity",
    test: "H1: DBH within 3% of tape; ≥90% of stems detected",
  },
  {
    tier: "Above canopy",
    sensor: "DJI Matrice 350 RTK + Zenmuse L2 lidar",
    role: "Canopy height, whole project; repeat flights for growth",
    evidence: "L2: 4 cm vertical at 150 m, ~2.5 km² per flight (manufacturer); airborne lidar, Sabah: 13% at 1 ha",
    test: "H2: biomass within 15% at 1 ha; H3: repeat-flight growth beats the default rate",
  },
  {
    tier: "Satellite",
    sensor: "Sentinel-1/2, Landsat, PALSAR, GEDI, 1 m canopy height",
    role: "Wall-to-wall stock, yearly disturbance, screening",
    evidence: `This study: ${pct(H.plot_1ha_best, 0)} error at 1 ha; ${range(H.project_k0_labriere, H.project_k0_geotrees)} on project totals outside Indonesia; no skill for growth`,
    test: "Gain when calibrated on drone lidar",
  },
];

export function Method() {
  return (
    <Section
      id="method"
      title="Method"
      tip="The field answer (right grid) is computed and sealed before the satellite side (left grid) makes its estimate. A hash-chained ledger records the order."
    >
      <div className="flow">
        <div className="lane" style={{ ["--lane-color" as string]: "var(--series-3)" }}>
          <h4>Right grid: field ground truth</h4>
          <div className="who">476 plots: HCSA, GEO-TREES, Labrière</div>
          <ol>
            <li>
              Diameter, height, wood density<small>SNI 7724</small>
            </li>
            <li>
              Chave 2014 → biomass<small>Monte Carlo, IPCC Approach 2</small>
            </li>
            <li>
              × 0.47 × 44/12<small>t CO₂e/ha</small>
            </li>
            <li>Sealed (hash)</li>
          </ol>
        </div>
        <div className="lane">
          <h4>Blindness ledger</h4>
          <div className="who">hash-chained, append-only</div>
          <div className="ledger-steps">
            <div>
              <b>1. Seal field values</b>
            </div>
            <div className="arrow">↓</div>
            <div>
              <b>2. Commit predictions</b>
            </div>
            <div className="arrow">↓</div>
            <div>
              <b>3. Release field values</b>
            </div>
            <div className="arrow">↓</div>
            <div>
              <b>4. Reveal and score</b>
            </div>
          </div>
        </div>
        <div className="lane" style={{ ["--lane-color" as string]: "var(--series-1)" }}>
          <h4>Left grid: satellite only</h4>
          <div className="who">location, size and date only</div>
          <ol>
            <li>
              Sentinel-1/2, Landsat, PALSAR<small>90-day window, plot cloud mask</small>
            </li>
            <li>
              Earth Engine layers<small>canopy height 1 m + 10 m, GEDI L4A/L2A/L4B, ESA CCI, Hansen</small>
            </li>
            <li>LightGBM, leave-one-region-out</li>
            <li>Estimate + 90% interval (CQR)</li>
          </ol>
        </div>
      </div>
      <div className="card" style={{ marginTop: 16 }}>
        <h3>Roadmap: three tiers</h3>
        <p className="sub">Planned. No drone data enter the results above.</p>
        <div className="table-scroll">
          <table>
            <thead>
              <tr>
                <th>Tier</th>
                <th>Sensor</th>
                <th>Role</th>
                <th>Published evidence</th>
                <th>To be shown</th>
              </tr>
            </thead>
            <tbody>
              {TIERS.map((t) => (
                <tr key={t.tier}>
                  {[t.tier, t.sensor, t.role, t.evidence, t.test].map((c, i) => (
                    <td key={i} style={{ whiteSpace: "normal", minWidth: i === 0 ? 90 : 160, verticalAlign: "top", fontWeight: i === 0 ? 600 : 400 }}>
                      {c}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </Section>
  );
}
