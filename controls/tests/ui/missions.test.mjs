// Ruby Controls Missions (Beta 5), shown as Goals & routines > Prep work, in jsdom with the host Desktop's own React, plugin.js unmodified. The backend is a
// scripted ctx.rest double that answers exactly the shapes dashboard/plugin_api.py returns for /missions/*
// (tests/test_backend_missions.py proves those against the real host). Invented data only.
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
const fx4 = (n) => read(new URL(`./fixtures/v4/${n}.json`, import.meta.url))
const fx5 = (n) => read(new URL(`./fixtures/v5/${n}.json`, import.meta.url))
const SCOPE = { state: 'ruby', profile: 'ruby', target: 'ruby' }
const DESC4 = fx4('describe')
const DESC5 = fx5('describe')
const state4 = { ok: true, plugin: 'ruby-controls', version: '0.6.0', contract: 'ruby-controls/v4', contract_sha256: DESC4.contract_sha256,
  scope: SCOPE, describe: DESC4, status: fx4('status-v4-after') }
const v5on = { ok: true, scope: SCOPE, v5: { ok: true, contract: 'ruby-controls/v5', contract_sha256: DESC5.contract_sha256, describe: DESC5, status: fx5('status') } }
const v5off = { ok: true, scope: SCOPE, v5: { ok: false, code: 'needs_v5' } }
const OFF = { local_brief: 'off', local_drafts: 'off', deadline_check: 'off', public_research: 'off' }
const ON = { local_brief: 'auto', local_drafts: 'ask', deadline_check: 'auto', public_research: 'off' }
const summary = (over = {}) => ({ ok: true, revision: 1, enabled: false, capabilities: { ...OFF }, missions: [], proposals: [], ...over })
const mstate = (m) => ({ ok: true, plugin: 'ruby-controls', version: '0.6.0', scope: SCOPE, missions: m })
const BUSY = summary({ revision: 3, enabled: true, capabilities: { ...ON },
  missions: [{ id: 'm-1', state: 'ready', kind: 'conference' }, { id: 'm-2', state: 'complete', kind: 'deadline' },
    { id: 'm-3', state: 'waiting_approval', kind: 'meeting' }, { id: 'm-4', state: 'cancelled', kind: 'comparison' }],
  proposals: [{ id: 'p-1', kind: 'raise_priority' }] })
const intentFor = (body, effects = ['Ruby does the thing.']) => ({ ok: true, intent: 'i'.repeat(40), expires_in_s: 120, op: body.op,
  payload: body.payload, effects, target_profile: 'ruby' })
const httpErr = (status, body) => new Error(`${status}: ${JSON.stringify(body)}`)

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
const settle = async () => { await act(async () => { await new Promise((r) => setTimeout(r, 0)) }) }
async function mount(ctx) {
  const el = document.createElement('div')
  document.body.appendChild(el)
  const root = createRoot(el)
  await act(async () => { root.render(React.createElement(mod.ControlsRoot, { ctx })) })
  await settle(); await settle()
  return { el, root }
}
const byText = (el, t) => [...el.querySelectorAll('button')].find((b) => b.textContent.trim() === t)
const byLabel = (el, t) => el.querySelector(`[aria-label="${t}"]`)
async function click(n) { await act(async () => { n.dispatchEvent(new window.MouseEvent('click', { bubbles: true })) }); await settle() }
const missionWrites = (calls) => calls.filter((c) => c.method === 'POST' && c.path.startsWith('/missions/'))
const panel = (el) => el.querySelector('[role=region][aria-label="Ruby Prep work"]')
// Stable hooks of the Prep work markup: the main switch (Ruby's `enabled`), one segmented control per thing Ruby may
// prepare (Off / Ask me first / Automatic = off / ask / auto), the save and undo buttons, the confirm box drawn next to
// the control that asked with its two buttons, and the result line with the code under "Technical details".
const main = (el) => el.querySelector('[data-rc=switch-prep]')
const isOn = (el) => main(el).getAttribute('aria-checked') === 'true'
const seg = (el, k) => el.querySelector(`[data-rc="seg-prep-${k}"]`)
const mode = (el, k) => seg(el, k).querySelector('[aria-pressed=true]').dataset.value
const modeLocked = (el, k) => [...seg(el, k).querySelectorAll('button')].every((b) => b.disabled)
const choose = (el, k, v) => click(seg(el, k).querySelector(`[data-value="${v}"]`))
const save = (el) => el.querySelector('[data-rc=prep-save]')
const undo = (el) => el.querySelector('[data-rc=prep-undo]')
const box = (el) => el.querySelector('[data-rc^="confirm-prep-"]')
const yes = (el) => { const b = box(el); return b ? b.querySelector('[data-rc=confirm-yes]') : null }
const no = (el) => { const b = box(el); return b ? b.querySelector('[data-rc=confirm-no]') : null }
const status = (el) => panel(el).querySelector('[data-rc=missions-status]')
const msgs = (el, tone) => [...panel(el).querySelectorAll(`[data-rc=prep-msg]${tone ? `[data-tone=${tone}]` : ''}`)]
const msgText = (m) => m.querySelector('[data-rc=msg-text]').textContent
const msgCode = (m) => { const c = m.querySelector('[data-rc=code] code'); return c ? c.textContent : null }
async function openMissions(script) {
  const ctx = makeCtx({ '/state': state4, '/v5/state': v5off, ...script })
  const { el } = await mount(ctx)
  await nav.openPlace(el, 'helps', 'prep')
  return { ctx, el }
}

test.beforeEach(() => { sdk.host.state.profile.set('ruby'); document.body.innerHTML = '' })

test('older backend without the missions route: no Goals & routines place, no Prep work, settings page unchanged', async () => {
  const ctx = makeCtx({ '/state': state4, '/v5/state': v5off })
  const { el } = await mount(ctx)
  assert.deepEqual(nav.places(el), ['home', 'schedule', 'style'])
  assert.equal(nav.placeTab(el, 'helps'), null)
  assert.equal(panel(el), null)
  assert.ok(el.querySelector('[aria-label="Ruby Controls"]'))
  assert.deepEqual(missionWrites(ctx.calls), [])
})

