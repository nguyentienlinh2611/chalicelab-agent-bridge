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
| 4 | Linh | Cất mã tunnel, khoá và mã tổ chức vào một tệp quyền 600 trên máy này |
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

## Bước 4: cất ba giá trị vào máy

Tệp `~/.secret/chatgpt-tunnel` (Linh chọn chỗ này ngày 08/12; đổi chỗ thì đặt biến
`BRIDGE_TUNNEL_SECRET`). `deploy/tunnel.py` tìm ba giá trị theo mẫu, nên nhãn đứng trước ghi sao cũng
được:

```
tunnel_id: tunnel_...
api_key: sk-...
organization_id: org-...
```

- **Mã tổ chức là bắt buộc**, dù tài liệu chỉ nhắc tới nó ở phần trợ giúp của cờ. Thiếu nó, đo ngày
  08/12: OpenAI trả `401 tunnel_active_organization_required` ("set --control-plane.organization-id,
  CONTROL_PLANE_ORGANIZATION_ID ... to the tunnel's organization ID"). Lấy ở trang cài đặt chung của tổ
  chức trên Platform (mục Organization ID); đường bấm này tôi ghi theo trí nhớ, **chưa kiểm**.
- Nên đặt quyền `chmod 700 ~/.secret; chmod 600 ~/.secret/chatgpt-tunnel` (lúc đo tệp đang là 664).
- Đừng dán các giá trị này vào khung chat. Agent chỉ đọc tệp bằng chương trình, không in ra, không
  `source`.

## Bước 5: chạy `tunnel-client` (agent làm; Linh duyệt ngày 08/12)

```bash
python3 deploy/tunnel.py up      # tiền cảnh; nhật ký ở ~/.local/share/chalicelab-agent-bridge/tunnel/tunnel-client.log
python3 deploy/tunnel.py down
```

**Đã đo 08/12:** `tunnel-client` khởi động trong hộp, chạy được máy chủ thử qua stdio, tới được
`api.openai.com` qua proxy. Lần chạy đầu bị từ chối 401 vì thiếu mã tổ chức (xem bước 4), nên **chưa có
lần poll nào thành công**.

- Tệp chạy: bản `tunnel-client-runtime` v0.0.22 cho linux-amd64 (`0.0.22 git sha a6b1820… flavor=runtime`),
  tải từ trang phát hành của `openai/tunnel-client` trên GitHub, đặt ở
  `~/.local/share/chalicelab-agent-bridge/tunnel-client/`. Mã băm SHA-256 của tệp zip
  `4160aa11731139c9403b71fa90bc4a92f9680b85af13d8d65e57dedc68c94ac5`, khớp tệp `SHA256SUMS.txt` của
  chính bản phát hành (nghĩa là tải về không hỏng, không phải một nguồn kiểm chứng độc lập).
- Vì sao bản runtime: nó chỉ có lệnh `run` (đã xem `--help`), không có lệnh quản trị và không kèm
  `cloudflared`. Bản đầy đủ (zip `6705617905a007c3985e97833d809d451777ad6288d64d5fcbc08295db644f60`,
  đã tải, khớp mã băm, chưa chạy) có `doctor`, `init`, `health`.
- Cờ đang dùng (đối chiếu với `run --help`): `--http-proxy`, `--control-plane.poll-channel main`,
  `--mcp.oauth-discovery disabled`, `--harpoon.hosts-include-loopback=false`,
  `--harpoon.hosts-include-private=false`, `--mcp.command "<python> -m agent_bridge.probe"`,
  `--health.unix-socket`, `--log.file`. Khoá, mã tunnel, mã tổ chức đi qua biến môi trường
  `CONTROL_PLANE_API_KEY`, `CONTROL_PLANE_TUNNEL_ID`, `CONTROL_PLANE_ORGANIZATION_ID`.

### Harpoon: vì sao tunnel-client phải nằm trong hộp có ranh giới mạng

`tunnel-client` có sẵn một máy chủ MCP nhúng tên Harpoon: "an embedded MCP server that exposes an
allowlisted, buffered HTTP client with labeled targets". Đích của nó đến từ cấu hình hoặc từ việc dò
OAuth, và mặc định nó coi địa chỉ loopback và địa chỉ mạng riêng là đích hợp lệ để tự đăng ký
(`--harpoon.hosts-include-loopback`, `--harpoon.hosts-include-private`, mặc định `true`). Nghĩa là cấu
hình sai một chỗ thì phía ChatGPT có thể gọi HTTP tới một máy trong mạng LAN qua chính tunnel này.

Ta đóng nó hai lớp:

1. Cờ: chỉ poll kênh `main` ("Once configured, this is an allowlist: omitted channels are disabled"),
   tắt dò OAuth, tắt hai cờ tự đăng ký, không khai đích nào. Nhật ký lúc chạy: `target_count=0`, kênh
   đăng ký chỉ có `main`, "OAuth discovery disabled by configuration".
2. Ranh giới thật, không phụ thuộc cờ: `deploy/tunnel.py` chạy nó trong một hộp bubblewrap riêng.

| Phép đo trong hộp tunnel (08/12, `tests/test_tunnel_box.py`) | Kết quả |
|---|---|
| `api.openai.com:443` qua proxy | tới được (401 vì không đưa khoá) |
| `github.com`, `api.anthropic.com` qua proxy | bị từ chối |
| `192.168.1.140:6443` (cụm k3s), qua proxy và trực tiếp | không tới được |
| `api.openai.com` không qua proxy | không tới được (không có mạng ngoài loopback của hộp) |
| `127.0.0.1:9889` (cao-server) | không tới được |
| `~/.ssh`, `~/.secret`, `~/.config`, `~/.kube`, `chalicelab-deploy`, `run/` và `home/` của hộp CAO | không tồn tại trong hộp |
| Ghi vào mã của repo, vào thư mục tệp chạy | không ghi được |
| Biến môi trường chứa khoá khi chạy `tunnel.py run` | không có |

Máy chủ thử là tiến trình con của `tunnel-client`, nên nó thừa hưởng biến môi trường chứa khoá chạy. Chấp
nhận được với máy chủ thử (nó không đọc biến đó, không có mạng). Gateway thật sẽ chạy ngoài hộp này và
nối qua socket, không qua stdio.

### `/readyz` không chứng minh đã nối được OpenAI

Đo 08/12: trong lúc mọi lần poll đều bị 401, `/readyz` vẫn trả `ready` và `/healthz` trả `live`. Muốn
biết tunnel có thật sự nối được thì đọc nhật ký: không được có dòng `poll failed`.

```bash
T=~/.local/share/chalicelab-agent-bridge/tunnel
curl -s --unix-socket $T/health.sock http://x/readyz
grep -c 'poll failed' $T/tunnel-client.log
```

Nhật ký có in mã tunnel. Che nó trước khi dán đi đâu.

Chưa làm: chạy như dịch vụ (tài liệu chỉ có mẫu systemd mức hệ thống). Hiện chạy tay, tắt sau khi đo.

> "Keep `tunnel-client run ...` healthy while you create or test the app."

## Bước 6: thêm máy chủ trong ChatGPT và gọi thử

Làm sau khi agent báo tunnel đã nối được (nhật ký không còn dòng `poll failed`).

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
