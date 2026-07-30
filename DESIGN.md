# DESIGN.md

> 让亚马逊运营像进入一座深色 AI 指挥舱：数据、任务与智能体在同一个高效界面中聚合。

## 1. Visual Theme & Atmosphere

**Style**: Dark Commerce AI Command Center  
**Keywords**: 深色科技、运营指挥舱、Bento 阵列、蓝紫渐变、轻玻璃质感、数据流、专业克制  
**Tone**: 专业、可信、高效、现代 — NOT 花哨、低幼、过度赛博  
**Feel**: 像夜间的电商运营中控台，核心任务被光束清晰标记。

**Interaction Tier**: L2 流畅交互  
**Dependencies**: CSS only + Vue lifecycle + IntersectionObserver

## 2. Color Palette & Roles

```css
:root {
  --bg: #070b18;
  --surface: rgba(15, 23, 42, 0.78);
  --surface-alt: rgba(30, 41, 59, 0.72);
  --surface-hover: rgba(37, 99, 235, 0.14);
  --border: rgba(148, 163, 184, 0.18);
  --border-hover: rgba(96, 165, 250, 0.55);
  --text: #f8fafc;
  --text-secondary: #cbd5e1;
  --text-tertiary: #94a3b8;
  --accent: #60a5fa;
  --accent-hover: #93c5fd;
  --accent-2: #a78bfa;
  --success: #34d399;
  --error: #f87171;
  --warning: #fbbf24;
  --bg-rgb: 7, 11, 24;
  --accent-rgb: 96, 165, 250;
}
```

**Color Rules:**
- 所有颜色通过 CSS 变量或局部语义变量引用，组件内不新增随机色。
- 主 CTA 使用蓝色，AI/智能体提示可叠加紫色。
- 大面积背景保持低亮度，信息卡片用边框和柔光分层。

## 3. Typography Rules

**Font Stack:**
```css
@import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800&family=Noto+Sans+SC:wght@400;500;700;800&display=swap');
```

| Role | Font | Size | Weight | Line Height | Letter Spacing |
|------|------|------|--------|-------------|----------------|
| Hero H1 | Noto Sans SC, Inter | clamp(2.6rem, 6vw, 5.4rem) | 800 | 1.05 | -0.04em |
| Section H2 | Noto Sans SC, Inter | clamp(1.8rem, 3vw, 3rem) | 800 | 1.15 | -0.03em |
| H3 | Noto Sans SC, Inter | 1.1rem | 700 | 1.35 | -0.01em |
| Body | Noto Sans SC, Inter | 1rem | 400 | 1.75 | 0.02em |
| Label | Inter, Noto Sans SC | 0.78rem | 700 | 1.2 | 0.12em |
| Mono/Code | ui-monospace, SFMono-Regular | 0.88rem | 500 | 1.5 | — |

**Typography Rules:**
- 中文内容优先 `Noto Sans SC`，正文字号不低于 15px。
- 标题可使用渐变文字，但仅用于关键词，不整段滥用。
- **NEVER use**: Comic Sans, Papyrus, 随机手写字体。

**Text Decoration:**
- Hero h1: 关键词允许蓝紫渐变。
- Section h2: 不使用重投影，仅用细微渐变或普通白色。

## 4. Component Stylings

### Buttons
```css
.btn {
  min-height: 44px;
  border: 1px solid var(--border);
  border-radius: 999px;
  padding: 0.78rem 1.1rem;
  color: var(--text);
  background: var(--surface);
  transition: transform .22s ease, border-color .22s ease, background .22s ease, box-shadow .22s ease;
}
.btn:hover { transform: translateY(-2px); border-color: var(--border-hover); background: var(--surface-hover); }
.btn:active { transform: translateY(0); }
.btn:focus-visible { outline: 2px solid var(--accent); outline-offset: 3px; }
.btn:disabled { opacity: .55; cursor: not-allowed; transform: none; }
.btn-primary { background: linear-gradient(135deg, var(--accent), var(--accent-2)); border-color: transparent; box-shadow: 0 18px 45px rgba(var(--accent-rgb), .25); }
```

### Cards
```css
.card {
  border: 1px solid var(--border);
  border-radius: 24px;
  background: linear-gradient(180deg, rgba(15,23,42,.88), rgba(15,23,42,.62));
  box-shadow: 0 24px 80px rgba(0,0,0,.28);
  transition: transform .25s ease, border-color .25s ease, background .25s ease;
}
.card:hover { transform: translateY(-4px); border-color: var(--border-hover); background: var(--surface-hover); }
.card:focus-within { outline: 2px solid var(--accent); outline-offset: 3px; }
```

