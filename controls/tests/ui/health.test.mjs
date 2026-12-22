// Setup > "Is everything working?" (Ruby's Activity) in the Beta 7 layout: one plain line each for Ruby's AI model, the
// inbox and the scheduled check-ins, each with a dot AND a word, an overall answer that never says "all good" about
// something Ruby did not report, and the Jobs and Recent checks tables (job names, codes) under Technical details.
// The section only reads. jsdom with the host Desktop's own React, plugin.js unmodified. Fixtures are the frozen real
// Ruby outputs under tests/ui/fixtures/v5 plus in-test edits; no network.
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
const clone = (v) => JSON.parse(JSON.stringify(v))
const fx = (n) => read(new URL(`./fixtures/${n}.json`, import.meta.url))
const SCOPE = { state: 'ruby', profile: 'ruby', target: 'ruby' }
const DESC4 = fx('v4/describe')
const DESC5 = fx('v5/describe')
const state4 = { ok: true, plugin: 'ruby-controls', version: '0.5.0', contract: 'ruby-controls/v4', contract_sha256: DESC4.contract_sha256, scope: SCOPE, describe: DESC4, status: fx('v4/status-v4-after') }
const v5state = (status) => ({ ok: true, plugin: 'ruby-controls', version: '0.5.0', scope: SCOPE,
  v5: { ok: true, contract: 'ruby-controls/v5', contract_sha256: DESC5.contract_sha256, describe: DESC5, status } })
const NOW = Date.parse('2026-12-12T15:10:00+00:00')          // ten minutes after the fixture's own "now"
const realNow = Date.now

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
const roots = []
// Setup with Ruby's activity as given (a function edits the frozen fixture's activity in place).
async function openHealth(change = null) {
  const st = fx('v5/status')
  if (change) st.activity = change(st.activity) || st.activity
  const ctx = makeCtx({ '/state': state4, '/v5/state': () => v5state(st) })
  const el = document.createElement('div')
  document.body.appendChild(el)
  const root = createRoot(el)
  roots.push(root)
  await act(async () => { root.render(React.createElement(mod.ControlsRoot, { ctx })) })
  await settle(); await settle()
  await nav.openPlace(el, 'setup')
  return { ctx, el, region: el.querySelector('.rc[role=region][aria-label="Is everything working"]') }
}
const none = (x, msg) => assert.ok(!x, msg || 'expected no element')
const q = (el, s) => el.querySelector(s)
const hook = (el, name) => el.querySelector(`[data-rc="${name}"]`)
const line = (el, key) => { const l = hook(el, `health-${key}`); const spans = [...q(l, '.rc-b-line-text').children].filter((n) => n.tagName === 'SPAN'); return { tone: l.dataset.tone, dot: q(l, '.rc-b-dot').dataset.tone, word: hook(l, 'health-word').textContent, title: q(l, 'strong').textContent, text: l.textContent, main: spans[0].textContent, more: spans[1] ? spans[1].textContent : null } }
const verdict = (el) => { const p = q(hook(el, 'health'), '.rc-b-top [data-rc=pill]'); return [p.textContent, p.dataset.tone] }
const allGood = (a) => { a.alerts = 0; a.failing_jobs = []; a.red_jobs = []; a.cron.jobs = a.cron.jobs.filter((j) => j.name !== 'Ruby dream'); a.inbox = { state: 'ok', last_check_at: '2026-12-12T15:00:00+00:00', last_ok_at: '2026-12-12T15:00:00+00:00', code: null, items: 3, scope: 'INBOX, unread or flagged, last 24 h (Ruby\'s mail reader)' } }

test.beforeEach(() => { sdk.host.state.profile.set('ruby'); document.body.innerHTML = ''; Date.now = () => NOW })
test.afterEach(async () => { for (const r of roots.splice(0)) await act(async () => r.unmount()); Date.now = realNow })

