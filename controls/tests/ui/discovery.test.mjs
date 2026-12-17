// Ruby Controls · controls8: the Choices tab with Hermes Kanban discovered by the backend's built-in profile host
// (no set_provider_host), in jsdom with the host Desktop's own React, plugin.js unmodified.
// The /providers/* replies below are the REAL replies of dashboard/plugin_api.py against the real Hermes host app, the
// real installed Hermes registry and Kanban toolset gate and Ruby's real provider service, captured by
// tests/test_backend_discovery.py (synthetic root; evidence-controls8/discovery-views.json), copied verbatim.
// controls11 adds the model replies of the same test file (evidence-controls11/discovery-views-*.json).
// The view fingerprints are deterministic (the same in every run); the intent nonce is random and single-use, so it is
// one run's (r3). Invented data only.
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

// ---- captured real replies (tests/test_backend_discovery.py) ----
const off = { changed: [], options: [], selected: null, state: 'off' }
const KANBAN = { features: ['read'], key: 'hermes_kanban', location: '' }
const real = (host, tasks, fingerprint) => ({ ok: true, plugin: 'ruby-controls', version: '0.6.0', scope: SCOPE,
  providers: { fingerprint, host, legacy: { model: null, tasks: [] }, model_permission: null, ok: true,
    roles: { messages: off, model: off, tasks } } })
const REAL = {
  kanban_offered: real('supplied', { ...off, options: [KANBAN] }, '9babf4574990a407ad55ed040b88375de5eb328e809e26d0a9bcfac898eb3992'),
  kanban_selected: real('supplied', { changed: [], options: [KANBAN], selected: 'hermes_kanban', state: 'selected' }, 'bc39a63997f02fad698c6be57b8e26282702ca41b4828a69e43eb2090a1de40d'),
  kanban_revoked: real('supplied', { changed: [], options: [], selected: 'hermes_kanban', state: 'unavailable' }, 'e6d0afae5582fb8bda1fdaf817481b9ad1565c33d31534c47a7f10911ff6fe95'),
  toolset_off: real('supplied', off, 'afba93dd5629bba4ebdcf77375f6e8d31fc34e31a3c7ba0d03e3bc0a6d34db56'),
  host_error: real('error', off, '0d82cffc4b6f1dfe3751cda9187b05ab43604d91d01e643f12663393743f0930'),
  no_host_module: real('unavailable', off, 'cc42c9ee122c0e944a2aa487d3af44cf9eae374729ed6a279bd7e33fb9fd9807'),
  kanban_intent: { effects: ['Use \u2018hermes_kanban\u2019 as your task manager.', 'It may read tasks, and nothing else.',
    'Ruby reuses what Hermes already authorized: nothing here signs in or stores a credential. Ruby checks the account, recipient, cost and content again each time, and never switches to another task manager on its own.'],
  expires_in_s: 120.0, intent: 'a8516ab5f9PJd-72BcqoUPHwCxHP_R-XvkNo-owx', ok: true, op: 'select', payload: { key: 'hermes_kanban', role: 'tasks' }, target_profile: 'ruby' },
  kanban_commit: { key: 'hermes_kanban', ok: true, op: 'select', result: 'selected', role: 'tasks' }
}

