# Agent Bridge Live (AB-LIVE-1): dashboard chỉ đọc

Backend phát trực tiếp và giao diện Việt/Anh cho run của cầu nối. **Hiện chỉ có dữ liệu DEMO.** Chưa nối Bridge hay CAO
thật, chưa phát hành ra ngoài máy, chưa triển khai.

## Chạy và kiểm

```sh
PYTHONPATH=src python3 -m agent_bridge.live --demo --state /tmp/ab-live-demo   # http://127.0.0.1:8765/
pytest -q tests/test_live.py
node tests/live_browser_check.mjs   # Chrome không đầu, loopback, khoảng 30 giây; node >= 22, không cần gói nào
```

`--port` (mặc định 8765), `--tick` (giây giữa hai sự kiện giả, 0 là đứng yên), `--state` (bỏ trống thì dùng thư mục tạm
mới, không sống qua khởi động lại). Chỉ dùng thư viện chuẩn, không tải gì từ ngoài. Không có `--demo` thì chương trình
thoát với mã 2.

## Các phần

| Tệp trong `src/agent_bridge/live/` | Việc |
| --- | --- |
| `schema.py` | khuôn v1 (danh sách cho phép) và làm sạch chữ |
| `store.py` | sổ sự kiện bền JSONL, mã sự kiện, con trỏ, dọn lịch sử |
| `server.py` | `Hub` (trạng thái hiện tại), HTTP + SSE, quyền truy cập, dòng lệnh |
| `adapter.py` | đầu ra công cụ đọc của cầu nối → khuôn v1 (hàm thuần, chưa ai gọi với dữ liệu thật) |
| `demo.py` | dữ liệu giả |
| `static/` | giao diện |

Không module nào có sẵn import `agent_bridge.live`. `live` chỉ dùng `redact.redact`, `runs.plain` và `options.EFFORTS`.

## API (chỉ GET)

| Đường | Trả về |
| --- | --- |
| `/api/v1/snapshot?workspace=&state=&q=&archived=no\|only\|all&offset=&limit=` | `schema`, `mode`, `cursor`, `observed_at`, workspaces, `needs_you`, runs (tối đa 100), `total` |
| `/api/v1/runs/<id>` | một run cùng các bước (vai, model, mức, trạng thái, lần thử, phán quyết) |
| `/api/v1/runs/<id>/events?before=<run_seq>&limit=` | lịch sử của run, lùi theo `run_seq`, `older` |
| `/api/v1/stream?cursor=<epoch>.<seq>` | SSE: `bridge`, `heartbeat`, `resync` |

Sự kiện: `{v, id, seq, run_seq, run_id, type, ts, data}`, `type` là `status`, `progress`, `message`, `tool`, `result`,
`error` hay `needs_you`. Trạng thái run: `queued`, `running`, `completed`, `failed`, `cancelled`, `unknown`.

**Nối lại và mất dữ liệu.** `id` là `<epoch>.<seq>`, seq liền nhau và sống qua khởi động lại. EventSource gửi
`Last-Event-ID` khi tự nối lại, header đó thắng `cursor` trong URL. Server gửi `resync` rồi đóng khi con trỏ không phát
tiếp được: `epoch` (sổ được tạo mới), `expired` (cũ hơn phần còn giữ), `ahead`, `invalid`. Trình duyệt bỏ sự kiện có seq
đã thấy; thấy seq nhảy cóc thì tự tải lại (`gap`). Không nhận heartbeat quá ba nhịp thì báo im lặng và nối lại. Nguồn
không cập nhật quá 60 giây thì giao diện ghi "nguồn im lặng".

**Thứ tự.** Trang lấy snapshot (con trỏ) xong mới đọc lịch sử của run, nên một sự kiện hoặc đã nằm trong lịch sử, hoặc được
luồng phát sau con trỏ, có khi cả hai (bỏ trùng theo `id`). Câu trả lời lịch sử hỏi trước một lần tải lại thì bỏ.

