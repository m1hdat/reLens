"""Thống kê mô tả; không chọn preprocessing và không sửa dữ liệu."""
import math
import unicodedata
from collections import Counter


def distribution(values):
    """Phân vị nội suy tuyến tính tại vị trí (n-1)*p; không phụ thuộc numpy."""
    ordered = sorted(values)
    if not ordered:
        return {"count": 0, "min": None, "p05": None, "p50": None,
                "p95": None, "p99": None, "max": None, "mean": None}

    def percentile(p):
        position = (len(ordered) - 1) * p
        lower, upper = math.floor(position), math.ceil(position)
        return round(ordered[lower] + (ordered[upper] - ordered[lower]) * (position - lower), 3)

    return {"count": len(ordered), "min": ordered[0], "max": ordered[-1],
            "mean": round(sum(ordered) / len(ordered), 3),
            **{name: percentile(p) for name, p in
               [("p05", .05), ("p50", .5), ("p95", .95), ("p99", .99)]}}


def profile_text(comments):
    flags = Counter({key: 0 for key in ["multiline", "surrounding_whitespace", "non_nfc",
                    "replacement_character", "control_character", "possible_mojibake",
                    "no_letters_or_numbers", "over_250_whitespace_tokens"]})
    examples = {key: [] for key in flags}
    lengths, tokens = [], []
    for row_number, text in enumerate(comments, start=1):
        lengths.append(len(text))
        tokens.append(len(text.split()))
        conditions = {
            "multiline": "\n" in text or "\r" in text,
            "surrounding_whitespace": text != text.strip(),
            "non_nfc": text != unicodedata.normalize("NFC", text),
            "replacement_character": "\ufffd" in text,
            "control_character": any(unicodedata.category(c) == "Cc" and c not in "\t\n\r" for c in text),
            # Dò chuỗi nhiều ký tự, tránh báo nhầm Â trong “Âm thanh”, Ã trong “ĐÃ”.
            # Vẫn chỉ là tín hiệu, không chứng minh văn bản đã lưu sai encoding.
            "possible_mojibake": any(mark in text for mark in
                ["Ã¡", "Ã ", "Ã¢", "Ã£", "Ã©", "Ãª", "Ã´", "Ãµ", "Ãº", "Ã½",
                 "Ã­", "Ã³", "Ä‘", "Ä�", "á»", "áº", "Â\u00a0"]),
            "no_letters_or_numbers": not any(c.isalnum() for c in text),
            "over_250_whitespace_tokens": len(text.split()) > 250,
        }
        for key, matched in conditions.items():
            if matched:
                flags[key] += 1
                if len(examples[key]) < 10:
                    examples[key].append(row_number)
    return {"characters": distribution(lengths), "whitespace_tokens": distribution(tokens),
            "flag_counts": dict(flags), "first_10_row_numbers_per_flag": examples,
            "policy": "Character length counts Unicode code points; whitespace tokens use str.split, not Vietnamese word segmentation. Flags are observations, not removal rules. Mojibake markers are inconclusive."}


def profile_labels(label_sets, aspects, sentiments, total_rows):
    """Chỉ đếm các hàng parse nhãn thành công; báo rõ mẫu số."""
    counts = Counter(label for labels in label_sets for label in labels)
    support = {}
    for aspect in aspects:
        polarities = {s: counts[f"{aspect}#{s}"] for s in sentiments}
        present = sum(polarities.values())
        support[aspect] = {"present": present, "absent_in_valid_label_rows": len(label_sets) - present,
                           "percent_of_valid_label_rows": round(100 * present / len(label_sets), 3) if label_sets else None,
                           "sentiments": polarities}
    return {
        "valid_label_rows": len(label_sets), "invalid_label_rows": total_rows - len(label_sets),
        "labels_per_valid_review": dict(Counter(str(len(labels)) for labels in label_sets)),
        "label_count_distribution": distribution([len(labels) for labels in label_sets]),
        "aspect_support": support,
        "sentiment_counts": {s: sum(counts[f"{a}#{s}"] for a in aspects) for s in sentiments},
        "others_only_rows": sum(labels == ["OTHERS"] for labels in label_sets),
        "others_with_other_labels_rows": sum("OTHERS" in labels and len(labels) > 1 for labels in label_sets),
    }
