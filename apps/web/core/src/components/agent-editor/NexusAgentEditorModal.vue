<template>
  <!--
    Nexus agent editor (openspec 2026-11-05-weknora-agent-tool-model-settings).
    Markup, classes and styles follow WeKnora `views/agent/AgentEditorModal.vue` for the sections Nexus
    supports: basic info, prompts, model, tools, skills and knowledge. Other WeKnora sections (web search,
    MCP, multimodal, suggestions, sharing) are omitted until their backends exist.
  -->
  <SettingsModalShell :visible="visible" :title="isEdit ? $t('agent.editor.editTitle') : $t('agent.editor.createTitle')"
    overlay-class="agent-editor-shell" v-model="currentSection" :nav-groups="navGroups" :loading="loading" :z-index="1000" @close="requestClose">
    <div class="content-wrapper">
      <div v-if="loadError" class="section">
        <t-alert theme="error" :message="loadError" />
        <t-button variant="outline" :disabled="loading" @click="load">{{ $t('connectionUi.refresh') }}</t-button>
      </div>

      <!-- 基本信息 -->
      <div v-show="currentSection === 'basic'" class="section">
        <div class="section-header">
          <h2>{{ $t('agent.editor.basicInfo') }}</h2>
          <p class="section-description">{{ $t('nexusAgent.basicInfoDesc') }}</p>
        </div>
        <div class="settings-group">
          <div v-if="isEdit && agent" class="setting-row">
            <div class="setting-info">
              <label>{{ $t('agent.editor.agentId') }}</label>
              <p class="desc">{{ $t('agent.editor.agentIdDesc') }}</p>
            </div>
            <div class="setting-control">
              <div class="agent-id-field">
                <code class="agent-id-value" :title="agent.id">{{ agent.id }}</code>
                <t-tooltip :content="$t('common.copy')" placement="top">
                  <t-button theme="default" size="small" variant="text" class="agent-id-copy" @click="copyAgentId">
                    <t-icon name="file-copy" />
                  </t-button>
                </t-tooltip>
              </div>
            </div>
          </div>

          <div class="setting-row" :class="{ 'setting-row--field-highlight': errors.name }">
            <div class="setting-info">
              <label>{{ $t('agent.editor.name') }} <span class="required">*</span></label>
              <p class="desc">{{ $t('agentEditor.desc.name') }}</p>
            </div>
            <div class="setting-control">
              <div class="name-input-wrapper">
                <AgentAvatar :name="form.name || '?'" size="medium" />
                <t-input v-model="form.name" :maxlength="160" :placeholder="$t('agent.editor.namePlaceholder')"
                  class="name-input" :status="errors.name ? 'error' : 'default'" />
              </div>
            </div>
          </div>

          <div class="setting-row">
            <div class="setting-info">
              <label>{{ $t('agent.editor.description') }}</label>
              <p class="desc">{{ $t('agentEditor.desc.description') }}</p>
            </div>
            <div class="setting-control">
              <t-textarea v-model="form.description" :maxlength="2000"
                :placeholder="$t('agent.editor.descriptionPlaceholder')" :autosize="{ minRows: 2, maxRows: 4 }" />
            </div>
          </div>

          <div class="setting-row setting-row--emphasize">
            <div class="setting-info">
              <label>{{ $t('nexusAgent.runtime.label') }}</label>
              <p class="desc">{{ $t(codex ? 'nexusAgent.runtime.codexDesc' : 'nexusAgent.runtime.nativeDesc') }}</p>
            </div>
            <div class="setting-control">
              <t-radio-group v-model="form.runtime_type" variant="default-filled" :aria-label="$t('nexusAgent.runtime.label')">
                <t-radio-button value="native">Native</t-radio-button>
                <t-radio-button value="codex">Codex</t-radio-button>
              </t-radio-group>
            </div>
          </div>
          <template v-if="codex">
            <t-alert v-if="catalog?.codex?.mcp_configured === false" theme="warning">{{ $t('nexusAgent.runtime.unavailable') }}</t-alert>
            <fieldset class="codex-modes">
              <legend>{{ $t('nexusAgent.runtime.mode') }}</legend>
              <div class="codex-options">
                <label v-for="mode in (['original', 'custom'] as const)" :key="mode" class="codex-option">
                  <input v-model="form.codex_mode" :name="codexModeGroup" type="radio" :value="mode"
                    :disabled="mode === 'custom' && catalog?.codex?.custom_mode === false" />
                  <span>
                    <strong>{{ $t('nexusAgent.runtime.' + mode) }}</strong>
                    <small>{{ $t('nexusAgent.runtime.' + mode + 'Hint') }}</small>
                  </span>
                </label>
              </div>
            </fieldset>
            <p v-if="catalog?.codex?.mcp_configured && catalog.codex.custom_mode === false" class="desc">{{ $t('nexusAgent.runtime.profileUnavailable') }}</p>
            <details class="codex-limits" :open="form.codex_timeout != null || form.codex_strict || form.codex_offline">
              <summary>{{ $t('nexusAgent.runtime.limits') }}</summary>
              <t-button variant="text" @click="Object.assign(form, { codex_timeout: null, codex_offline: false, codex_strict: false })">{{ $t('nexusAgent.runtime.inherit') }}</t-button>
              <div class="setting-row">
                <div class="setting-info">
                  <p v-if="errors.codex_timeout" role="alert">{{ $t(errors.codex_timeout) }}</p>
                  <label for="codex-timeout">{{ $t('nexusAgent.runtime.timeout') }}</label>
                  <p id="codex-timeout-hint" class="desc">1–120 · {{ $t('nexusAgent.runtime.inherit') }} {{ catalog?.codex?.startup_timeout_seconds }}</p>
                </div>
                <div class="setting-control">
                  <t-input-number v-model="form.codex_timeout" :min="1" :max="120" clearable
                    :placeholder="$t('nexusAgent.runtime.inherit')"
                    v-number-input-label="{ id: 'codex-timeout', describedBy: 'codex-timeout-hint', label: $t('nexusAgent.runtime.timeout'), invalid: !!errors.codex_timeout }" />
                </div>
              </div>
              <div v-for="key in (['codex_strict', 'codex_offline'] as const)" :key="key" class="setting-row">
                <div class="setting-info">
                  <label :for="key">{{ $t('nexusAgent.runtime.' + key) }}</label>
                  <p class="desc">{{ $t(lockedCodex[key] ? 'nexusAgent.runtime.locked' : key === 'codex_strict' && catalog?.codex?.isolated_skills === false
                    ? 'nexusAgent.runtime.unverified' : 'nexusAgent.runtime.' + key + 'Hint') }}</p>
                </div>
                <div class="setting-control">
                  <t-switch :id="key" :value="lockedCodex[key] || form[key]" :disabled="lockedCodex[key] || (key === 'codex_strict' && catalog?.codex?.isolated_skills === false && !form.codex_strict)"
                    role="switch" :aria-disabled="lockedCodex[key] || (key === 'codex_strict' && catalog?.codex?.isolated_skills === false && !form.codex_strict)" :aria-checked="lockedCodex[key] || form[key]"
                    :aria-label="$t('nexusAgent.runtime.' + key)" @change="form[key] = $event === true" />
                </div>
              </div>
            </details>
          </template>
          <t-alert v-if="conflicts.length" theme="warning" role="status">
            {{ $t('nexusAgent.codexConflict', { names: conflicts.join(', ') }) }}
            <t-button variant="outline" size="small" :disabled="saving || skillsLoading" @click="removeConflicts">
              {{ $t('nexusAgent.codexRemove') }}
            </t-button>
          </t-alert>
        </div>
      </div>

      <!-- 提示词 -->
      <div v-show="currentSection === 'prompts' && platformPrompt" class="section">
        <div class="section-header">
          <h2>{{ $t('agent.editor.promptsConfig') }}</h2>
          <p class="section-description">{{ $t('nexusAgent.promptsConfigDesc') }}</p>
        </div>
        <div class="settings-group">
          <div class="setting-row setting-row-vertical" :class="{ 'setting-row--field-highlight': errors.system_prompt }">
            <div class="setting-info">
              <label>{{ $t('agent.editor.systemPrompt') }} <span v-if="platformPrompt" class="required">*</span></label>
              <p class="desc">{{ $t('agentEditor.desc.systemPrompt') }}</p>
            </div>
            <div class="setting-control setting-control-full">
              <div class="textarea-with-template">
                <t-textarea v-model="form.system_prompt" :maxlength="100000" :autosize="{ minRows: 10, maxRows: 25 }"
                  class="system-prompt-textarea" :status="errors.system_prompt ? 'error' : 'default'" />
              </div>
            </div>
          </div>
        </div>
      </div>

      <!-- 模型配置 -->
      <div v-show="currentSection === 'model'" class="section">
        <div class="section-header">
          <h2>{{ $t('agent.editor.modelConfig') }}</h2>
          <p class="section-description">{{ $t('nexusAgent.modelConfigDesc') }}</p>
        </div>
        <div class="settings-group">
          <div class="setting-row" :class="{ 'setting-row--field-highlight': errors.model_id }">
            <div class="setting-info">
              <label>{{ $t('agent.editor.model') }} <span class="required">*</span></label>
              <p class="desc">{{ $t('agentEditor.desc.model') }}</p>
              <p v-if="!loading && chatModels.length === 0" class="desc">
                {{ $t('nexusAgent.noModels') }}
                <t-link theme="primary" @click="goModelSettings">{{ $t('nexusAgent.goModelSettings') }}</t-link>
              </p>
            </div>
            <div class="setting-control">
              <t-select v-model="form.model_id" :placeholder="$t('agent.editor.modelPlaceholder')" filterable
                :status="errors.model_id ? 'error' : 'default'">
                <t-option v-for="option in chatModels" :key="option.value" :value="option.value"
                  :label="`${option.label} · ${option.provider}`" />
              </t-select>
            </div>
          </div>

          <div class="setting-row">
            <div class="setting-info"><label>{{ $t('runtimeSettings.summaryModel') }}</label><p class="desc">{{ $t('runtimeSettings.summaryModelHint') }}</p></div>
            <div class="setting-control"><t-select v-model="form.summary_model_id" clearable filterable :placeholder="$t('runtimeSettings.followMainModel')">
              <t-option v-for="option in chatModels" :key="option.value" :value="option.value" :label="option.label" />
            </t-select></div>
          </div>
          <div class="setting-row">
            <div class="setting-info">
              <label>{{ $t('agent.editor.temperature') }}</label>
              <p class="desc">{{ $t('nexusAgent.temperatureDesc') }}</p>
            </div>
            <div class="setting-control">
              <div class="slider-wrapper">
                <t-slider v-model="form.temperature" :min="0" :max="1" :step="0.1" />
                <span class="slider-value">{{ form.temperature }}</span>
              </div>
            </div>
          </div>

          <div class="setting-row">
            <div class="setting-info"><label for="follow-space-runtime">{{ $t('runtimeSettings.follow') }}</label>
              <p class="desc">{{ $t('runtimeSettings.followHint') }}</p>
              <p v-if="!form.follow_space_runtime" class="desc">{{ $t('runtimeSettings.explicitHint') }}</p>
            </div>
            <div class="setting-control"><t-switch id="follow-space-runtime" v-model="form.follow_space_runtime" :aria-label="$t('runtimeSettings.follow')" /></div>
          </div>
          <div v-if="!form.follow_space_runtime" class="setting-row">
            <div class="setting-info">
              <label>{{ $t('agent.editor.maxCompletionTokens') }}</label>
              <p class="desc">{{ $t('nexusAgent.maxTokensDesc', { count: DEFAULT_MAX_OUTPUT_TOKENS }) }}</p>
            </div>
            <div class="setting-control max-tokens-control">
              <t-radio-group v-model="maxTokensMode">
                <t-radio-button value="default">{{ $t('runtimeSettings.inheritValue') }}</t-radio-button>
                <t-radio-button value="custom">{{ $t('agent.editor.maxCompletionTokensCustom') }}</t-radio-button>
              </t-radio-group>
              <t-input-number v-if="maxTokensMode !== 'default'" v-model="form.max_completion_tokens" :min="100" :max="MAX_OUTPUT_TOKENS_LIMIT"
                :step="100" theme="column" />
            </div>
          </div>

          <div class="setting-row">
            <div class="setting-info">
              <label>{{ $t('agent.editor.thinking') }}</label>
              <p class="desc">{{ $t('nexusAgent.thinkingDesc') }}</p>
            </div>
            <div class="setting-control">
              <t-select v-model="form.reasoning_effort" class="reasoning-effort-select"
                :popup-props="{ overlayClassName: 'reasoning-level-select-popup' }">
                <t-option v-for="level in REASONING_EFFORTS" :key="level" :value="level"
                  :label="$t(levelLabelKey(level))" :show-overflow-tooltip="false">
                  <div class="reasoning-level-option">
                    <span class="reasoning-level-option__title">{{ $t(levelLabelKey(level)) }}</span>
                    <span class="reasoning-level-option__hint">{{ $t(levelDescriptionKey(level)) }}</span>
                  </div>
                </t-option>
              </t-select>
            </div>
          </div>

          <div v-if="!codex" class="setting-row">
            <div class="setting-info">
              <label for="agent-working-memory">{{ $t('runtimeSettings.workingMemory') }}</label>
              <p class="desc">{{ $t('runtimeSettings.workingMemoryHint') }}</p>
            </div>
            <div class="setting-control">
              <t-switch id="agent-working-memory" v-model="form.working_memory"
                :aria-label="$t('runtimeSettings.workingMemory')" />
            </div>
          </div>

          <div v-if="!form.follow_space_runtime" class="setting-row">
            <div class="setting-info">
              <label>{{ $t('agent.editor.maxIterations') }}</label>
              <p class="desc">{{ $t('nexusAgent.maxIterationsDesc', { max: MAX_ROUNDS_LIMIT }) }}</p>
            </div>
            <div class="setting-control">
              <t-input-number v-model="form.max_iterations" :min="1" :max="MAX_ROUNDS_LIMIT" theme="column" />
            </div>
          </div>

          <div v-if="!form.follow_space_runtime" class="setting-row">
            <div class="setting-info">
              <label>{{ $t('nexusAgent.runTokenLimit') }}</label>
              <p class="desc">{{ $t('nexusAgent.runTokenLimitDesc') }}</p>
            </div>
            <div class="setting-control max-tokens-control">
              <t-radio-group v-model="runTokenCapMode">
                <t-radio-button value="unlimited">{{ $t('nexusAgent.runTokenUnlimited') }}</t-radio-button>
                <t-radio-button value="custom">{{ $t('agent.editor.maxCompletionTokensCustom') }}</t-radio-button>
              </t-radio-group>
              <t-input-number v-if="runTokenCapMode === 'custom'" v-model="form.max_run_tokens" :min="1"
                :max="MAX_RUN_TOKENS_LIMIT" :step="1000" theme="column" />
            </div>
          </div>

          <template v-if="!form.follow_space_runtime">
            <div v-for="field in explicitRuntimeFields" :key="field.key" class="setting-row">
              <div class="setting-info"><label :for="`agent-${field.key}`">{{ $t(`runtimeSettings.fields.${field.label}`) }}</label><p :id="`agent-hint-${field.key}`" class="desc">{{ $t(`runtimeSettings.help.${field.label}`) }}</p></div>
              <div class="setting-control"><t-input-number :value="runtimeDisplayValue(field.label, form[field.key])" @change="setExplicitRuntime(field.key, $event)" :min="runtimeDisplayValue(field.label, field.min)" :max="runtimeDisplayValue(field.label, field.max)" :decimal-places="field.label === 'max_seconds' ? 2 : 0" clearable :placeholder="$t('runtimeSettings.inheritValue')"
                :status="errors[field.key] ? 'error' : 'default'"
                v-number-input-label="{ id: `agent-${field.key}`, describedBy: `agent-hint-${field.key}`, label: $t(`runtimeSettings.fields.${field.label}`), invalid: !!errors[field.key] }" /></div>
            </div>
          </template>
        </div>
      </div>

      <!-- Memory configuration follows model settings; only stable user context is resident by default. -->
      <div v-show="currentSection === 'memory'" class="section">
        <div class="section-header">
          <h2>{{ $t('nexusMemory.agentMemoryConfig') }}</h2>
          <p class="section-description">{{ $t('nexusMemory.agentMemoryConfigDesc') }}</p>
        </div>
        <div class="settings-group">
          <div class="setting-row">
            <div class="setting-info">
              <label>{{ $t('agent.editor.memoryEnabled') }}</label>
              <p class="desc">{{ $t('agentEditor.desc.memoryEnabled') }}</p>
            </div>
            <div class="setting-control"><t-switch v-model="form.memory_enabled" /></div>
          </div>
          <div v-if="form.memory_enabled" class="setting-row">
            <div class="setting-info">
              <label>{{ $t('nexusMemory.agentRecall') }}</label>
              <p class="desc">{{ $t('nexusMemory.agentRecallDesc') }}</p>
            </div>
            <div class="setting-control"><t-switch v-model="form.memory_recall" /></div>
          </div>
          <div v-if="form.memory_enabled" class="setting-row setting-row-vertical">
            <div class="setting-info">
              <label>{{ $t('nexusMemory.residentKindsLabel') }}</label>
              <p class="desc">{{ $t('nexusMemory.residentKindsDesc') }}</p>
            </div>
            <div class="setting-control setting-control-full">
              <t-checkbox-group v-model="form.memory_context_kinds">
                <t-checkbox value="preference">{{ $t('nexusMemory.kinds.preference') }}</t-checkbox>
                <t-checkbox value="personal_info">{{ $t('nexusMemory.kinds.personal_info') }}</t-checkbox>
              </t-checkbox-group>
            </div>
          </div>
          <div class="setting-row">
            <div class="setting-info">
              <label>{{ $t('nexusMemory.captureEnabled') }}</label>
              <p class="desc">{{ $t('nexusMemory.captureEnabledDesc') }}</p>
            </div>
            <div class="setting-control"><t-switch v-model="form.memory_capture_enabled" /></div>
          </div>
          <template v-if="form.memory_capture_enabled">
            <div class="setting-row">
              <div class="setting-info">
                <label>{{ $t('nexusMemory.captureModel') }}</label>
                <p class="desc">{{ $t('nexusMemory.captureModelDesc') }}</p>
              </div>
              <div class="setting-control">
                <t-select v-model="form.memory_capture_model_id" clearable filterable
                  :placeholder="$t('nexusMemory.captureModelFollowsAgent')">
                  <t-option v-for="option in chatModels" :key="option.value" :value="option.value"
                    :label="`${option.label} · ${option.provider}`" />
                </t-select>
              </div>
            </div>
            <div class="setting-row">
              <div class="setting-info">
                <label>{{ $t('nexusMemory.capacityLabel') }}</label>
                <p class="desc">{{ $t('nexusMemory.capacityDesc') }}</p>
              </div>
              <div class="setting-control">
                <t-radio-group v-model="form.memory_capacity_policy">
                  <t-radio-button value="reject">{{ $t('nexusMemory.capacityReject') }}</t-radio-button>
                  <t-radio-button value="evict_auto">{{ $t('nexusMemory.capacityEvict') }}</t-radio-button>
                </t-radio-group>
              </div>
            </div>
          </template>
        </div>
      </div>

      <div v-show="currentSection === 'tools'" class="section">
        <div class="section-header">
          <h2>{{ $t('agent.editor.toolsConfig') }}</h2>
          <p v-if="codex" class="section-description" aria-live="polite">
            {{ $t('nexusAgent.runtime.summary', { tools: visibleToolNames.length, skills: effectiveSkills.length, bases: form.knowledge_bases.length }) }}
          </p>
          <p v-if="!codex" class="section-description">{{ $t('agent.editor.toolsConfigDesc') }}</p>
        </div>

        <div v-if="inactiveSelected.length > 0" class="tools-overview">
          <div class="tools-overview-row">
            <div class="tools-status-chip tools-status-chip--warn">
              <t-icon name="error-circle" />
              <span>{{ $t('agentEditor.tools.statusInactive', { count: inactiveSelected.length }) }}</span>
            </div>
          </div>
        </div>

        <div class="settings-group">
          <!-- Access level (openspec 2026-11-06-tool-call-hardening D11): tightens what bound tools may do. -->
          <div class="setting-row">
            <div class="setting-info">
              <label>{{ $t('nexusAgent.toolAccess.label') }}</label>
              <p class="desc">{{ $t(`nexusAgent.toolAccess.${form.tool_access}Desc`) }}</p>
            </div>
            <div class="setting-control">
              <t-radio-group v-model="form.tool_access">
                <t-radio-button value="read_only">{{ $t('nexusAgent.toolAccess.read_only') }}</t-radio-button>
                <t-radio-button value="standard">{{ $t('nexusAgent.toolAccess.standard') }}</t-radio-button>
                <t-radio-button value="strict">{{ $t('nexusAgent.toolAccess.strict') }}</t-radio-button>
              </t-radio-group>
            </div>
          </div>

          <!-- Sandbox profile: defined by the operator; an agent only picks one by name (empty = the default). -->
          <div v-if="sandboxProfiles.length" class="setting-row">
            <div class="setting-info">
              <label>{{ $t('nexusAgent.sandboxProfile.label') }}</label>
              <p class="desc">{{ $t('nexusAgent.sandboxProfile.desc') }}</p>
            </div>
            <div class="setting-control sandbox-control">
              <t-select v-model="form.sandbox_profile" :options="sandboxOptions" :popup-props="{ overlayClassName: 'reasoning-level-select-popup' }" />
              <p v-if="chosenSandboxProfile && !chosenSandboxProfile.available" class="sandbox-note" role="status">
                <t-icon name="error-circle" />
                {{ $t('nexusAgent.sandboxProfile.unavailable', { reason: sandboxReasonLabel(chosenSandboxProfile.reason) }) }}
              </p>
              <p v-else-if="chosenSandboxProfile" class="sandbox-note sandbox-note--ok" role="status">
                <t-icon name="check-circle" />
                {{ $t('nexusAgent.sandboxProfile.available') }}
              </p>
            </div>
          </div>

          <template v-if="codex">
            <details>
              <summary>{{ $t('nexusAgent.runtime.builtin') }}</summary>
              <p>{{ $t(form.tool_access !== 'standard' ? 'nexusAgent.runtime.read' : 'nexusAgent.runtime.write') }}</p>
              <p v-if="form.codex_offline || catalog?.codex?.network_access === false">{{ $t('nexusAgent.runtime.codex_offlineHint') }}</p>
            </details>
          </template>
        </div>
      </div>

      <!-- 技能（openspec 2026-11-07-skill-evolution）：内置技能在所有空间可见、可分配；技能只提供步骤，不授予权限 -->
      <div v-show="currentSection === 'skills'" class="section">
        <div class="section-header">
          <h2>{{ $t('nexusAgent.skillBinding.navLabel') }}</h2>
          <p class="section-description">{{ $t('nexusAgent.skillBinding.desc') }}</p>
          <t-button size="small" variant="outline" class="skill-install-button" @click="mySkillsOpen = true">
            <template #icon><t-icon name="user" /></template>
            {{ $t('nexusAgent.mySkills.openButton') }}
          </t-button>
          <t-button v-if="canManageSpace" size="small" variant="outline" class="skill-install-button" @click="reviewOpen = true">
            <template #icon><t-icon name="check-circle" /></template>
            {{ $t('nexusAgent.review.openButton') }}
          </t-button>
          <t-button v-if="canManageSpace" size="small" variant="outline" class="skill-install-button"
            @click="installOpen = true">
            <template #icon><t-icon name="upload" /></template>
            {{ $t('nexusAgent.skillInstall.openButton') }}
          </t-button>
        </div>
        <t-alert v-if="skillsError" theme="error" :message="skillsError" class="skill-alert">
          <template #operation>
            <t-link theme="primary" @click="loadSkills">{{ $t('nexusAgent.skillBinding.retry') }}</t-link>
          </template>
        </t-alert>
        <t-loading :loading="skillsLoading" size="small">
          <div class="settings-group">
            <div class="setting-row setting-row-vertical">
              <div class="setting-control setting-control-full">
                <div v-if="skills.length" class="tool-groups">
                  <section v-for="group in skillGroups" v-show="group.items.length" :key="group.key"
                    :class="['tool-group', `tool-group--skill-${group.key}`]">
                    <header class="tool-group-header">
                      <span class="tool-group-bar" />
                      <span class="tool-group-title">{{ group.label }}</span>
                      <span class="tool-group-count">{{ $t('toolUi.selected', { selected: group.selectedCount, count: group.items.length }) }}</span>
                      <t-tag v-if="group.partial" size="small" theme="warning">{{ $t('toolUi.partial') }}</t-tag>
                      <t-switch :value="group.selectedCount > 0" :disabled="saving || !group.toggleableCount"
                        role="switch" :aria-checked="group.selectedCount > 0" :tabindex="saving || !group.toggleableCount ? -1 : 0"
                        :aria-label="`${group.label} · ${$t('toolUi.master')}`" class="tool-master-switch"
                        @keydown.space.prevent="onSkillGroupSwitch(group.key, group.selectedCount === 0)"
                        @keydown.enter.prevent="onSkillGroupSwitch(group.key, group.selectedCount === 0)"
                        @change="(value: boolean) => onSkillGroupSwitch(group.key, value)" />
                    </header>
                    <div class="tool-grid">
                      <article v-for="skill in group.items" :key="skill.name"
                        :class="['tool-card', { 'tool-card--disabled': !skillSelectable(skill), 't-is-checked': skillSelected(skill) }]">
                        <div class="tool-card-body">
                          <div class="tool-card-head">
                            <span class="tool-card-name" :title="skill.name">{{ skill.name }}</span>

                            <t-switch :value="skillSelected(skill)" :disabled="saving || !skillSelectable(skill)"
                              role="switch" :aria-checked="skillSelected(skill)" :tabindex="saving || !skillSelectable(skill) ? -1 : 0"
                              :aria-label="skill.name" :aria-description="skillReason(skill) || undefined"
                              @keydown.space.prevent="onSkillSwitch(skill, !skillSelected(skill))"
                              @keydown.enter.prevent="onSkillSwitch(skill, !skillSelected(skill))"
                              @change="(value: boolean) => onSkillSwitch(skill, value)" />
                            <span v-if="skill.version" class="tool-card-badge tool-card-badge--muted">
                              {{ $t('nexusAgent.skillBinding.version', { version: skill.version }) }}
                            </span>
                            <span v-if="skill.scope === 'builtin'" class="tool-card-badge tool-card-badge--muted">
                              {{ $t('nexusAgent.builtin') }}
                            </span>
                            <span v-if="skill.disabled" class="tool-card-badge">{{ $t('nexusAgent.disabledHere') }}</span>
                            <span v-if="skillIsOutdated(skill)" class="tool-card-badge">{{ $t('nexusAgent.skillBinding.newVersion') }}</span>
                            <span v-if="!skill.model_invocable" class="tool-card-badge tool-card-badge--muted">
                              {{ $t('nexusAgent.skillBinding.hiddenFromModel') }}
                            </span>
                            <span v-if="skill.execution === 'local'" class="tool-card-badge tool-card-badge--muted">
                              {{ $t('nexusAgent.skillBinding.runsOnHost') }}
                            </span>
                          </div>
                          <span v-if="skill.description" class="tool-card-desc">{{ skill.description }}</span>
                          <span v-if="usageOf(skill)" class="skill-card-meta">{{ usageOf(skill) }}</span>
                          <span v-if="skillReason(skill)" class="tool-card-hint">{{ skillReason(skill) }}</span>
                          <span v-if="skill.run" :class="['skill-card-meta', { 'tool-card-hint': !skill.run.ok }]">
                            <t-icon :name="skill.run.ok ? 'check-circle' : 'error-circle'" />
                            {{ skill.run.ok ? $t('nexusAgent.skillBinding.runOk')
                              : $t('nexusAgent.skillBinding.runBlocked', { reason: sandboxReasonLabel(skill.run.reason) }) }}
                          </span>
                          <span v-if="skill.disabled && !boundSkill(skill.name)" class="tool-card-hint">
                            {{ $t('nexusAgent.skillBinding.notOffered') }}
                          </span>
                          <span v-if="!skillReason(skill) && boundSkill(skill.name) && skillMissingTools(skill).length" class="tool-card-hint">
                            <t-icon name="error-circle" />
                            {{ $t('nexusAgent.skillBinding.missingTools', { tools: skillMissingTools(skill).map(toolLabel).join('、') }) }}
                          </span>
                          <div v-if="skillIsOutdated(skill) || (skill.scope === 'builtin' && canManageSpace)" class="skill-card-actions">
                            <t-link v-if="skillIsOutdated(skill)" :disabled="skill.disabled || !!skillReason(skill)" theme="primary" size="small" @click="updateSkill(skill)">
                              {{ $t('nexusAgent.skillBinding.update') }}
                            </t-link>
                            <template v-if="skill.scope === 'builtin' && canManageSpace">
                              <t-link v-if="skill.disabled" theme="primary" size="small" :disabled="switching === `skill:${skill.name}`"
                                @click="switchBuiltin('skill', skill.name, false)">{{ $t('nexusAgent.restore') }}</t-link>
                              <t-popconfirm v-else :content="$t('nexusAgent.disableHint')"
                                @confirm="switchBuiltin('skill', skill.name, true)">
                                <t-link theme="default" size="small" :disabled="switching === `skill:${skill.name}`">
                                  {{ $t('nexusAgent.disableHere') }}
                                </t-link>
                              </t-popconfirm>
                            </template>
                          </div>
                        </div>
                      </article>
                    </div>
                  </section>
                </div>
                <div v-if="!skillsLoading && !skillsError && !skills.length" class="skill-empty">
                  <p>{{ $t('nexusAgent.skillBinding.empty') }}</p>
                  <p class="skill-empty-hint">{{ $t('nexusAgent.skillBinding.emptyHint') }}</p>
                </div>
              </div>
            </div>

            <div class="setting-row setting-row-vertical">
              <div class="setting-info">
                <label>{{ $t('skillCatalog.effectiveLabel') }}</label>
                <p class="desc">{{ $t('skillCatalog.effectiveDesc') }}</p>
              </div>
              <div class="setting-control setting-control-full">
                <div class="effective-tools">
                  <div v-if="effectiveSkills.length === 0" class="effective-tools-empty">
                    {{ $t('skillCatalog.effectiveEmpty') }}
                  </div>
                  <template v-else>
                    <span v-for="bound in effectiveSkills" :key="bound.name"
                      :class="['effective-chip', { 'effective-chip--inactive': boundSkillDisabled(bound.name) }]">
                      <span class="effective-chip-label">{{ bound.name }}</span>
                      <span v-if="boundSkillDisabled(bound.name)" class="effective-chip-reason">{{ $t('nexusAgent.disabledHere') }}</span>
                    </span>
                  </template>
                </div>
              </div>
            </div>
          </div>
        </t-loading>
      </div>

      <!-- 知识库（openspec 2026-11-06-knowledge-base K1.9）：绑定后智能体获得 search_knowledge 等工具 -->
      <div v-show="currentSection === 'knowledge'" class="section">
        <div class="section-header">
          <h2>知识库</h2>
          <p class="section-description">选择智能体可检索的知识库。保存时会一并绑定知识库检索工具；每次检索仍按使用者此刻的权限过滤。</p>
        </div>
        <t-alert v-if="knowledgeError" theme="error" :message="knowledgeError" />
        <t-button v-if="knowledgeError" variant="outline" @click="retryKnowledge">{{ $t('connectionUi.refresh') }}</t-button>
        <p v-if="knowledgeLoading" role="status">{{ $t('common.loading') }}</p>
        <p v-if="enterprise" class="section-description">{{ $t('adminAgents.enterpriseKnowledge') }}</p>
        <t-checkbox-group :value="form.knowledge_bases.map(kb => kb.id)" class="kb-bind-list"
          @change="onKnowledgeChange">
          <t-checkbox v-for="kb in knowledgeBases" :key="kb.id" :value="kb.id">
            {{ kb.name }}
            <span v-if="kb.shared" class="kb-bind-tag">共享</span>
            <span class="kb-bind-desc">{{ kb.description || `${kb.knowledge_count} 个文档` }}</span>
          </t-checkbox>
        </t-checkbox-group>
        <p v-if="!knowledgeLoading && !knowledgeError && !knowledgeBases.length" class="section-description">当前空间还没有知识库，可在「知识库」页面创建。</p>
      </div>

      <!-- 工具配置 -->
      <div v-show="currentSection === 'tools'" class="section">
        <div class="settings-group">
          <template v-if="codex">
            <div class="tool-groups">
              <!-- Codex 自带能力：由 CLI 提供，只读展示，不与平台授权混在同一组。 -->
              <section class="tool-group tool-group--codex-native">
                <header class="tool-group-header">
                  <span class="tool-group-bar" />
                  <span class="tool-group-title">{{ $t('nexusAgent.runtime.codexTools') }}</span>
                  <span class="tool-group-count">{{ codexNativeTools.length }}</span>
                  <t-tag size="small" variant="light">{{ $t('nexusAgent.runtime.builtin') }}</t-tag>
                </header>
                <p class="sandbox-note">{{ $t('nexusAgent.runtime.codexToolsHint') }}</p>
                <div class="tool-grid">
                  <article v-for="tool in codexNativeTools" :key="tool.name"
                    :class="['tool-card', 'tool-card--static', { 'tool-card--disabled': !tool.available }]">
                    <div class="tool-card-body">
                      <div class="tool-card-head">
                        <span class="tool-card-name">{{ toolLabel(tool.name) }}</span>
                        <span v-if="tool.readOnly" class="tool-card-badge tool-card-badge--muted">{{ $t('nexusAgent.readOnly') }}</span>
                        <span v-if="tool.requiresApproval" class="tool-card-badge">{{ $t('nexusAgent.requiresApproval') }}</span>
                        <span v-if="!tool.available" class="tool-card-badge">{{ $t('nexusAgent.runtime.readOnlyUnavailable') }}</span>
                      </div>
                      <span class="tool-card-desc">{{ toolDescription({ name: tool.name, description: '' }) }}</span>
                      <span v-if="tool.restricted" class="tool-card-hint">{{ $t('nexusAgent.runtime.read') }}</span>
                    </div>
                  </article>
                </div>
              </section>

              <!-- 平台工具：按用途保留原有分组，统一通过本轮 toolbox 提供给 Codex。 -->
              <section class="tool-group tool-group--platform">
                <header class="tool-group-header">
                  <span class="tool-group-bar" />
                  <span class="tool-group-title">{{ $t('nexusAgent.runtime.platformTools') }}</span>
                  <span class="tool-group-count" :title="$t('toolUi.selected', { selected: platformSelectedCount, count: actionTools.length })">
                    {{ platformSelectedCount }}/{{ actionTools.length }}
                  </span>
                  <t-tag v-if="platformPartial" size="small" theme="warning">{{ $t('toolUi.partial') }}</t-tag>
                </header>
                <p class="sandbox-note">{{ $t('nexusAgent.runtime.platformToolsHint') }}</p>
                <div class="setting-row">
                  <t-input v-model="actionSearch" clearable :placeholder="$t('nexusAgent.runtime.filter')" :aria-label="$t('nexusAgent.runtime.filter')" />
                  <t-checkbox v-model="onlySelected">{{ $t('nexusAgent.runtime.selected') }}</t-checkbox>
                </div>
                <section v-if="scriptSkills.length && scriptTool" class="tool-subgroup">
                  <h4 class="tool-subheading">{{ $t('nexusAgent.runtime.scriptExecution') }}</h4>
                  <div class="tool-grid">
                    <article :class="['tool-card', { 'tool-card--disabled': !toolCompatible('run_skill') || !scriptTool.enabled_in_tenant, 't-is-checked': form.allowed_tools.includes('run_skill') }]">
                      <div class="tool-card-body">
                        <div class="tool-card-head">
                          <span class="tool-card-name">{{ toolLabel('run_skill') }}</span>
                          <t-switch role="switch" :aria-label="toolLabel('run_skill')" :aria-checked="form.allowed_tools.includes('run_skill')"
                            :value="form.allowed_tools.includes('run_skill')" :disabled="!toolCompatible('run_skill') || !scriptTool.enabled_in_tenant"
                            :tabindex="!toolCompatible('run_skill') || !scriptTool.enabled_in_tenant ? -1 : 0"
                            @change="onToolSwitch(scriptTool, Boolean($event))" />
                          <span class="tool-card-badge">{{ $t('nexusAgent.requiresApproval') }}</span>
                        </div>
                        <span class="tool-card-desc">{{ scriptSkills.map(s => s.name).join('、') }}</span>
                        <span v-if="!toolCompatible('run_skill') || !scriptTool.enabled_in_tenant" class="tool-card-hint">{{ $t('nexusAgent.runtime.restricted') }}</span>
                      </div>
                    </article>
                  </div>
                </section>
                <section v-for="group in actionGroups" :key="group.key" class="tool-subgroup">
                  <h4 class="tool-subheading">{{ group.label }}</h4>
                  <div class="tool-grid">
                    <article v-for="tool in group.items" :key="tool.name"
                      :class="['tool-card', { 'tool-card--disabled': !toolCompatible(tool.name) || !tool.enabled_in_tenant, 'tool-card--danger': tool.risk_level === 'high', 't-is-checked': form.allowed_tools.includes(tool.name) }]">
                      <div class="tool-card-body">
                        <div class="tool-card-head">
                          <span class="tool-card-name">{{ toolLabel(tool.name) }}</span>
                          <t-switch role="switch" :aria-checked="form.allowed_tools.includes(tool.name)" :aria-label="toolLabel(tool.name)"
                            :aria-description="toolCompatible(tool.name) ? undefined : $t('nexusAgent.runtime.restricted')"
                            :value="form.allowed_tools.includes(tool.name)" :disabled="!toolCompatible(tool.name) || !tool.enabled_in_tenant"
                            :tabindex="!toolCompatible(tool.name) || !tool.enabled_in_tenant ? -1 : 0"
                            @keydown.space.prevent="onToolSwitch(tool, !form.allowed_tools.includes(tool.name))"
                            @keydown.enter.prevent="onToolSwitch(tool, !form.allowed_tools.includes(tool.name))"
                            @change="(value: boolean) => onToolSwitch(tool, value)" />
                          <span v-if="tool.side_effects || tool.risk_level === 'high'" class="tool-card-badge">{{ $t('agentEditor.tools.dangerTag') }}</span>
                          <span v-if="catalog?.codex?.writes?.includes(tool.name) || (authoring.includes(tool.name) && (tool.name !== 'save_skill' || form.tool_access === 'strict'))" class="tool-card-badge">{{ $t('nexusAgent.codexApproval') }}</span>
                          <span v-if="tool.read_only" class="tool-card-badge tool-card-badge--muted">{{ $t('nexusAgent.readOnly') }}</span>
                          <span class="tool-card-badge tool-card-badge--muted">{{ $t(`nexusAgent.risk.${tool.risk || 'write'}`) }}</span>
                        </div>
                        <span class="tool-card-desc">{{ toolDescription(tool) }}</span>
                        <span v-if="!tool.enabled_in_tenant" class="tool-card-hint">{{ $t('nexusAgent.notEnabled') }}</span>
                        <span v-else-if="!toolCompatible(tool.name)" class="tool-card-hint">{{ $t('nexusAgent.runtime.restricted') }}</span>
                      </div>
                    </article>
                  </div>
                </section>
                <p v-if="!actionGroups.length" class="sandbox-note">{{ $t('nexusAgent.runtime.noMatches') }}</p>
                <details v-if="form.skills.length || form.knowledge_bases.length" open>
                  <summary>{{ $t('nexusAgent.runtime.autoRead') }}</summary>
                  <p v-if="form.skills.length">{{ toolLabel('search_skills') }} · {{ toolLabel('load_skill') }} · {{ toolLabel('read_skill_file') }} — {{ form.skills.map(s => s.name).join('、') }}</p>
                  <p v-if="form.knowledge_bases.length">{{ toolLabel('search_knowledge') }} — {{ knowledgeBases.filter(k => form.knowledge_bases.some(b => b.id === k.id)).map(k => k.name).join('、') }}</p>
                </details>
              </section>
            </div>
          </template>
          <template v-else>
          <div class="setting-row setting-row-vertical">
            <div class="setting-info">
              <label>{{ $t('agent.editor.allowedTools') }}</label>
              <p v-if="catalog?.public_tools" class="desc">
                Native · 8 个基础工具，9 个扩展工具
              </p>
              <p v-else class="desc">{{ $t('toolUi.description') }}</p>
            </div>
            <div class="setting-control setting-control-full">
              <div class="tool-groups">
                <div v-for="tier in toolCardGroups(catalog, toolGroups)" :key="tier.key" :class="tier.key ? 'tool-grid' : 'tool-groups'">
                  <h3 v-if="tier.key" class="tier-heading">{{ $t(`publicTool.${tier.key}`) }}</h3>
                <section v-for="group in tier.items" :key="group.key" :class="['tool-group', `tool-group--${group.key}`, { 'tool-card': tier.key, 't-is-checked': group.selectedCount }]">
                  <header class="tool-group-header">
                    <span class="tool-group-bar" />
                    <span class="tool-group-title">{{ group.label }}</span>
                    <span v-if="!catalog?.public_tools" class="tool-group-count">{{ $t('toolUi.selected', { selected: group.selectedCount, count: group.tools.length }) }}</span>
                    <t-tag v-if="group.usage && group.tools.some(tool => tool.requires_approval)" size="small">{{ $t('nexusAgent.requiresApproval') }}</t-tag>
                    <t-tag v-if="group.usage && group.tools.some(tool => tool.risk_level === 'high')" size="small" theme="danger">{{ $t('agentEditor.tools.dangerTag') }}</t-tag>
                    <t-tag v-if="group.partial" size="small" theme="warning">{{ $t('toolUi.partial') }}</t-tag>
                    <t-switch :value="group.selectedCount > 0" :disabled="saving || !group.compatible.length"
                      role="switch" :aria-checked="group.selectedCount > 0" :tabindex="saving || !group.compatible.length ? -1 : 0"
                      :aria-label="`${group.label} · ${$t('toolUi.master')}`" class="tool-master-switch"
                      @keydown.space.prevent="onGroupSwitch(group.key, group.selectedCount === 0)"
                      @keydown.enter.prevent="onGroupSwitch(group.key, group.selectedCount === 0)"
                      @change="(value: boolean) => onGroupSwitch(group.key, value)" />
                  </header>
                  <p v-if="group.usage" class="sandbox-note sandbox-note--ok">{{ group.usage }}</p>
                  <p v-if="catalog?.public_tools && !group.compatible.length" class="sandbox-note">{{ $t('nexusAgent.notEnabled') }}</p>
                  <p v-if="group.info?.locked && !catalog?.public_tools" class="sandbox-note">{{ $t('toolUi.baseHint') }}</p>
                  <p v-if="group.executionInfo && !group.executionInfo.available" class="sandbox-note" role="status">
                    {{ $t('nexusAgent.toolGroupSwitch.executionUnavailable', { reason: $t(`nexusAgent.groupReason.${groupReasonKey(group.executionInfo.reason)}`) }) }}
                  </p>
                  <p v-if="group.info && !group.info.available" class="sandbox-note" role="status">
                    {{ $t('nexusAgent.toolGroupSwitch.unavailable', { reason: $t(`nexusAgent.groupReason.${groupReasonKey(group.info.reason)}`) }) }}
                  </p>
                  <p v-if="group.info?.planned && !group.tools.length" class="sandbox-note">
                    {{ $t('nexusAgent.toolGroupSwitch.planned', { phase: group.info.planned }) }}
                  </p>
                  <details v-if="group.tools.length && !catalog?.public_tools">
                    <summary class="tool-details">{{ $t('nexusAgent.mySkills.advanced') }}</summary>
                  <div class="tool-grid">
                    <article v-for="tool in group.tools" :key="tool.name"
                      :class="['tool-card', { 'tool-card--disabled': !toolCompatible(tool.name) || !tool.enabled_in_tenant, 'tool-card--danger': tool.risk_level === 'high', 't-is-checked': toolSelected(tool) }]">
                      <div class="tool-card-body">
                        <div class="tool-card-head">
                          <span class="tool-card-name">{{ toolLabel(tool.name) }}</span>
                          <t-switch :value="toolSelected(tool)" :disabled="saving || !toolCompatible(tool.name) || (!tool.enabled_in_tenant && !toolSelected(tool))"
                            role="switch" :aria-checked="toolSelected(tool)" :tabindex="saving || !toolCompatible(tool.name) || (!tool.enabled_in_tenant && !toolSelected(tool)) ? -1 : 0"
                            @keydown.space.prevent="onToolSwitch(tool, !toolSelected(tool))" @keydown.enter.prevent="onToolSwitch(tool, !toolSelected(tool))"
                            :aria-label="toolLabel(tool.name)" :aria-description="toolCompatible(tool.name) ? undefined : $t('nexusAgent.codexTool')"
                            @change="(value: boolean) => onToolSwitch(tool, value)" />
                          <span v-if="tool.side_effects || tool.risk_level === 'high'" class="tool-card-badge">
                            {{ $t('agentEditor.tools.dangerTag') }}
                          </span>
                          <span v-if="tool.requires_approval" class="tool-card-badge">{{ $t('nexusAgent.requiresApproval') }}</span>
                          <span v-if="tool.read_only" class="tool-card-badge tool-card-badge--muted">{{ $t('nexusAgent.readOnly') }}</span>
                          <span class="tool-card-badge tool-card-badge--muted">{{ $t(`nexusAgent.risk.${tool.risk || 'write'}`) }}</span>
                          <span v-if="tool.builtin" class="tool-card-badge tool-card-badge--muted">{{ $t('nexusAgent.builtin') }}</span>
                        </div>
                        <span class="tool-card-desc">{{ toolDescription(tool) }}</span>
                        <span v-if="!toolCompatible(tool.name)" class="tool-card-hint">{{ $t('nexusAgent.codexTool') }}</span>
                        <span v-else-if="tool.disabled" class="tool-card-hint">
                          {{ $t('nexusAgent.disabledHere') }}
                          <t-link v-if="canManageSpace" theme="primary" size="small" :disabled="switching === `tool:${tool.name}`"
                            @click.stop.prevent="switchBuiltin('tool', tool.name, false)">{{ $t('nexusAgent.restore') }}</t-link>
                        </span>
                        <span v-else-if="!tool.enabled_in_tenant" class="tool-card-hint">
                          <template v-if="catalog?.can_enable_tools">
                            {{ $t('nexusAgent.notEnabled') }}
                            <t-link theme="primary" size="small" :disabled="enabling === tool.name"
                              @click.stop.prevent="enableTool(tool.name)">{{ $t('nexusAgent.enable') }}</t-link>
                          </template>
                          <template v-else>{{ $t('nexusAgent.enableHint') }}</template>
                        </span>
                        <span v-else-if="tool.builtin && canManageSpace" class="tool-card-hint" @click.stop.prevent>
                          <t-popconfirm :content="$t('nexusAgent.disableHint')" @confirm="switchBuiltin('tool', tool.name, true)">
                            <t-link theme="default" size="small" :disabled="switching === `tool:${tool.name}`">
                              {{ $t('nexusAgent.disableHere') }}
                            </t-link>
                          </t-popconfirm>
                        </span>
                      </div>
                    </article>
                  </div>
                  </details>
                </section>
                </div>
              </div>
            </div>
          </div>

          <div class="setting-row setting-row-vertical">
            <div class="setting-info">
              <label>{{ $t('agentEditor.tools.effectiveLabel') }}</label>
              <p class="desc">{{ $t('agentEditor.tools.effectiveDesc') }}</p>
            </div>
            <div class="setting-control setting-control-full">
              <div class="effective-tools">
                <div v-if="visibleToolNames.length === 0" class="effective-tools-empty">
                  {{ $t('agentEditor.tools.effectiveEmpty') }}
                </div>
                <template v-else>
                  <span v-for="name in visibleToolNames" :key="name"
                    :class="['effective-chip', { 'effective-chip--inactive': inactiveSelected.includes(name) }]">
                    <span class="effective-chip-label">{{ toolLabel(name) }}</span>
                    <span v-if="inactiveSelected.includes(name)" class="effective-chip-reason">{{ $t('nexusAgent.notEnabled') }}</span>
                  </span>
                </template>
              </div>
            </div>
          </div>
          </template>
        </div>
      </div>
    </div>

    <template #footer>
      <t-button variant="outline" @click="requestClose">{{ $t('common.cancel') }}</t-button>
      <t-button theme="primary" :loading="saving" :disabled="loading || saving || !!loadError || !!switching || !!enabling || waitingForSkills" @click="save">
        {{ isEdit ? $t('agent.editor.buttons.saveAndClose') : $t('agent.editor.buttons.create') }}
      </t-button>
    </template>
  <NexusMySkillsDialog v-model:visible="mySkillsOpen" :tenant-id="tenantId" @changed="loadSkills" />
  <NexusSkillReviewDialog v-model:visible="reviewOpen" :tenant-id="tenantId" @changed="loadSkills" />
  <NexusSkillInstallDialog v-model:visible="installOpen" :tenant-id="tenantId" :sandbox-profile="form.sandbox_profile"
      @installed="loadSkills" />
  </SettingsModalShell>
