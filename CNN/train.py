"""CNN/train.py: 在 Food-101 五类子集上微调 ImageNet 预训练的 ResNet18。

运行:  python CNN/train.py            (默认 12 轮, batch 64)
产出:  models/cnn/best.pt                        —— 验证集准确率最高的一轮, 纯 state_dict (后端直接加载)
       evaluation/results/cnn_training_history.json —— 每轮的 loss / 准确率 + 训练配置, 写报告用
"""
import argparse
import json
import random
import time
from pathlib import Path

import numpy as np
import torch
from torch import nn
from torch.utils.data import DataLoader
from torchvision.models import ResNet18_Weights, resnet18

from dataset import EVAL_TRANSFORM, TRAIN_TRANSFORM, ROOT, Food101Subset, load_labels

OUT_DIR = ROOT / "models/cnn"
HISTORY = ROOT / "evaluation/results/cnn_training_history.json"


def set_seed(seed):
    """固定随机种子: 同样的代码再跑一次, 结果基本一致 (GPU 上仍有极小的不确定性)。"""
    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)
    torch.cuda.manual_seed_all(seed)


def build_model(num_classes):
    """迁移学习: 用 ImageNet 上训练好的 ResNet18 当"特征提取器", 只把最后一层换成 5 类。

    为什么不从零训练: 每类只有 600 张图, 从零学"边缘→纹理→形状"远远不够;
    预训练权重已经学会了这些通用视觉特征, 我们只需要让它学会区分这 5 道菜。
    """
    model = resnet18(weights=ResNet18_Weights.DEFAULT)          # 第一次运行会下载约 45MB 权重
    model.fc = nn.Linear(model.fc.in_features, num_classes)     # 512 维特征 → 每个类别一个分数 (101 类)
    return model


