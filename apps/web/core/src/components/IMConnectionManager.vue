<template>
  <div class="im-panel">
    <t-alert v-if="error" theme="error" :message="error" />
    <div class="channels-section">
      <div class="channels-header">
        <span class="channels-title">{{ scope === 'available' ? $t('integrations.enterpriseBotsTitle') : scope === 'personal' ? $t('integrations.personalBotsTitle') : $t('agentEditor.im.channelsTitle') }}</span>
        <IntegrationsAgentFilter v-model="filterAgentId" :agents="agents" />
        <span class="channels-count">{{ channels.length }}</span>
      </div>

      <p v-if="scope === 'available'" class="channels-description">{{ $t('integrations.enterpriseBotsDescription') }}</p>
      <p v-else-if="scope === 'personal'" class="channels-description">{{ $t('integrations.personalBotsDescription') }}</p>
      <t-loading :loading="loading" size="small" class="channels-loading-wrap">
        <div v-if="!loading && channels.length === 0 && !editable" class="channels-empty">
          <t-empty :description="$t('agentEditor.im.empty')" />
        </div>

        <div v-else-if="!loading" class="channel-grid">
          <article v-for="channel in channels" :key="channel.id" :tabindex="scope === 'available' ? undefined : 0" :role="scope === 'available' ? undefined : 'button'" @keydown.enter.self="openDrawer(channel)"
            class="channel-card" :class="{'channel-card--clickable': scope !== 'available', 'channel-card--binding': scope === 'available' || (scope === 'personal' && channel.kind !== 'wechat' && channel.status === 'binding')}" @click="openDrawer(channel)">
            <div class="channel-card__badge" :class="`channel-card__badge--${channel.platform}`">
              <img v-if="platformLogo(channel.platform)" :src="platformLogo(channel.platform)"
                :alt="platformLabel(channel.platform)" class="channel-card__logo" />
              <t-icon v-else name="chat-message" size="22px" />
            </div>
            <div class="channel-card__body">
              <div class="channel-card__header">
                <h3 class="channel-card__title">{{ channel.name || $t('agentEditor.im.unnamed') }}</h3><t-tag v-if="scope === 'available' && channel.member_bound" size="small" theme="success">{{ label('本人已关联', 'My account is linked') }}</t-tag>
                <t-tag v-if="!channel.enabled" size="small" variant="light" theme="warning">
                  {{ $t('agentEditor.im.disabled') }}
                </t-tag>
              </div>
              <span v-if="agentDisplayName(channel)" class="channel-card__agent-name">
                {{ agentDisplayName(channel) }}
              </span>
            </div>
            <div v-if="scope === 'available' || (scope === 'personal' && channel.kind !== 'wechat' && channel.status === 'binding')" class="connection-binding-actions">
              <t-button :loading="claimLoading === channel.id" :disabled="saving || !!claimLoading || channel.status !== 'active' && channel.status !== 'binding'" :theme="channel.member_bound ? 'default' : 'primary'" variant="outline" @click.stop="showClaim(channel)">{{ channel.member_bound ? label('重新绑定', 'Rebind') : $t('integrations.accountBinding.title') }}</t-button>
              <t-popconfirm v-if="scope === 'available' && channel.member_bound" :content="label('解除本人绑定？历史会话保留。', 'Unbind your account? History remains.')" @confirm="leave(channel)"><t-button variant="text" @click.stop>{{ label('解绑', 'Unbind') }}</t-button></t-popconfirm>
            </div>
            <div v-if="editable" class="channel-card__actions" @click.stop>
              <t-dropdown trigger="click" placement="bottom-right" attach="body" :options="channelMenuOptions(channel)"
                @click="handleChannelMenuClick($event, channel)">
                <t-button variant="text" shape="square" size="small" class="channel-card__action-btn channel-card__more"
                  @click.stop>
                  <template #icon><t-icon name="ellipsis" /></template>
                </t-button>
              </t-dropdown>
              <t-popconfirm :content="$t('agentEditor.im.deleteConfirm')"
                :confirm-btn="{ content: $t('common.delete'), theme: 'danger' }"
                :cancel-btn="{ content: $t('common.cancel') }" placement="bottom-right"
                @confirm="() => handleDelete(channel.id)">
                <t-tooltip :content="$t('common.delete')" placement="top">
                  <t-button theme="danger" shape="square" variant="text" size="small"
                    class="channel-card__action-btn channel-card__delete" @click.stop>
                    <template #icon><t-icon name="delete" /></template>
                  </t-button>
                </t-tooltip>
              </t-popconfirm>
            </div>
          </article>

          <button v-if="editable" type="button" class="channel-card channel-card--add"
            @click="openCreate">
            <span class="channel-card__badge" aria-hidden="true">
              <t-icon name="add" />
            </span>
            <div class="channel-card__body">
              <div class="channel-card__header">
                <span class="channel-card__title">{{ $t('agentEditor.im.addChannel') }}</span>
              </div>
            </div>
            <span class="channel-card__actions channel-card__actions--spacer" aria-hidden="true" />
          </button>
        </div>
      </t-loading>
    </div>

    <SettingDrawer v-model:visible="showCreateDialog" :confirm-disabled="saving || !editable" :cancel-disabled="saving" :close-on-overlay-click="!saving" :close-on-esc-keydown="!saving" class="im-channel-drawer" :title="drawerTitle"
      :description="drawerStepDescription" storage-key="setting-drawer:im-channel" width="560px"
      :confirm-loading="saving" :confirm-text="drawerConfirmText" :hide-footer="!editable"
      @confirm="handleDrawerConfirm" @cancel="resetForm">
      <template #headerIcon>
        <img v-if="platformLogo(formData.platform)" :src="platformLogo(formData.platform)"
          :alt="platformLabel(formData.platform)" class="drawer-platform-icon" />
        <t-icon v-else name="chat-message" />
      </template>

      <template v-if="wizardStep > 0" #footer-left>
        <t-button variant="outline" @click="prevWizardStep">
          {{ $t('datasource.back') }}
        </t-button>
      </template>

      <t-alert v-if="error" theme="error" :message="error" />
      <div class="im-steps">
        <div v-for="(title, i) in stepTitles" :key="i"
          :class="['im-step', { active: wizardStep === i, done: wizardStep > i }]">
          <span class="im-step-num">
            <t-icon v-if="wizardStep > i" name="check" class="im-step-check" />
            <template v-else>{{ i + 1 }}</template>
          </span>
          <span class="im-step-title">{{ title }}</span>
        </div>
      </div>

      <!-- Step 1: Basic -->
      <div v-if="wizardStep === 0" class="im-step-body">
        <section class="setting-drawer__section im-drawer__section">
          <h4 class="setting-drawer__section-title">{{ $t('agentEditor.im.sectionChannel') }}</h4>

          <div class="form-item">
            <label class="form-label required">{{ $t('integrations.boundAgent') }}</label>
            <div class="agent-field-row">
              <t-select v-model="formData.target_agent_id" :options="agentOptions" filterable :aria-label="$t('integrations.boundAgent')"
                :placeholder="$t('integrations.selectAgentPlaceholder')" />
            </div>
          </div>

          <div class="form-item">
            <label class="form-label required">{{ $t('agentEditor.im.platform') }}</label>
            <t-select :aria-label="$t('agentEditor.im.platform')" v-model="formData.platform" :disabled="!!editingChannel" class="im-platform-select"
              @change="onPlatformChange">
              <template v-if="platformLogo(formData.platform)" #prefixIcon>
                <img :src="platformLogo(formData.platform)" :alt="platformLabel(formData.platform)"
                  class="im-platform-select-prefix" />
              </template>
              <t-option v-for="item in platformOptions" :key="item.value" :value="item.value" :label="item.label">
                <div class="im-platform-select-option">
                  <img :src="item.logo" :alt="item.label" class="im-platform-select-option__icon" />
                  <span>{{ item.label }}</span>
                </div>
              </t-option>
            </t-select>
          </div>

          <div class="form-item">
            <label class="form-label">{{ $t('agentEditor.im.channelName') }}</label>
            <t-input :aria-label="$t('agentEditor.im.channelName')" v-model="formData.name" :placeholder="$t('agentEditor.im.channelNamePlaceholder')"
              @focus="channelNameTouched = true" />
            <p v-if="!editingChannel" class="form-desc">{{ $t('agentEditor.im.channelNameDefaultHint') }}</p>
          </div>

          <div v-if="editingChannel && editable" class="setting-row setting-row--last">
            <div class="setting-info">
              <label>{{ $t('agentEditor.im.enabled') }}</label>
            </div>
            <div class="setting-control">
              <t-switch v-model="editingEnabled" size="small" />
            </div>
          </div>
        </section>
      </div>

      <!-- Step 2: Connection -->
      <div v-else-if="wizardStep === 1" class="im-step-body">
        <section v-if="formData.platform !== 'wechat'" class="setting-drawer__section im-drawer__section">
          <h4 class="setting-drawer__section-title">{{ $t('agentEditor.im.sectionAccess') }}</h4>

          <div class="form-item">
            <label class="form-label required">{{ $t('agentEditor.im.mode') }}</label>
            <div class="option-chips">
              <button type="button" class="option-chip"
                :class="{ 'option-chip--active': formData.mode === 'websocket' }"
                :disabled="formData.platform === 'mattermost' || !!editingChannel && formData.platform === 'wecom'"
                @click="formData.mode = 'websocket'">
                {{ formData.platform === 'dingtalk' ? 'Stream' : 'WebSocket' }}
              </button>
              <button v-if="formData.platform !== 'dingtalk'" :disabled="!!editingChannel && formData.platform === 'wecom'" type="button" class="option-chip" :class="{ 'option-chip--active': formData.mode === 'webhook' }"
                @click="formData.mode = 'webhook'">
                Webhook
              </button>
            </div>
            <p class="form-desc">
              {{ formData.platform === 'mattermost' ? $t('agentEditor.im.mattermostModeHint') :
                formData.platform === 'yunzhijia' ? $t('agentEditor.im.yunzhijiaModeHint') :
                  $t('agentEditor.im.modeHint') }}
            </p>
          </div>

          <div class="form-item">
            <label class="form-label required">{{ $t('agentEditor.im.outputMode') }}</label>
            <div class="option-chips">
              <button type="button" class="option-chip"
                :class="{ 'option-chip--active': formData.output_mode === 'stream' }"
                @click="formData.output_mode = 'stream'">
                {{ $t('agentEditor.im.outputStream') }}
              </button>
              <button type="button" class="option-chip"
                :class="{ 'option-chip--active': formData.output_mode === 'full' }"
                @click="formData.output_mode = 'full'">
                {{ $t('agentEditor.im.outputFull') }}
              </button>
            </div>
          </div>
        </section>

        <section class="setting-drawer__section im-drawer__section">
          <h4 class="setting-drawer__section-title">{{ $t('agentEditor.im.sectionSession') }}</h4>
          <div class="form-item">
            <label class="form-label required">{{ $t('agentEditor.im.sessionMode') }}</label>
            <div class="option-chips">
              <button type="button" class="option-chip"
                :class="{ 'option-chip--active': formData.session_mode === 'user' }"
                @click="formData.session_mode = 'user'">
                {{ $t('agentEditor.im.sessionModeUser') }}
              </button>
              <button type="button" class="option-chip"
                :class="{ 'option-chip--active': formData.session_mode === 'thread' }"
                :disabled="!platformSupportsThread(formData.platform)" @click="formData.session_mode = 'thread'">
                {{ $t('agentEditor.im.sessionModeThread') }}
              </button>
            </div>
            <p class="form-desc">{{ $t('agentEditor.im.sessionModeHint') }}</p>
          </div>

          <div class="form-item">
            <label class="form-label">{{ $t('agentEditor.im.replyLanguage') }}</label>
            <t-select :aria-label="$t('agentEditor.im.replyLanguage')" v-model="formData.locale" :options="localeOptions" />
            <p class="form-desc">{{ $t('agentEditor.im.replyLanguageHint') }}</p>
          </div>
        </section>

        <section v-if="editingChannel && formData.mode === 'webhook'"
          class="setting-drawer__section im-drawer__section">
          <h4 class="setting-drawer__section-title">{{ $t('agentEditor.im.sectionCallback') }}</h4>
          <div class="form-item">
            <label class="form-label">{{ $t('agentEditor.im.callbackUrl') }}</label>
            <div class="callback-url-control">
              <t-input :model-value="getCallbackUrl(editingChannel)" readonly
                class="mono-text-input callback-url-input" />
              <t-button size="small" variant="text" :title="$t('common.copy')" @click="copyUrl(editingChannel)">
                <t-icon name="file-copy" />
              </t-button>
            </div>
          </div>
        </section>
      </div>

      <!-- Step 3: File knowledge base -->
      <div v-else-if="wizardStep === 2" class="im-step-body">
        <section class="setting-drawer__section im-drawer__section">
          <h4 class="setting-drawer__section-title">{{ $t('agentEditor.im.sectionKnowledge') }}</h4>
          <div class="form-item">
            <label class="form-label">{{ $t('agentEditor.im.fileKnowledgeBase') }}</label>
            <t-select :aria-label="$t('agentEditor.im.fileKnowledgeBase')" v-model="formData.knowledge_base_id"
              :placeholder="$t('agentEditor.im.fileKnowledgeBasePlaceholder')" clearable filterable>
              <t-option v-for="kb in knowledgeBases" :key="kb.id" :value="kb.id" :label="kb.name" />
            </t-select>
            <p class="form-desc">{{ $t('agentEditor.im.fileKnowledgeBaseHint') }}</p>
          </div>
        </section>
      </div>

      <!-- Step 4: Credentials -->
      <div v-else class="im-step-body">
        <section class="setting-drawer__section im-drawer__section">
          <h4 class="setting-drawer__section-title">{{ $t('agentEditor.im.sectionCredentials') }}</h4>
          <div class="drawer-form">
            <!-- WeCom credentials -->
            <template v-if="formData.platform === 'wecom'">
              <div class="platform-link-hint">
                <a href="https://work.weixin.qq.com/" target="_blank" rel="noopener noreferrer" class="doc-link">
                  {{ $t('agentEditor.im.wecomConsole') }}
                  <t-icon name="link" class="link-icon" />
                </a>
                <span class="hint-text">{{ $t('agentEditor.im.consoleTip') }}</span>
              </div>
              <template v-if="formData.mode === 'websocket'">
                <div class="form-item">
                  <label class="form-label">Bot ID</label>
                  <t-input aria-label="Bot ID" v-model="formData.credentials.bot_id" placeholder="Bot ID" />
                </div>
                <div class="form-item">
                  <label class="form-label">Bot Secret</label>
                  <t-input aria-label="Bot Secret" v-model="formData.credentials.bot_secret" type="password" placeholder="Bot Secret" />
                </div>
                <div class="form-item">
                  <label class="form-label">WebSocket Endpoint</label>
                  <t-input aria-label="WebSocket Endpoint" v-model="formData.credentials.ws_endpoint" placeholder="wss://openws.work.weixin.qq.com" />
                  <p class="form-desc">{{ $t('agentEditor.im.wecomWSEndpointHint') }}</p>
                </div>
              </template>
              <template v-else>
                <div class="form-item">
                  <label class="form-label">Corp ID</label>
                  <t-input aria-label="Corp ID" v-model="formData.credentials.corp_id" placeholder="Corp ID" />
                </div>
                <div class="form-item">
                  <label class="form-label">Agent Secret</label>
                  <t-input aria-label="Agent Secret" v-model="formData.credentials.agent_secret" type="password" placeholder="Agent Secret" />
                </div>
                <div class="form-item">
                  <label class="form-label">Token</label>
                  <t-input aria-label="Token" v-model="formData.credentials.token" placeholder="Token" />
                </div>
                <div class="form-item">
                  <label class="form-label">EncodingAESKey</label>
                  <t-input aria-label="EncodingAESKey" v-model="formData.credentials.encoding_aes_key" placeholder="EncodingAESKey" />
                </div>
                <div class="form-item">
                  <label class="form-label">Corp Agent ID</label>
                  <t-input-number aria-label="Corp Agent ID" v-model="formData.credentials.corp_agent_id" placeholder="Corp Agent ID"
                    style="width: 100%;" />
                </div>
                <div class="form-item">
                  <label class="form-label">API Base URL</label>
                  <t-input aria-label="API Base URL" v-model="formData.credentials.api_base_url" placeholder="https://qyapi.weixin.qq.com" />
                  <p class="form-desc">{{ $t('agentEditor.im.wecomAPIBaseURLHint') }}</p>
                </div>
              </template>
            </template>

            <!-- Feishu / Lark credentials — same fields, different open platform -->
            <template v-if="formData.platform === 'feishu' || formData.platform === 'lark'">
              <div class="platform-link-hint">
                <a :href="openPlatformConsole.url" target="_blank" rel="noopener noreferrer" class="doc-link">
                  {{ $t(openPlatformConsole.labelKey) }}
                  <t-icon name="link" class="link-icon" />
                </a>
                <span class="hint-text">{{ $t('agentEditor.im.consoleTip') }}</span>
              </div>
              <div class="form-item">
                <label class="form-label">App ID</label>
                <t-input aria-label="App ID" v-model="formData.credentials.app_id" placeholder="App ID" />
              </div>
              <div class="form-item">
                <label class="form-label">App Secret</label>
                <t-input aria-label="App Secret" v-model="formData.credentials.app_secret" type="password" placeholder="App Secret" />
              </div>
              <div class="form-item">
                <label class="form-label">Base URL</label>
                <t-input aria-label="Base URL" v-model="formData.credentials.api_base_url" placeholder="https://open.feishu.cn" />
                <p class="form-desc">{{ $t('agentEditor.im.feishuAPIBaseURLHint') }}</p>
              </div>
              <template v-if="formData.mode === 'webhook'">
                <div class="form-item">
                  <label class="form-label">Verification Token</label>
                  <t-input aria-label="Verification Token" v-model="formData.credentials.verification_token" placeholder="Verification Token" />
                </div>
                <div class="form-item">
                  <label class="form-label">Encrypt Key</label>
                  <t-input aria-label="Encrypt Key" v-model="formData.credentials.encrypt_key" type="password" placeholder="Encrypt Key" />
                </div>
              </template>
            </template>

            <!-- Slack credentials -->
            <template v-if="formData.platform === 'slack'">
              <div class="platform-link-hint">
                <a href="https://api.slack.com/apps" target="_blank" rel="noopener noreferrer" class="doc-link">
                  {{ $t('agentEditor.im.slackConsole') }}
                  <t-icon name="link" class="link-icon" />
                </a>
                <span class="hint-text">{{ $t('agentEditor.im.consoleTip') }}</span>
              </div>
              <template v-if="formData.mode === 'websocket'">
                <div class="form-item">
                  <label class="form-label">App Token</label>
                  <t-input aria-label="App Token" v-model="formData.credentials.app_token" type="password" placeholder="xapp-..." />
                </div>
                <div class="form-item">
                  <label class="form-label">Bot Token</label>
                  <t-input aria-label="Bot Token" v-model="formData.credentials.bot_token" type="password" placeholder="xoxb-..." />
                </div>
              </template>
              <template v-else>
                <div class="form-item">
                  <label class="form-label">Bot Token</label>
                  <t-input aria-label="Bot Token" v-model="formData.credentials.bot_token" type="password" placeholder="xoxb-..." />
                </div>
                <div class="form-item">
                  <label class="form-label">Signing Secret</label>
                  <t-input aria-label="Signing Secret" v-model="formData.credentials.signing_secret" type="password" placeholder="Signing Secret" />
                </div>
              </template>
            </template>

            <!-- Telegram credentials -->
            <template v-if="formData.platform === 'telegram'">
              <div class="platform-link-hint">
                <a href="https://t.me/BotFather" target="_blank" rel="noopener noreferrer" class="doc-link">
                  {{ $t('agentEditor.im.telegramConsole') }}
                  <t-icon name="link" class="link-icon" />
                </a>
                <span class="hint-text">{{ $t('agentEditor.im.consoleTip') }}</span>
              </div>
              <div class="form-item">
                <label class="form-label">Bot Token</label>
                <t-input aria-label="Bot Token" v-model="formData.credentials.bot_token" type="password" placeholder="123456789:AABBccdd..." />
              </div>
              <template v-if="formData.mode === 'webhook'">
                <div class="form-item">
                  <label class="form-label">Secret Token</label>
                  <t-input aria-label="Secret Token" v-model="formData.credentials.secret_token" type="password"
                    placeholder="Secret Token (optional)" />
                </div>
              </template>
            </template>

            <!-- DingTalk credentials -->
            <template v-if="formData.platform === 'dingtalk'">
              <div class="platform-link-hint">
                <a href="https://open.dingtalk.com/" target="_blank" rel="noopener noreferrer" class="doc-link">
                  {{ $t('agentEditor.im.dingtalkConsole') }}
                  <t-icon name="link" class="link-icon" />
                </a>
                <span class="hint-text">{{ $t('agentEditor.im.consoleTip') }}</span>
              </div>
              <div class="form-item">
                <label class="form-label">Client ID (AppKey)</label>
                <t-input aria-label="Client ID (AppKey)" v-model="formData.credentials.client_id" placeholder="Client ID / AppKey" />
              </div>
              <div class="form-item">
                <label class="form-label">Client Secret (AppSecret)</label>
                <t-input aria-label="Client Secret (AppSecret)" v-model="formData.credentials.client_secret" type="password"
                  placeholder="Client Secret / AppSecret" />
              </div>
              <div class="form-item">
                <label class="form-label">{{ $t('agentEditor.im.dingtalkCardTemplateId') }}</label>
                <t-input :aria-label="$t('agentEditor.im.dingtalkCardTemplateId')" v-model="formData.credentials.card_template_id"
                  placeholder="xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx.schema" />
                <p class="form-desc">{{ $t('agentEditor.im.dingtalkCardTemplateIdHint') }}</p>
              </div>
            </template>

            <!-- QQBot credentials -->
            <template v-if="formData.platform === 'qqbot'">
              <div class="platform-link-hint">
                <a href="https://q.qq.com/" target="_blank" rel="noopener noreferrer" class="doc-link">
                  {{ $t('agentEditor.im.qqbotConsole') }}
                  <t-icon name="link" class="link-icon" />
                </a>
                <span class="hint-text">{{ $t('agentEditor.im.consoleTip') }}</span>
              </div>
              <div class="form-item">
                <label class="form-label">App ID</label>
                <t-input aria-label="App ID" v-model="formData.credentials.app_id" placeholder="QQBot App ID" />
              </div>
              <div class="form-item">
                <label class="form-label">App Secret</label>
                <t-input aria-label="App Secret" v-model="formData.credentials.client_secret" type="password" placeholder="QQBot App Secret" />
              </div>
              <div class="form-item">
                <label class="form-label">API Base URL</label>
                <t-input aria-label="API Base URL" v-model="formData.credentials.api_base_url" placeholder="https://api.sgroup.qq.com" />
                <p class="form-desc">{{ $t('agentEditor.im.qqbotAPIBaseURLHint') }}</p>
              </div>
              <div class="form-item">
                <label class="form-label">Gateway URL</label>
                <t-input aria-label="Gateway URL" v-model="formData.credentials.gateway_url" placeholder="wss://api.sgroup.qq.com/websocket/" />
                <p class="form-desc">{{ $t('agentEditor.im.qqbotGatewayURLHint') }}</p>
              </div>
            </template>

            <!-- Mattermost credentials -->
            <template v-if="formData.platform === 'mattermost'">
              <div class="platform-link-hint">
                <a href="https://developers.mattermost.com/integrate/webhooks/outgoing/" target="_blank"
                  rel="noopener noreferrer" class="doc-link">
                  {{ $t('agentEditor.im.mattermostConsole') }}
                  <t-icon name="link" class="link-icon" />
                </a>
                <span class="hint-text">{{ $t('agentEditor.im.consoleTip') }}</span>
              </div>
              <div class="form-item">
                <label class="form-label">Site URL</label>
                <t-input aria-label="Site URL" v-model="formData.credentials.site_url" placeholder="https://mattermost.example.com" />
              </div>
              <div class="form-item">
                <label class="form-label">Bot Token</label>
                <t-input aria-label="Bot Token" v-model="formData.credentials.bot_token" type="password" placeholder="Bot Token" />
              </div>
              <div class="form-item">
                <label class="form-label">Outgoing Webhook Token</label>
                <t-input aria-label="Outgoing Webhook Token" v-model="formData.credentials.outgoing_token" type="password"
                  placeholder="Token from Outgoing Webhook" />
              </div>
              <div class="form-item">
                <label class="form-label">Bot User ID</label>
                <t-input aria-label="Bot User ID" v-model="formData.credentials.bot_user_id" placeholder="Optional — filter bot self-messages" />
              </div>
              <div class="settings-group">
                <div class="setting-row setting-row--last">
                  <div class="setting-info">
                    <label>{{ $t('agentEditor.im.mattermostPostToMain') }}</label>
                    <p class="desc">{{ $t('agentEditor.im.mattermostPostToMainHint') }}</p>
                  </div>
                  <div class="setting-control">
                    <t-switch :value="!!formData.credentials.post_to_main" size="small"
                      @change="(v: boolean) => { formData.credentials.post_to_main = v }" />
                  </div>
                </div>
              </div>
            </template>

            <!-- Yunzhijia credentials -->
            <template v-if="formData.platform === 'yunzhijia'">
              <div class="form-item">
                <label class="form-label required">{{ $t('agentEditor.im.yunzhijiaSendMsgUrl') }}</label>
                <t-input :aria-label="$t('agentEditor.im.yunzhijiaSendMsgUrl')" v-model="formData.credentials.send_msg_url"
                  placeholder="https://www.yunzhijia.com/gateway/robot/webhook/send?yzjtype=0&yzjtoken=..." />
                <p class="form-desc">
                  {{ $t('agentEditor.im.yunzhijiaSendMsgUrlHint') }}
                  <a href="https://www.yunzhijia.com/opendocs/docs.html#/guide/im/robot" target="_blank"
                    rel="noopener noreferrer" class="doc-link">
                    {{ $t('agentEditor.im.yunzhijiaRobotDoc') }}
                  </a>
                </p>
              </div>
              <div class="form-item">
                <label class="form-label">{{ $t('agentEditor.im.yunzhijiaSecret') }}</label>
                <t-input :aria-label="$t('agentEditor.im.yunzhijiaSecret')" v-model="formData.credentials.secret" type="password"
                  :placeholder="$t('agentEditor.im.yunzhijiaSecretPlaceholder')" />
                <p class="form-desc">{{ $t('agentEditor.im.yunzhijiaSecretHint') }}</p>
              </div>
              <div class="form-item">
                <label class="form-label">{{ $t('agentEditor.im.yunzhijiaAppId') }}</label>
                <t-input :aria-label="$t('agentEditor.im.yunzhijiaAppId')" v-model="formData.credentials.app_id"
                  :placeholder="$t('agentEditor.im.yunzhijiaAppIdPlaceholder')" />
                <p class="form-desc">
                  {{ $t('agentEditor.im.yunzhijiaAppCredentialHint') }}
                  <a href="https://www.yunzhijia.com/developers/" target="_blank" rel="noopener noreferrer"
                    class="doc-link">
                    {{ $t('agentEditor.im.yunzhijiaImageDoc') }}
                  </a>
                </p>
              </div>
              <div class="form-item">
                <label class="form-label">{{ $t('agentEditor.im.yunzhijiaAppSecret') }}</label>
                <t-input :aria-label="$t('agentEditor.im.yunzhijiaAppSecret')" v-model="formData.credentials.app_secret" type="password"
                  :placeholder="$t('agentEditor.im.yunzhijiaAppSecretPlaceholder')" />
              </div>
              <div class="form-item">
                <label class="form-label">{{ $t('agentEditor.im.yunzhijiaTimeout') }}</label>
                <t-input-number :aria-label="$t('agentEditor.im.yunzhijiaTimeout')" v-model="formData.credentials.timeout_seconds" placeholder="10" :min="1" :max="60"
                  style="width: 100%;" />
                <p class="form-desc">{{ $t('agentEditor.im.yunzhijiaTimeoutHint') }}</p>
              </div>
              <div class="form-item">
                <label class="form-label required">{{ $t('agentEditor.im.yunzhijiaAllowedHostSuffix') }}</label>
                <t-input :aria-label="$t('agentEditor.im.yunzhijiaAllowedHostSuffix')" v-model="formData.credentials.allowed_webhook_host_suffix" placeholder="yunzhijia.com" />
                <p class="form-desc">{{ $t('agentEditor.im.yunzhijiaAllowedHostSuffixHint') }}</p>
              </div>
            </template>

            <!-- WeChat credentials (QR code binding) -->
            <template v-if="formData.platform === 'wechat'">
              <p class="form-desc">{{ $t('agentEditor.im.wechatHint') }}</p>

              <!-- Already bound state -->
              <div v-if="wechatBound" class="wechat-bound-status">
                <t-icon name="check-circle-filled" class="bound-icon" />
                <span>{{ $t('agentEditor.im.wechatBindSuccess') }}</span>
                <t-button size="small" variant="outline" theme="default" :loading="wechatLoading" @click="startWeChatBinding">
                  {{ $t('agentEditor.im.wechatRebind') }}
                </t-button>
              </div>

              <!-- QR code binding flow -->
              <div v-else class="wechat-qr-section">
                <!-- Initial state: show bind button -->
                <div v-if="!wechatQRContent" class="wechat-bind-action">
                  <t-button theme="default" variant="outline" :loading="wechatLoading" @click="startWeChatBinding">
                    <template #icon><t-icon name="scan" /></template>
                    {{ $t('agentEditor.im.wechatScanBind') }}
                  </t-button>
                </div>

                <!-- QR code displayed -->
                <div v-else class="wechat-qr-display">
                  <div class="qr-container">
                    <QRCode :value="wechatQRContent" :size="200" />
                    <div v-if="wechatQRStatus === 'expired'" class="qr-expired-overlay" @click="startWeChatBinding">
                      <t-icon name="refresh" class="refresh-icon" />
                      <span>{{ $t('agentEditor.im.wechatQRExpired') }}</span>
                    </div>
                  </div>
                  <p class="qr-hint">
                    <template v-if="wechatQRStatus === 'scaned'">
                      {{ $t('agentEditor.im.wechatBinding') }}
                    </template>
                    <template v-else>
                      {{ $t('agentEditor.im.wechatScanning') }}
                    </template>
                  </p>
                </div>
              </div>
            </template>
          </div>
        </section>
      </div>
    </SettingDrawer>

    <IMAccountBindingDialog v-if="claim" :code="claim.code" :expires-at="claim.expires_at"
      :channel-name="claim.channel.name || platformLabel(claim.channel.platform)"
      :platform-name="platformLabel(claim.channel.platform)" :platform-logo="platformLogo(claim.channel.platform)"
      :agent-name="agentDisplayName(claim.channel)" @close="claim = null" />
    <SettingDrawer :visible="!!accountChannel" :title="label('绑定成员账号', 'Member accounts')" :confirm-loading="saving" :confirm-disabled="!accountUser || !externalAccount" @confirm="saveAccount()" @cancel="accountChannel = null" @update:visible="value => { if (!value) accountChannel = null }">
      <t-alert theme="info" :message="label('已有企业微信通讯录身份的成员可直接使用。也可由管理员关联账号，或由成员在我的 IM 连接自行绑定。', 'WeCom directory identities work automatically. Admins may link accounts; members may also bind in My IM connections.')" />
      <t-alert v-if="error" theme="error" :message="error" />
      <t-form layout="vertical"><t-form-item :label="label('企业成员', 'Enterprise member')"><t-select v-model="accountUser" filterable :options="accountChoices.map(row => ({value: row.user_id, label: row.display_name}))" /></t-form-item><t-form-item :label="label('外部账号标识', 'External account ID')"><t-input v-model="externalAccount" :maxlength="128" /></t-form-item></t-form>
      <article v-for="row in accounts" :key="row.user_id" class="account-mapping"><span>{{ row.display_name }} · {{ row.external_user_id }}</span><t-popconfirm :content="label('解除此成员的绑定？', 'Unlink this member?')" @confirm="saveAccount(row.user_id, null)"><t-button variant="text" :disabled="saving">{{ label('解绑', 'Unlink') }}</t-button></t-popconfirm></article>
    </SettingDrawer>
  </div>
