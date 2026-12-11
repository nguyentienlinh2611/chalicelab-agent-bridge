# Đo chặng 1 (10–11/12/2026): lỗi hết hạn bước, ba dạng câu trả lời, cỡ input

Tệp này ghi những gì đã đo trước khi viết mã của chặng 1 (người làm dừng lại hỏi Linh bằng đoạn `NEEDS_INPUT:`, và duyệt kế hoạch bằng mã sáu số). Không chép nội dung câu trả lời nào của agent. Ba tệp mẫu trong `tests/fixtures/` là chữ mẫu tự viết, đúng dạng đã đo.

## 1. Lỗi hết hạn bước (đọc mã, 10/12)

- CAO trả HTTP 504 với `detail = {"message", "kind": "timeout", "terminal_id"}`. Bước hỏng vì lý do khác là 502 (`kind` là `error` hoặc `provider_error`).
- Trong kịch bản, lỗi tới dưới dạng `cao_workflow.ShimHTTPError` có `.status` và `.body` (chuỗi JSON).
- Lỗi **không mang chữ nào của màn hình**, nên kịch bản không tự lấy được 40 dòng cuối. Gateway đọc bản ghi của bước lúc trả kết quả (Task 7).
- Bản ghi đó có còn màn hình sau khi bước hết hạn không: xem mục 6 (chưa đo).

## 2. Ba dạng câu trả lời của người làm

Đọc 18 bước của người làm (`propose`, `implement-n`) trong bảy run cũ qua socket của CAO, chỉ đọc:

- 15 bước **sạch**: đoạn cách nhau bằng dòng trống, đoạn dài bị ngắt ở khoảng 216 cột.
- 2 bước **khung**: mọi hàng đệm dấu cách tới 129 cột. Đo lại ngày 11/12/2026 cho thấy mô tả cũ thiếu một điều: **mỗi hàng chữ kết bằng một nét viền `│` (U+2502)** ở cột 129, tức hàng = chữ + dấu cách đệm + `│`.
  - Đa số hàng có ít nhất 2 dấu cách trước `│`; có hàng chỉ 1, có hàng 0 (chữ dính liền `│`).
  - Hàng phân cách đoạn là **một ký tự `│` duy nhất** (không đệm); sau đoạn cuối cũng có một hàng như vậy.
  - Hàng chữ không có viền trái, không thụt đầu dòng. Chữ trả về không kết bằng ký tự xuống dòng.
  - Hiếm: một hàng dài 182 có `│` ở vị trí 126 rồi dấu cách và chữ nối tiếp; vài hàng có viền ở cột 125 hoặc 127.
- 1 bước **thô** (CAO không tách được câu trả lời nên trả cả màn hình): có mã màu; các hàng của câu trả lời thụt 2 dấu cách (có hàng thụt 4); sau đó, đúng thứ tự: dòng trống, `✻ Crunched for 15s · done 7:20 AM`, dòng trống, 220 ký tự `─`, `❯`, 220 ký tự `─`, `  ⏵⏵ accept edits on (shift+tab to cycle)`.

Luật "lấy các dòng sau dòng trống cuối cùng" của spec vì thế sai ở hai dạng sau. Luật đã sửa nằm ở Task 3; riêng dạng khung cần coi `│` là khoảng trắng.

Mỗi dạng có một tệp mẫu: `tests/fixtures/step-output-clean.txt`, `-panel.txt`, `-raw.txt`. Cả ba kết thúc bằng đoạn `NEEDS_INPUT:` chứa cùng một câu hỏi 859 ký tự; test của Task 3 đọc chúng. Đã kiểm: `question()` (có sửa `│`) trả đúng `normalise(QUESTION)` trên cả ba.

### Bảng 18 bước

| Run (đuôi mã) | Bước | Dạng | Số hàng | Bề rộng lớn nhất |
|---|---|---|---|---|
| 1042-d7c1 | implement-1 | khung | 15 | 129 |
| 1042-d7c1 | propose | sạch | 35 | 218 |
| 1957-df3b | implement-1 | sạch | 13 | 216 |
| 1957-df3b | propose | thô | 51 | 337 |
| 2209-4e60 | implement-1 | khung | 26 | 182 |
| 2209-4e60 | propose | sạch | 33 | 216 |
| c1-cancel | propose | sạch | 23 | 216 |
| c1-semver | implement-1 | sạch | 7 | 213 |
| c1-semver | implement-2 | sạch | 8 | 215 |
| c1-semver | propose | sạch | 38 | 213 |
| poc1 | implement-1 | sạch | 11 | 214 |
| poc1 | implement-2 | sạch | 14 | 217 |
| poc1 | implement-3 | sạch | 15 | 216 |
| poc1 | implement-4 | sạch | 14 | 218 |
| poc1 | implement-5 | sạch | 16 | 217 |
| poc1 | propose | sạch | 28 | 216 |
| poc1-r2 | implement-1 | sạch | 7 | 216 |
| poc1-r2 | propose | sạch | 36 | 218 |

