# Hermes Agent Skills — Cursor项目集成文档

> 本文档供Cursor项目的AI智能体使用，描述Hermes Agent上已封装的4个Skill的接口规范、调用方式和数据流。

---

## 一、架构总览

```
┌──────────────────────────────────────────────────────────────────┐
│                    Cursor 项目 (ai-amazon-agent)                   │
│                    FastAPI + Vue 3 Web平台                       │
│                                                                  │
│  后端 (apps/api/app/services/):                                  │
│    listing_service.py  ← 核心编排                                │
│    review_service.py   ← 评论分析                                 │
│    keyword_service.py  ← 关键词筛选                               │
│    rufus_service.py    ← Rufus分析                                │
│                                                                  │
│  所有AI分析通过 app/integrations/hermes_agent.py 调用Hermes API    │
└──────────────────────────┬──────────────────────────────────────┘
                           │ HTTP POST /v1/chat/completions
                           │ 服务器: 192.168.10.19:8642
                           │ API Key: 见 .env 的 HERMES_AGENT_API_KEY
┌──────────────────────────▼──────────────────────────────────────┐
│                    Hermes Agent (192.168.10.19:8642)              │
│                                                                  │
│  已封装Skills:                                                   │
│    review-analysis    ← 评论分析模块                              │
│    keyword-filtering  ← 关键词筛选模块                            │
│    rufus-analysis     ← Rufus模拟分析模块                         │
│    listing-generator  ← Listing文案生成模块                       │
│                                                                  │
│  辅助脚本:                                                        │
│    lingxing-api/scripts/fetch-reviews.py ← 领星API拉取评论        │
└──────────────────────────────────────────────────────────────────┘
```

---

## 二、Hermes API 调用方式

### 统一调用封装

Cursor项目中已有 `app/integrations/hermes_agent.py`，直接使用：

```python
from app.integrations.hermes_agent import call_hermes_agent
import json

result = call_hermes_agent("你的Prompt")
# 返回字符串，通常需要 json.loads() 解析
```

### 调用模式

所有Skill都遵循相同的调用模式——在Prompt中告知AI要执行哪个skill，传入结构化数据，要求输出JSON：

```python
def call_skill(skill_name: str, data: dict) -> dict:
    prompt = f"""你执行 {skill_name} skill。

输入数据：
{json.dumps(data, ensure_ascii=False, indent=2)}

只输出JSON，不要其他文字。"""

    result_str = call_hermes_agent(prompt)
    return json.loads(result_str)
```

---

## 三、Skill 1: review-analysis（评论分析）

### 用途

分析亚马逊评论（自家+竞品），输出好评/差评TOP5、用户画像、使用场景、场景图建议。

### 输入格式

```json
[
  {
    "asin": "B07HLJVMM1",
    "star": 5,
    "title": "Great product",
    "content": "Works perfectly for my garden...",
    "is_vp": 1,
    "is_vine": 0,
    "date": "2026-05-01",
    "source": "own_store"       // 或 "competitor"
  }
]
```

### 输出格式

