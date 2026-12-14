// Ruby Controls desktop UI — node:test + jsdom + the host Desktop's own React 19, plugin.js loaded unmodified through
// a resolve hook (tests/ui/loader.mjs). The SDK is a documented-subset stub; ctx.rest is a scripted recorder that
// returns the REAL Ruby candidate outputs captured in tests/ui/fixtures (describe / status JSON).
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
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

const FIX = new URL('./fixtures/', import.meta.url)
const fx = (n) => JSON.parse(readFileSync(new URL(n + '.json', FIX), 'utf8'))
const DESCRIBE = fx('describe')
const state = (statusName, scope = { state: 'ruby', profile: 'ruby', target: 'ruby' }) => ({
  ok: true, plugin: 'ruby-controls', version: '0.1.0', contract_sha256: DESCRIBE.contract_sha256, scope,
  describe: DESCRIBE, status: fx(statusName)
})

function makeCtx(script = {}) {
  const calls = []
  const disposers = []
  const registered = []
  const ctx = {
    source: 'plugin:ruby-controls',
    calls,
    registered,
    register: (c) => { registered.push(c); return () => {} },
    registerMany: (cs) => { cs.forEach((c) => registered.push(c)); return () => {} },
    onDispose: (f) => disposers.push(f),
    setInterval: (f) => { ctx.poll = f; return () => {} },
    setTimeout: (f, ms) => { const t = setTimeout(f, ms); return () => clearTimeout(t) },
    dispose: () => disposers.forEach((f) => f()),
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
  return { el, root, unmount: () => act(() => root.unmount()) }
}

const q = (el, sel) => el.querySelector(sel)
const byText = (el, text) => [...el.querySelectorAll('button')].find((b) => b.textContent.trim() === text)
async function click(node) { await act(async () => { node.dispatchEvent(new window.MouseEvent('click', { bubbles: true })) }) }
async function flush() { await act(async () => { await new Promise((r) => setTimeout(r, 0)) }) }
async function setRange(input, value) {
  await act(async () => {
    const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set
    setter.call(input, String(value))
    input.dispatchEvent(new window.Event('input', { bubbles: true }))
    input.dispatchEvent(new window.Event('change', { bubbles: true }))
  })
}

test.beforeEach(() => { sdk.host.state.profile.set('ruby'); document.body.innerHTML = '' })

test('registers only a route, a sidebar row and a palette command; style removed on dispose', () => {
  const ctx = makeCtx()
  mod.default.register(ctx)
  assert.equal(mod.default.id, 'ruby-controls')
  assert.deepEqual(ctx.registered.map((c) => c.area).sort(), ['palette', 'routes', 'sidebar.nav'])
  assert.ok(document.getElementById('ruby-controls-style'))
  ctx.dispose()
  assert.equal(document.getElementById('ruby-controls-style'), null)
})

test('source imports only the three allowed specifiers and uses no hard-coded colours', () => {
  const src = readFileSync(new URL('../../desktop/plugin.js', import.meta.url), 'utf8')
  const specs = [...src.matchAll(/^\s*import\s[^'"]*['"]([^'"]+)['"]/gm)].map((m) => m[1])
  assert.deepEqual([...new Set(specs)].sort(), ['@hermes/plugin-sdk', 'react', 'react/jsx-runtime'])
  assert.doesNotMatch(src, /import\(/)
  assert.doesNotMatch(src, /#[0-9a-fA-F]{3,8}\b(?![^'"`]*\})/)
  assert.doesNotMatch(src, /\brgba?\(/)
  assert.doesNotMatch(src, /<[A-Za-z][^>]*\/?>\s*$/m)                    // no JSX
})

test('absent settings show Current (installed) and slider movement previews locally with no request', async () => {
  const ctx = makeCtx({ '/state': state('status-absent') })
  const { el } = await mount(ctx)
  assert.match(el.textContent, /Current \(installed\)/)
  assert.match(el.textContent, /Using installed behaviour/)
  const slider = q(el, 'input[type=range][name=intensity]')
  assert.equal(slider.value, '0')
  assert.match(slider.getAttribute('aria-valuetext'), /Current/)
  const before = ctx.calls.length
  for (const v of [1, 2, 3, 4, 1]) await setRange(slider, v)                       // rapid adjustments
  assert.equal(ctx.calls.length, before, 'no network on slider movement')
  assert.match(slider.getAttribute('aria-valuetext'), /Quiet.*every 90 min.*4 texts/)
  assert.match(el.textContent, /at most 4 per weekday/)
  assert.match(el.textContent, /Write permissions never change here/)
  assert.doesNotMatch(el.textContent, /%/)
})

test('explicit save: preview -> confirm -> commit with bound intent, then Saved (not Loaded)', async () => {
  let committed = null
  const ctx = makeCtx({
    '/state': (_, calls) => calls.some((c) => c.path === '/commit') ? state('status-saved') : state('status-absent'),
    '/preview': (body) => ({ ok: true, intent: 'n'.repeat(32), digest: 'd'.repeat(64), base_revision: body.base_revision,
      effects: { checks: DESCRIBE.checks.balanced, nudges: DESCRIBE.nudges.balanced, checks_level: 'balanced',
        nudges_level: 'balanced', permissions_change: false }, normalized: body.settings, target_profile: 'ruby' }),
    '/commit': (body) => { committed = body; return { ok: true, revision: 1, digest: 'd'.repeat(64), loaded: false } }
  })
  const { el } = await mount(ctx)
  await setRange(q(el, 'input[type=range][name=intensity]'), 2)
  await click(byText(el, 'Review changes'))
  const pv = ctx.calls.find((c) => c.path === '/preview')
  assert.equal(pv.method, 'POST')
  assert.equal(pv.body.target_profile, 'ruby')
  assert.equal(pv.body.base_revision, 0)
  assert.deepEqual(pv.body.settings.support, { preset: 'balanced', checks: 'balanced', nudges: 'balanced' })
  assert.equal(pv.body.settings.profile, 'ruby')
  assert.equal(ctx.calls.filter((c) => c.path === '/commit').length, 0, 'preview alone never saves')
  await click(byText(el, 'Confirm save'))
  assert.deepEqual(committed, { target_profile: 'ruby', intent: 'n'.repeat(32), base_revision: 0, digest: 'd'.repeat(64),
    settings: pv.body.settings })
  await flush()
  assert.match(el.textContent, /Saved rev 1/)
  assert.match(el.textContent, /waiting for Ruby/)
  assert.doesNotMatch(el.querySelector('[data-rc=load]').textContent, /Loaded/)
})

test('Loaded is shown only from the runtime acknowledgement', async () => {
  const ctx = makeCtx({ '/state': state('status-loaded') })
  const { el } = await mount(ctx)
  const chip = el.querySelector('[data-rc=load]').textContent
  assert.match(chip, /Loaded rev 1/)
  assert.match(el.textContent, /Next check/)
  assert.match(el.textContent, /0 of 8 today/)
})

test('conflict from a second window offers reload and keeps the draft', async () => {
  const ctx = makeCtx({
    '/state': state('status-absent'),
    '/preview': (body) => ({ ok: true, intent: 'n'.repeat(32), digest: 'd'.repeat(64), base_revision: 0,
      effects: { checks: DESCRIBE.checks.quiet, nudges: DESCRIBE.nudges.quiet, permissions_change: false },
      normalized: body.settings }),
    '/commit': new Error('409: {"ok": false, "code": "stale_revision", "current_revision": 3}')
  })
  const { el } = await mount(ctx)
  await setRange(q(el, 'input[type=range][name=intensity]'), 1)
  await click(byText(el, 'Review changes'))
  await click(byText(el, 'Confirm save'))
  await flush()
  assert.match(el.textContent, /Changed elsewhere \(now rev 3\)/)
  assert.ok(byText(el, 'Reload latest'))
  assert.equal(q(el, 'input[type=range][name=intensity]').value, '1')
})

test('non-Ruby profile: controls disabled with a switch instruction and no write request', async () => {
  sdk.host.state.profile.set('assistant')
  const ctx = makeCtx({ '/state': state('status-absent', { state: 'not_ruby_profile', profile: 'assistant', target: 'ruby' }) })
  const { el } = await mount(ctx)
  assert.match(el.textContent, /Switch to the Ruby profile/)
  assert.ok(q(el, 'input[type=range][name=intensity]') === null || q(el, 'input[type=range][name=intensity]').disabled)
  assert.equal(byText(el, 'Review changes'), undefined)
  assert.ok(!ctx.calls.some((c) => c.method === 'POST'))
})

test('late response after a profile switch is dropped', async () => {
  let release
  const ctx = makeCtx({
    '/state': state('status-absent'),
    '/preview': () => new Promise((r) => { release = () => r({ ok: true, intent: 'n'.repeat(32), digest: 'd'.repeat(64),
      base_revision: 0, effects: { checks: DESCRIBE.checks.quiet, nudges: DESCRIBE.nudges.quiet }, normalized: {} }) })
  })
  const { el } = await mount(ctx)
  await setRange(q(el, 'input[type=range][name=intensity]'), 1)
  await click(byText(el, 'Review changes'))
  await act(async () => { sdk.host.state.profile.set('assistant') })
  await act(async () => { release(); await new Promise((r) => setTimeout(r, 0)) })
  assert.equal(byText(el, 'Confirm save'), undefined)
  assert.ok(!ctx.calls.some((c) => c.path === '/commit'))
})

test('pause is a two-step bound control; resume disabled under an operator hold', async () => {
  const ctx = makeCtx({
    '/state': state('status-loaded'),
    '/control/intent': (b) => ({ ok: true, intent: 'c'.repeat(32), action: b.action }),
    '/control': (b) => ({ ok: true, action: b.action, outcome: 'hold_set', expires_at: '2026-11-23T11:05:00-05:00' })
  })
  const { el } = await mount(ctx)
  await click(byText(el, 'Pause 1 hour'))
  assert.ok(!ctx.calls.some((c) => c.path === '/control'))
  await click(byText(el, 'Confirm pause'))
  const it = ctx.calls.find((c) => c.path === '/control/intent')
  const ctl = ctx.calls.find((c) => c.path === '/control')
  assert.deepEqual(it.body, { target_profile: 'ruby', action: 'pause_1h' })
  assert.deepEqual(ctl.body, { target_profile: 'ruby', action: 'pause_1h', intent: 'c'.repeat(32) })
  const held = state('status-paused')
  held.status.hold = { held: true, by: 'operator', liftable_from_ui: false, expires_at: null }
  const ctx2 = makeCtx({ '/state': held })
  const m2 = await mount(ctx2)
  assert.ok(byText(m2.el, 'Resume').disabled)
  assert.match(m2.el.textContent, /held by the operator/i)
})

test('quiet hours, busy, follow-through and temporary change reach the saved settings', async () => {
  const ctx = makeCtx({
    '/state': state('status-absent'),
    '/preview': (body) => ({ ok: true, intent: 'n'.repeat(32), digest: 'd'.repeat(64), base_revision: 0,
      effects: { checks: DESCRIBE.checks.current, nudges: DESCRIBE.nudges.current }, normalized: body.settings })
  })
  const { el } = await mount(ctx)
  const check = async (name) => { await click(q(el, `input[type=checkbox][name=${name}]`)) }
  await check('dnd_enabled')
  await check('busy_suppression')
  await check('one_thing')
  await check('no_reply_followup')
  await act(async () => {
    const s = q(el, 'select[name=tone]')
    s.value = 'gentle'
    s.dispatchEvent(new window.Event('change', { bubbles: true }))
    const o = q(el, 'select[name=override_level]')
    o.value = 'quiet'
    o.dispatchEvent(new window.Event('change', { bubbles: true }))
  })
  await click(byText(el, 'Review changes'))
  const s = ctx.calls.find((c) => c.path === '/preview').body.settings
  assert.equal(s.dnd.enabled, true)
  assert.equal(typeof s.dnd.timezone, 'string')
  assert.deepEqual(s.dnd.weekday, { start: '22:00', end: '07:00' })
  assert.equal(s.busy_suppression, true)
  assert.equal(s.follow_through.one_thing, true)
  assert.equal(s.follow_through.no_reply_followup, false)
  assert.equal(s.follow_through.tone, 'gentle')
  assert.equal(s.override.level, 'quiet')
  const span = Date.parse(s.override.expires_at) - Date.parse(s.override.set_at)
  assert.equal(span, 60 * 60 * 1000)
  assert.deepEqual(s.support, { preset: 'current', checks: 'current', nudges: 'current' })
})

test('separate checks and nudges sliders produce a custom preset', async () => {
  const ctx = makeCtx({ '/state': state('status-absent'), '/preview': (b) => ({ ok: true, intent: 'n'.repeat(32),
    digest: 'd'.repeat(64), base_revision: 0, effects: {}, normalized: b.settings }) })
  const { el } = await mount(ctx)
  await click(q(el, 'input[type=checkbox][name=customize]'))
  await setRange(q(el, 'input[type=range][name=checks]'), 4)
  await setRange(q(el, 'input[type=range][name=nudges]'), 1)
  await click(byText(el, 'Review changes'))
  assert.deepEqual(ctx.calls.find((c) => c.path === '/preview').body.settings.support,
    { preset: 'custom', checks: 'close', nudges: 'quiet' })
})

test('backend unavailable and invalid settings are shown truthfully', async () => {
  const ctx = makeCtx({ '/state': new Error('404: {"detail":"Not Found"}') })
  const { el } = await mount(ctx)
  assert.match(el.textContent, /backend is not available/i)
  const bad = state('status-absent')
  bad.status.settings_state = 'invalid'
  bad.status.settings_code = 'unreadable'
  const m2 = await mount(makeCtx({ '/state': bad }))
  assert.match(m2.el.textContent, /Settings unreadable/)
})

test('after Ruby acknowledges the saved revision, no stale "waiting for Ruby" text remains', async () => {
  let loaded = false
  const ctx = makeCtx({
    '/state': (_, calls) => loaded ? state('status-loaded')
      : (calls.some((c) => c.path === '/commit') ? state('status-saved') : state('status-absent')),
    '/preview': (body) => ({ ok: true, intent: 'n'.repeat(32), digest: 'd'.repeat(64), base_revision: body.base_revision,
      effects: { checks: DESCRIBE.checks.balanced, nudges: DESCRIBE.nudges.balanced, checks_level: 'balanced',
        nudges_level: 'balanced', permissions_change: false }, normalized: body.settings, target_profile: 'ruby' }),
    '/commit': () => ({ ok: true, revision: 1, digest: 'd'.repeat(64), loaded: false })
  })
  const { el } = await mount(ctx)
  await setRange(q(el, 'input[type=range][name=intensity]'), 2)
  await click(byText(el, 'Review changes'))
  await click(byText(el, 'Confirm save'))
  await flush()
  assert.match(el.textContent, /waiting for Ruby/)
  loaded = true
  assert.equal(typeof ctx.poll, 'function')
  await act(async () => { await ctx.poll() })
  await flush()
  assert.match(el.querySelector('[data-rc=load]').textContent, /Loaded rev 1/)
  assert.doesNotMatch(el.textContent, /waiting for Ruby/)
})

test('narrow layout: cards may shrink and wide content scrolls inside its card', () => {
  const src = readFileSync(new URL('../../desktop/plugin.js', import.meta.url), 'utf8')
  assert.match(src, /\.rc \.rc-card\{[^}]*min-width:0/)
  assert.match(src, /\.rc \.rc-scroll\{[^}]*overflow-x:auto/)
  assert.match(src, /className: 'rc-scroll'/)
  assert.match(src, /\.rc \.rc-stops\{[^}]*overflow-wrap:anywhere/)
  // quiet-hours rows: time inputs shrink inside their columns (real Electron at 390 px overflowed by 9 px)
  assert.match(src, /\.rc \.rc-win\{[^}]*grid-template-columns:max-content minmax\(0,1fr\) auto minmax\(0,1fr\)/)
  assert.match(src, /\.rc \.rc-win input\[type=time\]\{[^}]*min-width:0/)
})
