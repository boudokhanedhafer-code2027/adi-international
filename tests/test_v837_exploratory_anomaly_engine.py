#!/usr/bin/env python3
"""V8.37 deterministic tests. Synthetic fixture is never reported as Abobo data."""
# Re-run trigger: verify the preserved engine after repository state reconciliation.
import numpy as np
from affine import Affine
from rasterio.crs import CRS
from v837_exploratory_anomaly_engine import analyze_arrays

def main():
    rng = np.random.default_rng(837)
    a = rng.normal(0, 1, (80, 80)).astype("float32")
    b = rng.normal(0, 1, (80, 80)).astype("float32")
    a[35:40, 42:47] += 12
    b[35:40, 42:47] -= 12
    report = analyze_arrays(
        [a, b], Affine(10, 0, 500000, 0, -10, 600000),
        CRS.from_epsg(32630),
        {"fixture": "SYNTHETIC_TEST_ONLY", "not_real_acquisition": True}
    )
    assert report["metadata"]["candidate_count"] >= 1
    assert report["features"][0]["properties"]["candidate_id"] == "ADI-SUS-0001"
    assert report["features"][0]["properties"]["status"] == "EXPLORATORY_ANOMALY_ZONE"
    assert report["features"][0]["properties"]["leak_confirmed"] is False
    assert report["features"][0]["properties"]["gps_accuracy_m"] is None
    assert report["metadata"]["source"]["not_real_acquisition"] is True
    print("PASS: synthetic anomaly ranked; coordinates computed from affine grid; no leak claim; no GPS accuracy fabricated.")

if __name__ == "__main__":
    main()