```json
{
  "summary": {
    "total": 60,
    "avg_rating": 4.53,
    "own_store_count": 50,
    "competitor_count": 10
  },
  "positive_top5": [
    {"rank": 1, "word": "sturdy", "count": 12, "category": "耐用性"},
    {"rank": 2, "word": "works great", "count": 13, "category": "满意度"},
    {"rank": 3, "word": "strong/heavy duty", "count": 8, "category": "强度"},
    {"rank": 4, "word": "good quality", "count": 9, "category": "品质"},
    {"rank": 5, "word": "easy to use/sharp tip", "count": 10, "category": "易用性"}
  ],
  "negative_top5": [
    {"rank": 1, "word": "bend/bent", "count": 4, "category": "变形缺陷"},
    {"rank": 2, "word": "rust", "count": 4, "category": "防锈缺陷"},
    {"rank": 3, "word": "too long/length issue", "count": 2, "category": "尺寸不符"},
    {"rank": 4, "word": "wire gauge too thin", "count": 2, "category": "材质缺陷"},
    {"rank": 5, "word": "hard to push into dry soil", "count": 2, "category": "使用难度"}
  ],
  "user_personas": [
    {"profile": "家庭园艺爱好者", "evidence": "提及 garden/flower bed 等", "proportion": "35%"},
    {"profile": "DIY庭院改造用户", "evidence": "提及 weed barrier/landscape fabric", "proportion": "25%"},
    {"profile": "家禽养殖户", "evidence": "提及 chicken coop/chicken run", "proportion": "15%"},
    {"profile": "节日装饰用户", "evidence": "提及 Christmas/holiday", "proportion": "12%"},
    {"profile": "灌溉系统用户", "evidence": "提及 drip irrigation/soaker hose", "proportion": "13%"}
  ],
  "usage_scenes": [
    {"scene": "固定杂草布/景观织物", "frequency": "极高", "keywords": ["weed barrier", "landscape fabric"], "image_priority": 1},
    {"scene": "固定滴灌管/水管", "frequency": "高", "keywords": ["drip irrigation", "watering tubing"], "image_priority": 2},
    {"scene": "花园/花坛", "frequency": "中", "keywords": ["flower bed", "garden"], "image_priority": 3},
    {"scene": "节日装饰固定", "frequency": "中", "keywords": ["Christmas", "holiday"], "image_priority": 4},
    {"scene": "鸡舍/围栏固定", "frequency": "中", "keywords": ["chicken coop", "fence"], "image_priority": 5}
  ],
  "scene_image_suggestions": [
    {
      "scene": "固定杂草布 (主场景)",
      "priority": 1,
      "composition": "45度俯拍，杂草布+地钉穿过布料扎入土壤，土壤剖面可见地钉深度",
      "text_overlay": "Heavy Duty Staples - Won't Bend on Impact",
      "key_message": "加粗地钉轻松穿透杂草布深入土壤，锤击不弯"
    }
  ],
  "battle_card": {
    "positive": "核心优势: 坚固耐用、易安装、多功能",
    "negative": "核心痛点: 弯曲、生锈、长度选择",
    "differentiation": "差异化: 加粗防弯+镀锌防锈+圆顶不挤压软管"
  }
}
```

### 测试验证

- 输入: 134条地钉真实评论（领星API拉取）+ 10条模拟竞品评论
- 输出时间: ~60s
- 质量: 好评/差评高频词与实际评论内容高度吻合

---

## 四、Skill 2: keyword-filtering（关键词筛选）

### 用途

清洗原始关键词（去重/去无效/去不相关），AI分类（核心流量词/材质词/尺寸词/场景词/人群词），选择5个核心词，生成埋词策略。

### 输入格式

```json
{
  "product_name": "Galvanized Steel Ground Stakes 6 Inch",
  "brand": "AAGUT",
  "category": "Landscape Staples",
  "product_params": {
    "material": "Galvanized Steel, 11 Gauge",
    "dimensions": "6 inch length",
    "features": ["Sharp tapered tips", "Round top design"],
    "scenes": ["weed barrier", "drip irrigation"]
  },
  "aba_rank_threshold": 400000,
  "max_core_keywords": 5,
  "keywords": [
    {"keyword": "garden stakes", "aba_rank": 10500, "relevance": ""},
    {"keyword": "plastic stakes", "aba_rank": 42000, "relevance": "exclude"},
    {"keyword": "steaks", "aba_rank": 0, "relevance": ""}
  ]
}
```

参数说明：
| 字段 | 必填 | 说明 |
|------|:----:|------|
| `keywords[].keyword` | ✅ | 关键词文本 |
| `keywords[].aba_rank` | ❌ | ABA周排名（不传则不做排名过滤） |
| `keywords[].relevance` | ❌ | 用户标记: `""`/`"include"`/`"exclude"`/`"unsure"` |
| `aba_rank_threshold` | ❌ | ABA门槛（默认不过滤） |
| `max_core_keywords` | ❌ | 核心词数量（默认5） |

### 输出格式

```json
{
  "summary": {
    "total_input": 34,
    "removed": 11,
    "surviving": 23,
    "core_keywords_selected": 5
  },
  "removed": [
    {"keyword": "plastic stakes", "reason": "relevance=exclude"},
    {"keyword": "steaks", "reason": "拼写错误"},
    {"keyword": "garden chairs", "reason": "品类不相关"},
    {"keyword": "rust proof heavy duty 6 inch...", "reason": "ABA 450,000 超门槛"}
  ],
  "core_keywords": [
    {"rank": 1, "keyword": "garden stakes", "aba_rank": 10500, "word_stem": "stake", "placement": "Title（前置）"},
    {"rank": 2, "keyword": "ground stakes", "aba_rank": 22000, "word_stem": "ground+stake", "placement": "Title"},
    {"rank": 3, "keyword": "landscape staples", "aba_rank": 28500, "word_stem": "landscape+staple", "placement": "Title"},
    {"rank": 4, "keyword": "weed barrier staples", "aba_rank": 42000, "word_stem": "weed+barrier+staple", "placement": "Bullet Points"},
    {"rank": 5, "keyword": "galvanized steel staples", "aba_rank": 72000, "word_stem": "galvanized+steel+staple", "placement": "Bullet Points"}
  ],
  "classification": {
    "staple_root_group": [{"keyword": "landscape staples", "aba_rank": 28500}, ...],
    "stake_root_group": [{"keyword": "garden stakes", "aba_rank": 10500}, ...],
    "pin_root_group": [...],
    "usage_scenario_group": [...]
  },
  "placement_strategy": {
    "title": {"recommended_format": "AAGUT...", "core_keywords_placed": [...], "note": "..."},
    "bullet_points": {"keywords_to_integrate": [...], "note": "..."},
    "backend_search_terms": {"keywords_fill": [...], "note": "..."},
    "description_a_plus": {"note": "..."}
  }
}
```