test('Ruby\u2019s real activity: three plain lines with a dot and a word each, Ruby\u2019s own problem count, technical tables folded away', async () => {
  const { ctx, el, region } = await openHealth()
  none(q(region, 'h1')); none(q(region, '.rc-head'))
  assert.doesNotMatch(region.textContent, /Profile:/)
  const card = q(region, 'section.rc-card[aria-label="Is everything working?"]')
  assert.equal(q(card, 'h2').textContent, 'Is everything working?')
  assert.deepEqual(verdict(el), ['1 problem', 'bad'], 'the same count and words as the badge on the Setup tab')
  assert.equal(nav.placeBadge(el, 'setup').getAttribute('aria-label'), '1 problem')
  assert.deepEqual(['model', 'inbox', 'checks'].map((k) => line(el, k).title), ['Ruby\u2019s thinking', 'Reading your inbox', 'Checking in on schedule'])
  assert.deepEqual(['model', 'inbox', 'checks'].map((k) => [line(el, k).tone, line(el, k).dot, line(el, k).word]), [['ok', 'ok', 'Working'], ['none', 'none', 'Not set up'], ['bad', 'bad', 'Problem']])
  assert.match(line(el, 'model').text, /Model reachable\./, 'Ruby\u2019s own sentence')
  assert.match(line(el, 'inbox').text, /Mail is not among the things Ruby checks\./)
  assert.match(line(el, 'checks').text, /1 of Ruby\u2019s 3 scheduled checks has a problem\. Open Technical details to see which\./)
  assert.equal(line(el, 'checks').more, `Last ran ${mod.bStamp('2026-12-12T14:30:00+00:00', NOW)}. The next one is at ${mod.bStamp('2026-12-12T15:30:00+00:00', NOW)}.`, 'whole sentences, each starting with a capital')
  for (const d of card.querySelectorAll('.rc-b-dot')) assert.equal(d.getAttribute('aria-hidden'), 'true', 'the dot is decoration: the word carries the state')

  // Job names and codes are not on the main lines; they are under one "Technical details" disclosure, closed.
  const tech = hook(card, 'tech')
  assert.equal(tech.tagName, 'DETAILS')
  assert.equal(tech.open, false)
  assert.equal(q(tech, 'summary').textContent, 'Technical details')
  assert.equal(card.querySelectorAll('details').length, 1)
  const main = card.textContent.replace(tech.textContent, '')
  assert.doesNotMatch(main, /Ruby dream|Ruby tick|Ruby digest|mail_not_in_ticks|not_configured|failed \(error\)|Unknown \(/)
  const jobs = q(tech, 'section[aria-label="Jobs"]')
  assert.deepEqual([...jobs.querySelectorAll('tr.rc-job')].map((r) => [q(r, 'td').textContent, r.dataset.red, q(r, '.rc-state').textContent]),
    [['Ruby tick', 'false', 'ok'], ['Ruby dream', 'true', 'failed (error) \u00b7 2 in a row'], ['Ruby digest', 'false', 'paused']])
  assert.match(q(tech, 'section[aria-label="Recent checks"]').textContent, /No checks recorded yet\./)
  assert.deepEqual([...hook(tech, 'health-codes').querySelectorAll('li')].map((li) => li.textContent), ['AI model: ok', 'Inbox: not_configured, mail_not_in_ticks'])
  assert.doesNotMatch(region.textContent, /must not be shown/)
  // The section only reads.
  assert.equal(card.querySelectorAll('button, input, select, textarea').length, 0)
  assert.ok(!ctx.calls.some((c) => c.method === 'POST'))
})

test('everything fine: "Yes, all good", three green lines that also say Working', async () => {
  const { el } = await openHealth(allGood)
  assert.deepEqual(verdict(el), ['Yes, all good', 'ok'])
  assert.deepEqual(['model', 'inbox', 'checks'].map((k) => [line(el, k).tone, line(el, k).word]), [['ok', 'Working'], ['ok', 'Working'], ['ok', 'Working']])
  assert.match(line(el, 'inbox').text, new RegExp(`Last read ${mod.bStamp('2026-12-12T15:00:00+00:00', NOW)}, 3 items found\\.`))
  assert.match(line(el, 'inbox').text, /What Ruby reads: INBOX, unread or flagged, last 24 h \(Ruby's mail reader\)/, 'Ruby\u2019s own words for what it reads')
  // Drive 17: one sentence (it used to end "...are fine. next at 6 pm."), and no "jobs" on the main line.
  assert.equal(line(el, 'checks').main, `All 2 of Ruby\u2019s scheduled checks are fine (1 paused), and the next one is at ${mod.bStamp('2026-12-12T15:30:00+00:00', NOW)}.`)
  assert.equal(line(el, 'checks').more, `Last ran ${mod.bStamp('2026-12-12T14:30:00+00:00', NOW)}.`)
  for (const s of [line(el, 'checks').main, line(el, 'checks').more]) { assert.match(s, /^[A-Z].*\.$/, `"${s}" is a whole sentence`); assert.doesNotMatch(s, /\. [a-z]|\bjobs?\b/) }
  none(nav.placeBadge(el, 'setup'))
})

test('never "all good" about something Ruby did not report', async () => {
  for (const [why, change, want, lines] of [
    ['no store', (a) => { allGood(a); a.inbox = { state: 'unknown', code: 'no_store' } }, ['Not sure', 'none'], { inbox: ['unknown', 'Not known', /Ruby did not report on your inbox\./] }],
    ['no model report', (a) => { allGood(a); delete a.model_health }, ['Not sure', 'none'], { model: ['unknown', 'Not known', /Ruby did not report on its AI model\./] }],
    ['no inbox report', (a) => { allGood(a); delete a.inbox }, ['Not sure', 'none'], { inbox: ['unknown', 'Not known', /Ruby did not report on your inbox\./] }],
    ['schedule unreadable', (a) => { allGood(a); a.cron = { ok: false, code: 'cron_unreadable', jobs: [] } }, ['Not sure', 'none'], { checks: ['unknown', 'Not known', /Ruby could not read its schedule\./] }],
    ['no schedule at all', (a) => { allGood(a); delete a.cron }, ['Not sure', 'none'], { checks: ['unknown', 'Not known', /Ruby could not read its schedule\./] }],
    ['a red job Ruby did not count', (a) => { allGood(a); a.cron.jobs[0].red = true }, ['Needs a look', 'bad'], { checks: ['bad', 'Problem', /1 of Ruby\u2019s 2 scheduled checks has a problem/] }],
    ['alerts is not a number', (a) => { allGood(a); a.alerts = 'none'; a.inbox.state = 'failed' }, ['Needs a look', 'bad'], { inbox: ['bad', 'Problem', /The last read failed/] }]
  ]) {
    document.body.innerHTML = ''
    const { el } = await openHealth(change)
    assert.deepEqual(verdict(el), want, why)
    for (const [k, [tone, word, text]] of Object.entries(lines)) {
      assert.deepEqual([line(el, k).tone, line(el, k).word], [tone, word], `${why}: ${k}`)
      assert.match(line(el, k).text, text, why)
    }
  }
})

test('problems are red AND say Problem; Ruby\u2019s count is the headline; codes stay under Technical details', async () => {
  const { el, region } = await openHealth((a) => {
    a.alerts = 4
    a.model_health = { state: 'degraded', summary: 'Ruby can\'t reach her local model, so she is quiet until it is back.', since: '2026-12-12T13:00:00+00:00', failed_checks: 3, cause: 'timeout', notice: 'sent' }
    a.inbox = { state: 'dark', last_check_at: '2026-12-12T15:00:00+00:00', last_ok_at: '2026-12-12T11:00:00+00:00', code: 'auth_failed', items: null, scope: 'INBOX' }
    a.cron.jobs[0].state = 'failed'; a.cron.jobs[0].last_status = 'error'
    a.ticks = { ok: true, recent: [{ at: '2026-12-12T15:00:00+00:00', decision: 'nudge', outcome: 'sent' }, { at: '2026-12-12T14:30:00+00:00', decision: null, outcome: null }] }
  })
  assert.deepEqual(verdict(el), ['4 problems', 'bad'])
  assert.deepEqual(['model', 'inbox', 'checks'].map((k) => [line(el, k).tone, line(el, k).dot, line(el, k).word]), [['bad', 'bad', 'Problem'], ['bad', 'bad', 'Problem'], ['bad', 'bad', 'Problem']])
  assert.match(line(el, 'model').text, /Ruby can't reach her local model, so she is quiet until it is back\./)
  assert.match(line(el, 'model').text, new RegExp(`Since ${mod.bStamp('2026-12-12T13:00:00+00:00', NOW)}\\. 3 checks failed\\.`))
  assert.match(line(el, 'inbox').text, new RegExp(`Not read since ${mod.bStamp('2026-12-12T11:00:00+00:00', NOW)}\\.`))
  assert.match(line(el, 'checks').text, /2 of Ruby\u2019s 3 scheduled checks have a problem\./)
  const tech = hook(region, 'tech')
  const main = hook(region, 'health').textContent.replace(tech.textContent, '')
  assert.doesNotMatch(main, /auth_failed|timeout|degraded|dark|Ruby tick/)
  assert.deepEqual([...hook(tech, 'health-codes').querySelectorAll('li')].map((li) => li.textContent), ['AI model: degraded, timeout, sent', 'Inbox: dark, auth_failed'])
  const checks = q(tech, 'section[aria-label="Recent checks"]')
  assert.deepEqual([...checks.querySelectorAll('tr')].map((r) => [...r.querySelectorAll('td')].slice(1).map((td) => td.textContent)), [['nudge', 'sent'], ['\u2014', '\u2014']])
  assert.equal(nav.placeBadge(el, 'setup').textContent, '4')
})

test('a model state Ruby reports but could not check counts as a problem, exactly as Ruby\u2019s own count does', async () => {
  const { el, region } = await openHealth((a) => { allGood(a); a.alerts = 1; a.model_health = { state: 'unknown', code: 'no_store' }; a.ticks = { ok: false, code: 'no_store' } })
  assert.deepEqual(verdict(el), ['1 problem', 'bad'])
  assert.deepEqual([line(el, 'model').tone, line(el, 'model').word], ['bad', 'Problem'])
  assert.match(line(el, 'model').text, /Ruby could not check its AI model\./)
  const tech = hook(region, 'tech')
  assert.deepEqual([...hook(tech, 'health-codes').querySelectorAll('li')].map((li) => li.textContent), ['AI model: unknown, no_store', 'Inbox: ok', 'Recent checks: no_store'])
  assert.match(q(tech, 'section[aria-label="Recent checks"]').textContent, /Unknown \(no_store\)/)
})

test('healthLines / healthVerdict / inboxText / bStamp as pure rules', () => {
  const a = fx('v5/status').activity
  const lines = mod.healthLines(a, NOW)
  assert.deepEqual(lines.map((l) => [l.key, l.tone]), [['model', 'ok'], ['inbox', 'none'], ['checks', 'bad']])
  assert.deepEqual(mod.healthVerdict(a, lines), { tone: 'bad', text: '1 problem' })
  assert.deepEqual(mod.healthVerdict({ alerts: 0 }, [{ tone: 'ok' }, { tone: 'none' }]), { tone: 'ok', text: 'Yes, all good' }, 'not set up is not a problem')
  assert.deepEqual(mod.healthVerdict({ alerts: 0 }, [{ tone: 'ok' }, { tone: 'unknown' }]), { tone: 'none', text: 'Not sure' })
  assert.deepEqual(mod.healthVerdict({}, [{ tone: 'ok' }, { tone: 'bad' }, { tone: 'unknown' }]), { tone: 'bad', text: 'Needs a look' })
  assert.deepEqual(mod.healthVerdict({ alerts: 2 }, [{ tone: 'ok' }]), { tone: 'bad', text: '2 problems' })
  const none0 = mod.healthLines({ cron: { ok: true, jobs: [] } }, NOW)
  assert.deepEqual(none0.map((l) => [l.tone, l.text]), [['unknown', 'Ruby did not report on its AI model.'], ['unknown', 'Ruby did not report on your inbox.'], ['none', 'Ruby has nothing scheduled yet.']])
  const job = (over = {}) => ({ name: 'x', state: 'ok', red: false, last_run_at: null, next_run_at: null, ...over })
  const checks = (jobs) => { const l = mod.healthLines({ cron: { ok: true, jobs } }, NOW)[2]; return [l.text, l.more] }
  const [LAST, NEXT] = ['2026-12-12T14:30:00+00:00', '2026-12-12T15:30:00+00:00']
  assert.deepEqual(checks([job()]), ['Ruby\u2019s scheduled check is fine.', null])
  // Drive 17: never a fragment ("...are fine. next at 6 pm."). The next run is part of the sentence; the last run is its own.
  assert.deepEqual(checks([job({ next_run_at: NEXT })]), [`Ruby\u2019s scheduled check is fine, and the next one is at ${mod.bStamp(NEXT, NOW)}.`, null])
  assert.deepEqual(checks([job({ last_run_at: LAST }), job({ name: 'y', next_run_at: NEXT })]), [`All 2 of Ruby\u2019s scheduled checks are fine, and the next one is at ${mod.bStamp(NEXT, NOW)}.`, `Last ran ${mod.bStamp(LAST, NOW)}.`])
  assert.deepEqual(checks([job({ last_run_at: LAST }), job({ name: 'y', state: 'paused' })]), ['All 2 of Ruby\u2019s scheduled checks are fine (1 paused).', `Last ran ${mod.bStamp(LAST, NOW)}.`])
  assert.deepEqual(checks([job({ red: true, next_run_at: NEXT })]), ['1 of Ruby\u2019s 1 scheduled check has a problem. Open Technical details to see which.', `The next one is at ${mod.bStamp(NEXT, NOW)}.`])
  for (const jobs of [[job()], [job({ next_run_at: NEXT })], [job({ last_run_at: LAST, next_run_at: NEXT })], [job({ red: true, last_run_at: LAST, next_run_at: NEXT })]]) {
    for (const s of checks(jobs).filter(Boolean)) { assert.match(s, /^[A-Z1-9].*\.$/, s); assert.doesNotMatch(s, /\. [a-z]|\bjobs?\b/, `"${s}": no lower-case fragment, no "job"`) }
  }

  const at = '2026-12-12T15:00:00+00:00'
  assert.equal(mod.inboxText({ state: 'ok', last_check_at: at, items: 1 }, NOW), `Last read ${mod.bStamp(at, NOW)}, 1 item found.`)
  assert.equal(mod.inboxText({ state: 'ok', last_check_at: at, items: null }, NOW), `Last read ${mod.bStamp(at, NOW)}.`)
  assert.equal(mod.inboxText({ state: 'dark', last_ok_at: null, code: 'x' }, NOW), 'Not read in any recent check.')
  assert.equal(mod.inboxText({ state: 'failed', last_check_at: at, code: 'auth_failed' }, NOW), `The last read failed (${mod.bStamp(at, NOW)}).`)
  assert.equal(mod.inboxText({ state: 'not_configured', code: 'mail_not_in_ticks' }, NOW), 'Mail is not among the things Ruby checks.')
  for (const ib of [null, undefined, {}, { state: 'unknown', code: 'no_ticks' }, { state: 'new_state' }]) assert.equal(mod.inboxText(ib, NOW), 'Ruby did not report on your inbox.')
  for (const ib of [{ state: 'dark', code: 'auth_failed', last_ok_at: at }, { state: 'failed', code: 'auth_failed', last_check_at: at }]) assert.doesNotMatch(mod.inboxText(ib, NOW), /auth_failed/)

  // bStamp: this computer's clock, 12-hour; the day only when it is not today; the year only when it is not this year.
  const local = (y, mo, d, h, mi) => new Date(y, mo, d, h, mi).toISOString()
  const now = new Date(2026, 11, 12, 15, 10).getTime()
  assert.equal(mod.bStamp(local(2026, 11, 12, 9, 30), now), '9:30 am')
  assert.equal(mod.bStamp(local(2026, 11, 12, 17, 0), now), '5 pm')
  assert.equal(mod.bStamp(local(2026, 11, 12, 0, 5), now), '12:05 am')
  assert.equal(mod.bStamp(local(2026, 11, 11, 14, 30), now), 'Dec 11, 2:30 pm')
  assert.equal(mod.bStamp(local(2027, 0, 2, 7, 0), now), 'Jan 2, 2027, 7 am')
  for (const bad of [null, undefined, '', 'yesterday', 12]) assert.equal(mod.bStamp(bad, now), '\u2014')
  // jobStateText keeps its wording: Routines and Connections use it too.
  assert.equal(mod.jobStateText({ state: 'failed', last_status: 'error', failure_streak: 2 }), 'failed (error) \u00b7 2 in a row')
  assert.equal(mod.jobStateText({ state: 'weird' }), 'Unknown (weird)')
})

test('review 10: the health region and its card are named with the new words, not "Ruby Activity" or "Health"', async () => {
  const { el, region } = await openHealth()
  assert.ok(region, 'the region is named "Is everything working"')
  assert.equal(q(region, 'section.rc-card').getAttribute('aria-label'), 'Is everything working?')
  for (const n of el.querySelectorAll('[aria-label]')) assert.doesNotMatch(n.getAttribute('aria-label'), /^Ruby Activity$|^Health$/, n.getAttribute('aria-label'))
})

test('Ruby reported no activity at all: plain words, no card, nothing sent', async () => {
  const { ctx, region } = await openHealth(() => null)
  assert.ok(region)
  const st = fx('v5/status'); delete st.activity
  document.body.innerHTML = ''
  const ctx2 = makeCtx({ '/state': state4, '/v5/state': () => v5state(st) })
  const el = document.createElement('div')
  document.body.appendChild(el)
  const root = createRoot(el)
  roots.push(root)
  await act(async () => { root.render(React.createElement(mod.ControlsRoot, { ctx: ctx2 })) })
  await settle(); await settle()
  await nav.openPlace(el, 'setup')
  const bad = q(el, '.rc[role=region][aria-label="Is everything working"] .rc-msg[data-tone=bad]')
  assert.match(bad.textContent, /^Ruby did not report on how it is running\./)
  none(hook(el, 'health'))
  assert.ok(![...ctx.calls, ...ctx2.calls].some((c) => c.method === 'POST'))
})

test('before Ruby\u2019s first check the model is not known, which is neither fine nor a problem', () => {
  const a = { alerts: 0, model_health: { state: 'unknown', code: 'no_ticks' }, inbox: { state: 'unknown', code: 'no_ticks' }, cron: { ok: true, jobs: [] }, ticks: { ok: true, recent: [] } }
  const lines = mod.healthLines(a)
  assert.deepEqual([lines[0].tone, lines[0].text], ['unknown', 'Ruby has not run her first check yet.'])
  assert.deepEqual(mod.healthVerdict(a, lines), { tone: 'none', text: 'Not sure' })
  assert.equal(mod.healthLines({ ...a, model_health: { state: 'unknown', code: 'internal:X' } })[0].tone, 'bad')
})
