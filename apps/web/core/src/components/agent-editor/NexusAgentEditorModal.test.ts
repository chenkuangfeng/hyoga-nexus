import * as runtimeUnits from '@nexus-web/core/utils/runtimeBudgetUnits'
import assert from 'node:assert/strict'
import test from 'node:test'
import { fixture, flush } from '../../test-utils/vueFixture'
import * as form from './nexusAgentForm'
import * as groups from './nexusToolGroups'
import * as models from '../../utils/nexusModelCards'
import * as reasoning from '../../utils/reasoningEffort'
import * as skills from './mySkills'
import * as presentation from '../../utils/toolPresentation'
import type { AgentToolEntry, AgentToolGroupInfo, TenantSkill } from '../../api/nexus-agents'
function setup(t: Parameters<typeof fixture>[0], options: {publicTools?:Array<{name:string;tier:string;actions:Record<string,string>}>; nativeTools?:string[]; authoring?:string[]; codexNativeTools?:Array<{name:string;kind:'command'|'read'|'write'|'plan'}>; personal?:boolean; deferred?:boolean; tools?:AgentToolEntry[]; groupInfo?:AgentToolGroupInfo[]; skills?:TenantSkill[]} = {}) {
 const f=fixture(t), calls:string[]=[], messages:string[]=[]
 const catalog={public_tools:options.publicTools,codex:{authoring_tools:options.authoring||[],native_tools:options.codexNativeTools||[]},tools:options.tools||[],groups:['base','sandbox'],group_info:options.groupInfo||[],default_tools:options.nativeTools||[],can_enable_tools:true}
 let finish:(value:unknown)=>void=()=>{}
 const agent={id:'a',tenant_id:'t',name:'Helper',description:'',status:'active',runtime_type:'native',instructions:'prompt',model_profile_id:'m',budgets:{},resource_bindings:[],created_at:'',updated_at:''}
 const settings={providers:[{id:'provider',scope:'tenant',name:'Models',models:[{id:'m',name:'Chat',model_type:'chat',options:{}}]}],defaults:{tenant:{chat:'m'}},can_manage_tenant:true}
 const write=async(kind:string)=>{calls.push(kind);if(options.deferred)return new Promise(resolve=>{finish=resolve});return {...agent}}
 const deps={
  '@nexus-web/core/utils/runtimeBudgetUnits': runtimeUnits,
  '@nexus-web/core/directives/numberInputLabel':{vNumberInputLabel:{}},
  '@nexus-web/core/api/nexus-memory':{getCaptureSettings:async()=>null},
  'vue-i18n':{useI18n:()=>({t:(key:string)=>key,te:()=>false})},
  'tdesign-vue-next':{MessagePlugin:Object.fromEntries(['error','warning','success'].map(name=>[name,(message:string)=>messages.push(message)]))},
  '@nexus-web/core/utils/clipboard':{copyWithToast:()=>{}},'@nexus-web/core/utils/reasoningEffort':reasoning,
  '@nexus-web/core/utils/toolPresentation':presentation,'@nexus-web/core/utils/nexusModelCards':models,'./nexusAgentForm':form,'./nexusToolGroups':groups,'./mySkills':skills,
  '@nexus-web/core/api/nexus-models':{getModelSettings:async()=>settings},
  '@nexus-web/core/api/nexus-agents':{getAgentToolCatalog:async()=>catalog,getNativeDefaults:async()=>null,listTenantSkills:async()=>options.skills||[],createNexusAgent:()=>write('personal-create'),updateNexusAgent:()=>write('personal-update')},
  '@nexus-web/core/api/enterprise-agents':{createEnterpriseAgent:()=>write('enterprise-create'),updateEnterpriseAgent:()=>write('enterprise-update'),listAgentKnowledgeChoices:async()=>[]},
 }
 const mounted=f.component(new URL('./NexusAgentEditorModal.vue',import.meta.url),deps,{visible:true,tenantId:'t',agentId:null,...(options.personal?{}:{creationScope:'enterprise'})})
 return {...mounted,calls,messages,agent,finish:()=>finish(agent)}
}
test('企业创建后再次保存走更新而非重复创建',async t=>{
 const s=setup(t);await flush();s.vm.form.name='Helper';s.vm.form.system_prompt='prompt'
 await s.vm.save();assert.deepEqual(s.calls,['enterprise-create']);assert.equal(s.vm.agent.id,'a');assert.equal(s.vm.saving,false)
 await s.vm.save();assert.deepEqual(s.calls,['enterprise-create','enterprise-update'])
})
test('卸载后迟到的创建结果不能触发成功提示',async t=>{
 const s=setup(t,{deferred:true});await flush();s.vm.form.name='Helper';s.vm.form.system_prompt='prompt'
 const pending=s.vm.save();assert.deepEqual(s.calls,['enterprise-create']);s.close();s.finish();await pending
 assert.deepEqual(s.calls,['enterprise-create']);assert.equal(s.messages.length,0)
})
test('默认个人流程继续使用个人创建接口，重复提交被拦截',async t=>{
 const s=setup(t,{personal:true,deferred:true});await flush();s.vm.form.name='Helper';s.vm.form.system_prompt='prompt'
 const pending=s.vm.save();await s.vm.save();assert.deepEqual(s.calls,['personal-create'])
 s.finish();await pending;assert.deepEqual(s.calls,['personal-create'])
})
test('知识库候选不包含已有绑定时，修改选择仍保留不可见绑定',async t=>{
 const s=setup(t);await flush();s.vm.form.knowledge_bases=[{id:'hidden',source_tenant_id:'other'}]
 s.vm.onKnowledgeChange([]);assert.equal(s.vm.form.knowledge_bases[0].id,'hidden')
})

