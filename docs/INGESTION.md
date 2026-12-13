# Ingestion schema v2 — từ CSV nguồn đến hai bảng có truy vết

Ingestion là bước đưa dữ liệu từ nguồn vào cấu trúc thống nhất để các bước sau sử dụng. Phiên bản này là **batch ingestion theo snapshot**: nạp trọn ba CSV đã đăng ký, không phải crawler, stream hay hệ thống tự cập nhật dữ liệu mới.

## 1. Chạy và tìm đầu ra

Python 3.10+, chỉ standard library. Trong PowerShell tại thư mục project:

```powershell
python -X utf8 scripts/ingest_dataset.py
```

Lần đầu trả `CREATED`; cùng nguồn, code và audit chạy lại trả `REUSED`. Xem `reports/ingestion_latest.json`, trường `output_directory`, để tìm đúng bản đầu ra hiện tại.

```text
data/ingested/v2/<build_id>/
    reviews.jsonl
    review_labels.jsonl
    quarantine.jsonl
    validation.json
    audit.json
    ingestion_manifest.json
```

JSON Lines (JSONL): mỗi dòng vật lý chứa một đối tượng JSON. Comment nhiều dòng vẫn giữ nguyên khi đọc lại; ký tự xuống dòng được JSON escape khi ghi file. JSON hỗ trợ `null`, phù hợp với sentiment không áp dụng của OTHERS. Chọn định dạng này để học luồng dữ liệu và chạy ngay bằng Python; chưa tối ưu phân tích cột như Parquet.

## 2. Luồng chạy và hàm cần mở

| Thứ tự | Hàm trong `scripts/ingest_dataset.py` | Công việc và lý do |
|---|---|---|
| 1 | `run_ingestion` → `run_audit` | Chạy audit mới trên nguồn hiện tại; không tin báo cáo cũ. Mặc định FAIL chặn; chế độ quarantine chỉ cho xử lý lỗi record đã liệt kê. |
| 2 | `capture_sources` | Đọc bytes đưa vào xử lý và đối chiếu hash với audit vừa chạy; nguồn đổi giữa hai bước thì chặn. Manifest cũng phải giữ nguyên. |
| 2b | `enforce_policy` / `partition_records` trong `validate_records.py` | Phân biệt lỗi nguồn với lỗi record; giữ riêng record lỗi nếu chủ động bật quarantine và đối soát số lượng. |
| 3 | `make_review_id` | Tạo khóa ổn định theo snapshot + split + source_index. Tránh trùng index giữa các split. |
| 4 | `build_tables` | Dùng CSV parser đọc record nhiều dòng; tạo reviews và tách annotation thành review_labels. |
| 5 | `validate_tables` | Kiểm tra số lượng, khóa duy nhất, liên kết nhãn và khả năng ghép lại label_raw. |
| 6 | `publish_bundle` | Ghi đủ file vào thư mục tạm cùng filesystem, rồi rename thư mục thành build hoàn chỉnh. Bản đã có phải khớp toàn bộ bytes mới được REUSED. |

Mặc định FAIL chặn, WARN được mang theo vào `audit.json` và manifest đầu ra, không sửa hoặc loại review. Có thể bật `--quarantine-invalid` để tách lỗi record của nguồn đã đăng ký; lỗi nguồn/file/định danh vẫn chặn. Đọc `docs/VALIDATION.md` trước khi dùng chế độ này. Đây không phải tuyên bố dữ liệu hoàn toàn sạch hay tái lập benchmark. Chặn cả WARN khi cần:

```powershell
python -X utf8 scripts/ingest_dataset.py --fail-on-warn
```

Ingestion trả exit 0 khi công bố bản không có record quarantine; 2 khi công bố phần accepted cùng quarantine; 1 khi bị chặn hoặc có lỗi. Audit CLI vẫn dùng exit 2 cho strict WARN, là ngữ nghĩa riêng của lệnh audit.

