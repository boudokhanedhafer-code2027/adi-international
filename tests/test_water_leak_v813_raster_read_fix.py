"""Unit tests for V8.13 raster pixel coordinate and STAC metadata fixes."""
import importlib.util
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from pathlib import Path

import numpy as np
import rasterio
from rasterio.io import MemoryFile
from rasterio.transform import from_origin
from rasterio.warp import transform

MODULE_PATH = Path(__file__).with_name("water-leak-v813-point-raster-pixel-qa.py")
SPEC = importlib.util.spec_from_file_location("v813_raster_pixel_qa", MODULE_PATH)
QA = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(QA)


class Sentinel1MetadataTests(unittest.TestCase):
    def test_nested_polarization_metadata_produces_hashable_key(self):
        properties = {
            "platform": "sentinel-1c",
            "sat:relative_orbit": 42,
            "sar:instrument_mode": "IW",
            "sar:polarizations": ["VV", ["VH", "HH"]],
        }
        key = QA.sentinel1_group_key(properties)
        self.assertEqual(len(key), 4)
        hash(key)
        self.assertEqual(key, QA.sentinel1_group_key(properties))

    def test_pair_selection_requires_distinct_utc_dates(self):
        props = {
            "platform": "sentinel-1c",
            "sat:relative_orbit": 42,
            "sar:instrument_mode": "IW",
            "sar:polarizations": ["VV", "VH"],
        }
        items = [
            SimpleNamespace(properties=props, datetime=datetime(2026, 12, 2, 10, tzinfo=timezone.utc)),
            SimpleNamespace(properties=props, datetime=datetime(2026, 12, 2, 8, tzinfo=timezone.utc)),
            SimpleNamespace(properties=props, datetime=datetime(2026, 11, 28, 9, tzinfo=timezone.utc)),
        ]
        pair = QA.select_distinct_date_pair(items)
        self.assertIsNotNone(pair)
        selected = pair[1]
        self.assertEqual(len(selected), 2)
        self.assertNotEqual(
            selected[0].datetime.astimezone(timezone.utc).date(),
            selected[1].datetime.astimezone(timezone.utc).date(),
        )


class RasterCoordinateTests(unittest.TestCase):
    def make_projected_raster(self):
        lon, lat = 10.787255, 35.629417
        xs, ys = transform("EPSG:4326", "EPSG:32632", [lon], [lat])
        raster_transform = from_origin(xs[0] - 500, ys[0] + 500, 10, 10)
        memory_file = MemoryFile()
        dataset = memory_file.open(
            driver="GTiff",
            height=100,
            width=100,
            count=1,
            dtype="uint16",
            crs="EPSG:32632",
            transform=raster_transform,
        )
        dataset.write(np.ones((1, 100, 100), dtype="uint16"))
        return memory_file, dataset

    def test_wgs84_point_is_transformed_before_pixel_index(self):
        memory_file, dataset = self.make_projected_raster()
        try:
            row, col, x, y = QA.point_to_pixel(dataset, 10.787255, 35.629417)
            self.assertEqual((row, col), (50, 50))
            self.assertTrue(np.isfinite(x))
            self.assertTrue(np.isfinite(y))
        finally:
            dataset.close()
            memory_file.close()

    def test_outside_point_is_rejected_without_clamping(self):
        memory_file, dataset = self.make_projected_raster()
        try:
            with self.assertRaisesRegex(ValueError, "outside this raster"):
                QA.point_to_pixel(dataset, 10.90, 35.70)
        finally:
            dataset.close()
            memory_file.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
