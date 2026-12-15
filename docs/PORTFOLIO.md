# ReviewLens VN: portfolio evidence

## Positioning

Dự án Data Engineering local cho review tiếng Việt: dữ liệu có truy vết, warehouse có transaction và các điều kiện lỗi được kiểm thử. Nhãn dashboard là annotation dataset. Incremental source là mô phỏng, chưa phải luồng khách hàng thật.

## CV wording

Chỉ sử dụng khi bạn có thể giải thích và trực tiếp tái chạy phần triển khai tương ứng:

**ReviewLens VN — Python, PostgreSQL, SQL, Docker Compose**

- Built a reproducible data pipeline for 11,122 Vietnamese reviews and 36,368 aspect annotations, with immutable source lineage, normalized PostgreSQL storage and reconciled SQL analytics marts.
- Implemented transactional incremental ingestion with batch/event deduplication, version-aware late-arrival handling, tombstones and quarantine; verified rollback and concurrent same-batch delivery against real PostgreSQL.
- Verified pipeline behavior through 80 automated tests across two suites; prepared a PostgreSQL CI workflow using synthetic fixtures and documented recovery procedures.

Không ghi: production, real-time stream, millions of records, exactly-once delivery, deployed CI hoặc business impact khi chưa có bằng chứng. 80 test bao gồm 62 test gốc, 15 test PostgreSQL thật và 3 test orchestration.

## Interview explanation

“Tôi cần đưa annotation review vào pipeline phân tích mà vẫn truy ra nguồn và không làm dữ liệu nhân đôi khi chạy lại. Tôi tách snapshot benchmark bất biến khỏi nguồn incremental mô phỏng. Snapshot được gắn hash và đối soát toàn bộ record; incremental dùng khóa batch/event, source version và transaction để giữ current state, history và watermark nhất quán. Tôi chọn Python/PostgreSQL vì quy mô hiện tại chỉ khoảng 11 nghìn review. Tôi kiểm tra rollback giữa batch, hai writer giao cùng batch và event đến sai thứ tự trên PostgreSQL thật. Giới hạn hiện tại là chưa có nguồn incremental thật hoặc vận hành production.”

## Evidence map

| Claim | Evidence / reproduction |
|---|---|
| End-to-end run and explicit build lineage | `python -X utf8 scripts/run_de_pipeline.py`; `reports/de_latest.json` |
| All SQL review/label fields match ingestion | `python -X utf8 scripts/warehouse_quality.py`; `reports/warehouse_quality_latest.json` |
| Rollback, replay, late data and concurrency | `python -X utf8 scripts/verify_warehouse.py`; `reports/warehouse_verification.json` |
| Existing file pipeline and dashboard assertions | `python -X utf8 -m unittest discover -s tests -q` |
| Corpus-free test execution | `reports/portable_verification.json`; local installed dependencies/database reused |
| Hosted CI | [First successful GitHub Actions run](https://github.com/m1hdat/reLens/actions/runs/49055072904), commit `f72ce192475d6052ddc34c371a889cc9d3d951c6`; see Actions for later revisions |

## Strongest remaining gap

Đã có hosted CI từ Git checkout với PostgreSQL service và synthetic fixtures. Khoảng trống tiếp theo là kiểm chứng backup/restore vào database riêng, kèm đối soát dữ liệu sau phục hồi. Chỉ ghi khả năng khôi phục sau khi bài kiểm tra đó thực sự chạy thành công.

## Azure-oriented extension

Đã bổ sung nhánh local PySpark/SQL Server và các notebook/template để chuyển sang Azure;
xem `docs/AZURE.md`. Bằng chứng local và cloud phải được trình bày riêng.

CV wording for the locally verified scope:

- Built PySpark feature/target datasets in Parquet while preserving source splits and annotation masks; verified semantic parity against the existing Python pipeline.
- Implemented transactional SQL Server loading with same-build writer serialization, full-row reconciliation and rollback/replay checks; verified eight integration tests using real local Spark and SQL Server.
- Prepared Databricks notebooks and an Azure Data Factory orchestration template; cloud deployment and execution remain unverified.

Không ghi đã vận hành ADF/Databricks production, ingestion nhiều quốc gia hoặc distributed-scale performance từ bằng chứng local này. Phải tự giải thích được join grain, NULL/mask, build identity và transaction boundary trước khi dùng các bullet trên.
