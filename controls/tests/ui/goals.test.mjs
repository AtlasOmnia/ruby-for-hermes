// Goals (Goals & routines > Goals) in the Beta 7 layout: saving rule C (one press: Ruby previews first, and the page
// commits only a plain-ok preview) and rule D (complete and delete keep an explicit confirm, next to the control that
// asked, showing Ruby's own preview words). Every test pins the requests the page sends: the order, the paths and the
// exact bodies. jsdom with the host Desktop's own React, plugin.js unmodified. Fixtures are the frozen real Ruby
// outputs under tests/ui/fixtures/v5 plus in-test edits; no network.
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
const state4 = (status = fx('v4/status-v4-after')) => ({ ok: true, plugin: 'ruby-controls', version: '0.5.0', contract: 'ruby-controls/v4', contract_sha256: DESC4.contract_sha256, scope: SCOPE, describe: DESC4, status })
const v5state = (status) => ({ ok: true, plugin: 'ruby-controls', version: '0.5.0', scope: SCOPE,
  v5: { ok: true, contract: 'ruby-controls/v5', contract_sha256: DESC5.contract_sha256, describe: DESC5, status } })
const restError = (status, body) => new Error(`${status}: ${JSON.stringify(body)}`)
const GOAL = 'run-a-10k'
const NONCE = 'n'.repeat(32)
const DIGEST = 'd'.repeat(64)
// The backend's preview answer today (dashboard/plugin_api.py _v5_preview): these keys and no others.
const pvFor = (b, over = {}) => ({ ok: true, kind: 'goals', intent: NONCE, expires_in_s: 120, digest: DIGEST, normalized: clone(b.op),
  effects: [`Ruby would do \u201c${b.op.op}\u201d.`, 'Nothing is scheduled.'], base_revision: 7, target_profile: 'ruby', ...over })
const commitBody = (op, base = 7) => ({ target_profile: 'ruby', intent: NONCE, digest: DIGEST, base_revision: base, op })

function makeCtx(script = {}) {
  const calls = []
  const ctx = {
    source: 'plugin:ruby-controls', calls, script, register: () => () => {}, registerMany: () => () => {}, onDispose: () => {},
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
// A Ruby with the frozen goals: preview / commit / show can be swapped per test, and st() changed between polls.
function goalsCtx({ status = fx('v5/status'), preview = (b) => pvFor(b), commit = () => ({ ok: true, kind: 'goals', saved: true, revision: 8, line: 'Saved by the test Ruby.' }),
  show = () => ({ ok: true, goal: fx('v5/show-run-a-10k').goal }), settings = state4() } = {}) {
  const box = { status, fail: null }
  const ctx = makeCtx({ '/state': settings, '/v5/state': () => (box.fail ? box.fail : v5state(box.status)), '/goals/show': show, '/goals/preview': preview, '/goals/commit': commit })
  ctx.box = box
  return ctx
}
const settle = async () => { await act(async () => { await new Promise((r) => setTimeout(r, 0)) }) }
const roots = []
async function mount(ctx) {
  const el = document.createElement('div')
  document.body.appendChild(el)
  const root = createRoot(el)
  roots.push(root)
  await act(async () => { root.render(React.createElement(mod.ControlsRoot, { ctx })) })
  await settle(); await settle()
  return el
}
// Never hand a DOM node to assert: a failing message would inspect the whole jsdom tree.
const none = (x, msg) => assert.ok(!x, msg || 'expected no element')
const q = (el, s) => el.querySelector(s)
const hook = (el, name) => el.querySelector(`[data-rc="${name}"]`)
const byText = (n, t) => [...n.querySelectorAll('button')].find((b) => b.textContent.trim() === t)
async function click(n) { assert.ok(n, 'element to click exists'); await act(async () => { n.dispatchEvent(new window.MouseEvent('click', { bubbles: true })) }); await settle() }
async function type(n, v) {
  assert.ok(n, 'field exists')
  const proto = n.tagName === 'TEXTAREA' ? window.HTMLTextAreaElement.prototype : n.tagName === 'SELECT' ? window.HTMLSelectElement.prototype : window.HTMLInputElement.prototype
  Object.getOwnPropertyDescriptor(proto, 'value').set.call(n, String(v))
  await act(async () => { n.dispatchEvent(new window.Event(n.tagName === 'SELECT' ? 'change' : 'input', { bubbles: true })) })
}
async function enter(n) { assert.ok(n, 'field exists'); await act(async () => { n.dispatchEvent(new window.KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true })) }); await settle() }
const poll = async (ctx) => { await act(async () => { await ctx.poll() }); await settle() }
// What the page sent since `from`, as "METHOD path" in order; writes() leaves out the goal read (not a write).
const sent = (ctx, from = 0) => ctx.calls.slice(from).map((c) => `${c.method} ${c.path}`)
const writes = (ctx, from = 0) => ctx.calls.slice(from).filter((c) => c.method === 'POST' && c.path !== '/goals/show')
const confirms = (el) => el.querySelectorAll('[data-rc^="confirm-"]:not([data-rc=confirm-yes]):not([data-rc=confirm-no]):not([data-rc=confirm-lines])')
const realNow = Date.now
async function openGoals(ctx, { goal = true } = {}) {
  const el = await mount(ctx)
  await nav.openPlace(el, 'helps', 'goals')
  if (goal) await click(q(el, `[data-goal="${GOAL}"] > button.rc-goal`))
  return el
}

test.beforeEach(() => { sdk.host.state.profile.set('ruby'); document.body.innerHTML = ''; Date.now = () => Date.parse('2026-12-14T10:05:00-05:00') })
test.afterEach(async () => { for (const r of roots.splice(0)) await act(async () => r.unmount()); Date.now = realNow })

// ---------------------------------------------------------------- the rule itself

test('ONE_PRESS is the one exported list: six goal operations; complete, delete and the notes page are not in it', () => {
  assert.deepEqual(Object.keys(mod.ONE_PRESS), ['goals', 'ideas'], 'ONE list for every write kind that has one-press operations (review 4)')
  assert.deepEqual([...mod.ONE_PRESS.ideas], ['pause', 'resume'])
  assert.ok(Object.isFrozen(mod.ONE_PRESS.ideas))
  assert.equal(mod.ROUTINE_ONE_PRESS, mod.ONE_PRESS.ideas, 'the routines name is an alias, not a second list')
  assert.equal(Object.hasOwn(mod.ONE_PRESS, 'steering'), false, 'the notes page is never one press')
  for (const op of mod.ONE_PRESS.goals) assert.equal(mod.onePress('goals', { op: { op } }, { goals: [], ideas: [] }), false, 'the deciding function takes the list it is given')
  assert.equal(mod.onePress('goals', { op: { op: 'complete' } }, { goals: ['complete'] }), true)
  assert.deepEqual([...mod.ONE_PRESS.goals].sort(), ['create', 'milestone_add', 'milestone_done', 'note', 'progress', 'update'])
  assert.ok(Object.isFrozen(mod.ONE_PRESS) && Object.isFrozen(mod.ONE_PRESS.goals), 'the list cannot be changed at run time')
  for (const op of mod.ONE_PRESS.goals) assert.ok(DESC5.goals.ops.includes(op), `${op} is an operation Ruby has`)
  assert.deepEqual(DESC5.goals.ops.filter((op) => !mod.ONE_PRESS.goals.includes(op)).sort(), ['complete', 'delete'], 'the two goal operations that keep a confirm')
  for (const op of mod.ONE_PRESS.goals) assert.equal(mod.onePress('goals', { op: { op } }), true)
  for (const op of ['complete', 'delete', 'reopen', '']) assert.equal(mod.onePress('goals', { op: { op } }), false, op)
  assert.equal(mod.onePress('steering', { text: 'x' }), false, 'the notes page save is never one press')
  assert.equal(mod.onePress('steering', { op: { op: 'create' } }), false)
  assert.equal(mod.onePress('goals', {}), false)
  assert.equal(mod.onePress('toString', { op: { op: 'create' } }), false)
})

