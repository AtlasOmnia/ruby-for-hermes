// Ruby Controls — Goals & routines > Prep work > Personal meeting briefs (Beta 8). One human approval: GET
// /proactive/state, then POST /proactive/intent -> an explicit confirm with separate unticked boxes -> POST
// /proactive/commit with exactly the reviewed op, the intent and the two acknowledgements the contract fixes, then a
// fresh read. This file pins those request logs, that nothing is sent on render or reload, that an older backend (no
// route) shows nothing, and that errors and partial results are shown as Ruby reports them. The backend is a scripted
// ctx.rest double with the contract's shapes. Invented data only.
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
const summary = (over = {}) => ({ ok: true, revision: 1, enabled: false, capabilities: { ...OFF }, missions: [], proposals: [], ...over })
const mstate = (m) => ({ ok: true, plugin: 'ruby-controls', version: '0.6.0', scope: SCOPE, missions: m })
const NEW_USER = summary({ revision: 0, stop: true })   // no Missions set-up, an old Stop on record
const STOP_AT = '2026-11-02T09:15:00+00:00'
const UNTIL = '2026-12-25T14:00:00+00:00'
const pstate = (over = {}) => ({ ok: true, state: 'off', setup_required: false, enable_required: false, stop_at: null, expires_at: null,
  can_enable: true, can_disable: false, reason: null, ...over })
const FRESH = pstate({ setup_required: true, enable_required: true, stop_at: STOP_AT })
const EFFECTS = ['Ruby says: line one.', 'Ruby says: line two.']
const INTENT = 'x'.repeat(43)
const intentFor = (st, over = {}) => ({ ...st, intent: INTENT, effects: EFFECTS, ...over })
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
const roots = []
async function open(script) {
  const ctx = makeCtx({ '/state': state4, '/v5/state': v5off, ...script })
  const el = document.createElement('div')
  document.body.appendChild(el)
  const root = createRoot(el)
  roots.push(root)
  await act(async () => { root.render(React.createElement(mod.ControlsRoot, { ctx })) })
  await settle(); await settle()
  await nav.openPlace(el, 'helps', 'prep')
  await settle()
  return { ctx, el }
}
async function click(n) { assert.ok(n, 'element to click exists'); await act(async () => { n.dispatchEvent(new window.MouseEvent('click', { bubbles: true })) }); await settle() }
const card = (el) => el.querySelector('section[data-rc=proactive]')
const q = (el, rc) => el.querySelector(`[data-rc="${rc}"]`)
const box = (el) => el.querySelector('[data-rc^="confirm-proactive-"]')
const yes = (el) => box(el).querySelector('[data-rc=confirm-yes]')
const no = (el) => box(el).querySelector('[data-rc=confirm-no]')
const acks = (el) => [...box(el).querySelectorAll('label[data-rc^="proactive-ack-"]')]
const lines = (el) => [...box(el).querySelectorAll('[data-rc=confirm-lines] li')].map((li) => li.textContent)
const posts = (ctx) => ctx.calls.filter((c) => c.method === 'POST')
const writes = (ctx) => posts(ctx).map((c) => [c.path, c.body])
const msg = (el) => { const m = card(el).querySelector('[data-rc=proactive-msg]'); return m ? [m.dataset.tone, m.querySelector('[data-rc=msg-text]').textContent] : null }
const msgCode = (el) => { const c = card(el).querySelector('[data-rc=proactive-msg] [data-rc=code] code'); return c ? c.textContent : null }
const visible = (n) => { const c = n.cloneNode(true); for (const d of c.querySelectorAll('details')) d.remove(); return c.textContent }

test.beforeEach(() => { sdk.host.state.profile.set('ruby'); document.body.innerHTML = '' })
test.afterEach(async () => { while (roots.length) { const r = roots.pop(); await act(async () => { r.unmount() }) } })

test('older backend without the route: no briefs card, Prep work unchanged, nothing written', async () => {
  const { ctx, el } = await open({ '/missions/state': mstate(summary()) })
  assert.equal(card(el), null)
  assert.deepEqual([...el.querySelectorAll('[aria-label="Ruby Prep work"] section.rc-card')].map((s) => s.getAttribute('aria-label')),
    ['Prep work', 'Ready for you', 'Suggestions from Ruby'])
  assert.equal(ctx.calls.filter((c) => c.path === '/proactive/state').length, 1, 'asked once, not again at every poll')
  await act(async () => { await ctx.poll() }); await settle()
  assert.equal(ctx.calls.filter((c) => c.path === '/proactive/state').length, 1)
  assert.deepEqual(posts(ctx), [])
})

