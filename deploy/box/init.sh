#!/bin/sh
# Chạy bên trong hộp. Mạng ở đây chỉ có loopback: nối đường ra tới proxy của máy chủ,
# và (khi chạy cao-server) mở API của CAO ra unix socket cho gateway bên ngoài.
set -eu
socat TCP-LISTEN:8118,bind=127.0.0.1,reuseaddr,fork "UNIX-CONNECT:$BOX_PROXY_SOCK" 2>/dev/null &
i=0; until socat /dev/null TCP:127.0.0.1:8118,connect-timeout=1 2>/dev/null; do i=$((i+1)); [ $i -gt 100 ] && exit 97; sleep 0.05; done
if [ "${1:-}" = "cao-server" ]; then
  rm -f /run/bridge/cao.sock
  socat UNIX-LISTEN:/run/bridge/cao.sock,fork,mode=600 TCP:127.0.0.1:9889 2>/dev/null &
fi
exec "$@"
