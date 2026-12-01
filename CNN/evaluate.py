"""CNN/evaluate.py: 在测试集上评估 best.pt (测试集只在这里用, 训练和选模型都没碰过它)。

运行:  python CNN/evaluate.py                 (默认 test; --split validation 可看验证集)
产出:  evaluation/results/cnn_test_metrics.json   —— 准确率、每类指标、混淆矩阵、最常混淆的类别对、置信度分析、错例
       evaluation/results/cnn_test_confusion_matrix.png
"""
import argparse
import json
from pathlib import Path

import torch
from torch import nn
from torch.utils.data import DataLoader
from torchvision.models import resnet18

from dataset import EVAL_TRANSFORM, ROOT, Food101Subset, load_labels

RESULTS = ROOT / "evaluation/results"
LOW_CONFIDENCE = 0.6   # 和后端一致: 最高概率 < 0.6 时网页会提示"低置信度"


def load_model(checkpoint, num_classes):
    """和后端 services.classifier() 完全相同的加载方式: 这里能加载, 网页就能加载。"""
    model = resnet18(weights=None)                       # 只要结构, 不下载 ImageNet 权重
    model.fc = nn.Linear(model.fc.in_features, num_classes)
    model.load_state_dict(torch.load(checkpoint, map_location="cpu", weights_only=True))
    return model.eval()


@torch.inference_mode()   # 评估不需要梯度: 更快、更省显存
def predict_all(model, loader, device):
    probs, targets = [], []
    for images, labels in loader:
        probs.append(model(images.to(device)).softmax(dim=1).cpu())
        targets.append(labels)
    return torch.cat(probs), torch.cat(targets)


def per_class_metrics(confusion, labels):
    """confusion[i][j] = 真实是 i、被预测成 j 的张数。
    precision (查准率): 预测成这类的图里, 真是这类的比例; recall (查全率): 这类的图里, 被认出来的比例。"""
    rows = {}
    for i, name in enumerate(labels):
        tp = confusion[i][i]
        predicted = sum(confusion[r][i] for r in range(len(labels)))
        actual = sum(confusion[i])
        precision = tp / predicted if predicted else 0.0
        recall = tp / actual if actual else 0.0
        f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
        rows[name] = {"precision": round(precision, 4), "recall": round(recall, 4), "f1": round(f1, 4), "support": actual}
    return rows


def plot_confusion(confusion, labels, path, title):
    import matplotlib
    matplotlib.use("Agg")   # 不弹窗口, 直接存文件
    import matplotlib.pyplot as plt
    n = len(labels)
    small = n <= 20                                       # 101 类时格子太小, 不写数字, 只看颜色
    fig, ax = plt.subplots(figsize=(6, 5) if small else (22, 20))
    ax.imshow(confusion, cmap="Blues")
    ax.set_xticks(range(n), labels, rotation=30 if small else 90, ha="right" if small else "center", fontsize=None if small else 6)
    ax.set_yticks(range(n), labels, fontsize=None if small else 6)
    ax.set_xlabel("Predicted")
    ax.set_ylabel("True")
    ax.set_title(title)
    if small:
        peak = max(max(r) for r in confusion)
        for i, row in enumerate(confusion):
            for j, value in enumerate(row):
                ax.text(j, i, value, ha="center", va="center", color="white" if value > peak / 2 else "black")
    fig.tight_layout()
    fig.savefig(path, dpi=150)
    plt.close(fig)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--split", default="test", choices=["test", "validation"])
    parser.add_argument("--checkpoint", type=Path, default=ROOT / "models/cnn/best.pt")
    args = parser.parse_args()

    labels = load_labels()
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    dataset = Food101Subset(args.split, EVAL_TRANSFORM)
    loader = DataLoader(dataset, batch_size=128, num_workers=4)
    model = load_model(args.checkpoint, len(labels)).to(device)
    probs, targets = predict_all(model, loader, device)

    confidence, predicted = probs.max(dim=1)
    top3 = probs.topk(3, dim=1).indices
    correct = predicted == targets
    n = len(targets)
    confusion = [[0] * len(labels) for _ in labels]
    for t, p in zip(targets.tolist(), predicted.tolist()):
        confusion[t][p] += 1

    low = confidence < LOW_CONFIDENCE
    errors = [{"path": dataset.records[i]["path"], "true": labels[targets[i]], "predicted": labels[predicted[i]],
               "confidence": round(confidence[i].item(), 3)}
              for i in torch.nonzero(~correct).flatten().tolist()]
    errors.sort(key=lambda e: -e["confidence"])   # 最"自信地错了"的排前面, 最值得看

    report = {
        "split": args.split, "images": n, "checkpoint": str(args.checkpoint.relative_to(ROOT)),
        "top1_accuracy": round(correct.float().mean().item(), 4),
        # 网页给用户看 Top-3 让他确认, 所以 "正确答案在前三里" 的比例同样重要
        "top3_accuracy": round((top3 == targets[:, None]).any(dim=1).float().mean().item(), 4),
        "per_class": per_class_metrics(confusion, labels),
        "confusion_matrix": {"labels": labels, "rows_true_cols_predicted": confusion},
        "confidence": {
            "threshold": LOW_CONFIDENCE,
            "low_confidence_share": round(low.float().mean().item(), 4),
            "accuracy_when_confident": round(correct[~low].float().mean().item(), 4) if (~low).any() else None,
            "accuracy_when_low_confidence": round(correct[low].float().mean().item(), 4) if low.any() else None,
        },
        # 最常互相混淆的类别对 (真实 → 预测), 101 类时比看整张混淆矩阵直观
        "most_confused_pairs": sorted(({"true": labels[i], "predicted": labels[j], "count": confusion[i][j]}
                                       for i in range(len(labels)) for j in range(len(labels)) if i != j and confusion[i][j]),
                                      key=lambda e: -e["count"])[:20],
        "most_confident_errors": errors[:15],
        "limitations": [f"{len(labels)} Food-101 classes only; there is no 'other' class, so any photo is forced into one of them.",
                        "Food-101 test images come from the same source distribution as training; user phone photos may score lower.",
                        "Probabilities are softmax outputs with label smoothing, not calibrated confidence."],
    }
    RESULTS.mkdir(parents=True, exist_ok=True)
    stem = f"cnn_{args.split}"
    (RESULTS / f"{stem}_metrics.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    plot_confusion(confusion, labels, RESULTS / f"{stem}_confusion_matrix.png",
                   f"ResNet18 {args.split} (n={n}), top-1 {report['top1_accuracy']:.1%}")

    print(f"{args.split}: {n} 张  Top-1 {report['top1_accuracy']:.3f}  Top-3 {report['top3_accuracy']:.3f}")
    ranked = sorted(report["per_class"].items(), key=lambda kv: kv[1]["f1"])
    shown = ranked if len(ranked) <= 10 else ranked[:5] + ranked[-5:]   # 101 类时只打印最差和最好的各 5 类
    for name, m in shown:
        print(f"  {name:24s} precision {m['precision']:.3f}  recall {m['recall']:.3f}  f1 {m['f1']:.3f}")
    for e in report["most_confused_pairs"][:5]:
        print(f"  常见混淆: {e['true']} → {e['predicted']} ({e['count']} 张)")
    c = report["confidence"]
    print(f"  低置信度(<{LOW_CONFIDENCE}) 占 {c['low_confidence_share']:.1%}; 高置信时准确率 {c['accuracy_when_confident']}, "
          f"低置信时 {c['accuracy_when_low_confidence']}")
    print(f"结果: {RESULTS / (stem + '_metrics.json')}")


if __name__ == "__main__":
    main()
