// Ruby Controls, Beta 7 layout: Home. The hero sentence, Pause / Rest of today / Resume now (SPEC "Saving", rule B),
// "Need something different right now?", today's timeline, "For you" (the forYou prop contract) and "How it's going".
// jsdom + the host Desktop's own React, plugin.js unmodified; fixtures are REAL Ruby output. The Pause tests pin the
// exact request sequence and bodies of today's intent -> control pair.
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
const mod = await import('../../desktop/plugin.js')
const { act } = React

const read = (u) => JSON.parse(readFileSync(u, 'utf8'))
const clone = (v) => JSON.parse(JSON.stringify(v))
const fx4 = (n) => read(new URL(`./fixtures/v4/${n}.json`, import.meta.url))
const fx6 = (n) => read(new URL(`./fixtures/r6/${n}.json`, import.meta.url))
const DESC4 = fx4('describe')
const PV = fx4('preview-v4')
const SCOPE = { state: 'ruby', profile: 'ruby', target: 'ruby' }
const state4 = (status, desc = DESC4) => ({ ok: true, plugin: 'ruby-controls', version: '0.6.0', contract: 'ruby-controls/v4',
  contract_sha256: desc.contract_sha256, scope: SCOPE, describe: desc, status })
const realNow = Date.now
let clock = 0
const atClock = (iso) => { clock = Date.parse(iso); Date.now = () => clock }
const restError = (status, body) => new Error(`${status}: ${JSON.stringify(body)}`)
const NY = 'America/New_York'

function makeCtx(script = {}) {
  const calls = []
  const timers = []
  const ctx = {
    source: 'plugin:ruby-controls', calls, timers, register: () => () => {}, registerMany: () => () => {}, onDispose: () => {},
    setInterval: (f) => { ctx.poll = f; return () => {} },
    setTimeout: (f, ms) => { const t = { f, ms, on: true }; timers.push(t); return () => { t.on = false } },
    rest: async (path, opts = {}) => {
      calls.push({ path, method: opts.method || 'GET', body: opts.body === undefined ? undefined : clone(opts.body) })
      const h = script[path]
      const r = typeof h === 'function' ? await h(opts.body, calls) : h
      if (r instanceof Error) throw r
      if (r === undefined) throw new Error('404: {"detail":"Not Found"}')
      return clone(r)
    }
  }
  return ctx
}
const roots = []
// Home is drawn by ControlsPage (the settings owner); the shell hands it forYou and go.
async function mount(ctx, props = {}) {
  const el = document.createElement('div')
  document.body.appendChild(el)
  const root = createRoot(el)
  roots.push(root)
  await act(async () => { root.render(React.createElement(mod.ControlsPage, { ctx, ...props })) })
  await flush(); await flush()
  return { el, root }
}
const q = (el, s) => el.querySelector(s)
const none = (x, msg) => assert.ok(!x, msg || 'expected no element')
const texts = (el, s) => [...el.querySelectorAll(s)].map((n) => n.textContent)
async function flush() { await act(async () => { await new Promise((r) => setTimeout(r, 0)) }) }
async function click(n) { assert.ok(n, 'element to click exists'); await act(async () => { n.dispatchEvent(new window.MouseEvent('click', { bubbles: true })) }); await flush() }
async function choose(el, name, value) {
  const s = q(el, `select[name="${name}"]`)
  assert.ok(s, `select ${name} exists`)
  await act(async () => { s.value = value; s.dispatchEvent(new window.Event('change', { bubbles: true })) })
}
const posts = (ctx, path) => ctx.calls.filter((c) => c.method === 'POST' && c.path === path)
const writes = (ctx) => ctx.calls.filter((c) => c.method === 'POST').map((c) => [c.path, c.body])
async function ruby(ctx) {
  const due = ctx.timers.filter((t) => t.on && t.ms === mod.SAVE_CHECK_MS)
  assert.equal(due.length, 1, 'exactly one check timer is live')
  due[0].on = false
  await act(async () => { due[0].f() })
  await flush()
}
const poll = async (ctx) => { await act(async () => { await ctx.poll() }); await flush() }
const deferred = () => { let resolve; const promise = new Promise((r) => { resolve = r }); return { promise, resolve } }
const hero = (el) => q(el, '[data-rc=hero]')
const ACTIVE = () => fx4('status-v4-active')
const held = (over = {}) => { const s = ACTIVE(); s.hold = { held: true, by: 'ui', command: 'pause', expires_at: '2026-12-07T13:05:00-05:00', liftable_from_ui: true, ...over }; return s }
const controlCtx = (status, extra = {}) => {
  let st = status
  const ctx = makeCtx({ '/state': () => state4(st),
    '/control/intent': (b) => ({ ok: true, intent: 'c'.repeat(32), expires_in_s: 120, action: b.action }),
    '/control': (b) => ({ ok: true, action: b.action, outcome: b.action === 'resume' ? 'lifted' : 'hold_set', expires_at: b.action === 'stop_today' ? '2026-12-08T08:00:00-05:00' : '2026-12-07T12:05:00-05:00', stop: b.action === 'stop_today' }),
    ...extra })
  ctx.set = (s) => { st = s }
  return ctx
}

test.beforeEach(() => { document.body.innerHTML = ''; atClock('2026-12-07T10:05:00-05:00') })
test.afterEach(async () => { for (const r of roots.splice(0)) await act(async () => r.unmount()); Date.now = realNow })

// ---------------------------------------------------------------- the hero

test('hero, on: one sentence from Ruby\u2019s status (level, until when, what comes next), texts sent and the next check-in, 12-hour', async () => {
  const { el } = await mount(makeCtx({ '/state': state4(ACTIVE()) }))
  const h = hero(el)
  assert.equal(h.tagName, 'SECTION')
  assert.equal(h.dataset.state, 'on')
  assert.equal(h.getAttribute('aria-label'), 'Ruby right now')
  assert.equal(q(h, '[data-rc=hero-title]').textContent, 'Ruby is on and staying right with you')
  assert.equal(q(h, '[data-rc=hero-sub]').textContent, 'Max until 10 pm, then quiet for the night.')
  assert.deepEqual(texts(h, '[data-rc=hero-facts] li'), ['0 of up to 16 texts sent today', 'Next check-in around 10:30 am'])
  assert.doesNotMatch(h.textContent, /22:00|rev|revision|digest|Profile/)
  none(q(el, '.rc-head'), 'the Ruby Controls / Profile header row is gone')
  none(q(el, '[data-rc=resume]'))
  assert.equal(q(h, '[data-rc=pause]').textContent, 'Pause Ruby')
})

