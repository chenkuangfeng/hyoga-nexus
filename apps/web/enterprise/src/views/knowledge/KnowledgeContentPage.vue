<script setup lang="ts">
import KnowledgeGraphBrowser from '@nexus-web/core/components/knowledge/KnowledgeGraphBrowser.vue'
/** 企业知识库内容维护页：按库类型管理文档、FAQ 条目或 Wiki 页面。 */
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { DialogPlugin, MessagePlugin } from 'tdesign-vue-next'
import { useAuthStore } from '@nexus-web/core/stores/auth'
import KbFolderTree from '@nexus-web/core/components/knowledge/documents/KbFolderTree.vue'
import KbDocumentLayout from '@nexus-web/core/components/knowledge/documents/KbDocumentLayout.vue'
import KbDocumentToolbar from '@nexus-web/core/components/knowledge/documents/KbDocumentToolbar.vue'
import DocumentListView from '@nexus-web/core/components/knowledge/documents/DocumentListView.vue'
import DocumentCardView from '@nexus-web/core/components/knowledge/documents/DocumentCardView.vue'
import EmptyKnowledge from '@nexus-web/core/components/knowledge/documents/EmptyKnowledge.vue'
import { useDocumentViewMode } from '@nexus-web/core/components/knowledge/documents/useDocumentViewMode'
import type { DocumentAction, HostDocumentAction } from '@nexus-web/core/components/knowledge/documents/documentActions'
import KbUploadSourceDropdown from '@nexus-web/core/components/knowledge/documents/KbUploadSourceDropdown.vue'
import UploadConfirmDialog from '@nexus-web/core/components/knowledge/documents/UploadConfirmDialog.vue'
import { buildFolderOptions, buildUploadFileName, childFolders, folderPathExists } from '@nexus-web/core/components/knowledge/documents/folderTree'
import type { UploadConfirmResult } from '@nexus-web/core/components/knowledge/documents/uploadConfirm'
import type { KnowledgeFolderTree } from '@nexus-web/core/api/knowledge-base/index'
import { useEnterpriseContext } from '../../stores/context'
import { listEnterpriseKnowledgeBases, type EnterpriseKnowledgeBase } from '@nexus-web/core/api/enterprise-knowledge'
import {
  deleteEnterpriseFaqEntry, deleteEnterpriseKnowledgeDocument, deleteEnterpriseWikiPage, downloadEnterpriseKnowledgeDocument,
  getEnterpriseWikiPage, listEnterpriseFaqEntries, listEnterpriseKnowledgeDocuments, listEnterpriseKnowledgeFolders, listEnterpriseWikiPages,
  createEnterpriseKnowledgeFolder, renameEnterpriseKnowledgeFolder,
  retryEnterpriseKnowledgeDocument, saveEnterpriseFaqEntry, saveEnterpriseWikiPage, uploadEnterpriseKnowledgeDocument,
  type EnterpriseFaqEntry, type EnterpriseKnowledgeDocument, type EnterpriseWikiPage, type FaqEntryInput, type WikiPageInput,
} from '@nexus-web/core/api/enterprise-knowledge-content'

const route = useRoute(), router = useRouter(), auth = useAuthStore(), context = useEnterpriseContext(), { t } = useI18n()
const tenant = computed(() => String(auth.effectiveTenantId || ''))
const kbId = computed(() => String(route.params.kbId || ''))
const canManage = computed(() => context.can('enterprise_kbs:manage'))
const knowledgeBase = ref<EnterpriseKnowledgeBase | null>(null)
const knowledgeBases = ref<EnterpriseKnowledgeBase[]>([])
const knowledgeOptions = computed(() => knowledgeBases.value.map(row => ({
  value: row.id, content: row.name, active: row.id === kbId.value,
})))
const loading = ref(false), working = ref(false), error = ref(''), ready = ref(false)
const keyword = ref(''), page = ref(1), pageSize = 20, total = ref(0)
const documents = ref<EnterpriseKnowledgeDocument[]>([]), faqEntries = ref<EnterpriseFaqEntry[]>([]), wikiPages = ref<EnterpriseWikiPage[]>([])
const uploadLabel = ref(''), uploadPercent = ref(0), uploadIndex = ref(0), uploadTotal = ref(0)
const pendingUpload = ref<File[] | null>(null)
const folderTree = ref<KnowledgeFolderTree | null>(null), folder = ref(''), folderLoading = ref(false)
const folderOptions = computed(() => buildFolderOptions(folderTree.value?.folders ?? []))
const viewMode = useDocumentViewMode()
const documentQuery = ref('')
const subFolders = computed(() => documentQuery.value ? [] : childFolders(folderTree.value, folder.value))
const documentsById = computed(() => new Map(documents.value.map(row => [row.id, row])))
const documentItems = computed(() => documents.value.map(row => ({
  id: row.id,
  file_name: row.filename,
  file_type: row.file_type,
  folder_path: row.folder_path,
  file_size: row.latest_version?.size ?? row.current_version?.size,
  type: 'file',
  source: 'upload',
  channel: 'web',
  parse_status: row.parse_status,
  summary_status: row.summary ? 'completed' : 'none',
  description: row.summary ?? undefined,
  error_message: row.latest_version?.error_message ?? undefined,
  updated_at: row.updated_at,
})))
const folderCollapsed = ref(false), wikiTab = ref('pages')
const graphView = ref(false)
const contentTab = computed(() => graphView.value ? 'entity-graph'
  : knowledgeBase.value?.type === 'wiki' ? wikiTab.value : 'documents')
const showContentTabs = computed(() => ready.value && !!knowledgeBase.value
  && (knowledgeBase.value.type === 'wiki' || !!knowledgeBase.value.graph_enabled))
const documentMode = computed(() => knowledgeBase.value?.type === 'document'
  || (knowledgeBase.value?.type === 'wiki' && wikiTab.value === 'documents'))
let rowsRequest = 0, foldersRequest = 0
const faqDialog = ref(false), faqSaving = ref(false), faqEditId = ref<string | null>(null)
const faqForm = ref({ standardQuestion: '', answers: '', similarQuestions: '', negativeQuestions: '', category: '', tagId: null as string | null, strategy: 'all' as 'all' | 'first', enabled: true, recommended: false })
const wikiDialog = ref(false), wikiLoading = ref(false), wikiSaving = ref(false), wikiEditSlug = ref<string | null>(null)
const wikiForm = ref({ slug: '', title: '', pageType: 'concept', status: 'published', summary: '', content: '', version: 0 })
let epoch = 0, confirmation: ReturnType<typeof DialogPlugin.confirm> | undefined
const pageCount = computed(() => Math.max(1, Math.ceil(total.value / pageSize)))
const statusLabel = (state: string) => t(`adminKnowledge.content.states.${state}`, state)

