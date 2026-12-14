// Ruby Controls 0.3.0 — ruby-controls/v3 daily Max support hours UI tests. Same harness as max-support.test.mjs
// (node:test + jsdom + the host Desktop's own React, plugin.js unmodified). Fixtures in tests/ui/fixtures/v3 are REAL
// outputs of the Ruby candidate entry (scripts/make_ui_fixtures_v3.sh).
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
const sdk = await import('@hermes/plugin-sdk')
const mod = await import('../../desktop/plugin.js')
const { act } = React

const ROOT = new URL('../../', import.meta.url)
const read = (u) => JSON.parse(readFileSync(u, 'utf8'))
const fx3 = (n) => read(new URL(`./fixtures/v3/${n}.json`, import.meta.url))
const fx2 = (n) => read(new URL(`./fixtures/v2/${n}.json`, import.meta.url))
const DESC3 = fx3('describe')
const DESC2 = fx2('describe')
const PREVIEW = fx3('preview-schedule')
const T_0730 = Date.parse('2026-11-23T07:30:00-05:00')
const T_1005 = Date.parse('2026-11-23T10:05:00-05:00')
const T_2200 = Date.parse('2026-11-23T22:00:00-05:00')
const SCOPE = { state: 'ruby', profile: 'ruby', target: 'ruby' }
const state3 = (status) => ({ ok: true, plugin: 'ruby-controls', version: '0.3.0', contract: 'ruby-controls/v3',
  contract_sha256: DESC3.contract_sha256, scope: SCOPE, describe: DESC3, status: typeof status === 'string' ? fx3(status) : status })
const state2 = (status) => ({ ok: true, plugin: 'ruby-controls', version: '0.3.0', contract: 'ruby-controls/v2',
  contract_sha256: DESC2.contract_sha256, scope: SCOPE, describe: DESC2, status: fx2(status) })