test('new user (no set-up, old Stop): plain disclosure of scope, first-time set-up and the Stop; nothing is sent on render, poll or reload', async () => {
  const script = { '/missions/state': mstate(NEW_USER), '/proactive/state': FRESH }
  const { ctx, el } = await open(script)
  const c = card(el)
  assert.ok(c, 'the card is drawn inside Prep work')
  assert.ok(c.closest('[aria-label="Ruby Prep work"]'))
  assert.equal(c.querySelector('h2').textContent, 'Personal meeting briefs')
  assert.equal(c.dataset.state, 'off')
  assert.equal(q(el, 'proactive-status').textContent, 'Off. Ruby prepares no personal meeting briefs.')
  const scope = [...q(el, 'proactive-scope').querySelectorAll('li')].map((li) => li.textContent)
  assert.deepEqual(scope, mod.PROACTIVE_SCOPE)
  for (const want of [/personal calendar/, /7 days/, /72 hours/, /3 previews a day/, /12 times/, /No web search/, /never sends, books/, /no new permissions/])
    assert.ok(scope.some((t) => want.test(t)), `scope says ${want}`)
  assert.match(q(el, 'proactive-setup').textContent, /^First-time setup: prep work is not set up in this profile yet\. Approving also sets it up, for personal briefs only\. Every other kind of prep work stays off/)
  assert.match(q(el, 'proactive-stop').textContent, /^A Stop from .+ is on record\. Ruby never removes a Stop\./)
  assert.match(q(el, 'proactive-off-note').textContent, /It does not turn prep work off/)
  assert.equal(q(el, 'proactive-enable').textContent, 'Review turning them on\u2026')
  assert.equal(q(el, 'proactive-enable').disabled, false)
  assert.equal(q(el, 'proactive-disable'), null, 'nothing to turn off')
  assert.equal(box(el), null, 'no confirm is open on render')
  await act(async () => { await ctx.poll() }); await settle()
  assert.ok(ctx.calls.filter((c2) => c2.path === '/proactive/state').length >= 2, 'a poll re-reads the state')
  // a reload: a fresh page sends no write either
  document.body.innerHTML = ''
  const again = await open(script)
  assert.ok(card(again.el))
  assert.deepEqual(posts(ctx), []); assert.deepEqual(posts(again.ctx), [], 'no silent enable on render or reload')
})

test('first use points to review only when available, and covers dated personal tasks as well as the calendar', async () => {
  let st = FRESH
  const { ctx, el } = await open({ '/missions/state': mstate(NEW_USER), '/proactive/state': () => st })
  assert.match(visible(q(el, 'missions-status')), /personal meeting briefs.*review below/i)
  assert.match(visible(q(el, 'missions-setup-note')), /other prep work.*local setup/i)
  assert.doesNotMatch(q(el, 'mission-settings').textContent, /set prep work up first|nothing runs until|Show the command|nothing on this page approves\./i)
  assert.match(visible(q(el, 'proactive-scope')), /personal calendar.*dated personal tasks/i)
  assert.match(visible(q(el, 'proactive-scope')), /software running (?:under|in) your operating system account can also record consent/i)
  st = httpErr(404, { detail: 'Not Found' })
  await act(async () => { await ctx.poll() }); await settle()
  assert.ok(!card(el))
  assert.doesNotMatch(visible(q(el, 'mission-settings')), /review below/i)
  assert.equal(q(el, 'missions-setup-note').querySelector('code').textContent, 'ruby_mission_setup.py')
  assert.deepEqual(posts(ctx), [])
})

test('approve (new user): intent -> three separate unticked boxes -> commit with exact acks -> fresh read; Stop is never cleared', async () => {
  let st = FRESH
  let m = NEW_USER
  const { ctx, el } = await open({ '/missions/state': () => mstate(m), '/proactive/state': () => st,
    '/proactive/intent': (b) => intentFor(FRESH),
    '/proactive/commit': () => { st = pstate({ state: 'on', expires_at: UNTIL, stop_at: STOP_AT, can_enable: false, can_disable: true }); m = summary({ revision: 1, enabled: true, stop: true }); return st } })
  const from = ctx.calls.length
  await click(q(el, 'proactive-enable'))
  assert.deepEqual(ctx.calls.slice(from), [{ path: '/proactive/intent', method: 'POST', body: { target_profile: 'ruby', op: 'enable' } }], 'asking Ruby is not doing it')
  assert.equal(box(el).dataset.rc, 'confirm-proactive-enable')
  assert.ok(card(el).contains(box(el)), 'the confirm is inside the briefs card')
  assert.equal(document.activeElement, box(el))
  assert.deepEqual(lines(el), EFFECTS, 'Ruby\u2019s own lines, word for word')
  assert.deepEqual(acks(el).map((l) => l.dataset.rc), ['proactive-ack-approve', 'proactive-ack-missions', 'proactive-ack-stop'])
  assert.ok(acks(el).every((l) => l.querySelector('input[type=checkbox]').checked === false), 'every box starts unticked')
  assert.match(acks(el)[1].textContent, /set up and turn on prep work for personal briefs only.*every other kind.*off/)
  assert.match(acks(el)[2].textContent, /^My Stop from .+ stays on record\. Let prep work \(with the choices listed above\) and briefs run after it\.$/)
  assert.equal(yes(el).textContent, 'Yes, turn them on')
  // Prep work's own controls wait while this is open
  assert.equal(q(el, 'switch-prep').disabled, true)
  // each box alone is not enough
  for (const i of [0, 1, 2]) {
    await click(acks(el)[i].querySelector('input'))
    assert.equal(yes(el).disabled, i < 2, `after box ${i + 1}`)
  }
  await click(acks(el)[2].querySelector('input'))      // untick the Stop box again: blocked again
  assert.equal(yes(el).disabled, true)
  await click(yes(el))
  assert.deepEqual(posts(ctx).length, 1, 'no commit with a box unticked')
  await click(acks(el)[2].querySelector('input'))
  const ok = yes(el)
  await act(async () => { ok.dispatchEvent(new window.MouseEvent('click', { bubbles: true })); ok.dispatchEvent(new window.MouseEvent('click', { bubbles: true })) })
  await settle(); await settle()
  assert.deepEqual(ctx.calls.slice(from), [
    { path: '/proactive/intent', method: 'POST', body: { target_profile: 'ruby', op: 'enable' } },
    { path: '/proactive/commit', method: 'POST', body: { target_profile: 'ruby', op: 'enable', intent: INTENT, ack_missions: true, ack_stop: true } },
    { path: '/proactive/state', method: 'GET', body: undefined },
    { path: '/missions/state', method: 'GET', body: undefined }], 'one commit, then Ruby is read again')
  assert.ok(!ctx.calls.some((c) => /stop|hold|clear/i.test(c.path)), 'no Stop or Pause route is ever called')
  assert.equal(box(el), null)
  assert.equal(card(el).dataset.state, 'on')
  assert.match(q(el, 'proactive-status').textContent, /^On\. .* Until .+\.$/)
  const [tone, text] = msg(el)
  assert.equal(tone, 'ok'); assert.match(text, /^Approved\. Personal meeting briefs are on until .+\.$/)
  assert.equal(q(el, 'proactive-enable'), null, 'nothing to approve while on and Ruby offers no renewal')
  assert.equal(q(el, 'proactive-disable').disabled, false)
})