test('previewPlainOk: exactly the backend\u2019s ok answer and nothing this page does not know', () => {
  const ok = pvFor({ op: { op: 'progress', goal: GOAL, text: 'x' } })
  assert.equal(mod.previewPlainOk(ok, 'goals'), true)
  const { expires_in_s, target_profile, normalized, ...bare } = ok
  assert.equal(mod.previewPlainOk(bare, 'goals'), true, 'the optional keys may be absent')
  const not = [['null', null], ['a string', 'ok'], ['ok false', { ...ok, ok: false }], ['ok missing', { ...ok, ok: undefined }], ['ok "true"', { ...ok, ok: 'true' }],
    ['another kind', { ...ok, kind: 'steering' }], ['no kind', { ...ok, kind: undefined }], ['no nonce', { ...ok, intent: '' }], ['no digest', { ...ok, digest: null }],
    ['no effects', { ...ok, effects: [] }], ['effects not a list', { ...ok, effects: 'Saved.' }], ['an effect that is not a sentence', { ...ok, effects: ['a', 3] }],
    ['a warning', { ...ok, warning: 'This looks like a duplicate.' }], ['an unknown flag', { ...ok, needs_confirmation: true }],
    ['no base', { ...ok, base_revision: undefined }], ['a base that is not a number', { ...ok, base_revision: '7' }], ['a steering base on a goals answer', { ...ok, base_sha: 'absent' }]]
  for (const [why, pv] of not) assert.equal(mod.previewPlainOk(pv, 'goals'), false, why)
  const page = { ok: true, kind: 'steering', intent: NONCE, digest: DIGEST, base_sha: 'absent', normalized: 'x\n', effects: ['Save 2 characters.'] }
  assert.equal(mod.previewPlainOk(page, 'steering'), true)
  assert.equal(mod.previewPlainOk(page, 'goals'), false)
  assert.equal(mod.previewPlainOk({ ...page, base_revision: 7 }, 'steering'), false)
})

// ---------------------------------------------------------------- rule C: one press

// [name, how the user does it, the op Ruby is sent, what is read again afterwards]
const ONE = [
  ['create', async (el) => {
    await click(hook(el, 'goal-new'))
    await type(q(el, '#rc-g-title'), 'Sleep by 11'); await type(q(el, '#rc-g-cat'), 'career'); await type(q(el, '#rc-g-why'), 'Rest')
    await type(q(el, '#rc-g-target'), '2027-03-01'); await type(q(el, '#rc-g-parent'), GOAL)
    return () => click(hook(el, 'goal-add'))
  }, { op: 'create', title: 'Sleep by 11', category: 'career', why: 'Rest', target: '2027-03-01', parent: GOAL }],
  ['milestone_add', async (el) => {
    await type(q(el, '#rc-m-title'), 'Buy shoes'); await type(q(el, '#rc-m-due'), '2027-02-01')
    return () => click(hook(el, 'step-add'))
  }, { op: 'milestone_add', goal: GOAL, title: 'Buy shoes', due: '2027-02-01' }],
  ['milestone_done', async (el) => () => click(q(el, '[data-step="1"] input[type=checkbox]')), { op: 'milestone_done', goal: GOAL, milestone: '1' }],
  ['progress', async (el) => { await type(q(el, '#rc-p-text'), 'Ran 6 km'); return () => click(hook(el, 'progress-add')) }, { op: 'progress', goal: GOAL, text: 'Ran 6 km' }],
  ['note', async (el) => { await type(q(el, '#rc-n-text'), 'New shoes help'); return () => click(hook(el, 'note-add')) }, { op: 'note', goal: GOAL, text: 'New shoes help' }],
  ['update', async (el) => {
    await type(q(el, '#rc-e-title'), 'Run a fast 10k'); await type(q(el, '#rc-e-target'), '2027-06-01'); await type(q(el, '#rc-e-why'), 'Feel stronger')
    return () => click(hook(el, 'goal-save'))
  }, { op: 'update', goal: GOAL, title: 'Run a fast 10k', target: '2027-06-01' }, 'edit'],   // why was typed back to Ruby's value: not sent
  ['update', async (el) => () => click(q(el, '[data-rc=seg-momentum] button[data-value=at_risk]')), { op: 'update', goal: GOAL, momentum: 'at_risk' }, 'status']
]

test('the one-press table covers every operation in ONE_PRESS', () => {
  assert.deepEqual([...new Set(ONE.map(([op]) => op))].sort(), [...mod.ONE_PRESS.goals].sort())
})

for (const [name, prepare, op, variant] of ONE) {
  const title = variant ? `${name} (${variant})` : name
  test(`one press: ${title} sends Ruby\u2019s preview, then the commit of exactly that preview, and asks nothing`, async () => {
    const ctx = goalsCtx()
    const el = await openGoals(ctx)
    const press = await prepare(el)
    const from = ctx.calls.length
    assert.deepEqual(writes(ctx), [], 'nothing is sent before the press')
    await press()
    assert.deepEqual(sent(ctx, from), ['POST /goals/preview', 'POST /goals/commit', 'GET /v5/state', 'POST /goals/show'], 'preview, commit, then the two reads')
    const [pv, cm] = writes(ctx, from)
    assert.deepEqual(pv.body, { target_profile: 'ruby', op })
    assert.deepEqual(cm.body, commitBody(op))
    assert.deepEqual(Object.keys(cm.body).sort(), ['base_revision', 'digest', 'intent', 'op', 'target_profile'], 'no new body key')
    assert.equal(confirms(el).length, 0, 'no confirm box')
    const ok = q(el, '.rc-msg[data-tone=ok]')
    assert.match(q(ok, 'span').textContent, /^Saved by Ruby: [a-z][^:]*\.$/, 'plain words on the line')
    assert.equal(q(ok, 'details [data-rc=b-note-more]').textContent, 'Ruby\u2019s record: Saved by the test Ruby.', 'Ruby\u2019s own line, word for word, under Technical details')
    assert.equal(q(ok, 'details').open, false)
    assert.deepEqual(ctx.calls.at(-1).body, { target_profile: 'ruby', goal: GOAL }, 'the open goal is read again')
  })

  test(`one press: ${title} refused by Ruby\u2019s preview shows the refusal and never commits`, async () => {
    const ctx = goalsCtx({ preview: () => restError(409, { ok: false, code: 'goals_off' }) })
    const el = await openGoals(ctx)
    const press = await prepare(el)
    const from = ctx.calls.length
    await press()
    assert.deepEqual(sent(ctx, from), ['POST /goals/preview'], 'the preview and nothing after it')
    assert.deepEqual(writes(ctx, from)[0].body, { target_profile: 'ruby', op })
    const bad = q(el, '.rc-msg[data-tone=bad]')
    assert.match(bad.textContent, /^Not saved\. Goals are off in Ruby/)
    assert.equal(bad.dataset.code, 'goals_off')
    assert.equal(confirms(el).length, 0, 'a refusal offers nothing to confirm')
    none(q(el, '.rc-msg[data-tone=ok]'))
  })

  test(`one press: ${title} waits for a press when Ruby\u2019s preview is not a plain ok`, async () => {
    const ctx = goalsCtx({ preview: (b) => pvFor(b, { warning: 'This looks like something you already have.', effects: ['Ruby\u2019s words about this change.'] }) })
    const el = await openGoals(ctx)
    const press = await prepare(el)
    const from = ctx.calls.length
    await press()
    assert.deepEqual(sent(ctx, from), ['POST /goals/preview'], 'nothing is committed on its own')
    assert.equal(confirms(el).length, 1)
    const box = confirms(el)[0]
    assert.equal(box.dataset.rc, `confirm-${name}`)
    assert.match(box.textContent, /Ruby wants you to check this first/)
    assert.deepEqual([...box.querySelectorAll('[data-rc=confirm-lines] li')].map((li) => li.textContent), ['Ruby\u2019s words about this change.'], 'Ruby\u2019s own preview words')
    assert.equal(document.activeElement, box, 'focus moved to the question')
    await poll(ctx)
    assert.deepEqual(writes(ctx, from).map((c) => c.path), ['/goals/preview'], 'still waiting after a poll')
    await click(q(box, '[data-rc=confirm-yes]'))
    assert.deepEqual(writes(ctx, from).map((c) => c.path), ['/goals/preview', '/goals/commit'])
    assert.deepEqual(writes(ctx, from)[1].body, commitBody(op))
    assert.equal(confirms(el).length, 0)
  })
}

