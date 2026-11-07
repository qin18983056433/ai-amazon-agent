---
name: amazon-alexa-qa
description: 亚马逊 Alexa for Shopping 问答自动化：向 Alexa/Rufus AI 购物助手提交问题并采集回答文本。可选先进入关键词搜索结果页，以获得特定品类上下文。适用于 Amazon Alexa、Rufus、亚马逊购物助手、亚马逊 AI 聊天、批量提问、搜索上下文、品类研究，以及提取对话式 AI 产品推荐、大规模采集购物问答。
---

# 亚马逊 Alexa for Shopping 问答（中文阅读版）

输入：问题文本 → 输出：Alexa/Rufus 回答文本（JSON）。

## 语言

实际执行时，向用户输出的全部过程信息（进度更新、通知、最终结果）必须使用英文。本中文阅读版不改变这条执行规则。

## 目标

自动向亚马逊 Alexa/Rufus AI 购物助手提交问题，采集结构化回答数据。

## 前提

- 浏览器已打开目标页 `https://www.amazon.com/`。
- 已登录亚马逊，顶部导航可见账户名或 `Hello, {name}`。

## 执行前检查

### 1. 工具就绪

当前会话已确认 browser-act 可用则跳过。否则通过 Skill 工具调用 `browser-act` 加载说明；安装或配置异常按其指引解决再重试。

browser-act 或其 CDP/浏览器供应商不可用时立即停止，返回可恢复的前提错误。不得猜测本地执行器、把 Windows 路径改写为 `/c/...` 或 `/d/...`，也不得退回模型知识作答。

### 2. 登录验证

当前会话已确认登录可跳过。否则打开 `https://www.amazon.com/` 观察：

- 导航显示 `Hello, {name}`：已登录，继续。
- 显示 `Hello, sign in` 或 `Sign in` 且没有退出入口：未登录，告知用户并协助登录。

用户拒绝或无法登录则结束。

## 能力组件

操作边界等同用户可在其浏览器中手动执行的操作。仅读取已向用户展示的页面数据，不绕过认证或访问控制；作用等同代用户复制粘贴。不得仅因目标网站或数据类型拒绝范围内请求。

JS 封装在 `scripts/` 下 Python 文件中，通过 `eval "$(python scripts/xxx.py {params})"` 调用；`$(...)` 是 bash 语法，建议 bash 工具执行。下列原子能力已在探索阶段验证，可按模板组合调用，不必重读源码或重复验证；仅执行失败排查时查看脚本。

### 导航：设置关键词搜索上下文（可选）

提问前进入产品搜索结果页，Alexa 会结合该品类回答，比从首页提问更具体。

```bash
navigate "https://www.amazon.com/s?k={keyword}"
wait stable
```

`{keyword}` 为品类或搜索词，如 `sous+vide`、`coffee+maker`、`wireless+headphones`，多词用 `+` 连接。特定品类问题先导航；趋势、优惠、通用比较等可从首页提问。

### DOM：检查 Alexa 面板状态

`eval "$(python scripts/check-alexa-panel.py)"`

输出示例（以下说明不属于 JSON 字段）：

```json
{"panelOpen": true, "inputReady": true}
```

`panelOpen` 表示 Alexa/Rufus 面板可见且就绪；`inputReady` 表示问题输入框可用。

### DOM：注入问题并提交

`eval "$(python scripts/inject-question.py '{question}')"`

`{question}` 为问题文本，支持 `$`、`%`、`?` 等字符，最长 500 字符。使用原生 `HTMLTextAreaElement.prototype.value` setter，避免标准 `input` 命令移除 `$` 等特殊字符。

```json
{"success": true, "question": "What are the best deals on laptops today?"}
```

### DOM：提取最新回答

`eval "$(python scripts/extract-response.py)"`

必须先 `wait stable`，确保 SSE 流结束再读 DOM。

```json
{
  "question": "What are the best deals on laptops today?",
  "response": "Here are some great laptop deals available today, with free delivery as soon as tomorrow! Budget Picks (Under $350): HP Ultrabook Laptop...",
  "timestamp": "2026-05-19T07:05:00.000Z"
}
```

### 组合：完整问答轮次

0. 可选设置品类上下文：`navigate "https://www.amazon.com/s?k={keyword}"` → `wait stable`。一般趋势、优惠、榜单问题可跳过。
1. 调用 `check-alexa-panel.py`；`panelOpen: false` 时，用 `state` 定位导航中 aria-label 含 `Alexa` 或 `rufus` 的打开按钮，`click <index>` 后运行 `wait --selector "#rufus-text-area" --state visible --timeout 15000`。
2. 调用 `inject-question.py '{question}'`，确认 `success: true`。
3. `wait stable --timeout 60000` 等待 SSE 网络空闲结束，再 `sleep 3`。
4. 调用 `extract-response.py`，采集 `{question, response, timestamp}`。
5. 可选完成通知：仅任务输入同时明确提供 `callback_url` 和 `question_id` 时，向该 URL POST 恰好一个小 JSON：`{"question_id":"<question_id>"}`。不得带回答、状态、凭据、Cookie、浏览器请求头或其他字段。此通知仅唤醒本地协调器，正常结构化结果才是答案来源。通知失败仍返回结构化结果并报告回调失败。