test('hero, off: outside Ruby\u2019s hours it says when Ruby is back; during an Off time, until when', async () => {
  atClock('2026-12-07T22:10:00-05:00')
  let m = await mount(makeCtx({ '/state': state4(fx4('status-v4-after')) }))
  assert.equal(hero(m.el).dataset.state, 'off')
  assert.equal(q(m.el, '[data-rc=hero-title]').textContent, 'Ruby is off right now')
  assert.equal(q(m.el, '[data-rc=hero-sub]').textContent, 'It is outside the hours you set. Nothing is checked and nothing is sent. Back at 8 am tomorrow.')
  none(q(m.el, '[data-rc=hero-facts]'))
  none(q(m.el, '[data-rc=go-hours]'), 'no link without go')

  document.body.innerHTML = ''
  atClock('2026-12-07T12:15:00-05:00')
  const s = ACTIVE()
  s.v4 = { ...s.v4, level: 'off', source: 'schedule', off_now: true, hours_open: false, until: '2026-12-07T13:00:00-05:00' }
  const went = []
  m = await mount(makeCtx({ '/state': state4(s) }), { go: (...a) => went.push(a) })
  assert.equal(q(m.el, '[data-rc=hero-title]').textContent, 'Ruby is quiet right now')
  assert.equal(q(m.el, '[data-rc=hero-sub]').textContent, 'An Off time in your schedule. Quiet until 1 pm.')
  await click(q(m.el, '[data-rc=go-hours]'))
  assert.deepEqual(went, [['schedule']])
})

test('hero, held: paused until T with Resume now; stopped for today; held by the operator has no Resume; not reported', async () => {
  atClock('2026-12-07T10:30:00-05:00')
  let m = await mount(makeCtx({ '/state': state4(fx6('status-max-paused'), fx6('describe')) }))
  assert.equal(hero(m.el).dataset.state, 'held')
  assert.equal(q(m.el, '[data-rc=hero-title]').textContent, 'Ruby is paused')
  assert.equal(q(m.el, '[data-rc=hero-sub]').textContent, 'Back at 11:10 am. Nothing is sent until then.')
  assert.equal(q(m.el, '[data-rc=resume]').textContent, 'Resume now')
  none(q(m.el, '[data-rc=pause]'), 'nothing to pause while held')

  document.body.innerHTML = ''
  m = await mount(makeCtx({ '/state': state4(held({ command: 'stop_today', expires_at: '2026-12-08T08:00:00-05:00' })) }))
  assert.equal(q(m.el, '[data-rc=hero-title]').textContent, 'Ruby is off for the rest of today')
  assert.equal(q(m.el, '[data-rc=hero-sub]').textContent, 'Back at 8 am tomorrow. Nothing is sent until then.')
  assert.ok(q(m.el, '[data-rc=resume]'))

  document.body.innerHTML = ''
  m = await mount(makeCtx({ '/state': state4(held({ by: 'operator', command: 'hold', expires_at: null, liftable_from_ui: false })) }))
  assert.equal(hero(m.el).dataset.state, 'held')
  assert.equal(q(m.el, '[data-rc=hero-title]').textContent, 'Ruby is on hold')
  assert.match(q(m.el, '[data-rc=hero-sub]').textContent, /^The operator put Ruby on hold\./)
  none(q(m.el, '[data-rc=resume]'), 'only the operator lifts an operator hold')
  none(q(m.el, '[data-rc=pause]'))

  document.body.innerHTML = ''
  m = await mount(makeCtx({ '/state': state4(fx4('status-v3')) }))
  assert.equal(hero(m.el).dataset.state, 'off')
  assert.equal(q(m.el, '[data-rc=hero-title]').textContent, 'Ruby has not reported what it is doing')
})

test('heroText: what comes next is read from the saved schedule; a "right now" level returns to the usual schedule', () => {
  const now = Date.parse('2026-12-07T10:05:00-05:00')
  const st = ACTIVE()
  st.settings.intensity = { default: 'balanced', custom: null, schedule: [{ days: ['mon', 'tue', 'wed', 'thu', 'fri'], start: '08:00', end: '17:00', level: 'max' }] }
  st.v4 = { ...st.v4, until: '2026-12-07T17:00:00-05:00' }
  const plan = mod.v4DraftFrom(st, DESC4)
  assert.equal(mod.heroText(st, NY, plan, now).sub, 'Max until 5 pm, then Balanced.')
  assert.equal(mod.heroText(st, NY, null, now).sub, 'Max until 5 pm.', 'no plan: nothing is guessed')
  st.settings.intensity.schedule.push({ days: ['mon'], start: '17:00', end: '18:00', level: 'off' })
  assert.equal(mod.heroText(st, NY, mod.v4DraftFrom(st, DESC4), now).sub, 'Max until 5 pm, then quiet (an Off time).')
  const o = ACTIVE()
  o.v4 = { ...o.v4, level: 'quiet', source: 'override', until: '2026-12-07T12:00:00-05:00' }
  const t = mod.heroText(o, NY, mod.v4DraftFrom(o, DESC4), now)
  assert.deepEqual([t.state, t.title, t.sub], ['on', 'Ruby is giving you space', 'Quiet until 12 pm, then back to your usual schedule.'])
  o.v4.level = 'max'
  assert.equal(mod.heroText(o, NY, null, now).title, 'Ruby is staying close')
  const c = fx6('status-close')
  assert.equal(mod.heroText(c, NY, null, Date.parse('2026-12-07T10:30:00-05:00')).title, 'Ruby is on and keeping close')
  assert.equal(mod.rt12('2026-12-08T08:00:00-05:00', NY, now), '8 am tomorrow')
  assert.equal(mod.rt12('2026-12-07T21:30:00-05:00', NY, now), '9:30 pm')
  assert.equal(mod.rt('2026-12-07T21:30:00-05:00', NY, now), '21:30', 'rt keeps Ruby\u2019s HH:MM')
})

