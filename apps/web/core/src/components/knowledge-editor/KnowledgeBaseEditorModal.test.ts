import assert from 'node:assert/strict'
import test from 'node:test'
import * as vue from 'vue'
import { fixture,flush } from '../../test-utils/vueFixture'
import * as images from '../../utils/imageProcessingConfig'
import * as attrs from '../../utils/imageAttrDisplay'
import * as models from '../../utils/modelDefaults'
function setup(t:Parameters<typeof fixture>[0], options:{personal?:boolean;deferred?:boolean;readFailed?:boolean}={}) {
 const f=fixture(t),auth=vue.reactive({effectiveTenantId:'t',user:{id:'u'},hasRole:()=>true,isLiteMode:false}),calls:string[]=[],bodies:any[]=[]
 let finish:(value:unknown)=>void=()=>{},readFailed=!!options.readFailed
 const data={id:'kb',tenant_id:'t',name:'Library',type:'document',can_manage:true,visibility:options.personal?'private':'tenant',settings_snapshot:{custom:{keep:true}},summary_model_id:'chat',embedding_model_id:'embed',indexing_strategy:{vector_enabled:false,keyword_enabled:true},chunking_config:{chunk_size:512,chunk_overlap:0}}
 const listed=[{id:'chat',type:'KnowledgeQA',status:'active',is_default:true},{id:'embed',type:'Embedding',status:'active',is_default:true}]
 const s=f.component(new URL('./KnowledgeBaseEditorModal.vue',import.meta.url),{
  'vue-i18n':{useI18n:()=>({t:(key:string)=>key,te:()=>false})},'tdesign-vue-next':{MessagePlugin:{success(){},error(){},info(){}},DialogPlugin:{confirm:()=>({destroy(){}})}},
  './host':{KNOWLEDGE_EDITOR_HOST:Symbol('host')},
  '../../composables/useModalShell':{useModalShell:(options:{close:()=>void})=>({requestClose:options.close,markClean(){}})},
  '@nexus-web/core/stores/auth':{useAuthStore:()=>auth},'@nexus-web/core/stores/chatResources':{useChatResourcesStore:()=>({allModels:listed,ensureModels:async()=>{}})},
  '@nexus-web/core/stores/editorResources':{useEditorResourcesStore:()=>({ensureStorageEngine:async()=>{},storageConfig:{default_provider:'local'},resolveUsableStorageProvider:()=> 'local'})},
  '../../stores/knowledgeCapabilities':{useKnowledgeCapabilitiesStore:()=>({ensureLoaded:async()=>{},available:()=>true})},
  '../../utils/modelDefaults':models,'../../utils/imageProcessingConfig':images,'../../utils/imageAttrDisplay':attrs,'@nexus-web/core/utils/clipboard':{copyWithToast(){}},'../../config/contextualGuides':{KB_EDITOR_FOCUS_SECTION_EVENT:'kb-focus',markContextualGuideDone(){}},
  '@nexus-web/core/api/knowledge-base/index':{listKnowledgeFiles:async()=>({total:0}),mergeImageActions:()=>({ocr:{on:[]}}),FALLBACK_IMAGE_ATTR_SCHEMA:{attributes:[],default_actions:{ocr:{on:[]}}},fetchImageAttrSchema:async()=>({attributes:[],default_actions:{ocr:{on:[]}}})},
  '@nexus-web/core/api/knowledge-editor':{
   listKnowledgeEditorStorage:async()=>[{id:'builtin',provider:'local',name:'Local'}],
   createEditableKnowledge:async(tenant:string,body:unknown,enterprise:boolean)=>{calls.push(`create:${tenant}:${enterprise}`);bodies.push(body);if(options.deferred)return new Promise(resolve=>{finish=resolve});return {success:true,data}},
   getEditableKnowledge:async()=>{calls.push('read');if(readFailed)throw new Error('offline');return {success:true,data}},
   updateEditableKnowledge:async()=>{calls.push('update');return {success:true,data}},
  },
 },{visible:true,tenantId:'t',mode:'create',...(options.personal?{}:{creationScope:'enterprise'})})
 return {...s,auth,calls,bodies,finish:()=>finish({success:true,data}),recover:()=>{readFailed=false}}
}
test('企业创建后继续同一记录配置，读取失败不能重复创建',async t=>{
 const s=setup(t,{readFailed:true});await flush();s.vm.formData.name='Library';await s.vm.doSubmit()
 assert.deepEqual(s.calls,['create:t:true','read']);assert.equal(s.vm.savedKbId,'kb');assert.ok(s.vm.loadError)
 await s.vm.doSubmit();assert.equal(s.calls.length,2)
 s.recover();s.vm.retryLoad();await flush();assert.equal(s.vm.loadError,'');await s.vm.doSubmit()
 assert.deepEqual(s.calls,['create:t:true','read','read','update'])
})
test('切换企业后迟到创建不继续读取或污染表单，重复提交被阻止',async t=>{
 const s=setup(t,{deferred:true});await flush();s.vm.formData.name='Library';const pending=s.vm.doSubmit();await s.vm.doSubmit();s.auth.effectiveTenantId='other';s.finish();await pending
 assert.deepEqual(s.calls,['create:t:true']);assert.equal(s.vm.savedKbId,null)
})
test('工作台默认个人创建，创建成功保留 ID 和完整表单',async t=>{
 const s=setup(t,{personal:true});await flush();s.vm.formData.name='Library';await s.vm.doSubmit()
 assert.deepEqual(s.calls,['create:t:false','read']);assert.equal(s.vm.activeKbId,'kb');assert.equal(s.vm.formData.name,'Library');assert.equal(s.vm.formData.chunkingConfig.chunkOverlap,0)
})

