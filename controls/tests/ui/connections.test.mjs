// Ruby Controls · Beta 7 wave 2, lane c: Setup › Connections. One row per thing Ruby can use (to-do list, model,
// private messages, the suggestion alert), a Change button that opens the picker INSIDE the row, and Ruby's own review
// right under the control that asked for it. Almanac and Practice watches are cards in the same style.
// This suite pins the exact requests (path, method, body, order) of every write this area can send, and that a refusal,
// an expired review and the stale / held / read-only states send nothing. The backend is a scripted ctx.rest double in
// the shapes dashboard/plugin_api.py answers (see providers.test.mjs / notices.test.mjs). jsdom with the host Desktop's
// own React, plugin.js unmodified. Invented data only.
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

const DISCLOSURE = "Choosing 'hosted' sends the prompts Ruby builds from your selected tasks, calendar and messages through Hermes to provider openrouter at Hermes' built-in endpoint for provider openrouter. Ruby treats it as remote: it cannot verify where that endpoint processes requests, even on this computer. Requests may be billed to the provider account Hermes already uses; budgets are set with the model route. Nothing is sent before this confirmation, a different provider or endpoint needs a new one, and disconnecting stops it."
const ROUTE = 'Requests go to provider openrouter at Hermes\u2019 built-in endpoint for provider openrouter. Ruby treats this route as remote, even when the endpoint is on this computer, because it cannot verify where requests are processed. Work and local-only items are never sent to it.'
const CODE = '65cb8fa2a47b'
const CODE2 = '0f1e2d3c4b5a'
const modelOpts = (code = CODE) => [
  { key: 'hosted', features: ['chat'], location: 'cloud', disclosure: DISCLOSURE, confirm_code: code, provider: 'openrouter', endpoint: 'hermes:openrouter' },
  { key: 'on-device', features: ['chat'], location: 'local', provider: 'custom', endpoint: 'http://127.0.0.1:8181/v1' }]
const OPT = {
  tasks: [{ key: 'boardly', features: ['edit', 'read'], location: '' }, { key: 'listy', features: ['read'], location: '' }],
  model: modelOpts(),
  messages: [{ key: 'private-dm', features: ['feedback', 'notify'], location: '' }]
}
const row = (over = {}) => ({ selected: null, state: 'off', changed: [], options: [], ...over })
let fpn = 0
const view = (over = {}) => ({ ok: true, host: 'supplied', roles: { tasks: row(), model: row(), messages: row() },
  legacy: { tasks: [], model: null }, model_permission: null, fingerprint: (fpn++).toString(16).padStart(64, '0'), ...over })
const connected = (roles = {}, over = {}) => view({ roles: { tasks: row({ options: OPT.tasks }), model: row({ options: OPT.model }),
  messages: row({ options: OPT.messages }), ...roles }, ...over })
const chosen = (key = 'boardly') => row({ selected: key, state: 'selected', options: OPT.tasks })
const pstate = (p) => ({ ok: true, plugin: 'ruby-controls', version: '0.6.0', scope: SCOPE, providers: p })
const httpErr = (status, body) => new Error(`${status}: ${JSON.stringify(body)}`)
// Every preview answers a fresh single-use nonce, like the backend.
const nonces = () => { let n = 0; return (body, effects = ['Ruby does the thing.'], over = {}) => ({ ok: true, intent: `nonce-${++n}-${'p'.repeat(32)}`,
  expires_in_s: 120, op: body.op, payload: body.payload, effects, target_profile: 'ruby', ...over }) }
const nonce = (n) => `nonce-${n}-${'p'.repeat(32)}`

const hex = (c) => c.repeat(64)
const CODE_T = hex('a')
const CODE_D = hex('b')
const REV1 = hex('1')
const REV2 = hex('2')
const NOPTS = [{ platform: 'telegram', code: CODE_T }, { platform: 'discord', code: CODE_D }]
const nstatus = (over = {}) => ({ state: 'off', selected: '', options: NOPTS, revision: REV1, ...over })
const NOTICE = 'Ruby has a suggestion. Open Ruby to review it.'
// The eight sentences about the alert, word for word (they say where the alert goes and who can see it). Repair wave:
// the first names the row by its title instead of "a private messaging channel"; the third points to the disclosure
// that holds the command instead of naming rubyctl.py. What they say about where anything goes is unchanged.
const NOTICE_ABOUT = [
  'Optional, and separate from \u201cWhere Ruby texts you\u201d. Ruby changes nothing until you choose a platform here.',
  `Instead of Ruby\u2019s usual messages, Hermes sends one fixed, generic alert to the home channel this profile has set for the platform you choose: \u201c${NOTICE}\u201d Nothing else is ever in it.`,
  'Only for personal, non-work suggestions. You read the suggestion itself on this computer (see \u201cHow to read a suggestion\u201d below); it is never sent.',
  'The alert is one-way: Ruby reads no replies, and nothing there approves, answers or does anything.',
  'It goes to the platform\u2019s Hermes home channel, which may be a group: anyone who can see that channel sees the alert.',
  'Earlier delivery settings (from before this screen) stay where they are; this page does not read or change them. While notices are chosen, Ruby uses neither them nor any other messaging path.',
  'Ruby never picks a platform for you and never switches to another one. If your choice stops being available, Ruby sends nothing.',
  'Turning notices off holds Ruby\u2019s messages: nothing is sent anywhere until you choose a platform here again or press \u201cSend normal messages again\u201d.'
]
const ALMANAC_DETAIL = {
  calendar: 'Ruby reads event titles, times and locations from Apple Calendar, plus calendar and account labels.',
  reminders: 'Ruby reads open reminder titles, lists and due dates from Apple Reminders. It discards any note previews returned by Almanac.',
  travel: 'Almanac uses Apple Maps to estimate travel times from home or a previous event to event locations. Route locations may be sent to Apple Maps, including events Ruby later filters out.'
}
const sourceState = (enabled = false, block = null) => ({ enabled, block })
const almanac = (sources = {}, availability = 'detected') => ({ availability, sources: {
  calendar: sourceState(), reminders: sourceState(), travel: sourceState(false, 'needs_calendar'), ...sources } })

function makeCtx(script = {}) {
  const calls = []
  const ctx = {
    source: 'plugin:ruby-controls', calls, register: () => () => {}, registerMany: () => () => {}, onDispose: () => {},
    setInterval: (f) => { ctx.poll = f; return () => {} },
    // unref: a review left open by a failed assertion must not keep the run alive for its two minutes.
    setTimeout: (f, ms) => { const t = setTimeout(f, ms); if (typeof t.unref === 'function') t.unref(); return () => clearTimeout(t) },
    rest: async (path, opts = {}) => {
      calls.push({ path, method: opts.method || 'GET', body: opts.body })
      const h = script[path]
      const r = typeof h === 'function' ? await h(opts.body, opts.method || 'GET', calls) : h
      if (r instanceof Error) throw r
      if (r === undefined) throw new Error('404: {"detail":"Not Found"}')
      return JSON.parse(JSON.stringify(r))
    }
  }
  return ctx
}
const settle = async () => { await act(async () => { await new Promise((r) => setTimeout(r, 0)) }) }
const wait = async (ms) => { await act(async () => { await new Promise((r) => setTimeout(r, ms)) }) }
async function click(n) { await act(async () => { n.dispatchEvent(new window.MouseEvent('click', { bubbles: true })) }); await settle() }
async function openSetup(script) {
  const ctx = makeCtx({ '/state': state4, '/v5/state': v5off, ...script })
  const el = document.createElement('div')
  document.body.appendChild(el)
  await act(async () => { createRoot(el).render(React.createElement(mod.ControlsRoot, { ctx })) })
  await settle(); await settle()
  await nav.openPlace(el, 'setup')
  await settle()
  return { ctx, el }
}
const poll = async (ctx) => { await act(async () => { await ctx.poll() }); await settle(); await settle() }
// Every write, whatever the path: a sequence pinned with this proves nothing else was sent.
const posts = (calls) => calls.filter((c) => c.method !== 'GET')
const post = (path, body) => ({ path, method: 'POST', body })
const region = (el) => el.querySelector('[role=region][aria-label="Ruby Connections"]')
const connections = (el) => el.querySelector('section[data-rc="connections"]')
const item = (el, role) => el.querySelector(`[data-rc="provider-${role}"]`)
const inRow = (el, role, rc) => item(el, role).querySelector(`[data-rc="${rc}"]`)
const change = (el, role) => inRow(el, role, 'provider-change')
const radio = (el, role, key) => item(el, role).querySelector(`input[type=radio][value="${key}"]`)
const reviewBox = (el, op) => el.querySelector(`[data-rc="confirm-provider-${op}"]`)
const anyReview = (el) => region(el).querySelector('[data-rc^="confirm-"]:not([data-rc="confirm-yes"]):not([data-rc="confirm-no"])')
const yes = (box) => box.querySelector('[data-rc="confirm-yes"]')
const no = (box) => box.querySelector('[data-rc="confirm-no"]')
const lines = (box) => [...box.querySelectorAll('[data-rc="effects"] li')].map((li) => li.textContent)
const source = (el, s) => el.querySelector(`[data-rc="almanac-${s}"]`)
// Repair wave: a source's control is a button that opens the review ("Turn on…" / "Turn off…"); its pill says On / Off.
const sourceSwitch = (el, s) => source(el, s).querySelector('[data-rc="almanac-turn"]')
const sourceOn = (el, s) => source(el, s).querySelector('[data-rc="almanac-state"]').textContent === 'On'
const notice = (el) => el.querySelector('[data-rc="notices"]')
const nq = (el, rc) => notice(el).querySelector(`[data-rc="${rc}"]`)
const nradio = (el, p) => notice(el).querySelector(`input[type=radio][value="${p}"]`)
const practice = (el) => el.querySelector('[data-rc="practice"]')

test.beforeEach(() => { sdk.host.state.profile.set('ruby'); document.body.innerHTML = '' })