</template>

<script setup lang="ts">
/**
 * Create or edit a Nexus agent. Saving writes the draft and publishes a new version at once
 * (proposal decision 3), so the agent is usable in chat right after saving. If publishing fails,
 * the draft is kept and the reason is shown; the modal stays open.
 *
 * Props: `visible`, `tenantId`, `agentId` (null to create), `creationScope` (personal by default).
 * Emits `close`, `saved(agent)` and `open-model-settings` (navigation is owned by the application).
 */
import { computed, onBeforeUnmount, reactive, ref, useId, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { MessagePlugin } from 'tdesign-vue-next'
import SettingsModalShell from '@nexus-web/core/components/SettingsModalShell.vue'
import AgentAvatar from '@nexus-web/core/components/AgentAvatar.vue'
import { copyWithToast } from '@nexus-web/core/utils/clipboard'
import { levelDescriptionKey, levelLabelKey } from '@nexus-web/core/utils/reasoningEffort'
import NexusSkillInstallDialog from './NexusSkillInstallDialog.vue'
import NexusMySkillsDialog from './NexusMySkillsDialog.vue'
import { usageText } from './mySkills'
import { groupEnabled, groupReasonKey, withGroupSwitch, withGroupTools } from './nexusToolGroups'
import { toolCards, toolCardGroups, toolDisplayName, toolDisplayDescription } from '@nexus-web/core/utils/toolPresentation'
import NexusSkillReviewDialog from './NexusSkillReviewDialog.vue'
import {
  createNexusAgent, disableBuiltinResource, enableTenantTool, getAgentToolCatalog, getNativeDefaults, getNexusAgent,
  listTenantSkills, restoreBuiltinResource, updateNexusAgent, type AgentSandboxProfile,
  type AgentToolCatalog, type AgentToolEntry, type NativeDefaults, type NexusAgent, type TenantSkill,
} from '@nexus-web/core/api/nexus-agents'
import { getModelSettings, type ModelSettingsView } from '@nexus-web/core/api/nexus-models'
import { runtimeDisplayValue, runtimeStoredValue } from '@nexus-web/core/utils/runtimeBudgetUnits'
import { vNumberInputLabel } from '@nexus-web/core/directives/numberInputLabel'
import { getCaptureSettings, type CaptureSettings } from '@nexus-web/core/api/nexus-memory'
import { createEnterpriseAgent, updateEnterpriseAgent, getEnterpriseAgent, listAgentKnowledgeChoices, type AgentKnowledgeChoice } from '@nexus-web/core/api/enterprise-agents'
import { chatModelOptions, defaultChatModelId, findModelById } from '@nexus-web/core/utils/nexusModelCards'
import {
  DEFAULT_MAX_OUTPUT_TOKENS, MAX_OUTPUT_TOKENS_LIMIT, MAX_ROUNDS_LIMIT, MAX_RUN_TOKENS_LIMIT, REASONING_EFFORTS,
  CODEX_RESOURCE_TOOLS, CODEX_SUPPORTED_PLATFORM_TOOLS, CUSTOM_CODEX_PROMPT_TEMPLATE, KNOWLEDGE_TOOLS, draftFromForm, formForNewAgent, formFromAgent, skillHasNewerVersion, skillToolNeeds, validateForm,
  type AgentEditorForm,
} from './nexusAgentForm'

const props = defineProps<{ visible: boolean; tenantId: string; agentId: string | null; creationScope?: 'personal' | 'enterprise' }>()
const emit = defineEmits<{ (e: 'open-model-settings'): void; (e: 'close'): void; (e: 'saved', agent: NexusAgent): void }>()

const { t, te } = useI18n()


const currentSection = ref('basic')
const loading = ref(false)
const saving = ref(false)
const loadError = ref('')
const enabling = ref('')
const agent = ref<NexusAgent | null>(null)
const catalog = ref<AgentToolCatalog | null>(null)
const modelSettings = ref<ModelSettingsView | null>(null)
const nativeDefaults = ref<NativeDefaults | null>(null)
const explicitRuntimeFields = [
  { key: 'compaction_threshold_percent', label: 'compaction_threshold_percent', min: 1, max: 100 },
  { key: 'max_run_seconds', label: 'max_seconds', min: 1, max: 86400 },
] as const
function setExplicitRuntime(key: (typeof explicitRuntimeFields)[number]['key'], value: unknown): void {
  delete errors[key]
  form[key] = runtimeStoredValue(key === 'max_run_seconds' ? 'max_seconds' : key, value) ?? null
}
const form = reactive<AgentEditorForm>(formForNewAgent(null, '', []))
const errors = reactive<Partial<Record<keyof AgentEditorForm, string>>>({})

let epoch = 0
const isEdit = computed(() => !!props.agentId || !!agent.value)
const enterprise = computed(() => props.creationScope === 'enterprise')
const active = (current: number) => current === epoch && props.visible
const chatModels = computed(() => modelSettings.value ? chatModelOptions(modelSettings.value) : [])

/** 提示词策略只决定角色编辑入口，资源绑定与提示词独立。 */
const platformPrompt = computed(() => form.runtime_type !== 'codex' || form.codex_mode === 'custom')

const navGroups = computed(() => {
  type NavItem = { key: string; icon: string; label: string; badge?: number }
  const basicItems: NavItem[] = [
    { key: 'basic', icon: 'info-circle', label: t('agent.editor.basicInfo') },
    ...(platformPrompt.value ? [{ key: 'prompts', icon: 'file-paste', label: t('agent.editor.promptsConfig') }] : []),
    { key: 'model', icon: 'control-platform', label: t('agent.editor.modelConfig') },
    { key: 'memory', icon: 'root-list', label: t('nexusMemory.agentMemoryConfig') },
  ]
  const groups: { key: string; label: string; items: NavItem[] }[] = [
    { key: 'basic', label: t('agentEditor.navGroups.basic'), items: basicItems },
  ]
  groups.push({
    key: 'capability', label: t(codex.value ? 'nexusAgent.runtime.resources' : 'agentEditor.navGroups.capability'), items: [
      { key: 'tools', icon: 'tools', label: t('agent.editor.toolsConfig'), badge: visibleToolNames.value.length || undefined },
      { key: 'skills', icon: 'book', label: t('nexusAgent.skillBinding.navLabel'), badge: effectiveSkills.value.length || undefined },
      { key: 'knowledge', icon: 'folder', label: '知识库', badge: form.knowledge_bases.length || undefined },
    ],
  })
  return groups
})

// ---- Skills (openspec 2026-11-07-skill-evolution). The list holds the space's own skills and the builtin ones, which
// every space can see and assign. Choosing a skill grants nothing: the tools needed to read it are bound beside it.
const skills = ref<TenantSkill[]>([])
const skillsLoading = ref(false)
const skillsError = ref('')
const switching = ref('')
const installOpen = ref(false)
const mySkillsOpen = ref(false)
const reviewOpen = ref(false)
let skillsRequest = 0

async function loadSkills() {
  const current = epoch, tenant = props.tenantId
  const request = ++skillsRequest
  skillsLoading.value = true
  skillsError.value = ''
  try {
    const listed = await listTenantSkills(tenant, form.sandbox_profile)
    if (request === skillsRequest && active(current)) skills.value = listed
  } catch (error) {
    if (request === skillsRequest && active(current)) {
      skills.value = []
      skillsError.value = errorMessage(error) || t('nexusAgent.skillBinding.loadFailed')
    }
  } finally {
    if (request === skillsRequest && active(current)) skillsLoading.value = false
  }
}

const canManageSpace = computed(() => !!catalog.value?.can_enable_tools)
const offeredTools = computed(() => new Set((catalog.value?.tools || []).filter(tool => tool.enabled_in_tenant).map(tool => tool.name)))
const builtinSkills = computed(() => skills.value.filter(skill => skill.scope === 'builtin'))
const spaceSkills = computed(() => skills.value.filter(skill => skill.scope !== 'builtin'))
const boundSkill = (name: string) => form.skills.find(skill => skill.name === name)
const codex = computed(() => form.runtime_type === 'codex')
const codexModeGroup = useId()
const lockedCodex = computed(() => ({
  codex_strict: catalog.value?.codex?.strict_isolation === true,
  codex_offline: catalog.value?.codex?.network_access === false,
}))
const authoring = computed(() => form.tool_access === 'read_only' ? [] : catalog.value?.codex?.authoring_tools ?? [])
const toolCompatible = (name: string) => {
  if (!codex.value) return true
  const action = catalog.value?.tools.find(item => item.name === name)
  if (action && (!action.enabled_in_tenant || catalog.value?.group_info?.some(group =>
    group.id === action.group && !group.available))) return false
  if (form.tool_access === 'read_only' && ['schedule_manage', 'propose_memory_draft'].includes(name)) return false
  if (name === 'run_skill' && (form.tool_access !== 'standard' || !scriptSkills.value.length ||
    chosenSandboxProfile.value?.type === 'local' || chosenSandboxProfile.value?.available === false)) return false
  if (KNOWLEDGE_TOOLS.some(tool => tool === name) && !form.knowledge_bases.length) return false
  if (form.tool_access === 'read_only' && catalog.value?.codex?.writes?.includes(name)) return false
  if (catalog.value?.codex?.operations && !catalog.value.codex.operations.includes(name) && !authoring.value.includes(name)) return false
  return CODEX_SUPPORTED_PLATFORM_TOOLS.has(name) || authoring.value.includes(name)
}

// 只切换新表单的初始工具。手动选择和已保存的绑定由用户处理。
const selection = () => JSON.stringify([form.allowed_tools, form.skills])
let initialSelection = ''
watch(() => form.runtime_type, runtime => {
  if (!agent.value && (initialSelection === selection() || !catalog.value)) {
    form.allowed_tools = runtime === 'native'
      ? catalog.value?.default_tools.filter(name => offeredTools.value.has(name)) ?? []
      : []
    initialSelection = selection()
  }
  if (!platformPrompt.value && currentSection.value === 'prompts') {
    currentSection.value = 'basic'
  }
}, { flush: 'sync' })
watch(() => form.codex_mode, mode => {
  // 自定义模式预填参考 Native 的短模板；切回默认只暂存角色提示词，保存时剔除。
  if (mode === 'custom' && !form.system_prompt.trim()) form.system_prompt = CUSTOM_CODEX_PROMPT_TEMPLATE
  if (!platformPrompt.value && currentSection.value === 'prompts') {
    currentSection.value = 'basic'
  }
}, { flush: 'sync' })
// 与平台 check_skill_dependencies 一致，这些依赖由 Codex 自身接管，不能再绑定 Native 工具。
const delegated = new Set(['bash', 'list_files', 'read_file', 'search_files', 'write_file', 'edit_file',
  'job_start', 'job_wait', 'job_cancel'])
function skillTools(skill: TenantSkill) {
  const tools = skill.tools
  return codex.value ? tools.filter(name => !delegated.has(name) && name !== 'run_skill') : tools
}

/** 目录只描述最新版本。旧绑定由服务端按版本复核，不因新版不兼容被移除。 */
function skillReason(skill: TenantSkill): string {
  if (!codex.value) return ''
  if (skill.execution === 'local') return t('nexusAgent.codexLocal')
  if (skill.codex_unsupported_capability != null) {
    return t('nexusAgent.codexCapability', { name: skill.codex_unsupported_capability })
  }
  const missing = skillTools(skill).filter(name => !toolCompatible(name))
  return missing.length ? t('nexusAgent.codexDependency', { names: missing.map(toolLabel).join(', ') }) : ''
}
const blockedSkills = computed(() => new Set(skills.value.filter(skill =>
  boundSkill(skill.name)?.version_id === skill.version_id && skillReason(skill)).map(skill => skill.name)))
const waitingForSkills = computed(() => codex.value && form.skills.length > 0 &&
  (skillsLoading.value || !!skillsError.value))
const effectiveSkills = computed(() => form.skills.filter(skill => !blockedSkills.value.has(skill.name)))
const scriptSkills = computed(() => skills.value.filter(skill => skill.run?.ok && !skill.disabled &&
  skill.execution === 'sandbox' && boundSkill(skill.name)?.version_id === skill.version_id))
const actionSearch = ref('')
const onlySelected = ref(false)
/** Codex 可调用的平台动作；技能/知识库自动关联项和独立脚本入口不在这里重复列出。 */
const actionTools = computed(() => (catalog.value?.tools ?? []).filter(tool =>
  !CODEX_RESOURCE_TOOLS.has(tool.name) && tool.name !== 'run_skill' &&
  (CODEX_SUPPORTED_PLATFORM_TOOLS.has(tool.name) || !!catalog.value?.codex?.authoring_tools?.includes(tool.name))))
const actionGroups = computed(() => {
  const needle = actionSearch.value.trim().toLowerCase()
  const groups = new Map<string, AgentToolEntry[]>()
  for (const tool of actionTools.value) {
    if (onlySelected.value && !form.allowed_tools.includes(tool.name)) continue
    if (!(toolLabel(tool.name) + ' ' + toolDescription(tool)).toLowerCase().includes(needle)) continue
    const items = groups.get(tool.group) ?? []
    items.push(tool)
    groups.set(tool.group, items)
  }
  return [...groups].map(([key, items]) => ({ key, items, label: te('nexusAgent.toolGroups.' + key)
    ? t('nexusAgent.toolGroups.' + key) : catalog.value?.group_info?.find(info => info.id === key)?.label }))
})
/** 平台动作的已选数量；搜索和“仅看已选”不改变统计口径。 */
const platformSelectedCount = computed(() =>
  actionTools.value.filter(tool => form.allowed_tools.includes(tool.name)).length)
const platformPartial = computed(() =>
  platformSelectedCount.value > 0 && platformSelectedCount.value < actionTools.value.length)
/** Codex 自带能力只读展示：只读级别关闭文件写入，严格级别对命令和写入逐次审批。 */
const codexNativeTools = computed(() => (catalog.value?.codex?.native_tools ?? []).map(tool => ({
  ...tool,
  available: tool.kind !== 'write' || form.tool_access !== 'read_only',
  readOnly: tool.kind === 'plan',
  requiresApproval: tool.kind !== 'plan' && form.tool_access === 'strict',
  restricted: tool.kind === 'command' && form.tool_access === 'read_only',
})))
const scriptTool = computed(() => catalog.value?.tools.find(tool => tool.name === 'run_skill'))
const effectiveTools = computed(() => form.allowed_tools.filter(toolCompatible))
/** 统计公开入口。旧绑定继续用于保存，避免把一个子权限扩为整个工具。 */
const visibleToolNames = computed(() => {
  if (codex.value) return [...new Set(effectiveTools.value.filter(name => !CODEX_RESOURCE_TOOLS.has(name)))]
  if (!catalog.value?.public_tools) return effectiveTools.value
  const active = new Set(toolGroups.value.flatMap(group => group.tools)
    .filter(tool => tool.enabled_in_tenant && toolSelected(tool)).map(tool => tool.name))
  const draft = catalog.value.tools.find(tool => tool.name === 'manage_skill')
  if (draft?.enabled_in_tenant && toolSelected(draft)) active.add(draft.name)
  return catalog.value.public_tools.filter(entry =>
    Object.values(entry.actions).some(op => (op !== 'save_skill' || active.has('manage_skill')) && active.has(op))
    || (active.has('manage_skill') && ['read', 'write', 'edit'].includes(entry.name))).map(entry => entry.name)
})
const conflicts = computed(() => [
  ...form.allowed_tools.filter(name => !toolCompatible(name)).map(toolLabel), ...blockedSkills.value,
])
function removeConflicts() {
  if (saving.value || skillsLoading.value) return
  form.allowed_tools = effectiveTools.value
  form.skills = effectiveSkills.value
}
const skillSelected = (skill: TenantSkill) => !!boundSkill(skill.name) && !blockedSkills.value.has(skill.name)
const boundSkillDisabled = (name: string) => Boolean(skills.value.find(skill => skill.name === name)?.disabled)
const skillSelectable = (skill: TenantSkill) => !!skill.version_id
  && (skillSelected(skill) || (!skillReason(skill) && !skill.disabled))
const skillGroups = computed(() => [
  { key: 'builtin', label: t('nexusAgent.skillBinding.builtinGroup'), items: builtinSkills.value },
  { key: 'space', label: t('nexusAgent.skillBinding.spaceGroup'), items: spaceSkills.value },
].map(group => {
  const selectedCount = group.items.filter(skillSelected).length
  const toggleableCount = group.items.filter(skillSelectable).length
  return {
    ...group,
    selectedCount,
    toggleableCount,
    partial: selectedCount > 0 && selectedCount < group.items.length,
  }
}))
/** Space skills show how often they were used and when last; builtin skills carry no numbers (they are used everywhere). */
function usageOf(skill: TenantSkill): string {
  const usage = usageText(skill.use_count, skill.last_used_at)
  if (!usage) return ''
  return usage.kind === 'never' ? t('nexusAgent.usage.never') : t('nexusAgent.usage.line', { count: usage.count, when: usage.when })
}
const skillMissingTools = (skill: TenantSkill) => codex.value
  ? skillTools(skill).filter(name => !CODEX_RESOURCE_TOOLS.has(name) && !form.allowed_tools.includes(name))
  : skillToolNeeds(skillTools(skill), offeredTools.value).missing
const skillIsOutdated = (skill: TenantSkill) => skillHasNewerVersion(boundSkill(skill.name), skill.version_id)

function onSkillSwitch(skill: TenantSkill, enabled: boolean) {
  if (saving.value) return
  if (!skillSelectable(skill) || (enabled && skillReason(skill))) return
  const chosen = new Set(form.skills.map(item => item.name))
  if (enabled) chosen.add(skill.name)
  else chosen.delete(skill.name)
  onSkillsChange([...chosen])
}

function onSkillGroupSwitch(groupKey: string, enabled: boolean) {
  if (saving.value) return
  const items = skillGroups.value.find(group => group.key === groupKey)?.items || []
  if (!items.length) return
  const chosen = new Set(form.skills.map(item => item.name))
  for (const skill of items) {
    if (!skillSelectable(skill)) continue
    if (enabled) {
      if (!skillReason(skill)) chosen.add(skill.name)
    } else {
      chosen.delete(skill.name)
    }
  }
  onSkillsChange([...chosen])
}

function onSkillsChange(names: Array<string | number | boolean>) {
  const chosen = new Set(names.map(String))
  const next = [] as typeof form.skills
  for (const skill of skills.value) {
    if (!chosen.has(skill.name) || !skill.version_id) continue
    // A skill that is already bound keeps its version; a newly chosen one takes the latest.
    next.push(boundSkill(skill.name) || { name: skill.name, version_id: skill.version_id, source_tenant_id: skill.source_tenant_id })
    if (codex.value || skillReason(skill)) continue
    for (const tool of skillToolNeeds(skillTools(skill), offeredTools.value).needed) {
      if (offeredTools.value.has(tool) && !form.allowed_tools.includes(tool)) form.allowed_tools.push(tool)
    }
  }
  // Bound skills the list no longer shows (removed or hidden by an administrator) stay until the user clears them.
  const listed = new Set(skills.value.map(skill => skill.name))
  form.skills = [...next, ...form.skills.filter(skill => !listed.has(skill.name) && chosen.has(skill.name))]
}

function updateSkill(skill: TenantSkill) {
  const bound = boundSkill(skill.name)
  if (!bound || !skill.version_id || skill.disabled || skillReason(skill)) return
  bound.version_id = skill.version_id
  MessagePlugin.success(t('nexusAgent.skillBinding.updated', { name: skill.name }))
}

/** Turn a builtin tool or skill off for this space only, or back on. Published agent versions are not touched. */
async function switchBuiltin(kind: 'tool' | 'skill', name: string, off: boolean) {
  if (!props.visible || loading.value || saving.value || switching.value || enabling.value) return
  const current = epoch, tenant = props.tenantId
  switching.value = `${kind}:${name}`
  try {
    const adminApi = props.creationScope === 'enterprise'
    if (off) await disableBuiltinResource(tenant, kind, name, adminApi)
    else await restoreBuiltinResource(tenant, kind, name, adminApi)
    if (!active(current)) return
    const tools = await getAgentToolCatalog(tenant, adminApi)
    if (!active(current)) return
    void loadSkills()
    catalog.value = tools
    MessagePlugin.success(t(off ? 'nexusAgent.disableDone' : 'nexusAgent.restoreDone', { name: kind === 'tool' ? toolLabel(name) : name }))
  } catch (error) {
    if (active(current)) MessagePlugin.error(errorMessage(error) || t('nexusAgent.switchFailed'))
  } finally {
    if (active(current)) switching.value = ''
  }
}

// ---- Sandbox profile: the operator defines profiles; an agent only picks one by name. Empty means the default.
const sandboxProfiles = computed<AgentSandboxProfile[]>(() => catalog.value?.sandbox_profiles || [])
const sandboxOptions = computed(() => {
  const fallback = sandboxProfiles.value.find(profile => profile.default)
  return [
    { value: '', label: t('nexusAgent.sandboxProfile.defaultOption', { name: fallback?.display_name || fallback?.name || '-' }) },
    ...sandboxProfiles.value.map(profile => ({
      value: profile.name,
      label: t('nexusAgent.sandboxProfile.option', { name: profile.display_name || profile.name, type: sandboxTypeLabel(profile.type) })
        + (profile.available ? '' : ` · ${sandboxReasonLabel(profile.reason)}`),
    })),
  ]
})
const chosenSandboxProfile = computed(() => form.sandbox_profile
  ? sandboxProfiles.value.find(profile => profile.name === form.sandbox_profile)
  : sandboxProfiles.value.find(profile => profile.default))

function sandboxTypeLabel(type: string): string {
  const key = type === 'local' ? 'typeLocal' : type === 'docker' ? 'typeDocker' : type === 'bwrap' ? 'typeBwrap' : type === 'managed' ? 'typeManaged' : ''
  return key ? t(`nexusAgent.sandboxProfile.${key}`) : type
}

function sandboxReasonLabel(reason: string): string {
  const key = ({
    sandbox_disabled: 'reasonSandboxDisabled', sandbox_not_accepted: 'reasonNotAccepted',
    sandbox_local_not_allowed: 'reasonLocalNotAllowed', sandbox_profile_unknown: 'reasonUnknown',
    sandbox_connection_required: 'reasonConnection', sandbox_profile_paused: 'reasonPaused', sandbox_ssh_not_allowed: 'reasonSshNotAllowed',
    sandbox_unavailable: 'reasonUnavailable', local_not_allowed: 'reasonSkillLocal',
    skill_execution_not_permitted: 'reasonSkillLocal',
  } as Record<string, string>)[reason] || 'reasonOther'
  return t(`nexusAgent.sandboxProfile.${key}`)
}

// ---- Tool group switches: explicit choices live in `form.tool_groups_enabled`, defaults come from the catalog.
function onGroupSwitch(id: string, value: boolean) {
  if (saving.value) return
  const tools = toolGroups.value.find(group => group.key === id)?.compatible || []
  if (!tools.length) return
  if (catalog.value?.public_tools) {
    for (const tool of tools) onToolSwitch(tool, value)
    return
  }
  const info = (catalog.value?.group_info || []).find(item => item.id === id)
  if (info && !info.locked) form.tool_groups_enabled = withGroupSwitch(form.tool_groups_enabled, info, value)
  form.allowed_tools = withGroupTools(form.allowed_tools, tools, value)
}

function toolSelected(tool: AgentToolEntry): boolean {
  const info = catalog.value?.group_info?.find(item => item.id === tool.group)
  return toolCompatible(tool.name) && (!info || groupEnabled(info, form.tool_groups_enabled)) && form.allowed_tools.includes(tool.name)
}

function onToolSwitch(tool: AgentToolEntry, enabled: boolean) {
  if (saving.value || !toolCompatible(tool.name) || (enabled && !tool.enabled_in_tenant)) return
  const info = catalog.value?.group_info?.find(item => item.id === tool.group)
  // Old drafts can retain bindings under a closed gate. Turning on one child must not revive its siblings.
  const initial = enabled && info && !groupEnabled(info, form.tool_groups_enabled)
    ? withGroupTools(form.allowed_tools, catalog.value?.tools.filter(item => item.group === tool.group && toolCompatible(item.name)) || [], false)
    : form.allowed_tools
  const chosen = new Set(initial)
  if (enabled) chosen.add(tool.name)
  else chosen.delete(tool.name)
  form.allowed_tools = [...chosen]
  if (info && !info.locked) {
    const anySelected = (catalog.value?.tools.filter(item => item.group === tool.group && toolCompatible(item.name)) || []).some(item => chosen.has(item.name))
    form.tool_groups_enabled = withGroupSwitch(form.tool_groups_enabled, info, anySelected)
  }
}

// Knowledge bases the agent may bind: the space's own and those shared into it.
const knowledgeBases = ref<AgentKnowledgeChoice[]>([])
const knowledgeError = ref('')
const knowledgeLoading = ref(false)
async function loadKnowledgeBases(current: number, tenant: string) {
  knowledgeLoading.value = true; knowledgeError.value = ''
  try {
    const rows = await listAgentKnowledgeChoices(tenant, enterprise.value)
    if (active(current)) knowledgeBases.value = rows
  } catch (error) {
    if (active(current)) knowledgeError.value = t('nexusAgent.loadFailed')
  } finally {
    if (active(current)) knowledgeLoading.value = false
  }
}
function retryKnowledge() { if (!knowledgeLoading.value && !saving.value) void loadKnowledgeBases(epoch, props.tenantId) }

function onKnowledgeChange(ids: Array<string | number | boolean>) {
  const chosen = new Set(ids.map(String))
  const listed = new Set(knowledgeBases.value.map(kb => kb.id))
  form.knowledge_bases = [...knowledgeBases.value.filter(kb => chosen.has(kb.id))
    .map(kb => ({ id: kb.id, source_tenant_id: kb.tenant_id })),
    ...form.knowledge_bases.filter(kb => !listed.has(kb.id))]
  // Offer the knowledge tools together with the first base: those the space has enabled are added to the selection.
  if (!codex.value && form.knowledge_bases.length) {
    const enabled = new Set((catalog.value?.tools || []).filter(tool => tool.enabled_in_tenant).map(tool => tool.name))
    for (const name of KNOWLEDGE_TOOLS) {
      if (enabled.has(name) && !form.allowed_tools.includes(name)) form.allowed_tools.push(name)
    }
  }
}

// WeKnora's "default / custom" radio for max tokens; 0 in the form means "default".
const maxTokensMode = computed<'default' | 'custom'>({
  get: () => (form.max_completion_tokens > 0 ? 'custom' : 'default'),
  set: mode => { form.max_completion_tokens = mode === 'custom' ? (form.max_completion_tokens || 4096) : 0 },
})

const runTokenCapMode = computed<'unlimited' | 'custom'>({
  get: () => (form.max_run_tokens > 0 ? 'custom' : 'unlimited'),
  set: mode => { form.max_run_tokens = mode === 'custom' ? (form.max_run_tokens || 100000) : 0 },
})

const toolGroups = computed(() => {
  // Keep execution isolated in the sandbox backend while presenting terminal
  // and workspace file tools with the base tools, as in Hermes.
  const tools = (catalog.value?.tools || []).map(tool => tool.group === 'sandbox' ? { ...tool, group: 'base' } : tool)
  const infos = catalog.value?.group_info || []
  if (catalog.value?.public_tools) {
    return toolCards(catalog.value, t, te).map(({ key, label, usage, operations }) => {
      const members = tools.filter(tool => operations.includes(tool.name) && toolCompatible(tool.name))
      const selectedCount = members.filter(toolSelected).length
      const executionInfo = members.some(tool => ['bash', 'list_files', 'search_files', 'read_file', 'write_file', 'edit_file'].includes(tool.name))
        ? infos.find(info => info.id === 'sandbox') : undefined
      const info = infos.find(gate => !gate.available && members.every(tool => tool.group === gate.id))
      return { key, label, usage, info, executionInfo, selectedCount, partial: selectedCount > 0 && selectedCount < members.length,
        tools: members, compatible: members.filter(tool => tool.enabled_in_tenant || toolSelected(tool)) }
    }).filter(group => group.tools.length)
  }
  const order = [...new Set([...(catalog.value?.groups || []), ...infos.map(info => info.id), ...tools.map(tool => tool.group)])]
  return order.map(key => {
    const members = tools.filter(tool => tool.group === key)
    const info = infos.find(item => item.id === key)
    const selectedCount = members.filter(toolSelected).length
    return { key, usage: '', info, executionInfo: key === 'base' ? infos.find(item => item.id === 'sandbox') : undefined,
      selectedCount, partial: selectedCount > 0 && selectedCount < members.length,
      label: te(`nexusAgent.toolGroups.${key}`) ? t(`nexusAgent.toolGroups.${key}`) : info?.label || key,
      tools: members, compatible: members.filter(tool => toolCompatible(tool.name)) }
  }).filter(group => group.tools.length > 0 || group.info?.planned)
})

/** Selected tools the space has not enabled; the server rejects them at publish. */
const inactiveSelected = computed(() => {
  const enabled = new Set((catalog.value?.tools || []).filter(tool => tool.enabled_in_tenant).map(tool => tool.name))
  return form.allowed_tools.filter(name => !enabled.has(name))
})

function toolLabel(name: string): string {
  if (!codex.value && catalog.value?.public_tools?.some(tool => tool.name === name)) return name
  return toolDisplayName(name, t, te)
}

function toolDescription(tool: { name: string, description: string }): string {
  return toolDisplayDescription(tool, t, te)
}

function errorMessage(error: unknown): string {
  if (error && typeof error === 'object') {
    const record = error as Record<string, unknown>
    const detail = record.detail ?? record.message ?? record.error
    if (typeof detail === 'string') return detail
  }
  return error instanceof Error ? error.message : ''
}

function resetErrors() {
  for (const key of Object.keys(errors)) delete errors[key as keyof AgentEditorForm]
}

/** 关闭、重选、企业变化及卸载都作废旧链，不能用迟到的草稿继续发布。 */
function invalidate() {
  epoch++; skillsRequest++
  agent.value = null; catalog.value = null; modelSettings.value = null; nativeDefaults.value = null
  initialSelection = ''
  actionSearch.value = ''
  onlySelected.value = false
  skills.value = []; skillsError.value = ''; skillsLoading.value = false
  knowledgeBases.value = []; knowledgeError.value = ''; knowledgeLoading.value = false
  loading.value = false; saving.value = false; enabling.value = ''; switching.value = ''; loadError.value = ''
  installOpen.value = false; mySkillsOpen.value = false; reviewOpen.value = false
  Object.assign(form, formForNewAgent(null, '', [])); resetErrors()
}
async function load() {
  invalidate()
  const current = epoch, tenant = props.tenantId, id = props.agentId
  loading.value = true
  loadError.value = ''
  resetErrors()
  currentSection.value = 'basic'
  try {
    const adminApi = props.creationScope === 'enterprise'
    const [settings, tools] = await Promise.all([getModelSettings(tenant, adminApi), getAgentToolCatalog(tenant, adminApi)])
    if (!active(current)) return
    modelSettings.value = settings
    catalog.value = tools
    void loadKnowledgeBases(current, tenant)
    let legacyCapture: CaptureSettings | null = null
    if (!adminApi) legacyCapture = await getCaptureSettings(tenant).catch(() => null)
    if (!active(current)) return
    if (id) {
      const loaded = await (enterprise.value ? getEnterpriseAgent(tenant, id) : getNexusAgent(tenant, id))
      if (!active(current)) return
      agent.value = loaded
      const model = loaded.model_profile_id ? findModelById(settings, loaded.model_profile_id) : undefined
      Object.assign(form, formFromAgent(loaded, model?.options || {}))
      inheritLegacyCapture(loaded, legacyCapture)
    } else {
      agent.value = null
      const defaults = await getNativeDefaults(tenant)
      if (!active(current)) return
      nativeDefaults.value = defaults
      const enabled = new Set(tools.tools.filter(tool => tool.enabled_in_tenant).map(tool => tool.name))
      Object.assign(form, formForNewAgent(nativeDefaults.value, defaultChatModelId(settings),
        tools.default_tools.filter(name => enabled.has(name))))
      initialSelection = selection()
      if (legacyCapture) {
        form.memory_capture_enabled = legacyCapture.enabled
        form.memory_capture_model_id = legacyCapture.model_profile_id || ''
        form.memory_capacity_policy = legacyCapture.capacity_policy
      }
    }
    void loadSkills()
  } catch (error) {
    if (!active(current)) return
    loadError.value = errorMessage(error).endsWith('_response_invalid') ? t('nexusAgent.loadFailed') : errorMessage(error) || t('nexusAgent.loadFailed')
  } finally {
    if (active(current)) loading.value = false
  }
}

function inheritLegacyCapture(currentAgent: NexusAgent, legacy: CaptureSettings | null): void {
  if (!legacy) return
  const budgets = currentAgent.budgets && typeof currentAgent.budgets === 'object'
    ? currentAgent.budgets as Record<string, unknown> : {}
  const memory = budgets.memory && typeof budgets.memory === 'object'
    ? budgets.memory as Record<string, unknown> : {}
  if ('capture_enabled' in memory) return
  form.memory_capture_enabled = legacy.enabled
  form.memory_capture_model_id = legacy.model_profile_id || ''
  form.memory_capacity_policy = legacy.capacity_policy
}

// The per-skill "can its scripts run here" line depends on the chosen profile, so changing it asks again.
watch(() => form.sandbox_profile, () => { if (props.visible) void loadSkills() })

watch(() => [props.visible, props.agentId, props.tenantId, props.creationScope] as const, ([visible]) => {
  if (visible) void load()
  else invalidate()
}, { immediate: true, flush: 'sync' })
onBeforeUnmount(invalidate)

async function enableTool(name: string) {
  if (!toolCompatible(name)) return
  if (!props.visible || loading.value || saving.value || switching.value || enabling.value) return
  const current = epoch, tenant = props.tenantId
  enabling.value = name
  try {
    const adminApi = props.creationScope === 'enterprise'
    await enableTenantTool(tenant, name, adminApi)
    if (!active(current)) return
    const tools = await getAgentToolCatalog(tenant, adminApi)
    if (!active(current)) return
    catalog.value = tools
    if (toolCompatible(name) && !form.allowed_tools.includes(name)) form.allowed_tools.push(name)
    MessagePlugin.success(t('nexusAgent.enableDone', { name: toolLabel(name) }))
  } catch (error) {
    if (active(current)) MessagePlugin.error(errorMessage(error) || t('nexusAgent.enableFailed'))
  } finally {
    if (active(current)) enabling.value = ''
  }
}

function copyAgentId() {
  if (agent.value) void copyWithToast(agent.value.id, 'common.copied')
}

function goModelSettings() {
  if (!saving.value) emit('open-model-settings')
}

function requestClose() {
  if (!saving.value) emit('close')
}

async function save() {
  if (!props.visible || loading.value || saving.value || loadError.value || switching.value || enabling.value) return
  const current = epoch, tenant = props.tenantId
  if (waitingForSkills.value) return
  if (codex.value) {
    const missing = skills.value.filter(s => boundSkill(s.name)?.version_id === s.version_id)
      .flatMap(skillMissingTools)
    if (missing.length) {
      currentSection.value = 'tools'
      MessagePlugin.warning(t('nexusAgent.skillBinding.missingTools', { tools: [...new Set(missing)].map(toolLabel).join('、') }))
      return
    }
  }
  if (conflicts.value.length) {
    currentSection.value = 'basic'
    MessagePlugin.warning(t('nexusAgent.codexConflict', { names: conflicts.value.join(', ') }))
    return
  }
  resetErrors()
  Object.assign(errors, validateForm(form))
  const firstError = Object.keys(errors)[0] as keyof AgentEditorForm | undefined
  if (firstError) {
    const modelError = firstError === 'model_id' || firstError === 'compaction_threshold_percent'
    currentSection.value = modelError ? 'model' : firstError === 'system_prompt' ? 'prompts' : 'basic'
    MessagePlugin.warning(t(errors[firstError] as string))
    return
  }
  saving.value = true
  try {
    if (codex.value && !platformPrompt.value && form.system_prompt.trim()
      && !window.confirm(t('nexusAgent.runtime.clearPlatform'))) return
    if (codex.value && form.allowed_tools.includes('run_skill')) {
      const previous = agent.value?.resource_bindings ?? []
      const added = scriptSkills.value.filter(skill => !previous.some(b => b.kind === 'tool' && b.resource_id === 'run_skill')
        || !previous.some(b => b.kind === 'skill' && b.resource_version_id === skill.version_id))
      if (added.length && !window.confirm(t('nexusAgent.runtime.confirmScripts') + ' ' + added.map(s => s.name + ' v' + s.version).join(', '))) return
    }
    const body = draftFromForm(form, agent.value, nativeDefaults.value, tenant, authoring.value)
    const saved = agent.value
      ? await (enterprise.value ? updateEnterpriseAgent(tenant, agent.value.id, body) : updateNexusAgent(tenant, agent.value.id, body))
      : await (enterprise.value ? createEnterpriseAgent(tenant, body) : createNexusAgent(tenant, body))
    if (!active(current)) return
    agent.value = saved
    MessagePlugin.success(t('nexusAgent.saved'))
    emit('saved', saved)
    emit('close')
  } catch (error) {
    if (active(current)) MessagePlugin.error(errorMessage(error) || t('nexusAgent.saveFailed'))
  } finally {
    if (active(current)) saving.value = false
  }
}
</script>

<style scoped lang="less">
// Copied from WeKnora views/agent/AgentEditorModal.vue (sections basic, prompts, model, tools).
.content-wrapper {
  flex: 1;
  overflow-y: auto;
  min-height: 0;
  padding: 28px 40px 48px;
  box-sizing: border-box;
  scroll-padding-bottom: 24px;

  &--prompts {
    display: flex;
    flex-direction: column;
    overflow: hidden;
    padding-bottom: 28px;
  }
}

.section {
  width: 100%;
  animation: sectionFadeIn 0.25s ease;
}

@keyframes sectionFadeIn {
  from {
    opacity: 0;
    transform: translateY(6px);
  }

  to {
    opacity: 1;
    transform: translateY(0);
  }
}

.section-header {
  margin-bottom: 20px;

  .section-header-title {
    display: flex;
    align-items: center;
    gap: 8px;
    margin-bottom: 6px;

    h2 {
      margin: 0;
    }
  }

  h2 {
    font-size: var(--app-text-3xl);
    font-weight: 600;
    color: var(--td-text-color-primary);
    margin: 0 0 6px 0;
  }

  .section-description {
    font-size: var(--app-text-base);
    color: var(--td-text-color-secondary);
    margin: 0;
    line-height: 1.5;

    .doc-link {
      margin-left: 8px;
    }
  }
}

// 与知识库设置一致的 settings-group 样式
.settings-group {
  display: flex;
  flex-direction: column;
  gap: 0;
}

.parser-policy-block {
  padding: 16px 0;
  border-bottom: 1px solid var(--td-component-stroke);

  &__header {
    margin-bottom: 12px;

    label {
      display: block;
      font-size: var(--app-text-lg);
      font-weight: 500;
      color: var(--td-text-color-primary);
      margin-bottom: 4px;
    }

    .desc {
      margin: 0;
      font-size: var(--app-text-md);
      color: var(--td-text-color-secondary);
      line-height: 1.5;
    }
  }
}

.codex-modes {
  margin: 16px 0;
  padding: 0;
  border: 0;
  min-width: 0;
  legend { padding: 0; font-weight: 600; }
}
.codex-options {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(210px, 100%), 1fr));
  gap: 12px;
  margin-top: 12px;
}
.codex-option {
  display: flex;
  align-items: baseline;
  gap: 8px;
  cursor: pointer;
  input { margin: 0; accent-color: var(--td-brand-color); }
  padding: 14px;
  border: 1px solid var(--td-component-stroke);
  border-radius: var(--td-radius-medium);
  &:hover, &:focus-within { border-color: var(--td-brand-color); }
  &:has(input:checked) {
    background: var(--td-brand-color-light);
    border-color: var(--td-brand-color);
  }
  small { display: block; margin-top: 4px; font: var(--td-font-body-small); color: var(--td-text-color-secondary); }
}
.codex-limits {
  border-top: 1px solid var(--td-component-stroke);
  summary { cursor: pointer; padding: 14px 0; font-weight: 500; }
}