test('acks are exactly what the contract fixes: set up but off -> missions only; on with no Stop -> approval box only, both false', async () => {
  const mOn = summary({ revision: 4, enabled: false, capabilities: { ...OFF, local_brief: 'ask' } })
  for (const [name, st, want, rcs] of [
    ['prep work off', pstate({ enable_required: true }), { ack_missions: true, ack_stop: false }, ['proactive-ack-approve', 'proactive-ack-missions']],
    ['nothing else needed', pstate(), { ack_missions: false, ack_stop: false }, ['proactive-ack-approve']],
    ['a Stop only', pstate({ stop_at: STOP_AT }), { ack_missions: false, ack_stop: true }, ['proactive-ack-approve', 'proactive-ack-stop']]]) {
    document.body.innerHTML = ''
    const { ctx, el } = await open({ '/missions/state': mstate(mOn), '/proactive/state': st, '/proactive/intent': () => intentFor(st),
      '/proactive/commit': pstate({ state: 'on', expires_at: UNTIL, can_disable: true }) })
    if (name === 'prep work off') {
      assert.deepEqual([...q(el, 'proactive-modes').querySelectorAll('li')].map((li) => li.textContent),
        ['A short brief: Ask me first', 'Draft messages: Off', 'A deadline checklist: Off', 'Public research: Off'], 'existing modes disclosed before commit')
    }
    await click(q(el, 'proactive-enable'))
    assert.deepEqual(acks(el).map((l) => l.dataset.rc), rcs, name)
    for (const l of acks(el)) await click(l.querySelector('input'))
    await click(yes(el))
    const commit = posts(ctx).find((c) => c.path === '/proactive/commit')
    assert.deepEqual(commit.body, { target_profile: 'ruby', op: 'enable', intent: INTENT, ...want }, name)
  }
  assert.deepEqual(mod.proactiveAcks('disable', FRESH), { ack_missions: false, ack_stop: false })
  assert.deepEqual(mod.proactiveAcks('enable', FRESH), { ack_missions: true, ack_stop: true })
})

test('off switch: works during a Pause, no boxes, acks false, says Prep work itself stays on', async () => {
  let st = pstate({ state: 'on', expires_at: UNTIL, can_enable: false, can_disable: true, reason: 'held' })
  const { ctx, el } = await open({ '/missions/state': mstate(summary({ revision: 3, enabled: true, held: true })), '/proactive/state': () => st,
    '/proactive/intent': () => intentFor(st, { effects: ['Ruby says: briefs off, previews deleted.'] }),
    '/proactive/commit': () => { st = pstate({ can_enable: false }); return st } })
  assert.equal(q(el, 'proactive-disable').textContent, 'Turn off and delete previews\u2026')
  await click(q(el, 'proactive-disable'))
  assert.equal(box(el).dataset.rc, 'confirm-proactive-disable')
  assert.equal(box(el).dataset.tone, 'bad')
  assert.deepEqual(acks(el), [], 'turning off needs no extra box')
  assert.equal(yes(el).disabled, false)
  await click(yes(el))
  assert.deepEqual(writes(ctx), [['/proactive/intent', { target_profile: 'ruby', op: 'disable' }],
    ['/proactive/commit', { target_profile: 'ruby', op: 'disable', intent: INTENT, ack_missions: false, ack_stop: false }]])
  assert.deepEqual(msg(el), ['ok', 'Personal meeting briefs are off. Prep work itself was not turned off.'])
  assert.equal(card(el).dataset.state, 'off')
  assert.equal(q(el, 'proactive-enable').disabled, true, 'cannot turn on during a Pause')
  assert.ok(q(el, 'proactive-cannot'))
})

