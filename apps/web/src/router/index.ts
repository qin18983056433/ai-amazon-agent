import { createRouter, createWebHistory } from 'vue-router'
import AgentView from '../views/AgentView.vue'
import HomeView from '../views/HomeView.vue'
import ListingView from '../views/ListingView.vue'
import ListingHistoryView from '../views/ListingHistoryView.vue'
import LoginView from '../views/LoginView.vue'
import WorkspaceView from '../views/WorkspaceView.vue'
import DailyReportView from '../views/DailyReportView.vue'
import ReviewInsightsView from '../views/ReviewInsightsView.vue'
import TextToImageView from '../views/TextToImageView.vue'
import TextToImageGalleryView from '../views/TextToImageGalleryView.vue'
import AdminHistoryView from '../views/AdminHistoryView.vue'
import AdminUserHistoryView from '../views/AdminUserHistoryView.vue'
import AdminUsersView from '../views/AdminUsersView.vue'
import AdOptimizerView from '../views/AdOptimizerView.vue'
import VideoGenerationView from '../views/VideoGenerationView.vue'

const router = createRouter({
  history: createWebHistory(import.meta.env.BASE_URL),
  routes: [
    { path: '/', name: 'home', component: HomeView },
    { path: '/login', name: 'login', component: LoginView },
    { path: '/workspace', name: 'workspace', component: WorkspaceView },
    { path: '/workspace/daily-report', name: 'workspace-daily-report', component: DailyReportView },
    { path: '/workspace/review-insights', name: 'workspace-review-insights', component: ReviewInsightsView },
    { path: '/workspace/text-to-image', name: 'workspace-text-to-image', component: TextToImageView },
    { path: '/workspace/text-to-image/gallery', name: 'workspace-text-to-image-gallery', component: TextToImageGalleryView },
    { path: '/workspace/admin-history', name: 'workspace-admin-history', component: AdminHistoryView },
    { path: '/workspace/admin-history/folder/:folderId', name: 'workspace-admin-history-folder', component: AdminUserHistoryView, props: true },
    { path: '/workspace/admin-history/:username', name: 'workspace-admin-history-user', component: AdminUserHistoryView, props: true },
    { path: '/workspace/admin-users', name: 'workspace-admin-users', component: AdminUsersView },
    { path: '/workspace/admin-analytics', name: 'workspace-admin-analytics', component: () => import('../views/AdminAnalyticsView.vue') },
    { path: '/workspace/admin-skills', name: 'workspace-admin-skills', component: () => import('../views/AdminSkillsView.vue') },
    { path: '/workspace/admin-skills/:skillName', name: 'workspace-admin-skill-detail', component: () => import('../views/AdminSkillsView.vue') },
    { path: '/workspace/video-generation', name: 'workspace-video-generation', component: VideoGenerationView },
    { path: '/workspace/video-generation/minimax-h3', name: 'workspace-video-generation-minimax-h3', component: () => import('../views/MiniMaxH3VideoView.vue') },
    { path: '/workspace/ad-optimizer', name: 'workspace-ad-optimizer', component: AdOptimizerView },
    { path: '/workspace/market-research', name: 'workspace-market-research', component: () => import('../views/MarketResearchView.vue') },
    { path: '/workspace/market-research/operations', name: 'workspace-market-research-operations', component: () => import('../views/MarketOperationsResearchView.vue') },
    { path: '/workspace/market-research/product-selection', name: 'workspace-market-research-product-selection', component: () => import('../views/MarketProductSelectionView.vue') },
    { path: '/workspace/financial-analysis', name: 'workspace-financial-analysis', component: () => import('../views/FinancialAnalysisView.vue') },
    { path: '/agent', name: 'agent', component: AgentView },
    { path: '/listing', name: 'listing', component: ListingView },
    { path: '/listing/history', name: 'listing-history', component: ListingHistoryView },
  ],
})

export default router
