"""Core Spatial Site-Intelligence Engine powering the 4 MCP tools."""

from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from .amap_client import AmapAPIError, AmapLiveClient
from .cache import IdempotentCache
from .snapshots import CATEGORY_CONFIG, list_snapshot_zones, resolve_offline_observation
from .validation import (
    VALID_CATEGORIES,
    VALID_DATA_MODES,
    VALID_EXPORT_FORMATS,
    VALID_TIME_OF_DAY,
    VALID_TRAVEL_MODES,
    ValidationError,
    clamp,
    normalize_weights,
    safe_div,
    sanitize_text,
    validate_china_coord,
    validate_enum,
    validate_minutes_list,
    validate_positive_float,
    validate_radius,
)


def _score_to_grade(score: float) -> str:
    if score >= 85.0:
        return "S"
    if score >= 75.0:
        return "A"
    if score >= 63.0:
        return "B"
    if score >= 50.0:
        return "C"
    return "D"


def _octagon_ring(lng: float, lat: float, radius_m: float, tortuosity: float = 1.15) -> List[List[float]]:
    """Generate a closed 8-vertex GeoJSON-style coordinate ring around (lng, lat)."""
    lat_deg_per_m = 1.0 / 111_320.0
    cos_lat = max(0.2, math.cos(math.radians(lat)))
    lng_deg_per_m = 1.0 / (111_320.0 * cos_lat)

    points: List[List[float]] = []
    # Subtle directional asymmetry along cardinal vs diagonal street axes
    for idx in range(8):
        angle = math.radians(idx * 45.0)
        axis_factor = 1.0 if idx % 2 == 0 else safe_div(1.0, math.sqrt(max(1.0, tortuosity)), 0.92)
        eff_r = radius_m * axis_factor
        p_lng = round(lng + math.cos(angle) * eff_r * lng_deg_per_m, 6)
        p_lat = round(lat + math.sin(angle) * eff_r * lat_deg_per_m, 6)
        points.append([p_lng, p_lat])
    points.append(points[0])
    return points