test('新建固定文档类型，FAQ 不再暴露，RAG 作为一个整体开关提交',async t=>{
 const s=setup(t);await flush()
 assert.equal(s.vm.formData.type,'document')
 assert.equal(s.vm.navItems.some((item:{key:string})=>item.key==='faq'),false)
 assert.equal(s.vm.ragEnabled,true)
 s.vm.toggleVectorIndexing()
 assert.equal(s.vm.formData.indexingStrategy.vectorEnabled,false)
 assert.equal(s.vm.formData.indexingStrategy.keywordEnabled,false)
 assert.equal(s.vm.ragEnabled,false)
 s.vm.toggleVectorIndexing()
 assert.equal(s.vm.formData.indexingStrategy.vectorEnabled,true)
 assert.equal(s.vm.formData.indexingStrategy.keywordEnabled,true)
 s.vm.formData.name='Library';await s.vm.doSubmit()
 assert.equal(s.bodies[0].type,'document')
 const first=s.bodies[0].indexing_strategy
 assert.equal(first.vector_enabled,true);assert.equal(first.keyword_enabled,true);assert.equal(first.wiki_enabled,false);assert.equal(first.graph_enabled,false)
})
test('仅开启 Wiki 也是合法索引策略，且不要求 Embedding 模型',async t=>{
 const s=setup(t);await flush()
 s.vm.formData.name='Wiki only';s.vm.formData.modelConfig.llmModelId='chat'
 s.vm.toggleVectorIndexing();s.vm.formData.indexingStrategy.wikiEnabled=true
 assert.equal(s.vm.ragEnabled,false)
 assert.equal(s.vm.validateForm(),true)
 await s.vm.doSubmit()
 const second=s.bodies[0].indexing_strategy
 assert.equal(second.vector_enabled,false);assert.equal(second.keyword_enabled,false);assert.equal(second.wiki_enabled,true);assert.equal(second.graph_enabled,false)
})

test('新建 GraphRAG 库在基础设置保存抽取模型和缓存', async t => {
  const s = setup(t)
  await flush()
  s.vm.formData.name = 'Graph library'
  s.vm.selectRetrievalMode('microsoft_graphrag')
  assert.equal(s.vm.microsoftMode, true)
  assert.equal(s.vm.navItems.some((item: { key: string }) => item.key === 'graph'), false)
  s.vm.formData.nexusGraph.model_id = 'chat'
  s.vm.formData.nexusGraph.cache_type = 'memory'
  assert.equal(s.vm.formData.nexusGraph.language, 'Chinese')
  s.vm.formData.nexusGraph.language = 'English'
  assert.equal(s.vm.formData.nexusGraph.concurrent_requests, 0)
  s.vm.formData.nexusGraph.concurrent_requests = 3
  assert.equal(s.vm.formData.nexusGraph.batch_size, 100)
  assert.equal(s.vm.formData.nexusGraph.max_tokens, 8192)
  s.vm.formData.nexusGraph.batch_size = 50
  s.vm.formData.nexusGraph.max_tokens = 16384
  await s.vm.doSubmit()
  assert.deepEqual({ ...s.bodies[0].indexing_strategy }, {
    vector_enabled: false, keyword_enabled: false, wiki_enabled: false, graph_enabled: true,
  })
  assert.equal(s.bodies[0].embedding_model_id, 'embed')
  assert.equal(s.bodies[0].graph.mode, 'microsoft_graphrag')
  assert.equal(s.bodies[0].graph.model_id, 'chat')
  assert.equal(s.bodies[0].graph.cache_type, 'memory')
  assert.equal(s.bodies[0].graph.language, 'English')
  assert.equal(s.bodies[0].graph.concurrent_requests, 3)
  assert.equal(s.bodies[0].graph.batch_size, 50)
  assert.equal(s.bodies[0].graph.max_tokens, 16384)
})
