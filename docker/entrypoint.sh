#!/bin/sh
# Start Perchcape in the container.
#
# The evidence directory is a single explicit path. If this process identity
# cannot use it, the entrypoint stops with the repair commands instead of
# choosing another directory, so a changed UID or image cannot start a second,
# mutually unrecognised history.
set -eu

STATE="${PERCHCAPE_STATE:-/state}"

fail() {
    echo "栖岬 · 状态目录不可用：$1" >&2
    echo "" >&2
    echo "证据目录 $STATE 必须由同一路径继续使用，不能在切换身份后另建目录。" >&2
    echo "在宿主机执行以下任一修复，然后重新启动同一容器：" >&2
    echo "" >&2
    echo "  # 1) 把目录交给当前容器身份（推荐，保留唯一历史）" >&2
    echo "  docker compose -f docker/compose.yaml --profile init run --rm state-perms" >&2
    echo "" >&2
    echo "  # 2) 使用共享组，双方都加入该组（目录 2775，文件 0664）" >&2
    echo "  PERCHCAPE_DIR_MODE=2775 PERCHCAPE_FILE_MODE=0664 ..." >&2
    echo "" >&2
    echo "  # 3) 只读核对既有历史（不写入）" >&2
    echo "  docker run --rm -v \"\$STATE:/state:ro\" <image> verify --state-dir /state" >&2
    exit 3
}

if [ ! -d "$STATE" ]; then
    fail "目录不存在"
fi

# Write probe: cheap and side-effect free.
if ! ( : > "$STATE/.perchcape-entry-$$" ) 2>/dev/null; then
    fail "当前 UID $(id -u) 无写入权限"
fi
rm -f "$STATE/.perchcape-entry-$$"

# Read probe on an existing evidence file, if there is one.
for kind in snapshots rehearsals; do
    if [ -d "$STATE/$kind" ]; then
        for file in "$STATE/$kind"/*.json; do
            [ -e "$file" ] || continue
            if [ ! -r "$file" ]; then
                fail "既有证据 $file 不可读"
            fi
        done
    fi
done

exec python3 -m perchcape "$@"
