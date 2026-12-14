"""Protocol tests for Stdio JSON-RPC 2.0 MCP Server (both newline and Content-Length framing)."""

import io
import json
import subprocess
import sys
import unittest

from amap_site_intel.amap_client import AmapLiveClient
from amap_site_intel.engine import SiteIntelligenceEngine
from amap_site_intel.mcp_server import MCPServer


class TestMCPStdioServer(unittest.TestCase):
    def setUp(self) -> None:
        self.server = MCPServer(engine=SiteIntelligenceEngine(live_client=AmapLiveClient(api_key="")))

    def test_initialize_tools_list_and_resources(self) -> None:
        init_res = self.server.handle_request({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
        self.assertIsNotNone(init_res)
        self.assertEqual(init_res["result"]["serverInfo"]["name"], "amap-site-intel-mcp")

        # Notification must produce no response
        notif_res = self.server.handle_request({"jsonrpc": "2.0", "method": "notifications/initialized"})
        self.assertIsNone(notif_res)

        tools_res = self.server.handle_request({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        tool_names = [t["name"] for t in tools_res["result"]["tools"]]
        self.assertEqual(
            tool_names,
            [
                "score_site_viability",
                "compare_competitor_density",
                "compute_isochrone_reach",
                "export_site_investment_brief",
            ],
        )

        res_read = self.server.handle_request(
            {"jsonrpc": "2.0", "id": 3, "method": "resources/read", "params": {"uri": "amap://snapshots/cbd-catalog"}}
        )
        zones = json.loads(res_read["result"]["contents"][0]["text"])
        self.assertEqual(len(zones), 6)

    def test_tool_call_success_and_validation_error_handling(self) -> None:
        ok_resp = self.server.handle_request(
            {
                "jsonrpc": "2.0",
                "id": 10,
                "method": "tools/call",
                "params": {
                    "name": "score_site_viability",
                    "arguments": {"lng": 113.3215, "lat": 23.1317, "category": "specialty_coffee"},
                },
            }
        )
        self.assertFalse(ok_resp["result"]["isError"])
        self.assertIn("overall_score", ok_resp["result"]["structuredContent"])

        err_resp = self.server.handle_request(
            {
                "jsonrpc": "2.0",
                "id": 11,
                "method": "tools/call",
                "params": {
                    "name": "score_site_viability",
                    "arguments": {"lng": 200.0, "lat": 23.1317, "category": "specialty_coffee"},
                },
            }
        )
        self.assertTrue(err_resp["result"]["isError"])
        self.assertIn("out of legal China bounds", err_resp["result"]["structuredContent"]["error"])

    def test_stdio_newline_and_content_length_framing(self) -> None:
        req1 = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "ping"}).encode("utf-8") + b"\n"
        body2 = json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {
                    "name": "compute_isochrone_reach",
                    "arguments": {"lng": 121.4459, "lat": 31.2236, "travel_mode": "transit"},
                },
            }
        ).encode("utf-8")
        req2 = f"Content-Length: {len(body2)}\r\n\r\n".encode("ascii") + body2
        invalid_json = b"{bad json\n"

        in_buf = io.BytesIO(req1 + req2 + invalid_json)
        out_buf = io.BytesIO()
        self.server.serve_stdio(in_stream=in_buf, out_stream=out_buf)

        raw = out_buf.getvalue().decode("utf-8")
        self.assertIn('"status":"ok"', raw)
        self.assertIn("Content-Length:", raw)
        self.assertIn('"catchment_efficiency_index"', raw)
        self.assertIn("-32700", raw)

    def test_subprocess_stdio_roundtrip(self) -> None:
        requests = "\n".join(
            [
                json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}),
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": 2,
                        "method": "tools/call",
                        "params": {
                            "name": "export_site_investment_brief",
                            "arguments": {
                                "lng": 114.0545,
                                "lat": 22.5349,
                                "category": "ev_charging",
                                "site_name": "福田CBD超充站",
                                "format": "json",
                            },
                        },
                    }
                ),
            ]
        ) + "\n"

        proc = subprocess.run(
            [sys.executable, "-m", "amap_site_intel"],
            input=requests,
            capture_output=True,
            text=True,
            timeout=15,
            check=True,
        )
        lines = [line for line in proc.stdout.strip().splitlines() if line.strip()]
        self.assertEqual(len(lines), 2)
        resp2 = json.loads(lines[1])
        self.assertFalse(resp2["result"]["isError"])
        self.assertEqual(resp2["result"]["structuredContent"]["site_name"], "福田CBD超充站")

    def test_unknown_method_and_invalid_jsonrpc_version(self) -> None:
        r1 = self.server.handle_request({"jsonrpc": "1.0", "id": 1, "method": "ping"})
        self.assertEqual(r1["error"]["code"], -32600)
        r2 = self.server.handle_request({"jsonrpc": "2.0", "id": 2, "method": "nonexistent/method"})
        self.assertEqual(r2["error"]["code"], -32601)


if __name__ == "__main__":
    unittest.main()