### 测试验证

- 输入: 34条原始关键词（含拼写错误/不相关词/用户排除/ABA超门槛）
- 输出: 23条存活 + 5个核心词，词根互不重复 ✓
- 删除原因逐条标注 ✓
- 埋词策略包含标题格式示例 ✓

---

## 五、Skill 3: rufus-analysis（Rufus模拟分析）

### 用途

模拟Rufus AI购物助手问答，输出卖点排名（中英文）、消费者真实疑问、被忽略细分场景、1号/2号比较优势。

### 输入格式

```json
{
  "product_name": "Galvanized Steel Ground Stakes 6 Inch",
  "brand": "AAGUT",
  "category": "Landscape Staples / Garden Stakes",
  "market": "US",
  "product_params": {
    "material": "11-Gauge Galvanized Steel",
    "dimensions": "6 inch length",
    "features": ["Sharp tapered tips", "Round top design", "Rust-resistant coating"],
    "pack_size": "50 pack / 100 pack"
  },
  "selling_points": [
    "Heavy duty 11-gauge steel won't bend",
    "Galvanized coating prevents rust",
    "Round top won't pinch hoses"
  ],
  "competitor_weaknesses": [
    "Competitor 14-gauge bend easily",
    "Competitor electroplated rust in 1 month",
    "Flat top pinches hoses"
  ],
  "reviews_summary": {
    "top_positive": ["sturdy", "strong", "easy to use"],
    "top_negative": ["bend on rocks", "rust over time"],
    "common_scenes": ["weed barrier", "drip irrigation", "Christmas", "chicken coop"]
  },
  "manual_rufus_questions": [
    "Can these be used for chicken coop?",
    "How long do they last outdoors?"
  ]
}
```

### 输出格式

```json
{
  "rufus_qa_simulation": [
    {
      "question": "Will these bend when hammered into rocky ground?",
      "question_cn": "打入岩石地面时会弯曲吗？",
      "answer": "The 11-gauge heavy-duty construction...",
      "answer_cn": "11号加粗钢材专为抵抗冲击弯曲而设计...",
      "insight_type": "comparison",
      "source": "ai_simulated"
    }
  ],
  "feature_ranking": [
    {"rank": 1, "feature_en": "Won't Bend on Impact", "feature_cn": "锤击不打弯", "reason_en": "...", "reason_cn": "..."},
    {"rank": 2, "feature_en": "Rust-Proof Hot-Dip Galvanized", "feature_cn": "防锈抗蚀", "reason_en": "...", "reason_cn": "..."},
    {"rank": 3, "feature_en": "Sharp Tapered Tips", "feature_cn": "锋利锥形尖头", ...},
    {"rank": 4, "feature_en": "Round Top Won't Pinch Hoses", "feature_cn": "圆顶不挤压滴灌管", ...},
    {"rank": 5, "feature_en": "Multi-Use Versatility", "feature_cn": "多场景通用", ...},
    {"rank": 6, "feature_en": "Multiple Pack Sizes", "feature_cn": "多规格包装", ...}
  ],
  "consumer_questions": [
    {"question": "Will these bend if I hit a rock?", "frequency": "high", "answered_in_listing": true, "suggested_answer": "..."}
  ],
  "overlooked_scenes": [
    {"scene": "植物低压训练(LST)", "frequency": "low but high intent", "evidence": "2 users mentioned", "suggested_keywords": ["plant training stakes", "LST staples"]}
  ],
  "sentiment_summary": {
    "praise_points": ["坚固耐用(20+次)", "多功能性(8+场景)", "性价比高"],
    "criticism_points": ["遇硬土弯曲", "长期生锈", "长度选择单一"]
  },
  "competitive_advantage_1": {
    "title_en": "【BEND-PROOF】11-Gauge Steel Won't Deform on Impact",
    "title_cn": "【锤击不打弯】11号加粗钢材",
    "bullet_en": "【BEND-PROOF CONSTRUCTION】...",
    "bullet_cn": "【锤击不打弯】采用11号加粗镀锌钢..."
  },
  "competitive_advantage_2": {
    "title_en": "【RUSTPROOF】Hot-Dip Galvanized...",
    "title_cn": "【防锈抗蚀】热镀锌工艺...",
    "bullet_en": "【RUSTPROOF FINISH】...",
    "bullet_cn": "【防锈抗蚀】升级热浸镀锌工艺..."
  }
}
```

