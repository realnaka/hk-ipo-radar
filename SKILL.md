---
name: hk-ipo-radar
version: 0.1.0
description: "港股 IPO 雷达：每日自动扫描港交所招股中（subscription_open）的港股 IPO，下载招股书并调用 Cursor agent / Claude 做 8 维深度分析（公司画像、行业赛道、业务模式、可比估值、估值方法、市场预期、市值 PE、主流观点），把 markdown 报告上传成飞书云文档（组织内可读），同时把摘要 + 打新建议推到飞书群。当用户提到打新、新股、招股启动、IPO 分析、港股 IPO、可比估值、招股书、招股期、灰盘日时触发。"
metadata:
  requires:
    bins: ["python", "agent", "lark-cli"]
    pythonVersion: ">=3.11"
  cliEntrypoints:
    - hk-ipo-scan
    - hk-ipo-analyze
    - hk-ipo-push
---

# hk-ipo-radar — 港股打新雷达

为有港股打新需求的人节省每天 30 分钟的「翻招股书 + 找可比 + 估算估值」时间。

## 触发场景

- "最近有什么新港股准备 IPO？"
- "帮我看一下 XXX 这只新股值不值得打"
- "把招股启动的港股自动推到飞书群"
- "港股招股期 / 招股价 / 入场费 / 可比估值"
- "新股 8 维分析 / IPO 深度报告"
- "灰盘 / 暗盘 / 暗盘交易日"

## 何时使用

| 场景 | 是否触发 |
|---|---|
| 用户已部署好本仓库（cron + lark-cli + agent CLI），希望调试或改 prompt | ✅ |
| 用户想新搭一套自动化打新雷达 | ✅ 引导按 README quickstart 装 |
| 用户问"XXX 港股值不值得打"且没有现成数据源 | ✅ 启动 `hk-ipo-scan` + `hk-ipo-analyze --stock-code XXX` |
| 仅询问港股市场行情、并非具体 IPO | ❌ 转用通用 web search |
| 美股 / A 股 IPO | ❌ 本工具仅支持港股 |

## 架构速览

```
cron (工作日 09:00 / 18:00)
  └─ run.sh
       ├─ scan.py     拉 HKEX + AAStocks → 合并 → state.json → 检测 subscription_open 新事件
       ├─ analyze.py  消费 events/ 队列 → agent -p 跑 8 维分析 prompt → reports/{ticker}.md
       └─ push.py     读 frontmatter → lark-cli 上传飞书云文档 + 设组织内可读 → 飞书群 webhook 推卡片
```

## 数据源

- **HKEX 官方 JSON API**（`titleSearchServlet.do`）：拉招股章程 PDF URL
- **AAStocks**（`/sc/stocks/market/ipo/upcomingipo/main-board`）：抓招股期、招股价区间、入场费、行业、灰盘日
- **Cursor Agent CLI**（`agent -p` headless）：8 维分析的 LLM 调用通道
- **飞书 lark-cli**：云文档创建 + 公开权限设置 + 群机器人 webhook

## 关键 CLI

```bash
# 1. 扫描当前所有港股 IPO 的状态（dry run，不写 state，不推送）
hk-ipo-scan --dry-run

# 2. 强制分析某只 IPO（即使不在招股期）
hk-ipo-analyze --stock-code 02097 --force

# 3. 强制推送某只已分析的报告到飞书群
hk-ipo-push --stock-code 02097

# 4. 完整一次跑（scan → analyze → push）
./run.sh
```

## 8 维分析 Prompt

`prompts/8d-analysis.md` 定义了固定输出结构，frontmatter 里包含：

- `verdict` — 必打 / 可打 / 观望 / 不打
- `basic_score` / `valuation_score` — 基本面 / 估值评级
- `sentiment` — 市场情绪
- `implied_pe` / `peer_avg_pe` / `target_market_cap_hkd_yi`
- `top_3_risks`、`one_liner`

Push 时 `feishu.py` 直接读 frontmatter 渲染成卡片，**不让 LLM 自己拼卡片 JSON**。

## 飞书集成的关键设计

**混合身份模式**（推荐）：
- `identity: bot` — bot 创建文档（无 token 过期，自动化稳）
- `share_identity: user` — user 借 OAuth 拿到的 `drive:drive` scope 来 PATCH 公开权限

bot 创建文档时会自动给 cli user 加 full_access，所以 user 有权改 bot 创建的文档权限。这样既保留 bot 的自动化优势，又能拿到「组织内任何人凭链接可读」的覆盖范围。

详见 `README.md` 的 Quickstart。

## 限制（不要承诺超出范围）

- 仅支持**港股主板**，创业板暂未覆盖
- 招股书 PDF 解析依赖 `pymupdf`，扫描件 PDF 只能交给 LLM 自己 OCR
- HKEX `titleSearchServlet.do` 对刚刚发布的招股书索引滞后（小时级），analyze.py 会 fallback 让 agent 自己 web search
- 卡片样式仅"招股启动"一种，截止 / 上市日 / 灰盘日事件未实现（见 Roadmap）
