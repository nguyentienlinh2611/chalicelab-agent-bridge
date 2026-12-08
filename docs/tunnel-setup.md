# Nối ChatGPT qua OpenAI Secure MCP Tunnel

Bản này thay bản trước (bản đó còn nhiều chỗ "chưa kiểm" và dùng sai tên biến `TUNNEL_ID`). Mọi câu
trong ngoặc kép chép nguyên từ tài liệu chính thức của OpenAI, đọc lại ngày 08/12/2026 (hướng dẫn
Secure MCP Tunnel, hướng dẫn người dùng và README của `openai/tunnel-client`). Chỗ nào tài liệu không
nói, tôi ghi "chưa kiểm".

## Mục đích lúc này: đo cổng số 5 của Phase 0

Cổng 5: ChatGPT.com, bằng tài khoản Business của Linh, gọi được **một công cụ đọc và một công cụ ghi**
của một máy chủ MCP nằm trên máy này. Chưa đạt cổng này thì chưa viết gateway (Phase 2).

Phía sau tunnel lúc đo chỉ có máy chủ thử `src/agent_bridge/probe.py`, không có CAO, không có repo nào:

| Công cụ | Loại | Làm gì |
|---|---|---|
| `probe_read` | đọc | trả giờ máy chủ và số ghi chú đã ghi |
| `probe_write` | ghi | ghi thêm một dòng (tối đa 200 ký tự, đã bỏ ký tự điều khiển) vào sổ riêng của nó |

Nó không đọc tệp nào khác, không chạy lệnh, không gọi mạng. Bằng chứng là sổ
`~/.local/share/chalicelab-agent-bridge/tunnel/probe.log`: mỗi lần ChatGPT gọi là một dòng JSON.

## Ai làm gì

| Bước | Ai | Việc |
|---|---|---|
| 1 | Linh | Xem ChatGPT Business có mục thêm máy chủ MCP qua Tunnel không |
| 2 | Linh | Tạo tunnel trên Platform, gắn với workspace ChatGPT Business |
| 3 | Linh | Tạo khoá chạy (Restricted, Tunnels Read + Use) |
| 4 | Linh | Cất mã tunnel và khoá vào một tệp quyền 600 trên máy này |
| 5 | agent, sau khi Linh duyệt | Chạy `tunnel-client` với máy chủ thử phía sau |
| 6 | Linh | Thêm máy chủ trong ChatGPT, gọi công cụ đọc rồi công cụ ghi |
| 7 | agent | Đối chiếu sổ của máy chủ thử, ghi kết quả vào `docs/poc-results.md` |

## Bước 1: xem ChatGPT có mục Tunnel

Vào `chatgpt.com/plugins` bằng tài khoản trong workspace Business, bấm dấu cộng. Cần thấy
**Add custom MCP server**, và trong đó mục **Connection** có lựa chọn **Tunnel**. Chưa tạo gì cả.

> "Only admins and owners can create and publish plugins for custom MCP servers for a Business
> workspace."

Tài liệu về tunnel không nhắc tới gói Business ở trang nào. Nếu không thấy lựa chọn Tunnel thì dừng ở
đây và báo lại: đó chính là kết quả của cổng 5.

## Bước 2: tạo tunnel

Ở `platform.openai.com/settings/organization/tunnels`, bấm tạo tunnel. Tên gợi ý:
`chalicelab-agent-bridge`.

- Quyền cần có: "Creating or editing a tunnel requires Tunnels **Read** + **Manage**." Quyền này do chủ
  tổ chức Platform cấp ("A Platform organization owner or RBAC administrator grants the tunnel role").
- **Gắn tunnel với workspace ChatGPT Business**, không chỉ với tổ chức Platform:
  > "A tunnel can be associated with one or more Platform organizations or ChatGPT workspaces."
  > "Include the ChatGPT workspace that should list the tunnel when creating apps."
- Chép mã tunnel (dạng `tunnel_` cộng 32 ký tự hex).

Các ô trong hộp thoại tạo tunnel: tài liệu không tả bằng chữ, **chưa kiểm**.

## Bước 3: tạo khoá chạy

Ở `platform.openai.com/settings/organization/api-keys`:

> "choose **Restricted** and select Tunnels **Read** + **Use**. Do not use **All** or swap in an
> admin key for the long-lived daemon."

Khoá này không cần và không được có quyền gọi mô hình. Chi phí của tunnel: tài liệu không nêu,
**chưa kiểm**; khoá chỉ có quyền Tunnels nên không gọi được mô hình tính tiền.

## Bước 4: cất hai giá trị vào máy

```bash
install -m 600 /dev/null ~/.config/chalicelab/openai-tunnel.env
```

Rồi mở tệp bằng trình soạn thảo, ghi hai dòng (tên biến đúng như `tunnel-client` đọc):

```
CONTROL_PLANE_TUNNEL_ID=tunnel_...
CONTROL_PLANE_API_KEY=sk-...
```

Đừng dán hai giá trị này vào khung chat. Agent chỉ đọc tệp bằng chương trình, không in ra, không
`source`.

## Bước 5: chạy `tunnel-client` (agent làm, cần Linh duyệt trước)

