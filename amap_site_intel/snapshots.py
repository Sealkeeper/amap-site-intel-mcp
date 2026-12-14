"""Deterministic Offline Snapshot Mode for flagship Chinese CBDs.

Covers 6 Tier-1 commercial hubs across Guangzhou, Shenzhen, and Shanghai so all unit
tests, CI pipelines, and public GitHub Pages demos run 100% deterministically with zero
API key dependency.
"""

from __future__ import annotations

import hashlib
import math
from typing import Any, Dict, List, Tuple

from .validation import clamp, haversine_km

CATEGORY_CONFIG: Dict[str, Dict[str, Any]] = {
    "specialty_coffee": {
        "label_zh": "精品咖啡 / 现制茶饮",
        "label_en": "Specialty Coffee & Craft Beverage",
        "amap_types": "050500",
        "amap_keywords": "咖啡",
        "saturation_per_sqkm": 18.0,
        "avg_ticket_cny": 28.0,
        "capture_rate": 0.014,
        "gross_margin": 0.68,
        "capex_cny_sqm": 4200.0,
        "differentiation_angles": [
            "Workday 07:30-09:30 express pickup window for office commuters",
            "High-margin specialty beans + light bakery combo (AOV >= CNY 38)",
            "Quiet third-space seating with power outlets for afternoon B2B meetings",
        ],
    },
    "quick_service_food": {
        "label_zh": "品质快餐 / 轻食简餐",
        "label_en": "Quick-Service & Healthy Dining",
        "amap_types": "050300",
        "amap_keywords": "快餐|轻食",
        "saturation_per_sqkm": 32.0,
        "avg_ticket_cny": 36.0,
        "capture_rate": 0.019,
        "gross_margin": 0.58,
        "capex_cny_sqm": 4800.0,
        "differentiation_angles": [
            "11:30-13:30 8-minute corporate lunch turnover & pre-order locker",
            "High-protein fitness bowl SKU targeting evening gym & tech-park crowds",
            "Dual dine-in + 3km delivery kitchen optimization for dinner troughs",
        ],
    },
    "convenience_retail": {
        "label_zh": "24H 便利店 / 社区即时零售",
        "label_en": "24H Convenience & Instant Retail",
        "amap_types": "060200",
        "amap_keywords": "便利店",
        "saturation_per_sqkm": 16.0,
        "avg_ticket_cny": 22.0,
        "capture_rate": 0.026,
        "gross_margin": 0.34,
        "capex_cny_sqm": 3500.0,
        "differentiation_angles": [
            "Fresh-food & ready-to-eat bento island driving 45%+ gross margin",
            "Late-night 22:00-02:00 instant-delivery dark-shelf fulfillment",
            "Metro-exit grab-and-go breakfast bundle for rush-hour commuters",
        ],
    },
    "fitness_wellness": {
        "label_zh": "智能健身 / 普拉提康体",
        "label_en": "Smart Fitness & Pilates Studio",
        "amap_types": "080111",
        "amap_keywords": "健身|普拉提",
        "saturation_per_sqkm": 8.5,
        "avg_ticket_cny": 165.0,
        "capture_rate": 0.0045,
        "gross_margin": 0.72,
        "capex_cny_sqm": 3900.0,
        "differentiation_angles": [
            "Pay-per-session flexible membership eliminating high upfront churn",
            "Lunchtime 45-min express posture & stretching sessions for office workers",
            "Women-focused reformer pilates & recovery zone for weekend retention",
        ],
    },
    "ev_charging": {
        "label_zh": "超充站 / 新能源补能综合体",
        "label_en": "Ultra-Fast EV Charging Hub",
        "amap_types": "011100",
        "amap_keywords": "充电站",
        "saturation_per_sqkm": 6.0,
        "avg_ticket_cny": 44.0,
        "capture_rate": 0.011,
        "gross_margin": 0.42,
        "capex_cny_sqm": 2800.0,
        "differentiation_angles": [
            "480kW liquid-cooled ultra-fast bays capturing ride-hailing lunch turnover",
            "20-minute lounge + self-serve coffee monetization during dwell time",
            "Dynamic off-peak night tariff targeting nearby residential EV fleet",
        ],
    },
    "pharmacy_clinic": {
        "label_zh": "智慧药房 / 轻医美诊所",
        "label_en": "Smart Pharmacy & Wellness Clinic",
        "amap_types": "090601",
        "amap_keywords": "药房|诊所",
        "saturation_per_sqkm": 11.0,
        "avg_ticket_cny": 78.0,
        "capture_rate": 0.009,
        "gross_margin": 0.48,
        "capex_cny_sqm": 4500.0,
        "differentiation_angles": [
            "24-hour O2O instant medicine delivery covering 3km residential clusters",
            "Functional nutrition, sleep-aid & office ergonomics wellness corner",
            "Insurance-friendly rapid tele-consultation + chronic refill subscriptions",
        ],
    },
}

