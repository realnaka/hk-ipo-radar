"""飞书群机器人 webhook 推送。

支持：
- interactive card（富文本卡片）
- 签名校验（如群机器人开了 secret）
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import time
from typing import Any

import httpx
from tenacity import retry, stop_after_attempt, wait_exponential


log = logging.getLogger(__name__)


def _gen_signature(timestamp: int, secret: str) -> str:
    string_to_sign = f"{timestamp}\n{secret}"
    h = hmac.new(string_to_sign.encode("utf-8"), digestmod=hashlib.sha256).digest()
    return base64.b64encode(h).decode("utf-8")


def _build_subscription_open_card(
    report_meta: dict,
    report_path: str | None = None,
    doc_url: str | None = None,
    doc_share_warning: str | None = None,
) -> dict:
    """构造"招股启动"卡片。

    doc_url:
        飞书云文档完整报告链接。提供时，卡片会带"📄 查看完整报告"主按钮。
    doc_share_warning:
        文档已建好但权限设置失败时给出的可读说明（None 表示一切正常）。
    """
    code = report_meta.get("stock_code", "?")
    name = report_meta.get("name_chi") or report_meta.get("name_eng") or code
    one_liner = report_meta.get("one_liner") or "—"

    # 招股期/价格/市值
    sub_start = report_meta.get("subscription_start_date") or "?"
    sub_end = report_meta.get("subscription_end_date") or "?"
    price_text = "—"
    pr = report_meta.get("price_range_hkd")
    if pr and isinstance(pr, list) and len(pr) >= 1:
        price_text = (
            f"HK${pr[0]}-{pr[1]}" if len(pr) > 1 and pr[0] != pr[1] else f"HK${pr[0]}"
        )

    cap_yi = report_meta.get("target_market_cap_hkd_yi")
    cap_text = f"HK${cap_yi}亿" if cap_yi else "—"

    pe_implied = report_meta.get("implied_pe")
    pe_peer = report_meta.get("peer_avg_pe")
    pe_text = "—"
    if pe_implied is not None and pe_peer is not None:
        pe_text = f"{pe_implied}x（同业均值 {pe_peer}x）"
    elif pe_implied is not None:
        pe_text = f"{pe_implied}x"

    verdict = report_meta.get("verdict") or "—"
    basic = report_meta.get("basic_score") or "—"
    valuation = report_meta.get("valuation_score") or "—"
    sentiment = report_meta.get("sentiment") or "—"

    risks = report_meta.get("top_3_risks") or []
    if isinstance(risks, str):
        risks = [risks]
    risks_text = "\n".join(f"• {r}" for r in risks[:3]) or "—"

    # 卡片色调按打新建议变化
    template_color = {
        "必打": "red",
        "可打": "blue",
        "观望": "yellow",
        "不打": "grey",
    }.get(verdict, "blue")

    title = f"🆕 招股启动 | {name} ({code}.HK)"

    elements: list[dict[str, Any]] = [
        {
            "tag": "div",
            "fields": [
                {"is_short": True, "text": {"tag": "lark_md", "content": f"**📅 招股期**\n{sub_start} 至 {sub_end}"}},
                {"is_short": True, "text": {"tag": "lark_md", "content": f"**💰 招股价**\n{price_text}"}},
                {"is_short": True, "text": {"tag": "lark_md", "content": f"**🏷️ 市值（最高）**\n{cap_text}"}},
                {"is_short": True, "text": {"tag": "lark_md", "content": f"**📊 隐含 PE**\n{pe_text}"}},
            ],
        },
        {"tag": "hr"},
        {
            "tag": "div",
            "text": {
                "tag": "lark_md",
                "content": (
                    f"**🤖 综合建议：{verdict}**\n\n"
                    f"**基本面 {basic} · 估值 {valuation} · 情绪 {sentiment}**\n\n"
                    f"{one_liner}"
                ),
            },
        },
        {"tag": "hr"},
        {
            "tag": "div",
            "text": {"tag": "lark_md", "content": f"**⚠️ 主要风险**\n{risks_text}"},
        },
    ]

    if doc_url:
        elements.append({"tag": "hr"})
        elements.append({
            "tag": "action",
            "actions": [
                {
                    "tag": "button",
                    "text": {"tag": "plain_text", "content": "📄 查看完整报告"},
                    "type": "primary",
                    "url": doc_url,
                    "multi_url": {
                        "url": doc_url,
                        "android_url": doc_url,
                        "ios_url": doc_url,
                        "pc_url": doc_url,
                    },
                }
            ],
        })
        if doc_share_warning:
            elements.append({
                "tag": "note",
                "elements": [
                    {
                        "tag": "plain_text",
                        "content": f"⚠️ {doc_share_warning}",
                    }
                ],
            })
    elif report_path:
        elements.append({
            "tag": "note",
            "elements": [
                {"tag": "plain_text", "content": f"📄 完整报告（本地）：{report_path}"}
            ],
        })

    elements.append({
        "tag": "note",
        "elements": [{"tag": "plain_text", "content": "⚠️ AI 生成，仅供研究参考，不构成投资建议"}],
    })

    return {
        "msg_type": "interactive",
        "card": {
            "header": {
                "template": template_color,
                "title": {"tag": "plain_text", "content": title},
            },
            "elements": elements,
        },
    }


def _build_text_message(text: str) -> dict:
    return {"msg_type": "text", "content": {"text": text}}


@retry(stop=stop_after_attempt(3), wait=wait_exponential(min=2, max=15))
def _post_webhook(url: str, payload: dict) -> dict:
    with httpx.Client(timeout=15) as client:
        resp = client.post(url, json=payload)
        resp.raise_for_status()
        return resp.json()


def send_card(
    webhook_url: str,
    report_meta: dict,
    *,
    secret: str = "",
    report_path: str | None = None,
    doc_url: str | None = None,
    doc_share_warning: str | None = None,
) -> dict:
    """发送富文本卡片。如果 secret 非空则带签名。

    doc_url 提供时，卡片会有"📄 查看完整报告"主按钮指向飞书云文档。
    """
    if not webhook_url or "REPLACE_ME" in webhook_url:
        raise ValueError("Feishu webhook URL not configured")

    payload = _build_subscription_open_card(
        report_meta,
        report_path=report_path,
        doc_url=doc_url,
        doc_share_warning=doc_share_warning,
    )
    if secret:
        ts = int(time.time())
        payload["timestamp"] = str(ts)
        payload["sign"] = _gen_signature(ts, secret)

    log.info("Sending Feishu card to %s...", webhook_url[:60])
    return _post_webhook(webhook_url, payload)


def send_text(webhook_url: str, text: str, *, secret: str = "") -> dict:
    if not webhook_url or "REPLACE_ME" in webhook_url:
        raise ValueError("Feishu webhook URL not configured")
    payload = _build_text_message(text)
    if secret:
        ts = int(time.time())
        payload["timestamp"] = str(ts)
        payload["sign"] = _gen_signature(ts, secret)
    return _post_webhook(webhook_url, payload)
