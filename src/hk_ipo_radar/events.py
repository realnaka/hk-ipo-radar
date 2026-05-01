"""events/ 队列：scan 写入，analyze 消费，push 标记。

文件名约定：{ISO_TS}-{stock_code}-{event_type}.json
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field


EventType = Literal[
    "subscription_open",
    "hearing_passed",         # Phase 2
    "subscription_t_minus_1", # Phase 2
    "allotment_announced",    # Phase 2
    "listing_first_day",      # Phase 2
]


EventStatus = Literal["pending", "analyzing", "ready_to_push", "pushed", "failed"]


class IpoEvent(BaseModel):
    event_id: str
    event_type: EventType
    stock_code: str
    detected_at: str
    ipo_data: dict = Field(default_factory=dict)
    status: EventStatus = "pending"
    error_msg: str | None = None


def _safe_filename(s: str) -> str:
    return s.replace(":", "").replace("/", "-").replace("+", "")


def emit_event(events_dir: Path, event: IpoEvent) -> Path:
    events_dir.mkdir(parents=True, exist_ok=True)
    filename = f"{_safe_filename(event.detected_at)}-{event.stock_code}-{event.event_type}.json"
    path = events_dir / filename
    path.write_text(event.model_dump_json(indent=2), encoding="utf-8")
    return path


def list_pending_events(events_dir: Path) -> list[tuple[Path, IpoEvent]]:
    if not events_dir.exists():
        return []
    out: list[tuple[Path, IpoEvent]] = []
    for p in sorted(events_dir.glob("*.json")):
        if p.parent.name in ("done", "failed"):
            continue
        try:
            event = IpoEvent.model_validate_json(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        if event.status in ("pending", "ready_to_push", "analyzing"):
            out.append((p, event))
    return out


def update_event(path: Path, event: IpoEvent) -> None:
    path.write_text(event.model_dump_json(indent=2), encoding="utf-8")


def archive_event(path: Path, target: Literal["done", "failed"], events_dir: Path) -> Path:
    target_dir = events_dir / target
    target_dir.mkdir(parents=True, exist_ok=True)
    new_path = target_dir / path.name
    path.rename(new_path)
    return new_path


def make_event_id(stock_code: str, event_type: EventType, detected_at: str) -> str:
    return f"{detected_at}-{stock_code}-{event_type}"


def make_event(
    stock_code: str,
    event_type: EventType,
    ipo_data: dict,
    detected_at: str | None = None,
) -> IpoEvent:
    ts = detected_at or datetime.now().astimezone().isoformat(timespec="seconds")
    return IpoEvent(
        event_id=make_event_id(stock_code, event_type, ts),
        event_type=event_type,
        stock_code=stock_code,
        detected_at=ts,
        ipo_data=ipo_data,
    )
