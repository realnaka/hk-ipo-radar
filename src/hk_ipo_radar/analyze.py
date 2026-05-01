"""analyze.py — 消费 events/ 队列，下载招股书 PDF，调 Cursor CLI 生成 reports/{ticker}.md。"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from datetime import datetime, timezone
from pathlib import Path

import httpx
from rich.console import Console
from rich.logging import RichHandler

from . import pdf_extract
from .config import Config, load_config
from .cursor_cli import CursorCliError, ensure_logged_in, run_prompt
from .events import IpoEvent, archive_event, list_pending_events, update_event
from .state import load_state, now_iso, save_state


console = Console()
log = logging.getLogger(__name__)


PROMPT_TEMPLATE_PATH = Path(__file__).resolve().parent.parent.parent / "prompts" / "8d-analysis.md"


def _download_pdf(url: str, dest: Path, timeout: int = 120) -> None:
    """下载招股书 PDF 到本地。"""
    dest.parent.mkdir(parents=True, exist_ok=True)
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/124.0.0.0 Safari/537.36"
        ),
    }
    with httpx.Client(headers=headers, follow_redirects=True, timeout=timeout) as client:
        with client.stream("GET", url) as resp:
            resp.raise_for_status()
            with dest.open("wb") as f:
                for chunk in resp.iter_bytes(chunk_size=64 * 1024):
                    f.write(chunk)


def _build_prompt(event: IpoEvent, sections_md: str, pdf_path: Path | None) -> str:
    template = PROMPT_TEMPLATE_PATH.read_text(encoding="utf-8")
    ipo = event.ipo_data

    basic_lines = [
        f"- 股票代号：{ipo.get('stock_code', '?')}.HK",
        f"- 中文名：{ipo.get('name_chi') or '未披露'}",
        f"- 英文名：{ipo.get('name_eng') or '未披露'}",
    ]
    if ipo.get("industry"):
        basic_lines.append(f"- 行业：{ipo['industry']}")
    if ipo.get("subscription_start_date") or ipo.get("subscription_end_date"):
        basic_lines.append(
            f"- 招股期：{ipo.get('subscription_start_date', '?')} 至 {ipo.get('subscription_end_date', '?')}"
        )
    if ipo.get("listing_date"):
        basic_lines.append(f"- 计划上市日：{ipo['listing_date']}")
    if ipo.get("grey_market_date"):
        basic_lines.append(f"- 暗盘日期：{ipo['grey_market_date']}")
    if ipo.get("price_range_hkd"):
        pr = ipo["price_range_hkd"]
        basic_lines.append(
            f"- 招股价：HK${pr[0]}-{pr[1]}" if pr[0] != pr[1] else f"- 招股价：HK${pr[0]}"
        )
    if ipo.get("lot_size"):
        basic_lines.append(f"- 每手股数：{ipo['lot_size']}")
    if ipo.get("entry_fee_hkd"):
        basic_lines.append(f"- 入场费：HK${ipo['entry_fee_hkd']}")
    if ipo.get("prospectus_url"):
        basic_lines.append(f"- 招股章程 URL：{ipo['prospectus_url']}")

    basic_block = "\n".join(basic_lines)
    now_ts = datetime.now(tz=timezone.utc).astimezone().isoformat(timespec="seconds")

    # 招股书部分：有就附 PDF 路径 + 预提取章节；没有就让 agent 自己上网搜
    if pdf_path and sections_md:
        prospectus_block = f"""## 招股书 PDF 本地路径
{pdf_path}

> 如需补充信息可用 Read 工具读取此 PDF。已为你预提取的核心章节文本见下方。

## 招股书核心章节（pymupdf 预提取）

{sections_md}
"""
    else:
        prospectus_block = """## 招股书获取
本次任务**没有**提供招股书 PDF。请你：
1. 用网络搜索工具找到该公司在港交所披露易（hkexnews.hk）发布的最新招股章程或聆讯后资料集（PHIP）的 PDF 链接
2. 重点关注：业务概览、财务摘要、风险因素、所得款项用途、行业概览
3. 如果实在找不到招股书，也可以基于券商研报、公司官网、媒体报道完成 8 维分析，但请在每节明确标注信息来源
"""

    return f"""{template}

---

# 实际任务输入

## 当前时间
{now_ts}

## 公司基本信息
{basic_block}

{prospectus_block}

---

