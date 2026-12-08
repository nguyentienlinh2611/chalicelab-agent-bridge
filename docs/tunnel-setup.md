# Hướng dẫn tạo OpenAI Secure MCP Tunnel

Thực hiện một lần, mất khoảng 10–15 phút.

## Bước 1 — Tạo tunnel trên platform.openai.com

1. Vào **https://platform.openai.com** → đăng nhập tài khoản OpenAI có quyền tạo tunnel (cần Plus hoặc API account).
2. Menu trái → **Settings → Tunnels** (hoặc tìm "Tunnels" trong thanh điều hướng).
3. Nhấn **Create tunnel** → đặt tên (ví dụ: `chalicelab-agent-bridge`) → **Create**.
4. Sao chép **Tunnel ID** (dạng `tun_xxxxxxxxxxxx`) — lưu lại.

## Bước 2 — Tạo Runtime API key cho tunnel-client

1. Cùng trang Settings → **Runtime keys** (hoặc API keys phần Runtime).
2. Nhấn **Create key** → chọn **Restricted**.
3. Tick: `Tunnels — Read` + `Tunnels — Use` (KHÔNG tick Manage, không dùng Full/Admin key cho daemon).
4. Sao chép key (dạng `sk-...`) — chỉ hiển thị một lần, lưu ngay.

Lưu hai giá trị vào file secret trên máy:

```bash
mkdir -p ~/.config/chalicelab
cat > ~/.config/chalicelab/openai-tunnel.env << 'EOF'
TUNNEL_ID=tun_xxxxxxxxxxxx
CONTROL_PLANE_API_KEY=sk-...
EOF
chmod 600 ~/.config/chalicelab/openai-tunnel.env
```

## Bước 3 — Tải tunnel-client

```bash
# Go binary, ~20 MB, không cần cài
mkdir -p ~/bin
# Lấy version mới nhất (v0.0.22 as of 2026-12-02)
# Trang release: https://github.com/openai/tunnel-client/releases
TVER=v0.0.22
curl -sL "https://github.com/openai/tunnel-client/releases/download/${TVER}/tunnel-client_linux_amd64.tar.gz" \
  | tar -xz -C ~/bin/ tunnel-client
chmod +x ~/bin/tunnel-client
~/bin/tunnel-client version
```

## Bước 4 — Thử chạy tunnel trỏ vào bridge (Phase 1 chưa có bridge — thử với echo server)

```bash
source ~/.config/chalicelab/openai-tunnel.env
~/bin/tunnel-client \
  --tunnel-id "$TUNNEL_ID" \
  --api-key "$CONTROL_PLANE_API_KEY" \
  --target http://127.0.0.1:8750
```

Khi bridge đã chạy ở localhost:8750, `tunnel-client` forward mọi request từ ChatGPT vào đó.

## Bước 5 — Thêm tunnel vào ChatGPT (cần plan Business/Enterprise cho write tools)

1. Vào **https://chatgpt.com/plugins** → dấu **+** → **Add custom MCP server**.
2. **Connection**: chọn **Tunnel** → chọn tunnel vừa tạo (`chalicelab-agent-bridge`).
3. **Authentication**: `No authentication` (bearer token bridge sẽ được inject qua header khác — thử trước với No auth, đo xem có `Authorization` header không).
4. Tick risk warning → **Create as a plugin**.
5. Install plugin → mở chat Work tab → gõ `@chalicelab-agent-bridge`.

## Giới hạn cần nhớ

| Giới hạn | Giá trị |
|---|---|
| Deadline tuyệt đối mỗi request | **120 giây** (progress không gia hạn) |
| Rate limit | 600 req/phút |
| Queue | 1.000 request đang chờ |

Vì deadline 120s, bridge dùng async tools: `task_start` trả ngay, `task_wait` long-poll ≤25s.

## Các bước Linh cần làm

- [ ] Bước 1–4 ở trên
- [ ] Chép `TUNNEL_ID` và `CONTROL_PLANE_API_KEY` vào `~/.config/chalicelab/openai-tunnel.env`
- [ ] Báo agent khi đã xong → agent sẽ cài `tunnel-client`, thêm vào systemd, bắt đầu Phase 1

## Chú ý cho agent

- Tunnel chưa cần setup ngay; Phase 1 MVP dùng ngrok hoặc curl trực tiếp vào bridge để test.
- Khi có file `openai-tunnel.env`, agent đọc giá trị từ đó để viết `chalice-tunnel.service`.
