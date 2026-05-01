"""HKEX 官方 JSON API 客户端。

参考 simonplmak-cloud/hkex-filing-scraper 实现两步走流程：
1. POST 表单到 titlesearch.xhtml 设置 session 日期范围（拿 ViewState）
2. GET titleSearchServlet.do 拿 JSON

我们关心的过滤目标：招股章程 (Prospectus) + 聆讯后资料集 (Post Hearing Information Pack, PHIP)
策略：拉最近 lookback_days 的所有 filings，客户端按 TITLE/LONG_TEXT 关键词过滤
"""

from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Iterable

import httpx
from bs4 import BeautifulSoup
from tenacity import retry, stop_after_attempt, wait_exponential


HKEX_BASE_URL = "https://www1.hkexnews.hk"
HKEX_SEARCH_PAGE = f"{HKEX_BASE_URL}/search/titlesearch.xhtml"
HKEX_API_ENDPOINT = f"{HKEX_BASE_URL}/search/titleSearchServlet.do"

USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0.0.0 Safari/537.36"
)

# 标题里要含的关键词（任一）
PROSPECTUS_TITLE_KEYWORDS = (
    "prospectus",
    "招股章程",
    "post hearing",
    "post-hearing",
    "phip",
    "聆讯后",
    "聆訊後",
)

# LONG_TEXT 必须含的发行人类型（白名单）— 只关心股票型新股
EQUITY_LONG_TEXT_HINTS = (
    "equity issuer",
    "new listing",
)

# LONG_TEXT 黑名单（基金 / 债券 / 衍生品 / 延迟公告）
EXCLUDE_LONG_TEXT_HINTS = (
    "authorised collective investment",
    "debt and structured",
    "delay in dispatch",
    "delay in despatch",
)

# TITLE 黑名单（补充章程、延迟通告、修订通告等）
EXCLUDE_TITLE_HINTS = (
    "supplementary",
    "supplement to",
    "amendments to the prospectus",
    "delay in dispatch",
    "delay in despatch",
    "product key facts",
)


log = logging.getLogger(__name__)


@dataclass
class HkexFiling:
    """HKEX 单条 filing 元数据。"""
    date: str            # YYYY-MM-DD
    stock_code: str      # 5 digit, e.g. "02097"
    stock_name: str
    title: str
    file_link: str       # absolute URL to PDF
    long_text: str = ""  # category, e.g. "Listing Documents - [Equity Issuer]"

    @property
    def is_prospectus(self) -> bool:
        """是否为我们关心的"新股 IPO 招股章程"。

        条件（全部满足）：
        - title 含 prospectus / 招股章程 / PHIP / 聆讯后 之一
        - long_text 含 "Equity Issuer" 或 "New Listing"
        - title 不含补充/延迟/修订/产品资料关键词
        - long_text 不含基金/债券/延迟黑名单
        - stock_code 单一（不含 <br/> 分隔的多代号）
        """
        title_l = self.title.lower()
        lt_l = self.long_text.lower()

        if "<br" in self.stock_code.lower() or "/" in self.stock_code:
            return False

        if not any(kw in title_l for kw in PROSPECTUS_TITLE_KEYWORDS):
            return False

        if any(b in title_l for b in EXCLUDE_TITLE_HINTS):
            return False

        if any(b in lt_l for b in EXCLUDE_LONG_TEXT_HINTS):
            return False

        if not any(kw in lt_l for kw in EQUITY_LONG_TEXT_HINTS):
            return False

        return True


def _parse_record(record: dict) -> HkexFiling:
    date_time = record.get("DATE_TIME", "")
    date_part = ""
    if date_time:
        # HKEX returns DD/MM/YYYY HH:MM
        try:
            d, *_ = date_time.split(" ")
            day, month, year = d.split("/")
            date_part = f"{year}-{month.zfill(2)}-{day.zfill(2)}"
        except Exception:
            date_part = date_time

    raw_code = (record.get("STOCK_CODE") or "").split(" ")[0].strip()
    raw_name = (record.get("STOCK_NAME") or "").strip()

    file_link = record.get("FILE_LINK", "")
    if file_link.startswith("/"):
        file_link = HKEX_BASE_URL + file_link

    title = (record.get("TITLE") or "").replace("&amp;", "&").replace("&#39;", "'")
    long_text = (record.get("LONG_TEXT") or "").replace("&amp;", "&")

    return HkexFiling(
        date=date_part,
        stock_code=raw_code.zfill(5) if raw_code.isdigit() else raw_code,
        stock_name=re.sub(r"\s+", " ", raw_name).strip(),
        title=re.sub(r"\s+", " ", title).strip(),
        file_link=file_link,
        long_text=re.sub(r"\s+", " ", long_text).strip(),
    )


