"""A synthetic Vietnamese phone-review project with the same files as the real corpus.

The real corpus may not be redistributed. This generator lets a fresh clone and CI run the
whole path, CSV to API, on invented text. Scores on this data say nothing about quality.

python -X utf8 -m relens.synthetic --output tmp/demo     then use --root tmp/demo elsewhere
"""
import argparse
import csv
import json
import random
import shutil
from pathlib import Path

from relens import ROOT
from audit_dataset import COLUMNS, audit_file, check_manifest, sha256, write_json
from relens.text import strip_accents

PHRASES = {
    "BATTERY": (["pin trâu dùng cả ngày", "pin tốt sạc nhanh"], ["pin tạm ổn", "pin bình thường"], ["pin tụt nhanh", "pin nhanh hết sạc lâu"]),
    "CAMERA": (["camera chụp nét", "chụp ảnh đẹp"], ["camera tạm được", "chụp ảnh bình thường"], ["camera mờ", "chụp ảnh bị nhòe"]),
    "DESIGN": (["thiết kế đẹp sang", "máy mỏng nhẹ cầm thích"], ["thiết kế bình thường", "kiểu dáng tạm"], ["thiết kế thô", "vỏ máy dễ xước"]),
    "FEATURES": (["vân tay nhạy", "loa to rõ"], ["loa bình thường", "vân tay tạm ổn"], ["vân tay lúc nhận lúc không", "wifi hay mất kết nối"]),
    "GENERAL": (["rất hài lòng về sản phẩm", "máy đáng mua"], ["sản phẩm tạm ổn", "máy dùng cũng được"], ["thất vọng về máy", "không nên mua máy này"]),
    "PERFORMANCE": (["chơi game mượt", "máy chạy mượt"], ["hiệu năng bình thường", "máy chạy tạm"], ["máy lag nóng", "chơi game giật"]),
    "PRICE": (["giá rẻ hợp lý", "giá tốt so với cấu hình"], ["giá tầm trung", "giá bình thường"], ["giá quá cao", "giá đắt không xứng"]),
    "SCREEN": (["màn hình đẹp sắc nét", "màn hình sáng rõ"], ["màn hình tạm ổn", "màn hình bình thường"], ["màn hình bị ám vàng", "màn hình loạn cảm ứng"]),
    "SER&ACC": (["nhân viên tư vấn nhiệt tình", "giao hàng nhanh"], ["phục vụ bình thường", "giao hàng tạm được"], ["nhân viên thái độ tệ", "bảo hành chậm trễ"]),
    "STORAGE": (["bộ nhớ lớn thoải mái", "dung lượng nhiều"], ["bộ nhớ vừa đủ", "dung lượng bình thường"], ["bộ nhớ ít nhanh đầy", "dung lượng thấp"]),
}
OTHERS = ["mình mua hôm qua", "đặt cho mẹ dùng", "mua ở cửa hàng gần nhà"]
JOINERS = [", ", ". ", " nhưng ", "\n"]


def review(rng):
    aspects = rng.sample(list(PHRASES), rng.choice([1, 2, 2, 3, 3, 4]))
    parts, labels, score = [], [], 0
    for aspect in aspects:
        polarity = rng.choices([0, 1, 2], weights=[5, 2, 4])[0]
        parts.append(rng.choice(PHRASES[aspect][polarity]))
        labels.append("{" + aspect + "#" + ["Positive", "Neutral", "Negative"][polarity] + "};")
        score += 1 - polarity
    if rng.random() < 0.2:
        parts.append(rng.choice(OTHERS))
        labels.append("{OTHERS};")
    text = "".join(p + rng.choice(JOINERS) for p in parts).strip(" ,.\n").removesuffix(" nhưng")
    if rng.random() < 0.05:
        text = strip_accents(text)
    return text.capitalize(), max(1, min(5, 3 + score)), "".join(labels)


def create_project(root, sizes=(600, 150, 200), seed=7):
    """Write CSVs, a source manifest and the reference files that the audit expects."""
    root = Path(root)
    if (root / "data").exists():
        raise ValueError(f"{root} already has a data folder; choose a new directory.")
    for name in ["data", "docs", "scripts", "reports"]:
        (root / name).mkdir(parents=True, exist_ok=True)
    rng = random.Random(seed)
    files = []
    for split, size in zip(["Train", "Dev", "Test"], sizes, strict=True):
        path = root / "data" / f"{split}.csv"
        with path.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(COLUMNS)
            for index in range(size):
                text, stars, labels = review(rng)
                writer.writerow([index, text, stars, "2 tuần trước", labels])
        files.append(audit_file(path, split)[2])
    paper = root / "data/data-paper.pdf"
    paper.write_bytes(b"synthetic project; no paper")
    files.append({"path": "data/data-paper.pdf", "bytes": paper.stat().st_size, "sha256": sha256(paper.read_bytes())})
    manifest = check_manifest(root / "data/source_manifest.json", files)
    # The audit contract fixes dataset_name, so the synthetic origin is recorded as provenance.
    manifest["provenance"]["supplied_by"] = "relens.synthetic generator; invented text, not UIT-ViSFD"
    write_json(root / "data/source_manifest.json", manifest)
    shutil.copyfile(ROOT / "docs/paper_reference.json", root / "docs/paper_reference.json")
    for name in ["audit_dataset.py", "audit_profile.py", "audit_quality.py", "audit_report.py"]:
        shutil.copyfile(ROOT / "scripts" / name, root / "scripts" / name)
    return root


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--output", type=Path, default=ROOT / "tmp/demo")
    args = parser.parse_args()
    from run_pipeline import run_pipeline
    from relens.ml.train import train
    create_project(args.output)
    run = run_pipeline(args.output)
    if run["status"] not in {"SUCCESS", "SUCCESS_WITH_WARNINGS"}:
        raise SystemExit(f"Pipeline failed: {run.get('error')}")
    report = train(args.output)
    print(json.dumps({"root": str(args.output), "pipeline": run["status"], "model_id": report["model_id"],
                      "decision": report["decision"]}, indent=2))


if __name__ == "__main__":
    main()