test('other profile: Missions are never requested', async () => {
  sdk.host.state.profile.set('assistant')
  const ctx = makeCtx({ '/state': state4, '/v5/state': v5on, '/missions/state': mstate(summary()) })
  const { el } = await mount(ctx)
  assert.deepEqual(nav.places(el), [])
  assert.ok(!ctx.calls.some((c) => c.path.startsWith('/missions')))
})

test('Missions is the Prep work section of Goals & routines: beside Goals and Routines with v5, alone without', async () => {
  let ctx = makeCtx({ '/state': state4, '/v5/state': v5on, '/missions/state': mstate(summary()) })
  let { el } = await mount(ctx)
  assert.deepEqual(nav.places(el), ['home', 'schedule', 'helps', 'style', 'setup'])
  await nav.openPlace(el, 'helps')
  assert.deepEqual(nav.subs(el), ['goals', 'routines', 'prep'])
  assert.deepEqual(nav.subLabels(el), ['Goals', 'Routines', 'Prep work'])
  assert.equal(panel(el), null, 'Goals opens first')
  await nav.openSub(el, 'prep')
  assert.equal(nav.subTab(el, 'prep').getAttribute('aria-selected'), 'true')
  assert.ok(panel(el))
  document.body.innerHTML = ''
  ctx = makeCtx({ '/state': state4, '/v5/state': v5off, '/missions/state': mstate(summary()) });
  ({ el } = await mount(ctx))
  assert.deepEqual(nav.places(el), ['home', 'schedule', 'helps', 'style'])
  assert.match(el.textContent, /Goals, routines and topics need a newer version of Ruby\./)
  assert.ok(el.querySelector('[aria-label="Ruby Controls"]'), 'Home still shows the settings board')
  await nav.openPlace(el, 'helps', 'prep')
  assert.equal(nav.placeTab(el, 'helps').getAttribute('aria-selected'), 'true')
  assert.deepEqual(nav.subs(el), [], 'one live sub-section: no sub-bar')
  assert.equal(nav.currentSub(el), 'prep')
  assert.ok(panel(el))
})

test('missing settings: off, empty state, restrictions, nothing written by looking', async () => {
  const { ctx, el } = await openMissions({ '/missions/state': mstate(summary()) })
  const t = panel(el).textContent
  assert.match(t, /Prep work is off\./)
  assert.match(t, /Prep work is off, so Ruby prepares nothing/)
  assert.match(t, /No suggestions\./)
  assert.match(t, /What Ruby will never do here/)
  assert.match(t, /Buy or delete anything, whatever the settings say/)
  assert.match(t, /Approve its own work\. You do that, in Ruby\u2019s local tool on this computer; nothing on this page approves/)
  assert.equal(isOn(el), false)
  assert.equal(main(el).getAttribute('role'), 'switch')
  assert.equal(save(el).disabled, true, 'nothing to save until something changes')
  assert.deepEqual(missionWrites(ctx.calls), [])
})

for (const code of ['needs_missions', 'missions_unpinned', 'contract_mismatch', 'unsafe_path', 'mission_bad_reply', 'mission_unavailable']) {
  test(`unavailable (${code}): explained, restrictions shown, no write control at all`, async () => {
    const { ctx, el } = await openMissions({ '/missions/state': mstate({ ok: false, code }) })
    const p = panel(el)
    assert.match(p.textContent, /Prep work is not available/)
    const why = p.querySelector('[data-rc=missions-unavailable] > p')
    assert.equal(why.textContent, mod.missionErrPlain(code), 'the reason in plain words')
    assert.ok(!why.textContent.includes(code), 'the code is not part of the sentence')
    assert.equal(p.querySelector('[data-rc=missions-unavailable] [data-rc=code] code').textContent, code, 'it stays available under Technical details')
    assert.match(p.textContent, /What Ruby will never do here/)
    assert.deepEqual([...p.querySelectorAll('button')].map((b) => b.textContent), [])
    assert.deepEqual(missionWrites(ctx.calls), [])
  })
}

test('settings: review -> confirm sends exactly the reviewed op and payload, once', async () => {
  let m = summary()
  const { ctx, el } = await openMissions({
    '/missions/state': () => mstate(m),
    '/missions/intent': (b) => intentFor(b, ['Turn Missions on.', 'Local brief: Off \u2192 Automatic.']),
    '/missions/commit': (b) => { m = summary({ revision: 2, enabled: true, capabilities: b.payload.capabilities }); return { ok: true, op: 'configure' } }
  })
  await click(main(el))
  await choose(el, 'local_brief', 'auto')
  assert.deepEqual(missionWrites(ctx.calls), [], 'editing sends nothing')
  await click(save(el))
  const w = missionWrites(ctx.calls)
  assert.equal(w.length, 1)
  assert.deepEqual(w[0].body, { target_profile: 'ruby', op: 'configure',
    payload: { revision: 1, enabled: true, capabilities: { ...OFF, local_brief: 'auto' } } })
  const review = byLabel(el, 'Check before Ruby changes anything')
  assert.ok(review)
  assert.equal(review, box(el))
  assert.ok(review.closest('[data-rc=mission-settings]'), 'the confirm box sits in the card that asked, not on top of the page')
  assert.equal(document.activeElement, review, 'keyboard focus moves to the confirm box')
  assert.deepEqual([...review.querySelectorAll('[data-rc=confirm-lines] li')].map((li) => li.textContent), ['Turn Missions on.', 'Local brief: Off \u2192 Automatic.'], 'Ruby\u2019s own words')
  assert.equal(save(el).disabled, true, 'locked while a confirm is open')
  assert.equal(main(el).disabled, true)
  const ok = yes(el)
  await act(async () => { ok.dispatchEvent(new window.MouseEvent('click', { bubbles: true })); ok.dispatchEvent(new window.MouseEvent('click', { bubbles: true })) })
  await settle()
  const commits = missionWrites(ctx.calls).filter((c) => c.path === '/missions/commit')
  assert.equal(commits.length, 1, 'one confirmation, one request')
  assert.deepEqual(commits[0].body, { target_profile: 'ruby', op: 'configure', intent: 'i'.repeat(40),
    payload: { revision: 1, enabled: true, capabilities: { ...OFF, local_brief: 'auto' } } })
  assert.deepEqual(msgs(el, 'ok').map(msgText), ['Prep work settings saved.'])
  assert.match(status(el).textContent, /Prep work is on\./)
  assert.equal(isOn(el), true)
  assert.equal(mode(el, 'local_brief'), 'auto')
  assert.equal(save(el).disabled, true, 'saved state is clean')
})