test('unsupported host, different approval and blocked cleanup are explained without offering brief changes', async () => {
  for (const [code, why] of [['caller_unknown', /signed in.*host.*cannot verify.*Hosted plugins and API tokens cannot manage briefs/i], ['scope_mismatch', /different approval.*unchanged/i],
    ['cleanup_blocked', /preview.*changed.*safely.*unrelated files/i]]) {
    for (const phase of ['read', 'state', 'intent', 'review']) {
      const refusal = httpErr(403, { ok: false, code })
      const denied = pstate({ state: 'invalid', reason: code, can_enable: true, can_disable: true }) // inconsistent flags must not grant actions
      const { ctx, el } = await open({ '/missions/state': mstate(NEW_USER),
        '/proactive/state': phase === 'read' ? refusal : phase === 'state' ? denied : FRESH,
        '/proactive/intent': phase === 'review' ? intentFor(denied) : refusal })
      const attempted = phase === 'intent' || phase === 'review'
      if (attempted) await click(q(el, 'proactive-enable'))
      assert.match(visible(card(el)), why, phase)
      assert.doesNotMatch(visible(q(el, 'missions-status')), /review below/i)
      assert.ok(!box(el) && !q(el, 'proactive-enable') && !q(el, 'proactive-disable'))
      assert.deepEqual(posts(ctx).map((c) => c.path), attempted ? ['/proactive/intent'] : [])
    }
  }
})

const CLEANUP = pstate({ reason: 'cleanup_pending', can_enable: false, can_disable: true, stop_at: STOP_AT })
test('partial disable: briefs are off; retry deletion during Pause needs a fresh disable review, never activation', async () => {
  let st = pstate({ state: 'on', can_enable: false, can_disable: true })
  const retry = 'r'.repeat(43)
  const { ctx, el } = await open({ '/missions/state': mstate(summary({ enabled: true, held: true })), '/proactive/state': () => st,
    '/proactive/intent': () => intentFor(st, { intent: st === CLEANUP ? retry : INTENT }),
    '/proactive/commit': () => {
      if (st === CLEANUP) { st = pstate({ can_enable: false, reason: 'held' }); return st }
      st = CLEANUP
      return httpErr(409, { ok: false, code: 'partial_disable:cleanup_pending' })
    } })
  await click(q(el, 'proactive-disable')); await click(yes(el))
  assert.equal(msgCode(el), 'partial_disable:cleanup_pending')
  assert.equal(msg(el)[0], 'bad'); assert.match(msg(el)[1], /off.*previews.*may remain/i)
  assert.equal(card(el).dataset.state, 'off')
  assert.match(visible(q(el, 'proactive-status')), /off.*previews.*may remain/i)
  assert.match(q(el, 'proactive-disable').textContent, /review.*delet/i)
  assert.ok(!q(el, 'proactive-enable') && !q(el, 'proactive-stop'))
  await click(q(el, 'proactive-disable'))
  assert.equal(box(el).dataset.rc, 'confirm-proactive-disable')
  assert.deepEqual(lines(el), EFFECTS); assert.deepEqual(acks(el), [])
  assert.match(yes(el).textContent, /delet/i)
  assert.equal(posts(ctx).length, 3)
  await click(yes(el))
  assert.deepEqual(writes(ctx), [INTENT, retry].flatMap((intent) => [
    ['/proactive/intent', { target_profile: 'ruby', op: 'disable' }],
    ['/proactive/commit', { target_profile: 'ruby', op: 'disable', intent, ack_missions: false, ack_stop: false }]]))
  assert.equal(msg(el)[0], 'ok'); assert.ok(!q(el, 'proactive-disable'))
})

test('cleanup survives reload and cannot report success while deletion is pending or offer a retry without permission', async () => {
  let st = CLEANUP
  const { ctx, el } = await open({ '/missions/state': mstate(summary()), '/proactive/state': () => st,
    '/proactive/intent': intentFor(CLEANUP), '/proactive/commit': pstate() })
  assert.match(visible(card(el)), /previews.*may remain/i)
  assert.deepEqual(posts(ctx), [])
  await click(q(el, 'proactive-disable')); await click(yes(el))
  assert.notEqual(msg(el)[0], 'ok')
  st = { ...CLEANUP, can_disable: false }
  await act(async () => { await ctx.poll() }); await settle()
  assert.ok(!q(el, 'proactive-disable'))
  assert.match(visible(card(el)), /previews.*may remain/i)
  assert.equal(posts(ctx).length, 2)
})

test('cleanup_blocked: show verified off separately, leave unrelated files alone and require a fresh check', async () => {
  const blocked = { ...CLEANUP, reason: 'cleanup_blocked', can_disable: false }
  const el = await failedCommit('cleanup_blocked', blocked, CLEANUP)
  assert.match(visible(card(el)), /briefs are off.*preview.*changed.*safely.*unrelated files/i)
  assert.doesNotMatch(visible(card(el)), /different approval|previews deleted|review delet/i)
  assert.ok(!q(el, 'proactive-disable') && !q(el, 'proactive-enable') && !box(el))
  let state = blocked
  const page = await open({ '/missions/state': mstate(summary()), '/proactive/state': () => state })
  assert.match(visible(card(page.el)), /briefs are off.*previews may remain/i)
  assert.ok(!q(page.el, 'proactive-disable'))
  state = CLEANUP
  await click(q(page.el, 'proactive-refresh'))
  assert.match(q(page.el, 'proactive-disable').textContent, /review.*delet/i)
  assert.deepEqual(posts(page.ctx), [])
})

