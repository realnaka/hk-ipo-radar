<div align="center">

# 🛰️ hk-ipo-radar

**每天自动扫描港股 IPO，AI 跑 8 维深度分析，飞书群秒收打新建议。**

[![Python](https://img.shields.io/badge/python-3.11+-3776ab.svg?logo=python&logoColor=white)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)
[![Cursor Agent](https://img.shields.io/badge/AI-Cursor%20Agent-black.svg)](https://cursor.com/cli)
[![Lark](https://img.shields.io/badge/IM-Feishu/Lark-00d6b9.svg)](https://www.feishu.cn/)
[![PRs Welcome](https://img.shields.io/badge/PRs-welcome-brightgreen.svg)](#contributing)

> 把"翻 200 页招股书 + 找 4 家可比 + 估算 PE/PS + 写 1 页结论"压缩成一张飞书卡片 + 一份云文档链接。<br/>
> 每个工作日早 9 点和晚 6 点，主动告诉你**今天有哪些新港股值得打**。

[**5 分钟跑通 →**](#-quickstart) · [**架构 →**](#-架构) · [**示例输出 →**](#-示例输出) · [**Roadmap →**](#-roadmap)

</div>

---

## 痛点

打新是港股散户少有的 alpha 机会，但每只新股的深度功课很重：

- 翻几百页招股书定位主营业务、收入结构、毛利率走势
- 在港股市场找 3–5 家可比公司，对齐市值 / PE / PB 倍数
- 估算募资规模、隐含 PE/PS、合理估值区间
- 跟踪市场情绪：基石认购比例、孖展认购倍数、灰盘走势
- 综合给出"必打 / 可打 / 观望 / 不打"的明确判断

每只新股 30–60 分钟，一个月 10 只就是一整个工作日。**这件事 90% 是模板化的工序**——刚好适合交给 AI。

## hk-ipo-radar 做了什么

| 阶段 | 做了什么 | 谁负责 |
|---|---|---|
| **1. 扫描** | 拉 HKEX 官方 JSON API + AAStocks 港股 IPO 表，合并、识别"招股启动"事件 | `scan.py` |
| **2. 分析** | 自动下载招股书 PDF → 提取关键章节 → 调 Cursor Agent CLI 跑 8 维 prompt | `analyze.py` + Claude/GPT |
| **3. 推送** | 把 markdown 报告上传成飞书云文档（组织内可读）→ 飞书群秒收带跳转按钮的卡片 | `push.py` + `lark-cli` |
| **4. 调度** | cron 工作日 09:00 / 18:00 自动跑，新事件去重，失败有日志 | `run.sh` |

**8 维分析维度**：

> ① 公司画像 · ② 行业赛道 · ③ 业务模式与核心数据 · ④ 可比估值 · ⑤ 估值方法与计算 · ⑥ 市场预期 · ⑦ 市值与 PE 倍数 · ⑧ 主流市场观点

每一维都要求 LLM 给出**带数字、带可比对象、带出处**的 evidence-first 输出，最终落到一句**打新建议**上。

---

## ✨ Features

- 🔍 **双数据源融合** — HKEX 官方 + AAStocks，互为补全；HKEX 滞后时 LLM 自动 web search 兜底
- 🧠 **AI 8 维深度分析** — 不是给你"招股书摘要"，而是模仿卖方研究员产出有立场、有可比、有估值的研报
- 📄 **飞书云文档自动同步** — Markdown 一键转飞书 docx，组织内可读，链接拍在卡片主按钮上
- 🤖 **混合身份模式** — bot 创建文档（无 token 过期）+ user 改公开权限（借 OAuth scope），自动化稳
- 🛡️ **YAML Frontmatter 解耦** — LLM 只输出 frontmatter，卡片样式由 Python 控制，**不让 AI 拼 JSON**
- ♻️ **事件队列 + 状态机** — `state.json` 防重推；event 失败可重放；招股启动 / 截止 / 上市 多事件可扩展
- 🪄 **零 Token 调用** — 复用你已有的 Cursor Pro 订阅，不需要单独的 OpenAI / Anthropic key
- 📦 **一份代码，三种用法** — `cron` 全自动 / 手动单只强制重推 / 临时 dry-run 看市场全景

---

## 🎬 示例输出

### 飞书卡片（招股启动事件）

```
┌──────────────────────────────────────────────────────────┐
│ 🆕 招股启动 | 乐动机器人 (01236.HK)                    [蓝] │
├──────────────────────────────────────────────────────────┤
│  📅 招股期         |  💰 招股价                          │
│  ?~2026-05-06     |  HK$24-30                            │
│                                                          │
│  🏷️ 市值（最高）   |  📊 隐含 PE                          │
│  HK$78.4亿        |  亏损（同业均值 49x）                │
├──────────────────────────────────────────────────────────┤
│  🤖 综合建议：观望                                       │
│  基本面 B · 估值 C · 情绪 中                             │
│                                                          │
│  机器人激光雷达+割草机器人双轮驱动，营收高增长但仍亏损     │
├──────────────────────────────────────────────────────────┤
│  ⚠️ 主要风险                                             │
│  • 持续亏损且面临禾赛、速腾聚创等巨头竞争加剧            │
│  • 传感器业务毛利率仅15.2%，盈利能力偏弱                 │
│  • 虽称全球最大但市占率仅1.6%，规模优势不明显            │
├──────────────────────────────────────────────────────────┤
│           [ 📄 查看完整报告 ]  ← 点开是飞书云文档        │
│                                                          │
│  ⚠️ AI 生成，仅供研究参考，不构成投资建议                │
└──────────────────────────────────────────────────────────┘
```

### 飞书云文档（点按钮打开）

每只新股都会有一份 **8 章节、1500–2500 字** 的结构化研报：

```markdown
# 乐动机器人 (01236.HK) — 招股启动深度分析

## 一、公司是什么样的（公司画像）
> 机器人激光雷达 + 割草机器人双轮驱动平台...

## 二、行业与赛道
> 280 亿天花板、67% CAGR、面临禾赛等巨头下沉竞争...

## 三、业务模式与核心数据
> 视觉感知 58.1% + 智能割草 18.3%，三年营收 CAGR 64.4%，毛利率波动但仍亏损...

## 四、可比估值（同业对比）
| 公司 | 代号 | 市值(亿) | PE | PB | 备注 |
|---|---|---|---|---|---|
| 禾赛科技 | 02525.HK | 273 | 49.0 | — | 已盈利 |
| 速腾聚创 | 02498.HK | 160 | 亏损 | — | Q4 首次单季盈利 |
| 图达通 | 02665.HK | 110 | 亏损 | — | 毛利率刚转正 |
| 乐动机器人 | 01236.HK | 78.4(隐含) | 亏损 | — | 本次 IPO |

## 五、估值方法与计算
> PS 估值法：按 2025 年营收 7.48 亿，隐含 9.6× PS...

## 六、市场预期
## 七、市值与 PE 倍数
## 八、主流市场观点
```

---

## 🏗️ 架构

```mermaid
flowchart LR
    Cron["⏰ cron<br/>工作日 09:00/18:00"] --> RunSh["🔧 run.sh"]
    RunSh --> Scan["🔍 scan.py"]
    RunSh --> Analyze["🧠 analyze.py"]
    RunSh --> Push["📤 push.py"]

    HKEX["📊 HKEX JSON API<br/>(titleSearchServlet)"] --> Scan
    AAStocks["📈 AAStocks<br/>upcoming-ipo HTML"] --> Scan
    Scan -->|state.json + events/| Analyze

    Analyze -->|prompt + PDF| Agent["🤖 Cursor Agent CLI<br/>(Claude / GPT)"]
    Agent -->|markdown + frontmatter| Reports["📁 reports/{ticker}.md"]
    Reports --> Push

    Push --> LarkCLI["🛠️ lark-cli<br/>docs +create + permission patch"]
    LarkCLI --> LarkDoc["📄 飞书云文档<br/>组织内可读"]
    Push --> Webhook["💬 飞书群机器人<br/>interactive card"]
    LarkDoc -.链接.-> Webhook
```

```
hk-ipo-radar/
├── pyproject.toml
├── config.example.yaml         # 配置模板（无敏感数据）
├── run.sh                      # cron 入口（修补了 PATH，cron 极简环境也能跑）
├── prompts/8d-analysis.md      # 8 维分析 prompt 模板
├── src/hk_ipo_radar/
│   ├── scan.py                 # 入口：扫描 + 状态机
│   ├── analyze.py              # 入口：消费 events，调 agent
│   ├── push.py                 # 入口：发飞书卡片 + 文档
│   ├── cursor_cli.py           # agent CLI 封装（headless 模式）
│   ├── lark_doc.py             # lark-cli 封装（docs +create / api PATCH public）
│   ├── feishu.py               # 群机器人 webhook + interactive card
│   ├── state.py                # state.json schema (Pydantic)
│   ├── events.py               # event queue (JSON file-based)
│   ├── config.py               # YAML 配置加载
│   ├── pdf_extract.py          # 招股书 PDF 关键章节抽取（pymupdf）
│   └── sources/
│       ├── hkex.py             # HKEX JSON API client
│       └── aastocks.py         # AAStocks HTML 抓取
└── ~/.hk-ipo-radar/            ← 运行产物（在 .gitignore 里，不进 repo）
    ├── config.yaml             # 你的本地配置（webhook URL / lark-cli 身份）
    ├── state.json              # IPO 状态机持久化
    ├── prospectus/{ticker}.pdf # 缓存招股书
    ├── reports/{ticker}.md     # AI 生成的分析报告
    ├── events/{ts}-{code}.json # 待处理事件队列
    └── logs/run-*.log          # cron 运行日志
```

---

## 🚀 Quickstart

> 整个安装大约 5 分钟。需要 Python 3.11+、Node.js（给 lark-cli 用）、Cursor Pro 订阅。

### 1. 拉代码 + 装 Python 依赖

```bash
git clone https://github.com/realnaka/hk-ipo-radar.git
cd hk-ipo-radar
python3.11 -m venv .venv
source .venv/bin/activate
pip install -e .
```

### 2. 装 Cursor Agent CLI（AI 分析的引擎）

```bash
curl https://cursor.com/install -fsS | bash
export PATH="$HOME/.local/bin:$PATH"
agent login         # 浏览器 OAuth 登录你的 Cursor 账号
agent status        # 应显示 logged in
```

> 用 Cursor Pro 月度额度跑分析，**不需要单独申请 OpenAI / Anthropic key**。

### 3. 装飞书 lark-cli（云文档 + 群推送）

```bash
npm install -g @larksuite/cli
lark-cli config init                                          # 浏览器引导，绑定一个企业自建应用
lark-cli auth login --scope "drive:drive"                     # 拿到 PATCH 公开权限的 scope
```

### 4. 配置本地参数

```bash
mkdir -p ~/.hk-ipo-radar
cp config.example.yaml ~/.hk-ipo-radar/config.yaml
$EDITOR ~/.hk-ipo-radar/config.yaml
```

**最少需要填的字段**：

```yaml
feishu:
  webhook_url: "https://open.feishu.cn/open-apis/bot/v2/hook/<your-bot-token>"

lark_doc:
  identity: bot           # bot 创建文档（owner 是 bot，无 token 过期）
  share_identity: user    # user 改公开权限（借 OAuth 的 drive:drive scope）
  share_strategy: tenant_readable
```

### 5. 跑通端到端

```bash
hk-ipo-scan --dry-run                          # 看当前所有港股 IPO 状态
hk-ipo-analyze --stock-code 02097 --force      # 强制分析某只 IPO
hk-ipo-push --stock-code 02097                 # 推到飞书群
```

### 6. 装 cron

```bash
crontab -e
# 加入这行（工作日 09:00 / 18:00）
0 9,18 * * 1-5 /path/to/hk-ipo-radar/run.sh
```

完工。下个工作日 09:00 飞书群里见。

---

## ⚙️ 配置进阶

### 飞书共享身份组合

| 组合 | 谁创建文档 | 谁改公开权限 | 何时用 |
|---|---|---|---|
| **`identity: bot` + `share_identity: user`** ⭐ | bot | user | **推荐**：bot 不会 token 过期，user 借自己的 OAuth scope 改权限 |
| `identity: user` | 你自己 | 你自己 | 文档归属你个人空间；要定期 `lark-cli auth login` 续期 |
| `identity: bot` + `share_identity: bot` | bot | bot | 需要在飞书后台给应用开 `drive:drive` scope |

### 想换 LLM 模型？

```yaml
cursor:
  model: opus-4    # 或 sonnet-4 / gpt-5
  timeout_sec: 900
```

### 想关掉飞书云文档（仅推卡片）？

```yaml
lark_doc:
  enabled: false
```

卡片回退成附本地文件路径——适合个人用。

---

## 🔧 故障排查

| 现象 | 原因 | 解决 |
|---|---|---|
| `lark-cli error: Permission denied [99991672]` | 应用 / 用户缺 scope | 查错误里 `permission_violations`，去飞书开发者后台开通；或 `lark-cli auth login --scope "<scope>"` |
| `accounts.feishu.cn ... TLS handshake timeout` | OAuth 域名网络不通 | 切到 bot 身份；或换网络后重试 OAuth |
| 卡片有文档链接但群里其他人打不开 | 公开权限设置失败（已 graceful 降级） | 看 logs，按"飞书共享身份组合"重配，或人工去文档"分享"里改"组织内可读" |
| `agent: command not found` | Cursor CLI 未安装或不在 PATH | `curl https://cursor.com/install \| bash` |
| `cron` 跑了但啥也没发生 | macOS cron 缺 Full Disk Access / Mac 在睡眠时 cron 不补跑 | 系统设置 → 隐私与安全 → 完全磁盘访问，给 `cron` 勾上 |
| `HKEX: 0 prospectuses out of N filings` | HKEX 公告索引滞后 | analyze.py 已经有 fallback：让 agent 自己 web search 找招股书 |

---

## 🗺️ Roadmap

- [ ] **多事件类型卡片**：招股截止前 24h 提醒 / 上市首日表现 / 灰盘日推送
- [ ] **创业板支持**：扩展 HKEX 数据源 + 调整 prompt 模板
- [ ] **历史回测**：把所有 verdict 与上市后 30 天 / 90 天涨跌幅对齐，统计命中率
- [ ] **多模型 ensemble**：Claude + GPT 双跑，分歧大的标记"高争议"
- [ ] **基石 / 锚定投资人解析**：用 PDF 表格抽取 + 知识图谱串联同一基石的历史项目
- [ ] **Web UI**：FastAPI + React，把每天的 verdict 做成时间线
- [ ] **A 股 / 美股 IPO**：复用同一套 8 维 prompt，换数据源

PRs welcome.

---

## 🤝 Contributing

1. Fork & clone
2. `pip install -e ".[dev]"`
3. 改之前先开 issue 讨论方向，避免重复工作
4. 提交前跑：`python -m pytest`（如果加了测试）
5. PR 描述里说明：解决的问题、设计选型、是否影响现有 cron 流程

发 PR 之前再三检查：
- 不要 commit `~/.hk-ipo-radar/` 下任何文件
- 不要 hardcode webhook URL / chat_id / appId
- 用 `config.example.yaml` 作为变化的唯一参考点

---

## 📜 License

MIT — 见 [LICENSE](LICENSE)。

## 🙏 Acknowledgements

- [Cursor](https://cursor.com/) — 提供本地 Agent CLI（Claude / GPT 调用通道）
- [Lark / 飞书](https://www.feishu.cn/) — 提供云文档 + 群机器人能力
- [LarkSuite/cli](https://github.com/larksuite/cli) — 让 AI Agent 能把飞书 OpenAPI 当本地命令调用
- [HKEX](https://www.hkex.com.hk/) / [AAStocks](https://www.aastocks.com/) — 港股 IPO 数据源
- [pymupdf](https://github.com/pymupdf/PyMuPDF) — 招股书 PDF 解析

---

<div align="center">

**Built for the patient. Optimized for the busy.**

如果这个工具帮你赚到钱了，给项目点个 ⭐ 让更多人发现它。<br/>
打新有风险，AI 也会出错——上面写的所有 verdict 都仅供研究参考，**不构成投资建议**。

</div>