test('layout: one Connections card, no page header, one row per role and the alert, a Change button each, nothing sent', async () => {
  const { ctx, el } = await openSetup({ '/providers/state': pstate(connected({ tasks: chosen() })), '/notices': nstatus() })
  const r = region(el)
  assert.ok(r, 'the region is named Connections')
  assert.equal(r.querySelector('.rc-head'), null, 'the per-panel header row is gone')
  assert.equal(r.querySelector('h1'), null)
  assert.doesNotMatch(r.textContent, /Profile: /)
  const card = connections(el)
  assert.equal(card.className.includes('rc-card'), true)
  assert.equal(card.getAttribute('aria-label'), 'Connections')
  assert.equal(card.querySelector('h2').textContent, 'Connections')
  assert.match(card.textContent, /Ruby uses whatever you have connected in Hermes\. Pick one for each, or leave any of them empty\./)
  const rows = [...card.querySelectorAll('[data-rc="provider-tasks"], [data-rc="provider-model"], [data-rc="provider-messages"], [data-rc="notices"]')]
  assert.deepEqual(rows.map((x) => x.dataset.rc), ['provider-tasks', 'provider-model', 'provider-messages', 'notices'])
  assert.deepEqual(rows.map((x) => x.getAttribute('role')), ['group', 'group', 'group', 'group'])
  assert.deepEqual(rows.map((x) => x.getAttribute('aria-label')), ['To-do list', 'Ruby\u2019s thinking', 'Where Ruby texts you', 'Alert when a suggestion is waiting'])
  assert.deepEqual(rows.map((x) => x.querySelector('strong').textContent), ['To-do list', 'Ruby\u2019s thinking', 'Where Ruby texts you', 'Alert when a suggestion is waiting'])
  for (const role of ['tasks', 'model', 'messages']) {
    const b = change(el, role)
    assert.equal(b.tagName, 'BUTTON')
    assert.equal(b.textContent, 'Change')
    assert.equal(b.getAttribute('aria-expanded'), 'false')
    assert.match(b.getAttribute('aria-label'), /^Change: /)
    assert.equal(inRow(el, role, 'provider-picker'), null, 'the picker is closed until Change is pressed')
  }
  assert.equal(inRow(el, 'tasks', 'provider-explain').textContent, 'Ruby may use it to edit tasks, read tasks.', 'a plain state line')
  assert.equal(inRow(el, 'model', 'provider-explain'), null, 'the pill says \u201cNot chosen\u201d; no second line')
  assert.equal(inRow(el, 'tasks', 'provider-state').textContent, 'Boardly', 'the row names the current choice')
  assert.equal(inRow(el, 'model', 'provider-state').textContent, 'Not chosen')
  assert.equal(inRow(el, 'tasks', 'provider-current').textContent, 'boardly \u00b7 may edit tasks, read tasks')
  assert.equal(inRow(el, 'tasks', 'provider-current').closest('details').open, false, 'the key is under the row\u2019s closed Technical details')
  assert.equal(nq(el, 'notices-change').getAttribute('aria-expanded'), 'false')
  assert.equal(card.querySelectorAll('input').length, 0, 'no option is on screen, so none can be a default')
  assert.equal(anyReview(el), null, 'no confirm box anywhere, and none at the top of the page')
  assert.deepEqual(posts(ctx.calls), [])
})

test('the picker opens inside its row, one at a time; Done closes it and forgets what was picked and ticked', async () => {
  const { ctx, el } = await openSetup({ '/providers/state': pstate(connected()) })
  await click(change(el, 'model'))
  const pk = inRow(el, 'model', 'provider-picker')
  assert.ok(pk && item(el, 'model').contains(pk))
  assert.equal(pk.getAttribute('role'), 'group')
  assert.equal(change(el, 'model').textContent, 'Done')
  assert.equal(change(el, 'model').getAttribute('aria-expanded'), 'true')
  assert.match(pk.textContent, /Already connected in Hermes \(2\)/)
  assert.match(pk.textContent, /Not listed\? Connect it in Hermes first, then it appears here\./)
  for (const i of pk.querySelectorAll('input[type=radio]')) {
    assert.equal(i.checked, false, 'nothing is pre-picked')
    assert.ok(i.closest('label'), 'every option has a label')
  }
  await click(radio(el, 'model', 'hosted'))
  await click(inRow(el, 'model', 'cloud-ack'))
  assert.equal(inRow(el, 'model', 'provider-review').disabled, false)
  await click(change(el, 'tasks'))
  assert.equal(inRow(el, 'model', 'provider-picker'), null, 'opening another row closes this one')
  assert.ok(inRow(el, 'tasks', 'provider-picker'))
  await click(change(el, 'model'))
  assert.equal(radio(el, 'model', 'hosted').checked, false, 'the earlier pick is forgotten')
  assert.equal(inRow(el, 'model', 'cloud-disclosure'), null)
  await click(radio(el, 'model', 'hosted'))
  assert.equal(inRow(el, 'model', 'cloud-ack').checked, false, 'and so is the tick: nothing is pre-confirmed')
  assert.equal(inRow(el, 'model', 'provider-review').disabled, true)
  await click(change(el, 'model'))
  assert.equal(inRow(el, 'model', 'provider-picker'), null)
  assert.equal(change(el, 'model').textContent, 'Change')
  assert.deepEqual(posts(ctx.calls), [], 'opening, picking, ticking and closing send nothing')
})

test('choose: one preview, Ruby\u2019s words in a confirm inside the row, one commit \u2014 exact requests', async () => {
  let committed = false
  const intent = nonces()
  const effects = ['Use \u2018boardly\u2019 as your task manager.', 'It may edit tasks, read tasks, and nothing else.']
  const { ctx, el } = await openSetup({
    '/providers/state': () => pstate(committed ? connected({ tasks: chosen() }) : connected()),
    '/providers/intent': (b) => intent(b, effects),
    '/providers/commit': () => { committed = true; return { ok: true, op: 'select', role: 'tasks', key: 'boardly', result: 'selected' } } })
  await click(change(el, 'tasks'))
  assert.equal(inRow(el, 'tasks', 'provider-review').disabled, true, 'nothing picked yet')
  await click(radio(el, 'tasks', 'boardly'))
  assert.equal(inRow(el, 'tasks', 'provider-review').textContent, 'Review choice')
  assert.deepEqual(posts(ctx.calls), [], 'picking is not a write')
  await click(inRow(el, 'tasks', 'provider-review'))
  const body = { target_profile: 'ruby', op: 'select', payload: { role: 'tasks', key: 'boardly' } }
  assert.deepEqual(posts(ctx.calls), [post('/providers/intent', body)])
  const box = reviewBox(el, 'select')
  assert.ok(item(el, 'tasks').contains(box), 'the confirm sits in the row that asked for it')
  assert.equal(document.activeElement, box, 'focus moves to the opened confirm')
  assert.equal(box.getAttribute('role'), 'group')
  assert.equal(box.getAttribute('aria-label'), 'Review before Ruby changes anything')
  assert.match(box.textContent, /To-do list: use Boardly/)
  assert.deepEqual(lines(box), effects, 'Ruby\u2019s own preview words')
  assert.match(box.textContent, /Nothing changes unless you confirm\. This review is valid for 2 min\./)
  assert.equal(radio(el, 'tasks', 'listy').disabled, true, 'the picker waits while a review is open')
  await click(change(el, 'model'))
  assert.equal(inRow(el, 'model', 'provider-review').disabled, true, 'so does every other row')
  assert.ok(reviewBox(el, 'select'), 'the review stays with its row')
  await click(yes(reviewBox(el, 'select')))
  assert.deepEqual(posts(ctx.calls), [post('/providers/intent', body), post('/providers/commit', { ...body, intent: nonce(1) })])
  assert.equal(anyReview(el), null)
  assert.equal(item(el, 'tasks').dataset.state, 'selected')
  assert.equal(inRow(el, 'tasks', 'provider-state').textContent, 'Boardly')
  assert.match(item(el, 'tasks').querySelector('[role=status]').textContent, /^Done by Ruby \u2014 To-do list is now Boardly\.$/)
  assert.equal(el.querySelector('[data-rc="provider-picker"]'), null, 'pickers close after the change')
  await poll(ctx)
  assert.equal(posts(ctx.calls).length, 2, 'nothing is re-sent later')
})

test('change: replacing a choice is named a change, and sends exactly preview then commit for the new key', async () => {
  let key = 'boardly'
  const intent = nonces()
  const { ctx, el } = await openSetup({
    '/providers/state': () => pstate(connected({ tasks: chosen(key) })),
    '/providers/intent': (b) => intent(b, ['Use \u2018listy\u2019 as your task manager.']),
    '/providers/commit': (b) => { key = b.payload.key; return { ok: true, op: 'select', role: 'tasks', key, result: 'selected' } } })
  await click(change(el, 'tasks'))
  assert.match(radio(el, 'tasks', 'boardly').closest('label').textContent, /\(your choice\)/)
  assert.equal(radio(el, 'tasks', 'boardly').checked, false)
  await click(radio(el, 'tasks', 'boardly'))
  assert.equal(inRow(el, 'tasks', 'provider-review').disabled, true, 'choosing what is already chosen is not offered')
  await click(radio(el, 'tasks', 'listy'))
  assert.equal(inRow(el, 'tasks', 'provider-review').textContent, 'Review change')
  await click(inRow(el, 'tasks', 'provider-review'))
  const body = { target_profile: 'ruby', op: 'select', payload: { role: 'tasks', key: 'listy' } }
  const box = reviewBox(el, 'select')
  assert.ok(item(el, 'tasks').contains(box))
  assert.match(box.textContent, /To-do list: change to Listy/)
  await click(yes(box))
  assert.deepEqual(posts(ctx.calls), [post('/providers/intent', body), post('/providers/commit', { ...body, intent: nonce(1) })])
  assert.equal(inRow(el, 'tasks', 'provider-state').textContent, 'Listy')
  assert.match(item(el, 'tasks').textContent, /Done by Ruby \u2014 To-do list is now Listy\./)
})

test('disconnect: Cancel sends nothing more; confirming sends exactly one commit with the role', async () => {
  let gone = false
  const intent = nonces()
  const { ctx, el } = await openSetup({
    '/providers/state': () => pstate(connected(gone ? {} : { tasks: chosen() })),
    '/providers/intent': (b) => intent(b, ['Remove your task manager choice \u2018boardly\u2019. Ruby does not pick another one in its place.']),
    '/providers/commit': () => { gone = true; return { ok: true, op: 'disconnect', role: 'tasks', result: 'disconnected', removed: ['tasks'], model_permission: 'none' } } })
  await click(change(el, 'tasks'))
  const body = { target_profile: 'ruby', op: 'disconnect', payload: { role: 'tasks' } }
  await click(inRow(el, 'tasks', 'provider-disconnect'))
  let box = reviewBox(el, 'disconnect')
  assert.ok(item(el, 'tasks').contains(box))
  assert.match(box.textContent, /To-do list: disconnect Boardly/)
  assert.deepEqual(lines(box), ['Remove your task manager choice \u2018boardly\u2019. Ruby does not pick another one in its place.'])
  await click(no(box))
  assert.equal(anyReview(el), null)
  assert.deepEqual(posts(ctx.calls), [post('/providers/intent', body)], 'a cancelled review is never committed')
  await click(inRow(el, 'tasks', 'provider-disconnect'))
  box = reviewBox(el, 'disconnect')
  const ok = yes(box)
  await act(async () => {   // a double press inside one turn, before the busy state renders
    ok.dispatchEvent(new window.MouseEvent('click', { bubbles: true }))
    ok.dispatchEvent(new window.MouseEvent('click', { bubbles: true }))
  })
  await settle()
  assert.deepEqual(posts(ctx.calls), [post('/providers/intent', body), post('/providers/intent', body),
    post('/providers/commit', { ...body, intent: nonce(2) })], 'the second review\u2019s nonce, once')
  assert.equal(item(el, 'tasks').dataset.state, 'off')
  assert.equal(inRow(el, 'tasks', 'provider-state').textContent, 'Not chosen')
  assert.match(item(el, 'tasks').textContent, /Done by Ruby \u2014 To-do list disconnected\./)
})

