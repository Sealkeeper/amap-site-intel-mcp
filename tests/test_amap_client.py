"""Tests for AmapLiveClient: v3/v5 API wiring, 429/10021 exponential backoff, caching, and key redaction."""

import io
import json
import unittest
import urllib.error

from amap_site_intel.amap_client import AmapAPIError, AmapLiveClient
from amap_site_intel.cache import IdempotentCache
from amap_site_intel.engine import SiteIntelligenceEngine


class _FakeHTTPResponse:
    def __init__(self, payload: dict, status: int = 200) -> None:
        self.status = status
        self._raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")

    def read(self) -> bytes:
        return self._raw

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class TestAmapLiveClient(unittest.TestCase):
    def test_429_exponential_backoff_and_cache_hit(self) -> None:
        calls = []
        sleeps = []

        def fake_opener(req, timeout=8.0):
            calls.append(req.full_url)
            if len(calls) <= 2:
                raise urllib.error.HTTPError(req.full_url, 429, "Too Many Requests", {}, None)
            return _FakeHTTPResponse({"status": "1", "info": "OK", "count": "12", "pois": []})

        cache = IdempotentCache(ttl_seconds=120.0)
        client = AmapLiveClient(
            api_key="DUMMY_TEST_KEY_SECRET",
            max_retries=3,
            base_backoff_seconds=0.25,
            cache=cache,
            sleep_fn=sleeps.append,
            opener=fake_opener,
        )

        # First call fails twice with 429, backs off 0.25s then 0.50s, succeeds on 3rd try
        res1 = client.search_around_v5(113.3215, 23.1317, 1000, types="050500")
        self.assertEqual(res1["count"], "12")
        self.assertEqual(sleeps, [0.25, 0.5])
        self.assertEqual(len(calls), 3)

        # Second identical call hits SHA-256 cache with 0 additional HTTP requests
        res2 = client.search_around_v5(113.3215, 23.1317, 1000, types="050500")
        self.assertEqual(res2["count"], "12")
        self.assertEqual(len(calls), 3)
        self.assertEqual(cache.stats()["hits"], 1)

    def test_amap_qps_infocode_10021_retry_and_secret_redaction(self) -> None:
        secret = "SUPER_SECRET_KEY_987654"
        sleeps = []

        def always_rate_limited(req, timeout=8.0):
            return _FakeHTTPResponse(
                {"status": "0", "infocode": "10021", "info": f"CUQPS_HAS_EXCEEDED_THE_LIMIT for {secret}"}
            )

        client = AmapLiveClient(
            api_key=secret,
            max_retries=2,
            base_backoff_seconds=0.1,
            sleep_fn=sleeps.append,
            opener=always_rate_limited,
        )
        with self.assertRaises(AmapAPIError) as ctx:
            client.reverse_geocode_v3(113.3215, 23.1317)

        self.assertEqual(sleeps, [0.1, 0.2])
        self.assertNotIn(secret, str(ctx.exception))
        self.assertIn("[REDACTED_AMAP_KEY]", str(ctx.exception))

    def test_live_mode_end_to_end_scoring_and_isochrone_probe(self) -> None:
        def mock_amap_router(req, timeout=8.0):
            url = req.full_url
            if "/v3/geocode/regeo" in url:
                return _FakeHTTPResponse(
                    {
                        "status": "1",
                        "info": "OK",
                        "regeocode": {
                            "formatted_address": "广东省广州市天河区体育西路101号",
                            "addressComponent": {
                                "city": "广州市",
                                "district": "天河区",
                                "businessAreas": [{"name": "体育中心"}],
                            },
                        },
                    }
                )
            if "/v5/place/around" in url:
                return _FakeHTTPResponse(
                    {
                        "status": "1",
                        "info": "OK",
                        "count": "24",
                        "pois": [
                            {"id": "B001", "name": "Demo Cafe", "business": {"rating": "4.6", "cost": "32"}},
                            {"id": "B002", "name": "Demo Cafe 2", "business": {"rating": "4.4", "cost": "28"}},
                        ],
                    }
                )
            if "/v5/direction/walking" in url:
                return _FakeHTTPResponse(
                    {
                        "status": "1",
                        "info": "OK",
                        "route": {"paths": [{"distance": "1400", "cost": {"duration": "1050"}}]},
                    }
                )
            return _FakeHTTPResponse({"status": "1", "info": "OK"})

        client = AmapLiveClient(api_key="MOCK_LIVE_KEY", opener=mock_amap_router)
        engine = SiteIntelligenceEngine(live_client=client)

        viability = engine.score_site_viability(113.3215, 23.1317, "specialty_coffee", mode="live")
        self.assertEqual(viability["site_profile"]["data_mode"], "amap_live_api")
        self.assertEqual(viability["site_profile"]["matched_zone_name"], "体育中心")
        self.assertEqual(viability["confidence_interval"]["margin_of_error"], 3.2)

        iso = engine.compute_isochrone_reach(113.3215, 23.1317, travel_mode="walking", mode="live")
        self.assertTrue(iso["calibration"]["calibrated_via_live_direction_api"])
        self.assertEqual(iso["calibration"]["sample_distance_m"], 1400)


if __name__ == "__main__":
    unittest.main()