// ---------------------------------------------------------------- Pause / Rest of today / Resume now

test('Pause Ruby asks "for how long?" and sends nothing; choosing an hour count is the confirmation (exact intent -> control pair)', async () => {
  const ctx = controlCtx(ACTIVE())
  const { el } = await mount(ctx)
  await click(q(el, '[data-rc=pause]'))
  assert.deepEqual(writes(ctx), [], 'Pause Ruby alone sends nothing')
  const ask = q(el, '[data-rc=pause-ask]')
  assert.equal(ask.getAttribute('role'), 'group')
  assert.equal(document.activeElement, ask, 'focus moves to the question')
  assert.match(ask.textContent, /^Pause for how long\?/)
  assert.deepEqual(DESC4.pause_hours, [1, 24])
  assert.deepEqual(texts(ask, 'button'), ['1 hour', '2 hours', '4 hours', 'Rest of today', 'Never mind'])
  assert.equal(q(el, '[data-rc=pause]').disabled, true)
  await click(q(ask, '[data-rc=pause-hours][data-hours="2"]'))
  assert.deepEqual(writes(ctx), [
    ['/control/intent', { target_profile: 'ruby', action: 'pause', hours: 2 }],
    ['/control', { target_profile: 'ruby', action: 'pause', hours: 2, intent: 'c'.repeat(32) }]])
  assert.deepEqual(ctx.calls.map((c) => `${c.method} ${c.path}`), ['GET /state', 'POST /control/intent', 'POST /control', 'GET /state'])
  none(q(el, '[data-rc=pause-ask]'))
  assert.equal(q(el, '.rc-msg[role=status]').textContent, 'Paused until 12:05 pm.')
})

test('Never mind closes the question and sends nothing', async () => {
  const ctx = controlCtx(ACTIVE())
  const { el } = await mount(ctx)
  await click(q(el, '[data-rc=pause]'))
  await click(q(el, '[data-rc=pause-cancel]'))
  none(q(el, '[data-rc=pause-ask]'))
  assert.equal(q(el, '[data-rc=pause]').disabled, false)
  assert.deepEqual(writes(ctx), [])
})

test('Rest of today keeps an explicit confirm that names the cancelled questions; only Yes sends stop_today', async () => {
  const ctx = controlCtx(ACTIVE())
  const { el } = await mount(ctx)
  await click(q(el, '[data-rc=pause]'))
  await click(q(el, '[data-rc=pause-rest]'))
  assert.deepEqual(writes(ctx), [], 'Rest of today alone sends nothing')
  const box = q(el, '[data-rc=confirm-stop]')
  assert.equal(document.activeElement, box, 'focus moves to the confirm box')
  assert.equal(box.closest('[data-rc=hero]'), hero(el), 'next to the button that opened it')
  assert.equal(q(box, '.rc-confirm-title').textContent, 'Stop for the rest of today?')
  assert.deepEqual(texts(box, '[data-rc=confirm-lines] li'), ['This also cancels the questions Ruby is waiting on you for.'])
  assert.deepEqual([q(box, '[data-rc=confirm-yes]').textContent, q(box, '[data-rc=confirm-no]').textContent], ['Yes, stop for today', 'Never mind'])
  assert.equal(q(box, '[data-rc=confirm-yes]').dataset.kind, 'danger')
  await click(q(box, '[data-rc=confirm-no]'))
  none(q(el, '[data-rc=confirm-stop]'))
  assert.deepEqual(writes(ctx), [], 'Never mind sends nothing')

  await click(q(el, '[data-rc=pause]'))
  await click(q(el, '[data-rc=pause-rest]'))
  await click(q(el, '[data-rc=confirm-stop] [data-rc=confirm-yes]'))
  assert.deepEqual(writes(ctx), [
    ['/control/intent', { target_profile: 'ruby', action: 'stop_today' }],
    ['/control', { target_profile: 'ruby', action: 'stop_today', intent: 'c'.repeat(32) }]])
  assert.equal(q(el, '.rc-msg[role=status]').textContent, 'Ruby is off until 8 am tomorrow. The questions it was waiting on are cancelled.')
})

test('A failed resume never claims the hold was lifted', async () => {
  const ctx = controlCtx(held(), { '/control': () => restError(409, { ok: false, code: 'resume_failed' }) })
  const { el } = await mount(ctx)
  await click(q(el, '[data-rc=resume]'))
  assert.match(el.textContent, /Ruby could not resume safely/)
  assert.doesNotMatch(el.textContent, /Ruby is back on/)
  assert.equal(writes(ctx).length, 2)
})

test('Resume now is one press (exact intent -> control pair) and is offered only when Ruby says the hold can be lifted here', async () => {
  const ctx = controlCtx(held())
  const { el } = await mount(ctx)
  await click(q(el, '[data-rc=resume]'))
  assert.deepEqual(writes(ctx), [
    ['/control/intent', { target_profile: 'ruby', action: 'resume' }],
    ['/control', { target_profile: 'ruby', action: 'resume', intent: 'c'.repeat(32) }]])
  assert.equal(q(el, '.rc-msg[role=status]').textContent, 'Ruby is back on.')

  document.body.innerHTML = ''
  const locked = controlCtx(held({ liftable_from_ui: false }))
  const m = await mount(locked)
  none(q(m.el, '[data-rc=resume]'))
  none(q(m.el, '[data-rc=pause]'))
  assert.deepEqual(writes(locked), [])
})

test('lock: a hold change arriving by poll withdraws the open Pause question and the open Rest of today confirm; nothing is sent', async () => {
  for (const open of ['ask', 'stop']) {
    document.body.innerHTML = ''
    const ctx = controlCtx(ACTIVE())
    const { el } = await mount(ctx)
    await click(q(el, '[data-rc=pause]'))
    if (open === 'stop') await click(q(el, '[data-rc=pause-rest]'))
    const sel = open === 'stop' ? '[data-rc=confirm-stop]' : '[data-rc=pause-ask]'
    await poll(ctx)                                             // the same hold: the question stays
    assert.ok(q(el, sel), `${open} stays on the same hold`)
    ctx.set(held()); await poll(ctx)                            // paused elsewhere
    none(q(el, sel), `${open} is withdrawn`)
    assert.match(q(el, '.rc-msg[data-tone=warn]').textContent, /pause state changed.*Nothing was done/)
    assert.deepEqual(writes(ctx), [])
  }
})

