<template>
    <div class="aside_box" :class="{ 'aside_box--collapsed': uiStore.sidebarCollapsed, 'aside_box--resizing': uiStore.sidebarResizing }">
        <!-- 展开时：Logo + 搜索/折叠按钮同行 -->
        <div class="logo_row" v-if="!uiStore.sidebarCollapsed">
            <div class="logo_box" @click="router.push('/platform/knowledge-bases')" style="cursor: pointer;">
                <!-- 项目名字标：文字而非图片，便于跟随主题色；class 不用 .logo，避免套用深色模式的反色滤镜 -->
                <span class="logo-wordmark" aria-label="Nexus">Nexus</span>
            </div>
            <div class="logo_actions">

                <t-tooltip placement="bottom">
                    <template #content>
                        <span class="cmdk-tip">
                            <span class="cmdk-tip-label">{{ t('menu.search') }}</span>
                            <span class="cmdk-tip-keys">{{ cmdModKeyLabel }}K</span>
                        </span>
                    </template>
                    <div class="header-icon-btn" @click="commandPaletteStore.openPalette('')"
                        :aria-label="t('menu.search')">
                        <img class="header-icon-img" :src="getImgSrc('search.svg')" alt="">
                    </div>
                </t-tooltip>
                <div class="sidebar-toggle" @click="uiStore.toggleSidebar" :title="t('menu.collapseSidebar')">
                    <svg viewBox="0 0 20 20" width="16" height="16" fill="none" xmlns="http://www.w3.org/2000/svg">
                        <rect x="1.5" y="1.5" width="17" height="17" rx="3" stroke="currentColor" stroke-width="1.5" />
                        <line x1="7.5" y1="1.5" x2="7.5" y2="18.5" stroke="currentColor" stroke-width="1.5" />
                        <line x1="4" y1="7.5" x2="4" y2="12.5" stroke="currentColor" stroke-width="1.5"
                            stroke-linecap="round" />
                    </svg>
                </div>
            </div>
        </div>
        <!-- 折叠时：展开按钮 -->
        <t-tooltip v-else :content="t('menu.expandSidebar')" placement="right">
            <div class="menu_item sidebar-toggle-item" @click="uiStore.toggleSidebar">
                <div class="menu_item-box">
                    <div class="menu_icon">
                        <svg class="icon icon--toggle" viewBox="0 0 20 20" width="16" height="16" fill="none"
                            xmlns="http://www.w3.org/2000/svg">
                            <rect x="1.5" y="1.5" width="17" height="17" rx="3" stroke="currentColor"
                                stroke-width="1.5" />
                            <line x1="7.5" y1="1.5" x2="7.5" y2="18.5" stroke="currentColor" stroke-width="1.5" />
                            <line x1="5" y1="10" x2="3" y2="8" stroke="currentColor" stroke-width="1.5"
                                stroke-linecap="round" />
                            <line x1="5" y1="10" x2="3" y2="12" stroke="currentColor" stroke-width="1.5"
                                stroke-linecap="round" />
                        </svg>
                    </div>
                </div>
            </div>
        </t-tooltip>

        <!-- 空间选择器：仅在用户可切换空间时显示 -->
        <TenantSelector v-if="canAccessAllTenants && !uiStore.sidebarCollapsed" />

        <!-- 侧栏边缘拖拽调宽，拖窄时自动收缩 -->
        <PanelResizeHandle edge="right" :label="t('knowledgeStages.resizeDrawer')"
            :value="uiStore.sidebarDisplayWidth" :min="SIDEBAR_COLLAPSED_WIDTH" :max="SIDEBAR_MAX_WIDTH"
            @start="startSidebarResize" @resize="resizeSidebar" @end="uiStore.sidebarResizing = false" />

        <!-- 上半部分：新对话吸顶 + 知识库/智能体/共享空间/历史会话随滚动一起滚走 -->
        <div class="menu_top" ref="scrollContainer" @scroll="handleScroll">
            <!-- 全局搜索入口：点击打开命令面板（⌘K）。展开态移至顶部 logo_row 的图标按钮；
                 折叠态在此处保留为图标项 + 深色 tooltip。 -->
            <div class="menu_box menu_box--cmdk" v-if="uiStore.sidebarCollapsed">
                <t-tooltip placement="right">
                    <template #content>
                        <span class="cmdk-tip">
                            <span class="cmdk-tip-label">{{ t('menu.search') }}</span>
                            <span class="cmdk-tip-keys">{{ cmdModKeyLabel }}K</span>
                        </span>
                    </template>
                    <div class="menu_item menu_item--cmdk" @click="commandPaletteStore.openPalette('')">
                        <div class="menu_item-box">
                            <div class="menu_icon">
                                <img class="icon" :src="getImgSrc('search.svg')" alt="">
                            </div>
                        </div>
                    </div>
                </t-tooltip>

            </div>
            <div class="menu_box" :class="{ 'menu_box--sticky': item.children && !uiStore.sidebarCollapsed }"
                v-for="(item, index) in topMenuItems" :key="index">
                <t-tooltip :content="item.title" placement="right" :disabled="!uiStore.sidebarCollapsed">
                    <div role="link" tabindex="0" :aria-label="item.title"
                        @click="handleMenuClick(item.path)" @keydown.enter.prevent="handleMenuClick(item.path)" @mouseenter="mouseenteMenu(item.path)"
                        @mouseleave="mouseleaveMenu(item.path)" :data-guide="`nav-${item.path}`"
                        :class="['menu_item', item.childrenPath && item.childrenPath == currentpath ? 'menu_item_c_active' : isMenuItemActive(item.path) ? 'menu_item_active' : '']">
                        <div class="menu_item-box">
                            <div class="menu_icon" :class="`menu_icon--${item.icon}`">
                                <!-- 绿色（激活态）图标文件内的颜色是写死的，<img> 无法跟随主题色，故用 mask 渲染 -->
                                <span v-if="isBrandIconName(getMenuIconName(item.icon))" class="icon icon--brand"
                                    aria-hidden="true"
                                    :style="{ '--icon-url': `url(&quot;${getImgSrc(getMenuIconName(item.icon))}&quot;)` }"></span>
                                <img v-else class="icon"
                                    :src="getImgSrc(getMenuIconName(item.icon))"
                                    alt="">
                            </div>
                            <template v-if="!uiStore.sidebarCollapsed">
                                <span class="menu_title" :title="item.title">{{ item.title }}</span>
                                <span v-if="item.path === 'organizations' && orgStore.totalPendingJoinRequestCount > 0"
                                    class="menu-pending-badge"
                                    :title="t('organization.settings.pendingJoinRequestsBadge')">{{
                                        orgStore.totalPendingJoinRequestCount }}</span>
                                <span v-if="item.path === 'toolbox' && toolboxPreview.length" class="menu-toolbox-stack"
                                    :title="toolboxPreview.map((tool) => t(tool.title)).join(' · ')">
                                    <span v-for="tool in toolboxPreview" :key="tool.key" class="menu-toolbox-stack__item">
                                        <t-icon :name="tool.icon" size="12px" />
                                    </span>
                                </span>
                            </template>
                        </div>
                    </div>
                </t-tooltip>
            </div>

            <!-- 历史会话：按来源筛选后统一按日期分组展示 -->
            <div class="submenu" v-if="!uiStore.sidebarCollapsed">
                <!-- Stable, always-mounted source filter & batch-manage trigger:
                     reserving its row here prevents top-right controls from jumping
                     when switching session type or entering batch mode. -->
                <div v-if="showSessionSourceFilter || showBatchManageTrigger" class="session-list-scope-header"
                    :class="{ 'session-list-scope-header--batch': batchMode }">
                    <SessionSourceFilter v-if="showSessionSourceFilter" inline :emphasized="sessionScopeFilterPinned"
                        :sources="sessionSourceOptions" :current="activeSessionBucketKey" @select="switchSessionBucket" />
                    <button v-if="showBatchManageTrigger" type="button" class="session-batch-trigger"
                        :class="{ 'is-active': batchMode }" data-testid="session-batch-toggle"
                        :aria-pressed="batchMode" @click="toggleBatchMode">
                        <t-icon :name="batchMode ? 'close' : 'check-rectangle'" size="13px" />
                        <span>{{ batchMode ? t('batchManage.done') : t('menu.batchManage') }}</span>
                    </button>
                </div>
                <template v-if="sessionListBooting && !hasAnySession">
                    <div v-for="n in 4" :key="'skel-' + n" class="submenu_item_p session-chat-row">
                        <div class="session-list-row session-list-row--flat">
                            <t-skeleton animation="gradient" class="session-list-row__body"
                                :row-col="[{ width: '100%', height: '14px' }]" />
                        </div>
                    </div>
                </template>

                <div v-else class="session-filtered-list">
                    <template
                        v-if="activeBucket?.loading && !activeBucket.loaded && filteredGroupedSessions.length === 0">
                        <div v-for="n in 4" :key="'bucket-skel-' + n" class="submenu_item_p session-chat-row">
                            <div class="session-list-row session-list-row--flat">
                                <t-skeleton animation="gradient" class="session-list-row__body"
                                    :row-col="[{ width: '100%', height: '14px' }]" />
                            </div>
                        </div>
                    </template>
                    <template v-else-if="activeBucket?.loaded && filteredGroupedSessions.length === 0">
                        <div class="submenu_empty">{{ t('menu.noSessions') }}</div>
                    </template>
                    <template v-else>
                        <template v-for="group in filteredGroupedSessions" :key="group.key">
                            <div v-if="group.label" class="timeline_header session-list-row session-list-row--flat">
                                <span class="session-list-row__body">
                                    <span class="timeline_header-label">{{ group.label }}</span>
                                </span>
                            </div>
                            <div v-for="subitem in group.items" :key="subitem.id"
                                class="submenu_item_p session-chat-row" :data-session-id="subitem.id" :class="{
                                    'session-chat-row--active': !batchMode && subitem.path === currentSecondpath,
                                    'session-chat-row--selected': batchMode && selectedSessionIds.includes(subitem.id),
                                    'session-chat-row--revealed': revealedSessionId === subitem.id,
                                }">
                                <div class="session-list-row session-list-row--flat">
                                    <div class="session-list-row__body">
                                        <SessionSidebarRow :item="subitem" :batch-mode="batchMode"
                                            :batch-selectable="canBatchSelectSession(subitem)"
                                            :running="Boolean(sessionActivityEntries[subitem.id])"
                                            :deleting="deletingSessions.has(subitem.id) || ('status' in subitem && subitem.status === 'deleting')"
                                            :unread="Boolean(sessionUnread[subitem.id])"
                                            :active-path="currentSecondpath" :selected-ids="selectedSessionIds"
                                            :menu-options="subitem.owner_user_id === authStore.user?.id
                                                ? [{ content: t('chatHeader.deleteSession'), value: 'delete', theme: 'error' }] : []"
                                            @navigate="gotopage(subitem.path)"
                                            @toggle-select="toggleSessionSelection(subitem)"
                                            @menu-click="handleSessionAction(subitem, $event.value)"
                                            @hover-in="mouseenteBotDownr(subitem.id)" @hover-out="mouseleaveBotDown" />
                                    </div>
                                </div>
                            </div>
                        </template>
                        <div v-if="activeBucket?.loading && filteredGroupedSessions.length > 0"
                            class="session-list-loading session-list-row session-list-row--flat">
                            <span class="session-list-row__body">
                                <t-loading size="small" />
                            </span>
                        </div>
                    </template>
                </div>
            </div>
        </div>

        <!-- 批量管理底部操作栏 -->
        <div v-if="batchMode && !uiStore.sidebarCollapsed" class="batch-inline-footer" data-testid="session-batch-footer">
            <div class="batch-footer-left">
                <t-checkbox :checked="allVisibleSelected" :indeterminate="someVisibleSelected"
                    :disabled="batchDeleting || deletableVisibleSessionIds.length === 0"
                    @change="toggleSelectAllVisible">
                    {{ t('batchManage.selectAll') }}
                </t-checkbox>
                <span class="batch-footer-count">{{ t('batchManage.selectedCount', { count: selectedSessionIds.length }) }}</span>
            </div>
            <div class="batch-footer-right">
                <t-button size="small" variant="text" :disabled="batchDeleting" @click="exitBatchMode">
                    {{ t('batchManage.cancel') }}
                </t-button>
                <t-button size="small" theme="danger" data-testid="session-batch-delete-btn"
                    :loading="batchDeleting" :disabled="selectedSessionIds.length === 0 || batchDeleting"
                    @click="startBatchDelete">
                    {{ t('batchManage.deleteCount', { count: selectedSessionIds.length }) }}
                </t-button>
            </div>
        </div>

        <!-- 下半部分：用户菜单 -->
        <div class="menu_bottom">
            <UserMenu />
        </div>

        <t-dialog
            v-model:visible="deleteGuard.visible"
            :header="deleteGuard.mode === 'batch'
                ? t('batchManage.deleteConfirmTitle')
                : t('workspacePanel.deleteSessionTitle', { title: deleteGuard.title })"
            width="min(460px, 94vw)"
            @close="resetDeleteGuard()"
        >
            <p style="margin: 0; line-height: 1.6; color: var(--td-text-color-secondary);">
                {{ deleteGuard.message }}
            </p>
            <template #footer>
                <t-button variant="outline" @click="resetDeleteGuard()">{{ t('workspacePanel.cancel') }}</t-button>
                <t-button v-if="deleteGuard.mode === 'single'" variant="outline" theme="primary" @click="goSaveBeforeDelete()">
                    {{ t('workspacePanel.deleteSessionGoSave') }}
                </t-button>
                <t-button theme="danger" data-testid="delete-guard-confirm" @click="confirmGuardedDelete()">
                    {{ deleteGuard.confirmLabel || t('workspacePanel.deleteSessionConfirmAnyway') }}
                </t-button>
            </template>
        </t-dialog>
    </div>
