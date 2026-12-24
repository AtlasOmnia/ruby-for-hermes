// Issue #37 "Today's tasks": the undated tasks Ruby saw at her last check, ticked for today's day plan. The card reads
// no task list, changes nothing in one, and is not drawn for an older Ruby. Invented tasks only.
import test from 'node:test'
import assert from 'node:assert/strict'
import { JSDOM } from 'jsdom'

const dom = new JSDOM('<!doctype html><html><head></head><body></body></html>', { pretendToBeVisual: true })
globalThis.window = dom.window
globalThis.document = dom.window.document
Object.defineProperty(globalThis, 'navigator', { value: dom.window.navigator, configurable: true })
globalThis.HTMLElement = dom.window.HTMLElement
globalThis.Node = dom.window.Node
globalThis.IS_REACT_ACT_ENVIRONMENT = true

const React = await import('react')
const { createRoot } = await import('react-dom/client')
const mod = await import('../../desktop/plugin.js')
const { act } = React

const READ = { ok: true, kind: 'dayplan_picks', date: '2026-11-23', max: 20, tasks: [
  { ref: 'task_0123456789abcdef:t1', title: 'Draft the garden plan', lane: 'personal', picked: false },
  { ref: 'task_0123456789abcdef:t2', title: 'Return the drill', lane: 'personal', picked: true }] }

function fakeCtx(answers) {
  const calls = []
  return { calls, rest: async (path, opt) => { calls.push([path, opt]); const a = answers(path, opt, calls); if (a instanceof Error) throw a; return a } }
}
const roots = []
async function mount(ctx) {
  const host = document.createElement('div')
  document.body.appendChild(host)
  const root = createRoot(host)
  roots.push(root)
  await act(async () => { root.render(React.createElement(mod.DayPicks, { ctx })) })
  await act(async () => { await new Promise((r) => setTimeout(r, 0)) })
  return host
}
test.afterEach(async () => { for (const r of roots.splice(0)) await act(async () => r.unmount()) ; document.body.innerHTML = '' })

test('lists the tasks with today\'s picks ticked, and says nothing changes in the list', async () => {
  const el = await mount(fakeCtx(() => READ))
  const boxes = [...el.querySelectorAll('input[name="pick"]')]
  assert.deepEqual(boxes.map((b) => [b.value, b.checked]), [['task_0123456789abcdef:t1', false], ['task_0123456789abcdef:t2', true]])
  assert.match(el.textContent, /changes nothing in your task list/)
  assert.match(el.textContent, /end with the day/)
})

test('saving sends exactly the ticked refs and says what was saved', async () => {
  const ctx = fakeCtx((path, opt) => (opt && opt.method === 'POST' ? { ok: true, kind: 'dayplan_picks', saved: true, date: '2026-11-23', picked: opt.body.refs.length } : READ))
  const el = await mount(ctx)
  await act(async () => { el.querySelector('input[value="task_0123456789abcdef:t1"]').click() })
  await act(async () => { el.querySelector('[data-rc="day-picks-save"]').click() })
  await act(async () => { await new Promise((r) => setTimeout(r, 0)) })
  const post = ctx.calls.find(([, o]) => o && o.method === 'POST')
  assert.equal(post[0], '/dayplan/picks')
  assert.deepEqual(Object.keys(post[1].body).sort(), ['refs', 'target_profile'])
  assert.deepEqual(post[1].body.refs, ['task_0123456789abcdef:t2', 'task_0123456789abcdef:t1'])
  assert.match(el.textContent, /Saved: 2 tasks/)
})

test('an unconfirmed save is said and nothing is shown as saved', async () => {
  const ctx = fakeCtx((path, opt) => (opt && opt.method === 'POST' ? { ok: true, saved: true, picked: 99 } : READ))
  const el = await mount(ctx)
  await act(async () => { el.querySelector('[data-rc="day-picks-save"]').click() })
  await act(async () => { await new Promise((r) => setTimeout(r, 0)) })
  assert.match(el.textContent, /didn\u2019t confirm/)
  assert.doesNotMatch(el.textContent, /Saved:/)
})

test('not drawn for an older Ruby or an unreadable answer; empty says why', async () => {
  for (const answer of [new Error('501 needs_dayplan_picks'), { ok: false, code: 'contract_mismatch' }, { ...READ, tasks: [{ ref: 1 }] }]) {
    const el = await mount(fakeCtx(() => answer))
    assert.equal(el.querySelector('[data-rc="day-picks"]'), null)
  }
  const el = await mount(fakeCtx(() => ({ ...READ, tasks: [] })))
  assert.match(el.textContent, /No tasks to pick right now/)
  assert.equal(el.querySelector('[data-rc="day-picks-save"]'), null)
})
