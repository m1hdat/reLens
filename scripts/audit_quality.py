"""Các kiểm tra chất lượng và đối chiếu số học paper, tách khỏi trình bày."""
from collections import Counter


def validate_reference(reference):
    splits = {"Train", "Dev", "Test"}
    aspects = {"BATTERY", "CAMERA", "DESIGN", "FEATURES", "GENERAL", "PERFORMANCE",
               "PRICE", "SCREEN", "SER&ACC", "STORAGE"}
    if not isinstance(reference, dict) or any(not isinstance(reference[key], dict) for key in
        ["splits", "table3", "table3_printed_sentiment_totals", "table3_printed_aspect_totals"]):
        raise ValueError("Tham chiếu và các bảng phải là JSON object.")
    if reference["sentiment_order"] != ["Positive", "Neutral", "Negative"]:
        raise ValueError("Thứ tự sentiment tham chiếu không được thay đổi.")
    if set(reference["splits"]) != splits or set(reference["table3"]) != splits:
        raise ValueError("Tham chiếu phải có đúng Train/Dev/Test.")
    if set(reference["table3_printed_sentiment_totals"]) != splits:
        raise ValueError("Thiếu tổng sentiment in trong paper.")
    if set(reference["table3_printed_aspect_totals"]) != aspects:
        raise ValueError("Thiếu tổng aspect in trong paper.")
    for split in splits:
        if not isinstance(reference["table3"][split], dict) or not isinstance(reference["splits"][split], dict):
            raise ValueError("Bảng của mỗi split phải là JSON object.")
        if set(reference["table3"][split]) != aspects:
            raise ValueError(f"Thiếu/thừa aspect trong tham chiếu {split}.")
        arrays = [*reference["table3"][split].values(), reference["table3_printed_sentiment_totals"][split]]
        if any(not isinstance(a, list) or len(a) != 3 or any(type(x) is not int or x < 0 for x in a) for a in arrays):
            raise ValueError("Mỗi dòng tham chiếu phải có ba số nguyên không âm.")
        if any(type(reference["splits"][split][key]) is not int or reference["splits"][split][key] < 0
               for key in ["rows", "table2_aspects"]):
            raise ValueError("Số mẫu/aspect tham chiếu phải là số nguyên không âm.")
    if any(type(x) is not int or x < 0 for x in reference["table3_printed_aspect_totals"].values()):
        raise ValueError("Tổng aspect tham chiếu phải là số nguyên không âm.")


def paper_internal_checks(reference):
    """Chỉ kết luận sai khác số học trong cùng Table 3; không đoán bản nào đúng."""
    issues = []
    for split, printed in reference["table3_printed_sentiment_totals"].items():
        for index, sentiment in enumerate(reference["sentiment_order"]):
            summed = sum(values[index] for values in reference["table3"][split].values())
            if summed != printed[index]:
                issues.append({"field": f"Table3/{split}/{sentiment}/total",
                               "printed": printed[index], "sum_of_cells": summed})
    for aspect, printed in reference["table3_printed_aspect_totals"].items():
        summed = sum(sum(table[aspect]) for table in reference["table3"].values())
        if summed != printed:
            issues.append({"field": f"Table3/{aspect}/total", "printed": printed,
                           "sum_of_cells": summed})
    return issues


def quality_checks(report):
    checks = []

    def add(rule, count, severity, message, evidence):
        checks.append({"rule": rule, "status": severity if count else "PASS",
                       "issue_count": count, "message": message, "evidence": evidence})

    add("source.integrity", len(report["source_issues"]), "FAIL",
        "Nguồn phải khớp manifest đã đăng ký; audit không tự đăng ký lại nguồn.", "source_issues")
    add("source.provenance", len(report["provenance_unknowns"]), "WARN",
        "Nguồn tải/release/giấy phép còn thiếu; snapshot local không xác minh upstream.", "provenance_unknowns")
    for split in ["Train", "Dev", "Test"]:
        stats = report["splits"].get(split)
        add(f"{split}.readable", int(stats is None), "FAIL",
            "Đọc CSV UTF-8 nghiêm ngặt với đúng header.", "input_errors")
        if stats is None:
            continue
        reasons = Counter(row["reason"] for row in stats["errors"])
        checks_to_count = {
            "nonempty": reasons["empty_dataset"],
            "required_fields": sum(n for key, n in reasons.items() if key.startswith("missing_or_blank_")),
            "csv_field_count": reasons["csv_field_count"],
            "source_index": reasons["nonsequential_index"] + stats["duplicate_index_count"],
            "rating": reasons["invalid_rating"],
            "labels": sum(reasons[key] for key in ["invalid_label_syntax", "unknown_label", "repeated_aspect"]),
        }
        for rule, count in checks_to_count.items():
            add(f"{split}.{rule}", count, "FAIL", "Áp dụng hợp đồng snapshot UIT-ViSFD v1.", f"splits.{split}.errors")
        add(f"{split}.date_parse", sum(row["reason"].startswith("date_") for row in stats["warnings"]),
            "WARN", "Ngày sai lịch hoặc chưa nhận diện cần xem lại, không tự sửa.", f"splits.{split}.warnings")
        add(f"{split}.relative_time", stats["date_counts"].get("relative_unresolved", 0),
            "WARN", "Thời gian tương đối thiếu mốc thu thập, không quy đổi chắc chắn.", f"splits.{split}.date_counts")
        flags = stats["text_profile"]["flag_counts"]
        add(f"{split}.text_review", sum(flags[key] for key in ["non_nfc", "replacement_character",
            "control_character", "possible_mojibake", "no_letters_or_numbers"]), "WARN",
            "Tín hiệu xem lại; một review có thể có nhiều tín hiệu, không phải số review lỗi.", f"splits.{split}.text_profile")
    counts = report["duplicates"]["counts"]
    add("duplicates.cross_split", sum(c["cross_split_pairs"] for c in counts.values()), "WARN",
        "Ứng viên rò rỉ dữ liệu cần đánh giá thủ công; không tự đổi split.", "duplicates.pairs")
    add("duplicates.within_split", sum(c["pairs"] - c["cross_split_pairs"] for c in counts.values()), "WARN",
        "Ứng viên trùng nội dung trong split; không mặc định phải xóa.", "duplicates.pairs")
    add("paper.reference_available", len(report["reference_errors"]), "FAIL",
        "Cần file tham chiếu paper hợp lệ để hoàn tất audit.", "reference_errors")
    add("paper.csv_comparison", len(report["paper_differences"]), "WARN",
        "Sai khác thống kê CSV/paper; chưa quy nguyên nhân cho một nguồn.", "paper_differences")
    add("paper.internal_arithmetic", len(report["paper_internal_issues"]), "WARN",
        "Các tổng in trong Table 3 khác tổng các ô của chính bảng.", "paper_internal_issues")
    train = report["splits"].get("Train")
    if train:
        rare = [key for key, n in train["label_counts"].items() if n < 30]
        # Bộ nhãn không xuất hiện cũng cần hiện rõ, không biến thành Neutral.
        missing = report["missing_train_labels"]
        add("Train.low_label_support", len(rare) + len(missing), "WARN",
            "Nhãn Train có <30 mẫu hoặc vắng mặt: ngưỡng xem xét đã khai báo, không phải luật loại bỏ.", "splits.Train.label_counts; missing_train_labels")
    return checks
