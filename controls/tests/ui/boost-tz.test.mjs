// Ruby Controls — timezone-correct "Until 22:00" / duration choices for temporary Max support (contract v2 unchanged).
// Ruby's rule (ruby/support_budget.validate): the boost ends on the same LOCAL date (bands timezone) as it
// starts, at a local wall time <= quiet_start, and lasts 15 min-8 h of REAL elapsed time. These tests check the
// offered choices against that rule on DST transition days, with fractional offsets, with a client timezone that
// differs from the bands timezone, with invalid zones/quiet bounds, and for drafts whose window ran out before review.
// Same harness as max-support.test.mjs (node:test + jsdom + the host Desktop's React; plugin.js unmodified).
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

const FIX2 = new URL('./fixtures/v2/', import.meta.url)
const fx2 = (n) => JSON.parse(readFileSync(new URL(n + '.json', FIX2), 'utf8'))
const DESC2 = fx2('describe')
const PREVIEW_BOOST = fx2('preview-boost')
const V2_SHA = '6e9b545151059e375b4d131c5a5f4a2471de33e4deb633dc30fd58102920378c'
const SCOPE = { state: 'ruby', profile: 'ruby', target: 'ruby' }
const descIn = (tz, quietStart) => {
  const d = JSON.parse(JSON.stringify(DESC2))
  d.bands_timezone = tz
  if (quietStart !== undefined) d.support_budget.quiet_start = quietStart
  return d
}
const state2 = (desc, status = 'status-absent') => ({ ok: true, plugin: 'ruby-controls', version: '0.2.0', contract: 'ruby-controls/v2',
  contract_sha256: V2_SHA, scope: SCOPE, describe: desc, status: fx2(status) })
const PREVIEW_OK = (body) => ({ ok: true, intent: 'n'.repeat(32), digest: PREVIEW_BOOST.digest, base_revision: body.base_revision,
  effects: PREVIEW_BOOST.effects, normalized: body.settings, target_profile: 'ruby' })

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
const byText = (el, text) => [...el.querySelectorAll('button')].find((b) => b.textContent.trim() === text)
const card = (el) => q(el, 'section[aria-label="Temporary Max support"]')
async function click(node) { await act(async () => { node.dispatchEvent(new window.MouseEvent('click', { bubbles: true })) }) }
async function pick(el, name, value) {
  await act(async () => {
    const s = q(el, `select[name=${name}]`)
    s.value = value
    s.dispatchEvent(new window.Event('change', { bubbles: true }))
  })
}
const realNow = Date.now
const atClock = (ms) => { Date.now = () => ms }
test.beforeEach(() => { sdk.host.state.profile.set('ruby'); sdk.host.state.viewport.set({ width: 1200, height: 900, narrow: false }); document.body.innerHTML = '' })
test.afterEach(() => { Date.now = realNow })

