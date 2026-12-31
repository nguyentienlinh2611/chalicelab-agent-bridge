# Nối ChatGPT qua OpenAI Secure MCP Tunnel

Bản này thay bản trước (bản đó còn nhiều chỗ "chưa kiểm" và dùng sai tên biến `TUNNEL_ID`). Mọi câu
trong ngoặc kép chép nguyên từ tài liệu chính thức của OpenAI, đọc lại ngày 08/12/2026 (hướng dẫn
Secure MCP Tunnel, hướng dẫn người dùng và README của `openai/tunnel-client`). Chỗ nào tài liệu không
nói, tôi ghi "chưa kiểm".

## Mục đích: đo cổng số 5 của Phase 0 (đã đạt 08/12/2026)

Cổng 5: ChatGPT.com, bằng tài khoản Business của Linh, gọi được **một công cụ đọc và một công cụ ghi**
của một máy chủ MCP nằm trên máy này. Kết quả và bảng giờ: `docs/poc-results.md`, mục "Cổng 5". Tunnel
đang tắt; plugin thử trong ChatGPT sẽ báo lỗi cho tới khi tunnel chạy lại.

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

Tệp `~/.config/chalicelab/openai-tunnel.env`, quyền 600 (đổi chỗ thì đặt biến `BRIDGE_TUNNEL_SECRET`):

```
CONTROL_PLANE_TUNNEL_ID=tunnel_...
CONTROL_PLANE_API_KEY=sk-...
```

`deploy/tunnel.py` tìm các giá trị theo mẫu (`tunnel_` + 32 hex, `sk-...`, và `org-...` nếu có), không
`source` tệp. Đừng dán các giá trị này vào khung chat.