**Chưa chạy lần nào.** Phần dưới là cách sẽ chạy; cờ lệnh sẽ được đối chiếu với `--help` của chính tệp
chạy trước khi dùng, và đoạn này được sửa theo kết quả thật.

- Tệp chạy: bản `tunnel-client-runtime` v0.0.22 cho linux-amd64, tải từ trang phát hành của
  `openai/tunnel-client` trên GitHub. Mã băm SHA-256 của tệp zip
  `4160aa11731139c9403b71fa90bc4a92f9680b85af13d8d65e57dedc68c94ac5`, khớp tệp `SHA256SUMS.txt` của
  chính bản phát hành (nghĩa là tải về không hỏng, không phải một nguồn kiểm chứng độc lập).
- Vì sao bản runtime: nó chỉ có lệnh `run`, không có lệnh quản trị và không kèm `cloudflared`. Bản đầy
  đủ (zip `6705617905a007c3985e97833d809d451777ad6288d64d5fcbc08295db644f60`, cũng đã tải và khớp mã
  băm) có `doctor`, `init`, `health`; chỉ dùng tới nếu kết nối hỏng cần chẩn đoán.
- Đường mạng: chỉ gọi **ra** `api.openai.com:443` (`/v1/tunnel/*`). Không mở cổng vào, không đổi tường
  lửa. Cổng theo dõi `/healthz`, `/readyz` chỉ nghe loopback.
- Biến môi trường: `CONTROL_PLANE_API_KEY`, `CONTROL_PLANE_TUNNEL_ID` (đọc từ tệp ở bước 4) và
  `MCP_COMMAND` (lệnh chạy máy chủ thử qua stdio).
- Giới hạn tệp: cả `tunnel-client` và máy chủ thử chạy trong `deploy/box/landlock.py`. Chỉ đọc `/usr`,
  `/etc`, `/proc`, repo này, Python của `uv` và tệp chạy; chỉ ghi `/dev` và thư mục
  `~/.local/share/chalicelab-agent-bridge/tunnel`. Đã đo với máy chủ thử (08/12): hai công cụ chạy
  được, còn `~/.ssh`, `~/.kube`, `~/.config/chalicelab`, phiên Codex của hộp đều bị chặn, repo không
  ghi được. Thư mục `run/` (nơi có socket của CAO) cố ý nằm ngoài vùng này.
- Giới hạn mạng theo tên miền (network namespace + proxy như hộp CAO): **chưa làm** cho lần đo này,
  để dành cho bản chạy lâu dài ở Phase 3.
- Chạy như dịch vụ mức người dùng trên Linux: tài liệu không có, **chưa kiểm**. Lần đo này chạy tay và
  tắt ngay sau khi đo.

> "Keep `tunnel-client run ...` healthy while you create or test the app."

## Bước 6: thêm máy chủ trong ChatGPT và gọi thử

Làm sau khi agent báo tunnel đã sẵn sàng (`/readyz` trả tốt).

1. `chatgpt.com/plugins` → dấu cộng → **Add custom MCP server** → **Connection: Tunnel**.
2. Chọn tunnel trong danh sách, hoặc dán mã tunnel.
3. Xác thực: chọn **No authentication** (ba lựa chọn là "**OAuth**, **No authentication**, and
   **OAuth or no authentication**"). Lần đo này phía sau chỉ có máy chủ thử; gateway thật sẽ quyết lại
   ở Phase 3.
4. **I understand and want to continue** → **Create as a plugin** → cài.
5. Mở cuộc trò chuyện mới, gõ `@`, chọn plugin (phải chọn lại ở mỗi tin nhắn), rồi lần lượt nhờ nó:
   gọi `probe_read`; gọi `probe_write` với một ghi chú ngắn.
6. Báo lại: ChatGPT có hỏi xác nhận trước khi gọi công cụ ghi không, và nó hiện gì.

Chỉ làm được trên bản web của ChatGPT.

## Nếu ChatGPT không liệt kê tunnel

> "Usually one of three reasons: the tunnel was created without the correct workspace scope, the
> connector operator does not have Tunnels **Use**, or the local daemon is not running and ready."

> "verify that the tunnel is associated with the target ChatGPT workspace, not only with a Platform
> organization" "and that the app creator has Tunnels **Read** + **Use**."

## Giới hạn ảnh hưởng tới thiết kế

| Giới hạn | Giá trị |
|---|---|
| Hạn trả lời một yêu cầu | 120 giây, tính cả thời gian chờ trong hàng |
| Tần suất | 600 yêu cầu mỗi phút |
| Kích thước một yêu cầu hoặc trả lời | 10 MiB |

Vì hạn 120 giây, mọi công cụ của gateway phải trả lời ngay (trả mã workflow, rồi ChatGPT hỏi lại
trạng thái). Không công cụ nào được chờ agent làm xong.

## Tắt và gỡ

Dừng tiến trình `tunnel-client` là hết đường vào: không còn gì nghe phía máy này. Muốn gỡ hẳn thì xoá
plugin trong ChatGPT, xoá tunnel và thu hồi khoá chạy trên Platform, xoá tệp ở bước 4.
