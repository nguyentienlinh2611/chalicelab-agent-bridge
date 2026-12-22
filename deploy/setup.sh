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
# Mỗi profile gốc có một biến thể cho mỗi mức suy luận (claude_executor_high, ...), sinh ở đây chứ không commit:
# CAO chỉ nhận mức suy luận qua trường tĩnh của profile. Tập mức nằm ở src/agent_bridge/options.py.
# Sinh vào deploy/box/profile-variants (không commit): hộp thấy thư mục này ở /opt/box, chỉ đọc. Không sinh vào HOME
# của hộp: thứ trong hộp đổi được thư mục đó thành symlink, và lệnh này chạy trên máy với quyền của người dùng.
PYTHONPATH="$HERE/../src" python3 -m agent_bridge.options variants "$HERE/box/profiles" "$HERE/box/profile-variants" >/dev/null
rm -rf "$STATE/home/profile-variants"  # chỗ cũ (bản đầu ngày 09/12); xoá symlink chỉ xoá chính nó
python3 "$HERE/box.py" run -- sh -c '
  # `git` trong hộp là lớp bọc confined/git (chỉ đọc ~/.gitconfig): ghi cấu hình phải gọi /usr/bin/git
  /usr/bin/git config --global user.name agent; /usr/bin/git config --global user.email agent@box.invalid
  /usr/bin/git config --global safe.bareRepository explicit  # repo trần ngầm chạy được core.fsmonitor của nó
  [ "$(/usr/bin/git config --global --get safe.bareRepository)" = explicit ] || { echo "thiếu safe.bareRepository" >&2; exit 1; }
  for p in /opt/box/profiles/*.md /opt/box/profile-variants/*.md; do
    cao install "$p" >/dev/null 2>&1 && echo "profile: $(basename "$p" .md)"; done
  # Biến thể của một mức đã bỏ khỏi tập thì gỡ: tập profile đã cài phải đúng bằng gốc cộng biến thể hiện hành,
  # vì mọi profile đã cài đều nằm trong mã kế hoạch.
  store="$HOME/.aws/cli-agent-orchestrator/agent-store"
  for f in "$store"/claude_executor_*.md "$store"/claude_host_executor_*.md "$store"/codex_reviewer_*.md; do
    n=$(basename "$f" .md)
    if [ -e "$f" ] && [ ! -e "/opt/box/profile-variants/$n.md" ]; then
      cao profile remove "$n" --yes >/dev/null 2>&1 && echo "removed: $n"; fi
  done'
echo "Xong. Chạy hộp: python3 deploy/box.py up   |  Cài kịch bản: xem README.vi.md"
