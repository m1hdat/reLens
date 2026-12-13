# ReviewLens VN — Báo cáo audit dữ liệu

**Kết quả tổng: WARN** — 26 PASS, 12 WARN, 0 FAIL.

Report ID: `sha256:e86e7f17f096dcd71c44e06f7b5020e61c1330ebddce098295fa597a4cdb681e`.
Snapshot đã đăng ký: `sha256:25facc2f9d14a96e77b40c2fb1af71ffdcffe8ff853dd3c136fbab601968b198`.

Sinh tự động bằng `python -X utf8 scripts/audit_dataset.py`. JSON máy đọc: `reports/data_audit.json`; quy tắc: `docs/DATA_CONTRACT.md`.

PASS nghĩa là đạt quy tắc cụ thể, không chứng minh nhãn đúng ngữ nghĩa hoặc không còn leakage. WARN cần xem xét, không tự xóa dữ liệu. FAIL chặn bước nạp dữ liệu.

## 1. Kết luận và việc cần xử lý

Các kiểm tra cấu trúc chặn đã đạt. Trước khi tuyên bố tái lập benchmark, cần xem xét ứng viên trùng giữa split, sai khác paper và xác minh nguồn upstream. Giữ nguyên benchmark split trong lúc điều tra.

| Quy tắc | Kết quả | Số vấn đề | Giải thích / nơi xem bằng chứng |
| --- | --- | --- | --- |
| source.integrity | PASS | 0 | Nguồn phải khớp manifest đã đăng ký; audit không tự đăng ký lại nguồn. JSON: source&#95;issues |
| source.provenance | WARN | 5 | Nguồn tải/release/giấy phép còn thiếu; snapshot local không xác minh upstream. JSON: provenance&#95;unknowns |
| Train.readable | PASS | 0 | Đọc CSV UTF-8 nghiêm ngặt với đúng header. JSON: input&#95;errors |
| Train.nonempty | PASS | 0 | Áp dụng hợp đồng snapshot UIT-ViSFD v1. JSON: splits.Train.errors |
| Train.required&#95;fields | PASS | 0 | Áp dụng hợp đồng snapshot UIT-ViSFD v1. JSON: splits.Train.errors |
| Train.csv&#95;field&#95;count | PASS | 0 | Áp dụng hợp đồng snapshot UIT-ViSFD v1. JSON: splits.Train.errors |
| Train.source&#95;index | PASS | 0 | Áp dụng hợp đồng snapshot UIT-ViSFD v1. JSON: splits.Train.errors |
| Train.rating | PASS | 0 | Áp dụng hợp đồng snapshot UIT-ViSFD v1. JSON: splits.Train.errors |
| Train.labels | PASS | 0 | Áp dụng hợp đồng snapshot UIT-ViSFD v1. JSON: splits.Train.errors |
| Train.date&#95;parse | PASS | 0 | Ngày sai lịch hoặc chưa nhận diện cần xem lại, không tự sửa. JSON: splits.Train.warnings |
| Train.relative&#95;time | WARN | 856 | Thời gian tương đối thiếu mốc thu thập, không quy đổi chắc chắn. JSON: splits.Train.date&#95;counts |
| Train.text&#95;review | WARN | 240 | Tín hiệu xem lại; một review có thể có nhiều tín hiệu, không phải số review lỗi. JSON: splits.Train.text&#95;profile |
| Dev.readable | PASS | 0 | Đọc CSV UTF-8 nghiêm ngặt với đúng header. JSON: input&#95;errors |
| Dev.nonempty | PASS | 0 | Áp dụng hợp đồng snapshot UIT-ViSFD v1. JSON: splits.Dev.errors |
| Dev.required&#95;fields | PASS | 0 | Áp dụng hợp đồng snapshot UIT-ViSFD v1. JSON: splits.Dev.errors |
| Dev.csv&#95;field&#95;count | PASS | 0 | Áp dụng hợp đồng snapshot UIT-ViSFD v1. JSON: splits.Dev.errors |
| Dev.source&#95;index | PASS | 0 | Áp dụng hợp đồng snapshot UIT-ViSFD v1. JSON: splits.Dev.errors |
| Dev.rating | PASS | 0 | Áp dụng hợp đồng snapshot UIT-ViSFD v1. JSON: splits.Dev.errors |
| Dev.labels | PASS | 0 | Áp dụng hợp đồng snapshot UIT-ViSFD v1. JSON: splits.Dev.errors |
| Dev.date&#95;parse | PASS | 0 | Ngày sai lịch hoặc chưa nhận diện cần xem lại, không tự sửa. JSON: splits.Dev.warnings |
| Dev.relative&#95;time | WARN | 115 | Thời gian tương đối thiếu mốc thu thập, không quy đổi chắc chắn. JSON: splits.Dev.date&#95;counts |
| Dev.text&#95;review | WARN | 35 | Tín hiệu xem lại; một review có thể có nhiều tín hiệu, không phải số review lỗi. JSON: splits.Dev.text&#95;profile |
| Test.readable | PASS | 0 | Đọc CSV UTF-8 nghiêm ngặt với đúng header. JSON: input&#95;errors |
| Test.nonempty | PASS | 0 | Áp dụng hợp đồng snapshot UIT-ViSFD v1. JSON: splits.Test.errors |
| Test.required&#95;fields | PASS | 0 | Áp dụng hợp đồng snapshot UIT-ViSFD v1. JSON: splits.Test.errors |
| Test.csv&#95;field&#95;count | PASS | 0 | Áp dụng hợp đồng snapshot UIT-ViSFD v1. JSON: splits.Test.errors |
| Test.source&#95;index | PASS | 0 | Áp dụng hợp đồng snapshot UIT-ViSFD v1. JSON: splits.Test.errors |
| Test.rating | PASS | 0 | Áp dụng hợp đồng snapshot UIT-ViSFD v1. JSON: splits.Test.errors |
| Test.labels | PASS | 0 | Áp dụng hợp đồng snapshot UIT-ViSFD v1. JSON: splits.Test.errors |
| Test.date&#95;parse | PASS | 0 | Ngày sai lịch hoặc chưa nhận diện cần xem lại, không tự sửa. JSON: splits.Test.warnings |
| Test.relative&#95;time | WARN | 251 | Thời gian tương đối thiếu mốc thu thập, không quy đổi chắc chắn. JSON: splits.Test.date&#95;counts |
| Test.text&#95;review | WARN | 56 | Tín hiệu xem lại; một review có thể có nhiều tín hiệu, không phải số review lỗi. JSON: splits.Test.text&#95;profile |
| duplicates.cross&#95;split | WARN | 15 | Ứng viên rò rỉ dữ liệu cần đánh giá thủ công; không tự đổi split. JSON: duplicates.pairs |
| duplicates.within&#95;split | WARN | 11 | Ứng viên trùng nội dung trong split; không mặc định phải xóa. JSON: duplicates.pairs |
| paper.reference&#95;available | PASS | 0 | Cần file tham chiếu paper hợp lệ để hoàn tất audit. JSON: reference&#95;errors |
| paper.csv&#95;comparison | WARN | 8 | Sai khác thống kê CSV/paper; chưa quy nguyên nhân cho một nguồn. JSON: paper&#95;differences |
| paper.internal&#95;arithmetic | WARN | 3 | Các tổng in trong Table 3 khác tổng các ô của chính bảng. JSON: paper&#95;internal&#95;issues |
| Train.low&#95;label&#95;support | WARN | 2 | Nhãn Train có &lt;30 mẫu hoặc vắng mặt: ngưỡng xem xét đã khai báo, không phải luật loại bỏ. JSON: splits.Train.label&#95;counts; missing&#95;train&#95;labels |

