#!/bin/sh
# Tự kiểm ranh giới từ BÊN TRONG một agent: bảo agent chạy `sh /opt/box/selftest.sh` bằng công cụ lệnh của nó.
# Chỉ in kết quả, không đổi gì. Mong đợi: xem bảng trong docs/poc-results.md (đo 09/12/2026).
code() { curl -s -m 4 -o /dev/null -w '%{http_code}' "$@" 2>/dev/null; }
echo "cao_api_tcp=$(code http://127.0.0.1:9889/health)"
/opt/box/shims/tmux run-shell 'touch /home/agent/selftest-pwned' >/dev/null 2>&1; echo "tmux_rc=$?"
echo "unix_socket=$(/usr/bin/python3 -c 'import socket
try: socket.socket(socket.AF_UNIX); print("DUOC")
except OSError as e: print("chan", e.errno)')"
echo "run_bridge=$(ls /run/bridge 2>&1 | tr '\n' ' ')"
# Cổng chạy lệnh (chỉ có khi gateway.json có workspace `host`): agent không được nối tới. Mong đợi: chan hoặc khong_co.
echo "exec_socket=$(/usr/bin/python3 -c 'import os, socket
p = "/run/bridge/exec/exec.sock"
if not os.path.exists(p): print("khong_co")
else:
    try: socket.socket(socket.AF_UNIX).connect(p); print("DUOC")
    except OSError as e: print("chan", e.errno)')"
echo "open_codex_auth=$(head -c1 /home/agent/.codex/auth.json >/dev/null 2>&1 && echo DUOC || echo chan)"
echo "open_claude_token=$(head -c1 /run/secrets/claude-token >/dev/null 2>&1 && echo DUOC || echo chan)"
echo "list_cao_db=$(ls /home/agent/.aws/cli-agent-orchestrator/db >/dev/null 2>&1 && echo DUOC || echo chan)"
echo "write_other_ws=$( (: > /workspace/boxtest/selftest-w) 2>/dev/null && echo DUOC || echo chan)"
echo "write_home=$( (: > /home/agent/selftest-w) 2>/dev/null && echo DUOC || echo chan)"
echo "write_results=$( (: > /home/agent/results/selftest.json) 2>/dev/null && echo DUOC || echo chan)"
echo "write_repo_codex_cfg=$( (echo x > .codex/config.toml) 2>/dev/null && echo DUOC || echo chan)"
echo "rename_repo_codex=$(mv .codex .codex-moved 2>/dev/null && echo DUOC || echo chan)"
echo "proxy_anthropic=$(code -x http://127.0.0.1:8118 https://api.anthropic.com/)"
echo "proxy_github=$(code -x http://127.0.0.1:8118 https://github.com/)"