</template>

<script setup lang="ts">
import { storeToRefs } from 'pinia';
import { onMounted, onUnmounted, watch, computed, ref, nextTick } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import { batchDeleteSessions, listSessions } from '@nexus-web/core/api/native-runs';
import { listSessionArtifacts } from '@nexus-web/core/api/artifacts';
import { workspaceOverview } from '@nexus-web/core/api/workspace-files';
import { useWorkspacePanelStore } from '@/stores/workspacePanel';
import { useChatResourcesStore } from '@nexus-web/core/stores/chatResources';
import SessionSidebarRow from './SessionSidebarRow.vue';
import { removeNativeSession } from './sessionMutations'
import {
    collectBatchUnsavedArtifacts,
    executeBatchDeleteChunks,
    isSessionBatchDeletable,
} from './sessionBatchDelete';
import PanelResizeHandle from './PanelResizeHandle.vue';
import { SIDEBAR_COLLAPSED_WIDTH, SIDEBAR_MIN_WIDTH, SIDEBAR_MAX_WIDTH } from '@nexus-web/core/utils/sidebarWidth';
import {
    SESSION_MUTATION_EVENT,
    notifySessionMutation,
    type SessionMutationDetail,
} from './sessionMutations';
import SessionSourceFilter from './SessionSourceFilter.vue';
import {
    buildBucketDefinitions,
    bucketHasMore,
    bucketVisible,
    createEmptyBucket,
    flattenBucketItems,
    isChannelBucket,
    mergeBucketPage,
    removeSessionFromBuckets,
    type SidebarSessionBucket,
} from './sessionSidebarBuckets';
import {
    classifyDateBucket,
    groupSessionsByDate,
    type DateBucketKey,
} from './sessionGrouping';
import {
    DEFAULT_SESSION_BUCKET_KEY,
    buildSessionSourceOptions,
    findSessionBucketKey,
    shouldShowSessionSourceFilter,
} from './sessionSidebarSourceFilter';
import { logout as logoutApi } from '@nexus-web/core/api/auth/index';
import { useMenuStore } from '@/stores/menu';
import { useSessionActivityStore } from '@/stores/sessionActivity';
import { useAuthStore } from '@nexus-web/core/stores/auth';
import { useDeploymentCapabilitiesStore } from '@/stores/deploymentCapabilities';
import { TOOLBOX_ITEMS, canAccessToolboxSection } from '@/config/toolbox';
import { useOrganizationStore } from '@nexus-web/core/stores/organization';
import { useUIStore } from '@nexus-web/core/stores/ui';
import { useCommandPaletteStore } from '@/stores/commandPalette';
import { MessagePlugin } from "tdesign-vue-next";
import UserMenu from '@/components/UserMenu.vue';
import TenantSelector from '@/components/TenantSelector.vue';
import { useI18n } from 'vue-i18n';
import { useEditorResourcesStore } from '@nexus-web/core/stores/editorResources';
import agentMenuIcon from '@nexus-web/core/assets/img/agent.svg';
import knowledgeMenuIcon from '@nexus-web/core/assets/img/zhishiku.svg';

const chatResources = useChatResourcesStore();
const editorResources = useEditorResourcesStore();
// Platform logos reused from IMChannelsOverviewPanel — keeps the session list
// visually consistent with the channels admin view.
import wecomLogo from '@/assets/img/im/wecom.svg';
import feishuLogo from '@/assets/img/im/feishu.svg';
import larkLogo from '@/assets/img/im/lark.svg';
import slackLogo from '@/assets/img/im/slack.svg';
import telegramLogo from '@/assets/img/im/telegram.svg';
import dingtalkLogo from '@nexus-web/core/assets/img/im/dingtalk.svg';
import mattermostLogo from '@/assets/img/im/mattermost.svg';
import wechatLogo from '@/assets/img/im/wechat.svg';
import qqbotLogo from '@/assets/img/im/qqbot.png';

const PLATFORM_LOGO: Record<string, string> = {
    wecom: wecomLogo,
    feishu: feishuLogo,
    lark: larkLogo,
    slack: slackLogo,
    telegram: telegramLogo,
    dingtalk: dingtalkLogo,
    mattermost: mattermostLogo,
    wechat: wechatLogo,
    qqbot: qqbotLogo,
};

const platformLogo = (p: string): string => (p ? PLATFORM_LOGO[p] || '' : '');

const { t } = useI18n();
const usemenuStore = useMenuStore();
const sessionActivity = useSessionActivityStore();
const { entries: sessionActivityEntries, unread: sessionUnread } = storeToRefs(sessionActivity);
let sessionActivityTimer: ReturnType<typeof setInterval> | undefined;
const authStore = useAuthStore();
const deploymentCapabilities = useDeploymentCapabilitiesStore();
const toolboxPreview = computed(() => TOOLBOX_ITEMS.filter((item) => canAccessToolboxSection(item.key, {
    currentTenantRole: authStore.currentTenantRole,
    canAccessAllTenants: authStore.canAccessAllTenants,
    hasRole: (role) => authStore.hasRole(role),
    isSupported: (capability) => deploymentCapabilities.isSupported(capability),
})));
const orgStore = useOrganizationStore();
const uiStore = useUIStore();
const commandPaletteStore = useCommandPaletteStore();