test('切换企业作废待保存草稿，旧响应不得在新企业继续发布',async t=>{
 const s=setup(t,{deferred:true});await flush();s.vm.form.name='Helper';s.vm.form.system_prompt='prompt'
 const pending=s.vm.save();s.vm.$.props.tenantId='other';await flush();s.finish();await pending
 assert.deepEqual(s.calls,['enterprise-create']);assert.equal(s.vm.agent,null);assert.equal(s.vm.form.name,'')
})

const sandboxInfo: AgentToolGroupInfo = { id:'sandbox',label:'Sandbox',default_enabled:false,locked:false,
 tool_count:3,planned:'',available:true,reason:'' }
function tool(name:string, group='sandbox', enabled=true):AgentToolEntry {
 return {name,group,enabled_in_tenant:enabled,description:'Original description',risk_level:'low',read_only:true,
 requires_approval:false,side_effects:false,builtin:true,disabled:!enabled}
}
// 沙箱工具在界面并入常开基础组，独立分组门控使用网页组验证。
const webInfo = {...sandboxInfo, id:'web', label:'Web'}
test('分组开关同步可绑定工具并保留其他组，保存协议同时携带组门控和绑定',async t=>{
 const tools=[tool('web_search','web'),tool('web_fetch','web'),tool('disabled_tool','web',false),tool('todo','base')]
 const s=setup(t,{tools,groupInfo:[webInfo]});await flush();s.vm.form.allowed_tools=['todo']
 s.vm.onGroupSwitch('web',true)
 assert.deepEqual(Array.from(s.vm.form.allowed_tools),['todo','web_search','web_fetch'])
 assert.equal(s.vm.form.tool_groups_enabled.web,true)
 const draft=form.draftFromForm(s.vm.form,null,null,'t')
 const behavior=draft.budgets.behavior as {tool_groups_enabled:Record<string,boolean>}
 assert.equal(behavior.tool_groups_enabled.web,true)
 assert.ok(draft.resource_bindings.some(binding=>binding.resource_id==='web_search'))
 s.vm.onGroupSwitch('web',false)
 assert.deepEqual(Array.from(s.vm.form.allowed_tools),['todo'])
 assert.equal(groups.groupEnabled(webInfo,s.vm.form.tool_groups_enabled),false)
})
test('关闭分组中的旧绑定不会因单个子项开启而全部恢复，最后一个子项关闭会关组',async t=>{
 const tools=[tool('web_search','web'),tool('web_fetch','web')]
 const s=setup(t,{tools,groupInfo:[webInfo]});await flush()
 s.vm.form.allowed_tools=['web_search','web_fetch'];s.vm.form.tool_groups_enabled={web:false}
 assert.equal(s.vm.toolSelected(tools[0]),false)
 s.vm.onToolSwitch(tools[1],true)
 assert.deepEqual(Array.from(s.vm.form.allowed_tools),['web_fetch'])
 assert.equal(s.vm.toolGroups.find((item:{key:string})=>item.key==='web').partial,true)
 s.vm.onToolSwitch(tools[1],false)
 assert.equal(groups.groupEnabled(webInfo,s.vm.form.tool_groups_enabled),false)
 s.vm.onToolSwitch(tool('web_search','web',false),true)
 assert.equal(s.vm.form.allowed_tools.length,0)
})
test('基础组批量选择不修改始终开启的执行门控',async t=>{
 const base={...sandboxInfo,id:'base',locked:true,default_enabled:true}
 const s=setup(t,{tools:[tool('todo','base')],groupInfo:[base]});await flush()
 s.vm.onGroupSwitch('base',true);assert.equal(s.vm.form.allowed_tools[0],'todo')
 s.vm.onGroupSwitch('base',false);assert.equal(s.vm.form.allowed_tools.length,0)
 assert.equal(groups.groupEnabled(base,s.vm.form.tool_groups_enabled),true)
})