// ---- controls11: captured real replies for a model route from this profile's config.yaml (custom provider on a
// loopback endpoint), through the pinned child host (tests/test_backend_discovery.py, evidence-controls11), verbatim ----
const MODEL = {
  model_offered: {"ok": true, "plugin": "ruby-controls", "providers": {"fingerprint": "09bf18b7b457a8276838f0683ca775b71b668ce07ada758e8240dc03e92fab33", "host": "supplied", "legacy": {"model": null, "tasks": []}, "model_permission": null, "ok": true, "roles": {"messages": {"changed": [], "options": [], "selected": null, "state": "off"}, "model": {"changed": [], "options": [{"confirm_code": "ec9417ecdefc", "disclosure": "Choosing 'hermes-cloud' sends the prompts Ruby builds from your selected tasks, calendar and messages through Hermes to provider custom at http://127.0.0.1:9/v1. Ruby treats it as remote: it cannot verify where that endpoint processes requests, even on this computer. Requests may be billed to the provider account Hermes already uses; budgets are set with the model route. Nothing is sent before this confirmation, a different provider or endpoint needs a new one, and disconnecting stops it.", "endpoint": "http://127.0.0.1:9/v1", "features": ["chat"], "key": "hermes-cloud", "location": "cloud", "provider": "custom"}], "selected": null, "state": "off"}, "tasks": {"changed": [], "options": [], "selected": null, "state": "off"}}}, "scope": {"profile": "ruby", "state": "ruby", "target": "ruby"}, "version": "0.6.0"},
  model_intent: {"effects": ["Use \u2018hermes-cloud\u2019 as your model route.", "It may answer prompts, and nothing else.", "Choosing 'hermes-cloud' sends the prompts Ruby builds from your selected tasks, calendar and messages through Hermes to provider custom at http://127.0.0.1:9/v1. Ruby treats it as remote: it cannot verify where that endpoint processes requests, even on this computer. Requests may be billed to the provider account Hermes already uses; budgets are set with the model route. Nothing is sent before this confirmation, a different provider or endpoint needs a new one, and disconnecting stops it.", "You confirmed this disclosure (code ec9417ecdefc). A different provider or endpoint behind \u2018hermes-cloud\u2019 needs a new confirmation; Ruby never uses another route in its place.", "Choosing a model does not give Ruby permission to use it. Ruby uses a model only with its model permission for this exact provider and endpoint (label, model and daily limits), which this page does not grant. The label is kept in Ruby only; it does not choose a Hermes account.", "Ruby reuses what Hermes already authorized: nothing here signs in or stores a credential. Ruby checks the account, recipient, cost and content again each time, and never switches to another model route on its own."], "expires_in_s": 120.0, "intent": "fc624cc9DGGfukKzoLiBTz_jf0tyjsDnqI4o1e4w", "ok": true, "op": "select", "payload": {"confirm_cloud": "ec9417ecdefc", "key": "hermes-cloud", "role": "model"}, "target_profile": "ruby"},
  model_selected: {"ok": true, "plugin": "ruby-controls", "providers": {"fingerprint": "c2171b2b342d7e76c00169c07ed10d62b3f331f63c52b664fcc1f71ce9d06a84", "host": "supplied", "legacy": {"model": null, "tasks": []}, "model_permission": "missing", "ok": true, "roles": {"messages": {"changed": [], "options": [], "selected": null, "state": "off"}, "model": {"changed": [], "options": [{"confirm_code": "ec9417ecdefc", "disclosure": "Choosing 'hermes-cloud' sends the prompts Ruby builds from your selected tasks, calendar and messages through Hermes to provider custom at http://127.0.0.1:9/v1. Ruby treats it as remote: it cannot verify where that endpoint processes requests, even on this computer. Requests may be billed to the provider account Hermes already uses; budgets are set with the model route. Nothing is sent before this confirmation, a different provider or endpoint needs a new one, and disconnecting stops it.", "endpoint": "http://127.0.0.1:9/v1", "features": ["chat"], "key": "hermes-cloud", "location": "cloud", "provider": "custom"}], "selected": "hermes-cloud", "state": "selected"}, "tasks": {"changed": [], "options": [], "selected": null, "state": "off"}}}, "scope": {"profile": "ruby", "state": "ruby", "target": "ruby"}, "version": "0.6.0"},
  model_granted: {"ok": true, "plugin": "ruby-controls", "providers": {"fingerprint": "5d7fcebb1ba9901ba5cd7f5b114f6688f11bab0e87f9db62b268c4492857d519", "host": "supplied", "legacy": {"model": "hermes", "tasks": []}, "model_permission": "granted", "ok": true, "roles": {"messages": {"changed": [], "options": [], "selected": null, "state": "off"}, "model": {"changed": [], "options": [{"confirm_code": "ec9417ecdefc", "disclosure": "Choosing 'hermes-cloud' sends the prompts Ruby builds from your selected tasks, calendar and messages through Hermes to provider custom at http://127.0.0.1:9/v1. Ruby treats it as remote: it cannot verify where that endpoint processes requests, even on this computer. Requests may be billed to the provider account Hermes already uses; budgets are set with the model route. Nothing is sent before this confirmation, a different provider or endpoint needs a new one, and disconnecting stops it.", "endpoint": "http://127.0.0.1:9/v1", "features": ["chat"], "key": "hermes-cloud", "location": "cloud", "provider": "custom"}], "selected": "hermes-cloud", "state": "selected"}, "tasks": {"changed": [], "options": [], "selected": null, "state": "off"}}}, "scope": {"profile": "ruby", "state": "ruby", "target": "ruby"}, "version": "0.6.0"},
  model_moved: {"ok": true, "plugin": "ruby-controls", "providers": {"fingerprint": "31db6f26f99689731f3e080b5cacaf57d140394ecf2dc99981da136d70c3759c", "host": "supplied", "legacy": {"model": "hermes", "tasks": []}, "model_permission": null, "ok": true, "roles": {"messages": {"changed": [], "options": [], "selected": null, "state": "off"}, "model": {"changed": ["binding"], "options": [{"confirm_code": "8c735d80722b", "disclosure": "Choosing 'hermes-cloud' sends the prompts Ruby builds from your selected tasks, calendar and messages through Hermes to provider custom at http://127.0.0.1:10/v1. Ruby treats it as remote: it cannot verify where that endpoint processes requests, even on this computer. Requests may be billed to the provider account Hermes already uses; budgets are set with the model route. Nothing is sent before this confirmation, a different provider or endpoint needs a new one, and disconnecting stops it.", "endpoint": "http://127.0.0.1:10/v1", "features": ["chat"], "key": "hermes-cloud", "location": "cloud", "provider": "custom"}], "selected": "hermes-cloud", "state": "changed"}, "tasks": {"changed": [], "options": [], "selected": null, "state": "off"}}}, "scope": {"profile": "ruby", "state": "ruby", "target": "ruby"}, "version": "0.6.0"},
  model_moved_reselected: {"ok": true, "plugin": "ruby-controls", "providers": {"fingerprint": "bf7be4f68ef12652417e747743ffe86bdb2dcf535979e30bb89f693db5105621", "host": "supplied", "legacy": {"model": "hermes", "tasks": []}, "model_permission": "other_route", "ok": true, "roles": {"messages": {"changed": [], "options": [], "selected": null, "state": "off"}, "model": {"changed": [], "options": [{"confirm_code": "8c735d80722b", "disclosure": "Choosing 'hermes-cloud' sends the prompts Ruby builds from your selected tasks, calendar and messages through Hermes to provider custom at http://127.0.0.1:10/v1. Ruby treats it as remote: it cannot verify where that endpoint processes requests, even on this computer. Requests may be billed to the provider account Hermes already uses; budgets are set with the model route. Nothing is sent before this confirmation, a different provider or endpoint needs a new one, and disconnecting stops it.", "endpoint": "http://127.0.0.1:10/v1", "features": ["chat"], "key": "hermes-cloud", "location": "cloud", "provider": "custom"}], "selected": "hermes-cloud", "state": "selected"}, "tasks": {"changed": [], "options": [], "selected": null, "state": "off"}}}, "scope": {"profile": "ruby", "state": "ruby", "target": "ruby"}, "version": "0.6.0"},
}
const MODEL_A = 'http://127.0.0.1:9/v1'
const MODEL_B = 'http://127.0.0.1:10/v1'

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
async function click(n) { await act(async () => { n.dispatchEvent(new window.MouseEvent('click', { bubbles: true })) }); await settle() }
const card = (el, role) => el.querySelector(`[data-rc="provider-${role}"]`)
const btn = (el, role, rc) => card(el, role).querySelector(`[data-rc="provider-${rc}"]`)
const radio = (el, role, key) => card(el, role).querySelector(`input[type=radio][value="${key}"]`)
const writes = (calls) => calls.filter((c) => c.method === 'POST' && c.path.startsWith('/providers/'))
// Beta 7: the options and the Review / Disconnect buttons are in the picker each row opens with its Change button.
async function openPicker(el, role) { const b = btn(el, role, 'change'); if (b.getAttribute('aria-expanded') !== 'true') await click(b) }
// Ruby's review opens inside the row that asked (uiConfirm, data-rc="confirm-provider-<op>").
const reviewOf = (el, op) => el.querySelector(`[data-rc="confirm-provider-${op}"]`)
async function openChoices(script) {
  const ctx = makeCtx({ '/state': state4, '/v5/state': v5off, ...script })
  const { el } = await mount(ctx)
  await nav.openPlace(el, 'setup')
  return { ctx, el }
}

