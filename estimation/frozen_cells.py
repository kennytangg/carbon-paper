"""
The frozen production method of the paper (Section IV-D), applied to arbitrary map cells.

  map      LightGBM on log AGB with AlphaEarth embeddings + canopy height + GEDI, trained on every plot
           except the held-out Danum region (exactly as estimation.external_danum.predict)
  estimate map x exp(-mu), mu the Indo-Malayan realm bias from the leave-one-region-out predictions
  credit   map x exp(-q), q the region-level conformal quantile at delta 0.1

Only the 149 features the model uses are computed. Their definitions are copied from
estimation.extract_gee.chunk_features and estimation.extract_embeddings.chunk_rows (same images, same
buffers, same reducers, same scales), so a cell is described the way a training plot was. The eleven
Earth Engine reductions of one call are independent and run concurrently.

Credentials: a service account JSON file, from $EE_KEY_FILE or estimation.extract_gee.KEY.
Usage: python -m estimation.frozen_cells LAT LON [LAT LON ...]     (smoke test)
       python -m estimation.frozen_cells export DIR                (write the model artifact)
"""

from __future__ import annotations

import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Dict, List

import ee
import numpy as np
import pandas as pd

CARBON_FRACTION = 0.47
CO2_PER_C = 44.0 / 12.0
CELL_RADIUS_M = 56.42  # a circle of 1 ha
EMB_YEARS = [2017, 2018, 2019, 2020, 2021, 2022, 2023, 2024]

_ready = False


def init(key_file: str | None = None) -> None:
    global _ready
    if _ready:
        return
    from estimation import extract_gee
    path = key_file or os.environ.get("EE_KEY_FILE") or str(extract_gee.KEY)
    info = json.loads(Path(path).read_text(), strict=False)
    creds = ee.ServiceAccountCredentials(info["client_email"], key_data=json.dumps(info))
    ee.Initialize(creds, project=os.environ.get("EE_PROJECT", "nusacarbon"))
    _ready = True


def _images() -> Dict[str, ee.Image]:
    from estimation.extract_gee import static_images
    return static_images()


def _reduce(fc: ee.FeatureCollection, img: ee.Image, reducer: ee.Reducer, scale: float) -> list:
    out = img.reduceRegions(collection=fc, reducer=reducer, scale=scale, tileScale=4)
    return [f["properties"] for f in out.getInfo()["features"]]


def cell_features(cells: List[Dict], year: int = 2024, workers: int = 11) -> pd.DataFrame:
    """cells: [{"id", "lat", "lon", "radius_m"}]. Returns one row per cell with the model's 149 features."""
    from estimation.extract_gee import stats
    init()
    imgs = _images()
    emb_year = max(y for y in EMB_YEARS if y <= year)
    emb = ee.ImageCollection("GOOGLE/SATELLITE_EMBEDDING/V1/ANNUAL").filterDate(f"{emb_year}-01-01", f"{emb_year + 1}-01-01").mosaic()

    def fc(radius_of):
        return ee.FeatureCollection([ee.Feature(ee.Geometry.Point([c["lon"], c["lat"]]).buffer(float(radius_of(c))), {"key": c["id"]})
                                     for c in cells])
    plot = fc(lambda c: c.get("radius_m", CELL_RADIUS_M))
    b50 = fc(lambda c: max(c.get("radius_m", CELL_RADIUS_M), 50.0))
    b100, b500, b1k = fc(lambda c: 100.0), fc(lambda c: 500.0), fc(lambda c: 1000.0)
    cnt = ee.Reducer.mean().combine(ee.Reducer.count(), sharedInputs=True)
    jobs = [
        (plot, imgs["meta"].select("chm"), stats(""), 1, "meta_plot_"),
        (plot, imgs["meta"].select(["c5", "c15"]), ee.Reducer.mean(), 1, "meta_plot_"),
        (b50, imgs["meta"].select("chm"), ee.Reducer.mean().combine(ee.Reducer.percentile([90]), sharedInputs=True), 1, "meta_b50_"),
        (b50, imgs["meta"].select(["c5", "c15"]), ee.Reducer.mean(), 1, "meta_b50_"),
        (plot, imgs["eth"], ee.Reducer.mean().combine(ee.Reducer.max(), sharedInputs=True), 10, "eth_plot_"),
        (b50, imgs["eth"], ee.Reducer.mean(), 10, "eth_b50_"),
        (b500, imgs["gedi"], cnt, 25, "gedi500_"),
        (b1k, imgs["gedi"], cnt, 25, "gedi1k_"),
        (b100, imgs["l4b"], ee.Reducer.mean(), 1000, "l4b_"),
        (plot, emb, ee.Reducer.mean(), 10, "emb_"),
        (b100, emb, ee.Reducer.mean(), 10, "embb_"),
    ]
    res: Dict[str, Dict] = {c["id"]: {"id": c["id"]} for c in cells}
    with ThreadPoolExecutor(max_workers=workers) as pool:
        outs = list(pool.map(lambda j: (_reduce(j[0], j[1], j[2], j[3]), j[4]), jobs))
    for props, prefix in outs:
        for p in props:
            for k, v in p.items():
                if k != "key":
                    res[p["key"]][f"{prefix}{k}"] = v
    return pd.DataFrame(list(res.values()))


