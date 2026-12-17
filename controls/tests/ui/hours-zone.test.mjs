// W2 surfaces: the v4 hours time-zone input and the zone every time on the v4 page is shown in. jsdom with the host
// Desktop's own React, plugin.js unmodified. Base fixtures are the real Ruby v4 outputs in fixtures/v4; foreign-zone
// statuses are SYNTHETIC copies of them (Ruby's baseline validator refuses any zone other than America/New_York, so a
// real foreign-zone status cannot be produced yet). Named *.mjs, not *.test.mjs: run it explicitly with
//   node --import ./tests/ui/register.mjs --test tests/ui/hours-zone.mjs
// (scripts/run_ui_tests.sh is parent-owned; adding it to SUITES there is an integration step).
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
const fx4 = (n) => read(new URL(`./fixtures/v4/${n}.json`, import.meta.url))
const DESC4 = fx4('describe')
const SCOPE = { state: 'ruby', profile: 'ruby', target: 'ruby' }
const state4 = (status) => ({ ok: true, plugin: 'ruby-controls', version: '0.4.0', contract: 'ruby-controls/v4',
  contract_sha256: DESC4.contract_sha256, scope: SCOPE, describe: DESC4, status })
const realNow = Date.now
const atClock = (iso) => { const ms = Date.parse(iso); Date.now = () => ms }

// A synthetic status: the real v4 "before" status with its saved hours (and Ruby's reported zone) moved to *tz*.
function foreignStatus(tz, nextStart) {
  const s = fx4('status-v4-before')
  s.settings.hours.timezone = tz
  s.v4.timezone = tz
  s.v4.next_start = nextStart
  s.next_check = nextStart
  return s
}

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
// The whole shell (ControlsRoot), then the place under test. The hours card is on Schedule; the hero sentence is on Home.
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
async function choose(el, name, value) {
  await act(async () => {
    const s = q(el, `select[name="${name}"]`)
    s.value = value
    s.dispatchEvent(new window.Event('change', { bubbles: true }))
  })
}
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
const zoneLine = (el) => q(hoursCard(el), '[data-rc=hours-zone]')
const hoursCard = (el) => q(el, 'section[aria-label="When is Ruby on"]')
const okPreview = (pv, base) => () => ({ ok: true, intent: 'i'.repeat(32), digest: pv.digest, normalized: pv.normalized, effects: pv.effects, base_revision: base })

test('zone list: current IANA names (Kolkata, Kathmandu, UTC), no old ICU aliases, saved zone kept', () => {
  const z = mod.hoursZones('America/New_York')
  for (const name of ['America/New_York', 'Asia/Kolkata', 'Asia/Kathmandu', 'UTC', 'Australia/Lord_Howe', 'Europe/London']) {
    assert.ok(z.includes(name), name)
  }
  for (const old of ['Asia/Calcutta', 'Asia/Katmandu']) assert.ok(!z.includes(old), old)
  assert.deepEqual([...z].sort(), z)
  assert.equal(new Set(z).size, z.length)
  assert.ok(mod.hoursZones('Etc/GMT-14').includes('Etc/GMT-14'))   // a saved zone the list lacks stays selectable
})

test('label zone: what Ruby reports, else the saved v4 zone, else describe; unloadable names fall through', () => {
  const st = fx4('status-v4-before')
  assert.equal(mod.v4Zone(st, DESC4), 'America/New_York')
  assert.equal(mod.v4Zone({ ...st, v4: { ...st.v4, timezone: 'Asia/Kathmandu' } }, DESC4), 'Asia/Kathmandu')
  assert.equal(mod.v4Zone({ ...st, v4: { ...st.v4, timezone: 'Mars/Olympus' },
    settings: { ...st.settings, hours: { ...st.settings.hours, timezone: 'Asia/Kolkata' } } }, DESC4), 'Asia/Kolkata')
  assert.equal(mod.v4Zone({ ...st, v4: null, settings: null }, DESC4), DESC4.runtime_timezone)
  assert.equal(mod.zoneNote('America/New_York', 'America/New_York'), null)
  assert.equal(mod.zoneNote('Asia/Kathmandu', 'America/New_York'), 'Not saved yet: after you save, Ruby uses Kathmandu time for these hours (now New York time). Messages Ruby already has on its schedule keep New York time until the person who set Ruby up moves them.')
  assert.equal(mod.zoneNoteDetail('America/New_York', 'America/New_York'), null)
  assert.match(mod.zoneNoteDetail('Asia/Kathmandu', 'America/New_York'), /^New zone: Asia\/Kathmandu; Ruby runs on America\/New_York\. Ruby\u2019s scheduled jobs keep America\/New_York until the operator runs rubyctl reschedule on the Mac\.$/)
})