.setting-row {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 24px;
  padding: 16px 0;
  border-bottom: 1px solid var(--td-component-stroke);
  min-width: 0;

  &:last-child {
    border-bottom: none;
  }

  &.setting-row-vertical {
    flex-direction: column;
    gap: 12px;

    .setting-info {
      max-width: 100%;
      padding-right: 0;
    }
  }

  // 强调行：用于"智能体类型"这类对用户影响最大、需要突出的关键配置。
  // 视觉上只做极轻度强调 —— 左侧 3px 品牌色竖条 + label 加粗。
  &.setting-row--emphasize {
    position: relative;
    padding-left: 14px;

    &::before {
      content: '';
      position: absolute;
      left: 0;
      top: 18px;
      bottom: 18px;
      width: 3px;
      border-radius: var(--app-radius-xs);
      background: var(--td-brand-color);
    }

    .setting-info label {
      font-weight: 600;
    }
  }

  &.setting-row--field-highlight {
    border-radius: var(--app-radius-sm);
    animation: agent-field-flash 0.8s ease-in-out 3;
  }
}

@keyframes agent-field-flash {
  0%,
  100% {
    background-color: transparent;
    box-shadow: none;
  }

  50% {
    background-color: var(--td-warning-color-light);
    box-shadow: inset 0 0 0 1px rgba(237, 123, 47, 0.35);
  }
}