class FrozenModel:
    """The production model, its features, the smearing factor, mu and q.

    FrozenModel.train() fits it from the repository's training data exactly as
    estimation.external_danum.predict does; export() writes a small artifact (LightGBM booster text plus
    meta.json) and FrozenModel.load() reads it back with only lightgbm and numpy, which is what the lab's
    workers use.
    """

    def __init__(self, booster, features: List[str], smear: float, mu: float, q: float, n_train: int) -> None:
        self.booster, self.features, self.smear, self.mu, self.q, self.n_train = booster, features, smear, mu, q, n_train

    @classmethod
    def train(cls) -> "FrozenModel":
        from estimation.accuracy_embeddings import EMB, features
        from estimation.accuracy_gee import CHM, GEDI
        from estimation.external_danum import EST, EXCLUDE_REGIONS, calibration
        from estimation.models import feature_columns, fit_log_model
        tr = features()
        tr = tr[~tr["region"].isin(EXCLUDE_REGIONS)].reset_index(drop=True)
        feats = feature_columns(tr, EMB + CHM + GEDI)
        model, smear = fit_log_model(tr[feats], tr["agb_Mg_ha"].to_numpy())
        mu, q = calibration(pd.read_parquet(EST / "results" / "accuracy_embeddings_preds.parquet"))
        return cls(model.booster_, feats, smear, mu, q, len(tr))

    def export(self, folder: str | Path) -> None:
        folder = Path(folder)
        folder.mkdir(parents=True, exist_ok=True)
        self.booster.save_model(str(folder / "booster.txt"))
        (folder / "meta.json").write_text(json.dumps({
            "method": "embeddings + CH + GEDI (frozen production method, Section IV-D)",
            "features": self.features, "smear": self.smear, "mu": self.mu, "q": self.q, "n_train": self.n_train,
            "carbon_fraction": CARBON_FRACTION, "co2_per_c": CO2_PER_C}, indent=1))

    @classmethod
    def load(cls, folder: str | Path) -> "FrozenModel":
        import lightgbm as lgb
        folder = Path(folder)
        m = json.loads((folder / "meta.json").read_text())
        return cls(lgb.Booster(model_file=str(folder / "booster.txt")), m["features"], m["smear"], m["mu"], m["q"], m["n_train"])

    def predict(self, F: pd.DataFrame) -> pd.DataFrame:
        X = F.reindex(columns=self.features).astype(float)
        agb = np.exp(self.booster.predict(X)) * self.smear
        out = pd.DataFrame({"id": F["id"].to_numpy()})
        out["map_agb_Mg_ha"] = agb
        out["estimate_agb_Mg_ha"] = agb * np.exp(-self.mu)
        out["credit_agb_Mg_ha"] = agb * np.exp(-self.q)
        out["estimate_tC_ha"] = out["estimate_agb_Mg_ha"] * CARBON_FRACTION
        out["credit_tCO2e_ha"] = out["credit_agb_Mg_ha"] * CARBON_FRACTION * CO2_PER_C
        out["canopy_height_m"] = F.get("meta_plot_mean")
        out["gedi_agbd"] = F.get("gedi1k_agbd_mean")
        out["features_missing"] = X.isna().sum(axis=1).to_numpy()
        return out


def main() -> None:
    import time
    if sys.argv[1:2] == ["export"]:
        m = FrozenModel.train()
        m.export(sys.argv[2])
        print(f"exported to {sys.argv[2]}: {m.n_train} plots, {len(m.features)} features, mu {m.mu:.3f}, q {m.q:.3f}")
        return
    args = [float(a) for a in sys.argv[1:]]
    cells = [{"id": f"c{i}", "lat": args[i * 2], "lon": args[i * 2 + 1]} for i in range(len(args) // 2)]
    t0 = time.time()
    m = FrozenModel.train()
    t1 = time.time()
    F = cell_features(cells)
    t2 = time.time()
    print(f"model {t1 - t0:.1f}s ({m.n_train} plots, {len(m.features)} features, mu {m.mu:.3f}, q {m.q:.3f}); features {t2 - t1:.1f}s")
    print(m.predict(F).round(1).to_string(index=False))


if __name__ == "__main__":
    main()
