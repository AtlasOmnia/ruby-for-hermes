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
const card = (el) => q(el, 'section[aria-label="Temporary Max support"]')

const realNow = Date.now
function atClock(ms) { Date.now = () => ms }
test.beforeEach(() => { sdk.host.state.profile.set('ruby'); sdk.host.state.viewport.set({ width: 1200, height: 900, narrow: false }); document.body.innerHTML = ''; atClock(T_1005) })
test.afterEach(() => { Date.now = realNow })

function withBehavior(name, behavior, top = {}) {
  const s = fx2(name)
  s.behavior = behavior
  Object.assign(s, top)
  return s
}
const PREVIEW_OK = (body) => ({ ok: true, intent: 'n'.repeat(32), digest: PREVIEW_BOOST.digest, base_revision: body.base_revision,
  effects: body.settings.support_boost ? PREVIEW_BOOST.effects : { ...PREVIEW_BOOST.effects, support_budget: null },
  normalized: body.settings, target_profile: 'ruby' })

// ---------- contract pin ----------

test('v2 contract: the plugin ships a byte-identical copy of the frozen contract and pins both hashes', () => {
  const v2 = readFileSync(new URL('contract/controls-contract-v2.md', ROOT))
  const v1 = readFileSync(new URL('contract/controls-contract-v1.md', ROOT))
  assert.equal(createHash('sha256').update(v2).digest('hex'), V2_SHA)
  assert.equal(createHash('sha256').update(v1).digest('hex'), V1_SHA)
  assert.equal(DESC2.contract_sha256, V2_SHA)
  const api = readFileSync(new URL('dashboard/plugin_api.py', ROOT), 'utf8')
  assert.match(api, new RegExp(`CONTRACT_V2_SHA256 = "${V2_SHA}"`))
  assert.match(api, new RegExp(`CONTRACT_SHA256 = "${V1_SHA}"`))
  const ship = readFileSync(new URL('scripts/package_files.txt', ROOT), 'utf8').split('\n')
  assert.ok(ship.includes('contract/controls-contract-v2.md'))
  assert.ok(ship.includes('contract/controls-contract-v1.md'))
})

// ---------- v1 preserved ----------

test('v1 Ruby: no Max support card, and a save stays an exact ruby-controls/v1 document', async () => {
  const ctx = makeCtx({ '/state': state1('status-absent'), '/preview': (b) => ({ ok: true, intent: 'n'.repeat(32),
    digest: 'd'.repeat(64), base_revision: 0, effects: {}, normalized: b.settings }) })
  const { el } = await mount(ctx)
  assert.equal(card(el), null)
  assert.doesNotMatch(el.textContent, /Max support/)
  await click(byText(el, 'Review changes'))
  const s = ctx.calls.find((c) => c.path === '/preview').body.settings
  assert.equal(s.schema, 'ruby-controls/v1')
  assert.deepEqual(Object.keys(s).sort(), ['busy_suppression', 'dnd', 'follow_through', 'override', 'profile', 'schema', 'support'])
})

test('v2 Ruby without an opt-in still saves ruby-controls/v1 (no boost key, safe rollback)', async () => {
  const ctx = makeCtx({ '/state': state2('status-absent'), '/preview': PREVIEW_OK })
  const { el } = await mount(ctx)
  await click(byText(el, 'Review changes'))
  const s = ctx.calls.find((c) => c.path === '/preview').body.settings
  assert.equal(s.schema, 'ruby-controls/v1')
  assert.ok(!('support_boost' in s))
})

// ---------- explicit opt-in, limits, expiry ----------

test('Max support is off until explicitly opted in; the card shows the exact limits from describe', async () => {
  const ctx = makeCtx({ '/state': state2('status-absent') })
  const { el } = await mount(ctx)
  const c = card(el)
  assert.ok(c, 'Temporary Max support card')
  const box = q(c, 'input[type=checkbox][name=boost_on]')
  assert.equal(box.checked, false)
  assert.equal(q(c, 'select[name=boost_duration]').disabled, true)
  assert.match(txt(c, '[data-rc=boost-state]'), /No temporary Max support is saved/)
  const sb = DESC2.support_budget
  assert.match(c.textContent, new RegExp(`at most ${sb.nudges.weekday} texts per weekday, ${sb.nudges.weekend} per weekend day, ${sb.nudges.hour} per hour, at least ${sb.nudges.gap_min} min apart`))
  assert.match(c.textContent, new RegExp(`Hard ceiling: ${sb.hard_ceiling.weekday} per weekday, ${sb.hard_ceiling.weekend} per weekend day, ${sb.hard_ceiling.per_hour} per hour`))
  assert.match(c.textContent, /Never changes: quiet hours, check-in cadence, permissions/)
  assert.match(c.textContent, /22:30.08:00/)
  assert.match(c.textContent, /ends by 22:00/)
  assert.ok(!ctx.calls.some((x) => x.method === 'POST'))
})