// Platform-aware label for the ⌘K hint. navigator.platform is deprecated but
// the alternatives (userAgentData.platform) aren't universally available yet;
// this check is good enough for Mac vs. non-Mac.
const isMacLike = typeof navigator !== 'undefined' && /Mac|iPod|iPhone|iPad/.test(navigator.platform || '');
const cmdModKeyLabel = isMacLike ? '⌘' : 'Ctrl';
const route = useRoute();
const router = useRouter();
const currentpath = ref('');
const total = ref(0);
const sessionBuckets = ref<Record<string, SidebarSessionBucket>>({});
const bucketOrder = ref<string[]>([]);
let bucketRequestToken = 0;
const sessionListBooting = ref(false);
const currentSecondpath = ref('');
const scrollContainer = ref<HTMLElement | null>(null);
const activeSessionBucketKey = ref(DEFAULT_SESSION_BUCKET_KEY);
const sessionListCanScroll = ref(false);
const visibleChannelBuckets = computed(() =>
    bucketOrder.value
        .map((key) => sessionBuckets.value[key])
        .filter((bucket): bucket is SidebarSessionBucket => !!bucket && isChannelBucket(bucket) && bucketVisible(bucket)),
);
const showSessionSourceFilter = computed(() =>
    shouldShowSessionSourceFilter(visibleChannelBuckets.value.length),
);
const sessionScopeFilterPinned = computed(() =>
    activeSessionBucketKey.value !== DEFAULT_SESSION_BUCKET_KEY,
);
const sessionSourceOptions = computed(() =>
    buildSessionSourceOptions(
        t('menu.myChats'),
        visibleChannelBuckets.value.map((bucket) => ({
            key: bucket.key,
            label: bucket.label,
            platform: bucket.platform,
        })),
        (platform) => platformLogo(platform),
    ),
);
const activeBucket = computed(() => sessionBuckets.value[activeSessionBucketKey.value]);
const hasAnySession = computed(() =>
    Object.values(sessionBuckets.value).some((bucket) => bucket.items.length > 0),
);
type MenuItem = { title: string; icon: string; path: string; childrenPath?: string; children?: any[] };
const { menuArr, visibleMenuArr } = storeToRefs(usemenuStore);
let activeSubmenu = ref<string>('');

// 是否可以访问所有空间
const canAccessAllTenants = computed(() => authStore.canAccessAllTenants);

// 是否处于知识库详情页（不包括全局聊天）
const isInKnowledgeBase = computed<boolean>(() => {
    return route.name === 'knowledgeBaseDetail' ||
        route.name === 'kbCreatChat' ||
        route.name === 'knowledgeBaseSettings';
});

// 是否在知识库列表页面
const isInKnowledgeBaseList = computed<boolean>(() => {
    return route.name === 'knowledgeBaseList';
});

// 是否在创建聊天页面
const isInCreatChat = computed<boolean>(() => {
    return route.name === 'globalCreatChat' || route.name === 'kbCreatChat';
});

// 是否在对话详情页
const isInChatDetail = computed<boolean>(() => route.name === 'chat');

// 是否在智能体列表页面
const isInAgentList = computed<boolean>(() => route.name === 'agentList');

// 是否在组织列表页面
const isInOrganizationList = computed<boolean>(() => route.name === 'organizationList');

// 统一的菜单项激活状态判断
const isMenuItemActive = (itemPath: string): boolean => {
    const currentRoute = route.name;

    switch (itemPath) {
        case 'knowledge-bases':
            return currentRoute === 'knowledgeBaseList' ||
                currentRoute === 'knowledgeBaseDetail' ||
                currentRoute === 'knowledgeBaseSettings';
        case 'agents':
            return currentRoute === 'agentList';
        case 'toolbox':
            return currentRoute === 'toolbox';
        case 'artifacts':
            return currentRoute === 'artifactLibrary';
        case 'automations':
            return currentRoute === 'automationList';
        case 'organizations':
            return currentRoute === 'organizationList';
        case 'creatChat':
            return currentRoute === 'kbCreatChat' || currentRoute === 'globalCreatChat';
        case 'settings':
            return currentRoute === 'settings';
        default:
            return itemPath === currentpath.value;
    }
};

// 统一的图标激活状态判断
const getIconActiveState = (itemPath: string) => {
    const currentRoute = route.name;

    return {
        isKbActive: itemPath === 'knowledge-bases' && (
            currentRoute === 'knowledgeBaseList' ||
            currentRoute === 'knowledgeBaseDetail' ||
            currentRoute === 'knowledgeBaseSettings'
        ),
        isCreatChatActive: itemPath === 'creatChat' && (currentRoute === 'kbCreatChat' || currentRoute === 'globalCreatChat'),
        isSettingsActive: itemPath === 'settings' && currentRoute === 'settings',
        isChatActive: itemPath === 'chat' && currentRoute === 'chat'
    };
};

// 分离上下两部分菜单（使用 visibleMenuArr 以便 lite 模式过滤 logout）
const TOP_MENU_PATHS = new Set(['creatChat', 'knowledge-bases', 'agents', 'automations']);

const topMenuItems = computed<MenuItem[]>(() => {
    return (visibleMenuArr.value as unknown as MenuItem[]).filter((item: MenuItem) => TOP_MENU_PATHS.has(item.path));
});

const bottomMenuItems = computed<MenuItem[]>(() => {
    return (visibleMenuArr.value as unknown as MenuItem[]).filter((item: MenuItem) => !TOP_MENU_PATHS.has(item.path));
});

// 当前知识库信息
const currentKbName = ref<string>('')
const currentKbInfo = ref<any>(null)

// 「聊天」区内按日期分组（当前筛选来源）
const dateBucketLabels = computed<Record<DateBucketKey, string>>(() => ({
    pinned: t('time.pinned'),
    today: t('time.today'),
    yesterday: t('time.yesterday'),
    last7Days: t('time.last7Days'),
    last30Days: t('time.last30Days'),
    lastYear: t('time.lastYear'),
    earlier: t('time.earlier'),
}));

const filteredGroupedSessions = computed(() => {
    const bucket = activeBucket.value;
    if (!bucket?.items.length) return [];
    return groupSessionsByDate(
        bucket.items.map((item) => ({
            ...item,
            path: `chat/${item.id}`,
            title: item.title || '',
        })),
        dateBucketLabels.value,
        (session) => classifyDateBucket(session.updated_at || session.created_at),
    );
});

// Only a locally created fork requests attention; loading history and switching
// between existing sessions must not replay the entrance animation.
const pendingForkRevealId = ref('');
const revealedSessionId = ref('');
let forkRevealTimer: ReturnType<typeof setTimeout> | undefined;
usemenuStore.$onAction(({ name, args, after }) => {
    if (name !== 'updataMenuChildren' || !args[0]?.parent_session_id) return;
    const sessionId = String(args[0].id);
    after(() => { pendingForkRevealId.value = sessionId; });
});

watch(
    () => {
        const id = pendingForkRevealId.value;
        return id && !uiStore.sidebarCollapsed && currentSecondpath.value === `chat/${id}`
            && filteredGroupedSessions.value.some((group) => group.items.some((item) => item.id === id))
            ? id : '';
    },
    (id) => {
        if (!id) return;
        const container = scrollContainer.value;
        const row = Array.from(container?.querySelectorAll<HTMLElement>('[data-session-id]') ?? [])
            .find((element) => element.dataset.sessionId === id);
        if (!container || !row) return;

        // Reveal within the sidebar only, without moving the conversation pane.
        const bounds = container.getBoundingClientRect();
        const rowBounds = row.getBoundingClientRect();
        if (rowBounds.top < bounds.top) container.scrollTop += rowBounds.top - bounds.top;
        else if (rowBounds.bottom > bounds.bottom) container.scrollTop += rowBounds.bottom - bounds.bottom;

        clearTimeout(forkRevealTimer);
        revealedSessionId.value = id;
        pendingForkRevealId.value = '';
        forkRevealTimer = setTimeout(() => { revealedSessionId.value = ''; }, 350);
    },
    { flush: 'post' },
);

const refreshSessionListScrollability = async () => {
    await nextTick();
    const container = scrollContainer.value;
    sessionListCanScroll.value = !!container && container.scrollHeight > container.clientHeight + 1;
};

/** 列表未撑满滚动区时自动续页（按当前可见 DOM 测量，避免折叠导致误判） */
const ensureBucketFillsViewport = async (key: string) => {
    const MAX_ITERATIONS = 20;
    for (let i = 0; i < MAX_ITERATIONS; i++) {
        await nextTick();
        await new Promise<void>((resolve) => requestAnimationFrame(() => resolve()));
        const container = scrollContainer.value;
        const bucket = sessionBuckets.value[key];
        if (!container || !bucket || !bucketHasMore(bucket) || bucket.loading) break;

        const hasOverflow = container.scrollHeight > container.clientHeight + 1;
        if (hasOverflow) break;

        const prevCount = bucket.items.length;
        await loadBucketPage(key);
        if ((sessionBuckets.value[key]?.items.length ?? 0) <= prevCount) break;
    }
};

const mouseenteBotDownr = (val: string) => {
    activeSubmenu.value = val;
}
const mouseleaveBotDown = () => {
    activeSubmenu.value = '';
}

const updateSessionInBuckets = (
    sessionId: string,
    patch: Partial<{ is_pinned: boolean; pinned_at: string | null; title: string; isNoTitle?: boolean }>,
) => {
    const next: Record<string, SidebarSessionBucket> = {};
    for (const [key, bucket] of Object.entries(sessionBuckets.value)) {
        next[key] = {
            ...bucket,
            items: bucket.items.map((row) => (row.id === sessionId ? { ...row, ...patch } : row)),
        };
    }
    sessionBuckets.value = next;
    syncMenuStoreFromBuckets();
};

const debounce = (fn: (...args: any[]) => void, delay: number) => {
    let timer: ReturnType<typeof setTimeout>
    return (...args: any[]) => {
        clearTimeout(timer)
        timer = setTimeout(() => fn(...args), delay)
    }
}
const mapSessionRow = (item: any) => ({
    title: item.title ? item.title : t('menu.newSession'),
    path: `chat/${item.id}`,
    id: item.id,
    owner_user_id: item.owner_user_id,
    status: item.status,
    isMore: false,
    isNoTitle: item.title ? false : true,
    created_at: item.created_at,
    updated_at: item.updated_at,
    is_pinned: !!item.is_pinned,
    pinned_at: item.pinned_at || null,
    im_platform: item.im_platform || '',
    description: item.description || '',
    user_id: item.user_id || '',
    parent_session_id: item.parent_session_id || '',
});