</template>

<script setup lang="ts">
/** 布局来源：WeKnora e1f9a6166 IMChannelPanel.vue；仅替换 Nexus 契约、归属和成员映射。 */
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { MessagePlugin, QRCode } from 'tdesign-vue-next'
import SettingDrawer from './settings/SettingDrawer.vue'
import IntegrationsAgentFilter from './IntegrationsAgentFilter.vue'
import IMAccountBindingDialog from './IMAccountBindingDialog.vue'
import { useAuthStore } from '../stores/auth'
import { listNexusAgents } from '../api/nexus-agents'
import { createAgentChannel, deleteAgentChannel, listEnterpriseChannels, listChannelAgentNames, beginWechatBinding, pollWechatBinding, issueChannelClaim, unbindChannelMember, fetchChannelPolicy, fetchConnectionPermissions, listEndpointKnowledge, type AgentChannel, type ChannelKind } from '../api/enterprise-connections'
import { PERSONAL_IM_KINDS, ENTERPRISE_IM_KINDS, listMyIMConnections, updateIMConnection, listIMAccounts, listIMAccountChoices, mapIMAccount, type AccountBinding, type AccountChoice } from '../api/im-connections'
import wecomLogo from '../assets/img/im/wecom.svg'
import feishuLogo from '../assets/img/im/feishu.svg'
import larkLogo from '../assets/img/im/lark.svg'
import slackLogo from '../assets/img/im/slack.svg'
import telegramLogo from '../assets/img/im/telegram.svg'
import dingtalkLogo from '../assets/img/im/dingtalk.svg'
import mattermostLogo from '../assets/img/im/mattermost.svg'
import wechatLogo from '../assets/img/im/wechat.svg'
import qqbotLogo from '../assets/img/im/qqbot.png'
import yunzhijiaLogo from '../assets/img/im/yunzhijia.svg'
const props = withDefaults(defineProps<{ tenantId: string; scope: 'enterprise' | 'personal' | 'available'; agentId?: string }>(), { agentId: '' })
const { t, locale } = useI18n(), auth = useAuthStore()
const zh = computed(() => locale.value.startsWith('zh'))
const label = (cn: string, en: string) => zh.value ? cn : en
const logos: Record<string, string> = { wecom: wecomLogo, feishu: feishuLogo, lark: larkLogo, slack: slackLogo, telegram: telegramLogo, dingtalk: dingtalkLogo, mattermost: mattermostLogo, wechat: wechatLogo, qqbot: qqbotLogo, yunzhijia: yunzhijiaLogo }
const platformLogo = (platform: string) => logos[platform] || ''
const platformLabel = (platform: string) => t(`agentEditor.im.${platform}`)
type PanelChannel = AgentChannel & { platform: string; enabled: boolean }
interface Credentials {
  bot_id: string; bot_secret: string; ws_endpoint: string; corp_id: string; agent_secret: string; token: string; encoding_aes_key: string; corp_agent_id?: number; api_base_url: string
  app_id: string; app_secret: string; verification_token: string; encrypt_key: string; app_token: string; bot_token: string; signing_secret: string; secret_token: string
  card_template_id: string; client_id: string; client_secret: string; gateway_url: string; site_url: string; outgoing_token: string; bot_user_id: string; post_to_main: boolean
  send_msg_url: string; secret: string; timeout_seconds: number; allowed_webhook_host_suffix: string
}
function defaultCredentials(): Credentials { return { bot_id: '', bot_secret: '', ws_endpoint: '', corp_id: '', agent_secret: '', token: '', encoding_aes_key: '', corp_agent_id: undefined, api_base_url: '', app_id: '', app_secret: '', verification_token: '', encrypt_key: '', app_token: '', bot_token: '', signing_secret: '', secret_token: '', card_template_id: '', client_id: '', client_secret: '', gateway_url: '', site_url: '', outgoing_token: '', bot_user_id: '', post_to_main: false, send_msg_url: '', secret: '', timeout_seconds: 10, allowed_webhook_host_suffix: 'yunzhijia.com' } }
function defaultForm() { return { target_agent_id: props.agentId || '', platform: props.scope === 'personal' ? 'wechat' : 'wecom', name: '', mode: props.scope === 'personal' ? 'longpoll' : 'websocket', output_mode: 'full', session_mode: 'user', locale: '', knowledge_base_id: '', credentials: defaultCredentials() } }
const channelNameTouched = ref(false)
const formData = ref(defaultForm()), rows = ref<PanelChannel[]>([])
const filterAgentId = ref(props.agentId), agents = ref<Array<{id: string; name: string}>>([]), knowledgeBases = ref<Array<{id: string; name: string}>>([])
const loading = ref(false), saving = ref(false), error = ref(''), ready = ref(false), policyAllowed = ref(false), managed = ref(false)
const editable = computed(() => ready.value && (props.scope === 'enterprise' ? managed.value : props.scope === 'personal' && policyAllowed.value))
const channels = computed(() => filterAgentId.value ? rows.value.filter(row => row.agent_id === filterAgentId.value) : rows.value)
const agentOptions = computed(() => agents.value.map(agent => ({label: agent.name, value: agent.id})))
const platformOptions = computed(() => {
  const kinds = props.scope === 'personal' ? PERSONAL_IM_KINDS : ENTERPRISE_IM_KINDS
  const allowed = new Set(kinds.map(platform))
  // 旧连接可继续编辑既有平台；禁用的平台选择不会开放跨分类新建。
  if (editingChannel.value) allowed.add(editingChannel.value.platform)
  return Object.keys(logos).filter(value => allowed.has(value)).map(value => ({ value, label: platformLabel(value), logo: logos[value] }))
})
const localeOptions = computed(() => [{value: '', label: label('默认语言', 'Default language')}, ...['zh-CN', 'zh-TW', 'en-US', 'ja-JP', 'ko-KR', 'ru-RU'].map(value => ({value, label: value}))])
const showCreateDialog = ref(false), editingChannel = ref<PanelChannel | null>(null), editingEnabled = ref(true), wizardStep = ref(0)
const stepTitles = computed(() => ['stepBasic', 'stepConnection', 'stepKnowledge', 'stepCredentials'].map(key => t(`agentEditor.im.${key}`)))
const drawerTitle = computed(() => editingChannel.value ? label('编辑 IM 连接', 'Edit IM connection') : t('agentEditor.im.addChannel'))
const drawerStepDescription = computed(() => stepTitles.value[wizardStep.value] || '')
const drawerConfirmText = computed(() => t(wizardStep.value < 3 ? 'common.next' : 'common.save'))
const openPlatformConsole = computed(() => formData.value.platform === 'lark' ? {url: 'https://open.larksuite.com/app', labelKey: 'agentEditor.im.larkConsole'} : {url: 'https://open.feishu.cn/app', labelKey: 'agentEditor.im.feishuConsole'})
const claim = ref<{code: string; expires_at: string; channel: PanelChannel} | null>(null)
const claimLoading = ref<string | null>(null)
let claimEpoch = 0
const wechatLoading = ref(false), wechatQRContent = ref(''), wechatQRStatus = ref(''), wechatChannel = ref<PanelChannel | null>(null)
const activeWechat = computed(() => wechatChannel.value || (editingChannel.value?.platform === 'wechat' ? editingChannel.value : null))
const wechatBound = computed(() => !wechatQRContent.value && !!activeWechat.value?.bound && activeWechat.value.status === 'active')
const accountChannel = ref<PanelChannel | null>(null), accounts = ref<AccountBinding[]>([]), accountChoices = ref<AccountChoice[]>([]), accountUser = ref(''), externalAccount = ref('')
let epoch = 0, formEpoch = 0, qrEpoch = 0, timer: ReturnType<typeof setTimeout> | undefined
const fail = (reason: unknown) => reason instanceof Error ? reason.message : t('common.operationFailed')
function platform(kind: ChannelKind): string { return kind.startsWith('wecom') ? 'wecom' : kind === 'qq' ? 'qqbot' : kind }
function panel(row: AgentChannel): PanelChannel { return {...row, platform: platform(row.kind), enabled: row.status !== 'disabled'} }
function kindFor(): ChannelKind { return (formData.value.platform === 'wecom' ? (formData.value.mode === 'webhook' ? 'wecom_app' : 'wecom_bot') : formData.value.platform === 'qqbot' ? 'qq' : formData.value.platform) as ChannelKind }
function agentDisplayName(channel: PanelChannel) { return agents.value.find(agent => agent.id === channel.agent_id)?.name || '' }
function platformSupportsThread(value: string) { return ['slack', 'mattermost', 'feishu', 'lark', 'telegram', 'yunzhijia'].includes(value) }
function stopWeChatPolling() { qrEpoch++; if (timer) clearTimeout(timer); timer = undefined; wechatQRContent.value = ''; wechatQRStatus.value = ''; wechatLoading.value = false }
function resetForm() { claimEpoch++; claimLoading.value = null; formEpoch++; stopWeChatPolling(); showCreateDialog.value = false; editingChannel.value = null; wechatChannel.value = null; claim.value = null; formData.value = defaultForm(); wizardStep.value = 0 }
async function loadAgentChoices(): Promise<Array<{id: string; name: string}>> {
  if (props.scope === 'enterprise') return (await listChannelAgentNames(props.tenantId)).filter(agent => agent.ownership === 'enterprise' && agent.canMaintainPublished)
  return (await listNexusAgents(props.tenantId)).filter(agent => agent.status === 'active')
}
async function loadChannels() {
  const current = ++epoch
  resetForm(); accountChannel.value = null; accounts.value = []; rows.value = []; agents.value = []; ready.value = false; saving.value = false; loading.value = true; error.value = ''
  try {
    const [allAgents, permissions, policy] = await Promise.all([loadAgentChoices(), fetchConnectionPermissions(props.tenantId), fetchChannelPolicy(props.tenantId)])
    if (current !== epoch) return
    managed.value = permissions.includes('enterprise_agents:manage'); policyAllowed.value = policy.personal_external_channels
    agents.value = allAgents
    const data = props.scope === 'enterprise' ? (await listEnterpriseChannels(props.tenantId)).filter(row => !row.personal_binding) : (await listMyIMConnections(props.tenantId))[props.scope === 'personal' ? 'personal' : 'enterprise']
    if (current !== epoch) return
    rows.value = data.map(panel); ready.value = true
    // File destinations require content-maintenance access; listing errors don't hide connections.
    try { const choices = await listEndpointKnowledge(props.tenantId, props.scope === 'enterprise'); if (current === epoch) knowledgeBases.value = choices } catch { if (current === epoch) knowledgeBases.value = [] }
  } catch (reason) { if (current === epoch) error.value = fail(reason) }
  finally { if (current === epoch) loading.value = false }
}
function onPlatformChange(value: string | number | boolean) {
  const current = String(value)
  formData.value.credentials = defaultCredentials(); stopWeChatPolling(); wechatChannel.value = null
  formData.value.mode = current === 'wechat' ? 'longpoll' : ['mattermost', 'yunzhijia'].includes(current) ? 'webhook' : 'websocket'
  formData.value.output_mode = current === 'wechat' ? 'full' : 'stream'
  if (!platformSupportsThread(current)) formData.value.session_mode = 'user'
}
function openCreate() { if (!editable.value) return; resetForm(); formData.value.target_agent_id = props.agentId || filterAgentId.value || ''; showCreateDialog.value = true }
function openDrawer(row: PanelChannel) {
  if (props.scope === 'available') return
  resetForm(); editingChannel.value = row; editingEnabled.value = row.enabled
  formData.value = {...defaultForm(), target_agent_id: row.agent_id, platform: row.platform, name: row.name, mode: row.mode || 'websocket', output_mode: row.output_mode || 'full', session_mode: row.session_mode || 'user', locale: row.locale || '', knowledge_base_id: row.knowledge_base_id || ''}
  const c = formData.value.credentials, cfg = row.config || {}
  for (const key of Object.keys(c) as Array<keyof Credentials>) {
    const value = cfg[key]
    if (typeof value === 'string' && key !== 'post_to_main' && key !== 'timeout_seconds' && key !== 'corp_agent_id') c[key] = value
  }
  c.corp_agent_id = cfg.corp_agent_id ? Number(cfg.corp_agent_id) : undefined; c.post_to_main = cfg.post_to_main === true
  c.timeout_seconds = typeof cfg.timeout_seconds === 'number' ? cfg.timeout_seconds : 10
  if (row.kind === 'dingtalk') { c.client_id = String(cfg.app_id || '') }
  showCreateDialog.value = true
}
function credentialInput(): Record<string, string | number | boolean> {
  const c = formData.value.credentials, p = formData.value.platform, mode = formData.value.mode
  const keys = p === 'wecom' ? (mode === 'websocket' ? ['bot_id', 'bot_secret', 'ws_endpoint'] : ['corp_id', 'agent_secret', 'token', 'encoding_aes_key', 'corp_agent_id', 'api_base_url'])
    : ['feishu', 'lark'].includes(p) ? ['app_id', 'app_secret', 'api_base_url', ...(mode === 'webhook' ? ['verification_token', 'encrypt_key'] : [])]
    : p === 'slack' ? ['bot_token', mode === 'websocket' ? 'app_token' : 'signing_secret']
    : p === 'telegram' ? ['bot_token', ...(mode === 'webhook' ? ['secret_token'] : [])]
    : p === 'dingtalk' ? ['client_id', 'client_secret', 'card_template_id'] : p === 'qqbot' ? ['app_id', 'client_secret', 'api_base_url', 'gateway_url']
    : p === 'mattermost' ? ['site_url', 'bot_token', 'outgoing_token', 'bot_user_id', 'post_to_main']
    : p === 'yunzhijia' ? ['send_msg_url', 'secret', 'app_id', 'app_secret', 'timeout_seconds', 'allowed_webhook_host_suffix'] : []
  const data: Record<string, string | number | boolean> = {}
  for (const key of keys as Array<keyof Credentials>) {
    const value = c[key]; if (value === undefined || value === '') continue
    data[key === 'bot_secret' ? 'secret' : key === 'client_id' ? 'app_id' : key === 'client_secret' ? 'app_secret' : key] = key === 'corp_agent_id' ? String(value) : value
  }
  return data
}
async function persist() {
  const form = formData.value
  if (!editable.value || !form.target_agent_id || !agents.value.some(agent => agent.id === form.target_agent_id)) throw new Error(t('integrations.selectAgentPlaceholder'))
  const input = {name: form.name.trim() || platformLabel(form.platform), mode: form.mode, output_mode: form.output_mode, session_mode: form.session_mode, locale: form.locale, knowledge_base_id: form.knowledge_base_id || null, config: credentialInput()}
  const row = editingChannel.value || wechatChannel.value
  return panel(row ? await updateIMConnection(props.tenantId, row.id, {...input, agent_id: form.target_agent_id, ...(row.status === 'pending_review' || row.status === 'rejected' ? {} : {enabled: editingEnabled.value})}) : await createAgentChannel(props.tenantId, form.target_agent_id, {...input, kind: kindFor(), personal_binding: props.scope === 'personal'}))
}
async function handleDrawerConfirm() {
  if (saving.value) return
  if (wizardStep.value < 3) { if (!formData.value.target_agent_id) { error.value = t('integrations.selectAgentPlaceholder'); return }; wizardStep.value++; return }
  const current = epoch, form = formEpoch
  saving.value = true; error.value = ''
  try { await persist(); if (current === epoch && form === formEpoch) { MessagePlugin.success(t('common.updateSuccess')); await loadChannels() } }
  catch (reason) { if (current === epoch && form === formEpoch) error.value = fail(reason) }
  finally { if (current === epoch) saving.value = false }
}
function prevWizardStep() { if (!saving.value) wizardStep.value = Math.max(0, wizardStep.value - 1) }
function channelMenuOptions(row: PanelChannel) { return [{content: label('编辑', 'Edit'), value: 'edit'}, {content: row.enabled ? label('停用', 'Disable') : label('启用', 'Enable'), value: 'toggle'}, ...(props.scope === 'enterprise' ? [{content: label('绑定成员账号', 'Member accounts'), value: 'accounts'}] : [])] }
async function handleChannelMenuClick(option: {value?: string | number}, row: PanelChannel) { if (option.value === 'edit') openDrawer(row); else if (option.value === 'accounts') await openAccounts(row); else if (option.value === 'toggle') await changeEnabled(row) }
async function changeEnabled(row: PanelChannel) { if (!editable.value || saving.value) return; const current = epoch; saving.value = true; try { await updateIMConnection(props.tenantId, row.id, {enabled: !row.enabled}); if (current === epoch) await loadChannels() } catch (reason) { if (current === epoch) error.value = fail(reason) } finally { if (current === epoch) saving.value = false } }
async function handleDelete(id: string) { if (!editable.value || saving.value) return; const current = epoch; saving.value = true; try { await deleteAgentChannel(props.tenantId, id); if (current === epoch) await loadChannels() } catch (reason) { if (current === epoch) error.value = fail(reason) } finally { if (current === epoch) saving.value = false } }
function getCallbackUrl(row: PanelChannel) { return `${window.location.origin}/api/v1/tenants/${encodeURIComponent(props.tenantId)}/channels/${encodeURIComponent(row.id)}/${row.kind}/callback` }
async function copyUrl(row: PanelChannel) { try { await navigator.clipboard.writeText(getCallbackUrl(row)); MessagePlugin.success(t('common.copySuccess')) } catch { error.value = t('common.operationFailed') } }
async function startWeChatBinding() {
  if (wechatLoading.value || saving.value || !editable.value) return
  stopWeChatPolling(); const current = epoch, form = formEpoch, attempt = qrEpoch
  wechatLoading.value = true; error.value = ''
  const live = () => current === epoch && form === formEpoch && attempt === qrEpoch
  try {
    const row = wechatChannel.value || editingChannel.value || await persist()
    if (!live()) return
    wechatChannel.value = row
    const qr = await beginWechatBinding(props.tenantId, row.id)
    if (!live()) return
    wechatQRContent.value = qr
    const poll = async () => {
      if (!live()) return
      try {
        const result = await pollWechatBinding(props.tenantId, row.id)
        if (!live()) return
        wechatQRStatus.value = result.status
        if (result.channel) {
          const updated = panel(result.channel)
          wechatChannel.value = updated
          if (editingChannel.value?.id === updated.id) editingChannel.value = updated
          rows.value = rows.value.map(item => item.id === updated.id ? updated : item)
        }
        if (result.status === 'confirmed') {
          wechatQRContent.value = ''
        } else if (result.status !== 'expired') {
          timer = setTimeout(() => void poll(), 1500)
        }
      } catch (reason) {
        if (live()) error.value = fail(reason)
      }
    }
    timer = setTimeout(() => void poll(), 1500)
  } catch (reason) { if (live()) error.value = fail(reason) }
  finally { if (live()) wechatLoading.value = false }
}
/** 领取中禁用重复操作；账号切换或表单重置后不展示旧请求中的绑定码。 */
async function showClaim(row: PanelChannel) {
  if (claimLoading.value) return
  const current = epoch, request = ++claimEpoch
  claimLoading.value = row.id; error.value = ''
  try {
    const code = await issueChannelClaim(props.tenantId, row.id)
    if (current === epoch && request === claimEpoch) claim.value = {...code, channel: row}
  } catch (reason) {
    if (current === epoch && request === claimEpoch) error.value = fail(reason)
  } finally {
    if (current === epoch && request === claimEpoch) claimLoading.value = null
  }
}
async function leave(row: PanelChannel) { const current = epoch; try { await unbindChannelMember(props.tenantId, row.id); if (current === epoch) await loadChannels() } catch (reason) { if (current === epoch) error.value = fail(reason) } }
async function openAccounts(row: PanelChannel) { const current = epoch; try { const [links, choices] = await Promise.all([listIMAccounts(props.tenantId, row.id), listIMAccountChoices(props.tenantId)]); if (current !== epoch) return; accountChannel.value = row; accounts.value = links; accountChoices.value = choices; accountUser.value = ''; externalAccount.value = '' } catch (reason) { if (current === epoch) error.value = fail(reason) } }
async function saveAccount(user = accountUser.value, external: string | null = externalAccount.value) { if (!accountChannel.value || !user || saving.value) return; const current = epoch, row = accountChannel.value; saving.value = true; try { await mapIMAccount(props.tenantId, row.id, user, external); if (current === epoch) await openAccounts(row) } catch (reason) { if (current === epoch) error.value = fail(reason) } finally { if (current === epoch) saving.value = false } }
watch(accountUser, user => { externalAccount.value = accountChannel.value?.kind.startsWith('wecom') ? accountChoices.value.find(choice => choice.user_id === user)?.wecom_userid || '' : '' })
watch([() => props.tenantId, () => props.scope, () => props.agentId, () => auth.user?.id], () => void loadChannels(), {immediate: true, flush: 'sync'})
onBeforeUnmount(() => { epoch++; resetForm() })
</script>
<style scoped lang="less">
@import '../styles/channel-panel-list.less';

