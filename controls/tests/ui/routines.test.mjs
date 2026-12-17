// Ruby Controls — Goals & routines > Routines (Beta 7, wave 2): the plain layout ("Your routines", "Add a routine"
// from Ruby's own recipe list) and pause / resume in ONE press through the exported ROUTINE_ONE_PRESS list.
// One press still means: Ruby's preview first, and the commit only when that preview is usable and in time. A refused,
// unusable or late preview, a lost connection or a newer revision sends no commit: the page shows the result and waits.
// Create / edit / remove keep their confirm next to the control (their lifecycle tests are in ideas.test.mjs).
// Backend data: tests/ui/fixtures/v5/status.json (REAL Ruby v5 output) + tests/ui/fixtures/ideas/engine-v1.json
// (a CONTRACT DOUBLE of the engine's extra ideas fields).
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
const sdk = await import('@hermes/plugin-sdk')
const { act } = React
const nav = await import('./nav.mjs')

const read = (u) => JSON.parse(readFileSync(u, 'utf8'))
const fx = (n) => read(new URL(`./fixtures/v5/${n}.json`, import.meta.url))
const ENGINE = read(new URL('./fixtures/ideas/engine-v1.json', import.meta.url))
const SOURCE = readFileSync(new URL('../../desktop/plugin.js', import.meta.url), 'utf8')
const SCOPE = { state: 'ruby', profile: 'ruby', target: 'ruby' }
const DESC5 = fx('describe')
const DESC4 = fx('../v4/describe')
const state4 = { ok: true, plugin: 'ruby-controls', version: '0.5.0', contract: 'ruby-controls/v4', contract_sha256: DESC4.contract_sha256,
  scope: SCOPE, describe: DESC4, status: fx('../v4/status-v4-after') }
const clone = (v) => JSON.parse(JSON.stringify(v))

function engineIdeas(over = {}) {
  const st = fx('status')
  const { _note, ...extra } = clone(ENGINE)
  return { ...st.ideas, ...extra, ...over }
}
// The two fixture routines with one of them switched: what Ruby reports after a pause / resume it accepted.
const withEnabled = (id, enabled, revision) => engineIdeas({ revision, routines: clone(ENGINE.routines).map((r) => (r.id === id ? { ...r, enabled } : r)) })
function v5state(ideas) {
  const st = fx('status')
  st.ideas = ideas
  return { ok: true, plugin: 'ruby-controls', version: '0.5.0', scope: SCOPE,
    v5: { ok: true, contract: 'ruby-controls/v5', contract_sha256: DESC5.contract_sha256, describe: DESC5, status: st } }
}