test('cancelling a confirm sends nothing; Discard prep work changes drops the draft', async () => {
  const { ctx, el } = await openMissions({ '/missions/state': mstate(summary()), '/missions/intent': (b) => intentFor(b) })
  await choose(el, 'deadline_check', 'ask')
  assert.equal(mode(el, 'deadline_check'), 'ask')
  await click(save(el))
  await click(no(el))
  assert.equal(byLabel(el, 'Check before Ruby changes anything'), null)
  assert.equal(undo(el).textContent, 'Discard prep work changes')
  await click(undo(el))
  assert.equal(mode(el, 'deadline_check'), 'off')
  assert.deepEqual(missionWrites(ctx.calls).map((c) => c.path), ['/missions/intent'])
})

test('a newer revision from another tab withdraws the open review; nothing is committed', async () => {
  let m = summary({ revision: 3, enabled: true, capabilities: { ...ON } })
  const { ctx, el } = await openMissions({ '/missions/state': () => mstate(m), '/missions/intent': (b) => intentFor(b) })
  await click(main(el))
  await click(save(el))
  assert.ok(yes(el))
  m = summary({ revision: 4, enabled: true, capabilities: { ...ON, local_drafts: 'off' } })
  await act(async () => { await ctx.poll() }); await settle()
  assert.equal(box(el), null)
  assert.match(msgText(msgs(el, 'warn')[0]), /changed in Ruby while this was open, so it can no longer be confirmed\. Nothing was changed/)
  assert.ok(!ctx.calls.some((c) => c.path === '/missions/commit'))
  assert.match(panel(el).textContent, /changed while you were editing/, 'the edited draft stays bound to its old base')
})

test('Ruby refuses at commit (second tab saved first): plain words, no retry', async () => {
  const { ctx, el } = await openMissions({ '/missions/state': mstate(summary()), '/missions/intent': (b) => intentFor(b),
    '/missions/commit': httpErr(409, { ok: false, code: 'stale_revision' }) })
  await click(main(el))
  await click(save(el))
  await click(yes(el))
  assert.deepEqual(msgs(el, 'bad').map(msgText), ['This changed somewhere else since Ruby checked it. Nothing was changed; try again.'])
  assert.equal(msgCode(msgs(el, 'bad')[0]), 'stale_revision')
  assert.equal(box(el), null)
  assert.equal(ctx.calls.filter((c) => c.path === '/missions/commit').length, 1)
})

test('refused review (malformed / denied): plain words with the code beside them, and nothing can be confirmed', async () => {
  const { ctx, el } = await openMissions({ '/missions/state': mstate(summary()), '/missions/intent': httpErr(400, { ok: false, code: 'invalid:capabilities' }) })
  await click(main(el))
  await click(save(el))
  assert.deepEqual(msgs(el, 'bad').map(msgText), ['Ruby refused this change. Nothing was changed.'])
  assert.equal(msgCode(msgs(el, 'bad')[0]), 'invalid:capabilities')
  assert.equal(box(el), null)
  assert.deepEqual(missionWrites(ctx.calls).map((c) => c.path), ['/missions/intent'], 'no commit after a refusal')
})

test('an incomplete review (no effects) cannot be confirmed', async () => {
  const { ctx, el } = await openMissions({ '/missions/state': mstate(summary()), '/missions/intent': (b) => ({ ...intentFor(b), effects: [] }) })
  await click(main(el))
  await click(save(el))
  assert.equal(box(el), null)
  assert.match(panel(el).textContent, /did not give a complete answer, so this cannot be confirmed/)
  assert.deepEqual(missionWrites(ctx.calls).map((c) => c.path), ['/missions/intent'])
})

test('an expired review cannot be confirmed', async () => {
  const { ctx, el } = await openMissions({ '/missions/state': mstate(summary()), '/missions/intent': (b) => ({ ...intentFor(b), expires_in_s: 0.02 }) })
  await click(main(el))
  await click(save(el))
  await act(async () => { await new Promise((r) => setTimeout(r, 120)) }); await settle()
  assert.equal(yes(el).disabled, true)
  assert.ok(el.querySelector('[data-rc=expired]'))
  await click(yes(el))
  assert.ok(!ctx.calls.some((c) => c.path === '/missions/commit'))
})

test('a failed refresh marks Missions stale and blocks every change', async () => {
  let fail = false
  const { ctx, el } = await openMissions({ '/missions/state': () => (fail ? httpErr(503, { detail: 'down' }) : mstate(BUSY)) })
  fail = true
  await act(async () => { await ctx.poll() }); await settle()
  assert.ok(el.querySelector('[data-rc=stale]'))
  assert.match(panel(el).textContent, /Ready to read/, 'last good view kept')
  for (const b of panel(el).querySelectorAll('button')) assert.equal(b.disabled, true, b.textContent)
})

