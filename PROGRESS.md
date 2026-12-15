# ReviewLens VN — Tiến độ

Cập nhật: 2026-12-15 (Asia/Saigon).

## Azure-oriented extension (2026-12-15)

- Bổ sung PySpark 3.5, Parquet features/targets giữ nguyên split và label/mask; đối chiếu với Python serving contract hiện có.
- Bổ sung SQL Server riêng qua Docker Compose, schema/constraints, transaction, khóa cùng build, idempotent load và đối soát toàn bộ record/mart.
- Có synthetic fixture được phép chia sẻ; exporter dùng verifier ingestion hiện có để chuẩn bị corpus local khi cần.
- Có hai notebook Databricks và ADF ARM template điều phối success dependency, truyền exact output directory và dùng secret scope.
- Tài liệu/chạy thử: `docs/AZURE.md`. Chưa triển khai ADF/Databricks lên Azure; kiểm tra offline cấu hình không thay thế cloud validation.
- Đã chạy **67 test Python** (62 cũ + 5 contract/config Azure), **8 test tích hợp PySpark/SQL Server thật** (0 skip) và kiểm tra wiring ADF offline. Có rollback, concurrent same-build writers, SQL/artifact corruption, migration drift, split isolation và Parquet parity/reuse.
- PySpark 3.5.8 và SQL Server 2022 (16.0.4335.5) đã chạy trên Docker local. Báo cáo được chọn: `reports/azure_local_verification.json`, `reports/azure_corpus_verification.json`; không có review text hoặc credentials.
- Corpus thật đã đối soát 11.122 review / 36.368 annotation trên nhánh mới; rerun giữ cùng build ID và cả Parquet/SQL đều `REUSED`. Cảnh báo audit nguồn vẫn là `WARN`, không được nâng thành nguồn sạch chỉ vì SQL pass.
- Không coi 8 test này là Databricks/ADF cloud tests. Workflow Azure-local mới được chuẩn bị; chưa chạy hosted trong lượt này. Các bằng chứng PostgreSQL trước đây giữ phạm vi riêng.

## Trạng thái hiện tại

Đã hoàn thành **7 phần DE local và dashboard annotation**. Chưa huấn luyện baseline, chạy evaluator AI hoặc triển khai public. Lịch sử chi tiết trước khi hoàn tất dashboard/pipeline được giữ nguyên tại `docs/history/PROGRESS-before-dashboard-pipeline-2026-12-13.md`.

### Nâng cấp DE ngày 2026-12-13

