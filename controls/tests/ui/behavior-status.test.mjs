// Ruby Controls — truthful next promised check-in for REAL Ruby status documents.
// Ruby Controls — ruby-controls/v2 (S18 Max support) UI tests. Same harness as plugin.test.mjs: node:test + jsdom +
// the host Desktop's own React, plugin.js unmodified. Fixtures in tests/ui/fixtures/v2 are REAL outputs of the Ruby
// candidate entry (scripts/make_ui_fixtures_v2.sh); `behavior` variants other than the candidate's truthful `unknown`
// are built here in the exact frozen contract §5 shape (codes and ISO times only — no free text exists in that schema).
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
const FIX = new URL('./fixtures/', import.meta.url)
const FIX2 = new URL('./fixtures/v2/', import.meta.url)
const read = (u) => JSON.parse(readFileSync(u, 'utf8'))
const fx1 = (n) => read(new URL(n + '.json', FIX))
const fx2 = (n) => read(new URL(n + '.json', FIX2))
const DESC1 = fx1('describe')
const DESC2 = fx2('describe')
const PREVIEW_BOOST = fx2('preview-boost')
const V1_SHA = '7dba94251eb79c33b64de85c9c7dba54f56924c51529f4368aee613f52fe17e1'
const V2_SHA = '6e9b545151059e375b4d131c5a5f4a2471de33e4deb633dc30fd58102920378c'
// Fixture clock: Monday 2026-11-23 10:05 America/New_York (the candidate fixtures' RUBY_NOW).
const T_1005 = Date.parse('2026-11-23T10:05:00-05:00')
const SCOPE = { state: 'ruby', profile: 'ruby', target: 'ruby' }
const state2 = (status) => ({ ok: true, plugin: 'ruby-controls', version: '0.2.0', contract: 'ruby-controls/v2',
  contract_sha256: V2_SHA, scope: SCOPE, describe: DESC2, status: typeof status === 'string' ? fx2(status) : status })
const state1 = (name) => ({ ok: true, plugin: 'ruby-controls', version: '0.2.0', contract: 'ruby-controls/v1',
  contract_sha256: V1_SHA, scope: SCOPE, describe: DESC1, status: fx1(name) })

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
async function flush() { await act(async () => { await new Promise((r) => setTimeout(r, 0)) }) }
async function pick(el, name, value) {
  await act(async () => {
    const s = q(el, `select[name=${name}]`)
    s.value = value
    s.dispatchEvent(new window.Event('change', { bubbles: true }))
  })
}
const FIXR = new URL('./fixtures/v2-real/', import.meta.url)
const real = (n) => read(new URL(n + '.json', FIXR))
const realNow = Date.now
function atClock(ms) { Date.now = () => ms }
test.beforeEach(() => { sdk.host.state.profile.set('ruby'); sdk.host.state.viewport.set({ width: 1200, height: 900, narrow: false }); document.body.innerHTML = ''; atClock(T_1005) })
test.afterEach(() => { Date.now = realNow })

const at = (iso) => Date.parse(iso)
const runtime = (el) => q(el, 'section[aria-label="Runtime"]')
async function render(status, clock) {
  atClock(clock)
  const { el } = await mount(makeCtx({ '/state': state2(status) }))
  return runtime(el)
}
function withBehavior(status, behavior, top = {}) {
  const s = JSON.parse(JSON.stringify(status))
  s.behavior = behavior
  Object.assign(s, top)
  return s
}
const DEFERRED_ROW = /due .*06:00 PM · send time not scheduled · reminder · deferred/
const DEFERRED_ROW2 = /due .*07:00 PM · send time not scheduled · reminder · deferred/

// ---------- real Ruby statuses (Ruby's fixed synthetic Max scenario) ----------

