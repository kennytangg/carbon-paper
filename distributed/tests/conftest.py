import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# A small, fixed empirical model so tests never depend on a calibration file.
TEST_MODEL = {
    "landsat": {"warm": [0.010, 0.012, 0.015, 0.020, 0.030], "cold": [0.020, 0.024, 0.030, 0.040, 0.060]},
    "s1": {"warm": [0.008, 0.010, 0.012, 0.016, 0.025], "cold": [0.016, 0.020, 0.024, 0.032, 0.050]},
    "palsar": {"warm": [0.004, 0.005, 0.006, 0.008, 0.010], "cold": [0.008, 0.010, 0.012, 0.016, 0.020]},
    "static": {"warm": [0.006, 0.008, 0.010, 0.012, 0.016], "cold": [0.012, 0.016, 0.020, 0.024, 0.032]},
    "s2": {"warm": [0.015, 0.020, 0.025, 0.030, 0.045], "cold": [0.030, 0.040, 0.050, 0.060, 0.090]},
}


def trace_workload(seed: int = 1, scale: float = 1.0) -> dict:
    return {"kind": "trace", "seed": seed, "scale": scale, "model": TEST_MODEL}


def make_tasks(n_plots: int = 20, sensors=("landsat", "s1", "palsar", "static"), sites: int = 4) -> list:
    tasks = []
    for p in range(n_plots):
        lat, lon = -1.0 - (p % sites) * 0.7, 113.0 + (p % sites) * 0.9 + p * 0.001
        for s in sensors:
            tasks.append({"plot_id": f"P{p:03d}", "lat": round(lat, 6), "lon": round(lon, 6), "date": "2020-06-01",
                          "radius_m": 10.0, "window_days": 90, "sensor": s})
    return tasks