/** 只切换到当前企业目录中已确认可管理的知识库。 */
function switchKnowledgeBase({ value }: { value?: unknown }) {
  if (typeof value !== 'string' || value === kbId.value || !knowledgeBases.value.some(row => row.id === value)) return
  void router.push(`/knowledge/${encodeURIComponent(value)}/content`)
}

function reset() {
  epoch++; confirmation?.hide(); confirmation = undefined
  knowledgeBase.value = null; knowledgeBases.value = []; loading.value = false; working.value = false; error.value = ''; ready.value = false
  page.value = 1; total.value = 0; documents.value = []; faqEntries.value = []; wikiPages.value = []
  folderTree.value = null; folder.value = ''; folderLoading.value = false; folderCollapsed.value = false; wikiTab.value = 'pages'; graphView.value = false
  documentQuery.value = keyword.value.trim()
  pendingUpload.value = null; uploadLabel.value = ''; uploadPercent.value = 0; uploadIndex.value = 0; uploadTotal.value = 0
  faqDialog.value = false; faqSaving.value = false; faqEditId.value = null
  wikiDialog.value = false; wikiLoading.value = false; wikiSaving.value = false; wikiEditSlug.value = null
}
function currentScope(current: number, scope: string, user: string, id: string) {
  return current === epoch && scope === tenant.value && user === String(auth.user?.id || '') && id === kbId.value && canManage.value
}
async function loadRows(current: number, scope: string, user: string, id: string) {
  if (!knowledgeBase.value) return
  const request = ++rowsRequest
  const active = () => request === rowsRequest && currentScope(current, scope, user, id)
  error.value = ''; loading.value = true
  try {
    const offset = (page.value - 1) * pageSize, query = keyword.value.trim()
    if (knowledgeBase.value.type === 'faq') {
      const result = await listEnterpriseFaqEntries(scope, id, query, offset, pageSize)
      if (!active()) return
      faqEntries.value = result.items; total.value = result.total
    } else if (knowledgeBase.value.type === 'wiki' && !documentMode.value) {
      const result = await listEnterpriseWikiPages(scope, id, query, page.value, pageSize)
      if (!active()) return
      wikiPages.value = result.items; total.value = result.total
    } else {
      const result = await listEnterpriseKnowledgeDocuments(scope, id, documentQuery.value, offset, pageSize, folder.value)
      if (!active()) return
      documents.value = result.items; total.value = result.total
    }
  } catch { if (active()) error.value = t('adminKnowledge.content.loadFailed') }
  finally { if (active()) loading.value = false }
}
async function load() {
  reset()
  const current = epoch, scope = tenant.value, user = String(auth.user?.id || ''), id = kbId.value
  if (!scope || !id || !canManage.value) { error.value = t('adminKnowledge.content.denied'); return }
  loading.value = true
  try {
    const rows = await listEnterpriseKnowledgeBases(scope)
    if (!currentScope(current, scope, user, id)) return
    const selected = rows.find(row => row.id === id && row.tenant_id === scope && row.can_manage)
    if (!selected) { error.value = t('adminKnowledge.content.denied'); return }
    knowledgeBases.value = rows.filter(row => row.tenant_id === scope && row.can_manage)
    knowledgeBase.value = selected; ready.value = true
    await Promise.all([loadRows(current, scope, user, id), refreshFolders()])
  } catch { if (currentScope(current, scope, user, id)) error.value = t('adminKnowledge.content.loadFailed') }
  finally { if (currentScope(current, scope, user, id)) loading.value = false }
}
function refreshSearch() {
  documentQuery.value = keyword.value.trim()
  page.value = 1
  void loadRows(epoch, tenant.value, String(auth.user?.id || ''), kbId.value)
}
function goToPage(next: number) { if (next < 1 || next > pageCount.value || next === page.value) return; page.value = next; void loadRows(epoch, tenant.value, String(auth.user?.id || ''), kbId.value) }
async function refreshFolders() {
  if (!documentMode.value) return
  const request = ++foldersRequest
  const current = epoch, scope = tenant.value, user = String(auth.user?.id || ''), id = kbId.value
  const active = () => request === foldersRequest && currentScope(current, scope, user, id)
  folderLoading.value = true
  try {
    const tree = await listEnterpriseKnowledgeFolders(scope, id)
    if (!active()) return
    folderTree.value = tree
    if (folder.value && !folderPathExists(tree.folders, folder.value)) selectFolder('')
  } catch {
    if (active()) folderTree.value = null
  } finally {
    if (active()) folderLoading.value = false
  }
}

function selectFolder(path: string) {
  if (working.value || folder.value === path) return
  folder.value = path
  refreshSearch()
}

async function createFolder(path: string) {
  const current = epoch, scope = tenant.value, user = String(auth.user?.id || ''), id = kbId.value
  const created = await createEnterpriseKnowledgeFolder(scope, id, path)
  if (!currentScope(current, scope, user, id)) return
  await refreshFolders()
  if (currentScope(current, scope, user, id)) selectFolder(created)
}

async function renameFolder({ from, to }: { from: string; to: string }) {
  const current = epoch, scope = tenant.value, user = String(auth.user?.id || ''), id = kbId.value
  if (working.value) return
  try {
    await renameEnterpriseKnowledgeFolder(scope, id, from, to)
    if (!currentScope(current, scope, user, id)) return
    if (folder.value === from || folder.value.startsWith(from + '/')) {
      folder.value = to + folder.value.slice(from.length)
    }
    await refreshFolders()
    if (currentScope(current, scope, user, id)) refreshSearch()
  } catch {
    if (currentScope(current, scope, user, id)) error.value = t('knowledgeBase.folderTree.renameFailed')
  }
}

function selectContentTab(value: unknown) {
  if (working.value || value === contentTab.value) return
  if (value === 'entity-graph' && knowledgeBase.value?.graph_enabled) {
    graphView.value = true
    pendingUpload.value = null
    return
  }
  if (value !== 'pages' && value !== 'documents') return
  graphView.value = false
  if (knowledgeBase.value?.type !== 'wiki' || value === wikiTab.value) return
  pendingUpload.value = null
  wikiTab.value = value
  keyword.value = ''
  refreshSearch()
  void refreshFolders()
}

