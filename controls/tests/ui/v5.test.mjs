// Ruby Controls 0.5.0 (v5: Goals, Ideas, Steering, Activity) in jsdom with the host Desktop's own React, plugin.js
// unmodified. Fixtures in tests/ui/fixtures/v5 are REAL outputs of the Ruby candidate's ruby_controls_goals.py
// (scripts/make_ui_fixtures_v5.sh, synthetic profile).
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { createHash } from 'node:crypto'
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
const sdk = await import('@hermes/plugin-sdk')
const { act } = React

const read = (u) => JSON.parse(readFileSync(u, 'utf8'))
const fx = (n) => read(new URL(`./fixtures/v5/${n}.json`, import.meta.url))
const fx4 = (n) => read(new URL(`./fixtures/v4/${n}.json`, import.meta.url))
const ROOT = new URL('../../', import.meta.url)
const SCOPE = { state: 'ruby', profile: 'ruby', target: 'ruby' }
const DESC5 = fx('describe')
const v5state = (status) => ({ ok: true, plugin: 'ruby-controls', version: '0.5.0', scope: SCOPE,
  v5: { ok: true, contract: 'ruby-controls/v5', contract_sha256: DESC5.contract_sha256, describe: DESC5, status: fx(status) } })
const DESC4 = fx4('describe')
const state4 = { ok: true, plugin: 'ruby-controls', version: '0.5.0', contract: 'ruby-controls/v4', contract_sha256: DESC4.contract_sha256,
  scope: SCOPE, describe: DESC4, status: fx4('status-v4-after') }

function makeCtx(script = {}) {
  const calls = []
  const ctx = {
    source: 'plugin:ruby-controls', calls, register: () => () => {}, registerMany: () => () => {}, onDispose: () => {},
    setInterval: (f) => { ctx.poll = f; return () => {} },
    setTimeout: (f, ms) => { const t = setTimeout(f, ms); return () => clearTimeout(t) },
    rest: async (path, opts = {}) => {
      calls.push({ path, method: opts.method || 'GET', body: opts.body })
      const h = script[path]
      const r = typeof h === 'function' ? await h(opts.body, calls) : h
      if (r instanceof Error) throw r
      if (r === undefined) throw new Error('404: {"detail":"Not Found"}')
      return JSON.parse(JSON.stringify(r))
    }
  }
  return ctx
}
const settle = async () => { await act(async () => { await new Promise((r) => setTimeout(r, 0)) }) }
async function mount(ctx) {
  const el = document.createElement('div')
  document.body.appendChild(el)
  const root = createRoot(el)
  await act(async () => { root.render(React.createElement(mod.ControlsRoot, { ctx })) })
  await settle(); await settle()
  return { el, root }
}
const tabs = (el) => [...el.querySelectorAll('[role=tab]')].map((b) => b.textContent)
const tab = (el, name) => [...el.querySelectorAll('[role=tab]')].find((b) => b.textContent.startsWith(name))
const byText = (el, t) => [...el.querySelectorAll('button')].find((b) => b.textContent.trim() === t)
async function click(n) { await act(async () => { n.dispatchEvent(new window.MouseEvent('click', { bubbles: true })) }); await settle() }
async function type(n, v) {
  const proto = n.tagName === 'TEXTAREA' ? window.HTMLTextAreaElement.prototype : n.tagName === 'SELECT' ? window.HTMLSelectElement.prototype : window.HTMLInputElement.prototype
  Object.getOwnPropertyDescriptor(proto, 'value').set.call(n, v)
  await act(async () => { n.dispatchEvent(new window.Event(n.tagName === 'SELECT' ? 'change' : 'input', { bubbles: true })) })
}
const writes = (calls) => calls.filter((c) => c.method === 'POST' && !c.path.endsWith('/show'))

test.beforeEach(() => { sdk.host.state.profile.set('ruby'); document.body.innerHTML = '' })

test('v5 contract shipped byte-identical, pinned in the backend and in the package list', () => {
  const v5 = readFileSync(new URL('contract/controls-contract-v5.md', ROOT))
  assert.equal(createHash('sha256').update(v5).digest('hex'), DESC5.contract_sha256)
  const api = readFileSync(new URL('dashboard/plugin_api.py', ROOT), 'utf8')
  assert.match(api, new RegExp(`CONTRACT_V5_SHA256 = "${DESC5.contract_sha256}"`))
  assert.ok(readFileSync(new URL('scripts/package_files.txt', ROOT), 'utf8').split('\n').includes('contract/controls-contract-v5.md'))
})

test('older Ruby (needs_v5): no tabs, the v4 page renders unchanged', async () => {
  const ctx = makeCtx({ '/state': state4, '/v5/state': { ok: true, scope: SCOPE, v5: { ok: false, code: 'needs_v5' } } })
  const { el } = await mount(ctx)
  assert.deepEqual(tabs(el), [])
  assert.match(el.textContent, /Needs Ruby with Goals \(v5\)/)
  assert.ok(el.querySelector('[aria-label="Ruby Controls"]'))
  assert.deepEqual(writes(ctx.calls), [])
})

test('other profile: nothing from v5 is requested', async () => {
  sdk.host.state.profile.set('assistant')
  const ctx = makeCtx({ '/state': state4, '/v5/state': v5state('status') })
  const { el } = await mount(ctx)
  assert.deepEqual(tabs(el), [])
  assert.ok(!ctx.calls.some((c) => c.path === '/v5/state'))
})