## 2. Phiên bản và chất lượng đầu vào

| File | Bytes thực đọc | SHA-256 thực đọc |
| --- | --- | --- |
| data/Train.csv | 2240007 | cd4426cfffdf574e2a46513692ddb0d343334fb4409b7850318dba479878eb7b |
| data/Dev.csv | 309271 | ab29bf9e7a2002013e8670c110685a1ea14eda3f87a575f01e9ccb4dd4d9da51 |
| data/Test.csv | 636268 | a30901f08b907f2a9df094626dbe96dcdfb01845fa7d152408aff20bc9785bd9 |
| data/data-paper.pdf | 2871919 | 1c6f0bf3b16689fe10e17a9702bd66c2c9233a182d1c2a60bc80fef73129dc34 |

| Split | Review | Nhãn có sentiment | OTHERS | Ô thiếu | Ô chỉ khoảng trắng | Số lỗi quy tắc |
| --- | --- | --- | --- | --- | --- | --- |
| Train | 7786 | 23872 | 1694 | 0 | 0 | 0 |
| Dev | 1112 | 3316 | 251 | 0 | 0 | 0 |
| Test | 2224 | 6722 | 513 | 0 | 0 | 0 |

Số lỗi quy tắc không phải số review lỗi: một review có thể vi phạm nhiều quy tắc. Dòng tham chiếu bắt đầu từ 1 sau header, không phải số dòng vật lý vì comment có thể xuống dòng.