test('one press: a new goal with only a name sends the name and the default category, and the form closes when Ruby saved it', async () => {
  const ctx = goalsCtx()
  const el = await openGoals(ctx, { goal: false })
  none(q(el, '#rc-g-title'), 'the form is closed until asked for')
  await click(byText(el, '+ New goal'))
  await type(q(el, '#rc-g-title'), '  Sleep by 11 ')
  const from = ctx.calls.length
  await enter(q(el, '#rc-g-title'))                        // Enter in the name field is the same one press
  assert.deepEqual(sent(ctx, from), ['POST /goals/preview', 'POST /goals/commit', 'GET /v5/state'], 'no goal was open: nothing to read again')
  assert.deepEqual(writes(ctx, from)[0].body, { target_profile: 'ruby', op: { op: 'create', title: '  Sleep by 11 ', category: 'health' } })
  assert.deepEqual(writes(ctx, from)[1].body, commitBody({ op: 'create', title: '  Sleep by 11 ', category: 'health' }))
  none(q(el, '#rc-g-title'), 'the form closed')
  await click(byText(el, '+ New goal'))
  assert.equal(q(el, '#rc-g-title').value, '', 'and it is empty for the next goal')
})

test('drive 18: the new goal\u2019s kind is a labelled control in the same row, showing the kind it will be filed under', async () => {
  const ctx = goalsCtx()
  const el = await openGoals(ctx, { goal: false })
  await click(byText(el, '+ New goal'))
  const row = q(el, '#rc-g-title').parentNode
  const kind = q(row, 'select#rc-g-cat')
  assert.ok(kind, 'the kind is in the row with the name and Add goal')
  assert.ok(row.contains(hook(el, 'goal-add')))
  const label = q(row, 'label[for="rc-g-cat"]')
  assert.equal(label.textContent, 'What is it about?', 'a visible label, not only an accessible name')
  assert.equal(kind.closest('details'), null, 'not folded away')
  assert.equal(kind.selectedOptions[0].textContent, 'Health', 'the kind a goal would get is on screen before Add goal is pressed')
  assert.deepEqual([...kind.options].map((o) => o.value), DESC5.goals.categories)
  await type(q(el, '#rc-g-title'), 'Read one book a month')
  await type(kind, 'interests')
  assert.equal(kind.selectedOptions[0].textContent, 'Interests')
  const from = ctx.calls.length
  await click(hook(el, 'goal-add'))
  assert.deepEqual(writes(ctx, from)[0].body, { target_profile: 'ruby', op: { op: 'create', title: 'Read one book a month', category: 'interests' } })
})

test('one press: a new goal opens when Ruby names it in its answer', async () => {
  const ctx = goalsCtx({ commit: () => ({ ok: true, kind: 'goals', saved: true, revision: 8, line: 'Saved goal sleep-by-11.', goal: 'sleep-by-11' }) })
  const el = await openGoals(ctx, { goal: false })
  await click(byText(el, '+ New goal'))
  await type(q(el, '#rc-g-title'), 'Sleep by 11')
  const from = ctx.calls.length
  await click(byText(el, 'Add goal'))
  assert.deepEqual(sent(ctx, from), ['POST /goals/preview', 'POST /goals/commit', 'GET /v5/state', 'POST /goals/show'])
  assert.deepEqual(ctx.calls.at(-1).body, { target_profile: 'ruby', goal: 'sleep-by-11' })
  // Drive 2f: Ruby's line names the goal by its internal id, so it sits under the disclosure; the line itself is plain.
  const ok = q(el, '.rc-msg[data-tone=ok]')
  assert.equal(q(ok, 'span').textContent, 'Saved by Ruby: your new goal.')
  assert.equal(q(ok, 'details').open, false)
  assert.equal(q(ok, 'details summary').textContent, 'Technical details')
  assert.equal(q(ok, 'details [data-rc=b-note-more]').textContent, 'Ruby\u2019s record: Saved goal sleep-by-11.')
  assert.doesNotMatch(q(ok, 'span').textContent, /sleep-by-11/)
})

test('one press: the fields empty themselves only after Ruby saved; a refused commit keeps the text and is not sent again', async () => {
  let refuse = true
  const ctx = goalsCtx({ commit: () => (refuse ? restError(409, { ok: false, code: 'stale_revision', current_revision: 9 }) : { ok: true, kind: 'goals', saved: true, revision: 8, line: 'Saved.' }) })
  const el = await openGoals(ctx)
  await type(q(el, '#rc-p-text'), 'Ran 6 km')
  let from = ctx.calls.length
  await click(byText(el, 'Log it'))
  assert.deepEqual(sent(ctx, from), ['POST /goals/preview', 'POST /goals/commit'], 'one commit, no retry, no reads')
  const bad = q(el, `[data-goal="${GOAL}"] .rc-msg[data-tone=bad]`)
  assert.match(bad.textContent, /^Not saved\. This changed somewhere else since Ruby checked it\. Nothing was changed; try again\./)
  assert.equal(bad.dataset.code, 'stale_revision')
  assert.match(q(bad, 'details').textContent, /Technical details.*stale_revision/)
  assert.equal(q(el, '#rc-p-text').value, 'Ran 6 km', 'what was typed is kept')
  refuse = false
  from = ctx.calls.length
  await enter(q(el, '#rc-p-text'))
  assert.deepEqual(writes(ctx, from).map((c) => c.path), ['/goals/preview', '/goals/commit'])
  assert.equal(q(el, '#rc-p-text').value, '', 'emptied after the save')
  assert.equal(q(el, '#rc-p-text').isConnected, true)
})

