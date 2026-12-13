# ReviewLens VN — Tiến độ

Cập nhật: 2026-12-12.

## Mục tiêu và phạm vi

- Phân tích khía cạnh và cảm xúc (ABSA) trong phản hồi tiếng Việt về điện thoại, theo nhãn UIT-ViSFD; cho phép xem lại review làm bằng chứng.
- Ưu tiên pipeline dữ liệu truy vết được và baseline chạy local. Chưa huấn luyện, dựng dashboard hay thêm LLM/RAG.
- Giữ nguyên ba CSV hiện có như dữ liệu nguồn; không tự sửa nhãn, văn bản hay split.
- Train dùng học mô hình; Dev dùng lựa chọn cấu hình; Test dành cho đánh giá cuối. Khảo sát cấu trúc Test không được dùng để chọn preprocessing/model.

## Đã hoàn thành và bằng chứng

- Lúc khảo sát đầu: có `data/data-paper.pdf`, `data/Train.csv`, `data/Dev.csv`, `data/Test.csv`; chưa có code hay Git repository. Không tìm thấy AGENTS.md tại workspace và các thư mục cha đã kiểm tra.
- Đọc text 12 trang paper *SA2SL: From Aspect-Based Sentiment Analysis to Social Listening System for Business Intelligence*, arXiv:2105.15079v2, 10/06/2021; xem ảnh trang 4 và 6 để đối chiếu bảng nhãn/thống kê.
- Đọc CSV bằng UTF-8, parser CSV hỗ trợ comment nhiều dòng: Train 7.786, Dev 1.112, Test 2.224; tổng 11.122, khớp Table 2 và tỷ lệ 7:1:2 của paper.
- Cả ba có 5 cột: `index`, `comment`, `n_star`, `date_time`, `label`; không có ô trống dạng chuỗi rỗng. Rating có các giá trị 1–5. Index chạy lại từ 0 trong từng split, không phải ID toàn cục.
- Có 10 khía cạnh: SCREEN, CAMERA, FEATURES, BATTERY, PERFORMANCE, STORAGE, DESIGN, PRICE, GENERAL, SER&ACC; mỗi khía cạnh có Positive/Neutral/Negative. OTHERS không có sentiment; có thể cùng xuất hiện với nhãn khác trong một review. Không có nhãn nhiệt độ riêng, không có nhãn vị trí đoạn văn bản.
- Parse toàn bộ nhãn theo dạng `{ASPECT#Sentiment};` hoặc `{OTHERS};`: không thấy sai cú pháp hay khía cạnh lặp trong cùng mẫu.
- Không có comment trùng nguyên văn trong từng split hoặc giữa các split. Audit mở rộng phát hiện 11 cặp trùng sau NFC/casefold/gộp khoảng trắng (8 cặp giữa split) và 15 cặp gần trùng bổ sung theo Jaccard tập token >= 0,90 (7 cặp giữa split). Đây là ứng viên cần xem lại, không phải kết luận mọi cặp là cùng review; chưa loại trừ hết leakage (rò rỉ dữ liệu giữa các tập).
- Các mẫu tiếng Việt đã xem hiển thị đúng. Một lần in thất bại do stdout cp1252; chưa có căn cứ kết luận dữ liệu bị mojibake hay đã sạch toàn bộ.
- Chưa sửa CSV; SHA-256 nguồn:
  - Train.csv: `cd4426cfffdf574e2a46513692ddb0d343334fb4409b7850318dba479878eb7b`
  - Dev.csv: `ab29bf9e7a2002013e8670c110685a1ea14eda3f87a575f01e9ccb4dd4d9da51`
  - Test.csv: `a30901f08b907f2a9df094626dbe96dcdfb01845fa7d152408aff20bc9785bd9`