// ---------- independent oracle: Ruby's validate()/check_save() rule, evaluated with Intl in the bands zone ----------
const FMTS = new Map()
function wall(tz, ms) {
  if (!FMTS.has(tz)) FMTS.set(tz, new Intl.DateTimeFormat('en-US', { timeZone: tz, hourCycle: 'h23', year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit' }))
  const p = {}
  for (const x of FMTS.get(tz).formatToParts(new Date(ms))) p[x.type] = x.value
  const msPart = ((ms % 1000) + 1000) % 1000
  return { date: `${p.year}-${p.month}-${p.day}`, dayMs: ((Number(p.hour) % 24) * 3600 + Number(p.minute) * 60 + Number(p.second)) * 1000 + msPart,
    offset: Date.UTC(Number(p.year), Number(p.month) - 1, Number(p.day), Number(p.hour) % 24, Number(p.minute), Number(p.second)) + msPart - ms }
}
const qsMs = (qs) => { const [h, m] = qs.split(':').map(Number); return (h * 60 + m) * 60000 }
// Ruby accepts a boost [now, end] iff 15 min <= end-now <= 8 h and end is on now's local date at a wall time <= quiet_start.
function rubyAccepts(tz, qs, nowMs, endMs) {
  const d = endMs - nowMs
  if (d < 15 * 60000 || d > 480 * 60000) return false
  const a = wall(tz, nowMs), b = wall(tz, endMs)
  return a.date === b.date && b.dayMs <= qsMs(qs)
}
// Every instant whose local wall clock reads exactly <today> quiet_start (dense scan of the offsets around it).
function quietInstants(tz, qs, nowMs) {
  const today = wall(tz, nowMs).date
  const [y, mo, d] = today.split('-').map(Number)
  const W = Date.UTC(y, mo - 1, d) + qsMs(qs)
  const offs = new Set()
  for (let t = W - 48 * 3600e3; t <= W + 48 * 3600e3; t += 15 * 60000) offs.add(wall(tz, t).offset)
  return [...new Set([...offs].map((o) => W - o))].filter((t) => { const w = wall(tz, t); return w.date === today && w.dayMs === qsMs(qs) }).sort()
}
function checkAgainstRuby(desc, nowMs, label) {
  const tz = desc.bands_timezone
  const qs = desc.support_budget.quiet_start
  const r = mod.boostOptions(desc, nowMs)
  for (const o of r.options) {
    if (o.value === 'eod') continue
    const end = nowMs + o.minutes * 60000
    assert.equal(o.ok, rubyAccepts(tz, qs, nowMs, end), `${label}: ${o.value} min at ${new Date(nowMs).toISOString()} (${tz})`)
    if (o.ok) assert.equal(r.expiresFor(o.value), end, `${label}: ${o.value} min expiry`)
  }
  const eod = r.options.find((o) => o.value === 'eod')
  const hits = quietInstants(tz, qs, nowMs)
  const expectOk = hits.length === 1 && rubyAccepts(tz, qs, nowMs, hits[0])
  assert.equal(eod.ok, expectOk, `${label}: Until ${qs} at ${new Date(nowMs).toISOString()} (${tz}); instants ${hits.map((t) => new Date(t).toISOString())}`)
  if (expectOk) assert.equal(r.expiresFor('eod'), hits[0], `${label}: Until ${qs} must be the instant ${qs} occurs today`)
  if (hits.length !== 1) assert.equal(r.expiresFor('eod'), null, `${label}: no single ${qs} today -> no expiry is offered`)
  assert.equal(r.available, r.options.some((o) => o.ok))
}
// Local midnight-to-midnight of the given local date in tz, stepped.
function* localDay(tz, isoDate, stepMin) {
  const [y, mo, d] = isoDate.split('-').map(Number)
  for (let t = Date.UTC(y, mo - 1, d) - 15 * 3600e3; t <= Date.UTC(y, mo - 1, d) + 39 * 3600e3; t += stepMin * 60000) if (wall(tz, t).date === isoDate) yield t
}
function transitions(tz, y0, y1) {
  const out = []
  let t = Date.UTC(y0, 0, 1), o = wall(tz, t).offset
  for (; t < Date.UTC(y1 + 1, 0, 1); t += 86400e3) {
    const o2 = wall(tz, t + 86400e3).offset
    if (o2 !== o) {
      let a = t, b = t + 86400e3
      while (b - a > 60000) { const m = Math.floor((a + b) / 120000) * 60000; if (wall(tz, m).offset === o) a = m; else b = m }
      out.push(b)
      o = o2
    }
  }
  return out
}
const at = (desc, iso) => mod.boostOptions(desc, Date.parse(iso))
const okValues = (r) => r.options.filter((o) => o.ok).map((o) => o.value)
const NY = descIn('America/New_York')

// ---------- candidate domain: Ruby fixes bands_timezone = America/New_York (transitions at 02:00) ----------

test('NY spring-forward day 2026-03-08: windows and Until 22:00 are exact (EDT after 02:00)', () => {
  const early = at(NY, '2026-03-08T01:30:00-05:00')
  assert.deepEqual(okValues(early), ['30', '60', '120', '240', '480'])
  assert.equal(early.expiresFor('480'), Date.parse('2026-03-08T01:30:00-05:00') + 480 * 60000, '8 h of real time = 10:30 EDT')
  assert.equal(early.options.find((o) => o.value === 'eod').ok, false, '22:00 EDT is 19.5 h of real time away')
  const after = at(NY, '2026-03-08T14:00:00-04:00')
  assert.deepEqual(okValues(after), ['30', '60', '120', '240', '480', 'eod'])
  assert.equal(after.expiresFor('eod'), Date.parse('2026-03-08T22:00:00-04:00'))
  assert.equal(after.options.find((o) => o.value === 'eod').minutes, 480)
})

test('NY fall-back day 2026-11-01: both 01:30s and the afternoon give exact windows (EST after 02:00)', () => {
  for (const iso of ['2026-11-01T01:30:00-04:00', '2026-11-01T01:30:00-05:00']) {
    const r = at(NY, iso)
    assert.deepEqual(okValues(r), ['30', '60', '120', '240', '480'], iso)
    assert.equal(r.expiresFor('240'), Date.parse(iso) + 240 * 60000, iso)
  }
  const pm = at(NY, '2026-11-01T14:00:00-05:00')
  assert.equal(pm.expiresFor('eod'), Date.parse('2026-11-01T22:00:00-05:00'))
})

test('candidate domain proof: every 5 min of every NY transition day 2026-2030 offers exactly what Ruby accepts', () => {
  let n = 0
  for (const tr of transitions('America/New_York', 2026, 2030)) {
    for (const t of localDay('America/New_York', wall('America/New_York', tr).date, 5)) { checkAgainstRuby(NY, t, 'NY'); n++ }
  }
  assert.ok(n >= 10 * 280, `checked ${n} instants`)
})

// ---------- zones where a transition falls inside the 8 h before 22:00 (outside today's Ruby domain) ----------

test('Pacific/Easter fall-back at 22:00 -05 -> 21:00 -06 (2026-04-04): Until 22:00 is 22:00 -06, real durations', () => {
  const ez = descIn('Pacific/Easter')
  const a = at(ez, '2026-04-04T15:00:00-05:00')
  assert.equal(a.options.find((o) => o.value === '480').ok, true, '15:00 -05 + 8 h = 22:00 -06, which Ruby accepts')
  assert.equal(a.expiresFor('eod'), Date.parse('2026-04-04T22:00:00-06:00'))
  assert.equal(a.options.find((o) => o.value === 'eod').minutes, 480)
  const b = at(ez, '2026-04-04T16:00:00-05:00')
  assert.equal(b.expiresFor('eod'), Date.parse('2026-04-04T22:00:00-06:00'), 'not 21:00 -06 (the current-offset guess)')
  assert.equal(b.options.find((o) => o.value === 'eod').minutes, 420)
  const c = at(ez, '2026-04-04T21:40:00-05:00')
  assert.deepEqual(okValues(c), ['30', '60', 'eod'], '21:40 -05 + 1 h = 21:40 -06; until 22:00 -06 is 2 h 20 min away')
})

test('Pacific/Easter spring-forward 22:00 -06 -> 23:00 -05 (2026-09-05): 22:00 does not occur, Until 22:00 is refused', () => {
  const ez = descIn('Pacific/Easter')
  const r = at(ez, '2026-09-05T16:00:00-06:00')
  const eod = r.options.find((o) => o.value === 'eod')
  assert.equal(eod.ok, false)
  assert.match(eod.label, /22:00 does not occur today/)
  assert.equal(r.expiresFor('eod'), null)
  assert.deepEqual(okValues(r), ['30', '60', '120', '240'], '+4 h = 20:00 -06 is fine; +8 h = 01:00 -05 tomorrow is not')
  assert.equal(r.available, true)
})

test('every IANA zone, every transition day of 2026, every 15 min: offered choices equal what Ruby accepts', () => {
  let n = 0
  for (const tz of Intl.supportedValuesOf('timeZone')) {
    const desc = descIn(tz)
    for (const tr of transitions(tz, 2026, 2026)) {
      for (const t of localDay(tz, wall(tz, tr).date, 15)) { checkAgainstRuby(desc, t, 'all-zones'); n++ }
    }
  }
  assert.ok(n > 5000, `checked ${n} instants`)
})

test('ambiguous or missing quiet_start wall time is refused, never guessed (Cairo 23:30 twice, Nuuk 23:30 never)', () => {
  const cairo = at(descIn('Africa/Cairo', '23:30'), '2026-10-29T18:00:00+03:00')
  const ce = cairo.options.find((o) => o.value === 'eod')
  assert.equal(ce.ok, false)
  assert.match(ce.label, /23:30 occurs twice today/)
  assert.equal(cairo.expiresFor('eod'), null)
  assert.deepEqual(okValues(cairo), ['30', '60', '120', '240'], '+4 h = 22:00 +03 is unambiguous and before 23:30')
  const nuuk = at(descIn('America/Nuuk', '23:30'), '2026-03-28T18:00:00-02:00')
  assert.match(nuuk.options.find((o) => o.value === 'eod').label, /23:30 does not occur today/)
  assert.equal(nuuk.expiresFor('eod'), null)
})

// ---------- fractional offsets ----------

test('fractional offsets (+05:30, +05:45, +13:45, Lord Howe 30-min DST, Adelaide DST): Until 22:00 is local 22:00', () => {
  const cases = [
    ['Asia/Kolkata', '2026-11-23T15:00:00+05:30', '2026-11-23T22:00:00+05:30'],
    ['Asia/Kathmandu', '2026-11-23T15:00:00+05:45', '2026-11-23T22:00:00+05:45'],
    ['Pacific/Chatham', '2026-11-23T14:30:00+13:45', '2026-11-23T22:00:00+13:45'],
    ['Australia/Lord_Howe', '2026-04-05T14:00:00+10:30', '2026-04-05T22:00:00+10:30'],
    ['Australia/Lord_Howe', '2026-10-04T14:00:00+11:00', '2026-10-04T22:00:00+11:00'],
    ['Australia/Adelaide', '2026-10-04T14:00:00+10:30', '2026-10-04T22:00:00+10:30']
  ]
  for (const [tz, now, end] of cases) {
    const r = at(descIn(tz), now)
    assert.equal(r.expiresFor('eod'), Date.parse(end), `${tz} ${now}`)
    checkAgainstRuby(descIn(tz), Date.parse(now), tz)
  }
  // Lord Howe 01:30 on the fall-back day happens twice; 8 h later is 09:00/09:30 local, both offered and exact.
  for (const now of ['2026-04-05T01:45:00+11:00', '2026-04-05T01:45:00+10:30']) checkAgainstRuby(descIn('Australia/Lord_Howe'), Date.parse(now), 'LHI')
})

// ---------- the client's own timezone never enters the computation ----------

test('client timezone different from the bands timezone gives identical choices and expiries', () => {
  const cases = [[NY, '2026-03-08T14:00:00-04:00'], [NY, '2026-11-01T14:00:00-05:00'], [descIn('Pacific/Easter'), '2026-04-04T16:00:00-05:00'],
    [descIn('Pacific/Easter'), '2026-09-05T16:00:00-06:00'], [descIn('Asia/Kathmandu'), '2026-11-23T15:00:00+05:45']]
  const snap = () => cases.map(([d, iso]) => { const r = at(d, iso); return r.options.map((o) => [o.value, o.ok, o.ok ? r.expiresFor(o.value) : r.expiresFor(o.value)]) })
  const saved = process.env.TZ
  try {
    process.env.TZ = 'UTC'
    const base = snap()
    for (const tz of ['Pacific/Kiritimati', 'America/Los_Angeles', 'Asia/Kathmandu', 'Pacific/Easter', 'Europe/London']) {
      process.env.TZ = tz
      assert.equal(new Date(Date.UTC(2026, 0, 1)).getTimezoneOffset() || 0, (-Math.round(wall(tz, Date.UTC(2026, 0, 1)).offset / 60000)) || 0, `client TZ ${tz} took effect`)
      assert.deepEqual(snap(), base, `client TZ ${tz}`)
    }
  } finally {
    if (saved === undefined) delete process.env.TZ; else process.env.TZ = saved
  }
})

// ---------- invalid zones and quiet bounds ----------

test('invalid bands timezone or quiet_start: nothing is offered, the reason names the code, nothing throws', () => {
  for (const tz of ['Mars/Olympus', 'America/New York', '', undefined, null, 42]) {
    const r = mod.boostOptions(descIn(tz), Date.parse('2026-11-23T10:05:00-05:00'))
    assert.equal(r.available, false, String(tz))
    assert.ok(r.options.every((o) => !o.ok), String(tz))
    assert.match(r.why, /invalid_timezone/, String(tz))
    for (const o of r.options) assert.equal(r.expiresFor(o.value), null)
  }
  for (const qs of ['24:00', '7:00', '22', '22:60', 'late']) {
    const r = mod.boostOptions(descIn('America/New_York', qs), Date.parse('2026-11-23T10:05:00-05:00'))
    assert.equal(r.available, false, qs)
    assert.match(r.why, /invalid_quiet_start/, qs)
    assert.equal(r.expiresFor('60'), null)
  }
})

test('quiet and midnight bounds are exact to the millisecond (Ruby compares local wall time <= 22:00:00)', () => {
  const t = (iso, extra = 0) => mod.boostOptions(NY, Date.parse(iso) + extra)
  assert.equal(t('2026-11-23T13:59:59.999-05:00').options.find((o) => o.value === 'eod').ok, false, '8 h + 1 ms')
  const two = t('2026-11-23T14:00:00-05:00')
  assert.equal(two.options.find((o) => o.value === 'eod').ok, true)
  assert.equal(two.options.find((o) => o.value === '480').ok, true, 'ends exactly 22:00:00.000')
  const q = t('2026-11-23T21:45:00-05:00')
  assert.deepEqual(okValues(q), ['eod'])
  assert.equal(q.expiresFor('eod') - Date.parse('2026-11-23T21:45:00-05:00'), 15 * 60000)
  assert.equal(t('2026-11-23T21:45:00-05:00', 1).available, false, '15 min - 1 ms left')
  assert.equal(t('2026-11-23T21:00:00-05:00', 400).options.find((o) => o.value === '60').ok, false, '22:00:00.400 is past 22:00')
  assert.equal(t('2026-11-23T22:00:00-05:00').available, false)
  assert.equal(t('2026-11-23T23:59:00-05:00').available, false)
  const midnight = t('2026-11-23T00:00:00-05:00')
  assert.deepEqual(okValues(midnight), ['30', '60', '120', '240', '480'])
  assert.equal(mod.boostOptions(descIn('America/New_York', '00:00'), Date.parse('2026-11-23T00:00:00-05:00')).available, false, 'quiet_start 00:00 leaves no window')
  for (const v of ['30', '60', '120', '240', '480', 'eod']) assert.equal(t('2026-11-23T22:30:00-05:00').expiresFor(v), null, `no expiry for refused ${v}`)
})

// ---------- rendered: corrected expiry reaches the preview; expired drafts are refused before anything is sent ----------

test('rendered (client in Asia/Kathmandu, bands Pacific/Easter, fall-back day): previewed Until 22:00 is 22:00 -06', async () => {
  const saved = process.env.TZ
  process.env.TZ = 'Asia/Kathmandu'
  try {
    const ez = descIn('Pacific/Easter')
    atClock(Date.parse('2026-04-04T16:00:00-05:00'))
    const ctx = makeCtx({ '/state': state2(ez), '/preview': PREVIEW_OK })
    const { el } = await mount(ctx)
    await click(q(el, 'input[type=checkbox][name=boost_on]'))
    await pick(el, 'boost_duration', 'eod')
    assert.match(card(el).textContent, /Would end at/)
    await click(byText(el, 'Review changes'))
    const s = ctx.calls.find((c) => c.path === '/preview').body.settings
    assert.equal(Date.parse(s.support_boost.expires_at), Date.parse('2026-04-04T22:00:00-06:00'))
    assert.equal(Date.parse(s.support_boost.set_at), Date.parse('2026-04-04T16:00:00-05:00'))
    assert.ok(rubyAccepts('Pacific/Easter', '22:00', Date.parse(s.support_boost.set_at), Date.parse(s.support_boost.expires_at)))
  } finally {
    if (saved === undefined) delete process.env.TZ; else process.env.TZ = saved
  }
})

for (const [choice, later] of [['eod', '2026-11-23T21:50:00-05:00'], ['eod', '2026-11-23T22:05:00-05:00'], ['60', '2026-11-23T21:30:00-05:00']]) {
  test(`expired draft: ${choice} chosen at 21:00, reviewed at ${later.slice(11, 16)} -> refused clearly, nothing sent`, async () => {
    atClock(Date.parse('2026-11-23T21:00:00-05:00'))
    const ctx = makeCtx({ '/state': state2(NY), '/preview': PREVIEW_OK, '/commit': () => ({ ok: true, revision: 1, loaded: false }) })
    const { el } = await mount(ctx)
    await click(q(el, 'input[type=checkbox][name=boost_on]'))
    await pick(el, 'boost_duration', choice)
    atClock(Date.parse(later))
    await click(byText(el, 'Review changes'))
    assert.ok(!ctx.calls.some((c) => c.method === 'POST'), 'no preview or commit is sent for a window that is no longer possible')
    assert.equal(byText(el, 'Confirm save'), undefined)
    assert.match(el.textContent, /boost_window_unavailable/)
    assert.match(el.textContent, /no longer available/)
    assert.match(el.textContent, /Nothing was sent/)
  })
}

test('rendered invalid bands timezone: the page still renders, Max support is off with the reason', async () => {
  atClock(Date.parse('2026-11-23T10:05:00-05:00'))
  const { el } = await mount(makeCtx({ '/state': state2(descIn('Mars/Olympus')) }))
  assert.ok(card(el), 'Max support card rendered')
  assert.equal(q(el, 'input[type=checkbox][name=boost_on]').disabled, true)
  assert.match(card(el).textContent, /invalid_timezone/)
})