test.beforeEach(() => { sdk.host.state.profile.set('ruby'); document.body.innerHTML = '' })

test('discovered Hermes Kanban is offered and chosen with one review and one confirm', async () => {
  let committed = false
  const { ctx, el } = await openChoices({
    '/providers/state': () => committed ? REAL.kanban_selected : REAL.kanban_offered,
    '/providers/intent': () => REAL.kanban_intent,
    '/providers/commit': () => { committed = true; return REAL.kanban_commit } })
  assert.equal(el.querySelector('[data-rc="providers-host"]'), null, 'Hermes supplied the inventory')
  assert.equal(el.querySelector('[data-rc="providers-cli"]'), null, 'no command-line fallback while discovery works')
  assert.equal(el.querySelector('[data-rc="provider-example"]'), null, 'no example once something is connected')
  await openPicker(el, 'tasks')
  assert.match(card(el, 'tasks').textContent, /Already connected in Hermes \(1\)/)
  assert.equal(radio(el, 'tasks', 'hermes_kanban').closest('label').textContent, 'Hermes Kanban · may read tasks')
  assert.match(card(el, 'tasks').querySelector('[data-rc="provider-tech"]').textContent, /hermes_kanban · may read tasks/)
  assert.doesNotMatch(el.textContent, /kanban_list/)
  await click(radio(el, 'tasks', 'hermes_kanban'))
  await click(btn(el, 'tasks', 'review'))
  assert.deepEqual(writes(ctx.calls)[0].body, { target_profile: 'ruby', op: 'select', payload: { role: 'tasks', key: 'hermes_kanban' } })
  const review = reviewOf(el, 'select')
  assert.ok(card(el, 'tasks').contains(review), 'the review is in the row that asked')
  assert.match(review.textContent, /To-do list: use Hermes Kanban/)
  assert.match(review.textContent, /It may read tasks, and nothing else\./)
  await click(byText(review, 'Confirm'))
  assert.deepEqual(writes(ctx.calls)[1].body, { target_profile: 'ruby', op: 'select', payload: { role: 'tasks', key: 'hermes_kanban' },
    intent: REAL.kanban_intent.intent })
  assert.equal(writes(ctx.calls).length, 2)
  assert.match(el.textContent, /Done by Ruby \u2014 To-do list is now Hermes Kanban\./)
  assert.equal(card(el, 'tasks').dataset.state, 'selected')
  assert.equal(card(el, 'tasks').querySelector('[data-rc="provider-state"]').textContent, 'Hermes Kanban')
  assert.equal(card(el, 'tasks').querySelector('[data-rc="provider-explain"]').textContent, 'Ruby may use it to read tasks.')
})