@retry(stop=stop_after_attempt(3), wait=wait_exponential(min=2, max=15))
def _establish_session(client: httpx.Client, date_from: str, date_to: str) -> None:
    """先 GET 拿 ViewState + form action，再 POST 设置日期范围。"""
    resp = client.get(
        HKEX_SEARCH_PAGE,
        params={
            "sortDir": "0",
            "sortByRecordDate": "on",
            "searchType": "0",
            "category": "0",
            "t1code": "-2",
            "t2Gcode": "-2",
            "t2code": "-2",
            "documentType": "-1",
            "rowRange": "0",
            "lang": "EN",
        },
        timeout=30,
    )
    resp.raise_for_status()

    soup = BeautifulSoup(resp.text, "html.parser")
    vs_el = soup.find("input", {"name": "javax.faces.ViewState"})
    view_state = vs_el["value"] if vs_el else ""
    form_el = soup.find("form")
    form_action = form_el.get("action", "") if form_el else ""
    submit_url = (
        f"{HKEX_BASE_URL}{form_action}" if form_action.startswith("/") else form_action
    )

    if not submit_url:
        raise RuntimeError("Unable to locate HKEX search form action")

    client.post(
        submit_url,
        data={
            "j_idt10": "j_idt10",
            "j_idt10:loadMoreRange": "100",
            "javax.faces.ViewState": view_state,
            "from": date_from,
            "to": date_to,
        },
        timeout=30,
    )


@retry(stop=stop_after_attempt(3), wait=wait_exponential(min=2, max=15))
def _fetch_chunk(
    client: httpx.Client,
    date_from: str,
    date_to: str,
    row_range: int,
) -> tuple[list[dict], bool]:
    """单次 GET 拉一页 records。返回 (records, has_next)。"""
    resp = client.get(
        HKEX_API_ENDPOINT,
        params={
            "sortDir": "0",
            "sortByOptions": "DateTime",
            "category": "0",
            "market": "SEHK",
            "stockId": "-1",
            "documentType": "-1",
            "fromDate": date_from,
            "toDate": date_to,
            "title": "",
            "searchType": "0",
            "t1code": "-2",
            "t2Gcode": "-2",
            "t2code": "-2",
            "rowRange": str(row_range),
            "lang": "E",
        },
        headers={
            "Accept": "application/json, text/javascript, */*; q=0.01",
            "Referer": HKEX_SEARCH_PAGE,
            "X-Requested-With": "XMLHttpRequest",
        },
        timeout=120,
    )
    resp.raise_for_status()
    data = resp.json()
    raw_result = data.get("result", "null")
    if not raw_result or raw_result == "null":
        return [], False
    records = json.loads(raw_result)
    has_next = bool(data.get("hasNextRow", False))
    return records, has_next


def fetch_recent_filings(lookback_days: int = 14) -> list[HkexFiling]:
    """拉过去 N 天的全部 filings（无类别过滤）。"""
    today = datetime.now()
    date_from = today - timedelta(days=lookback_days)
    df = date_from.strftime("%Y%m%d")
    dt = today.strftime("%Y%m%d")

    headers = {
        "User-Agent": USER_AGENT,
        "Accept-Language": "en-US,en;q=0.9",
    }
    with httpx.Client(headers=headers, follow_redirects=True) as client:
        log.info("HKEX: establishing session for %s -> %s", df, dt)
        _establish_session(client, df, dt)

        all_records: list[dict] = []
        chunk_size = 5000
        fetched = 0
        api_total: int | None = None

        while True:
            row_range = fetched + chunk_size
            log.info("HKEX: fetching rowRange=%s", row_range)
            records, has_next = _fetch_chunk(client, df, dt, row_range)
            if not records:
                break

            if api_total is None:
                api_total = int(records[0].get("TOTAL_COUNT", "0") or 0)

            new_records = records[fetched:]
            all_records.extend(new_records)
            fetched = len(records)

            if not has_next:
                break
            if api_total and fetched >= api_total:
                break
            time.sleep(0.5)

    parsed = [_parse_record(r) for r in all_records]
    log.info("HKEX: parsed %d filings (total claimed %s)", len(parsed), api_total)
    return parsed


def fetch_prospectuses(lookback_days: int = 14) -> list[HkexFiling]:
    """只拉招股章程类（招股章程 / 聆讯后资料集）。"""
    all_filings = fetch_recent_filings(lookback_days=lookback_days)
    prospectuses = [f for f in all_filings if f.is_prospectus]
    log.info("HKEX: %d prospectuses out of %d filings", len(prospectuses), len(all_filings))
    return prospectuses


def latest_prospectus_per_stock(filings: Iterable[HkexFiling]) -> dict[str, HkexFiling]:
    """对每个 stock_code 取最新一份招股章程（同一只 IPO 可能有 PHIP 和正式 prospectus 两份）。"""
    out: dict[str, HkexFiling] = {}
    for f in filings:
        existing = out.get(f.stock_code)
        if existing is None or f.date > existing.date:
            out[f.stock_code] = f
    return out
