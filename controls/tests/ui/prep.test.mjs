// Ruby Controls — Goals & routines > Prep work (Beta 7, wave 2): Ruby's Missions in plain words. One card with the
// main switch and what Ruby may prepare, "Ready for you", and Ruby's suggestions. Every change still goes
// POST /missions/intent -> an explicit confirm drawn next to the control that asked -> POST /missions/commit with
// exactly the reviewed op and payload; this file pins that request log for every action, and that a paused, stopped,
// out-of-date, not-set-up or unreadable Prep work sends nothing. The backend is the scripted ctx.rest double of
// missions.test.mjs (the shapes dashboard/plugin_api.py returns). Invented data only.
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
const SCOPE = { state: 'ruby', profile: 'ruby', target: 'ruby' }
const DESC4 = fx4('describe')
const state4 = { ok: true, plugin: 'ruby-controls', version: '0.6.0', contract: 'ruby-controls/v4', contract_sha256: DESC4.contract_sha256,
  scope: SCOPE, describe: DESC4, status: fx4('status-v4-after') }
const v5off = { ok: true, scope: SCOPE, v5: { ok: false, code: 'needs_v5' } }
const OFF = { local_brief: 'off', local_drafts: 'off', deadline_check: 'off', public_research: 'off' }
const ON = { local_brief: 'auto', local_drafts: 'ask', deadline_check: 'auto', public_research: 'off' }
const summary = (over = {}) => ({ ok: true, revision: 1, enabled: false, capabilities: { ...OFF }, missions: [], proposals: [], ...over })
const mstate = (m) => ({ ok: true, plugin: 'ruby-controls', version: '0.6.0', scope: SCOPE, missions: m })
const ID = { ready: 'm-7f3a9c0d1e2b4a5f6c7d8e9f', done: 'm-0a1b2c3d4e5f60718293a4b5', wait: 'm-c0ffee00c0ffee00c0ffee00' }
const BUSY = summary({ revision: 3, enabled: true, capabilities: { ...ON },
  missions: [{ id: ID.ready, state: 'ready', kind: 'conference' }, { id: ID.done, state: 'complete', kind: 'deadline' }, { id: ID.wait, state: 'waiting_approval', kind: 'meeting' }],
  proposals: [{ id: 'p-9d8c7b6a', kind: 'raise_priority' }] })
const EFFECTS = ['Ruby says: first line.', 'Ruby says: second line.']
const intentFor = (body, over = {}) => ({ ok: true, intent: 'i'.repeat(40), expires_in_s: 120, op: body.op, payload: body.payload, effects: EFFECTS, target_profile: 'ruby', ...over })
const httpErr = (status, body) => new Error(`${status}: ${JSON.stringify(body)}`)