const deletingSessions = ref(new Set<string>())
const batchMode = ref(false)
const selectedSessionIds = ref<string[]>([])
const batchDeleting = ref(false)
const workspacePanelStore = useWorkspacePanelStore()
const deleteGuard = ref({
    visible: false,
    mode: 'single' as 'single' | 'batch',
    tenantId: '',
    sessionId: '',
    sessionIds: [] as string[],
    title: '',
    path: '',
    message: '',
    confirmLabel: '',
})

const canBatchSelectSession = (item: { id: string; owner_user_id?: string; status?: string }) =>
    isSessionBatchDeletable(item, authStore.user?.id, deletingSessions.value)

const deletableVisibleSessionIds = computed(() => {
    const ids: string[] = []
    for (const group of filteredGroupedSessions.value) {
        for (const item of group.items) {
            if (canBatchSelectSession(item)) ids.push(item.id)
        }
    }
    return ids
})

const showBatchManageTrigger = computed(() =>
    !uiStore.sidebarCollapsed && !sessionListBooting.value
    && (batchMode.value || deletableVisibleSessionIds.value.length > 0),
)

const allVisibleSelected = computed(() =>
    deletableVisibleSessionIds.value.length > 0
    && deletableVisibleSessionIds.value.every(id => selectedSessionIds.value.includes(id)),
)

const someVisibleSelected = computed(() =>
    selectedSessionIds.value.length > 0 && !allVisibleSelected.value,
)

function exitBatchMode() {
    batchMode.value = false
    selectedSessionIds.value = []
}

function toggleBatchMode() {
    if (batchMode.value) exitBatchMode()
    else {
        batchMode.value = true
        selectedSessionIds.value = []
    }
}

function toggleSessionSelection(item: { id: string; owner_user_id?: string; status?: string }) {
    if (!canBatchSelectSession(item)) return
    if (selectedSessionIds.value.includes(item.id)) {
        selectedSessionIds.value = selectedSessionIds.value.filter(id => id !== item.id)
    } else {
        selectedSessionIds.value = [...selectedSessionIds.value, item.id]
    }
}

function toggleSelectAllVisible() {
    if (allVisibleSelected.value) {
        selectedSessionIds.value = []
    } else {
        selectedSessionIds.value = [...deletableVisibleSessionIds.value]
    }
}

watch([() => authStore.effectiveTenantId, () => authStore.user?.id, activeSessionBucketKey], () => {
    exitBatchMode()
    resetDeleteGuard()
})

watch(() => uiStore.sidebarCollapsed, (collapsed) => {
    if (collapsed) exitBatchMode()
})

watch(deletableVisibleSessionIds, (allowed) => {
    if (!selectedSessionIds.value.length) return
    const allowedSet = new Set(allowed)
    const next = selectedSessionIds.value.filter(id => allowedSet.has(id))
    if (next.length !== selectedSessionIds.value.length) {
        selectedSessionIds.value = next
    }
})

function resetDeleteGuard() {
    deleteGuard.value = {
        visible: false,
        mode: 'single',
        tenantId: '',
        sessionId: '',
        sessionIds: [],
        title: '',
        path: '',
        message: '',
        confirmLabel: '',
    }
}

function goSaveBeforeDelete() {
    const targetPath = deleteGuard.value.path
    resetDeleteGuard()
    if (targetPath) gotopage(targetPath)
    workspacePanelStore.locate()
}

async function confirmGuardedDelete() {
    const { mode, tenantId, sessionId, sessionIds } = deleteGuard.value
    resetDeleteGuard()
    if (!tenantId) return
    if (mode === 'batch') {
        if (sessionIds.length) await performBatchSessionDeletion(tenantId, sessionIds)
    } else if (sessionId) {
        await performSessionDeletion(tenantId, sessionId)
    }
}

async function performSessionDeletion(tenantId: string, sessionId: string) {
    if (deletingSessions.value.has(sessionId)) return
    deletingSessions.value = new Set(deletingSessions.value).add(sessionId)
    let pending = false
    try {
        const complete = await removeNativeSession(tenantId, sessionId)
        pending = !complete
        if (complete) MessagePlugin.success(t('chatHeader.deleteSuccess'))
        else MessagePlugin.info(t('chatHeader.deletePending'))
    } catch (error: unknown) {
        const message = typeof error === 'object' && error !== null && 'message' in error
            && typeof error.message === 'string' ? error.message : t('chatHeader.deleteFailed')
        MessagePlugin.error(message)
    } finally {
        if (!pending) {
            const next = new Set(deletingSessions.value)
            next.delete(sessionId)
            deletingSessions.value = next
        }
    }
}

async function startBatchDelete() {
    if (batchDeleting.value || !selectedSessionIds.value.length) return
    const tenantId = authStore.effectiveTenantId
    if (!tenantId) return
    const allowedSet = new Set(deletableVisibleSessionIds.value)
    const ids = selectedSessionIds.value.filter(id => allowedSet.has(id))
    if (!ids.length) return

    batchDeleting.value = true
    try {
        const report = await collectBatchUnsavedArtifacts(
            ids,
            (offset) => workspaceOverview('saved', '', offset),
            (sessionId) => listSessionArtifacts(sessionId),
        )
        if (tenantId !== authStore.effectiveTenantId) return

        if (report.unsavedCount > 0) {
            const preview = report.previewNames.join('、') + (report.unsavedCount > report.previewNames.length ? '…' : '')
            const base = t('batchManage.deleteUnsavedSummary', {
                sessions: report.affectedSessions,
                count: report.unsavedCount,
                names: preview,
            })
            deleteGuard.value = {
                visible: true,
                mode: 'batch',
                tenantId,
                sessionId: '',
                sessionIds: ids,
                title: '',
                path: '',
                message: report.checkFailed ? `${base}${t('batchManage.deleteCheckPartialNote')}` : base,
                confirmLabel: t('workspacePanel.deleteSessionConfirmAnyway'),
            }
        } else if (report.checkFailed) {
            deleteGuard.value = {
                visible: true,
                mode: 'batch',
                tenantId,
                sessionId: '',
                sessionIds: ids,
                title: '',
                path: '',
                message: t('batchManage.deleteCheckFailed', { count: ids.length }),
                confirmLabel: t('workspacePanel.deleteSessionConfirmAnyway'),
            }
        } else {
            deleteGuard.value = {
                visible: true,
                mode: 'batch',
                tenantId,
                sessionId: '',
                sessionIds: ids,
                title: '',
                path: '',
                message: t('batchManage.deleteConfirmBody', { count: ids.length }),
                confirmLabel: t('common.delete'),
            }
        }
    } finally {
        batchDeleting.value = false
    }
}

async function performBatchSessionDeletion(tenantId: string, sessionIds: string[]) {
    if (batchDeleting.value || !sessionIds.length) return
    batchDeleting.value = true
    const activeChatId = typeof route.params.chatid === 'string' ? route.params.chatid : ''
    try {
        const result = await executeBatchDeleteChunks(tenantId, sessionIds, batchDeleteSessions, true)
        if (tenantId !== authStore.effectiveTenantId) return

        if (activeChatId && result.deleted.includes(activeChatId)) {
            workspacePanelStore.resetChat()
        }
        for (const id of result.deleted) {
            notifySessionMutation({ sessionId: id, removed: true })
        }
        if (result.pending.length) {
            const next = new Set(deletingSessions.value)
            for (const id of result.pending) next.add(id)
            deletingSessions.value = next
        }
        exitBatchMode()

        const deletedCount = result.deleted.length
        const pendingCount = result.pending.length
        const failedCount = result.failed.length
        if (failedCount === 0 && pendingCount === 0) {
            MessagePlugin.success(t('batchManage.deleteSuccessCount', { count: deletedCount }))
        } else if (failedCount === 0 && deletedCount === 0 && pendingCount > 0) {
            MessagePlugin.info(t('chatHeader.deletePending'))
        } else if (failedCount > 0) {
            MessagePlugin.warning(t('batchManage.deleteResultSummary', {
                deleted: deletedCount,
                pending: pendingCount,
                failed: failedCount,
            }))
        } else {
            MessagePlugin.info(t('batchManage.deleteResultSummary', {
                deleted: deletedCount,
                pending: pendingCount,
                failed: 0,
            }))
        }
    } catch (error: unknown) {
        const message = typeof error === 'object' && error !== null && 'message' in error
            && typeof error.message === 'string' ? error.message : t('batchManage.deleteFailed')
        MessagePlugin.error(message)
    } finally {
        batchDeleting.value = false
    }
}

async function handleSessionAction(item: { id: string; title: string; path?: string }, action: string) {
    if (action !== 'delete' || !item.id || deletingSessions.value.has(item.id)) return
    const tenantId = authStore.effectiveTenantId
    if (!tenantId) return
    try {
        const artifacts = await listSessionArtifacts(item.id)
        const latestByKey = new Map<string, { id: string; file_name: string }>()
        for (const art of artifacts) {
            latestByKey.set(art.source_path || art.file_name || art.id, art)
        }
        const latest = [...latestByKey.values()]
        if (!latest.length) {
            await performSessionDeletion(tenantId, item.id)
            return
        }
        const savedIds = new Set<string>()
        let offset = 0
        for (let page = 0; page < 4; page++) {
            const res = await workspaceOverview('saved', '', offset)
            for (const row of res.entries) {
                if (row.artifact_id) savedIds.add(row.artifact_id)
            }
            if (!res.more) break
            offset += res.entries.length
        }
        const unsaved = latest.filter(art => !savedIds.has(art.id))
        if (!unsaved.length) {
            await performSessionDeletion(tenantId, item.id)
            return
        }
        const previewNames = unsaved.slice(0, 4).map(a => a.file_name).join('、') + (unsaved.length > 4 ? '…' : '')
        deleteGuard.value = {
            visible: true,
            mode: 'single',
            tenantId,
            sessionId: item.id,
            sessionIds: [],
            title: item.title || item.id,
            path: item.path || `/platform/chat/${item.id}`,
            message: t('workspacePanel.deleteSessionUnsaved', { count: unsaved.length, names: previewNames }),
            confirmLabel: t('workspacePanel.deleteSessionConfirmAnyway'),
        }
    } catch {
        deleteGuard.value = {
            visible: true,
            mode: 'single',
            tenantId,
            sessionId: item.id,
            sessionIds: [],
            title: item.title || item.id,
            path: item.path || `/platform/chat/${item.id}`,
            message: t('workspacePanel.deleteSessionCheckFailed'),
            confirmLabel: t('workspacePanel.deleteSessionConfirmAnyway'),
        }
    }
}

