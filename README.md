# Amap Site Intel MCP (`Sealkeeper/amap-site-intel-mcp`)

[![Python 3.10-3.12 CI](https://github.com/Sealkeeper/amap-site-intel-mcp/actions/workflows/ci.yml/badge.svg)](https://github.com/Sealkeeper/amap-site-intel-mcp/actions/workflows/ci.yml)
[![Tests: 23/23 Passing](https://img.shields.io/badge/Tests-23%2F23%20Passing-10b981)](https://github.com/Sealkeeper/amap-site-intel-mcp/actions/workflows/ci.yml)
[![Live Sandbox](https://img.shields.io/badge/Live_Sandbox-GitHub_Pages-06b6d4)](https://sealkeeper.github.io/amap-site-intel-mcp/)
[![HD Demo Video](https://img.shields.io/badge/Demo_Video-720p_%E4%B8%AD%E6%96%87%E9%85%8D%E9%9F%B3-f59e0b)](https://sealkeeper.github.io/amap-site-intel-mcp/demo.html)
[![Dependencies: Zero](https://img.shields.io/badge/Dependencies-Zero_(Pure_Stdlib)-3776ab)](#architecture--双模式架构)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

> **高德空间智能商业选址 MCP Server 与交互式商圈尽调沙盘（纯 Python 3 标准库零依赖 · 高德 Web API v3/v5 Live + 广深沪 6 大商圈离线快照双模式 · 4 大空间智能 MCP 工具）。**

- 🌐 **在线交互式商圈选址沙盘**：https://sealkeeper.github.io/amap-site-intel-mcp/
- 🎬 **720p HD 中文配音演示视频**：[在线播放页 (`demo.html`)](https://sealkeeper.github.io/amap-site-intel-mcp/demo.html) · [MP4 直链 (`amap_mcp_demo.mp4`)](https://sealkeeper.github.io/amap-site-intel-mcp/amap_mcp_demo.mp4)

### 6 大核心商圈实测评分对比（精品咖啡 · 1km 半径 · 默认四维权重）

| 城市 / 商圈 | 综合分 / 评级 | 日均客流 | 基准月租 | 客流 / 交通 / 竞品空间 / 租金 | 投资结论 |
| :--- | :---: | :---: | :---: | :---: | :---: |
| **广州 · 天河体育西** | **90.6 (S)** | 168,000 | ¥520/㎡ | 82.3 / 99.0 / 87.3 / 98.0 | `GO` |
| **深圳 · 南山科技园高新南** | **90.4 (S)** | 144,000 | ¥440/㎡ | 78.1 / 99.0 / **93.6** / 98.0 | `GO` |
| **深圳 · 福田 CBD 购物公园** | **90.4 (S)** | 161,000 | ¥560/㎡ | 82.1 / 99.0 / 86.4 / 98.0 | `GO` |
| **广州 · 珠江新城 CBD** | **88.6 (S)** | 152,000 | ¥610/㎡ | 80.7 / 99.0 / 80.0 / 98.0 | `GO` |
| **上海 · 陆家嘴金融城** | **87.9 (S)** | 164,000 | ¥780/㎡ | 81.6 / 99.0 / 76.3 / 96.5 | `GO` |
| **上海 · 静安寺核心商圈** | **86.0 (S)** | **176,000** | ¥740/㎡ | **84.8** / 99.0 / 60.7 / 97.2 | `GO` |

---

## 核心特性 / Key Highlights

- **零依赖纯标准库 MCP Server**：纯 Python 3.10+ 标准库实现 Stdio JSON-RPC 2.0 服务端，同时兼容换行分隔 JSON-RPC 与 `Content-Length` LSP 帧协议，零 `pip` 冲突秒级启动。
- **双模式无缝切换（Dual-Mode Engine）**：
  - **Live Mode**：通过环境变量 `AMAP_API_KEY` 直连高德 Web 服务 API v3/v5（`/v5/place/around`、`/v3/geocode/regeo`、`/v5/direction/walking`、`/v5/direction/driving`、`/v3/direction/transit/integrated`），内置超时控制、HTTP 429 / 高德 QPS 限流码 `10021` 指数退避、SHA-256 幂等缓存与异常密钥自动脱敏。
  - **Deterministic Offline Snapshot Mode**：内置广州（天河体育西 / 珠江新城 CBD）、深圳（南山科技园 / 福田 CBD）、上海（静安寺 / 陆家嘴）核心商圈结构化示范快照及平滑空间衰减模型，无 Key 环境下本地单测、CI 与公网沙盘 100% 稳定运行。
- **企业级边界防护**：严格校验中国合法经纬度范围（`73.0 <= lng <= 135.5`, `3.0 <= lat <= 54.0`）、除零保护、非法枚举拒绝、权重归一化校验与文本防注入脱敏。
- **在线交互式商圈沙盘**：[https://sealkeeper.github.io/amap-site-intel-mcp/](https://sealkeeper.github.io/amap-site-intel-mcp/) —— 支持广深沪多商圈切换、5×5 微网格热力图点选、5/10/15 分钟等时圈雷达、MCP JSON-RPC 2.0 实测控制台与 Markdown/JSON 尽调报告一键导出。

---

## Architecture / 双模式架构

```mermaid
flowchart LR
    Client["MCP Client (Claude / Cursor / Qwen / Agent)"] -->|Stdio JSON-RPC 2.0| Server["MCPServer (mcp_server.py)"]
    Server --> Guard["Boundary Guards & Input Sanitizer (validation.py)"]
    Guard --> Engine["SiteIntelligenceEngine (engine.py)"]
    Engine -->|Check AMAP_API_KEY| Router{"Data Mode Router"}
    Router -->|Live Mode| Cache["SHA-256 Idempotent TTL Cache (cache.py)"]
    Cache -->|Miss + 429 Backoff| Amap["Amap Web Service API v3/v5"]
    Router -->|Offline Snapshot Mode| Snap["Guangzhou / Shenzhen / Shanghai CBD Snapshots (snapshots.py)"]
    Engine --> Tools["4 Core MCP Tools: Viability / Density / Isochrone / Brief"]
```

---

## 4 Core MCP Tools / 四大核心空间智能工具

| MCP Tool | 核心能力 / Capability | 关键输出 / Key Outputs |
| :--- | :--- | :--- |
| `score_site_viability` | 商业选址四维加权评分（商圈人流 / 交通可达 / 竞品空间 / 租金效益） | 0–100 综合分、`S/A/B/C/D` 评级、95% 置信区间、单店盈亏平衡测算、风险预警 |
| `compare_competitor_density` | 1–6 个候选点同品类竞品密度与差异化机会缺口横向对比 | 密度(`/km²`)、饱和度倍数、HHI 集中度、品牌层级结构、机会排名与差异化建议 |
| `compute_isochrone_reach` | 步行 / 驾车 / 地铁公交 5/10/15 分钟等时圈可达客群估算 | 有效半径、覆盖面积、工作/居住混合可达客群、8 顶点 GeoJSON 等时圈多边形 |
| `export_site_investment_brief` | 一键编排前三项空间分析并生成高管级选址投资尽调报告 | `GO / CONDITIONAL_GO / HOLD / NO_GO` 决策、静态回本周期、结构化 JSON & Markdown 终稿 |

此外还暴露 MCP Resource `amap://snapshots/cbd-catalog`，方便 Agent 直接检索内置的 6 大核心商圈示范快照。

---

## Quickstart / 一键运行

### 1. 零依赖本地启动（无需 API Key，默认确定性离线模式）

```bash
git clone https://github.com/Sealkeeper/amap-site-intel-mcp.git
cd amap-site-intel-mcp

# 运行全部单元测试（23 项全绿）
python -m unittest discover -s tests -p "test_*.py" -v

# 运行 4 工具命令行示范
python examples/demo_session.py

# 启动 Stdio JSON-RPC 2.0 MCP Server
python -m amap_site_intel
```

### 2. 开启高德 Live Mode（配置 `AMAP_API_KEY`）

请前往高德开放平台申请 Web 服务 Key，**切勿硬编码至代码中**，仅通过环境变量注入：

```bash
# macOS / Linux
export AMAP_API_KEY="your_amap_web_service_key"
python -m amap_site_intel
```

```powershell
# Windows PowerShell
$env:AMAP_API_KEY = "your_amap_web_service_key"
python -m amap_site_intel
```

### 3. 接入 Claude Desktop / Cursor / Windsurf / 魔搭 MCP 客户端

将 [examples/claude_desktop_config.json](examples/claude_desktop_config.json) 合并至客户端配置：

```json
{
  "mcpServers": {
    "amap-site-intel": {
      "command": "python",
      "args": ["-m", "amap_site_intel"],
      "env": {
        "AMAP_API_KEY": ""
      }
    }
  }
}
```

> 留空 `AMAP_API_KEY` 即以确定性离线快照模式零报错运行；填入有效高德 Web 服务 Key 即自动升级为实况 POI + 逆地理 + 路径规划校准模式。

---

## License

MIT License — see [LICENSE](LICENSE).