.channels-description { margin: 0 0 16px; color: var(--td-text-color-secondary); line-height: 1.6; }

.im-panel {
  display: flex;
  flex-direction: column;
}

.drawer-platform-icon {
  width: 16px;
  height: 16px;
  object-fit: contain;
}

.im-steps {
  display: flex;
  gap: 8px;
  margin-bottom: 16px;
  border-bottom: 1px solid var(--td-component-stroke);
  padding-bottom: 12px;
}

.im-step {
  display: flex;
  align-items: center;
  gap: 6px;
  flex: 1;
  min-width: 0;
  font-size: var(--app-text-sm);
  color: var(--td-text-color-placeholder);
}

.im-step-title {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.im-step.active {
  color: var(--td-brand-color);
  font-weight: 500;
}

.im-step.done {
  color: var(--td-text-color-secondary);
  font-weight: 500;
}

.im-step-num {
  flex-shrink: 0;
  width: 20px;
  height: 20px;
  border-radius: 50%;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: var(--app-text-xs);
  font-weight: 600;
  border: 1px solid var(--td-component-stroke);
  color: var(--td-text-color-placeholder);
  background: transparent;
}

.im-step.active .im-step-num {
  background: var(--td-brand-color);
  color: #fff;
  border-color: var(--td-brand-color);
}

.im-step.done .im-step-num {
  background: var(--td-bg-color-secondarycontainer);
  color: var(--td-brand-color);
  border-color: var(--td-component-stroke);
}

.im-step-check {
  font-size: var(--app-text-sm);
}

.im-step-body {
  display: flex;
  flex-direction: column;
  gap: 0;
}

:deep(.im-drawer__section.setting-drawer__section) {
  gap: 10px;
  padding: 10px 0 14px;
}

.callback-url-control {
  display: flex;
  align-items: center;
  gap: 4px;
}

.callback-url-input {
  flex: 1;
  min-width: 0;
}

.mono-text-input :deep(input) {
  font-family: var(--app-font-family-mono, ui-monospace, SFMono-Regular, Menlo, monospace);
  font-size: var(--app-text-sm);
}

.drawer-form {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.form-item {
  margin-bottom: 0;
}

.form-label {
  display: block;
  margin-bottom: 6px;
  font-size: var(--app-text-md);
  font-weight: 500;
  color: var(--td-text-color-primary);
  line-height: 1.4;

  &--inline {
    margin-bottom: 0;
  }

  &.required::after {
    content: '*';
    color: var(--td-error-color);
    margin-left: 4px;
  }
}

.im-platform-select-prefix {
  width: 16px;
  height: 16px;
  object-fit: contain;
}

.im-platform-select-option {
  display: flex;
  align-items: center;
  gap: 8px;

  &__icon {
    width: 16px;
    height: 16px;
    object-fit: contain;
    flex-shrink: 0;
  }
}

.form-desc {
  margin: 4px 0 0;
  font-size: var(--app-text-sm);
  line-height: 1.45;
  color: var(--td-text-color-placeholder);

  .doc-link {
    margin-left: 4px;
    color: var(--td-brand-color);
  }
}

.option-chips {
  display: inline-flex;
  flex-wrap: wrap;
  gap: 4px;
  padding: 3px;
  border-radius: var(--app-radius-md);
  background: var(--td-bg-color-secondarycontainer);
}

.option-chip {
  border: none;
  background: transparent;
  color: var(--td-text-color-secondary);
  font: inherit;
  font-size: var(--app-text-sm);
  line-height: 1.3;
  padding: 5px 10px;
  border-radius: var(--app-radius-sm);
  cursor: pointer;
  transition: background var(--app-motion-fast) ease, color var(--app-motion-fast) ease, box-shadow var(--app-motion-fast) ease;
  white-space: nowrap;

  &:hover:not(:disabled) {
    color: var(--td-text-color-primary);
  }

  &:disabled {
    opacity: 0.45;
    cursor: not-allowed;
  }

  &--active {
    background: var(--td-bg-color-container);
    color: var(--td-brand-color);
    font-weight: 500;
    box-shadow: 0 1px 2px rgba(15, 23, 42, 0.08);
  }
}

.settings-group {
  display: flex;
  flex-direction: column;
  gap: 0;
}

.setting-row {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  padding: 12px 0;
  border-bottom: 1px solid var(--td-component-stroke);

  &--last {
    border-bottom: none;
    padding-bottom: 0;
  }
}

.setting-info {
  flex: 1;
  min-width: 0;
  max-width: 72%;
  padding-right: 8px;

  label {
    display: block;
    margin: 0 0 4px;
    font-size: var(--app-text-md);
    font-weight: 500;
    color: var(--td-text-color-primary);
    line-height: 1.4;
  }

  .desc {
    margin: 0;
    font-size: var(--app-text-sm);
    line-height: 1.45;
    color: var(--td-text-color-placeholder);
  }
}

.setting-control {
  flex-shrink: 0;
  padding-top: 2px;
}

.platform-link-hint {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  font-size: var(--app-text-sm);
  line-height: 1.4;
  color: var(--td-text-color-placeholder);

  .doc-link {
    white-space: nowrap;
  }

  .hint-text {
    color: var(--td-text-color-placeholder);
  }
}

// --- WeChat QR code binding ---
.wechat-bound-status {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 12px 16px;
  background: rgba(7, 193, 96, 0.06);
  border: 1px solid rgba(7, 193, 96, 0.2);
  border-radius: var(--app-radius-md);
  font-size: var(--app-text-base);
  color: var(--td-text-color-primary);

  .bound-icon {
    font-size: var(--app-text-2xl);
    color: #07c160;
  }
}

.wechat-qr-section {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 12px;
}

.wechat-bind-action {
  padding: 24px 0;
}

.wechat-qr-display {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 12px;
  padding: 16px 0;
}

.qr-container {
  position: relative;
  width: 200px;
  height: 200px;
  border: 1px solid var(--td-component-stroke);
  border-radius: var(--app-radius-md);
  overflow: hidden;
  // QR code images are always black-on-white; force white background
  // so the code remains scannable in dark mode.
  background: #fff;

  .qr-image {
    width: 100%;
    height: 100%;
    object-fit: contain;
  }
}

.qr-expired-overlay {
  position: absolute;
  top: 0;
  left: 0;
  right: 0;
  bottom: 0;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 8px;
  background: rgba(0, 0, 0, 0.6);
  color: #fff;
  cursor: pointer;
  font-size: var(--app-text-sm);

  .refresh-icon {
    font-size: var(--app-text-4xl);
  }
}

.qr-hint {
  font-size: var(--app-text-md);
  color: var(--td-text-color-secondary);
  text-align: center;
}
.channel-card--binding {
  display: grid;
  grid-template-columns: 36px minmax(0, 1fr) auto;
  gap: 12px;
  padding: 16px;
  .channel-card__badge { grid-column: 1; grid-row: 1; }
  .channel-card__body { grid-column: 2; grid-row: 1; }
  .channel-card__actions { grid-column: 3; grid-row: 1; }
}
.connection-binding-actions {
  grid-column: 1 / -1;
  display: flex;
  justify-content: flex-end;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  padding-top: 12px;
  border-top: 1px solid var(--td-component-stroke);
  :deep(.t-button) { min-height: 36px; }
  @media (hover: none) { :deep(.t-button) { min-height: 44px; } }
}
.account-mapping { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.account-mapping { justify-content: space-between; padding: 12px 0; }
</style>

<style lang="less">
.im-channel-drawer .setting-drawer__header-icon:has(.drawer-platform-icon) {
  background: var(--td-bg-color-container);
  box-shadow: inset 0 0 0 1px var(--td-component-stroke);
}

.im-channel-drawer .drawer-platform-icon {
  display: block;
  width: 20px;
  height: 20px;
  object-fit: contain;
}
.account-mapping { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.account-mapping { justify-content: space-between; padding: 12px 0; }
</style>