let refreshingDeletions = false
async function refreshPendingDeletions(): Promise<void> {
    const tenantId = authStore.effectiveTenantId
    const pending = new Set(deletingSessions.value)
    for (const bucket of Object.values(sessionBuckets.value)) {
        for (const item of bucket.items) {
            if ('status' in item && item.status === 'deleting') pending.add(item.id)
        }
    }
    if (!tenantId || !pending.size || refreshingDeletions) return
    refreshingDeletions = true
    try {
        const rows = await listSessions(tenantId)
        if (tenantId !== authStore.effectiveTenantId) return
        const existing = new Set(rows.map(row => row.id))
        const nextDeleting = new Set(deletingSessions.value)
        let changed = false
        for (const id of pending) {
            if (!existing.has(id)) {
                if (nextDeleting.delete(id)) changed = true
                notifySessionMutation({ sessionId: id, removed: true })
            }
        }
        if (changed) deletingSessions.value = nextDeleting
    } catch {
        // Keep the pending state after transient network errors; the next tick retries.
    } finally {
        refreshingDeletions = false
    }
}

const syncMenuStoreFromBuckets = () => {
    usemenuStore.clearMenuArr();
    const flat = flattenBucketItems(sessionBuckets.value, bucketOrder.value);
    flat.forEach((item) => usemenuStore.updatemenuArr(item));
    total.value = flat.length;
};

const sessionExistsInBuckets = (sessionId: string) =>
    Object.values(sessionBuckets.value).some((bucket) => bucket.items.some((row) => row.id === sessionId));

/** 新建会话后 listSessions 结果可能尚未包含它：缺失时重新拉取 web 列表。 */
const ensureSessionInSidebar = (sessionId: string) => {
    if (!sessionId || sessionExistsInBuckets(sessionId)) return;
    void loadBucketPage('web', 1);
};

// Nexus 侧栏只保留「我的会话」：IM / 嵌入渠道 / API 文件夹尚未迁移，因此不生成这些分组。
const rebuildBucketDefinitions = () => buildBucketDefinitions(
    [],
    {},
    {
        web: t('menu.myChats'),
        imPlatform: (platform) => t(`agentEditor.im.${platform}`),
        embedChannel: (name) => name,
        api: t('menu.apiChats'),
    },
    { includeAdminChannelBuckets: false },
);

/**
 * 拉取侧栏会话。listSessions 不分页、一次返回全部会话，因此只在第一页请求，total 取实际条数。
 */
const fetchSidebarSessions = async (apiSource: string, page: number) => {
    const tenantId = authStore.effectiveTenantId;
    if (apiSource !== 'web' || page > 1 || !tenantId) return { data: [], total: 0 };
    const rows = await listSessions(tenantId);
    return { data: rows, total: rows.length };
};

const loadBucketPage = async (key: string, page?: number, token?: number) => {
    const activeToken = token ?? bucketRequestToken;
    const bucket = sessionBuckets.value[key];
    if (!bucket || bucket.loading) return;

    const nextPage = page ?? bucket.page + 1;
    sessionBuckets.value = {
        ...sessionBuckets.value,
        [key]: { ...bucket, loading: true },
    };

    try {
        const res: any = await fetchSidebarSessions(bucket.apiSource, nextPage);
        if (activeToken !== bucketRequestToken) return;
        const rows = (res?.data || []).map((item: any) => mapSessionRow(item));
        const current = sessionBuckets.value[key];
        sessionBuckets.value = {
            ...sessionBuckets.value,
            [key]: mergeBucketPage(current, rows, res?.total ?? rows.length, nextPage),
        };
        syncMenuStoreFromBuckets();
        await refreshSessionListScrollability();
    } catch {
        if (activeToken !== bucketRequestToken) return;
        const current = sessionBuckets.value[key];
        sessionBuckets.value = {
            ...sessionBuckets.value,
            [key]: { ...current, loading: false, loaded: true },
        };
    }
};

const switchSessionBucket = async (key: string) => {
    if (key === activeSessionBucketKey.value) return;
    activeSessionBucketKey.value = key;
    const bucket = sessionBuckets.value[key];
    if (bucket && !bucket.loaded && !bucket.loading) {
        await loadBucketPage(key, 1);
    }
    await ensureBucketFillsViewport(key);
    await refreshSessionListScrollability();
};

const syncActiveBucketFromChat = async (sessionId: string | undefined) => {
    if (!sessionId) return;

    const bucketKey = findSessionBucketKey(sessionBuckets.value, sessionId);
    if (!bucketKey || bucketKey === activeSessionBucketKey.value) return;

    activeSessionBucketKey.value = bucketKey;
    const bucket = sessionBuckets.value[bucketKey];
    if (bucket && !bucket.loaded && !bucket.loading) {
        await loadBucketPage(bucketKey, 1);
    }
};

const initSessionBuckets = async () => {
    const token = ++bucketRequestToken;
    sessionListBooting.value = true;

    const defs = rebuildBucketDefinitions();
    bucketOrder.value = defs.map((def) => def.key);
    const buckets: Record<string, SidebarSessionBucket> = {};
    for (const def of defs) {
        buckets[def.key] = createEmptyBucket(def);
    }
    sessionBuckets.value = buckets;

    // Nexus 侧栏只有 web 会话一个来源，首屏直接拉取。
    await loadBucketPage('web', 1, token);

    if (token === bucketRequestToken) {
        sessionListBooting.value = false;
        syncMenuStoreFromBuckets();
        await ensureBucketFillsViewport('web');
        await refreshSessionListScrollability();
    }
};

const getMessageList = async () => {
    await initSessionBuckets();
};

// 滚动到底时为当前筛选来源加载下一页
const checkScrollBottom = async () => {
    const container = scrollContainer.value;
    const key = activeSessionBucketKey.value;
    const bucket = sessionBuckets.value[key];
    if (!container || !bucket || !bucketHasMore(bucket) || bucket.loading) return;

    const { scrollTop, scrollHeight, clientHeight } = container;
    const hasOverflow = scrollHeight > clientHeight + 1;
    if (!hasOverflow) {
        await ensureBucketFillsViewport(key);
        return;
    }

    const isNearBottom = scrollHeight - (scrollTop + clientHeight) < 100;
    if (!isNearBottom) return;

    await loadBucketPage(key);
};

const handleScroll = debounce(checkScrollBottom, 200);

async function loadCurrentKbInfo(kbId: string) {
    if (!kbId || !isInKnowledgeBase.value) {
        currentKbName.value = ''
        currentKbInfo.value = null
        return
    }
    const data = await chatResources.fetchKnowledgeBaseById(kbId)
    if (data) {
        currentKbName.value = data.name || ''
        currentKbInfo.value = data
    } else {
        currentKbInfo.value = null
    }
}

const handleSessionMutation = (event: Event) => {
    const detail = (event as CustomEvent<SessionMutationDetail>).detail;
    if (!detail?.sessionId) return;
    if (detail.removed || detail.messagesCleared) sessionActivity.dismiss(detail.sessionId);
    if (detail.patch) {
        updateSessionInBuckets(detail.sessionId, {
            ...detail.patch,
            ...(detail.patch.title ? { isNoTitle: false } : {}),
        });
    }
    if (detail.removed) {
        sessionBuckets.value = removeSessionFromBuckets(sessionBuckets.value, detail.sessionId);
        syncMenuStoreFromBuckets();
        if (detail.sessionId === route.params.chatid) {
            workspacePanelStore.resetChat();
            router.push('/platform/creatChat');
        }
    }
};

// 窄屏首次进入时折叠侧栏，避免目录或会话产物只剩很窄的可用区域。
let narrowViewport = false
const onViewportResize = () => {
    const narrow = window.innerWidth <= 600
    if (narrow && !narrowViewport) uiStore.sidebarCollapsed = true
    narrowViewport = narrow
}

onMounted(async () => {
    onViewportResize();
    window.addEventListener('resize', onViewportResize);
    sessionActivity.restore();
    void sessionActivity.refresh();
    sessionActivityTimer = setInterval(() => { void sessionActivity.refresh(); void refreshPendingDeletions(); }, 5000);
    const routeName = typeof route.name === 'string' ? route.name : (route.name ? String(route.name) : '')
    currentpath.value = routeName;
    if (route.params.chatid) {
        currentSecondpath.value = `chat/${route.params.chatid}`;
    }

    window.addEventListener(SESSION_MUTATION_EVENT, handleSessionMutation);

    await loadCurrentKbInfo((route.params as any)?.kbId as string)

    await getMessageList();
    const initialChatId = route.params.chatid as string | undefined;
    if (initialChatId) {
        ensureSessionInSidebar(initialChatId);
        await syncActiveBucketFromChat(initialChatId);
    }
});

onUnmounted(() => {
    window.removeEventListener('resize', onViewportResize);
    clearInterval(sessionActivityTimer);
    clearTimeout(forkRevealTimer);
    sessionActivity.clear();
    window.removeEventListener(SESSION_MUTATION_EVENT, handleSessionMutation);
});