.setting-info {
  flex: 0 0 42%;
  max-width: 42%;
  min-width: 0;
  padding-right: 0;

  &.full-width {
    max-width: 100%;
    padding-right: 0;
  }

  .setting-info-header {
    display: flex;
    align-items: center;
    justify-content: space-between;
    margin-bottom: 4px;

    label {
      margin-bottom: 0;
    }
  }

  label {
    font-size: var(--app-text-lg);
    font-weight: 500;
    color: var(--td-text-color-primary);
    display: block;
    margin-bottom: 4px;

    .required {
      color: var(--td-error-color);
      margin-left: 2px;
    }
  }

  .desc {
    font-size: var(--app-text-md);
    color: var(--td-text-color-secondary);
    margin: 0;
    line-height: 1.5;

    .hint {
      color: var(--td-warning-color);
    }
  }
}

.setting-control {
  flex: 1 1 58%;
  min-width: 0;
  max-width: 58%;
  display: flex;
  justify-content: flex-end;
  align-items: flex-start;
  overflow: hidden;

  .reasoning-effort-select {
    width: 100%;
    max-width: 220px;
  }

  &.setting-control-full {
    width: 100%;
    min-width: 100%;
    max-width: 100%;
    justify-content: flex-start;
  }

  &.max-tokens-control {
    flex-direction: column;
    align-items: flex-end;
    gap: 8px;

    :deep(.t-input-number) {
      width: 140px;
    }
  }

  // 让 select 和 input 占满控件区域
  :deep(.t-select),
  :deep(.t-input),
  :deep(.t-textarea) {
    width: 100%;
    min-width: 0;
  }

  :deep(.t-select-input) {
    min-width: 0;
  }

  :deep(.t-select .t-tag) {
    max-width: 160px;
  }

  :deep(.t-select .t-tag__text) {
    display: block;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  :deep(.t-input-number) {
    width: 120px;
  }
}


.name-input-wrapper {
  display: flex;
  align-items: center;
  gap: 12px;
  width: 100%;

  .name-input {
    flex: 1;
  }
}

.agent-id-field {
  display: flex;
  align-items: center;
  gap: 4px;
  width: 100%;
  padding: 6px 8px 6px 12px;
  background: var(--td-bg-color-secondarycontainer);
  border: 1px solid var(--td-component-stroke);
  border-radius: var(--app-radius-sm);

  .agent-id-value {
    flex: 1;
    min-width: 0;
    margin: 0;
    padding: 0;
    background: none;
    border: none;
    font-family: var(--app-font-family-mono);
    font-size: var(--app-text-md);
    line-height: 1.5;
    color: var(--td-text-color-primary);
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .agent-id-copy {
    flex-shrink: 0;
    color: var(--td-text-color-secondary);

    &:hover {
      color: var(--td-brand-color);
    }
  }
}

/* 滚动条：与设置弹窗一致 */
.content-wrapper::-webkit-scrollbar {
  width: 6px;
}

.content-wrapper::-webkit-scrollbar-track {
  background: var(--td-bg-color-container);
}

.content-wrapper::-webkit-scrollbar-thumb {
  background: var(--td-gray-color-5);
  border-radius: var(--app-radius-xs);
}

.content-wrapper::-webkit-scrollbar-thumb:hover {
  background: var(--td-gray-color-6);
}

// 模式提示样式
.mode-hint {
  display: flex;
  align-items: center;
  padding: 10px 14px;
  background: var(--td-success-color-light);
  border-radius: var(--app-radius-sm);
  border: 1px solid var(--td-success-color-focus);
  color: var(--td-brand-color);
  font-size: var(--app-text-md);
  line-height: 1.5;
}

// 过渡动画
// Slider 样式
.slider-wrapper {
  display: flex;
  align-items: center;
  gap: 16px;
  width: 100%;

  :deep(.t-slider) {
    flex: 1;
  }
}

.slider-value {
  width: 40px;
  text-align: right;
  font-family: var(--app-font-family-mono);
  font-size: var(--app-text-base);
  color: var(--td-text-color-primary);
}

.max-tokens-value {
  font-family: var(--app-font-family-mono);
  font-variant-numeric: tabular-nums;
  font-size: var(--app-text-sm);
  color: var(--td-text-color-placeholder);
}

// 推荐问题列表

.kb-bind-list { display: flex; flex-direction: column; gap: 10px; }
.kb-bind-tag { margin-left: 6px; padding: 0 6px; border-radius: var(--app-radius-pill); font-size: var(--app-text-xs);
  color: var(--td-brand-color); background: var(--td-brand-color-1); }
.kb-bind-desc { margin-left: 8px; color: var(--td-text-color-secondary); font-size: var(--app-text-xs); }

/* Skills (openspec 2026-11-07-skill-evolution). Shares `.tool-groups` / `.tool-grid` / `.tool-card` layout with tools. */
.skill-alert { margin-bottom: 12px; }
.skill-install-button { margin-top: 8px; margin-right: 8px; }
.tool-group--skill-builtin .tool-group-bar { background: var(--td-brand-color); }
.tool-group--skill-space .tool-group-bar { background: var(--td-success-color); }
.skill-card-meta { font-size: var(--app-text-xs); color: var(--td-text-color-secondary); line-height: 1.4; }
.skill-card-actions { display: flex; flex-wrap: wrap; gap: 12px; margin-top: 2px; }
.skill-empty { width: 100%; padding: 24px 0; text-align: center; color: var(--td-text-color-secondary); }
.skill-empty-hint { margin-top: 4px; font-size: var(--app-text-xs); }
.sandbox-control { display: flex; flex-direction: column; gap: 6px; align-items: stretch; }
.sandbox-note { margin: 0; font-size: var(--app-text-xs); line-height: 1.5; color: var(--td-warning-color); }
.sandbox-note--ok { color: var(--td-text-color-secondary); }
.tools-overview {
  display: flex;
  flex-direction: column;
  gap: 10px;
  margin-bottom: 12px;
  padding: 12px 14px;
  background: var(--td-bg-color-secondarycontainer);
  border-radius: var(--app-radius-lg);
  border: 1px solid var(--td-component-stroke);
}

.tools-overview-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px 12px;

  &--preset {
    border-top: 1px dashed var(--td-component-stroke);
    padding-top: 10px;
    justify-content: space-between;
  }
}

.tools-status-chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 4px 10px;
  font-size: var(--app-text-md);
  color: var(--td-text-color-secondary);
  background: var(--td-bg-color-container);
  border-radius: var(--app-radius-pill);
  border: 1px solid var(--td-component-stroke);

  .t-icon {
    color: var(--td-text-color-secondary);
    font-size: var(--app-text-base);
  }

  .tools-status-metric {
    display: inline-flex;
    align-items: baseline;
    gap: 4px;

    strong {
      font-size: var(--app-text-base);
      font-weight: 600;
      color: var(--td-text-color-primary);
    }
  }

  .tools-status-sep {
    color: var(--td-text-color-placeholder);
  }

  &--warn {
    color: var(--td-warning-color);
    background: var(--td-warning-color-1);
    border-color: var(--td-warning-color-light);

    .t-icon {
      color: var(--td-warning-color);
    }
  }
}

