"""CNN/predict.py: 命令行识别一张或几张菜品照片, 走的是和网页完全相同的后端代码。

运行:  python CNN/predict.py 照片1.jpg [照片2.jpg ...]
"""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# 直接调用后端的 classify_image(): 预处理、加载方式、Top-3、低置信度判断都和网页一模一样,
# 这样命令行测出来的结果就是网页上会看到的结果。
sys.path.insert(0, str(ROOT / "backend"))
os.environ.setdefault("CNN_CHECKPOINT", str(ROOT / "models/cnn/best.pt"))
os.environ.setdefault("CNN_LABELS_PATH", str(ROOT / "data/processed/food101_cnn/labels.json"))

from app.ai.services import classify_image  # noqa: E402  (要先设置好环境变量再导入)


def main(paths):
    if not paths:
        raise SystemExit("用法: python CNN/predict.py 照片.jpg [更多照片...]")
    for path in paths:
        result = classify_image(Path(path).read_bytes())
        top = "  ".join(f"{p['label']} {p['confidence']:.1%}" for p in result["predictions"])
        flag = "  (低置信度, 请用户确认)" if result["low_confidence"] else ""
        print(f"{path}: {top}{flag}")


if __name__ == "__main__":
    main(sys.argv[1:])