def run_epoch(model, loader, criterion, device, optimizer=None, scheduler=None, scaler=None):
    """跑一轮。传入 optimizer 就是训练, 不传就是评估 (不更新参数)。返回 (平均 loss, 准确率)。"""
    training = optimizer is not None
    model.train(training)   # train 模式: BatchNorm 用当前 batch 的统计量; eval 模式: 用训练时累积的统计量
    total_loss, correct, seen = 0.0, 0, 0
    with torch.set_grad_enabled(training):
        for images, labels in loader:
            images = images.to(device, non_blocking=True)
            labels = labels.to(device, non_blocking=True)
            # 混合精度: 前向计算用 fp16, 显存更省、4050 上更快; 数值敏感的部分 PyTorch 会自动保持 fp32
            with torch.autocast(device_type=device.type, dtype=torch.float16, enabled=device.type == "cuda"):
                logits = model(images)
                loss = criterion(logits, labels)
            if training:
                optimizer.zero_grad(set_to_none=True)
                scaler.scale(loss).backward()   # GradScaler: 放大 loss 防止 fp16 梯度下溢变成 0
                scaler.step(optimizer)
                scaler.update()
                scheduler.step()                # 每个 batch 更新一次学习率 (余弦退火)
            total_loss += loss.item() * labels.size(0)
            correct += (logits.argmax(dim=1) == labels).sum().item()
            seen += labels.size(0)
    return total_loss / seen, correct / seen


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--epochs", type=int, default=12)
    parser.add_argument("--batch-size", type=int, default=64)
    parser.add_argument("--lr", type=float, default=1e-3, help="新分类层的学习率; 预训练主干用它的 1/10")
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()

    set_seed(args.seed)
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    labels = load_labels()
    print(f"设备: {device}  类别数: {len(labels)}")

    # 训练集用随机增强; 验证集用和后端推理完全一样的预处理
    train_set = Food101Subset("train", TRAIN_TRANSFORM)
    val_set = Food101Subset("validation", EVAL_TRANSFORM)
    loader_args = dict(batch_size=args.batch_size, num_workers=args.workers,
                       pin_memory=device.type == "cuda", persistent_workers=args.workers > 0)
    train_loader = DataLoader(train_set, shuffle=True, drop_last=True, **loader_args)   # 打乱: 避免一个 batch 全是同一类
    val_loader = DataLoader(val_set, shuffle=False, **loader_args)

    model = build_model(len(labels)).to(device)

    # 分层学习率: 新的 fc 层是随机初始化的, 需要大步学习; 预训练主干已经很好, 只微调,
    # 步子太大会把学到的通用特征"冲掉" (catastrophic forgetting)。
    head = list(model.fc.parameters())
    head_ids = {id(p) for p in head}
    backbone = [p for p in model.parameters() if id(p) not in head_ids]
    optimizer = torch.optim.AdamW([{"params": backbone, "lr": args.lr / 10},
                                   {"params": head, "lr": args.lr}], weight_decay=1e-4)
    # 余弦退火: 学习率从初始值平滑降到接近 0, 前期大步探索、后期小步收敛
    scheduler = torch.optim.lr_scheduler.CosineAnnealingLR(optimizer, T_max=args.epochs * len(train_loader))
    # 标签平滑: 目标不是 100% 确定的 one-hot, 而是 90% 正确类 + 10% 均分; 减轻过度自信, 概率更可信
    criterion = nn.CrossEntropyLoss(label_smoothing=0.1)
    scaler = torch.amp.GradScaler(device.type, enabled=device.type == "cuda")

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    history, best = [], {"val_acc": -1.0}
    started = time.time()
    for epoch in range(1, args.epochs + 1):
        t = time.time()
        train_loss, train_acc = run_epoch(model, train_loader, criterion, device, optimizer, scheduler, scaler)
        val_loss, val_acc = run_epoch(model, val_loader, criterion, device)
        history.append({"epoch": epoch, "train_loss": round(train_loss, 4), "train_acc": round(train_acc, 4),
                        "val_loss": round(val_loss, 4), "val_acc": round(val_acc, 4)})
        mark = ""
        # 只保存验证集最好的一轮 (early-stopping 的思想): 后面几轮如果开始过拟合, 不会覆盖掉好模型。
        # 注意: 选模型只看验证集, 测试集留到 evaluate.py 最后只用一次, 这样测试结果才是"没见过的数据"。
        if val_acc > best["val_acc"]:
            best = {"epoch": epoch, "val_acc": val_acc, "val_loss": val_loss}
            # 只存 state_dict (参数字典), 不存整个模型对象: 后端用 weights_only=True 安全加载
            torch.save(model.state_dict(), OUT_DIR / "best.pt")
            mark = "  ← 保存 best.pt"
        print(f"第 {epoch:2d}/{args.epochs} 轮  训练 loss {train_loss:.3f} 准确率 {train_acc:.3f} | "
              f"验证 loss {val_loss:.3f} 准确率 {val_acc:.3f}  ({time.time() - t:.0f}s){mark}", flush=True)

    summary = {"model": "resnet18 (ImageNet ResNet18_Weights.DEFAULT) fine-tuned", "labels": labels,
               "device": torch.cuda.get_device_name(0) if device.type == "cuda" else "cpu",
               "config": vars(args) | {"backbone_lr": args.lr / 10, "optimizer": "AdamW wd=1e-4",
                                       "schedule": "cosine per step", "label_smoothing": 0.1, "amp": device.type == "cuda",
                                       "train_augmentation": "RandomResizedCrop(224, 0.6-1.0), HorizontalFlip, ColorJitter(0.2)",
                                       "eval_preprocessing": "ResNet18_Weights.DEFAULT.transforms() (same as backend)"},
               "train_images": len(train_set), "validation_images": len(val_set),
               "best_epoch": best["epoch"], "best_val_acc": round(best["val_acc"], 4),
               "minutes": round((time.time() - started) / 60, 1), "history": history,
               "note": "Model selected on validation accuracy only; the test split is not used here."}
    HISTORY.parent.mkdir(parents=True, exist_ok=True)
    HISTORY.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"完成: 最好是第 {best['epoch']} 轮, 验证准确率 {best['val_acc']:.3f}; 用时 {summary['minutes']} 分钟")
    print(f"模型: {OUT_DIR / 'best.pt'}\n记录: {HISTORY}")


# Windows 上 DataLoader 的多进程 (num_workers>0) 会重新导入本文件, 必须有这个保护, 否则会无限递归启动进程
if __name__ == "__main__":
    main()