test('turned off in Hermes: the saved Kanban choice is unavailable and nothing else is picked', async () => {
  const { ctx, el } = await openChoices({ '/providers/state': REAL.kanban_revoked })
  assert.equal(card(el, 'tasks').dataset.state, 'unavailable')
  assert.match(card(el, 'tasks').textContent, /Hermes Kanban is no longer available in Hermes, so Ruby does not use it\./)
  await openPicker(el, 'tasks')
  assert.equal(card(el, 'tasks').querySelectorAll('input').length, 0, 'nothing else is offered, so nothing else can be picked')
  assert.equal(btn(el, 'tasks', 'review').disabled, true)
  assert.equal(btn(el, 'tasks', 'disconnect').disabled, false)
  assert.deepEqual(writes(ctx.calls), [])
})

test('toolset off: the tasks card names the missing Hermes setting as an example; other roles stay plain', async () => {
  const { el } = await openChoices({ '/providers/state': REAL.toolset_off })
  const ex = el.querySelectorAll('[data-rc="provider-example"]')
  assert.equal(ex.length, 1)
  assert.ok(card(el, 'tasks').contains(ex[0]))
  assert.equal(ex[0].textContent, mod.PROVIDER_TASKS_EXAMPLE)
  assert.match(ex[0].textContent, /kanban toolset turned on in Hermes/)
  assert.equal(el.querySelector('[data-rc="providers-cli"]'), null)
})