## 3. Bảng reviews

Khóa chính (primary key) là trường nhận diện duy nhất một dòng: `review_id`.

| Trường | Kiểu JSON | Ý nghĩa |
|---|---|---|
| review_id | string | `rv_` + SHA-256 của định danh bản ghi nguồn |
| source_snapshot_id | string | Snapshot local đã đăng ký trong source_manifest |
| source_file | string | Đường dẫn nguồn tương đối, ví dụ data/Train.csv |
| source_file_sha256 | string | Dấu vân tay bytes file CSV |
| split | string | Train / Dev / Test; giữ nguyên nguồn |
| source_index | string | Giá trị index gốc, không coi là ID toàn cục |
| source_record_number | integer | Thứ tự record, bắt đầu từ 1 sau header; không phải dòng vật lý |
| comment | string | Giữ nguyên từng ký tự sau khi parse CSV |
| content_sha256 | string | SHA-256 của comment UTF-8, không chuẩn hóa |
| n_star | integer | Chuyển giá trị hợp lệ "1"–"5" thành số 1–5 |
| date_time_raw | string | Giữ nguyên thời gian nguồn, kể cả “2 tuần trước” |
| label_raw | string | Giữ nguyên chuỗi annotation để đối chiếu |

`review_id` được tính bằng hàm `make_review_id` từ danh sách `[identity_version, dataset_name, snapshot_id, split, source_index]`, serialize JSON chuẩn của script rồi hash. Đừng tự ghép bằng dấu nối vì có thể tạo chuỗi mơ hồ.

ID dùng định danh **bản ghi nguồn trong một snapshot**, không phải định danh khách hàng hoặc sự kiện review ngoài đời. Hai review cùng nội dung vẫn được giữ riêng nếu nằm ở hai vị trí nguồn khác nhau. `content_sha256` phục vụ so sánh nội dung; không dùng nó làm khóa để tự xóa trùng.

## 4. Bảng review_labels

Khóa kết hợp (composite key): `(review_id, aspect)`. Khóa ngoại (foreign key): `review_id` liên kết đến `reviews.review_id`. Với JSONL, script kiểm tra những quy tắc này; chưa có database tự cưỡng chế.

| Trường | Kiểu JSON | Ý nghĩa |
|---|---|---|
| review_id | string | Khóa đến review nguồn |
| aspect | string | Một trong 10 aspect hoặc OTHERS |
| sentiment | string hoặc null | Positive / Neutral / Negative; riêng OTHERS phải null |
| label_position | integer | Thứ tự nhãn gốc, bắt đầu từ 0; giúp khôi phục label_raw |

Đây là nhãn được cung cấp trong dataset, **không phải dự đoán của model**. Giữ nhãn thành bảng riêng cũng giúp tránh vô tình coi nó là feature đầu vào khi xây model sau này.

Ví dụ tổng hợp để minh họa schema, không lấy từ corpus:

```text
comment: Pin chưa đáp ứng nhu cầu, nhưng nhìn chung tôi hài lòng với thiết bị thử nghiệm này.
label_raw: {BATTERY#Negative};{GENERAL#Positive};{OTHERS};
```

Gọi review_id của mẫu này là R để minh họa:

| review_id | aspect | sentiment | label_position |
|---|---|---|---|
| R | BATTERY | Negative | 0 |
| R | GENERAL | Positive | 1 |
| R | OTHERS | null | 2 |

Không tạo thêm CAMERA/Neutral khi camera vắng mặt. Chưa suy ra ý nghĩa annotation ngoài nhãn nguồn.

## 5. Vì sao chạy lại không nhân đôi?

**Idempotency** nghĩa là thực hiện lại cùng thao tác với cùng đầu vào vẫn cho cùng trạng thái kết quả.

