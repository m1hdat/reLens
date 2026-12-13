"""Báo cáo đọc được bằng Markdown; không chứa logic quyết định chất lượng."""
from html import escape


def safe(value):
    text = escape(str(value)).replace("|", "&#124;").replace("\n", " ").replace("\r", " ")
    for char in ["[", "]", "*", "_", "`"]:
        text = text.replace(char, f"&#{ord(char)};")
    return text


def table(headers, rows):
    return ["| " + " | ".join(headers) + " |",
            "| " + " | ".join("---" for _ in headers) + " |",
            *["| " + " | ".join(safe(v) for v in row) + " |" for row in rows], ""]


def dataset_doc(report):
    summary = report["summary"]
    lines = ["# ReviewLens VN — Báo cáo audit dữ liệu", "",
             f"**Kết quả tổng: {summary['status']}** — {summary['pass_checks']} PASS, {summary['warn_checks']} WARN, {summary['fail_checks']} FAIL.", "",
             f"Report ID: `{report['report_id']}`.",
             f"Snapshot đã đăng ký: `{report['registered_snapshot_id']}`.", "",
             "Sinh tự động bằng `python -X utf8 scripts/audit_dataset.py`. JSON máy đọc: `reports/data_audit.json`; quy tắc: `docs/DATA_CONTRACT.md`.", "",
             "PASS nghĩa là đạt quy tắc cụ thể, không chứng minh nhãn đúng ngữ nghĩa hoặc không còn leakage. WARN cần xem xét, không tự xóa dữ liệu. FAIL chặn bước nạp dữ liệu.", "",
             "## 1. Kết luận và việc cần xử lý", ""]
    if summary["status"] == "FAIL":
        lines += ["**Có kiểm tra chặn thất bại.** Không dùng đầu ra này như dữ liệu đã hợp lệ; xem lỗi nguồn/CSV ở dưới.", ""]
    else:
        lines += ["Các kiểm tra cấu trúc chặn đã đạt. Trước khi tuyên bố tái lập benchmark, cần xem xét ứng viên trùng giữa split, sai khác paper và xác minh nguồn upstream. Giữ nguyên benchmark split trong lúc điều tra.", ""]
    lines += table(["Quy tắc", "Kết quả", "Số vấn đề", "Giải thích / nơi xem bằng chứng"],
                   [[c["rule"], c["status"], c["issue_count"], c["message"] + " JSON: " + c["evidence"]]
                    for c in report["checks"]])
    for title, key in [("Lỗi nguồn", "source_issues"), ("Lỗi đọc đầu vào", "input_errors"),
                       ("Lỗi tham chiếu", "reference_errors")]:
        if report[key]:
            lines += [f"### {title}", ""]
            lines += [f"- {safe(error)}" for error in report[key]] + [""]
    lines += ["## 2. Phiên bản và chất lượng đầu vào", ""]
    lines += table(["File", "Bytes thực đọc", "SHA-256 thực đọc"],
                   [[f["path"], f["bytes"], f["sha256"]] for f in report["observed_files"]])
    lines += table(["Split", "Review", "Nhãn có sentiment", "OTHERS", "Ô thiếu", "Ô chỉ khoảng trắng", "Số lỗi quy tắc"],
                   [[split, s["rows"], s["sentiment_labels"], s["label_counts"].get("OTHERS", 0),
                     sum(s["empty_fields"].values()), sum(s["whitespace_only_fields"].values()), len(s["errors"])]
                    for split, s in report["splits"].items()])
    lines += ["Số lỗi quy tắc không phải số review lỗi: một review có thể vi phạm nhiều quy tắc. Dòng tham chiếu bắt đầu từ 1 sau header, không phải số dòng vật lý vì comment có thể xuống dòng.", "",
              "## 3. Độ dài và tín hiệu văn bản", "",
              "Đếm ký tự bằng Unicode code point; token bằng khoảng trắng (`str.split`), chưa phải word segmentation tiếng Việt. Phân vị nội suy tuyến tính tại (n−1)×p. Không cắt/xóa review dựa vào thống kê này.", ""]
    metrics = []
    for split, s in report["splits"].items():
        for key in ["characters", "whitespace_tokens"]:
            d = s["text_profile"][key]
            metrics.append([split, key, *[d[k] for k in ["min", "p50", "p95", "p99", "max", "mean"]]])
    lines += table(["Split", "Đơn vị", "Min", "P50", "P95", "P99", "Max", "Mean"], metrics)
    lines += table(["Split", "Tín hiệu", "Số review"],
                   [[split, key, count] for split, s in report["splits"].items()
                    for key, count in s["text_profile"]["flag_counts"].items()])
    lines += ["Mojibake chỉ được dò bằng vài chuỗi nhiều ký tự như Ã¡, Ãª, Ä‘, á», áº; không đánh dấu một chữ Â/Ã đứng riêng (ví dụ Âm thanh, ĐÃ). Vẫn có thể báo nhầm/bỏ sót. Không chuyển mã hoặc bỏ dấu, emoji, từ phủ định. Vượt 250 token khoảng trắng không đồng nghĩa vi phạm ngưỡng tokenizer của paper.", "",
              "## 4. Nhãn và mức mất cân bằng", "",
              "Mẫu số của support là các review parse nhãn hợp lệ; hàng nhãn sai được ghi riêng. Vắng mặt không phải Neutral. OTHERS không có sentiment; không có khía cạnh nhiệt độ riêng. Nhãn ở cấp review, không có span bằng chứng.", ""]
    label_rows = []
    for split, s in report["splits"].items():
        for aspect, item in s["label_profile"]["aspect_support"].items():
            label_rows.append([split, aspect, item["present"], item["absent_in_valid_label_rows"],
                               item["percent_of_valid_label_rows"],
                               *[item["sentiments"][p] for p in ["Positive", "Neutral", "Negative"]]])
    lines += table(["Split", "Aspect", "Có mặt", "Vắng mặt", "% review hợp lệ", "Positive", "Neutral", "Negative"], label_rows)
    lines += table(["Split", "Review nhãn hợp lệ", "Review nhãn sai", "Chỉ OTHERS", "OTHERS cùng nhãn khác", "Số nhãn/review (mean)"],
                   [[split, p["valid_label_rows"], p["invalid_label_rows"], p["others_only_rows"],
                     p["others_with_other_labels_rows"], p["label_count_distribution"]["mean"]]
                    for split, s in report["splits"].items() for p in [s["label_profile"]]])
    lines += ["Nhãn Train có dưới 30 mẫu chỉ được cảnh báo để xem lại độ tin cậy đánh giá, không phải luật cân bằng/xóa dữ liệu. Nhãn vắng mặt trong Train: " + safe(report["missing_train_labels"]) + ".", "",
              "## 5. Rating, thời gian và metadata", ""]
    lines += table(["Split", "1 sao", "2 sao", "3 sao", "4 sao", "5 sao", "Ngày tuyệt đối hợp lệ", "Tương đối chưa quy đổi", "Ngày sai/chưa nhận diện"],
                   [[split, *[s["rating_counts"].get(str(i), 0) for i in range(1, 6)],
                     s["date_counts"].get("absolute_day_month_year", 0), s["date_counts"].get("relative_unresolved", 0),
                     sum(n for k, n in s["date_counts"].items() if k not in {"absolute_day_month_year", "relative_unresolved"})]
                    for split, s in report["splits"].items()])
    lines += ["Không có model/brand/store dưới dạng cột. Thiếu ngày thu thập để quy đổi thời gian tương đối. Không dựng phân tích sản phẩm/thời gian từ metadata chưa xác minh. Rating không phải nhãn sentiment cho từng aspect và chưa được chọn làm feature mô hình.", "",
              "## 6. Trùng và gần trùng", ""]
    lines += table(["Phép so sánh", "Tổng cặp", "Giữa split", "Trong split"],
                   [[key, c["pairs"], c["cross_split_pairs"], c["pairs"] - c["cross_split_pairs"]]
                    for key, c in report["duplicates"]["counts"].items()])
    lines += ["Bằng chứng từng cặp: `reports/duplicate_candidates.md` và `duplicates.pairs` trong JSON. Chỉ xét các split đọc được; nếu có FAIL đầu vào, phạm vi kiểm tra chưa đầy đủ.", "",
              "Ba nhóm loại trừ nhau: nguyên văn; thêm các cặp bằng NFC/casefold/gộp khoảng trắng; thêm các cặp Jaccard tập token >=0,90 với >=5 token khác nhau ở mỗi review. Không chuẩn hóa comment nguồn. Jaccard bỏ qua thứ tự/tần suất từ, dấu câu và emoji; không đo tương đồng ngữ nghĩa. Không tự xóa hoặc đổi split.", "",
              "Test được kiểm tra cho chất lượng dữ liệu; không dùng các quan sát/nhãn Test để chọn preprocessing, model hay hyperparameter. Cặp giống nội dung chưa tự chứng minh cùng một sự kiện khách hàng.", "",
              "## 7. Đối chiếu paper và kiểm tra số học", "",
              "Nguồn: data/data-paper.pdf, arXiv:2105.15079v2, trang 6 Table 2–3. Số tham chiếu được chép tay và đối chiếu ảnh trang, không được suy ra từ CSV. Không tự sửa nguồn nào để làm khớp.", ""]
    lines += table(["Split", "Trường", "Paper", "CSV"],
                   [[d["split"], d["field"], d["paper"], d["csv"]] for d in report["paper_differences"]])
    lines += ["Kiểm tra độc lập các tổng trong chính Table 3:", ""]
    lines += table(["Trường", "Tổng in trong paper", "Cộng các ô paper"],
                   [[d["field"], d["printed"], d["sum_of_cells"]] for d in report["paper_internal_issues"]])
    lines += ["Table 2 Number of Aspects được đối chiếu với nhãn có sentiment; số có tính OTHERS cũng ghi trong JSON. Chưa tái lập token count/average length vì paper chưa đủ chi tiết tokenizer. Chưa xác minh evaluator macro F1; đây không phải kết quả model.", "",
              "## 8. Cách chạy và giới hạn", "",
              "- Chạy audit: `python -X utf8 scripts/audit_dataset.py`.",
              "- Chặn cả cảnh báo khi cần kiểm tra nghiêm ngặt: thêm `--fail-on-warn`.",
              "- Test: `python -X utf8 -m unittest discover -s tests -v`.",
              "- Exit code 0: không có FAIL (vẫn có thể WARN); 1: có FAIL; 2: có WARN khi bật --fail-on-warn.",
              "- Audit chỉ đọc nguồn và manifest; không tự đăng ký lại nguồn bị thay đổi. Mỗi lần chạy ghi báo cáo hiện tại kể cả khi FAIL, tránh giữ báo cáo PASS cũ cho một nguồn mới.",
              "- JSON ghi hash các script, tham chiếu và nguồn thực đọc; không ghi timestamp để cùng đầu vào/code cho đầu ra giống byte. Dùng report ID kiểm tra tài liệu và JSON thuộc cùng báo cáo; từng file được ghi qua file tạm rồi replace.",
              "- Nguồn tải, release/commit, giấy phép chi tiết và mốc thu thập chưa xác minh. Paper nói sử dụng miễn phí cho nghiên cứu, chưa chứng minh quyền phân phối lại.",
              "- Báo cáo này chỉ kiểm tra dữ liệu nguồn; không huấn luyện model hoặc xây dựng UI. Kết quả ingestion nằm trong reports/ingestion_latest.json; dashboard và cách vận hành được mô tả trong README.md. Các vấn đề mở được giữ trong PROGRESS.md.", ""]
    return "\n".join(lines)


def duplicate_doc(report):
    lines = ["# Ứng viên trùng/gần trùng — cần xem lại", "",
             f"Report ID: `{report['report_id']}`.", "",
             "Preview tối đa 240 ký tự, gộp khoảng trắng chỉ để hiển thị. Mở CSV bằng parser để xem toàn bộ comment; row_number là số record sau header. Không xóa/đổi split tự động và không dùng Test để chọn mô hình/preprocessing.", ""]
    for kind, pairs in report["duplicates"]["pairs"].items():
        lines += [f"## {kind} — {len(pairs)} cặp", ""]
        for i, p in enumerate(pairs, start=1):
            left, right = p["left"], p["right"]
            lines += [f"### Cặp {i}: {left['split']}:{left['source_index']} ↔ {right['split']}:{right['source_index']}", "",
                      f"Jaccard: {p.get('jaccard', 'không áp dụng')}; giữa split: {left['split'] != right['split']}.", "",
                      f"- Trái — record {left['row_number']}: {safe(p['left_preview'])}",
                      f"- Phải — record {right['row_number']}: {safe(p['right_preview'])}", ""]
    return "\n".join(lines)
