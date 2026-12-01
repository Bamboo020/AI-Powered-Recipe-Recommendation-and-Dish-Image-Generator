# 链路 1：食材匹配与推荐排序（v2）

状态日期：2026-11-26。本文描述 `/api/recommend` 的 v2 匹配方式，以及受控食材词表和前端食材选择器。

## 为什么改

Food.com `RecipeIngredientParts` 中有 7,309 种不同的食材写法：同一食材有很多写法（`eggs` / `large eggs` / `hard-boiled eggs`），而字面相似的又是不同食材（`eggplant`、`egg substitute`、`rice vinegar`、`tomato sauce`）。v1 只有 12 条别名加精确匹配，会漏掉大量有效菜谱；改成"包含就算匹配"又会把 `eggplant` 当成 `egg`。

## 组成

| 部分 | 位置 | 作用 |
| --- | --- | --- |
| 规范化规则 | `backend/app/ingredient_vocab.py` | `rule_key()`：小写、去掉不改变食材本身的前置修饰词（fresh、large、chopped…）、末词单数化，再套用显式短语规则（米饭生熟、鸡肉部位、油类等）。没有"包含就算匹配"。 |
| 受控词表 | `data_metadata/ingredient_vocabulary.json` | 由 `scripts/build_ingredient_vocabulary.py` 从 Food.com 生成：按出现菜谱数取前 600 个标准食材，再加上 demo 菜谱、照片识别词表和常备调料。当前 603 个，覆盖 93.9% 的食材出现次数。每项有 `id`、`label`、`aliases`、`recipe_count`、`pantry`、`selectable`。 |
| 选择器 | `frontend/src/IngredientPicker.jsx` | "搜索 + 选择标签"，用于已有食材、排除食材和照片纠正。前端只发送词表 ID。 |
| 接口 | `GET /api/ingredients`、`GET /api/ingredients/suggest?q=&purpose=have\|exclude` | 词表全集；三层建议：名称/别名 → 拼写容错 → 编码器语义相似度（仅在前两层都没有结果时，且需配置 `EMBEDDING_MODEL` 或 `OLLAMA_EMBED_MODEL`）。 |

重新生成词表（需要本地 Food.com `recipes.csv`）：

```
python scripts/build_ingredient_vocabulary.py
```

生成结果是**待人工审核的起点**，不是经过验证的本体。审核方法：检查每个条目的 `aliases` 是否真的是同一种食材；需要合并或拆分时改 `ingredient_vocab.py` 的 `PHRASE_RULES`，重新生成，并在 `backend/tests/test_ingredient_vocab.py` 补测试用例。

## 输入校验

- `ingredients` / `excluded_ingredients` 中每一项先经 `canonical_id()`，结果必须在词表中，否则返回 422。别名（如 `eggs`）仍被接受，方便脚本和测试调用。
- `rice_unspecified`（来源只写了 `rice`）`selectable=false`：不能作为"已有食材"，必须选 `cooked rice` 或 `rice (uncooked)`；可以作为排除项，此时同时排除所有含 `rice` 词元的食材。

## 推荐流程

1. **硬过滤（不用 AI）**：数据集、确认的菜品类别、排除食材（同时检查原始名和标准 ID，按词元边界匹配，宁严勿松）、时长缺失或超时。
2. **候选**：至少命中一个用户食材（常备调料不算），或用户确认了菜品类别。
3. **打分（每项都返回在 `match_factors` 中）**：
   - `ingredient_coverage` = 命中数 / 菜谱需要的非常备食材数（你有这道菜多少）
   - `ingredient_usage` = 命中数 / 用户的非常备食材数（这道菜用掉你多少）
   - `ingredient_match` = 两者的调和平均：任何一边低都会拉低分数，防止"只用一个鸡蛋"的菜谱排第一
   - `time_fit` = 1 − 时长 / 时间上限
   - `cuisine_fit`：选 any 或菜系标签匹配为 1；Food.com 没有菜系字段，用 `source_keywords`（Chinese = 1，Asian = 0.5；Italian = 1，European = 0.5）
   - `semantic_similarity` / `semantic_relative`：只在填写了描述时才有（见第 4 条）
   - 总分：0.6·match + 0.2·time + 0.2·cuisine。没填描述时不使用编码器：在食材重建评估中，把食材列表当作语义查询会让原菜进前 3 的比例从 0.45 降到 0.10（`evaluation/results/retrieval_metrics.json`）。选了饮食侧重（均衡 / 多蛋白 / 多蔬菜豆类）时，总分 = 0.8·上述分数 + 0.2·focus_fit；focus_fit 按 `backend/app/focus.py` 的词表把食材粗分为蛋白质、蔬菜豆类、主食三组（调料、高汤、酱、面粉不计），只在候选内重排，不做过滤。**权重是研究假设，未经实验验证。**
