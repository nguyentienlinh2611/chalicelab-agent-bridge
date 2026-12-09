#!/bin/sh
# Dựng lại mọi thứ ngoài repo mà hộp cần. Không dùng sudo, không sửa hệ thống. Chạy lại được nhiều lần.
#   sh deploy/setup.sh
# Còn lại phải làm tay: token Claude (claude setup-token) vào ~/.config/chalicelab/agent-bridge-oauth-token.
set -eu
HERE=$(cd "$(dirname "$0")" && pwd)
STATE=${BRIDGE_STATE:-$HOME/.local/share/chalicelab-agent-bridge}
CAO_COMMIT=8f2c9f844b8cafa71a2127065145589eaf4fc57e   # v2.6.0+6; đổi commit là phải đọc lại docs/cao-integration.md
TMUX_PREFIX=$HOME/.local/opt/tmux-3.6a
for c in bwrap socat uv git curl; do command -v "$c" >/dev/null || { echo "thiếu $c"; exit 1; }; done
mkdir -p "$STATE/home" "$STATE/workspaces" "$STATE/run" && chmod 700 "$STATE"

# 1. tmux: lấy gói của bản phân phối, giải nén vào thư mục người dùng (không cài vào hệ thống).
if [ ! -x "$TMUX_PREFIX/usr/bin/tmux" ]; then
  t=$(mktemp -d) && (cd "$t" && apt-get download tmux libevent-core-2.1-7t64 libjemalloc2 >/dev/null)
  mkdir -p "$TMUX_PREFIX" && for d in "$t"/*.deb; do dpkg-deb -x "$d" "$TMUX_PREFIX"; done; rm -rf "$t"
fi
# 2. CAO ở đúng commit đã đọc.
[ -x "$STATE/venv/bin/cao-server" ] || { uv venv --python 3.12 "$STATE/venv" >/dev/null
  uv pip install --python "$STATE/venv/bin/python" "cli-agent-orchestrator @ git+https://github.com/awslabs/cli-agent-orchestrator@$CAO_COMMIT"; }
# 3. Cấu hình ban đầu của HOME trong hộp (không ghi đè thứ đã có), phiên Codex, danh tính git, profile.
cp -r --update=none "$HERE/box/seed/." "$STATE/home/"
[ -f "$STATE/home/.codex/auth.json" ] || install -m 600 "$HOME/.codex/auth.json" "$STATE/home/.codex/auth.json"
python3 "$HERE/box.py" run -- sh -c '
  git config --global user.name agent; git config --global user.email agent@box.invalid
  for p in /opt/box/profiles/*.md; do cao install "$p" >/dev/null 2>&1 && echo "profile: $(basename "$p" .md)"; done'
echo "Xong. Chạy hộp: python3 deploy/box.py up   |  Cài kịch bản: xem README.vi.md"