function openUploadConfirmation(files: File[]) {
  if (!files.length || !ready.value || !canManage.value || !documentMode.value || working.value || pendingUpload.value) return
  pendingUpload.value = files
}

async function uploadFiles(result: UploadConfirmResult) {
  if (!pendingUpload.value || result.mode !== 'file' || !result.files?.length || !knowledgeBase.value
    || !canManage.value || !documentMode.value || working.value) return
  const { files, targetFolder = '' } = result
  pendingUpload.value = null
  const current = epoch, scope = tenant.value, user = String(auth.user?.id || ''), id = knowledgeBase.value.id
  const failed: string[] = []
  working.value = true; let uploaded = 0, deduplicated = 0
  uploadTotal.value = files.length; uploadIndex.value = 0
  for (const [index, file] of files.entries()) {
    if (!currentScope(current, scope, user, id)) break
    uploadIndex.value = index; uploadLabel.value = file.name; uploadPercent.value = 0
    try {
      const result = await uploadEnterpriseKnowledgeDocument(scope, id, file, (loaded, totalBytes) => {
        if (currentScope(current, scope, user, id)) uploadPercent.value = Math.min(100, Math.floor(loaded / totalBytes * 100))
      }, buildUploadFileName(file, targetFolder))
      if (!currentScope(current, scope, user, id)) return
      uploaded++; if (result.deduplicated) deduplicated++
    } catch { failed.push(file.name) }
    uploadIndex.value = index + 1
  }
  if (!currentScope(current, scope, user, id)) return
  working.value = false; uploadLabel.value = ''; uploadPercent.value = 0; uploadIndex.value = 0; uploadTotal.value = 0; page.value = 1
  if (uploaded) void MessagePlugin.success(t('adminKnowledge.content.uploaded', { count: uploaded, deduplicated }))
  await Promise.all([loadRows(current, scope, user, id), refreshFolders()])
  if (failed.length && currentScope(current, scope, user, id)) {
    error.value = t('adminKnowledge.content.uploadFailed', { name: failed.join('、') })
  }
}
function download(row: EnterpriseKnowledgeDocument) {
  if (working.value || !knowledgeBase.value) return
  const current = epoch, scope = tenant.value, user = String(auth.user?.id || ''), id = knowledgeBase.value.id
  working.value = true
  void downloadEnterpriseKnowledgeDocument(scope, row.id).then(blob => {
    if (!currentScope(current, scope, user, id)) return
    const url = URL.createObjectURL(blob), anchor = document.createElement('a')
    anchor.href = url; anchor.download = row.filename; anchor.click(); window.setTimeout(() => URL.revokeObjectURL(url), 0)
  }).catch(() => { if (currentScope(current, scope, user, id)) error.value = t('adminKnowledge.content.downloadFailed') })
    .finally(() => { if (currentScope(current, scope, user, id)) working.value = false })
}
/** Project the valid enterprise operations into the shared document menu. */
function documentActions(id: string): HostDocumentAction[] {
  const row = documentsById.value.get(id)
  if (!row || working.value) return []
  const actions: HostDocumentAction[] = []
  if (row.latest_version || row.current_version) actions.push('download')
  if (row.latest_version?.state === 'failed') actions.push('retry')
  if (row.latest_version?.state === 'ready') actions.push('reparse')
  actions.push('delete')
  return actions
}
function actOnDocument(action: DocumentAction, { id }: { id: string }) {
  const row = documentsById.value.get(id)
  if (!row || !canManage.value || !documentMode.value || working.value) return
  if (action === 'download' && (row.latest_version || row.current_version)) download(row)
  if ((action === 'retry' && row.latest_version?.state === 'failed')
    || (action === 'reparse' && row.latest_version?.state === 'ready')) retryDocument(row)
  if (action === 'delete') confirmDelete('document', row)
}
function confirmDelete(kind: 'document' | 'faq' | 'wiki', item: EnterpriseKnowledgeDocument | EnterpriseFaqEntry | EnterpriseWikiPage) {
  if (working.value || !knowledgeBase.value || (kind === 'wiki' && ['index', 'log'].includes((item as EnterpriseWikiPage).page_type))) return
  const name = kind === 'document' ? (item as EnterpriseKnowledgeDocument).filename : kind === 'faq' ? (item as EnterpriseFaqEntry).standard_question : (item as EnterpriseWikiPage).title
  const current = epoch, scope = tenant.value, user = String(auth.user?.id || ''), id = knowledgeBase.value.id
  let dialog: ReturnType<typeof DialogPlugin.confirm>
  dialog = DialogPlugin.confirm({ header: t('adminKnowledge.content.deleteTitle'), body: t('adminKnowledge.content.deleteConfirm', { name }), theme: 'danger',
    onConfirm: async () => {
      if (confirmation !== dialog) return
      dialog.hide(); confirmation = undefined
      if (!currentScope(current, scope, user, id) || working.value) return
      working.value = true; error.value = ''
      try {
        if (kind === 'document') await deleteEnterpriseKnowledgeDocument(scope, item.id)
        else if (kind === 'faq') await deleteEnterpriseFaqEntry(scope, id, item.id)
        else await deleteEnterpriseWikiPage(scope, id, (item as EnterpriseWikiPage).slug)
        if (!currentScope(current, scope, user, id)) return
        void MessagePlugin.success(t('adminKnowledge.content.deleted'))
        await Promise.all([loadRows(current, scope, user, id), refreshFolders()])
        if (page.value > pageCount.value) { page.value = pageCount.value; await loadRows(current, scope, user, id) }
      } catch { if (currentScope(current, scope, user, id)) error.value = t('adminKnowledge.content.deleteFailed') }
      finally { if (currentScope(current, scope, user, id)) working.value = false }
    }, onClose: () => { dialog.hide(); if (confirmation === dialog) confirmation = undefined },
  })
  confirmation = dialog
}
function retryDocument(row: EnterpriseKnowledgeDocument) {
  if (working.value || !knowledgeBase.value) return
  const current = epoch, scope = tenant.value, user = String(auth.user?.id || ''), id = knowledgeBase.value.id
  let dialog: ReturnType<typeof DialogPlugin.confirm>
  dialog = DialogPlugin.confirm({ header: t('adminKnowledge.content.reindexTitle'), body: t('adminKnowledge.content.reindexConfirm', { name: row.filename }),
    onConfirm: async () => {
      if (confirmation !== dialog) return
      dialog.hide(); confirmation = undefined
      if (!currentScope(current, scope, user, id) || working.value) return
      working.value = true; error.value = ''
      try { await retryEnterpriseKnowledgeDocument(scope, row.id); if (!currentScope(current, scope, user, id)) return; void MessagePlugin.success(t('adminKnowledge.content.reindexQueued')); await loadRows(current, scope, user, id) }
      catch { if (currentScope(current, scope, user, id)) error.value = t('adminKnowledge.content.reindexFailed') }
      finally { if (currentScope(current, scope, user, id)) working.value = false }
    }, onClose: () => { dialog.hide(); if (confirmation === dialog) confirmation = undefined },
  })
  confirmation = dialog
}
function blankFaq() { faqEditId.value = null; faqForm.value = { standardQuestion: '', answers: '', similarQuestions: '', negativeQuestions: '', category: '', tagId: null, strategy: 'all', enabled: true, recommended: false }; faqDialog.value = true }
function editFaq(row: EnterpriseFaqEntry) { faqEditId.value = row.id; faqForm.value = { standardQuestion: row.standard_question, answers: row.answers.join('\n'), similarQuestions: row.similar_questions.join('\n'), negativeQuestions: row.negative_questions.join('\n'), category: row.category, tagId: row.tag_id, strategy: row.answer_strategy, enabled: row.is_enabled, recommended: row.is_recommended }; faqDialog.value = true }
function lines(value: string) { return value.split(/\r?\n/).map(item => item.trim()).filter(Boolean) }
async function saveFaq() {
  if (!knowledgeBase.value || faqSaving.value) return
  const input: FaqEntryInput = { standard_question: faqForm.value.standardQuestion, answers: lines(faqForm.value.answers), similar_questions: lines(faqForm.value.similarQuestions), negative_questions: lines(faqForm.value.negativeQuestions), category: faqForm.value.category, tag_id: faqForm.value.tagId, answer_strategy: faqForm.value.strategy, is_enabled: faqForm.value.enabled, is_recommended: faqForm.value.recommended }
  if (!input.standard_question.trim() || !input.answers.length) { error.value = t('adminKnowledge.content.faqRequired'); return }
  const current = epoch, scope = tenant.value, user = String(auth.user?.id || ''), id = knowledgeBase.value.id
  faqSaving.value = true; error.value = ''
  try { await saveEnterpriseFaqEntry(scope, id, input, faqEditId.value || undefined); if (!currentScope(current, scope, user, id)) return; faqDialog.value = false; void MessagePlugin.success(t('adminKnowledge.content.faqSaved')); await loadRows(current, scope, user, id) }
  catch { if (currentScope(current, scope, user, id)) error.value = t('adminKnowledge.content.faqSaveFailed') }
  finally { if (currentScope(current, scope, user, id)) faqSaving.value = false }
}
function blankWiki() { wikiEditSlug.value = null; wikiForm.value = { slug: '', title: '', pageType: 'concept', status: 'published', summary: '', content: '', version: 0 }; wikiDialog.value = true }
async function editWiki(row: EnterpriseWikiPage) {
  if (wikiLoading.value) return
  const current = epoch, scope = tenant.value, user = String(auth.user?.id || ''), id = row.knowledge_base_id
  wikiLoading.value = true; error.value = ''
  try { const detail = await getEnterpriseWikiPage(scope, id, row.slug); if (!currentScope(current, scope, user, id)) return; wikiEditSlug.value = row.slug; wikiForm.value = { slug: detail.slug, title: detail.title, pageType: detail.page_type, status: detail.status, summary: detail.summary, content: detail.content, version: detail.version }; wikiDialog.value = true }
  catch { if (currentScope(current, scope, user, id)) error.value = t('adminKnowledge.content.wikiLoadFailed') }
  finally { if (currentScope(current, scope, user, id)) wikiLoading.value = false }
}
async function saveWiki() {
  if (!knowledgeBase.value || wikiSaving.value) return
  if (!wikiForm.value.title.trim() || !wikiForm.value.slug.trim()) { error.value = t('adminKnowledge.content.wikiRequired'); return }
  const current = epoch, scope = tenant.value, user = String(auth.user?.id || ''), id = knowledgeBase.value.id
  const input: WikiPageInput = { slug: wikiForm.value.slug, title: wikiForm.value.title, page_type: wikiForm.value.pageType, status: wikiForm.value.status, summary: wikiForm.value.summary, content: wikiForm.value.content, ...(wikiEditSlug.value ? { version: wikiForm.value.version } : {}) }
  wikiSaving.value = true; error.value = ''
  try { await saveEnterpriseWikiPage(scope, id, input, wikiEditSlug.value || undefined); if (!currentScope(current, scope, user, id)) return; wikiDialog.value = false; void MessagePlugin.success(t('adminKnowledge.content.wikiSaved')); await loadRows(current, scope, user, id) }
  catch (failure) {
    const code = failure && typeof failure === 'object' && 'error' in failure && failure.error && typeof failure.error === 'object' && 'code' in failure.error ? failure.error.code : undefined
    if (currentScope(current, scope, user, id)) error.value = code === 'conflict' ? t('adminKnowledge.content.wikiConflict') : t('adminKnowledge.content.wikiSaveFailed')
  }
  finally { if (currentScope(current, scope, user, id)) wikiSaving.value = false }
}
watch([tenant, () => auth.user?.id, () => context.revision, canManage, kbId], () => { void load() }, { immediate: true, flush: 'sync' })
watch(keyword, (value, _previous, onCleanup) => {
  if (!documentMode.value || !ready.value || value.trim() === documentQuery.value) return
  const current = epoch
  const timer = window.setTimeout(() => {
    if (current === epoch && documentMode.value && keyword.value.trim() !== documentQuery.value) refreshSearch()
  }, 300)
  onCleanup(() => window.clearTimeout(timer))
})
onBeforeUnmount(reset)
</script>

