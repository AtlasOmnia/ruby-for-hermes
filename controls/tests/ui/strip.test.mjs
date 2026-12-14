// Ruby Controls 0.4.0 — the day-by-hour strip compiler (pure helpers from plugin.js, unmodified). Round trip with
// rules made in the simple view, merging of adjacent equal hours, Off, greyed hours, and the per-hour words, which
// must equal Ruby's own preview (fixtures in tests/ui/fixtures/v4 are REAL outputs of the Ruby candidate entry).
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'

globalThis.IS_REACT_ACT_ENVIRONMENT = true
const mod = await import('../../desktop/plugin.js')
const fx = (n) => JSON.parse(readFileSync(new URL(`./fixtures/v4/${n}.json`, import.meta.url), 'utf8'))
const DAYS = mod.DAYS
const ALL = [...DAYS]
const WK = DAYS.slice(0, 5)
const hours = (s = '08:00', e = '22:00') => ({ timezone: 'America/New_York', days: Object.fromEntries(DAYS.map((d) => [d, { start: s, end: e }])), evening_from: '19:00', quiet_extra: [], busy_suppression: false })
const I = (schedule, dflt = 'close') => ({ default: dflt, schedule, custom: null })

test('14 hourly cells for 08:00-22:00; hours outside are greyed (null)', () => {
  const cells = mod.rowCells(hours(), I([]), WK)
  assert.equal(cells.filter((c) => c.level !== null).length, 14)
  assert.equal(cells[7].level, null)
  assert.equal(cells[8].level, 'close')
  assert.equal(cells[22].level, null)
})

test("example: Max 8-16, minus on 5 and 6 pm, Max again at 7 pm", () => {
  let it = I([{ days: ALL, start: '08:00', end: '22:00', level: 'max' }])
  for (const h of [17, 18]) for (let i = 0; i < 3; i++) it = mod.stepHour(hours(), it, WK, h, -1)   // max -> balanced
  assert.deepEqual(mod.rowCells(hours(), it, WK).slice(16, 20).map((c) => c.level), ['max', 'balanced', 'balanced', 'max'])
  // per day, adjacent equal hours merge first; identical segments then merge across days
  assert.deepEqual(it.schedule, [
    { days: WK, start: '08:00', end: '17:00', level: 'max' },
    { days: ['sat', 'sun'], start: '08:00', end: '22:00', level: 'max' },
    { days: WK, start: '17:00', end: '19:00', level: 'balanced' },
    { days: WK, start: '19:00', end: '22:00', level: 'max' }])
  assert.deepEqual(mod.daySummary(hours(), it, 'mon'), ['8 am\u20135 pm: Max', '5\u20137 pm: Balanced', '7\u201310 pm: Max'])
})

test('per-hour words equal Ruby preview words (real fixture)', () => {
  const pv = fx('preview-commute')
  const n = pv.normalized
  for (const d of DAYS) assert.deepEqual(mod.daySummary(n.hours, n.intensity, d), pv.effects.week[d], d)
})

test('round trip: simple-view rules show in the strip and compile back to the same plan', () => {
  const cases = [
    [],
    [{ days: ALL, start: '08:00', end: '22:00', level: 'max' }],
    [{ days: WK, start: '09:00', end: '12:00', level: 'quiet' }, { days: ['sat'], start: '10:00', end: '14:00', level: 'off' }],
    fx('preview-commute').normalized.intensity.schedule
  ]
  for (const sched of cases) {
    const it = I(sched)
    const g = mod.gridFromRules(hours(), it)
    const back = mod.rulesFromGrid(hours(), it.default, g)
    assert.deepEqual(mod.gridFromRules(hours(), I(back)), g)                    // same plan
    assert.deepEqual(mod.rulesFromGrid(hours(), it.default, mod.gridFromRules(hours(), I(back))), back)   // stable
    for (const d of DAYS) assert.deepEqual(mod.daySummary(hours(), I(back), d), mod.daySummary(hours(), it, d))
  }
  const one = I([{ days: ALL, start: '08:00', end: '22:00', level: 'max' }])
  assert.deepEqual(mod.canonRules(hours(), one), one.schedule)
})

test('cells equal to the default compile to no rule; Off is the bottom step; Max the top', () => {
  let it = I([])
  it = mod.stepHour(hours(), it, ['mon'], 10, +1)
  assert.deepEqual(it.schedule, [{ days: ['mon'], start: '10:00', end: '11:00', level: 'max' }])
  it = mod.stepHour(hours(), it, ['mon'], 10, +1)
  assert.equal(it.schedule[0].level, 'max')
  it = mod.stepHour(hours(), it, ['mon'], 10, -1)
  assert.deepEqual(it.schedule, [])
  for (let i = 0; i < 9; i++) it = mod.stepHour(hours(), it, ['mon'], 10, -1)
  assert.deepEqual(it.schedule, [{ days: ['mon'], start: '10:00', end: '11:00', level: 'off' }])
})