- Bản audit v1: script `scripts/audit_dataset.py` bằng Python standard library; giữ ví dụ đọc Train đầu tiên tại `scripts/inspect_train.py`. Chạy trên cả ba CSV: 11.122 review, 0 lỗi quy tắc, 0 ô thiếu/trắng, 0 cảnh báo ngày/U+FFFD theo phạm vi kiểm tra v1. Điều này không chứng minh toàn bộ nhãn đúng ngữ nghĩa hay văn bản hoàn toàn không lỗi encoding.
- Bản audit v1 tạo `reports/data_audit.json`, `docs/DATASET.md` và `docs/paper_reference.json` (tham chiếu số mẫu Table 2 và 90 ô aspect/sentiment Table 3). Phát hiện 6 sai khác ban đầu: 3 số aspects Table 2 và 3 ô nhãn Table 3; không sửa CSV để ép khớp paper.
- Đã đăng ký snapshot local trong `data/source_manifest.json`: ghi split, số dòng, kích thước, SHA-256 của CSV và hash paper; URL/release/giấy phép chưa biết được ghi null. Lần chạy sau kiểm tra nguồn với manifest, báo lỗi khi nguồn đổi, không tự ghi đè manifest.
- Bản audit v1 đã chạy `python -X utf8 -m unittest discover -s tests -v`: 6 test pass, gồm CSV nhiều dòng, nhãn sai, schema sai, ngày, nguồn thay đổi và đối chiếu bộ lọc gần trùng với so sánh mọi cặp trên dữ liệu giả.
- Đã chạy lại audit từ thư mục `tmp/`: manifest, JSON và tài liệu đầu ra giống từng byte so với lần chạy trước; cả ba CSV và paper khớp hash trước triển khai.

### Nâng cấp audit v2 theo yêu cầu

- Tạm dừng ingestion để nâng chất lượng bước 1–2; chưa tạo bảng nạp hoặc dữ liệu xử lý.
- Có hợp đồng dữ liệu `docs/DATA_CONTRACT.md`: quy tắc chặn FAIL, cảnh báo WARN, định nghĩa PASS, phạm vi và hành động đối với mỗi loại vấn đề.
- Tách code đọc nguồn/điều phối (`audit_dataset.py`), profiling (`audit_profile.py`), quyết định chất lượng (`audit_quality.py`) và trình bày (`audit_report.py`). Chỉ dùng Python standard library.
- Báo cáo thực chạy: **WARN; 26 PASS, 12 WARN, 0 FAIL** trên 11.122 review. WARN là nhóm kiểm tra, không phải số review lỗi. Có thống kê độ dài/phân vị, rating, ngày, support aspect/sentiment và aspect vắng mặt, nhãn mỗi review, OTHERS đơn lẻ/đồng xuất hiện, Unicode và văn bản nhiều dòng.
- Dò 331 review non-NFC; đây có thể là biểu diễn Unicode hợp lệ, chưa phải lỗi encoding. Không thấy U+FFFD/control character hoặc chuỗi mojibake theo các tín hiệu hạn chế hiện dùng. Đã đối chiếu mẫu Train để tránh báo nhầm Â trong “Âm thanh” hoặc Ã trong “ĐÃ”; không thay đổi văn bản.
- Thêm bằng chứng 26 cặp ứng viên tại `reports/duplicate_candidates.md`: tham chiếu split/index/record và preview. Trong đó 15 cặp giữa split; chưa duyệt thủ công toàn bộ hoặc kết luận loại bỏ.
- Đối chiếu thêm các tổng in trong Table 3: hiện **8 sai khác CSV/paper** (6 trường ban đầu + 2 tổng), và **3 sai khác số học độc lập trong chính Table 3**. Đã xem lại ảnh trang 6 trước khi chép các tổng tham chiếu. Không xác định nguyên nhân hoặc nguồn nào đúng chỉ từ những sai khác này.
- Audit CLI v2 chỉ đọc manifest đã đăng ký; nguồn đổi, file thiếu, UTF-8/CSV/schema lỗi đều tạo báo cáo FAIL mới thay báo cáo cũ. Không tự đăng ký lại nguồn. Từng báo cáo ghi qua file tạm rồi replace; report ID liên kết các file, không tuyên bố transaction nhiều file.
- Đã chạy **16 unit/integration test, tất cả pass**. Có kiểm tra CLI thật, exit code 0/1/2, báo cáo mới khi nguồn bị sửa/UTF-8 hỏng, manifest không bị ghi đè, file rỗng/schema sai, mẫu số thống kê, tham chiếu paper thiếu, và tránh báo nhầm tiếng Việt đúng.
- Chạy lại từ thư mục khác với hai PYTHONHASHSEED: các đầu ra giống byte; strict `--fail-on-warn` trả 2 như thiết kế. Nguồn và manifest giữ nguyên hash. Bằng chứng: `reports/audit_verification.json`, gắn với report ID `sha256:a8d93847d0bc53bd51fbe6b746295d2db1914c77d93cf39244c9380c6b49ec3e`.
- Thêm `README.md` hướng dẫn chạy và thứ tự đọc code. Các cảnh báo còn mở không được xem là đã giải quyết chỉ vì audit chạy thành công.