- Hoàn thiện đường chạy `scripts/run_de_pipeline.py`: file pipeline → PostgreSQL snapshot load → full-row/SQL mart quality gate; truyền ingestion build ID tường minh, fail-fast và có lịch sử từng run.
- Kiểm chứng PostgreSQL 17 local với 11.122 review / 36.368 annotation; snapshot được REUSED, đối soát record và 93 nhóm aggregate theo split/aspect/sentiment. Số nhóm này khác 44 aggregate rows ở file serving vì cách gom nhóm khác nhau.
- Bổ sung CLI incremental nguồn mô phỏng, hai batch ví dụ; replay không trùng, version mới thắng, late sequence vẫn được xử lý, delete tombstone, quarantine và watermark trong cùng transaction.
- Thêm 18 test: 15 PostgreSQL thật trong database riêng tự tạo/xóa + 3 test orchestration. Cùng 62 test gốc, tổng 80 test qua hai lệnh. Có kiểm tra concurrent same-batch writers, rollback/recovery, migration drift, SQL constraints, corruption/lineage và CLI exit codes.
- Sửa validation `operation` dạng list để vào quarantine thay vì ném exception.
- Thêm `docs/WAREHOUSE.md`, runbook, data grain/keys, hợp đồng incremental, giới hạn, workflow CI dùng synthetic fixtures. Đã publish lên `m1hdat/reLens`, nhánh `feat/data-engineering-pipeline`; [hosted CI đầu tiên pass](https://github.com/m1hdat/reLens/actions/runs/49055072904) tại commit `f72ce192475d6052ddc34c371a889cc9d3d951c6`.
- Evidence mới: `reports/warehouse_verification.json`, `reports/warehouse_quality_latest.json`, `reports/de_latest.json`. `reports/release_validation.json` vẫn là bằng chứng bàn giao file pipeline/dashboard trước nâng cấp, không được hiểu là chứng nhận cho các module warehouse mới.
- Kiểm tra bản sao local không có corpus, generated data hoặc `.env`: cả 62 test gốc và 18 test bổ sung đều pass; tái sử dụng Python dependencies và PostgreSQL local qua biến môi trường. Đây chưa phải clean-machine hoặc hosted CI proof. Evidence: `reports/portable_verification.json`.

Phạm vi: UIT-ViSFD, 11.122 review tiếng Việt về điện thoại; 10 aspect có Positive/Neutral/Negative và OTHERS không sentiment. Giữ nguyên CSV, annotation và split Train/Dev/Test. Không dựng sản phẩm, thương hiệu, cửa hàng hoặc time series khi metadata chưa đủ.

## Checklist DE và bằng chứng

- [x] **1. Audit:** schema/nhãn/ô thiếu/trùng/metadata, profiling và đối chiếu paper; `docs/DATASET.md`, `docs/DATA_CONTRACT.md`, `reports/data_audit.json`.
- [x] **2. Nguồn:** CSV/paper bất biến, snapshot/hash trong `data/source_manifest.json`; provenance chưa biết được ghi rõ, chưa xác nhận release chính thức.
- [x] **3. Ingestion:** ID theo snapshot + split + index, hai bảng reviews/review_labels, rerun REUSED; `scripts/ingest_dataset.py`, `docs/INGESTION.md`.
- [x] **4. Validation/transformation:** strict mặc định, opt-in quarantine lưu raw record + lý do, source = accepted + quarantined, lỗi nguồn/index vẫn chặn; `scripts/validate_records.py`, `docs/VALIDATION.md`.
- [x] **5. Lưu trữ:** JSONL cùng manifest/audit/validation trong build riêng, ghi thư mục tạm rồi công bố; không append/ghi đè bản cũ.
- [x] **6. Serving:** features/targets riêng theo split, presence/sentiment/mask và lineage; dashboard có annotation counts và review evidence cùng nguồn; `scripts/build_serving.py`, `docs/SERVING.md`.
- [x] **7. Vận hành:** một lệnh audit → ingestion → serving, truyền build ID tường minh, lịch sử từng run/event, fail-fast, partial không qua serving, lock và recovery có xác minh owner; `scripts/run_pipeline.py`, `docs/PIPELINE.md`.
- [x] **Dashboard local:** HTML/CSS/JavaScript + Python theo stack đã chọn; áp dụng skill ui-ux-pro-max. Bốn màn hình, light/dark, responsive, tìm/lọc/phân trang, biểu đồ drill-down, dialog đầy đủ review/lineage, JSON export và lịch sử pipeline; `docs/DASHBOARD.md`.

## Đã kiểm chứng thực tế

| Hạng mục | Kết quả |
|---|---|
| Corpus thật | 11.122 accepted, 0 quarantine, 36.368 annotation |
| Features/targets | Train 7.786 / Dev 1.112 / Test 2.224; model input chỉ comment, ID chỉ join |
| Quy ước đích | 11 detection; 10 sentiment/mask; vắng mặt null/mask 0 khác Neutral; OTHERS không sentiment |
| Dữ liệu dashboard | 11.122 review, 36.368 evidence, 44 aggregate rows; dataset_annotation, không phải prediction |
| Test Python | **62 test pass**: audit 16, ingestion 9, validation 8, serving 11, dashboard 9, pipeline 9 |
| Browser | **13 luồng Chrome headless pass**, 0 uncaught JS error; desktop 1440px, mobile 375px, tablet 768px; reduced motion và light/dark |
| Tương tác | CAMERA/Negative Train mở đúng 627 review; tải JSON đủ 627, không chỉ 10 dòng trang; OTHERS không sentiment; empty/reset, pagination, modal Tab/Escape/focus và run history |
| Độ tương phản | Các cặp text semantic đã đo >=4,5:1; chart fill >=3:1 trong hai theme; chưa tuyên bố WCAG/screen-reader audit toàn diện |
| Rerun thật | Pipeline SUCCESS_WITH_WARNINGS; ingestion/serving REUSED; IDs và bytes dữ liệu không nhân đôi |
| Recovery | Process con thật tự thoát 77 trên nguồn giả; old run INTERRUPTED, recovery dùng lại ingestion, lock được giải phóng; không phải thử nghiệm mất điện |
| Bảo toàn nguồn | CSV/paper/manifest và các build cũ giữ nguyên hash; data views mới giống byte với views đã đối chiếu toàn bộ trước đó |

Native browser/Windows tool không kết nối được khi thử, nên browser evidence đến từ Chrome headless dùng profile tạm riêng. Đã sửa bộ chờ xác nhận đúng route và tải dữ liệu xong, không coi ảnh skeleton là bằng chứng mobile. Chưa kiểm chứng điện thoại vật lý, screen reader hoặc deployment Internet.

## Phiên bản bàn giao hiện tại

- Snapshot: `sha256:25facc2f9d14a96e77b40c2fb1af71ffdcffe8ff853dd3c136fbab601968b198`.
- Ingestion: `27d71b17b9a099ea6a918cf9d0fb04cf9e5d50bf4415d86a45074d15155e76bd`.
- Serving: `6631623fa8a01ba443344fee43df99561080674ed03a2ecddeb1910fd3598ad4`.
- Audit: `sha256:e86e7f17f096dcd71c44e06f7b5020e61c1330ebddce098295fa597a4cdb681e`.
- Pipeline run đã kiểm chứng: `20261212T175112Z-1124bc51b841` (timestamp UTC; UI hiển thị UTC+7).

Đã sửa footer báo cáo audit thành mô tả phạm vi thay vì trạng thái UI cũ, nên code fingerprint/audit/build ID đổi; dữ liệu nguồn và các file data views không đổi. Proof cũ chỉ áp dụng cho ID ghi trong proof đó; `reports/release_validation.json` liên kết build bàn giao với kiểm chứng đầy đủ trước đó và kiểm tra hiện tại.

## Cách chạy

Trong PowerShell tại project:

```powershell
python -X utf8 scripts/run_pipeline.py
python -X utf8 dashboard/server.py
```

Mở http://127.0.0.1:8765. Dashboard kiểm tra dữ liệu lúc khởi động và giữ một snapshot; sau khi pipeline tạo build mới cần khởi động lại server. Lịch sử pipeline được đọc lại trên trang Nguồn & phiên bản.

- Bằng chứng tổng: `reports/release_validation.json`.
- Lịch sử hiện tại: `reports/pipeline_latest.json`, `reports/pipeline_runs/<run_id>/`.
- Rerun/recovery: `reports/pipeline_verification.json`.
- Browser và ảnh: `reports/dashboard_browser_validation.json`, `output/dashboard/`.
- Pipeline strict/recovery/exit code: `docs/PIPELINE.md`; hướng dẫn UI: `docs/DASHBOARD.md`.

## Vấn đề còn mở

- Audit vẫn **WARN: 26 PASS / 12 nhóm WARN / 0 FAIL**. Không coi mọi cảnh báo là review lỗi.
- 331 review non-NFC (chưa phải lỗi encoding), 1.222 thời gian tương đối, 26 cặp ứng viên trùng/gần trùng gồm 15 cặp giữa split; chưa tự sửa/xóa/đổi split.
- 8 trường CSV khác paper, 3 tổng nội bộ Table 3 tự lệch; chưa xác định nguồn nào đúng. STORAGE/Neutral Train 11 mẫu và STORAGE/Negative Train 21 mẫu; chưa tự resample.
- Chưa có URL/release upstream, mốc thu thập và giấy phép chi tiết; chưa xác minh quyền phân phối lại. Không nhầm snapshot local với benchmark release được chứng nhận.
- Chưa chốt evaluator sentiment khi aspect dự đoán sai/vắng, macro average và lớp vắng mặt; chưa tái lập token count/average length của paper.
- Chưa có baseline/model prediction, public deployment, scheduler được cài đặt, nguồn incremental thật hoặc tự sửa/reprocess quarantine. Incremental hiện chỉ được kiểm chứng trên nguồn mô phỏng. Paper F1 84,48% / 63,06% là kết quả paper, chưa phải kết quả project.

## Bước tiếp theo theo hướng DE

Hosted CI PostgreSQL đã chạy thành công từ Git checkout, dùng synthetic fixtures và PostgreSQL service, không cần corpus local. Nhánh Azure hiện được chuẩn bị/kiểm chứng local theo `docs/AZURE.md`; khi có subscription, bước tiếp theo là ARM validation và một ADF → Databricks → SQL run trên synthetic fixture, lưu cloud run IDs và đối soát kết quả. Chưa có bằng chứng cloud execution.

Hạng mục vận hành còn mở: đóng gói backup/restore thành script có thể tái lập, phục hồi vào database riêng rồi đối soát dữ liệu/lineage; cần kèm tình huống lỗi và báo cáo thực thi. Câu hỏi bảo vệ: “Bạn đã chứng minh có thể phục hồi dữ liệu sau khi mất database như thế nào?”

## Nhánh AI tùy chọn sau này

Chốt giao thức đánh giá local và baseline aspect detection trên CPU: dùng Train để fit, Dev để chọn cấu hình; giữ Test cho đánh giá cuối. Phải định nghĩa metric/label order/lớp vắng mặt, ghi rõ khác biệt với paper và đọc lại 15 cặp ứng viên giữa split như rủi ro benchmark, không tự tạo split mới rồi so trực tiếp.

Hoàn thành khi có tài liệu protocol và một baseline tái lập được với báo cáo Dev theo aspect cùng phân tích lỗi; chưa bắt đầu bước AI này. Câu hỏi bảo vệ: “Bạn phân biệt dữ liệu sạch về cấu trúc, benchmark không leakage và mô hình có chất lượng như thế nào?”
