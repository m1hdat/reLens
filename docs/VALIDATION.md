# Validation và transformation v1

Validation kiểm tra record theo hợp đồng. Transformation ở bước này chỉ đổi cấu trúc CSV thành hai bảng, chuyển rating hợp lệ thành số và biểu diễn OTHERS bằng sentiment null. Không sửa ngôn ngữ, Unicode, annotation hoặc thời gian.

## 1. Ba quyết định khác nhau

| Loại | Ví dụ | Hành động |
|---|---|---|
| Lỗi nguồn/file/định danh | Hash hoặc manifest sai, file thiếu, UTF-8/CSV không đọc được, header sai, file không có record, index trùng/không liên tục, tham chiếu paper hỏng | Chặn cả lần nạp, kể cả khi bật quarantine |
| Lỗi record có ranh giới xác định | Rating ngoài 1–5; comment/rating/date/label thiếu hoặc trắng; record thiếu/thừa trường nhưng CSV vẫn parse được; nhãn lạ/sai cú pháp/aspect lặp | Mặc định chặn; khi chủ động bật quarantine thì giữ riêng cả record và chỉ chuyển đổi các record hợp lệ |
| Cảnh báo | Non-NFC, chuỗi nghi lỗi encoding, ngày không parse được, ngày sai lịch, thời gian tương đối, nghi gần trùng, sai khác paper, nguồn upstream chưa xác minh | Giữ dữ liệu gốc và cảnh báo; không tự sửa/xóa/gộp |

`date_time` trống là lỗi trường bắt buộc; chuỗi có giá trị nhưng ngày sai lịch/chưa parse được vẫn là WARN theo hợp đồng nguồn, không được xem là ngày chuẩn cho phân tích thời gian. Missing index là lỗi định danh, không thuộc chế độ quarantine.

Lỗi CSV không đọc được không có ranh giới record tin cậy nên không cắt file thành từng dòng rồi cố cứu các dòng còn lại. Trường hợp dư/thiếu số trường vẫn parse được thành record sẽ giữ nguyên raw_fields để xem lại.

## 2. Hai chế độ tường minh

Mặc định strict:

```powershell
python -X utf8 scripts/ingest_dataset.py
```

Audit có FAIL thì dừng. Giữ nguyên hành vi trước đây.

Cho phép quarantine lỗi record của một **nguồn đã đăng ký hợp lệ**:

```powershell
python -X utf8 scripts/ingest_dataset.py --quarantine-invalid
```

Lệnh không tự chấp nhận file đã bị sửa so với manifest. Không sửa manifest thật để thử lỗi. Ví dụ có lỗi trong test dùng nguồn giả riêng đã đăng ký trong thư mục tạm.

`--fail-on-warn` vẫn chặn mọi WARN khi dùng một mình hoặc cùng `--quarantine-invalid`.

| Kết quả | Status trong latest | Exit code |
|---|---|---:|
| Công bố bản đầy đủ, không record bị giữ riêng | SUCCESS | 0 |
| Công bố bản chỉ gồm phần hợp lệ cùng quarantine | SUCCESS_WITH_QUARANTINE | 2 |
| Bị chặn/lỗi ghi, không công bố build mới | FAILED | 1 |

Trong chế độ quarantine, source audit vẫn có thể FAIL do nhãn/rating sai. **Không sửa audit thành PASS.** `validation.json` ghi các quy tắc lỗi record đã được xử lý, còn audit.json giữ nguyên kết quả nguồn. Đây là hai kết luận khác nhau: nguồn có lỗi; pipeline đã tách lỗi theo chính sách.

## 3. Hàm và luồng xử lý

1. `enforce_policy` trong `scripts/validate_records.py`: chỉ cho xử lý lỗi record đã liệt kê. Lỗi/quy tắc chưa biết phải chặn, không tự hạ mức.
2. `capture_sources`: đọc đúng bytes khớp audit mới.
3. `partition_records`: dùng lỗi audit theo record_number để chia accepted/quarantine; CSV parser giữ ranh giới record nhiều dòng. Dòng vật lý hoàn toàn trống được bỏ qua giống DictReader của audit, không bị tính là review.
4. `build_tables`: chỉ chuyển accepted, giữ source_index và source_record_number gốc, không đánh lại thứ tự sau lọc.
5. `validate_tables`: kiểm tra accepted counts, liên kết và roundtrip nhãn; không coi nhãn thuộc record bị quarantine là nhãn hợp lệ.
6. Công bố cả accepted tables, quarantine, validation và audit trong cùng một build hoàn chỉnh.

