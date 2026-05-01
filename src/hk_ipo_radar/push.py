"""push.py — 读取已分析的 reports/{ticker}.md，提取 frontmatter 后发飞书卡片。"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

import yaml
from rich.console import Console
from rich.logging import RichHandler

from . import feishu, lark_doc
from .config import Config, load_config
from .events import IpoEvent, archive_event, list_pending_events, update_event
from .state import load_state, now_iso, save_state


console = Console()
log = logging.getLogger(__name__)


def parse_frontmatter(md_path: Path) -> dict:
    """从 markdown 文件头提取 YAML frontmatter。"""
    if not md_path.exists():
        return {}
    text = md_path.read_text(encoding="utf-8")
    if not text.startswith("---"):
        return {}
    end = text.find("\n---", 3)
    if end < 0:
        return {}
    yaml_block = text[3:end].strip()
    try:
        return yaml.safe_load(yaml_block) or {}
    except yaml.YAMLError as e:
        log.warning("Failed to parse frontmatter in %s: %s", md_path, e)
        return {}


def merge_meta(frontmatter: dict, ipo_data: dict) -> dict:
    """frontmatter 优先（AI 生成的判断），ipo_data 补充（来自 scan）。"""
    merged: dict = dict(ipo_data or {})
    for k, v in (frontmatter or {}).items():
        if v is not None:
            merged[k] = v
    return merged


def _build_doc_title(meta: dict, template: str) -> str:
    """渲染飞书文档标题。"""
    name = meta.get("name_chi") or meta.get("name_eng") or meta.get("stock_code") or "未知公司"
    code = meta.get("stock_code") or "?"
    sub_start = meta.get("subscription_start_date") or "?"
    sub_end = meta.get("subscription_end_date") or "?"
    try:
        return template.format(
            name=name,
            stock_code=code,
            sub_start=sub_start,
            sub_end=sub_end,
        )
    except (KeyError, IndexError) as e:
        log.warning("title_template render failed (%s); falling back to default", e)
        return f"{name} ({code}.HK) 招股分析 | {sub_start}~{sub_end}"


def _publish_to_lark_doc(
    report_path: Path, meta: dict, cfg: Config
) -> tuple[str | None, str | None]:
    """把 markdown 报告上传成飞书云文档。

    返回 (doc_url, share_warning)。失败 graceful 返回 (None, 简短理由)。
    """
    if not cfg.lark_doc.enabled:
        return None, None

    title = _build_doc_title(meta, cfg.lark_doc.title_template)
    try:
        result = lark_doc.publish_report(
            report_path=report_path,
            title=title,
            identity=cfg.lark_doc.identity,
            share_identity=cfg.lark_doc.effective_share_identity,
            share_strategy=cfg.lark_doc.share_strategy,
            folder_token=cfg.lark_doc.folder_token or None,
            binary=cfg.lark_doc.binary,
        )
    except lark_doc.LarkDocError as e:
        log.warning("Lark doc publish failed: %s", e)
        return None, None  # 整段失败：不要在卡片里嵌文档相关线索

    warning: str | None = None
    if (
        cfg.lark_doc.share_strategy == "tenant_readable"
        and not result.public_share_set
    ):
        warning = "文档已建好但公开权限设置失败，群成员可能打不开；请文档 owner 手动改成「组织内可读」（详见 logs）。"
        log.warning("share_strategy patch failed: %s", result.public_share_error)

    return result.doc_url, warning


def push_one(event: IpoEvent, cfg: Config) -> bool:
    """推送一个事件。成功返回 True。"""
    code = event.stock_code
    report_path_str = event.ipo_data.get("report_path") or str(cfg.reports_dir / f"{code}.md")
    report_path = Path(report_path_str)
    if not report_path.exists():
        raise FileNotFoundError(f"Report not found: {report_path}")

    fm = parse_frontmatter(report_path)
    meta = merge_meta(fm, event.ipo_data)

    doc_url, doc_warning = _publish_to_lark_doc(report_path, meta, cfg)

    feishu.send_card(
        cfg.feishu.webhook_url,
        meta,
        secret=cfg.feishu.webhook_secret,
        report_path=str(report_path),
        doc_url=doc_url,
        doc_share_warning=doc_warning,
    )

    state = load_state(cfg.state_file)
    if code in state.ipos:
        if event.event_type not in state.ipos[code].events_pushed:
            state.ipos[code].events_pushed.append(event.event_type)
        state.ipos[code].last_updated_at = now_iso()
        if doc_url:
            state.ipos[code].lark_doc_url = doc_url
        save_state(state, cfg.state_file)

    return True


def run_queue(cfg: Config) -> int:
    cfg.ensure_dirs()
    pending = list_pending_events(cfg.events_dir)
    ready = [(p, e) for (p, e) in pending if e.status == "ready_to_push"]
    if not ready:
        console.print("[dim]No reports awaiting push.[/dim]")
        return 0

    failed = 0
    for event_path, event in ready:
        try:
            push_one(event, cfg)
            event.status = "pushed"
            event.error_msg = None
            update_event(event_path, event)
            archive_event(event_path, "done", cfg.events_dir)
            console.print(f"[green]✓[/green] Pushed {event.stock_code}")
        except Exception as e:
            log.exception("Push failed for %s: %s", event.stock_code, e)
            event.status = "failed"
            event.error_msg = str(e)[:1000]
            update_event(event_path, event)
            failed += 1
            console.print(f"[red]✗[/red] Push failed {event.stock_code}: {e}")
    return 1 if failed else 0


def run_force(cfg: Config, stock_code: str) -> int:
    """强制重推某只 IPO（绕过事件队列）。"""
    cfg.ensure_dirs()
    state = load_state(cfg.state_file)
    entry = state.ipos.get(stock_code) or state.ipos.get(stock_code.zfill(5))
    if not entry:
        console.print(f"[red]No state entry for {stock_code}.[/red]")
        return 2

    from .events import make_event

    event = make_event(
        stock_code=entry.stock_code,
        event_type="subscription_open",
        ipo_data=entry.model_dump() | {"report_path": entry.report_path or str(cfg.reports_dir / f"{entry.stock_code}.md")},
    )
    try:
        push_one(event, cfg)
        console.print(f"[green]✓[/green] Force-pushed {entry.stock_code}")
        return 0
    except Exception as e:
        log.exception("Force push failed: %s", e)
        console.print(f"[red]✗ {e}[/red]")
        return 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="HK IPO push: send analyzed reports to Feishu webhook")
    parser.add_argument("--stock-code", type=str, default=None, help="强制推送某只 IPO（绕过事件队列）")
    parser.add_argument("--force", action="store_true", help="（同 --stock-code 模式生效）")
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