CBD_SNAPSHOTS: Dict[str, Dict[str, Any]] = {
    "gz_tiyuxi": {
        "zone_id": "gz_tiyuxi",
        "city": "广州市",
        "district": "天河区",
        "zone_name": "天河体育西商圈",
        "zone_name_en": "Guangzhou Tianhe Tiyuxi",
        "lng": 113.3215,
        "lat": 23.1317,
        "metro_lines": ["1号线", "3号线", "APM线"],
        "metro_stations_1km": 5,
        "bus_stops_1km": 28,
        "office_buildings_1km": 64,
        "residential_communities_1km": 48,
        "daily_footfall_1km": 168000,
        "working_pop_density_sqkm": 41000,
        "resident_pop_density_sqkm": 29500,
        "benchmark_rent_cny_sqm": 520.0,
        "walk_tortuosity": 1.18,
        "drive_speed_kmh": 21.5,
        "transit_speed_kmh": 27.0,
        "weekday_index": 1.04,
        "weekend_index": 1.18,
        "competitor_counts_1km": {
            "specialty_coffee": 46,
            "quick_service_food": 92,
            "convenience_retail": 42,
            "fitness_wellness": 19,
            "ev_charging": 11,
            "pharmacy_clinic": 26,
        },
        "chain_share": 0.62,
        "avg_poi_rating": 4.42,
    },
    "gz_zhujiang": {
        "zone_id": "gz_zhujiang",
        "city": "广州市",
        "district": "天河区",
        "zone_name": "珠江新城 CBD",
        "zone_name_en": "Guangzhou Zhujiang New Town CBD",
        "lng": 113.3258,
        "lat": 23.1192,
        "metro_lines": ["3号线", "5号线", "APM线"],
        "metro_stations_1km": 6,
        "bus_stops_1km": 24,
        "office_buildings_1km": 88,
        "residential_communities_1km": 36,
        "daily_footfall_1km": 152000,
        "working_pop_density_sqkm": 54000,
        "resident_pop_density_sqkm": 22000,
        "benchmark_rent_cny_sqm": 610.0,
        "walk_tortuosity": 1.15,
        "drive_speed_kmh": 23.0,
        "transit_speed_kmh": 28.5,
        "weekday_index": 1.16,
        "weekend_index": 0.88,
        "competitor_counts_1km": {
            "specialty_coffee": 51,
            "quick_service_food": 78,
            "convenience_retail": 34,
            "fitness_wellness": 24,
            "ev_charging": 14,
            "pharmacy_clinic": 18,
        },
        "chain_share": 0.68,
        "avg_poi_rating": 4.51,
    },
    "sz_kejiyuan": {
        "zone_id": "sz_kejiyuan",
        "city": "深圳市",
        "district": "南山区",
        "zone_name": "南山科技园高新南",
        "zone_name_en": "Shenzhen Nanshan High-Tech Park",
        "lng": 113.9532,
        "lat": 22.5364,
        "metro_lines": ["1号线", "9号线", "13号线"],
        "metro_stations_1km": 4,
        "bus_stops_1km": 31,
        "office_buildings_1km": 96,
        "residential_communities_1km": 29,
        "daily_footfall_1km": 144000,
        "working_pop_density_sqkm": 61000,
        "resident_pop_density_sqkm": 18500,
        "benchmark_rent_cny_sqm": 440.0,
        "walk_tortuosity": 1.22,
        "drive_speed_kmh": 24.5,
        "transit_speed_kmh": 29.0,
        "weekday_index": 1.25,
        "weekend_index": 0.72,
        "competitor_counts_1km": {
            "specialty_coffee": 39,
            "quick_service_food": 84,
            "convenience_retail": 37,
            "fitness_wellness": 16,
            "ev_charging": 22,
            "pharmacy_clinic": 15,
        },
        "chain_share": 0.71,
        "avg_poi_rating": 4.38,
    },
    "sz_futian": {
        "zone_id": "sz_futian",
        "city": "深圳市",
        "district": "福田区",
        "zone_name": "福田 CBD 购物公园",
        "zone_name_en": "Shenzhen Futian CBD CocoPark",
        "lng": 114.0545,
        "lat": 22.5349,
        "metro_lines": ["1号线", "2号线", "3号线", "4号线"],
        "metro_stations_1km": 6,
        "bus_stops_1km": 27,
        "office_buildings_1km": 82,
        "residential_communities_1km": 38,
        "daily_footfall_1km": 161000,
        "working_pop_density_sqkm": 52000,
        "resident_pop_density_sqkm": 24000,
        "benchmark_rent_cny_sqm": 560.0,
        "walk_tortuosity": 1.14,
        "drive_speed_kmh": 22.0,
        "transit_speed_kmh": 30.0,
        "weekday_index": 1.12,
        "weekend_index": 1.09,
        "competitor_counts_1km": {
            "specialty_coffee": 44,
            "quick_service_food": 76,
            "convenience_retail": 36,
            "fitness_wellness": 21,
            "ev_charging": 18,
            "pharmacy_clinic": 21,
        },
        "chain_share": 0.66,
        "avg_poi_rating": 4.49,
    },
    "sh_jingan": {
        "zone_id": "sh_jingan",
        "city": "上海市",
        "district": "静安区",
        "zone_name": "静安寺核心商圈",
        "zone_name_en": "Shanghai Jing'an Temple Core",
        "lng": 121.4459,
        "lat": 31.2236,
        "metro_lines": ["2号线", "7号线", "14号线"],
        "metro_stations_1km": 5,
        "bus_stops_1km": 30,
        "office_buildings_1km": 74,
        "residential_communities_1km": 54,
        "daily_footfall_1km": 176000,
        "working_pop_density_sqkm": 48000,
        "resident_pop_density_sqkm": 34000,
        "benchmark_rent_cny_sqm": 740.0,
        "walk_tortuosity": 1.16,
        "drive_speed_kmh": 19.5,
        "transit_speed_kmh": 28.0,
        "weekday_index": 1.09,
        "weekend_index": 1.21,
        "competitor_counts_1km": {
            "specialty_coffee": 68,
            "quick_service_food": 89,
            "convenience_retail": 45,
            "fitness_wellness": 27,
            "ev_charging": 9,
            "pharmacy_clinic": 24,
        },
        "chain_share": 0.54,
        "avg_poi_rating": 4.61,
    },
    "sh_lujiazui": {
        "zone_id": "sh_lujiazui",
        "city": "上海市",
        "district": "浦东新区",
        "zone_name": "陆家嘴金融城",
        "zone_name_en": "Shanghai Lujiazui Financial Hub",
        "lng": 121.4998,
        "lat": 31.2397,
        "metro_lines": ["2号线", "14号线"],
        "metro_stations_1km": 4,
        "bus_stops_1km": 22,
        "office_buildings_1km": 94,
        "residential_communities_1km": 26,
        "daily_footfall_1km": 164000,
        "working_pop_density_sqkm": 64000,
        "resident_pop_density_sqkm": 17500,
        "benchmark_rent_cny_sqm": 780.0,
        "walk_tortuosity": 1.24,
        "drive_speed_kmh": 20.5,
        "transit_speed_kmh": 29.5,
        "weekday_index": 1.22,
        "weekend_index": 0.94,
        "competitor_counts_1km": {
            "specialty_coffee": 59,
            "quick_service_food": 74,
            "convenience_retail": 31,
            "fitness_wellness": 22,
            "ev_charging": 12,
            "pharmacy_clinic": 16,
        },
        "chain_share": 0.72,
        "avg_poi_rating": 4.55,
    },
}