test('lock: busy. While a Pause is being sent every Pause control is locked and a second press sends nothing', async () => {
  const gate = deferred()
  const ctx = controlCtx(ACTIVE(), { '/control/intent': async (b) => { await gate.promise; return { ok: true, intent: 'c'.repeat(32), action: b.action } } })
  const { el } = await mount(ctx)
  await click(q(el, '[data-rc=pause]'))
  const one = q(el, '[data-rc=pause-hours][data-hours="1"]')
  await click(one)
  assert.equal(posts(ctx, '/control/intent').length, 1)
  assert.equal(q(el, '[data-rc=pause]').disabled, true)
  for (const b of el.querySelectorAll('[data-rc=now-pick]')) assert.equal(b.disabled, true)
  await click(q(el, '[data-rc=pause]'))
  assert.equal(posts(ctx, '/control/intent').length, 1)
  await act(async () => { gate.resolve() }); await flush()
  assert.deepEqual(posts(ctx, '/control').map((c) => c.body.hours), [1])
})

test('a retained hold does not hide a stop that cancelled pending questions', async () => {
  const ctx = controlCtx(ACTIVE(), { '/control': { ok: true, outcome: 'hold_kept', stop: true } })
  const { el } = await mount(ctx)
  await click(q(el, '[data-rc=pause]'))
  await click(q(el, '[data-rc=pause-rest]'))
  await click(q(el, '[data-rc=confirm-yes]'))
  assert.equal(q(el, '.rc-msg[data-tone=warn]').textContent, 'Ruby kept the existing hold and cancelled pending questions.')
})

test('refusals: an operator hold and a failed request are said in plain words; nothing else is sent', async () => {
  let ctx = controlCtx(ACTIVE(), { '/control': { ok: true, outcome: 'hold_kept' } })
  let m = await mount(ctx)
  await click(q(m.el, '[data-rc=pause]'))
  await click(q(m.el, '[data-rc=pause-hours][data-hours="1"]'))
  assert.equal(q(m.el, '.rc-msg[data-tone=warn]').textContent, 'Ruby kept the existing hold.')

  document.body.innerHTML = ''
  ctx = controlCtx(held(), { '/control': { ok: true, outcome: 'refused' } })
  m = await mount(ctx)
  await click(q(m.el, '[data-rc=resume]'))
  assert.equal(q(m.el, '.rc-msg[data-tone=warn]').textContent, 'The operator has Ruby on hold. Only the operator can lift it, on the Mac.')

  document.body.innerHTML = ''
  ctx = controlCtx(ACTIVE(), { '/control': restError(409, { ok: false, code: 'unsupported_topology' }) })
  m = await mount(ctx)
  await click(q(m.el, '[data-rc=pause]'))
  await click(q(m.el, '[data-rc=pause-hours][data-hours="4"]'))
  assert.match(q(m.el, '.rc-msg[data-tone=bad]').textContent, /^Not done\. This review was made by a different dashboard process/)
  assert.equal(q(m.el, '.rc-msg[data-tone=bad]').dataset.code, 'unsupported_topology')
  assert.equal(q(m.el, '.rc-msg[data-tone=bad] details[data-rc=refused-code]').open, false, 'the code is in a closed disclosure')
  assert.ok(!q(m.el, '.rc-msg[data-tone=bad]').firstChild.textContent.includes('unsupported_topology'))
  assert.equal(posts(ctx, '/control').length, 1)

  // an answer this page does not know is never printed as a bare code
  document.body.innerHTML = ''
  ctx = controlCtx(ACTIVE(), { '/control': { ok: true, outcome: 'hold_queued' } })
  m = await mount(ctx)
  await click(q(m.el, '[data-rc=pause]'))
  await click(q(m.el, '[data-rc=pause-hours][data-hours="1"]'))
  assert.equal(q(m.el, '[data-rc=hero-msg]').firstChild.textContent, 'Ruby answered in a way this page does not know. The line above shows what Ruby is doing now.')
  assert.equal(q(m.el, '[data-rc=hero-msg]').dataset.code, 'hold_queued')
  assert.equal(q(m.el, '[data-rc=hero-msg] details[data-rc=refused-code]').open, false)
})

// ---------------------------------------------------------------- repair wave: focus and Escape (drive 5, review 11, probe F4)
const focused = () => (document.activeElement === document.body ? 'the page body' : document.activeElement)
async function esc() { await act(async () => { document.activeElement.dispatchEvent(new window.KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true })) }); await flush() }

test('F4: closing "Stop for the rest of today?" with Never mind returns keyboard focus to Pause Ruby', async () => {
  const ctx = controlCtx(ACTIVE())
  const { el } = await mount(ctx)
  await click(q(el, '[data-rc=pause]'))
  assert.ok(focused() === q(el, '[data-rc=pause-ask]'), 'focus moved to the opened question')
  await click(q(el, '[data-rc=pause-rest]'))
  assert.ok(focused() === q(el, '[data-rc=confirm-stop]'), 'focus moved to the opened confirm')
  await click(q(el, '[data-rc=confirm-stop] [data-rc=confirm-no]'))
  assert.ok(focused() === q(el, '[data-rc=pause]'), 'focus is in the wrong place')
  await click(q(el, '[data-rc=pause]'))
  await click(q(el, '[data-rc=pause-cancel]'))
  assert.ok(focused() === q(el, '[data-rc=pause]'), 'the same from the Pause chooser\u2019s own Never mind')
  assert.deepEqual(writes(ctx), [])
})

test('Escape closes the Pause chooser and the Rest-of-today confirm like Never mind: nothing is sent, focus returns to Pause Ruby', async () => {
  const ctx = controlCtx(ACTIVE())
  const { el } = await mount(ctx)
  await click(q(el, '[data-rc=pause]'))
  await esc()
  none(q(el, '[data-rc=pause-ask]'))
  assert.ok(focused() === q(el, '[data-rc=pause]'), 'focus is in the wrong place')
  await click(q(el, '[data-rc=pause]'))
  await click(q(el, '[data-rc=pause-rest]'))
  q(el, '[data-rc=confirm-stop] [data-rc=confirm-yes]').focus()
  await esc()
  none(q(el, '[data-rc=confirm-stop]'))
  none(q(el, '[data-rc=pause-ask]'))
  assert.ok(focused() === q(el, '[data-rc=pause]'), 'focus is in the wrong place')
  assert.deepEqual(writes(ctx), [], 'Escape never confirms')
})