<template>
  <section class="knowledge-content-page" :class="{ 'document-mode': documentMode && !graphView }">
    <header class="document-header">
      <div class="document-header-title">
        <div class="document-title-row">
          <nav :aria-label="t('adminKnowledge.content.title')">
            <h2 class="document-breadcrumb">
              <RouterLink class="breadcrumb-link" to="/knowledge">{{ t('consoleLayout.knowledgeManagement') }}</RouterLink>
              <t-icon name="chevron-right" class="breadcrumb-separator" aria-hidden="true" />
              <t-dropdown v-if="knowledgeBase" :options="knowledgeOptions" trigger="click" placement="bottom-left" @click="switchKnowledgeBase">
                <button type="button" class="breadcrumb-link breadcrumb-current" aria-haspopup="true">
                  <span>{{ knowledgeBase.name }}</span><t-icon name="chevron-down" size="16px" aria-hidden="true" />
                </button>
              </t-dropdown>
              <span v-else>{{ t('adminKnowledge.content.title') }}</span>
            </h2>
          </nav>
          <template v-if="showContentTabs">
            <t-icon name="chevron-right" class="breadcrumb-separator" aria-hidden="true" />
            <div class="kb-view-tabs" role="tablist" :aria-label="t('knowledgeEditor.wikiBrowser.viewTabs')">
              <button v-if="knowledgeBase?.type === 'wiki'" type="button" role="tab" class="kb-view-tab"
                :class="{ active: contentTab === 'pages' }" :aria-selected="contentTab === 'pages'"
                :disabled="working" @click="selectContentTab('pages')">
                <t-icon name="book-open" size="16px" aria-hidden="true" />
                <span>{{ t('adminKnowledge.content.titleColumn') }}</span>
              </button>
              <button type="button" role="tab" class="kb-view-tab"
                :class="{ active: contentTab === 'documents' }" :aria-selected="contentTab === 'documents'"
                :disabled="working" @click="selectContentTab('documents')">
                <t-icon name="file" size="16px" aria-hidden="true" />
                <span>{{ t('knowledgeEditor.wikiBrowser.tabDocuments') }}</span>
              </button>
              <button v-if="knowledgeBase?.graph_enabled" type="button" role="tab" class="kb-view-tab"
                :class="{ active: contentTab === 'entity-graph' }" :aria-selected="contentTab === 'entity-graph'"
                :disabled="working" @click="selectContentTab('entity-graph')">
                <t-icon name="chart-bubble" size="16px" aria-hidden="true" />
                <span>{{ t('knowledgeEditor.sidebar.graph') }}</span>
              </button>
            </div>
          </template>
        </div>
        <p v-if="knowledgeBase?.description" class="document-subtitle">{{ knowledgeBase.description }}</p>
        <p v-if="knowledgeBase?.type === 'wiki'" class="document-hint">
          <t-icon name="info-circle" class="document-hint__icon" aria-hidden="true" />
          <span>{{ t('adminKnowledge.content.wikiSourceHint') }}</span>
        </p>
      </div>
    </header>
    <t-alert v-if="error" theme="error" :message="error" />
    <KnowledgeGraphBrowser v-if="graphView && knowledgeBase?.graph_enabled" :key="`${tenant}:${kbId}:${auth.user?.id}`"
      :tenant-id="tenant" :kb-id="kbId" :can-rebuild="canManage && knowledgeBase.can_manage" />
    <KbDocumentLayout v-else-if="ready && knowledgeBase && documentMode">
      <template #folders>
        <KbFolderTree v-if="ready && documentMode && !folderCollapsed" :tree="folderTree"
          :root-label="knowledgeBase?.name" :selected-path="folder" :loading="folderLoading"
          :can-edit="!working" :create-folder="createFolder" @select="selectFolder" @rename="renameFolder"
          @update:collapsed="folderCollapsed = $event" />
      </template>
      <div class="tag-content">
        <div class="doc-card-area">
          <KbDocumentToolbar v-model:keyword="keyword" v-model:view-mode="viewMode"
            :name="knowledgeBase.name" :path="folder" :tree-collapsed="folderCollapsed"
            :loading="loading" :filtering="!!documentQuery" @open-folder="selectFolder"
            @expand-tree="folderCollapsed = false" @search="refreshSearch">
            <template #count>
              {{ documentQuery
                ? t('knowledgeBase.folderTree.filteredCount', { count: total })
                : subFolders.length
                  ? t('knowledgeBase.folderTree.folderContentsCount', { folders: subFolders.length, documents: total })
                  : t('knowledgeBase.documentCount', { count: total }) }}
            </template>
            <template #controls>
              <t-button variant="outline" :disabled="working" :loading="loading"
                :aria-label="t('connectionUi.refresh')" @click="load">
                <template #icon><t-icon name="refresh" /></template>
              </t-button>
            </template>
            <template #upload>
              <KbUploadSourceDropdown :include-url="false" :disabled="working || !!pendingUpload"
                trigger-icon="add" :trigger-label="t('knowledgeBase.addDocument')" trigger-class="content-bar-icon-btn"
                @files="openUploadConfirmation" />
            </template>
          </KbDocumentToolbar>
          <div class="doc-scroll-container" :class="{ 'is-empty': !loading && !documentItems.length && !subFolders.length }">
            <t-loading v-if="loading && !documentItems.length" class="document-loading" />
            <template v-else-if="documentItems.length || subFolders.length">
              <DocumentListView v-if="viewMode === 'list'" :kb-id="kbId" :items="documentItems"
                :sub-folders="subFolders" :actions-for="documentActions" :can-edit="!working" :can-select="false"
                :show-folder-path="!!documentQuery" :loading="loading" @open-folder="selectFolder"
                @open="item => actOnDocument('download', item)" @action="actOnDocument" />
              <DocumentCardView v-else :kb-id="kbId" :items="documentItems" :sub-folders="subFolders"
                :actions-for="documentActions" :can-edit="!working" :show-folder-path="!!documentQuery"
                @open-folder="selectFolder" @open="item => actOnDocument('download', item)" @action="actOnDocument" />
            </template>
            <div v-else class="doc-empty-state">
              <p v-if="documentQuery">{{ t('knowledgeBase.folderTree.emptySearch') }}</p>
              <p v-else-if="folder">{{ t('knowledgeBase.folderTree.emptyFolder') }}</p>
              <EmptyKnowledge v-else />
            </div>
          </div>
          <footer v-if="pageCount > 1" class="pagination document-pagination">
            <t-button variant="outline" :disabled="page <= 1 || loading || working" @click="goToPage(page - 1)">{{ t('adminKnowledge.content.previous') }}</t-button>
            <span>{{ page }} / {{ pageCount }}</span>
            <t-button variant="outline" :disabled="page >= pageCount || loading || working" @click="goToPage(page + 1)">{{ t('adminKnowledge.content.next') }}</t-button>
          </footer>
        </div>
      </div>
    </KbDocumentLayout>
    <template v-else>
    <div v-if="ready && knowledgeBase" class="content-toolbar">
      <t-input v-model="keyword" class="content-search" clearable :placeholder="t('adminKnowledge.content.search')" :aria-label="t('adminKnowledge.content.search')" @enter="refreshSearch">
        <template #prefix-icon><t-icon name="search" size="16px" /></template>
      </t-input>
      <t-button variant="outline" :disabled="loading || working" @click="refreshSearch">{{ t('adminKnowledge.content.search') }}</t-button>
      <div class="content-actions">
        <t-button variant="outline" :loading="loading" :disabled="working" @click="load">
          <template #icon><t-icon name="refresh" /></template>{{ t('connectionUi.refresh') }}
        </t-button>
        <t-button v-if="knowledgeBase.type === 'faq'" theme="primary" :disabled="working" @click="blankFaq">
          <template #icon><t-icon name="add" /></template>{{ t('adminKnowledge.content.addFaq') }}
        </t-button>
        <t-button v-if="knowledgeBase.type === 'wiki' && !documentMode" variant="outline" :disabled="working" @click="blankWiki">
          <template #icon><t-icon name="add" /></template>{{ t('adminKnowledge.content.addWiki') }}
        </t-button>
      </div>
    </div>
    <t-button v-else-if="error && canManage" class="content-retry" variant="outline" :loading="loading" @click="load">{{ t('connectionUi.refresh') }}</t-button>
    <t-loading :loading="loading">
      <div v-if="knowledgeBase?.type === 'faq'" class="table-shell"><table><thead><tr><th>{{ t('adminKnowledge.content.question') }}</th><th>{{ t('adminKnowledge.content.answer') }}</th><th>{{ t('adminKnowledge.content.category') }}</th><th>{{ t('adminKnowledge.content.indexState') }}</th><th>{{ t('adminKnowledge.content.actions') }}</th></tr></thead><tbody><tr v-for="row in faqEntries" :key="row.id"><td>{{ row.standard_question }}</td><td>{{ row.answers.join(' / ') }}</td><td>{{ row.category || '—' }}</td><td><t-tag :theme="row.index_state === 'ready' ? 'success' : row.index_state === 'failed' ? 'danger' : 'warning'">{{ statusLabel(row.index_state) }}</t-tag></td><td class="row-actions"><t-button variant="text" :disabled="working" @click="editFaq(row)">{{ t('adminKnowledge.content.edit') }}</t-button><t-button variant="text" theme="danger" :disabled="working" @click="confirmDelete('faq', row)">{{ t('adminKnowledge.content.delete') }}</t-button></td></tr><tr v-if="!faqEntries.length && !loading"><td colspan="5" class="empty">{{ t('adminKnowledge.content.noFaq') }}</td></tr></tbody></table></div>
      <div v-else-if="knowledgeBase?.type === 'wiki' && !documentMode" class="table-shell"><table><thead><tr><th>{{ t('adminKnowledge.content.titleColumn') }}</th><th>{{ t('adminKnowledge.content.slug') }}</th><th>{{ t('adminKnowledge.content.wikiType') }}</th><th>{{ t('adminKnowledge.content.status') }}</th><th>{{ t('adminKnowledge.content.actions') }}</th></tr></thead><tbody><tr v-for="row in wikiPages" :key="row.id"><td>{{ row.title }}</td><td><code>{{ row.slug }}</code></td><td>{{ row.page_type }}</td><td>{{ row.status }}</td><td class="row-actions"><t-button variant="text" :disabled="working || ['index','log'].includes(row.page_type)" @click="editWiki(row)">{{ t('adminKnowledge.content.edit') }}</t-button><t-button variant="text" theme="danger" :disabled="working || ['index','log'].includes(row.page_type)" @click="confirmDelete('wiki', row)">{{ t('adminKnowledge.content.delete') }}</t-button></td></tr><tr v-if="!wikiPages.length && !loading"><td colspan="5" class="empty">{{ t('adminKnowledge.content.noWiki') }}</td></tr></tbody></table></div>

    </t-loading>
    <footer v-if="ready && total" class="pagination"><span>{{ t('adminKnowledge.content.total', { count: total }) }}</span><t-button variant="outline" :disabled="page <= 1 || loading || working" @click="goToPage(page - 1)">{{ t('adminKnowledge.content.previous') }}</t-button><span>{{ page }} / {{ pageCount }}</span><t-button variant="outline" :disabled="page >= pageCount || loading || working" @click="goToPage(page + 1)">{{ t('adminKnowledge.content.next') }}</t-button></footer>
    </template>
    <UploadConfirmDialog v-if="documentMode" :visible="!!pendingUpload" use-library-defaults :kb-info="knowledgeBase ?? undefined"
      :files="pendingUpload ?? undefined" :target-folder="folder" :folder-options="folderOptions"
      @confirm="uploadFiles" @update:visible="pendingUpload = null" />
    <t-dialog :visible="faqDialog" :header="t(faqEditId ? 'adminKnowledge.content.editFaq' : 'adminKnowledge.content.addFaq')" width="min(680px, calc(100vw - 24px))" :confirm-btn="{ content: t('adminKnowledge.content.save'), loading: faqSaving, disabled: faqSaving }" :cancel-btn="{ content: t('common.cancel'), disabled: faqSaving }" :close-btn="!faqSaving" :close-on-overlay-click="!faqSaving" @confirm="saveFaq" @close="!faqSaving && (faqDialog = false)">
      <div class="editor-form"><label>{{ t('adminKnowledge.content.question') }}<t-input v-model="faqForm.standardQuestion" maxlength="1000" /></label><label>{{ t('adminKnowledge.content.answers') }}<t-textarea v-model="faqForm.answers" :autosize="{ minRows: 3, maxRows: 8 }" :placeholder="t('adminKnowledge.content.answersHint')" /></label><label>{{ t('adminKnowledge.content.similarQuestions') }}<t-textarea v-model="faqForm.similarQuestions" :autosize="{ minRows: 2, maxRows: 5 }" /></label><label>{{ t('adminKnowledge.content.negativeQuestions') }}<t-textarea v-model="faqForm.negativeQuestions" :autosize="{ minRows: 2, maxRows: 5 }" /></label><label>{{ t('adminKnowledge.content.category') }}<t-input v-model="faqForm.category" maxlength="160" /></label><label>{{ t('adminKnowledge.content.answerStrategy') }}<t-select v-model="faqForm.strategy" :options="[{label:t('adminKnowledge.content.allAnswers'),value:'all'},{label:t('adminKnowledge.content.firstAnswer'),value:'first'}]" /></label><div class="checks"><t-checkbox v-model="faqForm.enabled">{{ t('adminKnowledge.content.enabled') }}</t-checkbox><t-checkbox v-model="faqForm.recommended">{{ t('adminKnowledge.content.recommended') }}</t-checkbox></div></div>
    </t-dialog>
    <t-dialog :visible="wikiDialog" :header="t(wikiEditSlug ? 'adminKnowledge.content.editWiki' : 'adminKnowledge.content.addWiki')" width="min(760px, calc(100vw - 24px))" :confirm-btn="{ content: t('adminKnowledge.content.save'), loading: wikiSaving, disabled: wikiSaving }" :cancel-btn="{ content: t('common.cancel'), disabled: wikiSaving }" :close-btn="!wikiSaving" :close-on-overlay-click="!wikiSaving" @confirm="saveWiki" @close="!wikiSaving && (wikiDialog = false)">
      <div class="editor-form"><label>{{ t('adminKnowledge.content.slug') }}<t-input v-model="wikiForm.slug" :disabled="!!wikiEditSlug" maxlength="200" /></label><label>{{ t('adminKnowledge.content.titleColumn') }}<t-input v-model="wikiForm.title" maxlength="300" /></label><div class="two-columns"><label>{{ t('adminKnowledge.content.wikiType') }}<t-select v-model="wikiForm.pageType" :options="['concept','summary','entity','synthesis','comparison'].map(value => ({ label: value, value }))" /></label><label>{{ t('adminKnowledge.content.status') }}<t-select v-model="wikiForm.status" :options="[{label:t('adminKnowledge.content.published'),value:'published'},{label:t('adminKnowledge.content.draft'),value:'draft'}]" /></label></div><label>{{ t('adminKnowledge.content.summary') }}<t-textarea v-model="wikiForm.summary" :autosize="{ minRows: 2, maxRows: 4 }" maxlength="2000" /></label><label>{{ t('adminKnowledge.content.wikiBody') }}<t-textarea v-model="wikiForm.content" :autosize="{ minRows: 8, maxRows: 18 }" /></label><p v-if="wikiEditSlug" class="form-hint">{{ t('adminKnowledge.content.wikiVersion', { version: wikiForm.version }) }}</p></div>
    </t-dialog>
    <Transition name="upload-panel">
      <section v-if="uploadLabel" class="upload-tasks-panel" role="status" aria-live="polite" :aria-label="t('uploadTasks.panelLabel')">
        <header class="panel-header">
          <span class="panel-badge is-brand" aria-hidden="true"><t-loading size="small" /></span>
          <div class="panel-heading">
            <div class="panel-title">{{ t('uploadTasks.titleUploading', { done: uploadIndex, total: uploadTotal }) }}</div>
            <div class="panel-subtitle" :title="knowledgeBase?.name">{{ t('uploadTasks.destination', { name: knowledgeBase?.name || '' }) }}</div>
          </div>
        </header>
        <div class="panel-progress">
          <div class="panel-bar" role="progressbar" aria-valuemin="0" aria-valuemax="100" :aria-valuenow="uploadPercent">
            <span class="bar-segment is-active" :style="{ width: `${uploadPercent}%` }" />
          </div>
        </div>
        <div class="panel-body">
          <div class="panel-list">
            <div class="upload-task-row">
              <span class="row-file-icon" aria-hidden="true"><t-icon name="file" /></span>
              <span class="row-main">
                <span class="row-name" :title="uploadLabel">{{ uploadLabel }}</span>
                <span class="row-meta">{{ uploadPercent }}%</span>
              </span>
              <span class="row-status" aria-hidden="true"><t-icon name="loading" class="row-spin" /></span>
            </div>
          </div>
        </div>
      </section>
    </Transition>
  </section>