test('one press: a second press while Ruby is still answering sends nothing more', async () => {
  let release = null
  const ctx = goalsCtx({ preview: (b) => new Promise((r) => { release = () => r(pvFor(b)) }) })
  const el = await openGoals(ctx)
  await type(q(el, '#rc-p-text'), 'Ran 6 km')
  const from = ctx.calls.length
  // Two presses before the page has even drawn "busy" (the same tick), then more while it waits.
  const key = () => q(el, '#rc-p-text').dispatchEvent(new window.KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true }))
  await act(async () => { key(); key(); byText(el, 'Log it').dispatchEvent(new window.MouseEvent('click', { bubbles: true })) })
  await settle()
  await enter(q(el, '#rc-p-text'))
  await click(byText(el, 'Log it'))
  await click(byText(el, 'Mark goal as done'))
  await click(q(el, '[data-step="1"] input[type=checkbox]'))
  assert.deepEqual(sent(ctx, from), ['POST /goals/preview'], 'one preview is on its way; every other press is ignored')
  for (const b of q(el, '[data-rc=goal-detail]').querySelectorAll('button, input[type=checkbox]')) assert.equal(b.disabled, true, 'locked while busy')
  await act(async () => { release() }); await settle()
  assert.deepEqual(writes(ctx, from).map((c) => c.path), ['/goals/preview', '/goals/commit'], 'then the one commit')
})

test('a preview that answers 200 without ok, or without a nonce, digest or sentences, is a refusal: no confirm, no commit', async () => {
  for (const [why, answer] of [['ok false with a code', { ok: false, code: 'not_found' }], ['no nonce', pvFor({ op: { op: 'x' } }, { intent: undefined })],
    ['no digest', pvFor({ op: { op: 'x' } }, { digest: '' })], ['nothing to show', pvFor({ op: { op: 'x' } }, { effects: [] })], ['not an object', 'ok']]) {
    document.body.innerHTML = ''
    const ctx = goalsCtx({ preview: () => answer })
    const el = await openGoals(ctx)
    for (const start of [async () => { await type(q(el, '#rc-p-text'), 'Ran 6 km'); await click(byText(el, 'Log it')) }, () => click(byText(el, 'Mark goal as done')), () => click(byText(el, 'Delete'))]) {
      const from = ctx.calls.length
      await start()
      assert.deepEqual(sent(ctx, from), ['POST /goals/preview'], why)
      assert.equal(confirms(el).length, 0, `${why}: nothing to confirm`)
      assert.match(q(el, '.rc-msg[data-tone=bad]').textContent, /^Not saved\./, why)
    }
    assert.equal(writes(ctx).filter((c) => c.path === '/goals/commit').length, 0)
  }
})

// ---------------------------------------------------------------- rule D: complete and delete keep their confirm

const ASKED = [
  ['complete', 'Mark goal as done', 'Mark this goal as done?', 'Yes, mark it done', 'Not yet', ['Mark \u201cRun a 10k\u201d completed (closed by you). There is no reopen in this version.']],
  ['delete', 'Delete', 'Delete this goal?', 'Yes, delete', 'Keep it', ['Delete \u201cRun a 10k\u201d.', 'Goal-owned jobs: none (Ruby has no goal jobs yet), so nothing else is deleted.', 'The notes page stays on disk.']]
]
for (const [name, button, question, yes, no, effects] of ASKED) {
  test(`${name} keeps an explicit confirm: Ruby\u2019s words next to the button, nothing committed until the press`, async () => {
    const ctx = goalsCtx({ preview: (b) => pvFor(b, { effects }) })
    const el = await openGoals(ctx)
    const op = { op: name, goal: GOAL }
    let from = ctx.calls.length
    await click(byText(el, button))
    assert.deepEqual(sent(ctx, from), ['POST /goals/preview'], 'a plain-ok preview of this operation is still not committed')
    assert.deepEqual(writes(ctx, from)[0].body, { target_profile: 'ruby', op })
    const box = () => q(el, `[data-rc=confirm-${name}]`)
    assert.equal(confirms(el).length, 1)
    assert.equal(box().getAttribute('role'), 'group')
    assert.equal(box().getAttribute('aria-label'), question)
    assert.deepEqual([...box().querySelectorAll('[data-rc=confirm-lines] li')].map((li) => li.textContent), effects, 'Ruby\u2019s own preview words')
    assert.equal(q(box(), '[data-rc=confirm-yes]').textContent, yes)
    assert.equal(q(box(), '[data-rc=confirm-no]').textContent, no)
    assert.equal(q(box(), '[data-rc=confirm-yes]').dataset.kind, name === 'delete' ? 'danger' : 'primary')
    // Next to the control that asked: inside the open goal, after the row of the button, not at the top of the page.
    const goal = q(el, `[data-goal="${GOAL}"]`)
    assert.ok(goal.contains(box()))
    assert.ok(byText(goal, button).parentNode.compareDocumentPosition(box()) & Node.DOCUMENT_POSITION_FOLLOWING)
    assert.equal(byText(goal, button).parentNode.nextElementSibling, box())
    none(q(el, '[aria-label="Review changes"]'), 'the old top-of-page box is gone')
    assert.equal(document.activeElement, box(), 'focus moved to the question')
    await poll(ctx); await poll(ctx)
    assert.deepEqual(writes(ctx, from).map((c) => c.path), ['/goals/preview'], 'waiting does not commit')

    await click(q(box(), '[data-rc=confirm-no]'))
    none(box())
    assert.deepEqual(writes(ctx, from).map((c) => c.path), ['/goals/preview'], 'saying no sends nothing')

    from = ctx.calls.length
    await click(byText(el, button))
    await click(q(box(), '[data-rc=confirm-yes]'))
    assert.deepEqual(sent(ctx, from), name === 'delete' ? ['POST /goals/preview', 'POST /goals/commit', 'GET /v5/state']
      : ['POST /goals/preview', 'POST /goals/commit', 'GET /v5/state', 'POST /goals/show'])
    assert.deepEqual(writes(ctx, from)[1].body, commitBody(op))
    none(box())
    assert.match(q(el, '.rc-msg[data-tone=ok]').textContent, /^Saved by Ruby: /)
    if (name === 'delete') none(q(el, '[data-rc=goal-detail]'), 'the deleted goal is closed')
  })

  test(`${name}: a refused preview shows Ruby\u2019s refusal and offers nothing to confirm`, async () => {
    const ctx = goalsCtx({ preview: () => restError(409, { ok: false, code: 'not_found' }) })
    const el = await openGoals(ctx)
    const from = ctx.calls.length
    await click(byText(el, button))
    assert.deepEqual(sent(ctx, from), ['POST /goals/preview'])
    assert.equal(confirms(el).length, 0)
    assert.match(q(el, `[data-goal="${GOAL}"] .rc-msg[data-tone=bad]`).textContent, /^Not saved\. Not found \(it may have been deleted elsewhere\)\./)
  })
}