test('Ready for you: states and kinds in plain words, actions only where they apply, never an approve button', async () => {
  const { el } = await openMissions({ '/missions/state': mstate(BUSY) })
  const p = panel(el)
  assert.equal(p.querySelector('[data-rc=mission-counts]').textContent, '4 pieces of prep work: 1 ready to prepare, 1 ready to read, 1 waiting for your approval in ruby\u2019s local tool, 1 cancelled.')
  assert.equal(p.querySelector('section[aria-label="Ready for you"] h2').textContent, 'Ready for you')
  const li = (id) => p.querySelector(`[data-mission="${id}"]`)
  const btns = (id) => [...li(id).querySelectorAll('button')].map((b) => b.textContent)
  assert.deepEqual(btns('m-1'), ['Cancel\u2026'])
  assert.deepEqual(btns('m-2'), ['Yes', 'No', 'Too late', 'It was wrong', 'Undo\u2026'])
  assert.match(li('m-2').textContent, /Was it useful\?/)
  assert.deepEqual(btns('m-3'), ['Cancel\u2026'])
  assert.match(li('m-3').textContent, /This page cannot approve\./)
  assert.deepEqual(btns('m-4'), [])
  assert.match(li('m-1').textContent, /Conference packet/)
  assert.match(li('m-2').textContent, /Deadline checklist/)
  assert.ok(![...p.querySelectorAll('button')].some((b) => /approve/i.test(b.textContent)))
  assert.ok(byLabel(el, 'Cancel Conference packet #1'), 'each action names its piece of prep work for screen readers')
  for (const v of ['Useful', 'Not useful', 'Too late', 'Incorrect']) assert.ok(byLabel(el, `Feedback for Deadline checklist #2: ${v}`), v)
})