test('boostOptions: 15 min–8 h, never past 22:00 bands-local, explained when unavailable', () => {
  const at = (iso) => mod.boostOptions(DESC2, Date.parse(iso))
  const morning = at('2026-11-23T10:05:00-05:00')
  assert.equal(morning.available, true)
  assert.deepEqual(morning.options.filter((o) => o.ok).map((o) => o.value), ['30', '60', '120', '240', '480'])
  const eod = morning.options.find((o) => o.value === 'eod')
  assert.equal(eod.ok, false, 'until 22:00 is 11 h 55 min away — longer than 8 h')
  const evening = at('2026-11-23T21:00:00-05:00')
  assert.deepEqual(evening.options.filter((o) => o.ok).map((o) => o.value), ['30', '60', 'eod'])
  assert.equal(new Date(evening.expiresFor('eod')).toISOString(), '2026-11-24T03:00:00.000Z')
  const late = at('2026-11-23T21:50:00-05:00')
  assert.equal(late.available, false)
  assert.match(late.why, /must end by 22:00/)
  const night = at('2026-11-23T23:10:00-05:00')
  assert.equal(night.available, false)
})

test('opt-in -> preview -> Ruby-confirmed numbers -> commit with digest -> budget applies on save, tick acknowledgement is separate', async () => {
  let committed = null
  const ctx = makeCtx({
    '/state': (_, calls) => calls.some((c) => c.path === '/commit') ? state2('status-boost-saved') : state2('status-absent'),
    '/preview': PREVIEW_OK,
    '/commit': (b) => { committed = b; return { ok: true, revision: 1, digest: b.digest, loaded: false } }
  })
  const { el } = await mount(ctx)
  await click(q(el, 'input[type=checkbox][name=boost_on]'))
  await pick(el, 'boost_duration', '120')
  assert.ok(!ctx.calls.some((x) => x.method === 'POST'), 'opting in alone sends nothing')
  await click(byText(el, 'Review changes'))
  const s = ctx.calls.find((c) => c.path === '/preview').body.settings
  assert.equal(s.schema, 'ruby-controls/v2')
  assert.deepEqual(Object.keys(s.support_boost).sort(), ['expires_at', 'level', 'set_at'])
  assert.equal(s.support_boost.level, 'max')
  assert.equal(Date.parse(s.support_boost.set_at), T_1005)
  assert.equal(Date.parse(s.support_boost.expires_at) - Date.parse(s.support_boost.set_at), 120 * 60000)
  assert.equal(s.override, null)
  const bar = txt(el, '[data-rc=confirm]')
  assert.match(bar, /Max support until/)
  assert.match(bar, /16 per weekday, 8 per weekend day, 4 per hour, at least 20 min apart/)
  assert.match(bar, /then back to Balanced \(8 per weekday/)
  assert.match(bar, /Permissions change: no/)
  assert.match(bar, /Quiet hours change: no/)
  await click(byText(el, 'Confirm save'))
  assert.equal(committed.digest, PREVIEW_BOOST.digest)
  assert.deepEqual(committed.settings, s)
  await flush()
  assert.match(txt(el, '[data-rc=load]'), /waiting for Ruby/)
  const st = txt(el, '[data-rc=boost-state]')
  assert.match(st, /In effect until/)
  assert.doesNotMatch(st, /not in effect until|not yet loaded by Ruby/)
  assert.match(txt(el, '[data-rc=load]'), /tick acknowledgement/)
  assert.match(txt(el, '[data-rc=boost-saved]'), /Saved: Max support/)
})

test('a boosted draft is not offered for saving when Ruby\u2019s preview does not confirm the support budget', async () => {
  const ctx = makeCtx({ '/state': state2('status-absent'),
    '/preview': (b) => ({ ...PREVIEW_OK(b), effects: { ...PREVIEW_BOOST.effects, support_budget: null } }) })
  const { el } = await mount(ctx)
  await click(q(el, 'input[type=checkbox][name=boost_on]'))
  await click(byText(el, 'Review changes'))
  assert.equal(byText(el, 'Confirm save'), undefined)
  assert.match(el.textContent, /Ruby did not confirm the Max support numbers/)
})

test('a boost and a temporary change are mutually exclusive in the draft', async () => {
  const ctx = makeCtx({ '/state': state2('status-absent') })
  const { el } = await mount(ctx)
  await click(q(el, 'input[type=checkbox][name=boost_on]'))
  assert.equal(q(el, 'select[name=override_level]').disabled, true)
  await click(q(el, 'input[type=checkbox][name=boost_on]'))
  await pick(el, 'override_level', 'quiet')
  assert.equal(q(el, 'input[type=checkbox][name=boost_on]').disabled, true)
  assert.match(card(el).textContent, /not available while a temporary change is chosen/)
})

test('late evening: the opt-in is disabled with the reason', async () => {
  atClock(Date.parse('2026-11-23T21:50:00-05:00'))
  const { el } = await mount(makeCtx({ '/state': state2('status-absent') }))
  assert.equal(q(el, 'input[type=checkbox][name=boost_on]').disabled, true)
  assert.match(card(el).textContent, /must end by 22:00/)
})

// ---------- saved vs effective, pending ack ----------

test('active and loaded: In effect with expiry and restore target; Now-in-effect column shows the boosted caps', async () => {
  const { el } = await mount(makeCtx({ '/state': state2('status-boost-active') }))
  assert.match(txt(el, '[data-rc=load]'), /Loaded rev 1/)
  const st = txt(el, '[data-rc=boost-state]')
  assert.match(st, /In effect until/)
  assert.match(st, /then back to Balanced \(8 per weekday, 4 per weekend day, 2 per hour\)/)
  const row = [...el.querySelectorAll('tr')].find((r) => /Texts per weekday/.test(r.textContent))
  assert.match(row.children[1].textContent, /16/)
  assert.match(row.children[1].textContent, /Max support/)
  assert.match(el.textContent, /16 of 16 today|0 of 16 today/)
  assert.ok(byText(el, 'End Max support now'))
})

test('expired: Ended and restored; effective caps come from the clock-evaluated budget, not the stale tick snapshot', async () => {
  const s = fx2('status-boost-expired')
  assert.equal(s.effective.applied.nudges.weekday, 16, 'fixture: the last tick snapshot still says 16')
  const { el } = await mount(makeCtx({ '/state': state2(s) }))
  assert.match(txt(el, '[data-rc=boost-state]'), /Ended at .*; back to Balanced/)
  const row = [...el.querySelectorAll('tr')].find((r) => /Texts per weekday/.test(r.textContent))
  assert.match(row.children[1].textContent, /at most 8/)
  assert.doesNotMatch(row.children[1].textContent, /16/)
  assert.equal(byText(el, 'End Max support now'), undefined)
  assert.match(txt(el, '[data-rc=boost-saved]'), /Saved: Max support/)
})

test('held and stopped are told apart truthfully', async () => {
  const h = await mount(makeCtx({ '/state': state2('status-boost-held') }))
  assert.match(txt(h.el, '[data-rc=boost-state]'), /Suspended while Ruby is paused or held; resumes only if the hold ends before/)
  document.body.innerHTML = ''
  const s = await mount(makeCtx({ '/state': state2('status-boost-stopped') }))
  assert.match(txt(s.el, '[data-rc=boost-state]'), /Ended by Stop at .*; back to Balanced/)
  assert.equal(byText(s.el, 'End Max support now'), undefined)
})

test('unknown support-budget state or a missing section is shown as unknown, never as none', async () => {
  const s = fx2('status-boost-active')
  s.support_budget.state = 'mystery'
  const a = await mount(makeCtx({ '/state': state2(s) }))
  assert.match(txt(a.el, '[data-rc=boost-state]'), /Unknown \(mystery\)/)
  document.body.innerHTML = ''
  const s2 = fx2('status-absent')
  delete s2.support_budget
  const b = await mount(makeCtx({ '/state': state2(s2) }))
  assert.match(txt(b.el, '[data-rc=boost-state]'), /Unavailable/)
  assert.doesNotMatch(txt(b.el, '[data-rc=boost-state]'), /No temporary Max support/)
})

test('End Max support now drops the boost: the next save is a plain v1 document', async () => {
  const ctx = makeCtx({ '/state': state2('status-boost-active'), '/preview': PREVIEW_OK })
  const { el } = await mount(ctx)
  await click(byText(el, 'End Max support now'))
  assert.match(card(el).textContent, /ends when you save/)
  await click(byText(el, 'Review changes'))
  const s = ctx.calls.find((c) => c.path === '/preview').body.settings
  assert.equal(s.schema, 'ruby-controls/v1')
  assert.ok(!('support_boost' in s))
  assert.match(txt(el, '[data-rc=confirm]'), /Max support ends/)
})

test('editing something else keeps a saved, still-running boost unchanged', async () => {
  const ctx = makeCtx({ '/state': state2('status-boost-active'), '/preview': PREVIEW_OK })
  const { el } = await mount(ctx)
  await click(q(el, 'input[type=checkbox][name=busy_suppression]'))
  await click(byText(el, 'Review changes'))
  const s = ctx.calls.find((c) => c.path === '/preview').body.settings
  assert.equal(s.schema, 'ruby-controls/v2')
  assert.deepEqual(s.support_boost, fx2('status-boost-active').settings.support_boost)
})

// ---------- refusals and CAS ----------

for (const [code, status, re] of [['digest_required', 409, /Review again/], ['invalid:support_boost', 400, /15 min.8 h/]]) {
  test(`commit refusal ${code} is shown with its code and nothing is claimed saved`, async () => {
    const ctx = makeCtx({ '/state': state2('status-absent'), '/preview': PREVIEW_OK,
      '/commit': new Error(`${status}: {"ok": false, "code": "${code}"}`) })
    const { el } = await mount(ctx)
    await click(q(el, 'input[type=checkbox][name=boost_on]'))
    await click(byText(el, 'Review changes'))
    await click(byText(el, 'Confirm save'))
    await flush()
    assert.match(el.textContent, new RegExp(code.replace(/[:]/g, '.')))
    assert.match(el.textContent, re)
    assert.doesNotMatch(el.textContent, /Saved rev/)
  })
}

test('stale revision while saving a boost keeps the opted-in draft and offers reload', async () => {
  const ctx = makeCtx({ '/state': state2('status-absent'), '/preview': PREVIEW_OK,
    '/commit': new Error('409: {"ok": false, "code": "stale_revision", "current_revision": 1}') })
  const { el } = await mount(ctx)
  await click(q(el, 'input[type=checkbox][name=boost_on]'))
  await click(byText(el, 'Review changes'))
  await click(byText(el, 'Confirm save'))
  await flush()
  assert.match(el.textContent, /Changed elsewhere \(now rev 1\)/)
  assert.equal(q(el, 'input[type=checkbox][name=boost_on]').checked, true)
})

// ---------- promises vs slot, suppression, unknown ----------

test('next check SLOT and next PROMISED check-in are separate; unknown promises are never shown as none', async () => {
  const { el } = await mount(makeCtx({ '/state': state2('status-boost-active') }))
  const rt = q(el, 'section[aria-label="Runtime"]').textContent
  assert.match(rt, /Next check slot.*not a promised text/)
  assert.match(rt, /Next promised check-in\s*Unknown \(no_provider\)/)
  assert.match(rt, /Open promises\s*Unknown \(no_provider\)/)
  assert.match(rt, /Recently held back\s*Unknown \(no_provider\)/)
  assert.doesNotMatch(rt, /None agreed/)
})

test('scheduled promise, open items and suppression reasons are shown from the frozen behavior view', async () => {
  const b = { schema: 'ruby-controls-behavior/v1',
    next_checkin: { state: 'scheduled', at: '2026-11-23T14:40:00-05:00', due_at: '2026-11-23T14:30:00-05:00', kind: 'checkin' },
    promises: { state: 'ok', open: 2, items: [
      { due_at: '2026-11-23T14:30:00-05:00', will_send_at: '2026-11-23T14:40:00-05:00', kind: 'checkin', state: 'agreed' },
      { due_at: '2026-11-23T09:00:00-05:00', will_send_at: null, kind: 'reminder', state: 'deferred' }] },
    suppression: { state: 'ok', last: [{ at: '2026-11-23T09:55:00-05:00', kind: 'checkin', reason: 'controls_busy' },
      { at: '2026-11-23T09:50:00-05:00', kind: 'reset', reason: 'brand_new_code' }] } }
  const s = withBehavior('status-boost-active', b, { next_checkin: '2026-11-23T14:40:00-05:00', next_checkin_state: 'scheduled' })
  const { el } = await mount(makeCtx({ '/state': state2(s) }))
  const rt = q(el, 'section[aria-label="Runtime"]')
  assert.match(txt(rt, '[data-rc=next-promise]'), /check-in/)
  assert.doesNotMatch(txt(rt, '[data-rc=next-promise]'), /Unknown/)
  assert.notEqual(txt(rt, '[data-rc=next-promise]'), txt(rt, '[data-rc=next-slot]'))
  const items = rt.querySelectorAll('[data-rc=promises] li')
  assert.equal(items.length, 2)
  assert.match(items[0].textContent, /agreed/)
  assert.match(items[1].textContent, /send time not scheduled/)
  assert.match(items[1].textContent, /deferred/)
  const sup = rt.querySelectorAll('[data-rc=suppression] li')
  assert.equal(sup.length, 2)
  assert.match(sup[0].textContent, /busy calendar event/)
  assert.match(sup[1].textContent, /brand_new_code/)
})

test('no promise agreed is "None agreed"; a provider error stays unknown with its code', async () => {
  const none = withBehavior('status-boost-active', { schema: 'ruby-controls-behavior/v1',
    next_checkin: { state: 'none', at: null, due_at: null, kind: null }, promises: { state: 'ok', open: 0, items: [] },
    suppression: { state: 'ok', last: [] } }, { next_checkin: null, next_checkin_state: 'none' })
  const a = await mount(makeCtx({ '/state': state2(none) }))
  assert.match(txt(a.el, '[data-rc=next-promise]'), /None agreed/)
  assert.match(txt(a.el, '[data-rc=suppression]'), /Nothing held back recently/)
  document.body.innerHTML = ''
  const err = withBehavior('status-boost-active', { ...fx2('status-boost-active').behavior, code: 'provider_error' })
  const b = await mount(makeCtx({ '/state': state2(err) }))
  assert.match(txt(b.el, '[data-rc=next-promise]'), /Unknown \(provider_error\)/)
})

test('support texts today show each kind against its own limit', async () => {
  const s = fx2('status-boost-active')
  s.counters.support = { reset: 1, checkin: 2, conversation: 3 }
  const { el } = await mount(makeCtx({ '/state': state2(s) }))
  assert.match(q(el, 'section[aria-label="Runtime"]').textContent, /resets 1 of 2 · check-ins 2 of 4 · conversation 3 of 8/)
})

// ---------- keyboard / mobile ----------

test('keyboard: every control in the Max card is native, named and in tab order; messages are live regions', async () => {
  const ctx = makeCtx({ '/state': state2('status-absent'), '/preview': PREVIEW_OK,
    '/commit': new Error('400: {"ok": false, "code": "invalid:support_boost"}') })
  const { el } = await mount(ctx)
  const c = card(el)
  const ctrls = [...c.querySelectorAll('input,select,button')]
  assert.ok(ctrls.length >= 2)
  for (const n of ctrls) {
    assert.ok(!n.hasAttribute('tabindex') || Number(n.getAttribute('tabindex')) >= 0, 'no tabindex trap')
    const named = n.getAttribute('aria-label') || (n.id && el.querySelector(`label[for="${n.id}"]`)) || n.closest('label') || n.textContent.trim()
    assert.ok(named, `accessible name for ${n.outerHTML.slice(0, 80)}`)
  }
  const box = q(c, 'input[name=boost_on]')
  box.focus()
  assert.equal(document.activeElement, box)
  await click(byText(el, 'Review changes'))
  await click(q(el, 'input[name=boost_on]'))  // re-edit is possible after preview (confirm is dropped)
  await click(q(el, 'input[name=boost_on]'))
  await click(byText(el, 'Review changes'))
  await click(byText(el, 'Confirm save'))
  await flush()
  const live = el.querySelector('[role=status],[role=alert]')
  assert.ok(live && /invalid:support_boost/.test(live.textContent))
})

test('mobile width: single column; the Max card spans and long values wrap', async () => {
  sdk.host.state.viewport.set({ width: 390, height: 800, narrow: true })
  const { el } = await mount(makeCtx({ '/state': state2('status-boost-active') }))
  assert.equal(q(el, '.rc').getAttribute('data-wide'), 'false')
  assert.ok(card(el).classList.contains('rc-span'))
  const src = readFileSync(new URL('desktop/plugin.js', ROOT), 'utf8')
  assert.match(src, /\.rc dd\{[^}]*overflow-wrap:anywhere/)
  assert.match(src, /\.rc dd\{[^}]*min-width:0/)
  assert.match(src, /\.rc ul\.rc-list\{[^}]*overflow-wrap:anywhere/)
})
// F2: actual component, not helper-only assertions. Fixtures are unmodified real Ruby status outputs.
const currentCell = (el, label) => [...el.querySelectorAll('tr')].find((r) => r.children[0]?.textContent === label)?.children[1].textContent
for (const name of ['status-boost-saved', 'status-boost-active', 'status-boost-expired', 'status-boost-held', 'status-boost-stopped', 'status-absent']) {
  test(`F2 current budget is runtime-resolved, independently of tick acknowledgement: ${name}`, async () => {
    const s = fx2(name)
    const { el, root } = await mount(makeCtx({ '/state': state2(s) }))
    const n = s.support_budget.effective.nudges
    for (const [label, key] of [['Texts per weekday','weekday'], ['Texts per weekend day','weekend'], ['Texts per hour','hour']]) {
      assert.equal(currentCell(el, label), `at most ${n[key]}${s.support_budget.effective.active ? ' (Max support)' : ''}`)
    }
    assert.equal(currentCell(el, 'Gap between texts'), `${n.gap_min} min${s.support_budget.effective.active ? ' (Max support)' : ''}`)
    assert.match(el.textContent, /Last tick acknowledgement/)
    assert.doesNotMatch(el.textContent, /not in effect until Ruby|not yet loaded by Ruby/)
    if (name === 'status-boost-saved') {
      assert.match(txt(el, '[data-rc=boost-state]'), /In effect until/)
      assert.match(txt(el, '[data-rc=load]'), /waiting for Ruby.*tick acknowledgement/)
    }
    await act(async () => root.unmount())
  })
}
for (const variant of ['missing', 'invalid', 'stale-ack', 'invalid-settings']) {
  test(`F2 never substitutes a stale tick or describe defaults for unavailable budget: ${variant}`, async () => {
    const s = fx2('status-boost-active')
    if (variant === 'missing') delete s.support_budget
    if (variant === 'invalid') s.support_budget.effective.nudges.hour = 'four'
    if (variant === 'stale-ack') { s.loaded = false; s.pending = true; s.effective.revision = 0; s.effective.applied.nudges = DESC2.nudges.current }
    if (variant === 'invalid-settings') { s.settings = null; s.settings_state = 'invalid'; s.settings_code = 'invalid_json'; s.support_budget = fx2('status-absent').support_budget; s.counters = fx2('status-absent').counters }
    const { el, root } = await mount(makeCtx({ '/state': state2(s) }))
    if (variant === 'missing' || variant === 'invalid') {
      for (const label of ['Texts per weekday', 'Texts per weekend day', 'Texts per hour', 'Gap between texts']) assert.equal(currentCell(el, label), 'Unknown (not reported)')
      assert.doesNotMatch(txt(el, '[data-rc=boost-state]'), /In effect until/)
    } else {
      assert.equal(currentCell(el, 'Texts per weekday'), variant === 'stale-ack' ? 'at most 16 (Max support)' : 'at most 12')
    }
    await act(async () => root.unmount())
  })
}

// ---------- R3 visual repair: unmeasured counters (V2-02) and clock-only expiry (V2-03) ----------
const ddFor = (el, label) => { const dt = [...el.querySelectorAll('section[aria-label="Runtime"] dt')].find((n) => n.textContent === label); return dt ? dt.nextElementSibling.textContent : null }
// Exact counters shapes from the packaged native ruby.controls.status (R2 native-counters.json): a missing or
// version-mismatched store carries state "no_store"; a present empty store has no discriminator and real zeros.
const NATIVE_NO_STORE = { counted_today: 0, counted_hour: 0, reserved_today: {}, day_cap: 12, hour_cap: 3, state: 'no_store', support: { reset: 0, checkin: 0, conversation: 0 }, boost: false }
const NATIVE_EMPTY = { counted_today: 0, counted_hour: 0, reserved_today: {}, day_cap: 12, hour_cap: 3, support: { reset: 0, checkin: 0, conversation: 0 }, boost: false }

test('V2-02 native no_store counters render as unavailable, never as known zero usage', async () => {
  const s = fx2('status-absent')
  s.counters = structuredClone(NATIVE_NO_STORE)
  const { el } = await mount(makeCtx({ '/state': state2(s) }))
  const texts = ddFor(el, 'Texts')
  assert.doesNotMatch(texts, /0 of 12 today/)
  assert.match(texts, /Unknown \(no_store\)/)
  assert.match(texts, /limits 12 today · 3 this hour/)
  const sup = ddFor(el, 'Support texts today')
  assert.doesNotMatch(sup, /resets 0 of/)
  assert.match(sup, /Unknown \(no_store\)/)
})

test('V2-02 any other non-measured counters discriminator is also unknown', async () => {
  const s = fx2('status-absent')
  s.counters = { ...structuredClone(NATIVE_NO_STORE), state: 'store_error' }
  const { el } = await mount(makeCtx({ '/state': state2(s) }))
  assert.match(ddFor(el, 'Texts'), /Unknown \(store_error\)/)
  delete s.counters
  document.body.innerHTML = ''
  const b = await mount(makeCtx({ '/state': state2(s) }))
  assert.match(ddFor(b.el, 'Texts'), /Unknown \(not reported\)/)
})

test('V2-02 measured zeros from a present empty store stay zeros', async () => {
  const s = fx2('status-absent')
  s.counters = structuredClone(NATIVE_EMPTY)
  const { el } = await mount(makeCtx({ '/state': state2(s) }))
  assert.equal(ddFor(el, 'Texts'), '0 of 12 today \u00b7 0 of 3 this hour')
  assert.match(ddFor(el, 'Support texts today'), /^resets 0 of 2 · check-ins 0 of 4 · conversation 0 of 8$/)
})

test('V2-03 boostStateText: active past its expiry by this clock is not affirmed as in effect', () => {
  const s = fx2('status-boost-active')
  const exp = Date.parse(s.support_budget.expires_at)
  assert.match(mod.boostStateText(s, exp - 60000), /In effect until/)
  const late = mod.boostStateText(s, exp + 60000)
  assert.doesNotMatch(late, /In effect/)
  assert.match(late, /ended at .* by this device\u2019s clock/i)
  assert.match(late, /waiting for Ruby/)
})

test('V2-03 clock-only expiry of a mounted active status: no In effect, no Max caps affirmed; a fresh response stays authoritative', async () => {
  const s = fx2('status-boost-active')
  const exp = Date.parse(s.support_budget.expires_at)
  const script = { '/state': state2(s) }
  const ctx = makeCtx(script)
  const { el } = await mount(ctx)
  assert.match(txt(el, '[data-rc=boost-state]'), /In effect until/)
  atClock(exp + 55 * 60000)
  await act(async () => { await ctx.poll() })  // same sampled backend status, browser clock past expiry
  const st = txt(el, '[data-rc=boost-state]')
  assert.doesNotMatch(st, /In effect/)
  assert.match(st, /waiting for Ruby/)
  assert.doesNotMatch(currentCell(el, 'Texts per weekday'), /at most 16 \(Max support\)/)
  assert.match(currentCell(el, 'Texts per weekday'), /awaiting Ruby/)
  assert.doesNotMatch(ddFor(el, 'Texts'), /\(Max support caps\)$/)
  script['/state'] = state2('status-boost-expired')  // fresh backend response
  await act(async () => { await ctx.poll() })
  assert.match(txt(el, '[data-rc=boost-state]'), /^Ended at /)
  assert.doesNotMatch(txt(el, '[data-rc=boost-state]'), /waiting for Ruby/)
})
