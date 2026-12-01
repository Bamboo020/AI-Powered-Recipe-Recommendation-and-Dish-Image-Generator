# 当前本机运行环境记录

状态日期：2026-11-22。

## 硬件与 Python

| 项目 | 当前值 |
| --- | --- |
| 操作系统 | Windows 11 |
| GPU | NVIDIA GeForce RTX 4080 Laptop GPU |
| 显存 | 约 12 GB |
| Python | 3.14.7 |
| 解释器 | `D:\CondaEnvs\myenv\python.exe` |
| PyTorch | 2.14.1+cu132 |
| CUDA 可用性 | 已通过 `torch.cuda.is_available()` 验证 |
| 模型缓存 | `D:\CondaEnvs\myenv\cache` |

旧的 Apple M4/MPS 实测记录只保留在 `evaluation/results` 的历史报告中，不再代表当前机器。

## 当前文件状态

- `D:\CondaEnvs\myenv` 已安装基础后端、AI 推理和训练依赖。
- Diffusers 官方训练示例位于 `D:\CondaEnvs\myenv\src\diffusers`。
- 项目根目录目前没有 `.env`。
- `data/` 目录目前没有原始或处理后的数据文件。
- 当前没有 `recipes.sqlite3` 和 `image_jobs.sqlite3`；启动后按需创建。
- CNN 标签文件存在，但 `resnet18.pt` checkpoint 不存在。

## 启动基础应用

当前 `scripts/start-backend.ps1` 面向 `backend\.venv`。若直接复用已经配置好的训练环境，应在项目根目录执行：

```powershell
Copy-Item .env.example .env
Set-Location backend
& 'D:\CondaEnvs\myenv\python.exe' -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

另开终端启动前端：

```powershell
Set-Location 'D:\2026Fall\AI\Final Project\AI-Dish-Test\frontend'
npm ci
npm run dev
```

浏览器地址为 `http://127.0.0.1:5173`，后端状态为 `http://127.0.0.1:8000/api/health`。

如果不设置任何 AI 环境变量，基础应用仍可使用明确标注的 demo 数据和确定性逻辑；模型相关功能会显示未配置、使用模板回退或返回 503。

## 完整功能所需的额外准备

1. 按 `windows-training.zh.md` 下载并处理 Food.com 与 Food-101。
2. 导入 Food.com 后才会出现真实食谱。
3. 在 `.env` 中选择实际存在的 Ollama、Embedding、Diffusion 和 CNN 路径。
4. 当前 CNN 必须先重新训练或取得可信 checkpoint。
5. Ollama 服务及其模型需要单独安装/拉取；本项目没有自动下载。
6. 语义检索（encoder 类 Transformer）：安装 `backend/requirements-ai.txt`（含 `sentence-transformers`），并在 `.env` 设置 `EMBEDDING_MODEL=sentence-transformers/all-distilroberta-v1`；首次使用会下载约 330 MB 模型。第一次启动后端时会给菜谱库建一次关键词全文索引（47.9 万条约 10 秒）。

## 演示前自检（四个 AI Topic）

后端启动后，在项目根目录运行一条命令，依次真实调用 CNN、DistilRoBERTa、LLM 和 Diffusion，任何一项失败都会返回非零退出码：

```powershell
.venv\Scripts\python scripts\smoke_ai_topics.py
```

结果写入 `evaluation/results/ai_topics_smoke.json`。2026-11-30 在 RTX 4050 上四项全部通过：CNN 0.2 秒、语义检索 1.6 秒、LLM 讲解 2.7 秒、出图 12 秒（含 LLM 写画面描述）。网络不稳时可在 `.env` 加 `HF_HUB_OFFLINE=1`，只用本地已下载的模型。

## 已验证范围

- 训练环境依赖导入成功，CUDA 检测成功。
- 46 个后端测试通过。
- Python 训练脚本可编译并显示命令行参数。
- PowerShell 设置、下载和 Diffusion 启动脚本通过语法检查。
- Diffusers 官方训练示例能够加载；`torchao` 缺失仅对使用 torchao 序列化的特定 checkpoint 有影响，当前流程不依赖它。

这些验证没有替代真实数据下载、模型权重下载或完整训练。

## 本地 Diffusion 出图（NVIDIA 显卡）

在 RTX 4050 Laptop（6GB 显存）上验证过：`stabilityai/sd-turbo`，fp16，2 步，512px；纯生成约 0.35 秒一张（4 步约 0.5 秒），显存峰值约 3GB。项目把 sd-turbo 原样复制到 `models/diffusion/pantry-studio-diffusion/`（附 `SOURCE.json` 记录来源，未微调，不进 Git），`.env` 指向这个文件夹后断网也能出图。步数从 1–4 步的同种子对比中选定，见 `scripts/compare_diffusion_settings.py` 和 `evaluation/diffusion_settings/`。

1. 安装 CUDA 版 PyTorch 和 Diffusion 依赖。torch 2.15.0 只有 cu132 版本，驱动需支持 CUDA 13.2 及以上，可用 `nvidia-smi` 查看：
   ```
   .venv\Scripts\python -m pip install --index-url https://download.pytorch.org/whl/cu132 --extra-index-url https://pypi.org/simple torch==2.15.0+cu132 torchvision==0.29.2+cu132 diffusers==0.39.0 transformers==4.57.6 accelerate==1.16.0 safetensors==0.8.0
   ```
2. 在 `.env` 中设置 `AI_DEVICE=cuda`、`DIFFUSION_MODEL=stabilityai/sd-turbo`（或已复制好的 `models/diffusion/pantry-studio-diffusion`）、`DIFFUSION_STEPS=2`、`DIFFUSION_UNLOAD_AFTER_GENERATION=0`（模型常驻显存，之后的图更快）。
3. 重启后端。第一次点击 "Imagine this dish" 时会从 Hugging Face 下载约 2.6GB 的权重，并缓存到 `~/.cache/huggingface`。

注意：
- sd-turbo 使用 Stability AI 的非商业许可，只适用于课程和研究用途。
- 生成的图片只是概念图，可能出现菜谱里没有的食材，页面上会标注为 AI 生成。
- sd-turbo 的流水线不带安全过滤器。
