# Phần 7 — vận hành pipeline local

## Một lệnh, ba bước

```powershell
python -X utf8 scripts/run_pipeline.py
```

Luồng: **audit → ingestion → serving**. Runner chỉ điều phối các module đã có, không có bộ quy tắc chất lượng thứ hai và không huấn luyện model. Dùng Python standard library, chưa cần Airflow/Dagster hoặc scheduler.

Audit tạo báo cáo mới. Ingestion tự xác minh nguồn và audit một lần nữa; runner kiểm tra cùng audit ID trước khi cho serving chạy. Serving nhận **build ID trả về từ ingestion của lần chạy này**, không đoán bằng latest cũ.

## Kết quả và lịch sử

```text
reports/pipeline_latest.json
reports/pipeline_runs/<run_id>/
    run.json
    events.jsonl
    audit.json
    error.log       # chỉ có khi cần
```

- `run_id` dùng thời gian UTC và UUID suffix. Mỗi lần thực thi có thư mục riêng, kể cả khi tái sử dụng cùng artifact.
- `run.json` ghi lựa chọn chế độ, PID/Python version, hash runner, thời điểm, duration từng bước, trạng thái, counts, audit/build IDs và đường dẫn đầu ra.
- `events.jsonl` append sự kiện theo sequence, có flush/fsync để giữ dấu vết gần điểm ngắt. Đây không phải bảo đảm chống mất dữ liệu trong mọi sự cố hệ thống.
- `pipeline_latest.json` được cập nhật ngay khi lấy lock và vào RUNNING. Lỗi ở bước trước đánh FAILED/INTERRUPTED và SKIPPED các bước phụ thuộc, không lấy output cũ để giả thành công.
- Đầu ra immutable vẫn được giữ nếu lần chạy sau thất bại. Latest của các module riêng có thể còn artifact cũ; khi đọc trạng thái toàn luồng, dùng pipeline_latest và outputs của đúng run_id.
- Lịch sử được xem ở dashboard → Nguồn & phiên bản → Lịch sử chạy pipeline. UI hiển thị thời điểm thực thi UTC+7; JSON giữ UTC.

## Trạng thái

| Run status | Ý nghĩa | Exit |
|---|---|---:|
| SUCCESS | Ba bước hoàn thành, không WARN | 0 |
| SUCCESS_WITH_WARNINGS | Ba bước hoàn thành, cảnh báo nguồn được giữ | 0 |
| FAILED | Một bước thất bại; bước phụ thuộc bị bỏ qua | 1 |
| BLOCKED | Không lấy được lock; có log attempt riêng, không ghi đè latest của process đang chạy | 1 |
| PARTIAL | Đã tách accepted/quarantine, không xuất serving từ bản partial | 2 |
| INTERRUPTED | Người chạy ngắt hoặc phục hồi xác nhận process cũ đã dừng | 130 khi trực tiếp nhận Ctrl+C |

Stage status SUCCEEDED nghĩa là bước thực thi hoàn tất theo chính sách, không phải nguồn được chứng nhận sạch. Trong quarantine mode, audit nguồn có thể FAIL do lỗi record nhưng bước audit đã phân loại thành công; run cuối vẫn PARTIAL và không có serving output mới.

## Cờ lựa chọn

```powershell
python -X utf8 scripts/run_pipeline.py --fail-on-warn
python -X utf8 scripts/run_pipeline.py --quarantine-invalid
python -X utf8 scripts/run_pipeline.py --recover-stale
```

- `--fail-on-warn`: chặn ngay ở audit khi có WARN, không chạy các bước sau.
- `--quarantine-invalid`: chỉ xử lý lỗi record đã cho phép. Hash/schema/file/index lỗi vẫn chặn. Có record quarantine thì dừng trước serving và trả PARTIAL. Không tự thay đổi benchmark.
- `--recover-stale`: chỉ thu hồi lock khi xác nhận owner đã chết hoặc PID đã được tái sử dụng với creation time khác trên Windows. Process còn sống hoặc không đủ quyền xác minh thì chặn, không chiếm lock.

## Recovery và idempotency

`reports/pipeline.lock` ngăn hai runner cùng cập nhật trạng thái. Trên Windows kiểm tra process bằng API đọc trạng thái/creation time; không gửi tín hiệu để kiểm tra PID và không kill process khác. Lock chỉ bị xóa khi thuộc đúng lần chạy hoặc đã được xác minh stale qua cờ recovery.

Nếu process chết bất ngờ, run.json có thể còn RUNNING. Recovery đổi lần cũ thành INTERRUPTED, đánh dấu stage còn chạy bị ngắt, ghi sự kiện và bắt đầu **run mới**. Các stage đã hoàn chỉnh tạo artifact theo recipe; chạy lại sẽ kiểm tra bytes và REUSED. Đây là chạy lại an toàn, chưa phải resume từ checkpoint giữa một bảng.

Không xóa tay lock của process còn sống. Lock JSON hỏng hoặc thiếu lịch sử cần kiểm tra thủ công; runner không tự đoán quyền sở hữu. Lock chỉ phối hợp các lệnh runner; không ngăn người dùng sửa file hoặc chạy module thủ công, nên kiểm tra hash vẫn cần thiết.

## Bằng chứng

Tests có: chạy lại giữ cùng build, lỗi nguồn sau một lần thành công không thành công giả, lỗi ingestion dừng serving, strict WARN, partial, live lock không bị chiếm, Ctrl+C giả lập và CLI từ cwd khác.

Đặc biệt có thử nghiệm **process con thật tự thoát os._exit(77)** sau khi ingestion xong, trước serving. Lock và log RUNNING bị bỏ lại; --recover-stale xác minh owner chết, ghi INTERRUPTED và dùng lại ingestion build. Đây là thử nghiệm crash process trên nguồn giả, không phải chứng minh phục hồi sau mất điện hoặc lỗi filesystem thực tế.

Kết quả chạy thật và recovery demo được ghi ở `reports/pipeline_verification.json`; toàn bộ nguồn thật giữ nguyên hash. Chưa có scheduler, distributed lock, alerting bên ngoài, retention tự động hoặc nguồn streaming/incremental. Với một corpus local hiện tại, runner đủ đơn giản để hiểu và bảo vệ được thiết kế.