test('pressing Yes twice at once sends one commit', async () => {
  let release = null
  const ctx = goalsCtx({ commit: () => new Promise((r) => { release = () => r({ ok: true, kind: 'goals', saved: true, revision: 8, line: 'Saved.' }) }) })
  const el = await openGoals(ctx)
  await click(byText(el, 'Mark goal as done'))
  const from = ctx.calls.length
  const yes = q(el, '[data-rc=confirm-complete] [data-rc=confirm-yes]')
  await act(async () => { for (let i = 0; i < 3; i += 1) yes.dispatchEvent(new window.MouseEvent('click', { bubbles: true })) })
  await settle()
  await click(yes)
  assert.deepEqual(sent(ctx, from), ['POST /goals/commit'], 'one commit is on its way')
  await act(async () => { release() }); await settle()
  assert.deepEqual(writes(ctx, from).map((c) => c.path), ['/goals/commit'])
  assert.equal(confirms(el).length, 0)
})

test('a commit refused after the confirm is shown where it was asked, once, and the confirm does not come back by itself', async () => {
  const ctx = goalsCtx({ commit: () => restError(409, { ok: false, code: 'intent_expired' }) })
  const el = await openGoals(ctx)
  const from = ctx.calls.length
  await click(byText(el, 'Delete'))
  await click(q(el, '[data-rc=confirm-delete] [data-rc=confirm-yes]'))
  assert.deepEqual(sent(ctx, from), ['POST /goals/preview', 'POST /goals/commit'])
  assert.equal(confirms(el).length, 0)
  assert.match(q(el, `[data-goal="${GOAL}"] .rc-msg[data-tone=bad]`).textContent, /^Not saved\. Ruby\u2019s check was too old to use\. Nothing was changed; try again\./)
  assert.ok(q(el, '[data-rc=goal-detail]'), 'the goal is still open: nothing was deleted')
})

// ---------------------------------------------------------------- stale / held / read only

test('an operation taken off the one-press list gets its confirm back, without touching the exported list', async () => {
  const ctx = goalsCtx()
  const el = document.createElement('div')
  document.body.appendChild(el)
  const root = createRoot(el)
  roots.push(root)
  const list = { goals: mod.ONE_PRESS.goals.filter((op) => op !== 'progress'), ideas: mod.ONE_PRESS.ideas }
  await act(async () => { root.render(React.createElement(mod.V5Panel, { ctx, tab: 'goals', desc: DESC5, st: fx('v5/status'), reload: async () => {}, onePressList: list })) })
  await settle()
  await click(q(el, `[data-goal="${GOAL}"] > button.rc-goal`))
  await type(q(el, '#rc-p-text'), 'Ran 6 km')
  await enter(q(el, '#rc-p-text'))
  assert.deepEqual(writes(ctx).map((c) => c.path), ['/goals/preview'], 'progress is off the list that was handed in: it waits')
  assert.equal(confirms(el).length, 1)
  assert.equal(confirms(el)[0].dataset.rc, 'confirm-progress')
  await click(q(confirms(el)[0], '[data-rc=confirm-yes]'))
  assert.deepEqual(writes(ctx).map((c) => c.path), ['/goals/preview', '/goals/commit'])
  await type(q(el, '#rc-n-text'), 'A note')
  await enter(q(el, '#rc-n-text'))
  assert.deepEqual(writes(ctx).slice(2).map((c) => [c.path, c.body.op.op]), [['/goals/preview', 'note'], ['/goals/commit', 'note']], 'a note is still one press')
  assert.ok(mod.ONE_PRESS.goals.includes('progress') && Object.isFrozen(mod.ONE_PRESS.goals))
})

test('review 10: one sentence per code, whichever place shows it; none says "review" for a press that had no review', () => {
  const plain = (code) => mod.v5ErrText({ code }).replace(`${code} \u2014 `, '')
  for (const code of ['stale_revision', 'digest_mismatch', 'intent_expired', 'intent_invalid']) {
    const said = [plain(code), mod.ideasErrPlain(code), mod.missionErrPlain(code)]
    assert.equal(new Set(said).size, 1, `${code}: Goals and notes, Routines and Prep work say the same thing: ${said.join(' | ')}`)
    assert.match(said[0], /Nothing was changed; try again\.$/)
    assert.doesNotMatch(said[0], /review|Reload|confirm/i, said[0])
  }
  assert.equal(plain('needs_v5'), mod.ideasErrPlain('needs_v5'))
  assert.equal(plain('needs_v5'), 'This needs a newer Ruby, one that has Goals.')
  assert.doesNotMatch(plain('goals_off'), /\.json|controls\//, 'no file name in the sentence')
})

// ---------------------------------------------------------------- Enter that only confirms an input method (repair rb 2)

// What Chromium on macOS sends when Enter accepts an input method's candidate: key Enter, isComposing true, keyCode 229.
const composingEnter = async (n, init) => {
  assert.ok(n, 'field exists')
  const ev = new window.KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true, ...init })
  await act(async () => { n.dispatchEvent(ev) }); await settle(); await settle()
  return ev
}
for (const [how, init] of [['isComposing', { isComposing: true, keyCode: 229 }], ['isComposing alone', { isComposing: true }], ['keyCode 229 alone', { keyCode: 229 }]]) {
  test(`review F3: Enter while an input method is composing (${how}) never creates a goal, a step, a progress entry or a note`, async () => {
    const ctx = goalsCtx()
    const el = await openGoals(ctx)
    await click(hook(el, 'goal-new'))
    const from = ctx.calls.length
    for (const [id, text] of [['#rc-g-title', '\u3052\u3093\u304d'], ['#rc-m-title', '\u304f\u3064'], ['#rc-p-text', '\u306f\u3057\u3063\u305f'], ['#rc-n-text', '\u30e1\u30e2']]) {
      await type(q(el, id), text)
      const ev = await composingEnter(q(el, id), init)
      assert.equal(ev.defaultPrevented, false, `${id}: the key is left to the input method`)
      assert.deepEqual(sent(ctx, from), [], `${id}: nothing was sent`)
      assert.equal(q(el, id).value, text, 'the text being composed is still in the field')
    }
    none(q(el, '.rc-msg[data-tone=ok]'))
    // The same key once the input method is done is a normal Enter: one preview, one commit.
    await enter(q(el, '#rc-p-text'))
    assert.deepEqual(writes(ctx, from).map((c) => [c.path, c.body.op.op, c.body.op.text]), [['/goals/preview', 'progress', '\u306f\u3057\u3063\u305f'], ['/goals/commit', 'progress', '\u306f\u3057\u3063\u305f']])
  })
}

// ---------------------------------------------------------------- an answer for a place the user has left (repair rb 5)

const deferred = () => { let resolve; const promise = new Promise((r) => { resolve = r }); return { promise, resolve } }
const steeringOk = (b) => ({ ok: true, kind: 'steering', intent: 's'.repeat(32), expires_in_s: 120, digest: 'e'.repeat(64), base_sha: 'absent', normalized: b.text, effects: ['Ruby would save the notes.'], target_profile: 'ruby' })

