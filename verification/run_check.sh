#!/usr/bin/env bash
# 可反复运行的独立校验入口：从仓库根目录调用，默认运行手写案例 + 80 个模糊实例。
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
exec python3 -I "$ROOT/verification/verify_placement.py" "$@"
