"use client";

import { CourseTag } from "@/components/CourseTag";
import { Details } from "@/components/Details";
import { CARBON_STEPS, ERROR_STEPS, FLASH_HEX } from "./layers";
import type { PlotsFile, Scan } from "./types";

/** Bottom-left: the carbon ramp once a scan has values, the plot error ramp while the field plots are shown. */
export function Legend({ scan, plotsOn, data }: { scan: Scan | null; plotsOn: boolean; data: PlotsFile }) {
  const carbon = !!scan;
  if (!carbon && !plotsOn) return null;
  const c = data.counts;
  return (
    <div className="legend-box">
      {carbon && (
        <div className="lg-row">
          <span className="lbl">
            Carbon<i className="u">tC/ha</i>
          </span>
          <span className="ramp" role="img" aria-label="Estimated carbon, tC per ha: 0 to 40, 40 to 80, 80 to 120, 120 to 160, 160 to 200, 200 and more">
            {CARBON_STEPS.map((s, i) => (
              <span key={s.from} className="rs">
                <i style={{ background: s.color }} />
                <small className="mono">{i === CARBON_STEPS.length - 1 ? `${s.from}+` : s.from}</small>
              </span>
            ))}
          </span>
          <span className="lg-keys">
            <span title="Cell served from the result store (computed once, earlier)">
              <i className="mark" aria-hidden />
              store
            </span>
            <span title="Lease re-issued after an expiry or a worker death">
              <i className="flash" style={{ background: FLASH_HEX }} aria-hidden />
              re-issued
            </span>
          </span>
        </div>
      )}
      {plotsOn && (
        <div className="lg-row">
          <span className="lbl" title={`Blind map prediction (${data.prediction}) against the sealed field value`}>
            Plot error<i className="u">%</i>
          </span>
          <span className="ramp dots" role="img" aria-label="Field plots by absolute relative error of the blind map: under 10%, 10 to 25%, 25 to 50%, 50 to 100%, over 100%">
            {ERROR_STEPS.map((s) => (
              <span key={s.from} className="rs">
                <i className="dot" style={{ background: s.color }} />
                <small className="mono">{s.label}</small>
              </span>
            ))}
          </span>
          <CourseTag course="rm" />
        </div>
      )}
      {plotsOn && (
        <Details label="Field plots">
          <p>
            {c.HCSA} HCSA Indonesia (0.05 ha, CC BY-SA 4.0), {c["GEO-TREES"]} GEO-TREES (network plots; size from their 0.25 ha subplots), {c.Labriere} Labriere
            et al. 2018 (1 ha, CC0), and {c.Danum} Danum Revised plots in Sabah (0.28 ha, CC BY 4.0), held out from training and sealed before the frozen method
            saw them (thick ring). SAFE (Sabah) census plots feed the change analysis, not this layer.
          </p>
          <p>Field AGB: sealed standard-formula values. Map: the blind leave-one-region-out prediction of the production model; Danum: the committed frozen method.</p>
          <p>Coordinates are rounded to 3 decimals (about 110 m), so nearby plots can share a point.</p>
        </Details>
      )}
    </div>
  );
}