for (const [label, op, payload, done] of [
  ['Cancel Conference packet #1', 'cancel', { revision: 3, id: 'm-1' }, /Conference packet #1 was cancelled\./],
  ['Undo Deadline checklist #2', 'undo', { revision: 3, id: 'm-2' }, /Deadline checklist #2 was undone\./],
  ['Accept suggestion 1: Prepare things like this one earlier', 'decide', { revision: 3, id: 'p-1', accept: true }, /Suggestion accepted\./],
  ['Reject suggestion 1: Prepare things like this one earlier', 'decide', { revision: 3, id: 'p-1', accept: false }, /Suggestion rejected\./]
]) {
  test(`${op}: ${label} goes intent -> confirm -> commit with the exact payload`, async () => {
    const { ctx, el } = await openMissions({ '/missions/state': mstate(BUSY), '/missions/intent': (b) => intentFor(b),
      '/missions/commit': { ok: true, op } })
    await click(byLabel(el, label))
    assert.deepEqual(missionWrites(ctx.calls).map((c) => [c.path, c.body]), [['/missions/intent', { target_profile: 'ruby', op, payload }]], 'nothing is committed before the confirm')
    await click(yes(el))
    assert.deepEqual(missionWrites(ctx.calls)[1].body, { target_profile: 'ruby', op, payload, intent: 'i'.repeat(40) })
    assert.equal(missionWrites(ctx.calls).length, 2)
    assert.match(msgText(msgs(el, 'ok')[0]), done)
  })
}

test('feedback: the chosen label is what is reviewed and committed', async () => {
  const { ctx, el } = await openMissions({ '/missions/state': mstate(BUSY), '/missions/intent': (b) => intentFor(b), '/missions/commit': { ok: true, op: 'feedback' } })
  await click(byLabel(el, 'Feedback for Deadline checklist #2: Too late'))
  assert.match(byLabel(el, 'Check before Ruby changes anything').textContent, /Feedback for Deadline checklist #2: Too late/)
  assert.ok(box(el).closest('[data-mission="m-2"]'), 'the confirm box sits in the row that asked')
  await click(yes(el))
  assert.deepEqual(missionWrites(ctx.calls).map((c) => c.body.payload), [{ revision: 3, id: 'm-2', label: 'too_late' }, { revision: 3, id: 'm-2', label: 'too_late' }])
})

test('reset learning goes through review too', async () => {
  const { ctx, el } = await openMissions({ '/missions/state': mstate(BUSY), '/missions/intent': (b) => intentFor(b, ['Reset what Ruby learned.']), '/missions/commit': { ok: true, op: 'reset' } })
  await click(el.querySelector('[data-rc=prep-reset]'))
  assert.ok(!ctx.calls.some((c) => c.path === '/missions/commit'), 'never without the confirm')
  assert.deepEqual([...box(el).querySelectorAll('[data-rc=confirm-lines] li')].map((li) => li.textContent), ['Reset what Ruby learned.'])
  await click(yes(el))
  assert.deepEqual(missionWrites(ctx.calls).map((c) => [c.path, c.body.op]), [['/missions/intent', 'reset'], ['/missions/commit', 'reset']])
})

test('hostile strings render inertly; unknown states and kinds are named as unknown, not echoed as labels', async () => {
  const evil = '<img src=x onerror="globalThis.PWNED=1">'
  const m = summary({ revision: 2, enabled: true, capabilities: { ...ON },
    missions: [{ id: evil, state: 'teleporting', kind: evil }], proposals: [{ id: 'p-x', kind: 'grant_more' }] })
  const { el } = await openMissions({ '/missions/state': mstate(m) })
  const p = panel(el)
  assert.equal(p.querySelector('img'), null)
  assert.equal(globalThis.PWNED, undefined)
  assert.match(p.textContent, /Unknown state/)
  assert.match(p.textContent, /Unrecognised kind/)
  assert.match(p.textContent, /Unrecognised suggestion/)
  assert.equal(byLabel(el, 'Accept suggestion 1: Unrecognised suggestion').disabled, true, 'an unknown suggestion cannot be accepted')
  assert.ok(p.querySelector('[data-rc=mission-short]').getAttribute('title').includes(evil), 'Ruby\u2019s code for it is kept as inert text (a title)')
  assert.equal(p.querySelector(`[data-mission]`).getAttribute('data-mission'), evil)
})

test('a malformed summary is read-only', async () => {
  const { el } = await openMissions({ '/missions/state': mstate({ ...summary(), capabilities: { ...OFF, send: 'auto' } }) })
  const p = panel(el)
  assert.ok(p.querySelector('[data-rc=missions-unreadable]'))
  assert.deepEqual([...p.querySelectorAll('button')].map((b) => b.textContent), [])
})

test('pure helpers', () => {
  assert.equal(mod.missionsUsable(summary()), true)
  assert.equal(mod.missionsUsable({ ...summary(), revision: -1 }), false)
  assert.equal(mod.missionsUsable({ ...summary(), gate: 7 }), false)
  assert.equal(mod.missionsUsable({ ...summary(), hold: 'yes' }), false)
  assert.equal(mod.missionsUsable({ ...summary(), gate: null, hold: false, stop: true }), true)
  assert.deepEqual(mod.missionGate(summary({ enabled: true, gate: 'stopped' })), { notSetUp: false, held: false, stopped: true, stopOnRecord: false, blocked: null, on: false })
  assert.deepEqual(mod.missionGate(summary({ revision: 0 })), { notSetUp: true, held: false, stopped: false, stopOnRecord: false, blocked: null, on: false })
  assert.equal(mod.missionGate(summary({ gate: 'held' })).held, true)
  assert.equal(mod.missionGate(summary({ stop: true })).stopOnRecord, true)
  assert.equal(mod.missionGate(summary({ stop: true, gate: null })).stopOnRecord, false, 'Ruby says its gate is open')
  assert.equal(mod.missionsUsable({ ...summary(), revision: 1.5 }), false)
  assert.equal(mod.missionsUsable({ ...summary(), capabilities: { ...OFF, local_brief: 'always' } }), false)
  assert.equal(mod.missionsUsable({ ...summary(), missions: [{ id: 1, state: 'ready', kind: 'meeting' }] }), false)
  assert.equal(mod.missionCountsText([]), 'Nothing prepared yet.')
  assert.equal(mod.missionCountsText([{ state: 'complete' }]), '1 piece of prep work: 1 ready to read.')
  assert.match(mod.missionErrText('needs_missions'), /cannot do prep work yet.*\(needs_missions\)/)
  assert.equal(mod.missionErrText('needs_missions'), `${mod.missionErrPlain('needs_missions')} (needs_missions)`)
  assert.equal(mod.missionErrPlain('constructor'), 'Ruby refused this change. Nothing was changed.')
  assert.match(mod.missionErrText('weird_code'), /Ruby refused this change\. Nothing was changed\. \(weird_code\)/)
  assert.equal(mod.missionStateText('__proto__'), 'Unknown state')
  assert.equal(mod.missionKindText('constructor'), 'Unrecognised kind')
})

// ---------- W3: unconfigured, held and stopped rendering (never loosens Ruby's policy) ----------

const buttons = (el) => [...panel(el).querySelectorAll('button')]

test('not set up (revision 0): says so, every write control is disabled, nothing is requested', async () => {
  const { ctx, el } = await openMissions({ '/missions/state': mstate(summary({ revision: 0 })) })
  const p = panel(el)
  assert.match(p.querySelector('[data-rc=missions-status]').textContent, /Prep work is not set up/)
  assert.ok(p.querySelector('[data-rc=missions-setup-note]'))
  assert.match(p.textContent, /Nothing is set up, so Ruby prepares nothing/)
  assert.equal(main(el).disabled, true)
  for (const k of mod.MISSION_CAPS) assert.equal(modeLocked(el, k), true, k)
  for (const b of buttons(el)) assert.equal(b.disabled, true, b.textContent)
  for (const b of buttons(el)) await click(b)
  assert.deepEqual(missionWrites(ctx.calls), [])
})

test('held (HOLD on record): Missions can be turned off, never on; modes lock while on', async () => {
  const { ctx, el } = await openMissions({ '/missions/state': mstate(summary({ revision: 4, enabled: true, capabilities: { ...ON }, hold: true, stop: true })),
    '/missions/intent': (b) => intentFor(b, ['Turn Missions off: Ruby starts no new mission work.']) })
  const p = panel(el)
  assert.match(p.querySelector('[data-rc=missions-status]').textContent, /Ruby is paused, so no prep work is done/)
  assert.equal(p.querySelector('[data-rc=missions-status]').getAttribute('data-tone'), 'warn')
  assert.equal(modeLocked(el, 'local_brief'), true, 'a mode change would re-consent: locked while on')
  assert.equal(p.querySelector('[data-rc=missions-consent-note]'), null, 'no consent wording while enabling is refused')
  assert.equal(main(el).disabled, false)
  await click(main(el))   // off
  assert.equal(isOn(el), false)
  assert.equal(modeLocked(el, 'local_brief'), false, 'with Missions off, modes may change')
  await click(save(el))
  assert.deepEqual(missionWrites(ctx.calls)[0].body.payload, { revision: 4, enabled: false, capabilities: { ...ON } })
  await click(no(el))
  assert.equal(main(el).disabled, true, 'it cannot be switched back on while Ruby is held')
  await click(main(el))
  assert.equal(isOn(el), false)
})

test('held and off: the switch cannot be turned on', async () => {
  const { el } = await openMissions({ '/missions/state': mstate(summary({ revision: 4, enabled: false, hold: true })) })
  assert.equal(main(el).disabled, true)
  assert.equal(save(el).disabled, true)
})

test('missions_held refusal is shown in plain words', async () => {
  const { el } = await openMissions({ '/missions/state': mstate(summary({ revision: 4 })), '/missions/intent': httpErr(409, { ok: false, code: 'missions_held' }) })
  await click(main(el))
  await click(save(el))
  assert.match(msgText(msgs(el, 'bad')[0]), /^Ruby is paused, so prep work cannot be turned on now\./)
  assert.equal(msgCode(msgs(el, 'bad')[0]), 'missions_held')
  assert.equal(box(el), null)
})

// W4: a STOP that pauses Missions is resumed only by turning them off (saved), then on (saved): two reviews, never a
// mode save. These replace the W3 "turning on resumes" tests (contract changed in W4).
test('stopped (Ruby reports its STOP pauses Missions): resume is Off then On, each reviewed; never one save', async () => {
  let m = summary({ revision: 5, enabled: true, capabilities: { ...ON }, gate: 'stopped', hold: false, stop: true, held: false })
  const commits = []
  let n = 0   // a fresh nonce per review, as the backend mints
  const { ctx, el } = await openMissions({ '/missions/state': () => mstate(m),
    '/missions/intent': (b) => ({ ...intentFor(b, b.payload.enabled ? ['Turn Missions on.', 'A STOP is on record. Turning Missions on is your fresh consent from now: that STOP no longer pauses Missions.'] : ['Turn Missions off: Ruby starts no new mission work.']), intent: `${++n}`.padEnd(40, 'i') }),
    '/missions/commit': (b) => {
      commits.push({ ruby: m.enabled, sent: b.payload.enabled })
      m = b.payload.enabled ? summary({ revision: 7, enabled: true, capabilities: { ...ON }, gate: null, hold: false, stop: true, held: false })
        : summary({ revision: 6, enabled: false, capabilities: { ...ON }, gate: 'disabled', hold: false, stop: true, held: false })
      return { ok: true, op: 'configure' }
    } })
  const p = panel(el)
  assert.match(p.querySelector('[data-rc=missions-status]').textContent, /Prep work is stopped.*turn prep work off and save, then turn it on and save/)
  assert.equal(isOn(el), true, 'the switch shows Ruby\u2019s own setting')
  assert.match(p.querySelector('[data-rc=missions-stop-chip]').textContent, /Paused by your Stop/)
  assert.equal(modeLocked(el, 'local_brief'), true, 'no mode save while the STOP pauses them')
  assert.equal(save(el).disabled, true)
  assert.match(p.querySelector('[data-rc=missions-locked-reason]').textContent, /turn prep work off and save, then turn it on and save/)
  assert.equal(p.querySelector('[data-rc=missions-consent-note]'), null)
  await click(main(el))                              // step 1: off
  assert.equal(modeLocked(el, 'local_brief'), false)
  await click(save(el))
  assert.deepEqual(missionWrites(ctx.calls)[0].body.payload, { revision: 5, enabled: false, capabilities: { ...ON } })
  await click(yes(el))
  assert.equal(isOn(el), false)
  assert.match(panel(el).querySelector('[data-rc=missions-status]').textContent, /Prep work is off\./)
  await click(main(el))                              // step 2: on, a separate review naming the STOP
  assert.match(panel(el).querySelector('[data-rc=missions-consent-note]').textContent, /A Stop is on record\. Turning prep work on is your fresh consent/)
  await click(save(el))
  const w = missionWrites(ctx.calls).filter((c) => c.path === '/missions/intent')
  assert.deepEqual(w[1].body.payload, { revision: 6, enabled: true, capabilities: { ...ON } })
  assert.match(byLabel(el, 'Check before Ruby changes anything').textContent, /Turn Missions on\..*fresh consent/)
  await click(yes(el))
  assert.deepEqual(commits, [{ ruby: true, sent: false }, { ruby: false, sent: true }], 'never enabled:true while Ruby was on')
  assert.match(panel(el).querySelector('[data-rc=missions-status]').textContent, /Prep work is on\./)
})

test('stopped: a mode cannot be changed with Missions on, and Ruby Controls\u2019 refusal is explained', async () => {
  const { el } = await openMissions({ '/missions/state': mstate(summary({ revision: 5, enabled: true, capabilities: { ...ON }, gate: 'stopped', stop: true, hold: false, held: false })),
    '/missions/intent': httpErr(409, { ok: false, code: 'missions_stopped' }) })
  for (const k of mod.MISSION_CAPS) assert.equal(modeLocked(el, k), true, k)
  assert.match(mod.missionErrText('missions_stopped'), /cannot start it again\. To start it again, turn prep work off and save, then turn it on and save\..*\(missions_stopped\)/)
})

test('STOP on record without a gate report (older adapter): treated as stopped; resume is Off then On', async () => {
  const { el } = await openMissions({ '/missions/state': mstate(summary({ revision: 5, enabled: true, capabilities: { ...ON }, hold: false, stop: true })) })
  const p = panel(el)
  assert.match(p.querySelector('[data-rc=missions-status]').textContent, /did not say whether that Stop pauses it, so treat it as stopped/)
  assert.equal(isOn(el), true)
  assert.ok(p.querySelector('[data-rc=missions-stop-chip]'))
  assert.equal(modeLocked(el, 'local_drafts'), true)
  assert.equal(save(el).disabled, true)
  assert.equal(p.querySelector('[data-rc=missions-consent-note]'), null, 'no save with Missions on can re-consent')
})

test('opening Prep work re-reads Ruby at once: a Stop pressed on Home shows without waiting for a poll', async () => {
  let m = summary({ revision: 4, enabled: true, capabilities: { ...ON }, hold: false, stop: false })
  const ctx = makeCtx({ '/state': state4, '/v5/state': v5off, '/missions/state': () => mstate(m) })
  const { el } = await mount(ctx)
  await nav.openPlace(el, 'helps', 'prep')
  assert.match(panel(el).querySelector('[data-rc=missions-status]').textContent, /Prep work is on\./)
  await nav.openPlace(el, 'home')
  m = summary({ revision: 4, enabled: true, capabilities: { ...ON }, hold: true, stop: true })
  await nav.openPlace(el, 'helps', 'prep')
  await settle()
  assert.match(panel(el).querySelector('[data-rc=missions-status]').textContent, /Ruby is paused/)
})

test('another closing code from Ruby is shown in plain words with the code beside them', async () => {
  const { el } = await openMissions({ '/missions/state': mstate(summary({ revision: 5, enabled: true, capabilities: { ...ON }, gate: 'environment_changed' })) })
  const st = panel(el).querySelector('[data-rc=missions-status]')
  assert.equal(st.querySelector('span').textContent, 'Prep work is on, but Ruby says it cannot run right now. Nothing is prepared until Ruby\u2019s own check passes again.')
  assert.equal(st.querySelector('[data-rc=code] code').textContent, 'environment_changed', 'the code Ruby gave, beside the sentence')
  assert.equal(st.getAttribute('data-tone'), 'warn')
  assert.equal(mod.missionGate(summary({ enabled: false, gate: 'disabled' })).blocked, null)
})

// ---------- W4 controlsfix: actual gate, revocation notice, distinguishable rows, ready state, diagnostics ----------

const hex = (c) => c.repeat(24)

test('expired pause (HOLD marker on record, Ruby gate open): not shown as paused, modes usable', async () => {
  const { el } = await openMissions({ '/missions/state': mstate(summary({ revision: 4, enabled: true, capabilities: { ...ON }, gate: null, hold: true, held: false, stop: false })) })
  const p = panel(el)
  assert.match(p.querySelector('[data-rc=missions-status]').textContent, /^Prep work is on\./)
  assert.doesNotMatch(p.textContent, /Ruby is paused/)
  assert.match(p.querySelector('[data-rc=missions-hold-expired]').textContent, /has ended: Ruby says prep work is running/)
  assert.equal(modeLocked(el, 'local_brief'), false)
  assert.equal(main(el).disabled, false)
})

test('Missions off: an expired pause allows turning on; a HOLD in force (backend reading) does not', async () => {
  let { el } = await openMissions({ '/missions/state': mstate(summary({ revision: 4, gate: 'disabled', hold: true, held: false, stop: false })) })
  assert.equal(main(el).disabled, false)
  assert.match(panel(el).querySelector('[data-rc=missions-hold-expired]').textContent, /does not pause prep work/)
  document.body.innerHTML = '';
  ({ el } = await openMissions({ '/missions/state': mstate(summary({ revision: 4, gate: 'disabled', hold: true, held: true, stop: false })) }))
  assert.equal(main(el).disabled, true)
  assert.match(panel(el).querySelector('[data-rc=missions-locked-reason]').textContent, /cannot be turned on until Ruby resumes/)
  assert.equal(panel(el).querySelector('[data-rc=missions-hold-expired]'), null)
})

test('missionGate: Ruby\u2019s gate and the backend reading decide; the marker alone only when neither says', () => {
  assert.equal(mod.missionGate(summary({ hold: true, gate: null })).held, false, 'Ruby says its gate is open')
  assert.equal(mod.missionGate(summary({ hold: true, gate: null, held: false })).held, false)
  assert.equal(mod.missionGate(summary({ hold: true, held: false })).held, false)
  assert.equal(mod.missionGate(summary({ hold: true })).held, true, 'older shape: the marker counts')
  assert.equal(mod.missionGate(summary({ hold: true, gate: 'disabled' })).held, true)
  assert.equal(mod.missionGate(summary({ gate: 'held', held: false })).held, true, 'Ruby\u2019s hold always wins')
  assert.equal(mod.missionGate(summary({ gate: 'stop_invalid' })).held, true)
  assert.equal(mod.missionGate(summary({ held: true, gate: null })).held, true)
})

test('Off -> On with a STOP on record (Missions off): the draft and the review name the STOP', async () => {
  for (const extra of [{ gate: 'disabled', held: false }, {}]) {   // new and older summary shapes
    document.body.innerHTML = ''
    const { ctx, el } = await openMissions({ '/missions/state': mstate(summary({ revision: 4, hold: false, stop: true, ...extra })),
      '/missions/intent': (b) => intentFor(b, ['Turn Missions on.', 'A STOP is on record. Turning Missions on is your fresh consent from now: that STOP no longer pauses Missions.']) })
    assert.equal(panel(el).querySelector('[data-rc=missions-consent-note]'), null, 'nothing before the switch moves')
    await click(main(el))
    assert.match(panel(el).querySelector('[data-rc=missions-consent-note]').textContent, /A Stop is on record/)
    await click(save(el))
    assert.match(box(el).textContent, /A STOP is on record\. Turning Missions on is your fresh consent/, 'Ruby\u2019s own words in the confirm')
    assert.deepEqual(missionWrites(ctx.calls)[0].body.payload, { revision: 4, enabled: true, capabilities: { ...OFF } })
  }
})

test('revocations pending (summary): a plain notice, never a claim that anything outside was cancelled', async () => {
  const { el } = await openMissions({ '/missions/state': mstate(summary({ revision: 4, revocations_pending: true, gate: 'disabled', held: false })) })
  const box = panel(el).querySelector('[data-rc=missions-revocations]')   // (shadows the confirm-box helper on purpose)
  assert.match(box.textContent, /has not confirmed that the prep work approvals it passed on were withdrawn/)
  assert.match(box.textContent, /nothing outside this computer is confirmed as cancelled/)
  assert.equal(mod.missionsUsable(summary({ revocations_pending: 'yes' })), false)
  assert.equal(mod.missionsUsable(summary({ held: 1 })), false)
  document.body.innerHTML = ''
  const old = await openMissions({ '/missions/state': mstate(summary({ revision: 4 })) })
  assert.equal(panel(old.el).querySelector('[data-rc=missions-revocations]'), null, 'absent = nothing pending')
})

test('revocations pending (cancel reply): done on this computer, the uncertainty is said', async () => {
  const { el } = await openMissions({ '/missions/state': mstate(BUSY), '/missions/intent': (b) => intentFor(b),
    '/missions/commit': { ok: true, op: 'cancel', revocations_pending: true } })
  await click(byLabel(el, 'Cancel Conference packet #1'))
  await click(yes(el))
  const msg = [...panel(el).querySelectorAll('[role=status]')].map((n) => n.textContent).join(' ')
  assert.match(msg, /Done on this computer\. Conference packet #1 was cancelled\./)
  assert.match(msg, /nothing outside this computer is confirmed as cancelled/)
  assert.equal(panel(el).querySelector('[data-tone=warn][role=status]') !== null, true)
})

test('same-kind missions are told apart by a short safe label; ready packets are prominent with viewer guidance', async () => {
  const list = [{ id: 'm-a1b2c3' + hex('0').slice(6), state: 'complete', kind: 'conference' },
    { id: 'm-a1b2c3' + hex('1').slice(6), state: 'complete', kind: 'conference' },
    { id: 'm-ffee01' + hex('2').slice(6), state: 'complete', kind: 'conference' },
    { id: 'm-' + hex('3'), state: 'ready', kind: 'conference' }]
  const ctx = makeCtx({ '/state': state4, '/v5/state': v5off, '/missions/state': mstate(summary({ revision: 3, enabled: true, capabilities: { ...ON }, missions: list })) })
  const { el } = await mount(ctx)
  const badge = nav.placeBadge(el, 'helps')
  assert.equal(badge.textContent, '3')
  assert.equal(badge.getAttribute('aria-label'), '3 ready to read')
  assert.equal(nav.placeBadge(el, 'setup'), null)
  await nav.openPlace(el, 'helps', 'prep')
  const p = panel(el)
  const chips = [...p.querySelectorAll('[data-rc=mission-short]')].map((n) => n.textContent)
  assert.equal(new Set(chips).size, 4, `distinct: ${chips}`)
  assert.ok(chips.every((c) => /^#[0-9a-f]{6,24}$/.test(c)), String(chips))
  assert.deepEqual(chips.slice(0, 3), ['#a1b2c30', '#a1b2c31', '#ffee012'], 'one length for all, the shortest that is unique')
  assert.match(p.querySelector('[data-rc=missions-ready]').textContent, /^3 prepared packets are ready to read\. Open them in Ruby\u2019s local viewer/)
  const viewers = [...p.querySelectorAll('[data-rc=mission-viewer]')]
  assert.equal(viewers.length, 3, 'only finished packets get the viewer line')
  assert.match(viewers[0].textContent, new RegExp(`inspect ${list[0].id} lists its files, then ruby_mission_setup.py --data-dir <Ruby workspace> read a-<file id>`))
  assert.ok(!/\/Users\/|workspace\//.test(p.textContent), 'no real path on the page')
})

test('short labels: pure helper extends only as far as needed; hostile ids get no viewer command', async () => {
  const ids = mod.missionShortIds([{ id: 'm-abcdef01' }, { id: 'm-abcdef02' }, { id: 'm-1' }])
  assert.deepEqual([...ids.values()], ['abcdef01', 'abcdef02', '1'])
  assert.deepEqual([...mod.missionShortIds([{ id: 'm-' + hex('a') }]).values()], ['aaaaaa'])
  const evil = '<img src=x onerror="globalThis.PWNED=1">'
  const { el } = await openMissions({ '/missions/state': mstate(summary({ revision: 2, enabled: true, capabilities: { ...ON }, missions: [{ id: evil, state: 'complete', kind: 'meeting' }] })) })
  assert.equal(panel(el).querySelector('[data-rc=mission-viewer]'), null)
  assert.equal(panel(el).querySelector('img'), null)
  assert.equal(globalThis.PWNED, undefined)
})

test('held: the reason for locked controls is said, and disabled controls are styled as disabled', async () => {
  const { el } = await openMissions({ '/missions/state': mstate(summary({ revision: 4, enabled: true, capabilities: { ...ON }, hold: true, held: true, gate: 'held' })) })
  assert.match(panel(el).querySelector('[data-rc=missions-locked-reason]').textContent, /these choices stay locked while prep work is on\. Turn prep work off to change them/)
  const src = readFileSync(new URL('../../desktop/plugin.js', import.meta.url), 'utf8')   // the shipped stylesheet
  assert.ok(src.includes('.rc :is(select,input):disabled{opacity:.5;cursor:not-allowed}'))
  // the Prep work controls are buttons now (a switch and segmented choices): those are styled as disabled too
  assert.ok(src.includes('.rc button:disabled{opacity:.5;cursor:default}'))
  assert.ok(src.includes('.rc-seg button:disabled{opacity:.5;cursor:default}'))
})

test('checkout diagnostics name the cause and the fix, not an update', () => {
  const crlf = mod.missionErrText('crlf_checkout')
  assert.match(crlf, /CRLF/)
  assert.match(crlf, /not out of date/)
  assert.match(crlf, /core\.autocrlf=false/)
  assert.match(mod.missionErrText('checkout_group_writable'), /private clone with umask 077.*\(checkout_group_writable\)/)
  assert.match(mod.missionErrText('invalidate_failed'), /could not confirm.*withdrawn.*Nothing was changed/)
})

test('timing: a slow Missions read is never stacked by the poll; an explicit reload still runs', async () => {
  let n = 0
  let release = null
  const ctx = makeCtx({ '/state': state4, '/v5/state': v5off, '/missions/state': () => {
    n += 1
    return n === 3 ? new Promise((r) => { release = () => r(mstate(summary())) }) : mstate(summary())
  } })
  const { el } = await mount(ctx)
  await nav.openPlace(el, 'helps', 'prep')
  assert.equal(n, 2, 'mount + opening Prep work')
  act(() => { ctx.poll() })
  await settle()
  assert.equal(n, 3)
  await act(async () => { await ctx.poll(); await ctx.poll() }); await settle()
  assert.equal(n, 3, 'polls wait while the slow read runs')
  await act(async () => { release() }); await settle()
  await act(async () => { await ctx.poll() }); await settle()
  assert.equal(n, 4, 'the next poll runs once the read is back')
  assert.match(panel(el).querySelector('[data-rc=missions-status]').textContent, /Prep work is off\./)
})

test('a mission that did not find enough says so in plain words, not just Failed (issue #3)', async () => {
  const failed = (id, reason) => ({ id, state: 'failed', kind: 'meeting', ...(reason === undefined ? {} : { reason }) })
  const m = summary({ revision: 3, enabled: true, capabilities: { ...ON }, missions: [failed('m-a1', 'insufficient_evidence'),
    failed('m-b2', 'transient_error'), failed('m-c3', 'prepare_error'), failed('m-d4'), failed('m-e5', '__proto__')] })
  const { el } = await openMissions({ '/missions/state': mstate(m) })
  const row = (id) => el.querySelector(`[data-mission="${id}"]`)
  const why = (id) => { const p = row(id).querySelector('[data-rc=mission-reason]'); return p && p.textContent }
  assert.match(row('m-a1').textContent, /Not enough found/)
  assert.doesNotMatch(row('m-a1').textContent, /Failed/)
  assert.match(why('m-a1'), /did not find enough in the material/)
  assert.match(why('m-a1'), /will not try again by itself/)
  assert.match(why('m-a1'), /[Aa]dd material or make the goals clearer/)
  assert.match(row('m-b2').textContent, /Failed/)
  assert.match(why('m-b2'), /could not be read/)
  assert.match(why('m-c3'), /could not prepare this/)
  // an older Ruby sends no reason, and an unknown one is not shown
  for (const id of ['m-d4', 'm-e5']) { assert.match(row(id).textContent, /Failed/); assert.equal(why(id), null) }
  assert.equal(el.querySelector('[data-rc=mission-counts]').textContent, '5 pieces of prep work: 1 not enough found, 4 failed.')
  assert.equal(row('m-a1').querySelectorAll('button').length, 0)
})
