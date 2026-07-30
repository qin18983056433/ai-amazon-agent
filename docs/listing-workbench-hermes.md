# Listing 生成工作台功能说明（供 Hermes 参考）

> 适用范围：`ai-amazon-agent` 项目中的 Listing 生成工作台前后端实现。
> 本文档用于对齐前端页面、后端接口、Hermes Skills、返回结构与异常处理逻辑，便于后续联调和持续迭代。

---

## 1. 功能目标

Listing 生成工作台用于将商品基础信息、关键词文件、评论分析、Rufus 分析与 Listing 生成能力串联成一个完整的运营工作流，最终输出可用于亚马逊 Listing 的文案草稿。

核心目标：

- 前端分为四个大版块，按步骤推进。
- 用户上传参数或文件后，页面直接展示每一步分析结果。
- 关键词筛选作为独立步骤存在。
- 结果区采用卡片式布局，支持复制标题、五点和搜索词。
- 后端 4 个 Hermes 模块均需要统一返回结构校验。

---

## 2. 整体流程

### 前端流程

1. 填写商品基础信息
2. 上传关键词文件，进行关键词预览与筛选
3. 执行评论分析与 Rufus 分析
4. 调用 Listing 生成
5. 在结果区展示最终 Listing 草稿，并提供复制能力

### 后端流程

1. 关键词文件解析（CSV / TXT / XLSX）
2. 调用 Hermes `keyword-filtering`
3. 调用 Hermes `review-analysis`
4. 调用 Hermes `rufus-analysis`
5. 调用 Hermes `listing-generator`
6. 对 Hermes 返回结果进行统一结构校验与容错解析

---

## 3. 前端页面结构

### 3.1 页面名称

`ListingView.vue`

### 3.2 页面分区

页面当前分为 4 个大区块：

1. **商品信息**
   - 产品名称
   - 类目
   - 站点
   - 品牌名
   - 材质
   - 尺寸
   - 核心特性
   - 使用场景
   - 评论摘要 / 运营备注

2. **关键词筛选**
   - 上传关键词文件（CSV / TXT / XLSX）
   - 调用关键词预览接口
   - 调用关键词筛选接口
   - 展示核心词 Top5 和剔除词 Top5

3. **评论分析 + Rufus 分析**
   - 运行评论分析按钮
   - 运行 Rufus 分析按钮
   - 展示评论 Top5、用户画像、使用场景、场景图建议
   - 展示 Rufus 功能排名、高频问题、卖点 1 / 卖点 2

4. **Listing 结果**
   - 展示 Title
   - 展示 Bullet Points
   - 展示 Description
   - 展示 Search Terms
   - 展示已用关键词
   - 支持复制标题、复制五点、复制搜索词、一键复制全部

---

## 4. 前端关键交互逻辑

### 4.1 商品信息步骤

用户在该步骤中填写商品基础资料，这些信息会被后续分析步骤使用：

- `productName`
- `market`
- `brand`
- `category`
- `material`
- `dimensions`
- `featuresText`
- `scenesText`
- `reviewText`

### 4.2 关键词筛选步骤

#### 文件支持

- `.csv`
- `.txt`
- `.xlsx`

#### 行为

1. 用户选择文件后，先调用关键词预览接口。
2. 后端返回清洗后的关键词列表。
3. 用户点击“运行关键词筛选”按钮后，调用 Hermes `keyword-filtering`。
4. 页面展示：
   - 核心关键词 Top5
   - 剔除词 Top5
   - 分析结果摘要

### 4.3 评论分析步骤

#### 触发方式

点击“运行评论分析”。

#### 行为

- 前端会组装一个示例评论输入，调用 `/api/v1/listing-analysis/reviews`。
- 页面展示：
  - 好评词 Top5
  - 差评词 Top5
  - 用户画像
  - 使用场景
  - 场景图建议

### 4.4 Rufus 分析步骤

#### 触发方式

点击“运行 Rufus 分析”。

#### 行为

- 前端组装商品信息、卖点、竞品弱点、评论摘要等数据。
- 调用 `/api/v1/listing-analysis/rufus`。
- 页面展示：
  - 功能排名
  - 高频问题
  - 卖点 1
  - 卖点 2

### 4.5 Listing 生成步骤

#### 触发方式

点击“生成 Listing 草稿”。

#### 行为

- 前端将商品信息、关键词、卖点、场景、评论摘要组装为生成请求。
- 调用 `/api/v1/listing/generate`。
- 页面展示最终 Listing 结果卡片。

---

## 5. 前端结果区规范

### 5.1 展示内容

最终结果区要求以卡片化方式展示：

- **Title**
- **Bullet Points**
- **Description**
- **Search Terms**
- **Used Keywords**

### 5.2 复制能力

支持以下操作：

- 复制标题
- 复制五点
- 复制搜索词
- 一键复制全部 Listing

### 5.3 一键复制全部的文本格式

建议输出为纯文本，结构如下：

```text
Title:
...

Bullet Points:
1. ...
2. ...
3. ...
4. ...
5. ...

Description:
...

Search Terms:
...
```

---

## 6. 后端接口说明

## 6.1 关键词预览

### 接口

`POST /api/v1/listing/keywords/preview`

### 输入

`multipart/form-data`

- `file`

### 支持格式

- CSV
- TXT
- XLSX

### 行为

- 如果是 `.xlsx`，后端会使用 `openpyxl` 解析。
- 如果是文本文件，则按行解析。
- 返回去重后的关键词列表。

### 返回结构

```json
{
  "keywords": ["keyword1", "keyword2"],
  "total_rows": 10,
  "unique_count": 8
}
```