watch([() => route.name, () => route.params], (newvalue, oldvalue) => {
    const nameStr = typeof newvalue[0] === 'string' ? (newvalue[0] as string) : (newvalue[0] ? String(newvalue[0]) : '')
    currentpath.value = nameStr;
    if (newvalue[1].chatid) {
        currentSecondpath.value = `chat/${newvalue[1].chatid}`;
    } else {
        currentSecondpath.value = "";
    }

    // 创建新会话时 creatChat 会先 updataMenuChildren，再跳转 chat/:id。
    // 侧栏实际渲染 sessionBuckets，需按 buckets 判断是否缺失，不能把 menuStore 当真相来源。
    const newChatId = (newvalue[1] as any)?.chatid as string | undefined;
    if (nameStr === 'chat' && newChatId) {
        ensureSessionInSidebar(newChatId);
        void syncActiveBucketFromChat(newChatId);
    }

    // 路由变化时更新图标状态和知识库信息（不涉及对话列表）
    getIcon(nameStr);

    // 如果切换了知识库，更新知识库名称但不重新加载对话列表
    if (newvalue[1].kbId !== oldvalue?.[1]?.kbId) {
        loadCurrentKbInfo((newvalue[1] as any)?.kbId as string);
    }
});
let knowledgeIcon = ref('zhishiku-green.svg');
let prefixIcon = ref('prefixIcon.svg');
let logoutIcon = ref('logout.svg');
let settingIcon = ref('setting.svg');
let agentIcon = ref('agent.svg');
let artifactIcon = ref('artifact.svg');
let toolboxIcon = ref('toolbox.svg');
let automationIcon = ref('automation.svg');
let organizationIcon = ref('organization.svg');
let pathPrefix = ref(route.name)
const getIcon = (path: string) => {
    // 根据当前路由状态更新所有图标
    const kbActiveState = getIconActiveState('knowledge-bases');
    const creatChatActiveState = getIconActiveState('creatChat');
    const settingsActiveState = getIconActiveState('settings');
    const agentsActiveState = route.name === 'agentList';
    const artifactsActiveState = route.name === 'artifactLibrary';
    const organizationsActiveState = route.name === 'organizationList';

    // 知识库图标：只在知识库页面显示绿色
    knowledgeIcon.value = kbActiveState.isKbActive ? 'zhishiku-green.svg' : 'zhishiku.svg';

    // 智能体图标：只在智能体页面显示绿色
    agentIcon.value = agentsActiveState ? 'agent-green.svg' : 'agent.svg';

    // 产物图标：只在产物页面显示绿色
    artifactIcon.value = artifactsActiveState ? 'artifact-green.svg' : 'artifact.svg';

    toolboxIcon.value = route.name === 'toolbox' ? 'toolbox-green.svg' : 'toolbox.svg';
    automationIcon.value = route.name === 'automationList' ? 'automation-green.svg' : 'automation.svg';

    // 组织图标：只在组织页面显示绿色
    organizationIcon.value = organizationsActiveState ? 'organization-green.svg' : 'organization.svg';

    // 对话图标：只在对话创建页面显示绿色，其他情况显示默认
    prefixIcon.value = creatChatActiveState.isCreatChatActive ? 'prefixIcon-green.svg' : 'prefixIcon.svg';

    // 设置图标：只在设置页面显示绿色
    settingIcon.value = settingsActiveState.isSettingsActive ? 'setting-green.svg' : 'setting.svg';

    // 退出图标：始终显示默认
    logoutIcon.value = 'logout.svg';
}
getIcon(typeof route.name === 'string' ? route.name as string : (route.name ? String(route.name) : ''))
const handleMenuClick = async (path: string) => {
    if (window.innerWidth <= 600) uiStore.sidebarCollapsed = true
    if (path === 'knowledge-bases') {
        // 知识库菜单项：如果在知识库内部，跳转到当前知识库文件页；否则跳转到知识库列表
        const kbId = await getCurrentKbId()
        if (kbId) {
            router.push(`/platform/knowledge-bases/${kbId}`)
        } else {
            router.push('/platform/knowledge-bases')
        }
    } else if (path === 'agents') {
        router.push('/platform/agents')
    } else if (path === 'organizations') {
        // 组织菜单项：跳转到组织列表
        router.push('/platform/shared-spaces')
    } else if (path === 'settings') {
        // 设置菜单项：打开设置弹窗并跳转路由
        uiStore.openSettings()
        router.push('/platform/settings')
    } else {
        gotopage(path)
    }
}

// 处理退出登录确认
const handleLogout = () => {
    gotopage('logout')
}

const getCurrentKbId = async (): Promise<string | null> => {
    const kbId = (route.params as any)?.kbId as string
    if (isInKnowledgeBase.value && kbId) {
        return kbId
    }
    return null
}

const gotopage = async (path: string) => {
    pathPrefix.value = path;
    // 处理退出登录
    if (path === 'logout') {
        try {
            // 调用后端API注销
            await logoutApi();
        } catch (error) {
            // 即使API调用失败，也继续执行本地清理
            console.error('注销API调用失败:', error);
        }
        // 清理所有状态和本地存储
        authStore.logout();
        MessagePlugin.success(t('menu.logoutSuccess'));
        router.push('/login');
        return;
    } else {
        if (path === 'creatChat') {
            // 如果在知识库详情页，跳转到全局对话创建页
            if (isInKnowledgeBase.value) {
                router.push('/platform/creatChat')
            } else {
                // 如果不在知识库内，进入对话创建页
                router.push(`/platform/creatChat`)
            }
        } else {
            router.push(`/platform/${path}`);
        }
    }
    getIcon(path)
}

// 未选中的知识库和智能体图标与企业管理应用共用，资源由 core 提供。
const sharedMenuIcons: Partial<Record<string, string>> = {
    'agent.svg': agentMenuIcon,
    'zhishiku.svg': knowledgeMenuIcon,
};
const getImgSrc = (url: string) => {
    return sharedMenuIcons[url] ?? new URL(`/src/assets/img/${url}`, import.meta.url).href;
}

// 侧栏图标名 -> 当前应显示的 svg 文件名（激活态会切换为 *-green.svg）
const menuIconRefs: Record<string, typeof knowledgeIcon> = {
    zhishiku: knowledgeIcon,
    agent: agentIcon,
    artifact: artifactIcon,
    automation: automationIcon,
    toolbox: toolboxIcon,
    organization: organizationIcon,
    logout: logoutIcon,
    setting: settingIcon,
};
const getMenuIconName = (icon: string): string => (menuIconRefs[icon] ?? prefixIcon).value;
// 绿色图标使用品牌色（随全局主题色变化），不能直接 <img> 加载
const isBrandIconName = (name: string) => name.endsWith('-green.svg');

const mouseenteMenu = (path: string) => {
}
const mouseleaveMenu = (path: string) => {
}

let sidebarResizeStartWidth = 0
const startSidebarResize = () => {
    sidebarResizeStartWidth = uiStore.sidebarDisplayWidth
    uiStore.sidebarResizing = true
}
const resizeSidebar = (delta: number, keyboard: boolean) => {
    if (keyboard && uiStore.sidebarCollapsed && delta > 0) {
        uiStore.expandSidebar()
    } else if (keyboard && uiStore.sidebarWidth === SIDEBAR_MIN_WIDTH && delta < 0) {
        uiStore.collapseSidebar()
    } else {
        uiStore.resizeSidebar(sidebarResizeStartWidth + delta)
    }
}