test('confirmation code: the disclosure is shown word for word, must be ticked, and its code goes with preview and commit', async () => {
  let code = CODE
  let committed = false
  const intent = nonces()
  const { ctx, el } = await openSetup({
    '/providers/state': () => pstate(connected({ model: committed ? row({ selected: 'hosted', state: 'selected', options: modelOpts(code) }) : row({ options: modelOpts(code) }) })),
    '/providers/intent': (b) => intent(b, [DISCLOSURE, `You confirmed this disclosure (code ${b.payload.confirm_cloud}).`]),
    '/providers/commit': () => { committed = true; return { ok: true, op: 'select', role: 'model', key: 'hosted', result: 'selected' } } })
  await click(change(el, 'model'))
  await click(radio(el, 'model', 'on-device'))
  assert.equal(inRow(el, 'model', 'cloud-disclosure'), null, 'a local route has no cloud disclosure')
  await click(radio(el, 'model', 'hosted'))
  const box = () => inRow(el, 'model', 'cloud-disclosure')
  assert.equal(box().getAttribute('role'), 'group')
  assert.equal(box().getAttribute('aria-label'), 'Cloud disclosure for Hosted')
  assert.deepEqual([...box().querySelectorAll('p')].map((x) => x.textContent), [ROUTE, DISCLOSURE], 'both sentences, unchanged, in the open')
  assert.equal(box().closest('details'), null, 'never folded away')
  const tick = () => inRow(el, 'model', 'cloud-ack')
  assert.equal(tick().type, 'checkbox')
  assert.equal(tick().closest('label').textContent, `I have read this. Confirmation code ${CODE}.`)
  assert.equal(tick().checked, false, 'not ticked for the user')
  assert.equal(inRow(el, 'model', 'provider-review').disabled, true, 'not before the disclosure is ticked')
  await click(inRow(el, 'model', 'provider-review'))
  assert.deepEqual(posts(ctx.calls), [], 'pressing the disabled button sends nothing')
  await click(tick())
  assert.equal(inRow(el, 'model', 'provider-review').disabled, false)
  // Hermes now reports another disclosure code for the same option: the earlier tick does not carry over.
  code = CODE2
  await poll(ctx)
  assert.equal(tick().checked, false, 'a tick is for one code only')
  assert.equal(tick().closest('label').textContent, `I have read this. Confirmation code ${CODE2}.`)
  assert.equal(inRow(el, 'model', 'provider-review').disabled, true)
  await click(tick())
  await click(inRow(el, 'model', 'provider-review'))
  const body = { target_profile: 'ruby', op: 'select', payload: { role: 'model', key: 'hosted', confirm_cloud: CODE2 } }
  assert.deepEqual(posts(ctx.calls), [post('/providers/intent', body)])
  const rv = reviewBox(el, 'select')
  assert.ok(item(el, 'model').contains(rv))
  assert.deepEqual(lines(rv), [DISCLOSURE, `You confirmed this disclosure (code ${CODE2}).`])
  await click(yes(rv))
  assert.deepEqual(posts(ctx.calls), [post('/providers/intent', body), post('/providers/commit', { ...body, intent: nonce(1) })])
  assert.equal(inRow(el, 'model', 'provider-state').textContent, 'Chosen', 'chosen, and not shown as in use without its permission')
  assert.equal(inRow(el, 'model', 'provider-state').dataset.tone, 'warn')
})

test('a refused or incomplete preview shows the reason in the row and never sends a commit', async () => {
  const cases = [
    [httpErr(409, { ok: false, code: 'unavailable' }), /^Not reviewed: That option is not connected in Hermes right now\. Nothing was changed\.$/],
    [httpErr(409, { ok: false, code: 'confirm_cloud_mismatch' }), /^Not reviewed: The cloud disclosure changed since you read it/],
    [{ ok: false, code: 'no_change' }, /^Ruby Controls did not return a complete review, so this cannot be confirmed\. Nothing was changed\.$/],
    [{ ok: true, intent: 'x'.repeat(40), expires_in_s: 120, effects: [] }, /did not return a complete review/],
    [{ ok: true, intent: '', expires_in_s: 120, effects: ['Looks fine.'] }, /did not return a complete review/],
    [{ ok: true, intent: 'x'.repeat(40), expires_in_s: 0, effects: ['Looks fine.'] }, /did not return a complete review/]
  ]
  for (const [reply, want] of cases) {
    document.body.innerHTML = ''
    const { ctx, el } = await openSetup({ '/providers/state': pstate(connected()), '/providers/intent': reply,
      '/providers/commit': { ok: true, op: 'select', role: 'tasks', key: 'boardly', result: 'selected' } })
    await click(change(el, 'tasks'))
    await click(radio(el, 'tasks', 'boardly'))
    await click(inRow(el, 'tasks', 'provider-review'))
    const body = { target_profile: 'ruby', op: 'select', payload: { role: 'tasks', key: 'boardly' } }
    assert.deepEqual(posts(ctx.calls), [post('/providers/intent', body)])
    assert.equal(anyReview(el), null, 'no confirm is offered')
    assert.equal(region(el).querySelector('[data-rc="confirm-yes"]'), null)
    assert.match(item(el, 'tasks').querySelector('[role=status]').textContent, want)
    assert.equal(item(el, 'tasks').dataset.state, 'off')
    await poll(ctx)
    assert.deepEqual(posts(ctx.calls), [post('/providers/intent', body)], 'and nothing follows on its own')
    assert.equal(ctx.calls.filter((c) => c.path === '/providers/commit').length, 0)
  }
})

test('a refused commit is reported as not changed, sent once, and never retried', async () => {
  const intent = nonces()
  const { ctx, el } = await openSetup({ '/providers/state': pstate(connected()), '/providers/intent': (b) => intent(b),
    '/providers/commit': httpErr(409, { ok: false, code: 'intent_invalid' }) })
  await click(change(el, 'messages'))
  await click(radio(el, 'messages', 'private-dm'))
  await click(inRow(el, 'messages', 'provider-review'))
  await click(yes(reviewBox(el, 'select')))
  const body = { target_profile: 'ruby', op: 'select', payload: { role: 'messages', key: 'private-dm' } }
  assert.deepEqual(posts(ctx.calls), [post('/providers/intent', body), post('/providers/commit', { ...body, intent: nonce(1) })])
  assert.equal(anyReview(el), null)
  assert.match(item(el, 'messages').querySelector('[role=status]').textContent,
    /^Not changed: Something changed in Ruby or Hermes since you reviewed this, so it was not done\. Review again\.$/)
  assert.equal(item(el, 'messages').dataset.state, 'off')
  await poll(ctx)
  assert.equal(posts(ctx.calls).length, 2)
})

test('an expired review cannot be confirmed: the button is off and pressing it sends nothing', async () => {
  const intent = nonces()
  const { ctx, el } = await openSetup({ '/providers/state': pstate(connected()),
    '/providers/intent': (b) => intent(b, ['Ruby does the thing.'], { expires_in_s: 0.05 }),
    '/providers/commit': { ok: true, op: 'select', role: 'tasks', key: 'boardly', result: 'selected' } })
  await click(change(el, 'tasks'))
  await click(radio(el, 'tasks', 'boardly'))
  await click(inRow(el, 'tasks', 'provider-review'))
  await wait(200)
  const box = reviewBox(el, 'select')
  assert.equal(box.querySelector('[data-rc="expired"]').textContent, 'This review expired. Cancel and review again.')
  assert.equal(yes(box).disabled, true)
  assert.equal(no(box).disabled, false)
  await click(yes(box))
  assert.equal(posts(ctx.calls).length, 1, 'only the preview was ever sent')
  await click(no(box))
  assert.equal(anyReview(el), null)
})

test('an expired review is refused by the press itself, even before the page has redrawn the button as off', async () => {
  const intent = nonces()
  const { ctx, el } = await openSetup({ '/providers/state': pstate(connected()), '/providers/intent': (b) => intent(b),
    '/providers/commit': { ok: true, op: 'select', role: 'tasks', key: 'boardly', result: 'selected' } })
  await click(change(el, 'tasks'))
  await click(radio(el, 'tasks', 'boardly'))
  await click(inRow(el, 'tasks', 'provider-review'))
  const box = reviewBox(el, 'select')
  assert.equal(yes(box).disabled, false, 'still drawn as valid')
  const now = Date.now
  Date.now = () => now() + 10 * 60 * 1000   // the two minutes are long over; nothing has redrawn yet
  try { await click(yes(box)) } finally { Date.now = now }
  assert.deepEqual(posts(ctx.calls), [post('/providers/intent', { target_profile: 'ruby', op: 'select', payload: { role: 'tasks', key: 'boardly' } })], 'no commit')
  await click(no(reviewBox(el, 'select')))
})

test('stale: when Ruby stops answering, an open review is withdrawn and every control here is off; nothing is sent', async () => {
  let down = false
  const p = connected({ tasks: chosen() }, { almanac: almanac({ calendar: sourceState(true) }) })
  const intent = nonces()
  const watch = { token: hex('a'), evidence: hex('e'), checked_at: 10, next_check: 20, deadline: 30 }
  const { ctx, el } = await openSetup({
    '/providers/state': () => (down ? httpErr(503, { code: 'provider_unavailable' }) : pstate(p)),
    '/providers/intent': (b) => intent(b), '/providers/commit': { ok: true },
    '/notices': nstatus({ state: 'active', selected: 'telegram' }),
    '/practice': { state: 'on', grant: hex('7'), watches: [watch] } })
  await click(nq(el, 'notices-change'))
  await click(change(el, 'tasks'))
  await click(radio(el, 'tasks', 'listy'))
  await click(inRow(el, 'tasks', 'provider-review'))
  assert.ok(reviewBox(el, 'select'))
  const sent = [post('/providers/intent', { target_profile: 'ruby', op: 'select', payload: { role: 'tasks', key: 'listy' } })]
  assert.deepEqual(posts(ctx.calls), sent)
  down = true
  await poll(ctx)
  const stale = el.querySelector('[data-rc="stale"]')
  assert.equal(stale.getAttribute('role'), 'alert')
  assert.match(stale.querySelector('span').textContent, /^Ruby Controls could not refresh your connections\. What you see may be out of date; changes are paused until Ruby answers again\.$/)
  assert.equal(anyReview(el), null, 'the open review is withdrawn')
  assert.match(item(el, 'tasks').textContent, /The open review was withdrawn because Ruby could not be reached\. Nothing was changed\./)
  const off = [radio(el, 'tasks', 'listy'), inRow(el, 'tasks', 'provider-review'), inRow(el, 'tasks', 'provider-disconnect'),
    sourceSwitch(el, 'calendar'), sourceSwitch(el, 'reminders'), sourceSwitch(el, 'travel'),
    nq(el, 'notices-review'), nq(el, 'notices-disconnect'), nradio(el, 'discord'),
    ...['pause', 'revoke', 'correct', 'forget'].map((op) => practice(el).querySelector(`[data-rc="practice-${op}"]`))]
  for (const c of off) {
    assert.ok(c, 'control is on screen')
    assert.equal(c.disabled, true, c.dataset.rc || c.value)
    await click(c)
  }
  assert.equal(anyReview(el), null)
  assert.deepEqual(posts(ctx.calls), sent, 'no commit, and no new review, while stale')
})