### Navigation
```css
.nav { position: sticky; top: 0; z-index: 20; backdrop-filter: blur(14px); border-bottom: 1px solid var(--border); }
.nav.scrolled { background: rgba(var(--bg-rgb), .82); }
```

### Links
```css
a { color: inherit; text-decoration: none; }
a:hover { color: var(--accent-hover); }
a:focus-visible { outline: 2px solid var(--accent); outline-offset: 3px; }
```

### Tags / Badges
```css
.badge { border: 1px solid var(--border); border-radius: 999px; padding: .35rem .65rem; color: var(--accent-hover); background: rgba(var(--accent-rgb), .1); }
```

## 5. Layout Principles

**Container:**
- Max width: 1180px
- Padding: 24px desktop, 16px mobile
- Narrow variant: 760px

**Spacing Scale:**
- Section padding: 72px desktop / 44px mobile
- Component gap: 16px-24px
- Card internal padding: 24px-32px

**Grid:**
```css
.bento-grid { display: grid; grid-template-columns: repeat(12, minmax(0, 1fr)); gap: 16px; }
.bento-card { grid-column: span 4; }
.bento-card.wide { grid-column: span 6; }
@media (max-width: 860px) { .bento-card, .bento-card.wide { grid-column: 1 / -1; } }
```

## 6. Depth & Elevation

| Level | Treatment | Use |
|-------|-----------|-----|
| Flat | 无阴影，仅低对比边框 | 文本区域 |
| Subtle | 0 12px 35px rgba(0,0,0,.18) | 普通卡片 |
| Elevated | 0 24px 80px rgba(0,0,0,.28) | Hero 面板、重点模块 |
| Glow | 0 0 60px rgba(96,165,250,.18) | CTA、关键数据 |

## 7. Animation & Interaction

**Motion Philosophy**: 只用 opacity、transform、渐变位置和 CSS 变量制造流畅科技感。  
**Tier**: L2

### Dependencies
```html
<!-- No external runtime dependency. -->
```

### Entrance Animation
```css
.reveal { opacity: 0; transform: translateY(24px); transition: opacity .7s cubic-bezier(.16,1,.3,1), transform .7s cubic-bezier(.16,1,.3,1); }
.reveal.in-view { opacity: 1; transform: translateY(0); }
```

### Scroll Behavior
```js
const observer = new IntersectionObserver((entries) => {
  entries.forEach((entry) => {
    if (entry.isIntersecting) entry.target.classList.add('in-view')
  })
}, { threshold: 0.12 })
```

### Hover & Focus States
```css
.spotlight-card::before { background: radial-gradient(circle at var(--mx,50%) var(--my,50%), rgba(96,165,250,.18), transparent 36%); }
```

### Special Effects
- Hero 背景使用轻量 radial-gradient + grid overlay。
- 卡片使用 pointermove 更新 `--mx` / `--my` 聚光灯。
- 首屏标题使用 CSS clip/fade 入场。

### Reduced Motion
```css
@media (prefers-reduced-motion: reduce) {
  *, *::before, *::after { animation-duration: .01ms !important; transition-duration: .01ms !important; scroll-behavior: auto !important; }
  .reveal { opacity: 1; transform: none; }
}
```

## 8. Do's and Don'ts

### Do
- 使用 Bento 卡片承载业务模块。
- 保留清晰的登录状态和主任务入口。
- 关键 CTA 必须在首屏可见。
- 移动端优先保证表单和按钮触摸尺寸。
- 运营数据、AI 能力、Teable 流程要用简短标签表达。

### Don't
- ❌ 不要使用高饱和大面积纯紫或纯蓝背景。
- ❌ 不要在移动元素上使用大 blur 滤镜。
- ❌ 不要默认引入重型 3D/WebGL。
- ❌ 不要把所有文案都做渐变。
- ❌ 不要使用 emoji 作为核心图标。
- ❌ 不要破坏登录/退出逻辑。
- ❌ 不要让首页只剩视觉没有业务入口。
- ❌ 不要使用低对比灰字导致中文难读。

## 9. Responsive Behavior

**Breakpoints:**
| Name | Width | Key Changes |
|------|-------|-------------|
| Desktop | > 1024px | 12 列 Bento、左右 Hero |
| Tablet | 721px-1024px | 2 列卡片、Hero 上下结构 |
| Mobile | < 720px | 单列、按钮全宽、隐藏装饰过强元素 |

**Touch Targets:** minimum 44px  
**Collapsing Strategy:** Hero CTA 堆叠，Bento 卡片单列，指标卡两列或单列。

```css
@media (max-width: 720px) {
  .container { padding: 16px; }
  .hero { grid-template-columns: 1fr; }
  .actions { flex-direction: column; }
  .actions .btn { width: 100%; justify-content: center; }
}
```