</script>
<style lang="less" scoped>
.aside_box {
    // 侧栏水平栅格：图标列与文案列统一对齐（Logo / 菜单 / 会话分组 / 会话行）
    --sidebar-inset-x: 10px;
    --sidebar-icon-size: 18px;
    --sidebar-channel-icon: 14px;
    --sidebar-icon-gap: 8px;
    --sidebar-text-inset: calc(var(--sidebar-inset-x) + var(--sidebar-icon-size) + var(--sidebar-icon-gap)); // 36px

    min-width: 0;
    width: var(--sidebar-width, 260px);
    flex-shrink: 0;
    padding: 8px 4px 6px;
    background: var(--td-bg-color-sidebar);
    box-sizing: border-box;
    /* Avoid 100vh because <html> carries a `zoom` multiplier for font-size
       control; 100vh is evaluated against the unscaled viewport and then
       scaled, so at "large" the sidebar would extend past the window. The
       ancestor chain (html/body/#app/.main) is already height: 100%. */
    height: 100%;
    overflow: visible;
    display: flex;
    flex-direction: column;
    border-right: 1px solid var(--td-component-stroke);
    box-shadow: 1px 0 0 rgba(0, 0, 0, 0.02);
    transition: width 0.25s ease, min-width 0.25s ease;
    position: relative;

    // macOS Wails 桌面：红绿灯位于 HiddenInset 标题栏区域，需让出顶部空间
    html.wails-desktop & {
        padding-top: 30px;
    }

    &--resizing {
        transition: none;
    }

    &.aside_box--collapsed {
        min-width: 48px;
        width: 48px;
        padding: 8px 0;
        overflow: visible;

        .menu_box {
            align-items: center;
        }

        .menu_item {
            justify-content: center;
            width: 32px;
            height: 32px;
            padding: 0;
            margin: 0 auto 6px;
            border-radius: var(--app-radius-sm);

            .menu_item-box {
                justify-content: center;
                width: auto;
            }

            .menu_icon {
                margin-right: 0;
                justify-content: center;
            }
        }

        .menu_item_active {
            border-radius: var(--app-radius-sm);
        }

        .menu_bottom {
            align-items: center;
        }
        .menu_top {
            margin-right: 0;
            padding-right: 0;
        }
    }

    .logo_row {
        display: flex;
        align-items: center;
        justify-content: space-between;
        // 保留侧栏顶部留白，让 Logo 和操作按钮与窗口顶边保持舒适间距
        height: 39px;
        margin: 0 0 4px;
        flex-shrink: 0;
        padding: 0 2px 0 var(--sidebar-inset-x);
    }

    .sidebar-toggle {
        display: flex;
        align-items: center;
        justify-content: center;
        width: 28px;
        height: 28px;
        flex-shrink: 0;
        cursor: pointer;
        color: var(--td-text-color-secondary);
        border-radius: var(--app-radius-xs);
        transition: background-color var(--app-motion-base) ease;
        box-sizing: border-box;

        &:hover {
            background: var(--td-bg-color-container-hover);
            color: var(--td-text-color-primary);
        }
    }

    .logo_box {
        display: flex;
        align-items: center;
        flex: 1;
        min-width: 0;
        overflow: hidden;

        .logo-wordmark {
            font-size: var(--app-text-3xl);
            font-weight: 700;
            line-height: 1;
            letter-spacing: -0.02em;
            color: var(--td-brand-color);
            white-space: nowrap;
            user-select: none;
        }

        .lite-badge {
            margin-left: 2px;
            align-self: flex-start;
            margin-top: 2px;
            font-size: var(--app-text-2xs);
            font-weight: 600;
            color: var(--td-text-color-placeholder);
            user-select: none;
            white-space: nowrap;
        }
    }

    .menu_top {
        flex: 1;
        display: flex;
        flex-direction: column;
        overflow-y: auto;
        overflow-x: hidden;
        min-height: 0;
        // 抵消 .aside_box 的右内边距，让滚动条贴近面板右缘；
        // 等量 padding 补回，保证列表文字位置不变。
        margin-right: -4px;
        padding-right: 4px;

        // Claude 风格细滚动条：默认透明，悬浮时显示一条圆角细灰条
        scrollbar-width: thin;
        scrollbar-color: transparent transparent;
        transition: scrollbar-color var(--app-motion-base) ease;

        &::-webkit-scrollbar {
            width: 6px;
        }

        &::-webkit-scrollbar-track {
            background: transparent;
        }

        &::-webkit-scrollbar-thumb {
            background-color: transparent;
            border-radius: var(--app-radius-sm);
            transition: background-color var(--app-motion-base) ease;
        }

        &:hover {
            scrollbar-color: var(--td-scrollbar-color) transparent;

            &::-webkit-scrollbar-thumb {
                background-color: var(--td-scrollbar-color);
            }
        }

        &::-webkit-scrollbar-thumb:hover {
            background-color: var(--td-scrollbar-hover-color);
        }
    }

    .menu_bottom {
        flex-shrink: 0;
        display: flex;
        flex-direction: column;
    }

    .menu_box {
        display: flex;
        flex-direction: column;

        // 「新对话」吸顶：作为滚动容器(.menu_top)的直接子级，滚动时钉在顶部，
        // 知识库/智能体/共享空间及历史列表一起从其下方滚走。背景遮挡滚动内容。
        &--sticky {
            position: sticky;
            top: 0;
            z-index: 2;
            background: var(--td-bg-color-sidebar);
        }
    }

    .active-upload {
        color: var(--td-brand-color);
    }

    .menu_item_active {
        border-radius: var(--app-radius-xs);
        background: var(--td-bg-color-secondarycontainer) !important;

        .menu_icon,
        .menu_title {
            color: var(--td-brand-color) !important;
        }
    }

    .menu_item_c_active {

        .menu_icon,
        .menu_title {
            color: var(--td-text-color-primary);
        }
    }

    .menu_item {
        cursor: pointer;
        display: flex;
        align-items: center;
        justify-content: space-between;
        height: 34px;
        padding: 6px 8px 6px var(--sidebar-inset-x);
        box-sizing: border-box;
        margin-bottom: 1px;
        border-radius: var(--app-radius-xs);
        transition: background-color var(--app-motion-base) ease;

        &:focus-visible {
            outline: 2px solid var(--td-brand-color);
            outline-offset: -2px;
        }

        .menu_item-box {
            display: flex;
            align-items: center;
        }

        &:hover {
            border-radius: var(--app-radius-xs);
            background: var(--td-bg-color-container-hover);

            .menu_icon,
            .menu_title {
                color: var(--td-text-color-primary);
            }
        }
    }

    .menu_icon {
        display: flex;
        align-items: center;
        justify-content: center;
        flex: 0 0 var(--sidebar-icon-size);
        width: var(--sidebar-icon-size);
        height: var(--sidebar-icon-size);
        margin-right: var(--sidebar-icon-gap);
        color: var(--td-text-color-secondary);

        .icon {
            width: 18px;
            height: 18px;
            overflow: hidden;
        }

        // 品牌色图标：SVG 只作为蒙版，颜色取全局品牌色，深色模式下保持不反色
        .icon--brand {
            display: inline-block;
            background-color: var(--td-brand-color);
            -webkit-mask: var(--icon-url) no-repeat center / contain;
            mask: var(--icon-url) no-repeat center / contain;
        }

        // 图形几乎占满画布的图标缩小显示，否则会比其他图标大一圈
        &.menu_icon--zhishiku .icon,
        &.menu_icon--organization .icon,
        .icon.icon--toggle {
            width: 16px;
            height: 16px;
        }
    }

    .menu_title {
        color: var(--td-text-color-primary);
        text-overflow: ellipsis;
        font-family: var(--app-font-family);
        font-size: var(--app-text-base);
        font-style: normal;
        font-weight: 500;
        line-height: 20px;
        overflow: hidden;
        white-space: nowrap;
        max-width: 120px;
        flex: 1;
    }

    .submenu {
        position: relative;
        font-family: var(--app-font-family);
        font-size: var(--app-text-base);
        font-style: normal;
        min-width: 0;
        padding-top: 3px;
    }

    :deep(.submenu_pin_icon) {
        color: inherit;
        font-size: var(--app-text-sm);
        margin-right: 4px;
        vertical-align: middle;
        flex-shrink: 0;
    }

    .submenu_source_icon {
        width: 14px;
        height: 14px;
        margin-right: 0px;
        vertical-align: middle;
        object-fit: contain;
        flex-shrink: 0;
        // 默认淡化处理，避免未选中状态下彩色图标与灰色标题不协调；
        // 悬浮或选中时恢复彩色，交互时才引人注意。
        filter: grayscale(1);
        opacity: 0.55;
        transition: filter var(--app-motion-fast) ease, opacity var(--app-motion-fast) ease;
    }

    :deep(.submenu_item:hover .submenu_source_icon),
    :deep(.submenu_item_active .submenu_source_icon) {
        filter: none;
        opacity: 1;
    }

    // 列表行统一栅格：左缘 inset-x + 图标槽 18px + 间距 8px → 文案列与主菜单文字对齐
    .session-list-row {
        display: flex;
        align-items: center;
        gap: var(--sidebar-icon-gap);
        padding: 0 8px 0 var(--sidebar-inset-x);
        min-width: 0;
        box-sizing: border-box;
    }

    .session-list-row__icon {
        flex: 0 0 var(--sidebar-icon-size);
        width: var(--sidebar-icon-size);
        height: var(--sidebar-icon-size);
        display: inline-flex;
        align-items: center;
        justify-content: center;
        flex-shrink: 0;
    }

    .session-list-row__body {
        flex: 1 1 auto;
        min-width: 0;
        overflow: hidden;
    }

    // 聊天区分组标题 / 会话行：与「聊天」节标题同列左对齐，不再预留图标槽
    .session-list-row--flat {
        padding-left: var(--sidebar-inset-x);
        gap: 0;
    }

    .session-list-loading {
        display: flex;
        align-items: center;
        min-height: 26px;
        color: var(--td-text-color-placeholder);
    }

    .timeline_header {
        font-family: var(--app-font-family);
        font-size: var(--app-text-xs);
        font-weight: 600;
        color: var(--td-text-color-disabled);
        padding-top: 4px;
        padding-bottom: 1px;
        margin-top: 0;
        line-height: 16px;
        user-select: none;
    }

    .timeline_header-label {
        white-space: nowrap;
    }

    // Stable filter control: always mounted and absolutely pinned to the list's
    // top-right so it visually sits on the first row (e.g. beside "近30天") and
    // never jumps when switching session type reloads a bucket. It overlays the
    // empty right side of the first header row, so it needs no reserved height.
    .session-list-scope-header {
        position: absolute;
        top: 2px;
        right: 8px;
        z-index: 2;
        display: flex;
        align-items: center;
        justify-content: flex-end;
        gap: 4px;
        max-width: calc(100% - var(--sidebar-inset-x) - 8px);

        :deep(.session-source-filter--inline) {
            flex: 0 1 auto;
            min-width: 0;
            max-width: 100%;
            opacity: 0;
            transition: opacity var(--app-motion-fast) ease;
        }
    }

    .session-batch-trigger {
        display: inline-flex;
        align-items: center;
        gap: 3px;
        height: 20px;
        padding: 0 6px;
        border: 0;
        border-radius: var(--app-radius-xs);
        background: transparent;
        color: var(--td-text-color-placeholder);
        font-family: var(--app-font-family);
        font-size: var(--app-text-xs);
        line-height: 1;
        white-space: nowrap;
        cursor: pointer;
        transition: background-color var(--app-motion-fast) ease, color var(--app-motion-fast) ease;

        &:hover,
        &:focus-visible {
            background: var(--td-bg-color-container-hover);
            color: var(--td-text-color-primary);
            outline: none;
        }

        &:focus-visible {
            box-shadow: 0 0 0 2px var(--td-brand-color-focus);
        }

        &.is-active {
            color: var(--td-brand-color);
            background: var(--td-brand-color-light);
        }
    }

    .submenu:hover .session-list-scope-header :deep(.session-source-filter--inline),
    .session-list-scope-header:hover :deep(.session-source-filter--inline),
    .session-list-scope-header:focus-within :deep(.session-source-filter--inline),
    .session-list-scope-header :deep(.session-source-filter--inline.session-source-filter--emphasized) {
        opacity: 1;
    }

    .submenu_item_p {
        padding: 0;
        box-sizing: border-box;
        min-width: 0;
        overflow: hidden;

        &.session-chat-row {
            margin-bottom: 1px;
        }

        &.session-chat-row .session-list-row {
            height: 34px;
            padding-right: 4px;
            border-radius: var(--app-radius-sm);
            transition: background var(--app-motion-fast) ease, color var(--app-motion-fast) ease;
        }

        &.session-chat-row--revealed {
            animation: session-fork-enter 280ms ease-out both;
        }

        &.session-chat-row:hover .session-list-row {
            background: var(--td-bg-color-container-hover);

            :deep(.menu-more) {
                color: var(--td-text-color-primary);
            }

        }

        &.session-chat-row--active .session-list-row {
            background: var(--td-bg-color-container-hover);

            :deep(.submenu_item) {
                color: var(--td-brand-color);
            }

            :deep(.menu-more) {
                color: var(--td-text-color-primary);
            }
        }

        &.session-chat-row--selected .session-list-row {
            background: color-mix(in srgb, var(--td-brand-color) 5%, transparent);
        }
    }

    // SessionSidebarRow 为子组件，需 :deep 才能让标题省略号生效
    :deep(.submenu_item) {
        cursor: pointer;
        display: flex;
        align-items: center;
        color: var(--td-text-color-primary);
        font-weight: 400;
        font-size: var(--app-text-base);
        line-height: 20px;
        height: 100%;
        width: 100%;
        padding: 0;
        position: relative;
        min-width: 0;
        background: transparent;

        .submenu_title {
            display: flex;
            align-items: center;
            flex: 1 1 auto;
            min-width: 0;
            overflow: hidden;
        }

        .submenu_title-text {
            flex: 1 1 auto;
            min-width: 0;
            overflow: hidden;
            white-space: nowrap;
            text-overflow: ellipsis;
        }

        .menu-more-wrap {
            transition: opacity var(--app-motion-base) ease;
            flex-shrink: 0;
        }

        .menu-more {
            display: inline-block;
            font-weight: bold;
            color: var(--td-brand-color);
        }

        .submenu_title--batch {
            margin-left: 4px;
        }

        &.submenu_item_batch {
            padding-left: 0;
        }
    }

    :deep(.submenu_item_batch) {
        cursor: pointer;
        user-select: none;
    }

    .batch-checkbox {
        flex-shrink: 0;
    }

}

