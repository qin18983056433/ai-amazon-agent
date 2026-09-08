<template>
  <main class="visual-shell">
    <section class="visual-hero">
      <RouterLink to="/workspace" class="back-link">← 返回工作台</RouterLink>
      <p class="eyebrow">Visual Studio</p>
      <h1>视觉</h1>
      <p>统一进入图片和视频生成工作台。原有生成页面、历史记录与任务流程保持不变。</p>
    </section>
    <section class="visual-grid">
      <RouterLink to="/workspace/text-to-image" class="visual-card image-card"><span>01 · Image</span><h2>图片生成</h2><p>运营 AI 作图、参考图编辑、批量队列与个人图库。</p><strong>进入图片工作台 →</strong></RouterLink>
      <RouterLink to="/workspace/video-generation" class="visual-card video-card"><span>02 · Video</span><h2>视频生成</h2><p>ComfyUI 视频工作流与 MiniMax-H3 模型入口。</p><strong>进入视频工作台 →</strong></RouterLink>
    </section>
  </main>
</template>

<style scoped>
.visual-shell{min-height:calc(100vh - 84px);padding:36px 24px 64px;color:#f8fafc;background:radial-gradient(circle at 10% 0,rgba(236,72,153,.2),transparent 31%),radial-gradient(circle at 90% 12%,rgba(59,130,246,.2),transparent 32%),#070b18}.visual-hero,.visual-grid{width:min(1220px,100%);margin:auto}.back-link{color:#bfdbfe;text-decoration:none}.eyebrow{margin:34px 0 8px;color:#f9a8d4;font-size:12px;font-weight:900;letter-spacing:.16em;text-transform:uppercase}h1{margin:0 0 14px;font-size:clamp(48px,8vw,90px);letter-spacing:-.06em}.visual-hero>p:last-child{max-width:700px;color:#cbd5e1;line-height:1.8}.visual-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:18px;margin-top:30px}.visual-card{position:relative;display:grid;min-height:300px;align-content:end;overflow:hidden;border:1px solid rgba(148,163,184,.2);border-radius:28px;padding:28px;color:#fff;text-decoration:none;background:rgba(15,23,42,.78);transition:.22s ease}.visual-card::before{position:absolute;inset:0;content:"";opacity:.4;background:radial-gradient(circle at 80% 0,rgba(96,165,250,.6),transparent 40%)}.video-card::before{background:radial-gradient(circle at 80% 0,rgba(192,132,252,.6),transparent 40%)}.visual-card>*{position:relative}.visual-card:hover{transform:translateY(-5px);border-color:rgba(244,114,182,.55)}.visual-card span{color:#f9a8d4;font-size:12px;font-weight:900;letter-spacing:.12em}.visual-card h2{margin:10px 0 5px;font-size:clamp(28px,4vw,45px)}.visual-card p{color:#cbd5e1}.visual-card strong{color:#bfdbfe}@media(max-width:720px){.visual-shell{padding:28px 14px 48px}.visual-grid{grid-template-columns:1fr}.visual-card{min-height:230px}}
</style>
