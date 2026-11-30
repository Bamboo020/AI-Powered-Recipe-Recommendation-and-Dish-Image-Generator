"""Food-101 数据划分: 全部 101 类, 生成 train / validation / test 三个清单 (jsonl)。

每类 600 训练 / 150 验证 / 250 官方测试 (seed 42) → 共 60,600 / 15,150 / 25,250 张。
类别顺序 = 官方 meta/classes.txt 的顺序 (字母序), 也就是模型输出的下标顺序。

运行 (仓库根目录):
    python CNN/prepare_data.py
"""
from pathlib import Path
import json
import random

ROOT = Path(__file__).resolve().parents[1]          # 仓库根目录
RAW = ROOT / "data/raw/food-101/food-101"           # 里面直接是 images/ 和 meta/
OUT = ROOT / "data/processed/food101_cnn"
SEED = 42
N_VAL = 150                                          # 每类从 750 张官方训练图里拿 150 张做验证


def read_list(name):
    """读取 meta/{name}.txt, 返回 ["pizza/1001116", ...] (不含 .jpg 后缀)。"""
    text = (RAW / "meta" / f"{name}.txt").read_text(encoding="utf-8")
    return [line.strip() for line in text.splitlines() if line.strip()]


def make_record(image_id, label, name):
    """把一个 image_id 变成一条清单记录; 顺便确认图片真的存在。"""
    path = RAW / "images" / f"{image_id}.jpg"
    if not path.is_file():
        raise FileNotFoundError(path)
    return {
        "image_id": image_id,
        "path": path.relative_to(ROOT).as_posix(),   # 相对路径 + 正斜杠: 换电脑/换系统都能用
        "label": label,                              # = CLASSES 中的下标 = 模型输出的下标
        "class_name": name,
    }


def main():
    # 全部 101 类, 不再手挑几类: 所有菜一视同仁
    CLASSES = read_list("classes")
    assert len(CLASSES) == 101, f"classes.txt 应有 101 类, 实际 {len(CLASSES)}"
    train_ids = read_list("train")
    test_ids = read_list("test")
    splits = {"train": [], "validation": [], "test": []}

    for label, name in enumerate(CLASSES):
        # TODO 1: 挑出这一类的 id, 并排序 (排序让结果不依赖文件读取顺序)
        cls_train = sorted(x for x in train_ids if x.startswith(name + "/"))
        cls_test = sorted(x for x in test_ids if x.startswith(name + "/"))

        # TODO 2: 官方每类 750 / 250, 不对就说明数据不完整或类名拼错
        assert len(cls_train) == 750, f"{name}: train={len(cls_train)}"
        assert len(cls_test) == 250, f"{name}: test={len(cls_test)}"

        # TODO 3: 用独立的随机数生成器打乱 (不受其它代码调用 random 的影响), 再切分
        random.Random(SEED).shuffle(cls_train)
        parts = {
            "train": cls_train[:-N_VAL],        # 600
            "validation": cls_train[-N_VAL:],   # 150
            "test": cls_test,                   # 250, 只用官方测试集
        }

        # TODO 4: 写成记录, 并检查文件存在
        for split, ids in parts.items():
            splits[split].extend(make_record(i, label, name) for i in ids)

    # TODO 5: 三个集合两两无重复 -> 防止数据泄漏
    sets = {k: {r["image_id"] for r in v} for k, v in splits.items()}
    for a, b in [("train", "validation"), ("train", "test"), ("validation", "test")]:
        overlap = sets[a] & sets[b]
        assert not overlap, f"{a} 与 {b} 有 {len(overlap)} 张重复图片"

    # TODO 6: 写出清单与标签顺序
    OUT.mkdir(parents=True, exist_ok=True)
    for split, rows in splits.items():
        with open(OUT / f"{split}.jsonl", "w", encoding="utf-8", newline="\n") as f:
            for r in rows:
                f.write(json.dumps(r) + "\n")
    (OUT / "labels.json").write_text(json.dumps(CLASSES, indent=2) + "\n", encoding="utf-8")

    for split, rows in splits.items():
        print(f"{split:<11} {len(rows):>5}")
    print(f"labels      {len(CLASSES)} 类: {CLASSES[0]} … {CLASSES[-1]}")
    print(f"output   -> {OUT.relative_to(ROOT).as_posix()}")


if __name__ == "__main__":
    main()