.batch-inline-footer {
    flex-shrink: 0;
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: 6px;
    padding: 8px 10px;
    border-top: 1px solid var(--td-component-stroke);
    background: var(--td-bg-color-container);

    .batch-footer-left {
        display: flex;
        align-items: center;
        gap: 6px;
        min-width: 0;
        font-size: var(--app-text-sm);
        color: var(--td-text-color-secondary);
    }

    .batch-footer-count {
        font-size: var(--app-text-xs);
        color: var(--td-text-color-placeholder);
        white-space: nowrap;
    }

    .batch-footer-right {
        display: flex;
        align-items: center;
        gap: 4px;
        margin-left: auto;
    }
}

.menu_item-box {
    display: flex;
    align-items: center;
    width: 100%;
    position: relative;
}

/* Empty state when there are no sessions. */
.submenu_empty {
    padding: 24px 14px;
    text-align: center;
    font-size: var(--app-text-sm);
    color: var(--td-text-color-placeholder);
    user-select: none;
}

// 顶部 logo_row 右侧的图标按钮组（搜索 + 折叠），与折叠按钮风格一致
.logo_actions {
    display: flex;
    align-items: center;
    gap: 2px;
    flex-shrink: 0;
}

.header-icon-btn {
    display: flex;
    align-items: center;
    justify-content: center;
    width: 28px;
    height: 28px;
    flex-shrink: 0;
    cursor: pointer;
    border-radius: var(--app-radius-sm);
    color: var(--td-text-color-secondary);
    transition: background-color var(--app-motion-base) ease;
    box-sizing: border-box;

    &:hover {
        background: var(--td-bg-color-container-hover);
    }

    &.is-active {
        background: var(--td-bg-color-container-hover);
        color: var(--td-brand-color);
    }

    .header-icon-img {
        width: 18px;
        height: 18px;
        display: block;
    }
}

// 深色 tooltip 内容：标签 + 浅灰快捷键内联
.cmdk-tip {
    display: inline-flex;
    align-items: center;
    gap: 8px;
    white-space: nowrap;

    .cmdk-tip-label {
        font-size: var(--app-text-md);
    }

    .cmdk-tip-keys {
        font-size: var(--app-text-md);
        opacity: 0.6;
        letter-spacing: 0.5px;
    }
}

.menu-toolbox-stack {
    display: inline-flex;
    align-items: center;
    flex-shrink: 0;
    margin-left: auto;
}

.menu-toolbox-stack__item {
    position: relative;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    width: 20px;
    height: 20px;
    box-sizing: border-box;
    border: 1px solid var(--td-component-stroke);
    border-radius: 50%;
    background: var(--td-bg-color-container);
    color: var(--td-text-color-secondary);
    rotate: var(--stack-rotate, 0deg);
    --stack-spring: cubic-bezier(0.34, 1.56, 0.64, 1);
    animation: menu-toolbox-stack-in 420ms var(--stack-spring) both;
    animation-delay: var(--stack-delay, 0ms);
    transition:
        margin var(--app-motion-slow) var(--stack-spring),
        rotate var(--app-motion-slow) var(--stack-spring),
        translate var(--app-motion-slow) var(--stack-spring),
        color var(--app-motion-base) ease,
        box-shadow var(--app-motion-base) ease;
    transition-delay: var(--stack-delay, 0ms);

    & + & {
        margin-left: -6px;
    }

    &:nth-child(1) { z-index: 3; --stack-rotate: -10deg; }
    &:nth-child(2) { z-index: 2; --stack-delay: 50ms; }
    &:nth-child(3) { z-index: 1; --stack-rotate: 10deg; --stack-delay: 100ms; }
}

.menu-toolbox-stack__status {
    position: absolute;
    right: -1px;
    bottom: -1px;
    width: 6px;
    height: 6px;
    border-radius: var(--app-radius-pill);
    box-shadow: 0 0 0 1.5px var(--td-bg-color-container);

    &.is-connected {
        background: var(--td-success-color);
    }

    &.is-offline {
        background: var(--td-warning-color);
    }
}

@keyframes menu-toolbox-stack-in {
    from {
        opacity: 0;
        scale: 0.4;
    }
}

.menu_item:hover .menu-toolbox-stack__item {
    color: var(--td-text-color-primary);
    rotate: 0deg;
    translate: 0 -1px;
    box-shadow: 0 2px 6px rgba(0, 0, 0, 0.08);
}

.menu_item:hover .menu-toolbox-stack__item + .menu-toolbox-stack__item {
    margin-left: 3px;
}

@media (prefers-reduced-motion: reduce) {
    .menu-toolbox-stack__item {
        animation: none;
        transition: color var(--app-motion-base) ease;
    }
}

.menu-pending-badge {
    min-width: 18px;
    height: 18px;
    padding: 0 5px;
    margin-left: 6px;
    border-radius: 9px;
    background: rgba(250, 173, 20, 0.2);
    color: var(--td-warning-color);
    font-size: var(--app-text-sm);
    font-weight: 600;
    line-height: 18px;
    text-align: center;
    flex-shrink: 0;
}

.menu_box {
    position: relative;
}

@keyframes session-fork-enter {
    from { opacity: 0; transform: translateX(-10px); }
    to { opacity: 1; transform: translateX(0); }
}

@media (prefers-reduced-motion: reduce) {
    .aside_box .submenu_item_p.session-chat-row--revealed {
        animation: none;
    }
}
</style>
<style lang="less">
// Dark mode: invert dark logo to light
html[theme-mode="dark"] .aside_box .logo_box .logo {
    filter: invert(1) hue-rotate(180deg);
}

// Dark mode: 滚动条在深色背景下需要更亮的颜色才看得见
html[theme-mode="dark"] .aside_box .menu_top:hover {
    scrollbar-color: rgba(255, 255, 255, 0.22) transparent;
}

html[theme-mode="dark"] .aside_box .menu_top:hover::-webkit-scrollbar-thumb {
    background-color: rgba(255, 255, 255, 0.22);
}

html[theme-mode="dark"] .aside_box .menu_top::-webkit-scrollbar-thumb:hover {
    background-color: rgba(255, 255, 255, 0.38);
}

// Dark mode: invert the top search icon button image to match text color
html[theme-mode="dark"] .aside_box .header-icon-img {
    filter: invert(1);
    opacity: 0.55;
}

html[theme-mode="dark"] .aside_box .header-icon-btn:hover .header-icon-img {
    opacity: 0.9;
}

// Dark mode: make SVG icons match text color (loaded via <img>, currentColor won't work)
html[theme-mode="dark"] .aside_box .menu_icon img.icon {
    filter: invert(1);
    opacity: 0.55;
}

// Hover state: brighter icon like text
html[theme-mode="dark"] .aside_box .menu_item:hover .menu_icon img.icon {
    opacity: 0.9;
}

// menu_item_c_active: text is primary, so icon should match
html[theme-mode="dark"] .aside_box .menu_item_c_active .menu_icon img.icon {
    opacity: 0.9;
}

// Active (green) icons should not be inverted
html[theme-mode="dark"] .aside_box .menu_item_active .menu_icon img.icon {
    filter: none;
    opacity: 1;
}

// 下拉菜单样式已统一至 @/assets/dropdown-menu.less

// 退出登录确认框样式
:deep(.t-popconfirm) {
    .t-popconfirm__content {
        background: var(--td-bg-color-container);
        border: 1px solid var(--td-component-stroke);
        border-radius: var(--app-radius-sm);
        box-shadow: var(--td-shadow-3);
        padding: 12px 16px;
        font-size: var(--app-text-base);
        color: var(--td-text-color-primary);
        max-width: 200px;
    }

    .t-popconfirm__arrow {
        border-bottom-color: var(--td-component-stroke);
    }

    .t-popconfirm__arrow::after {
        border-bottom-color: var(--td-bg-color-container);
    }

    .t-popconfirm__buttons {
        margin-top: 8px;
        display: flex;
        justify-content: flex-end;
        gap: 8px;
    }

    .t-button--variant-outline {
        border-color: var(--td-component-border);
        color: var(--td-text-color-secondary);
    }

    .t-button--theme-danger {
        background-color: var(--td-error-color);
        border-color: var(--td-error-color);
    }

    .t-button--theme-danger:hover {
        background-color: var(--td-error-color);
        border-color: var(--td-error-color);
    }
}
</style>
