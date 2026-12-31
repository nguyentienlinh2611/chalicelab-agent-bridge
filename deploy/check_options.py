#!/usr/bin/env python3
"""Kiểm `run_options` trước khi cho ChatGPT chọn: mỗi model, và mỗi cặp model + mức suy luận, có được CLI trong hộp
nhận đúng không. Chạy trước khi thêm một giá trị vào gateway.json.

    python3 deploy/check_options.py [--config <tệp gateway.json>]

Không CLI nào tự từ chối giá trị sai (đo 09/12, docs/evidence/2026-12-09-run-options-banner-probe.*), nên:
  - người soát (Codex): tra danh mục model của chính CLI trong hộp (~/.codex/models_cache.json);
  - người làm (Claude): mở CLI với đúng cờ đó trong một hộp thử (không đụng CAO đang chạy), đọc banner, thoát.
Không gửi câu nào tới model, không tốn hạn mức. Vì thế lệnh này KHÔNG chứng minh gói thuê bao gọi được model:
điều đó chỉ một câu hỏi thật mới cho biết.
Thoát 1 khi có ca trượt.
"""
import argparse, json, os, subprocess, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "src"))
from agent_bridge import options  # noqa: E402

STATE = Path(os.environ.get("BRIDGE_STATE", "~/.local/share/chalicelab-agent-bridge")).expanduser()

# Một phiên tmux cho mỗi ca, như tệp bằng chứng. Claude trong hộp chỉ chạy bên trong /workspace/<tên>, và ở thư mục
# chưa tin cậy nó hiện hộp thoại thay cho banner: nên mở ở một workspace thật của gateway.json. Mở rồi /exit ngay,
# không gửi câu nào; phép đo 09/12 ở poc1 không để lại tệp nào trong workspace.
PROBE = """cd "/workspace/$1" || exit 1
T="tmux -L optcheck -f /dev/null"
i=0
for args in %s; do
  i=$((i+1)); s="c$i"
  $T new-session -d -s $s -x 160 -y 30
  $T send-keys -t $s "claude --permission-mode default $args" Enter
  n=0; while [ $n -lt 20 ]; do $T capture-pane -t $s -p | grep -q 'Claude Code v\\|rror\\|nvalid\\|not found\\|box:' && break; sleep 1; n=$((n+1)); done
  sleep 2
  echo "=== $i"
  $T capture-pane -t $s -p | grep -v '^[[:space:]]*$'
  $T send-keys -t $s '/exit' Enter; sleep 1; $T kill-session -t $s 2>/dev/null
done
$T kill-server 2>/dev/null
"""


def probe_workspace(workspaces: object) -> str:
    """Workspace để mở Claude đo banner: cái đầu tiên (theo tên) không phải `host`. Claude trong hộp chỉ chạy ở
    workspace của hộp; `host` chạy trên máy nên không dùng được. Không có thì rỗng."""
    if not isinstance(workspaces, dict):
        return ""
    return next((n for n in sorted(workspaces)
                 if not (isinstance(workspaces[n], dict) and workspaces[n].get("mode") == "host")), "")


def claude_screens(todo: list[tuple[str, str]], workspace: str) -> list[str]:
    """Màn hình khởi động của Claude cho từng (model, mức), trong MỘT hộp thử. Giá trị đã qua options.allowed
    (chỉ chữ, số, `.`, `_`, `-`), nên ghép vào dòng lệnh shell được."""
    flags = " ".join(f'"--model {m}{" --effort " + e if e else ""}"' for m, e in todo)
    out = subprocess.run([sys.executable, str(HERE / "box.py"), "run", "--", "sh", "-c", PROBE % flags, "sh", workspace],
                         stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60 + 30 * len(todo)).stdout
    parts = out.split("=== ")[1:]  # mỗi phần: "<số>\n<màn hình>"
    screens = {int(p.split("\n", 1)[0]): p.split("\n", 1)[1] for p in parts if p.split("\n", 1)[0].isdigit() and "\n" in p}
    return [screens.get(i + 1, "") for i in range(len(todo))]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--config", type=Path, default=STATE / "gateway.json")
    config = ap.parse_args().config
    try:
        raw = json.loads(config.read_text()).get("run_options")
        allow, wrong = options.allowed(raw), options.reviewer_error(raw)
    except (OSError, ValueError, AttributeError) as e:
        sys.exit(f"không đọc được {config}: {e}")
    if wrong:   # thứ bị bỏ không thành ca kiểm nào ở dưới: phải nói ra, và lệnh trượt
        print(f"TRƯỢT: {wrong}.\nNgười soát chỉ nhận: "
              + "; ".join(f"{m} ({', '.join(e)})" for m, e in options.REVIEWER_MODELS.items()) + "\n")
    todo = options.cases(allow)
    if not todo:
        print("run_options rỗng: ChatGPT không chọn được model hay mức suy luận nào.")
        return 1 if wrong else 0

    catalog = options.codex_catalog(STATE)
    claude = [(m, e) for role, m, e in todo if role == "executor"]
    try:  # workspace luôn lấy từ cấu hình thật: đó là nơi người làm chạy và nơi Claude đã được tin cậy
        workspace = probe_workspace(json.loads((STATE / "gateway.json").read_text())["workspaces"])
        why = "" if workspace else "gateway.json không có workspace chế độ box để mở Claude trong hộp"
    except (OSError, ValueError, KeyError, TypeError):
        workspace, why = "", "không đọc được gateway.json thật để chọn workspace mở Claude"
    if claude and not workspace:  # không có hộp để mở Claude: bỏ phép đo, nhưng ca Claude vẫn TRƯỢT (thoát 1)
        print(f"Bỏ phần đo Claude: {why}.\n")
    screens = dict(zip(claude, claude_screens(claude, workspace))) if claude and workspace else {}

    rows = []
    for role, model, effort in todo:
        if role == "reviewer":
            ok = options.codex_supports(catalog, model, effort)
            note = "" if ok else ("không đọc được danh mục model của Codex trong hộp" if catalog["status"] != "ok"
                                  else "danh mục Codex không có model này" if not options.codex_supports(catalog, model)
                                  else "model này không hỗ trợ mức đó")
        else:
            seen = options.claude_banner(screens.get((model, effort), ""))
            ok = seen["recognized"] and seen["effort"] == (effort or None)
            note = "" if ok else (why if not workspace
                                  else "CLI không lên hoặc không nhận model này" if not seen["recognized"]
                                  else f"banner ghi mức {seen['effort'] or 'trống'}, không phải {effort or 'trống'}")
        rows.append((role, model, effort or "-", "ĐẠT" if ok else "TRƯỢT", note))

    widths = [max(len(r[i]) for r in rows + [("vai", "model", "mức", "kết quả", "")]) for i in range(4)]
    for r in [("vai", "model", "mức", "kết quả", "ghi chú")] + rows:
        print(" | ".join([*(c.ljust(w) for c, w in zip(r, widths)), r[4]]).rstrip())
    print("\nLệnh này không chứng minh gói thuê bao gọi được model: nó không gửi câu nào. Model mới của người làm "
          "cần thêm một câu hỏi thật trước khi vào gateway.json.")
    return 1 if wrong or any(r[3] == "TRƯỢT" for r in rows) else 0


if __name__ == "__main__":
    sys.exit(main())