test('hours outside operation cannot be raised; half-hour edges are clipped to the hours', () => {
  const h = hours('08:30', '21:30')
  let it = mod.stepHour(h, I([]), ['mon'], 7, +1)
  assert.deepEqual(it.schedule, [])
  it = mod.stepHour(h, I([]), ['mon'], 8, +1)
  it = mod.stepHour(h, it, ['mon'], 21, +1)
  assert.deepEqual(it.schedule, [{ days: ['mon'], start: '08:30', end: '09:00', level: 'max' }, { days: ['mon'], start: '21:00', end: '21:30', level: 'max' }])
})

test('an off day has no cells; per-day view needed when weekdays differ', () => {
  const h = hours(); h.days.sun = 'off'
  assert.ok(mod.rowCells(h, I([]), ['sun']).every((c) => c.level === null))
  assert.equal(mod.needsPerDay(h, I([])), true)
  assert.equal(mod.needsPerDay(hours(), I([{ days: WK, start: '17:00', end: '19:00', level: 'balanced' }])), false)
  assert.equal(mod.needsPerDay(hours(), I([{ days: ['mon'], start: '17:00', end: '19:00', level: 'balanced' }])), true)
})

test('clock words', () => {
  assert.equal(mod.rangeText(17 * 60, 19 * 60), '5\u20137 pm')
  assert.equal(mod.rangeText(8 * 60, 17 * 60), '8 am\u20135 pm')
  assert.equal(mod.rangeText(21 * 60 + 30, 1440), '9:30 pm\u2013midnight')
})

// A press touches only the pressed hour of the pressed days. Half-hour edges elsewhere (a rule
// ending 21:30, a rule starting 08:30, hours edges on :30) survive unchanged, on every other day and hour.
const changedHalves = (h, a, b) => {
  const ga = mod.gridFromRules(h, a); const gb = mod.gridFromRules(h, b); const out = []
  for (const d of DAYS) for (let i = 0; i < 48; i++) if (ga[d][i] !== gb[d][i]) out.push(`${d}@${i}`)
  return out
}

test("probe: Monday noon minus keeps 'Max until 9:30 pm' on every other day", () => {
  const h = hours('08:00', '22:00')
  const it = I([{ days: ALL, start: '08:00', end: '21:30', level: 'max' }])
  const tue = ['8 am\u20139:30 pm: Max', '9:30\u201310 pm: Close']
  assert.deepEqual(mod.daySummary(h, it, 'tue'), tue)
  const after = mod.stepHour(h, it, ['mon'], 12, -1)
  for (const d of DAYS.slice(1)) assert.deepEqual(mod.daySummary(h, after, d), tue, d)
  assert.deepEqual(mod.daySummary(h, after, 'mon'), ['8 am\u201312 pm: Max', '12\u20131 pm: Close', '1\u20139:30 pm: Max', '9:30\u201310 pm: Close'])
  assert.deepEqual(changedHalves(h, it, after), ['mon@24', 'mon@25'])
  // pressing back restores the original plan exactly (same rules, not just the same words)
  assert.deepEqual(mod.stepHour(h, after, ['mon'], 12, +1).schedule, it.schedule)
})

test("probe: a rule starting 08:30 keeps its first half hour after an unrelated press", () => {
  const h = hours('08:00', '22:00')
  const it = I([{ days: ALL, start: '08:30', end: '12:00', level: 'max' }])
  assert.deepEqual(mod.canonRules(h, it), it.schedule)
  const after = mod.stepHour(h, it, ['mon'], 15, +1)
  for (const d of DAYS.slice(1)) assert.deepEqual(mod.daySummary(h, after, d), mod.daySummary(h, it, d), d)
  assert.deepEqual(changedHalves(h, it, after), ['mon@30', 'mon@31'])
})

test('every press on every hour of every row changes only that hour (half-hour edges in hours and rules)', () => {
  const h = hours('08:30', '21:30'); h.days.sat = { start: '09:00', end: '22:00' }; h.days.sun = 'off'
  const it = I([{ days: WK, start: '08:30', end: '10:30', level: 'max' }, { days: ['sat'], start: '12:30', end: '21:30', level: 'balanced' },
    { days: WK, start: '17:00', end: '19:30', level: 'quiet' }])
  for (const [days, label] of [[WK, 'wk'], [['sat', 'sun'], 'we'], [['wed'], 'wed']]) {
    for (let hr = 0; hr < 24; hr++) {
      for (const delta of [-1, 1]) {
        const after = mod.stepHour(h, it, days, hr, delta)
        for (const c of changedHalves(h, it, after)) {
          const [d, i] = c.split('@')
          assert.ok(days.includes(d) && Math.floor(Number(i) / 2) === hr, `${label} h${hr} ${delta}: ${c}`)
        }
      }
    }
  }
})

test('a mixed hour (rule edge on :30) shows its first half and a press sets the whole hour', () => {
  const h = hours('08:00', '22:00')
  const it = I([{ days: ALL, start: '08:00', end: '21:30', level: 'max' }])
  const c = mod.rowCells(h, it, ['mon'])[21]
  assert.deepEqual([c.level, c.mixed], ['max', true])
  const after = mod.stepHour(h, it, ['mon'], 21, -1)       // shown Max -> Close for 21:00-22:00
  assert.deepEqual(mod.daySummary(h, after, 'mon'), ['8 am\u20139 pm: Max', '9\u201310 pm: Close'])
})

