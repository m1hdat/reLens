# Phần 6 — dữ liệu phục vụ model và dashboard

Serving ở đây là **xuất các bảng phục vụ từng nhu cầu**, không phải triển khai API hoặc model server. Từ một ingestion build đầy đủ, script tạo hai nhóm đầu ra cùng phiên bản: features/targets cho model và các bảng annotation cho dashboard tương lai.

## 1. Chạy local và chọn đúng đầu vào

```powershell
python -X utf8 scripts/build_serving.py
```

Lệnh đọc `reports/ingestion_latest.json`; chỉ nhận SUCCESS đã công bố, schema ingestion v2, faithful_snapshot, không có quarantine/FAIL và mỗi split có dữ liệu. Kiểm tra hash toàn bộ file, recipe/build ID, source manifest và nguồn hiện tại trước khi dùng.

Không tự chọn lại bản cũ nếu latest FAILED. Có thể pin một bản đầy đủ của snapshot hiện tại:

```powershell
python -X utf8 scripts/build_serving.py --ingestion-build <64-character-build-id>
```

Pin không bỏ qua kiểm tra toàn vẹn hoặc cho phép partial build. Muốn phục vụ một snapshot lịch sử khác nguồn hiện tại cần thiết kế riêng; chưa có chế độ đó.

Kết quả lần thử gần nhất: `reports/serving_latest.json`. Thành công trả exit 0 với CREATED/REUSED; lỗi trả exit 1 và cập nhật latest thành FAILED. Build cũ không bị ghi đè.

## 2. Cấu trúc đầu ra

```text
data/serving/v1/<serving_id>/
    label_schema.json
    lineage.jsonl
    serving_manifest.json
    model/
        Train/features.jsonl
        Train/targets.jsonl
        Dev/features.jsonl
        Dev/targets.jsonl
        Test/features.jsonl
        Test/targets.jsonl
    dashboard/
        reviews.jsonl
        evidence.jsonl
        aspect_sentiment_counts.jsonl
        overview.json
```

Mỗi file JSONL có một object trên một dòng vật lý; comment giữ nguyên khi đọc lại. Không bỏ dấu, emoji, phủ định, đổi Unicode, chuyển tiếng lóng hoặc tách từ. JSONL reader không dùng `str.splitlines()` để tránh tách nhầm U+0085/U+2028 nằm hợp lệ trong comment.

## 3. Features — đầu vào mô hình

Mỗi dòng chỉ có đúng:

| Trường | Vai trò |
|---|---|
| review_id | Khóa ghép với targets/lineage; **không đưa vào model như feature** |
| comment | Cột duy nhất dự kiến đưa vào model |

Không xuất label_raw, sentiment, rating, date hoặc source_index vào features. Không có vectorizer/tokenizer học dữ liệu ở bước này. Khi làm baseline, chỉ fit các phép biến đổi có học trên Train; dùng Dev chọn cấu hình và giữ Test cho đánh giá cuối.

Features và targets của cùng split có cùng số dòng và cùng thứ tự ID. Vẫn phải join/kiểm tra ID khi đọc; đừng phụ thuộc duy nhất vào số thứ tự dòng sau khi tự xử lý thêm.

## 4. Targets — nhãn đích riêng biệt

Danh sách nhãn được cố định theo annotation contract, **không suy ra từ lớp xuất hiện trong Test**. `label_schema.json` ghi thứ tự aspect và ba sentiment Positive/Neutral/Negative; chưa mã hóa sentiment thành số để ép một kiến trúc model.

Mỗi dòng targets có:

- `review_id`: khóa về features và nguồn.
- `aspect_presence`: 11 cột nhị phân cho 10 aspect + OTHERS; 1 = được gán nhãn có mặt, 0 = không được gán nhãn có mặt.
- `sentiments`: 10 aspect thông thường; sentiment nguồn khi có mặt, null khi vắng mặt.
- `sentiment_mask`: 10 aspect thông thường; 1 khi có sentiment đích, 0 khi aspect vắng mặt.

OTHERS chỉ có mặt trong aspect_presence, không có cột trong sentiments hoặc sentiment_mask. Nhãn ở cấp review, không phải span extraction. Không tự suy diễn GENERAL thành các bộ phận cụ thể.

Ví dụ thật: Train source_index 1 có BATTERY/Negative, GENERAL/Positive và OTHERS. Trích một số cột đích để minh họa:

| Aspect | Presence | Sentiment | Mask |
|---|---:|---|---:|
| BATTERY | 1 | Negative | 1 |
| GENERAL | 1 | Positive | 1 |
| CAMERA | 0 | null | 0 |
| OTHERS | 1 | không có cột | không có cột |

