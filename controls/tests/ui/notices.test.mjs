// Ruby Controls · native1215: the Choices tab's inbox notification section. GET /notices answers exactly the native
// status dict { state, selected, options: [{ platform, code }], revision }; POST /notices takes { target_profile,
// op: 'select', platform, code } or { target_profile, op: 'disconnect', revision } and answers the refreshed status
// dict; refusals are HTTP errors with { ok: false, code }. The backend is a scripted ctx.rest double shaped like that
// contract (the backend is another lane's).
// jsdom with the host Desktop's own React, plugin.js unmodified. Invented data only.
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
const SCOPE = { state: 'ruby', profile: 'ruby', target: 'ruby' }
const DESC4 = fx4('describe')
const state4 = { ok: true, plugin: 'ruby-controls', version: '0.6.0', contract: 'ruby-controls/v4', contract_sha256: DESC4.contract_sha256,
  scope: SCOPE, describe: DESC4, status: fx4('status-v4-after') }
const v5off = { ok: true, scope: SCOPE, v5: { ok: false, code: 'needs_v5' } }
const row = (over = {}) => ({ selected: null, state: 'off', changed: [], options: [], ...over })
let fpn = 0
const pview = (messages = row()) => ({ ok: true, host: 'supplied', roles: { tasks: row(), model: row(), messages },
  legacy: { tasks: [], model: null }, model_permission: null, fingerprint: (fpn++).toString(16).padStart(64, '0') })
const pstate = (p = pview()) => ({ ok: true, plugin: 'ruby-controls', version: '0.6.0', scope: SCOPE, providers: p })

const hex = (c) => c.repeat(64)
const CODE_T = hex('a')
const CODE_D = hex('b')
const REV1 = hex('1')
const REV2 = hex('2')
const OPTS = [{ platform: 'telegram', code: CODE_T }, { platform: 'discord', code: CODE_D }]
const status = (over = {}) => ({ state: 'off', selected: '', options: OPTS, revision: REV1, ...over })
const NOTICE = 'Ruby has a suggestion. Open Ruby to review it.'
const httpErr = (st, body) => new Error(`${st}: ${JSON.stringify(body)}`)

