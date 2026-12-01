# CNN：101 类菜品识别（链路 2）

ImageNet 预训练的 ResNet18 在完整 Food-101（101 类）上端到端微调。识别结果的 Top-3 交给用户确认，再按确认的类别走链路 1 的菜谱检索。所有类别走同一套检索规则：类名作为短语去匹配菜谱标题（`backend/app/dishes.py`），不为任何一道菜写特例。

## 运行顺序（在仓库根目录）

```
.venv\Scripts\python CNN\prepare_data.py   # 划分数据：train 60,600 / validation 15,150 / test 25,250，生成 labels.json
.venv\Scripts\python CNN\dataset.py        # 自检：张数和张量形状
.venv\Scripts\python CNN\train.py --workers 8   # 训练，保存 models/cnn/best.pt（验证集最好的一轮）
.venv\Scripts\python CNN\evaluate.py       # 测试集指标和混淆矩阵 → evaluation/results/
.venv\Scripts\python CNN\predict.py 照片.jpg  # 命令行识别，走和网页相同的后端代码
.venv\Scripts\python scripts\smoke_photo_flow.py  # 后端运行时：101 类各取 1 张测试图，走 上传→识别→检索 全流程
```

网页使用：在 `.env` 中设置 `CNN_CHECKPOINT=models/cnn/best.pt` 和 `CNN_LABELS_PATH=data/processed/food101_cnn/labels.json`，然后重启后端（模型加载后会缓存在内存里）。

## 与后端的约定
- `best.pt` 是纯 state_dict，后端用 `weights_only=True` 加载。
- `labels.json` 的顺序就是模型输出的下标顺序，等于 Food-101 官方 `meta/classes.txt`（字母序）；仓库里提交了一份相同的 `data_metadata/food101_classes.json`，供后端 `/api/dish-categories` 和检索使用。
- 验证、测试和推理都使用 `ResNet18_Weights.DEFAULT.transforms()`；只有训练时加随机增强。

## 训练设置
每类 600 训练 / 150 验证（从官方训练图中划分，seed 42）/ 250 官方测试。AdamW（weight decay 1e-4），新分类层学习率 1e-3，主干 1e-4；每步余弦退火；label smoothing 0.1；混合精度；batch 64，训练 12 轮，seed 42。训练增强：RandomResizedCrop(224, 0.6–1.0)、水平翻转、ColorJitter(0.2)。

## 结果（2026-11-27，RTX 4050 Laptop，训练 28.8 分钟）
| 指标 | 数值 |
| --- | --- |
| 验证集最好准确率（第 12 轮） | 75.0% |
| 测试集 Top-1 | 80.4%（25,250 张） |
| 测试集 Top-3 | 91.7% |
| Macro F1 | 0.803；11 类 F1 ≥ 0.9，12 类 F1 < 0.7 |
| 最好的类别 | edamame 0.990、macarons 0.942、miso_soup 0.935 |
| 最弱的类别 | steak 0.524、pork_chop 0.570、bread_pudding 0.593、apple_pie 0.603 |
| 最常见混淆 | filet_mignon ↔ steak（37 / 29 张）、chocolate_cake → chocolate_mousse（27）、steak → prime_rib（25） |
| 低置信度（< 0.6） | 占 34.3%；这部分准确率 52.9%，其余准确率 94.7% |
| 端到端冒烟（101 张，每类 1 张） | Top-1 81/101，Top-3 96/101；101 类全部检索到菜谱 |

详细数据见 `evaluation/results/cnn_training_history.json`、`cnn_test_metrics.json`、`cnn_test_confusion_matrix.png` 和 `photo_flow_smoke.json`。

测试集高于验证集，原因是 Food-101 官方测试图经过人工清洗，而训练图（验证集也从训练图中划分）有意保留了一部分标注噪声。第 12 轮验证准确率仍在缓慢上升，训练准确率已到 96.5%，再多训几轮或换更大的模型（如 ResNet50）还有提升空间，但后端目前固定加载 ResNet18 结构。

## 局限
- 只有 Food-101 的 101 类，没有"其他"类：任何照片都会被归到 101 类之一，所以必须由用户确认。
- 外观相近的菜（几种牛排、几种巧克力甜点）容易混淆；约三分之一的测试图最高概率低于 0.6，网页会提示"不确定"。
- Food-101 的测试图和训练图来自同一个分布，用户自己用手机拍的照片准确率可能更低。
- 输出概率是加了 label smoothing 的 softmax，不是校准过的置信度。
- 类别到菜谱的对应靠标题短语匹配，不是照片和菜谱的配对标注：比如 dumplings 也会匹配到美式的 "Chicken and Dumplings"；没有食材时同一类内按用时排序，偏向快手菜。