4. **描述检索（可选的「想吃什么」文本框，字段 `craving`）**：
   - 三步，都在同一套 SQL 硬过滤之内：① 按食材规则分取前 1000 道（确认了菜品类别时为标题匹配的菜）；② 只保留标题、分类或 Food.com 标签里出现描述中实词的菜（去掉停用词，词首匹配，如 spicy 匹配 Spicy / Spice）；③ 按下面的综合分排序。剩下不足 3 道就只显示剩下的，0 道时页面提示「没有符合的菜谱」。没填食材时，第 ① 步改用全文索引（SQLite FTS5，porter 词干）按描述关键词召回前 1000 道。
   - 编码器：`sentence-transformers/all-distilroberta-v1`（DistilRoBERTa，768 维）。查询只用描述原文；菜谱文本为「标题 | 分类 | 关键词 | 主要食材」，向量按 recipe_id 缓存（最多 5 万条）。
   - 余弦相似度在候选内做 min-max 归一化（`semantic_relative`），总分 = 0.35·食材 + 0.15·时间 + 0.10·菜系 + 0.40·语义；原始相似度仍返回在 `semantic_similarity`。响应里有 `recall`（ingredients / keywords / dish_category）、`keyword_filter`（用于过滤的词）和 `keyword_filtered_out`（被过滤掉的数量）。
   - 编码器不可用时过滤照常，由规则排序；描述最长 200 字，只作数据，不发给 LLM。评估见 `scripts/evaluate_craving.py`（8 个菜类 × 5 个种子菜谱，2026-11-30）：前 3 名属于所描述菜类的比例——不写描述 0.042、只过滤 0.308、过滤 + 编码器 0.517；40 个查询都有结果，平均 2.95 条；前 3 名平均食材匹配度 0.82 / 0.68 / 0.57（`evaluation/results/craving_metrics.json`）。
5. **后处理**：同分时缺失食材少的优先；去掉近似重复标题（如 `… II`），返回 `near_duplicates_removed`。
6. **用时修正**：部分 Food.com 作者只填了准备时间（例如一道要烤 1 小时的砂锅标成 1 分钟）。导入和建索引时（`recipe_index.upsert_many` → `backend/app/recipe_time.py`），从步骤里取写明的最长单段时长（含腌制、冷藏等等待时间；区间取下限；不累加；忽略 every / up to / within 等间隔和上限，以及以天计的保存说明）。它比来源总时长长时就替换，原值保留在 `source_total_minutes`，并加标记 `total_time_from_steps`，前端显示 FROM STEPS。2026-11-28 对现有库运行 `scripts/fix_step_times.py`：47.9 万条中更新 37,712 条。步骤里没写数字时长的错误时间（如只写"烤到熟"）仍无法发现。
7. **常备调料**：salt、black pepper、water、vegetable oil、olive oil、sugar 不计入覆盖率和缺失，单独列在 `pantry_assumed` 中。

`ranking_method` 现在为 `ingredient_rules_v2` 或 `hybrid_semantic_v2`。

## 菜谱数据库与索引（全量导入）

`scripts/import_foodcom_full.py` 直接读取 `recipes.csv`，导入大部分 Food.com 菜谱（替代原来按文件顺序取前 5,000 条的 starter 流程）：

```
python scripts/import_foodcom_full.py
```

- **保留**：主菜和配菜（main）、早餐（breakfast）、甜品（dessert）、饮料（beverage）、面包和烘焙（bread）。类型存在每条菜谱的 `meal_type` 字段里。
- **跳过**：
  - 配料型配方（component）：RecipeCategory 为 Sauces、Salad Dressings、Spreads、Stocks、Chutneys、Jellies 等；或者标题末尾是 crust、dough、sauce、frosting、syrup 等配料词，且标题中没有 with、in、and 这类连接词。
  - 非食物（non_food）：Bath/Beauty、Household Cleaner、Homeopathy/Remedies。
  - 缺少正数时长、食材或步骤的记录。
- **分类顺序**：RecipeCategory → Keywords → 标题规则，见 `backend/app/recipe_index.py` 的 `classify()`。这是启发式标签，存在误判（例如 "Southern Cornbread Dressing" 实际是一道菜，却会被跳过）。
- 导入结果统计写在 `evaluation/results/foodcom_import_summary.json`。

数据库（`recipes.sqlite3`，已被 Git 忽略）里的表：

| 表 | 内容 |
| --- | --- |
| `recipes` | recipe_id → 完整 JSON（唯一的事实来源） |
| `recipe_meta` | 时长、`meal_type`、真实菜谱或 demo 标记、非常备食材数 `n_core`、总食材数 `n_all` |
| `recipe_ingredient` | 每种食材一行：标准 ID 和原始名称键（倒排索引，按 `ingredient_id` 建了索引） |
| `recipe_cuisine` | 每个支持的菜系一个权重（来自 cuisine_tags 或 Keywords） |
| `ingredient_term` | 所有出现过的 ID 和原始名称键，用于每次请求时展开排除项 |

**查询流程**：`/api/recommend` 用一条 SQL 在索引上完成硬过滤（时长、类型、数据集、排除项），并算出双向覆盖率、时间、菜系的规则分，只取前 128 条；然后**只读取这 128 条的完整内容**，再做语义重排、计算缺失食材和去重。按 ID 查询菜谱也走索引。没有索引的旧数据库在启动时会自动补建。

**请求参数** `meal_type`：`main`（默认）、`breakfast`、`dessert`、`beverage`、`bread`、`any`。确认了菜品类别（链路 2）时，前端会发送 `any`。

## 已知局限

- 规则只覆盖高频写法，剩余约 6% 的食材出现次数保留原始规则键，只能与相同写法匹配。
- 层级关系有限：选 `beef` 不会匹配 `ground beef`；`chicken` 合并了各部位，但不包括 `ground chicken`。
- Food.com 的 `RecipeIngredientParts` 中几乎没有 `vegetable oil` 这一写法，"oil" 主要来自 `canola oil`。
- 菜品类型是启发式标签；还没做的后续优化：评分和评论数作为小权重、含酒精饮料标记、类型误判的抽查。
- 排除不是过敏安全保证。
