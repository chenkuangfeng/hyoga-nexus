import assert from 'node:assert/strict'
import { test } from 'node:test'

import {
  ruleFromTrigger,
  toNexusCreateBody,
  toNexusUpdateBody,
  toWeKnoraAutomation,
  toWeKnoraRun,
  triggerFromRule,
} from './nexusAutomationAdapter.ts'

const cron = (expr: string, timezone = 'Asia/Shanghai') => ({ type: 'cron' as const, expr, timezone })

test('triggers map across interval, daily, weekly (single/multi), once and 5-field cron', () => {
  assert.deepEqual(ruleFromTrigger(cron('@every 30m')), { kind: 'interval', every_minutes: 30 })
  assert.deepEqual(ruleFromTrigger(cron('@every 2h')), { kind: 'interval', every_minutes: 120 })
  assert.deepEqual(ruleFromTrigger(cron('30 9 * * *')), { kind: 'daily', at: '09:30' })
  assert.deepEqual(ruleFromTrigger(cron('5 18 * * 3')), { kind: 'weekly', weekday: 2, at: '18:05' })
  assert.deepEqual(ruleFromTrigger(cron('0 9 * * 1,3,5')), { kind: 'weekly', weekdays: [0, 2, 4], at: '09:00' })
  assert.deepEqual(ruleFromTrigger(cron('0 9 * * 1-5')), { kind: 'cron', expr: '0 9 * * 1-5' })
  assert.deepEqual(ruleFromTrigger(cron('0 * * * *')), { kind: 'cron', expr: '0 * * * *' })
  assert.deepEqual(ruleFromTrigger(cron('0 9 1 * *')), { kind: 'cron', expr: '0 9 1 * *' })
  assert.deepEqual(ruleFromTrigger({ type: 'once', at: '2026-12-20T09:00:00Z', timezone: 'UTC' }), {
    kind: 'once',
    at: '2026-12-20T09:00:00Z',
  })

  for (const rule of [
    { kind: 'interval', every_minutes: 45 },
    { kind: 'daily', at: '09:30' },
    { kind: 'weekly', weekday: 0, at: '07:00' },
    { kind: 'weekly', weekdays: [0, 2, 4], at: '09:00' },
    { kind: 'once', at: '2026-12-20T09:00:00Z' },
    { kind: 'cron', expr: '0 9 * * 1-5' },
  ]) {
    assert.deepEqual(ruleFromTrigger(triggerFromRule(rule, 'UTC')), rule)
  }
})

test('weekdays use cron numbering in triggers and Monday-first numbering in rules', () => {
  assert.equal(triggerFromRule({ kind: 'weekly', weekday: 0, at: '09:00' }, 'UTC').expr, '0 9 * * 1')
  assert.equal(triggerFromRule({ kind: 'weekly', weekday: 6, at: '09:00' }, 'UTC').expr, '0 9 * * 0')
  assert.deepEqual(ruleFromTrigger(cron('0 9 * * 0')), { kind: 'weekly', weekday: 6, at: '09:00' })
})

test('malformed triggers are rejected', () => {
  for (const expr of ['', '0 0 9 * * *']) {
    assert.throws(() => ruleFromTrigger(cron(expr)))
  }
  assert.throws(() => ruleFromTrigger(undefined))
})

test('a Nexus task maps all phase 1-3 fields cleanly', () => {
  const view = toWeKnoraAutomation({
    id: 'j1', name: '晨报', description: '每日汇总', prompt: '总结新闻', rule: { kind: 'daily', at: '09:00' },
    timezone: 'Asia/Shanghai', state: 'suspended', paused_reason: 'consecutive_failures:3',
    session_mode: 'per_run', carry_last_result: true, overlap_policy: 'queue', misfire_policy: 'run_once',
    access_level: 'auto_write', notify_on_success: true, stop_condition: '完成即停',
    next_run_at: 'n', last_run_at: 'l', last_success_at: 's', agent_id: 'a1', agent_name: '助手',
    run_count: 4, owner_user_id: 'u1', owner_name: '小王', created_at: 'c', updated_at: 'u',
  })
  assert.equal(view.instruction, '总结新闻')
  assert.equal(view.enabled, false)
  assert.equal(view.paused_reason, 'consecutive_failures:3')
  assert.equal(view.session_mode, 'per_run')
  assert.equal(view.carry_last_result, true)
  assert.equal(view.overlap_policy, 'queue')
  assert.equal(view.misfire_policy, 'run_once')
  assert.equal(view.access_level, 'auto_write')
  assert.equal(view.notify_on_success, true)
  assert.equal(view.stop_condition, '完成即停')
})

test('create and update bodies forward full phase 1-3 options', () => {
  const create = toNexusCreateBody({
    name: ' 晨报 ', instruction: '总结', agent_id: 'a1', overlap_policy: 'queue',
    session_mode: 'per_run', carry_last_result: true, access_level: 'auto_write',
    notify_on_success: true, stop_condition: '目标达成后停止',
    trigger: cron('0 9 * * 1-5', 'Asia/Shanghai'),
  })
  assert.equal(create.name, '晨报')
  assert.deepEqual(create.schedule, { kind: 'cron', expr: '0 9 * * 1-5' })
  assert.equal(create.overlap_policy, 'queue')
  assert.equal(create.access_level, 'auto_write')
  assert.equal(create.notify_on_success, true)
  assert.equal(create.stop_condition, '目标达成后停止')

  assert.deepEqual(toNexusUpdateBody({ name: 'x' }), { name: 'x' })
  assert.deepEqual(toNexusUpdateBody({ trigger: cron('@every 30m', 'UTC'), notify_on_success: true }), {
    schedule: { kind: 'interval', every_minutes: 30 },
    timezone: 'UTC',
    notify_on_success: true,
  })
})

test('run statuses map to automation run statuses', () => {
  const base = { id: 'r1', session_id: 's1', created_at: 'c', started_at: 's', finished_at: 'e', error_code: 'boom', cancel_requested: true }
  assert.equal(toWeKnoraRun({ ...base, status: 'succeeded' }, 'j1').status, 'succeeded')
  assert.equal(toWeKnoraRun({ ...base, status: 'skipped' }, 'j1').status, 'skipped')
  assert.equal(toWeKnoraRun({ ...base, status: 'interrupted' }, 'j1').status, 'needs_attention')
  const run = toWeKnoraRun({ ...base, status: 'running', trigger_kind: 'event' }, 'j1')
  assert.deepEqual([run.automation_id, run.error, run.finished_at, run.cancel_requested, run.trigger_kind], ['j1', 'boom', 'e', true, 'event'])
})