### Ingestion v1 — đã chạy và kiểm chứng

- Hoàn thành `scripts/ingest_dataset.py` và tài liệu giải thích từng hàm/schema tại `docs/INGESTION.md`. Chỉ dùng standard library; không thêm database hoặc framework.
- Mỗi lần nạp chạy audit mới. FAIL chặn toàn bộ lần nạp; WARN được giữ trong audit/manifest cùng bản đầu ra. `--fail-on-warn` cho phép chặn cả cảnh báo. Chưa có chế độ nhận một phần dữ liệu lỗi/quarantine.
- ID nguồn = hash(identity version, dataset name, snapshot ID, split, source_index); cùng snapshot/vị trí giữ ID, index giữa split không bị gộp. Hash comment là trường riêng, không được dùng để tự gộp review trùng nội dung. Chưa có định danh bền vững giữa các snapshot nguồn khác nhau.
- Nạp thành 2 bảng JSONL: `reviews` có **11.122 dòng** (Train 7.786 / Dev 1.112 / Test 2.224), `review_labels` có **36.368 dòng** (25.566 / 3.567 / 7.235). OTHERS có sentiment null; label_position giữ thứ tự nguồn. Nhãn là annotation dataset, không phải dự đoán model.
- Giữ nguyên comment, date_time_raw, label_raw, split, source_index; chỉ chuyển n_star sang integer. Mỗi review ghi nguồn file/record/snapshot/hash để truy ngược. Chưa áp dụng chuẩn hóa Unicode, thời gian hay văn bản.
- Công bố nguyên thư mục build sau khi ghi đủ file tạm: `reviews.jsonl`, `review_labels.jsonl`, `audit.json`, `ingestion_manifest.json`. Bản tồn tại chỉ được REUSED khi mọi file khớp bytes; không append/ghi đè bản bị sửa. Có kiểm tra keys duy nhất, liên kết review-label và roundtrip nhãn.
- Build đã chạy: `a4de8cdae32cedd00c61a53785c015153313d9c0027638af1342170458d073b7`, dưới `data/ingested/v1/`. `reports/ingestion_latest.json` trỏ đến bản hiện tại; lần chạy đầu CREATED, lần chạy lại REUSED. Build khác là phiên bản riêng, không gộp tất cả thư mục khi dùng dữ liệu.
- Đã chạy **25 test pass** (16 audit + 9 ingestion). Test ingestion gồm CLI thật, strict WARN, FAIL chặn nạp, nguồn đổi sau audit, lỗi ghi không công bố bảng dở, build bị sửa không được ghi đè, Unicode/xuống dòng/null, khóa và liên kết.
- Đã đối chiếu **toàn bộ 11.122 review xuất ra** với CSV gốc, gồm comment, date, rating, raw labels, split/index/record và hash nội dung/file; ghép lại đúng label_raw cho mọi review. 11.122 review_id và 36.368 khóa (review_id, aspect) duy nhất, 0 orphan label.
- Rerun từ thư mục khác và PYTHONHASHSEED khác cho cùng build/bytes; nguồn và source_manifest giữ nguyên hash. Bằng chứng gắn build ID: `reports/ingestion_verification.json`.
- Sửa các thông báo tiếng Việt bị mất ký tự trong code audit và cập nhật footer báo cáo để phản ánh ingestion đã có; không đổi quy tắc hoặc dữ liệu. Audit hiện tại vẫn WARN (26 PASS / 12 WARN / 0 FAIL), report ID `sha256:484cd1bbaa9abd04ef4ae139260a7db8f6089b29814d2893e67d45fe5ede1520`; đã cập nhật báo cáo và `reports/audit_verification.json` cho code hiện tại. Các report ID cũ ở mục lịch sử chỉ phản ánh code tại thời điểm đó.

### Phần 4 — validation/transformation và quarantine