function skillEntry(name:string, scope:'builtin'|'space'='builtin', over:Partial<TenantSkill>={}):TenantSkill {
 return {name,source:scope,scope,source_tenant_id:scope==='builtin'?'sys':'t',version:1,version_id:`v-${name}`,
  tools:['load_skill'],execution:'sandbox',model_invocable:true,description:`Skill ${name}`,disabled:false,...over}
}
test('技能分组总开关与子项开关同步绑定并自动补齐所需工具，保留其他分组与历史绑定',async t=>{
 const listed=[skillEntry('s-builtin-1','builtin'),skillEntry('s-builtin-2','builtin',{disabled:true}),skillEntry('s-space-1','space')]
 const s=setup(t,{personal:true,tools:[tool('load_skill','base')],skills:listed});await flush()
 s.vm.form.skills=[{name:'legacy-hidden',version_id:'v-old',source_tenant_id:'t'}]
 s.vm.onSkillGroupSwitch('builtin',true)
 assert.deepEqual(Array.from(s.vm.form.skills,(item:{name:string})=>item.name),['s-builtin-1','legacy-hidden'])
 assert.ok(s.vm.form.allowed_tools.includes('load_skill'))
 assert.equal(s.vm.skillGroups.find((g:{key:string})=>g.key==='builtin').partial,true)
 s.vm.onSkillSwitch(listed[2],true)
 assert.deepEqual(Array.from(s.vm.form.skills,(item:{name:string})=>item.name),['s-builtin-1','s-space-1','legacy-hidden'])
 s.vm.onSkillGroupSwitch('builtin',false)
 assert.deepEqual(Array.from(s.vm.form.skills,(item:{name:string})=>item.name),['s-space-1','legacy-hidden'])
})