test('a later cleanup block supersedes a previous deletion success without claiming briefs are off', async () => {
  let st = CLEANUP
  const { el, ctx } = await open({ '/missions/state': mstate(summary()), '/proactive/state': () => st,
    '/proactive/intent': intentFor(st), '/proactive/commit': () => { st = pstate(); return st } })
  await click(q(el, 'proactive-disable')); await click(yes(el))
  assert.match(msg(el)[1], /previews deleted/i)
  st = pstate({ state: 'invalid', reason: 'cleanup_blocked', can_enable: false })
  await act(async () => { await ctx.poll() }); await settle()
  assert.match(visible(card(el)), /verify the current status.*blocked deletion/i)
  assert.doesNotMatch(visible(card(el)), /previews deleted|briefs are off|different approval/i)
  assert.equal(posts(ctx).length, 2)
})

test('a cleanup request cannot turn into a review to disable a new approval', async () => {
  const on = pstate({ state: 'on', can_enable: false, can_disable: true })
  const { ctx, el } = await open({ '/missions/state': mstate(summary()), '/proactive/state': CLEANUP,
    '/proactive/intent': intentFor(on) })
  await click(q(el, 'proactive-disable'))
  assert.ok(!box(el))
  assert.equal(card(el).dataset.state, 'on')
  assert.match(msg(el)[1], /Something changed/)
  assert.deepEqual(writes(ctx), [['/proactive/intent', { target_profile: 'ruby', op: 'disable' }]])
})

test('a refused commit is shown with its code, Ruby is read again, the review is not re-sent and can be asked for again', async () => {
  const { ctx, el } = await open({ '/missions/state': mstate(summary()), '/proactive/state': pstate(), '/proactive/intent': () => intentFor(pstate()),
    '/proactive/commit': httpErr(409, { ok: false, code: 'stale_state' }) })
  await click(q(el, 'proactive-enable'))
  await click(acks(el)[0].querySelector('input'))
  await click(yes(el))
  assert.deepEqual(msg(el), ['bad', 'Something changed in Ruby since you reviewed this. Ruby Controls asked Ruby again: the status above is what Ruby reports now.'])
  assert.equal(msgCode(el), 'stale_state')
  const after = ctx.calls.slice(ctx.calls.findIndex((c) => c.path === '/proactive/commit'))
  assert.deepEqual(after.map((c) => c.path), ['/proactive/commit', '/proactive/state', '/missions/state'])
  assert.equal(posts(ctx).filter((c) => c.path === '/proactive/commit').length, 1)
  assert.equal(q(el, 'proactive-enable').disabled, false, 'a fresh review can be asked for; nothing commits on its own')
})

test('a partial result is never shown as done: Ruby answers but the state is not on', async () => {
  const { el } = await open({ '/missions/state': mstate(summary()), '/proactive/state': pstate({ reason: 'permission_missing' }),
    '/proactive/intent': () => intentFor(pstate()), '/proactive/commit': pstate({ state: 'invalid', can_enable: false, reason: 'permission_missing' }) })
  await click(q(el, 'proactive-enable'))
  await click(acks(el)[0].querySelector('input'))
  await click(yes(el))
  const [tone, text] = msg(el)
  assert.equal(tone, 'warn')
  assert.match(text, /not what you approved/)
  assert.equal(msgCode(el), 'permission_missing')
})

test('verify after commit: a commit that says on is not believed when the read-back says otherwise', async () => {
  let st = pstate()
  const { el } = await open({ '/missions/state': mstate(summary()), '/proactive/state': () => st,
    '/proactive/intent': () => intentFor(pstate()),
    '/proactive/commit': () => { st = pstate({ state: 'stopped', can_enable: false, reason: 'stop_future' }); return pstate({ state: 'on', expires_at: UNTIL, can_disable: true }) } })
  await click(q(el, 'proactive-enable'))
  await click(acks(el)[0].querySelector('input'))
  await click(yes(el))
  assert.deepEqual(msg(el), ['warn', 'Ruby answered, but what it reports now is not what you approved. The status above is what Ruby reports now.'])
  assert.equal(msgCode(el), 'stop_future')
  assert.equal(card(el).dataset.state, 'stopped')
})

test('review refusals and incomplete answers: nothing to confirm, nothing changed', async () => {
  for (const [reply, want, code] of [
    [httpErr(403, { ok: false, code: 'forbidden' }), ['bad', 'Ruby Controls could not confirm that this request came from this page. Nothing was changed.'], 'forbidden'],
    [{ ok: false, code: 'held' }, ['bad', 'Ruby is paused, so briefs cannot be turned on now. Turning them off still works. Nothing was changed.'], 'held'],
    [intentFor(pstate(), { effects: [] }), ['bad', 'Ruby did not give a complete answer, so this cannot be confirmed. Nothing was changed.'], null],
    [intentFor(pstate(), { intent: '' }), ['bad', 'Ruby did not give a complete answer, so this cannot be confirmed. Nothing was changed.'], null],
    [intentFor(pstate({ can_enable: false, reason: 'stop_invalid' })), ['warn', 'Ruby could not read your Stop, so it treats it as in force. Nothing was changed.'], 'stop_invalid']]) {
    document.body.innerHTML = ''
    const { ctx, el } = await open({ '/missions/state': mstate(summary()), '/proactive/state': pstate(), '/proactive/intent': reply })
    await click(q(el, 'proactive-enable'))
    assert.equal(box(el), null)
    assert.deepEqual(msg(el), want)
    assert.equal(msgCode(el), code)
    assert.ok(!posts(ctx).some((c) => c.path === '/proactive/commit'))
  }
})

