"""Export the field plots for the map page into dashboard/data/plots.json.

Run from the repo root with the project venv:

    .venv/Scripts/python.exe dashboard/scripts/export_plots.py

Per plot: dataset, region, plot size (ha), latitude and longitude rounded to 3 decimals (about 110 m), the sealed
field AGB (right_grid_sealed.parquet), the blind map prediction of the production model (column
"embeddings + CH + GEDI" of results/accuracy_embeddings_preds.parquet, leave-one-region-out) and its relative
error. The 35 Danum plots held out from training (external/danum_*) carry the committed map, estimate and credit
of the frozen method. The frozen model's mu and q (lab/frozen_model/meta.json) are exported for the page's details.
"""
from __future__ import annotations

import json
import math
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
EST = ROOT / "data" / "estimation"
OUT = ROOT / "dashboard" / "data" / "plots.json"
MODEL = ROOT / "lab" / "frozen_model" / "meta.json"
PRED = "embeddings + CH + GEDI"

DATASET = {"HCSA_Indonesia": "HCSA", "GEO-TREES": "GEO-TREES", "Labriere2018": "Labriere", "Danum2020": "Danum"}
SIZE_HA = {"HCSA_Indonesia": 0.05, "Labriere2018": 1.0}       # HCSA nested 0.01/0.05 ha; Labriere 1 ha units
GEOTREES_SUBPLOT_HA = 0.25                                  # GEO-TREES reports AGB per 50 m x 50 m subplot


def num(x, nd):
    if x is None:
        return None
    x = float(x)
    return None if not math.isfinite(x) else round(x, nd)


def main() -> None:
    gt = pd.read_parquet(EST / "right_grid_sealed.parquet")
    pr = pd.read_parquet(EST / "results" / "accuracy_embeddings_preds.parquet")[["plot_id", PRED]]
    d = gt.merge(pr, on="plot_id", how="inner")
    plots = []
    for r in d.to_dict("records"):
        field, pred = float(r["agb_Mg_ha"]), float(r[PRED])
        ha = SIZE_HA.get(r["dataset"])
        if r["dataset"] == "GEO-TREES":
            ha = num((r["n_subplots"] or 0) * GEOTREES_SUBPLOT_HA, 2) or None
        plots.append({"id": r["plot_id"], "d": DATASET[r["dataset"]], "r": r["region"], "ha": ha,
                      "lat": num(r["lat"], 3), "lon": num(r["lon"], 3), "f": num(field, 1), "p": num(pred, 1),
                      "e": num((pred - field) / field, 3)})
    n_main = len(plots)

    ext = EST / "external"
    danum = 0
    if (ext / "danum_right_grid_sealed.parquet").exists() and (ext / "danum_predictions.parquet").exists():
        dg = pd.read_parquet(ext / "danum_right_grid_sealed.parquet")
        dp = pd.read_parquet(ext / "danum_predictions.parquet")
        dd = dg.merge(dp, on="plot_id", how="inner")
        for r in dd.itertuples(index=False):
            field = float(r.agb_Mg_ha)
            area = math.pi * float(r.radius_m) ** 2 / 10_000
            plots.append({"id": r.plot_id, "d": "Danum", "r": "DANUM", "ha": num(area, 2), "lat": num(r.lat, 3),
                          "lon": num(r.lon, 3), "f": num(field, 1), "p": num(r.map_agb_Mg_ha, 1),
                          "e": num((float(r.map_agb_Mg_ha) - field) / field, 3), "held_out": True,
                          "est": num(r.estimate_agb_Mg_ha, 1), "ee": num((float(r.estimate_agb_Mg_ha) - field) / field, 3),
                          "cr": num(r.credit_agb_Mg_ha, 1)})
            danum += 1

    meta = json.loads(MODEL.read_text())
    out = {
        "plots": plots,
        "counts": {k: sum(1 for p in plots if p["d"] == k) for k in ("HCSA", "GEO-TREES", "Labriere", "Danum")},
        "prediction": PRED,
        "model": {"mu": round(meta["mu"], 3), "q": round(meta["q"], 3), "n_train": meta["n_train"],
                  "n_features": len(meta["features"]), "carbon_fraction": meta["carbon_fraction"],
                  "co2_per_c": round(meta["co2_per_c"], 4), "method": meta["method"]},
    }
    OUT.write_text(json.dumps(out, separators=(",", ":")), encoding="utf-8")
    print(f"wrote {OUT.relative_to(ROOT)}: {n_main} plots + {danum} Danum held-out, {OUT.stat().st_size / 1024:.0f} KB")


if __name__ == "__main__":
    main()
