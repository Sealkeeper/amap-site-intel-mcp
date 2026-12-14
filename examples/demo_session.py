"""Quick CLI demo exercising all 4 Amap Site Intelligence MCP tools."""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from amap_site_intel import SiteIntelligenceEngine


def main() -> None:
    engine = SiteIntelligenceEngine()
    print("=== 1. score_site_viability (广州天河体育西 · 精品咖啡) ===")
    viability = engine.score_site_viability(113.3215, 23.1317, "specialty_coffee")
    print(json.dumps(viability, ensure_ascii=False, indent=2))

    print("\n=== 2. compare_competitor_density (广深沪三城商圈横向对比) ===")
    comp = engine.compare_competitor_density(
        category="specialty_coffee",
        candidates=[
            {"name": "广州天河体育西", "lng": 113.3215, "lat": 23.1317},
            {"name": "深圳南山科技园", "lng": 113.9532, "lat": 22.5364},
            {"name": "上海静安寺", "lng": 121.4459, "lat": 31.2236},
        ],
    )
    print(comp["comparative_summary"])

    print("\n=== 3. compute_isochrone_reach (深圳福田 CBD · 5/10/15 分钟步行等时圈) ===")
    iso = engine.compute_isochrone_reach(114.0545, 22.5349, travel_mode="walking", minutes=[5, 10, 15])
    for ring in iso["rings"]:
        print(
            f"  {ring['minutes']} min -> radius {ring['effective_radius_m']}m, "
            f"area {ring['coverage_area_sqkm']} km2, pop {ring['estimated_reachable_population']:,}"
        )

    print("\n=== 4. export_site_investment_brief (Markdown 预览) ===")
    brief = engine.export_site_investment_brief(
        lng=113.9532,
        lat=22.5364,
        category="specialty_coffee",
        site_name="深圳南山科技园高新南旗舰店",
        store_area_sqm=65.0,
        format="markdown",
    )
    print(brief["brief_markdown"])


if __name__ == "__main__":
    main()
