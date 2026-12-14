"""Unit tests for all 4 core spatial site-selection tools in Deterministic Offline Snapshot Mode."""

import unittest

from amap_site_intel.amap_client import AmapLiveClient
from amap_site_intel.engine import SiteIntelligenceEngine
from amap_site_intel.validation import ValidationError


class TestSiteIntelligenceEngine(unittest.TestCase):
    def setUp(self) -> None:
        # Force deterministic offline mode with empty API key
        self.engine = SiteIntelligenceEngine(live_client=AmapLiveClient(api_key=""))

    def test_score_site_viability_flagship_cbds(self) -> None:
        res_gz = self.engine.score_site_viability(
            lng=113.3215, lat=23.1317, category="specialty_coffee", radius_m=1000
        )
        self.assertEqual(res_gz["site_profile"]["city"], "广州市")
        self.assertEqual(res_gz["site_profile"]["data_mode"], "offline_snapshot")
        self.assertTrue(0.0 <= res_gz["overall_score"] <= 100.0)
        self.assertIn(res_gz["grade"], ("S", "A", "B", "C", "D"))
        ci = res_gz["confidence_interval"]
        self.assertLessEqual(ci["low"], res_gz["overall_score"])
        self.assertGreaterEqual(ci["high"], res_gz["overall_score"])

        # Deterministic repeatability check
        res_gz_2 = self.engine.score_site_viability(
            lng=113.3215, lat=23.1317, category="specialty_coffee", radius_m=1000
        )
        self.assertEqual(res_gz["overall_score"], res_gz_2["overall_score"])

    def test_score_site_viability_rent_override_impacts_score(self) -> None:
        low_rent = self.engine.score_site_viability(
            lng=113.9532, lat=22.5364, category="quick_service_food", monthly_rent_cny_sqm=240.0
        )
        high_rent = self.engine.score_site_viability(
            lng=113.9532, lat=22.5364, category="quick_service_food", monthly_rent_cny_sqm=1200.0
        )
        self.assertGreater(
            low_rent["dimension_scores"]["rent_efficiency"]["score"],
            high_rent["dimension_scores"]["rent_efficiency"]["score"],
        )
        self.assertGreater(low_rent["overall_score"], high_rent["overall_score"])

    def test_compare_competitor_density_multi_city_ranking(self) -> None:
        res = self.engine.compare_competitor_density(
            category="specialty_coffee",
            candidates=[
                {"name": "广州天河体育西", "lng": 113.3215, "lat": 23.1317},
                {"name": "深圳南山科技园", "lng": 113.9532, "lat": 22.5364},
                {"name": "上海静安寺", "lng": 121.4459, "lat": 31.2236},
            ],
            radius_m=1000,
        )
        self.assertEqual(res["sites_evaluated"], 3)
        self.assertEqual([r["rank"] for r in res["ranking"]], [1, 2, 3])
        # Scores must be non-increasing by rank
        scores = [r["opportunity_score"] for r in res["ranking"]]
        self.assertEqual(scores, sorted(scores, reverse=True))
        for row in res["ranking"]:
            self.assertGreater(row["direct_competitor_count"], 0)
            self.assertTrue(len(row["differentiation_gaps"]) >= 1)

    def test_compare_competitor_density_single_coord_fallback_and_limit_guard(self) -> None:
        single = self.engine.compare_competitor_density(
            category="ev_charging", lng=114.0545, lat=22.5349
        )
        self.assertEqual(single["sites_evaluated"], 1)
        self.assertEqual(single["ranking"][0]["city"], "深圳市")

        # >6 candidates rejected
        with self.assertRaises(ValidationError):
            self.engine.compare_competitor_density(
                category="ev_charging",
                candidates=[{"lng": 113.32, "lat": 23.13} for _ in range(7)],
            )

    def test_compute_isochrone_reach_monotonic_rings_and_modes(self) -> None:
        walk = self.engine.compute_isochrone_reach(
            lng=121.4998, lat=31.2397, travel_mode="walking", minutes=[5, 10, 15]
        )
        drive = self.engine.compute_isochrone_reach(
            lng=121.4998, lat=31.2397, travel_mode="driving", minutes=[5, 10, 15]
        )
        transit = self.engine.compute_isochrone_reach(
            lng=121.4998, lat=31.2397, travel_mode="transit", minutes=[5, 10, 15]
        )
        self.assertEqual(len(walk["rings"]), 3)
        # Radii & population strictly increase from 5 -> 10 -> 15 min
        walk_radii = [r["effective_radius_m"] for r in walk["rings"]]
        self.assertEqual(walk_radii, sorted(walk_radii))
        self.assertLess(walk_radii[0], walk_radii[2])
        # Driving 15min covers more radius than walking 15min
        self.assertGreater(drive["rings"][2]["effective_radius_m"], walk["rings"][2]["effective_radius_m"])
        self.assertGreater(transit["rings"][2]["effective_radius_m"], walk["rings"][2]["effective_radius_m"])
        # Polygon ring is closed 8-vertex octagon (9 coordinate pairs)
        poly = walk["rings"][0]["polygon_ring"]
        self.assertEqual(len(poly), 9)
        self.assertEqual(poly[0], poly[-1])

    def test_export_site_investment_brief_both_formats(self) -> None:
        res = self.engine.export_site_investment_brief(
            lng=113.3258,
            lat=23.1192,
            category="convenience_retail",
            site_name="珠江新城高德置地B1",
            store_area_sqm=68.0,
            format="both",
        )
        self.assertIn(res["decision"], ("GO", "CONDITIONAL_GO", "HOLD", "NO_GO"))
        self.assertIn("brief_json", res)
        self.assertIn("brief_markdown", res)
        self.assertIn("# 商业选址投资尽调报告：珠江新城高德置地B1", res["brief_markdown"])
        self.assertEqual(res["brief_json"]["financial_sensitivity"]["store_area_sqm"], 68.0)

    def test_explicit_live_mode_without_key_raises_validation_error(self) -> None:
        with self.assertRaises(ValidationError):
            self.engine.score_site_viability(
                lng=113.3215, lat=23.1317, category="specialty_coffee", mode="live"
            )

    def test_builtin_snapshots_catalog_contains_six_flagship_zones(self) -> None:
        zones = self.engine.list_builtin_snapshots()
        self.assertEqual(len(zones), 6)
        cities = {z["city"] for z in zones}
        self.assertEqual(cities, {"广州市", "深圳市", "上海市"})


if __name__ == "__main__":
    unittest.main()
