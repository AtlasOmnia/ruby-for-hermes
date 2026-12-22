// Ruby Controls 0.4.2 (Ruby R6) in jsdom with the host Desktop's own React, plugin.js unmodified.
// (1) Next to the slider: what is in force right now, from Ruby's own status (v4 view + R6 ``limits``); the slider
//     is labelled as the level OUTSIDE the schedule. (2) Unsaved changes: a visible hint near the bottom bar and a
//     beforeunload guard while dirty (not inside Electron, where it would silently block closing the window).
// Fixtures in tests/ui/fixtures/r6 are REAL outputs of the Ruby R6 candidate entry (scripts/make_ui_fixtures_r6.sh).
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
const nav = await import('./nav.mjs')

const read = (u) => JSON.parse(readFileSync(u, 'utf8'))
const fx6 = (n) => read(new URL(`./fixtures/r6/${n}.json`, import.meta.url))
const fx4 = (n) => read(new URL(`./fixtures/v4/${n}.json`, import.meta.url))
const DESC = fx6('describe')
const SCOPE = { state: 'ruby', profile: 'ruby', target: 'ruby' }
const state = (status) => ({ ok: true, plugin: 'ruby-controls', version: '0.4.2', contract: 'ruby-controls/v4',
  contract_sha256: DESC.contract_sha256, scope: SCOPE, describe: DESC, status })
const realNow = Date.now
const atClock = (iso) => { const ms = Date.parse(iso); Date.now = () => ms }