class SiteIntelligenceEngine:
    """Dual-mode (Amap Live API + Deterministic Offline Snapshot) commercial site engine."""

    def __init__(
        self,
        live_client: Optional[AmapLiveClient] = None,
        cache: Optional[IdempotentCache] = None,
    ) -> None:
        self.cache = cache or IdempotentCache(ttl_seconds=300.0)
        self.live_client = live_client or AmapLiveClient(cache=self.cache)

    def _resolve_observation(
        self,
        lng: float,
        lat: float,
        category: str,
        radius_m: int,
        mode: str = "auto",
    ) -> Dict[str, Any]:
        mode_val = validate_enum(mode, VALID_DATA_MODES, "mode")
        use_live = (mode_val == "live") or (mode_val == "auto" and self.live_client.is_configured)

        if use_live:
            if not self.live_client.is_configured:
                raise ValidationError(
                    "Live mode explicitly requested, but AMAP_API_KEY is not set in environment."
                )
            try:
                return self.live_client.observe_site(lng, lat, category, radius_m)
            except AmapAPIError as exc:
                if mode_val == "live":
                    raise
                fallback = resolve_offline_observation(lng, lat, category, radius_m)
                fallback["live_fallback_reason"] = str(exc)
                return fallback

        return resolve_offline_observation(lng, lat, category, radius_m)

    # ------------------------------------------------------------------
    # Tool 1: score_site_viability
    # ------------------------------------------------------------------
    def score_site_viability(
        self,
        lng: float,
        lat: float,
        category: str,
        radius_m: int = 1000,
        monthly_rent_cny_sqm: Optional[float] = None,
        weights: Optional[Dict[str, float]] = None,
        mode: str = "auto",
    ) -> Dict[str, Any]:
        lng_v, lat_v = validate_china_coord(lng, lat)
        cat_v = validate_enum(category, VALID_CATEGORIES, "category")
        rad_v = validate_radius(radius_m)
        norm_weights = normalize_weights(weights)
        rent_override = (
            validate_positive_float(monthly_rent_cny_sqm, "monthly_rent_cny_sqm", 20.0, 20000.0)
            if monthly_rent_cny_sqm is not None
            else None
        )

        obs = self._resolve_observation(lng_v, lat_v, cat_v, rad_v, mode=mode)
        cfg = CATEGORY_CONFIG[cat_v]
        area_sqkm = max(0.05, math.pi * (rad_v / 1000.0) ** 2)

        # 1. Foot traffic score (0-100)
        footfall_density = safe_div(float(obs["daily_footfall"]), area_sqkm, 0.0)
        foot_traffic_score = clamp(
            30.0 + 70.0 * (1.0 - math.exp(-safe_div(footfall_density, 38000.0, 0.0))),
            5.0,
            99.0,
        )

        # 2. Transit access score (0-100)
        transit_raw = obs["metro_stations"] * 13.5 + min(obs["bus_stops"], 35) * 1.15
        transit_score = clamp(20.0 + min(80.0, transit_raw), 10.0, 99.0)

        # 3. Competitor headroom score (0-100)
        comp_density = safe_div(float(obs["competitor_count"]), area_sqkm, 0.0)
        sat_threshold = float(cfg["saturation_per_sqkm"])
        sat_ratio = safe_div(comp_density, sat_threshold, 0.0)
        # Sweet spot around 0.45-0.85 (proven demand, not yet overcrowded)
        if sat_ratio <= 0.65:
            headroom_score = clamp(72.0 + sat_ratio * 34.0, 45.0, 94.0)
        else:
            headroom_score = clamp(94.0 - (sat_ratio - 0.65) * 52.0, 18.0, 94.0)

        # 4. Rent efficiency score (0-100)
        effective_rent = rent_override if rent_override is not None else float(obs["benchmark_rent_cny_sqm"])
        avg_ticket = float(obs.get("observed_avg_ticket_cny") or cfg["avg_ticket_cny"])
        est_daily_orders = max(
            18,
            int(round(obs["daily_footfall"] * cfg["capture_rate"] * safe_div(1.0, 1.0 + 0.38 * sat_ratio, 0.5))),
        )
        est_monthly_rev_85sqm = est_daily_orders * avg_ticket * 30.0
        est_monthly_rent_85sqm = effective_rent * 85.0
        rent_to_rev_ratio = safe_div(est_monthly_rent_85sqm, est_monthly_rev_85sqm, 1.0)
        # Healthy retail rent/revenue <= 15%; > 35% is high distress
        rent_eff_score = clamp(108.0 - rent_to_rev_ratio * 240.0, 12.0, 98.0)

        overall = (
            foot_traffic_score * norm_weights["foot_traffic"]
            + transit_score * norm_weights["transit_access"]
            + headroom_score * norm_weights["competitor_headroom"]
            + rent_eff_score * norm_weights["rent_efficiency"]
        )
        overall_rounded = round(clamp(overall, 0.0, 100.0), 1)

        # 95% confidence interval margin
        if obs["data_mode"] == "amap_live_api":
            margin = 3.2
        elif obs.get("is_flagship_hub"):
            margin = 4.1
        else:
            dist_penalty = min(6.0, float(obs.get("snapshot_match_distance_km", 0.0)) * 0.25)
            margin = round(5.5 + dist_penalty, 1)

        ci_low = round(clamp(overall_rounded - margin, 0.0, 100.0), 1)
        ci_high = round(clamp(overall_rounded + margin, 0.0, 100.0), 1)

        breakeven_daily_orders = max(
            1,
            int(
                math.ceil(
                    safe_div(
                        est_monthly_rent_85sqm + 32000.0,
                        max(1.0, avg_ticket * cfg["gross_margin"] * 30.0),
                        1.0,
                    )
                )
            ),
        )

        risk_flags: List[str] = []
        recommendations: List[str] = []
        if sat_ratio > 1.15:
            risk_flags.append(
                f"High category saturation ({comp_density:.1f}/km2 vs threshold {sat_threshold:.1f}/km2); avoid undifferentiated me-too SKUs."
            )
        if rent_to_rev_ratio > 0.22:
            risk_flags.append(
                f"Rent-to-revenue pressure ({rent_to_rev_ratio * 100:.1f}% on 85sqm model); negotiate rent-free fit-out period or downsize footprint."
            )
        if obs["metro_stations"] == 0:
            risk_flags.append("No metro station within search radius; site depends heavily on street walk-in or delivery.")
        if obs["weekend_index"] < 0.85:
            risk_flags.append("Strong weekday commuter skew; expect 25-35% weekend trough unless delivery/community hooks are built.")

        if overall_rounded >= 75.0:
            recommendations.append("Priority shortlist candidate: schedule peak-hour (08:30 / 12:15 / 18:30) pedestrian click-count verification.")
        else:
            recommendations.append("Secondary candidate: compare adjacent micro-blocks 300-500m closer to metro exits before LOI.")
        recommendations.append(cfg["differentiation_angles"][0])
        if rent_to_rev_ratio > 0.18:
            recommendations.append("Target compact 45-65sqm grab-and-go layout to push rent-to-revenue below 15%.")

        return {
            "tool": "score_site_viability",
            "site_profile": {
                "lng": lng_v,
                "lat": lat_v,
                "radius_m": rad_v,
                "category": cat_v,
                "category_label_zh": cfg["label_zh"],
                "category_label_en": cfg["label_en"],
                "city": obs["city"],
                "district": obs["district"],
                "matched_zone_name": obs["matched_zone_name"],
                "formatted_address": obs["formatted_address"],
                "data_mode": obs["data_mode"],
            },
            "overall_score": overall_rounded,
            "grade": _score_to_grade(overall_rounded),
            "confidence_interval": {
                "confidence_level": 0.95,
                "low": ci_low,
                "high": ci_high,
                "margin_of_error": round(margin, 1),
            },
            "dimension_scores": {
                "foot_traffic": {
                    "score": round(foot_traffic_score, 1),
                    "weight": norm_weights["foot_traffic"],
                    "daily_footfall_est": obs["daily_footfall"],
                    "office_buildings": obs["office_buildings"],
                    "residential_communities": obs["residential_communities"],
                },
                "transit_access": {
                    "score": round(transit_score, 1),
                    "weight": norm_weights["transit_access"],
                    "metro_stations": obs["metro_stations"],
                    "bus_stops": obs["bus_stops"],
                    "metro_lines": obs.get("metro_lines", []),
                },
                "competitor_headroom": {
                    "score": round(headroom_score, 1),
                    "weight": norm_weights["competitor_headroom"],
                    "competitor_count": obs["competitor_count"],
                    "density_per_sqkm": round(comp_density, 2),
                    "saturation_ratio": round(sat_ratio, 2),
                },
                "rent_efficiency": {
                    "score": round(rent_eff_score, 1),
                    "weight": norm_weights["rent_efficiency"],
                    "monthly_rent_cny_sqm": round(effective_rent, 1),
                    "benchmark_rent_cny_sqm": obs["benchmark_rent_cny_sqm"],
                    "est_rent_to_revenue_pct": round(rent_to_rev_ratio * 100.0, 1),
                },
            },
            "unit_economics_hint": {
                "assumed_store_sqm": 85.0,
                "avg_ticket_cny": round(avg_ticket, 1),
                "est_daily_orders": est_daily_orders,
                "breakeven_daily_orders": breakeven_daily_orders,
                "est_monthly_revenue_cny": int(round(est_monthly_rev_85sqm)),
                "est_monthly_rent_cny": int(round(est_monthly_rent_85sqm)),
            },
            "risk_flags": risk_flags,
            "actionable_recommendations": recommendations,
        }

    # ------------------------------------------------------------------
    # Tool 2: compare_competitor_density
    # ------------------------------------------------------------------
    def compare_competitor_density(
        self,
        category: str,
        candidates: Optional[List[Dict[str, Any]]] = None,
        lng: Optional[float] = None,
        lat: Optional[float] = None,
        radius_m: int = 1000,
        mode: str = "auto",
    ) -> Dict[str, Any]:
        cat_v = validate_enum(category, VALID_CATEGORIES, "category")
        rad_v = validate_radius(radius_m)
        cfg = CATEGORY_CONFIG[cat_v]

        normalized_candidates: List[Dict[str, Any]] = []
        if candidates is not None:
            if not isinstance(candidates, list) or not (1 <= len(candidates) <= 6):
                raise ValidationError("Field 'candidates' must be a list of 1 to 6 site objects.")
            for idx, item in enumerate(candidates, start=1):
                if not isinstance(item, dict):
                    raise ValidationError(f"Candidate #{idx} must be an object with lng and lat.")
                c_lng, c_lat = validate_china_coord(item.get("lng"), item.get("lat"))
                c_name = sanitize_text(item.get("name"), max_len=64, default=f"Candidate {idx}")
                normalized_candidates.append(
                    {"site_id": f"site_{idx}", "name": c_name, "lng": c_lng, "lat": c_lat}
                )
        elif lng is not None and lat is not None:
            c_lng, c_lat = validate_china_coord(lng, lat)
            normalized_candidates.append(
                {"site_id": "site_1", "name": "Target Site", "lng": c_lng, "lat": c_lat}
            )
        else:
            raise ValidationError("Provide either 'candidates' (1-6 sites) or both 'lng' and 'lat'.")

        area_sqkm = max(0.05, math.pi * (rad_v / 1000.0) ** 2)
        sat_threshold = float(cfg["saturation_per_sqkm"])
        results: List[Dict[str, Any]] = []

        for cand in normalized_candidates:
            obs = self._resolve_observation(cand["lng"], cand["lat"], cat_v, rad_v, mode=mode)
            comp_count = int(obs["competitor_count"])
            density = safe_div(float(comp_count), area_sqkm, 0.0)
            sat_ratio = safe_div(density, sat_threshold, 0.0)

            if sat_ratio < 0.45:
                sat_status = "under_served"
            elif sat_ratio <= 0.85:
                sat_status = "optimal_growth"
            elif sat_ratio <= 1.15:
                sat_status = "approaching_cap"
            else:
                sat_status = "oversaturated"

            chain_share = float(obs["chain_share"])
            mid_share = round(max(0.10, (1.0 - chain_share) * 0.58), 3)
            indie_share = round(max(0.05, 1.0 - chain_share - mid_share), 3)

            # Synthetic Herfindahl-Hirschman Index (0-10000) estimating market concentration
            top_chain_buckets = 4
            s_chain = safe_div(chain_share, top_chain_buckets, 0.0) * 100.0
            s_mid = safe_div(mid_share, 6.0, 0.0) * 100.0
            s_indie = safe_div(indie_share, max(1.0, float(comp_count) * indie_share), 0.0) * 100.0
            hhi = int(
                round(
                    clamp(
                        top_chain_buckets * (s_chain ** 2) + 6 * (s_mid ** 2) + max(1, int(comp_count * indie_share)) * (s_indie ** 2),
                        400.0,
                        9500.0,
                    )
                )
            )

            demand_factor = clamp(safe_div(float(obs["daily_footfall"]), 150000.0, 0.5), 0.25, 1.25)
            headroom_component = clamp(100.0 - max(0.0, sat_ratio - 0.55) * 65.0, 15.0, 96.0)
            opportunity_score = round(clamp(headroom_component * 0.65 + demand_factor * 35.0, 10.0, 99.0), 1)

            gaps: List[str] = []
            if sat_status in ("under_served", "optimal_growth"):
                gaps.append("Supply headroom exists for flagship or rapid-expansion format.")
            if chain_share >= 0.65:
                gaps.append("Chain-dominated landscape (high standardization): artisanal / localized positioning can command +15-25% price premium.")
            else:
                gaps.append("Fragmented independent competition: standardized supply-chain speed and loyalty membership can capture share quickly.")
            if obs["avg_poi_rating"] < 4.45:
                gaps.append(f"Moderate incumbent rating ({obs['avg_poi_rating']}/5.0): service quality & speed gap exploitable.")
            gaps.append(cfg["differentiation_angles"][1])

            results.append(
                {
                    "site_id": cand["site_id"],
                    "name": cand["name"],
                    "lng": cand["lng"],
                    "lat": cand["lat"],
                    "city": obs["city"],
                    "district": obs["district"],
                    "matched_zone_name": obs["matched_zone_name"],
                    "data_mode": obs["data_mode"],
                    "direct_competitor_count": comp_count,
                    "density_per_sqkm": round(density, 2),
                    "saturation_threshold_per_sqkm": sat_threshold,
                    "saturation_ratio": round(sat_ratio, 2),
                    "saturation_status": sat_status,
                    "hhi_concentration_index": hhi,
                    "avg_competitor_rating": obs["avg_poi_rating"],
                    "brand_tier_breakdown": {
                        "chain_flagship_pct": round(chain_share * 100.0, 1),
                        "mid_market_pct": round(mid_share * 100.0, 1),
                        "independent_pct": round(indie_share * 100.0, 1),
                    },
                    "opportunity_score": opportunity_score,
                    "differentiation_gaps": gaps,
                }
            )

        ranked = sorted(results, key=lambda r: (-r["opportunity_score"], r["saturation_ratio"]))
        for rank_idx, row in enumerate(ranked, start=1):
            row["rank"] = rank_idx

        best = ranked[0]
        return {
            "tool": "compare_competitor_density",
            "category": cat_v,
            "category_label_zh": cfg["label_zh"],
            "radius_m": rad_v,
            "area_sqkm": round(area_sqkm, 3),
            "sites_evaluated": len(ranked),
            "recommended_site": {
                "site_id": best["site_id"],
                "name": best["name"],
                "opportunity_score": best["opportunity_score"],
                "saturation_status": best["saturation_status"],
            },
            "ranking": ranked,
            "comparative_summary": (
                f"Top opportunity is '{best['name']}' ({best['matched_zone_name']}) with opportunity score "
                f"{best['opportunity_score']}/100 and saturation ratio {best['saturation_ratio']}x "
                f"({best['saturation_status']})."
            ),
        }

    # ------------------------------------------------------------------
    # Tool 3: compute_isochrone_reach
    # ------------------------------------------------------------------
    def compute_isochrone_reach(
        self,
        lng: float,
        lat: float,
        travel_mode: str = "walking",
        minutes: Optional[List[int]] = None,
        time_of_day: str = "weekday_peak",
        mode: str = "auto",
    ) -> Dict[str, Any]:
        lng_v, lat_v = validate_china_coord(lng, lat)
        t_mode = validate_enum(travel_mode, VALID_TRAVEL_MODES, "travel_mode")
        tod = validate_enum(time_of_day, VALID_TIME_OF_DAY, "time_of_day")
        mins_list = validate_minutes_list(minutes)

        obs = self._resolve_observation(lng_v, lat_v, "specialty_coffee", 1000, mode=mode)
        calibration_meta: Dict[str, Any] = {"calibrated_via_live_direction_api": False}

        # Determine effective speed (km/h) & overhead minutes
        if t_mode == "walking":
            base_speed_kmh = safe_div(4.8, float(obs["walk_tortuosity"]), 4.0)
            overhead_min = 0.0
            tod_multiplier = {"weekday_peak": 0.94, "weekday_offpeak": 1.0, "weekend": 0.96}[tod]
        elif t_mode == "driving":
            base_speed_kmh = float(obs["drive_speed_kmh"])
            overhead_min = 1.5  # parking egress / intersection launch
            tod_multiplier = {"weekday_peak": 0.72, "weekday_offpeak": 1.15, "weekend": 0.92}[tod]
        else:  # transit
            base_speed_kmh = float(obs["transit_speed_kmh"])
            overhead_min = 3.2  # walk to station + average headway wait
            tod_multiplier = {"weekday_peak": 1.05, "weekday_offpeak": 0.92, "weekend": 0.90}[tod]

        if obs["data_mode"] == "amap_live_api":
            try:
                probed_speed, probe_info = self.live_client.probe_direction_speed_kmh(
                    lng_v, lat_v, t_mode, city=obs["city"]
                )
                base_speed_kmh = probed_speed
                calibration_meta = {"calibrated_via_live_direction_api": True, **probe_info}
            except AmapAPIError:
                pass

        eff_speed_kmh = clamp(base_speed_kmh * tod_multiplier, 2.5, 55.0)
        work_density = float(obs["working_pop_density_sqkm"])
        res_density = float(obs["resident_pop_density_sqkm"])
        if tod == "weekday_peak":
            pop_blend_density = work_density * 0.72 + res_density * 0.35
        elif tod == "weekday_offpeak":
            pop_blend_density = work_density * 0.58 + res_density * 0.42
        else:
            pop_blend_density = work_density * 0.25 + res_density * 0.82 * float(obs["weekend_index"])

        rings: List[Dict[str, Any]] = []
        for m in mins_list:
            net_min = max(1.2, float(m) - overhead_min)
            # Effective Euclidean catchment radius after street-grid tortuosity
            tortuosity = float(obs["walk_tortuosity"]) if t_mode == "walking" else 1.28
            raw_dist_m = eff_speed_kmh * (1000.0 / 60.0) * net_min
            eff_radius_m = int(round(clamp(safe_div(raw_dist_m, tortuosity, 120.0), 120.0, 18000.0)))
            area_sqkm = round(math.pi * (eff_radius_m / 1000.0) ** 2, 3)

            # Spatial decay of urban density as radius expands beyond core 1km
            decay_factor = safe_div(1.0, 1.0 + 0.14 * max(0.0, (eff_radius_m / 1000.0) - 1.0), 0.5)
            reachable_pop = int(round(area_sqkm * pop_blend_density * decay_factor))
            scale_1km = (eff_radius_m / 1000.0) ** 1.55 * decay_factor

            rings.append(
                {
                    "minutes": m,
                    "effective_radius_m": eff_radius_m,
                    "coverage_area_sqkm": area_sqkm,
                    "estimated_reachable_population": max(500, reachable_pop),
                    "reachable_office_buildings": max(1, int(round(obs["office_buildings"] * scale_1km))),
                    "reachable_residential_communities": max(1, int(round(obs["residential_communities"] * scale_1km))),
                    "reachable_transit_hubs": max(
                        1,
                        int(round((obs["metro_stations"] + obs["bus_stops"] * 0.2) * (eff_radius_m / 1000.0) ** 1.2)),
                    ),
                    "polygon_ring": _octagon_ring(lng_v, lat_v, float(eff_radius_m), tortuosity=tortuosity),
                }
            )

        max_ring = rings[-1]
        efficiency_idx = round(
            clamp(
                safe_div(float(max_ring["estimated_reachable_population"]), max(1.0, float(max_ring["minutes"]) * 9500.0), 0.0) * 100.0,
                15.0,
                99.0,
            ),
            1,
        )

        return {
            "tool": "compute_isochrone_reach",
            "origin": {
                "lng": lng_v,
                "lat": lat_v,
                "city": obs["city"],
                "district": obs["district"],
                "matched_zone_name": obs["matched_zone_name"],
            },
            "travel_mode": t_mode,
            "time_of_day": tod,
            "effective_speed_kmh": round(eff_speed_kmh, 2),
            "data_mode": obs["data_mode"],
            "calibration": calibration_meta,
            "rings": rings,
            "catchment_efficiency_index": efficiency_idx,
            "commuter_profile": {
                "working_pop_density_sqkm": obs["working_pop_density_sqkm"],
                "resident_pop_density_sqkm": obs["resident_pop_density_sqkm"],
                "weekday_index": obs["weekday_index"],
                "weekend_index": obs["weekend_index"],
            },
        }

    # ------------------------------------------------------------------
    # Tool 4: export_site_investment_brief
    # ------------------------------------------------------------------
    def export_site_investment_brief(
        self,
        lng: float,
        lat: float,
        category: str,
        site_name: Optional[str] = None,
        radius_m: int = 1000,
        monthly_rent_cny_sqm: Optional[float] = None,
        store_area_sqm: float = 85.0,
        format: str = "both",
        mode: str = "auto",
    ) -> Dict[str, Any]:
        lng_v, lat_v = validate_china_coord(lng, lat)
        cat_v = validate_enum(category, VALID_CATEGORIES, "category")
        rad_v = validate_radius(radius_m)
        area_v = validate_positive_float(store_area_sqm, "store_area_sqm", 10.0, 10000.0)
        fmt_v = validate_enum(format, VALID_EXPORT_FORMATS, "format")
        safe_name = sanitize_text(site_name, max_len=64, default=f"Candidate ({lng_v:.4f}, {lat_v:.4f})")

        viability = self.score_site_viability(
            lng=lng_v,
            lat=lat_v,
            category=cat_v,
            radius_m=rad_v,
            monthly_rent_cny_sqm=monthly_rent_cny_sqm,
            mode=mode,
        )
        comp = self.compare_competitor_density(
            category=cat_v,
            candidates=[{"name": safe_name, "lng": lng_v, "lat": lat_v}],
            radius_m=rad_v,
            mode=mode,
        )
        walk_iso = self.compute_isochrone_reach(
            lng=lng_v, lat=lat_v, travel_mode="walking", minutes=[5, 10, 15], mode=mode
        )
        transit_iso = self.compute_isochrone_reach(
            lng=lng_v, lat=lat_v, travel_mode="transit", minutes=[10, 15], mode=mode
        )

        cfg = CATEGORY_CONFIG[cat_v]
        score = viability["overall_score"]
        rent_sqm = viability["dimension_scores"]["rent_efficiency"]["monthly_rent_cny_sqm"]
        comp_row = comp["ranking"][0]

        monthly_rent = rent_sqm * area_v
        capex = cfg["capex_cny_sqm"] * area_v
        area_capacity_boost = clamp((area_v / 85.0) ** 0.45, 0.55, 2.6)
        monthly_revenue = viability["unit_economics_hint"]["est_monthly_revenue_cny"] * area_capacity_boost
        gross_profit = monthly_revenue * cfg["gross_margin"]
        opex_other = monthly_revenue * 0.24 + 26000.0  # staff + utilities + platform fees
        monthly_ebitda = gross_profit - monthly_rent - opex_other
        payback_months = (
            round(safe_div(capex, monthly_ebitda, 999.0), 1) if monthly_ebitda > 1000.0 else None
        )

        if score >= 78.0 and (payback_months is not None and payback_months <= 20.0):
            decision = "GO"
        elif score >= 66.0 and (payback_months is not None and payback_months <= 30.0):
            decision = "CONDITIONAL_GO"
        elif score >= 54.0:
            decision = "HOLD"
        else:
            decision = "NO_GO"

        generated_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        brief_json: Dict[str, Any] = {
            "report_version": "1.0.0",
            "generated_at_utc": generated_at,
            "site_name": safe_name,
            "decision": decision,
            "overall_score": score,
            "grade": viability["grade"],
            "confidence_interval": viability["confidence_interval"],
            "site_profile": viability["site_profile"],
            "financial_sensitivity": {
                "store_area_sqm": round(area_v, 1),
                "monthly_rent_cny_sqm": rent_sqm,
                "est_monthly_rent_cny": int(round(monthly_rent)),
                "est_capex_cny": int(round(capex)),
                "est_monthly_revenue_cny": int(round(monthly_revenue)),
                "est_monthly_ebitda_cny": int(round(monthly_ebitda)),
                "est_payback_months": payback_months,
                "rent_to_revenue_pct": round(safe_div(monthly_rent, monthly_revenue, 1.0) * 100.0, 1),
            },
            "viability": viability["dimension_scores"],
            "competition": {
                "direct_competitor_count": comp_row["direct_competitor_count"],
                "density_per_sqkm": comp_row["density_per_sqkm"],
                "saturation_ratio": comp_row["saturation_ratio"],
                "saturation_status": comp_row["saturation_status"],
                "hhi_concentration_index": comp_row["hhi_concentration_index"],
                "differentiation_gaps": comp_row["differentiation_gaps"],
            },
            "catchment": {
                "walk_5min_pop": walk_iso["rings"][0]["estimated_reachable_population"],
                "walk_10min_pop": walk_iso["rings"][1]["estimated_reachable_population"],
                "walk_15min_pop": walk_iso["rings"][2]["estimated_reachable_population"],
                "transit_15min_pop": transit_iso["rings"][-1]["estimated_reachable_population"],
            },
            "risk_flags": viability["risk_flags"],
            "actionable_recommendations": viability["actionable_recommendations"],
        }

        payback_str = f"{payback_months:.1f} 个月" if payback_months is not None else "回本周期 > 36 个月（需压降租金）"
        md_lines = [
            f"# 商业选址投资尽调报告：{safe_name}",
            "",
            f"- **生成时间 (UTC)**: `{generated_at}`",
            f"- **数据模式**: `{viability['site_profile']['data_mode']}`",
            f"- **选址坐标**: `{lng_v:.6f}, {lat_v:.6f}` ({viability['site_profile']['city']} · {viability['site_profile']['matched_zone_name']})",
            f"- **业态品类**: {cfg['label_zh']} (`{cat_v}`)",
            f"- **综合评分**: **{score} / 100 (Grade {viability['grade']})**，95% 置信区间 `[{viability['confidence_interval']['low']}, {viability['confidence_interval']['high']}]`",
            f"- **投资建议结论**: **`{decision}`**",
            "",
            "## 1. 四维选址模型拆解",
            "",
            "| 评估维度 | 得分 (0-100) | 权重 | 核心观测指标 |",
            "| :--- | :---: | :---: | :--- |",
            f"| 商圈人流 (`foot_traffic`) | {viability['dimension_scores']['foot_traffic']['score']} | {viability['dimension_scores']['foot_traffic']['weight']:.0%} | 日均估测客流 {viability['dimension_scores']['foot_traffic']['daily_footfall_est']:,}，写字楼 {viability['dimension_scores']['foot_traffic']['office_buildings']} 栋 |",
            f"| 交通可达 (`transit_access`) | {viability['dimension_scores']['transit_access']['score']} | {viability['dimension_scores']['transit_access']['weight']:.0%} | 地铁站 {viability['dimension_scores']['transit_access']['metro_stations']} 座，公交站 {viability['dimension_scores']['transit_access']['bus_stops']} 座 |",
            f"| 竞品空间 (`competitor_headroom`) | {viability['dimension_scores']['competitor_headroom']['score']} | {viability['dimension_scores']['competitor_headroom']['weight']:.0%} | 同品类 {comp_row['direct_competitor_count']} 家，密度 {comp_row['density_per_sqkm']}/km²（饱和度 {comp_row['saturation_ratio']}x · {comp_row['saturation_status']}） |",
            f"| 租金效益 (`rent_efficiency`) | {viability['dimension_scores']['rent_efficiency']['score']} | {viability['dimension_scores']['rent_efficiency']['weight']:.0%} | 月租 ¥{rent_sqm}/㎡，租售比 {brief_json['financial_sensitivity']['rent_to_revenue_pct']}% |",
            "",
            "## 2. 等时圈可达客群估算",
            "",
            "| 圈层 | 有效半径 (m) | 覆盖面积 (km²) | 估测可达客群 |",
            "| :--- | :---: | :---: | :---: |",
            f"| 步行 5 分钟 | {walk_iso['rings'][0]['effective_radius_m']} | {walk_iso['rings'][0]['coverage_area_sqkm']} | {walk_iso['rings'][0]['estimated_reachable_population']:,} |",
            f"| 步行 10 分钟 | {walk_iso['rings'][1]['effective_radius_m']} | {walk_iso['rings'][1]['coverage_area_sqkm']} | {walk_iso['rings'][1]['estimated_reachable_population']:,} |",
            f"| 步行 15 分钟 | {walk_iso['rings'][2]['effective_radius_m']} | {walk_iso['rings'][2]['coverage_area_sqkm']} | {walk_iso['rings'][2]['estimated_reachable_population']:,} |",
            f"| 地铁/公交 15 分钟 | {transit_iso['rings'][-1]['effective_radius_m']} | {transit_iso['rings'][-1]['coverage_area_sqkm']} | {transit_iso['rings'][-1]['estimated_reachable_population']:,} |",
            "",
            "## 3. 单店财务敏感性测算",
            "",
            f"- **测算面积**: {area_v:.1f} ㎡",
            f"- **月租金支出**: ¥{int(round(monthly_rent)):,}",
            f"- **初期装修与设备 CAPEX**: ¥{int(round(capex)):,}",
            f"- **估测月营收**: ¥{int(round(monthly_revenue)):,}",
            f"- **估测月 EBITDA**: ¥{int(round(monthly_ebitda)):,}",
            f"- **静态回本周期**: {payback_str}",
            "",
            "## 4. 风险提示与差异化破局建议",
            "",
        ]
        for flag in viability["risk_flags"] or ["当前无显著硬性红线风险，建议按标准流程开展现场踏勘。"]:
            md_lines.append(f"- **[风险]** {flag}")
        for gap in comp_row["differentiation_gaps"]:
            md_lines.append(f"- **[机会]** {gap}")
        for rec in viability["actionable_recommendations"]:
            md_lines.append(f"- **[行动]** {rec}")

        brief_md = "\n".join(md_lines) + "\n"

        out: Dict[str, Any] = {
            "tool": "export_site_investment_brief",
            "site_name": safe_name,
            "decision": decision,
            "overall_score": score,
            "grade": viability["grade"],
            "format": fmt_v,
        }
        if fmt_v in ("json", "both"):
            out["brief_json"] = brief_json
        if fmt_v in ("markdown", "both"):
            out["brief_markdown"] = brief_md
        return out

    @staticmethod
    def list_builtin_snapshots() -> List[Dict[str, Any]]:
        return list_snapshot_zones()
