"""lark_doc.py — 把分析报告 Markdown 上传成飞书云文档，并设置共享权限。

依赖外部 `lark-cli`（https://github.com/larksuite/cli）。lark-cli 没装或 token
失效时，本模块的 publish_report() 会抛 LarkDocError；上层 push 流程应当 graceful
降级，仍然把卡片推到飞书群（只是不带文档链接）。

设计要点：
- bot 身份 (`--as bot`) 调 `docs +create`：自动用 appId/appSecret 拿 tenant_access_token，
  无需用户 OAuth login。文档 owner 是 bot，但 lark-cli 会顺手把当前 cli user 加成
  full_access，方便人工兜底。
- 文档创建后，调 `lark-cli api PATCH /open-apis/drive/v2/permissions/{token}/public`
  把 link_share_entity 改成 `tenant_readable`（组织内任何人凭链接可读）。这个 API
  lark-cli 没封装 shortcut，但 generic `api` 通道可以用。
- PATCH public 失败时记 warning 但不抛错——文档已建好且 owner 默认有 view 权限，
  用户拿到链接后还能手动设置。
"""

from __future__ import annotations

import json
import logging
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any


log = logging.getLogger(__name__)


# 飞书 Markdown 单文档建议上限（粗略估算）：100KB 内体验最佳。
MAX_MARKDOWN_BYTES = 100 * 1024
# 在 frontmatter 之外的正文最多保留多少字符（防止极端长文）。
MAX_BODY_CHARS = 80_000


class LarkDocError(RuntimeError):
    """lark-cli 调用失败的统一异常。"""


@dataclass
class PublishedDoc:
    doc_token: str
    doc_url: str
    public_share_set: bool  # 是否成功改成"组织内任何人可读"
    public_share_error: str | None  # 改 public 失败时的原因（仅供日志）


# ---------------------------------------------------------------------------
# 内部工具
# ---------------------------------------------------------------------------


def _ensure_lark_cli(binary: str = "lark-cli") -> str:
    """确认 lark-cli 可执行。返回二进制绝对路径。"""
    path = shutil.which(binary)
    if not path:
        raise LarkDocError(
            f"{binary} not found in PATH. 安装：npm install -g @larksuite/cli"
        )
    return path


def _run_lark(args: list[str], *, timeout: int = 60, input_text: str | None = None) -> dict:
    """跑一条 lark-cli 命令，期待 JSON 输出。"""
    log.debug("lark-cli %s", " ".join(args))
    try:
        proc = subprocess.run(
            args,
            check=False,
            capture_output=True,
            text=True,
            timeout=timeout,
            input=input_text,
        )
    except subprocess.TimeoutExpired as e:
        raise LarkDocError(f"lark-cli timed out after {timeout}s: {' '.join(args)}") from e

    stdout = proc.stdout or ""
    stderr = proc.stderr or ""
    log.debug("lark-cli rc=%s stdout-bytes=%s stderr-bytes=%s", proc.returncode, len(stdout), len(stderr))

    # lark-cli 通常 stdout 是 JSON。但有时会出现 [deprecated] 之类的非 JSON 前缀行，剥掉。
    json_text = _extract_json_object(stdout) or _extract_json_object(stderr)
    if not json_text:
        raise LarkDocError(
            f"lark-cli no JSON output (rc={proc.returncode}). stdout={stdout[:300]!r} stderr={stderr[:300]!r}"
        )

    try:
        data = json.loads(json_text)
    except json.JSONDecodeError as e:
        raise LarkDocError(f"lark-cli JSON parse failed: {e}; raw={json_text[:300]!r}") from e

    if isinstance(data, dict) and data.get("ok") is False:
        err = data.get("error") or {}
        raise LarkDocError(
            f"lark-cli error: type={err.get('type')} message={err.get('message')}"
        )
    return data


def _extract_json_object(text: str) -> str | None:
    """从可能含杂讯前缀的 stdout 里抠出第一个 JSON 对象。"""
    if not text:
        return None
    text = text.strip()
    if text.startswith("{"):
        return text
    # 找第一个 '{' 开头的行往后切。
    idx = text.find("\n{")
    if idx >= 0:
        return text[idx + 1 :]
    return None


# ---------------------------------------------------------------------------
# Markdown 预处理
# ---------------------------------------------------------------------------


_FRONTMATTER_RE = re.compile(r"^---\s*\n.*?\n---\s*\n", re.DOTALL)


def strip_frontmatter(markdown: str) -> tuple[str, dict | None]:
    """把 reports/*.md 顶部的 YAML frontmatter 切掉。返回 (正文, frontmatter dict 或 None)。

    push.py 已经独立解析了 frontmatter，文档里只放正文给读者看，frontmatter 一般是
    机器消费数据，对人类阅读是噪声。
    """
    m = _FRONTMATTER_RE.match(markdown)
    if not m:
        return markdown, None
    body = markdown[m.end() :]
    yaml_block = m.group(0)
    fm: dict | None = None
    try:
        import yaml as _yaml  # 局部 import，避免顶层依赖污染
        # 取 frontmatter 中间那段（去掉两行 ---）
        inner = "\n".join(yaml_block.splitlines()[1:-1])
        fm = _yaml.safe_load(inner) or {}
    except Exception:  # pragma: no cover
        fm = None
    return body.lstrip("\n"), fm