test('default preserved: the picker shows New York, and an unrelated edit still sends hours.timezone America/New_York', async () => {
  atClock('2026-12-07T07:30:00-05:00')
  const pv = fx4('preview-v4')
  const ctx = makeCtx({ '/state': state4(fx4('status-v4-before')), '/preview': okPreview(pv, 2) })
  const { el, root } = await mount(ctx)
  try {
    const card = hoursCard(el)
    assert.equal(zoneLine(el).dataset.zone, 'America/New_York')
    assert.equal(zoneLine(el).textContent.trim(), 'Times are New York time.')
    assert.equal(q(card, 'select[name="hours-timezone"]'), null)          // behind "Change"
    await click(q(card, '[data-rc=zone-change]'))
    assert.equal(q(card, 'select[name="hours-timezone"]').value, 'America/New_York')
    assert.equal(q(card, 'label[for="rc-hours-tz"]').textContent, 'Time zone')
    assert.equal(q(card, '[data-zone-note]'), null)
    assert.equal(q(el, '[data-rc=savebar]'), null)                        // opening the picker is not a change
    await click(q(card, '[data-rc=switch-busy]'))
    await ruby(ctx)
    const sent = ctx.calls.find((c) => c.path === '/preview').body.settings
    assert.equal(sent.hours.timezone, 'America/New_York')
    assert.equal(sent.hours.busy_suppression, true)
  } finally { await act(async () => root.unmount()); Date.now = realNow }
})