test('read-only: without Hermes\u2019 list nothing can be chosen, a saved choice can still be disconnected, the command is folded away', async () => {
  const p = connected({ tasks: row({ selected: 'boardly', state: 'unverified', options: OPT.tasks }) }, { host: 'unavailable' })
  const intent = nonces()
  const { ctx, el } = await openSetup({ '/providers/state': pstate(p), '/providers/intent': (b) => intent(b),
    '/providers/commit': { ok: true, op: 'disconnect', role: 'tasks', result: 'disconnected', removed: ['tasks'], model_permission: 'none' } })
  assert.equal(inRow(el, 'tasks', 'provider-state').textContent, 'Cannot be checked here')
  assert.equal(inRow(el, 'tasks', 'provider-state').dataset.tone, 'warn')
  assert.equal(inRow(el, 'model', 'provider-explain').textContent, 'Nothing can be chosen here right now. To choose from a terminal, see \u201cShow the command\u201d above.')
  const cli = el.querySelector('[data-rc="providers-cli"]')
  assert.equal(cli.tagName, 'DETAILS')
  assert.equal(cli.open, false, 'folded until asked for')
  assert.equal(cli.querySelector('summary').textContent, 'Show the command')
  assert.ok(cli.compareDocumentPosition(item(el, 'model')) & Node.DOCUMENT_POSITION_FOLLOWING, 'it is above the rows, as the row says')
  assert.deepEqual([...cli.querySelectorAll('code')].map((c) => c.textContent), [mod.PROVIDER_CLI.status, mod.PROVIDER_CLI.select, mod.PROVIDER_CLI.selectModel])
  for (const role of ['tasks', 'model', 'messages']) {
    await click(change(el, role))
    const pk = inRow(el, role, 'provider-picker')
    await click(pk.querySelector('input[type=radio]'))
    assert.equal(inRow(el, role, 'provider-review').disabled, true, role)
    await click(inRow(el, role, 'provider-review'))
    assert.doesNotMatch(pk.textContent, /Not listed\?/)
  }
  assert.deepEqual(posts(ctx.calls), [], 'nothing can be chosen')
  await click(change(el, 'tasks'))
  assert.equal(inRow(el, 'tasks', 'provider-disconnect').disabled, false)
  await click(inRow(el, 'tasks', 'provider-disconnect'))
  await click(yes(reviewBox(el, 'disconnect')))
  const body = { target_profile: 'ruby', op: 'disconnect', payload: { role: 'tasks' } }
  assert.deepEqual(posts(ctx.calls), [post('/providers/intent', body), post('/providers/commit', { ...body, intent: nonce(1) })])
})

test('read-only: when Ruby reports no usable connections there is no control at all', async () => {
  for (const view of [{ ok: false, code: 'contract_mismatch' }, { ok: true, host: 'supplied', roles: { tasks: row() } }]) {
    document.body.innerHTML = ''
    const { ctx, el } = await openSetup({ '/providers/state': pstate(view), '/notices': nstatus() })
    const r = region(el)
    assert.equal(r.querySelector('section.rc-card[aria-label="Connections"] h2').textContent, 'Connections')
    assert.equal(r.querySelectorAll('[data-rc="provider-change"], [data-rc="notices-change"], [data-rc="almanac-turn"], [role=switch], input, [data-rc="provider-review"], [data-rc="provider-disconnect"]').length, 0)
    assert.equal(r.querySelector('.rc-head'), null)
    assert.deepEqual(posts(ctx.calls), [])
  }
})

test('Almanac: a button per source asks Ruby first; the confirm sits in that source\u2019s row; exact requests', async () => {
  const saved = { calendar: false, travel: false }
  const intent = nonces()
  const { ctx, el } = await openSetup({
    '/providers/state': () => pstate(connected({}, { almanac: almanac({ calendar: sourceState(saved.calendar),
      travel: sourceState(saved.travel, saved.calendar ? null : 'needs_calendar') }) })),
    '/providers/intent': (b) => intent(b, [`Synthetic effect for ${b.payload.source}.`]),
    '/providers/commit': (b) => { saved[b.payload.source] = b.payload.enabled; if (b.payload.source === 'calendar' && !b.payload.enabled) saved.travel = false; return { ok: true, op: 'almanac' } } })
  const card = el.querySelector('section[data-rc="provider-almanac"]')
  assert.equal(card.querySelector('h2').textContent, 'Almanac')
  for (const s of ['calendar', 'reminders', 'travel']) {
    assert.ok(source(el, s).textContent.includes(ALMANAC_DETAIL[s]), `${s}: what is read and where it goes, word for word`)
    assert.equal(sourceOn(el, s), false)
    assert.equal(sourceSwitch(el, s).tagName, 'BUTTON')
  }
  assert.equal(sourceSwitch(el, 'calendar').getAttribute('aria-label'), 'Turn on Almanac Calendar')
  assert.equal(sourceSwitch(el, 'travel').disabled, true, 'Travel needs Calendar first')
  await click(sourceSwitch(el, 'travel'))
  assert.deepEqual(posts(ctx.calls), [], 'a blocked source sends nothing')
  const want = []
  const flip = async (s, enabled, title) => {
    const body = { target_profile: 'ruby', op: 'almanac', payload: { source: s, enabled } }
    await click(sourceSwitch(el, s))
    want.push(post('/providers/intent', body))
    assert.deepEqual(posts(ctx.calls), want)
    const box = reviewBox(el, 'almanac')
    assert.ok(source(el, s).contains(box), 'the confirm is in the row of the button that asked')
    assert.equal(document.activeElement, box)
    assert.match(box.querySelector('.rc-confirm-title').textContent, title)
    assert.deepEqual(lines(box), [`Synthetic effect for ${s}.`])
    assert.equal(sourceOn(el, s), !enabled, 'the state does not move before Ruby saved it')
    assert.equal(sourceSwitch(el, 'reminders').disabled, true, 'other sources wait')
    await click(yes(box))
    want.push(post('/providers/commit', { ...body, intent: nonce(want.length / 2 + 0.5) }))
    assert.deepEqual(posts(ctx.calls), want)
    assert.equal(sourceOn(el, s), enabled, 'it shows what Ruby reports after the re-read')
  }
  await flip('calendar', true, /^Turn on Almanac Calendar$/)
  assert.equal(source(el, 'calendar').querySelector('[data-rc="almanac-state"]').textContent, 'On')
  await flip('travel', true, /^Turn on Almanac Travel$/)
  assert.match(source(el, 'calendar').textContent, /Turning off Calendar also turns off Almanac Travel\./)
  await flip('calendar', false, /^Turn off Almanac Calendar and Almanac Travel$/)
  assert.match(card.textContent, /Done by Ruby \u2014 Almanac Calendar and Travel turned off\./)
  assert.equal(sourceOn(el, 'travel'), false)
  assert.equal(want.length, 6)
})

test('held: a held Reminders source and held notices say so in words, and offer only what Ruby allows', async () => {
  const p = connected({ tasks: chosen() }, { almanac: almanac({ calendar: sourceState(true), reminders: sourceState(true, 'tasks_conflict') }) })
  const intent = nonces()
  const { ctx, el } = await openSetup({ '/providers/state': pstate(p), '/providers/intent': (b) => intent(b),
    '/notices': (b, method) => (method === 'POST' ? nstatus({ state: 'active', selected: 'discord', revision: REV2 }) : nstatus({ state: 'held' })) })
  assert.equal(source(el, 'reminders').querySelector('[data-rc="almanac-state"]').textContent, 'Configured')
  assert.match(source(el, 'reminders').textContent, /A saved Hermes task choice may be holding Reminders\. Ruby may not read them even though they are configured\./)
  assert.match(item(el, 'tasks').textContent, /Disconnecting a to-do list chosen here puts older task sources on hold until you explicitly re-enable them\./)
  assert.equal(sourceSwitch(el, 'reminders').textContent, 'Turn off\u2026', 'a held source is still a saved one')
  assert.equal(sourceSwitch(el, 'reminders').disabled, false, 'a held source can still be removed')
  assert.equal(notice(el).dataset.state, 'held')
  assert.equal(nq(el, 'notices-state').textContent, 'Off and held')
  assert.equal(nq(el, 'notices-state').dataset.tone, 'warn')
  assert.match(nq(el, 'notices-explain').textContent, /^Off and held: Ruby sends nothing on any channel\. Press \u201cSend normal messages again\u201d to go back to Telegram or iMessage, or Change to choose a platform for the alert\.$/)
  await click(nq(el, 'notices-change'))
  assert.equal(nq(el, 'notices-disconnect').disabled, true, 'nothing to turn off')
  await click(nq(el, 'notices-disconnect'))
  for (const pf of ['telegram', 'discord']) assert.equal(nradio(el, pf).checked, false, 'no platform is picked for the user')
  assert.deepEqual(posts(ctx.calls), [])
  await click(nradio(el, 'discord'))
  await click(nq(el, 'notices-review'))
  assert.deepEqual(posts(ctx.calls), [], 'reviewing the alert sends nothing')
  await click(yes(nq(el, 'confirm-notices-select')))
  await settle()
  assert.deepEqual(posts(ctx.calls), [post('/notices', { target_profile: 'ruby', op: 'select', platform: 'discord', code: CODE_D })])
  assert.equal(notice(el).dataset.state, 'active')
})