### 关键说明

- `manual_rufus_questions` 中的问题会被集成到 `rufus_qa_simulation` 中，`source` 标记为 `manual_input`
- 输出中的 `competitive_advantage_1` 直接对应 Listing 的 **卖点1**
- `competitive_advantage_2` 对应 **卖点2**

---

## 六、Skill 4: listing-generator（Listing生成）

### 用途

综合前三个模块的输出，按亚马逊A9/Cosmo/Rufus规范生成完整的Listing文案（标题/五点/描述/ST/A+图片需求）。

### 输入格式

```json
{
  "product_info": {
    "product_name": "...",
    "brand": "AAGUT",
    "category": "Landscape Staples",
    "market": "US",
    "product_params": {
      "material": "11-Gauge Galvanized Steel",
      "dimensions": "6 inch length",
      "features": ["Sharp tapered tips", "Round top design"],
      "pack_sizes": "50 pack / 100 pack / 250 pack"
    }
  },
  "keywords_result": {
    "core_keywords": [...],      // keyword-filtering 的输出
    "classification": {...},
    "placement_strategy": {...}
  },
  "review_analysis": {
    "positive_top5": [...],      // review-analysis 的输出
    "negative_top5": [...],
    "user_personas": [...],
    "usage_scenes": [...],
    "battle_card": {...}
  },
  "rufus_analysis": {
    "feature_ranking": [...],    // rufus-analysis 的输出
    "competitive_advantage_1": {...},
    "competitive_advantage_2": {...}
  }
}
```

### 输出格式

```json
{
  "listing": {
    "title": "AAGUT Landscape Staples Heavy Duty 6 Inch, Galvanized Steel Garden Stakes Ground Stakes Won't Bend, Round Top Ground Anchors for Weed Barrier Drip Irrigation Landscape Fabric",
    "bullet_points": [
      "【WON'T BEND ON IMPACT】Frustrated with landscape staples that buckle on the first strike? AAGUT ground stakes use thick 11-gauge galvanized steel — 30% thicker than standard 14-gauge. Drive through compacted clay and rocky soil without bending. Tested zero deformation where competitor stakes fail, providing reliable anchoring for weed barrier and landscape fabric season after season.",
      "【RUST-PROOF COATING】Say goodbye to rusty staples that disintegrate after one season. Our hot-dip galvanized coating creates a thick zinc barrier that outlasts cheap electroplated finishes by 10x. While electroplated stakes rust within weeks, AAGUT stakes remain corrosion-free through rain and sprinklers, ensuring long-term durability for garden and landscaping projects.",
      "【SHARP TAPERED TIPS】No more struggling with stubborn ground. Each stake features precision-sharpened tapered tips that slice through sod, mulch, and compacted soil with minimal effort. Easy to install by hand or with a rubber mallet, making quick work of securing landscape fabric, weed barrier, and garden netting.",
      "【ROUND TOP FOR HOSES】Unique round top design cradles drip irrigation tubing and soaker hoses without pinching or cutting. Unlike flat-top staples that crush water lines, the rounded head distributes pressure evenly to maintain full water flow. Perfect for securing irrigation systems in flower beds and garden rows.",
      "【MULTI-USE VERSATILITY】From securing holiday decorations to anchoring chicken coop fencing, these 6-inch galvanized steel stakes tackle over 7 applications. Available in 50, 100, and 250 pack sizes to match any project scale. Ideal for landscape fabric, weed barrier, drip irrigation, artificial grass, garden borders, outdoor decor, and fencing."
    ],
    "description": "Transform your outdoor space with AAGUT...",
    "backend_search_terms": "landscape fabric stakes garden staples metal ground anchors rust proof landscape pins 11 gauge staples for artificial grass chicken coop fencing soaker hose anchors heavy duty yard stakes landscape nail ground pegs",
    "aplus_content": {
      "image_briefs": [
        {"image": 1, "focus": "场景首图 - 固定景观织物", "text_overlay": "HEAVY DUTY LANDSCAPE STAPLES - 11-Gauge Galvanized Steel", "composition": "俯拍45度，前景地钉整齐固定黑色景观织物..."},
        {"image": 2, "focus": "核心卖点 - 11号加粗钢材锤击不打弯", "text_overlay": "WON'T BEND - 30% Thicker Than Standard 14-Gauge", "composition": "分屏对比：AAGUT笔直 vs 竞品弯曲..."},
        {"image": 3, "focus": "核心卖点 - 热浸镀锌防锈", "text_overlay": "RUST-PROOF - Hot-Dip Galvanized Outlasts 10x Longer", "composition": "微距对比：AAGUT无锈 vs 竞品满锈..."},
        {"image": 4, "focus": "锋利锥形尖头", "text_overlay": "SHARP TAPERED TIPS - Easy Insertion in Any Soil", "composition": "侧视角特写，地钉剖开土壤..."},
        {"image": 5, "focus": "圆顶保护滴灌管", "text_overlay": "ROUND TOP - Won't Pinch Drip Irrigation Tubing", "composition": "特写圆顶vs平顶对比..."},
        {"image": 6, "focus": "多场景应用墙", "text_overlay": "7+ APPLICATIONS", "composition": "四宫格排列多个场景..."},
        {"image": 7, "focus": "规格/包装展示", "text_overlay": "AVAILABLE IN 50/100/250 PACK", "composition": "三种包装并排展示..."}
      ]
    }
  }
}
```