for (const [name, view, host] of [['older Ruby without the host module', 'no_host_module', /Hermes has not told Ruby Controls what is connected/],
  ['host refused or not the reviewed version', 'host_error', /Hermes could not tell Ruby Controls what is connected just now/]]) {
  test(`${name}: nothing can be chosen here, and the tested command-line fallback is shown`, async () => {
    const { ctx, el } = await openChoices({ '/providers/state': REAL[view] })
    assert.match(el.querySelector('[data-rc="providers-host"]').textContent, host)
    const cli = el.querySelector('[data-rc="providers-cli"]')
    assert.ok(cli, 'fallback shown')
    assert.equal(cli.querySelector('[data-rc="providers-cli-status"]').textContent, mod.PROVIDER_CLI.status)
    assert.equal(cli.querySelector('[data-rc="providers-cli-select"]').textContent, mod.PROVIDER_CLI.select)
    // The exact command shape tests/test_backend_discovery.py runs: profile home, Hermes on PYTHONPATH, Hermes' Python.
    for (const c of Object.values(mod.PROVIDER_CLI)) {
      assert.match(c, /^HERMES_HOME=~\/\.hermes\/profiles\/ruby PYTHONPATH=~\/\.hermes\/hermes-agent ~\/\.hermes\/hermes-agent\/venv\/bin\/python rubyctl\.py providers /)
    }
    assert.match(mod.PROVIDER_CLI.select, / providers select tasks <key>$/)
    assert.equal(el.querySelector('[data-rc="provider-example"]'), null)
    await openPicker(el, 'tasks')
    assert.equal(btn(el, 'tasks', 'review').disabled, true)
    assert.equal(el.querySelectorAll('input[type=password], input[type=text], textarea').length, 0)
    assert.deepEqual(writes(ctx.calls), [])
  })
}


// ---------- controls11: the model route names its actual provider and endpoint, end to end ----------

test('a discovered Hermes model shows its actual provider and endpoint, treated as remote, and the code goes with the review', async () => {
  let committed = false
  const { ctx, el } = await openChoices({
    '/providers/state': () => committed ? MODEL.model_selected : MODEL.model_offered,
    '/providers/intent': () => MODEL.model_intent,
    '/providers/commit': () => { committed = true; return { ok: true, op: 'select', role: 'model', key: 'hermes-cloud', result: 'selected' } } })
  const c = card(el, 'model')
  await openPicker(el, 'model')
  assert.match(c.textContent, /Already connected in Hermes \(1\)/)
  assert.match(c.querySelector('[data-rc="provider-tech"]').textContent, new RegExp(`hermes-cloud · treated as remote · provider custom at ${MODEL_A.replace(/[.]/g, '\\.')} · may answer prompts`))
  assert.equal(radio(el, 'model', 'hermes-cloud').closest('label').textContent, 'Hermes Cloud · handled as a cloud service · may answer prompts')
  assert.doesNotMatch(c.textContent, /· local/, 'no Hermes route is offered as local')
  await click(radio(el, 'model', 'hermes-cloud'))
  const route = c.querySelector('[data-rc="model-route"]')
  assert.equal(route.textContent, `Requests go to provider custom at ${MODEL_A}. Ruby treats this route as remote, even when the endpoint is on this computer, because it cannot verify where requests are processed. Work and local-only items are never sent to it.`)
  const code = MODEL.model_offered.providers.roles.model.options[0].confirm_code
  assert.ok(c.querySelector('[data-rc="cloud-disclosure"]').textContent.includes(MODEL.model_offered.providers.roles.model.options[0].disclosure))
  assert.equal(btn(el, 'model', 'review').disabled, true, 'not before the disclosure is ticked')
  await click(c.querySelector('[data-rc="cloud-ack"]'))
  await click(btn(el, 'model', 'review'))
  assert.deepEqual(writes(ctx.calls)[0].body, { target_profile: 'ruby', op: 'select', payload: { role: 'model', key: 'hermes-cloud', confirm_cloud: code } })
  const review = reviewOf(el, 'select')
  assert.ok(c.contains(review), 'the review is in the row that asked')
  assert.match(review.textContent, /through Hermes to provider custom at http:\/\/127\.0\.0\.1:9\/v1\. Ruby treats it as remote/)
  assert.match(review.textContent, /\(label, model and daily limits\)/)
  assert.doesNotMatch(review.textContent, /account, model and daily limits/)
  await click(byText(review, 'Confirm'))
  assert.equal(writes(ctx.calls).length, 2)
  const after = card(el, 'model')
  assert.equal(after.dataset.state, 'selected')
  assert.match(after.querySelector('[data-rc="provider-current"]').textContent, /provider custom at http:\/\/127\.0\.0\.1:9\/v1/)
  assert.match(after.querySelector('[data-rc="model-permission"]').textContent, /Not active yet/)
  const how = after.querySelector('[data-rc="model-permission-how"]').textContent
  assert.match(how, /permit model hermes-cloud --label \u2026 --model \u2026 --scope judge --daily-requests \u2026 --daily-tokens \u2026 --daily-cost-usd \u2026 --reserve-usd \u2026\u201d/)
  assert.match(how, /it is not a Hermes auth profile and is not sent/)
  assert.doesNotMatch(how, /--auth-profile/)
})