// ===== 按组的卡片网格 =====
.tool-groups {
  display: flex;
  flex-direction: column;
  gap: 22px;
  width: 100%;
}

.tool-group {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.tool-group-header {
  flex-wrap: wrap;
  display: flex;
  align-items: center;
  gap: 8px;
  padding-bottom: 2px;

  .tool-group-bar {
    display: inline-block;
    width: 3px;
    height: 14px;
    border-radius: var(--app-radius-xs);
    background: var(--td-brand-color);
  }

  .tool-group-title {
    font-size: var(--app-text-md);
    font-weight: 600;
    color: var(--td-text-color-primary);
    letter-spacing: 0.2px;
  }

  .tool-group-count {
    min-width: 20px;
    padding: 0 6px;
    font-size: var(--app-text-xs);
    color: var(--td-text-color-secondary);
    background: var(--td-bg-color-secondarycontainer);
    border-radius: var(--app-radius-pill);
    text-align: center;
    line-height: 18px;
  }

  .tool-group-warning {
    margin-left: auto;
    display: inline-flex;
    align-items: center;
    gap: 4px;
    padding: 2px 8px;
    font-size: var(--app-text-sm);
    color: var(--td-warning-color);
    background: var(--td-warning-color-1);
    border: 1px solid var(--td-warning-color-light);
    border-radius: var(--app-radius-pill);

    .t-icon {
      font-size: var(--app-text-md);
    }
  }
}

// 不同分组的左侧色条
.tool-group--codex-native .tool-group-bar {
  background: var(--td-gray-color-6);
}

.tool-group--platform .tool-group-bar {
  background: var(--td-brand-color);
}

.tool-group--base .tool-group-bar {
  background: var(--td-gray-color-6);
}

.tool-group--rag .tool-group-bar {
  background: var(--td-brand-color);
}

.tool-group--wiki_read .tool-group-bar {
  background: var(--td-success-color);
}

.tool-group--wiki_edit .tool-group-bar {
  background: var(--td-warning-color);
}

.tool-group--wiki_issue .tool-group-bar {
  background: var(--td-purple-5, #8e56dd);
}

.tool-group--data .tool-group-bar {
  background: var(--td-cyan-6, #09a3b7);
}

// 统一两列网格；小屏退化单列
.tool-master-switch { margin-left: auto; flex-shrink: 0; }

.tier-heading { grid-column: 1 / -1; margin: 0; font-size: var(--app-text-md); }

// Codex 平台工具仍按用途细分；子标题比来源分组低一级。
.tool-subgroup {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.tool-subheading {
  margin: 2px 0 0;
  font-size: var(--app-text-sm);
  font-weight: 600;
  color: var(--td-text-color-secondary);
}
.tool-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
  width: 100%;

  @media (max-width: 720px) {
    grid-template-columns: 1fr;
  }
}

// ===== 工具子项卡片与独立开关 =====
.tool-card {
  margin: 0; // 清掉 TDesign checkbox 默认外边距
  padding: 12px 14px;
  background: var(--td-bg-color-container);
  border-radius: var(--app-radius-md);
  border: 1px solid var(--td-component-stroke);
  transition: border-color var(--app-motion-base), background var(--app-motion-base);
  overflow: hidden;

  &:hover:not(.tool-card--disabled) {
    border-color: var(--td-brand-color);
    background: var(--td-brand-color-1);
  }

  // checkbox 的勾选框 + label 改造
  :deep(.t-checkbox__input) {
    margin-top: 2px;
    flex-shrink: 0;
  }

  :deep(.t-checkbox__label) {
    flex: 1;
    min-width: 0;
    padding-left: 10px;
  }

  &.t-is-checked {
    border-color: var(--td-brand-color);
    background: var(--td-brand-color-1);
  }

  &--disabled {
    cursor: not-allowed;
    opacity: 0.6;
  }

  &--danger {
    border-color: var(--td-warning-color-light);

    &:hover:not(.tool-card--disabled) {
      border-color: var(--td-warning-color);
      background: var(--td-warning-color-1);
    }

    &.t-is-checked {
      border-color: var(--td-warning-color);
      background: var(--td-warning-color-1);
    }
  }

  // Codex 自带能力只读展示，不响应悬停，避免看起来可切换。
  &--static {
    background: var(--td-bg-color-secondarycontainer);

    &:hover:not(.tool-card--disabled) {
      border-color: var(--td-component-stroke);
      background: var(--td-bg-color-secondarycontainer);
    }
  }
}

.tool-card-body {
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-width: 0;
}

.tool-card-head {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  min-width: 0;
}

.tool-card-name {
  font-size: var(--app-text-md);
  font-weight: 500;
  color: var(--td-text-color-primary);
  line-height: 1.4;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  flex: 0 1 auto;
  min-width: 0;
}

.tool-card-badge {
  flex: 0 0 auto;
  font-size: var(--app-text-2xs);
  line-height: 1;
  padding: 3px 6px;
  color: var(--td-warning-color);
  background: transparent;
  border: 1px solid var(--td-warning-color-light);
  border-radius: var(--app-radius-xs);
  letter-spacing: 0.3px;
}

.tool-card-desc {
  font-size: var(--app-text-sm);
  color: var(--td-text-color-secondary);
  line-height: 1.5;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.tool-card-hint {
  font-size: var(--app-text-xs);
  color: var(--td-warning-color);
  font-style: italic;
  line-height: 1.4;
}

.tool-card--disabled {

  .tool-card-name,
  .tool-card-desc {
    color: var(--td-text-color-placeholder);
  }
}

// ===== 有效工具预览（芯片组）=====
.effective-tools {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  padding: 12px;
  background: var(--td-bg-color-container);
  border-radius: var(--app-radius-md);
  border: 1px dashed var(--td-component-stroke);
  min-height: 52px;
  align-items: flex-start;
}

.effective-chip {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 3px 10px;
  font-size: var(--app-text-sm);
  line-height: 18px;
  color: var(--td-brand-color);
  background: color-mix(in srgb, var(--td-brand-color) 10%, transparent);
  border: 1px solid color-mix(in srgb, var(--td-brand-color) 22%, transparent);
  border-radius: var(--app-radius-pill);
  max-width: 100%;
}

.effective-chip-label {
  font-weight: 500;
}

.effective-chip-reason {
  font-size: var(--app-text-xs);
  color: var(--td-warning-color);
  font-style: normal;

  &::before {
    content: "· ";
    color: var(--td-text-color-placeholder);
    margin-right: 2px;
  }
}

.effective-chip--inactive {
  color: var(--td-text-color-placeholder);
  background: var(--td-bg-color-secondarycontainer);
  border-color: var(--td-component-stroke);

  .effective-chip-label {
    text-decoration: line-through;
  }
}

.effective-tools-empty {
  font-size: var(--app-text-sm);
  color: var(--td-text-color-placeholder);
  font-style: italic;
}


.textarea-with-template {
  position: relative;
  width: 100%;
}


.system-prompt-textarea {
  width: 100%;
  font-family: var(--app-font-family-mono);
  font-size: var(--app-text-md);

  :deep(textarea) {
    resize: vertical !important;
    min-height: 200px;
  }
}

// 占位符标签组样式
.placeholder-tags {
  margin-top: 6px;
  display: flex;
  align-items: center;
  gap: 5px;
  font-size: var(--app-text-sm);
  line-height: 1.4;
  overflow-x: auto;
  white-space: nowrap;
  padding-bottom: 4px;

  // 隐藏滚动条但保持可滚动
  scrollbar-width: thin;

  &::-webkit-scrollbar {
    height: 4px;
  }

  &::-webkit-scrollbar-thumb {
    background: rgba(0, 0, 0, 0.1);
    border-radius: var(--app-radius-xs);
  }

  .placeholder-label {
    color: var(--td-text-color-secondary);
    flex-shrink: 0;
  }

  .placeholder-hint {
    color: var(--td-text-color-placeholder);
    font-size: var(--app-text-xs);
    user-select: none;
    flex-shrink: 0;
  }

  .placeholder-tag {
    display: inline-flex;
    align-items: center;
    padding: 1px 5px;
    border-radius: var(--app-radius-xs);
    font-family: var(--app-font-family-mono);
    font-size: var(--app-text-xs);
    color: var(--td-text-color-primary);
    background-color: var(--td-bg-color-secondarycontainer);
    cursor: pointer;
    transition: all var(--app-motion-base);
    user-select: none;
    border: 1px solid transparent;
    flex-shrink: 0;

    &:hover {
      color: var(--td-brand-color);
      background-color: var(--td-brand-color-light);
      border-color: var(--td-brand-color-focus);
    }

    &:active {
      background-color: var(--td-brand-color-focus);
    }
  }
}


.tool-card-badge--muted {
  background: var(--td-bg-color-container-hover);
  color: var(--td-text-color-secondary);
}
.tool-details { cursor: pointer; color: var(--td-brand-color); padding: 8px 0; }
</style>

<!-- Non-scoped: TDesign teleports select popups outside this component. -->
<style lang="less">
.reasoning-level-select-popup {
  padding: 4px;

  .t-select-option {
    height: auto !important;
    padding: 6px 10px;
    border-radius: var(--app-radius-sm);
    margin: 2px 0;
    white-space: normal;
  }
}

.reasoning-level-option {
  display: flex;
  flex-direction: column;
  gap: 2px;
  line-height: 1.35;
  min-width: 0;

  &__title {
    font-size: var(--app-text-md);
    color: var(--td-text-color-primary);
  }

  &__hint {
    font-size: var(--app-text-sm);
    color: var(--td-text-color-placeholder);
    word-break: break-word;
  }
}
</style>

<!-- 编辑器的窄屏布局只作用于本弹窗，保留其他设置弹窗的布局约定。 -->
<style lang="less">
@media (max-width: 760px) {
  .settings-modal-shell.agent-editor-shell {
    padding: 12px;
    .settings-modal { height: calc(100dvh - 24px); max-height: calc(100dvh - 24px); }
    .settings-container { flex-direction: column; }
    .settings-sidebar { width: 100%; border-right: 0; border-bottom: 1px solid var(--td-component-stroke); }
    .sidebar-header { padding: 16px 52px 12px 16px; }
    .settings-nav { display: flex; flex: none; gap: 4px; overflow-x: auto; overflow-y: hidden; padding: 8px; }
    .nav-group-title { display: none; }
    .nav-item { flex: none; margin: 0; white-space: nowrap; min-height: 40px; }
    .settings-content { min-height: 0; }
    .content-wrapper { padding: 20px 16px; }
    .setting-row { flex-direction: column; gap: 12px; }
    .setting-info, .setting-control { flex: none; width: 100%; max-width: 100%; }
    .setting-control { justify-content: flex-start; }
    .settings-footer { padding: 12px 16px; }
    .settings-footer-actions { flex-wrap: wrap; justify-content: flex-end; }
    .close-btn { top: 10px; right: 10px; width: 40px; height: 40px; }
  }
}
</style>