Nếu nguồn là CAMERA/Neutral thì presence=1, sentiment=Neutral, mask=1. **Null/vắng mặt khác Neutral.** Mask diễn tả nhãn đích; chưa phải quyết định cách chấm end-to-end ABSA. Evaluator vẫn phải chốt cách xử lý aspect dự đoán sai/vắng và giao thức paper, không tự bỏ các lỗi đó chỉ vì có mask.

Test targets được xuất riêng để phục vụ đánh giá cuối; không dùng chúng làm đầu vào, fit preprocessing hoặc chọn cấu hình. Chưa huấn luyện model hoặc chạy metric.

## 5. Lineage — đường truy vết

`lineage.jsonl` có review_id, split, source_index, source_record_number, source_file, source_file_sha256 và source_snapshot_id. Dùng ID từ features/targets hoặc bảng dashboard để quay về vị trí CSV nguồn. Không trộn các cột truy vết này thành feature mô hình.

## 6. Dữ liệu dashboard

Tất cả nhãn có `label_origin=dataset_annotation`, **không phải model_prediction**. Chúng mô tả corpus đã gán nhãn, không đại diện tự động cho khách hàng hiện tại hay hiệu quả kinh doanh.

| File | Nội dung |
|---|---|
| reviews.jsonl | review_id, split, comment, n_star, date_time_raw để xem bằng chứng; ngày chỉ hiển thị chuỗi gốc |
| evidence.jsonl | Mỗi annotation một dòng, có review_id/split/aspect/sentiment; OTHERS có null |
| aspect_sentiment_counts.jsonl | 11 aspect × Train/Dev/Test/All = 44 dòng đếm; các aspect không xuất hiện vẫn có dòng 0 |
| overview.json | Số review/split, số annotation và giới hạn metadata |

`review_count` là số review được gán aspect trong nhóm; mẫu số `total_reviews` là số review của nhóm. Một review có nhiều aspect nên tổng tỷ lệ aspect có thể vượt 100%. Với aspect thông thường, tổng Positive + Neutral + Negative bằng review_count. Với OTHERS, sentiment_counts=null, không gán Neutral giả.

Bảng evidence join với reviews bằng review_id để mở đúng bình luận làm bằng chứng. Không nhóm theo sản phẩm, thương hiệu hoặc cửa hàng vì thiếu cột. Không tạo time series từ thời gian tương đối hoặc suy ra ngày thu thập. Các bảng chứa Test/All chỉ phục vụ mô tả corpus và chất lượng dữ liệu; không dùng để chọn preprocessing/model/hyperparameter.

## 7. Phiên bản và tái lập

- Recipe liên kết ingestion build ID, hash manifest, schema nhãn cố định và hash code phụ thuộc dùng để xuất.
- Cùng recipe -> cùng serving_id. Lần đầu ghi thư mục tạm rồi công bố; lần sau kiểm tra bytes và REUSED. Không append hoặc tự ghi đè file bị sửa.
- Manifest ghi số lượng, hash mọi file, snapshot, source audit ID/summary và benchmark_comparability. Giữ nguyên WARN của nguồn: xuất serving không giải quyết leakage, sai khác paper hoặc provenance chưa rõ.
- Nguồn CSV, ingestion builds và các serving build cũ không bị sửa. Mỗi lần dùng chọn một build; không gộp các phiên bản.
- Không phải tất cả output đều là model input: dashboard chứa nhãn/metadata để giải thích dữ liệu, phải tách khỏi feature loader của model.

## 8. Kết quả thực chạy và kiểm chứng

| Split | Features | Targets |
|---|---:|---:|
| Train | 7.786 | 7.786 |
| Dev | 1.112 | 1.112 |
| Test | 2.224 | 2.224 |
| Tổng | 11.122 | 11.122 |

Dashboard có 11.122 review, 36.368 dòng bằng chứng và 44 dòng tổng hợp. Không tạo prediction, không có kết quả model. Bằng chứng gắn serving ID: `reports/serving_verification.json`; các con số cần đối chiếu với manifest của build sử dụng.

44 test pass gồm 11 test serving: absence/Neutral/OTHERS, feature whitelist, Test không thay đổi Train hoặc schema, đếm/join bằng chứng, Unicode line separator, rerun, source/build bị sửa, từ chối partial, explicit pin, lỗi ghi và CLI từ cwd khác. Test không chứng minh toàn bộ vấn đề leakage đã hết; 15 cặp ứng viên giữa split vẫn là vấn đề mở.

Serving export chưa huấn luyện baseline hoặc chạy evaluator. Dashboard local/API chỉ đọc đã có trong `docs/DASHBOARD.md`; điều phối và lịch sử chạy ở `docs/PIPELINE.md`. Các phần này không tự giải quyết giao thức đánh giá AI còn mở.