test('alert when a suggestion is waiting: choosing and turning off each send exactly one request, after a confirm in the row', async () => {
  let cur = nstatus()
  const { ctx, el } = await openSetup({ '/providers/state': pstate(connected()),
    '/notices': (b, method) => { if (method === 'POST') cur = b.op === 'select' ? nstatus({ state: 'active', selected: b.platform, revision: REV2 }) : nstatus({ state: 'held', revision: REV1 }); return cur } })
  assert.ok(connections(el).contains(notice(el)), 'a row of the Connections card')
  assert.match(notice(el).textContent, /One short generic alert\. The suggestion itself stays on this computer\./)
  assert.equal(nq(el, 'notices-state').textContent, 'Not chosen')
  assert.equal(nq(el, 'notices-explain'), null, 'the pill says it; the first sentence below says nothing changes until a platform is chosen')
  const about = () => [...nq(el, 'notices-about').querySelectorAll('li')].map((li) => li.textContent)
  assert.deepEqual(about(), NOTICE_ABOUT, 'every sentence about where the alert goes, unchanged')
  await click(nq(el, 'notices-change'))
  const pk = nq(el, 'notices-picker')
  assert.ok(pk.contains(nq(el, 'notices-about')), 'while choosing, the sentences are in the open, in the picker')
  assert.equal(nq(el, 'notices-about').closest('details'), null)
  assert.deepEqual(about(), NOTICE_ABOUT)
  assert.match(pk.textContent, /Platforms with a Hermes home channel \(2\)/)
  for (const pf of ['telegram', 'discord']) assert.equal(nradio(el, pf).checked, false, `${pf} is not preselected`)
  assert.equal(nq(el, 'notices-review').disabled, true)
  await click(nradio(el, 'telegram'))
  await click(nq(el, 'notices-review'))
  assert.deepEqual(posts(ctx.calls), [], 'the review is drawn from what Ruby already reported: no request')
  let box = nq(el, 'confirm-notices-select')
  assert.ok(box, 'inside the alert row')
  assert.equal(document.activeElement, box)
  assert.equal(box.getAttribute('aria-label'), 'Review before Ruby changes notifications')
  assert.match(box.textContent, /Send Ruby notices to your Telegram home channel/)
  assert.ok(box.textContent.includes(`\u201c${NOTICE}\u201d`))
  assert.match(box.textContent, /Anyone who can see that channel can see the alert\./)
  assert.match(box.textContent, /Nothing changes unless you confirm\./)
  await click(no(box))
  assert.deepEqual(posts(ctx.calls), [], 'cancel sends nothing')
  await click(nq(el, 'notices-review'))
  box = nq(el, 'confirm-notices-select')
  await act(async () => { yes(box).click(); yes(box).click() })
  await settle(); await settle()
  const select = post('/notices', { target_profile: 'ruby', op: 'select', platform: 'telegram', code: CODE_T })
  assert.deepEqual(posts(ctx.calls), [select])
  assert.equal(notice(el).dataset.state, 'active')
  assert.equal(nq(el, 'notices-state').textContent, 'On')
  assert.equal(nq(el, 'notices-explain').textContent, 'On: Ruby sends the fixed alert to your Telegram home channel, and no other messages.', 'the state line names the choice')
  assert.equal(nq(el, 'notices-picker'), null, 'the picker closes after the change')
  assert.ok(!el.innerHTML.includes(CODE_T) && !el.innerHTML.includes(CODE_D) && !el.innerHTML.includes(REV1) && !el.innerHTML.includes(REV2), 'no code or revision is drawn')
  await click(nq(el, 'notices-change'))
  await click(nq(el, 'notices-disconnect'))
  box = nq(el, 'confirm-notices-disconnect')
  assert.match(box.textContent, /Turn off notices to Telegram/)
  assert.match(box.textContent, /Ruby sends nothing on any channel, including earlier delivery settings, until you choose a platform again or press \u201cSend normal messages again\u201d\./)
  assert.deepEqual(posts(ctx.calls), [select])
  await click(yes(box))
  await settle()
  assert.deepEqual(posts(ctx.calls), [select, post('/notices', { target_profile: 'ruby', op: 'disconnect', revision: REV2 })])
  assert.equal(notice(el).dataset.state, 'held')
})

test('practice watches: every action is confirmed next to its button and sends exactly one request with the grant Ruby gave', async () => {
  const a = { token: hex('a'), evidence: hex('e'), checked_at: 10, next_check: 20, deadline: 30 }
  const b = { ...a, token: hex('b'), evidence: hex('f') }
  const states = [['off', []], ['on', [a, b]], ['paused', [a, b]], ['paused', [b]], ['paused', []], ['revoked', []]]
  let idx = 0
  const { ctx, el } = await openSetup({ '/providers/state': pstate(view()), '/practice': (body, method) => {
    if (method === 'POST') idx++
    return { state: states[idx][0], watches: states[idx][1], grant: hex(String(idx)) }
  } })
  const panel = () => practice(el)
  const action = (op) => panel().querySelector(`[data-rc="practice-${op}"]`)
  const box = () => panel().querySelector('[data-rc="confirm-practice"]')
  assert.equal(panel().tagName, 'SECTION')
  assert.equal(panel().getAttribute('aria-label'), 'Practice watches')
  assert.equal(panel().querySelector('h2').textContent, 'Practice watches')
  assert.match(panel().textContent, /Fictional personal bookings only\. No accounts are read, no messages are sent and no bookings change\./)
  assert.equal(panel().querySelector('[role=status]').textContent, 'Off')
  const want = []
  for (const [op, token, label] of [['opt-in', null, 'Confirm: Opt in'], ['pause', null, 'Confirm: Pause'], ['correct', a.token, 'Confirm: Correct'],
    ['forget', b.token, 'Confirm: Forget'], ['revoke', null, 'Confirm: Revoke']]) {
    const grant = hex(String(idx))
    const holder = token ? action(op).closest('[data-rc="practice-watch"]') : panel()
    await click(action(op))
    assert.deepEqual(posts(ctx.calls), want, `${op}: pressing the button sends nothing`)
    assert.ok(holder.contains(box()), `${op}: the confirm is next to its button`)
    assert.equal(document.activeElement, box())
    assert.equal(action(op).disabled, true, 'other actions wait')
    await click(no(box()))
    assert.equal(box(), null)
    assert.deepEqual(posts(ctx.calls), want, `${op}: cancel sends nothing`)
    await click(action(op))
    assert.equal(yes(box()).textContent, label)
    await click(yes(box()))
    want.push(post('/practice', { target_profile: 'ruby', op, grant, ...(token ? { token } : {}) }))
    assert.deepEqual(posts(ctx.calls), want)
    assert.equal(panel().dataset.state, states[idx][0])
  }
  assert.equal(want.length, 5)
  assert.ok(!panel().innerHTML.includes(a.token) && !panel().innerHTML.includes(b.token), 'tokens are never drawn')
})

test('practice watches: the evidence reference is under a disclosure, not in the row or the confirm', async () => {
  const a = { token: hex('a'), evidence: hex('e'), checked_at: 10, next_check: 20, deadline: 30 }
  const { el } = await openSetup({ '/providers/state': pstate(view()), '/practice': { state: 'on', grant: hex('7'), watches: [a] } })
  const w = practice(el).querySelector('[data-rc="practice-watch"]')
  assert.equal(w.getAttribute('aria-label'), 'Watch 1')
  const d = w.querySelector('details')
  assert.equal(d.open, false)
  assert.doesNotMatch(d.querySelector('summary').textContent, /[0-9a-f]{12}/)
  assert.ok(d.textContent.includes(`Evidence reference: ${a.evidence}`))
  await click(w.querySelector('[data-rc="practice-forget"]'))
  assert.doesNotMatch(practice(el).querySelector('[data-rc="confirm-practice"]').textContent, /[0-9a-f]{12}/)
  assert.match(practice(el).querySelector('[data-rc="confirm-practice"]').textContent, /watch 1/)
})

test('commands are under \u201cShow the command\u201d: the terminal fallback, the alert fallback and the model permission', async () => {
  const p = connected({ model: row({ selected: 'on-device', state: 'selected', options: OPT.model }) }, { model_permission: 'missing' })
  const { ctx, el } = await openSetup({ '/providers/state': pstate(p), '/notices': httpErr(503, { ok: false, code: 'notices_unpinned' }) })
  const how = inRow(el, 'model', 'model-permission-how')
  assert.equal(how.textContent, mod.providerGrantHow('on-device', 'missing', false))
  const fold = how.closest('details')
  assert.ok(fold && item(el, 'model').contains(fold))
  assert.equal(fold.open, false)
  assert.equal(fold.querySelector('summary').textContent, 'Show the command')
  assert.match(inRow(el, 'model', 'model-permission').textContent, /^Not active yet: Ruby has no model permission for this route, so it does not use it\./, 'the state itself stays in the open')
  assert.equal(inRow(el, 'model', 'model-permission').closest('details'), null)
  const ncli = nq(el, 'notices-cli')
  assert.equal(ncli.tagName, 'DETAILS')
  assert.equal(ncli.open, false)
  assert.equal(ncli.querySelector('summary').textContent, 'Show the command')
  assert.deepEqual([...ncli.querySelectorAll('code')].map((c) => c.textContent),
    [mod.NOTICE_CLI.status, mod.NOTICE_CLI.select, mod.NOTICE_CLI.disconnect, mod.NOTICE_CLI.resume, mod.NOTICE_CLI.review])
  assert.equal(el.querySelector('[data-rc="providers-cli"]'), null, 'no terminal fallback while Hermes supplies the list')
  for (const code of region(el).querySelectorAll('code')) assert.ok(code.closest('details'), 'no command box in the open')
  assert.deepEqual(posts(ctx.calls), [])
})

test('provider-agnostic: no option is recommended, preset or pre-picked in any picker', async () => {
  const { ctx, el } = await openSetup({ '/providers/state': pstate(connected()), '/notices': nstatus() })
  for (const role of ['tasks', 'model', 'messages']) {
    await click(change(el, role))
    for (const i of item(el, role).querySelectorAll('input')) assert.equal(i.checked, false, `${role}: ${i.value}`)
    assert.equal(inRow(el, role, 'provider-review').disabled, true)
  }
  await click(nq(el, 'notices-change'))
  for (const i of notice(el).querySelectorAll('input')) assert.equal(i.checked, false)
  assert.doesNotMatch(connections(el).textContent, /recommended|\bdefault\b|best choice|most people/i)
  assert.doesNotMatch(connections(el).textContent, /Todoist|iMessage|OpenAI|Anthropic/, 'only what Ruby and Hermes reported is named')
  assert.equal(connections(el).querySelector('[data-rc="provider-picker"] .rc-pill, [data-rc="notices-picker"] .rc-pill'), null, 'no badge marks an option as the private or preferred one')
  assert.deepEqual(posts(ctx.calls), [])
})


// ---------------------------------------------------------------------------------------------------------------
// Repair wave (lane rc): plain words, shorter rows, one disclosure style, buttons instead of switches. Each test
// below is a finding of the review (evidence/review/REPORT.md) or of the browser run (evidence/drive/REPORT.md).