test('an expired review cannot be confirmed (the handler checks the clock, not just the button)', async () => {
  const { ctx, el } = await open({ '/missions/state': mstate(summary()), '/proactive/state': pstate(), '/proactive/intent': () => intentFor(pstate()),
    '/proactive/commit': pstate({ state: 'on', expires_at: UNTIL, can_disable: true }) })
  await click(q(el, 'proactive-enable'))
  await click(acks(el)[0].querySelector('input'))
  const real = Date.now
  try {
    Date.now = () => real() + (mod.PROACTIVE_INTENT_S + 1) * 1000
    await click(yes(el))
    assert.ok(!posts(ctx).some((c) => c.path === '/proactive/commit'), 'no commit after 120 s')
    await act(async () => { await ctx.poll() }); await settle()
    assert.ok(q(el, 'proactive-expired'))
    assert.equal(yes(el).disabled, true)
  } finally { Date.now = real }
  await click(no(el))
  assert.equal(box(el), null)
})

test('an unreadable or failing state: no write is offered; Check again reads it again; a later failure marks it stale', async () => {
  let reply = { ok: true, state: 'on' }   // missing keys
  const { ctx, el } = await open({ '/missions/state': mstate(summary()), '/proactive/state': () => reply })
  assert.ok(q(el, 'proactive-unreadable'))
  assert.equal(card(el).querySelector('[data-rc=code] code').textContent, 'proactive_bad_reply')
  assert.equal(q(el, 'proactive-enable'), null); assert.equal(q(el, 'proactive-disable'), null)
  reply = pstate({ state: 'on', expires_at: UNTIL, can_enable: false, can_disable: true })
  await click(q(el, 'proactive-refresh'))
  assert.equal(card(el).dataset.state, 'on')
  reply = httpErr(503, { ok: false, code: 'proactive_unavailable' })
  await act(async () => { await ctx.poll() }); await settle()
  assert.ok(q(el, 'proactive-stale'))
  assert.equal(q(el, 'proactive-disable').disabled, true, 'changes pause while out of date')
  assert.deepEqual(posts(ctx), [])
  for (const bad of [{ ...pstate(), state: 'paused' }, { ...pstate(), can_enable: 'yes' }, (({ reason, ...x }) => x)(pstate())])
    assert.equal(mod.proactiveUsable(bad), false)
  assert.equal(mod.proactiveUsable(pstate()), true)
})

test('no private items and narrow screens: only Ruby\u2019s state words; actions wrap in rows, boxes are labelled checks', async () => {
  const { el } = await open({ '/missions/state': mstate(NEW_USER), '/proactive/state': FRESH, '/proactive/intent': () => intentFor(FRESH) })
  const text = visible(card(el))
  assert.ok(!/@|https?:|\/Users\/|\.json|stamp/i.test(text), 'no addresses, paths or stamps on screen')
  assert.ok(q(el, 'proactive-enable').parentNode.classList.contains('rc-row'), 'buttons sit in a wrapping row')
  await click(q(el, 'proactive-enable'))
  for (const l of acks(el)) {
    assert.equal(l.tagName, 'LABEL'); assert.ok(l.classList.contains('rc-check'))
    assert.ok(l.querySelector('input[type=checkbox]') && l.querySelector('span').textContent.length > 0, 'the text is the box\u2019s label')
  }
  assert.ok(!JSON.stringify(document.body.innerHTML).includes('stamp'), 'no stamp reaches the page')
})

test('Stop with prep work switched on: name the saved choices that resume, not just briefs', async () => {
  const m = summary({ enabled: true, gate: 'stopped', stop: true, capabilities: { ...OFF, local_brief: 'auto', local_drafts: 'auto', deadline_check: 'auto' } })
  const st = pstate({ enable_required: true, stop_at: STOP_AT })
  const effects = ['Resume Ruby Missions after the STOP below.', 'Modes: local_brief auto, local_drafts auto, deadline_check auto, public_research off.']
  const { el, ctx } = await open({ '/missions/state': mstate(m), '/proactive/state': st, '/proactive/intent': intentFor(st, { effects }) })
  assert.doesNotMatch(visible(card(el)), /Prep work is off/i)
  assert.match(visible(q(el, 'proactive-missions')), /on.*paused by your Stop.*resume/i)
  assert.match(visible(q(el, 'proactive-modes')), /Draft messages: Automatic/)
  assert.match(visible(q(el, 'proactive-stop')), /prep work.*choices.*briefs/i)
  await click(q(el, 'proactive-enable'))
  assert.deepEqual(lines(el), effects)
  assert.match(acks(el)[1].textContent, /resume prep work.*choices/i)
  assert.match(acks(el)[2].textContent, /^My Stop from .+ stays on record\. Let prep work \(with the choices listed above\) and briefs run after it\.$/)
  assert.ok(acks(el).every(l => !l.querySelector('input').checked))
  assert.equal(yes(el).disabled, true)
  assert.equal(posts(ctx).length, 1)
})