**Trần trên trang.** Dòng thời gian giữ tối đa 300 sự kiện mới nhất của run, liền nhau; đầy thì bỏ cái cũ nhất theo
`seq`, ghi rõ ở cuối danh sách và dẫn tới `/api/v1/runs/<id>/events?before=<run_seq>&limit=100` (JSON) để đọc phần cũ. Hai
lần đọc cùng một run chồng nhau thì câu hỏi trước về sau bị bỏ.

**Giờ.** Khuôn chỉ nhận `YYYY-MM-DDTHH:MM:SS[.f](Z|±HH:MM)` và đổi về UTC tới giây (`…+00:00`); dạng khác bị từ chối. Sổ
đã ghi giờ ở dạng khác sẽ không mở được (sổ DEMO trước đây đã đúng dạng này).

**Bền.** Mỗi sự kiện được ghi và `fsync` trước khi phát. Một người ghi (`flock`). Dòng cuối dở thì cắt bỏ; hỏng ở chỗ
khác thì không mở sổ. Giữ ít nhất 2.000 sự kiện, dọn khi quá 3.000.

## Quyền truy cập và che dữ liệu

- Mặc định từ chối mọi yêu cầu. Chỉ `--demo` mở, và chỉ cho loopback. Server luôn gắn vào `127.0.0.1`.
- Kiểm `Host` (chống DNS rebinding), `Origin`, `Sec-Fetch-Site`. Có CSP `default-src 'none'`, `no-store`, tối đa 8 luồng.
- Không có đường ghi: POST, PUT, PATCH, DELETE, OPTIONS, HEAD trả 405. Không có start, stop, chat hay duyệt.
- Khoá lạ, loại lạ, kiểu sai, run hay workspace không có trong danh mục: bỏ, đếm vào `rejected`, không lưu.
- Chữ tự do (tên run, lời nhắn, câu hỏi, lỗi) đi qua `redact`, thay liên kết bằng `[link]`, đường dẫn tuyệt đối bằng
  `[path]`, hiện ký tự điều khiển, cắt độ dài. Giao diện chỉ dùng `textContent`.

**Nguồn thật: mặc định không có chữ tự do.** `adapter` không chép câu hỏi, nội dung xung đột, lỗi, tóm tắt, đầu ra hay
tham số lệnh; chỉ mã, lý do, bước, trạng thái, phán quyết, model, mức và tên công cụ trong danh sách cho phép. "Cần bạn"
chỉ nói có việc, loại gì, ở bước nào; nội dung thì xem qua Agent Bridge. Các trường chữ (`title`, `text`, `label`) chỉ có
dữ liệu giả của DEMO dùng. Khuôn và `Hub.publish` vẫn nhận chúng, nên nguồn mới không đi qua `adapter` phải tự giữ quy
tắc này, hoặc `Hub` phải từ chối chữ ngoài chế độ DEMO.

**Giới hạn phải nhớ.** Che bằng mẫu không bắt được mọi bí mật trong văn xuôi (mật khẩu viết thường, tên khách hàng, đoạn
mã trích trong câu). Loopback không phân biệt người dùng hay tiến trình trên máy, nên chỉ đủ cho dữ liệu giả. Số yêu cầu
thường (không phải SSE) chạy cùng lúc không có trần.

## Nguồn hiện có và chỗ thiếu