test('choose Asia/Kathmandu -> a plain note (the rubyctl reschedule step under Technical details) -> preview and commit carry the zone through the existing save', async () => {
  atClock('2026-12-07T07:30:00-05:00')
  const pv = fx4('preview-v4')
  const before = fx4('status-v4-before')
  const ctx = makeCtx({ '/state': state4(before), '/preview': okPreview(pv, 2), '/commit': { ok: true, revision: 3, digest: pv.digest } })
  const { el, root } = await mount(ctx)
  try {
    await click(q(hoursCard(el), '[data-rc=zone-change]'))
    await choose(el, 'hours-timezone', 'Asia/Kathmandu')
    const card = hoursCard(el)
    assert.equal(zoneLine(el).dataset.zone, 'Asia/Kathmandu')
    assert.equal(zoneLine(el).textContent.trim(), 'Times are Kathmandu time.')
    const note = q(card, '[data-zone-note]').firstChild.textContent
    assert.match(note, /after you save, Ruby uses Kathmandu time for these hours \(now New York time\)/)
    assert.doesNotMatch(note, /rubyctl|Asia\/|America\//, 'no command and no zone code in the sentence')
    const tech = q(card, '[data-zone-note] details')
    assert.equal(tech.open, false)
    assert.match(tech.textContent, /scheduled jobs keep America\/New_York until the operator runs rubyctl reschedule/)
    assert.deepEqual([...q(el, '[data-rc=savebar-changes]').querySelectorAll('li')].map((li) => li.textContent), ['Time zone: America/New_York \u2192 Asia/Kathmandu'])
    // the rest of the page still speaks Ruby's running zone until Ruby confirms the save (Home; the draft comes along)
    await nav.openPlace(el, 'home')
    assert.match(q(el, '[data-rc=hero-sub]').textContent, /Back at 8 am\./)
    assert.equal(q(el, '[data-unsaved]').textContent, mod.UNSAVED_TEXT)
    await ruby(ctx)
    const sent = ctx.calls.find((c) => c.path === '/preview').body.settings
    assert.equal(sent.hours.timezone, 'Asia/Kathmandu')
    assert.deepEqual(sent.hours.days, before.settings.hours.days)          // only the zone changed
    assert.equal(sent.hours.evening_from, before.settings.hours.evening_from)
    assert.equal(ctx.calls.filter((x) => x.path === '/commit').length, 0)
    await click(save(el)); await flush()
    const c = ctx.calls.find((x) => x.path === '/commit').body
    assert.equal(c.settings.hours.timezone, 'Asia/Kathmandu')
    assert.equal(c.digest, pv.digest)
    assert.match(q(el, '[data-rc=savebar-msg]').textContent, /^Saved\./)
  } finally { await act(async () => root.unmount()); Date.now = realNow }
})

test("Ruby's refusal of a zone is shown with its code and the new text; nothing is committed", async () => {
  atClock('2026-12-07T07:30:00-05:00')
  const ctx = makeCtx({ '/state': state4(fx4('status-v4-before')),
    '/preview': new Error(`400: ${JSON.stringify({ code: 'invalid:hours_timezone', ok: false })}`) })
  const { el, root } = await mount(ctx)
  try {
    await click(q(hoursCard(el), '[data-rc=zone-change]'))
    await choose(el, 'hours-timezone', 'Asia/Kolkata')
    await ruby(ctx)
    assert.equal(q(el, '[data-rc=savebar-refused] [data-rc=refused-text]').textContent, 'Ruby cannot use that time zone. Pick another one, or keep the saved one.')
    assert.equal(q(el, '[data-rc=savebar-refused]').dataset.code, 'invalid:hours_timezone')
    assert.equal(save(el).disabled, true)
    assert.doesNotMatch(el.textContent, /own time zone only/)
    assert.equal(ctx.calls.filter((x) => x.path === '/commit').length, 0)
  } finally { await act(async () => root.unmount()); Date.now = realNow }
})

test('a zone this runtime cannot load is refused on the page before any preview', async () => {
  atClock('2026-12-07T07:30:00-05:00')
  const s = fx4('status-v4-before')
  s.settings.hours.timezone = 'Mars/Olympus'           // synthetic: a stored name no runtime knows
  const ctx = makeCtx({ '/state': state4(s), '/preview': () => { throw new Error('must not preview') } })
  const { el, root } = await mount(ctx)
  try {
    assert.equal(q(hoursCard(el), 'select[name="hours-timezone"]').value, 'Mars/Olympus')   // shown, never silently replaced
    await click(q(hoursCard(el), '[data-rc=switch-busy]'))
    await ruby(ctx)
    assert.match(q(el, '[data-rc=savebar-refused] [data-rc=refused-text]').textContent, /^Ruby cannot use that time zone\./)
    assert.equal(q(el, '[data-rc=savebar-refused]').dataset.code, 'invalid:hours_timezone')
    assert.equal(save(el).disabled, true)
    assert.equal(ctx.calls.filter((c) => c.path === '/preview').length, 0)
  } finally { await act(async () => root.unmount()); Date.now = realNow }
})

test('labels: a saved Kolkata zone shows Ruby times in Kolkata (8 am tomorrow), not New York (9:30 pm)', async () => {
  atClock('2026-12-07T23:00:00+05:30')                   // 12:30 in New York
  const ctx = makeCtx({ '/state': state4(foreignStatus('Asia/Kolkata', '2026-12-08T08:00:00+05:30')) })
  const { el, root } = await mount(ctx, 'home')
  try {
    const now = q(el, '[data-rc=hero-sub]').textContent
    assert.match(now, /outside the hours you set\..* Back at 8 am tomorrow\./)
    assert.doesNotMatch(now, /21:30|9:30/)
    await nav.openPlace(el, 'schedule')
    assert.equal(zoneLine(el).dataset.zone, 'Asia/Kolkata')
    assert.equal(zoneLine(el).textContent.trim(), 'Times are Kolkata time.')
    assert.equal(q(hoursCard(el), '[data-zone-note]'), null)
  } finally { await act(async () => root.unmount()); Date.now = realNow }
})

test('labels: Kathmandu (+05:45) half-past times stay on :00 / :30 local', async () => {
  atClock('2026-12-07T06:10:00+05:45')
  const ctx = makeCtx({ '/state': state4(foreignStatus('Asia/Kathmandu', '2026-12-07T08:00:00+05:45')) })
  const { el, root } = await mount(ctx, 'home')
  try {
    assert.match(q(el, '[data-rc=hero-sub]').textContent, /Back at 8 am\.$/)
    assert.equal(mod.rt('2026-12-07T13:30:00+05:45', 'Asia/Kathmandu', Date.parse('2026-12-07T06:10:00+05:45')), '13:30')
    assert.equal(mod.rt('2026-12-07T13:30:00+05:45', 'America/New_York', Date.parse('2026-12-07T06:10:00+05:45')), '02:45 tomorrow')   // NY is still Dec 6 there
  } finally { await act(async () => root.unmount()); Date.now = realNow }
})