### 生成规范（Prompt中已内置）

| 模块 | 规范来源 | 关键要求 |
|------|---------|---------|
| 标题 | listing页面打造标准.md | 品牌+核心词+差异化+特性+场景，前50字符含卖点 |
| 五点 | listing页面打造标准.md + 亚马逊Listing AI优化全流程.md | 【关键词】开头，痛→方案→技术→利益 |
| 描述 | 亚马逊Listing AI优化全流程.md | 故事化，场景按频率排列 |
| ST | listing页面打造标准.md | 20个词，空格分隔，不重复标题词 |
| A+ | 亚马逊Listing AI优化全流程.md | 7张图，图文对应卖点顺序 |
| 合规 | 通用红线 | ❌ emoji ❌ best/#1/guaranteed ❌ 竞品名 |

---

## 七、辅助脚本: fetch-reviews.py（领星评论拉取）

### 脚本位置

```
/home/leping/.hermes/skills/ecommerce/lingxing-api/scripts/fetch-reviews.py
```

### 调用方式

```python
import subprocess, json

def fetch_reviews(asin: str, start: str = "2020-01-01") -> list[dict]:
    script = "/home/leping/.hermes/skills/ecommerce/lingxing-api/scripts/fetch-reviews.py"
    output = f"/tmp/reviews_{asin}.json"
    
    subprocess.run([
        "python3", script,
        "--asin", asin,
        "--start", start,
        "--end", "2026-06-03",
        "--output", output
    ], check=True)
    
    with open(output) as f:
        return json.load(f)  # list[dict]
```

也支持命令行直接调用：
```bash
# 按ASIN拉取
python3 fetch-reviews.py --asin B07HLJVMM1 --start 2020-01-01 --end 2026-06-03

# 按店铺拉取
python3 fetch-reviews.py --sid 1072 --start 2025-01-01 --end 2026-06-03

# 多ASIN
python3 fetch-reviews.py --asin B07HLJVMM1,B077VPH29T --start 2025-01-01

# 导出为CSV
python3 fetch-reviews.py --asin B07HLJVMM1 --format csv --output reviews.csv
```

---

## 八、完整数据流（4模块编排顺序）

Cursor后端的核心编排函数 `services/listing.py` 应按以下顺序调用4个Skill：