| Trường | Nguồn đã có | Thiếu |
| --- | --- | --- |
| workspace, giờ gửi, model và mức đã chọn | sổ run (`workspace`, `submitted_at`, `inputs`) | bỏ trống nghĩa là mặc định của CLI: không biết model thật |
| trạng thái run, bước, lần thử, phán quyết, mã lỗi | `get_workflow_status` | bước không có giờ bắt đầu hay kết thúc; phải hỏi lặp |
| lý do và bước của "Cần bạn" | `needs_input`, `policy_conflict`, `host_note` (không lấy nội dung) | "chờ duyệt kế hoạch" chưa có công cụ đọc liệt kê |
| kết cục | tệp kết quả (`status`) | chỉ có khi run xong |
| tên công cụ đã dùng, mã thoát lệnh kiểm | `get_execution_evidence` | chỉ sau khi run đóng; sổ lệnh do người làm tự ghi |
| lời nhắn, công cụ và tiến độ **trực tiếp** | không có | `get_agent_conversation` là văn bản tự do và bản ghi terminal, cố ý không lấy |
| hàng đợi | không có | cầu nối chạy một chuỗi một lúc; `queued` chỉ có trong DEMO |
| tên run dễ đọc, đã lưu trữ | không có | `objective` là input tự do, cố ý không lấy |

**Về luồng của CAO.** CAO 2.8.0 có `GET /workflows/runs/{id}/events` (SSE, bền, có báo khoảng hở). Theo mã đã cài, chỉ
tier YAML ghi vào bảng sự kiện đó (`workflow_service`), còn `script_runner` không ghi. `review_loop` của cầu nối chạy ở
tier script, nên luồng này sẽ rỗng cho run của ta. Đây là đọc mã, **chưa đo trên run thật**. Vì vậy `adapter.changes` so
hai lần đọc trạng thái: giờ của sự kiện là giờ quan sát, và trạng thái đổi rồi đổi lại giữa hai lần đọc thì mất.

## Vì sao chưa phát hành, và việc kế tiếp cho agent.chalicelab.com

Chưa có xác thực chủ sở hữu nào được kiểm chứng, nên không mở chế độ thật và không đụng DNS, tunnel hay proxy.

1. **Xác thực.** Chọn lớp xác thực danh tính đặt trước server. Server tự kiểm chữ ký và chủ thể của token, không tin
   header trần. Test: thiếu, sai, hết hạn, người khác đều bị từ chối. Thêm danh sách `Host` được phép (hiện chỉ loopback).
2. **Tiến trình đọc.** Unit riêng, chỉ đọc sổ run, tệp kết quả và `GET` của CAO, gọi `adapter` rồi `Hub.ingest`. Nhớ run
   nào đã lấy bằng chứng để `evidence_events` không phát lặp. Kiểm với CAO giả qua unix socket. Đo xem tier script có
   thật sự không ghi sự kiện.
3. **Nguồn trực tiếp.** Muốn có lời nhắn và tiến độ thì cần một kênh có khuôn do chính quy trình phát (ví dụ
   `review_loop` ghi tiến độ), không đọc terminal. Đây là quyết định thiết kế riêng.
4. **Làm cứng.** Trần kết nối và nhịp theo người dùng, TLS ở proxy, nhật ký truy cập không chứa nội dung, hạn giữ lịch sử.
5. Sau 1 đến 4, và khi Linh duyệt: tên miền, tunnel hay reverse proxy, unit triển khai.

**Còn nợ trước khi nối dữ liệu thật** (đã biết, chưa sửa):

- Nhận trạng thái chưa nguyên tử: `Hub.ingest` cập nhật danh mục trước khi sự kiện được ghi, và sau khi khởi động lại nó
  phát lại trạng thái cũ. Cần ghi sự kiện và điểm đã đọc trong cùng một lần.
- Ghi hay `fsync` hỏng giữa chừng có thể để lại dòng khiến sổ không mở được: cần đường phục hồi.
- Lúc mở, sổ được làm sạch lại và phải khớp từng chữ: đổi mẫu che làm sổ cũ bị coi là hỏng. Cần ghi phiên bản bộ làm sạch.
- Dữ liệu nguồn sai dạng lồng nhau gây lỗi không bắt thay vì bị từ chối.
- Chưa có xác thực chủ sở hữu được kiểm chứng và trần theo người dùng.