test('18:10, check-ins 4 of 4 with Max on: a valid provider with only deferred promises is "No check-in scheduled"', async () => {
  const s = real('real-1810')
  assert.equal(s.behavior.code, undefined)
  assert.equal(s.next_checkin_state, 'unknown')
  const rt = await render(s, at('2026-11-23T18:10:00-05:00'))
  assert.equal(txt(rt, '[data-rc=next-promise]'), 'No check-in scheduled')
  assert.doesNotMatch(rt.textContent, /invalid_provider|not_reported|Unknown \(/)
  const items = rt.querySelectorAll('[data-rc=promises] li')
  assert.equal(items.length, 2)
  assert.match(items[0].textContent, DEFERRED_ROW)
  assert.match(items[1].textContent, DEFERRED_ROW2)
  assert.match(txt(rt, '[data-rc=promises]'), /^2 open/)
  assert.match(rt.textContent, /check-ins 4 of 4/)
  assert.match(txt(rt, '[data-rc=suppression]'), /one_per_tick/)
})

test('19:45, Max support ended: parked promises are deferred and the next check-in is "No check-in scheduled"', async () => {
  const s = real('real-1945-max-off')
  assert.equal(s.counters.boost, false)
  const rt = await render(s, at('2026-11-23T19:45:00-05:00'))
  assert.equal(txt(rt, '[data-rc=next-promise]'), 'No check-in scheduled')
  assert.doesNotMatch(rt.textContent, /invalid_provider|not_reported|Unknown \(/)
  const items = rt.querySelectorAll('[data-rc=promises] li')
  assert.equal(items.length, 2)
  for (const li of items) assert.match(li.textContent, /send time not scheduled · reminder · deferred/)
})

test('17:00: a real scheduled promise still shows its send time (unchanged)', async () => {
  const rt = await render(real('real-1700'), at('2026-11-23T17:00:00-05:00'))
  assert.match(txt(rt, '[data-rc=next-promise]'), /06:00 PM · agreed check-in|06:00 PM · check-in/)
  assert.doesNotMatch(txt(rt, '[data-rc=next-promise]'), /No check-in scheduled|Unknown/)
})

test('missing provider stays "Unknown (no_provider)" everywhere (absent data, never none / not scheduled)', async () => {
  const rt = await render(real('real-1810-no-provider'), at('2026-11-23T18:10:00-05:00'))
  assert.equal(txt(rt, '[data-rc=next-promise]'), 'Unknown (no_provider)')
  assert.equal(txt(rt, '[data-rc=promises]'), 'Unknown (no_provider)')
  assert.equal(txt(rt, '[data-rc=suppression]'), 'Unknown (no_provider)')
  assert.doesNotMatch(rt.textContent, /No check-in scheduled|None agreed/)
})

test('provider error stays "Unknown (provider_error)" everywhere', async () => {
  const rt = await render(real('real-1810-provider-error'), at('2026-11-23T18:10:00-05:00'))
  assert.equal(txt(rt, '[data-rc=next-promise]'), 'Unknown (provider_error)')
  assert.equal(txt(rt, '[data-rc=promises]'), 'Unknown (provider_error)')
  assert.doesNotMatch(rt.textContent, /No check-in scheduled|None agreed/)
})

// ---------- exact frozen-contract shapes around the distinction ----------

const UNKNOWN_NEXT = { state: 'unknown', at: null, due_at: null, kind: null }
const SCHEMA = 'ruby-controls-behavior/v1'

test('a valid view that reports nothing (Ruby behavior_unknown() without code) is "Unknown (not_reported)", not invalid', async () => {
  const b = { schema: SCHEMA, next_checkin: UNKNOWN_NEXT, promises: { state: 'unknown', open: null, items: [] },
    suppression: { state: 'unknown', last: [] } }
  const rt = await render(withBehavior(real('real-1810'), b), at('2026-11-23T18:10:00-05:00'))
  assert.equal(txt(rt, '[data-rc=next-promise]'), 'Unknown (not_reported)')
  assert.equal(txt(rt, '[data-rc=promises]'), 'Unknown (not_reported)')
  assert.doesNotMatch(rt.textContent, /invalid_provider|No check-in scheduled/)
})

test('an explicit invalid_provider code, a wrong schema or inconsistent rows are never shown as "No check-in scheduled"', async () => {
  const base = real('real-1810').behavior
  const cases = [
    ['explicit code', { ...base, code: 'invalid_provider' }],
    ['wrong schema', { ...base, schema: 'ruby-controls-behavior/v9' }],
    ['unknown next but a row has a send time', { ...base, promises: { ...base.promises, items: [
      { ...base.promises.items[0], will_send_at: '2026-11-23T18:30:00-05:00', state: 'agreed' }, base.promises.items[1]] } }],
    ['unknown next with a row that is not deferred', { ...base, promises: { ...base.promises, items: [
      { ...base.promises.items[0], state: 'agreed' }] } }],
    ['unknown next with no open rows', { ...base, promises: { state: 'ok', open: 0, items: [] } }]]
  for (const [name, b] of cases) {
    document.body.innerHTML = ''
    const rt = await render(withBehavior(real('real-1810'), b), at('2026-11-23T18:10:00-05:00'))
    assert.equal(txt(rt, '[data-rc=next-promise]'), 'Unknown (invalid_provider)', name)
  }
})

test('none stays "None agreed" and a scheduled time stays a time', async () => {
  const none = { schema: SCHEMA, next_checkin: { state: 'none', at: null, due_at: null, kind: null },
    promises: { state: 'ok', open: 0, items: [] }, suppression: { state: 'ok', last: [] } }
  const rt = await render(withBehavior(real('real-1810'), none, { next_checkin_state: 'none' }), at('2026-11-23T18:10:00-05:00'))
  assert.equal(txt(rt, '[data-rc=next-promise]'), 'None agreed')
})
