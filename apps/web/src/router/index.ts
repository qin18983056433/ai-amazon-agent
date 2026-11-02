import { createRouter, createWebHistory } from 'vue-router'

import { fetchMe, hasToken } from '../api/auth'

const router = createRouter({
  history: createWebHistory(import.meta.env.BASE_URL),
  routes: [
    { path: '/workspace/admin-compute', name: 'workspace-admin-compute', component: () => import('../views/AdminComputeView.vue'), meta: { requiresAuth: true, adminOnly: true } },
    { path: '/', name: 'home', component: () => import('../views/HomeView.vue') },
    { path: '/login', name: 'login', component: () => import('../views/LoginView.vue') },
    { path: '/workspace', name: 'workspace', component: () => import('../views/WorkspaceView.vue'), meta: { requiresAuth: true } },
    { path: '/workspace/account', name: 'workspace-account', component: () => import('../views/AccountSettingsView.vue'), meta: { requiresAuth: true } },
    { path: '/workspace/visual', name: 'workspace-visual', component: () => import('../views/VisualWorkspaceView.vue'), meta: { requiresAuth: true, moduleKey: 'visual' } },
    { path: '/workspace/daily-report', name: 'workspace-daily-report', component: () => import('../views/DailyReportView.vue'), meta: { requiresAuth: true, moduleKey: 'reports' } },
    { path: '/workspace/review-insights', name: 'workspace-review-insights', component: () => import('../views/ReviewInsightsHomeView.vue'), meta: { requiresAuth: true, moduleKey: 'review_demand' } },
    { path: '/workspace/review-insights/operations', name: 'workspace-review-insights-operations', component: () => import('../views/ReviewInsightsOperationsView.vue'), meta: { requiresAuth: true, moduleKey: 'review_demand' } },
    { path: '/workspace/review-insights/history', name: 'workspace-review-insights-history', component: () => import('../views/ReviewInsightsHistoryView.vue'), meta: { requiresAuth: true, moduleKey: 'review_demand' } },
    { path: '/workspace/text-to-image', name: 'workspace-text-to-image', component: () => import('../views/TextToImageView.vue'), meta: { requiresAuth: true, moduleKey: 'visual' } },
    { path: '/workspace/text-to-image/gallery', name: 'workspace-text-to-image-gallery', component: () => import('../views/TextToImageGalleryView.vue'), meta: { requiresAuth: true, moduleKey: 'visual' } },
    { path: '/workspace/admin-history', name: 'workspace-admin-history', component: () => import('../views/AdminHistoryView.vue'), meta: { requiresAuth: true, adminOnly: true } },
    { path: '/workspace/admin-history/folder/:folderId', name: 'workspace-admin-history-folder', component: () => import('../views/AdminUserHistoryView.vue'), props: true, meta: { requiresAuth: true, adminOnly: true } },
    { path: '/workspace/admin-history/:username', name: 'workspace-admin-history-user', component: () => import('../views/AdminUserHistoryView.vue'), props: true, meta: { requiresAuth: true, adminOnly: true } },
    { path: '/workspace/admin-users', name: 'workspace-admin-users', component: () => import('../views/AdminUsersView.vue'), meta: { requiresAuth: true, adminOnly: true } },
    { path: '/workspace/admin-analytics', name: 'workspace-admin-analytics', component: () => import('../views/AdminAnalyticsView.vue'), meta: { requiresAuth: true, adminOnly: true } },
    { path: '/workspace/admin-skills', name: 'workspace-admin-skills', component: () => import('../views/AdminSkillsView.vue'), meta: { requiresAuth: true, adminOnly: true } },
    { path: '/workspace/admin-skills/:skillName', name: 'workspace-admin-skill-detail', component: () => import('../views/AdminSkillsView.vue'), meta: { requiresAuth: true, adminOnly: true } },
    { path: '/workspace/video-generation', name: 'workspace-video-generation', component: () => import('../views/VideoGenerationView.vue'), meta: { requiresAuth: true, moduleKey: 'visual' } },
    { path: '/workspace/video-generation/minimax-h3', name: 'workspace-video-generation-minimax-h3', component: () => import('../views/MiniMaxH3VideoView.vue'), meta: { requiresAuth: true, moduleKey: 'visual' } },
    { path: '/workspace/ad-optimizer', name: 'workspace-ad-optimizer', component: () => import('../views/AdOptimizerView.vue'), meta: { requiresAuth: true, moduleKey: 'advertising' } },
    { path: '/workspace/market-research', name: 'workspace-market-research', component: () => import('../views/MarketResearchView.vue'), meta: { requiresAuth: true, moduleKey: 'market_competitor' } },
    { path: '/workspace/market-research/operations', name: 'workspace-market-research-operations', component: () => import('../views/MarketOperationsResearchView.vue'), meta: { requiresAuth: true, moduleKey: 'market_competitor' } },
    { path: '/workspace/market-research/product-selection', name: 'workspace-market-research-product-selection', component: () => import('../views/MarketProductSelectionView.vue'), meta: { requiresAuth: true, moduleKey: 'market_competitor' } },
    { path: '/workspace/financial-analysis', name: 'workspace-financial-analysis', component: () => import('../views/FinancialAnalysisView.vue'), meta: { requiresAuth: true, moduleKey: 'reports' } },
    { path: '/agent', name: 'agent', component: () => import('../views/AgentView.vue'), meta: { requiresAuth: true } },
    { path: '/listing', name: 'listing', component: () => import('../views/ListingView.vue'), meta: { requiresAuth: true, moduleKey: 'listing_draft' } },
    { path: '/listing/history', name: 'listing-history', component: () => import('../views/ListingHistoryView.vue'), meta: { requiresAuth: true, moduleKey: 'listing_draft' } },
  ],
})

router.beforeEach(async (to) => {
  if (!to.meta.requiresAuth) return true
  if (!hasToken()) return { path: '/login', query: { redirect: to.fullPath } }
  try {
    const user = await fetchMe()
    if (to.meta.adminOnly && !user.is_superuser) return { path: '/workspace' }
    const moduleKey = typeof to.meta.moduleKey === 'string' ? to.meta.moduleKey : ''
    if (moduleKey && !user.is_superuser && user.module_permissions?.[moduleKey] === false) {
      return { path: '/workspace', query: { denied: moduleKey } }
    }
    return true
  } catch {
    return { path: '/login', query: { redirect: to.fullPath } }
  }
})

export default router
