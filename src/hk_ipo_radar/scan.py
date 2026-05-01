"""scan.py — 数据爬取 + 状态对比 + 事件检测。

工作流：
  1. 拉 HKEX 招股章程列表（最近 N 天）
  2. 拉 AAStocks upcoming IPO 表格
  3. 按 stock_code 合并两边数据（HKEX 提供 prospectus URL；AAStocks 提供招股期/价位）
  4. 加载 state.json，对每只 IPO 判定 status
  5. 状态从 != subscription_open → subscription_open 时，写入 events/ 队列
  6. 保存 state.json
"""

from __future__ import annotations

import argparse
import logging
import sys
from datetime import date, datetime
from typing import Iterable

from rich.console import Console
from rich.logging import RichHandler
from rich.table import Table

from .config import Config, load_config
from .events import emit_event, make_event
from .sources import aastocks as aast
from .sources import hkex
from .state import IpoEntry, IpoStatus, State, load_state, now_iso, save_state


console = Console(width=160, force_terminal=False)
log = logging.getLogger(__name__)


def _parse_iso_date(s: str | None) -> date | None:
    if not s:
        return None
    try:
        return datetime.strptime(s, "%Y-%m-%d").date()
    except Exception:
        return None


def derive_status(
    today: date,
    subscription_start: date | None,
    subscription_end: date | None,
    listing_date: date | None,
) -> IpoStatus:
    """根据日期反推状态。

    优先级：listed > subscription_closed > subscription_open > hearing_passed > unknown

    AAStocks 实际只给"招股截止日"+"上市日期"，没有招股开始日期。
    所以规则放宽：
    - 已上市：today >= listing_date
    - 招股已截止但还未上市：subscription_end < today < listing_date
    - 招股中：（已知 end_date 且 today <= end_date）或（已知 listing_date 且 today < listing_date 且无 end_date）
    """
    if listing_date and today >= listing_date:
        return "listed"

    if subscription_end:
        if today > subscription_end:
            return "subscription_closed"
        if subscription_start:
            if today < subscription_start:
                return "hearing_passed"
            return "subscription_open"
        return "subscription_open"

    if listing_date and today < listing_date:
        return "subscription_open"

    return "unknown"


def merge_sources(
    hkex_filings: Iterable[hkex.HkexFiling],
    aast_ipos: Iterable[aast.AAStocksIpo],
) -> dict[str, dict]:
    """按 stock_code 合并两个数据源。返回 {stock_code: combined_dict}。"""
    by_code: dict[str, dict] = {}

    # HKEX 招股章程 → prospectus_url + stock_name
    for f in hkex_filings:
        if not f.is_prospectus:
            continue
        entry = by_code.setdefault(f.stock_code, {"stock_code": f.stock_code})
        prev_date = entry.get("prospectus_date", "")
        if f.date > prev_date:
            entry["prospectus_url"] = f.file_link
            entry["prospectus_date"] = f.date
            entry["prospectus_title"] = f.title
        if not entry.get("name_eng") and f.stock_name:
            entry["name_eng"] = f.stock_name

    # AAStocks → 招股期/价位/上市日/手数等
    for ipo in aast_ipos:
        entry = by_code.setdefault(ipo.stock_code, {"stock_code": ipo.stock_code})
        if ipo.name_chi and not entry.get("name_chi"):
            entry["name_chi"] = ipo.name_chi
        if ipo.industry and not entry.get("industry"):
            entry["industry"] = ipo.industry
        if ipo.grey_market_date and not entry.get("grey_market_date"):
            entry["grey_market_date"] = ipo.grey_market_date
        for fld in (
            "subscription_start_date",
            "subscription_end_date",
            "listing_date",
            "lot_size",
            "entry_fee_hkd",
        ):
            v = getattr(ipo, fld)
            if v is not None and entry.get(fld) is None:
                entry[fld] = v
        if ipo.price_low_hkd is not None and entry.get("price_range_hkd") is None:
            entry["price_range_hkd"] = [ipo.price_low_hkd, ipo.price_high_hkd or ipo.price_low_hkd]

    return by_code


def detect_events_and_update_state(
    state: State,
    combined: dict[str, dict],
    today: date,
    cfg: Config,
    *,
    dry_run: bool = False,
) -> list[tuple[str, str, dict]]:
    """对比 state 找出新事件。返回 [(stock_code, event_type, ipo_data)]。"""
    new_events: list[tuple[str, str, dict]] = []

    for stock_code, current in combined.items():
        sub_start = _parse_iso_date(current.get("subscription_start_date"))
        sub_end = _parse_iso_date(current.get("subscription_end_date"))
        list_date = _parse_iso_date(current.get("listing_date"))
        new_status = derive_status(today, sub_start, sub_end, list_date)

        prev = state.ipos.get(stock_code)
        if prev is None:
            entry = IpoEntry(
                stock_code=stock_code,
                name_chi=current.get("name_chi", ""),
                name_eng=current.get("name_eng", ""),
                industry=current.get("industry", ""),
                status=new_status,
                first_seen_at=now_iso(),
                subscription_start_date=current.get("subscription_start_date"),
                subscription_end_date=current.get("subscription_end_date"),
                grey_market_date=current.get("grey_market_date"),
                listing_date=current.get("listing_date"),
                price_range_hkd=current.get("price_range_hkd"),
                lot_size=current.get("lot_size"),
                entry_fee_hkd=current.get("entry_fee_hkd"),
                prospectus_url=current.get("prospectus_url"),
                last_updated_at=now_iso(),
            )
            if not dry_run:
                state.ipos[stock_code] = entry
            if new_status == "subscription_open":
                new_events.append((stock_code, "subscription_open", _entry_to_dict(entry)))
        else:
            updated = False
            for fld, k in [
                ("name_chi", "name_chi"),
                ("name_eng", "name_eng"),
                ("industry", "industry"),
                ("subscription_start_date", "subscription_start_date"),
                ("subscription_end_date", "subscription_end_date"),
                ("grey_market_date", "grey_market_date"),
                ("listing_date", "listing_date"),
                ("price_range_hkd", "price_range_hkd"),
                ("lot_size", "lot_size"),
                ("entry_fee_hkd", "entry_fee_hkd"),
                ("prospectus_url", "prospectus_url"),
            ]:
                v = current.get(k)
                if v is not None and getattr(prev, fld) != v:
                    setattr(prev, fld, v)
                    updated = True
            if prev.status != new_status:
                prev.status = new_status
                updated = True
            if updated:
                prev.last_updated_at = now_iso()
            # 是否需要发事件：状态变到 subscription_open 且未推过
            if new_status == "subscription_open" and "subscription_open" not in prev.events_pushed:
                new_events.append((stock_code, "subscription_open", _entry_to_dict(prev)))

    if not dry_run:
        state.last_scan_at = now_iso()

    return new_events


