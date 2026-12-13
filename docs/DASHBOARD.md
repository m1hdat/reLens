# ReviewLens VN — Dashboard local

## Chạy nhanh

Tại thư mục project trong PowerShell, Python 3.10+:

```powershell
python -X utf8 scripts/run_pipeline.py
python -X utf8 dashboard/server.py
```

Mở http://127.0.0.1:8765. Ctrl+C dừng server. Có thể đổi cổng bằng `--port 8766`. Dashboard, pipeline và unit tests dùng Python standard library; frontend là HTML/CSS/JavaScript thuần. Không cần Node, npm, CDN, font Internet hoặc GPU để sử dụng.

Server chỉ bind loopback 127.0.0.1, chỉ đọc dữ liệu và không cung cấp đường dẫn tùy ý để tải file project. Không có đăng nhập, deployment public hoặc người dùng production.

## Dữ liệu được hiển thị

Khi khởi động, server xác minh serving manifest/recipe và hash các file, sau đó kiểm tra ingestion build đầy đủ và nguồn hiện tại. Không chấp nhận partial/quarantine hoặc nguồn bị thay đổi. Server giữ một snapshot trong bộ nhớ; nếu pipeline tạo build mới, dừng và khởi động lại server để chuyển snapshot. Lịch sử pipeline được đọc lại theo request và có nút Làm mới.

Nhãn là **dataset_annotation**, chưa có model_prediction. Các số liệu mô tả corpus UIT-ViSFD được cung cấp, không phải phân tích khách hàng hiện tại, mẫu đại diện thị trường hoặc KPI kinh doanh. Không có nhóm sản phẩm/thương hiệu/cửa hàng hay time series do metadata chưa đủ.

## Bốn màn hình

| Màn hình | Nội dung và tương tác |
|---|---|
| Tổng quan | Chọn Train/Dev/Test/All; KPI review/annotation, sentiment trên các nhãn có sentiment, biểu đồ aspect, rating gốc, ví dụ nhiều nhãn. Bấm thanh/legend để tới review tương ứng. Có bảng số liệu thay thế biểu đồ. |
| Khám phá review | Tìm theo nội dung; lọc aspect, sentiment, rating; sắp xếp và phân trang. Dialog hiển thị nguyên review, annotation và lineage. Xuất JSON toàn bộ kết quả khớp, không chỉ trang hiện tại. |
| Chất lượng dữ liệu | Phạm vi luôn là toàn corpus; PASS/WARN/FAIL, non-NFC, thời gian tương đối, nhãn hiếm, 26 cặp ứng viên, 8 trường khác paper và 3 tổng paper tự lệch. Mở từng cặp để đọc review gốc. |
| Nguồn & phiên bản | Source/snapshot/build/audit ID, hash từng file, metadata chưa xác minh, schema features/targets, lịch sử pipeline và chi tiết từng bước chạy. Thời gian lịch sử là thời gian thực thi pipeline, không phải ngày đăng review. |

## Quy tắc số liệu và bộ lọc

- Mặc định Train. Overview chỉ theo split; các bộ lọc aspect/sentiment/từ khóa/rating nằm ở review explorer và không âm thầm thay mẫu số overview.
- KPI sentiment và donut có mẫu số là **số annotation có sentiment**, không phải số review hoặc rating. OTHERS không tham gia sentiment, không giả làm Neutral.
- Một review có nhiều aspect nên tổng tỷ lệ aspect theo review có thể vượt 100%.
- Chế độ thanh Số lượng dùng cùng thang tần suất; chế độ Tỷ lệ chuẩn hóa sentiment trong từng aspect. Số ở cuối thanh vẫn là số review có aspect; tooltip và bảng chi tiết cung cấp số chính xác.
- Aspect và sentiment phải thuộc cùng annotation. Ví dụ lọc BATTERY/Negative không nhận một review chỉ có BATTERY/Positive và CAMERA/Negative.
- Chọn OTHERS sẽ đưa sentiment về All và vô hiệu hóa bộ lọc sentiment.
- Tìm kiếm chuẩn hóa NFC/casefold **chỉ cho khóa so sánh**, có phân biệt dấu. Nội dung gốc không đổi.
- Khi mở một review khớp bộ lọc, vẫn hiển thị tất cả nhãn của review để giữ ngữ cảnh. Annotation ở cấp review, không tự tô màu span như thể có nhãn vị trí.
- Khi chọn Test/All có nhắc giới hạn sử dụng Test: không dùng quan sát này để chọn preprocessing/model/hyperparameter.
- Chất lượng/nguồn có phạm vi All cố định, selector được khóa và ghi rõ scope. Cảnh báo không phải record bị loại; 6 quarantine trong demo test không phải lỗi thật của corpus.

## Thiết kế và khả năng tiếp cận

Áp dụng skill ui-ux-pro-max; design system ở `design-system/reviewlens-vn/MASTER.md`, override riêng ở `pages/dashboard.md`. Nền sáng, xanh lam chủ đạo, màu sentiment có text/giá trị kèm theo; có dark mode lưu local preference.

Không dùng emoji làm icon, thư viện chart hoặc font remote. SVG có nhãn/giải thích và bảng thay thế. Control có label/focus; dialog native giữ focus, Escape đóng, trả focus về nút mở. Mobile nav dùng inert và focus containment; skip link không làm đổi route. Có loading, lỗi có thể retry, empty state, phân trang, URL chứa bộ lọc, toast khi xuất/sao chép và reduced-motion.

## Kiểm chứng

```powershell
python -X utf8 -m unittest discover -s tests -q
node --check dashboard/app.js
```

Node chỉ dùng tùy chọn để kiểm tra cú pháp JavaScript, không phải dependency chạy app.

Browser check tùy chọn dùng Chrome/Edge đã cài và package Python `websockets` có trong môi trường dev:

```powershell
python -X utf8 scripts/check_dashboard_ui.py
```

Công cụ native browser/Windows của phiên này không kết nối được, nên kiểm chứng bằng **Chrome headless với profile tạm riêng**, không dùng lịch sử/cookie/profile cá nhân. Bộ chờ xác nhận đúng route và dữ liệu đã tải, tránh chụp skeleton thành bằng chứng mobile.

Ảnh ở `output/dashboard/`; báo cáo `reports/dashboard_browser_validation.json`. Đã kiểm tra viewport desktop 1440px, mobile 375px và tablet 768px, reduced motion, light/dark, không tràn ngang, filter/chart drill-down, phân trang, dialog/keyboard, empty/reset, JSON download đúng 627 review CAMERA/Negative Train và lịch sử pipeline thật. Đo các cặp màu semantic text >=4,5:1 và chart fill >=3:1 trong cả hai theme; không tuyên bố audit WCAG toàn diện hoặc kiểm chứng thiết bị vật lý/screen reader.

## Giới hạn hiện tại

Server là HTTP local cho demo/development, chưa harden để mở ra Internet. Không thêm public host binding hay publish corpus khi chưa xác minh quyền phân phối. Dữ liệu UI giữ cố định theo snapshot khởi động; chưa hot reload. Chưa có dự đoán model, suy luận review mới, tóm tắt LLM hoặc truy vấn semantic. Những vấn đề nguồn/leakage/paper vẫn còn mở trong PROGRESS.md.
