#!/bin/bash
# Chạy bên trong hộp. Mạng ở đây chỉ có loopback: nối đường ra tới proxy của máy chủ,
# và (khi chạy cao-server) nối API của CAO với socket nghe mà máy chủ mở sẵn.
set -eu
if [ -n "${BOX_API_FD:-}" ]; then
  # Socket nghe này do box.py mở ở NGOÀI hộp (STATE/run/cao.sock) rồi chuyển vào bằng fd: trong hộp không có
  # đường dẫn nào tới nó, nên agent không nối vào API của CAO bằng unix socket được. Chỉ socat dưới đây giữ fd;
  # tiến trình nào khác thừa hưởng nó sẽ accept() được lời gọi của gateway, nên đóng ngay sau khi socat nhận.
  socat "ACCEPT-FD:$BOX_API_FD",fork TCP:127.0.0.1:9889 2>/dev/null &
  exec {BOX_API_FD}<&-
fi
socat TCP-LISTEN:8118,bind=127.0.0.1,reuseaddr,fork "UNIX-CONNECT:$BOX_PROXY_SOCK" 2>/dev/null &
i=0; until socat /dev/null TCP:127.0.0.1:8118,connect-timeout=1 2>/dev/null; do i=$((i+1)); [ $i -gt 100 ] && exit 97; sleep 0.05; done
exec "$@"