- Hoàn thành `scripts/validate_records.py`: chính sách `record-validation-v1`, phân biệt lỗi nguồn/file/định danh chặn cả batch với lỗi từng record được phép giữ riêng. Không tự hạ mức một lỗi chưa biết hoặc chấp nhận lại nguồn đổi hash.
- Ingestion mặc định vẫn strict; `--quarantine-invalid` mới cho phép xuất accepted + quarantine. `--fail-on-warn` vẫn chặn WARN. Source audit giữ nguyên FAIL nếu có record lỗi, không được sửa thành PASS khi pipeline phân loại thành công.
- Thêm schema v2 dưới `data/ingested/v2/<build_id>/`, gồm 6 file: reviews, review_labels, quarantine, validation, audit và ingestion_manifest. Recipe gồm mode/policy version/hash code validation. Bản v1 được giữ nguyên; proof v1 lưu tại `reports/history/ingestion-v1-a4de8cdae32cedd00c61a53785c015153313d9c0027638af1342170458d073b7.json`.
- Quarantine lưu toàn bộ record lỗi: snapshot/file/hash/split/index/record, vị trí dòng CSV vật lý, reason_codes, raw_fields và nguyên raw_csv_record (giữ quote/xuống dòng). Một nhãn sai làm cả review bị giữ riêng; không xuất annotation một phần.
- Đối soát từng split: source_records = accepted_records + quarantined_records. Giữ index/record gốc sau lọc; số nhãn accepted chỉ tính từ review accepted, không tính nhãn của review quarantine. Record nhiều lỗi vẫn chỉ bị đếm một lần trong quarantine.
- Status SUCCESS_WITH_QUARANTINE/exit 2 khi đã xuất bản partial; SUCCESS/exit 0 khi không có quarantine; FAILED/exit 1 nếu chặn/lỗi. Bản partial có dataset_role=partial_derived_snapshot và benchmark_comparability=not_same_protocol. Split có 0 accepted được ghi rõ, không phải chứng nhận dữ liệu đủ điều kiện train/eval.
- Chạy dữ liệu thật strict: **11.122 accepted, 0 quarantine, 36.368 nhãn**; mọi split đối soát đúng, audit vẫn WARN. Build v2 `5724441a150ad993f50c429f568622f9c8b1ce679d87ca2168b88f8d25c14e65`, được trỏ bởi `reports/ingestion_latest.json`.
- Đã đối chiếu lại mọi review với CSV gốc và ghép lại mọi label_raw; hai bảng accepted giống từng byte với bản v1. Chạy lại từ cwd/PYTHONHASHSEED khác trả REUSED, bundle bytes giữ nguyên. CSV/paper/manifest và các file build v1 không đổi hash.
- Chạy demo **nguồn giả trong thư mục tạm**, không sửa benchmark: 10 source = 4 accepted + 6 quarantine. Bao gồm nhãn lạ, rating sai, comment trắng, trường thừa/thiếu và aspect lặp. Source audit FAIL được giữ nguyên; chạy lại REUSED; hash nguồn giả bị đổi vẫn chặn dù bật quarantine.
- **33 test pass**: 16 audit + 9 ingestion + 8 validation; thêm kiểm tra record/dòng CSV nhiều dòng, raw fields/quote, conservation, index collision, strict/quarantine, partial CLI exit 2 và split không còn accepted.
- Tài liệu: `docs/VALIDATION.md`, cập nhật `docs/INGESTION.md`, `docs/DATA_CONTRACT.md`, README. Bằng chứng thật/demo tổng hợp tách riêng ở `reports/validation_verification.json`; proof ingestion hiện tại ở `reports/ingestion_verification.json`.
- Chưa sửa encoding, chuẩn hóa tiếng lóng, suy diễn nhãn, chuyển ngày tương đối hoặc xử lý tự động các cảnh báo gần trùng/paper. Chưa có quy trình duyệt và reprocess quarantine.

### Phần 6 — dữ liệu phục vụ model và dashboard

