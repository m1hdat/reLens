# Hợp đồng dữ liệu nguồn — UIT-ViSFD local v1

Hợp đồng dữ liệu (data contract) quy định đầu vào nào được chấp nhận và phải làm gì khi một quy tắc không đạt. Đây là hợp đồng cho ba file đã được cung cấp, không phải schema chung cho mọi dataset ABSA.

## 1. Phạm vi và đơn vị dữ liệu

- Một record CSV là một review, có thể nhiều câu hoặc xuống dòng trong trường được quote.
- Đúng ba split Train/Dev/Test; giữ nguyên phân chia của nguồn. Không dùng số dòng vật lý của file để đếm review.
- `source_manifest.json` là snapshot local đã đăng ký, không phải chứng nhận đúng release chính thức. Audit không tự ghi đè hoặc đăng ký lại manifest khi dữ liệu đổi.
- File nguồn là bất biến trong bước audit. Mọi phép casefold/NFC/tokenization ở đây chỉ tạo giá trị so sánh, không ghi ngược vào dữ liệu gốc.

## 2. Schema và quy tắc chặn (FAIL)

| Trường / phạm vi | Quy tắc | Bằng chứng khi không đạt |
|---|---|---|
| File và nguồn | File tồn tại, bytes và SHA-256 khớp manifest; manifest tự khớp snapshot ID | `source_issues` trong báo cáo |
| Encoding / CSV | UTF-8 nghiêm ngặt, chấp nhận BOM; CSV chuẩn, hỗ trợ trường nhiều dòng | `input_errors`; không thử chuyển mã hàng loạt |
| Header | Đúng thứ tự `index,comment,n_star,date_time,label`, không thêm/thiếu cột | Lỗi schema ở cấp file |
| Số mẫu | Có ít nhất một review trong mỗi split | `empty_dataset` |
| Ô bắt buộc | Cả năm trường không thiếu, không chuỗi rỗng hoặc chỉ khoảng trắng | Split, record sau header, source_index và lý do |
| Số trường | Mỗi record có đúng năm trường, không thiếu/thừa trường | `csv_field_count` |
| `index` | Trong snapshot này, chuỗi số thứ tự 0..n−1, không trùng trong split | `nonsequential_index`, `duplicate_index_count` |
| `comment` | Giữ nguyên nội dung, dấu, emoji, phủ định, khoảng trắng và xuống dòng | Ô thiếu/trắng là lỗi; các tín hiệu văn bản khác chỉ xem lại |
| `n_star` | Chuỗi một trong 1, 2, 3, 4, 5 | `invalid_rating` |
| `label` | Dạng `{ASPECT#Sentiment};` hoặc `{OTHERS};`, có ít nhất một nhãn | `invalid_label_syntax`, `unknown_label` |
| Aspect trong một review | Mỗi aspect chỉ xuất hiện một lần, kể cả khi sentiment khác | `repeated_aspect` |
| Tham chiếu paper | JSON tham chiếu đọc được và đủ trường dùng để đối chiếu | `reference_errors` |

`row_number` bắt đầu từ 1 sau header. Một review có thể gây nhiều lỗi; tổng số lỗi không phải số review bị lỗi. Mẫu lỗi vẫn được ghi nhận trong thống kê số review, không âm thầm bỏ đi. Thống kê nhãn chỉ dùng những review parse nhãn hợp lệ và ghi riêng mẫu số.

## 3. Từ điển nhãn

Mười aspect: SCREEN (màn hình), CAMERA, FEATURES (tính năng), BATTERY (pin), PERFORMANCE (hiệu năng), STORAGE (bộ nhớ), DESIGN (thiết kế), PRICE (giá), GENERAL (nhận xét chung), SER&ACC (dịch vụ/phụ kiện).

Mỗi aspect có Positive/Neutral/Negative. OTHERS không có sentiment, có thể cùng xuất hiện với nhãn khác. Không được tự suy ra GENERAL thành lời khen từng bộ phận, biến aspect vắng mặt thành Neutral hoặc thêm nhãn nhiệt độ. Nhãn ở cấp review, không có span vị trí bằng chứng.

## 4. Các vấn đề cần xem lại (WARN)