Tổng: {'thô': 1, 'sạch': 15, 'khung': 2} trên 18 bước, 7 run

### Lệnh đã dùng (chỉ đọc: `GET /workflows/runs` và `GET /workflows/runs/<id>`)

```python
"""Chỉ đọc: bảng các bước của người làm (propose, implement-n) trong mọi run CAO còn giữ.
In mã run rút gọn, bước, dạng, số hàng, bề rộng lớn nhất. Không in nội dung câu trả lời."""
from agent_bridge import cao

rows = []
for r in cao.call("GET", "/workflows/runs"):
    rid = r.get("run_id") or r.get("id")
    full = cao.call("GET", f"/workflows/runs/{rid}")
    for s in full.get("steps") or []:
        sid = s.get("id") or ""
        if not (sid == "propose" or sid.startswith("implement-")):
            continue
        text = (s.get("result") or {}).get("text") or ""
        if not text:
            continue
        lines = text.split("\n")
        shape = "thô" if "\x1b" in text else "khung" if any(l.strip() == "│" for l in lines) else "sạch"
        rows.append((rid[-9:], sid, shape, len(lines), max(len(l) for l in lines)))
print("| Run (đuôi mã) | Bước | Dạng | Số hàng | Bề rộng lớn nhất |")
print("|---|---|---|---|---|")
for row in sorted(rows):
    print("| " + " | ".join(str(c) for c in row) + " |")
from collections import Counter
print()
print("Tổng:", dict(Counter(r[2] for r in rows)), "trên", len(rows), "bước,", len({r[0] for r in rows}), "run")
```

## 3. Cỡ input

CAO đếm `json.dumps(inputs, separators=(",", ":"))` ở dạng UTF-8 với `ensure_ascii` mặc định, nên mỗi chữ có dấu tốn 6 byte. Mục tiêu 4.000 và tiêu chí 6.000 ký tự toàn chữ có dấu là 60.030 byte: **vượt trần ngay ở run đầu**, hôm nay sẽ hiện thành "orchestrator error". Một cặp hỏi–đáp dài tối đa toàn chữ có dấu là 12.030 byte.

## 4. Trần 8.400 giây

Với công thức hiện tại `(2 + 2 × vòng) × (hạn bước + 30) + 300`: hạn 900 giây chạy được tối đa 3 vòng (7.740); 5 vòng cần hạn ≤ 645; 3 vòng cần hạn ≤ 982; 1 vòng cần hạn ≤ 1.995.

## 5. Các điều đã đo khác

- **Mã theo RFC 6238.** Với khoá `GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ` (chuỗi `12345678901234567890`), mã sáu số tại các giây 59, 1111111109, 1111111111, 1234567890, 2000000000 là `287082`, `081804`, `050471`, `005924`, `279037` (chạy bằng `hmac` của thư viện chuẩn).
- **Duyệt của CAO.** Mã kế hoạch gắn với input và trạng thái repo (commit lẫn tệp đang sửa); duyệt là vĩnh viễn. Cập nhật kịch bản: `GET /workflows/review_loop` trả `content_hash`, `PUT /workflows/review_loop` nhận `{"source", "expected_hash"}`. Mọi profile đã cài nằm trong mã kế hoạch.
- **Lỗ có sẵn.** `_cooldown` chỉ chặn khi run trước có trạng thái khác `completed`. Một run kết thúc bằng `escalated:step_timeout` sẽ là `completed` trong khi terminal của bước hết hạn còn sống khoảng 90 giây. Sổ kiểm toán ghi mọi tham số của mọi công cụ, nên tham số `code` phải được che.
- **M10** (hộp thoại của ChatGPT cho `approve_plan`) chỉ đo được khi công cụ đã có mặt; phần quan sát được hôm nay là mục 7.

## 6. Chạy đo trên `poc1` (Bước 3): đo 11/12/2026, run `wf-20261211-054806-probe`