test('a Stop that affects briefs alone does not ask to resume other prep work', async () => {
  const st = pstate({ state: 'stopped', stop_at: STOP_AT, can_disable: true })
  const { el } = await open({ '/missions/state': mstate(summary({ enabled: true, gate: null, stop: true })),
    '/proactive/state': st, '/proactive/intent': intentFor(st) })
  assert.doesNotMatch(visible(q(el, 'proactive-stop')), /prep work/i)
  await click(q(el, 'proactive-enable'))
  assert.deepEqual(acks(el).map(l => l.dataset.rc), ['proactive-ack-approve', 'proactive-ack-stop'])
  assert.match(acks(el)[1].textContent, /Let briefs run after it/)
  assert.doesNotMatch(acks(el)[1].textContent, /prep work/i)
})

async function failedCommit(code, after, before = FRESH) {
  let state = before
  const { el, ctx } = await open({ '/missions/state': () => mstate(state === FRESH ? NEW_USER : summary({ enabled: !state.enable_required })),
    '/proactive/state': () => state, '/proactive/intent': intentFor(before),
    '/proactive/commit': () => { state = after; return code ? httpErr(409, { ok: false, code }) : new Error('connection lost') } })
  await click(q(el, before.can_enable ? 'proactive-enable' : 'proactive-disable'))
  for (const l of acks(el)) await click(l.querySelector('input'))
  await click(yes(el))
  assert.deepEqual(ctx.calls.slice(-3).map(c => c.path), ['/proactive/commit', '/proactive/state', '/missions/state'])
  assert.equal(posts(ctx).length, 2)
  assert.equal(msgCode(el), code || 'unreachable')
  assert.equal(msg(el)[0], 'bad')
  assert.doesNotMatch(msg(el)[1], /Ruby refused|Nothing was changed|unchanged|^Approved\./i)
  return el
}

test('partial_setup: separate saved setup from unconfirmed enable and Stop resumption', async () => {
  const el = await failedCommit('partial_setup:stop_changed', pstate({ enable_required: true, stop_at: STOP_AT }))
  assert.match(msg(el)[1], /Prep work was set up.*not confirm.*turning it on.*Stop/i)
  assert.match(msg(el)[1], /briefs are off/i)
  assert.match(msg(el)[1], /Stop changed/i)
  assert.doesNotMatch(msg(el)[1], /was turned on|no longer paused/i)
  assert.ok(!q(el, 'proactive-setup'))
})

test('partial_missions: setup, enable and the Stop exception persist even when briefs are off', async () => {
  const el = await failedCommit('partial_missions:missions_held', pstate({ reason: 'held', can_enable: false }))
  assert.match(msg(el)[1], /Prep work was set up and turned on/)
  assert.match(msg(el)[1], /Stop from .+ stayed on record.*no longer paused prep work/)
  assert.match(msg(el)[1], /briefs are off/i)
  assert.match(msg(el)[1], /Ruby is paused/)
  assert.match(msg(el)[1], /turn prep work off.*switch.*save/i)
  assert.equal(card(el).dataset.state, 'off')
  const existing = await failedCommit('partial_missions:state_changed', pstate(), pstate({ enable_required: true }))
  assert.match(msg(existing)[1], /Prep work was turned on/)
  assert.doesNotMatch(msg(existing)[1], /set up|Stop/i)
})

test('partial_rollback: prep work was turned back off, not a failed rollback or a reset of setup and Stop', async () => {
  const el = await failedCommit('partial_rollback:internal_oserror', pstate({ enable_required: true, stop_at: STOP_AT }))
  const text = msg(el)[1]
  assert.match(text, /approval.*failed.*turned prep work back off/i)
  assert.ok(text.includes(`Stop from ${mod.proactiveWhen(STOP_AT)} stayed on record`))
  assert.match(text, /setup may.*saved/i)
  assert.match(text, /check.*status.*prep work.*briefs/i)
  assert.match(text, /internal error/i)
  assert.doesNotMatch(text, /no longer paused|use its switch|only part/i)
  assert.match(visible(q(el, 'proactive-status')), /^Off\./)
  assert.ok(!q(el, 'proactive-setup'))
})

test('partial_rollback: failed readback does not imply current status or invent a Stop or first setup', async () => {
  const el = await failedCommit('partial_rollback:busy', httpErr(503, { ok: false, code: 'mission_unavailable' }), pstate({ enable_required: true }))
  assert.match(msg(el)[1], /turned prep work back off.*busy.*could not read.*check again/i)
  assert.doesNotMatch(msg(el)[1], /Stop|setup|briefs are off|use its switch/i)
  assert.ok(q(el, 'proactive-refresh') && !q(el, 'proactive-enable'))
})

test('partial consent, disable and future steps never promise completion', async () => {
  const el = await failedCommit('partial_consent:not_in_force', pstate({ state: 'stopped', stop_at: STOP_AT, can_disable: true }))
  assert.match(msg(el)[1], /recorded.*approval.*could not confirm/i)
  assert.match(msg(el)[1], /set up and turned on.*Stop/i)
  assert.match(visible(q(el, 'proactive-status')), /Stop is in force/)
  const on = pstate({ state: 'on', can_enable: false, can_disable: true })
  const off = await failedCommit('partial_disable:not_in_force', on, on)
  assert.match(msg(off)[1], /could not confirm.*off.*delet/i)
  assert.doesNotMatch(msg(off)[1], /briefs are off/i)
  const unknown = await failedCommit('partial_other:busy', pstate())
  assert.match(msg(unknown)[1], /only part/i)
})

test('an unverified response with a fresh read never hides a possible prep work change', async () => {
  const el = await failedCommit('commit_unverified', pstate())
  assert.match(msg(el)[1], /could not verify.*prep work may have been set up and turned on.*after your Stop/i)
  assert.match(visible(q(el, 'proactive-status')), /^Off\./)
})

