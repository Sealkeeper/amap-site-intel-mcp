"""Tests for boundary guards, input sanitization, safe division, and SHA-256 idempotent cache."""

import math
import tempfile
import unittest
from pathlib import Path

from amap_site_intel.cache import IdempotentCache
from amap_site_intel.validation import (
    ValidationError,
    normalize_weights,
    safe_div,
    sanitize_text,
    validate_china_coord,
    validate_enum,
    validate_minutes_list,
    validate_radius,
)


class TestValidationAndCache(unittest.TestCase):
    def test_valid_china_coords_pass(self) -> None:
        lng, lat = validate_china_coord(113.3215123, 23.1317456)
        self.assertEqual((lng, lat), (113.321512, 23.131746))

    def test_out_of_bounds_and_non_finite_coords_rejected(self) -> None:
        # New York coordinates outside China bounds
        with self.assertRaises(ValidationError):
            validate_china_coord(-74.006, 40.7128)
        # Latitude out of bounds
        with self.assertRaises(ValidationError):
            validate_china_coord(113.32, 60.0)
        # NaN / Inf / Boolean rejected
        with self.assertRaises(ValidationError):
            validate_china_coord(float("nan"), 23.13)
        with self.assertRaises(ValidationError):
            validate_china_coord(True, 23.13)

    def test_invalid_enum_and_radius_rejected(self) -> None:
        with self.assertRaises(ValidationError):
            validate_enum("crypto_lounge", ("specialty_coffee", "ev_charging"), "category")
        with self.assertRaises(ValidationError):
            validate_radius(50)
        with self.assertRaises(ValidationError):
            validate_radius(99999)

    def test_normalize_weights_zero_division_and_unknown_key_guards(self) -> None:
        norm = normalize_weights(
            {
                "foot_traffic": 2.0,
                "transit_access": 1.0,
                "competitor_headroom": 1.0,
                "rent_efficiency": 0.0,
            }
        )
        self.assertAlmostEqual(sum(norm.values()), 1.0, places=5)
        self.assertAlmostEqual(norm["foot_traffic"], 0.5, places=5)

        with self.assertRaises(ValidationError):
            normalize_weights(
                {
                    "foot_traffic": 0.0,
                    "transit_access": 0.0,
                    "competitor_headroom": 0.0,
                    "rent_efficiency": 0.0,
                }
            )
        with self.assertRaises(ValidationError):
            normalize_weights({"unknown_dim": 0.5})

    def test_safe_div_and_text_sanitization(self) -> None:
        self.assertEqual(safe_div(10.0, 0.0, default=-1.0), -1.0)
        self.assertEqual(safe_div(10.0, 1e-15, default=0.0), 0.0)
        self.assertEqual(safe_div(float("inf"), 2.0, default=0.0), 0.0)
        self.assertAlmostEqual(safe_div(9.0, 3.0), 3.0)

        dirty = "<script>alert(1)</script> 天河|体育西\n\x00`测试`"
        clean = sanitize_text(dirty)
        self.assertNotIn("<script>", clean)
        self.assertNotIn("|", clean)
        self.assertNotIn("`", clean)
        self.assertIn("天河/体育西", clean)

    def test_minutes_list_validation(self) -> None:
        self.assertEqual(validate_minutes_list([15, 5, 10, 5]), [5, 10, 15])
        with self.assertRaises(ValidationError):
            validate_minutes_list([])
        with self.assertRaises(ValidationError):
            validate_minutes_list([0, 10])

    def test_sha256_idempotent_cache_ttl_and_disk_persistence(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            cache = IdempotentCache(ttl_seconds=60.0, cache_dir=tmpdir)
            key1 = cache.build_key("regeo", {"lat": 23.13, "lng": 113.32})
            key2 = cache.build_key("regeo", {"lng": 113.32, "lat": 23.13})
            self.assertEqual(key1, key2)
            self.assertEqual(len(key1), 64)

            cache.set(key1, {"city": "广州市"}, now=1000.0)
            self.assertEqual(cache.get(key1, now=1030.0), {"city": "广州市"})
            self.assertEqual(cache.stats()["hits"], 1)

            # New instance reads persisted JSON from disk before expiry
            cache_reloaded = IdempotentCache(ttl_seconds=60.0, cache_dir=tmpdir)
            self.assertEqual(cache_reloaded.get(key1, now=1050.0), {"city": "广州市"})
            # Expired entry returns None
            self.assertIsNone(cache_reloaded.get(key1, now=1100.0))
            self.assertFalse((Path(tmpdir) / f"{key1}.json").exists())


if __name__ == "__main__":
    unittest.main()