// What a person reads without opening anything: a closed <details> keeps only its summary.
const openText = (node) => {
  const c = node.cloneNode(true)
  for (const d of c.querySelectorAll('details:not([open])')) for (const k of [...d.children]) if (k.tagName !== 'SUMMARY') k.remove()
  return c.textContent
}
const KANBAN = [{ key: 'hermes_kanban', features: ['read'], location: '' }]
const CLOUD_DISCLOSURE = "Choosing 'hermes-cloud' sends the prompts Ruby builds from your selected tasks, calendar and messages through Hermes to provider custom at http://127.0.0.1:9/v1. Ruby treats it as remote: it cannot verify where that endpoint processes requests, even on this computer. Requests may be billed to the provider account Hermes already uses; budgets are set with the model route. Nothing is sent before this confirmation, a different provider or endpoint needs a new one, and disconnecting stops it."
const CLOUD_ROUTE = 'Requests go to provider custom at http://127.0.0.1:9/v1. Ruby treats this route as remote, even when the endpoint is on this computer, because it cannot verify where requests are processed. Work and local-only items are never sent to it.'
const CLOUD = [{ key: 'hermes-cloud', features: ['chat'], location: 'cloud', disclosure: CLOUD_DISCLOSURE, confirm_code: CODE, provider: 'custom', endpoint: 'http://127.0.0.1:9/v1' }]
const kanbanChosen = () => row({ selected: 'hermes_kanban', state: 'selected', options: KANBAN })
const turn = (el, s) => source(el, s).querySelector('[data-rc="almanac-turn"]')
const sourcePill = (el, s) => source(el, s).querySelector('[data-rc="almanac-state"]')

test('plain names (drive 2c): pill, state line and picker show a readable name; key, provider and endpoint are under a closed Technical details', async () => {
  const p = view({ roles: { tasks: kanbanChosen(), model: row({ options: CLOUD }), messages: row() } })
  const { ctx, el } = await openSetup({ '/providers/state': pstate(p), '/notices': nstatus() })
  assert.equal(inRow(el, 'tasks', 'provider-state').textContent, 'Hermes Kanban')
  assert.equal(inRow(el, 'tasks', 'provider-explain').textContent, 'Ruby may use it to read tasks.')
  assert.doesNotMatch(openText(connections(el)), /hermes_kanban|hermes-cloud|127\.0\.0\.1|provider custom|treated as remote/, 'nothing raw at rest')
  const tech = inRow(el, 'tasks', 'provider-tech')
  assert.equal(tech.tagName, 'DETAILS')
  assert.equal(tech.open, false, 'closed until asked for')
  assert.equal(tech.querySelector('summary').textContent, 'Technical details')
  assert.ok(tech.contains(inRow(el, 'tasks', 'provider-current')))
  assert.equal(inRow(el, 'tasks', 'provider-current').textContent, 'hermes_kanban \u00b7 may read tasks', 'the raw key is still reachable')
  await click(change(el, 'model'))
  assert.equal(radio(el, 'model', 'hermes-cloud').closest('label').textContent, 'Hermes Cloud \u00b7 handled as a cloud service \u00b7 may answer prompts')
  assert.doesNotMatch(openText(item(el, 'model')), /hermes-cloud|127\.0\.0\.1|treated as remote/, 'the option line is plain')
  const mtech = inRow(el, 'model', 'provider-tech')
  assert.equal(mtech.open, false)
  assert.ok(mtech.textContent.includes('hermes-cloud \u00b7 treated as remote \u00b7 provider custom at http://127.0.0.1:9/v1 \u00b7 may answer prompts'),
    'key, provider, endpoint and \u201ctreated as remote\u201d are in the row\u2019s Technical details')
  // At the moment of choosing, where the data goes is in the open and word for word.
  await click(radio(el, 'model', 'hermes-cloud'))
  const box = inRow(el, 'model', 'cloud-disclosure')
  assert.equal(box.closest('details'), null, 'never folded away')
  assert.deepEqual([...box.querySelectorAll('p')].map((x) => x.textContent), [CLOUD_ROUTE, CLOUD_DISCLOSURE])
  assert.equal(box.getAttribute('aria-label'), 'Cloud disclosure for Hermes Cloud')
  assert.equal(inRow(el, 'model', 'provider-review').disabled, true, 'still needs the tick')
  assert.deepEqual(posts(ctx.calls), [])
})

test('plain names: the review and the outcome use the name and the row title; Ruby\u2019s words and the request keep the key', async () => {
  let committed = false
  const intent = nonces()
  const effects = ['Use \u2018hermes_kanban\u2019 as your task manager.', 'It may read tasks, and nothing else.']
  const { ctx, el } = await openSetup({
    '/providers/state': () => pstate(view({ roles: { tasks: committed ? kanbanChosen() : row({ options: KANBAN }), model: row(), messages: row() } })),
    '/providers/intent': (b) => intent(b, effects),
    '/providers/commit': () => { committed = true; return { ok: true, op: 'select', role: 'tasks', key: 'hermes_kanban', result: 'selected' } } })
  await click(change(el, 'tasks'))
  await click(radio(el, 'tasks', 'hermes_kanban'))
  await click(inRow(el, 'tasks', 'provider-review'))
  const body = { target_profile: 'ruby', op: 'select', payload: { role: 'tasks', key: 'hermes_kanban' } }
  const box = reviewBox(el, 'select')
  assert.equal(box.querySelector('.rc-confirm-title').textContent, 'To-do list: use Hermes Kanban')
  assert.deepEqual(lines(box), effects, 'Ruby\u2019s own words are not rewritten')
  await click(yes(box))
  assert.deepEqual(posts(ctx.calls), [post('/providers/intent', body), post('/providers/commit', { ...body, intent: nonce(1) })])
  assert.equal(item(el, 'tasks').querySelector('[role=status]').textContent, 'Done by Ruby \u2014 To-do list is now Hermes Kanban.')
  await click(change(el, 'tasks'))
  await click(inRow(el, 'tasks', 'provider-disconnect'))
  assert.equal(reviewBox(el, 'disconnect').querySelector('.rc-confirm-title').textContent, 'To-do list: disconnect Hermes Kanban')
  await click(no(reviewBox(el, 'disconnect')))
})

test('providerName: a supplied label wins, otherwise separators become spaces and words are capitalised; look-alikes keep their keys', async () => {
  assert.equal(mod.providerName('hermes_kanban'), 'Hermes Kanban')
  assert.equal(mod.providerName('hermes-cloud'), 'Hermes Cloud')
  assert.equal(mod.providerName('boardly'), 'Boardly')
  assert.equal(mod.providerName('gpt-4.1_mini'), 'Gpt 4.1 Mini')
  assert.equal(mod.providerName('hermes_kanban', 'Team board'), 'Team board', 'the option\u2019s own label when one is supplied')
  for (const bad of ['', '   ', 7, null, 'x'.repeat(200)]) assert.equal(mod.providerName('hermes_kanban', bad), 'Hermes Kanban', JSON.stringify(bad))
  // Two options that would read the same are told apart by their keys, so the user never picks one for the other.
  const twins = [{ key: 'work_board', features: ['read'], location: '' }, { key: 'work-board', features: ['read'], location: '' }]
  const { el } = await openSetup({ '/providers/state': pstate(view({ roles: { tasks: row({ options: twins }), model: row(), messages: row() } })) })
  await click(change(el, 'tasks'))
  assert.deepEqual(['work_board', 'work-board'].map((k) => radio(el, 'tasks', k).closest('label').textContent),
    ['work_board \u00b7 may read tasks', 'work-board \u00b7 may read tasks'])
})

