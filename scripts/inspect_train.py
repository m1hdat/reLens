"""Ví dụ đọc Train đầu tiên, giữ lại để học và đối chiếu."""
from pathlib import Path
import pandas as pd

project_dir = Path(__file__).resolve().parent.parent
df = pd.read_csv(project_dir / "data" / "Train.csv", encoding="utf-8")
print("Số dòng, số cột:", df.shape)
print("Tên các cột:", df.columns.tolist())
print("\nReview đầu tiên:")
print(df.loc[0, "comment"])
print("\nNhãn tương ứng:")
print(df.loc[0, "label"])