test('the right-now length chooser: Escape and Never mind close it and focus returns to the choice that opened it; choosing a length moves focus to what was chosen', async () => {
  const ctx = makeCtx({ '/state': state4(ACTIVE()), '/preview': (b) => ({ ok: true, intent: 'i'.repeat(32), expires_in_s: 120, digest: PV.digest, normalized: PV.normalized, effects: PV.effects, base_revision: b.base_revision }) })
  const { el } = await mount(ctx)
  const pick = (l) => q(el, `[data-rc=now-pick][data-level=${l}]`)
  pick('max').focus()
  await click(pick('max'))
  q(el, '[data-rc=now-lengths] [data-minutes="60"]').focus()
  await esc()
  none(q(el, '[data-rc=now-lengths]'))
  assert.ok(focused() === pick('max'), 'focus is in the wrong place')
  await click(pick('quiet'))
  const never = [...q(el, '[data-rc=now-lengths]').querySelectorAll('button')].find((b) => b.textContent === 'Never mind')
  never.focus()
  await click(never)
  assert.ok(focused() === pick('quiet'), 'focus is in the wrong place')
  await click(pick('quiet'))
  const two = q(el, '[data-rc=now-lengths] [data-minutes="120"]')
  two.focus()
  await click(two)
  assert.ok(focused() === q(el, '[data-rc=now-chosen]'), 'the line that says what was chosen')
  const cancel = [...q(el, '[data-rc=now-chosen]').querySelectorAll('button')].find((b) => b.textContent === 'Cancel')
  cancel.focus()
  await click(cancel)
  assert.ok(focused() === pick('quiet'), 'after Cancel: back on the choices')
  assert.deepEqual(writes(ctx), [])
})

test('after a pause length is chosen the chooser is gone and focus is on Resume now; after Resume, on Pause Ruby', async () => {
  const ctx = controlCtx(ACTIVE())
  const { el } = await mount(ctx)
  await click(q(el, '[data-rc=pause]'))
  const two = q(el, '[data-rc=pause-hours][data-hours="2"]')
  two.focus()
  ctx.set(held())
  await click(two)
  assert.ok(focused() === q(el, '[data-rc=resume]'), 'focus is in the wrong place')
  ctx.set(ACTIVE())
  await click(q(el, '[data-rc=resume]'))
  assert.ok(focused() === q(el, '[data-rc=pause]'), 'focus is in the wrong place')
})

// ---------------------------------------------------------------- repair wave: a brand-new profile (drive 8)
// The status the real backend answered for a profile with no store and no saved settings (evidence/drive/runs/fresh).
const FRESH = () => {
  const s = fx4('status-v3')
  s.settings = null; s.settings_state = 'absent'; s.settings_code = null; s.revision = 0; s.loaded = false; s.effective = null
  delete s.v4
  s.hold = { held: false }
  s.acceptance = { ok: false, code: 'no_store' }
  s.counters = { ...s.counters, counted_today: 0, day_cap: 12 }
  s.next_check = '2026-12-07T10:30:00-05:00'
  s.v4_upgrade_refused = null
  s.v4_upgrade = { schema: 'ruby-controls/v4', profile: 'ruby', override: null, intensity: { custom: null, default: 'current', schedule: [] },
    hours: { busy_suppression: false, evening_from: '19:00', quiet_extra: [], timezone: 'America/New_York', days: Object.fromEntries(['mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun'].map((d) => [d, { start: '08:00', end: '22:30' }])) },
    follow_through: { dismissed_stay_dismissed: false, no_reply_followup: true, one_thing: false, starting_help: false, tone: 'default', transition_reminders: true } }
  return s
}
const FRESH_SAVED = () => {
  const s = FRESH()
  s.settings = { ...clone(s.v4_upgrade), follow_through: { ...s.v4_upgrade.follow_through, timings: { one_thing_window_min: 180, reminder_after_min: 60 } }, revision: 1 }
  s.settings_state = 'ok'; s.revision = 1; s.v4_upgrade = null
  s.v4 = { ...ACTIVE().v4, level: 'current', source: 'default', max_on: false, until: '2026-12-07T22:30:00-05:00', today: { start: '2026-12-07T08:00:00-05:00', end: '2026-12-07T22:30:00-05:00' } }
  return s
}

test('a brand-new profile is not told its settings are old: plain starting-settings words, and nothing is asked or saved without a press', async () => {
  const went = []
  const ctx = makeCtx({ '/state': state4(FRESH()), '/preview': (b) => ({ ok: true, intent: 'i'.repeat(32), expires_in_s: 120, digest: PV.digest, normalized: PV.normalized, effects: PV.effects, base_revision: b.base_revision }), '/commit': { ok: true, revision: 1 } })
  const { el } = await mount(ctx, { go: (place) => went.push(place) })
  assert.equal(q(el, '[data-rc=hero-title]').textContent, 'Ruby is using its starting settings')
  assert.equal(q(el, '[data-rc=hero-sub]').textContent, 'Pick how closely Ruby should keep up with you, then Save.')
  assert.deepEqual(texts(el, '[data-rc=hero-facts] li'), ['0 of up to 12 texts sent today', 'Next check-in around 10:30 am'])
  assert.doesNotMatch(el.textContent, /older format|new format|new layout|Installed|not reported/)
  const b = q(el, '[data-rc=savebar]')
  assert.equal(b.dataset.state, 'upgrade')
  assert.equal(b.getAttribute('aria-label'), 'Starting settings')
  assert.equal(q(b, '.rc-save-title').textContent, 'Nothing is chosen yet')
  await click(q(el, '[data-rc=go-level]'))
  assert.deepEqual(went, ['schedule'])
  assert.deepEqual(writes(ctx), [], 'opening the page asks Ruby nothing')
  assert.equal(ctx.timers.filter((t) => t.on).length, 0)
  // the explicit press that state needed before is still there, and still only checks
  await click(q(el, '[data-rc=savebar-check]'))
  assert.deepEqual(posts(ctx, '/preview').map((c) => c.body.settings.intensity.default), ['current'])
  assert.equal(posts(ctx, '/commit').length, 0)
  assert.deepEqual(texts(el, '[data-rc=savebar-changes] li'), ['Keep Ruby\u2019s starting settings'])
  await click(q(el, '[data-rc=savebar-save]'))
  assert.equal(posts(ctx, '/commit').length, 1)
})