| Vấn đề | Quy tắc / giới hạn | Cách xử lý hiện tại |
|---|---|---|
| Nguồn chưa xác minh | Thiếu URL, release/commit, license, mốc thu thập hoặc xác nhận upstream | Giữ trạng thái chưa biết; không dựng provenance |
| Ngày không parse được | Chỉ nhận d/m/yyyy hợp lệ theo lịch; dạng khác chưa được khẳng định sai | Liệt kê để xem lại |
| Thời gian tương đối | Nhận số + phút/giờ/ngày/tuần/tháng/năm + trước | Không quy đổi khi thiếu mốc thu thập |
| Unicode / văn bản lạ | Non-NFC, U+FFFD, control character trừ tab/CR/LF, dấu hiệu mojibake thô, chỉ ký hiệu | Lưu số lượng và tối đa 10 record đầu cho mỗi tín hiệu; không tự sửa/xóa |
| Trùng / gần trùng | Nguyên văn; rồi NFC+casefold+gộp khoảng trắng; rồi Jaccard tập token >=0,90 và >=5 token khác nhau ở mỗi review | Báo cặp và preview, phân biệt trong/giữa split; không tự xóa/đổi split |
| Nhãn Train hiếm | Dưới 30 mẫu hoặc vắng mặt trong Train | Ngưỡng kiểm tra hỗ trợ đã khai báo, chưa chọn resampling hoặc class weight |
| CSV khác paper | So các ô đã chép tay từ paper với số đếm thực | Ghi hai giá trị và trường khác nhau, không chọn nguồn đúng thay người dùng |
| Paper tự lệch số học | Tổng in trong Table 3 khác cộng các ô Table 3 | Báo độc lập với sai khác CSV |

Ngưỡng near-duplicate và nhãn hiếm là quy tắc audit v1, chưa phải hyperparameter mô hình. Không điều chỉnh bằng Test. Các nhóm cặp trùng loại trừ nhau để không đếm đôi; cặp ứng viên không phải kết luận chắc chắn về nguồn gốc review.

## 5. Thống kê mô tả

- Độ dài ký tự và token khoảng trắng: min/P05/P50/P95/P99/max/mean; phân vị nội suy tuyến tính tại (n−1)×p. Token khoảng trắng không phải từ đã tách tiếng Việt.
- Số review nhiều dòng, khoảng trắng đầu/cuối và vượt 250 token khoảng trắng chỉ là quan sát. Không dùng chúng làm luật loại review theo paper khi chưa biết tokenizer tương ứng.
- Rating 1–5; ngày tuyệt đối/tương đối/chưa nhận diện; số ô thiếu/trắng theo từng cột.
- Support mỗi aspect và từng sentiment, số review aspect vắng mặt, số nhãn mỗi review, OTHERS độc lập/đồng xuất hiện. Tổng support có thể vượt số review vì một review có nhiều aspect.
- Không có cột product/model/brand/store. Rating không thay thế nhãn sentiment của aspect và chưa được chọn làm feature.

## 6. Kết quả chạy và truy vết

- PASS: một quy tắc đã đạt. WARN: vấn đề cần xem xét. FAIL: chặn nạp mặc định. Với `--quarantine-invalid`, chỉ lỗi record trong danh sách được tách riêng; nguồn/file/định danh vẫn chặn. Audit nguồn giữ nguyên FAIL, không biến thành PASS.
- `reports/data_audit.json` là báo cáo có cấu trúc; `docs/DATASET.md` là bản đọc; `reports/duplicate_candidates.md` cung cấp bằng chứng từng cặp.
- Kể cả gặp lỗi nguồn/CSV dự kiến, lần chạy phải xuất báo cáo FAIL mới. Không dùng báo cáo cũ làm chứng nhận nguồn hiện tại. Nếu không thể ghi file do lỗi hệ thống, lệnh trả exit 1; phải xem lỗi terminal.
- Từng file được ghi qua file tạm rồi replace; ba file không phải một transaction. Report ID ở mỗi file giúp nhận diện chúng thuộc cùng báo cáo.
- Report ghi hash nguồn thực đọc, hash manifest, hash code và tham chiếu. Không ghi timestamp/máy local để tái lập theo byte; cần lưu report ID khi ghi kết quả vào tiến độ.
- Exit code: 0 khi không có FAIL (có thể WARN), 1 khi có FAIL, 2 khi chỉ có WARN và bật `--fail-on-warn`.
- Ingestion theo snapshot được mô tả trong `docs/INGESTION.md`; chính sách quarantine trong `docs/VALIDATION.md`. Bản accepted sau quarantine được đánh dấu partial_derived_snapshot, không được coi như cùng benchmark protocol. Chưa tái lập evaluator hoặc mô hình. Audit không tự sửa nguồn hoặc khắc phục annotation.

## 7. Những điều audit không chứng minh

Không chứng minh mọi nhãn đúng ngữ nghĩa; không loại trừ hết leakage; không khôi phục được ngày tương đối khi thiếu mốc; không xác nhận bản phát hành chính thức hay quyền phân phối lại; không dùng Test để chọn preprocessing/model/hyperparameter. Chưa so sánh token count và average length của paper khi chưa chốt tokenizer.