test('Goals tab: real list, detail, and create goes preview -> confirm -> commit with the previewed digest', async () => {
  const st = v5state('status')
  const pv = { ok: true, kind: 'goals', intent: 'n'.repeat(32), digest: 'd'.repeat(64), base_revision: 7,
    normalized: { op: 'create', title: 'Sleep by 11', category: 'health' }, effects: ['Create the goal \u201cSleep by 11\u201d (health) and its notes page.'] }
  const ctx = makeCtx({ '/state': state4, '/v5/state': st, '/goals/show': { ok: true, goal: fx('show-run-a-10k').goal },
    '/goals/preview': pv, '/goals/commit': { ok: true, saved: true, revision: 8, line: 'Saved goal sleep-by-11.' } })
  const { el } = await mount(ctx)
  assert.deepEqual(tabs(el).map((t) => t.replace(/\d+$/, '')), ['Today', 'Goals', 'Ideas', 'Steering', 'Activity'])
  await click(tab(el, 'Goals'))
  assert.match(el.textContent, /2 active, 1 completed/)
  assert.match(el.textContent, /Run a 10k/)
  assert.match(el.textContent, /On track/)
  await click([...el.querySelectorAll('button.rc-goal')][0])
  assert.match(el.textContent, /Run 5k twice/)
  assert.match(el.textContent, /you said\): Ran 4 km on Saturday/)
  await type(el.querySelector('#rc-g-title'), 'Sleep by 11')
  await click(byText(el, 'Review new goal'))
  assert.equal(writes(ctx.calls).length, 1)
  assert.deepEqual(writes(ctx.calls)[0].body, { target_profile: 'ruby', op: { op: 'create', title: 'Sleep by 11', category: 'health' } })
  assert.match(el.textContent, /Create the goal/)
  await click(byText(el, 'Confirm save'))
  const c = writes(ctx.calls)[1]
  assert.equal(c.path, '/goals/commit')
  assert.deepEqual(c.body, { target_profile: 'ruby', intent: pv.intent, digest: pv.digest, base_revision: 7, op: pv.normalized })
  assert.match(el.textContent, /Saved by Ruby: Saved goal sleep-by-11/)
})

test('Goals off: list readable, every write control disabled', async () => {
  const ctx = makeCtx({ '/state': state4, '/v5/state': v5state('status-goals-off'), '/goals/show': { ok: true, goal: fx('show-run-a-10k').goal } })
  const { el } = await mount(ctx)
  await click(tab(el, 'Goals'))
  assert.match(el.textContent, /Goals are off in Ruby/)
  await type(el.querySelector('#rc-g-title'), 'Anything')
  assert.equal(byText(el, 'Review new goal').disabled, true)
  await click([...el.querySelectorAll('button.rc-goal')][0])
  assert.equal(byText(el, 'Complete goal\u2026').disabled, true)
  assert.equal(byText(el, 'Delete goal\u2026').disabled, true)
  assert.deepEqual(writes(ctx.calls), [])
})

test('Ideas: Set up in chat only shows the phrase and never calls a write route', async () => {
  const ctx = makeCtx({ '/state': state4, '/v5/state': v5state('status') })
  const { el } = await mount(ctx)
  await click(tab(el, 'Ideas'))
  const before = ctx.calls.length
  await click([...el.querySelectorAll('button')].find((b) => b.textContent === 'Set up in chat'))
  assert.match(el.textContent, /Ruby, set up inbox triage for me/)
  assert.match(el.textContent, /Never send an email autonomously/)
  assert.equal(ctx.calls.length, before)
})

test('Activity: failure badge, red job, no raw error text; Steering review uses its own kind', async () => {
  const pv = { ok: true, kind: 'steering', intent: 's'.repeat(32), digest: 'e'.repeat(64), base_sha: 'absent', normalized: 'x', effects: ['Save 9 characters'] }
  const ctx = makeCtx({ '/state': state4, '/v5/state': v5state('status'), '/steering/preview': pv, '/steering/commit': { ok: true, saved: true, chars: 9 } })
  const { el } = await mount(ctx)
  assert.equal(tab(el, 'Activity').querySelector('.rc-badge').textContent, '1')
  await click(tab(el, 'Activity'))
  const red = el.querySelector('.rc-job[data-red=true]')
  assert.match(red.textContent, /Ruby dream.*failed \(error\) · 2 in a row/)
  assert.doesNotMatch(el.textContent, /must not be shown/)
  await click(tab(el, 'Steering'))
  await type(el.querySelector('textarea'), 'Tell me x')
  await click(byText(el, 'Review changes'))
  await click(byText(el, 'Confirm save'))
  const w = writes(ctx.calls)
  assert.deepEqual(w.map((c) => c.path), ['/steering/preview', '/steering/commit'])
  assert.deepEqual(w[1].body, { target_profile: 'ruby', intent: pv.intent, digest: pv.digest, base_sha: 'absent', text: 'Tell me x' })
})

test('protected work refusals (work_content, work_text) are explained in plain words for every code Ruby lists', () => {
  assert.ok(DESC5.codes.includes('work_content'))
  for (const code of ['work_content', 'work_text']) assert.match(mod.v5ErrText({ code }), /protected work record/, code)
  assert.match(mod.ideasErrText('work_content'), /protected work record/)
})

// Ideas engine v1 (routines) UI tests: tests/ui/ideas.test.mjs, registered here so scripts/run_ui_tests.sh runs them unchanged.
await import('./ideas.test.mjs')