test('everyday words (drive 2c, 2e, 2g; review 10): no internal names, file names or commands in the open, in any state', async () => {
  const banned = /task manager|model route|private messaging channel|this Hermes profile|default to WORK|shadow profile|rubyctl|\.json|collector|Unknown \(|\bUTC\b/
  const watch = { token: hex('a'), evidence: hex('e'), checked_at: 10, next_check: 20, deadline: 30 }
  const states = [
    ['chosen', { '/providers/state': pstate(connected({ tasks: chosen(), model: row({ selected: 'on-device', state: 'selected', options: OPT.model }),
      messages: row({ selected: 'private-dm', state: 'selected', options: OPT.messages }) },
    { model_permission: 'granted', legacy: { tasks: ['todoist', 'reminders'], model: 'hermes' }, almanac: almanac({ calendar: sourceState(true), reminders: sourceState(false, 'settings_invalid') }) })),
    '/notices': nstatus(), '/practice': { state: 'on', grant: hex('7'), watches: [watch] } }],
    ['empty', { '/providers/state': pstate(view({ legacy: { tasks: ['todoist'], model: 'llama.cpp' }, almanac: almanac() })), '/notices': nstatus({ options: [] }),
      '/practice': httpErr(409, { ok: false, code: 'practice_unavailable' }) }],
    ['problems', { '/providers/state': pstate(connected({ tasks: row({ selected: 'boardly', state: 'unavailable', options: [OPT.tasks[1]] }),
      model: row({ selected: 'hosted', state: 'changed', changed: ['binding'], options: OPT.model }),
      messages: row({ selected: 'private-dm', state: 'needs_confirmation', options: OPT.messages }) })), '/notices': nstatus({ state: 'invalid', options: [] }) }],
    ['no list', { '/providers/state': pstate(connected({ tasks: row({ selected: 'boardly', state: 'unverified', options: OPT.tasks }) }, { host: 'unavailable' })),
      '/notices': nstatus({ state: 'unavailable', selected: 'discord', options: [NOPTS[0]] }) }],
    ['host error', { '/providers/state': pstate(view({ host: 'error' })), '/notices': httpErr(503, { ok: false, code: 'notices_unpinned' }) }],
    ['damaged', { '/providers/state': pstate({ ok: false, code: 'invalid_settings' }) }],
    ['unsafe', { '/providers/state': pstate({ ok: false, code: 'unsafe_storage' }) }],
    ['new code', { '/providers/state': pstate({ ok: false, code: 'strange_new_code' }) }]
  ]
  for (const [name, script] of states) {
    document.body.innerHTML = ''
    const { el } = await openSetup(script)
    assert.doesNotMatch(openText(region(el)), banned, `${name}: at rest`)
    for (const b of region(el).querySelectorAll('[data-rc="provider-change"], [data-rc="notices-change"]')) {
      await click(b)
      // Ruby's own disclosure is shown word for word and is not ours to rewrite.
      const c = region(el).cloneNode(true)
      for (const x of c.querySelectorAll('[data-rc="cloud-disclosure"]')) x.remove()
      assert.doesNotMatch(openText(c), banned, `${name}: with ${b.getAttribute('aria-label')} open`)
    }
  }
})

test('refusals (review 10): the sentence is plain; the code, the file name and the command are under Technical details', async () => {
  for (const [code, sentence, detail] of [
    ['invalid_settings', /^Ruby\u2019s saved connection choices are damaged, so Ruby uses none of them\./, /providers\.json.*rubyctl\.py providers disconnect all.*invalid_settings/s],
    ['strange_new_code', /^Not available right now\.$/, /strange_new_code/]]) {
    document.body.innerHTML = ''
    const { el } = await openSetup({ '/providers/state': pstate({ ok: false, code }) })
    const card = el.querySelector('[data-rc="providers-unavailable"]')
    assert.match(card.querySelector('[data-rc="provider-reason"]').textContent, sentence)
    const tech = card.querySelector('details[data-rc="provider-tech"]')
    assert.equal(tech.open, false)
    assert.equal(tech.querySelector('summary').textContent, 'Technical details')
    assert.match(tech.textContent, detail)
    assert.ok(!openText(card).includes(code))
  }
  // A refused review: the reason in the row, its code in a disclosure right under it.
  document.body.innerHTML = ''
  const { el } = await openSetup({ '/providers/state': pstate(connected()), '/providers/intent': httpErr(409, { ok: false, code: 'brand_new_refusal' }) })
  await click(change(el, 'tasks'))
  await click(radio(el, 'tasks', 'boardly'))
  await click(inRow(el, 'tasks', 'provider-review'))
  assert.equal(inRow(el, 'tasks', 'provider-msg').textContent, 'Not reviewed: Not available right now.')
  const mt = inRow(el, 'tasks', 'provider-msg-tech')
  assert.equal(mt.tagName, 'DETAILS')
  assert.equal(mt.open, false)
  assert.match(mt.textContent, /brand_new_refusal/)
  assert.equal(anyReview(el), null)
})

test('wordiness (drive 13): at rest a row is its title, one line, the pill and the button; caveats are in the picker or under \u201cMore about this\u201d', async () => {
  const p = connected({ tasks: chosen() }, { legacy: { tasks: ['todoist'], model: null }, almanac: almanac() })
  const { ctx, el } = await openSetup({ '/providers/state': pstate(p), '/notices': nstatus() })
  for (const role of ['tasks', 'model', 'messages']) {
    const r = item(el, role)
    const shown = [...r.querySelectorAll('p')].filter((x) => !x.closest('details'))
    assert.ok(shown.length <= 1, `${role}: at most one state line at rest, got ${shown.map((x) => x.textContent).join(' | ')}`)
    assert.ok(openText(r).length < 160, `${role}: ${openText(r)}`)
    assert.equal(r.querySelectorAll('[data-rc="provider-state"]').length, 1)
    assert.equal(r.querySelectorAll('[data-rc="provider-change"]').length, 1)
  }
  assert.equal(inRow(el, 'model', 'provider-explain'), null, 'not chosen: the pill says it')
  const hold = /Disconnecting a to-do list chosen here puts older task sources on hold until you explicitly re-enable them\./
  const earlier = /If Ruby was set up before this screen, its earlier delivery settings stay where they are; this page does not read or change them\./
  assert.doesNotMatch(openText(item(el, 'tasks')), hold)
  assert.doesNotMatch(openText(item(el, 'messages')), earlier)
  for (const [role, re] of [['tasks', hold], ['messages', earlier]]) {
    const more = inRow(el, role, 'provider-more')
    assert.equal(more.tagName, 'DETAILS')
    assert.equal(more.open, false)
    assert.equal(more.querySelector('summary').textContent, 'More about this')
    assert.match(more.textContent, re, 'folded, not removed')
  }
  assert.match(inRow(el, 'tasks', 'provider-more').textContent, /Earlier setup found: Todoist settings\. It is kept as it is; this page does not read its credentials or change it\./)
  // Where it matters, at the moment of disconnecting, the caveat is in the open.
  await click(change(el, 'tasks'))
  assert.match(openText(inRow(el, 'tasks', 'provider-picker')), hold)
  assert.equal(inRow(el, 'tasks', 'provider-more'), null, 'said once')
  // The alert row: title, its one line about where the suggestion stays, pill, button, and one closed disclosure.
  assert.equal(nq(el, 'notices-explain'), null)
  assert.match(openText(notice(el)), /^Alert when a suggestion is waitingOne short generic alert\. The suggestion itself stays on this computer\.Not chosenChangeWhat this alert does and does not do$/)
  assert.deepEqual(posts(ctx.calls), [])
})

test('Almanac (drive 13, 2e): one short line at rest; the permission caveats are under a disclosure and in the review when a source is turned on', async () => {
  const saved = { calendar: false }
  const intent = nonces()
  const { ctx, el } = await openSetup({
    '/providers/state': () => pstate(connected({}, { almanac: almanac({ calendar: sourceState(saved.calendar) }) })),
    '/providers/intent': (b) => intent(b, [`Synthetic effect for ${b.payload.source}.`]),
    '/providers/commit': (b) => { saved[b.payload.source] = b.payload.enabled; return { ok: true, op: 'almanac' } } })
  const card = el.querySelector('section[data-rc="provider-almanac"]')
  const caveat = 'Access not checked. This page reads settings only. Almanac needs macOS permission for Calendars or Reminders when Ruby reads them. Enabling a source does not grant permission.'
  assert.equal(card.querySelector('[data-rc="almanac-intro"]').textContent, 'Almanac detected on this Mac. Ruby only reads from it.')
  const top = [...card.children].filter((x) => x.tagName === 'P')
  assert.equal(top.length, 1, 'one intro line')
  assert.ok(!openText(card).includes('Access not checked'))
  const more = card.querySelector('details[data-rc="almanac-more"]')
  assert.equal(more.open, false)
  assert.equal(more.querySelector('summary').textContent, 'More about this')
  assert.ok(more.textContent.includes(caveat))
  assert.match(more.textContent, /Any calendar or reminder list Ruby has not been told about is treated as work\. Ruby keeps other setups intact\. For new Almanac selections in Connections, Ruby does not fall back to another source if a read fails\./)
  // What each source reads and where it may be sent stays in the open, word for word.
  for (const s of ['calendar', 'reminders', 'travel']) assert.ok(openText(source(el, s)).includes(ALMANAC_DETAIL[s]), s)
  await click(turn(el, 'calendar'))
  const body = { target_profile: 'ruby', op: 'almanac', payload: { source: 'calendar', enabled: true } }
  assert.deepEqual(posts(ctx.calls), [post('/providers/intent', body)])
  let box = reviewBox(el, 'almanac')
  assert.equal(box.querySelector('.rc-confirm-title').textContent, 'Turn on Almanac Calendar')
  assert.equal(box.querySelector('[data-rc="review-note"]').textContent, caveat, 'shown when a source is being turned on')
  assert.deepEqual(lines(box), ['Synthetic effect for calendar.'])
  await click(yes(box))
  assert.deepEqual(posts(ctx.calls), [post('/providers/intent', body), post('/providers/commit', { ...body, intent: nonce(1) })])
  assert.match(card.textContent, /Done by Ruby \u2014 Almanac Calendar turned on\./)
  await click(turn(el, 'calendar'))
  box = reviewBox(el, 'almanac')
  assert.equal(box.querySelector('.rc-confirm-title').textContent, 'Turn off Almanac Calendar')
  assert.equal(box.querySelector('[data-rc="review-note"]'), null, 'turning off needs no permission')
  await click(no(box))
  assert.equal(posts(ctx.calls).length, 3)
})

test('accessibility (review 11): an Almanac source has a button that opens a review, not a switch; the pill carries On or Off', async () => {
  const p = connected({}, { almanac: almanac({ calendar: sourceState(true) }) })
  const intent = nonces()
  const { ctx, el } = await openSetup({ '/providers/state': pstate(p), '/providers/intent': (b) => intent(b) })
  assert.equal(region(el).querySelectorAll('[role=switch]').length, 0, 'nothing here changes state on a press')
  for (const [s, on, label] of [['calendar', true, 'Turn off Almanac Calendar'], ['reminders', false, 'Turn on Almanac Reminders']]) {
    const b = turn(el, s)
    assert.equal(b.tagName, 'BUTTON')
    assert.equal(b.getAttribute('type'), 'button')
    assert.equal(b.getAttribute('role'), null)
    assert.equal(b.getAttribute('aria-checked'), null)
    assert.equal(b.textContent, on ? 'Turn off\u2026' : 'Turn on\u2026')
    assert.equal(b.getAttribute('aria-label'), label)
    assert.equal(sourcePill(el, s).textContent, on ? 'On' : 'Off')
    assert.equal(sourcePill(el, s).dataset.tone, on ? 'ok' : 'none')
  }
  await click(turn(el, 'reminders'))
  assert.equal(document.activeElement, reviewBox(el, 'almanac'), 'the press opens the review and moves focus to it')
  assert.equal(sourcePill(el, 'reminders').textContent, 'Off', 'the state does not move before Ruby saved it')
  assert.deepEqual(posts(ctx.calls), [post('/providers/intent', { target_profile: 'ruby', op: 'almanac', payload: { source: 'reminders', enabled: true } })])
  await click(no(reviewBox(el, 'almanac')))
})

test('Setup consistency (drive 12): \u201cGood to know\u201d is the same collapsed card as the other Setup cards', async () => {
  const { el } = await openSetup({ '/providers/state': pstate(connected()) })
  const card = el.querySelector('[data-rc="provider-limits"]')
  assert.equal(card.tagName, 'DETAILS')
  assert.equal(card.className, 'rc-card rc-fold')
  assert.equal(card.open, false)
  assert.equal(card.getAttribute('aria-label'), 'Good to know about connections')
  const first = card.firstElementChild
  assert.equal(first.tagName, 'SUMMARY')
  assert.deepEqual([...first.children].map((x) => x.tagName), ['H2'])
  assert.equal(first.textContent, 'Good to know')
  assert.equal(card.querySelectorAll('li').length, 7, 'every sentence is still there')
  assert.match(card.textContent, /Ruby treats every Hermes model route as remote, even one on this computer: it cannot verify where an endpoint processes requests\. Work and local-only items are never sent to it, and a different provider or endpoint always needs a new confirmation\./)
  assert.equal(region(el).querySelector('.rc-c-more'), null, 'the lane\u2019s own disclosure style is gone')
})

test('stale (review 10, 11): the reason code is in a disclosure a keyboard can reach, not only a tooltip', async () => {
  let down = false
  const { ctx, el } = await openSetup({ '/providers/state': () => (down ? httpErr(503, { code: 'provider_unavailable' }) : pstate(connected())) })
  down = true
  await poll(ctx)
  const stale = el.querySelector('[data-rc="stale"]')
  assert.equal(stale.getAttribute('role'), 'alert')
  assert.equal(stale.getAttribute('title'), null)
  const tech = stale.querySelector('details[data-rc="stale-tech"]')
  assert.equal(tech.open, false)
  assert.equal(tech.querySelector('summary').textContent, 'Technical details')
  assert.match(tech.textContent, /provider_unavailable/)
  assert.ok(!openText(stale).includes('provider_unavailable'), 'not part of the sentence')
})

test('practice watches (drive 2e, 19): an expected \u201cnot available\u201d answer is a calm line, the same single read, the code under Technical details', async () => {
  const { ctx, el } = await openSetup({ '/providers/state': pstate(view()), '/practice': httpErr(409, { ok: false, code: 'practice_unavailable' }) })
  const panel = practice(el)
  assert.equal(panel.dataset.state, 'unavailable')
  assert.deepEqual(ctx.calls.filter((c) => c.path === '/practice'), [{ path: '/practice', method: 'GET', body: undefined }], 'the request is unchanged: one read')
  assert.equal(panel.querySelector('[role=alert]'), null, 'not drawn as a failure')
  const pill = panel.querySelector('[data-rc="practice-state"]')
  assert.deepEqual([pill.textContent, pill.dataset.tone, pill.getAttribute('role')], ['Not available', 'none', 'status'])
  assert.match(openText(panel), /Practice watches are not available right now\./)
  const tech = panel.querySelector('details[data-rc="practice-tech"]')
  assert.equal(tech.open, false)
  assert.equal(tech.querySelector('summary').textContent, 'Technical details')
  assert.match(tech.textContent, /practice_unavailable/)
  assert.equal(panel.querySelector('[data-rc="practice-opt-in"]'), null)
})

test('practice watches (review 10): times read like the rest of the page, not as UTC stamps', async () => {
  const at = Math.floor(new Date(2026, 11, 16, 17, 30).getTime() / 1000)
  const a = { token: hex('a'), evidence: hex('e'), checked_at: at, next_check: at + 1800, deadline: at + 3600 }
  const { el } = await openSetup({ '/providers/state': pstate(view()), '/practice': { state: 'on', grant: hex('7'), watches: [a] } })
  const d = practice(el).querySelector('[data-rc="practice-watch"] details')
  assert.match(d.textContent, /Verified: .*5:30 pm \u00b7 Next check: .*6 pm \u00b7 Deadline: .*6:30 pm/)
  assert.doesNotMatch(d.textContent, /UTC|17:30/)
})

test('alert (drive 2g): where the suggestion stays is said word for word; the command is under a disclosure, in the row and beside the review', async () => {
  const { ctx, el } = await openSetup({ '/providers/state': pstate(connected()), '/notices': nstatus() })
  const readCli = () => nq(el, 'notices-read-cli')
  assert.equal(readCli().tagName, 'DETAILS')
  assert.equal(readCli().open, false)
  assert.equal(readCli().querySelector('summary').textContent, 'How to read a suggestion')
  assert.deepEqual([...readCli().querySelectorAll('code')].map((c) => c.textContent), [mod.NOTICE_CLI.review])
  await click(nq(el, 'notices-change'))
  await click(nradio(el, 'telegram'))
  await click(nq(el, 'notices-review'))
  const box = nq(el, 'confirm-notices-select')
  assert.deepEqual(lines(box), [
    `Hermes sends only this fixed alert to the home channel this profile has set for Telegram: \u201c${NOTICE}\u201d`,
    'Only for personal, non-work suggestions. The suggestion stays on this computer; see \u201cHow to read a suggestion\u201d above.',
    'This replaces Ruby\u2019s usual messaging path: while notices are on, Ruby sends no other messages anywhere.',
    'Ruby reads no replies there, and nothing there approves, answers or does anything.',
    'If that home channel changes in Hermes or Telegram stops being available, Ruby sends nothing and does not switch to another platform. Anyone who can see that channel can see the alert.'
  ])
  assert.equal(box.closest('details'), null)
  assert.ok(readCli() && readCli().compareDocumentPosition(box) & Node.DOCUMENT_POSITION_FOLLOWING, 'the disclosure the review points to is above it')
  assert.doesNotMatch(openText(notice(el)), /rubyctl/)
  await click(no(box))
  assert.deepEqual(posts(ctx.calls), [])
})

test('alert refusals (review 10): the code is under Technical details, never in the sentence', async () => {
  const { el } = await openSetup({ '/providers/state': pstate(connected()),
    '/notices': (b, method) => (method === 'POST' ? httpErr(409, { ok: false, code: 'stale_choice' }) : nstatus()) })
  await click(nq(el, 'notices-change'))
  await click(nradio(el, 'telegram'))
  await click(nq(el, 'notices-review'))
  await click(yes(nq(el, 'confirm-notices-select')))
  await settle()
  assert.equal(notice(el).querySelector('[role=alert]').textContent, 'Not changed: Ruby\u2019s notification settings changed since you reviewed this. Review again. Nothing was changed.')
  const tech = nq(el, 'notices-msg-tech')
  assert.equal(tech.tagName, 'DETAILS')
  assert.equal(tech.open, false)
  assert.match(tech.textContent, /stale_choice/)
  document.body.innerHTML = ''
  const { el: el2 } = await openSetup({ '/providers/state': pstate(connected()), '/notices': httpErr(503, { ok: false, code: 'notices_unpinned' }) })
  assert.equal(nq(el2, 'notices-unavailable').textContent, 'Ruby Controls could not read notification choices, so nothing can be chosen here right now.')
  assert.match(nq(el2, 'notices-tech').textContent, /notices_unpinned/)
  assert.equal(nq(el2, 'notices-tech').open, false)
})

test('never ranked: options are listed in the order Ruby reported them, with nothing marked first or best', async () => {
  const opts = [{ key: 'zeta', features: ['read'], location: '' }, { key: 'alpha', features: ['read'], location: '' }, { key: 'midway', features: ['read'], location: '' }]
  const { el } = await openSetup({ '/providers/state': pstate(view({ roles: { tasks: row({ options: opts }), model: row(), messages: row() } })) })
  await click(change(el, 'tasks'))
  assert.deepEqual([...item(el, 'tasks').querySelectorAll('input[type=radio]')].map((i) => i.value), ['zeta', 'alpha', 'midway'])
  assert.deepEqual([...item(el, 'tasks').querySelectorAll('label.rc-row')].map((l) => l.textContent), ['Zeta \u00b7 may read tasks', 'Alpha \u00b7 may read tasks', 'Midway \u00b7 may read tasks'])
})

test('Routines (drive 21): \u201cSet up\u201d and \u201cSet up in chat\u201d buttons share one accent', async () => {
  // The two buttons are drawn by the Routines code; the page's own stylesheet is what gives them their colour.
  document.head.innerHTML = ''
  mod.default.register(makeCtx())
  const css = [...document.head.querySelectorAll('style')].map((x) => x.textContent).join('\n')
  const decl = (sel) => { const i = css.indexOf(sel); assert.notEqual(i, -1, sel); return css.slice(css.indexOf('{', i) + 1, css.indexOf('}', i)) }
  const primary = decl('.rc-shell .rc button[data-kind=primary],.rc-shell .rc-idea button{')
  const chat = decl('.rc-shell .rc :is(.rc-chat-idea,.rc-b2-idea) button[aria-expanded]{')
  assert.equal(chat, `${primary};font-weight:600`, 'the same colour, border, fill and weight as the primary \u201cSet up\u201d button')
})

test('TickTick beside the task manager: manual OAuth, explicit lane and consent, disable saved alias', async () => {
  const off = { enabled: false, configured: false, server: null, lane: null }
  let state = off
  const { ctx, el } = await openSetup({ '/providers/state': pstate(view({ legacy: { tasks: ['todoist'], model: null } })),
    '/ticktick': (body, method) => {
      if (method === 'POST') state = { configured: true, enabled: body.enabled, server: body.server, lane: body.lane }
      return state
    } })
  const row = item(el, 'tasks').nextElementSibling
  assert.equal(row.dataset.rc, 'ticktick')
  assert.match(row.textContent, /TickTick/)
  await click(row.querySelector('button'))
  assert.match(row.textContent, /hermes -p ruby mcp login ticktick/)
  assert.match(row.textContent, /docs\/TICKTICK.md/); assert.match(row.textContent, /tasks:read/)
  assert.doesNotMatch(row.textContent, /mcp add|tasks:write/)
  assert.match(row.textContent, /today only/i)
  assert.match(row.textContent, /no writes/i)
  const alias = row.querySelector('input[type=text]'), lane = row.querySelector('select')
  const save = () => row.querySelector('[data-rc=ticktick-save]')
  assert.equal(alias.value, 'ticktick'); assert.equal(lane.value, ''); assert.ok(save().disabled)
  await act(async () => { lane.value = 'business'; lane.dispatchEvent(new window.Event('change', { bubbles: true })) })
  assert.ok(save().disabled)
  const type = async (v) => act(async () => {
    Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set.call(alias, v)
    alias.dispatchEvent(new window.Event('input', { bubbles: true }))
  })
  await type('https://example.invalid'); assert.ok(save().disabled)
  await type('tasks-2'); await click(row.querySelector('input[type=checkbox]'))
  assert.deepEqual(posts(ctx.calls), []); assert.ok(!save().disabled)
  await click(save()); await poll(ctx)
  const on = { configured: true, enabled: true, server: 'tasks-2', lane: 'business' }
  assert.deepEqual(state, on)
  assert.match(row.textContent, /tasks-2/)
  await click(row.querySelector('[data-rc=ticktick-disable]'))
  assert.deepEqual(posts(ctx.calls), [true, false].map(enabled => post('/ticktick', {
    target_profile: 'ruby', enabled, server: 'tasks-2', lane: 'business', consent_today_only: enabled, expected: enabled ? off : on })))
  assert.match(row.textContent, /Off/)
})

test('TickTick: saved selection with missing config is a warning and can be disabled', async () => {
  const { el } = await openSetup({ '/providers/state': pstate(view()),
    '/ticktick': { enabled: true, configured: false, server: 'my-tasks', lane: 'work' } })
  const row = el.querySelector('[data-rc=ticktick]')
  assert.match(row.textContent, /Check setup/)
  assert.ok(!row.querySelector('[data-rc=ticktick-disable]').disabled)
})

test('TickTick: unknown status is not off and cannot grant access', async () => {
  const { el, ctx } = await openSetup({ '/providers/state': pstate(view()), '/ticktick': { enabled: 'false', server: 'sensitive text' } })
  const row = el.querySelector('[data-rc=ticktick]')
  assert.match(row.textContent, /Unknown/); assert.doesNotMatch(row.textContent, /sensitive text/)
  assert.equal(row.querySelector('input'), null); assert.deepEqual(posts(ctx.calls), [])
})
