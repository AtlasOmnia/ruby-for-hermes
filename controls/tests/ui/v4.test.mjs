// Ruby Controls 0.4.0 — v4 first screen in jsdom with the host Desktop's own React,
// plugin.js unmodified. Fixtures in tests/ui/fixtures/v4 are REAL outputs of the Ruby candidate entry
// (scripts/make_ui_fixtures_v4.sh). Times are asserted in Ruby's timezone (America/New_York).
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
const { act } = React
const nav = await import('./nav.mjs')

const read = (u) => JSON.parse(readFileSync(u, 'utf8'))
const fx4 = (n) => read(new URL(`./fixtures/v4/${n}.json`, import.meta.url))
const fx3 = (n) => read(new URL(`./fixtures/v3/${n}.json`, import.meta.url))
const DESC4 = fx4('describe')
const SCOPE = { state: 'ruby', profile: 'ruby', target: 'ruby' }
const state4 = (status) => ({ ok: true, plugin: 'ruby-controls', version: '0.4.0', contract: 'ruby-controls/v4',
  contract_sha256: DESC4.contract_sha256, scope: SCOPE, describe: DESC4, status: fx4(status) })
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
// The whole shell (ControlsRoot), then the place under test. Only /state is scripted, so the bar offers Home, Schedule and Style.
async function mount(ctx, place = 'home') {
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
const texts = (el, s) => [...el.querySelectorAll(s)].map((n) => n.textContent)
const levelCard = (el, l) => q(el, `[data-rc=opts-levels] [role=radio][data-value="${l}"]`)
const checkedLevel = (el) => { const r = q(el, '[data-rc=opts-levels] [role=radio][aria-checked=true]'); return r ? r.dataset.value : null }
const save = (el) => q(el, '[data-rc=savebar-save]')

test('fixtures are real Ruby v4 output', () => {
  assert.match(readFileSync(new URL('./fixtures/v4/SOURCE.txt', import.meta.url), 'utf8'), /describe contract ruby-controls\/v4/)
  assert.ok(mod.isV4(DESC4))
  assert.deepEqual(DESC4.levels, ['quiet', 'balanced', 'active', 'close', 'max'])
})

test("a typical v3 file shows in the new layout: Close, Every day 8 am-10 pm Max, hours 8 am-10 pm", async () => {
  atClock('2026-12-07T07:30:00-05:00')
  const { el, root } = await mount(makeCtx({ '/state': state4('status-v3') }), 'schedule')
  try {
    assert.deepEqual(nav.places(el), ['home', 'schedule', 'style'])
    assert.ok(q(el, '[data-v4=true]'))
    assert.equal(checkedLevel(el), 'close')
    assert.match(q(el, '.rc-level-text').textContent, /^Close: looks every 30 min, up to 12 texts a weekday/)
    assert.equal(q(el, '[data-rule="0"]').textContent, 'Every day \u00b7 8 am\u201310 pm \u00b7 Max\u00d7')
    assert.equal(q(el, 'select[name="start-Weekdays"]').value, '08:00')
    assert.equal(q(el, 'select[name="end-Weekends"]').value, '22:00')
    assert.equal(q(el, '[data-rc=hours-zone]').dataset.zone, 'America/New_York')
    assert.match(el.textContent, /stores them in the new format/)
    assert.ok(q(el, '[data-rc=savebar-check]') && !q(el, '[data-rc=savebar-check]').disabled)   // Ruby's upgrade can be checked and saved
  } finally { await act(async () => root.unmount()); Date.now = realNow }
})

test('hero: Max until 10 pm, texts sent and the next check-in, all in Ruby time', async () => {
  atClock('2026-12-07T10:05:00-05:00')
  const { el, root } = await mount(makeCtx({ '/state': state4('status-v4-active') }))
  try {
    assert.match(q(el, '[data-rc=hero-sub]').textContent, /^Max until 10 pm/)
    const t = q(el, '[data-rc=hero-facts]').textContent
    assert.match(t, /0 of up to 16 texts sent today/)
    assert.match(t, /Next check-in around 10:30 am/)
  } finally { await act(async () => root.unmount()); Date.now = realNow }
})

test('after the end of hours Ruby is quiet until the next start (decision 2: one end time)', async () => {
  atClock('2026-12-07T22:10:00-05:00')
  const { el, root } = await mount(makeCtx({ '/state': state4('status-v4-after') }))
  try {
    assert.equal(q(el, '[data-rc=hero]').dataset.state, 'off')
    assert.match(q(el, '[data-rc=hero-sub]').textContent, /outside the hours you set\..* Back at 8 am tomorrow\./)
  } finally { await act(async () => root.unmount()); Date.now = realNow }
})

test('Busier or calmer times: Balanced on weekdays 5-7 pm -> the week picture -> Ruby checks the rules -> Ruby words -> Save', async () => {
  atClock('2026-12-07T07:30:00-05:00')
  const pv = fx4('preview-commute')
  const ctx = makeCtx({ '/state': state4('status-v4-before'),
    '/preview': () => ({ ok: true, intent: 'i'.repeat(32), digest: pv.digest, normalized: pv.normalized, effects: pv.effects, base_revision: 2 }),
    '/commit': { ok: true, revision: 3, digest: pv.digest } })
  const { el, root } = await mount(ctx, 'schedule')
  try {
    assert.equal(q(el, 'section[aria-label="Day by hour"]'), null)       // the +/- hour strip is gone ...
    assert.equal(el.querySelectorAll('.rc-cell').length, 0)
    const card = q(el, 'section[aria-label="Busier or calmer times"]')   // ... this card covers it
    const weekdays = () => q(card, '[data-rc=week] [data-row="Mon\u2013Fri"] .rc-wk-bar')
    assert.equal(weekdays().getAttribute('aria-label'), 'Mon\u2013Fri: 8 am\u201310 pm: Max')
    await choose(el, 'rule-days', 'wk'); await choose(el, 'rule-start', '17:00'); await choose(el, 'rule-end', '19:00'); await choose(el, 'rule-level', 'balanced')
    await click(q(card, '[data-rc=rule-add]'))
    assert.equal(weekdays().getAttribute('aria-label'), 'Mon\u2013Fri: 8 am\u20135 pm: Max, 5\u20137 pm: Balanced, 7\u201310 pm: Max')
    assert.deepEqual([...weekdays().querySelectorAll('.rc-wk-seg')].map((s) => s.dataset.level), ['off', 'max', 'balanced', 'max', 'off'])
    assert.equal(q(card, '[data-rc=week] [data-row="Sat\u2013Sun"] .rc-wk-bar').getAttribute('aria-label'), 'Sat\u2013Sun: 8 am\u201310 pm: Max')
    // Hours outside Ruby's hours cannot be raised: 6-8 am on weekdays changes nothing and says so.
    const rulesBefore = texts(card, '[data-rule]')
    await choose(el, 'rule-start', '06:00'); await choose(el, 'rule-end', '08:00'); await choose(el, 'rule-level', 'max')
    await click(q(card, '[data-rc=rule-add]'))
    assert.match(q(card, '[data-rc=rule-note]').textContent, /^Nothing changed: that time is outside Ruby\u2019s hours/)
    assert.deepEqual(texts(card, '[data-rule]'), rulesBefore)
    assert.equal(ctx.calls.filter((c) => c.path === '/preview').length, 0)   // nothing is sent while editing
    await ruby(ctx)
    const sent = ctx.calls.find((c) => c.path === '/preview').body.settings
    assert.equal(sent.schema, 'ruby-controls/v4')
    assert.deepEqual(sent.intensity.schedule.find((r) => r.level === 'balanced'), { days: ['mon', 'tue', 'wed', 'thu', 'fri'], start: '17:00', end: '19:00', level: 'balanced' })
    assert.deepEqual(mod.gridFromRules(sent.hours, sent.intensity), mod.gridFromRules(pv.normalized.hours, pv.normalized.intensity))   // the very plan Ruby's fixture digested
    assert.match(q(el, '[data-rc=savebar-week]').textContent, /Mon\u2013Fri: 8 am\u20135 pm: Max \u00b7 5\u20137 pm: Balanced \u00b7 7\u201310 pm: Max/)
    assert.equal(q(el, '[data-rc=savebar-result]').textContent, 'Ruby checked these changes.')   // a calmer time: the Max limits are not repeated (savebar.test covers when they are)
    assert.equal(ctx.calls.filter((x) => x.path === '/commit').length, 0)
    await click(save(el)); await flush()
    const c = ctx.calls.find((x) => x.path === '/commit').body
    assert.equal(c.digest, pv.digest)
    assert.deepEqual(c.settings, sent)
    assert.match(q(el, '[data-rc=savebar-msg]').textContent, /^Saved\./)
  } finally { await act(async () => root.unmount()); Date.now = realNow }
})

test("Ruby's refusal is shown with its fixed code (a level outside the hours)", async () => {
  atClock('2026-12-07T07:30:00-05:00')
  const r = fx4('preview-outside-hours')
  const ctx = makeCtx({ '/state': state4('status-v4-before'), '/preview': new Error(`400: ${JSON.stringify(r)}`) })
  const { el, root } = await mount(ctx, 'schedule')
  try {
    await click(levelCard(el, 'balanced'))
    await ruby(ctx)
    assert.equal(q(el, '[data-rc=savebar-refused] [data-rc=refused-text]').textContent, 'One of your busier or calmer times falls outside that day\u2019s hours. Change the hours or that time.')
    assert.equal(q(el, '[data-rc=savebar-refused]').dataset.code, 'invalid:intensity_outside_hours')
    assert.match(q(el, '[data-rc=savebar-refused] details[data-rc=refused-code]').textContent, /invalid:intensity_outside_hours/)
    assert.equal(save(el).disabled, true)
    assert.equal(ctx.calls.filter((x) => x.path === '/commit').length, 0)
  } finally { await act(async () => root.unmount()); Date.now = realNow }
})

test('Right now: Stay close for 2 hours becomes the one override; Pause takes a length', async () => {
  atClock('2026-12-07T10:05:00-05:00')
  const pv = fx4('preview-v4')
  const ctx = makeCtx({ '/state': state4('status-v4-active'),
    '/preview': () => ({ ok: true, intent: 'i'.repeat(32), digest: pv.digest, normalized: pv.normalized, effects: pv.effects, base_revision: 2 }),
    '/control/intent': (b) => ({ ok: true, intent: 'c'.repeat(32), action: b.action }),
    '/control': { ok: true, action: 'pause', outcome: 'hold_set', expires_at: '2026-12-07T14:05:00-05:00', stop: false } })
  const { el, root } = await mount(ctx)
  try {
    await click(q(el, '[data-rc=now-pick][data-level=max]'))
    await click(q(el, '[data-rc=now-lengths] [data-minutes="120"]'))
    await ruby(ctx)
    const o = ctx.calls.find((c) => c.path === '/preview').body.settings.override
    assert.equal(o.level, 'max')
    assert.equal(Date.parse(o.expires_at) - Date.parse(o.set_at), 2 * 3600 * 1000)
    await click(q(el, '[data-rc=pause]'))
    assert.ok(!ctx.calls.some((c) => c.path === '/control/intent'))   // Pause asks first
    await click(q(el, '[data-rc=pause-hours][data-hours="4"]')); await flush()
    const it = ctx.calls.find((c) => c.path === '/control/intent').body
    assert.deepEqual([it.action, it.hours], ['pause', 4])
    assert.match(el.textContent, /Paused until 2:05 pm/)
  } finally { await act(async () => root.unmount()); Date.now = realNow }
})

test("a v3 file with DND and a running override saves Ruby's own upgrade (real fixture)", async () => {
  atClock('2026-12-07T07:30:00-05:00')
  const st = fx4('status-v3-dnd')
  const up = st.v4_upgrade
  assert.equal(st.v4_upgrade_refused, null)
  assert.equal(up.hours.quiet_extra.length, 2)
  assert.equal(up.override.level, 'quiet')
  const pv = fx4('preview-v4')
  const ctx = makeCtx({ '/state': state4('status-v3-dnd'),
    '/preview': () => ({ ok: true, intent: 'i'.repeat(32), digest: pv.digest, normalized: pv.normalized, effects: pv.effects, base_revision: 1 }) })
  const { el, root } = await mount(ctx)
  try {
    assert.match(el.textContent, /as Ruby itself converts them/)
    assert.match(q(el, '[data-rc=right-now]').textContent, /Giving you space until 3 pm/)
    await click(q(el, '[data-rc=savebar-check]')); await flush()
    const sent = ctx.calls.find((c) => c.path === '/preview').body.settings
    assert.deepEqual(sent.hours, up.hours)                  // DND windows kept as quiet_extra
    assert.deepEqual(sent.override, up.override)            // the running override kept
    assert.deepEqual(sent.intensity, up.intensity)
    assert.deepEqual(sent.follow_through, { ...up.follow_through, timings: DESC4.timings_default })   // Ruby's own defaults
  } finally { await act(async () => root.unmount()); Date.now = realNow }
})

test('when Ruby gives no upgrade the page refuses to save and points to the installer', async () => {
  atClock('2026-12-07T07:30:00-05:00')
  for (const variant of [{ v4_upgrade: null, v4_upgrade_refused: 'dnd_timezone_differs' }, {}]) {
    const st = { ...fx4('status-v3'), ...variant }
    if (!('v4_upgrade' in variant)) { delete st.v4_upgrade; delete st.v4_upgrade_refused }
    const s4 = state4('status-v3'); s4.status = st
    const ctx = makeCtx({ '/state': s4, '/preview': () => { throw new Error('must not preview') } })
    const { el, root } = await mount(ctx)
    try {
      const m = q(el, '[data-upgrade-refused]')
      assert.ok(m, 'refusal shown')
      assert.equal(m.dataset.upgradeRefused, variant.v4_upgrade_refused || 'not_offered')
      assert.match(m.textContent, /--migrate-only/)
      assert.equal(q(el, '[data-rc=savebar-check]'), null)              // nothing to check ...
      assert.equal(save(el), null)                                      // ... and nothing to save
      await click(q(el, '[data-rc=now-pick][data-level=max]'))          // an edit is still never sent
      await click(q(el, '[data-rc=now-lengths] [data-minutes="60"]'))
      for (const t of ctx.timers.filter((x) => x.on)) { t.on = false; await act(async () => { t.f() }) }
      await flush()
      assert.equal(save(el).disabled, true)
      assert.equal(ctx.calls.filter((c) => c.path === '/preview').length, 0)
    } finally { await act(async () => root.unmount()) }
  }
  Date.now = realNow
})

test('during an Off time, the hero says quiet until the Off time ends', async () => {
  atClock('2026-12-07T12:15:00-05:00')
  const s4 = state4('status-v4-active')
  s4.status.v4 = { ...s4.status.v4, level: 'off', source: 'schedule', off_now: true, hours_open: false, until: '2026-12-07T13:00:00-05:00' }
  const { el, root } = await mount(makeCtx({ '/state': s4 }))
  try {
    assert.equal(q(el, '[data-rc=hero-sub]').textContent, 'An Off time in your schedule. Quiet until 1 pm.')
  } finally { await act(async () => root.unmount()); Date.now = realNow }
})

// ---------------------------------------------------------------- Schedule (Beta 7 layout)

test('everyday level: five option cards with a line each, a plain sentence and the exact numbers from Ruby\u2019s level table', async () => {
  atClock('2026-12-07T10:05:00-05:00')
  const pv = fx4('preview-v4')
  const ctx = makeCtx({ '/state': state4('status-v4-active'),
    '/preview': () => ({ ok: true, intent: 'i'.repeat(32), digest: pv.digest, normalized: pv.normalized, effects: pv.effects, base_revision: 2 }) })
  const { el, root } = await mount(ctx, 'schedule')
  try {
    const card = q(el, '[data-rc=levels]')
    assert.equal(card.tagName, 'SECTION')
    assert.equal(card.getAttribute('aria-label'), 'How closely')
    assert.equal(q(card, 'input[type=range]'), null)                    // the slider is gone
    const group = q(card, '[role=radiogroup]')
    assert.equal(group.getAttribute('aria-label'), 'Everyday level')
    const radios = [...group.querySelectorAll('[role=radio]')]
    assert.deepEqual(radios.map((r) => [r.dataset.value, q(r, '.rc-opt-title').textContent, r.getAttribute('aria-checked')]),
      [['quiet', 'Quiet', 'false'], ['balanced', 'Balanced', 'false'], ['active', 'Active', 'false'], ['close', 'Close', 'true'], ['max', 'Max', 'false']])
    assert.deepEqual(radios.map((r) => q(r, '.rc-opt-hint').textContent), ['Only the essentials', 'A steady, light rhythm', 'Regular nudges through the day',
      'Keeps up evenings and weekends too', 'Right alongside you all day'])
    assert.deepEqual(radios.map((r) => r.tabIndex), [-1, -1, -1, 0, -1])   // one tab stop, on the checked card
    const t = DESC4.level_table
    assert.equal(q(card, '[data-rc=level-plain]').textContent, `Close: up to ${t.close.nudges.weekday} texts on a weekday (${t.close.nudges.weekend} on a weekend day), never more than ${t.close.nudges.hour} in an hour.`)
    assert.equal(q(card, 'details summary').textContent, 'Show the exact numbers')
    assert.equal(q(card, 'details').open, false)
    assert.equal(q(card, 'details .rc-level-text').textContent, mod.levelSentence(DESC4, 'close'))
    assert.match(q(card, 'details').textContent, new RegExp(`Limits that never change: at most ${DESC4.hard_ceiling.weekday} texts a weekday`))
    assert.equal(q(card, '[data-rc=level-note]'), null)
    await click(levelCard(el, 'balanced'))
    assert.equal(checkedLevel(el), 'balanced')
    assert.equal(q(card, '[data-rc=level-plain]').textContent, mod.levelPlain(DESC4, 'balanced'))
    assert.match(mod.levelPlain(DESC4, 'balanced'), new RegExp(`^Balanced: up to ${t.balanced.nudges.weekday} texts on a weekday`))
    await ruby(ctx)
    const sent = ctx.calls.find((c) => c.path === '/preview').body.settings.intensity
    assert.deepEqual([sent.default, sent.custom], ['balanced', null])
  } finally { await act(async () => root.unmount()); Date.now = realNow }
})

test('everyday level: Ruby\u2019s starting settings ("current") and Custom stay representable as a note above the cards, with no card checked', async () => {
  atClock('2026-12-07T10:05:00-05:00')
  for (const [dflt, custom, re] of [['current', null, /^Starting settings\. Ruby is using the settings it started with\. Pick a level to change that\.$/],
    ['custom', { checks: 'quiet', nudges: 'close' }, /^Custom\. Custom check and text limits are saved\. Pick a level to replace them\.$/]]) {
    const s4 = state4('status-v4-active')
    s4.status.settings.intensity = { default: dflt, custom, schedule: [] }
    const { el, root } = await mount(makeCtx({ '/state': s4 }), 'schedule')
    try {
      assert.match(q(el, '[data-rc=level-note]').textContent, re)
      assert.equal(checkedLevel(el), null)
      assert.equal(q(el, '[data-rc=level-plain]'), null)
      assert.equal(q(el, '[data-rc=savebar]'), null, 'showing it is not a change')
      assert.doesNotMatch(mod.levelSentence(DESC4, 'custom'), /Advanced/)
    } finally { await act(async () => root.unmount()) }
  }
  Date.now = realNow
})

// Ruby c15 (F5): describe v4 may carry `level_does`, one plain sentence per level. The page shows the chosen level's
// sentence beside the cards, keeps the numbers line, and treats the sentence as text. Synthetic sentences (one per level).
const DOES = { quiet: 'Quiet does: only what cannot wait.', balanced: 'Balanced does: what clearly needs you soon.',
  active: 'Active does: looks a few days ahead.', close: 'Close does: moves one open item forward.', max: 'Max does: asks on every check.' }
const stateDoes = (levelDoes) => { const s = state4('status-v4-active'); s.describe = { ...DESC4, level_does: levelDoes }; return s }

test('everyday level: Ruby\u2019s own sentence for each of the five levels is shown beside the cards, and the numbers line stays', async () => {
  atClock('2026-12-07T10:05:00-05:00')
  const s = stateDoes(DOES)
  const { el, root } = await mount(makeCtx({ '/state': s }), 'schedule')
  try {
    const card = q(el, '[data-rc=levels]')
    assert.equal(checkedLevel(el), 'close')
    assert.equal(q(card, '[data-rc=level-does]').textContent, DOES.close)
    for (const l of ['quiet', 'balanced', 'active', 'close', 'max']) {
      await click(levelCard(el, l))
      assert.equal(checkedLevel(el), l)
      assert.equal(card.querySelectorAll('[data-rc=level-does]').length, 1)
      assert.equal(q(card, '[data-rc=level-does]').textContent, DOES[l])
      assert.equal(mod.levelDoes(s.describe, l), DOES[l])
      assert.equal(q(card, '[data-rc=level-plain]').textContent, mod.levelPlain(DESC4, l))   // the numbers line is kept
    }
  } finally { await act(async () => root.unmount()); Date.now = realNow }
})

test('everyday level: without level_does (an older Ruby core) only the numbers line is shown, as before', async () => {
  atClock('2026-12-07T10:05:00-05:00')
  assert.equal('level_does' in DESC4, false, 'the v4 fixture comes from a Ruby without level_does')
  for (const [s, absent] of [[state4('status-v4-active'), 'close'], [stateDoes({ quiet: DOES.quiet }), 'close'],
    [stateDoes({ ...DOES, close: '' }), 'close'], [stateDoes({ ...DOES, close: 7 }), 'close'], [stateDoes(null), 'close'], [stateDoes('text'), 'close']]) {
    const { el, root } = await mount(makeCtx({ '/state': s }), 'schedule')
    try {
      assert.equal(checkedLevel(el), absent)
      assert.equal(q(el, '[data-rc=level-does]'), null)
      assert.equal(mod.levelDoes(s.describe, absent), null)
      assert.equal(q(el, '[data-rc=level-plain]').textContent, mod.levelPlain(DESC4, absent))
    } finally { await act(async () => root.unmount()) }
  }
  // "current" and Custom keep their note and show no level sentence
  const s = stateDoes(DOES); s.status.settings.intensity = { default: 'current', custom: null, schedule: [] }
  const { el, root } = await mount(makeCtx({ '/state': s }), 'schedule')
  try {
    assert.equal(q(el, '[data-rc=level-does]'), null)
    assert.ok(q(el, '[data-rc=level-note]'))
  } finally { await act(async () => root.unmount()); Date.now = realNow }
})

test('everyday level: a level sentence with markup characters is shown as text, never as HTML', async () => {
  atClock('2026-12-07T10:05:00-05:00')
  const evil = '<b>Bold</b> & <img src=x onerror="globalThis.rcF5=1"> <script>globalThis.rcF5=2</script>'
  const { el, root } = await mount(makeCtx({ '/state': stateDoes({ ...DOES, close: evil }) }), 'schedule')
  try {
    const p = q(el, '[data-rc=level-does]')
    assert.equal(p.textContent, evil)
    assert.equal(p.children.length, 0)
    assert.equal(p.querySelector('b, img, script'), null)
    assert.match(p.innerHTML, /^&lt;b&gt;Bold&lt;\/b&gt; &amp; &lt;img /)
    assert.equal(globalThis.rcF5, undefined)
  } finally { await act(async () => root.unmount()); Date.now = realNow }
})

test('hours: a switch per row instead of an Off box, 12-hour labels over HH:MM values, and Ruby gets HH:MM', async () => {
  atClock('2026-12-07T07:30:00-05:00')
  const pv = fx4('preview-v4')
  const ctx = makeCtx({ '/state': state4('status-v4-before'),
    '/preview': () => ({ ok: true, intent: 'i'.repeat(32), digest: pv.digest, normalized: pv.normalized, effects: pv.effects, base_revision: 2 }) })
  const { el, root } = await mount(ctx, 'schedule')
  try {
    const card = q(el, 'section[aria-label="When is Ruby on"]')
    assert.equal(card.querySelectorAll('input[type=checkbox]').length, 0)
    assert.deepEqual([...card.querySelectorAll('.rc-hrow')].map((r) => r.dataset.row), ['Weekdays', 'Weekends'])
    const sw = (label) => q(card, `[data-rc="switch-on-${label}"]`)
    assert.deepEqual([sw('Weekdays').getAttribute('role'), sw('Weekdays').getAttribute('aria-checked'), sw('Weekdays').getAttribute('aria-label')], ['switch', 'true', 'Weekdays: Ruby is on'])
    const start = q(card, 'select[name="start-Weekdays"]')
    assert.equal(start.getAttribute('aria-label'), 'Weekdays start')
    assert.deepEqual([...start.options].slice(15, 19).map((o) => [o.value, o.textContent]), [['07:30', '7:30 am'], ['08:00', '8 am'], ['08:30', '8:30 am'], ['09:00', '9 am']])
    assert.equal([...q(card, 'select[name="end-Weekdays"]').options].at(-1).textContent, 'midnight')
    assert.equal([...q(card, 'select[name="end-Weekdays"]').options].at(-1).value, '24:00')
    await choose(el, 'start-Weekdays', '09:30')
    await click(sw('Weekends'))
    assert.equal(sw('Weekends').getAttribute('aria-checked'), 'false')
    assert.match(q(card, '[data-row="Weekends"]').textContent, /Off\. Ruby stays quiet\./)
    assert.equal(q(card, 'select[name="start-Weekends"]'), null)
    assert.deepEqual(texts(el, '[data-rc=savebar-changes] li'), ['Weekdays: 8 am\u201310 pm \u2192 9:30 am\u201310 pm', 'Weekends: 8 am\u201310 pm \u2192 off'])
    await click(q(card, '[data-rc=switch-busy]'))
    await ruby(ctx)
    const h = ctx.calls.find((c) => c.path === '/preview').body.settings.hours
    assert.deepEqual(h.days.mon, { start: '09:30', end: '22:00' })
    assert.deepEqual([h.days.sat, h.days.sun], ['off', 'off'])
    assert.equal(h.busy_suppression, true)
    await click(sw('Weekends'))                                         // back on: the default window, as before
    assert.equal(q(card, 'select[name="start-Weekends"]').value, '08:00')
  } finally { await act(async () => root.unmount()); Date.now = realNow }
})

test('hours for each day: seven rows and seven week bars; switching the view alone is not a change', async () => {
  atClock('2026-12-07T07:30:00-05:00')
  const pv = fx4('preview-v4')
  const ctx = makeCtx({ '/state': state4('status-v4-before'),
    '/preview': () => ({ ok: true, intent: 'i'.repeat(32), digest: pv.digest, normalized: pv.normalized, effects: pv.effects, base_revision: 2 }) })
  const { el, root } = await mount(ctx, 'schedule')
  try {
    const toggle = () => q(el, '[data-rc=perday]')
    assert.equal(toggle().textContent, 'Use different hours for each day')
    await click(toggle())
    assert.equal(q(el, '[data-rc=savebar]'), null, 'a view choice is nothing to save')
    assert.equal(ctx.timers.filter((t) => t.on).length, 0)
    assert.deepEqual([...el.querySelectorAll('.rc-hrow')].map((r) => r.dataset.row), ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'])
    assert.deepEqual(texts(el, 'section[aria-label="Busier or calmer times"] .rc-wk-label'), ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'])
    await act(async () => { await ctx.poll() }); await flush()
    assert.equal(el.querySelectorAll('.rc-hrow').length, 7, 'a poll keeps the view the user opened')
    await choose(el, 'end-Fri', '17:00')
    assert.deepEqual(texts(el, '[data-rc=savebar-changes] li'), ['Fri: 8 am\u201310 pm \u2192 8 am\u20135 pm'])
    assert.equal(toggle().disabled, true)                               // Friday differs: the rows cannot be merged
    assert.ok(q(el, '[data-perday-why]'))
    assert.equal(q(el, '[data-rc=week] [data-row="Fri"] .rc-wk-bar').getAttribute('aria-label'), 'Fri: 8 am\u20135 pm: Max')
    await ruby(ctx)
    assert.deepEqual(ctx.calls.find((c) => c.path === '/preview').body.settings.hours.days.fri, { start: '08:00', end: '17:00' })
  } finally { await act(async () => root.unmount()); Date.now = realNow }
})

test('Busier or calmer times covers what the hour strip did: one day, one hour, an Off level, and removing a time', async () => {
  atClock('2026-12-07T07:30:00-05:00')
  const pv = fx4('preview-v4')
  const ctx = makeCtx({ '/state': state4('status-v4-before'),
    '/preview': () => ({ ok: true, intent: 'i'.repeat(32), digest: pv.digest, normalized: pv.normalized, effects: pv.effects, base_revision: 2 }) })
  const { el, root } = await mount(ctx, 'schedule')
  try {
    const card = q(el, 'section[aria-label="Busier or calmer times"]')
    assert.deepEqual([...q(card, 'select[name="rule-days"]').options].map((o) => o.value), ['wk', 'we', 'all', 'mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun'])
    assert.deepEqual([...q(card, 'select[name="rule-level"]').options].map((o) => [o.value, o.textContent]),
      [['off', 'Off'], ['quiet', 'Quiet'], ['balanced', 'Balanced'], ['active', 'Active'], ['close', 'Close'], ['max', 'Max']])
    assert.equal([...q(card, 'select[name="rule-start"]').options].find((o) => o.value === '12:30').textContent, '12:30 pm')
    for (const n of ['rule-days', 'rule-start', 'rule-end', 'rule-level']) assert.ok(q(card, `select[name="${n}"]`).getAttribute('aria-label'), `${n} is labelled`)
    // the same press the strip offered: Monday, the 12 o'clock hour, one level
    await choose(el, 'rule-days', 'mon'); await choose(el, 'rule-start', '12:00'); await choose(el, 'rule-end', '13:00'); await choose(el, 'rule-level', 'off')
    await click(q(card, '[data-rc=rule-add]'))
    const want = mod.stepHour(fx4('status-v4-before').settings.hours, fx4('status-v4-before').settings.intensity, ['mon'], 12, -5)
    assert.deepEqual(want.schedule.find((r) => r.level === 'off'), { days: ['mon'], start: '12:00', end: '13:00', level: 'off' })
    assert.ok(texts(card, '[data-rule]').includes('Mon \u00b7 12\u20131 pm \u00b7 Off\u00d7'))
    assert.deepEqual(texts(el, '[data-rc=savebar-changes] li'), ['Mon 12\u20131 pm: Off'])
    // an end before the start is explained, and changes nothing
    await choose(el, 'rule-start', '15:00'); await choose(el, 'rule-end', '14:00')
    await click(q(card, '[data-rc=rule-add]'))
    assert.equal(q(card, '[data-rc=rule-note]').textContent, 'The end time needs to be after the start time.')
    await ruby(ctx)
    assert.deepEqual(ctx.calls.find((c) => c.path === '/preview').body.settings.intensity.schedule, want.schedule)   // exactly the strip's plan
    // removing a time
    const off = [...card.querySelectorAll('[data-rule]')].find((r) => /Off/.test(r.textContent))
    assert.equal(q(off, 'button').getAttribute('aria-label'), 'Remove this time: Mon \u00b7 12\u20131 pm \u00b7 Off')
    await click(q(off, 'button'))
    assert.ok(!texts(card, '[data-rule]').some((t) => /Off/.test(t)))
    assert.deepEqual(texts(card, '.rc-legend li'), ['Quiet hours (off)', 'Quiet', 'Balanced', 'Active', 'Close', 'Max'])
  } finally { await act(async () => root.unmount()); Date.now = realNow }
})

test('an older Ruby (v3 describe) still gets the v1-v3 page', async () => {
  const d3 = fx3('describe')
  const ctx = makeCtx({ '/state': { ok: true, plugin: 'ruby-controls', version: '0.4.0', contract: 'ruby-controls/v3',
    contract_sha256: d3.contract_sha256, scope: SCOPE, describe: d3, status: fx3('status-schedule-active') } })
  const { el, root } = await mount(ctx)
  try {
    assert.deepEqual(nav.places(el), [])                                // no tab bar: the one place is Home
    assert.equal(q(el, '[data-v4=true]'), null)
    assert.ok(q(el, 'section[aria-label="Max support hours"]'))
  } finally { await act(async () => root.unmount()) }
})

test('v4 contract shipped byte-identical, pinned in the backend and in the package list', () => {
  const ROOT = new URL('../../', import.meta.url)
  const doc = readFileSync(new URL('contract/controls-contract-v4.md', ROOT))
  assert.equal(createHash('sha256').update(doc).digest('hex'), DESC4.contract_sha256)
  const api = readFileSync(new URL('dashboard/plugin_api.py', ROOT), 'utf8')
  assert.match(api, new RegExp(`CONTRACT_V4_SHA256 = "${DESC4.contract_sha256}"`))
  assert.ok(readFileSync(new URL('scripts/package_files.txt', ROOT), 'utf8').split('\n').includes('contract/controls-contract-v4.md'))
})