function makeCtx(script = {}) {
  const calls = []
  const ctx = {
    source: 'plugin:ruby-controls', calls, timers: [], register: () => () => {}, registerMany: () => () => {}, onDispose: () => {},
    setInterval: (f) => { ctx.poll = f; return () => {} },
    // The host timer, captured: the Save bar's check runs when a test calls ruby(ctx).
    setTimeout: (f, ms) => { const t = { f, ms, on: true }; ctx.timers.push(t); return () => { t.on = false } },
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
// The whole shell (ControlsRoot), then the place under test. The level card with the in-force line is on Schedule.
async function mount(ctx, place = 'schedule') {
  const el = document.createElement('div')
  document.body.appendChild(el)
  const root = createRoot(el)
  await act(async () => { root.render(React.createElement(mod.ControlsRoot, { ctx })) })
  await act(async () => { await new Promise((r) => setTimeout(r, 0)) })
  await act(async () => { await new Promise((r) => setTimeout(r, 0)) })
  await nav.openPlace(el, place)
  return { el, root }
}
const q = (el, s) => el.querySelector(s)
const byText = (el, t) => [...el.querySelectorAll('button')].find((b) => b.textContent.trim() === t)
async function click(n) { await act(async () => { n.dispatchEvent(new window.MouseEvent('click', { bubbles: true })) }) }
async function flush() { await act(async () => { await new Promise((r) => setTimeout(r, 0)) }) }
// The Save bar's debounce elapses: run its one live timer, so Ruby is asked to check the draft.
async function ruby(ctx) {
  const due = ctx.timers.filter((t) => t.on && t.ms === mod.SAVE_CHECK_MS)
  assert.equal(due.length, 1, 'exactly one check timer is live')
  due[0].on = false
  await act(async () => { due[0].f() })
  await flush()
}
const save = (el) => q(el, '[data-rc=savebar-save]')
const level = (el, l) => click(q(el, `[data-rc=opts-levels] [role=radio][data-value="${l}"]`))
const checkedLevel = (el) => q(el, '[data-rc=opts-levels] [role=radio][aria-checked=true]').dataset.value
function leave() {
  const ev = new window.Event('beforeunload', { cancelable: true })
  window.dispatchEvent(ev)
  return ev.defaultPrevented
}

test('fixtures are real Ruby R6 output with the limits block', () => {
  assert.match(readFileSync(new URL('./fixtures/r6/SOURCE.txt', import.meta.url), 'utf8'), /R6 status limits/)
  const s = fx6('status-max-weekday')
  // cap = the tick nudges' share, day_cap = the Controls day cap, reserve = kept for the plan
  assert.deepEqual([s.limits.source, s.limits.level, s.limits.cap, s.limits.day_cap, s.limits.reserve, s.limits.urgent, s.limits.hour_cap, s.limits.spacing_min], ['controls', 'max', 12, 16, 1, 3, 4, 20])
})

test('in force right now: Max from the schedule until 10 pm with Ruby\u2019s numbers; the level card says Outside your schedule', async () => {
  atClock('2026-12-07T10:05:00-05:00')
  const { el, root } = await mount(makeCtx({ '/state': state(fx6('status-max-weekday')) }))
  try {
    const t = q(el, '[data-in-force]').textContent
    assert.equal(t, 'Right now: Max (from your schedule, until 10 pm) \u00b7 up to 16 texts today (nudges up to 12, 1 kept for your plan and check-ins, 3 for urgent items), 4 an hour, at least 20 min apart')
    assert.equal(checkedLevel(el), 'close')                             // the everyday level still shows Close ...
    assert.match(q(el, '[data-slider-label]').textContent, /^Outside your schedule/)   // ... and says where it applies
    const card = q(el, '[data-rc=levels]')
    assert.ok(card.contains(q(el, '[data-slider-label]')) && card.contains(q(el, '[data-in-force]')))   // both in the level card
    assert.equal(q(el, '[data-in-force]').closest('details').querySelector('summary').textContent, 'Show the exact numbers')
  } finally { await act(async () => root.unmount()); Date.now = realNow }
})

test('in force: weekend Max says up to 8 on a weekend day; evening still the day cap (no evening sub-cap)', async () => {
  atClock('2026-12-12T11:00:00-05:00')
  let m = await mount(makeCtx({ '/state': state(fx6('status-max-weekend')) }))
  try {
    assert.match(q(m.el, '[data-in-force]').textContent, /Max \(from your schedule, until 10 pm\) \u00b7 up to 8 texts on a weekend day \(nudges up to 6, 1 kept for your plan and check-ins, 1 for urgent items\), 4 an hour/)
  } finally { await act(async () => m.root.unmount()) }
  atClock('2026-12-07T20:30:00-05:00')
  m = await mount(makeCtx({ '/state': state(fx6('status-max-evening')) }))
  try {
    assert.match(q(m.el, '[data-in-force]').textContent, /up to 16 texts today/)
  } finally { await act(async () => m.root.unmount()); Date.now = realNow }
})

test('in force: everyday Close, the starting-settings level (ramp words), and a pause', async () => {
  atClock('2026-12-07T10:30:00-05:00')
  let m = await mount(makeCtx({ '/state': state(fx6('status-close')) }))
  try {
    // at Close the 30 min spaces the tick's nudges, not every text: "usually"
    assert.equal(q(m.el, '[data-in-force]').textContent, 'Right now: Close (your everyday level) \u00b7 up to 12 texts today (nudges up to 9, 3 kept for your plan and check-ins), 3 an hour, nudges usually at least 30 min apart')
    assert.equal(q(m.el, '[data-slider-label]').textContent, 'All day (no schedule set)')
  } finally { await act(async () => m.root.unmount()) }
  m = await mount(makeCtx({ '/state': state(fx6('status-installed')) }))
  try {
    assert.match(q(m.el, '[data-in-force]').textContent, /^Right now: Starting settings \(your everyday level\) \u00b7 installed limits: up to 10 texts in this part of the day, nudges usually at least 30 min apart$/)
  } finally { await act(async () => m.root.unmount()) }
  m = await mount(makeCtx({ '/state': state(fx6('status-max-paused')) }))
  try {
    assert.match(q(m.el, '[data-in-force]').textContent, /^Right now: on hold/)
  } finally { await act(async () => m.root.unmount()); Date.now = realNow }
})

test('an older Ruby (no limits block) still gets the in-force line, without numbers', async () => {
  atClock('2026-12-07T10:05:00-05:00')
  const st = fx4('status-v4-active')
  assert.equal(st.limits, undefined)
  const { el, root } = await mount(makeCtx({ '/state': state(st) }))
  try {
    assert.equal(q(el, '[data-in-force]').textContent, 'Right now: Max (from your schedule, until 10 pm)')
  } finally { await act(async () => root.unmount()); Date.now = realNow }
})

test('unsaved changes: Not saved yet in the Save bar and a beforeunload guard only while dirty', async () => {
  atClock('2026-12-07T10:05:00-05:00')
  const st = fx6('status-max-weekday')
  const pv = { ok: true, intent: 'i1', digest: 'd'.repeat(64), base_revision: st.revision,
    effects: { permissions_change: false, week: { mon: ['8 am\u201310 pm: Max'] }, hard_ceiling: DESC.hard_ceiling } }
  const ctx = makeCtx({ '/state': state(st), '/preview': pv, '/commit': { ok: true, revision: st.revision + 1 } })
  const { el, root } = await mount(ctx)
  try {
    assert.equal(q(el, '[data-unsaved]'), null)
    assert.equal(leave(), false)                                   // clean: leaving is not held up
    await level(el, 'active')                                      // Close -> Active
    assert.equal(q(el, '[data-unsaved]').textContent, mod.UNSAVED_TEXT)
    assert.equal(mod.UNSAVED_TEXT, 'Not saved yet')
    const bar = q(el, '[data-rc=savebar]')
    assert.ok(bar.contains(q(el, '[data-unsaved]')) && bar.contains(save(el)) && bar.contains(q(el, '[data-rc=savebar-undo]')))   // in the bar, by Undo changes / Save
    assert.equal(leave(), true)                                    // dirty: the browser asks before leaving
    await ruby(ctx)
    assert.equal(q(el, '[data-unsaved]').textContent, mod.UNSAVED_TEXT)   // checked by Ruby is still not saved
    assert.equal(leave(), true)
    assert.ok(!ctx.calls.some((c) => c.path === '/commit'))
    await click(save(el)); await flush()
    assert.equal(q(el, '[data-unsaved]'), null)                    // saved: hint and guard gone
    assert.equal(leave(), false)
    assert.ok(ctx.calls.some((c) => c.path === '/commit'))
  } finally { await act(async () => root.unmount()); Date.now = realNow }
})

test('Undo changes clears the hint and the guard; unmount removes the guard', async () => {
  atClock('2026-12-07T10:05:00-05:00')
  const { el, root } = await mount(makeCtx({ '/state': state(fx6('status-max-weekday')) }))
  await level(el, 'max')
  assert.ok(q(el, '[data-unsaved]') && leave() === true)
  await click(q(el, '[data-rc=savebar-undo]'))
  assert.equal(q(el, '[data-unsaved]'), null)
  assert.equal(checkedLevel(el), 'close')
  assert.equal(leave(), false)
  await level(el, 'balanced')
  assert.equal(leave(), true)
  await act(async () => root.unmount())
  assert.equal(leave(), false)
  Date.now = realNow
})

test('inside the Electron desktop app the guard is not registered (it would silently block closing the window)', () => {
  const orig = Object.getOwnPropertyDescriptor(globalThis, 'navigator')
  try {
    Object.defineProperty(globalThis, 'navigator', { value: { userAgent: 'Mozilla/5.0 Chrome/140 Electron/44.10.2' }, configurable: true })
    assert.equal(mod.beforeUnloadAllowed(), false)
    Object.defineProperty(globalThis, 'navigator', { value: { userAgent: 'Mozilla/5.0 Safari/605.1.15' }, configurable: true })
    assert.equal(mod.beforeUnloadAllowed(), true)
  } finally { Object.defineProperty(globalThis, 'navigator', orig) }
})

test('inForceText is pure and uses only Ruby\u2019s words and numbers', () => {
  assert.equal(mod.inForceText({}, 'America/New_York'), null)
  const st = fx6('status-max-weekday')
  const t = mod.inForceText(st, 'America/New_York', Date.parse('2026-12-07T10:05:00-05:00'))
  for (const n of [st.limits.cap, st.limits.hour_cap, st.limits.spacing_min]) assert.ok(t.includes(String(n)))
  assert.equal(mod.sliderLabel({ schedule: [] }), 'All day (no schedule set)')
  assert.equal(mod.sliderLabel({ schedule: [{}] }), 'Outside your schedule')
})

test('r2: the gap is stated as a hard limit only where Ruby enforces it for every unprompted text', () => {
  const lim = (level, gap) => ({ source: 'controls', level, cap: 4, hour_cap: 1, spacing_min: gap, weekend: false })
  assert.equal(mod.gapText(lim('max', 20)), 'at least 20 min apart')               // Max: every unprompted text
  assert.equal(mod.gapText(lim('quiet', 120)), 'at least 120 min apart')           // above the installed 30 min
  assert.equal(mod.gapText(lim('balanced', 60)), 'at least 60 min apart')
  assert.equal(mod.gapText(lim('close', 30)), 'nudges usually at least 30 min apart')
  assert.equal(mod.gapText(lim('active', 30)), 'nudges usually at least 30 min apart')
})

test('r2: the reserve clause appears only when Ruby reports a reserve (an earlier R6 Ruby: none)', () => {
  const base = { source: 'controls', level: 'max', cap: 16, hour_cap: 4, spacing_min: 20, weekend: false }
  assert.equal(mod.reserveText(base), '')                                           // no day_cap / reserve fields
  assert.equal(mod.reserveText({ ...base, cap: 3, day_cap: 3, reserve: 0 }), '')    // a cap below 4 keeps none
  assert.equal(mod.reserveText({ ...base, cap: 12, day_cap: 16, reserve: 4 }), ' (nudges up to 12, 4 kept for your plan and check-ins)')   // Ruby 0.21.3 and older
  assert.equal(mod.reserveText({ ...base, cap: 12, day_cap: 16, reserve: 1, urgent: 3 }), ' (nudges up to 12, 1 kept for your plan and check-ins, 3 for urgent items)')
})