---

## 6.2 Listing 生成

### 接口

`POST /api/v1/listing/generate`

### 输入

```json
{
  "product_name": "...",
  "market": "US",
  "brand": "...",
  "keywords": ["..."],
  "selling_points": ["..."],
  "tone": "professional"
}
```

### 返回结构

```json
{
  "task_id": "...",
  "status": "completed",
  "result": {
    "title": "...",
    "bullet_points": ["..."],
    "description": "...",
    "search_terms": "...",
    "used_keywords": ["..."]
  }
}
```

---

## 6.3 评论分析

### 接口

`POST /api/v1/listing-analysis/reviews`

### 输入

```json
{
  "reviews": [
    {
      "asin": "sample-asin",
      "star": 5,
      "title": "...",
      "content": "...",
      "is_vp": 0,
      "is_vine": 0,
      "date": "2026-01-01",
      "source": "own_store"
    }
  ]
}
```

### Hermes skill

`review-analysis`

### 输出要求

必须包含以下字段：

- `summary`
- `positive_top5`
- `negative_top5`
- `user_personas`
- `usage_scenes`
- `scene_image_suggestions`
- `battle_card`

---

## 6.4 关键词筛选

### 接口

`POST /api/v1/listing-analysis/keywords`

### 输入

```json
{
  "product_name": "...",
  "brand": "...",
  "category": "...",
  "product_params": {
    "material": "...",
    "dimensions": "...",
    "features": ["..."],
    "scenes": ["..."]
  },
  "max_core_keywords": 5,
  "keywords": [
    {"keyword": "..."}
  ]
}
```

### Hermes skill

`keyword-filtering`

### 输出要求

必须包含以下字段：

- `summary`
- `removed`
- `core_keywords`
- `classification`
- `placement_strategy`

---

## 6.5 Rufus 分析

### 接口

`POST /api/v1/listing-analysis/rufus`

### 输入

```json
{
  "payload": {
    "product_name": "...",
    "brand": "...",
    "category": "...",
    "market": "US",
    "product_params": {
      "material": "...",
      "dimensions": "...",
      "features": ["..."]
    },
    "selling_points": ["..."],
    "competitor_weaknesses": ["..."],
    "reviews_summary": {},
    "manual_rufus_questions": []
  }
}
```

### Hermes skill

`rufus-analysis`

### 输出要求

必须包含以下字段：

- `rufus_qa_simulation`
- `feature_ranking`
- `consumer_questions`
- `overlooked_scenes`
- `sentiment_summary`
- `competitive_advantage_1`
- `competitive_advantage_2`

---

## 7. Hermes Skill 调用规范

后端所有 Hermes 调用统一通过 `app/integrations/hermes_agent.py`。

### 通用调用方式

```python
from app.integrations.hermes_agent import call_hermes_agent

result = call_hermes_agent(prompt)
```

### JSON 调用方式

```python
from app.integrations.hermes_agent import call_hermes_agent_json

parsed = call_hermes_agent_json(prompt)
```

### 统一要求

所有 prompt 都应明确要求：

- 只输出 JSON
- 不要 markdown
- 不要额外说明文字
- 不要代码块

---

## 8. 四个 Hermes skill 与后端服务映射

| Hermes Skill | 后端 Service | 作用 |
|---|---|---|
| `review-analysis` | `review_service.py` | 评论分析 |
| `keyword-filtering` | `keyword_service.py` | 关键词清洗与筛选 |
| `rufus-analysis` | `rufus_service.py` | Rufus 模拟分析 |
| `listing-generator` | `listing_service.py` | Listing 文案生成 |

---

## 9. 返回结构校验策略

为防止 Hermes 返回格式不稳定，后端加入统一校验层：

- `ensure_dict`
- `require_keys`
- `ensure_list`

### 作用

1. 确保 Hermes 返回值是 JSON 对象。
2. 检查必要字段是否存在。
3. 避免前端拿到不完整数据导致页面报错。
4. 当 Hermes 输出格式错误时，后端抛出更明确的异常。

---

## 10. 容错策略

### 10.1 Listing 生成容错

Listing 生成模块支持两种解析路径：

1. Hermes 返回标准 JSON
2. Hermes 返回纯文本块

如果 Hermes 返回的不是 JSON，后端会尝试从文本中提取：

- `Title`
- `Bullet Point`
- `Description`
- `Search Terms / ST`

### 10.2 关键词文件容错

如果用户上传的是：

- `.xlsx` → 走表格解析
- `.csv` / `.txt` → 走文本解析

---

## 11. 当前已知约束

1. Hermes skill 必须稳定返回结构化内容。
2. Listing 生成若超出 Hermes 侧响应时间，后端会超时。
3. 当前 Listing 生成已增加较长超时配置，但仍建议尽量让 Hermes 返回紧凑 JSON。
4. 前端已支持四大版块，但后端接口依赖 Hermes 服务稳定可用。

---

## 12. 后续建议

1. 让 Hermes 的四个 skill 输出 schema 再严格一些。
2. 给 Listing 生成补充更强的 JSON 约束提示词。
3. 将较长任务改造成异步任务队列，避免单次请求超时。
4. 为四个模块补充联调样例输入与样例输出。

---

## 13. 小结

当前 Listing 生成工作台已经完成：

- 前端四大版块拆分
- 关键词筛选独立步骤
- 评论分析与 Rufus 分析展示
- Listing 结果卡片与复制能力
- Hermes 四个 skill 的后端接入
- 统一返回结构校验
- xlsx 关键词表解析支持

本文档可作为 Hermes 后续优化、联调和排错的参考基线。
