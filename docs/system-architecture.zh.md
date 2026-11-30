# 当前系统架构

状态日期：2026-11-22。

项目采用模块化单体架构：React/Vite 前端、FastAPI 后端、本地 SQLite、可选 AI 适配器和少量公开信息源。当前不需要微服务或向量数据库。

```mermaid
flowchart TD
    User[用户] --> UI[React / Vite]
    UI --> API[FastAPI]
    API --> DB[(SQLite 食谱与任务状态)]
    DB --> Rules[时间/忌口/类别/食材硬过滤]
    Rules --> Semantic[可选向量重排]
    Semantic --> Recipes[食谱结果]

    API --> LLM[可选 Ollama 说明]
    API --> SD[可选 Diffusers 图片]
    API --> CNN[可选 ResNet18 菜品分类]
    API --> VLM[可选 Ollama 食材识别]
    CNN --> Confirm[用户确认/纠正]
    VLM --> Confirm
```

## 模块分工

| 模块 | 责任 | 当前状态 |
| --- | --- | --- |
| React | 食谱搜索、菜品照片识别确认、食材照片确认、详情、说明和出图 | 源码已实现 |
| FastAPI | 校验、编排、回退 | 源码已实现 |
| SQLite | 食谱与图片任务状态 | 当前文件不存在，启动时创建 |
| 推荐服务 | 硬过滤、规则排序、可选语义重排、可选饮食侧重重排 | 已实现；饮食侧重属于启发式，不是医疗建议 |
| 编码器 | 查询和候选向量化 | 适配器存在，当前未配置模型 |
| LLM | 对选定食谱生成受约束说明 | 适配器存在，当前未配置 Ollama |
| Diffusion | 生成独立且标记为 AI 的概念图 | 适配器存在，当前未配置基础模型 |
| CNN | 101 类菜品预测（Food-101） | 已训练，checkpoint 在本地 |
| VLM | 图片中的可见食材建议 | 适配器存在，当前未配置模型 |

## 数据流与边界

食谱记录是食材、步骤、时间和来源的权威数据。向量模型只对规则筛选后的候选进行重排；LLM 只能生成补充说明；Diffusion 图片是概念图；CNN 只在 Food-101 的 101 个类别中预测，结果由用户确认；VLM 输出必须由用户确认。

排除食材使用有限的字符串和家族规则，不能保证过敏安全。饮食侧重分数是基于食材名称的透明启发式，不使用营养数据，也不计算临床营养需求。

## 当前运行状态

当前项目目录没有真实数据文件、运行数据库、`.env` 或 CNN checkpoint。启动后会建立 SQLite 并写入六条明确标记的 demo 食谱。因此：

- 基础 UI、API 和确定性推荐可以演示。
- 真实食谱搜索需要先导入 Food.com。
- AI 功能需要在 `.env` 中配置实际模型或服务。
- CNN 必须先生成/取得与标签匹配的可信 checkpoint。
- 历史评估文件不能视为当前 Windows 环境已经复现。

## 本机环境

训练和可选推理依赖已安装在 `D:\CondaEnvs\myenv`。RTX 4080 Laptop GPU 和 CUDA 已被 PyTorch 检测。数据集下载、处理和训练步骤见 `windows-training.zh.md`；基础启动方式见 `local-setup.zh.md`。
