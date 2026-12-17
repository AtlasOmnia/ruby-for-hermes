// Check-in style (follow_through.check_in_style) on the v4 page: Style > the check-in wording card, right after Tone.
// jsdom + the host Desktop's own React, plugin.js unmodified. Fixtures in tests/ui/fixtures/style are REAL outputs of
// the Ruby entry from this core (scripts/make_ui_fixtures_style.sh). The older v4 fixtures (no check_in_styles in the
// description) prove an older Ruby gets no new control and the request is unchanged.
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
const fx = (n) => read(new URL(`./fixtures/style/${n}.json`, import.meta.url))
const fx4 = (n) => read(new URL(`./fixtures/v4/${n}.json`, import.meta.url))
const DESC = fx('describe')
const DESC_OLD = fx4('describe')
const SCOPE = { state: 'ruby', profile: 'ruby', target: 'ruby' }
const stateOf = (status, desc = DESC) => ({ ok: true, plugin: 'ruby-controls', version: '0.4.0', contract: 'ruby-controls/v4',
  contract_sha256: desc.contract_sha256, scope: SCOPE, describe: desc, status })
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
// The whole shell (ControlsRoot), then the place under test. Every test here works on Style.
async function mount(ctx, place = 'style') {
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
const cards = (el) => [...el.querySelectorAll('[data-rc=settings] section[aria-label]')].map((x) => x.getAttribute('aria-label'))
const radios = (el, name) => [...el.querySelectorAll(`[data-rc="opts-${name}"] [role=radio]`)]
const checked = (el, name) => { const r = radios(el, name).find((x) => x.getAttribute('aria-checked') === 'true'); return r ? r.dataset.value : null }
const pick = (el, name, value) => click(radios(el, name).find((x) => x.dataset.value === value))

test('fixtures are real Ruby output with the three styles', () => {
  assert.match(readFileSync(new URL('./fixtures/style/SOURCE.txt', import.meta.url), 'utf8'), /describe contract ruby-controls\/v4/)
  assert.ok(mod.isV4(DESC))
  assert.deepEqual(DESC.check_in_styles, ['adaptive', 'conversational', 'quick_replies'])
  assert.equal(DESC.check_in_style_default, 'adaptive')            // Ruby's approved default for an absent style
  assert.equal(DESC.contract_sha256, DESC_OLD.contract_sha256)      // same pinned v4 contract handshake
  assert.deepEqual(fx('save-field-drop'), { ok: false, code: 'field_drop', field: 'check_in_style' })
  assert.deepEqual(fx('preview-invalid'), { ok: false, code: 'invalid:check_in_style' })
})

test('Style: the check-in wording card sits right after Tone; an older file shows the default (Adaptive)', async () => {
  atClock('2026-12-07T07:30:00-05:00')
  const ctx = makeCtx({ '/state': stateOf(fx('status-absent')) })
  const { el, root } = await mount(ctx)
  try {
    assert.equal(nav.currentPlace(el), 'style')
    assert.equal(q(el, 'details.rc-adv'), null)                       // no Advanced disclosure any more
    assert.deepEqual(cards(el), ['Tone', 'Check-ins', 'Follow-through style'])   // tone, check-in wording, follow-through
    const sec = q(el, 'section[aria-label="Check-ins"]')
    assert.ok(sec.classList.contains('rc-card'))                      // a normal card
    assert.equal(q(sec, 'h2').textContent, 'When Ruby asks \u201cdid you do it?\u201d')
    const group = q(sec, '[data-rc=opts-check-in-style]')
    assert.deepEqual([group.getAttribute('role'), group.getAttribute('aria-label')], ['radiogroup', 'Check-in wording'])
    assert.equal(sec.dataset.checkInStyle, 'adaptive')
    assert.equal(checked(el, 'check-in-style'), 'adaptive')
    assert.deepEqual(radios(el, 'check-in-style').map((r) => r.dataset.value), ['adaptive', 'conversational', 'quick_replies'])
    assert.deepEqual(radios(el, 'check-in-style').map((r) => q(r, '.rc-opt-title').textContent), ['Adaptive', 'Conversational', 'Quick replies'])
    assert.match(radios(el, 'check-in-style')[2].textContent, /done \u00b7 \+30 \u00b7 later \u00b7 skip/)
    for (const r of radios(el, 'check-in-style')) assert.ok(q(r, '.rc-bubble'), `${r.dataset.value} shows an example message`)
    assert.match(q(sec, '[data-check-in-note]').textContent, /work in every style\. Wording only/)
    const tone = q(el, 'section[aria-label="Tone"]')
    assert.equal(q(tone, '[role=radiogroup]').getAttribute('aria-label'), 'Tone')
    assert.equal(checked(el, 'tone'), 'gentle')
    assert.deepEqual(radios(el, 'tone').map((r) => [r.dataset.value, q(r, '.rc-opt-title').textContent]), [['default', 'Default'], ['brief', 'Brief'], ['direct', 'Direct'], ['gentle', 'Gentle']])
    for (const r of radios(el, 'tone')) assert.ok(q(r, '.rc-bubble').textContent.length > 10, `${r.dataset.value} shows an example message`)
    assert.match(tone.textContent, /Examples only: Ruby\u2019s real wording varies\./)
    assert.equal(q(el, '[data-rc=savebar]'), null)                    // nothing changed yet
    assert.equal(ctx.calls.filter((c) => c.method === 'POST').length, 0)
    for (const other of ['home', 'schedule']) {
      await nav.openPlace(el, other)
      for (const label of ['Tone', 'Check-ins', 'Follow-through style']) assert.equal(q(el, `section[aria-label="${label}"]`), null, `${label} not under ${other}`)
    }
  } finally { await act(async () => root.unmount()); Date.now = realNow }
})

test('an older file: editing only Tone keeps the style absent (Ruby resolves it to Adaptive), no key is filled in', async () => {
  atClock('2026-12-07T07:30:00-05:00')
  const ctx = makeCtx({ '/state': stateOf(fx('status-absent')),
    '/preview': () => ({ ok: true, intent: 'i'.repeat(32), digest: 'd'.repeat(64), normalized: {}, effects: {}, base_revision: 1 }) })
  const { el, root } = await mount(ctx)
  try {
    await pick(el, 'tone', 'brief')
    await ruby(ctx)
    const ft = ctx.calls.find((c) => c.path === '/preview').body.settings.follow_through
    assert.equal(ft.tone, 'brief')
    assert.equal('check_in_style' in ft, false)
  } finally { await act(async () => root.unmount()); Date.now = realNow }
})

test('choose Conversational -> Ruby checks it -> Save sends the previewed digest -> status shows it', async () => {
  atClock('2026-12-07T07:30:00-05:00')
  const pv = fx('preview-conversational')
  const sv = fx('save-conversational')
  let after = false
  const ctx = makeCtx({ '/state': () => stateOf(fx(after ? 'status-conversational' : 'status-absent')),
    '/preview': () => ({ ok: true, intent: 'i'.repeat(32), digest: pv.digest, normalized: pv.normalized, effects: pv.effects, base_revision: 1 }),
    '/commit': () => { after = true; return sv } })
  const { el, root } = await mount(ctx)
  try {
    await pick(el, 'check-in-style', 'conversational')
    await ruby(ctx)
    const sent = ctx.calls.find((c) => c.path === '/preview').body
    assert.equal(sent.base_revision, 1)
    assert.equal(sent.settings.schema, 'ruby-controls/v4')
    assert.equal(sent.settings.follow_through.check_in_style, 'conversational')
    assert.equal(sent.settings.follow_through.tone, 'gentle')         // the neighbour is kept
    assert.deepEqual(sent.settings.follow_through, pv.normalized.follow_through)   // same doc Ruby digested
    const dlg = q(el, '[data-rc=savebar-result]')
    assert.match(dlg.textContent, /Check-ins: Conversational\./)
    assert.doesNotMatch(dlg.textContent, /Permissions/)
    assert.deepEqual([...q(el, '[data-rc=savebar-changes]').querySelectorAll('li')].map((li) => li.textContent), ['Check-in wording: Conversational'])
    assert.equal(ctx.calls.filter((c) => c.path === '/commit').length, 0)   // nothing saved before Save
    await click(save(el)); await flush()
    const c = ctx.calls.find((x) => x.path === '/commit').body
    assert.equal(c.digest, pv.digest)
    assert.equal(c.intent, 'i'.repeat(32))
    assert.deepEqual(c.settings, sent.settings)                         // exactly what Ruby checked
    assert.match(q(el, '[data-rc=savebar-msg]').textContent, /^Saved\./)
    await act(async () => { await ctx.poll() })
    await act(async () => { await new Promise((r) => setTimeout(r, 0)) })
    assert.equal(checked(el, 'check-in-style'), 'conversational')   // round trip from Ruby's status
    assert.equal(q(el, '[data-rc=savebar]'), null)
  } finally { await act(async () => root.unmount()); Date.now = realNow }
})

test('a v3 file with a style: the upgrade Ruby offers keeps it and the page shows it', async () => {
  atClock('2026-12-07T07:30:00-05:00')
  const st = fx('status-v3-quick')
  const up = fx('preview-v3-upgrade')
  assert.equal(up.effects.check_in_style, 'quick_replies')
  assert.equal(st.v4_upgrade.follow_through.check_in_style, 'quick_replies')
  const ctx = makeCtx({ '/state': stateOf(st),
    '/preview': () => ({ ok: true, intent: 'u'.repeat(32), digest: up.digest, normalized: up.normalized, effects: up.effects, base_revision: 1 }) })
  const { el, root } = await mount(ctx)
  try {
    assert.equal(checked(el, 'check-in-style'), 'quick_replies')
    await click(q(el, '[data-rc=savebar-check]')); await flush()
    const sent = ctx.calls.find((c) => c.path === '/preview').body.settings
    assert.equal(sent.follow_through.check_in_style, 'quick_replies')
    assert.equal(sent.follow_through.tone, 'default')
    assert.match(q(el, '[data-rc=savebar-result]').textContent, /Check-ins: Quick replies\./)
  } finally { await act(async () => root.unmount()); Date.now = realNow }
})

test("Ruby's refusals show their fixed code and plain words; nothing is committed", async () => {
  atClock('2026-12-07T07:30:00-05:00')
  for (const [name, re, code] of [['preview-invalid', /^Ruby does not know that check-in wording\./, 'invalid:check_in_style'],
    ['save-field-drop', /^This page would lose your saved check-in wording\./, 'field_drop']]) {
    const r = fx(name)
    const ctx = makeCtx({ '/state': stateOf(fx('status-conversational')), '/preview': new Error(`400: ${JSON.stringify(r)}`) })
    const { el, root } = await mount(ctx)
    try {
      await pick(el, 'check-in-style', 'adaptive')
      await ruby(ctx)
      assert.match(q(el, '[data-rc=savebar-refused] [data-rc=refused-text]').textContent, re)
      assert.equal(q(el, '[data-rc=savebar-refused]').dataset.code, code)
      assert.equal(save(el).disabled, true)
      assert.equal(ctx.calls.filter((x) => x.path === '/commit').length, 0)
    } finally { await act(async () => root.unmount()) }
  }
  Date.now = realNow
})

test('an older Ruby (no check_in_styles in its description) gets no new control and an unchanged request', async () => {
  atClock('2026-12-07T07:30:00-05:00')
  const pv = fx4('preview-v4')
  const ctx = makeCtx({ '/state': stateOf(fx4('status-v4-before'), DESC_OLD),
    '/preview': () => ({ ok: true, intent: 'i'.repeat(32), digest: pv.digest, normalized: pv.normalized, effects: pv.effects, base_revision: 2 }) })
  const { el, root } = await mount(ctx)
  try {
    assert.equal(q(el, '[data-rc=opts-check-in-style]'), null)
    assert.equal(q(el, 'section[aria-label="Check-ins"]'), null)
    assert.equal(q(el, '[data-check-in-note]'), null)
    assert.equal(radios(el, 'tone').length, 4)
    await pick(el, 'tone', 'brief')
    await ruby(ctx)
    const ft = ctx.calls.find((c) => c.path === '/preview').body.settings.follow_through
    assert.equal('check_in_style' in ft, false)
    assert.doesNotMatch(q(el, '[data-rc=savebar-result]').textContent, /Check-ins:/)
  } finally { await act(async () => root.unmount()); Date.now = realNow }
})

test('Follow-through: five switches in plain words and the two timings; every edit goes through the Save bar', async () => {
  atClock('2026-12-07T07:30:00-05:00')
  const pv = fx('preview-conversational')
  const st = fx('status-absent')
  const ctx = makeCtx({ '/state': stateOf(st),
    '/preview': () => ({ ok: true, intent: 'i'.repeat(32), digest: pv.digest, normalized: pv.normalized, effects: pv.effects, base_revision: 1 }) })
  const { el, root } = await mount(ctx)
  try {
    const sec = q(el, 'section[aria-label="Follow-through style"]')
    assert.equal(q(sec, 'h2').textContent, 'Follow-through')
    assert.equal(sec.querySelectorAll('input[type=checkbox]').length, 0)
    const sw = [...sec.querySelectorAll('[role=switch]')]
    assert.deepEqual(sw.map((b) => [b.dataset.rc, b.getAttribute('aria-label')]), [['switch-ft-one_thing', 'One thing at a time'], ['switch-ft-starting_help', 'Help me get started'],
      ['switch-ft-transition_reminders', 'Remind me when it is time to switch'], ['switch-ft-no_reply_followup', 'Follow up if I do not reply'], ['switch-ft-dismissed_stay_dismissed', 'Dismissed means dismissed']])
    const saved = st.settings.follow_through
    assert.deepEqual(sw.map((b) => b.getAttribute('aria-checked')), ['one_thing', 'starting_help', 'transition_reminders', 'no_reply_followup', 'dismissed_stay_dismissed'].map((k) => String(!!saved[k])))
    assert.doesNotMatch(sec.textContent, /Enforced by Ruby|local model|Day Driver/)
    const remind = q(sec, 'select[name="reminder-after"]')
    assert.equal(q(sec, 'label[for="rc-reminder-after"]').textContent, 'Remind me again after')
    assert.deepEqual([...remind.options].slice(0, 4).map((o) => [o.value, o.textContent]), [['15', '15 minutes'], ['30', '30 minutes'], ['45', '45 minutes'], ['60', '1 hour']])
    assert.equal(q(sec, 'label[for="rc-one-thing-window"]').textContent, 'One thing at a time: wait up to')
    assert.equal([...q(sec, 'select[name="one-thing-window"]').options].find((o) => o.value === '180').textContent, '3 hours')
    await click(sw[0])
    await choose(el, 'reminder-after', '30')
    assert.deepEqual([...q(el, '[data-rc=savebar-changes]').querySelectorAll('li')].map((li) => li.textContent), [`One thing at a time: ${saved.one_thing ? 'off' : 'on'}`, 'Remind me again after 30 minutes'])
    await ruby(ctx)
    const ft = ctx.calls.find((c) => c.path === '/preview').body.settings.follow_through
    assert.equal(ft.one_thing, !saved.one_thing)
    assert.equal(ft.timings.reminder_after_min, 30)
    assert.equal(ft.timings.one_thing_window_min, (saved.timings || DESC.timings_default).one_thing_window_min)
    assert.equal(ft.tone, saved.tone)
  } finally { await act(async () => root.unmount()); Date.now = realNow }
})

test('helpers: label, default and value resolution', () => {
  assert.deepEqual(Object.keys(mod.CHECK_IN_STYLE_LABEL), ['adaptive', 'conversational', 'quick_replies'])
  assert.equal(mod.checkInStyleOf({}, DESC), 'adaptive')                     // absent: Ruby's described default
  assert.equal(mod.checkInStyleOf({ check_in_style: 'quick_replies' }, DESC), 'quick_replies')
  assert.equal(mod.checkInStyleOf(null, null), 'quick_replies')              // no description: legacy fail-safe
  assert.equal(mod.checkInStyleOf({}, { check_in_styles: ['adaptive'] }), 'quick_replies')
  assert.equal(mod.v4SettingsFromDraft({ intensity: {}, hours: {}, follow: { check_in_style: 'conversational' } }).follow_through.check_in_style, 'conversational')
})