## 3. Độ dài và tín hiệu văn bản

Đếm ký tự bằng Unicode code point; token bằng khoảng trắng (`str.split`), chưa phải word segmentation tiếng Việt. Phân vị nội suy tuyến tính tại (n−1)×p. Không cắt/xóa review dựa vào thống kê này.

| Split | Đơn vị | Min | P50 | P95 | P99 | Max | Mean |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Train | characters | 10 | 129.0 | 344.0 | 476.15 | 846 | 159.42 |
| Train | whitespace&#95;tokens | 3 | 30.0 | 78.0 | 109.0 | 194 | 36.322 |
| Dev | characters | 15 | 126.0 | 325.45 | 470.34 | 613 | 153.778 |
| Dev | whitespace&#95;tokens | 3 | 29.0 | 75.45 | 106.89 | 143 | 35.11 |
| Test | characters | 10 | 129.0 | 339.0 | 451.77 | 850 | 158.811 |
| Test | whitespace&#95;tokens | 2 | 29.0 | 78.0 | 103.77 | 205 | 36.252 |

| Split | Tín hiệu | Số review |
| --- | --- | --- |
| Train | multiline | 895 |
| Train | surrounding&#95;whitespace | 0 |
| Train | non&#95;nfc | 240 |
| Train | replacement&#95;character | 0 |
| Train | control&#95;character | 0 |
| Train | possible&#95;mojibake | 0 |
| Train | no&#95;letters&#95;or&#95;numbers | 0 |
| Train | over&#95;250&#95;whitespace&#95;tokens | 0 |
| Dev | multiline | 120 |
| Dev | surrounding&#95;whitespace | 0 |
| Dev | non&#95;nfc | 35 |
| Dev | replacement&#95;character | 0 |
| Dev | control&#95;character | 0 |
| Dev | possible&#95;mojibake | 0 |
| Dev | no&#95;letters&#95;or&#95;numbers | 0 |
| Dev | over&#95;250&#95;whitespace&#95;tokens | 0 |
| Test | multiline | 260 |
| Test | surrounding&#95;whitespace | 0 |
| Test | non&#95;nfc | 56 |
| Test | replacement&#95;character | 0 |
| Test | control&#95;character | 0 |
| Test | possible&#95;mojibake | 0 |
| Test | no&#95;letters&#95;or&#95;numbers | 0 |
| Test | over&#95;250&#95;whitespace&#95;tokens | 0 |

Mojibake chỉ được dò bằng vài chuỗi nhiều ký tự như Ã¡, Ãª, Ä‘, á», áº; không đánh dấu một chữ Â/Ã đứng riêng (ví dụ Âm thanh, ĐÃ). Vẫn có thể báo nhầm/bỏ sót. Không chuyển mã hoặc bỏ dấu, emoji, từ phủ định. Vượt 250 token khoảng trắng không đồng nghĩa vi phạm ngưỡng tokenizer của paper.

## 4. Nhãn và mức mất cân bằng

Mẫu số của support là các review parse nhãn hợp lệ; hàng nhãn sai được ghi riêng. Vắng mặt không phải Neutral. OTHERS không có sentiment; không có khía cạnh nhiệt độ riêng. Nhãn ở cấp review, không có span bằng chứng.

