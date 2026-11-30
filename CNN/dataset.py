"""CNN/dataset.py: 把 prepare_data.py 生成的 jsonl 清单变成 PyTorch Dataset。"""
import json
from pathlib import Path

from PIL import Image
from torch.utils.data import Dataset
from torchvision import transforms
from torchvision.models import ResNet18_Weights

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data/processed/food101_cnn"

# 验证/测试：和后端推理完全一致（Resize 256 → CenterCrop 224 → ImageNet 归一化）
EVAL_TRANSFORM = ResNet18_Weights.DEFAULT.transforms()

# 训练：随机增强，但最后的 ToTensor + Normalize 必须和推理一样
MEAN, STD = [0.485, 0.456, 0.406], [0.229, 0.224, 0.225]
TRAIN_TRANSFORM = transforms.Compose([
    # 1: 随机取原图 60%~100% 的区域，再缩放到 224x224 —— 模拟拍照时远近、构图不同
    transforms.RandomResizedCrop(224, scale=(0.6, 1.0)),
    # 2: 一半概率左右翻转 —— 一盘菜翻过来还是同一道菜
    transforms.RandomHorizontalFlip(),
    # 3: 轻微改变亮度/对比度/饱和度 —— 模拟不同灯光和手机相机
    transforms.ColorJitter(brightness=0.2, contrast=0.2, saturation=0.2),
    transforms.ToTensor(),
    transforms.Normalize(MEAN, STD),
])


def read_jsonl(path):
    """读取 jsonl：每行一个 JSON 对象，返回 list[dict]。"""
    # 4: 用 utf-8 打开文件，跳过空行，每行 json.loads
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def load_labels():
    """类别名列表，顺序 = 模型输出下标。"""
    return json.loads((DATA / "labels.json").read_text(encoding="utf-8"))


class Food101Subset(Dataset):
    def __init__(self, split, transform):
        # split 是 "train" / "validation" / "test"
        self.records = read_jsonl(DATA / f"{split}.jsonl")
        self.transform = transform

    def __len__(self):
        # 5: 一共有多少条记录 —— DataLoader 靠它知道一轮(epoch)有多少张
        return len(self.records)

    def __getitem__(self, index):
        record = self.records[index]
        # 6: 用到这张才打开；convert("RGB") 把少量灰度/CMYK 图统一成 3 通道
        #    with 语句保证读完立刻关闭文件，避免多进程读取时文件句柄越积越多
        with Image.open(ROOT / record["path"]) as image:
            image = image.convert("RGB")
        # 7: 套上预处理，返回 (图片张量 [3,224,224], 类别下标)
        return self.transform(image), record["label"]


if __name__ == "__main__":
    # 自检：直接运行 python CNN/dataset.py
    labels = load_labels()
    for split, tf in [("train", TRAIN_TRANSFORM), ("validation", EVAL_TRANSFORM), ("test", EVAL_TRANSFORM)]:
        ds = Food101Subset(split, tf)
        x, y = ds[0]
        print(f"{split}: {len(ds)} 张, 第一张形状 {tuple(x.shape)}, 标签 {y} = {labels[y]}")