test('Codex 展示全部选项，单选和批量跳过不兼容技能与工具，保留接管的沙箱依赖', async t => {
 const tools = ['todo','bash','load_skill','read_skill_file','web_fetch'].map(name => tool(name,'base'))
 const listed = [
  skillEntry('host','builtin',{execution:'local'}),
  skillEntry('stateful','builtin',{tools:['todo']}),
  skillEntry('net','builtin',{codex_unsupported_capability:'network_control'}),
  skillEntry('files','builtin',{tools:['bash','web_fetch']}),
 ]
 const s = setup(t,{personal:true, tools, skills:listed})
 await flush()
 const vm = s.vm
 vm.form.runtime_type = 'codex'
 assert.equal(vm.toolGroups[0].tools.length,5)
 assert.equal(vm.skillGroups[0].items.length,4)
 assert.equal(vm.skillReason(skillEntry('script','builtin',{tools:['run_skill']})), '')
 assert.deepEqual(listed.map(skill => vm.skillReason(skill)), [
  'nexusAgent.codexLocal','nexusAgent.codexDependency','nexusAgent.codexCapability','',
 ])
 vm.onToolSwitch(tools[0],true)
 vm.onSkillSwitch(listed[0],true)
 assert.equal(vm.form.allowed_tools.length + vm.form.skills.length,0)
 vm.onGroupSwitch('base',true)
 assert.deepEqual(Array.from(vm.form.allowed_tools),['load_skill','read_skill_file','web_fetch'])
 vm.onGroupSwitch('base',false)
 vm.onSkillGroupSwitch('builtin',true)
 assert.deepEqual(Array.from(vm.form.skills,(item:{name:string})=>item.name),['files'])
 assert.deepEqual(Array.from(vm.form.allowed_tools),[])
 vm.onToolSwitch(tools[4],true)
 vm.onSkillSwitch(listed[3],false)
 assert.deepEqual(Array.from(vm.form.allowed_tools),['web_fetch'])
})

test('Codex 默认模式保留独立资源导航，平台定制额外显示角色模板', async t => {
 const s = setup(t, { personal: true, tools: [tool('web_fetch')] })
 await flush()
 const vm = s.vm
 vm.form.runtime_type = 'codex'
 await flush()
 assert.equal(vm.navGroups.some((group:{items:{key:string}[]}) => group.items.some(item => item.key === 'prompts')), false)
 assert.deepEqual(Array.from(vm.navGroups.at(-1).items, (item: { key: string }) => item.key), ['tools', 'skills', 'knowledge'])
 assert.equal(vm.form.system_prompt, '')
 vm.form.codex_mode = 'custom'
 await flush()
 assert.equal(vm.navGroups.some((group:{items:{key:string}[]}) => group.items.some(item => item.key === 'prompts')), true)
 assert.match(vm.form.system_prompt, /业务助手/)
})

test('运行时切换保留草稿，明确移除冲突后才允许保存', async t => {
 const host = skillEntry('host','builtin',{execution:'local'})
 const s = setup(t,{skills:[host],tools:[tool('todo','base'),tool('web_fetch','base')]})
 await flush()
 const vm = s.vm
 vm.form.name='Helper'
 vm.form.system_prompt='prompt'
 vm.form.allowed_tools=['todo','web_fetch']
 vm.onSkillSwitch(host,true)
 vm.form.runtime_type='codex'
 vm.form.codex_mode='custom'
 assert.equal(vm.conflicts.length,2)
 await vm.save()
 assert.equal(s.calls.length,0)
 vm.form.runtime_type='native'
 assert.equal(vm.skillSelected(host),true)
 assert.equal(vm.form.allowed_tools.length,2)
 vm.form.runtime_type='codex'
 vm.removeConflicts()
 assert.equal(vm.form.skills.length,0)
 assert.deepEqual(Array.from(vm.form.allowed_tools),['web_fetch'])
 await vm.save()
 assert.deepEqual(s.calls,['enterprise-create'])
})