Script: `docs/evidence/2026-12-10-stage1-probe.py` (hai pha `submit` rồi `measure`; cần một lần Linh duyệt ở terminal).

**Thứ tự bắt buộc:** chạy cả hai pha trên bản đang chạy dịch vụ (chép script vào cùng đường dẫn trong bản đó rồi chạy từ đó), **trước** khi đưa mã của nhánh chặng 1 lên, và Linh duyệt bằng lệnh `approve` **cũ** ở terminal. Script ghi tệp chờ duyệt theo khuôn phẳng của bản cũ; `approve` (và `pending`) của chặng 1 coi tệp đó là hỏng và xoá nó, nên lượt duyệt mất và phải nộp lại từ đầu (nộp lại trên mã mới vẫn gặp đúng chuyện đó).

Cần ghi vào đây:

1. Chữ của bước `propose` thuộc dạng nào trong ba dạng; `question()` có trả đúng `normalise(QUESTION)` không. — **dạng sạch** (6 hàng, 946 ký tự). `question()` (cả bản của kịch bản) **lấy được cả câu hỏi**; script báo "không khớp" chỉ vì người làm chép luôn hai dấu `<<<`/`>>>` của đề đo và bỏ dấu `` ` `` quanh tên hàm — lỗi chữ của đề đo, không phải của luật nhận. Câu hỏi 900 ký tự có dấu tới nguyên vẹn qua chỗ màn hình ngắt dòng.
2. Sau khi một bước hết hạn: trạng thái run và bước, trường `error`, số hàng có chữ của bản ghi, 5 hàng cuối (qua `redact`). Với 120 giây mỗi bước, bước hết hạn trước có thể là `review-proposal` (hay bước khác) chứ không chỉ `implement-1`: script đọc bước đầu tiên mà trạng thái hoặc trường `error` nói hết hạn, không có bước nào như thế mới dùng `implement-1`, và in tên bước đã đọc. — **không đo được: không bước nào hết hạn.** Run kết thúc `completed`. Claude Code tự đẩy `sleep 400` ra chạy nền rồi kết thúc lượt ("sleep 400 is running in the background…"), nên `implement-1` xong trước 120 giây. Bản ghi của bước (`GET …/steps/implement-1/transcript`) vẫn đọc được sau khi run kết thúc: 50 hàng có chữ, có màn hình. Gateway đọc phần cuối màn hình từ chính bản ghi đó, nên Task 7 giữ nguyên; hết hạn bước thật được thử ở nghiệm thu H18/H30 (bước bị kẹt ở hộp thoại). Điều mới thấy: **một bước có thể "xong" trong khi lệnh của người làm vẫn chạy nền** — người soát phải đọc kết quả thật, không tin lời người làm.
3. Terminal của bước hết hạn sống thêm bao lâu, so với `COOLDOWN_SECONDS = 120`. — terminal đã mất ngay lần hỏi đầu, không quá 2 giây sau khi run kết thúc (cận trên). Giữ 120.

Cách đọc kết quả:

| Thấy | Làm |
|---|---|
| Câu hỏi tới nguyên vẹn (chỉ lệch khoảng trắng) | Giữ Task 3 như viết |
| Câu hỏi mất chữ hoặc đoạn bị trộn với khung | Dừng trước Task 9, báo Linh: lối lùi của M15 (người làm ghi câu hỏi vào một tệp mà kịch bản đọc) là đổi thiết kế |
| Dạng màn hình thứ tư | Thêm tệp mẫu và ca test vào Task 3 trước khi đưa lên máy |
| Bản ghi của bước hết hạn có màn hình | Giữ Task 7 như viết |
| Bản ghi chỉ còn dòng lệnh khởi động | Vẫn giữ Task 7 (mã trả `screen_tail: null` kèm lời chỉ sang `get_agent_conversation`); ghi ở đây là lối lùi của M14 đang áp dụng |
| Terminal sống quá 120 giây | Nâng `COOLDOWN_SECONDS` lên số đo được cộng 30, sửa test đi kèm |

## 7. Hộp thoại xác nhận của ChatGPT (Bước 4, M10): chưa đo — chờ Linh

Linh nhờ ChatGPT chạy một việc cho `poc1` với tiêu chí dài khoảng 3.000 ký tự và chụp hộp thoại xác nhận của `start_workflow`. Ghi lại: có hiện đủ tham số không; tiêu chí dài có bị cắt không; có ô "nhớ lựa chọn" không. — chưa đo