# 现在请按上方 prompt 模板的"输出格式"输出完整的港股 IPO 8 维分析报告。
直接从 frontmatter 开始，不要任何前言。
"""


def analyze_one(
    event: IpoEvent,
    cfg: Config,
    *,
    force: bool = False,
) -> Path:
    """对一只 IPO 跑完整分析流程，返回报告路径。

    招股书 PDF 是可选输入：
    - 有 prospectus_url：下载到本地 + pymupdf 预提取核心章节，喂给 prompt
    - 无 URL：跳过下载，prompt 改成"请用 web 工具自行搜索 {ticker} 招股书"
    """
    code = event.stock_code
    pdf_url = event.ipo_data.get("prospectus_url")

    pdf_path: Path | None = None
    sections_md = ""
    if pdf_url:
        pdf_path = cfg.prospectus_dir / f"{code}.pdf"
        if not pdf_path.exists() or force:
            log.info("Downloading prospectus PDF: %s -> %s", pdf_url, pdf_path)
            try:
                _download_pdf(pdf_url, pdf_path)
            except Exception as e:
                log.warning("PDF download failed (will fallback to web search): %s", e)
                pdf_path = None
        else:
            log.info("Reusing cached prospectus PDF: %s", pdf_path)

        if pdf_path and pdf_path.exists():
            try:
                log.info("Extracting PDF sections via pymupdf...")
                sections = pdf_extract.extract_sections(pdf_path, per_section_chars=8000)
                sections_md = pdf_extract.to_markdown(sections)
            except Exception as e:
                log.warning("PDF extract failed (continuing without): %s", e)
                sections_md = ""
    else:
        log.info("No prospectus_url for %s — agent will fetch via web tools", code)

    prompt = _build_prompt(event, sections_md, pdf_path)
    log.info("Prompt built (%d chars), invoking agent CLI...", len(prompt))

    if not ensure_logged_in(cfg.cursor.binary):
        raise CursorCliError("Cursor CLI not logged in. Run `agent login` first.")

    result = run_prompt(
        prompt,
        binary=cfg.cursor.binary,
        model=cfg.cursor.model or None,
        timeout_sec=cfg.cursor.timeout_sec,
        trust=cfg.cursor.trust,
        force=cfg.cursor.force,
        output_format="text",
    )
    log.info("Agent CLI returned in %.1fs (%d chars stdout)", result.duration_sec, len(result.stdout))

    report_path = cfg.reports_dir / f"{code}.md"
    cfg.reports_dir.mkdir(parents=True, exist_ok=True)
    # 抓 frontmatter 起点
    body = result.stdout.strip()
    if not body.startswith("---"):
        # Agent 可能加了前言；找第一个 frontmatter
        idx = body.find("---")
        if idx > 0:
            body = body[idx:]
    report_path.write_text(body, encoding="utf-8")
    log.info("Report saved: %s", report_path)

    state = load_state(cfg.state_file)
    if code in state.ipos:
        state.ipos[code].report_path = str(report_path)
        state.ipos[code].prospectus_local_path = str(pdf_path)
        state.ipos[code].last_updated_at = now_iso()
        save_state(state, cfg.state_file)

    return report_path


def run_queue(cfg: Config) -> int:
    cfg.ensure_dirs()
    pending = list_pending_events(cfg.events_dir)
    if not pending:
        console.print("[dim]No pending events. Nothing to analyze.[/dim]")
        return 0

    failed = 0
    for event_path, event in pending:
        if event.status == "ready_to_push":
            console.print(f"[dim]Skipping {event.event_id} (already analyzed, awaiting push)[/dim]")
            continue
        try:
            event.status = "analyzing"
            update_event(event_path, event)

            report = analyze_one(event, cfg)

            event.status = "ready_to_push"
            event.error_msg = None
            event.ipo_data["report_path"] = str(report)
            update_event(event_path, event)
            console.print(f"[green]✓[/green] Analyzed {event.stock_code} → {report}")
        except Exception as e:
            log.exception("Analyze failed for %s: %s", event.stock_code, e)
            event.status = "failed"
            event.error_msg = str(e)[:1000]
            update_event(event_path, event)
            archive_event(event_path, "failed", cfg.events_dir)
            failed += 1
            console.print(f"[red]✗[/red] Failed {event.stock_code}: {e}")

    return 1 if failed else 0


def run_force(cfg: Config, stock_code: str) -> int:
    """强制重跑某只 IPO 的分析（不依赖 events 队列）。"""
    cfg.ensure_dirs()
    state = load_state(cfg.state_file)
    entry = state.ipos.get(stock_code) or state.ipos.get(stock_code.zfill(5))
    if not entry:
        console.print(f"[red]No state entry for {stock_code}. Run scan first.[/red]")
        return 2
    from .events import make_event

    event = make_event(
        stock_code=entry.stock_code,
        event_type="subscription_open",
        ipo_data=entry.model_dump(),
    )
    try:
        report = analyze_one(event, cfg, force=True)
        console.print(f"[green]✓[/green] Force-analyzed {entry.stock_code} → {report}")
        return 0
    except Exception as e:
        log.exception("Force analyze failed: %s", e)
        console.print(f"[red]✗ {e}[/red]")
        return 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="HK IPO analyze: consume events queue + run AI analysis")
    parser.add_argument("--stock-code", type=str, default=None, help="强制分析某只 IPO（绕过事件队列）")
    parser.add_argument("--force", action="store_true", help="强制重新下载 PDF + 重新分析")
    parser.add_argument("--verbose", "-v", action="store_true")
    parser.add_argument("--config", type=str, default=None)
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(message)s",
        datefmt="[%X]",
        handlers=[RichHandler(console=console, rich_tracebacks=True, show_path=False)],
    )

    cfg = load_config(args.config)
    if args.stock_code:
        return run_force(cfg, args.stock_code)
    return run_queue(cfg)


if __name__ == "__main__":
    sys.exit(main())