test('review F6: a Delete whose preview answers after the user opened Style is dropped: no hidden confirm, no lock on Style, nothing committed', async () => {
  const gate = deferred()
  const ctx = goalsCtx({ preview: async (b) => { await gate.promise; return pvFor(b) } })
  ctx.script['/steering/preview'] = steeringOk
  const el = await openGoals(ctx)
  const from = ctx.calls.length
  await click(hook(el, 'goal-delete'))
  await nav.openPlace(el, 'style')
  // Style is usable at once, while the old question is still on its way to Ruby.
  await type(q(el, '[data-rc=topics-tell] input'), 'birthdays')
  await click(hook(el, 'topic-add-tell'))
  assert.equal(hook(el, 'topics-save').disabled, false, 'not locked by a question asked on another place')
  await act(async () => { gate.resolve() }); await settle(); await settle()
  assert.equal(confirms(el).length, 0, 'the late answer opens no confirm')
  assert.equal(hook(el, 'topics-save').disabled, false)
  assert.equal(hook(el, 'topics-undo').disabled, false)
  await click(hook(el, 'topics-save'))
  assert.ok(hook(el, 'confirm-steering'), 'Style\u2019s own question opens')
  assert.deepEqual(writes(ctx, from).map((c) => c.path), ['/goals/preview', '/steering/preview'], 'the delete was never committed')
  await click(q(hook(el, 'confirm-steering'), '[data-rc=confirm-no]'))
  await nav.openPlace(el, 'helps', 'goals')
  assert.equal(confirms(el).length, 0, 'and nothing is waiting back on Goals')
  none(q(el, '.rc-msg[data-tone=ok]'))
  assert.equal(hook(el, 'goal-new').disabled, false)
})

test('a one-press answer that arrives after the user left Goals is not committed', async () => {
  for (const [where, go] of [['Routines', (el) => nav.openPlace(el, 'helps', 'routines')], ['Style', (el) => nav.openPlace(el, 'style')], ['Setup', (el) => nav.openPlace(el, 'setup')]]) {
    document.body.innerHTML = ''
    const gate = deferred()
    const ctx = goalsCtx({ preview: async (b) => { await gate.promise; return pvFor(b) } })
    const el = await openGoals(ctx)
    await type(q(el, '#rc-p-text'), 'Ran 6 km')
    const from = ctx.calls.length
    await enter(q(el, '#rc-p-text'))
    await go(el)
    await act(async () => { gate.resolve() }); await settle(); await settle()
    assert.deepEqual(writes(ctx, from).map((c) => c.path), ['/goals/preview'], `left for ${where}: the preview is not committed`)
    assert.equal(confirms(el).length, 0)
    await nav.openPlace(el, 'helps', 'goals')
    assert.equal(hook(el, 'goal-new').disabled, false, 'Goals is not left locked')
  }
})

test('a "Save these notes" answer that arrives after the user left Style is dropped; Goals is not locked by it', async () => {
  const gate = deferred()
  const ctx = goalsCtx()
  ctx.script['/steering/preview'] = async (b) => { await gate.promise; return steeringOk(b) }
  const el = await mount(ctx)
  await nav.openPlace(el, 'style')
  await type(q(el, '[data-rc=topics-tell] input'), 'birthdays')
  await click(hook(el, 'topic-add-tell'))
  const from = ctx.calls.length
  await click(hook(el, 'topics-save'))
  await nav.openPlace(el, 'helps', 'goals')
  await click(q(el, `[data-goal="${GOAL}"] > button.rc-goal`))
  assert.equal(hook(el, 'progress-add').closest('[data-rc=goal-detail]') !== null, true)
  await type(q(el, '#rc-p-text'), 'Ran 6 km')
  assert.equal(hook(el, 'progress-add').disabled, false, 'Goals is usable while the old question is still on its way')
  await act(async () => { gate.resolve() }); await settle(); await settle()
  assert.equal(confirms(el).length, 0)
  assert.equal(hook(el, 'progress-add').disabled, false)
  await click(hook(el, 'progress-add'))
  assert.deepEqual(writes(ctx, from).map((c) => c.path), ['/steering/preview', '/goals/preview', '/goals/commit'], 'the notes were never committed; the goal press works')
})

test('a commit already on its way when the user leaves still finishes, once, and the place they return to is not locked', async () => {
  const gate = deferred()
  const ctx = goalsCtx({ commit: async () => { await gate.promise; return { ok: true, kind: 'goals', saved: true, revision: 8, line: 'Saved by the test Ruby.' } } })
  const el = await openGoals(ctx)
  await type(q(el, '#rc-p-text'), 'Ran 6 km')
  const from = ctx.calls.length
  await enter(q(el, '#rc-p-text'))
  assert.deepEqual(writes(ctx, from).map((c) => c.path), ['/goals/preview', '/goals/commit'])
  await nav.openPlace(el, 'style')
  assert.equal(hook(el, 'topics-undo').disabled, true)
  await type(q(el, '[data-rc=topics-tell] input'), 'birthdays')
  await click(hook(el, 'topic-add-tell'))
  assert.equal(hook(el, 'topics-save').disabled, true, 'one write at a time: Style waits while Ruby is still saving')
  await act(async () => { gate.resolve() }); await settle(); await settle()
  assert.deepEqual(writes(ctx, from).map((c) => c.path), ['/goals/preview', '/goals/commit'], 'sent once')
  await nav.openPlace(el, 'helps', 'goals')
  assert.equal(hook(el, 'goal-new').disabled, false)
  assert.equal(confirms(el).length, 0)
})

const detailControls = (el) => [...q(el, '[data-rc=goal-detail]').querySelectorAll('button, input[type=checkbox]')]

test('stale (Ruby stopped answering): nothing can be sent from the Goals page, by button, checkbox, choice or Enter', async () => {
  const ctx = goalsCtx()
  const el = await openGoals(ctx)
  await click(hook(el, 'goal-new'))
  await type(q(el, '#rc-g-title'), 'Sleep by 11'); await type(q(el, '#rc-p-text'), 'Ran 6 km'); await type(q(el, '#rc-m-title'), 'Buy shoes'); await type(q(el, '#rc-n-text'), 'A note')
  await type(q(el, '#rc-e-title'), 'Run a fast 10k')
  ctx.box.fail = restError(503, { ok: false, code: 'ruby_unavailable' }); await poll(ctx)
  assert.ok(q(el, '[data-rc=stale]'))
  const from = ctx.calls.length
  for (const b of [hook(el, 'goal-add'), ...detailControls(el)]) assert.equal(b.disabled, true, `disabled while stale: ${b.textContent || b.type}`)
  for (const b of [hook(el, 'goal-add'), ...detailControls(el)]) await click(b)
  for (const id of ['#rc-g-title', '#rc-p-text', '#rc-m-title', '#rc-n-text']) await enter(q(el, id))
  assert.deepEqual(ctx.calls.slice(from).filter((c) => c.method === 'POST'), [], 'no preview, no commit')
  assert.equal(q(el, '#rc-p-text').value, 'Ran 6 km', 'what was typed is kept')
  ctx.box.fail = null; await poll(ctx)
  none(q(el, '[data-rc=stale]'))
  assert.equal(hook(el, 'progress-add').disabled, false, 'and it can be sent again once Ruby answers')
})

