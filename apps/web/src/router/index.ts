import { createRouter, createWebHistory } from 'vue-router'
import AgentView from '../views/AgentView.vue'
import HomeView from '../views/HomeView.vue'
import ListingView from '../views/ListingView.vue'
import ListingHistoryView from '../views/ListingHistoryView.vue'
import LoginView from '../views/LoginView.vue'
import WorkspaceView from '../views/WorkspaceView.vue'
import DailyReportView from '../views/DailyReportView.vue'
import ReviewInsightsHomeView from '../views/ReviewInsightsHomeView.vue'
import ReviewInsightsOperationsView from '../views/ReviewInsightsOperationsView.vue'
import ReviewInsightsHistoryView from '../views/ReviewInsightsHistoryView.vue'
import TextToImageView from '../views/TextToImageView.vue'
import TextToImageGalleryView from '../views/TextToImageGalleryView.vue'
import AdminHistoryView from '../views/AdminHistoryView.vue'
import AdminUserHistoryView from '../views/AdminUserHistoryView.vue'
import AdminUsersView from '../views/AdminUsersView.vue'
import AdOptimizerView from '../views/AdOptimizerView.vue'
import VideoGenerationView from '../views/VideoGenerationView.vue'
import AccountSettingsView from '../views/AccountSettingsView.vue'
import VisualWorkspaceView from '../views/VisualWorkspaceView.vue'
import { fetchMe, hasToken } from '../api/auth'

const router = createRouter({
  history: createWebHistory(import.meta.env.BASE_URL),
  routes: [
    { path: '/', name: 'home', component: HomeView },
    { path: '/login', name: 'login', component: LoginView },
    { path: '/workspace', name: 'workspace', component: WorkspaceView, meta: { requiresAuth: true } },
    { path: '/workspace/account', name: 'workspace-account', component: AccountSettingsView, meta: { requiresAuth: true } },
    { path: '/workspace/visual', name: 'workspace-visual', component: VisualWorkspaceView, meta: { requiresAuth: true, moduleKey: 'visual' } },
    { path: '/workspace/daily-report', name: 'workspace-daily-report', component: DailyReportView, meta: { requiresAuth: true, moduleKey: 'reports' } },
    { path: '/workspace/review-insights', name: 'workspace-review-insights', component: ReviewInsightsHomeView, meta: { requiresAuth: true, moduleKey: 'review_demand' } },
    { path: '/workspace/review-insights/operations', name: 'workspace-review-insights-operations', component: ReviewInsightsOperationsView, meta: { requiresAuth: true, moduleKey: 'review_demand' } },
    { path: '/workspace/review-insights/history', name: 'workspace-review-insights-history', component: ReviewInsightsHistoryView, meta: { requiresAuth: true, moduleKey: 'review_demand' } },
    { path: '/workspace/text-to-image', name: 'workspace-text-to-image', component: TextToImageView, meta: { requiresAuth: true, moduleKey: 'visual' } },
    { path: '/workspace/text-to-image/gallery', name: 'workspace-text-to-image-gallery', component: TextToImageGalleryView, meta: { requiresAuth: true, moduleKey: 'visual' } },
    { path: '/workspace/admin-history', name: 'workspace-admin-history', component: AdminHistoryView, meta: { requiresAuth: true, adminOnly: true } },
    { path: '/workspace/admin-history/folder/:folderId', name: 'workspace-admin-history-folder', component: AdminUserHistoryView, props: true, meta: { requiresAuth: true, adminOnly: true } },
    { path: '/workspace/admin-history/:username', name: 'workspace-admin-history-user', component: AdminUserHistoryView, props: true, meta: { requiresAuth: true, adminOnly: true } },
    { path: '/workspace/admin-users', name: 'workspace-admin-users', component: AdminUsersView, meta: { requiresAuth: true, adminOnly: true } },
    { path: '/workspace/admin-analytics', name: 'workspace-admin-analytics', component: () => import('../views/AdminAnalyticsView.vue'), meta: { requiresAuth: true, adminOnly: true } },
    { path: '/workspace/admin-skills', name: 'workspace-admin-skills', component: () => import('../views/AdminSkillsView.vue'), meta: { requiresAuth: true, adminOnly: true } },
    { path: '/workspace/admin-skills/:skillName', name: 'workspace-admin-skill-detail', component: () => import('../views/AdminSkillsView.vue'), meta: { requiresAuth: true, adminOnly: true } },
    { path: '/workspace/video-generation', name: 'workspace-video-generation', component: VideoGenerationView, meta: { requiresAuth: true, moduleKey: 'visual' } },
    { path: '/workspace/video-generation/minimax-h3', name: 'workspace-video-generation-minimax-h3', component: () => import('../views/MiniMaxH3VideoView.vue'), meta: { requiresAuth: true, moduleKey: 'visual' } },
    { path: '/workspace/ad-optimizer', name: 'workspace-ad-optimizer', component: AdOptimizerView, meta: { requiresAuth: true, moduleKey: 'advertising' } },
    { path: '/workspace/market-research', name: 'workspace-market-research', component: () => import('../views/MarketResearchView.vue'), meta: { requiresAuth: true, moduleKey: 'market_competitor' } },
    { path: '/workspace/market-research/operations', name: 'workspace-market-research-operations', component: () => import('../views/MarketOperationsResearchView.vue'), meta: { requiresAuth: true, moduleKey: 'market_competitor' } },
    { path: '/workspace/market-research/product-selection', name: 'workspace-market-research-product-selection', component: () => import('../views/MarketProductSelectionView.vue'), meta: { requiresAuth: true, moduleKey: 'market_competitor' } },
    { path: '/workspace/financial-analysis', name: 'workspace-financial-analysis', component: () => import('../views/FinancialAnalysisView.vue'), meta: { requiresAuth: true, moduleKey: 'reports' } },
    { path: '/agent', name: 'agent', component: AgentView, meta: { requiresAuth: true } },
    { path: '/listing', name: 'listing', component: ListingView, meta: { requiresAuth: true, moduleKey: 'listing_draft' } },
    { path: '/listing/history', name: 'listing-history', component: ListingHistoryView, meta: { requiresAuth: true, moduleKey: 'listing_draft' } },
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
