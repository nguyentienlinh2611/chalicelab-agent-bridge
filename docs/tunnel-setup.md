# Tạo OpenAI Secure MCP Tunnel (Linh tự làm)

Bản này thay bản cũ. Bản cũ có vài chi tiết do tôi tự suy ra (dạng mã tunnel, tên tệp tải về, tên cờ,
đường dẫn menu) và không có trong tài liệu của OpenAI. Mọi câu trong ngoặc kép dưới đây chép nguyên
từ tài liệu chính thức, đã lưu ở `docs/research/2026-12-08-secure-tunnel.md`. Chỗ nào tài liệu không
nói, tôi ghi rõ "chưa kiểm".

Chưa cần làm ngay. Tunnel chỉ dùng tới ở Phase 3, sau khi gateway (Phase 2) chạy được.

## Trước khi bắt đầu

Tài liệu yêu cầu ba thứ:

> "A `tunnel_id` from Platform tunnel settings. A runtime API key for `tunnel-client`. An MCP server
> that `tunnel-client` can reach over stdio or HTTP from inside your network."

Và gói ChatGPT phải cho dùng MCP tuỳ biến có ghi (write). Theo ghi chú nghiên cứu, đó là Business,
Enterprise hoặc Edu; gói Pro chỉ đọc. Anh đã nói sẽ chuyển sang Business. **Cổng số 5 của Phase 0
(ChatGPT gọi được công cụ đọc và ghi bằng tài khoản của anh) chưa đo được cho tới khi có gói này.**

## Bước 1: tạo tunnel và lấy `tunnel_id`

Tài liệu chỉ nói `tunnel_id` lấy từ "Platform tunnel settings". Đường bấm cụ thể trên
platform.openai.com: **chưa kiểm**, anh tìm mục Tunnels trong phần cài đặt của tổ chức.

- Với tài khoản cá nhân: "use the personal Platform organization that belongs to that account".
- Quyền để tạo tunnel: "Creating or editing a tunnel requires Tunnels **Read** + **Manage**."
- Ví dụ trong tài liệu cho thấy mã có dạng `tunnel_` cộng 32 ký tự hex.

## Bước 2: tạo khoá chạy cho `tunnel-client`

> "When creating `CONTROL_PLANE_API_KEY` in Platform Runtime API keys, choose **Restricted** and
> select Tunnels **Read** + **Use**. Do not use **All** or swap in an admin key for the long-lived
> daemon."

Khoá này khác khoá dùng để gọi mô hình. Nó không được có quyền nào ngoài Tunnels Read + Use.

## Bước 3: cất hai giá trị vào máy

Tạo tệp `~/.config/chalicelab/openai-tunnel.env`, quyền 600, hai dòng:

```
TUNNEL_ID=<mã ở bước 1>
CONTROL_PLANE_API_KEY=<khoá ở bước 2>
```

Đừng dán hai giá trị này vào khung chat. Tôi chỉ đọc tệp bằng chương trình, không in ra.

## Bước 4 (tôi làm ở Phase 3): chạy `tunnel-client`

Lệnh theo tài liệu, dạng cho máy chủ MCP qua HTTP:

```bash
export CONTROL_PLANE_API_KEY="sk-..."
tunnel-client init --sample <mẫu> --profile <tên> --tunnel-id <tunnel_id> \
  --mcp-server-url http://127.0.0.1:<cổng gateway>/mcp
tunnel-client doctor --profile <tên> --explain
tunnel-client run --profile <tên>
```

- Tài liệu chỉ nêu tên mẫu cho stdio (`sample_mcp_stdio_local`). Tên mẫu cho HTTP: **chưa kiểm**,
  xem `tunnel-client init --help`.
- Tệp phát hành tôi đã tải và đối chiếu mã băm: `tunnel-client-runtime-v0.0.22-linux-amd64.zip`,
  bên trong là một tệp chạy `tunnel-client-runtime`. Tôi **chưa chạy** nó, nên mọi hành vi của lệnh
  ở trên mới dựa vào tài liệu.
- Tài liệu chỉ có mẫu dịch vụ systemd mức hệ thống (cần sudo). Chạy mức người dùng: **chưa kiểm**.
- "Keep `tunnel-client run ...` healthy while you create or test the app."

## Bước 5: nối từ ChatGPT

> "Go to ChatGPT Plugins, select the plus button, then **Add custom MCP server**, and choose
> **Tunnel** under **Connection**. Select an available tunnel when ChatGPT lists it, or paste a valid
> `tunnel_id` if you already have one. Configure authentication, review the risk warning, and select
> **I understand and want to continue**, then **Create as a plugin**."

Xác thực: "Authentication options include **OAuth**, **No authentication**, and **OAuth or no
authentication**." Chọn kiểu nào là quyết định của Phase 3, ghi trong `docs/implementation-plan.md`.

## Giới hạn ảnh hưởng tới thiết kế

| Giới hạn | Giá trị |
|---|---|
| Hạn trả lời một yêu cầu | 120 giây, tính cả thời gian chờ trong hàng; thông báo tiến độ không kéo dài hạn này |
| Tần suất | 600 yêu cầu mỗi phút |
| Kích thước một yêu cầu hoặc trả lời | 10 MiB |

Vì hạn 120 giây, mọi công cụ của gateway phải trả lời ngay (trả mã workflow, rồi ChatGPT hỏi lại
trạng thái). Không công cụ nào được chờ agent làm xong.
