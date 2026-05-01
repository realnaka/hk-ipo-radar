"""AAStocks 港股 IPO 列表抓取。

提供"招股期内"的结构化字段（招股期、招股价、入场费、手数）等 HKEX 不直接给的数据。
有两个相关页面：
- /sc/stocks/market/ipo/upcomingipo/main-board   即将上市/招股中
- /sc/stocks/market/ipo/listednewipo/main-board  已上市新股

简体中文版页面相对稳定，HTML 表格易解析。
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Optional

import httpx
from bs4 import BeautifulSoup
from tenacity import retry, stop_after_attempt, wait_exponential


USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0.0.0 Safari/537.36"
)

DEFAULT_UPCOMING_URL = "https://www.aastocks.com/sc/stocks/market/ipo/upcomingipo/main-board"


log = logging.getLogger(__name__)


@dataclass
class AAStocksIpo:
    """AAStocks 一只 IPO 的结构化字段。"""
    stock_code: str
    name_chi: str = ""
    name_eng: str = ""
    industry: str = ""
    subscription_start_date: Optional[str] = None  # YYYY-MM-DD
    subscription_end_date: Optional[str] = None
    grey_market_date: Optional[str] = None         # 暗盘日期
    listing_date: Optional[str] = None
    price_low_hkd: Optional[float] = None
    price_high_hkd: Optional[float] = None
    lot_size: Optional[int] = None
    entry_fee_hkd: Optional[float] = None
    raw_row: dict | None = None  # 原始字段，便于调试


def _parse_date_chinese(s: str) -> Optional[str]:
    """支持 'YYYY/MM/DD' / 'YYYY-MM-DD' / 'MM/DD' 等格式。"""
    s = s.strip()
    if not s or s in ("-", "--"):
        return None
    # YYYY/MM/DD or YYYY-MM-DD
    m = re.match(r"(\d{4})[\-/](\d{1,2})[\-/](\d{1,2})", s)
    if m:
        y, mo, d = m.groups()
        return f"{y}-{mo.zfill(2)}-{d.zfill(2)}"
    # MM/DD or M/D — ambiguous year, skip
    return None


def _parse_price_range(s: str) -> tuple[Optional[float], Optional[float]]:
    """解析 '50.00-60.00' / 'HK$50-60' / '50' 这类区间字符串。"""
    if not s:
        return None, None
    # 去掉货币符号、逗号
    cleaned = re.sub(r"[^\d\.\-]", " ", s).strip()
    nums = re.findall(r"\d+\.?\d*", cleaned)
    if not nums:
        return None, None
    if len(nums) == 1:
        v = float(nums[0])
        return v, v
    return float(nums[0]), float(nums[1])


def _parse_int(s: str) -> Optional[int]:
    if not s:
        return None
    cleaned = re.sub(r"[^\d]", "", s)
    if not cleaned:
        return None
    return int(cleaned)


def _parse_float(s: str) -> Optional[float]:
    if not s:
        return None
    cleaned = re.sub(r"[^\d\.]", "", s)
    if not cleaned:
        return None
    try:
        return float(cleaned)
    except ValueError:
        return None


def _extract_stock_code(s: str) -> str:
    """从 '02097.HK' / '02097' / '蜜雪冰城 (02097)' 等文本中提取代号。"""
    m = re.search(r"\b(\d{4,5})\b", s)
    if m:
        return m.group(1).zfill(5)
    return ""


@retry(stop=stop_after_attempt(3), wait=wait_exponential(min=2, max=10))
def _fetch_html(url: str) -> str:
    headers = {
        "User-Agent": USER_AGENT,
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    }
    with httpx.Client(headers=headers, follow_redirects=True, timeout=30) as client:
        resp = client.get(url)
        resp.raise_for_status()
        # AAStocks 简体页面是 UTF-8
        resp.encoding = resp.encoding or "utf-8"
        return resp.text


def _normalize_header(s: str) -> str:
    """去掉表头里的箭头、空格、各种分隔符，便于匹配。"""
    return re.sub(r"[▲▼\s/／、,，]+", "", s)


def _split_name_and_code(cell: str) -> tuple[str, str]:
    """从 '天星医疗 01609.HK' / '01609 天星医疗' 这种文本拆出 (name, code)。"""
    code = _extract_stock_code(cell)
    name = re.sub(r"\b\d{4,5}(\.HK)?\b", "", cell, flags=re.IGNORECASE)
    name = re.sub(r"\s+", " ", name).strip()
    return name, code


def _parse_upcoming_table(html: str) -> list[AAStocksIpo]:
    """解析 AAStocks 即将招股表格。

    AAStocks 当前表头形如：`公司名称▼/代号▼ | 行业 | 招股价 | 每手股数 | 入场费 |
                          招股截止日 | 暗盘日期▼ | 上市日期▲`
    其中"公司名称/代号"是同一格（例：`天星医疗 01609.HK`）。
    """
    soup = BeautifulSoup(html, "lxml")

    out: list[AAStocksIpo] = []

    for table in soup.find_all("table"):
        head_cells: list[str] = []
        thead = table.find("thead")
        if thead:
            head_cells = [c.get_text(" ", strip=True) for c in thead.find_all(["th", "td"])]
        else:
            first_row = table.find("tr")
            if first_row:
                head_cells = [c.get_text(" ", strip=True) for c in first_row.find_all(["th", "td"])]

        # 必要条件：表头某列同时含"公司名称"+"代号"（或仅"代号"，或单独"公司"）
        norm_heads = [_normalize_header(h) for h in head_cells]
        head_joined = "|".join(norm_heads)
        if not any(k in head_joined for k in ("代号", "代號", "代碼", "Code", "公司名称", "公司名稱")):
            continue

        idx: dict[str, int] = {}
        for i, h in enumerate(norm_heads):
            if not h:
                continue
            if any(k in h for k in ("公司名称代号", "公司名稱代號", "公司名称代碼", "公司名稱代碼")):
                idx["name_and_code"] = i
            elif "代号" in h or "代號" in h or "代碼" in h or "Code" in h:
                idx.setdefault("code", i)
            elif "公司" in h or "名称" in h or "名稱" in h or "Name" in h:
                idx.setdefault("name", i)
            elif "行业" in h or "行業" in h or "Industry" in h:
                idx["industry"] = i
            elif "招股期" in h or "认购期" in h or "認購期" in h:
                idx["subscription_period"] = i
            elif "招股截止" in h or "截止日" in h:
                idx["subscription_end"] = i
            elif "招股开始" in h or "招股開始" in h or "起始日" in h:
                idx["subscription_start"] = i
            elif "招股价" in h or "招股價" in h or "Price" in h:
                idx["price"] = i
            elif "上市日" in h or "挂牌" in h or "掛牌" in h or "Listing" in h:
                idx["listing"] = i
            elif "每手" in h or "Lot" in h:
                idx["lot"] = i
            elif "入场费" in h or "入場費" in h or "Entry" in h:
                idx["entry"] = i
            elif "暗盘" in h or "暗盤" in h or "Grey" in h:
                idx["grey_market"] = i

        if "code" not in idx and "name_and_code" not in idx:
            continue

        for row in table.find_all("tr"):
            cells = [c.get_text(" ", strip=True) for c in row.find_all(["td", "th"])]
            if not cells:
                continue

            stock_code = ""
            name_chi = ""
            if "name_and_code" in idx and idx["name_and_code"] < len(cells):
                name_chi, stock_code = _split_name_and_code(cells[idx["name_and_code"]])
            elif "code" in idx and idx["code"] < len(cells):
                stock_code = _extract_stock_code(cells[idx["code"]])
                if "name" in idx and idx["name"] < len(cells):
                    name_chi = cells[idx["name"]]
            if not stock_code:
                continue

            ipo = AAStocksIpo(
                stock_code=stock_code,
                name_chi=name_chi,
                raw_row={h: cells[i] for i, h in enumerate(head_cells) if i < len(cells)},
            )

            if "industry" in idx and idx["industry"] < len(cells):
                ipo.industry = cells[idx["industry"]]
            if "subscription_period" in idx and idx["subscription_period"] < len(cells):
                sub = cells[idx["subscription_period"]]
                parts = re.split(r"\s*[-至到~]\s*", sub)
                if len(parts) >= 1:
                    ipo.subscription_start_date = _parse_date_chinese(parts[0])
                if len(parts) >= 2:
                    ipo.subscription_end_date = _parse_date_chinese(parts[1])
            if "subscription_start" in idx and idx["subscription_start"] < len(cells):
                ipo.subscription_start_date = _parse_date_chinese(cells[idx["subscription_start"]])
            if "subscription_end" in idx and idx["subscription_end"] < len(cells):
                ipo.subscription_end_date = _parse_date_chinese(cells[idx["subscription_end"]])
            if "price" in idx and idx["price"] < len(cells):
                low, high = _parse_price_range(cells[idx["price"]])
                ipo.price_low_hkd = low
                ipo.price_high_hkd = high
            if "listing" in idx and idx["listing"] < len(cells):
                ipo.listing_date = _parse_date_chinese(cells[idx["listing"]])
            if "lot" in idx and idx["lot"] < len(cells):
                ipo.lot_size = _parse_int(cells[idx["lot"]])
            if "entry" in idx and idx["entry"] < len(cells):
                ipo.entry_fee_hkd = _parse_float(cells[idx["entry"]])
            if "grey_market" in idx and idx["grey_market"] < len(cells):
                ipo.grey_market_date = _parse_date_chinese(cells[idx["grey_market"]])

            out.append(ipo)

    # 去重（同一只 IPO 可能在多个表格出现）
    dedup: dict[str, AAStocksIpo] = {}
    for ipo in out:
        existing = dedup.get(ipo.stock_code)
        if existing is None:
            dedup[ipo.stock_code] = ipo
        else:
            for fld in (
                "name_chi", "industry",
                "subscription_start_date", "subscription_end_date",
                "listing_date", "grey_market_date",
                "price_low_hkd", "price_high_hkd", "lot_size", "entry_fee_hkd",
            ):
                if not getattr(existing, fld) and getattr(ipo, fld):
                    setattr(existing, fld, getattr(ipo, fld))
    return list(dedup.values())


def fetch_upcoming_ipos(url: str = DEFAULT_UPCOMING_URL) -> list[AAStocksIpo]:
    """抓 AAStocks 即将招股表格。失败抛异常。"""
    log.info("AAStocks: fetching %s", url)
    html = _fetch_html(url)
    ipos = _parse_upcoming_table(html)
    log.info("AAStocks: parsed %d IPOs", len(ipos))
    return ipos