| Split | Aspect | Có mặt | Vắng mặt | % review hợp lệ | Positive | Neutral | Negative |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Train | BATTERY | 3604 | 4182 | 46.288 | 2027 | 349 | 1228 |
| Train | CAMERA | 2146 | 5640 | 27.562 | 1231 | 288 | 627 |
| Train | DESIGN | 1378 | 6408 | 17.698 | 999 | 77 | 302 |
| Train | FEATURES | 2642 | 5144 | 33.933 | 785 | 198 | 1659 |
| Train | GENERAL | 4866 | 2920 | 62.497 | 3627 | 290 | 949 |
| Train | PERFORMANCE | 4140 | 3646 | 53.172 | 2253 | 391 | 1496 |
| Train | PRICE | 2061 | 5725 | 26.471 | 609 | 1136 | 316 |
| Train | SCREEN | 949 | 6837 | 12.189 | 514 | 56 | 379 |
| Train | SER&amp;ACC | 1995 | 5791 | 25.623 | 1401 | 107 | 487 |
| Train | STORAGE | 91 | 7695 | 1.169 | 59 | 11 | 21 |
| Dev | BATTERY | 504 | 608 | 45.324 | 303 | 51 | 150 |
| Dev | CAMERA | 296 | 816 | 26.619 | 172 | 36 | 88 |
| Dev | DESIGN | 187 | 925 | 16.817 | 135 | 12 | 40 |
| Dev | FEATURES | 381 | 731 | 34.263 | 115 | 33 | 233 |
| Dev | GENERAL | 689 | 423 | 61.96 | 528 | 34 | 127 |
| Dev | PERFORMANCE | 582 | 530 | 52.338 | 327 | 45 | 210 |
| Dev | PRICE | 252 | 860 | 22.662 | 72 | 144 | 36 |
| Dev | SCREEN | 121 | 991 | 10.881 | 62 | 12 | 47 |
| Dev | SER&amp;ACC | 290 | 822 | 26.079 | 199 | 13 | 78 |
| Dev | STORAGE | 14 | 1098 | 1.259 | 11 | 1 | 2 |
| Test | BATTERY | 1014 | 1210 | 45.594 | 554 | 92 | 368 |
| Test | CAMERA | 588 | 1636 | 26.439 | 346 | 71 | 171 |
| Test | DESIGN | 398 | 1826 | 17.896 | 274 | 28 | 96 |
| Test | FEATURES | 711 | 1513 | 31.969 | 200 | 52 | 459 |
| Test | GENERAL | 1381 | 843 | 62.095 | 1004 | 83 | 294 |
| Test | PERFORMANCE | 1172 | 1052 | 52.698 | 602 | 116 | 454 |
| Test | PRICE | 569 | 1655 | 25.585 | 162 | 328 | 79 |
| Test | SCREEN | 269 | 1955 | 12.095 | 136 | 17 | 116 |
| Test | SER&amp;ACC | 593 | 1631 | 26.664 | 399 | 27 | 167 |
| Test | STORAGE | 27 | 2197 | 1.214 | 18 | 3 | 6 |

| Split | Review nhãn hợp lệ | Review nhãn sai | Chỉ OTHERS | OTHERS cùng nhãn khác | Số nhãn/review (mean) |
| --- | --- | --- | --- | --- | --- |
| Train | 7786 | 0 | 115 | 1579 | 3.284 |
| Dev | 1112 | 0 | 18 | 233 | 3.208 |
| Test | 2224 | 0 | 37 | 476 | 3.253 |

Nhãn Train có dưới 30 mẫu chỉ được cảnh báo để xem lại độ tin cậy đánh giá, không phải luật cân bằng/xóa dữ liệu. Nhãn vắng mặt trong Train: &#91;&#93;.

## 5. Rating, thời gian và metadata

| Split | 1 sao | 2 sao | 3 sao | 4 sao | 5 sao | Ngày tuyệt đối hợp lệ | Tương đối chưa quy đổi | Ngày sai/chưa nhận diện |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Train | 1271 | 567 | 1012 | 1266 | 3670 | 6930 | 856 | 0 |
| Dev | 172 | 81 | 156 | 188 | 515 | 997 | 115 | 0 |
| Test | 388 | 181 | 258 | 397 | 1000 | 1973 | 251 | 0 |

Không có model/brand/store dưới dạng cột. Thiếu ngày thu thập để quy đổi thời gian tương đối. Không dựng phân tích sản phẩm/thời gian từ metadata chưa xác minh. Rating không phải nhãn sentiment cho từng aspect và chưa được chọn làm feature mô hình.

## 6. Trùng và gần trùng