test('a brand-new profile on Schedule: no level is marked, the note says starting settings, and picking a level is an ordinary change', async () => {
  const ctx = makeCtx({ '/state': state4(FRESH()), '/preview': (b) => ({ ok: true, intent: 'i'.repeat(32), expires_in_s: 120, digest: PV.digest, normalized: PV.normalized, effects: PV.effects, base_revision: b.base_revision }) })
  const { el } = await mount(ctx, { place: 'schedule' })
  none(q(el, '[data-rc=opts-levels] [role=radio][aria-checked=true]'))
  assert.equal(q(el, '[data-rc=level-note]').textContent, 'Starting settings. Ruby is using the settings it started with. Pick a level to change that.')
  assert.doesNotMatch(el.textContent, /older format|new format|new layout|Installed/)
  await click(q(el, '[data-rc=opts-levels] [role=radio][data-value=balanced]'))
  assert.deepEqual(texts(el, '[data-rc=savebar-changes] li'), ['Everyday level: Starting settings \u2192 Balanced'])
  await ruby(ctx)
  assert.equal(posts(ctx, '/preview')[0].body.settings.intensity.default, 'balanced')
})

test('once the starting settings are saved the hero says Ruby is on, using its starting settings (never "Installed")', async () => {
  const { el } = await mount(makeCtx({ '/state': state4(FRESH_SAVED()) }))
  assert.equal(hero(el).dataset.state, 'on')
  assert.equal(q(el, '[data-rc=hero-title]').textContent, 'Ruby is on, using its starting settings')
  assert.equal(q(el, '[data-rc=hero-sub]').textContent, 'Starting settings until 10:30 pm, then quiet for the night.')
  assert.doesNotMatch(el.textContent, /Installed/)
  none(q(el, '[data-rc=savebar]'), 'nothing to save, nothing offered')
})

test('settings Ruby really keeps in the older format still get the older-format words and the Check with Ruby press', async () => {
  const { el } = await mount(makeCtx({ '/state': state4(fx4('status-v3-dnd')) }))
  assert.match(q(el, '[data-rc=savebar]').textContent, /Your settings are still in the older format/)
  assert.equal(q(el, '[data-rc=savebar-check]').textContent, 'Check with Ruby')
  none(q(el, '[data-rc=go-level]'))
})

// ---------------------------------------------------------------- repair wave: codes and file names out of sight; one fold style (review 10, drive 12)
test('Setup: the two collapsed cards are details.rc-card.rc-fold with the h2 inside the summary, closed', async () => {
  const { el } = await mount(makeCtx({ '/state': state4(ACTIVE()) }), { place: 'setup' })
  const folds = [...el.querySelectorAll('[data-rc=settings] details.rc-card.rc-fold')]
  assert.deepEqual(folds.map((d) => [d.getAttribute('aria-label'), d.open, d.firstElementChild.tagName, d.firstElementChild.firstElementChild.tagName, q(d, 'summary > h2').textContent]),
    [['Limits that never change', false, 'SUMMARY', 'H2', 'Limits that never change'], ['Permissions', false, 'SUMMARY', 'H2', 'Permissions and sources (read-only)']])
  assert.equal(el.querySelectorAll('section.rc-fold, .rc-fold details').length, 0, 'one disclosure, not a details inside a section')
  assert.match(folds[0].textContent, /At most 18 texts a weekday/)
  assert.match(folds[1].textContent, /They never change what Ruby may read or do/)
})

test('an upgrade Ruby refused: plain words on the page, the reason code and the installer step only inside a closed Technical details', async () => {
  const st = { ...fx4('status-v3'), v4_upgrade: null, v4_upgrade_refused: 'dnd_timezone_differs' }
  const { el } = await mount(makeCtx({ '/state': state4(st) }))
  const box = q(el, '[data-upgrade-refused]')
  assert.equal(box.dataset.upgradeRefused, 'dnd_timezone_differs')
  assert.equal(box.firstChild.textContent, 'Ruby cannot bring your current settings into this page, so nothing can be saved here. What you see is only an approximation. The person who set Ruby up can move the settings on the Mac.')
  const det = q(box, 'details')
  assert.equal(det.open, false)
  assert.equal(q(det, 'summary').textContent, 'Technical details')
  assert.match(det.textContent, /dnd_timezone_differs/)
  assert.match(det.textContent, /apply_v4\.py --migrate-only/)
})

test('pauseChoices: up to three sensible hour counts inside the range Ruby allows', () => {
  assert.deepEqual(mod.pauseChoices([1, 24]), [1, 2, 4])
  assert.deepEqual(mod.pauseChoices([1, 1]), [1])
  assert.deepEqual(mod.pauseChoices([1, 3]), [1, 2])
  assert.deepEqual(mod.pauseChoices([3, 24]), [4, 8, 12])
  assert.deepEqual(mod.pauseChoices([5, 7]), [5, 7])
  assert.deepEqual(mod.pauseChoices(undefined), [1], 'an older Ruby without pause_hours: one hour, as before')
  assert.deepEqual(mod.pauseChoices([4, 2]), [1])
})

// ---------------------------------------------------------------- Need something different right now?

