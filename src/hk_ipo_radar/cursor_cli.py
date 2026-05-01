"""Cursor CLI 调用封装。

用 `agent -p --output-format text "$PROMPT"` 走 headless 模式。
PDF 不能作为 attachment 传，但 prompt 里给本地路径让 Agent 自己 Read。
为了避免巨型 PDF 撑爆 context，我们已经在 pdf_extract.py 提取了核心章节文本。
"""

from __future__ import annotations

import logging
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Optional


log = logging.getLogger(__name__)


@dataclass
class CursorRunResult:
    stdout: str
    stderr: str
    returncode: int
    duration_sec: float


class CursorCliError(RuntimeError):
    pass


def ensure_logged_in(binary: str = "agent") -> bool:
    """quick check：agent status 输出是否含 "Logged in" / "logged in"。"""
    if not shutil.which(binary) and not Path(binary).is_file():
        raise CursorCliError(f"agent binary not found: {binary}")
    try:
        out = subprocess.check_output([binary, "status"], stderr=subprocess.STDOUT, timeout=10).decode()
    except subprocess.CalledProcessError as e:
        out = e.output.decode() if e.output else ""
    except subprocess.TimeoutExpired:
        return False
    return "logged in" in out.lower() and "not logged" not in out.lower()


def run_prompt(
    prompt: str,
    *,
    binary: str = "agent",
    model: Optional[str] = None,
    timeout_sec: int = 900,
    workspace: Optional[Path] = None,
    trust: bool = True,
    force: bool = True,
    output_format: str = "text",
) -> CursorRunResult:
    """调一次 agent -p 拿输出。

    - prompt 作为位置参数传（或 stdin 太大时另说）
    - 失败抛 CursorCliError
    """
    import time

    if not shutil.which(binary) and not Path(binary).is_file():
        raise CursorCliError(f"agent binary not found: {binary}")

    cmd: list[str] = [binary, "-p", "--output-format", output_format]
    if trust:
        cmd.append("--trust")
    if force:
        cmd.append("--force")
    if model:
        cmd.extend(["--model", model])
    if workspace:
        cmd.extend(["--workspace", str(workspace)])

    cmd.append(prompt)

    log.info(
        "Calling Cursor CLI: %s ... (prompt %d chars, timeout %ds)",
        " ".join(cmd[:6]),
        len(prompt),
        timeout_sec,
    )
    t0 = time.monotonic()
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout_sec,
        )
    except subprocess.TimeoutExpired as e:
        raise CursorCliError(f"agent CLI timeout after {timeout_sec}s") from e
    except FileNotFoundError as e:
        raise CursorCliError(f"agent CLI not found: {e}") from e

    duration = time.monotonic() - t0

    if proc.returncode != 0:
        raise CursorCliError(
            f"agent CLI returned {proc.returncode}\nstderr: {proc.stderr[:2000]}\nstdout: {proc.stdout[:2000]}"
        )

    return CursorRunResult(
        stdout=proc.stdout,
        stderr=proc.stderr,
        returncode=proc.returncode,
        duration_sec=duration,
    )