function makeCtx(script = {}) {
  const calls = []
  const ctx = {
    source: 'plugin:ruby-controls', calls, registered: [],
    register: () => () => {}, registerMany: () => () => {}, onDispose: () => {},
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
async function mount(ctx) {
  const el = document.createElement('div')
  document.body.appendChild(el)
  const root = createRoot(el)
  await act(async () => { root.render(React.createElement(mod.ControlsPage, { ctx })) })
  await act(async () => { await new Promise((r) => setTimeout(r, 0)) })
  return { el, root }
}
const q = (el, sel) => el.querySelector(sel)
const txt = (el, sel) => (q(el, sel) || { textContent: '' }).textContent
const byText = (el, text) => [...el.querySelectorAll('button')].find((b) => b.textContent.trim() === text)
async function click(node) { await act(async () => { node.dispatchEvent(new window.MouseEvent('click', { bubbles: true })) }) }
async function setTime(el, name, value) {
  await act(async () => {
    const i = q(el, `input[name=${name}]`)
    const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set
    setter.call(i, value)
    i.dispatchEvent(new window.Event('input', { bubbles: true }))
  })
}
const hours = (el) => q(el, 'section[aria-label="Max support hours"]')
const realNow = Date.now
function atClock(ms) { Date.now = () => ms }
test.beforeEach(() => { sdk.host.state.profile.set('ruby'); document.body.innerHTML = ''; atClock(T_0730) })
test.afterEach(() => { Date.now = realNow })

test('v3 contract shipped byte-identical, pinned in the backend and in the package list; version 0.4.2 (v4 adds, keeps v3; 0.4.1 Phase A card; 0.4.2 R6)', () => {
  const v3 = readFileSync(new URL('contract/controls-contract-v3.md', ROOT))
  assert.equal(createHash('sha256').update(v3).digest('hex'), DESC3.contract_sha256)
  const api = readFileSync(new URL('dashboard/plugin_api.py', ROOT), 'utf8')
  assert.match(api, new RegExp(`CONTRACT_V3_SHA256 = "${DESC3.contract_sha256}"`))
  assert.match(api, /VERSION = "0\.5\.0"/)
  assert.ok(readFileSync(new URL('scripts/package_files.txt', ROOT), 'utf8').split('\n').includes('contract/controls-contract-v3.md'))
  assert.equal(read(new URL('dashboard/manifest.json', ROOT)).version, '0.5.0')
  assert.match(readFileSync(new URL('plugin.yaml', ROOT), 'utf8'), /^version: 0\.5\.0$/m)
})

test('v2 Ruby: no Max support hours card (the old runtime cannot carry daily hours)', async () => {
  atClock(T_1005)
  const { el } = await mount(makeCtx({ '/state': state2('status-absent') }))
  assert.equal(hours(el), null)
  assert.ok(q(el, 'section[aria-label="Temporary Max support"]'))
})

test('card: off by default with 08:00–22:00 prefilled; turning it on and saving goes preview -> confirm -> commit as v3', async () => {
  let committed = null
  const ctx = makeCtx({
    '/state': state3({ ...fx3('status-schedule-before'), settings: null, revision: 0, support_budget: { ...fx3('status-schedule-before').support_budget, schedule: undefined } }),
    '/preview': (b) => ({ ok: true, intent: 'n'.repeat(32), digest: PREVIEW.digest, base_revision: b.base_revision, effects: PREVIEW.effects, normalized: b.settings, target_profile: 'ruby' }),
    '/commit': (b) => { committed = b; return { ok: true, revision: 1, digest: b.digest, loaded: false } }
  })
  const { el } = await mount(ctx)
  const c = hours(el)
  assert.ok(c, 'Max support hours card')
  assert.equal(q(c, 'input[name=schedule_on]').checked, false)
  assert.equal(q(c, 'input[name=schedule_start]').value, '08:00')
  assert.equal(q(c, 'input[name=schedule_end]').value, '22:00')
  assert.equal(q(c, 'input[name=schedule_start]').disabled, true)
  assert.match(txt(c, '[data-rc=hours-saved]'), /Saved: off/)
  assert.match(c.textContent, /quiet hours never change/)
  await click(q(c, 'input[name=schedule_on]'))
  await click(byText(el, 'Review changes'))
  const pv = ctx.calls.find((x) => x.path === '/preview').body.settings
  assert.equal(pv.schema, 'ruby-controls/v3')
  assert.deepEqual(pv.support_schedule, { level: 'max', start: '08:00', end: '22:00' })
  assert.equal(pv.support_boost, null)
  assert.match(txt(el, '[data-rc=confirm]'), /Max support every day 08:00.22:00: at most 16 per weekday, 8 per weekend day, 4 per hour, at least 20 min apart/)
  assert.match(txt(el, '[data-rc=confirm]'), /Quiet hours change: no/)
  assert.equal(committed, null, 'nothing saved before Confirm')
  await click(byText(el, 'Confirm save'))
  assert.equal(committed.digest, PREVIEW.digest)
  assert.deepEqual(committed.settings.support_schedule, { level: 'max', start: '08:00', end: '22:00' })
})

test('status line: "Max on now until 22:00" inside the window, "next starts 08:00" outside (bands timezone)', async () => {
  atClock(T_1005)
  let r = await mount(makeCtx({ '/state': state3('status-schedule-active') }))
  assert.equal(txt(hours(r.el), '[data-rc=hours-now]'), 'Max on now until 22:00.')
  assert.match(txt(hours(r.el), '[data-rc=hours-saved]'), /every day 08:00.22:00 \(America\/New_York\)/)
  assert.equal(q(hours(r.el), 'input[name=schedule_on]').checked, true)
  document.body.innerHTML = ''
  atClock(T_0730)
  r = await mount(makeCtx({ '/state': state3('status-schedule-before') }))
  assert.equal(txt(hours(r.el), '[data-rc=hours-now]'), 'Max off now \u2014 next starts 08:00.')
  document.body.innerHTML = ''
  atClock(T_2200)
  r = await mount(makeCtx({ '/state': state3('status-schedule-after') }))
  assert.equal(txt(hours(r.el), '[data-rc=hours-now]'), 'Max off now \u2014 next starts 08:00 tomorrow.')
  document.body.innerHTML = ''
  atClock(T_1005)
  r = await mount(makeCtx({ '/state': state3('status-schedule-stopped') }))
  assert.match(txt(hours(r.el), '[data-rc=hours-now]'), /Max off for the rest of today \(Stop\) \u2014 next starts 08:00 tomorrow/)
})

test('quiet-hour and order problems are explained before sending; Ruby refusal text is fixed', async () => {
  assert.match(mod.scheduleProblem('07:00', '22:00', DESC3), /between 08:00 and 22:00/)
  assert.match(mod.scheduleProblem('08:00', '23:00', DESC3), /quiet hours/)
  assert.match(mod.scheduleProblem('12:00', '09:00', DESC3), /start must be before the end/)
  assert.match(mod.scheduleProblem('12:00', '12:10', DESC3), /at least 15 min/)
  assert.equal(mod.scheduleProblem('08:00', '22:00', DESC3), null)
  assert.equal(fx3('preview-schedule-refused').code, 'invalid:support_schedule')
  const ctx = makeCtx({ '/state': state3('status-schedule-active'),
    '/preview': new Error(`400: ${JSON.stringify(fx3('preview-schedule-refused'))}`) })
  atClock(T_1005)
  const { el } = await mount(ctx)
  await setTime(el, 'schedule_start', '07:00')
  assert.match(txt(hours(el), '[data-rc=hours-problem]'), /between 08:00 and 22:00/)
  await click(byText(el, 'Review changes'))
  assert.match(el.textContent, /Not saved: Ruby refused the Max support hours \(invalid:support_schedule\)/)
  assert.ok(!ctx.calls.some((x) => x.path === '/commit'))
})

test('turning daily hours off saves without support_schedule and says so', async () => {
  atClock(T_1005)
  const ctx = makeCtx({ '/state': state3('status-schedule-active'),
    '/preview': (b) => ({ ok: true, intent: 'n'.repeat(32), digest: 'd'.repeat(64), base_revision: b.base_revision, effects: { permissions_change: false }, normalized: b.settings }) })
  const { el } = await mount(ctx)
  await click(q(hours(el), 'input[name=schedule_on]'))
  await click(byText(el, 'Review changes'))
  const s = ctx.calls.find((x) => x.path === '/preview').body.settings
  assert.equal(s.schema, 'ruby-controls/v1')
  assert.ok(!('support_schedule' in s))
  assert.match(txt(el, '[data-rc=confirm]'), /Daily Max support hours end when this is saved/)
})

test('a preview that does not confirm the hours or claims a quiet-hour change is never offered for save', async () => {
  atClock(T_0730)
  const bad = { ...PREVIEW.effects, support_schedule: { ...PREVIEW.effects.support_schedule, quiet_override: true } }
  const ctx = makeCtx({ '/state': state3('status-schedule-before'),
    '/preview': (b) => ({ ok: true, intent: 'n'.repeat(32), digest: PREVIEW.digest, base_revision: b.base_revision, effects: bad, normalized: b.settings }) })
  const { el } = await mount(ctx)
  await click(byText(el, 'Review changes'))
  assert.match(el.textContent, /did not confirm the Max support hours/)
  assert.equal(byText(el, 'Confirm save'), undefined)
})

test('the one-off Temporary Max support card still works next to daily hours (v3 carries the boost)', async () => {
  atClock(T_0730)
  const ctx = makeCtx({ '/state': state3('status-schedule-before'),
    '/preview': (b) => ({ ok: true, intent: 'n'.repeat(32), digest: PREVIEW.digest, base_revision: b.base_revision,
      effects: { ...PREVIEW.effects, support_budget: { ...fx2('preview-boost').effects.support_budget } }, normalized: b.settings }) })
  const { el } = await mount(ctx)
  const tmp = q(el, 'section[aria-label="Temporary Max support"]')
  await click(q(tmp, 'input[name=boost_on]'))
  await click(byText(el, 'Review changes'))
  const s = ctx.calls.find((x) => x.path === '/preview').body.settings
  assert.equal(s.schema, 'ruby-controls/v3')
  assert.equal(s.support_boost.level, 'max')
  assert.deepEqual(s.support_schedule, { level: 'max', start: '08:00', end: '22:00' })
})