- `build_id` là hash của recipe: snapshot nguồn, hash manifest, report ID của audit, schema/identity version, hash code ingestion/validation, validation policy version và mode strict/quarantine.
- Cùng recipe sẽ đi đến cùng thư mục build. Script tạo lại nội dung mong đợi trong bộ nhớ, so sánh toàn bộ file hiện có và trả REUSED khi khớp. Không append vào bảng cũ.
- File bị sửa, thiếu hoặc thừa trong build sẽ gây lỗi. Script không tự ghi đè để che hỏng dữ liệu.
- Nguồn hoặc code/audit thay đổi tạo recipe khác và bản build khác. ID review vẫn ổn định nếu snapshot + split + index không đổi, kể cả giữa các build khác code.
- Mỗi build là một phiên bản dataset đầy đủ. Khi huấn luyện/truy vấn, chọn **một** build; không ghép tất cả thư mục phiên bản vào một tập lớn.

Phạm vi hiện tại là chạy lại một snapshot đã đăng ký. Snapshot nguồn mới làm thay đổi review_id; chưa giải bài toán nhận diện cùng review giữa các release, thêm CSV bất kỳ, upsert hoặc nạp tăng dần. Cần thiết kế riêng khi có nguồn mới thực tế.

## 6. Tính toàn vẹn và truy vết

Trước khi công bố, script kiểm tra:

- Số review và nhãn từng split khớp phần accepted; accepted + quarantined khớp số record audit của từng split. Strict mode yêu cầu toàn bộ record accepted.
- `review_id` và `(review_id, aspect)` không trùng.
- Không có orphan label — nhãn không tìm được review tương ứng.
- OTHERS có sentiment null.
- Nhãn đã tách ghép lại đúng `label_raw` của tất cả review.

Manifest đầu ra ghi recipe, số lượng, hash từng file dữ liệu/audit và các cảnh báo. `audit.json` nằm cùng build là bằng chứng audit thực sự dùng trong lần nạp; nó không phụ thuộc một báo cáo mutable có thể bị ghi đè sau này.

Ghi vào thư mục tạm rồi rename giúp tránh hiển thị một build chỉ có nửa số file khi tiến trình gặp lỗi ghi. Đây là cơ chế công bố trên local filesystem; chưa phải cam kết phục hồi sau mọi sự cố mất điện hay transaction phân tán.

`reports/ingestion_latest.json` là kết quả lần thử gần nhất: SUCCESS / SUCCESS_WITH_QUARANTINE / FAILED, và action CREATED/REUSED nếu đã công bố build. Khi thất bại, các build hoàn chỉnh cũ vẫn được giữ. File latest không phải lịch sử tất cả lần chạy; lưu trữ lịch sử vận hành đầy đủ thuộc bước sau.

## 7. Bằng chứng đã chạy trên dữ liệu thật

| Split | reviews | review_labels |
|---|---:|---:|
| Train | 7.786 | 25.566 |
| Dev | 1.112 | 3.567 |
| Test | 2.224 | 7.235 |
| Tổng | 11.122 | 36.368 |

9 test ingestion, 16 test audit và 8 test validation đã pass. Bằng chứng đối chiếu nguồn/đầu ra thật và rerun: `reports/ingestion_verification.json`; kiểm tra quarantine: `reports/validation_verification.json` (chỉ áp dụng cho build ID ghi trong từng file). Test dùng nguồn giả để gây lỗi, không sửa CSV thật.

## 8. Những việc còn lại

Đã có nạp snapshot, biến đổi cấu trúc và quarantine tường minh cho lỗi record. Chưa có tự sửa/reprocess quarantine, chính sách nhận nguồn mới, bộ dataset cho model, evaluator, kho phân tích SQL/Parquet hoặc lịch chạy pipeline. Các cảnh báo nguồn/paper/gần trùng vẫn giữ nguyên. Build v1 cũ được giữ, schema v2 là bản đầu ra mới, không ghi đè bản cũ.