## 4. Quarantine giữ những gì?

Mỗi dòng `quarantine.jsonl` là một record bị giữ riêng, có:

- Snapshot, file nguồn, hash file, split, index và thứ tự record nguồn.
- `csv_line_start`/`csv_line_end`: dòng vật lý để tìm lại đoạn CSV, tính cả header.
- `reason_codes`: danh sách mã lỗi không lặp. Một record có thể có nhiều lý do nhưng chỉ tính là một record quarantine.
- `raw_fields`: đúng danh sách trường parse được, kể cả trường thừa hoặc thiếu.
- `raw_csv_record`: nguyên đoạn CSV tương ứng, giữ dấu quote và xuống dòng; source hash giúp đối chiếu với file gốc.

Ví dụ mã lỗi: `invalid_rating`, `unknown_label`, `repeated_aspect`, `csv_field_count`, `missing_or_blank_comment`. Không sửa rating 6 thành 5 hoặc nhãn HEAT thành PERFORMANCE; đây là quyết định cần bằng chứng và phiên bản xử lý riêng.

Nếu một aspect sai, cả review được quarantine; không xuất một phần annotation của review đó. Quarantine là nơi giữ dữ liệu để xem lại, không phải thao tác xóa dữ liệu gốc.

## 5. Đối soát bắt buộc

Trong từng split:

```text
source_records = accepted_records + quarantined_records
```

`validation.json` và manifest ghi source_accounting theo split, accepted_label_rows và số lượng từng reason. Số nhãn trong bảng phải bằng số nhãn của các review accepted, không phải tổng nhãn parse được trên cả nguồn.

Có thể toàn bộ record của một split bị quarantine. File accepted cho split đó sẽ không có review, nhưng số 0 được ghi rõ. Bản đó không đủ điều kiện huấn luyện/đánh giá; việc công bố phục vụ kiểm kê và điều tra, không chứng nhận model-ready.

## 6. Phiên bản và benchmark

- Output schema v2 ở `data/ingested/v2/<build_id>/`, thêm `quarantine.jsonl` và `validation.json`. Build v1 cũ được giữ nguyên.
- Recipe có mode, policy version và hash code validation. Strict và quarantine là hai recipe riêng, kể cả khi không có record lỗi.
- Nếu có quarantine, dataset_role là `partial_derived_snapshot`, benchmark_comparability là `not_same_protocol`. Tuy giữ tên split, số mẫu đã đổi; không báo như cùng giao thức benchmark ban đầu.
- Không có quarantine thì dữ liệu là faithful_snapshot, nhưng release upstream vẫn chưa được xác minh; chưa được tuyên bố tái lập benchmark.
- Downstream phải kiểm tra status/validation, không dùng mọi build hoặc mặc định lấy phần accepted để huấn luyện. Không dùng Test để chọn quy tắc chuẩn hóa/mô hình.

## 7. Bằng chứng và giới hạn

`tests/test_validate_records.py` sử dụng fixture riêng: Train 8 record (2 accepted / 6 quarantine), Dev và Test mỗi split 1 accepted. Tổng 10 = 4 + 6. Có nhãn lạ, rating sai, comment trắng, trường thừa/thiếu và aspect lặp; có record nhiều dòng, emoji và Unicode không NFC. Đã kiểm tra raw CSV và quan hệ dòng vật lý, cùng rerun không nhân đôi.

33 test pass: 16 audit + 9 ingestion + 8 validation. Bằng chứng chạy local và ví dụ tổng hợp: `reports/validation_verification.json`; chỉ áp dụng cho build/code ghi trong file. Dữ liệu thật có bao nhiêu quarantine phải lấy từ báo cáo chạy thật, không suy ra từ fixture.

Chưa có sửa lỗi tự động, quy trình duyệt/reprocess quarantine, hoặc nạp tăng dần. Chưa chuyển thời gian tương đối thành ngày, tách từ tiếng Việt hoặc chuẩn hóa tiếng lóng. Những thay đổi đó cần lý do, phiên bản và đánh giá tác động riêng.
