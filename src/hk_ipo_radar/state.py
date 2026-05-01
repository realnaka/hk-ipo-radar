"""state.json 读写层。维护"已经看到过哪些 IPO、各自处于什么状态、推过哪些事件"。"""

from __future__ import annotations

import json
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal, Optional

from pydantic import BaseModel, Field


IpoStatus = Literal[
    "pre_listing",          # 已递表，未聆讯
    "hearing_passed",       # 已聆讯
    "subscription_open",    # 招股中 ★ MVP 推送触发点
    "subscription_closed",  # 招股已截止
    "listed",               # 已上市
    "unknown",
]


class IpoEntry(BaseModel):
    stock_code: str
    name_chi: str = ""
    name_eng: str = ""
    industry: str = ""
    status: IpoStatus = "unknown"
    first_seen_at: str
    subscription_start_date: Optional[str] = None  # YYYY-MM-DD
    subscription_end_date: Optional[str] = None
    grey_market_date: Optional[str] = None
    listing_date: Optional[str] = None
    price_range_hkd: Optional[list[float]] = None
    lot_size: Optional[int] = None
    entry_fee_hkd: Optional[float] = None
    prospectus_url: Optional[str] = None
    prospectus_local_path: Optional[str] = None
    report_path: Optional[str] = None
    lark_doc_url: Optional[str] = None
    events_pushed: list[str] = Field(default_factory=list)
    last_updated_at: str


class State(BaseModel):
    version: int = 1
    last_scan_at: Optional[str] = None
    ipos: dict[str, IpoEntry] = Field(default_factory=dict)


def now_iso() -> str:
    return datetime.now(tz=timezone.utc).astimezone().isoformat(timespec="seconds")


def load_state(path: Path) -> State:
    if not path.exists():
        return State()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return State.model_validate(raw)
    except Exception:
        backup = path.with_suffix(f".bak.{int(datetime.now().timestamp())}.json")
        shutil.copy2(path, backup)
        return State()


def save_state(state: State, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(
        state.model_dump_json(indent=2, exclude_none=False),
        encoding="utf-8",
    )
    tmp.replace(path)