function makeCtx(script = {}) {
  const calls = []
  const ctx = {
    source: 'plugin:ruby-controls', calls, register: () => () => {}, registerMany: () => () => {}, onDispose: () => {},
    setInterval: (f) => { ctx.poll = f; return () => {} },
    setTimeout: (f, ms) => { const t = setTimeout(f, ms); if (t.unref) t.unref(); return () => clearTimeout(t) },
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
const settle = async () => { await act(async () => { await new Promise((r) => setTimeout(r, 0)) }) }
async function open(script) {
  const ctx = makeCtx({ '/state': state4, ...script })
  const el = document.createElement('div')
  document.body.appendChild(el)
  const root = createRoot(el)
  await act(async () => { root.render(React.createElement(mod.ControlsRoot, { ctx })) })
  await settle(); await settle()
  await nav.openPlace(el, 'helps', 'routines')
  return { ctx, el }
}
const buttons = (n) => [...n.querySelectorAll('button')]
const byText = (n, t) => buttons(n).find((b) => b.textContent.trim() === t)
async function click(n) { assert.ok(n, 'element to click exists'); await act(async () => { n.dispatchEvent(new window.MouseEvent('click', { bubbles: true })) }); await settle() }
async function type(n, v) {
  const proto = n.tagName === 'TEXTAREA' ? window.HTMLTextAreaElement.prototype : n.tagName === 'SELECT' ? window.HTMLSelectElement.prototype : window.HTMLInputElement.prototype
  Object.getOwnPropertyDescriptor(proto, 'value').set.call(n, v)
  await act(async () => { n.dispatchEvent(new window.Event(n.tagName === 'SELECT' ? 'change' : 'input', { bubbles: true })) })
}
const none = (x, msg) => assert.ok(!x, msg || 'expected no element')
const routine = (el, id) => el.querySelector(`[data-routine="${id}"]`)
const toggle = (el, id) => routine(el, id).querySelector('[role=switch]')
const box = (n) => n.querySelector('[data-rc^="confirm-routine-"]')
const yes = (n) => { const b = box(n); return b ? b.querySelector('[data-rc=confirm-yes]') : null }
const no = (n) => { const b = box(n); return b ? b.querySelector('[data-rc=confirm-no]') : null }
const msgs = (n, tone) => [...n.querySelectorAll(`[data-rc=routine-msg]${tone ? `[data-tone=${tone}]` : ''}`)]
const msgText = (m) => m.querySelector('[data-rc=msg-text]').textContent
const msgCode = (m) => { const c = m.querySelector('[data-rc=code] code'); return c ? c.textContent : null }
const ideasCalls = (ctx) => ctx.calls.filter((c) => c.path.startsWith('/ideas/'))
const okPreview = (n = 'a', over = {}) => ({ ok: true, intent: n.repeat(32), digest: n.repeat(64), expires_in_s: 300, effects: ['Ruby stops running it until you turn it back on.'], ...over })
const PAUSE = { target_profile: 'ruby', base_revision: 'r-0007', op: { action: 'pause', id: 'rt-morning-1' } }
const RESUME = { target_profile: 'ruby', base_revision: 'r-0007', op: { action: 'resume', id: 'rt-custom-2' } }

test.beforeEach(() => { sdk.host.state.profile.set('ruby'); document.body.innerHTML = '' })

// ---------------- the one-press list ----------------

test('ROUTINE_ONE_PRESS: one exported list, exactly pause and resume, consulted in one place', () => {
  assert.deepEqual(mod.ROUTINE_ONE_PRESS, ['pause', 'resume'])
  // Review 4: it is the routines part of the ONE list (SPEC rule C), not a second list, and it cannot be changed at run time.
  assert.equal(mod.ROUTINE_ONE_PRESS, mod.ONE_PRESS.ideas, 'an alias of ONE_PRESS.ideas')
  assert.deepEqual(Object.keys(mod.ONE_PRESS), ['goals', 'ideas'])
  assert.ok(Object.isFrozen(mod.ONE_PRESS) && Object.isFrozen(mod.ONE_PRESS.ideas) && Object.isFrozen(mod.ROUTINE_ONE_PRESS))
  assert.throws(() => { mod.ROUTINE_ONE_PRESS.push('remove') }, TypeError)
  assert.equal(SOURCE.split("onePress('ideas',").length - 1, 1, 'the page decides "one press or confirm" for routines in exactly one place')
  assert.equal(SOURCE.split('ROUTINE_ONE_PRESS').filter((_, i) => i > 0).every((rest) => !rest.startsWith('.includes(') && !rest.startsWith('.indexOf(')), true, 'nothing decides from the alias')
  for (const a of ['pause', 'resume']) assert.equal(mod.onePress('ideas', { op: { action: a, id: 'x' } }), true, a)
  for (const a of ['create', 'edit', 'remove', undefined]) assert.equal(mod.onePress('ideas', { op: { action: a, id: 'x' } }), false, `${a} keeps its confirm`)
  assert.equal(mod.onePress('ideas', { op: { op: 'pause' } }), false, 'a goals-shaped body is not a routine action')
  assert.equal(mod.onePress('ideas', { op: { action: 'pause' } }, { goals: mod.ONE_PRESS.goals, ideas: ['resume'] }), false, 'the list can be handed in')
})

// ---------------- layout and wording ----------------

test('layout: "Your routines" and "Add a routine" (Ruby\u2019s own recipe list) as cards with h2 titles; no hero, no header row', async () => {
  const { el, ctx } = await open({ '/v5/state': v5state(engineIdeas()) })
  const page = el.querySelector('[data-rc=routines]')
  assert.ok(page)
  assert.deepEqual([...page.querySelectorAll('section.rc-card')].map((s) => [s.getAttribute('aria-label'), s.querySelector('h2').textContent]),
    [['Your routines', 'Your routines'], ['Add a routine', 'Add a routine'], ['Ask Ruby in chat', 'Ask Ruby in chat']])
  none(page.querySelector('h1')); none(page.querySelector('.rc-head')); none(page.querySelector('.rc-ideas-hero'))
  // Add a routine: exactly the recipes Ruby says it can run (capabilities), in Ruby's catalog order, then the custom one
  const add = page.querySelector('section[aria-label="Add a routine"]')
  assert.deepEqual([...add.querySelectorAll('[data-idea]')].map((n) => n.dataset.idea), ['morning-plan', 'habit-nudge', 'savings-check-in', 'custom'])
  for (const n of add.querySelectorAll('[data-idea]')) assert.equal(n.querySelector('[data-rc=capability]').textContent, ENGINE.capabilities[n.dataset.idea], 'Ruby\u2019s own words')
  assert.match(add.textContent, /nothing starts until you turn it on/)
  // each routine: a real switch named after it, the schedule on a 12-hour clock, Edit and Remove
  for (const r of ENGINE.routines) {
    const row = routine(el, r.id)
    const sw = toggle(el, r.id)
    assert.equal(sw.tagName, 'BUTTON')
    assert.deepEqual([sw.getAttribute('role'), sw.getAttribute('aria-checked'), sw.getAttribute('aria-label')], ['switch', String(r.enabled), r.title])
    assert.match(row.querySelector('.rc-sched').textContent, /^(Weekdays|Every \w+) at \d{1,2}(:\d{2})? (am|pm)( \u00b7 paused)?$/)
    assert.ok(byText(row, 'Edit')); assert.ok(byText(row, 'Remove'))
  }
  // nothing technical on the main screen: no revision, no routine ids
  for (const hidden of ['r-0007', 'rt-morning-1', 'rt-custom-2']) assert.ok(!page.textContent.includes(hidden), hidden)
  assert.deepEqual(ideasCalls(ctx), [])
})

// ---------------- repair rb 6 and 7: names, the count line, times ----------------

test('drive 15: a routine row says its name once; its kind is added only when that says something else', async () => {
  const { el } = await open({ '/v5/state': v5state(engineIdeas()) })
  const texts = (id) => [...routine(el, id).querySelector('.rc-b2-text').children].map((n) => n.textContent)
  assert.deepEqual(texts('rt-morning-1'), ['Morning plan', 'Weekdays at 7:30 am'], '"Morning plan" is not repeated as the kind')
  assert.deepEqual(texts('rt-custom-2'), ['Sunday reflection', 'Every Sunday at 6 pm \u00b7 paused', 'Your own check-in'], 'a kind that differs from the name is still shown')
  // A routine renamed away from its recipe shows the recipe as its kind.
  document.body.innerHTML = ''
  const renamed = engineIdeas()
  renamed.routines[0].title = 'Start of day'
  const { el: el2 } = await open({ '/v5/state': v5state(renamed) })
  assert.deepEqual([...routine(el2, 'rt-morning-1').querySelector('.rc-b2-text').children].map((n) => n.textContent), ['Start of day', 'Weekdays at 7:30 am', 'Morning plan'])
})

test('drive 15: the count above the list is a sentence, never a lone "1 on"', async () => {
  assert.deepEqual([[1, 1], [0, 1], [2, 2], [0, 2], [1, 2], [3, 3], [0, 3], [2, 3], [1, 3], [5, 12]].map(([on, total]) => mod.routineCountsText(on, total)), [
    'Your routine is on.', 'Your routine is paused.', 'Both of your routines are on.', 'Both of your routines are paused.', '1 of your 2 routines is on; 1 is paused.',
    'All 3 of your routines are on.', 'All 3 of your routines are paused.', '2 of your 3 routines are on; 1 is paused.', '1 of your 3 routines is on; 2 are paused.', '5 of your 12 routines are on; 7 are paused.'])
  const one = engineIdeas()
  one.routines = [one.routines[0]]
  const { el } = await open({ '/v5/state': v5state(one) })
  assert.equal(el.querySelector('[data-rc=routine-counts]').textContent, 'Your routine is on.')
  assert.doesNotMatch(el.querySelector('[data-rc=your-routines]').textContent, /\b1 on\b/)
})

test('review F8: Routines writes times the way the other places do (7:30 am), never "07:30 AM" or a weekday stamp', async () => {
  const realNow = Date.now
  const at = new Date(2026, 11, 12, 7, 30)   // 7:30 in the morning on this computer's clock, whatever its zone
  Date.now = () => new Date(2026, 11, 12, 15, 0).getTime()
  try {
    const ideas = engineIdeas()
    ideas.routines[0].last_run = at.toISOString()
    ideas.routines[1] = { ...ideas.routines[1], last_run: new Date(2026, 11, 6, 18, 0).toISOString(), last_result_withheld: true }
    ideas.routines.push({ ...ideas.routines[0], id: 'rt-third-3', title: 'Third', last_result: null, last_run: new Date(2025, 0, 2, 9, 5).toISOString() })
    const { el } = await open({ '/v5/state': v5state(ideas) })
    assert.equal(routine(el, 'rt-morning-1').querySelector('.rc-result-head').textContent, 'Latest result \u00b7 7:30 am')
    assert.match(routine(el, 'rt-custom-2').querySelector('[data-rc=withheld]').textContent, /\(ran Dec 6, 6 pm\)\.$/)
    assert.equal(routine(el, 'rt-third-3').querySelector('[data-rc=result] .rc-muted').textContent, 'Last ran Jan 2, 2025, 9:05 am; no result recorded.')
    for (const n of el.querySelectorAll('[data-rc=result]')) assert.doesNotMatch(n.textContent, /\d\d:\d\d [AP]M|\b(Mon|Tue|Wed|Thu|Fri|Sat|Sun) \d/, n.textContent)
    for (const h of [...el.querySelectorAll('.rc-result-head')].map((n) => n.textContent).filter((x) => /\d/.test(x))) assert.match(h, /\b\d{1,2}(:\d\d)? (am|pm)\b/, `"${h}" is in the 12-hour form`)
  } finally { Date.now = realNow }
})

test('drive 6: accessible names use the new words: the region is "Ruby Routines", rows are routines, nothing is called an Idea', async () => {
  const { el } = await open({ '/v5/state': v5state(engineIdeas()) })
  assert.ok(el.querySelector('.rc[role=region][aria-label="Ruby Routines"]'))
  assert.deepEqual([...el.querySelectorAll('[data-rc=your-routines] [role=group]')].map((n) => n.getAttribute('aria-label')), ['Routine Morning plan', 'Routine Sunday reflection'])
  assert.deepEqual([...el.querySelectorAll('[data-rc=add-routine] [role=group]')].map((n) => n.getAttribute('aria-label')),
    ['Routine you can add: Morning plan', 'Routine you can add: Habit nudge', 'Routine you can add: Savings check-in', 'Routine you can add: Your own check-in'])
  const names = [...el.querySelectorAll('[aria-label]')].map((n) => n.getAttribute('aria-label'))
  for (const n of names) assert.doesNotMatch(n, /\bIdeas?\b/, n)
  assert.equal(new Set(names.filter((n) => /^Routine /.test(n))).size, names.filter((n) => /^Routine /.test(n)).length, 'no two groups share a name')
  // The read-only page (a Ruby without the routine engine) too.
  document.body.innerHTML = ''
  const { el: ro } = await open({ '/v5/state': v5state(fx('status').ideas) })
  assert.ok(ro.querySelector('.rc[role=region][aria-label="Ruby Routines"] [data-rc=routines-readonly]'))
  const roNames = [...ro.querySelectorAll('[data-rc=routines-readonly] [role=group]')].map((n) => n.getAttribute('aria-label'))
  assert.ok(roNames.length > 0 && roNames.every((n) => /^Routine to set up in chat: /.test(n)), roNames.join(' | '))
})

test('other scheduled jobs (job names) sit under a closed "Technical details" disclosure, not on the main screen', async () => {
  const { el } = await open({ '/v5/state': v5state(engineIdeas({ installed: [{ name: '[ruby] Idea \u00b7 morning', state: 'ok', red: false, last_run_at: '2026-12-12T12:30:00+00:00' }] })) })
  const d = el.querySelector('details[data-rc=routine-jobs]')
  assert.ok(d)
  assert.equal(d.open, false)
  assert.equal(d.querySelector('summary').textContent, 'Technical details')
  assert.match(d.textContent, /\[ruby\] Idea \u00b7 morning: ok/)
  assert.ok(![...el.querySelectorAll('section.rc-card')].some((s) => s.textContent.includes('[ruby] Idea')), 'not inside a card')
})

test('Ruby reports no routines at all: one plain sentence, the code under Technical details, no controls', async () => {
  const { el, ctx } = await open({ '/v5/state': v5state(null) })
  const m = el.querySelector('[data-rc=routines-unknown]')
  assert.equal(m.querySelector('span').textContent, 'Ruby did not report its routines, so none can be shown here.')
  assert.equal(m.querySelector('[data-rc=code] code').textContent, 'not_reported')
  none(el.querySelector('[data-rc=routines-unknown] button')); none(el.querySelector('[data-routine]'))
  assert.deepEqual(ideasCalls(ctx), [])
})

// ---------------- pause / resume: one press ----------------

test('pause in one press: preview (exact body), then commit with that preview\u2019s intent+digest, then one refresh; no confirm box', async () => {
  let ideas = engineIdeas()
  let release
  const { ctx, el } = await open({ '/v5/state': () => v5state(ideas), '/ideas/preview': okPreview('p'),
    '/ideas/commit': () => new Promise((r) => { release = () => { ideas = withEnabled('rt-morning-1', false, 'r-0008'); r({ ok: true }) } }) })
  const from = ctx.calls.length
  await click(toggle(el, 'rt-morning-1'))
  // the commit is already on its way: nobody was asked to confirm
  assert.deepEqual(ctx.calls.slice(from), [
    { path: '/ideas/preview', method: 'POST', body: PAUSE },
    { path: '/ideas/commit', method: 'POST', body: { ...PAUSE, intent: 'p'.repeat(32), digest: 'p'.repeat(64) } }])
  none(box(el))
  assert.ok(buttons(el.querySelector('[data-rc=routines]')).filter((b) => b.getAttribute('role') === 'switch' || /^(Edit|Remove|Set up)$/.test(b.textContent)).every((b) => b.disabled), 'everything is locked while Ruby works')
  await act(async () => { release() }); await settle()
  assert.deepEqual(ctx.calls.slice(from).map((c) => [c.method, c.path]), [['POST', '/ideas/preview'], ['POST', '/ideas/commit'], ['GET', '/v5/state']])
  assert.equal(toggle(el, 'rt-morning-1').getAttribute('aria-checked'), 'false')
  assert.match(routine(el, 'rt-morning-1').querySelector('.rc-sched').textContent, /^Weekdays at 7:30 am \u00b7 paused$/)
  assert.deepEqual(msgs(routine(el, 'rt-morning-1')).map((m) => [m.dataset.tone, msgText(m)]), [['ok', '\u201cMorning plan\u201d is paused.']])
  assert.equal(el.querySelector('[data-rc=routine-counts]').textContent, 'Both of your routines are paused.')
  assert.equal(toggle(el, 'rt-morning-1').disabled, false, 'and it can be turned back on')
})

test('resume in one press: preview then commit, exact bodies; the result names the schedule that is back on', async () => {
  let ideas = engineIdeas()
  const { ctx, el } = await open({ '/v5/state': () => v5state(ideas), '/ideas/preview': okPreview('r'),
    '/ideas/commit': () => { ideas = withEnabled('rt-custom-2', true, 'r-0008'); return { ok: true } } })
  const from = ctx.calls.length
  await click(toggle(el, 'rt-custom-2'))
  assert.deepEqual(ctx.calls.slice(from), [
    { path: '/ideas/preview', method: 'POST', body: RESUME },
    { path: '/ideas/commit', method: 'POST', body: { ...RESUME, intent: 'r'.repeat(32), digest: 'r'.repeat(64) } },
    { path: '/v5/state', method: 'GET', body: undefined }])
  none(box(el))
  assert.equal(toggle(el, 'rt-custom-2').getAttribute('aria-checked'), 'true')
  assert.deepEqual(msgs(routine(el, 'rt-custom-2')).map((m) => [m.dataset.tone, msgText(m)]), [['ok', '\u201cSunday reflection\u201d is back on. Every Sunday at 6 pm, your local time.']])
  assert.equal(el.querySelector('[data-rc=routine-counts]').textContent, 'Both of your routines are on.')
})

test('a refused preview sends no commit: Ruby\u2019s reason in plain words, the code beside it, the switch unchanged and usable again', async () => {
  for (const [reply, code] of [[{ ok: false, code: 'job_drift' }, 'job_drift'], [new Error('409: {"ok":false,"code":"stale_revision"}'), 'stale_revision'],
    [new Error('500: {"ok":false,"code":"engine_error"}'), 'engine_error'], [new Error('network down'), 'unreachable'], [{ ok: false }, 'invalid_response']]) {
    for (const [id, was, body] of [['rt-morning-1', 'true', PAUSE], ['rt-custom-2', 'false', RESUME]]) {
      document.body.innerHTML = ''
      const { ctx, el } = await open({ '/v5/state': v5state(engineIdeas()), '/ideas/preview': reply, '/ideas/commit': { ok: true } })
      await click(toggle(el, id))
      assert.deepEqual(ideasCalls(ctx), [{ path: '/ideas/preview', method: 'POST', body }], `${code}: the preview only`)
      const bad = msgs(routine(el, id))
      assert.deepEqual(bad.map((m) => m.dataset.tone), ['bad'])
      assert.equal(msgText(bad[0]), `${was === 'true' ? '\u201cMorning plan\u201d is still on. ' : '\u201cSunday reflection\u201d is still paused. '}${mod.ideasErrPlain(code)}`)
      assert.equal(msgCode(bad[0]), code)
      assert.equal(bad[0].querySelector('details[data-rc=code]').open, false, 'the code is one click away, closed by default')
      assert.equal(bad[0].querySelector('details[data-rc=code] summary').textContent, 'Technical details')
      assert.equal(toggle(el, id).getAttribute('aria-checked'), was)
      assert.equal(toggle(el, id).disabled, false, 'the page waits; it can be pressed again')
      none(box(el))
    }
  }
})

test('an unusable preview (ok but incomplete or malformed) sends no commit', async () => {
  const ok = okPreview()
  for (const bad of [{ ...ok, digest: undefined }, { ...ok, digest: '' }, { ...ok, intent: '' }, { ...ok, effects: [] }, { ...ok, effects: [{ html: 'x' }] },
    { ...ok, expires_in_s: undefined }, { ...ok, expires_in_s: 0 }, { ...ok, expires_in_s: '300' }]) {
    assert.equal(mod.previewUsable(bad), false)
    document.body.innerHTML = ''
    const { ctx, el } = await open({ '/v5/state': v5state(engineIdeas()), '/ideas/preview': bad, '/ideas/commit': { ok: true } })
    await click(toggle(el, 'rt-morning-1'))
    assert.deepEqual(ideasCalls(ctx).map((c) => c.path), ['/ideas/preview'], JSON.stringify(bad))
    assert.match(msgText(msgs(routine(el, 'rt-morning-1'), 'bad')[0]), /^\u201cMorning plan\u201d is still on\. Ruby did not give a complete answer .*nothing was changed/)
    assert.equal(toggle(el, 'rt-morning-1').getAttribute('aria-checked'), 'true')
    assert.equal(toggle(el, 'rt-morning-1').disabled, false)
  }
})

test('an expired preview (Ruby\u2019s answer arrives after its own time limit) sends no commit; the next press works', async () => {
  let slow = true
  const { ctx, el } = await open({ '/v5/state': v5state(engineIdeas()), '/ideas/commit': { ok: true },
    '/ideas/preview': async () => { if (slow) { await new Promise((r) => setTimeout(r, 80)); return okPreview('s', { expires_in_s: 0.02 }) } return okPreview('f') } })
  await act(async () => { toggle(el, 'rt-morning-1').dispatchEvent(new window.MouseEvent('click', { bubbles: true })); await new Promise((r) => setTimeout(r, 140)) })
  await settle()
  assert.deepEqual(ideasCalls(ctx).map((c) => c.path), ['/ideas/preview'])
  assert.match(msgText(msgs(routine(el, 'rt-morning-1'), 'bad')[0]), /^\u201cMorning plan\u201d is still on\. Ruby\u2019s answer came back too late to use, so nothing was changed/)
  slow = false
  await click(toggle(el, 'rt-morning-1'))
  assert.deepEqual(ideasCalls(ctx).map((c) => [c.path, c.body.intent]), [['/ideas/preview', undefined], ['/ideas/preview', undefined], ['/ideas/commit', 'f'.repeat(32)]])
})

test('stale (Ruby cannot be reached): the switches are locked and a press sends nothing; after recovery one press works again', async () => {
  let fail = false
  const { ctx, el } = await open({ '/v5/state': () => (fail ? new Error('503: {"ok":false,"code":"ruby_unavailable"}') : v5state(engineIdeas())),
    '/ideas/preview': okPreview(), '/ideas/commit': { ok: true } })
  fail = true
  await act(async () => { await ctx.poll() }); await settle()
  for (const r of ENGINE.routines) assert.equal(toggle(el, r.id).disabled, true, r.id)
  for (const b of buttons(el.querySelector('[data-rc=routines]')).filter((x) => /^(Edit|Remove|Set up)$/.test(x.textContent))) assert.equal(b.disabled, true, b.textContent)
  await click(toggle(el, 'rt-morning-1')); await click(toggle(el, 'rt-custom-2'))
  assert.deepEqual(ideasCalls(ctx), [])
  fail = false
  await act(async () => { await ctx.poll() }); await settle()
  await click(toggle(el, 'rt-morning-1'))
  assert.deepEqual(ideasCalls(ctx).map((c) => c.path), ['/ideas/preview', '/ideas/commit'])
})

test('contact lost, or a newer revision, while Ruby\u2019s preview is on its way: no commit is sent', async () => {
  for (const how of ['stale', 'revision']) {
    document.body.innerHTML = ''
    let ideas = engineIdeas()
    let fail = false
    let release
    const { ctx, el } = await open({ '/v5/state': () => (fail ? new Error('503: {"ok":false,"code":"ruby_unavailable"}') : v5state(ideas)),
      '/ideas/preview': () => new Promise((r) => { release = () => r(okPreview()) }), '/ideas/commit': { ok: true } })
    await click(toggle(el, 'rt-morning-1'))
    assert.deepEqual(ideasCalls(ctx).map((c) => c.path), ['/ideas/preview'])
    if (how === 'stale') fail = true; else ideas = engineIdeas({ revision: 'r-0009' })
    await act(async () => { await ctx.poll() }); await settle()
    await act(async () => { release() }); await settle()
    assert.deepEqual(ideasCalls(ctx).map((c) => c.path), ['/ideas/preview'], how)
    assert.match(msgText(msgs(routine(el, 'rt-morning-1'), 'warn')[0]), /^\u201cMorning plan\u201d is still on\. Ruby\u2019s routines changed while this was being checked, so nothing was changed/)
  }
})

test('pressing the switch twice sends exactly one preview and one commit', async () => {
  let n = 0   // a fresh intent per preview, as Ruby mints: a second preview would bring a second commit
  const { ctx, el } = await open({ '/v5/state': v5state(engineIdeas()), '/ideas/preview': () => okPreview(String.fromCharCode(97 + n++)), '/ideas/commit': { ok: true } })
  const sw = toggle(el, 'rt-morning-1')
  await act(async () => { sw.dispatchEvent(new window.MouseEvent('click', { bubbles: true })); sw.dispatchEvent(new window.MouseEvent('click', { bubbles: true })) })
  await settle(); await settle()
  assert.deepEqual(ideasCalls(ctx).map((c) => [c.path, c.body.intent]), [['/ideas/preview', undefined], ['/ideas/commit', 'a'.repeat(32)]])
})

test('a preview whose single-use intent was already spent is never sent again', async () => {
  const { ctx, el } = await open({ '/v5/state': v5state(engineIdeas()), '/ideas/preview': okPreview('z'), '/ideas/commit': { ok: true } })
  await click(toggle(el, 'rt-morning-1'))
  assert.deepEqual(ideasCalls(ctx).map((c) => c.path), ['/ideas/preview', '/ideas/commit'])
  await click(toggle(el, 'rt-morning-1'))                  // the double keeps answering with the same intent
  assert.deepEqual(ideasCalls(ctx).map((c) => c.path), ['/ideas/preview', '/ideas/commit', '/ideas/preview'])
  assert.match(msgText(msgs(routine(el, 'rt-morning-1'), 'bad')[0]), /Ruby\u2019s answer had already been used, so nothing was changed/)
})

test('a commit Ruby refuses after a good preview: shown with its code, sent once, never retried', async () => {
  const { ctx, el } = await open({ '/v5/state': v5state(engineIdeas()), '/ideas/preview': okPreview(), '/ideas/commit': new Error('409: {"ok":false,"code":"intent_used"}') })
  await click(toggle(el, 'rt-custom-2'))
  assert.deepEqual(ideasCalls(ctx).map((c) => c.path), ['/ideas/preview', '/ideas/commit'])
  const bad = msgs(routine(el, 'rt-custom-2'), 'bad')
  assert.equal(msgText(bad[0]), mod.ideasErrPlain('intent_used'))
  assert.equal(msgCode(bad[0]), 'intent_used')
  assert.equal(ctx.calls.at(-1).path, '/ideas/commit', 'no refresh, no second try')
})

// The panel as the shell mounts it on Routines, with the one-press list handed in (the exported list is frozen).
async function openPanel(script, onePressList) {
  const ctx = makeCtx({ '/state': state4, ...script })
  const el = document.createElement('div')
  document.body.appendChild(el)
  const st = v5state(engineIdeas()).v5.status
  await act(async () => { createRoot(el).render(React.createElement(mod.V5Panel, { ctx, tab: 'ideas', desc: DESC5, st, reload: async () => {}, onePressList })) })
  await settle()
  return { ctx, el }
}

test('an action taken off ROUTINE_ONE_PRESS gets its confirm back: preview only, then an explicit press', async () => {
  const before = JSON.stringify(mod.ONE_PRESS)
  {
    let n = 0   // the two pause previews answer with intent q; a later preview gets a fresh one, as Ruby mints
    const { ctx, el } = await openPanel({ '/ideas/preview': () => okPreview(n++ < 2 ? 'q' : 'r'), '/ideas/commit': { ok: true } }, { goals: mod.ONE_PRESS.goals, ideas: ['resume'] })
    await click(toggle(el, 'rt-morning-1'))
    assert.deepEqual(ideasCalls(ctx).map((c) => c.path), ['/ideas/preview'])
    const b = box(routine(el, 'rt-morning-1'))
    assert.equal(b.dataset.rc, 'confirm-routine-pause')
    assert.equal(b.querySelector('.rc-confirm-title').textContent, 'Pause \u201cMorning plan\u201d?')
    assert.deepEqual([...b.querySelectorAll('[data-rc=confirm-lines] li')].map((li) => li.textContent), okPreview().effects)
    assert.equal(yes(el).textContent, 'Pause it')
    await click(no(el))
    assert.deepEqual(ideasCalls(ctx).map((c) => c.path), ['/ideas/preview'])
    await click(toggle(el, 'rt-morning-1'))
    await click(yes(el))
    assert.deepEqual(ideasCalls(ctx).map((c) => c.path), ['/ideas/preview', '/ideas/preview', '/ideas/commit'])
    assert.deepEqual(ideasCalls(ctx).at(-1).body, { ...PAUSE, intent: 'q'.repeat(32), digest: 'q'.repeat(64) })
    // resume is still on the list that was handed in: one press
    await click(toggle(el, 'rt-custom-2'))
    assert.deepEqual(ideasCalls(ctx).slice(3).map((c) => [c.path, c.body.op.action]), [['/ideas/preview', 'resume'], ['/ideas/commit', 'resume']])
  }
  assert.equal(JSON.stringify(mod.ONE_PRESS), before, 'the exported list was not touched')
  // The same panel with the exported list (the default): pause is one press.
  document.body.innerHTML = ''
  const { ctx, el } = await openPanel({ '/ideas/preview': okPreview('r'), '/ideas/commit': { ok: true } })
  await click(toggle(el, 'rt-morning-1'))
  assert.deepEqual(ideasCalls(ctx).map((c) => c.path), ['/ideas/preview', '/ideas/commit'])
  none(box(el))
})

// ---------------- create / edit / remove keep their confirm: the whole request log ----------------

test('create, edit and remove: nothing but preview -> (confirm) -> commit, in that order, with exact bodies', async () => {
  let n = 0
  const { ctx, el } = await open({ '/v5/state': v5state(engineIdeas()), '/ideas/preview': () => okPreview(String.fromCharCode(97 + n++)), '/ideas/commit': { ok: true } })
  // create
  const k = el.querySelector('[data-idea="habit-nudge"]')
  await click(byText(k, 'Set up'))
  await type(k.querySelector('input[name=routine_title]'), 'Stretch')
  await type(k.querySelector('textarea[name=routine_description]'), 'Stretch after lunch')
  await type(k.querySelector('input[name=routine_time]'), '13:05')
  await type(k.querySelector('select[name=routine_days]'), 'weekly')
  await type(k.querySelector('select[name=routine_weekday]'), 'fri')
  assert.deepEqual(ideasCalls(ctx), [], 'filling the form sends nothing')
  await click(k.querySelector('[data-rc=form-next]'))
  assert.equal(box(k).querySelector('.rc-confirm-title').textContent, 'What will happen')
  assert.equal(box(k).querySelector('[data-rc=review-schedule]').textContent, 'Every Friday at 1:05 pm, your local time')
  await click(yes(k))
  const create = { action: 'create', recipe: 'habit-nudge', title: 'Stretch', description: 'Stretch after lunch', time: '13:05', days: 'weekly:fri' }
  // edit
  const m = routine(el, 'rt-morning-1')
  await click(byText(m, 'Edit'))
  await type(m.querySelector('input[name=routine_title]'), 'Morning three')
  await click(m.querySelector('[data-rc=form-next]'))
  assert.equal(box(m).querySelector('.rc-confirm-title').textContent, 'What will change')
  await click(yes(m))
  const edit = { action: 'edit', id: 'rt-morning-1', recipe: 'morning-plan', title: 'Morning three', description: 'Keep it to three things.', time: '07:30', days: 'weekdays' }
  // remove
  await click(byText(routine(el, 'rt-morning-1'), 'Remove'))
  await click(yes(el))
  const remove = { action: 'remove', id: 'rt-morning-1' }
  const base = { target_profile: 'ruby', base_revision: 'r-0007' }
  assert.deepEqual(ideasCalls(ctx), [
    { path: '/ideas/preview', method: 'POST', body: { ...base, op: create } },
    { path: '/ideas/commit', method: 'POST', body: { ...base, op: create, intent: 'a'.repeat(32), digest: 'a'.repeat(64) } },
    { path: '/ideas/preview', method: 'POST', body: { ...base, op: edit } },
    { path: '/ideas/commit', method: 'POST', body: { ...base, op: edit, intent: 'b'.repeat(32), digest: 'b'.repeat(64) } },
    { path: '/ideas/preview', method: 'POST', body: { ...base, op: remove } },
    { path: '/ideas/commit', method: 'POST', body: { ...base, op: remove, intent: 'c'.repeat(32), digest: 'c'.repeat(64) } }])
  assert.deepEqual(msgs(el, 'ok').map(msgText), ['\u201cMorning plan\u201d was removed.'])
})

// ---------------- read-only ----------------

test('read-only (a Ruby without the routine engine, or routine data this page cannot read): no switch, no Set up, and no button writes', async () => {
  for (const ideas of [fx('status').ideas, engineIdeas({ routines: [{ id: 'x' }] }), engineIdeas({ capabilities: null })]) {
    document.body.innerHTML = ''
    const { ctx, el } = await open({ '/v5/state': v5state(ideas), '/ideas/preview': okPreview(), '/ideas/commit': { ok: true } })
    const page = el.querySelector('[data-rc=routines-readonly]')
    assert.ok(page)
    none(page.querySelector('[role=switch]')); none(byText(page, 'Set up')); none(byText(page, 'Edit')); none(byText(page, 'Remove'))
    assert.deepEqual([...new Set(buttons(page).map((b) => b.textContent))], ['Set up in chat'])
    for (const b of buttons(page)) await click(b)
    assert.deepEqual(ideasCalls(ctx), [])
    assert.equal(page.querySelector('details[data-rc=routine-jobs]').open, false)
  }
})
