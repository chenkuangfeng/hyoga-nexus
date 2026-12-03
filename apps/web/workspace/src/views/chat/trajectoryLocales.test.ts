import assert from 'node:assert/strict'
import { test } from 'node:test'
import { readFileSync } from 'node:fs'

const keys = ['toolCalls', 'returnedResult', 'systemRole', 'developerRole', 'unknownRole', 'parameterDefinition', 'emptyMessages', 'emptyToolCalls', 'emptyDefinitions', 'requestInfo', 'responseInfo', 'toolCallContent', 'requestUnavailable', 'artifacts', 'requests', 'resultEstimateShort', 'resultEstimate', 'resultCarried', 'resultSending', 'resultSendFailed',
  'resultPending', 'resultNotObserved', 'originRequest', 'resultRequest', 'toolUsageHint', 'requestUsageHint', 'legacyUsageSubtotal']

test('tool result relationship and cost labels exist in all six locales', () => {
  for (const locale of ['zh-CN', 'zh-TW', 'en-US', 'ja-JP', 'ko-KR', 'ru-RU']) {
    const source = readFileSync(new URL(`../../../../core/src/i18n/locales/${locale}.ts`, import.meta.url), 'utf8')
    const trajectory = source.split('    trajectory: {')[1]?.split('    placeholder:')[0] ?? ''
    for (const key of keys) assert.match(trajectory, new RegExp(`\\b${key}:`), `${locale}: ${key}`)
  }
})
