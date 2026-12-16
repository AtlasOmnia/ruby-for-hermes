// Ruby Controls provider choices (Beta 6 setup6) in jsdom with the host Desktop's own React, plugin.js unmodified.
// The backend is a scripted ctx.rest double that answers exactly the shapes dashboard/plugin_api.py returns for
// /providers/* (tests/test_backend_providers.py proves those against the real host and Ruby's real service).
// Invented data only.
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
// controls11: the privacy10 disclosure (names the provider and endpoint); model options carry both from the host.
const DISCLOSURE = "Choosing 'hosted' sends the prompts Ruby builds from your selected tasks, calendar and messages through Hermes to provider openrouter at Hermes' built-in endpoint for provider openrouter. Ruby treats it as remote: it cannot verify where that endpoint processes requests, even on this computer. Requests may be billed to the provider account Hermes already uses; budgets are set with the model route. Nothing is sent before this confirmation, a different provider or endpoint needs a new one, and disconnecting stops it."
const CODE = '65cb8fa2a47b'
const OPT = {
  tasks: [{ key: 'boardly', features: ['edit', 'read'], location: '' }, { key: 'listy', features: ['read'], location: '' }],
  model: [{ key: 'hosted', features: ['chat'], location: 'cloud', disclosure: DISCLOSURE, confirm_code: CODE, provider: 'openrouter', endpoint: 'hermes:openrouter' },
    { key: 'on-device', features: ['chat'], location: 'local', provider: 'custom', endpoint: 'http://127.0.0.1:8181/v1' }],
  messages: [{ key: 'private-dm', features: ['feedback', 'notify'], location: '' }]
}
const row = (over = {}) => ({ selected: null, state: 'off', changed: [], options: [], ...over })
let fpn = 0
const view = (over = {}) => ({ ok: true, host: 'supplied', roles: { tasks: row(), model: row(), messages: row() },
  legacy: { tasks: [], model: null }, model_permission: null, fingerprint: (fpn++).toString(16).padStart(64, '0'), ...over })
const connected = (roles = {}, over = {}) => view({ roles: { tasks: row({ options: OPT.tasks }), model: row({ options: OPT.model }),
  messages: row({ options: OPT.messages }), ...roles }, ...over })