**Khoá phải được tạo đúng chỗ.** Đo ngày 08/12: với khoá đầu tiên (Linh nói là tạo nhầm), OpenAI trả
`401 tunnel_active_organization_required` ("this tunnel requires an active organization context ... set
--control-plane.organization-id, CONTROL_PLANE_ORGANIZATION_ID ... to the tunnel's organization ID") cho
mọi lần poll. Với khoá tạo lại, cùng mã tunnel, poll được ngay mà không cần mã tổ chức. Khoá đầu sai ở
đâu thì tôi không biết (không đọc được từ phía máy này). Nếu gặp lại lỗi đó: tạo lại khoá trong đúng tổ
chức của tunnel, hoặc thêm một dòng `org-...` vào tệp (đường này có trong mã nhưng **chưa đo**).

## Bước 5: chạy `tunnel-client` (agent làm; Linh duyệt ngày 08/12)

```bash
python3 deploy/tunnel.py up probe   # máy chủ thử hai công cụ (cổng 5 đã đo bằng chế độ này)
python3 deploy/tunnel.py up gateway # gateway 17 công cụ sau tunnel, cùng approver nếu đã ghi danh Telegram (cần Linh duyệt, cần hộp CAO đang chạy)
python3 deploy/tunnel.py down       # nhật ký của tunnel-client ở ~/.local/share/chalicelab-agent-bridge/tunnel/
```

Ở chế độ gateway, `tunnel.py` chạy gateway **ngoài** hộp tunnel (`python -m agent_bridge.gateway serve`,
nghe MCP qua HTTP trên unix socket quyền 600 `run/gateway.sock`, nhật ký `run/gateway.log`) rồi cho
`tunnel-client` nối vào socket đó bằng `--mcp.server-url "channel=main,url=http://gateway/mcp,unix-socket=…"`.
Binary của bên thứ ba vì vậy chỉ nói được MCP với 17 công cụ; nó không thấy socket của CAO. Đo cục bộ
08/12: từ trong hộp tunnel (không khoá, không nối OpenAI) `curl` qua socket gọi được `tools/list` (11 công
cụ) và `list_workspaces`; Host khác `gateway` bị 421, có `Origin` lạ bị 403. Đo 09/12 khi chạy `up gateway` (Linh duyệt): `tunnel-client` 0.0.22 nhận cờ `unix-socket=`, nhật ký ghi
`mcp session initialized … server_name=chalicelab-agent-bridge`, và `/health?details=true` báo `control-plane`
`status: ok` sau lần poll đầu.

Nếu lúc bật tunnel `gateway/telegram.json` đã có (Linh đã ghi danh Telegram, xem `README.vi.md`), `tunnel.py` chạy
thêm `python -m agent_bridge.approver` cạnh gateway, cũng ngoài hộp (nó giữ token bot và gọi `api.telegram.org`),
nhật ký `run/approver.log`. Tắt tunnel là tắt cả hai.

Từ 09/12: `up` trần chỉ in cách dùng, phải gõ rõ `up gateway` hay `up probe`. Socket, nhật ký của gateway và
tệp pid nằm ở `run/`, thư mục hộp tunnel không thấy; trong hộp chỉ có hai tệp socket (proxy, gateway). Thư mục
`tunnel/` là vùng ghi của `tunnel-client`: máy chủ không ghi gì vào đó, và đừng tin nội dung tệp trong đó.

**Đã đo 08/12:** `tunnel-client` khởi động trong hộp, chạy được máy chủ thử qua stdio, tới được
`api.openai.com` qua proxy. Lần chạy đầu bị 401 (khoá tạo nhầm, xem bước 4). Lần hai với khoá mới: lấy
được thông tin tunnel (`tunnel metadata fetched name=chalicelab-agent-bridge`), `control-plane` ở trạng
thái `polling`, `consecutive_failures: 0` sau hơn một vòng long-poll 30 giây.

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
  `--harpoon.hosts-include-private=false`, `--mcp.command "<python> -m agent_bridge.probe"` (chế độ `probe`),
  `--health.unix-socket`, `--log.file`. Khoá và mã tunnel đi qua biến môi trường `CONTROL_PLANE_API_KEY`,
  `CONTROL_PLANE_TUNNEL_ID` (và `CONTROL_PLANE_ORGANIZATION_ID` nếu tệp có mã `org-...`).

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

Đo 08/12: trong lúc mọi lần poll đều bị 401, `/readyz` vẫn trả `ready` và `/healthz` trả `live`. Chỗ nói
thật là `GET /health?details=true`: xem `components.control-plane` có `status: ok`, `last_success` mới và
`consecutive_failures: 0`.

```bash
T=~/.local/share/chalicelab-agent-bridge/tunnel
curl -s --unix-socket $T/health.sock 'http://x/health?details=true'
grep -c 'poll failed' $T/tunnel-client.log
```

Nhật ký có in mã tunnel. Che nó trước khi dán đi đâu.

Chưa làm: chạy như dịch vụ (tài liệu chỉ có mẫu systemd mức hệ thống). Hiện chạy tay, tắt sau khi đo.

> "Keep `tunnel-client run ...` healthy while you create or test the app."

## Bước 6: thêm máy chủ trong ChatGPT và gọi thử

Làm sau khi agent báo tunnel đã nối được (`control-plane` ở trạng thái `ok`, không có `poll failed`).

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

### Đã gặp 08/12: ChatGPT báo máy chủ MCP từ chối quyền truy cập

Linh thêm máy chủ qua Tunnel, chọn No authentication, ChatGPT báo: "Server MCP đã từ chối quyền truy cập.
Hãy kiểm tra cài đặt xác thực của bạn và nếu đang dùng đường hầm, hãy kiểm tra cả quyền truy cập không
gian làm việc của đường hầm đó."

Số đo phía máy này lúc đó:

- `tunnel-client` đang chạy, `control-plane` ở trạng thái `polling`, không lỗi.
- Không yêu cầu nào tới nơi: `queue.enqueued: 0`, `dispatcher.completed: 0`, nhật ký không thêm dòng nào,
  sổ của máy chủ thử trống. Vậy OpenAI từ chối ở phía họ, trước khi xếp lệnh cho tunnel.
- Thông tin tunnel (tra chỉ-đọc bằng khoá chạy: `tunnel-client admin --json tunnels get <mã tunnel>` của
  bản đầy đủ, chạy trong cùng hộp) có **một** `organization_ids` và **không có** `workspace_ids`.

Khớp với tài liệu: "A tunnel associated only with a personal Platform organization doesn't automatically
appear in an Enterprise/Edu workspace." Cách sửa theo tài liệu: "If the Platform organization and ChatGPT
workspace are already linked, you can add the missing organization or workspace in Platform tunnel
settings." Trong bảng Tunnels trên Platform, bấm Edit ở dòng tunnel, thêm mã workspace vào ô
**Workspace IDs** ("Add workspace IDs if this tunnel should be available to ChatGPT workspaces").

**Kết quả sau khi Linh thêm mã workspace (08/12, 17:24):** lưu được, không gặp lỗi xác minh. Thông tin
tunnel giờ có một `workspace_ids` (chuỗi 36 ký tự, dạng UUID) cạnh `organization_ids`. ChatGPT tạo được
plugin, và hai lệnh đầu tiên tới máy này: một lệnh dò máy chủ (`openai-mcp-discover`) và một `tools/list`
trả về `probe_read`, `probe_write`; cả hai trả lời được nhận (HTTP 200).

Hai điều lúc đó chưa kiểm (giữ lại để biết đường nếu gặp lại):

- Chỗ lấy mã workspace. Bài trợ giúp của OpenAI chỉ nói trang General của Workspace settings quản lý
  "Workspace and organization identifiers"; mã có dạng UUID theo một bài khác.
- Lưu có được không. Trên diễn đàn OpenAI (06–08/2026) có người gặp "We couldn't automatically verify the
  association between these workspaces and organizations" (mã `tunnel_principal_association_unverified`)
  khi thêm workspace; OpenAI nói đã sửa ngày 11/08/2026. Tài liệu ghi đường còn lại là nhờ OpenAI gắn
  tay ("contact your OpenAI account team to request a reviewed manual association override").

Người thêm máy chủ trong ChatGPT cũng cần quyền Tunnels Read + Use; "Allow up to 30 minutes for a new
role assignment to propagate."

## Sau khi gateway khởi động lại

- **Làm mới kết nối trên ChatGPT sau mỗi lần gateway khởi động lại với danh sách công cụ đổi.** Bản có
  đăng ký workspace thêm hai công cụ (`register_workspace`, `get_workspace_status`), thành mười ba; bản có tắt và sửa workspace thêm
  `disable_workspace` và `update_workspace`, thành mười lăm; bản có danh sách model của người soát thêm
  `list_reviewer_models` và `update_reviewer_options`, thành mười bảy. Từ 12/12/2026
  gateway có mười một công cụ: `approve_plan`, công cụ duyệt bằng mã sáu số của bản đầu chặng 1, bị bỏ vì ngày
  11/12/2026 ChatGPT từ chối chuyển mã. ChatGPT có thể giữ danh sách công cụ đã đọc lúc kết nối; chưa làm mới thì nó
  có thể vẫn thấy công cụ cũ hoặc gọi theo lược đồ cũ (chưa đo cách ChatGPT xử lý). Gateway chạy không giữ phiên
  (`stateless_http`), nên khởi động lại không làm mất kế hoạch đang chờ duyệt: chúng nằm trong tệp ở
  `gateway/pending/`.
- **Không còn công cụ duyệt nào trên ChatGPT, nên không có hộp thoại xác nhận nào phải đọc.** Linh đọc kế hoạch trong
  tin Telegram (gateway dựng tin từ tệp chờ duyệt của nó, không từ lời ChatGPT kể trong khung chat; mục tiêu, tiêu
  chí và câu trả lời trong tin vẫn là chữ ChatGPT đã chuyển, nên đọc chúng như dữ liệu không tin cậy) hoặc ở
  terminal (`approve <plan_ref>`), rồi bảo ChatGPT gọi lại `start_workflow`.
- **Approver chỉ được bật cùng tunnel.** `up gateway` chạy approver khi `gateway/telegram.json` đã có lúc đó. Ghi danh
  lần đầu thì bật (lại) tunnel sau khi ghi danh; ghi danh lại thì tắt tunnel trước (`README.vi.md`, mục "Duyệt kế
  hoạch"). Approver dừng hẳn khi tệp ghi danh đổi hay bị xoá, và tunnel không chạy lại nó.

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
