# Agent Bridge Live (AB-LIVE-1): dashboard chỉ đọc

Backend phát trực tiếp và giao diện Việt/Anh cho run của cầu nối. **Thứ chạy được vẫn chỉ là DEMO.** Bộ đọc sổ
việc của cổng (AB-LIVE-2A, mục dưới) đã có, kiểm thử bằng dữ liệu giả, nhưng chưa nối vào đâu: chưa đọc Bridge hay CAO
thật, chưa phát hành ra ngoài máy, chưa triển khai.

## Chạy và kiểm

```sh
PYTHONPATH=src python3 -m agent_bridge.live --demo --state /tmp/ab-live-demo   # http://127.0.0.1:8765/
pytest -q tests/test_live.py tests/test_live_gate.py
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
| `gate_source.py` | sổ việc của cổng → sự kiện có kiểu (AB-LIVE-2A, chưa ai gọi) |
| `demo.py` | dữ liệu giả |
| `static/` | giao diện |

Không module nào có sẵn import `agent_bridge.live`. `live` chỉ dùng `redact.redact`, `runs.plain`,
`runs.book_read`, `runs.book_running` và `options.EFFORTS`.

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
khác thì không mở sổ. Ghi hay `fsync` hỏng thì sổ thôi nhận ghi tới khi được mở lại.
Giữ ít nhất 2.000 sự kiện, dọn khi quá 3.000.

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
dữ liệu giả của DEMO dùng. Từ AB-LIVE-2A, `Hub` ở mọi chế độ khác `demo` từ chối ba trường đó, và không mở sổ sự kiện
đã mang chúng.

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

## Nguồn từ sổ việc của cổng (AB-LIVE-2A, `gate_source.py`)

`Exporter(hub, log_path, book).poll()` đọc `hostexec.log` (cổng ghi một dòng JSON khi một việc **kết thúc**) và phát sự
kiện. Hai đường dẫn do người gọi đưa, không có mặc định. Chưa có chế độ dòng lệnh nào dùng nó.

| Dòng của cổng | Sự kiện kết thúc việc (nhiều nhất một cho mỗi dòng) |
| --- | --- |
| `claude` có `session_id`, không `error_class` | `status` của bước, `unknown`, `elapsed_ms` (tính cả lúc chờ); bước lạ thì `tool` `gate.claude`, không `ok` |
| `check` có mã thoát, không `error_class` | `result` `check`, `exit_code` |
| việc khác; `claude` bị từ chối; `check` không có mã thoát | `tool` `gate.<việc>`, `ok` |
| `scratch` | không có; đếm vào `ignored` |
| ngoài khuôn, hay run không có dòng sổ `host` trong workspace được phép | không có; đếm vào `rejected` |

**Trạng thái của run là sự kiện dữ liệu kèm, tách riêng,** không phải thêm một việc kết thúc. Lần đầu gặp một run, exporter
phát một `status` phạm vi `run` (`running` hay `unknown`, theo sổ run) với mã riêng, ngay trước sự kiện kết thúc việc của
dòng đó. Nên dòng đầu của một run cho hai sự kiện được lưu. Về sau, khi sổ run nói run không còn chạy, có thêm một `status`
`unknown`, không gắn với dòng nguồn nào. Xong hay hỏng thì cổng không biết: chờ trạng thái của CAO (2B).

**Phiên xong là `unknown`** vì đóng terminal là giết phiên: xong bình thường và quá hạn có thể cho cùng mã thoát.

**Chỉ lấy** `ts`, `job`, `run_id`, `step`, `exit`, `seconds`, và việc có hay không `session_id`, `error_class`. Mã bước lạ
thì bỏ bước, giữ sự kiện. Khoá lạ thì cả dòng bị từ chối: thêm khoá vào `log_job` mà quên chỗ này thì hiện ra thành số
`rejected`. Với dòng bị từ chối hay bỏ qua, không chữ nào và không băm riêng của dòng nào được giữ hay phát ra. Byte của nó
chỉ góp vào một băm toàn vẹn **cộng dồn** của cả phần nguồn đã đọc; băm đó riêng tư, nằm trong sổ Live, không tới trình duyệt.

**Workspace** lấy từ sổ run, cũng là dữ liệu không tin được: phải trùng một mục trong danh sách của `Hub`. Workspace đầu tiên
của một run được lưu riêng trong sổ Live và cố định; dòng sổ run mất hay đổi về sau không đổi được nó. Danh sách hẹp lại tới
mức thiếu một workspace đã lưu thì không mở.

**Chỗ đã đọc** (`dev`, `ino`, `off`, `skip`, băm cộng dồn, hai số đếm) được ghi cùng dòng với sự kiện, hay bằng một dòng
`mark` riêng khi lượt đọc không kết thúc bằng sự kiện. Một lượt đọc nhiều nhất 500 dòng hay 256 KiB, nên sập thì đọc lại nhiều
nhất chừng đó. Dòng dài quá 64 KiB đếm một lần rồi bỏ tới hết dòng, kể cả qua lần khởi động lại.

**Dừng hẳn** với một mã cố định, không tự theo tệp mới: `source_missing`, `source_unusable` (symlink, sai chủ, người khác
ghi được), `source_replaced`, `source_truncated`, `source_changed`, `source_too_large` (64 MiB), `failed` (lỗi khác, như sổ
Live không ghi được). Xoay sổ, khôi phục từ bản sao, hay số `dev` đổi sau khi khởi động máy cũng dừng. Muốn chạy tiếp sau lỗi
nguồn thì dùng thư mục Live mới: epoch mới, trình duyệt nhận `resync`. Khi dừng, `observed_at` đứng yên nên giao diện báo
nguồn im lặng.

**Sổ của cổng** (`store.Log(gate=True)`) có `"kind":"gate"` ở đầu, chỉ nhận danh sách riêng `schema.gate_event` cả lúc ghi
lẫn lúc đọc lại, đòi thư mục riêng tư, và mỗi lần mở thì ghi lại cả tệp (`fsync`, đổi tên). Sổ DEMO giữ nguyên định dạng. Mở
loại này bằng loại kia thì bị từ chối.

**Mô hình sập.** Tiến trình chết ở bất kỳ lệnh nào; mất điện với `fsync` được đĩa tôn trọng, hệ tệp trên máy; tệp nguồn giữ
nguyên phần đã đọc; chỉ exporter ghi sổ Live. Trong đó, một dòng nguồn cho nhiều nhất một sự kiện kết thúc việc được lưu, và
mã của sự kiện đã lưu không đổi sau khi khởi động lại. Trình duyệt có thể nhận lại một sự kiện và bỏ trùng theo `id`. Ngoài mô
hình đó không hứa gì. `log_job` không `fsync`: mất điện có thể làm nguồn ngắn đi, khi đó exporter dừng.

**Cùng uid: giới hạn vẫn còn.** Người làm chạy bằng tài khoản của chủ máy. Thay tệp, cắt ngắn, sửa phần đã đọc thì bị thấy
(sửa ở xa 4 KiB cuối thì chỉ thấy lúc mở lại). **Không nhận ra được:** dòng giả thêm vào cuối, sổ run giả, hay cả sổ Live viết
lại với băm khớp; băm cộng dồn không có khoá nên ai cùng uid cũng tính lại được. Đây là "theo sổ của cổng", không phải bằng
chứng chống sửa.

**Không có:** lúc một bước bắt đầu (bước dài thì im lặng tới khi xong), chữ của agent, tên repo của lệnh kiểm, workspace
`box`, và run chưa có việc nào kết thúc.

## Vì sao chưa phát hành, và việc kế tiếp cho agent.chalicelab.com

Chưa có xác thực chủ sở hữu nào được kiểm chứng, nên không mở chế độ thật và không đụng DNS, tunnel hay proxy.

1. **Xác thực.** Chọn lớp xác thực danh tính đặt trước server. Server tự kiểm chữ ký và chủ thể của token, không tin
   header trần. Test: thiếu, sai, hết hạn, người khác đều bị từ chối. Thêm danh sách `Host` được phép (hiện chỉ loopback).
2. **Tiến trình đọc.** Unit riêng, tách khỏi tiến trình nhìn ra mạng (tiến trình đó không được đọc STATE). Phần sổ của cổng
   đã có (AB-LIVE-2A); còn tệp kết quả và `GET` của CAO (2B), gọi `adapter` rồi `Hub.ingest`. Nhớ run
   nào đã lấy bằng chứng để `evidence_events` không phát lặp. Kiểm với CAO giả qua unix socket. Đo xem tier script có
   thật sự không ghi sự kiện.
3. **Nguồn trực tiếp.** Muốn có lời nhắn và tiến độ thì cần một kênh có khuôn do chính quy trình phát (ví dụ
   `review_loop` ghi tiến độ), không đọc terminal. Đây là quyết định thiết kế riêng.
4. **Làm cứng.** Trần kết nối và nhịp theo người dùng, TLS ở proxy, nhật ký truy cập không chứa nội dung, hạn giữ lịch sử.
5. Sau 1 đến 4, và khi Linh duyệt: tên miền, tunnel hay reverse proxy, unit triển khai.

**Còn nợ trước khi nối dữ liệu thật** (đã biết, chưa sửa):

- Nhận trạng thái chưa nguyên tử (đường `adapter`; nguồn sổ cổng không mắc): `Hub.ingest` cập nhật danh mục trước khi sự kiện được ghi, và sau khi khởi động lại nó
  phát lại trạng thái cũ. Cần ghi sự kiện và điểm đã đọc trong cùng một lần.
- Lúc mở, sổ được làm sạch lại và phải khớp từng chữ: đổi mẫu che làm sổ cũ bị coi là hỏng. Cần ghi phiên bản bộ làm sạch.
- Dữ liệu nguồn sai dạng lồng nhau gây lỗi không bắt ở `adapter` thay vì bị từ chối.
- Chưa có xác thực chủ sở hữu được kiểm chứng và trần theo người dùng.