def _entry_to_dict(entry: IpoEntry) -> dict:
    return entry.model_dump()


def _print_summary(combined: dict[str, dict], state: State, today: date) -> None:
    table = Table(title="HK IPO Radar — current scan")
    table.add_column("Code", style="cyan", no_wrap=True)
    table.add_column("Name", style="white")
    table.add_column("Status", style="yellow")
    table.add_column("Subscription Period", style="green")
    table.add_column("Listing", style="blue")
    table.add_column("Price (HKD)", style="magenta")
    table.add_column("Prospectus", style="dim")

    for code, c in sorted(combined.items()):
        prev = state.ipos.get(code)
        # 优先用 state；否则按当前数据现场推算
        if prev:
            status = prev.status
        else:
            status = derive_status(
                today,
                _parse_iso_date(c.get("subscription_start_date")),
                _parse_iso_date(c.get("subscription_end_date")),
                _parse_iso_date(c.get("listing_date")),
            )
        sub = ""
        if c.get("subscription_start_date") or c.get("subscription_end_date"):
            sub = f"{c.get('subscription_start_date', '?')} → {c.get('subscription_end_date', '?')}"
        price = ""
        if c.get("price_range_hkd"):
            pr = c["price_range_hkd"]
            price = f"{pr[0]}-{pr[1]}" if pr[0] != pr[1] else f"{pr[0]}"
        table.add_row(
            code,
            c.get("name_chi") or c.get("name_eng") or "",
            status,
            sub,
            c.get("listing_date") or "",
            price,
            "✅" if c.get("prospectus_url") else "—",
        )

    console.print(table)


def run(cfg: Config, *, dry_run: bool = False, verbose: bool = False) -> int:
    cfg.ensure_dirs()
    state = load_state(cfg.state_file)

    today = date.today()
    log.info("Scan starting at %s, today=%s", now_iso(), today.isoformat())

    hkex_ok = aast_ok = False
    hkex_filings: list[hkex.HkexFiling] = []
    aast_ipos: list[aast.AAStocksIpo] = []

    if cfg.sources.hkex.enabled:
        try:
            hkex_filings = hkex.fetch_prospectuses(lookback_days=cfg.sources.hkex.lookback_days)
            hkex_ok = True
        except Exception as e:
            log.exception("HKEX fetch failed: %s", e)

    if cfg.sources.aastocks.enabled:
        try:
            aast_ipos = aast.fetch_upcoming_ipos(url=cfg.sources.aastocks.url)
            aast_ok = True
        except Exception as e:
            log.exception("AAStocks fetch failed: %s", e)

    if not hkex_ok and not aast_ok:
        log.error("All sources failed; not updating state.")
        return 2

    combined = merge_sources(hkex_filings, aast_ipos)
    log.info("Combined %d IPOs from sources", len(combined))

    new_events = detect_events_and_update_state(state, combined, today, cfg, dry_run=dry_run)

    _print_summary(combined, state, today)

    if new_events:
        console.print(f"\n[bold green]Detected {len(new_events)} new event(s):[/bold green]")
        for code, etype, _ in new_events:
            console.print(f"  • [cyan]{code}[/cyan] → [yellow]{etype}[/yellow]")

    if dry_run:
        console.print("\n[bold yellow]Dry run — state not modified, events not emitted.[/bold yellow]")
        return 0

    for code, etype, ipo_data in new_events:
        event = make_event(stock_code=code, event_type=etype, ipo_data=ipo_data)
        path = emit_event(cfg.events_dir, event)
        log.info("Emitted event: %s", path)

    save_state(state, cfg.state_file)
    log.info("State saved to %s", cfg.state_file)

    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="HK IPO scan: detect subscription_open events")
    parser.add_argument("--dry-run", action="store_true", help="不更新 state，不写 events")
    parser.add_argument("--verbose", "-v", action="store_true", help="DEBUG 日志")
    parser.add_argument("--config", type=str, default=None, help="config.yaml 路径")
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(message)s",
        datefmt="[%X]",
        handlers=[RichHandler(console=console, rich_tracebacks=True, show_path=False)],
    )

    cfg = load_config(args.config)
    return run(cfg, dry_run=args.dry_run, verbose=args.verbose)


if __name__ == "__main__":
    sys.exit(main())
