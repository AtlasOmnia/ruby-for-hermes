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
async function mount(ctx) {
  const el = document.createElement('div')
  document.body.appendChild(el)
  const root = createRoot(el)
  await act(async () => { root.render(React.createElement(mod.ControlsPage, { ctx })) })
  await act(async () => { await new Promise((r) => setTimeout(r, 0)) })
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

test('fixtures are real Ruby v4 output', () => {
  assert.match(readFileSync(new URL('./fixtures/v4/SOURCE.txt', import.meta.url), 'utf8'), /describe contract ruby-controls\/v4/)
  assert.ok(mod.isV4(DESC4))
  assert.deepEqual(DESC4.levels, ['quiet', 'balanced', 'active', 'close', 'max'])
})

test("a typical v3 file shows in the new layout: Close, Every day 8-22 Max, hours 8-22", async () => {
  atClock('2026-12-07T07:30:00-05:00')
  const { el, root } = await mount(makeCtx({ '/state': state4('status-v3') }))
  try {
    assert.ok(q(el, '[data-v4=true]'))
    assert.equal(q(el, 'input[name=level]').value, '3')
    assert.match(q(el, '.rc-level-text').textContent, /^Close: looks every 30 min, up to 12 texts a weekday/)
    assert.match(q(el, '[data-rule="0"]').textContent, /Every day 08:00\u201322:00 Max/)
    assert.equal(q(el, 'select[name="start-Weekdays"]').value, '08:00')
    assert.equal(q(el, 'select[name="end-Weekends"]').value, '22:00')
    assert.match(el.textContent, /Time zone: America\/New_York/)
    assert.match(el.textContent, /stores them in the new format/)
    assert.ok(byText(el, 'Review changes') && !byText(el, 'Review changes').disabled)
  } finally { await act(async () => root.unmount()); Date.now = realNow }
})

test('Right now line: Max until 10 pm, texts and next look, all in Ruby time', async () => {
  atClock('2026-12-07T10:05:00-05:00')
  const { el, root } = await mount(makeCtx({ '/state': state4('status-v4-active') }))
  try {
    const t = q(el, '.rc-now').textContent
    assert.match(t, /^Right now: Max until 22:00/)
    assert.match(t, /0 of 16 texts today/)
    assert.match(t, /next look 10:30/)
  } finally { await act(async () => root.unmount()); Date.now = realNow }
})

test('after the end of hours Ruby is quiet until the next start (decision 2: one end time)', async () => {
  atClock('2026-12-07T22:10:00-05:00')
  const { el, root } = await mount(makeCtx({ '/state': state4('status-v4-after') }))
  try {
    assert.match(q(el, '.rc-now').textContent, /outside Ruby\u2019s hours \u2014 back at 08:00 tomorrow/)
  } finally { await act(async () => root.unmount()); Date.now = realNow }
})

test('hour strip: minus on 5 and 6 pm for weekdays -> Review sends rules -> Ruby words -> Confirm', async () => {
  atClock('2026-12-07T07:30:00-05:00')
  const pv = fx4('preview-commute')
  const ctx = makeCtx({ '/state': state4('status-v4-before'),
    '/preview': () => ({ ok: true, intent: 'i'.repeat(32), digest: pv.digest, normalized: pv.normalized, effects: pv.effects, base_revision: 2 }),
    '/commit': { ok: true, revision: 3, digest: pv.digest } })
  const { el, root } = await mount(ctx)
  try {
    const strip = q(el, 'section[aria-label="Day by hour"]')
    const row = q(strip, '[data-row="Weekdays"]')
    assert.equal(row.querySelectorAll('.rc-cell:not([data-level=outside])').length, 14)
    for (const h of [17, 18]) for (let i = 0; i < 3; i++) await click(q(row, `[data-hour="${h}"] button[aria-label$="down"]`))
    assert.equal(q(row, '[data-hour="17"]').dataset.level, 'balanced')
    assert.match(q(strip, '.rc-strip-summary').textContent, /Weekdays: 8 am\u20135 pm: Max \u00b7 5\u20137 pm: Balanced \u00b7 7\u201310 pm: Max/)
    assert.equal(q(row, '[data-hour="7"]').dataset.level, 'outside')   // greyed: outside Ruby's hours
    assert.equal(q(row, '[data-hour="7"] button[aria-label$="up"]').disabled, true)   // cannot be raised
    await click(byText(el, 'Review changes'))
    const sent = ctx.calls.find((c) => c.path === '/preview').body.settings
    assert.equal(sent.schema, 'ruby-controls/v4')
    assert.deepEqual(sent.intensity.schedule.find((r) => r.level === 'balanced'), { days: ['mon', 'tue', 'wed', 'thu', 'fri'], start: '17:00', end: '19:00', level: 'balanced' })
    const dlg = q(el, '[role=alertdialog]')
    assert.match(dlg.textContent, /Mon: 8 am\u20135 pm: Max \u00b7 5\u20137 pm: Balanced \u00b7 7\u201310 pm: Max/)
    assert.match(dlg.textContent, /Max: at most 16 per weekday, 8 per weekend day, 4 per hour, at least 20 min apart/)
    await click(byText(el, 'Confirm'))
    const c = ctx.calls.find((x) => x.path === '/commit').body
    assert.equal(c.digest, pv.digest)
    assert.match(el.textContent, /Saved rev 3/)
  } finally { await act(async () => root.unmount()); Date.now = realNow }
})

test("Ruby's refusal is shown with its fixed code (a level outside the hours)", async () => {
  atClock('2026-12-07T07:30:00-05:00')
  const r = fx4('preview-outside-hours')
  const ctx = makeCtx({ '/state': state4('status-v4-before'), '/preview': new Error(`400: ${JSON.stringify(r)}`) })
  const { el, root } = await mount(ctx)
  try {
    await click(byText(el, 'Set each day separately'))
    await click(byText(el, 'Review changes'))
    assert.match(el.textContent, /Not saved: invalid:intensity_outside_hours/)
    assert.equal(ctx.calls.filter((x) => x.path === '/commit').length, 0)
  } finally { await act(async () => root.unmount()); Date.now = realNow }
})

test('Just for now: Max for 2 hours becomes the one override; Pause takes a length', async () => {
  atClock('2026-12-07T10:05:00-05:00')
  const pv = fx4('preview-v4')
  const ctx = makeCtx({ '/state': state4('status-v4-active'),
    '/preview': () => ({ ok: true, intent: 'i'.repeat(32), digest: pv.digest, normalized: pv.normalized, effects: pv.effects, base_revision: 2 }),
    '/control/intent': (b) => ({ ok: true, intent: 'c'.repeat(32), action: b.action }),
    '/control': { ok: true, action: 'pause', outcome: 'hold_set', expires_at: '2026-12-07T13:05:00-05:00', stop: false } })
  const { el, root } = await mount(ctx)
  try {
    await choose(el, 'jn-level', 'max')
    await choose(el, 'jn-minutes', '120')
    await click(byText(el, 'Choose'))
    await click(byText(el, 'Review changes'))
    const o = ctx.calls.find((c) => c.path === '/preview').body.settings.override
    assert.equal(o.level, 'max')
    assert.equal(Date.parse(o.expires_at) - Date.parse(o.set_at), 2 * 3600 * 1000)
    await choose(el, 'pause-hours', '3')
    await click(byText(el, 'Pause'))
    assert.ok(!ctx.calls.some((c) => c.path === '/control/intent'))   // Pause asks first
    await click(byText(el, 'Confirm pause'))
    const it = ctx.calls.find((c) => c.path === '/control/intent').body
    assert.deepEqual([it.action, it.hours], ['pause', 3])
    assert.match(el.textContent, /Paused until 13:05/)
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
    assert.match(q(el, 'section[aria-label="Just for now"]').textContent, /Quiet until 15:00/)
    await click(byText(el, 'Review changes'))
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
      assert.equal(byText(el, 'Review changes').disabled, true)
      assert.equal(ctx.calls.filter((c) => c.path === '/preview').length, 0)
    } finally { await act(async () => root.unmount()) }
  }
  Date.now = realNow
})

test('during an Off hour, Right now says quiet until the Off hour ends', async () => {
  atClock('2026-12-07T12:15:00-05:00')
  const s4 = state4('status-v4-active')
  s4.status.v4 = { ...s4.status.v4, level: 'off', source: 'schedule', off_now: true, hours_open: false, until: '2026-12-07T13:00:00-05:00' }
  const { el, root } = await mount(makeCtx({ '/state': s4 }))
  try {
    assert.match(q(el, '.rc-now').textContent, /^Right now: an Off hour \u2014 quiet until 13:00\./)
  } finally { await act(async () => root.unmount()); Date.now = realNow }
})

test('an older Ruby (v3 describe) still gets the v1-v3 page', async () => {
  const d3 = fx3('describe')
  const ctx = makeCtx({ '/state': { ok: true, plugin: 'ruby-controls', version: '0.4.0', contract: 'ruby-controls/v3',
    contract_sha256: d3.contract_sha256, scope: SCOPE, describe: d3, status: fx3('status-schedule-active') } })
  const { el, root } = await mount(ctx)
  try {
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