test('failed commit verification: never present the pre-commit state as current or hide a partial result', async () => {
  for (const [code, after] of [['partial_missions:missions_held', httpErr(503, { ok: false, code: 'mission_unavailable' })],
    ['commit_unverified', httpErr(404, { detail: 'Not Found' })], [null, { ok: true }]]) {
    const el = await failedCommit(code, after)
    assert.match(msg(el)[1], /could not.*check again/i)
    assert.match(msg(el)[1], /prep work.*Stop/i)
    assert.doesNotMatch(msg(el)[1], /what Ruby reports now|briefs are off|briefs were not approved/i)
    assert.ok(q(el, 'proactive-refresh'))
    assert.ok(!q(el, 'proactive-enable') && !q(el, 'proactive-setup'))
  }
  const restricted = await failedCommit('partial_setup:state_changed', pstate({ state: 'invalid', reason: 'scope_mismatch' }))
  assert.match(msg(restricted)[1], /Prep work was set up/)
  assert.match(visible(card(restricted)), /different approval/)
  assert.ok(!q(restricted, 'proactive-enable'))
})

test('state reasons explain blocked activation and distinguish approval from running', async () => {
  for (const [reason, why] of [['missions_web_mode', /public research/i], ['missions_lanes_wider', /personal/i],
    ['stop_invalid', /could not read your Stop/], ['stop_future', /future/], ['revocations_pending', /withdraw/i]]) {
    const { el } = await open({ '/missions/state': mstate(summary()), '/proactive/state': pstate({ reason, can_enable: false, enable_required: true }) })
    assert.match(visible(q(el, 'proactive-cannot')), why)
    assert.doesNotMatch(visible(card(el)), /Approving also turns/)
  }
  for (const [reason, m, why] of [['missions_off', summary(), /prep work is off/i], ['already_on', summary({ enabled: true, held: true }), /Ruby is paused/i]]) {
    const { el } = await open({ '/missions/state': mstate(m), '/proactive/state': pstate({ state: 'on', reason, can_enable: false, can_disable: true, expires_at: UNTIL }) })
    const status = visible(q(el, 'proactive-status'))
    assert.match(status, /approved until .+not running/i)
    assert.match(status, why)
    assert.equal(q(el, 'proactive-disable').disabled, false)
  }
})

test('briefs: core refusal codes and the Missions and proactive API status tables have plain explanations', () => {
  // Keep the Controls checkout runnable without a sibling Ruby checkout.
  const codes = `scope_mismatch proactive_unreadable state_changed proactive_invalid cleanup_pending cleanup_blocked missions_off already_on
    already_off unsafe_path stop_invalid stop_future revocations_pending environment_changed missions_web_mode missions_lanes_wider
    refused bad_action bad_payload review_stale ack_missions_required ack_missions_unexpected ack_stop_required ack_stop_unexpected
    not_in_force unknown_op held stopped disabled control_unavailable stop_changed gate_error config_invalid config_unreadable
    firewall_refused firewall_unconfigured unsupported_platform invalid:body invalid:op invalid:ack bad_json too_large wrong_profile
    not_ruby_profile ruby_not_installed ruby_unavailable contract_mismatch intent_expired intent_invalid unsupported_topology
    stale_revision busy internal_permissionerror`.split(/\s+/)
  const api = readFileSync(new URL('../../dashboard/plugin_api.py', import.meta.url), 'utf8')
  const tables = [...api.matchAll(/STATUS\.update\(\{([^}]+)\}\)/g)].filter(([, body]) => /"(?:needs_missions|proactive_unsupported)"/.test(body))
  assert.equal(tables.length, 2)
  for (const [, body] of tables) for (const [, code] of body.matchAll(/"(\w+)":\s*\d+/g)) codes.push(code)
  // With the matching core explicitly supplied, also catch new literal refusals in the adapter.
  // Do not look outside the Controls checkout unless a test runner opted in.
  if (process.env.RC_PROACTIVE_CORE) {
    const source = readFileSync(`${process.env.RC_PROACTIVE_CORE}/ruby/missions/proactive_controls.py`, 'utf8')
    const block = source.match(/def _enable_block\([\s\S]+?\n\ndef /)
    assert.ok(block)
    for (const [, code] of block[0].matchAll(/(?:return|else) "([a-z_:]+)"/g)) codes.push(code)
    for (const [, code] of source.matchAll(/(?:Refused\(|_deny\(|_fail\(done, |else |or )"([a-z_:]+)"/g)) {
      if (code.includes('_') && !code.endsWith('_')) codes.push(code)
    }
    for (const [, step] of source.matchAll(/done\.append\("(\w+)"\)/g)) {
      assert.notEqual(mod.proactiveErrPlain(`partial_${step}:busy`), mod.proactiveErrPlain('partial_other:busy'), step)
    }
  }
  const fallback = mod.proactiveErrPlain('unrecognised', 'commit')
  assert.doesNotMatch(fallback, /refused|nothing was changed/i)
  assert.deepEqual(codes.filter(code => mod.proactiveErrPlain(code, 'commit') === fallback), [])
  for (const code of codes) assert.doesNotMatch(mod.proactiveErrPlain(code, 'commit'), /Nothing was changed|Ruby refused this\./, code)
})
