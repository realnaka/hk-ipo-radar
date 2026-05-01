#!/usr/bin/env bash
# hk-ipo-radar cron 入口
# 用法：crontab 加：0 9,18 * * 1-5 /path/to/hk-ipo-radar/run.sh

set -euo pipefail

# 项目根目录（脚本所在目录）
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

# cron 环境下 PATH 极简，需要显式补：
#   - $HOME/.local/bin       agent (Cursor CLI)
#   - $HOME/.npm-global/bin  lark-cli
#   - /usr/local/bin         node (lark-cli 依赖)
export PATH="$HOME/.local/bin:$HOME/.npm-global/bin:/usr/local/bin:/usr/bin:/bin:$PATH"

# 激活 venv（如果有）
if [ -d ".venv" ]; then
  # shellcheck disable=SC1091
  source .venv/bin/activate
fi

WORK_DIR="${HK_IPO_RADAR_WORK_DIR:-$HOME/.hk-ipo-radar}"
LOG_DIR="$WORK_DIR/logs"
mkdir -p "$LOG_DIR"
TS="$(date +%Y-%m-%d-%H%M)"

LOG_FILE="$LOG_DIR/run-$TS.log"
exec >>"$LOG_FILE" 2>&1

echo "=========================================="
echo "[$(date '+%F %T')] hk-ipo-radar run start"
echo "=========================================="

set +e
echo
echo "--- Step 1/3: scan ---"
python -m hk_ipo_radar.scan
SCAN_RC=$?
echo "scan exit: $SCAN_RC"

echo
echo "--- Step 2/3: analyze ---"
python -m hk_ipo_radar.analyze
ANALYZE_RC=$?
echo "analyze exit: $ANALYZE_RC"

echo
echo "--- Step 3/3: push ---"
python -m hk_ipo_radar.push
PUSH_RC=$?
echo "push exit: $PUSH_RC"
set -e

echo
echo "[$(date '+%F %T')] done. scan=$SCAN_RC analyze=$ANALYZE_RC push=$PUSH_RC"

# 清理 30 天前的日志
RETENTION="${HK_IPO_RADAR_LOG_DAYS:-30}"
find "$LOG_DIR" -name "run-*.log" -mtime "+$RETENTION" -delete 2>/dev/null || true
