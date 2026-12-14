"""Zero-dependency Stdio JSON-RPC 2.0 MCP Server for Amap Site Intelligence.

Supports both newline-delimited JSON-RPC framing (standard MCP stdio transport) and
Content-Length LSP-style framing automatically.
"""

from __future__ import annotations

import json
import sys
from typing import Any, BinaryIO, Dict, List, Optional, Tuple

from . import __version__
from .amap_client import AmapAPIError
from .engine import SiteIntelligenceEngine
from .validation import (
    VALID_CATEGORIES,
    VALID_DATA_MODES,
    VALID_EXPORT_FORMATS,
    VALID_TIME_OF_DAY,
    VALID_TRAVEL_MODES,
    ValidationError,
)

MCP_PROTOCOL_VERSION = "2024-11-05"

TOOL_DEFINITIONS: List[Dict[str, Any]] = [
    {
        "name": "score_site_viability",
        "description": (
            "Multi-dimensional B2B commercial site viability scoring (foot traffic, transit access, "
            "competitor headroom, rent efficiency) with 95% confidence interval and unit-economics hints. "
            "Supports Amap Live API (when AMAP_API_KEY is set) and Deterministic Offline Snapshot Mode."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "lng": {"type": "number", "minimum": 73.0, "maximum": 135.5, "description": "China longitude (GCJ-02/WGS-84)."},
                "lat": {"type": "number", "minimum": 3.0, "maximum": 54.0, "description": "China latitude (GCJ-02/WGS-84)."},
                "category": {"type": "string", "enum": list(VALID_CATEGORIES), "description": "Retail/F&B/EV business category."},
                "radius_m": {"type": "integer", "minimum": 200, "maximum": 5000, "default": 1000},
                "monthly_rent_cny_sqm": {"type": "number", "minimum": 20.0, "maximum": 20000.0},
                "weights": {
                    "type": "object",
                    "description": "Optional non-negative weights for foot_traffic, transit_access, competitor_headroom, rent_efficiency.",
                },
                "mode": {"type": "string", "enum": list(VALID_DATA_MODES), "default": "auto"},
            },
            "required": ["lng", "lat", "category"],
        },
    },
    {
        "name": "compare_competitor_density",
        "description": (
            "Compare same-category competitor density, saturation threshold, HHI concentration index, "
            "brand tier breakdown, and differentiation opportunity gaps across 1 to 6 candidate sites."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "category": {"type": "string", "enum": list(VALID_CATEGORIES)},
                "candidates": {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": 6,
                    "items": {
                        "type": "object",
                        "properties": {
                            "name": {"type": "string"},
                            "lng": {"type": "number", "minimum": 73.0, "maximum": 135.5},
                            "lat": {"type": "number", "minimum": 3.0, "maximum": 54.0},
                        },
                        "required": ["lng", "lat"],
                    },
                },
                "lng": {"type": "number", "minimum": 73.0, "maximum": 135.5},
                "lat": {"type": "number", "minimum": 3.0, "maximum": 54.0},
                "radius_m": {"type": "integer", "minimum": 200, "maximum": 5000, "default": 1000},
                "mode": {"type": "string", "enum": list(VALID_DATA_MODES), "default": "auto"},
            },
            "required": ["category"],
        },
    },
    {
        "name": "compute_isochrone_reach",
        "description": (
            "Compute 5/10/15-minute walking, driving, or transit isochrone reachability rings, "
            "effective catchment polygons, and working/residential reachable population estimates."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "lng": {"type": "number", "minimum": 73.0, "maximum": 135.5},
                "lat": {"type": "number", "minimum": 3.0, "maximum": 54.0},
                "travel_mode": {"type": "string", "enum": list(VALID_TRAVEL_MODES), "default": "walking"},
                "minutes": {
                    "type": "array",
                    "items": {"type": "integer", "minimum": 1, "maximum": 60},
                    "default": [5, 10, 15],
                },
                "time_of_day": {"type": "string", "enum": list(VALID_TIME_OF_DAY), "default": "weekday_peak"},
                "mode": {"type": "string", "enum": list(VALID_DATA_MODES), "default": "auto"},
            },
            "required": ["lng", "lat"],
        },
    },
    {
        "name": "export_site_investment_brief",
        "description": (
            "Generate an executive B2B commercial site investment due-diligence brief in JSON and/or Markdown "
            "combining 4D viability scoring, competitor saturation, isochrone reach, and financial payback sensitivity."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "lng": {"type": "number", "minimum": 73.0, "maximum": 135.5},
                "lat": {"type": "number", "minimum": 3.0, "maximum": 54.0},
                "category": {"type": "string", "enum": list(VALID_CATEGORIES)},
                "site_name": {"type": "string"},
                "radius_m": {"type": "integer", "minimum": 200, "maximum": 5000, "default": 1000},
                "monthly_rent_cny_sqm": {"type": "number", "minimum": 20.0, "maximum": 20000.0},
                "store_area_sqm": {"type": "number", "minimum": 10.0, "maximum": 10000.0, "default": 85.0},
                "format": {"type": "string", "enum": list(VALID_EXPORT_FORMATS), "default": "both"},
                "mode": {"type": "string", "enum": list(VALID_DATA_MODES), "default": "auto"},
            },
            "required": ["lng", "lat", "category"],
        },
    },
]

