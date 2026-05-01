"""配置加载层。统一从 ~/.hk-ipo-radar/config.yaml 读取，缺失字段走默认值。"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml


DEFAULT_CONFIG_PATH = Path.home() / ".hk-ipo-radar" / "config.yaml"
DEFAULT_WORK_DIR = Path.home() / ".hk-ipo-radar"


@dataclass
class CursorConfig:
    binary: str = "agent"
    model: str = "sonnet-4"
    timeout_sec: int = 900
    trust: bool = True
    force: bool = True


@dataclass
class FeishuConfig:
    webhook_url: str = ""
    webhook_secret: str = ""


@dataclass
class LarkDocConfig:
    """飞书云文档集成配置。

    enabled=False 时 push.py 跳过文档创建，卡片只附本地路径（与历史行为一致）。
    """

    enabled: bool = True
    binary: str = "lark-cli"
    # 创建文档身份：bot（推荐，无 token 过期）/ user（owner 是你自己）
    identity: str = "bot"
    # 修改公开权限身份。空字符串 → 沿用 identity；
    # 推荐组合：identity=bot + share_identity=user
    #   bot 创建后会顺带给 cli user full_access，user 借自身 drive:drive scope 改权限。
    share_identity: str = ""
    # tenant_readable | none
    share_strategy: str = "tenant_readable"
    # 可选：把文档丢进指定文件夹（避免 owner 个人空间堆积）
    folder_token: str = ""
    title_template: str = "{name} ({stock_code}.HK) 招股分析 | {sub_start}~{sub_end}"

    @property
    def effective_share_identity(self) -> str:
        return self.share_identity or self.identity


@dataclass
class HkexSourceConfig:
    enabled: bool = True
    lookback_days: int = 30


@dataclass
class AAStocksSourceConfig:
    enabled: bool = True
    url: str = "https://www.aastocks.com/sc/stocks/market/ipo/upcomingipo/main-board"


@dataclass
class SourcesConfig:
    hkex: HkexSourceConfig = field(default_factory=HkexSourceConfig)
    aastocks: AAStocksSourceConfig = field(default_factory=AAStocksSourceConfig)


@dataclass
class PushConfig:
    dedupe_by_event: bool = True
    notify_on_total_failure: bool = True


@dataclass
class Config:
    work_dir: Path = DEFAULT_WORK_DIR
    cursor: CursorConfig = field(default_factory=CursorConfig)
    feishu: FeishuConfig = field(default_factory=FeishuConfig)
    lark_doc: LarkDocConfig = field(default_factory=LarkDocConfig)
    sources: SourcesConfig = field(default_factory=SourcesConfig)
    push: PushConfig = field(default_factory=PushConfig)
    log_retention_days: int = 30

    @property
    def state_file(self) -> Path:
        return self.work_dir / "state.json"

    @property
    def prospectus_dir(self) -> Path:
        return self.work_dir / "prospectus"

    @property
    def reports_dir(self) -> Path:
        return self.work_dir / "reports"

    @property
    def events_dir(self) -> Path:
        return self.work_dir / "events"

    @property
    def events_done_dir(self) -> Path:
        return self.events_dir / "done"

    @property
    def events_failed_dir(self) -> Path:
        return self.events_dir / "failed"

    @property
    def logs_dir(self) -> Path:
        return self.work_dir / "logs"

    def ensure_dirs(self) -> None:
        for d in (
            self.work_dir,
            self.prospectus_dir,
            self.reports_dir,
            self.events_dir,
            self.events_done_dir,
            self.events_failed_dir,
            self.logs_dir,
        ):
            d.mkdir(parents=True, exist_ok=True)


def _coerce_path(p: Any) -> Path:
    if isinstance(p, Path):
        return p
    return Path(os.path.expanduser(str(p)))


def load_config(path: Path | None = None) -> Config:
    """读取 yaml 配置；缺失字段 fallback 到默认值。"""
    cfg_path = path or DEFAULT_CONFIG_PATH
    raw: dict = {}
    if cfg_path.exists():
        with cfg_path.open("r", encoding="utf-8") as f:
            raw = yaml.safe_load(f) or {}

    cursor_raw = raw.get("cursor") or {}
    feishu_raw = raw.get("feishu") or {}
    lark_doc_raw = raw.get("lark_doc") or {}
    sources_raw = raw.get("sources") or {}
    hkex_raw = sources_raw.get("hkex") or {}
    aast_raw = sources_raw.get("aastocks") or {}
    push_raw = raw.get("push") or {}

    return Config(
        work_dir=_coerce_path(raw.get("work_dir") or DEFAULT_WORK_DIR),
        cursor=CursorConfig(
            binary=cursor_raw.get("binary", "agent"),
            model=cursor_raw.get("model", "sonnet-4"),
            timeout_sec=int(cursor_raw.get("timeout_sec", 900)),
            trust=bool(cursor_raw.get("trust", True)),
            force=bool(cursor_raw.get("force", True)),
        ),
        feishu=FeishuConfig(
            webhook_url=feishu_raw.get("webhook_url", ""),
            webhook_secret=feishu_raw.get("webhook_secret", ""),
        ),
        lark_doc=LarkDocConfig(
            enabled=bool(lark_doc_raw.get("enabled", True)),
            binary=lark_doc_raw.get("binary", "lark-cli"),
            identity=lark_doc_raw.get("identity", "bot"),
            share_identity=lark_doc_raw.get("share_identity", ""),
            share_strategy=lark_doc_raw.get("share_strategy", "tenant_readable"),
            folder_token=lark_doc_raw.get("folder_token", ""),
            title_template=lark_doc_raw.get(
                "title_template",
                "{name} ({stock_code}.HK) 招股分析 | {sub_start}~{sub_end}",
            ),
        ),
        sources=SourcesConfig(
            hkex=HkexSourceConfig(
                enabled=bool(hkex_raw.get("enabled", True)),
                lookback_days=int(hkex_raw.get("lookback_days", 30)),
            ),
            aastocks=AAStocksSourceConfig(
                enabled=bool(aast_raw.get("enabled", True)),
                url=aast_raw.get(
                    "url",
                    "https://www.aastocks.com/sc/stocks/market/ipo/upcomingipo/main-board",
                ),
            ),
        ),
        push=PushConfig(
            dedupe_by_event=bool(push_raw.get("dedupe_by_event", True)),
            notify_on_total_failure=bool(push_raw.get("notify_on_total_failure", True)),
        ),
        log_retention_days=int(raw.get("log_retention_days", 30)),
    )
