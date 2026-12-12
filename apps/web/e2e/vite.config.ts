/** 复用应用配置，只限定依赖预打包范围；不替换路由、组件或业务模块。 */
import { mergeConfig } from 'vite'
import { createWebConfig } from '../vite.config'

const app = process.env.NEXUS_E2E_APP
if (app !== 'workspace' && app !== 'enterprise') throw new Error('NEXUS_E2E_APP must be workspace or enterprise')
const coreDependency = (name: string) => app === 'workspace' ? name : `@nexus-web/core > ${name}`
export default mergeConfig(createWebConfig(app), {
  // 自动扫描所有懒加载的 Office/图表页面会在首个登录用例前耗尽小内存机器。
  // 用例仍加载实际页面依赖；需要的 CommonJS 依赖必须在此显式预打包。
  cacheDir: `../node_modules/.vite-e2e-${app}`,
  optimizeDeps: {
    noDiscovery: true,
    entries: [],
    include: [
      'vue', 'vue-router', 'pinia', 'vue-i18n',
      app === 'workspace' ? 'axios' : '@nexus-web/core > axios',
      'tdesign-vue-next',
      app === 'workspace' ? 'tdesign-icons-vue-next' : 'tdesign-vue-next > tdesign-icons-vue-next',
      ...['en_US', 'zh_CN', 'ko_KR', 'ja_JP', 'ru_RU', 'zh_TW'].map(locale => `tdesign-vue-next/esm/locale/${locale}`),
      // 两端都加载 core 的知识库、文档预览和 Wiki。
      ...['vue-virtual-scroller', 'vue-demi', 'highlight.js', 'dompurify', 'katex', 'papaparse', 'jszip',
        'mermaid > dayjs', 'mermaid > @braintree/sanitize-url', 'mermaid > es-toolkit/compat',
        'mermaid > fastdom', 'mermaid > fastdom/extensions/fastdom-promised.js',
      ].map(coreDependency),
      ...(app === 'workspace' ? ['@xterm/xterm', '@xterm/addon-fit'] : []),
    ],
  },
})