RESOURCE_DEFINITIONS: List[Dict[str, Any]] = [
    {
        "uri": "amap://snapshots/cbd-catalog",
        "name": "Built-in Flagship CBD Snapshots (Guangzhou / Shenzhen / Shanghai)",
        "description": "Deterministic offline commercial district snapshot metadata for zero-key operation.",
        "mimeType": "application/json",
    }
]


class MCPServer:
    """Stdio JSON-RPC 2.0 MCP Server exposing Amap Site Intelligence tools."""

    def __init__(self, engine: Optional[SiteIntelligenceEngine] = None) -> None:
        self.engine = engine or SiteIntelligenceEngine()

    @staticmethod
    def _ok(req_id: Any, result: Dict[str, Any]) -> Dict[str, Any]:
        return {"jsonrpc": "2.0", "id": req_id, "result": result}

    @staticmethod
    def _err(req_id: Any, code: int, message: str, data: Optional[Any] = None) -> Dict[str, Any]:
        err_obj: Dict[str, Any] = {"code": code, "message": message}
        if data is not None:
            err_obj["data"] = data
        return {"jsonrpc": "2.0", "id": req_id, "error": err_obj}

    def handle_request(self, request: Any) -> Optional[Dict[str, Any]]:
        """Process a single parsed JSON-RPC 2.0 request object; return None for notifications."""
        if not isinstance(request, dict):
            return self._err(None, -32600, "Invalid Request: payload must be a JSON object.")

        if request.get("jsonrpc") != "2.0":
            return self._err(request.get("id"), -32600, "Invalid Request: jsonrpc must be '2.0'.")

        method = request.get("method")
        if not isinstance(method, str) or not method:
            return self._err(request.get("id"), -32600, "Invalid Request: missing method string.")

        is_notification = "id" not in request
        req_id = request.get("id")
        params = request.get("params")
        if params is None:
            params = {}
        if not isinstance(params, dict):
            if is_notification:
                return None
            return self._err(req_id, -32602, "Invalid params: expected JSON object.")

        if method == "notifications/initialized":
            return None

        if method == "initialize":
            return self._ok(
                req_id,
                {
                    "protocolVersion": MCP_PROTOCOL_VERSION,
                    "capabilities": {"tools": {"listChanged": False}, "resources": {"listChanged": False}},
                    "serverInfo": {
                        "name": "amap-site-intel-mcp",
                        "version": __version__,
                    },
                },
            )

        if method == "ping":
            return self._ok(req_id, {"status": "ok", "live_api_configured": self.engine.live_client.is_configured})

        if method == "tools/list":
            return self._ok(req_id, {"tools": TOOL_DEFINITIONS})

        if method == "resources/list":
            return self._ok(req_id, {"resources": RESOURCE_DEFINITIONS})

        if method == "resources/read":
            uri = params.get("uri")
            if uri == "amap://snapshots/cbd-catalog":
                catalog_json = json.dumps(self.engine.list_builtin_snapshots(), ensure_ascii=False, indent=2)
                return self._ok(
                    req_id,
                    {
                        "contents": [
                            {
                                "uri": uri,
                                "mimeType": "application/json",
                                "text": catalog_json,
                            }
                        ]
                    },
                )
            return self._err(req_id, -32602, f"Unknown resource URI: {uri!r}")

        if method == "tools/call":
            return self._handle_tool_call(req_id, params)

        if is_notification:
            return None
        return self._err(req_id, -32601, f"Method not found: {method}")

    def _handle_tool_call(self, req_id: Any, params: Dict[str, Any]) -> Dict[str, Any]:
        tool_name = params.get("name")
        arguments = params.get("arguments") or {}
        if not isinstance(tool_name, str):
            return self._err(req_id, -32602, "Invalid params: 'name' must be a string.")
        if not isinstance(arguments, dict):
            return self._err(req_id, -32602, "Invalid params: 'arguments' must be an object.")

        dispatch = {
            "score_site_viability": self._call_score_site_viability,
            "compare_competitor_density": self._call_compare_competitor_density,
            "compute_isochrone_reach": self._call_compute_isochrone_reach,
            "export_site_investment_brief": self._call_export_site_investment_brief,
        }
        handler = dispatch.get(tool_name)
        if handler is None:
            return self._err(req_id, -32602, f"Unknown tool: {tool_name}")

        try:
            payload = handler(arguments)
            return self._ok(
                req_id,
                {
                    "content": [
                        {
                            "type": "text",
                            "text": json.dumps(payload, ensure_ascii=False, indent=2),
                        }
                    ],
                    "structuredContent": payload,
                    "isError": False,
                },
            )
        except (ValidationError, AmapAPIError) as exc:
            err_payload = {"error": str(exc), "tool": tool_name}
            return self._ok(
                req_id,
                {
                    "content": [
                        {
                            "type": "text",
                            "text": json.dumps(err_payload, ensure_ascii=False),
                        }
                    ],
                    "structuredContent": err_payload,
                    "isError": True,
                },
            )
        except Exception as exc:  # pragma: no cover - defensive fallback
            return self._err(req_id, -32603, f"Internal error while executing {tool_name}: {exc}")

    def _call_score_site_viability(self, args: Dict[str, Any]) -> Dict[str, Any]:
        if "lng" not in args or "lat" not in args or "category" not in args:
            raise ValidationError("Missing required arguments: lng, lat, category.")
        return self.engine.score_site_viability(
            lng=args["lng"],
            lat=args["lat"],
            category=args["category"],
            radius_m=args.get("radius_m", 1000),
            monthly_rent_cny_sqm=args.get("monthly_rent_cny_sqm"),
            weights=args.get("weights"),
            mode=args.get("mode", "auto"),
        )

    def _call_compare_competitor_density(self, args: Dict[str, Any]) -> Dict[str, Any]:
        if "category" not in args:
            raise ValidationError("Missing required argument: category.")
        return self.engine.compare_competitor_density(
            category=args["category"],
            candidates=args.get("candidates"),
            lng=args.get("lng"),
            lat=args.get("lat"),
            radius_m=args.get("radius_m", 1000),
            mode=args.get("mode", "auto"),
        )

    def _call_compute_isochrone_reach(self, args: Dict[str, Any]) -> Dict[str, Any]:
        if "lng" not in args or "lat" not in args:
            raise ValidationError("Missing required arguments: lng, lat.")
        return self.engine.compute_isochrone_reach(
            lng=args["lng"],
            lat=args["lat"],
            travel_mode=args.get("travel_mode", "walking"),
            minutes=args.get("minutes"),
            time_of_day=args.get("time_of_day", "weekday_peak"),
            mode=args.get("mode", "auto"),
        )

    def _call_export_site_investment_brief(self, args: Dict[str, Any]) -> Dict[str, Any]:
        if "lng" not in args or "lat" not in args or "category" not in args:
            raise ValidationError("Missing required arguments: lng, lat, category.")
        return self.engine.export_site_investment_brief(
            lng=args["lng"],
            lat=args["lat"],
            category=args["category"],
            site_name=args.get("site_name"),
            radius_m=args.get("radius_m", 1000),
            monthly_rent_cny_sqm=args.get("monthly_rent_cny_sqm"),
            store_area_sqm=args.get("store_area_sqm", 85.0),
            format=args.get("format", "both"),
            mode=args.get("mode", "auto"),
        )

    @staticmethod
    def _read_message(stream: BinaryIO) -> Tuple[Optional[str], str]:
        """Read next JSON-RPC payload supporting both newline-JSON and Content-Length framing."""
        while True:
            line = stream.readline()
            if not line:
                return None, "newline"
            stripped = line.strip()
            if not stripped:
                continue

            lower = stripped.lower()
            if lower.startswith(b"content-length:"):
                try:
                    length = int(stripped.split(b":", 1)[1].strip())
                except ValueError:
                    return "", "content-length"
                # Drain remaining headers until blank line
                while True:
                    hdr = stream.readline()
                    if not hdr or hdr in (b"\r\n", b"\n"):
                        break
                body = stream.read(length)
                return body.decode("utf-8", errors="replace"), "content-length"

            return stripped.decode("utf-8", errors="replace"), "newline"

    @staticmethod
    def _write_message(stream: BinaryIO, payload: Dict[str, Any], framing: str) -> None:
        raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        if framing == "content-length":
            header = f"Content-Length: {len(raw)}\r\n\r\n".encode("ascii")
            stream.write(header + raw)
        else:
            stream.write(raw + b"\n")
        stream.flush()

    def serve_stdio(
        self,
        in_stream: Optional[BinaryIO] = None,
        out_stream: Optional[BinaryIO] = None,
    ) -> None:
        """Run the blocking Stdio JSON-RPC 2.0 event loop until EOF."""
        reader = in_stream or sys.stdin.buffer
        writer = out_stream or sys.stdout.buffer

        while True:
            raw_msg, framing = self._read_message(reader)
            if raw_msg is None:
                break
            try:
                parsed = json.loads(raw_msg)
            except json.JSONDecodeError as exc:
                self._write_message(writer, self._err(None, -32700, f"Parse error: {exc}"), framing)
                continue

            response = self.handle_request(parsed)
            if response is not None:
                self._write_message(writer, response, framing)


def main() -> None:
    """CLI entry point for `amap-site-intel-mcp`."""
    if len(sys.argv) > 1 and sys.argv[1] in ("--version", "-V"):
        print(f"amap-site-intel-mcp {__version__}")
        return
    if len(sys.argv) > 1 and sys.argv[1] in ("--help", "-h"):
        print(
            "amap-site-intel-mcp: Stdio JSON-RPC 2.0 MCP Server for Amap Spatial Site Selection.\n"
            "Usage:\n"
            "  python -m amap_site_intel              Start MCP stdio server\n"
            "  AMAP_API_KEY=<key> amap-site-intel-mcp Enable live Amap Web Service API v3/v5\n"
        )
        return
    server = MCPServer()
    server.serve_stdio()


if __name__ == "__main__":
    main()