test('stale while a confirm is open: the confirm is withdrawn, so a late press cannot commit', async () => {
  const ctx = goalsCtx()
  const el = await openGoals(ctx)
  await click(byText(el, 'Delete'))
  assert.ok(q(el, '[data-rc=confirm-delete]'))
  const from = ctx.calls.length
  ctx.box.fail = restError(503, { ok: false, code: 'ruby_unavailable' }); await poll(ctx)
  none(q(el, '[data-rc=confirm-delete]'))
  assert.match(q(el, `[data-goal="${GOAL}"] .rc-msg[data-tone=warn]`).textContent, /withdrawn because Ruby could not be reached\. Nothing was saved/)
  assert.deepEqual(ctx.calls.slice(from).filter((c) => c.method === 'POST'), [])
})

test('held by an open confirm: every other control waits, and opening another goal withdraws the question unsent', async () => {
  const ctx = goalsCtx()
  const el = await openGoals(ctx)
  await click(hook(el, 'goal-new'))
  await type(q(el, '#rc-g-title'), 'Sleep by 11'); await type(q(el, '#rc-p-text'), 'Ran 6 km')
  await click(byText(el, 'Mark goal as done'))
  const box = q(el, '[data-rc=confirm-complete]')
  const from = ctx.calls.length
  const others = [hook(el, 'goal-add'), ...detailControls(el)].filter((b) => !box.contains(b))
  assert.ok(others.length >= 8)
  for (const b of others) assert.equal(b.disabled, true, `waits for the answer: ${b.textContent || b.type}`)
  for (const b of others) await click(b)
  await enter(q(el, '#rc-p-text')); await enter(q(el, '#rc-g-title'))
  assert.deepEqual(ctx.calls.slice(from).filter((c) => c.method === 'POST'), [], 'one question at a time')
  assert.equal(q(box, '[data-rc=confirm-yes]').disabled, false)
  // The question never shows under another goal: opening one withdraws it.
  await click(q(el, '[data-goal="emergency-fund"] > button.rc-goal'))
  assert.equal(confirms(el).length, 0)
  assert.deepEqual(writes(ctx, from), [], 'nothing was committed')
  assert.equal(q(el, '[data-goal="emergency-fund"] > button.rc-goal').getAttribute('aria-expanded'), 'true')
})

test('held (Ruby is paused): the Goals page asks Ruby exactly as before, and a refusal is shown with nothing committed', async () => {
  const held = fx('v4/status-v4-active')
  held.hold = { held: true, by: 'controls', command: 'pause', expires_at: '2026-12-14T13:05:00-05:00', liftable_from_ui: true }
  let refuse = false
  const ctx = goalsCtx({ settings: state4(held), preview: (b) => (refuse ? restError(409, { ok: false, code: 'held' }) : pvFor(b)) })
  const el = await openGoals(ctx)
  await type(q(el, '#rc-p-text'), 'Ran 6 km')
  let from = ctx.calls.length
  await click(byText(el, 'Log it'))
  assert.deepEqual(writes(ctx, from).map((c) => [c.path, c.body]), [['/goals/preview', { target_profile: 'ruby', op: { op: 'progress', goal: GOAL, text: 'Ran 6 km' } }],
    ['/goals/commit', commitBody({ op: 'progress', goal: GOAL, text: 'Ran 6 km' })]], 'the page adds no rule of its own: Ruby decides')
  refuse = true
  await type(q(el, '#rc-p-text'), 'Ran 7 km')
  from = ctx.calls.length
  await click(byText(el, 'Log it'))
  assert.deepEqual(sent(ctx, from), ['POST /goals/preview'])
  const bad = q(el, '.rc-msg[data-tone=bad]')
  assert.match(bad.textContent, /^Not saved\. Ruby did not accept this\. Nothing was changed\./)
  assert.equal(bad.dataset.code, 'held', 'a code this page has no words for is kept, under Technical details')
  assert.match(q(bad, 'details').textContent, /held/)
})

test('read only (goals off in Ruby): Enter sends nothing either, and the reason is said in plain words', async () => {
  const ctx = goalsCtx({ status: fx('v5/status-goals-off') })
  const el = await openGoals(ctx)
  assert.equal(hook(el, 'goals-readonly').textContent, 'Goals are off in Ruby. You can read them here; changes are refused until goals are turned on in Ruby.')
  assert.equal(byText(el, '+ New goal').disabled, true)
  await type(q(el, '#rc-p-text'), 'Ran 6 km'); await type(q(el, '#rc-m-title'), 'Buy shoes'); await type(q(el, '#rc-n-text'), 'A note'); await type(q(el, '#rc-e-title'), 'Other')
  for (const b of detailControls(el)) assert.equal(b.disabled, true, `disabled: ${b.textContent || b.type}`)
  for (const b of detailControls(el)) await click(b)
  for (const id of ['#rc-p-text', '#rc-m-title', '#rc-n-text']) await enter(q(el, id))
  assert.deepEqual(writes(ctx), [])
  assert.match(q(el, '.rc-goal').textContent, /Run a 10k/, 'the goals can still be read')

  document.body.innerHTML = ''
  const odd = fx('v5/status-goals-off'); odd.goals.switch = 'config'
  const el2 = await openGoals(goalsCtx({ status: odd }), { goal: false })
  assert.equal(hook(el2, 'goals-readonly').textContent, 'Ruby could not tell whether goals are on, so changes are refused. You can still read them here.')
  assert.equal(hook(el2, 'goals-readonly').dataset.code, 'config')
})

test('a goal that is done can only be deleted: every other control is off', async () => {
  const done = fx('v5/show-run-a-10k').goal
  done.status = 'completed'; done.closed_at = '2026-12-13T15:00:00+00:00'; done.milestones[0].done_at = '2026-12-13T09:00:00+00:00'
  const ctx = goalsCtx({ show: () => ({ ok: true, goal: done }) })
  const el = await openGoals(ctx)
  assert.equal(hook(el, 'goal-closed').textContent, 'This goal is done, so it can no longer be changed.')
  const on = detailControls(el).filter((b) => !b.disabled)
  assert.deepEqual(on.map((b) => b.textContent), ['Delete'])
  const step = q(el, '[data-step="1"]')
  assert.equal(step.dataset.done, 'true')
  assert.equal(q(step, 'input').checked, true)
  assert.match(step.textContent, /Run 5k twice.*done Dec 13/)
  await click(q(step, 'input'))
  assert.deepEqual(writes(ctx), [], 'a done step cannot be sent again')
})

// ---------------------------------------------------------------- what the page says