test('Right now: two choices, then a length; picking a length edits the shared draft and shows in the Save bar', async () => {
  const ctx = makeCtx({ '/state': state4(ACTIVE()), '/preview': (b) => ({ ok: true, intent: 'i'.repeat(32), digest: PV.digest, effects: PV.effects, base_revision: b.base_revision }) })
  const { el } = await mount(ctx)
  const card = q(el, '[data-rc=right-now]')
  assert.equal(q(card, 'h2').textContent, 'Need something different right now?')
  assert.deepEqual(texts(card, '[data-rc=now-pick] strong'), ['Give me space', 'Stay close'])
  assert.deepEqual([...card.querySelectorAll('[data-rc=now-pick]')].map((b) => [b.dataset.level, b.getAttribute('aria-pressed')]), [['quiet', 'false'], ['max', 'false']])
  none(q(card, '[data-rc=now-lengths]'))
  await click(q(card, '[data-rc=now-pick][data-level=quiet]'))
  assert.equal(q(card, '[data-rc=now-pick][data-level=quiet]').getAttribute('aria-pressed'), 'true')
  assert.deepEqual(texts(card, '[data-rc=now-lengths] button'), ['1 hour', '2 hours', '3 hours', '4 hours', 'The rest of today', 'Never mind'])
  none(q(el, '[data-rc=savebar]'), 'choosing a kind is not an edit yet')
  await click(q(card, '[data-rc=now-lengths] [data-minutes="60"]'))
  assert.match(q(card, '[data-rc=now-chosen]').textContent, /^Give me space for 1 hour\. It starts when you save\./)
  assert.deepEqual(texts(el, '[data-rc=savebar-changes] li'), ['Right now: Quiet for 1 hour'])
  assert.deepEqual(writes(ctx), [], 'nothing is sent by choosing')
  await ruby(ctx)
  const sent = posts(ctx, '/preview')[0].body
  assert.deepEqual(sent.settings.override, { level: 'quiet', set_at: '2026-12-07T15:05:00+00:00', expires_at: '2026-12-07T16:05:00+00:00' })
  assert.deepEqual(sent.settings.intensity, ACTIVE().settings.intensity)
  // Cancel takes the choice out of the draft again.
  await click([...q(card, '[data-rc=now-chosen]').querySelectorAll('button')].find((b) => b.textContent === 'Cancel'))
  none(q(el, '[data-rc=savebar]'))
})

test('Right now: "the rest of today" ends at the end of Ruby\u2019s hours; any other level stays possible', async () => {
  const ctx = makeCtx({ '/state': state4(ACTIVE()), '/preview': (b) => ({ ok: true, intent: 'i'.repeat(32), digest: PV.digest, effects: PV.effects, base_revision: b.base_revision }) })
  const { el } = await mount(ctx)
  await click(q(el, '[data-rc=now-pick][data-level=max]'))
  await click(q(el, '[data-rc=now-lengths] [data-minutes="end"]'))
  assert.deepEqual(texts(el, '[data-rc=savebar-changes] li'), ['Right now: Max for the rest of today\u2019s hours'])
  await ruby(ctx)
  assert.deepEqual(posts(ctx, '/preview')[0].body.settings.override, { level: 'max', set_at: '2026-12-07T15:05:00+00:00', expires_at: '2026-12-08T03:00:00+00:00' })
  await click(q(el, '[data-rc=savebar-undo]'))
  const other = q(el, '[data-rc=right-now] select[name="jn-level"]')
  assert.deepEqual([...other.options].map((o) => o.value), ['', 'quiet', 'balanced', 'active', 'close', 'max'])
  assert.ok(q(el, 'label[for="rc-jn-level"]'))
  await choose(el, 'jn-level', 'active')
  assert.match(q(el, '[data-rc=now-lengths]').textContent, /^Active for/)
  await click(q(el, '[data-rc=now-lengths] [data-minutes="180"]'))
  await ruby(ctx)
  const o = posts(ctx, '/preview')[1].body.settings.override
  assert.equal(o.level, 'active')
  assert.equal(Date.parse(o.expires_at) - Date.parse(o.set_at), 3 * 3600 * 1000)
})

test('Right now: a running level says until when, and End it now puts its end into the draft (saved through the bar)', async () => {
  atClock('2026-12-07T07:30:00-05:00')
  const st = fx4('status-v3-dnd')                              // Ruby's own upgrade carries a running Quiet until 15:00
  const ctx = makeCtx({ '/state': state4(st), '/preview': (b) => ({ ok: true, intent: 'i'.repeat(32), digest: PV.digest, effects: PV.effects, base_revision: b.base_revision }) })
  const { el } = await mount(ctx)
  const running = q(el, '[data-rc=now-running]')
  assert.match(running.textContent, /^Giving you space until 3 pm\./)
  assert.equal(q(el, '[data-rc=now-lengths]'), null)
  assert.equal(q(el, '[data-rc=right-now] [data-rc=now-lengths] [data-minutes="end"]'), null)
  await click([...running.querySelectorAll('button')].find((b) => b.textContent === 'End it now'))
  none(q(el, '[data-rc=now-running]'))
  assert.equal(q(el, '[data-rc=now-ending]').textContent, 'It ends when you save.')
  assert.ok(texts(el, '[data-rc=savebar-changes] li').includes('End the \u201cright now\u201d level that is running'))
  await ruby(ctx)
  assert.equal(posts(ctx, '/preview')[0].body.settings.override, null)
  // Ruby has not reported today's hours for this file, so "the rest of today" is not offered.
  await click(q(el, '[data-rc=now-pick][data-level=max]'))
  assert.deepEqual(texts(el, '[data-rc=now-lengths] button'), ['1 hour', '2 hours', '3 hours', '4 hours', 'Never mind'])
})

// ---------------------------------------------------------------- Today, For you, How it's going

test('Today: one bar from the SAVED settings, 6 am to midnight, hatched when off, with a now marker and the day in words', async () => {
  const went = []
  const ctx = makeCtx({ '/state': state4(ACTIVE()) })
  const { el } = await mount(ctx, { go: (...a) => went.push(a) })
  const card = q(el, 'section[aria-label="Today"]')
  const week = q(card, '[data-rc=week]')
  assert.deepEqual(texts(week, '.rc-wk-label'), ['Mon'])        // 7 Dec 2026 in Ruby's zone
  const barEl = q(week, '.rc-wk-bar')
  assert.equal(barEl.getAttribute('role'), 'img')
  assert.equal(barEl.getAttribute('aria-label'), 'Mon: 8 am\u201310 pm: Max')
  const segs = [...barEl.querySelectorAll('.rc-wk-seg')]
  assert.deepEqual(segs.map((s) => [s.dataset.level, s.getAttribute('title'), s.textContent]),
    [['off', '6\u20138 am: Off', 'Off'], ['max', '8 am\u201310 pm: Max', 'Max'], ['off', '10 pm\u2013midnight: Off', 'Off']])
  assert.deepEqual(segs.map((s) => Math.round(parseFloat(s.style.flexBasis) * 100) / 100), [11.11, 77.78, 11.11])
  assert.equal(Math.round(parseFloat(q(week, '[data-rc=week-now]').style.left) * 100) / 100, 22.69)   // 10:05 am
  assert.deepEqual(texts(week, '.rc-wk-ticks span'), ['6 am', '9 am', 'noon', '3 pm', '6 pm', '9 pm', 'midnight'])
  none(q(card, '.rc-legend'))
  await click(q(card, '[data-rc=go-schedule]'))
  assert.deepEqual(went, [['schedule']])
  // An unsaved "right now" edit does not move today's row: it is the saved schedule.
  await click(q(el, '[data-rc=now-pick][data-level=quiet]'))
  await click(q(el, '[data-rc=now-lengths] [data-minutes="60"]'))
  assert.equal(q(el, 'section[aria-label="Today"] .rc-wk-bar').getAttribute('aria-label'), 'Mon: 8 am\u201310 pm: Max')
})