const pstate = (p) => ({ ok: true, plugin: 'ruby-controls', version: '0.6.0', scope: SCOPE, providers: p })
const intentFor = (body, effects = ['Ruby does the thing.']) => ({ ok: true, intent: 'p'.repeat(40), expires_in_s: 120, op: body.op,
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
const tabs = (el) => [...el.querySelectorAll('[role=tab]')].map((b) => b.textContent.replace(/\d+$/, ''))
const tab = (el, name) => [...el.querySelectorAll('[role=tab]')].find((b) => b.textContent.startsWith(name))
const byText = (el, t) => [...el.querySelectorAll('button')].find((b) => b.textContent.trim() === t)
async function click(n) { await act(async () => { n.dispatchEvent(new window.MouseEvent('click', { bubbles: true })) }); await settle() }
const card = (el, role) => el.querySelector(`[data-rc="provider-${role}"]`)
const btn = (el, role, rc) => card(el, role).querySelector(`[data-rc="provider-${rc}"]`)
const radio = (el, role, key) => card(el, role).querySelector(`input[type=radio][value="${key}"]`)
const writes = (calls) => calls.filter((c) => c.method === 'POST' && c.path.startsWith('/providers/'))
async function openChoices(script, v5 = v5off) {
  const ctx = makeCtx({ '/state': state4, '/v5/state': v5, ...script })
  const { el } = await mount(ctx)
  await click(tab(el, 'Choices'))
  return { ctx, el }
}

test.beforeEach(() => { sdk.host.state.profile.set('ruby'); document.body.innerHTML = '' })

test('a backend without the providers route shows no Choices tab', async () => {
  const ctx = makeCtx({ '/state': state4, '/v5/state': v5on })
  const { el } = await mount(ctx)
  assert.deepEqual(tabs(el), ['Today', 'Goals', 'Ideas', 'Steering', 'Activity'])
  assert.ok(ctx.calls.some((c) => c.path === '/providers/state'))
})

test('Choices sits beside the v5 tabs and only reads until a change is reviewed', async () => {
  const ctx = makeCtx({ '/state': state4, '/v5/state': v5on, '/providers/state': pstate(view()) })
  const { el } = await mount(ctx)
  assert.deepEqual(tabs(el), ['Today', 'Goals', 'Ideas', 'Steering', 'Activity', 'Choices'])
  await click(tab(el, 'Choices'))
  assert.ok(el.querySelector('[aria-label="Ruby Choices"]'))
  assert.equal(card(el, 'almanac'), null, 'older provider views have no Almanac section')
  assert.deepEqual(writes(ctx.calls), [])
})

test('fresh user with none of the owner\u2019s services: three actionable empty states, no sign-in anywhere', async () => {
  const { ctx, el } = await openChoices({ '/providers/state': pstate(view()) })
  for (const [role, noun] of [['tasks', 'task manager'], ['model', 'model route'], ['messages', 'private messaging channel']]) {
    const c = card(el, role)
    assert.equal(c.dataset.state, 'off')
    assert.match(c.textContent, new RegExp(`No reviewed ${noun} is connected in this Hermes profile\\. Connect one in Hermes and it appears here\\. Ruby works without one\\.`))
    assert.equal(btn(el, role, 'review').disabled, true)
    assert.equal(btn(el, role, 'disconnect').disabled, true)
  }
  assert.equal(el.querySelectorAll('input[type=password], input[type=text], input[type=email], textarea').length, 0)
  assert.doesNotMatch(el.textContent, /sign in with|log in|api key|paste/i)
  const lim = el.querySelector('[data-rc="provider-limits"]').textContent
  assert.match(lim, /No sign-in here/)
  assert.match(lim, /never switches to another provider on its own/)
  assert.match(lim, /does not grant Ruby permission/)
  assert.match(lim, /\(label, model and daily limits\).*it does not choose a Hermes account/)
  assert.match(lim, /Ruby treats every Hermes model route as remote, even one on this computer/)
  assert.doesNotMatch(lim, /account, model and daily limits/)
  assert.deepEqual(writes(ctx.calls), [])
})

test('without a Hermes host: saved choices are unverified, nothing can be chosen, disconnect still works', async () => {
  const p = view({ host: 'unavailable', roles: { tasks: row({ selected: 'boardly', state: 'unverified' }), model: row(), messages: row() } })
  const script = { '/providers/state': pstate(p),
    '/providers/intent': (b) => intentFor(b, ['Remove your task manager choice \u2018boardly\u2019. Ruby does not pick another one in its place.']),
    '/providers/commit': (b) => ({ ok: true, op: b.op, role: b.payload.role, result: 'disconnected', removed: ['tasks'], model_permission: 'none' }) }
  const { ctx, el } = await openChoices(script)
  assert.match(el.querySelector('[data-rc="providers-host"]').textContent, /Hermes has not supplied this profile\u2019s connected tools, gateway platforms and model routes/)
  assert.match(card(el, 'tasks').textContent, /Saved as \u2018boardly\u2019, but Hermes has not supplied .* cannot be checked here and is not shown as in use/)
  assert.match(card(el, 'model').textContent, /Hermes has not supplied this profile\u2019s connections, so no model route can be offered here\. You can choose one with the terminal steps above\./)
  const cli = el.querySelector('[data-rc="providers-cli"]')
  assert.equal(cli.querySelector('[data-rc="providers-cli-select-model"]').textContent, mod.PROVIDER_CLI.selectModel)
  assert.match(mod.PROVIDER_CLI.selectModel, / providers select model <key> --confirm-cloud <code>$/)
  assert.match(cli.textContent, /status also shows the provider, the endpoint, the disclosure and its confirmation code/)
  assert.equal(btn(el, 'tasks', 'review').disabled, true)
  assert.equal(btn(el, 'tasks', 'disconnect').disabled, false)
  await click(btn(el, 'tasks', 'disconnect'))
  assert.deepEqual(writes(ctx.calls)[0].body, { target_profile: 'ruby', op: 'disconnect', payload: { role: 'tasks' } })
  const review = el.querySelector('[data-review="disconnect"]')
  assert.match(review.textContent, /Ruby does not pick another one in its place/)
  await click(byText(review, 'Confirm'))
  assert.deepEqual(writes(ctx.calls)[1].body, { target_profile: 'ruby', op: 'disconnect', payload: { role: 'tasks' }, intent: 'p'.repeat(40) })
  assert.match(el.textContent, /Done by Ruby \u2014 task manager disconnected\./)
  assert.equal(ctx.calls.filter((c) => c.path === '/providers/state').length >= 3, true, 're-read after the change')
})

test('choose a task manager: one review, one confirm, never re-sent', async () => {
  let committed = false
  const script = { '/providers/state': () => pstate(committed ? connected({ tasks: row({ selected: 'boardly', state: 'selected', options: OPT.tasks }) }) : connected()),
    '/providers/intent': (b) => intentFor(b, ['Use \u2018boardly\u2019 as your task manager.', 'It may edit tasks, read tasks, and nothing else.']),
    '/providers/commit': (b) => { committed = true; return { ok: true, op: 'select', role: 'tasks', key: 'boardly', result: 'selected' } } }
  const { ctx, el } = await openChoices(script)
  assert.match(card(el, 'tasks').textContent, /Not chosen\. Ruby works without a task manager; choose one below if you want to\./)
  assert.match(card(el, 'tasks').textContent, /boardly · may edit tasks, read tasks/)
  assert.equal(btn(el, 'tasks', 'review').disabled, true, 'nothing picked yet')
  await click(radio(el, 'tasks', 'boardly'))
  assert.equal(btn(el, 'tasks', 'review').textContent, 'Review choice')
  await click(btn(el, 'tasks', 'review'))
  assert.deepEqual(writes(ctx.calls)[0].body, { target_profile: 'ruby', op: 'select', payload: { role: 'tasks', key: 'boardly' } })
  const review = el.querySelector('[data-review="select"]')
  assert.match(review.textContent, /Choose boardly as your task manager/)
  assert.equal(btn(el, 'model', 'review').disabled, true, 'other changes wait while a review is open')
  const confirm = byText(review, 'Confirm')
  await act(async () => {   // a double click inside one event loop turn, before the busy state renders
    confirm.dispatchEvent(new window.MouseEvent('click', { bubbles: true }))
    confirm.dispatchEvent(new window.MouseEvent('click', { bubbles: true }))
  })
  await settle()
  assert.equal(ctx.calls.filter((c) => c.path === '/providers/commit').length, 1)
  assert.match(el.textContent, /Done by Ruby \u2014 task manager set to boardly\./)
  assert.equal(card(el, 'tasks').dataset.state, 'selected')
  assert.match(card(el, 'tasks').querySelector('[data-rc="provider-current"]').textContent, /boardly/)
  await click(radio(el, 'tasks', 'listy'))
  assert.equal(btn(el, 'tasks', 'review').textContent, 'Review change')
})

test('a cloud model shows its disclosure and needs it ticked; the code goes with the review', async () => {
  const script = { '/providers/state': pstate(connected()), '/providers/intent': (b) => intentFor(b, [DISCLOSURE]) }
  const { ctx, el } = await openChoices(script)
  await click(radio(el, 'model', 'on-device'))
  assert.equal(el.querySelector('[data-rc="cloud-disclosure"]'), null, 'local routes have no cloud disclosure')
  assert.match(card(el, 'model').textContent, /hosted · treated as remote · provider openrouter at Hermes\u2019 built-in endpoint for provider openrouter · may answer prompts/)
  assert.match(card(el, 'model').textContent, /on-device · local · provider custom at http:\/\/127\.0\.0\.1:8181\/v1 · may answer prompts/)
  await click(radio(el, 'model', 'hosted'))
  const box = el.querySelector('[data-rc="cloud-disclosure"]')
  assert.ok(box.textContent.includes(DISCLOSURE))
  assert.equal(box.querySelector('[data-rc="model-route"]').textContent, 'Requests go to provider openrouter at Hermes\u2019 built-in endpoint for provider openrouter. Ruby treats this route as remote, even when the endpoint is on this computer, because it cannot verify where requests are processed. Work and local-only items are never sent to it.')
  assert.match(box.textContent, new RegExp(`Confirmation code ${CODE}`))
  assert.equal(btn(el, 'model', 'review').disabled, true, 'not before the disclosure is ticked')
  await click(box.querySelector('[data-rc="cloud-ack"]'))
  assert.equal(btn(el, 'model', 'review').disabled, false)
  await click(btn(el, 'model', 'review'))
  assert.deepEqual(writes(ctx.calls)[0].body.payload, { role: 'model', key: 'hosted', confirm_cloud: CODE })
})

test('a chosen model without its model permission is never shown as active', async () => {
  for (const [perm, re, tone] of [['missing', /Not active yet: Ruby has no model permission for this route, so it does not use it\./, 'warn'],
    ['stale', /Not active: the model permission no longer matches/, 'warn'], ['other_route', /model permission is for a different route \(another provider or endpoint\)/, 'warn'],
    ['outdated', /model permission now names the provider and endpoint/, 'warn'], ['some_new_state', /cannot check the model permission here/, 'warn'],
    ['unverified', /cannot check the model permission here, so this model is not shown as active/, 'warn'],
    ['unreadable', /could not read its model permission, so it does not use this model/, 'bad'],
    ['granted', /Model permission: granted for this exact route/, 'ok'],
    [null, /cannot check the model permission here/, 'warn']]) {
    document.body.innerHTML = ''
    const p = connected({ model: row({ selected: 'on-device', state: 'selected', options: OPT.model }) }, { model_permission: perm })
    const { el } = await openChoices({ '/providers/state': pstate(p) })
    const note = card(el, 'model').querySelector('[data-rc="model-permission"]')
    assert.match(note.textContent, re, String(perm))
    assert.equal(note.dataset.tone, tone)
    if (perm !== 'granted') {
      assert.doesNotMatch(card(el, 'model').textContent, /Ruby may use|permission: granted/)
      assert.match(card(el, 'model').textContent, /Ruby uses \u2018on-device\u2019 only once its model permission covers this exact route/)
    } else assert.match(card(el, 'model').textContent, /Ruby may use \u2018on-device\u2019 within the rights shown below/)
  }
})

test('unavailable, changed and reconfirm states explain the one step and never switch on their own', async () => {
  const p = connected({
    tasks: row({ selected: 'boardly', state: 'unavailable', options: [OPT.tasks[1]] }),
    model: row({ selected: 'hosted', state: 'changed', changed: ['binding', 'location'], options: OPT.model }),
    messages: row({ selected: 'private-dm', state: 'needs_confirmation', options: OPT.messages }) })
  const { el } = await openChoices({ '/providers/state': pstate(p) })
  assert.match(card(el, 'tasks').textContent, /\u2018boardly\u2019 is no longer available in this Hermes profile, so Ruby does not use it\. Reconnect it in Hermes, or choose another one or disconnect it here\. Ruby will not switch on its own\./)
  assert.equal(radio(el, 'tasks', 'listy').checked, false, 'nothing is pre-picked')
  assert.match(card(el, 'model').textContent, /changed in Hermes since you chose it \(what it connects to, where it runs\), so Ruby does not use it/)
  assert.match(card(el, 'model').textContent, /For a model route this means its provider or endpoint changed: your earlier confirmation and model permission do not cover the new one\./)
  assert.equal(card(el, 'model').querySelector('[data-rc="provider-current"]').textContent, 'hosted', 'what the alias is bound to now is not shown as the choice')
  assert.doesNotMatch(card(el, 'tasks').textContent, /provider/, 'task options name no provider route')
  assert.equal(card(el, 'model').querySelector('[data-rc="model-permission"]'), null)
  assert.match(card(el, 'messages').textContent, /changed, so Ruby does not use it until you read and confirm the new one/)
  for (const r of ['tasks', 'model', 'messages']) assert.equal(btn(el, r, 'disconnect').disabled, false)
})

test('earlier settings are named and left alone', async () => {
  const p = connected({}, { legacy: { tasks: ['todoist'], model: 'llama.cpp' } })
  const { el } = await openChoices({ '/providers/state': pstate(p) })
  assert.match(el.querySelector('[data-rc="legacy-tasks"]').textContent, /Earlier setup found: Todoist collector settings\. It is kept as it is; this page does not read its credentials or change it\./)
  assert.match(el.querySelector('[data-rc="legacy-model"]').textContent, /a local model server \(llama\.cpp\) \(router\.json\)\. It is kept as it is/)
  assert.match(el.querySelector('[data-rc="legacy-messages"]').textContent, /earlier delivery settings stay where they are/)
})

test('refusals are explained and change nothing', async () => {
  for (const [code, re] of [['contract_mismatch', /do not match the version Ruby Controls trusts/], ['needs_providers', /no provider choices yet/],
    ['invalid_settings', /providers\.json\) are damaged.*disconnect all/], ['checkout_group_writable', /can be changed by other users/],
    ['strange_new_code', /Not available \(strange_new_code\)/]]) {
    document.body.innerHTML = ''
    const { ctx, el } = await openChoices({ '/providers/state': pstate({ ok: false, code }) })
    assert.match(el.querySelector('[data-rc="providers-unavailable"]').textContent, re)
    assert.equal(el.querySelectorAll('[data-rc="provider-review"]').length, 0)
    assert.deepEqual(writes(ctx.calls), [])
  }
  document.body.innerHTML = ''
  const { el } = await openChoices({ '/providers/state': pstate(connected()),
    '/providers/intent': httpErr(409, { ok: false, code: 'confirm_cloud_mismatch' }) })
  await click(radio(el, 'model', 'hosted'))
  await click(el.querySelector('[data-rc="cloud-ack"]'))
  await click(btn(el, 'model', 'review'))
  assert.match(el.textContent, /Not reviewed: The cloud disclosure changed since you read it/)
  assert.equal(el.querySelector('[data-review]'), null)
})

test('options are never choosable unless Hermes supplied them, whatever the view says', async () => {
  for (const hostState of ['unavailable', 'error']) {
    document.body.innerHTML = ''
    const { ctx, el } = await openChoices({ '/providers/state': pstate(connected({}, { host: hostState })) })
    await click(radio(el, 'tasks', 'boardly'))
    assert.equal(btn(el, 'tasks', 'review').disabled, true, hostState)
    await click(btn(el, 'tasks', 'review'))
    assert.deepEqual(writes(ctx.calls), [])
  }
})

test('a host error offers nothing; a malformed view changes nothing', async () => {
  const { el } = await openChoices({ '/providers/state': pstate(view({ host: 'error' })) })
  assert.match(el.querySelector('[data-rc="providers-host"]').textContent, /Hermes could not supply this profile\u2019s connected tools/)
  assert.match(card(el, 'tasks').textContent, /Hermes could not supply this profile\u2019s connections/)
  document.body.innerHTML = ''
  const { el: el2 } = await openChoices({ '/providers/state': pstate({ ok: true, host: 'supplied', roles: { tasks: row() } }) })
  assert.ok(el2.querySelector('[data-rc="providers-unreadable"]'))
})

test('a review is withdrawn when Ruby or Hermes changes underneath it, and when Ruby stops answering', async () => {
  let n = 0
  const script = { '/providers/state': () => { n += 1; return n <= 3 ? pstate(connected()) : httpErr(503, { detail: 'down' }) },
    '/providers/intent': (b) => intentFor(b) }
  const { ctx, el } = await openChoices(script)
  await click(radio(el, 'tasks', 'boardly'))
  await click(btn(el, 'tasks', 'review'))
  assert.ok(el.querySelector('[data-review="select"]'))
  await act(async () => { await ctx.poll() }); await settle()   // a fresh view (new fingerprint): the review goes
  assert.equal(el.querySelector('[data-review]'), null)
  assert.match(el.textContent, /changed in Ruby or Hermes since you reviewed this/)
  await act(async () => { await ctx.poll() }); await settle()   // the next poll fails: stale, changes paused
  assert.match(el.querySelector('[data-rc="stale"]').textContent, /could not refresh provider choices/)
  assert.equal(btn(el, 'tasks', 'disconnect').disabled, true)
  assert.equal(ctx.calls.filter((c) => c.path === '/providers/commit').length, 0)
})

const sourceState = (enabled = false, block = null) => ({ enabled, block })
const almanac = (sources = {}, availability = 'detected') => ({ availability, sources: {
  calendar: sourceState(), reminders: sourceState(), travel: sourceState(false, 'needs_calendar'), ...sources
} })
const sourceRow = (el, source) => el.querySelector(`[data-rc="almanac-${source}"]`)
const sourceButton = (el, source) => sourceRow(el, source).querySelector('button')

test('Almanac describes later reads without checking access or fetching personal data', async () => {
  const { ctx, el } = await openChoices({ '/providers/state': pstate(view({ almanac: almanac() })) })
  const text = card(el, 'almanac').textContent
  for (const re of [/detected/, /Access not checked/, /macOS permission/, /Read-only/, /default to WORK/,
    /keeps other setups intact/, /new Almanac selections in Choices, Ruby does not fall back/, /event titles, times and locations/,
    /reminder titles, lists and due dates/, /locations may be sent to Apple Maps/]) assert.match(text, re)
  const plain = await openChoices({ '/providers/state': pstate(view()) })
  assert.deepEqual(ctx.calls, plain.ctx.calls, 'no extra requests for Almanac')
})

test('Almanac enables each source only after review and refreshes the saved setting', async () => {
  for (const source of ['calendar', 'reminders', 'travel']) {
    let saved = false
    const { ctx, el } = await openChoices({
      '/providers/state': () => pstate(connected({}, { almanac: almanac({
        calendar: sourceState(source === 'travel'), [source]: sourceState(saved)
      }) })),
      '/providers/intent': (b) => intentFor(b, ['Synthetic source effect.']),
      '/providers/commit': () => { saved = true; return { ok: true, op: 'almanac' } }
    })
    await click(sourceButton(el, source))
    const body = { target_profile: 'ruby', op: 'almanac', payload: { source, enabled: true } }
    assert.deepEqual(writes(ctx.calls), [{ path: '/providers/intent', method: 'POST', body }])
    const review = el.querySelector('[data-review="almanac"]')
    assert.match(review.textContent, /Synthetic source effect/)
    assert.equal(radio(el, 'tasks', 'boardly').disabled, true)
    assert.equal(sourceButton(el, 'reminders').disabled, true)
    await click(byText(review, 'Confirm'))
    assert.deepEqual(writes(ctx.calls).slice(1), [{ path: '/providers/commit', method: 'POST', body: { ...body, intent: 'p'.repeat(40) } }])
    assert.match(sourceButton(el, source).textContent, /Disconnect/)
    assert.match(sourceRow(el, source).textContent, /Enabled/)
  }
})

test('Almanac explains enable refusals and does not send a blocked review', async () => {
  for (const [source, code, reason] of [
    ['calendar', 'calendar_conflict', /Hermes calendar/], ['reminders', 'tasks_conflict', /Todoist.*saved task choice.*on hold/],
    ['travel', 'needs_calendar', /Enable Almanac Calendar first/], ['travel', 'legacy_travel', /manual travel setup has an OSRM fallback/],
    ['calendar', 'settings_invalid', /current settings/], ['calendar', 'unavailable', /unavailable/],
    ['reminders', 'demo', /demo mode/], ['calendar', 'future_code', /unavailable/]
  ]) {
    const p = view({ almanac: almanac({ [source]: sourceState(false, code) }) })
    const { ctx, el } = await openChoices({ '/providers/state': pstate(p) })
    assert.match(sourceRow(el, source).textContent, reason)
    if (code === 'settings_invalid') assert.match(sourceRow(el, source).textContent, /Unknown/)
    assert.equal(sourceButton(el, source).disabled, true)
    await click(sourceButton(el, source))
    assert.deepEqual(writes(ctx.calls), [])
  }
})

test('Almanac allows removal even when unavailable; Calendar discloses Travel before confirmation', async () => {
  for (const [availability, reason] of [['absent', /not found/], ['custom', /custom Almanac/],
    ['unsupported', /not supported/], ['unavailable', /could not check/]]) {
    const p = view({ host: 'unavailable', almanac: almanac({ calendar: sourceState(true, 'unavailable'),
      travel: sourceState(true, 'legacy_travel'), reminders: sourceState(false, 'unavailable') }, availability) })
    const { ctx, el } = await openChoices({ '/providers/state': pstate(p), '/providers/intent': (b) => intentFor(b),
      '/providers/commit': () => ({ ok: true, op: 'almanac' }) })
    assert.match(card(el, 'almanac').textContent, reason)
    assert.equal(sourceButton(el, 'reminders').disabled, true)
    assert.match(sourceRow(el, 'calendar').textContent, /also turns off Almanac Travel/)
    await click(sourceButton(el, 'travel'))
    await click(byText(el.querySelector('[data-review="almanac"]'), 'Cancel'))
    assert.deepEqual(writes(ctx.calls).map(c => c.body.payload), [{ source: 'travel', enabled: false }])
    await click(sourceButton(el, 'calendar'))
    const review = el.querySelector('[data-review="almanac"]')
    assert.match(review.textContent, /Disconnect Almanac Calendar and turn off Almanac Travel/)
    await click(byText(review, 'Confirm'))
    assert.deepEqual(writes(ctx.calls)[2].body, { target_profile: 'ruby', op: 'almanac',
      payload: { source: 'calendar', enabled: false }, intent: 'p'.repeat(40) })
  }
})

test('Almanac shows existing fallback and a possible task hold without blocking disconnect', async () => {
  const p = connected({ tasks: row({ selected: 'boardly', state: 'selected', options: OPT.tasks }) }, {
    almanac: almanac({ calendar: sourceState(true), reminders: sourceState(true, 'tasks_conflict'), travel: sourceState(true, 'legacy_travel') })
  })
  const { ctx, el } = await openChoices({ '/providers/state': pstate(p), '/providers/intent': (b) => intentFor(b) })
  assert.match(card(el, 'tasks').textContent, /Disconnecting a Hermes task manager puts older task sources on hold until you explicitly re-enable them/)
  assert.match(sourceRow(el, 'travel').textContent, /manual travel setup has an OSRM fallback/)
  assert.match(sourceRow(el, 'reminders').textContent, /Configured.*saved Hermes task choice may be holding Reminders/)
  await click(sourceButton(el, 'reminders'))
  assert.deepEqual(writes(ctx.calls)[0].body, { target_profile: 'ruby', op: 'almanac', payload: { source: 'reminders', enabled: false } })
  await click(byText(el.querySelector('[data-review="almanac"]'), 'Cancel'))
})

test('another profile never reads provider choices', async () => {
  sdk.host.state.profile.set('assistant')
  const ctx = makeCtx({ '/state': state4, '/v5/state': v5on, '/providers/state': pstate(view()) })
  await mount(ctx)
  assert.equal(ctx.calls.filter((c) => c.path === '/providers/state').length, 0)
})