| Phép so sánh | Tổng cặp | Giữa split | Trong split |
| --- | --- | --- | --- |
| exact | 0 | 0 | 0 |
| normalized&#95;only | 11 | 8 | 3 |
| token&#95;jaccard&#95;only | 15 | 7 | 8 |

Bằng chứng từng cặp: `reports/duplicate_candidates.md` và `duplicates.pairs` trong JSON. Chỉ xét các split đọc được; nếu có FAIL đầu vào, phạm vi kiểm tra chưa đầy đủ.

Ba nhóm loại trừ nhau: nguyên văn; thêm các cặp bằng NFC/casefold/gộp khoảng trắng; thêm các cặp Jaccard tập token >=0,90 với >=5 token khác nhau ở mỗi review. Không chuẩn hóa comment nguồn. Jaccard bỏ qua thứ tự/tần suất từ, dấu câu và emoji; không đo tương đồng ngữ nghĩa. Không tự xóa hoặc đổi split.

Test được kiểm tra cho chất lượng dữ liệu; không dùng các quan sát/nhãn Test để chọn preprocessing, model hay hyperparameter. Cặp giống nội dung chưa tự chứng minh cùng một sự kiện khách hàng.

## 7. Đối chiếu paper và kiểm tra số học

Nguồn: data/data-paper.pdf, arXiv:2105.15079v2, trang 6 Table 2–3. Số tham chiếu được chép tay và đối chiếu ảnh trang, không được suy ra từ CSV. Không tự sửa nguồn nào để làm khớp.

| Split | Trường | Paper | CSV |
| --- | --- | --- | --- |
| Train | table2&#95;aspects | 23597 | 23872 |
| Train | PRICE#Neutral | 391 | 1136 |
| Train | STORAGE#Neutral | 107 | 11 |
| Dev | table2&#95;aspects | 3371 | 3316 |
| Test | table2&#95;aspects | 6742 | 6722 |
| Test | SER&amp;ACC#Positive | 199 | 399 |
| Test | Table3/printed&#95;total/Positive | 3495 | 3695 |
| All | Table3/printed&#95;total/SER&amp;ACC | 2678 | 2878 |

Kiểm tra độc lập các tổng trong chính Table 3:

| Trường | Tổng in trong paper | Cộng các ô paper |
| --- | --- | --- |
| Table3/Train/Neutral/total | 2903 | 2254 |
| Table3/PRICE/total | 2882 | 2137 |
| Table3/STORAGE/total | 132 | 228 |

Table 2 Number of Aspects được đối chiếu với nhãn có sentiment; số có tính OTHERS cũng ghi trong JSON. Chưa tái lập token count/average length vì paper chưa đủ chi tiết tokenizer. Chưa xác minh evaluator macro F1; đây không phải kết quả model.

## 8. Cách chạy và giới hạn

- Chạy audit: `python -X utf8 scripts/audit_dataset.py`.
- Chặn cả cảnh báo khi cần kiểm tra nghiêm ngặt: thêm `--fail-on-warn`.
- Test: `python -X utf8 -m unittest discover -s tests -v`.
- Exit code 0: không có FAIL (vẫn có thể WARN); 1: có FAIL; 2: có WARN khi bật --fail-on-warn.
- Audit chỉ đọc nguồn và manifest; không tự đăng ký lại nguồn bị thay đổi. Mỗi lần chạy ghi báo cáo hiện tại kể cả khi FAIL, tránh giữ báo cáo PASS cũ cho một nguồn mới.
- JSON ghi hash các script, tham chiếu và nguồn thực đọc; không ghi timestamp để cùng đầu vào/code cho đầu ra giống byte. Dùng report ID kiểm tra tài liệu và JSON thuộc cùng báo cáo; từng file được ghi qua file tạm rồi replace.
- Nguồn tải, release/commit, giấy phép chi tiết và mốc thu thập chưa xác minh. Paper nói sử dụng miễn phí cho nghiên cứu, chưa chứng minh quyền phân phối lại.
- Báo cáo này chỉ kiểm tra dữ liệu nguồn; không huấn luyện model hoặc xây dựng UI. Kết quả ingestion nằm trong reports/ingestion_latest.json; dashboard và cách vận hành được mô tả trong README.md. Các vấn đề mở được giữ trong PROGRESS.md.