test('Today: no Change schedule link without go, and no card for a file Ruby could not convert', async () => {
  let m = await mount(makeCtx({ '/state': state4(ACTIVE()) }))
  assert.ok(q(m.el, 'section[aria-label="Today"]'))
  none(q(m.el, '[data-rc=go-schedule]'))
  document.body.innerHTML = ''
  m = await mount(makeCtx({ '/state': state4({ ...fx4('status-v3'), v4_upgrade: null, v4_upgrade_refused: 'dnd_timezone_differs' }) }))
  none(q(m.el, 'section[aria-label="Today"]'), 'an approximation is not drawn as today\u2019s plan')
})

test('weekSegments: runs of the same level on the half hour; an Off time and closed hours are both off', () => {
  const hours = { days: { mon: { start: '07:30', end: '21:30' }, tue: 'off' } }
  const intensity = { default: 'balanced', schedule: [{ days: ['mon'], start: '09:00', end: '17:00', level: 'max' }, { days: ['mon'], start: '12:00', end: '13:00', level: 'off' }] }
  for (const d of ['wed', 'thu', 'fri', 'sat', 'sun']) hours.days[d] = 'off'
  assert.deepEqual(mod.weekSegments(hours, intensity, 'mon').map((s) => [mod.hhmm(s.s), mod.hhmm(s.e), s.level]),
    [['06:00', '07:30', 'off'], ['07:30', '09:00', 'balanced'], ['09:00', '12:00', 'max'], ['12:00', '13:00', 'off'], ['13:00', '17:00', 'max'], ['17:00', '21:30', 'balanced'], ['21:30', '24:00', 'off']])
  assert.deepEqual(mod.weekSegments(hours, intensity, 'tue'), [{ s: 360, e: 1440, level: 'off' }])
  assert.equal(mod.weekSegments(hours, intensity, 'mon', 0)[0].s, 0)
})

test('For you: the forYou prop contract (tag, tone, text, action); the card is hidden when the list is empty', async () => {
  let m = await mount(makeCtx({ '/state': state4(ACTIVE()) }))
  none(q(m.el, '[data-rc=for-you]'), 'no list, no card')
  document.body.innerHTML = ''
  const pressed = []
  const forYou = [
    { key: 'packet', tone: null, tag: 'Ready', text: 'A meeting packet is ready to read.', actionLabel: 'Open', onAction: () => pressed.push('packet') },
    { key: 'health', tone: 'warn', tag: 'Check', text: 'Ruby could not read your inbox.', actionLabel: 'Details', onAction: () => pressed.push('health') },
    { key: 'ok', tone: 'ok', tag: 'All good', text: 'Everything is connected and working.' }]
  m = await mount(makeCtx({ '/state': state4(ACTIVE()) }), { forYou })
  const card = q(m.el, '[data-rc=for-you]')
  assert.equal(card.tagName, 'SECTION')
  assert.equal(card.getAttribute('aria-label'), 'For you')
  assert.equal(q(card, 'h2').textContent, 'For you')
  const rows = [...card.querySelectorAll('li')]
  assert.deepEqual(rows.map((li) => li.dataset.key), ['packet', 'health', 'ok'])
  assert.deepEqual(rows.map((li) => [q(li, '[data-rc=pill]').textContent, q(li, '[data-rc=pill]').dataset.tone || null, q(li, '.rc-foryou-text').textContent]),
    [['Ready', null, 'A meeting packet is ready to read.'], ['Check', 'warn', 'Ruby could not read your inbox.'], ['All good', 'ok', 'Everything is connected and working.']])
  assert.deepEqual(rows.map((li) => (q(li, 'button') ? q(li, 'button').textContent : null)), ['Open', 'Details', null])
  await click(q(rows[1], 'button'))
  await click(q(rows[0], 'button'))
  assert.deepEqual(pressed, ['health', 'packet'])
})

test('Home order: hero, Feedback, Right now, Today, then For you beside How it\u2019s going; nothing of Schedule, Style or Setup', async () => {
  const forYou = [{ key: 'ok', tone: 'ok', tag: 'All good', text: 'Everything is connected and working.' }]
  const { el } = await mount(makeCtx({ '/state': state4(fx4('status-v4-acceptance')) }), { forYou })
  assert.deepEqual([...el.querySelectorAll('[data-rc=settings] section[aria-label]')].map((s) => s.getAttribute('aria-label')),
    ['Ruby right now', 'Feedback', 'Right now', 'Today', 'For you', 'How it\u2019s going'])
  const grid = q(el, '[data-rc=for-you]').parentNode
  assert.ok(grid.classList.contains('rc-grid'))
  assert.equal(q(grid, 'section[aria-label="How it\u2019s going"]').parentNode, grid)
  for (const s of el.querySelectorAll('[data-rc=settings] section[aria-label]')) assert.ok(s.classList.contains('rc-card'), s.getAttribute('aria-label'))
  assert.equal(q(el, 'section[aria-label="How it\u2019s going"] [data-acceptance=summary]').textContent, 'Last 7 days: 5 nudges, 2 useful, 1 acted on, 2 no response')
  assert.match(q(el, 'section[aria-label="How it\u2019s going"]').textContent, /From your replies and what you did afterwards\./)
})