- Hoàn thành `scripts/build_serving.py`, hợp đồng `docs/SERVING.md`, cập nhật README. Serving là artifact dữ liệu, chưa phải model server/API hoặc dashboard UI.
- Chọn đúng một ingestion v2 đầy đủ của snapshot hiện tại. Kiểm tra hash mọi file, recipe/build ID, source manifest/CSV/paper, định danh review và validation; từ chối partial/quarantine/FAIL hoặc split rỗng. Latest FAILED không tự fallback; có thể pin một build đầy đủ bằng `--ingestion-build` và vẫn kiểm tra như cũ.
- Features/targets tách riêng theo Train/Dev/Test, giữ số mẫu 7.786/1.112/2.224 và cùng thứ tự ID. Features chỉ có review_id/comment; model input duy nhất là comment, ID là khóa join, không phải feature. Không có rating/date/raw label trong features, không fit vectorizer/tokenizer hoặc model.
- Targets: 11 aspect_presence (10 aspect + OTHERS); 10 sentiments và 10 sentiment_mask. Vắng mặt => presence 0, sentiment null, mask 0; Neutral có mặt => presence 1, sentiment Neutral, mask 1. OTHERS chỉ có detection, không có sentiment/mask column. Schema nhãn cố định theo contract, không học từ Test.
- Mask là cách biểu diễn ground-truth annotation, chưa quyết định giao thức chấm end-to-end sentiment khi aspect dự đoán sai/vắng. Evaluator/metric benchmark vẫn chưa chốt hoặc chạy.
- Lineage 11.122 dòng liên kết features/targets về nguồn. Dashboard có 11.122 review, 36.368 dòng evidence và 44 dòng aspect/sentiment counts (11 aspect × Train/Dev/Test/All). Tất cả ghi dataset_annotation, không phải prediction. Không tạo nhóm sản phẩm/brand/store hoặc time series từ metadata chưa đủ.
- Đếm dashboard có mẫu số review theo nhóm, mỗi aspect là tỷ lệ riêng nên tổng có thể vượt 100%; OTHERS sentiment_counts null. Dữ liệu Test/All mô tả corpus, không dùng để chọn preprocessing/model.
- Serving build hiện tại: `24e4c615406571d12cd17221ae71bf868b789ce1d15f7116334694e58bd042f9`, dưới `data/serving/v1/`, nhận ingestion `5724441a150ad993f50c429f568622f9c8b1ce679d87ca2168b88f8d25c14e65`. `reports/serving_latest.json` trỏ bản này; serving_manifest ghi recipe, hash files, counts, audit summary và benchmark_comparability.
- **44 test pass** (33 trước đó + 11 serving), gồm feature whitelist, absence/Neutral/OTHERS, Test không thay đổi Train/schema, join/aggregate evidence, Unicode line separators, source/build bị sửa, partial bị từ chối kể cả pin, latest FAILED không tự dùng bản cũ, atomic publish và CLI từ cwd khác.
- Đã đối chiếu đủ **11.122 features và targets**, không đổi comment/split/ID; 36.368 presence bits = số annotation, 33.910 mask bits = số annotation có sentiment, giữ 4.101 Neutral targets. Lineage khớp nguồn, 36.368 evidence khớp annotations và cả 44 aggregate rows đếm lại đúng.
- Rerun từ cwd/PYTHONHASHSEED khác trả REUSED và toàn bộ serving bytes giữ nguyên. Source CSV/paper/manifest và ingestion bundle không đổi hash. Bằng chứng gắn serving ID: `reports/serving_verification.json`.
- Audit nguồn vẫn WARN (26 PASS / 12 WARN / 0 FAIL); chưa giải quyết 15 cặp ứng viên giữa split, sai khác paper hoặc provenance. Không báo model performance, chưa fit preprocessing/model, chưa dựng dashboard UI.

## Vấn đề còn mở

- Chưa có URL nguồn, release/commit hoặc giấy phép chi tiết của CSV. Schema và số mẫu khớp UIT-ViSFD, nhưng chưa chứng minh đúng cùng phiên bản benchmark. Paper nói dùng miễn phí cho nghiên cứu; chưa xác minh quyền phân phối lại.
- Thống kê paper không hoàn toàn khớp: đã có bảng đối chiếu các ô và tổng tại `docs/DATASET.md`, cùng kiểm tra số học paper. Chưa xác minh lý do sai khác/phiên bản upstream; số token và average length của paper chưa tái lập vì chưa chốt tokenizer. Giữ nguyên CSV và paper.
- `date_time`: kiểm tra toàn bộ theo d/m/yyyy có 9.900 ngày hợp lệ và 1.222 chuỗi thời gian tương đối được nhận diện; không có ngày sai lịch hoặc dạng chưa nhận diện theo bộ quy tắc hiện tại. Không có ngày thu thập để quy đổi thời gian tương đối chắc chắn; cú pháp hợp lệ không chứng minh thời gian phản ánh đúng thực tế.
- Không có cột product/model/brand/store. Thông tin được nhắc trong comment không phải metadata đã xác minh; chưa hỗ trợ so sánh sản phẩm hay xu hướng thời gian đáng tin cậy.
- Paper nêu macro precision/recall/F1, loại sentiment của OTHERS; chưa đủ chi tiết để chốt cách chấm sentiment khi aspect vắng mặt hoặc aspect dự đoán sai. Cần xác minh evaluator trước khi tuyên bố tái lập benchmark.
- Paper báo cáo Bi-LSTM F1 84,48% aspect và 63,06% sentiment. Đây là kết quả paper, chưa phải kết quả chạy của project.