test('Codex 不用不兼容的新版替换或删除旧技能，允许解除原绑定', async t => {
 const latest = skillEntry('pinned','builtin',{execution:'local'})
 const s = setup(t,{skills:[latest],tools:[tool('bash')]})
 await flush()
 const vm = s.vm
 vm.form.skills=[{name:'pinned',version_id:'old',source_tenant_id:'sys'}]
 vm.form.runtime_type='codex'
 vm.updateSkill(latest)
 assert.equal(vm.conflicts.length,0)
 assert.equal(vm.form.skills[0].version_id,'old')
 assert.equal(vm.toolGroups.find((g:{key:string})=>g.key==='base').compatible.length,0)
 vm.onSkillSwitch(latest,false)
 assert.equal(vm.form.skills.length,0)
})

test('Native 工具偏好不带入 Codex，手选创作工具受只读模式限制', async t => {
 const s = setup(t,{nativeTools:['web_fetch'],authoring:['manage_skill'],tools:[tool('manage_skill'),tool('web_fetch')]})
 await flush()
 const vm = s.vm
 vm.form.runtime_type='codex'
 await flush()
 assert.deepEqual(Array.from(vm.form.allowed_tools),[])
 vm.form.runtime_type='native'
 assert.deepEqual(Array.from(vm.form.allowed_tools),['web_fetch'])
 vm.form.runtime_type='codex'
 vm.form.codex_mode='custom'
 vm.onToolSwitch(tool('manage_skill'),true)
 assert.deepEqual(Array.from(vm.form.allowed_tools),['manage_skill'])
 vm.form.tool_access='read_only'
 assert.equal(vm.conflicts.length,1)
 vm.form.runtime_type='native'
 await flush()
 assert.deepEqual(Array.from(vm.form.allowed_tools),['manage_skill'])
})

test('Codex 工具设置分组展示默认工具与平台卡片，默认工具只读且平台卡片整卡开关', async t => {
 const codexNativeTools = [
  {name:'exec_command',kind:'command' as const},
  {name:'write_stdin',kind:'command' as const},
  {name:'view_image',kind:'read' as const},
  {name:'list_mcp_resources',kind:'read' as const},
 ]
 const publicTools = [
  {name:'read',tier:'base',actions:{file:'read_file'}},
  {name:'memory',tier:'scenario',actions:{read:'read_memory',search:'search_memory'}},
  {name:'knowledge',tier:'scenario',actions:{search:'search_knowledge',read:'read_document'}},
 ]
 const tools = ['read_file','read_memory','search_memory','search_knowledge','read_document'].map(name => tool(name,'base'))
 const s = setup(t,{tools,publicTools,codexNativeTools})
 await flush()
 const vm = s.vm
 vm.form.runtime_type='codex'
 vm.form.tool_access='read_only'
 await flush()
 assert.deepEqual(Array.from(vm.codexNativeTools,(item:{name:string;available:boolean;requiresApproval:boolean;restricted:boolean}) =>
  [item.name,item.available,item.requiresApproval,item.restricted]), [
  ['exec_command',true,false,true],
  ['write_stdin',true,false,true],
  ['view_image',true,false,false],
  ['list_mcp_resources',true,false,false],
 ])
 vm.form.tool_access='strict'
 assert.deepEqual(Array.from(vm.codexNativeTools,(item:{requiresApproval:boolean}) => item.requiresApproval),
  [true,true,false,false])
 // 平台卡片只覆盖 Codex 不具备的能力；相同功能和自动关联项不进入卡片。
 assert.deepEqual(Array.from(vm.codexPlatformCards,(card:{key:string}) => card.key), ['memory','knowledge'])
 const memory = vm.codexPlatformCards.find((card:{key:string}) => card.key === 'memory')
 const knowledge = vm.codexPlatformCards.find((card:{key:string}) => card.key === 'knowledge')
 assert.deepEqual(Array.from(memory.members,(member:{name:string}) => member.name), ['read_memory','search_memory'])
 assert.deepEqual(Array.from(knowledge.members,(member:{name:string}) => member.name), ['read_document'])
 vm.onCodexCardSwitch(memory,true)
 assert.deepEqual(Array.from(vm.form.allowed_tools).sort(),['read_memory','search_memory'])
 assert.equal(vm.codexPlatformCards.find((card:{key:string}) => card.key === 'memory').enabled,true)
})