test('the list and the open goal use plain words: no header row, no profile name, no slugs, codes or ISO dates', async () => {
  const ctx = goalsCtx()
  const el = await openGoals(ctx)
  const region = q(el, '[aria-label="Ruby Goals"]')
  none(q(region, 'h1')); none(q(region, '.rc-head'))
  assert.doesNotMatch(region.textContent, /Profile:/)
  const card = q(region, 'section.rc-card[aria-label="Your goals"]')
  assert.equal(q(card, 'h2').textContent, 'Your goals')
  assert.match(card.textContent, /2 active, 1 completed/)
  const rows = [...card.querySelectorAll('.rc-b-goal')]
  assert.deepEqual(rows.map((r) => q(r, 'strong').textContent), ['Run a 10k', 'Emergency fund', 'Learn to bake bread'])
  assert.deepEqual(rows.map((r) => q(r, '.rc-goal .rc-muted').textContent), ['Health \u00b7 by May 1, 2027 \u00b7 0 of 1 step done \u00b7 1 update, last Dec 12', 'Finance \u00b7 by Dec 31, 2027', 'Interests'])
  assert.deepEqual(rows.map((r) => [q(r, '[data-rc=pill]').textContent, q(r, '[data-rc=pill]').dataset.tone]), [['On track', 'ok'], ['No status yet', 'none'], ['Done', 'ok']])
  assert.deepEqual(rows.map((r) => q(r, '.rc-goal').getAttribute('aria-expanded')), ['true', 'false', 'false'])
  for (const r of rows) assert.equal(q(r, '.rc-goal').tagName, 'BUTTON')
  const detail = hook(el, 'goal-detail')
  assert.ok(rows[0].contains(detail), 'the goal opens in place, under its own row')
  assert.deepEqual([...detail.querySelectorAll('h3')].map((h) => h.textContent), ['Steps', 'Progress', 'How is it going?'])
  assert.match(detail.textContent, /Why: Feel stronger/)
  assert.match(q(detail, '[data-step="1"]').textContent, /Run 5k twice.*due Jan 15, 2027/)
  assert.equal(q(detail, '[data-rc=goal-log] li').textContent, 'Dec 12 (you said): Ran 4 km on Saturday')
  const seg = q(detail, '[data-rc=seg-momentum]')
  assert.deepEqual([...seg.querySelectorAll('button')].map((b) => [b.textContent, b.getAttribute('aria-pressed')]), [['On track', 'true'], ['At risk', 'false'], ['Behind', 'false'], ['No status yet', 'false']])
  const shown = detail.textContent.replace(q(detail, '[data-rc=goal-notes]').textContent, '')
  assert.doesNotMatch(`${card.textContent.replace(detail.textContent, '')}${shown}`, /run-a-10k|on_track|2026-12-12|2027-05-01|goals\.json|revision|digest/)
  // Drive 2f: the file the notes are kept in is under its own closed disclosure inside Notes, word for word.
  const where = q(detail, '[data-rc=goal-notes] [data-rc=goal-notes-where]')
  assert.equal(where.tagName, 'DETAILS'); assert.equal(where.open, false)
  assert.equal(q(where, 'summary').textContent, 'Where these notes are kept')
  assert.equal(q(where, 'p').textContent, `Kept in ${fx('v5/show-run-a-10k').goal.notes_path}`)
  const notes = q(detail, '[data-rc=goal-notes]').cloneNode(true)
  for (const d of notes.querySelectorAll('details')) d.remove()
  assert.doesNotMatch(notes.textContent, /Kept in|GOAL\.md|goals\//, 'no file path in the open Notes section itself')
  for (const input of detail.querySelectorAll('input, select, textarea')) {
    assert.ok(input.getAttribute('aria-label') || (input.id && detail.querySelector(`label[for="${input.id}"]`)) || input.closest('label'), `labelled: ${input.id || input.type}`)
  }
  // Pressing the open goal again closes it; nothing is written by opening or closing.
  await click(q(rows[0], '.rc-goal'))
  none(hook(el, 'goal-detail'))
  assert.deepEqual(writes(ctx), [])
})

test('a slow answer for a goal that was left does not replace the goal that is open now', async () => {
  const pending = {}
  const ctx = goalsCtx({ show: (b) => new Promise((r) => { pending[b.goal] = () => r({ ok: true, goal: { ...fx('v5/show-run-a-10k').goal, slug: b.goal, title: `Title of ${b.goal}` } }) }) })
  const el = await openGoals(ctx, { goal: false })
  await click(q(el, `[data-goal="${GOAL}"] > button.rc-goal`))
  await click(q(el, '[data-goal="emergency-fund"] > button.rc-goal'))
  await act(async () => { pending['emergency-fund']() }); await settle()
  await act(async () => { pending[GOAL]() }); await settle()
  assert.equal(hook(el, 'goal-detail').getAttribute('aria-label'), 'Goal Title of emergency-fund')
  assert.ok(q(el, '[data-goal="emergency-fund"]').contains(hook(el, 'goal-detail')))
})

test('goalLine and bDate: plain words, the year only when it is not this year, nothing invented for missing data', () => {
  const now = Date.parse('2026-12-14T10:05:00-05:00')
  assert.equal(mod.bDate('2026-03-01', now), 'Mar 1')
  assert.equal(mod.bDate('2027-05-01', now), 'May 1, 2027')
  assert.equal(mod.bDate('2026-12-12', now), 'Dec 12', 'a plain date is read as written: no zone shift')
  // A moment in time is dated by this computer's clock (an evening tick in New York is not "tomorrow").
  for (const iso of ['2026-12-17T00:30:00+00:00', '2026-12-16T23:30:00-05:00', '2026-06-01T12:00:00Z']) {
    const t = new Date(iso); const months = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']
    assert.equal(mod.bDate(iso, now), `${months[t.getMonth()]} ${t.getDate()}${t.getFullYear() === new Date(now).getFullYear() ? '' : ', ' + t.getFullYear()}`, iso)
  }
  assert.equal(mod.bDate('2026-12-17T00:30:00+00:00', now), mod.bDate('2026-12-16T19:30:00-05:00', now), 'the same moment is the same day however Ruby wrote it')
  for (const bad of [null, undefined, '', 'soon', '2026-13-01', 20261212]) assert.equal(mod.bDate(bad, now), '\u2014')
  const g = { category: 'health', target_date: null, milestones_total: 0, milestones_done: 0, entries: 0, last_entry_at: null, status: 'active', notes_changed_outside: false }
  assert.equal(mod.goalLine(g, now), 'Health')
  assert.equal(mod.goalLine({ ...g, category: 'getting_fit', target_date: '2026-12-31', milestones_total: 3, milestones_done: 2, entries: 2, last_entry_at: '2026-12-01T08:00:00+00:00' }, now),
    'Getting fit \u00b7 by Dec 31 \u00b7 2 of 3 steps done \u00b7 2 updates, last Dec 1')
  assert.equal(mod.goalLine({ ...g, status: 'on_hold', notes_changed_outside: true }, now), 'Health \u00b7 on hold \u00b7 notes edited outside Ruby')
  assert.equal(mod.goalLine({ ...g, status: 'completed' }, now), 'Health')
})

test('Ruby could not read the goals, or one goal: plain words, with Ruby\u2019s code under Technical details', async () => {
  const broken = fx('v5/status'); broken.goals = { ok: false, code: 'store_version' }
  let el = await openGoals(goalsCtx({ status: broken }), { goal: false })
  let bad = q(el, '[aria-label="Ruby Goals"] .rc-msg[data-tone=bad]')
  assert.match(bad.textContent, /^Ruby did not report on your goals\./)
  assert.equal(bad.dataset.code, 'store_version')
  none(q(el, '[data-rc=goal-new]'))

  document.body.innerHTML = ''
  const ctx = goalsCtx({ show: () => restError(404, { ok: false, code: 'not_found' }) })
  el = await openGoals(ctx)
  bad = q(el, `[data-goal="${GOAL}"] .rc-msg[data-tone=bad]`)
  assert.match(bad.textContent, /^This goal could not be read\. Not found \(it may have been deleted elsewhere\)\./)
  none(hook(el, 'goal-detail'))
  assert.deepEqual(writes(ctx), [])
})