def list_snapshot_zones() -> List[Dict[str, Any]]:
    """Return metadata for all 6 built-in flagship CBD snapshots."""
    return [
        {
            "zone_id": z["zone_id"],
            "city": z["city"],
            "district": z["district"],
            "zone_name": z["zone_name"],
            "zone_name_en": z["zone_name_en"],
            "lng": z["lng"],
            "lat": z["lat"],
            "benchmark_rent_cny_sqm": z["benchmark_rent_cny_sqm"],
            "daily_footfall_1km": z["daily_footfall_1km"],
        }
        for z in CBD_SNAPSHOTS.values()
    ]


def _coord_jitter(lng: float, lat: float, salt: str) -> float:
    """Deterministic repeatable micro-variation in [-0.08, +0.08] from coordinates."""
    token = f"{lng:.5f}:{lat:.5f}:{salt}".encode("utf-8")
    digest = hashlib.sha256(token).digest()
    unit = int.from_bytes(digest[:4], "big") / float(0xFFFFFFFF)
    return (unit * 2.0 - 1.0) * 0.08


def resolve_offline_observation(
    lng: float,
    lat: float,
    category: str,
    radius_m: int,
) -> Dict[str, Any]:
    """Build a deterministic offline spatial observation for any legal China coordinate."""
    nearest_zone: Dict[str, Any] = next(iter(CBD_SNAPSHOTS.values()))
    nearest_dist = float("inf")
    for zone in CBD_SNAPSHOTS.values():
        d = haversine_km(lng, lat, zone["lng"], zone["lat"])
        if d < nearest_dist:
            nearest_dist = d
            nearest_zone = zone

    # Smooth spatial decay away from CBD centroid; beyond 15km falls back to Tier-2 urban baseline
    decay = math.exp(-nearest_dist / 4.5)
    urban_floor = 0.42
    intensity = urban_floor + (1.0 - urban_floor) * decay

    area_scale = (radius_m / 1000.0) ** 1.72
    jitter = _coord_jitter(lng, lat, category)
    micro_factor = 1.0 + jitter

    base_comp = nearest_zone["competitor_counts_1km"][category]
    competitor_count = max(1, int(round(base_comp * intensity * area_scale * micro_factor)))

    metro_stations = max(
        0,
        int(round(nearest_zone["metro_stations_1km"] * intensity * (radius_m / 1000.0) ** 1.15)),
    )
    bus_stops = max(
        2,
        int(round(nearest_zone["bus_stops_1km"] * intensity * (radius_m / 1000.0) ** 1.35)),
    )
    office_buildings = max(
        2,
        int(round(nearest_zone["office_buildings_1km"] * intensity * area_scale)),
    )
    residential_communities = max(
        3,
        int(round(nearest_zone["residential_communities_1km"] * (0.55 + 0.45 * decay) * area_scale)),
    )
    daily_footfall = int(round(nearest_zone["daily_footfall_1km"] * intensity * (radius_m / 1000.0) ** 1.45 * (1.0 + jitter * 0.5)))

    benchmark_rent = round(
        nearest_zone["benchmark_rent_cny_sqm"] * (0.45 + 0.55 * decay) * (1.0 + jitter * 0.35),
        1,
    )

    is_exact_hub = nearest_dist <= 3.5
    city_label = nearest_zone["city"] if nearest_dist <= 35.0 else "中国城市综合样本区"
    district_label = nearest_zone["district"] if nearest_dist <= 15.0 else "外围拓展商圈"
    matched_name = (
        nearest_zone["zone_name"]
        if is_exact_hub
        else f"{nearest_zone['zone_name']}参照模型({nearest_dist:.1f}km衰减)"
    )

    return {
        "data_mode": "offline_snapshot",
        "matched_zone_id": nearest_zone["zone_id"],
        "matched_zone_name": matched_name,
        "city": city_label,
        "district": district_label,
        "formatted_address": f"{city_label}{district_label} ({lng:.4f}, {lat:.4f})",
        "snapshot_match_distance_km": round(nearest_dist, 3),
        "is_flagship_hub": is_exact_hub,
        "competitor_count": competitor_count,
        "metro_stations": metro_stations,
        "bus_stops": bus_stops,
        "office_buildings": office_buildings,
        "residential_communities": residential_communities,
        "daily_footfall": max(3000, daily_footfall),
        "working_pop_density_sqkm": int(round(nearest_zone["working_pop_density_sqkm"] * intensity)),
        "resident_pop_density_sqkm": int(round(nearest_zone["resident_pop_density_sqkm"] * (0.55 + 0.45 * decay))),
        "benchmark_rent_cny_sqm": benchmark_rent,
        "walk_tortuosity": nearest_zone["walk_tortuosity"],
        "drive_speed_kmh": nearest_zone["drive_speed_kmh"],
        "transit_speed_kmh": nearest_zone["transit_speed_kmh"],
        "weekday_index": nearest_zone["weekday_index"],
        "weekend_index": nearest_zone["weekend_index"],
        "chain_share": round(clamp(nearest_zone["chain_share"] * (0.85 + 0.15 * decay), 0.25, 0.85), 3),
        "avg_poi_rating": round(clamp(nearest_zone["avg_poi_rating"] - (0.0 if is_exact_hub else 0.12), 3.6, 4.9), 2),
        "metro_lines": nearest_zone["metro_lines"] if is_exact_hub else [],
    }
