"""Live Mode client for Amap (Gaode) Web Service API v3/v5.

Pure Python stdlib (`urllib.request`) with:
- Timeout enforcement
- HTTP 429 / 5xx & Amap QPS infocode (10021) exponential backoff
- SHA-256 idempotent response caching (never stores raw API key in cache keys)
- Automatic API key redaction in exceptions and diagnostic messages
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable, Dict, List, Optional, Tuple

from .cache import IdempotentCache
from .snapshots import CATEGORY_CONFIG, resolve_offline_observation
from .validation import clamp, safe_div

AMAP_BASE_URL = "https://restapi.amap.com"
_RETRYABLE_INFOCODES = {"10019", "10020", "10021", "10044"}


class AmapAPIError(RuntimeError):
    """Raised when live Amap Web Service API fails after retries."""


def redact_secret(text: str, secret: Optional[str]) -> str:
    """Remove any occurrence of an API key from logs or exception strings."""
    if not secret:
        return text
    return text.replace(secret, "[REDACTED_AMAP_KEY]")


class AmapLiveClient:
    """Zero-dependency HTTP client for Amap Web Service APIs v3 and v5."""

    def __init__(
        self,
        api_key: Optional[str] = None,
        timeout_seconds: float = 8.0,
        max_retries: int = 3,
        base_backoff_seconds: float = 0.5,
        cache: Optional[IdempotentCache] = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        opener: Optional[Callable[..., Any]] = None,
    ) -> None:
        env_key = os.environ.get("AMAP_API_KEY", "").strip()
        self.api_key = (api_key if api_key is not None else env_key).strip()
        self.timeout_seconds = max(1.0, float(timeout_seconds))
        self.max_retries = max(0, int(max_retries))
        self.base_backoff_seconds = max(0.01, float(base_backoff_seconds))
        self.cache = cache or IdempotentCache(
            ttl_seconds=300.0,
            cache_dir=os.environ.get("AMAP_CACHE_DIR") or None,
        )
        self._sleep = sleep_fn
        self._opener = opener or urllib.request.urlopen

    @property
    def is_configured(self) -> bool:
        return bool(self.api_key)

    def _request_json(self, path: str, params: Dict[str, Any]) -> Dict[str, Any]:
        if not self.api_key:
            raise AmapAPIError("AMAP_API_KEY is not configured for live mode.")

        # Cache key intentionally omits the API key for safety and idempotency
        cache_key = self.cache.build_key(f"amap:{path}", params)
        cached = self.cache.get(cache_key)
        if cached is not None:
            return cached

        query_params = dict(params)
        query_params["key"] = self.api_key
        url = f"{AMAP_BASE_URL}{path}?{urllib.parse.urlencode(query_params)}"

        last_err: Optional[Exception] = None
        for attempt in range(self.max_retries + 1):
            req = urllib.request.Request(
                url,
                headers={
                    "User-Agent": "amap-site-intel-mcp/1.0 (+https://github.com/Sealkeeper/amap-site-intel-mcp)",
                    "Accept": "application/json",
                },
                method="GET",
            )
            try:
                with self._opener(req, timeout=self.timeout_seconds) as resp:
                    status_code = getattr(resp, "status", 200)
                    raw_body = resp.read().decode("utf-8", errors="replace")
                if status_code == 429 or status_code >= 500:
                    raise urllib.error.HTTPError(url, status_code, f"HTTP {status_code}", {}, None)
                payload = json.loads(raw_body)
                if not isinstance(payload, dict):
                    raise AmapAPIError("Unexpected non-object JSON payload from Amap API.")

                status = str(payload.get("status", "0"))
                infocode = str(payload.get("infocode", ""))
                if status != "1":
                    if infocode in _RETRYABLE_INFOCODES and attempt < self.max_retries:
                        self._sleep(self.base_backoff_seconds * (2 ** attempt))
                        continue
                    info = payload.get("info", "UNKNOWN_ERROR")
                    raise AmapAPIError(
                        redact_secret(f"Amap API error on {path}: status={status} infocode={infocode} info={info}", self.api_key)
                    )

                self.cache.set(cache_key, payload)
                return payload

            except urllib.error.HTTPError as exc:
                last_err = exc
                if (exc.code == 429 or exc.code >= 500) and attempt < self.max_retries:
                    self._sleep(self.base_backoff_seconds * (2 ** attempt))
                    continue
                raise AmapAPIError(
                    redact_secret(f"Amap HTTP {exc.code} on {path}: {exc.reason}", self.api_key)
                ) from None
            except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
                last_err = exc
                if attempt < self.max_retries:
                    self._sleep(self.base_backoff_seconds * (2 ** attempt))
                    continue
                raise AmapAPIError(
                    redact_secret(f"Amap network/parse failure on {path}: {exc}", self.api_key)
                ) from None

        raise AmapAPIError(redact_secret(f"Amap request exhausted retries: {last_err}", self.api_key))

    def search_around_v5(
        self,
        lng: float,
        lat: float,
        radius_m: int,
        types: str = "",
        keywords: str = "",
        page_size: int = 25,
    ) -> Dict[str, Any]:
        params: Dict[str, Any] = {
            "location": f"{lng:.6f},{lat:.6f}",
            "radius": str(radius_m),
            "page_size": str(page_size),
            "page_num": "1",
            "show_fields": "business",
        }
        if types:
            params["types"] = types
        if keywords:
            params["keywords"] = keywords
        return self._request_json("/v5/place/around", params)

    def reverse_geocode_v3(self, lng: float, lat: float, radius_m: int = 1000) -> Dict[str, Any]:
        params = {
            "location": f"{lng:.6f},{lat:.6f}",
            "radius": str(min(3000, max(100, radius_m))),
            "extensions": "all",
        }
        return self._request_json("/v3/geocode/regeo", params)

    def probe_direction_speed_kmh(
        self,
        lng: float,
        lat: float,
        travel_mode: str,
        city: str = "",
    ) -> Tuple[float, Dict[str, Any]]:
        """Probe Amap v5 walking/driving or v3 transit API to calibrate real local speed."""
        # Offset ~1.2km east and north to sample real street network distance/duration
        dest_lng = min(135.4, round(lng + 0.012, 6))
        dest_lat = min(53.9, round(lat + 0.008, 6))
        origin = f"{lng:.6f},{lat:.6f}"
        destination = f"{dest_lng:.6f},{dest_lat:.6f}"

        if travel_mode == "walking":
            data = self._request_json(
                "/v5/direction/walking",
                {"origin": origin, "destination": destination, "isindoor": "0"},
            )
            paths = data.get("route", {}).get("paths", [])
        elif travel_mode == "driving":
            data = self._request_json(
                "/v5/direction/driving",
                {"origin": origin, "destination": destination, "strategy": "32"},
            )
            paths = data.get("route", {}).get("paths", [])
        else:
            params = {"origin": origin, "destination": destination}
            if city:
                params["city"] = city
            data = self._request_json("/v3/direction/transit/integrated", params)
            paths = data.get("route", {}).get("transits", [])

        if not paths:
            fallback = {"walking": 4.5, "driving": 22.0, "transit": 26.0}[travel_mode]
            return fallback, {"probe_samples": 0, "calibrated": False}

        first = paths[0]
        dist_m = float(first.get("distance") or 1200.0)
        # v5 direction puts duration inside `cost.duration` or top-level `duration`
        cost_obj = first.get("cost") if isinstance(first.get("cost"), dict) else {}
        dur_s = float(cost_obj.get("duration") or first.get("duration") or 600.0)
        speed_kmh = clamp(safe_div(dist_m / 1000.0, dur_s / 3600.0, 10.0), 2.5, 65.0)
        return round(speed_kmh, 2), {
            "probe_samples": 1,
            "calibrated": True,
            "sample_distance_m": int(round(dist_m)),
            "sample_duration_s": int(round(dur_s)),
        }

    def observe_site(self, lng: float, lat: float, category: str, radius_m: int) -> Dict[str, Any]:
        """Collect live spatial signals from Amap v3/v5 APIs and normalize into engine schema."""
        baseline = resolve_offline_observation(lng, lat, category, radius_m)
        cfg = CATEGORY_CONFIG[category]

        regeo = self.reverse_geocode_v3(lng, lat, radius_m=min(radius_m, 3000))
        comp_res = self.search_around_v5(
            lng,
            lat,
            radius_m,
            types=cfg["amap_types"],
            keywords=cfg["amap_keywords"],
        )
        metro_res = self.search_around_v5(lng, lat, radius_m, types="150500")
        bus_res = self.search_around_v5(lng, lat, radius_m, types="150700")
        office_res = self.search_around_v5(lng, lat, radius_m, types="120201")
        res_res = self.search_around_v5(lng, lat, radius_m, types="120302")

        regeocode = regeo.get("regeocode", {})
        addr_comp = regeocode.get("addressComponent", {}) if isinstance(regeocode, dict) else {}
        city_raw = addr_comp.get("city")
        city = city_raw if isinstance(city_raw, str) and city_raw else str(addr_comp.get("province") or baseline["city"])
        district = str(addr_comp.get("district") or baseline["district"])
        business_areas = addr_comp.get("businessAreas") or []
        biz_name = (
            business_areas[0].get("name")
            if isinstance(business_areas, list) and business_areas and isinstance(business_areas[0], dict)
            else district
        )

        comp_pois: List[Dict[str, Any]] = comp_res.get("pois") or []
        comp_count = int(comp_res.get("count") or len(comp_pois))
        metro_count = int(metro_res.get("count") or len(metro_res.get("pois") or []))
        bus_count = int(bus_res.get("count") or len(bus_res.get("pois") or []))
        office_count = int(office_res.get("count") or len(office_res.get("pois") or []))
        res_count = int(res_res.get("count") or len(res_res.get("pois") or []))

        ratings: List[float] = []
        costs: List[float] = []
        for poi in comp_pois:
            biz = poi.get("business") if isinstance(poi.get("business"), dict) else {}
            try:
                if biz.get("rating"):
                    ratings.append(float(biz["rating"]))
            except (TypeError, ValueError):
                pass
            try:
                if biz.get("cost"):
                    costs.append(float(biz["cost"]))
            except (TypeError, ValueError):
                pass

        avg_rating = round(safe_div(sum(ratings), len(ratings), baseline["avg_poi_rating"]), 2)
        est_footfall = max(
            4000,
            int(round(office_count * 1250 + metro_count * 16500 + bus_count * 950 + res_count * 620)),
        )

        obs = dict(baseline)
        obs.update(
            {
                "data_mode": "amap_live_api",
                "city": city,
                "district": district,
                "matched_zone_name": str(biz_name or district),
                "formatted_address": str(regeocode.get("formatted_address") or baseline["formatted_address"]),
                "competitor_count": comp_count,
                "metro_stations": metro_count,
                "bus_stops": bus_count,
                "office_buildings": office_count,
                "residential_communities": res_count,
                "daily_footfall": est_footfall,
                "avg_poi_rating": avg_rating,
                "observed_avg_ticket_cny": round(safe_div(sum(costs), len(costs), 0.0), 1) if costs else None,
            }
        )
        return obs