```
用户操作:
  ① 上传关键词CSV (卖家精灵导出)
  ② 输入ASIN (拉取自家评论) / 上传竞品评论CSV
  ③ 填写产品信息 + 录入Rufus问题
  ④ 点击 [一键生成Listing]

后端编排逻辑:

def generate_full_listing(
    product_info, raw_keywords, own_reviews, competitor_reviews, manual_rufus_questions
):
    # 步骤1: 关键词筛选 (keyword-filtering)
    kw_result = call_skill("keyword-filtering", {
        "product_name": product_info["name"],
        "brand": product_info["brand"],
        "category": product_info["category"],
        "product_params": {...},
        "aba_rank_threshold": 400000,
        "max_core_keywords": 5,
        "keywords": raw_keywords    # 从CSV解析的列表
    })
    # ≈ 30-60秒

    # 步骤2: 评论分析 (review-analysis)
    all_reviews = own_reviews + (competitor_reviews or [])
    review_result = call_skill("review-analysis", all_reviews)
    # ≈ 40-60秒

    # 步骤3: Rufus分析 (rufus-analysis)
    rufus_input = {
        "product_name": product_info["name"],
        "brand": product_info["brand"],
        "category": product_info["category"],
        "product_params": product_info["params"],
        "selling_points": product_info["selling_points"],
        "competitor_weaknesses": product_info.get("competitor_weaknesses", []),
        "reviews_summary": {
            "top_positive": [w["word"] for w in review_result["positive_top5"]],
            "top_negative": [w["word"] for w in review_result["negative_top5"]],
            "common_scenes": [s["scene"] for s in review_result["usage_scenes"]]
        },
        "manual_rufus_questions": manual_rufus_questions or []
    }
    rufus_result = call_skill("rufus-analysis", rufus_input)
    # ≈ 60-90秒

    # 步骤4: 生成Listing (listing-generator)
    listing = call_skill("listing-generator", {
        "product_info": product_info,
        "keywords_result": kw_result,
        "review_analysis": review_result,
        "rufus_analysis": rufus_result
    })
    # ≈ 60-90秒

    # 保存到数据库
    save_listing_history(product_info, listing)

    return listing

# 总耗时: 约 3-5 分钟
```

---

## 九、注意事项

### 1. ES代码块标记

AI有时会在JSON外包裹 ````json ... ````，在Cursor后端需清理：

```python
import re
content = re.sub(r'^```(?:json)?\s*', '', content)
content = re.sub(r'\s*```$', '', content)
result = json.loads(content)
```

### 2. Token用量

| Skill | 输入Token | 输出Token | 建议最大评论数 |
|-------|:---------:|:---------:|:-------------:|
| review-analysis | ~5000 | ~2000 | 200条（约20-30KB） |
| keyword-filtering | ~3000 | ~1500 | 500个关键词 |
| rufus-analysis | ~4000 | ~3000 | N/A |
| listing-generator | ~5000 | ~2500 | N/A |

### 3. 超时设置

由于AI分析需要时间，建议API调用超时设为 **180-300秒**。

### 4. 前端可加进度反馈

由于总耗时3-5分钟，前端应展示进度：

```
正在生成Listing...
  ✅ 关键词筛选完成 (30个词 → 5个核心词)
  ✅ 评论分析完成 (60条评论分析完毕)
  ✅ Rufus分析完成 (15组问答生成)
  ⏳ 正在生成Listing文案...
```

### 5. 错误处理

Skill调用失败时，可降级使用默认模板（不依赖AI分析，仅用基础字段拼接），确保用户不会卡住：

```python
try:
    result = call_skill("listing-generator", data)
    return json.loads(result)
except Exception as e:
    logger.error(f"Listing生成失败: {e}")
    return fallback_generate(product_info, raw_keywords)
    # fallback 只做基础拼接，不调用AI
```

---

## 十、环境信息

```yaml
Hermes API地址: http://192.168.10.19:8642/v1/chat/completions
API Key: 4ca28c34c08dd5fc8daa610a6a52d8d782c3dd4783a8171cda8ac8f991cefc84
模型: hermes-agent (底层为 DeepSeek)

技能文件位置:
  /home/leping/.hermes/skills/ecommerce/review-analysis/SKILL.md
  /home/leping/.hermes/skills/ecommerce/keyword-filtering/SKILL.md
  /home/leping/.hermes/skills/ecommerce/rufus-analysis/SKILL.md
  /home/leping/.hermes/skills/ecommerce/listing-generator/SKILL.md
  /home/leping/.hermes/skills/ecommerce/lingxing-api/scripts/fetch-reviews.py
```

### 已有API封装（Cursor项目）

```python
# apps/api/app/integrations/hermes_agent.py
# 可直接使用:

call_hermes_agent(message: str) -> str
# 已配置好 url + api_key + 基础system prompt
```

---

> 本文档由 Hermes Agent 自动生成，2026-06-03
> 所有Skill均已通过实际数据测试验证