function makeCtx(script = {}) {
  const calls = []
  const ctx = {
    source: 'plugin:ruby-controls', calls, register: () => () => {}, registerMany: () => () => {}, onDispose: () => {},
    setInterval: (f) => { ctx.poll = f; return () => {} },
    setTimeout: (f, ms) => { const t = setTimeout(f, ms); return () => clearTimeout(t) },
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
async function click(n) { await act(async () => { n.dispatchEvent(new window.MouseEvent('click', { bubbles: true })) }); await settle() }
const tab = (el, name) => [...el.querySelectorAll('[role=tab]')].find((b) => b.textContent.startsWith(name))
const sec = (el) => el.querySelector('[data-rc="notices"]')
const q = (el, rc) => sec(el).querySelector(`[data-rc="${rc}"]`)
const radio = (el, p) => sec(el).querySelector(`input[type=radio][value="${p}"]`)
const posts = (calls) => calls.filter((c) => c.method === 'POST' && c.path === '/notices')
async function open(script) {
  const ctx = makeCtx({ '/state': state4, '/v5/state': v5off, '/providers/state': pstate(), ...script })
  const el = document.createElement('div')
  document.body.appendChild(el)
  await act(async () => { createRoot(el).render(React.createElement(mod.ControlsRoot, { ctx })) })
  await settle(); await settle()
  await click(tab(el, 'Choices'))
  await settle()
  return { ctx, el }
}
// GET answers the scripted status; POST answers per op, recording the exact body.
const notices = (get, onPost = () => ({ error: 'unexpected' })) => (body, method) => (method === 'POST' ? onPost(body) : get())

test.beforeEach(() => { sdk.host.state.profile.set('ruby'); document.body.innerHTML = '' })

// Exercise the sibling card through the same real Choices shell, not an isolated component.
test('practice: explicit opt-in, inspect, pause, dismiss, forget and revoke with scoped requests', async () => {
  const row = { token: hex('a'), evidence: hex('e'), checked_at: 10, next_check: 20, deadline: 30 }
  const other = { ...row, token: hex('b') }
  const states = [['off', []], ['on', [row, other]], ['paused', [row, other]], ['paused', [other]], ['paused', []], ['revoked', []]]
  let idx = 0
  const { ctx, el } = await open({ '/practice': (body, method) => {
    if (method === 'POST') idx++
    const [state, watches] = states[idx]
    return { state, watches, grant: hex(String(idx)) }
  } })
  const panel = () => el.querySelector('[data-rc="practice"]')
  const action = op => panel().querySelector(`[data-rc="practice-${op}"]`)
  assert.equal(panel().dataset.state, 'off')
  for (const op of ['opt-in', 'pause', 'correct', 'forget', 'revoke']) {
    const grant = hex(String(idx))
    const token = op === 'correct' ? row.token : op === 'forget' ? other.token : null
    const n = idx
    await click(action(op))
    assert.equal(idx, n)
    await click(action('confirm'))
    assert.equal(idx, n + 1)
    const last = ctx.calls.filter(c => c.path === '/practice').at(-1)
    assert.deepEqual(last.body, { target_profile: 'ruby', op, grant, ...(token ? { token } : {}) })
    assert.equal(panel().dataset.state, states[idx][0])
    if (op === 'opt-in') {
      await click(panel().querySelector('summary'))
      assert.ok(panel().textContent.includes(row.evidence))
      assert.ok(!panel().textContent.includes(row.token))
    }
  }
})

test('practice: unknown state exposes neither action nor raw payload', async () => {
  const { el } = await open({ '/practice': { state: 'surprise', grant: hex('a'), watches: [] } })
  const panel = el.querySelector('[data-rc="practice"]')
  assert.equal(panel.dataset.state, 'unavailable')
  assert.equal(panel.querySelector('[data-rc="practice-opt-in"]'), null)
  assert.doesNotMatch(panel.textContent, /surprise/)
})

test('off with two eligible platforms: nothing preselected, nothing sent, the limits are explained', async () => {
  const { ctx, el } = await open({ '/notices': notices(() => status()) })
  const s = sec(el)
  assert.ok(s, 'the notices section sits in Choices')
  assert.equal(s.dataset.state, 'off')
  assert.match(q(el, 'notices-state').textContent, /Not chosen/)
  assert.match(q(el, 'notices-explain').textContent, /Nothing changes until you choose a platform below/)
  for (const p of ['telegram', 'discord']) assert.equal(radio(el, p).checked, false, `${p} is not preselected`)
  assert.equal(q(el, 'notices-review').disabled, true)
  assert.equal(q(el, 'notices-disconnect').disabled, true)
  const about = q(el, 'notices-about').textContent
  assert.ok(about.includes(`\u201c${NOTICE}\u201d`), 'the fixed alert text is shown verbatim')
  assert.match(about, /generic alert/)
  assert.match(about, /personal, non-work suggestions/)
  assert.match(about, /rubyctl\.py notices review/)
  assert.match(about, /reads no replies, and nothing there approves, answers or does anything/)
  assert.match(about, /may be a group: anyone who can see that channel sees the alert/)
  assert.match(about, /Earlier delivery settings .* stay where they are; this page does not read or change them/)
  assert.match(about, /never picks a platform for you and never switches to another one/)
  assert.match(about, /Turning notices off holds Ruby\u2019s messages/)
  // no DM claim, no code or revision in the page, nothing that looks like a deliver token or chat id
  assert.doesNotMatch(s.textContent, /\bDMs?\b|direct message|private chat/i)
  assert.ok(!el.innerHTML.includes(CODE_T) && !el.innerHTML.includes(CODE_D) && !el.innerHTML.includes(REV1))
  assert.doesNotMatch(s.textContent, /telegram:|discord:|\d{5,}/)
  assert.deepEqual(posts(ctx.calls), [])
})

test('select: review names the platform and effects, confirm posts exactly the code from the GET, once', async () => {
  const seen = []
  const { ctx, el } = await open({ '/notices': notices(() => status(),
    (b) => { seen.push(b); return status({ state: 'active', selected: 'telegram', revision: REV2 }) }) })
  await act(async () => { radio(el, 'telegram').click() })
  await settle()
  assert.equal(q(el, 'notices-review').disabled, false)
  await click(q(el, 'notices-review'))
  assert.deepEqual(posts(ctx.calls), [], 'reviewing sends nothing')
  const rv = q(el, 'notices-pending')
  assert.equal(rv.dataset.review, 'select')
  assert.match(rv.textContent, /Send Ruby notices to your Telegram home channel/)
  assert.ok(rv.textContent.includes(NOTICE))
  assert.match(rv.textContent, /Ruby sends no other messages anywhere/)
  assert.match(rv.textContent, /sends nothing and does not switch to another platform/)
  const ok = [...rv.querySelectorAll('button')].find((b) => b.textContent === 'Confirm')
  await act(async () => { ok.click(); ok.click() })
  await settle(); await settle()
  assert.deepEqual(posts(ctx.calls).map((c) => c.body), [{ target_profile: 'ruby', op: 'select', platform: 'telegram', code: CODE_T }])
  assert.deepEqual(seen, [{ target_profile: 'ruby', op: 'select', platform: 'telegram', code: CODE_T }])
  assert.equal(q(el, 'notices-pending'), null)
  assert.match(sec(el).querySelector('[role=status]').textContent, /Done by Ruby \u2014 notices go to your Telegram home channel/)
  assert.equal(sec(el).dataset.state, 'active')
  assert.match(q(el, 'notices-explain').textContent, /On: Ruby sends the fixed alert to your Telegram home channel/)
  assert.equal(radio(el, 'telegram').checked, false, 'after the change nothing is preselected')
})

test('a newer revision withdraws the open review: nothing is posted with the old code', async () => {
  let cur = status()
  const { ctx, el } = await open({ '/notices': notices(() => cur) })
  await act(async () => { radio(el, 'discord').click() })
  await settle()
  await click(q(el, 'notices-review'))
  assert.ok(q(el, 'notices-pending'))
  cur = status({ revision: REV2, options: [{ platform: 'discord', code: hex('c') }] })
  await act(async () => { await ctx.poll() })   // the Choices poll re-reads providers, and the section re-reads /notices
  await settle(); await settle()
  assert.equal(q(el, 'notices-pending'), null)
  assert.match(sec(el).textContent, /changed since you reviewed this, so it can no longer be confirmed\. Nothing was changed/)
  assert.deepEqual(posts(ctx.calls), [])
})

test('disconnect: confirm posts the revision from the GET; the held state explains the hold', async () => {
  const { ctx, el } = await open({ '/notices': notices(() => status({ state: 'active', selected: 'telegram' }),
    () => status({ state: 'held', selected: '', revision: REV2 })) })
  assert.match(radio(el, 'telegram').parentElement.textContent, /\(your choice\)/)
  assert.equal(radio(el, 'telegram').checked, false)
  await click(q(el, 'notices-disconnect'))
  const rv = q(el, 'notices-pending')
  assert.equal(rv.dataset.review, 'disconnect')
  assert.match(rv.textContent, /Ruby sends nothing on any channel, including earlier delivery settings, until you explicitly choose a channel again/)
  assert.match(rv.textContent, /Earlier delivery settings are not changed or removed/)
  await click([...rv.querySelectorAll('button')].find((b) => b.textContent === 'Confirm'))
  await settle()
  assert.deepEqual(posts(ctx.calls).map((c) => c.body), [{ target_profile: 'ruby', op: 'disconnect', revision: REV1 }])
  assert.equal(sec(el).dataset.state, 'held')
  assert.match(q(el, 'notices-explain').textContent, /Off and held: .*Ruby sends nothing on any channel until you explicitly choose one again/)
})

test('a refused or failed write re-reads Ruby, never overclaims, and offers the terminal steps', async () => {
  const cases = [
    [httpErr(409, { ok: false, code: 'stale_choice' }), /^Not changed: .*changed since you reviewed this.*\(stale_choice\)$/],
    [httpErr(400, { ok: false, code: 'invalid:payload' }), /^Not changed: Ruby refused it\. Nothing was changed\. \(invalid:payload\)$/],
    [{ error: 'not_eligible' }, /^Not changed: That platform cannot receive notices/],
    [httpErr(503, { ok: false, code: 'refresh_failed' }), /^Ruby Controls could not confirm what happened \(refresh_failed\)/],
    [httpErr(500, { detail: 'Traceback: /Users/x secret' }), /^Ruby Controls could not confirm what happened \(error\)/],
    [new Error('socket hang up'), /^Ruby Controls could not confirm what happened \(unreachable\)/]
  ]
  for (const [reply, want] of cases) {
    document.body.innerHTML = ''
    const { ctx, el } = await open({ '/notices': notices(() => status(), () => reply) })
    await act(async () => { radio(el, 'telegram').click() })
    await settle()
    await click(q(el, 'notices-review'))
    await click([...q(el, 'notices-pending').querySelectorAll('button')].find((b) => b.textContent === 'Confirm'))
    await settle()
    assert.equal(posts(ctx.calls).length, 1)
    const m = sec(el).querySelector('[role=alert]').textContent
    assert.match(m, want)
    assert.doesNotMatch(m, /Traceback|secret|Users/)
    assert.equal(sec(el).dataset.state, 'off', 're-read state, not the attempted one')
    assert.ok(q(el, 'notices-cli'), 'CLI fallback shown')
  }
})

test('GET failures: unsupported backend, unreachable, refusal code and malformed status are never selectable', async () => {
  const cases = [
    [undefined, /does not offer notification choices yet/],
    [httpErr(501, { ok: false, code: 'needs_notices' }), /does not offer notification choices yet/],
    [httpErr(503, { ok: false, code: 'notices_unpinned' }), /could not read notification choices \(notices_unpinned\)/],
    [new Error('socket hang up'), /could not read notification choices \(unreachable\)/],
    [{ error: 'unverified_profile' }, /could not read notification choices \(unverified_profile\)/],
    [{ ...status(), target: 'telegram:123456789' }, /form this page does not understand/],
    [status({ options: [{ platform: 'telegram', code: CODE_T, target: 'telegram:123456789' }] }), /form this page does not understand/],
    [status({ options: [{ platform: 'telegram', code: CODE_T }, { platform: 'telegram', code: CODE_D }] }), /form this page does not understand/],
    [status({ state: 'on' }), /form this page does not understand/]
  ]
  for (const [reply, want] of cases) {
    document.body.innerHTML = ''
    const { ctx, el } = await open(reply === undefined ? {} : { '/notices': reply })
    const s = sec(el)
    assert.match(s.textContent, want)
    assert.equal(s.querySelectorAll('input, [data-rc="notices-review"], [data-rc="notices-disconnect"]').length, 0)
    assert.ok(q(el, 'notices-cli'))
    assert.match(q(el, 'notices-cli').textContent, /rubyctl\.py notices status/)
    assert.match(q(el, 'notices-cli').textContent, /notices select <platform> --confirm <code>/)
    assert.match(q(el, 'notices-cli').textContent, /notices disconnect --revision <revision>/)
    assert.doesNotMatch(s.textContent, /123456789/)
    assert.deepEqual(posts(ctx.calls), [])
  }
})

test('changed, unavailable and invalid: Ruby sends nothing and never switches; only turning off is offered', async () => {
  const cases = [
    [status({ state: 'changed', selected: 'telegram' }), /Your Telegram home channel changed in Hermes since you chose it, so Ruby sends nothing\. Choose again/, true],
    [status({ state: 'unavailable', selected: 'discord', options: [OPTS[0]] }), /Discord is no longer available .* sends nothing and does not switch to another platform/, true],
    [status({ state: 'unavailable', options: [] }), /Notifications are not available in this Hermes profile right now/, false],
    [status({ state: 'invalid', options: [] }), /damaged or not private, so Ruby sends no notices and no other messages/, true]
  ]
  for (const [st, want, canOff] of cases) {
    document.body.innerHTML = ''
    const { ctx, el } = await open({ '/notices': st })
    assert.equal(sec(el).dataset.state, st.state)
    assert.match(q(el, 'notices-explain').textContent, want)
    assert.equal(q(el, 'notices-disconnect').disabled, !canOff)
    assert.equal(q(el, 'notices-review').disabled, true)
    for (const r of sec(el).querySelectorAll('input[type=radio]')) assert.equal(r.checked, false)
    assert.deepEqual(posts(ctx.calls), [])
  }
})

test('a chosen private messaging channel cannot coexist: choosing notices is blocked with the reason', async () => {
  const p = pview(row({ selected: 'private-dm', state: 'selected', options: [{ key: 'private-dm', features: ['notify'], location: '' }] }))
  const { ctx, el } = await open({ '/providers/state': pstate(p), '/notices': status() })
  await act(async () => { radio(el, 'telegram').click() })
  await settle()
  assert.match(q(el, 'notices-conflict').textContent, /private messaging channel chosen \(\u2018private-dm\u2019\)\. Notifications replace it and cannot be chosen alongside it/)
  assert.equal(q(el, 'notices-review').disabled, true)
  assert.deepEqual(posts(ctx.calls), [])
})

test('when Choices cannot refresh, notice changes are paused too', async () => {
  let fail = false
  const { ctx, el } = await open({ '/providers/state': () => (fail ? httpErr(503, { code: 'provider_unavailable' }) : pstate()),
    '/notices': status({ state: 'active', selected: 'telegram' }) })
  await act(async () => { radio(el, 'discord').click() })
  await settle()
  await click(q(el, 'notices-review'))
  assert.ok(q(el, 'notices-pending'))
  fail = true
  await act(async () => { await ctx.poll() })
  await settle()
  assert.equal(q(el, 'notices-pending'), null)
  assert.equal(q(el, 'notices-disconnect').disabled, true)
  assert.equal(q(el, 'notices-review').disabled, true)
  assert.deepEqual(posts(ctx.calls), [])
})

test('noticesStatus accepts only the exact contract shape', () => {
  assert.deepEqual(mod.noticesStatus(status()), status())
  for (const bad of [null, [], {}, { ...status(), extra: 1 }, status({ selected: null }), status({ revision: '' }),
    status({ state: 'active', selected: '' }), status({ state: 'off', selected: 'telegram' }), status({ options: {} }),
    status({ selected: 'Telegram Home' }), status({ options: [{ platform: 'telegram', code: 'has space' }] }),
    status({ revision: 'short' }), status({ options: [{ platform: 'tele-gram', code: CODE_T }] }),
    status({ options: [{ platform: 'telegram' }] })]) {
    assert.equal(mod.noticesStatus(bad), null, JSON.stringify(bad))
  }
})