</template>

<style lang="less" src="@nexus-web/core/styles/document-more.less"></style>
<style scoped lang="less" src="@nexus-web/core/styles/document-surface.less"></style>
<style scoped>
.knowledge-content-page { min-width: 0; min-height: 0; flex: 1; overflow-y: auto; padding: 20px 28px 24px; }
.knowledge-content-page.document-mode { display: flex; flex-direction: column; gap: 16px; overflow: hidden; padding-bottom: 0; }
.document-mode .document-header { margin-bottom: 0; }
.document-header { display: flex; align-items: flex-start; justify-content: space-between; flex-wrap: wrap; gap: 12px; flex-shrink: 0; margin-bottom: 16px; }
.document-header-title { display: flex; flex-direction: column; gap: 4px; min-width: 0; }
.document-title-row { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; min-width: 0; }
.kb-view-tabs { display: inline-flex; align-items: center; gap: 2px; margin-left: 2px; padding: 3px; border-radius: var(--app-radius-lg); background: var(--td-bg-color-secondarycontainer); }
.kb-view-tab { display: inline-flex; align-items: center; gap: 6px; height: 28px; padding: 0 12px; border: 0; border-radius: var(--app-radius-md); background: transparent; color: var(--td-text-color-secondary); font-family: var(--app-font-family); font-size: var(--app-text-base); font-weight: 500; line-height: 1; white-space: nowrap; cursor: pointer; transition: color var(--app-motion-fast) ease, background-color var(--app-motion-fast) ease; }
.kb-view-tab:hover { color: var(--td-text-color-primary); }
.kb-view-tab.active { background: var(--td-bg-color-container); color: var(--td-brand-color); font-weight: 600; box-shadow: 0 1px 3px rgb(0 0 0 / 8%); }
.kb-view-tab:focus-visible { outline: 2px solid var(--app-focus-border); outline-offset: 1px; }
.kb-view-tab:disabled { cursor: default; opacity: .6; }
.document-loading { display: flex; justify-content: center; padding: 28px; }
.document-pagination { margin: 0; padding: 12px 0; flex-shrink: 0; border-top: 1px solid var(--td-component-stroke); }
.document-breadcrumb { display: flex; align-items: center; flex-wrap: wrap; gap: 6px; row-gap: 8px; min-width: 0; margin: 0; color: var(--td-text-color-primary); font-family: var(--app-font-family); font-size: var(--app-text-4xl); font-weight: 600; line-height: 32px; }
.breadcrumb-link { display: inline-flex; align-items: center; gap: 4px; min-width: 0; max-width: 100%; margin: -4px -8px; padding: 4px 8px; border: 0; border-radius: var(--app-radius-sm); background: transparent; color: var(--td-text-color-secondary); font: inherit; text-decoration: none; white-space: nowrap; cursor: pointer; transition: all var(--app-motion-instant) ease; }
.breadcrumb-link:hover { color: var(--td-success-color); background: var(--td-bg-color-container); }
.breadcrumb-link:focus-visible { outline: 2px solid var(--app-focus-border); outline-offset: 2px; }
.breadcrumb-current span { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.breadcrumb-current { color: var(--td-text-color-primary); font-weight: 600; }
.breadcrumb-current :deep(.t-icon), .breadcrumb-separator { flex-shrink: 0; color: var(--td-text-color-placeholder); font-size: var(--app-text-base); }
.document-subtitle { margin: 0; color: var(--td-text-color-placeholder); font-family: var(--app-font-family); font-size: var(--app-text-base); font-weight: 400; line-height: 20px; overflow-wrap: anywhere; }
.document-hint { display: flex; align-items: center; gap: 4px; margin: 2px 0 0; color: var(--td-text-color-placeholder); font-size: var(--app-text-sm); line-height: 1.4; }
.document-hint__icon { flex-shrink: 0; font-size: var(--app-text-sm); }
.content-toolbar { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; padding: 12px 0; border-bottom: 1px solid var(--td-component-stroke); }
.content-search { width: 260px; max-width: 100%; }
.content-actions { margin-inline-start: auto; display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
.content-retry { margin-top: 12px; }
.table-shell { width: 100%; max-width: 100%; overflow-x: auto; margin-top: 20px; border: 1px solid var(--td-component-stroke); border-radius: var(--app-radius-lg); }
table { width: 100%; min-width: 760px; border-collapse: collapse; text-align: left; }
th, td { padding: 13px 16px; border-bottom: 1px solid var(--td-component-stroke); vertical-align: top; overflow-wrap: anywhere; }
th { background: var(--td-bg-color-secondarycontainer); font-weight: 500; }
tr:last-child td { border-bottom: 0; }
.row-actions { white-space: nowrap; }
.form-hint { display: block; margin-top: 6px; color: var(--td-error-color); white-space: pre-wrap; }
.empty { padding: 48px 16px; color: var(--td-text-color-secondary); text-align: center; }
.pagination { display: flex; justify-content: flex-end; align-items: center; gap: 12px; margin-top: 20px; }
.editor-form { display: grid; gap: 16px; max-height: min(68vh, 720px); overflow-y: auto; padding: 2px; }
.editor-form label { display: grid; gap: 8px; color: var(--td-text-color-primary); }
.checks, .two-columns { display: flex; flex-wrap: wrap; gap: 16px; }
.two-columns > label { flex: 1; min-width: 180px; }
.upload-tasks-panel { position: fixed; right: var(--app-space-6); bottom: var(--app-space-6); z-index: var(--z-dropdown); display: flex; flex-direction: column; width: 380px; max-width: calc(100vw - var(--app-space-8)); overflow: hidden; border: 1px solid var(--td-component-stroke); border-radius: var(--app-radius-xl); background: var(--td-bg-color-container); box-shadow: var(--td-shadow-2); font-family: var(--app-font-family); }
.panel-header { display: flex; align-items: center; gap: var(--app-space-3); padding: var(--app-space-4) var(--app-space-4) 0; }
.panel-badge { display: grid; flex-shrink: 0; place-items: center; width: 36px; height: 36px; border-radius: 50%; font-size: var(--app-text-xl); }
.panel-badge.is-brand { background: color-mix(in srgb, var(--td-brand-color) 10%, transparent); color: var(--td-brand-color); }
.panel-heading { flex: 1; min-width: 0; }
.panel-title { color: var(--td-text-color-primary); font-size: var(--app-text-base); font-variant-numeric: tabular-nums; font-weight: 600; line-height: 22px; }
.panel-subtitle { overflow: hidden; color: var(--td-text-color-secondary); font-size: var(--app-text-sm); line-height: 18px; text-overflow: ellipsis; white-space: nowrap; }
.panel-progress { padding: var(--app-space-3) var(--app-space-4); }
.panel-bar { display: flex; height: 6px; overflow: hidden; border-radius: var(--app-radius-pill); background: var(--td-bg-color-component); }
.bar-segment { height: 100%; transition: width var(--app-motion-slow) ease; }
.bar-segment.is-active { background-color: color-mix(in srgb, var(--td-brand-color) 32%, transparent); background-image: linear-gradient(90deg, transparent 0%, color-mix(in srgb, var(--td-brand-color) 38%, transparent) 50%, transparent 100%); background-size: 200% 100%; animation: upload-bar-sheen 1.6s linear infinite; }
.panel-body { min-height: 0; border-top: 1px solid var(--td-component-stroke); }
.panel-list { padding: var(--app-space-2); }
.upload-task-row { display: flex; align-items: center; gap: var(--app-space-3); padding: var(--app-space-2); border-radius: var(--app-radius-md); background: var(--td-bg-color-container-hover); }
.row-file-icon { display: grid; flex-shrink: 0; place-items: center; width: 32px; height: 32px; border-radius: var(--app-radius-sm); background: var(--td-bg-color-secondarycontainer); color: var(--td-text-color-secondary); font-size: var(--app-text-2xl); }
.row-main { display: flex; flex: 1; flex-direction: column; min-width: 0; }
.row-name { overflow: hidden; color: var(--td-text-color-primary); font-size: var(--app-text-md); line-height: 20px; text-overflow: ellipsis; white-space: nowrap; }
.row-meta { color: var(--td-text-color-placeholder); font-size: var(--app-text-sm); font-variant-numeric: tabular-nums; line-height: 18px; }
.row-status { display: grid; flex-shrink: 0; place-items: center; width: 28px; height: 28px; color: var(--td-brand-color); }
.row-spin { animation: upload-row-spin 1s linear infinite; }
.upload-panel-enter-active, .upload-panel-leave-active { transition: opacity var(--app-motion-slow) ease, transform var(--app-motion-slow) ease; }
.upload-panel-enter-from, .upload-panel-leave-to { opacity: 0; transform: translateY(12px); }
@keyframes upload-bar-sheen { from { background-position: 100% 0; } to { background-position: -100% 0; } }
@keyframes upload-row-spin { to { transform: rotate(360deg); } }
@media (prefers-reduced-motion: reduce) {
  .bar-segment.is-active, .row-spin { animation: none; }
  .upload-panel-enter-active, .upload-panel-leave-active, .bar-segment { transition: none; }
}
@media (max-width: 720px) {
  .knowledge-content-page { padding: 16px; }
  .content-actions { margin-inline-start: 0; }
  .pagination { flex-wrap: wrap; justify-content: center; }
  .upload-tasks-panel { right: var(--app-space-4); bottom: var(--app-space-4); }
}
</style>