## Checklist Data Engineering

Chỉ đánh dấu hoàn thành khi có đầu ra và bằng chứng kiểm tra. Bước 1–2 hoàn thành cho snapshot local hiện có; các giới hạn/nghi vấn còn mở ở trên vẫn được giữ lại.

- [x] **1. Audit dữ liệu:** có hợp đồng dữ liệu, PASS/WARN/FAIL, profiling, đối chiếu paper và bằng chứng trùng/gần trùng. **Đầu ra:** `docs/DATA_CONTRACT.md`, `reports/data_audit.json`, `docs/DATASET.md`, `reports/duplicate_candidates.md`; 16 test và kiểm tra tái lập pass. Trạng thái dataset vẫn WARN; token count/average length của paper chưa tái lập, nhãn ngữ nghĩa và gần trùng chưa được duyệt toàn bộ.
- [x] **2. Quản lý dữ liệu nguồn:** giữ nguyên CSV gốc; ghi nguồn, split, số dòng và hash (dấu vân tay của file). **Đầu ra:** `data/source_manifest.json` cho snapshot local; provenance chưa biết ghi null, chưa xác nhận phiên bản upstream chính thức.
- [x] **3. Ingestion (nạp dữ liệu):** `scripts/ingest_dataset.py` nạp snapshot thành reviews/review_labels, ID ổn định theo nguồn, chạy lại REUSED và kiểm tra toàn vẹn; đã chạy trên dữ liệu thật. Giới hạn: batch snapshot, chưa nạp tăng dần/nhận dạng review giữa các release.
- [x] **4. Validation và transformation (kiểm tra và biến đổi dữ liệu):** có chính sách nguồn/file/record, strict và opt-in quarantine, raw record + lý do, đối soát accepted/quarantined, biến đổi hai bảng và kiểm tra liên kết/roundtrip. Đã chạy thật và demo lỗi tổng hợp; 33 test pass. Chưa có tự sửa/reprocess record lỗi hoặc chuẩn hóa văn bản suy đoán.
- [x] **5. Lưu trữ dữ liệu đã xử lý:** hai bảng JSONL, manifest hash, audit và liên kết nguồn nằm trong build riêng. Đáp ứng lưu trữ local tối thiểu cho snapshot hiện có; chưa tối ưu truy vấn phân tích bằng Parquet/SQL, chưa cần thêm công nghệ để hoàn thành bước này.
- [x] **6. Tạo dữ liệu phục vụ từng nhu cầu:** features/targets theo split, schema presence/sentiment/mask, lineage và bảng dashboard annotation từ cùng một ingestion build đầy đủ. Hash/validation gate và output có phiên bản; 44 test pass và đối chiếu toàn bộ dữ liệu thật. Chưa có model prediction/evaluator hoặc dashboard UI.
- [ ] **7. Vận hành pipeline:** có một lệnh chạy các bước; ghi log, số bản ghi, phiên bản và kết quả kiểm tra. **Đầu ra:** xác định được lần chạy thành công/thất bại, bước gặp lỗi và dữ liệu đã tạo.

## Đúng một bước tiếp theo

Phần 7: tạo một lệnh chạy audit → ingestion → serving, truyền đúng build ID giữa các bước và ghi lịch sử từng lần chạy (trạng thái, đầu vào/đầu ra, counts, cảnh báo/lỗi). Giữ công cụ local tối thiểu, không thêm orchestration framework khi chưa có nhu cầu.

Hoàn thành khi chạy một lệnh có log truy vết; lỗi ở bước trước dừng các bước phụ thuộc, latest FAILED không tái dùng đầu ra cũ như kết quả mới, rerun dùng lại build đúng và không nhân đôi dữ liệu. Chưa triển khai orchestration/lịch sử chạy đầy đủ, baseline hoặc dashboard UI.