test('skill 单开关聚合创作权限，保留原有部分授权直到主动切换', async t => {
  const actions = {search:'search_skills', load:'load_skill', create:'manage_skill', edit:'manage_skill', save:'save_skill'}
  const tools = [...new Set(Object.values(actions)), 'rollback_skill'].map(name => tool(name, 'skills'))
  const { vm } = setup(t, {personal:true, tools, nativeTools:['load_skill'],
    publicTools:[{name:'skill',tier:'base',actions}]})
  await flush()
  assert.deepEqual(Array.from(vm.form.allowed_tools), ['load_skill'])
  vm.form.allowed_tools = ['save_skill']
  assert.deepEqual(Array.from(vm.visibleToolNames), [])
  vm.onGroupSwitch('skill', true)
  assert.deepEqual(Array.from(vm.form.allowed_tools).sort(), [...new Set(Object.values(actions))].sort())
  assert.deepEqual(Array.from(vm.visibleToolNames), ['skill'])
  vm.onGroupSwitch('skill', false)
  assert.deepEqual(Array.from(vm.form.allowed_tools), [])
})

test('同名空间技能不能自动获得技能创建或保存权限，历史系统创建器不注入表单', async t => {
  const local = skillEntry('skill-creator', 'space')
  const tools = ['manage_skill', 'save_skill', 'load_skill', 'read_skill_file'].map(name => tool(name, 'skills'))
  const { vm } = setup(t, { personal: true, tools, skills: [local] })
  await flush()
  vm.onSkillSwitch(local, true)
  assert.deepEqual(Array.from(vm.form.allowed_tools), ['load_skill', 'read_skill_file'])
  const loaded = form.formFromAgent({
    id: 'a', tenant_id: 't', name: 'Helper', description: '', status: 'active', runtime_type: 'native',
    instructions: 'prompt', model_profile_id: 'm', budgets: {}, created_at: '', updated_at: '',
    resource_bindings: [
      { kind: 'skill', resource_id: 'skill-creator', resource_version_id: 'v1', source_tenant_id: '00000000-0000-7000-8000-000000000001' },
      { kind: 'skill', resource_id: 'skill-creator', resource_version_id: 'v2', source_tenant_id: 't' },
    ],
  })
  assert.deepEqual(loaded.skills.map(s => s.source_tenant_id), ['t'])
})

test('完整目录只展示八个基础卡片、九个扩展卡片，内部权限不单列', () => {
  const names = ['read', 'write', 'edit', 'shell', 'grep', 'glob', 'plan', 'skill',
    'web_search', 'web_fetch', 'ask_user', 'task', 'memory', 'history', 'knowledge', 'schedule']
  const internal = ['analyze_image', 'save_checkpoint', 'manage_skill', 'save_skill', 'rollback_skill']
  const catalog = {
    public_tools: names.map((name, index) => ({ name, tier: index < 8 ? 'base' as const : 'scenario' as const, actions: { main: name } })),
    internal_operations: internal, tools: [...names, ...internal].map(name => tool(name)),
    groups: [], default_tools: [], can_enable_tools: false,
  }
  const cards = presentation.toolCards(catalog, key => key, () => true)
  const tiers = presentation.toolCardGroups(catalog, cards)
  assert.deepEqual(tiers.map(tier => tier.items.length), [8, 9])
  assert.deepEqual(cards.map(card => card.key), [...names, 'analyze_image'])
  // 卡片标题走本地化标签，不再直接暴露英文工具名。
  assert.equal(cards[0]?.label, 'toolUi.tools.read.label')
  assert.equal(cards.at(-1)?.label, 'toolUi.tools.analyze_image.label')
})