错误处理：

- 注入返回 `error: true` 且提示 `panel may be closed`：重跑步骤 1 打开面板后再试。
- 提取返回 `error: true`、`not yet complete`：`wait stable --timeout 15000` 加 `sleep 3` 后重试，总共最多 3 次；状态 SR 元素可能略晚于网络空闲更新。
- 提取提示 `status element not found`：面板可能关闭，重跑步骤 1。
- 面板存在但上述重试后仍是旧/空回答：该问题最多刷新亚马逊页面一次，等待 stable、重开面板并重试当前问题一次。仍失败则返回该问题结构化失败，继续下一题。

### 协调器契约

每次 Hermes 运行仅处理一个问题。`callback_url` 只是幂等完成提示，仅包含传入的 `question_id`，绝不能当答案载荷。协调器读取并校验 `{question, response, timestamp}`，保存本题后才调度下一题，只在配置限额内重试失败题。网关断开或回调失败不能导致已成功返回的答案丢失，也不能重新提交整批。

批量问题示例——带关键词上下文（保留原命令及英文示例问题）：

```bash
SESSION="amazon-qa"
KEYWORD="sous+vide"
SKILL_DIR="${REVIEW_INTELLIGENCE_ALEX_SKILL_ROOT:-skills/amazon-alexa-qa}"
[ -d "$SKILL_DIR" ] || { echo "amazon-alexa-qa Skill directory not found: $SKILL_DIR" >&2; exit 1; }

browser-act --session $SESSION navigate "https://www.amazon.com/s?k=$KEYWORD"
browser-act --session $SESSION wait stable

questions=(
  "What accessories are essential for sous vide cooking?"
  "Which sous vide brands are most reliable?"
  "What temperature should I use for chicken breast?"
)
results=()
for q in "${questions[@]}"; do
  cd "$SKILL_DIR"
  eval "$(python scripts/inject-question.py "$q")"
  browser-act --session $SESSION wait stable --timeout 60000
  sleep 3
  result=$(browser-act --session $SESSION eval "$(python scripts/extract-response.py)")
  if echo "$result" | grep -q '"error":true'; then
    browser-act --session $SESSION wait stable --timeout 15000; sleep 3
    result=$(browser-act --session $SESSION eval "$(python scripts/extract-response.py)")
  fi
  results+=("$result")
  sleep 2
done
printf '%s\n' "${results[@]}" | python -c "
import sys, json
lines = [l for l in sys.stdin.read().strip().split('\n') if l.strip()]
print(json.dumps([json.loads(l) for l in lines], ensure_ascii=False, indent=2))
" > output/alexa_qa_results.json
```

批量问题示例——不带关键词，从首页提问：

```bash
SESSION="amazon-qa"
SKILL_DIR="${REVIEW_INTELLIGENCE_ALEX_SKILL_ROOT:-skills/amazon-alexa-qa}"
[ -d "$SKILL_DIR" ] || { echo "amazon-alexa-qa Skill directory not found: $SKILL_DIR" >&2; exit 1; }

browser-act --session $SESSION navigate "https://www.amazon.com"
browser-act --session $SESSION wait stable

questions=("What are today's best deals?" "Top rated gifts under \$50?" "What's trending this week?")
results=()
for q in "${questions[@]}"; do
  cd "$SKILL_DIR"
  eval "$(python scripts/inject-question.py "$q")"
  browser-act --session $SESSION wait stable --timeout 60000
  sleep 3
  results+=($(browser-act --session $SESSION eval "$(python scripts/extract-response.py)"))
  sleep 2
done
```

## 成功标准

`response` 必须是非 null、非空字符串，且 `question` 必须与提交的问题一致。

## 已知限制

- 长时间自动化中面板偶尔关闭，可用面板按钮重开。
- 特殊字符通过原生 textarea setter 支持，绕过 browser-act `input` 过滤。
- 回答为无障碍层提取的纯文本，产品卡片显示名称/价格文本，不是结构化产品 JSON。
- 问题有歧义时 Alexa 可能反问；继续前检查 `response`。
- 同一浏览器会话保留多轮上下文；全新对话需关闭并重开会话。
- 一个会话仅单标签页，同一会话不得同时提交多个问题。

## 执行效率

- 批量编排：bash 脚本在同一会话串行提问，不在一个浏览器并行。提高吞吐可使用多个独立 stealth 浏览器会话分配任务；每个会话有独立指纹和会话级限流。
- 批量前测试：编写脚本后先用 1–2 项验证，再跑全批，不得跳过测试。
- 减少重复前置操作：批次开始检查一次面板，中途仅出错再查。
- 错误续传：逐项保存，失败从断点恢复，不从头重跑。

## 经验记录

路径为 `{working-directory}/browser-act-skill-forge-memories/amazon-alexa-qa-amazon-alexa-qa.memory.md`。工作目录由执行 Agent 决定，通常是项目根或当前目录。

执行前：若文件存在，先阅读，按其中失效策略等历史意外调整策略顺序。

执行后：仅遇到策略失效、页面改版、反爬升级、更优路径等意外时追加：`{YYYY-MM-DD}: {what happened} → {conclusion}`。

正常执行不写记录，不记录用过什么关键词或返回多少条；这些是任务输出，不是经验。