function makeCtx(script = {}) {
  const calls = []
  const ctx = {
    source: 'plugin:ruby-controls', calls, register: () => () => {}, registerMany: () => () => {}, onDispose: () => {},
    setInterval: (f) => { ctx.poll = f; return () => {} },
    setTimeout: (f, ms) => { const t = setTimeout(f, ms); if (t.unref) t.unref(); return () => clearTimeout(t) },
    rest: async (path, opts = {}) => {
      calls.push({ path, method: opts.method || 'GET', body: opts.body === undefined ? undefined : JSON.parse(JSON.stringify(opts.body)) })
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
async function open(script) {
  const ctx = makeCtx({ '/state': state4, '/v5/state': v5off, ...script })
  const el = document.createElement('div')
  document.body.appendChild(el)
  const root = createRoot(el)
  await act(async () => { root.render(React.createElement(mod.ControlsRoot, { ctx })) })
  await settle(); await settle()
  await nav.openPlace(el, 'helps', 'prep')
  return { ctx, el }
}
async function click(n) { assert.ok(n, 'element to click exists'); await act(async () => { n.dispatchEvent(new window.MouseEvent('click', { bubbles: true })) }); await settle() }
const panel = (el) => el.querySelector('.rc-place > [role=region][aria-label="Ruby Prep work"]')
const buttons = (el) => [...panel(el).querySelectorAll('button')]
const byLabel = (el, t) => el.querySelector(`[aria-label="${t}"]`)
const main = (el) => el.querySelector('[data-rc=switch-prep]')
const isOn = (el) => main(el).getAttribute('aria-checked') === 'true'
const seg = (el, k) => el.querySelector(`[data-rc="seg-prep-${k}"]`)
const mode = (el, k) => seg(el, k).querySelector('[aria-pressed=true]').dataset.value
const modeLocked = (el, k) => [...seg(el, k).querySelectorAll('button')].every((b) => b.disabled)
const choose = (el, k, v) => click(seg(el, k).querySelector(`[data-value="${v}"]`))
const save = (el) => el.querySelector('[data-rc=prep-save]')
const box = (el) => el.querySelector('[data-rc^="confirm-prep-"]')
const yes = (el) => { const b = box(el); return b ? b.querySelector('[data-rc=confirm-yes]') : null }
const no = (el) => { const b = box(el); return b ? b.querySelector('[data-rc=confirm-no]') : null }
const lines = (el) => [...box(el).querySelectorAll('[data-rc=confirm-lines] li')].map((li) => li.textContent)
const status = (el) => panel(el).querySelector('[data-rc=missions-status]')
const msgs = (el, tone) => [...panel(el).querySelectorAll(`[data-rc=prep-msg]${tone ? `[data-tone=${tone}]` : ''}`)]
const msgText = (m) => m.querySelector('[data-rc=msg-text]').textContent
const msgCode = (m) => { const c = m.querySelector('[data-rc=code] code'); return c ? c.textContent : null }
const posts = (ctx) => ctx.calls.filter((c) => c.method === 'POST')
const row = (el, id) => panel(el).querySelector(`[data-mission="${id}"]`)
// What a person can read: the page text with the closed "Technical details" / "How to read it" disclosures left out.
const visible = (el) => { const c = panel(el).cloneNode(true); for (const d of c.querySelectorAll('details')) d.remove(); return c.textContent }

test.beforeEach(() => { sdk.host.state.profile.set('ruby'); document.body.innerHTML = '' })

// ---------------- layout, wording, accessibility ----------------

test('layout: no header row; three cards with h2 titles (Prep work, Ready for you, Suggestions from Ruby); real switch and choices', async () => {
  const { ctx, el } = await open({ '/missions/state': mstate(BUSY) })
  const p = panel(el)
  assert.ok(p, 'the region is named Prep work')
  assert.equal(p.querySelector('.rc-head'), null); assert.equal(p.querySelector('h1'), null)
  assert.ok(!/Profile: ruby/.test(p.textContent))
  assert.deepEqual([...p.querySelectorAll('section.rc-card')].map((s) => [s.getAttribute('aria-label'), s.querySelector('h2').textContent]),
    [['Prep work', 'Prep work'], ['Ready for you', 'Ready for you'], ['Suggestions from Ruby', 'Suggestions from Ruby']])
  // the main switch: Ruby's own setting, a real button with role=switch
  assert.deepEqual([main(el).tagName, main(el).getAttribute('role'), main(el).getAttribute('aria-checked'), main(el).getAttribute('aria-label')],
    ['BUTTON', 'switch', 'true', 'Let Ruby prepare things ahead of a deadline'])
  assert.match(p.textContent, /A meeting or conference packet, a checklist, a comparison of options\. Ruby stops at the deadline\./)
  // what Ruby may prepare: one labelled group per thing, three real buttons, the pressed one is Ruby's setting
  const names = { local_brief: 'A short brief', local_drafts: 'Draft messages', deadline_check: 'A deadline checklist', public_research: 'Public research' }
  for (const k of mod.MISSION_CAPS) {
    assert.deepEqual([seg(el, k).getAttribute('role'), seg(el, k).getAttribute('aria-label')], ['group', names[k]])
    assert.deepEqual([...seg(el, k).querySelectorAll('button')].map((b) => [b.dataset.value, b.textContent]), [['off', 'Off'], ['ask', 'Ask me first'], ['auto', 'Automatic']])
    assert.equal(mode(el, k), ON[k])
  }
  // what Ruby will never do: all six points, in a closed disclosure inside the card
  const never = p.querySelector('section[aria-label="Prep work"] details[data-rc=mission-restrictions]')
  assert.equal(never.open, false)
  assert.equal(never.querySelector('summary').textContent, 'What Ruby will never do here')
  assert.equal(never.querySelectorAll('li').length, 6)
  assert.deepEqual(posts(ctx), [], 'looking writes nothing')
})

test('Ready for you: finished work first, a plain state on each row, Ruby\u2019s long codes out of sight', async () => {
  const { el } = await open({ '/missions/state': mstate(BUSY) })
  const p = panel(el)
  assert.deepEqual([...p.querySelectorAll('[data-mission]')].map((n) => n.dataset.state), ['complete', 'ready', 'waiting_approval'])
  assert.match(p.querySelector('[data-rc=missions-ready]').textContent, /^1 prepared packet is ready to read\. Open it in Ruby\u2019s local viewer on this computer/)
  assert.deepEqual([...p.querySelectorAll('[data-mission] [data-rc=pill]')].map((n) => n.textContent), ['Ready to read', 'Ready to prepare', 'Waiting for your approval in Ruby\u2019s local tool'])
  // the short label is on screen; the full code only as a title and inside the closed "How to read it" command
  const text = visible(el)
  for (const id of Object.values(ID)) assert.ok(!text.includes(id), `${id} is not in the readable text`)
  assert.ok(!text.includes('p-9d8c7b6a'), 'nor is the suggestion\u2019s code')
  assert.deepEqual([...row(el, ID.done).querySelectorAll('[data-rc=mission-short]')].map((n) => [n.textContent, n.getAttribute('title')]), [['#0a1b2c', `Ruby\u2019s code for it: ${ID.done}`]])
  const how = row(el, ID.done).querySelector('details[data-rc=mission-viewer]')
  assert.equal(how.open, false)
  assert.equal(how.querySelector('summary').textContent, 'How to read it')
  assert.ok(how.textContent.includes(`inspect ${ID.done}`))
  assert.equal(row(el, ID.ready).querySelector('[data-rc=mission-viewer]'), null)
  // "Was it useful?" offers Ruby's four feedback labels as four buttons
  assert.deepEqual([...row(el, ID.done).querySelectorAll('[data-feedback]')].map((b) => [b.dataset.feedback, b.textContent]), [['useful', 'Yes'], ['not_useful', 'No'], ['too_late', 'Too late'], ['incorrect', 'It was wrong']])
  assert.deepEqual([...row(el, ID.done).querySelectorAll('[data-feedback]')].map((b) => b.dataset.feedback), mod.MISSION_LABELS)
})

// ---------------- every write: intent -> confirm next to the control -> commit ----------------

test('settings: editing sends nothing; Save asks Ruby, the confirm in the card shows Ruby\u2019s words, and the commit carries exactly what was checked', async () => {
  let m = summary({ revision: 7 })
  const { ctx, el } = await open({ '/missions/state': () => mstate(m), '/missions/intent': (b) => intentFor(b),
    '/missions/commit': (b) => { m = summary({ revision: 8, enabled: b.payload.enabled, capabilities: b.payload.capabilities }); return { ok: true, op: 'configure' } } })
  const from = ctx.calls.length
  await click(main(el))
  await choose(el, 'local_brief', 'ask')
  await choose(el, 'deadline_check', 'auto')
  assert.equal(isOn(el), true); assert.equal(mode(el, 'local_brief'), 'ask'); assert.equal(mode(el, 'deadline_check'), 'auto')
  assert.equal(panel(el).querySelector('[data-rc=prep-unsaved]').textContent, 'Prep work changes not saved yet.')
  assert.deepEqual(ctx.calls.slice(from), [], 'a draft is local')
  await click(save(el))
  const payload = { revision: 7, enabled: true, capabilities: { ...OFF, local_brief: 'ask', deadline_check: 'auto' } }
  assert.deepEqual(ctx.calls.slice(from), [{ path: '/missions/intent', method: 'POST', body: { target_profile: 'ruby', op: 'configure', payload } }])
  assert.equal(box(el).dataset.rc, 'confirm-prep-configure')
  assert.equal(box(el).parentNode, panel(el).querySelector('section[aria-label="Prep work"]'), 'next to the control, inside its card')
  assert.deepEqual(lines(el), EFFECTS)
  assert.equal(document.activeElement, box(el))
  assert.deepEqual([yes(el).textContent, no(el).textContent], ['Yes, save them', 'Never mind'])
  await click(yes(el))
  assert.deepEqual(ctx.calls.slice(from), [
    { path: '/missions/intent', method: 'POST', body: { target_profile: 'ruby', op: 'configure', payload } },
    { path: '/missions/commit', method: 'POST', body: { target_profile: 'ruby', op: 'configure', payload, intent: 'i'.repeat(40) } },
    { path: '/missions/state', method: 'GET', body: undefined }])
  assert.deepEqual(msgs(el).map((x) => [x.dataset.tone, msgText(x)]), [['ok', 'Prep work settings saved.']])
  assert.ok(msgs(el)[0].closest('section[aria-label="Prep work"]'), 'the result is shown where it was asked')
  assert.equal(panel(el).querySelector('[data-rc=prep-unsaved]'), null)
})

const ACTIONS = [
  ['cancel', (el) => byLabel(el, 'Cancel Conference packet #7f3a9c'), 'cancel', { revision: 3, id: ID.ready }, 'Cancel Conference packet #7f3a9c?', 'Yes, cancel it', (el) => row(el, ID.ready), 'Conference packet #7f3a9c was cancelled.'],
  ['undo', (el) => byLabel(el, 'Undo Deadline checklist #0a1b2c'), 'undo', { revision: 3, id: ID.done }, 'Undo Deadline checklist #0a1b2c?', 'Yes, undo it', (el) => row(el, ID.done), 'Deadline checklist #0a1b2c was undone.'],
  ...[['useful', 'Useful'], ['not_useful', 'Not useful'], ['too_late', 'Too late'], ['incorrect', 'Incorrect']].map(([label, words]) =>
    [`feedback ${label}`, (el) => byLabel(el, `Feedback for Deadline checklist #0a1b2c: ${words}`), 'feedback', { revision: 3, id: ID.done, label }, `Feedback for Deadline checklist #0a1b2c: ${words}`, 'Send feedback', (el) => row(el, ID.done), 'Thanks. Ruby recorded your feedback for Deadline checklist #0a1b2c.']),
  ['accept a suggestion', (el) => byLabel(el, 'Accept suggestion 1: Prepare things like this one earlier'), 'decide', { revision: 3, id: 'p-9d8c7b6a', accept: true }, 'Accept: Prepare things like this one earlier?', 'Yes, accept it', (el) => panel(el).querySelector('[data-proposal="p-9d8c7b6a"]'), 'Suggestion accepted.'],
  ['reject a suggestion', (el) => byLabel(el, 'Reject suggestion 1: Prepare things like this one earlier'), 'decide', { revision: 3, id: 'p-9d8c7b6a', accept: false }, 'Reject: Prepare things like this one earlier?', 'Yes, reject it', (el) => panel(el).querySelector('[data-proposal="p-9d8c7b6a"]'), 'Suggestion rejected.'],
  ['forget what Ruby learned', (el) => el.querySelector('[data-rc=prep-reset]'), 'reset', { revision: 3 }, 'Forget what Ruby has learned from your answers?', 'Yes, forget it', (el) => panel(el).querySelector('section[aria-label="Suggestions from Ruby"]'), 'Ruby forgot what it had learned.']
]
for (const [name, control, op, payload, title, yesLabel, home, done] of ACTIONS) {
  test(`${name}: intent (exact body) -> confirm next to the control with Ruby\u2019s words -> commit (exact body), once`, async () => {
    const { ctx, el } = await open({ '/missions/state': mstate(BUSY), '/missions/intent': (b) => intentFor(b), '/missions/commit': { ok: true, op } })
    const from = ctx.calls.length
    const intent = { path: '/missions/intent', method: 'POST', body: { target_profile: 'ruby', op, payload } }
    assert.ok(control(el), 'the control exists')
    await click(control(el))
    assert.deepEqual(ctx.calls.slice(from), [intent], 'asking Ruby is not doing it')
    assert.equal(box(el).dataset.rc, `confirm-prep-${op}`)
    assert.ok(home(el).contains(box(el)), 'the confirm box is drawn where the control is')
    assert.equal(box(el).querySelector('.rc-confirm-title').textContent, title)
    assert.deepEqual(lines(el), EFFECTS)
    assert.equal(document.activeElement, box(el), 'focus moves to it')
    assert.deepEqual([yes(el).textContent, no(el).textContent], [yesLabel, 'Never mind'])
    for (const b of buttons(el).filter((x) => !box(el).contains(x))) assert.equal(b.disabled, true, `locked while it is open: ${b.textContent || b.getAttribute('aria-label')}`)
    await click(no(el))                                    // backing out sends nothing
    assert.equal(box(el), null)
    assert.deepEqual(ctx.calls.slice(from), [intent])
    await click(control(el))
    const ok = yes(el)
    await act(async () => { ok.dispatchEvent(new window.MouseEvent('click', { bubbles: true })); ok.dispatchEvent(new window.MouseEvent('click', { bubbles: true })) })
    await settle()
    assert.deepEqual(ctx.calls.slice(from), [intent, intent,
      { path: '/missions/commit', method: 'POST', body: { target_profile: 'ruby', op, payload, intent: 'i'.repeat(40) } },
      { path: '/missions/state', method: 'GET', body: undefined }])
    assert.deepEqual(msgs(el).map((x) => [x.dataset.tone, msgText(x)]), [['ok', done]])
    assert.ok(home(el).contains(msgs(el)[0]), 'and so is the result')
  })
}

// ---------------- repair rb 4: Prep work's own draft does not borrow the Save bar's words ----------------

test('review F2: with unsaved settings AND an unsaved prep work draft, no Prep work button or hint reads like the Save bar\u2019s', async () => {
  const PV = fx4('preview-v4')
  const { ctx, el } = await open({ '/missions/state': mstate(summary({ revision: 7 })),
    '/preview': (b) => ({ ok: true, intent: 'i'.repeat(32), expires_in_s: 120, digest: PV.digest, normalized: PV.normalized, effects: PV.effects, base_revision: b.base_revision }) })
  await nav.openPlace(el, 'schedule')
  const lvl = [...el.querySelectorAll('[data-rc=opts-levels] [role=radio]')].find((b) => b.getAttribute('aria-checked') !== 'true')
  await click(lvl)
  await nav.openPlace(el, 'helps', 'prep')
  await choose(el, 'local_brief', 'ask')
  const bar = el.querySelector('[data-rc=savebar]')
  assert.ok(bar, 'the Save bar is on screen with the settings draft')
  const barButtons = [...bar.querySelectorAll('button')].map((b) => b.textContent.trim())
  assert.ok(barButtons.includes('Undo changes'), 'the Save bar keeps its own Undo changes')
  const all = [...el.querySelectorAll('button')].map((b) => b.textContent.trim())
  for (const t of barButtons) assert.equal(all.filter((x) => x === t).length, barButtons.filter((x) => x === t).length, `"${t}" is said only by the Save bar`)
  assert.equal(all.filter((x) => x === 'Undo changes').length, 1, 'ONE "Undo changes" on the screen')
  const unsaved = [...el.querySelectorAll('p, span, strong, b, h2, h3')].filter((n) => /^Not saved yet\.?$/.test(n.textContent.trim()))
  assert.ok(unsaved.length >= 1 && unsaved.every((n) => bar.contains(n)), 'only the Save bar says "Not saved yet"')
  assert.equal(panel(el).querySelector('[data-rc=prep-unsaved]').textContent, 'Prep work changes not saved yet.')
  assert.deepEqual([save(el).textContent, panel(el).querySelector('[data-rc=prep-undo]').textContent], ['Save prep work settings\u2026', 'Discard prep work changes'])
  // Each still does its own job: discarding the prep draft leaves the settings draft and its bar alone, and sends nothing.
  const from = ctx.calls.length
  await click(panel(el).querySelector('[data-rc=prep-undo]'))
  assert.equal(mode(el, 'local_brief'), 'off')
  assert.equal(panel(el).querySelector('[data-rc=prep-unsaved]'), null)
  assert.ok(el.querySelector('[data-rc=savebar]'), 'the settings draft is still there')
  assert.deepEqual(ctx.calls.slice(from).filter((c) => c.method === 'POST'), [])
})

// ---------------- repair rb 8: two fast presses ask Ruby once ----------------

test('two presses in the same instant send one intent, for the settings save and for every action', async () => {
  const controls = [['save', async (el) => { await choose(el, 'local_brief', 'ask'); return save(el) }], ...ACTIONS.map(([name, control]) => [name, async (el) => control(el)])]
  for (const [name, find] of controls) {
    document.body.innerHTML = ''
    let n = 0   // a fresh intent per request, as Ruby mints
    const { ctx, el } = await open({ '/missions/state': mstate(BUSY), '/missions/intent': (b) => intentFor(b, { intent: String.fromCharCode(97 + n++).repeat(40) }), '/missions/commit': { ok: true } })
    const b = await find(el)
    const from = ctx.calls.length
    await act(async () => { b.dispatchEvent(new window.MouseEvent('click', { bubbles: true })); b.dispatchEvent(new window.MouseEvent('click', { bubbles: true })) })
    await settle(); await settle()
    assert.deepEqual(ctx.calls.slice(from).map((c) => c.path), ['/missions/intent'], `${name}: one intent for two presses`)
    assert.ok(box(el), 'and one confirm')
    await click(yes(el))
    assert.deepEqual(posts(ctx).slice(-2).map((c) => [c.path, c.body.intent]), [['/missions/intent', undefined], ['/missions/commit', 'a'.repeat(40)]], `${name}: the commit carries the one intent that was shown`)
  }
})

test('two different actions pressed in the same instant: the first asks Ruby, the second is ignored', async () => {
  const { ctx, el } = await open({ '/missions/state': mstate(BUSY), '/missions/intent': (b) => intentFor(b), '/missions/commit': { ok: true } })
  const from = ctx.calls.length
  const [a, b] = [byLabel(el, 'Cancel Conference packet #7f3a9c'), el.querySelector('[data-rc=prep-reset]')]
  await act(async () => { a.dispatchEvent(new window.MouseEvent('click', { bubbles: true })); b.dispatchEvent(new window.MouseEvent('click', { bubbles: true })) })
  await settle(); await settle()
  assert.deepEqual(ctx.calls.slice(from).map((c) => [c.path, c.body.op]), [['/missions/intent', 'cancel']])
  assert.equal(box(el).dataset.rc, 'confirm-prep-cancel')
})

// ---------------- refusals: nothing is committed ----------------

test('a refused, incomplete or expired answer to an action is never committed; the reason is plain and the code sits beside it', async () => {
  const cancel = (el) => byLabel(el, 'Cancel Conference packet #7f3a9c')
  // refused
  let { ctx, el } = await open({ '/missions/state': mstate(BUSY), '/missions/intent': httpErr(409, { ok: false, code: 'not_found' }), '/missions/commit': { ok: true } })
  await click(cancel(el))
  assert.equal(box(el), null)
  let bad = msgs(el, 'bad')
  assert.deepEqual(bad.map(msgText), ['That is no longer there (it may have changed somewhere else).'])
  assert.equal(msgCode(bad[0]), 'not_found')
  assert.equal(bad[0].querySelector('details[data-rc=code]').open, false)
  assert.ok(row(el, ID.ready).contains(bad[0]), 'shown in the row that asked')
  assert.deepEqual(posts(ctx).map((c) => c.path), ['/missions/intent'])
  // incomplete (several shapes)
  for (const over of [{ effects: [] }, { effects: [7] }, { intent: '' }, { expires_in_s: 0 }, { ok: 'yes' }]) {
    document.body.innerHTML = '';
    ({ ctx, el } = await open({ '/missions/state': mstate(BUSY), '/missions/intent': (b) => intentFor(b, over), '/missions/commit': { ok: true } }))
    await click(cancel(el))
    assert.equal(box(el), null, JSON.stringify(over))
    assert.match(msgText(msgs(el, 'bad')[0]), /did not give a complete answer, so this cannot be confirmed\. Nothing was changed\./)
    assert.deepEqual(posts(ctx).map((c) => c.path), ['/missions/intent'])
  }
  // expired
  document.body.innerHTML = '';
  ({ ctx, el } = await open({ '/missions/state': mstate(BUSY), '/missions/intent': (b) => intentFor(b, { expires_in_s: 0.02 }), '/missions/commit': { ok: true } }))
  await click(cancel(el))
  await act(async () => { await new Promise((r) => setTimeout(r, 120)) }); await settle()
  assert.equal(yes(el).disabled, true)
  assert.ok(box(el).querySelector('[data-rc=expired][role=alert]'))
  await click(yes(el))
  assert.deepEqual(posts(ctx).map((c) => c.path), ['/missions/intent'])
  await click(no(el))
  assert.equal(cancel(el).disabled, false, 'it can be asked again')
})

test('Ruby refuses at commit: one request, the reason with its code, no retry', async () => {
  const { ctx, el } = await open({ '/missions/state': mstate(BUSY), '/missions/intent': (b) => intentFor(b), '/missions/commit': httpErr(409, { ok: false, code: 'invalidate_failed' }) })
  await click(byLabel(el, 'Undo Deadline checklist #0a1b2c'))
  await click(yes(el))
  assert.deepEqual(posts(ctx).map((c) => c.path), ['/missions/intent', '/missions/commit'])
  assert.equal(box(el), null)
  assert.equal(msgText(msgs(el, 'bad')[0]), mod.missionErrPlain('invalidate_failed'))
  assert.equal(msgCode(msgs(el, 'bad')[0]), 'invalidate_failed')
  assert.equal(ctx.calls.at(-1).path, '/missions/commit')
})

// ---------------- held / stopped / stale / not set up / read-only ----------------

test('held (Ruby paused) with prep work on: choices are locked and pressing them changes nothing; off is the only way; a piece of work can still be cancelled', async () => {
  const { ctx, el } = await open({ '/missions/state': mstate({ ...BUSY, revision: 4, hold: true, held: true, gate: 'held' }), '/missions/intent': (b) => intentFor(b) })
  assert.equal(status(el).getAttribute('data-tone'), 'warn')
  assert.match(status(el).textContent, /^Ruby is paused, so no prep work is done\./)
  for (const k of mod.MISSION_CAPS) { assert.equal(modeLocked(el, k), true, k); await choose(el, k, 'off'); assert.equal(mode(el, k), ON[k], `${k} unchanged`) }
  assert.equal(save(el).disabled, true)
  await click(save(el))
  assert.deepEqual(posts(ctx), [])
  await click(main(el))                                     // off is allowed
  assert.equal(isOn(el), false)
  assert.equal(save(el).disabled, false)
  await click(save(el))
  assert.deepEqual(posts(ctx).map((c) => c.body), [{ target_profile: 'ruby', op: 'configure', payload: { revision: 4, enabled: false, capabilities: { ...ON } } }])
  await click(no(el))
  assert.equal(main(el).disabled, true, 'never back on while Ruby is paused')
  await click(main(el))
  assert.equal(isOn(el), false)
  assert.equal(byLabel(el, 'Cancel Conference packet #7f3a9c').disabled, false)
})

test('stopped (your Stop pauses prep work that is on): no choice and no save with it on; pressing sends nothing', async () => {
  for (const extra of [{ gate: 'stopped', hold: false, held: false, stop: true }, { hold: false, stop: true }]) {   // Ruby says so / older summary without a gate
    document.body.innerHTML = ''
    const { ctx, el } = await open({ '/missions/state': mstate({ ...BUSY, revision: 5, ...extra }), '/missions/intent': (b) => intentFor(b) })
    assert.equal(status(el).getAttribute('data-tone'), 'warn')
    assert.match(panel(el).querySelector('[data-rc=missions-stop-chip]').textContent, /^Paused by your Stop$/)
    assert.equal(isOn(el), true)
    for (const k of mod.MISSION_CAPS) { assert.equal(modeLocked(el, k), true, k); await choose(el, k, 'off'); assert.equal(mode(el, k), ON[k]) }
    assert.equal(save(el).disabled, true)
    await click(save(el))
    assert.deepEqual(posts(ctx), [], 'a save with prep work on is never sent')
    await click(main(el))                                   // the only way: off (its own check), then on (another one)
    assert.equal(save(el).disabled, false)
    await click(save(el))
    assert.deepEqual(posts(ctx).map((c) => c.body.payload), [{ revision: 5, enabled: false, capabilities: { ...ON } }])
  }
})

test('stale (Ruby could not be reached): the last view stays, every control is disabled, an open confirm is withdrawn, nothing is sent', async () => {
  let fail = false
  const { ctx, el } = await open({ '/missions/state': () => (fail ? httpErr(503, { ok: false, code: 'mission_unavailable' }) : mstate(BUSY)), '/missions/intent': (b) => intentFor(b), '/missions/commit': { ok: true } })
  await click(byLabel(el, 'Cancel Conference packet #7f3a9c'))
  assert.ok(yes(el))
  fail = true
  await act(async () => { await ctx.poll() }); await settle()
  const stale = panel(el).querySelector('[data-rc=stale][role=alert]')
  assert.match(stale.querySelector('span').textContent, /^Ruby Controls could not refresh prep work from Ruby\. What you see may be out of date; changes are paused until Ruby answers again\.$/)
  assert.equal(stale.querySelector('[data-rc=code] code').textContent, 'mission_unavailable')
  assert.equal(box(el), null, 'the open confirm is gone')
  assert.match(msgText(msgs(el, 'warn')[0]), /closed because Ruby could not be reached\. Nothing was changed\./)
  assert.ok(row(el, ID.done), 'last good view kept')
  assert.ok(buttons(el).length > 10)
  for (const b of buttons(el)) { assert.equal(b.disabled, true, b.textContent || b.getAttribute('aria-label')); await click(b) }
  assert.deepEqual(posts(ctx).map((c) => c.path), ['/missions/intent'], 'only the request made before contact was lost')
})

test('not set up (revision 0): everything is disabled, the setup command is under "Show the command", nothing is sent', async () => {
  const { ctx, el } = await open({ '/missions/state': mstate(summary({ revision: 0 })) })
  assert.match(status(el).textContent, /^Prep work is not set up\./)
  const note = panel(el).querySelector('[data-rc=missions-setup-note]')
  assert.equal(note.querySelector('details').open, false)
  assert.equal(note.querySelector('summary').textContent, 'Show the command')
  assert.equal(note.querySelector('code').textContent, 'ruby_mission_setup.py')
  assert.ok(!visible(el).includes('ruby_mission_setup.py'), 'no command in the readable text')
  for (const b of buttons(el)) { assert.equal(b.disabled, true, b.textContent || b.getAttribute('aria-label')); await click(b) }
  assert.deepEqual(posts(ctx), [])
})

test('read-only (unavailable or unreadable): no control at all; the reason is plain, its code under Technical details', async () => {
  for (const [m, rc, code] of [[{ ok: false, code: 'missions_unpinned' }, 'missions-unavailable', 'missions_unpinned'], [{ ok: false }, 'missions-unavailable', 'error'],
    [{ ...summary(), capabilities: { ...OFF, local_brief: 'always' } }, 'missions-unreadable', null], [{ ...summary(), missions: 'none' }, 'missions-unreadable', null]]) {
    document.body.innerHTML = ''
    const { ctx, el } = await open({ '/missions/state': mstate(m) })
    const card = panel(el).querySelector(`section.rc-card[data-rc=${rc}]`)
    assert.ok(card, rc)
    assert.deepEqual(buttons(el), [])
    assert.equal(panel(el).querySelector('[role=switch]'), null)
    if (code) {
      assert.equal(card.querySelector(':scope > p').textContent, mod.missionErrPlain(m.code))
      assert.equal(card.querySelector('[data-rc=code] code').textContent, code)
      assert.ok(!visible(el).includes(code), 'the code is not in the readable text')
    }
    assert.equal(card.querySelector('details[data-rc=mission-restrictions]').querySelectorAll('li').length, 6, 'what Ruby never does is still said')
    assert.deepEqual(posts(ctx), [])
  }
})

test('a closing code from Ruby and an error code never appear in a sentence, only under Technical details', async () => {
  const { el } = await open({ '/missions/state': mstate({ ...BUSY, gate: 'firewall_refused' }), '/missions/intent': httpErr(409, { ok: false, code: 'missions_stopped' }) })
  assert.equal(status(el).querySelector('[data-rc=code] code').textContent, 'firewall_refused')
  await click(byLabel(el, 'Cancel Conference packet #7f3a9c'))
  assert.equal(msgCode(msgs(el, 'bad')[0]), 'missions_stopped')
  const text = visible(el)
  for (const code of ['firewall_refused', 'missions_stopped']) assert.ok(!text.includes(code), code)
  assert.match(text, /Prep work is on, but Ruby says it cannot run right now\./)
  assert.match(text, /Your Stop pauses prep work, and saving with prep work on cannot start it again\./)
})