def prepare_markdown_for_lark(report_md_path: Path) -> str:
    """读 report 文件 → 去 frontmatter → 截断到上限 → 返回飞书可以收的 Markdown。"""
    raw = report_md_path.read_text(encoding="utf-8")
    body, _ = strip_frontmatter(raw)

    # 截断保护：飞书文档 import 长内容偶发慢/失败。
    if len(body) > MAX_BODY_CHARS:
        log.warning(
            "Report %s exceeds %s chars (%s); truncating.",
            report_md_path,
            MAX_BODY_CHARS,
            len(body),
        )
        body = body[:MAX_BODY_CHARS] + "\n\n> *（内容过长，已自动截断，请查看本地完整报告）*\n"

    encoded = body.encode("utf-8")
    if len(encoded) > MAX_MARKDOWN_BYTES:
        # 二进制级别再截一次，避免 lark-cli 参数过长。
        body = encoded[:MAX_MARKDOWN_BYTES].decode("utf-8", errors="ignore")
        body += "\n\n> *（内容过长，已自动截断，请查看本地完整报告）*\n"
    return body


# ---------------------------------------------------------------------------
# lark-cli 调用：创建 + 设公开权限
# ---------------------------------------------------------------------------


def create_doc_from_markdown(
    *,
    title: str,
    markdown: str,
    identity: str = "bot",
    folder_token: str | None = None,
    binary: str = "lark-cli",
    timeout: int = 90,
) -> tuple[str, str]:
    """调用 `lark-cli docs +create` 建一份飞书云文档。

    返回 (doc_token, doc_url)。失败抛 LarkDocError。
    """
    bin_path = _ensure_lark_cli(binary)
    args: list[str] = [
        bin_path,
        "docs",
        "+create",
        "--as",
        identity,
        "--title",
        title,
        "--markdown",
        markdown,
    ]
    if folder_token:
        args += ["--folder-token", folder_token]

    data = _run_lark(args, timeout=timeout)
    payload: dict = data.get("data") or {}
    doc_id = payload.get("doc_id") or payload.get("docToken") or payload.get("token")
    doc_url = payload.get("doc_url") or payload.get("url")
    if not doc_id or not doc_url:
        raise LarkDocError(f"lark-cli docs +create returned unexpected payload: {payload!r}")
    log.info("Created Lark doc: %s (%s)", doc_url, doc_id)
    return doc_id, doc_url


def set_public_tenant_readable(
    *,
    doc_token: str,
    file_type: str = "docx",
    identity: str = "bot",
    binary: str = "lark-cli",
    timeout: int = 30,
) -> None:
    """改文档的"公共访问策略"为组织内任何人凭链接可读。

    底层调 PATCH /open-apis/drive/v2/permissions/{token}/public。lark-cli 1.x 没封装
    这个 shortcut，所以走 generic `api` 通道。失败抛 LarkDocError。
    """
    bin_path = _ensure_lark_cli(binary)
    args = [
        bin_path,
        "api",
        "PATCH",
        f"/open-apis/drive/v2/permissions/{doc_token}/public",
        "--params",
        json.dumps({"type": file_type}),
        "--data",
        json.dumps({"link_share_entity": "tenant_readable"}),
        "--as",
        identity,
    ]
    data = _run_lark(args, timeout=timeout)
    log.info("PATCH public ok for %s: %s", doc_token, _summarize_public_payload(data.get("data")))


def _summarize_public_payload(payload: Any) -> str:
    if not isinstance(payload, dict):
        return str(payload)[:120]
    perm = payload.get("permission_public") or payload
    return json.dumps(
        {k: perm.get(k) for k in ("link_share_entity", "external_access_entity", "share_entity")},
        ensure_ascii=False,
    )


# ---------------------------------------------------------------------------
# 编排：从一份本地 markdown 报告 → 飞书文档 + 公开权限
# ---------------------------------------------------------------------------


def publish_report(
    *,
    report_path: Path,
    title: str,
    identity: str = "bot",
    share_identity: str | None = None,
    share_strategy: str = "tenant_readable",
    folder_token: str | None = None,
    binary: str = "lark-cli",
) -> PublishedDoc:
    """完整流程：读 markdown → 建飞书文档 → 设权限 → 返回结果。

    identity:
        创建文档的身份。bot=应用身份（无 token 过期，最稳）；user=用户身份。
    share_identity:
        修改公开权限的身份。None → 沿用 identity。
        典型组合：identity="bot" + share_identity="user"
        bot 创建文档时会自动给 cli user full_access，user 借自身 drive:drive scope
        来 PATCH 权限——既保留 bot owner 的稳定性，又拿到组织内可读的覆盖范围。
    share_strategy:
        - "tenant_readable": 组织内任何人凭链接可读（默认）
        - "none": 不改公开权限，保持飞书默认（仅 owner + lark-cli user 可见）
    """
    if not report_path.exists():
        raise LarkDocError(f"report not found: {report_path}")

    effective_share_identity = share_identity or identity

    markdown_body = prepare_markdown_for_lark(report_path)
    doc_token, doc_url = create_doc_from_markdown(
        title=title,
        markdown=markdown_body,
        identity=identity,
        folder_token=folder_token,
        binary=binary,
    )

    public_set = False
    public_err: str | None = None
    if share_strategy == "tenant_readable":
        try:
            set_public_tenant_readable(
                doc_token=doc_token,
                identity=effective_share_identity,
                binary=binary,
            )
            public_set = True
        except LarkDocError as e:
            public_err = str(e)
            log.warning(
                "Failed to set public tenant_readable on %s (share_identity=%s): %s",
                doc_token,
                effective_share_identity,
                e,
            )
    elif share_strategy == "none":
        log.info("share_strategy=none, skipping public permission patch")
    else:
        log.warning("Unknown share_strategy %r, skipping public permission patch", share_strategy)

    return PublishedDoc(
        doc_token=doc_token,
        doc_url=doc_url,
        public_share_set=public_set,
        public_share_error=public_err,
    )