test('granted for this endpoint shows active; the same endpoint shown in the choice', async () => {
  const { el } = await openChoices({ '/providers/state': MODEL.model_granted })
  const c = card(el, 'model')
  assert.match(c.querySelector('[data-rc="model-permission"]').textContent, /granted for this exact route/)
  const pill = c.querySelector('[data-rc="provider-state"]')
  assert.deepEqual([pill.textContent, pill.dataset.tone], ['Hermes Cloud', 'ok'], 'named as in use only with its permission')
  assert.equal(c.querySelector('[data-rc="model-permission-how"]'), null)
})

test('the endpoint moved in Hermes: the choice is stale, the old confirmation does not carry over, nothing else is used', async () => {
  const { ctx, el } = await openChoices({ '/providers/state': MODEL.model_moved })
  const c = card(el, 'model')
  assert.equal(c.dataset.state, 'changed')
  assert.match(c.textContent, /changed in Hermes since you chose it \(what it connects to\), so Ruby does not use it/)
  assert.match(c.textContent, /its provider or endpoint changed: your earlier confirmation and model permission do not cover the new one/)
  assert.equal(c.querySelector('[data-rc="model-permission"]'), null, 'no permission state for a stale choice')
  assert.equal(c.querySelector('[data-rc="provider-current"]').textContent, 'hermes-cloud', 'the new endpoint is not shown as the choice')
  assert.doesNotMatch(c.textContent, /127\.0\.0\.1:10/, 'the row does not name the new endpoint until the options are opened')
  await openPicker(el, 'model')
  assert.match(c.textContent, new RegExp(`provider custom at ${MODEL_B.replace(/[.]/g, '\\.')}`))
  await click(radio(el, 'model', 'hermes-cloud'))
  assert.equal(c.querySelector('[data-rc="cloud-ack"]').checked, false, 'nothing is pre-confirmed')
  assert.equal(btn(el, 'model', 'review').disabled, true)
  assert.match(c.querySelector('[data-rc="model-route"]').textContent, /provider custom at http:\/\/127\.0\.0\.1:10\/v1/)
  assert.deepEqual(writes(ctx.calls), [])
})

test('chosen again on the moved endpoint: the old permission names another route and is never used', async () => {
  const { el } = await openChoices({ '/providers/state': MODEL.model_moved_reselected })
  const c = card(el, 'model')
  assert.match(c.querySelector('[data-rc="model-permission"]').textContent, /different route \(another provider or endpoint\)/)
  assert.match(c.querySelector('[data-rc="model-permission-how"]').textContent, /--label/)
  assert.doesNotMatch(c.textContent, /Ruby may use/)
  assert.equal(c.querySelector('[data-rc="provider-state"]').textContent, 'Chosen', 'not named as in use')
})
