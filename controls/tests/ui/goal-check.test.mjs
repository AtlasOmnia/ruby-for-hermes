// Goal check at entry (Ruby's "goal help") on the Goals page: off unless Ruby's goals view says check: 'on'. On:
// "Add goal" and "Save changes to this goal" (a changed name or date) first ask POST /goals/check. A clearer wording
// opens a box with Use this / Edit / Keep mine, one or two questions a box with Edit my goal / Save as it is, and
// nothing is saved until a button is pressed. No answer, or nothing to show, saves exactly as without the check.
// Every test pins the requests the page sends. jsdom with the host Desktop's own React, plugin.js unmodified.
// Invented goals only; no network.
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
const GOAL = 'run-a-10k'
const NONCE = 'n'.repeat(32)
const DIGEST = 'd'.repeat(64)
const pvFor = (b) => ({ ok: true, kind: 'goals', intent: NONCE, expires_in_s: 120, digest: DIGEST, normalized: clone(b.op),
  effects: [`Ruby would do \u201c${b.op.op}\u201d.`, 'Nothing is scheduled.'], base_revision: 7, target_profile: 'ruby' })
const REWRITE = { ok: true, check: { verdict: 'rewrite', title: 'Save $3,200 for a used piano', target: '2027-08-31' } }
const ASK = { ok: true, check: { verdict: 'ask', questions: ['How many trees are in the orchard today?', 'Do you mean the end of 2026 or the end of 2027?'] } }

// A Ruby with the frozen goals. check: what POST /goals/check answers (a value, an Error, or a function); on: her switch.
// preview, commit: what the save answers, when a test wants a refusal.
const SAVED = { ok: true, kind: 'goals', saved: true, revision: 8, line: 'Saved by the test Ruby.' }
function goalsCtx({ on = true, check = { ok: true, check: null }, preview = (b) => pvFor(b), commit = () => SAVED } = {}) {
  const calls = []
  const status = fx('v5/status')
  if (on) status.goals.check = 'on'
  const script = { '/state': state4, '/v5/state': () => v5state(status), '/goals/show': () => ({ ok: true, goal: fx('v5/show-run-a-10k').goal }),
    '/goals/preview': preview, '/goals/commit': commit, '/goals/check': check }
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
async function mount(ctx) {
  const el = document.createElement('div')
  document.body.appendChild(el)
  const root = createRoot(el)
  roots.push(root)
  await act(async () => { root.render(React.createElement(mod.ControlsRoot, { ctx })) })
  await settle(); await settle()
  return el
}
const q = (el, s) => el.querySelector(s)
const hook = (el, name) => el.querySelector(`[data-rc="${name}"]`)
async function click(n) { assert.ok(n, 'element to click exists'); await act(async () => { n.dispatchEvent(new window.MouseEvent('click', { bubbles: true })) }); await settle() }
async function type(n, v) {
  assert.ok(n, 'field exists')
  const proto = n.tagName === 'SELECT' ? window.HTMLSelectElement.prototype : window.HTMLInputElement.prototype
  Object.getOwnPropertyDescriptor(proto, 'value').set.call(n, String(v))
  await act(async () => { n.dispatchEvent(new window.Event(n.tagName === 'SELECT' ? 'change' : 'input', { bubbles: true })) })
}
// What the page sent since `from`: the writes and the check, in order (the goal read and the state reads left out).
const sent = (ctx, from = 0) => ctx.calls.slice(from).filter((c) => c.method === 'POST' && c.path !== '/goals/show').map((c) => c.path)
const bodyOf = (ctx, path, nth = 0) => ctx.calls.filter((c) => c.path === path)[nth].body
async function openGoals(ctx, { goal = false } = {}) {
  const el = await mount(ctx)
  await nav.openPlace(el, 'helps', 'goals')
  if (goal) await click(q(el, `[data-goal="${GOAL}"] > button.rc-goal`))
  return el
}
async function typeNew(el, title, extra = {}) {
  await click(hook(el, 'goal-new'))
  await type(q(el, '#rc-g-title'), title)
  for (const [id, v] of Object.entries(extra)) await type(q(el, id), v)
}
const realNow = Date.now

test.beforeEach(() => { sdk.host.state.profile.set('ruby'); document.body.innerHTML = ''; Date.now = () => Date.parse('2026-12-28T19:30:00-05:00') })
test.afterEach(async () => { for (const r of roots.splice(0)) await act(async () => r.unmount()); Date.now = realNow })

test('goalCheckShown: a wording or one or two questions, and nothing else', () => {
  assert.deepEqual(mod.goalCheckShown(REWRITE), REWRITE.check)
  assert.deepEqual(mod.goalCheckShown({ ok: true, check: { verdict: 'rewrite', title: 'Run a 10 km race', target: null } }), { verdict: 'rewrite', title: 'Run a 10 km race', target: null })
  assert.deepEqual(mod.goalCheckShown(ASK), ASK.check)
  const none = [null, undefined, 'ok', {}, { ok: true }, { ok: true, check: null }, { ok: false, check: REWRITE.check }, { ok: true, check: { verdict: 'clear' } },
    { ok: true, check: { verdict: 'rewrite', title: '' } }, { ok: true, check: { verdict: 'rewrite', title: '   ' } }, { ok: true, check: { verdict: 'rewrite', title: 'x'.repeat(121) } },
    { ok: true, check: { verdict: 'rewrite', title: 'Run', target: 'next June' } }, { ok: true, check: { verdict: 'rewrite', title: 7 } },
    { ok: true, check: { verdict: 'ask', questions: [] } }, { ok: true, check: { verdict: 'ask', questions: ['a?', 'b?', 'c?'] } },
    { ok: true, check: { verdict: 'ask', questions: ['a?', 7] } }, { ok: true, check: { verdict: 'ask', questions: ['x'.repeat(141)] } }, { ok: true, check: { verdict: 'ask' } },
    { ok: true, check: { verdict: 'advise', questions: ['Try less.'] } }]
  for (const r of none) assert.equal(mod.goalCheckShown(r), null, JSON.stringify(r))
})

test('switch off: Add goal and Save changes never ask for a check, and the page says nothing about one', async () => {
  const ctx = goalsCtx({ on: false, check: REWRITE })
  const el = await openGoals(ctx, { goal: true })
  assert.equal(hook(el, 'goal-check-on'), null)
  await typeNew(el, 'save 3200 dollars, used piano, by August 31')
  await click(hook(el, 'goal-add'))
  assert.deepEqual(sent(ctx), ['/goals/preview', '/goals/commit'])
  assert.equal(hook(el, 'goal-check'), null)
  const from = ctx.calls.length
  await type(q(el, '#rc-e-title'), 'Run a fast 10k')
  await click(hook(el, 'goal-save'))
  assert.deepEqual(sent(ctx, from), ['/goals/preview', '/goals/commit'])
  assert.equal(ctx.calls.some((c) => c.path === '/goals/check'), false)
})

test('on, a clearer wording: nothing is saved until a button is pressed; Use this saves her wording through preview and commit', async () => {
  const ctx = goalsCtx({ check: REWRITE })
  const el = await openGoals(ctx)
  assert.ok(hook(el, 'goal-check-on'), 'the page says the check is on')
  await typeNew(el, 'save 3200 dollars, used piano, by August 31', { '#rc-g-why': 'For the school hall' })
  await click(hook(el, 'goal-add'))
  assert.deepEqual(sent(ctx), ['/goals/check'], 'only the check was asked')
  assert.deepEqual(bodyOf(ctx, '/goals/check'), { target_profile: 'ruby', title: 'save 3200 dollars, used piano, by August 31', why: 'For the school hall' })
  const box = hook(el, 'goal-check')
  assert.equal(box.getAttribute('data-verdict'), 'rewrite')
  assert.equal(hook(box, 'goal-check-wording').textContent, 'Clearer wording: Save $3,200 for a used piano (finish by 2027-08-31)')
  assert.deepEqual([...box.querySelectorAll('button')].map((b) => b.textContent), ['Use this', 'Edit', 'Keep mine'])
  assert.equal(hook(el, 'goal-add').disabled, true, 'the form waits for the answer')
  await click(hook(box, 'goal-check-use'))
  assert.deepEqual(sent(ctx), ['/goals/check', '/goals/preview', '/goals/commit'])
  const op = { op: 'create', title: 'Save $3,200 for a used piano', category: 'health', why: 'For the school hall', target: '2027-08-31' }
  assert.deepEqual(bodyOf(ctx, '/goals/preview'), { target_profile: 'ruby', op })
  assert.deepEqual(bodyOf(ctx, '/goals/commit').op, op)
  assert.equal(hook(el, 'goal-check'), null)
  assert.match(hook(el, 'b-note').textContent, /Saved by Ruby: your new goal\./)
})

test('on, a clearer wording: Keep mine saves what was typed, and Edit puts her wording in the form and saves nothing', async () => {
  const ctx = goalsCtx({ check: REWRITE })
  const el = await openGoals(ctx)
  await typeNew(el, 'save 3200 dollars, used piano, by August 31')
  await click(hook(el, 'goal-add'))
  await click(hook(el, 'goal-check-edit'))
  assert.deepEqual(sent(ctx), ['/goals/check'], 'Edit sends nothing')
  assert.equal(hook(el, 'goal-check'), null)
  assert.equal(q(el, '#rc-g-title').value, 'Save $3,200 for a used piano')
  assert.equal(q(el, '#rc-g-target').value, '2027-08-31')
  await type(q(el, '#rc-g-title'), 'save 3200 dollars, used piano')
  await click(hook(el, 'goal-add'))
  await click(hook(el, 'goal-check-keep'))
  assert.deepEqual(sent(ctx), ['/goals/check', '/goals/check', '/goals/preview', '/goals/commit'])
  assert.deepEqual(bodyOf(ctx, '/goals/check', 1), { target_profile: 'ruby', title: 'save 3200 dollars, used piano', target: '2027-08-31' })
  assert.deepEqual(bodyOf(ctx, '/goals/preview').op, { op: 'create', title: 'save 3200 dollars, used piano', category: 'health', target: '2027-08-31' })
})

test('on, questions: at most two are listed; Edit my goal keeps the text and sends nothing; Save as it is saves what was typed', async () => {
  const ctx = goalsCtx({ check: ASK })
  const el = await openGoals(ctx)
  await typeNew(el, 'plant more trees by the end of the year')
  await click(hook(el, 'goal-add'))
  const box = hook(el, 'goal-check')
  assert.equal(box.getAttribute('data-verdict'), 'ask')
  assert.deepEqual([...hook(box, 'goal-check-questions').querySelectorAll('li')].map((li) => li.textContent), ASK.check.questions)
  assert.deepEqual([...box.querySelectorAll('button')].map((b) => b.textContent), ['Edit my goal', 'Save as it is'])
  await click(hook(box, 'goal-check-edit'))
  assert.deepEqual(sent(ctx), ['/goals/check'])
  assert.equal(hook(el, 'goal-check'), null)
  assert.equal(q(el, '#rc-g-title').value, 'plant more trees by the end of the year')
  await click(hook(el, 'goal-add'))
  await click(hook(el, 'goal-check-keep'))
  assert.deepEqual(sent(ctx), ['/goals/check', '/goals/check', '/goals/preview', '/goals/commit'])
  assert.deepEqual(bodyOf(ctx, '/goals/preview').op, { op: 'create', title: 'plant more trees by the end of the year', category: 'health' })
})

for (const [why, check] of [['nothing to show', { ok: true, check: null }], ['Ruby did not answer in time', new Error('503: {"ok":false,"code":"ruby_unavailable"}')],
  ['an older backend without the route', undefined], ['three questions', { ok: true, check: { verdict: 'ask', questions: ['a?', 'b?', 'c?'] } }],
  ['a reply that is not a check', { ok: true, check: { verdict: 'advise', title: 'Aim lower' } }]]) {
  test(`on, ${why}: the goal saves as it always has, with no box`, async () => {
    const ctx = goalsCtx({ check })
    const el = await openGoals(ctx)
    await typeNew(el, 'Run a 10k race', { '#rc-g-target': '2027-05-01' })
    await click(hook(el, 'goal-add'))
    assert.deepEqual(sent(ctx), ['/goals/check', '/goals/preview', '/goals/commit'])
    assert.deepEqual(bodyOf(ctx, '/goals/preview').op, { op: 'create', title: 'Run a 10k race', category: 'health', target: '2027-05-01' })
    assert.equal(hook(el, 'goal-check'), null)
    assert.match(hook(el, 'b-note').textContent, /Saved by Ruby: your new goal\./)
  })
}

test('on, an existing goal: how it is going, what it is about and why it matters never ask for a check', async () => {
  const ctx = goalsCtx({ check: REWRITE })
  const el = await openGoals(ctx, { goal: true })
  await click(q(el, '[data-rc=seg-momentum] button[data-value=at_risk]'))
  await type(q(el, '#rc-e-cat'), 'career'); await type(q(el, '#rc-e-why'), 'Race with my sister')
  await click(hook(el, 'goal-save'))
  assert.deepEqual(sent(ctx), ['/goals/preview', '/goals/commit', '/goals/preview', '/goals/commit'])
  assert.equal(hook(el, 'goal-check'), null)
})

test('on, an existing goal: a changed name is read with its date and reason, and Use this changes only what differs', async () => {
  const ctx = goalsCtx({ check: { ok: true, check: { verdict: 'rewrite', title: 'Run a 10 km race in under 60 minutes', target: '2027-05-01' } } })
  const el = await openGoals(ctx, { goal: true })
  await type(q(el, '#rc-e-title'), 'run 10k under 60')
  await click(hook(el, 'goal-save'))
  assert.deepEqual(sent(ctx), ['/goals/check'])
  assert.deepEqual(bodyOf(ctx, '/goals/check'), { target_profile: 'ruby', title: 'run 10k under 60', target: '2027-05-01', why: 'Feel stronger' })
  const box = q(el, `[data-goal="${GOAL}"] [data-rc=goal-check]`)
  assert.ok(box, 'the box is inside the goal that asked')
  await click(hook(box, 'goal-check-use'))
  assert.deepEqual(sent(ctx), ['/goals/check', '/goals/preview', '/goals/commit'])
  assert.deepEqual(bodyOf(ctx, '/goals/preview').op, { op: 'update', goal: GOAL, title: 'Run a 10 km race in under 60 minutes' })   // the date is already Ruby's
})

// ---- Nothing he typed is lost when the page is left while Ruby is still reading (up to a minute on a busy model).
// Her answer has nowhere to be shown, so the goal is saved as typed, by the same preview and commit as with the check off.
const TYPED = { op: 'create', title: 'read more books', category: 'health', why: 'For the long winter', target: '2027-05-01' }
// Add goal pressed with the check still out: { ctx, el, answer(value) }.
async function reading(opts = {}) {
  let answer
  const ctx = goalsCtx({ check: () => new Promise((r) => { answer = r }), ...opts })
  const el = await openGoals(ctx)
  await typeNew(el, TYPED.title, { '#rc-g-why': TYPED.why, '#rc-g-target': TYPED.target })
  await click(hook(el, 'goal-add'))
  assert.match(hook(el, 'b-note').textContent, /Ruby is reading your goal/)
  assert.deepEqual(sent(ctx), ['/goals/check'])
  return { ctx, el, answer: async (v) => { await act(async () => { answer(v) }); await settle(); await settle() } }
}

for (const [why, reply] of [['a question', ASK], ['a clearer wording', REWRITE], ['nothing', { ok: true, check: null }], ['no answer in time', new Error('503: {"ok":false,"code":"ruby_unavailable"}')]]) {
  test(`on: Goals is left while Ruby is still reading, and she then has ${why}: the goal is saved exactly as typed`, async () => {
    const { ctx, el, answer } = await reading(reply instanceof Error ? { check: () => new Promise((_r, no) => { ctx0.no = no }) } : {})
    await nav.openPlace(el, 'style')
    assert.deepEqual(sent(ctx), ['/goals/check'], 'nothing more is sent until she has answered')
    if (reply instanceof Error) { await act(async () => { ctx0.no(reply) }); await settle(); await settle() } else await answer(reply)
    assert.deepEqual(sent(ctx), ['/goals/check', '/goals/preview', '/goals/commit'])
    assert.deepEqual(bodyOf(ctx, '/goals/preview'), { target_profile: 'ruby', op: TYPED })
    assert.deepEqual(bodyOf(ctx, '/goals/commit'), { target_profile: 'ruby', intent: NONCE, digest: DIGEST, base_revision: 7, op: TYPED })   // her wording is not used
    await nav.openPlace(el, 'helps', 'goals')
    assert.equal(hook(el, 'goal-check'), null, 'her answer is not shown later')
    assert.equal(hook(el, 'goal-left').getAttribute('data-saved'), 'true')
    assert.match(hook(el, 'goal-left').textContent, /Ruby saved it as you typed it\./)
    assert.equal(hook(el, 'goal-left-typed').textContent, 'What you typed: \u201cread more books\u201d, finish by 2027-05-01, why it matters: For the long winter')
    assert.equal(hook(el, 'goal-new').disabled, false)
    await click(hook(el, 'goal-left-close'))
    assert.equal(hook(el, 'goal-left'), null)
    assert.deepEqual(sent(ctx), ['/goals/check', '/goals/preview', '/goals/commit'], 'it is saved once')
  })
}
const ctx0 = {}

test('on: coming back to Goals before Ruby has answered: the page says the goal will be saved as typed and takes no other change meanwhile', async () => {
  const { ctx, el, answer } = await reading()
  await nav.openPlace(el, 'style'); await nav.openPlace(el, 'helps', 'goals')
  assert.match(hook(el, 'goal-behind').textContent, /still reading the goal you typed before you left the Goals page\. It will be saved as you typed it: \u201cread more books\u201d, finish by 2027-05-01, why it matters: For the long winter\. Other changes here wait until then\./)
  assert.equal(hook(el, 'goal-new').disabled, false)
  await typeNew(el, 'a second goal')
  assert.equal(hook(el, 'goal-add').disabled, true, 'no second save starts while the first is on its way')
  await click(hook(el, 'goal-add'))
  assert.deepEqual(sent(ctx), ['/goals/check'])
  await answer(ASK)
  assert.deepEqual(sent(ctx), ['/goals/check', '/goals/preview', '/goals/commit'])
  assert.deepEqual(bodyOf(ctx, '/goals/commit').op, TYPED)
  assert.equal(hook(el, 'goal-behind'), null)
  assert.equal(hook(el, 'goal-left').getAttribute('data-saved'), 'true')
  assert.equal(q(el, '#rc-g-title').value, 'a second goal', 'what is being typed now is not touched')
  assert.equal(hook(el, 'goal-add').disabled, false)
})

test('on: the whole page goes away while Ruby is still reading: the goal is still saved as typed', async () => {
  const { ctx, answer } = await reading()
  for (const r of roots.splice(0)) await act(async () => r.unmount())
  await answer(REWRITE)
  assert.deepEqual(sent(ctx), ['/goals/check', '/goals/preview', '/goals/commit'])
  assert.deepEqual(bodyOf(ctx, '/goals/commit').op, TYPED)
  const again = await openGoals(ctx)                         // the same plugin, opened again
  assert.equal(hook(again, 'goal-left').getAttribute('data-saved'), 'true')
  assert.match(hook(again, 'goal-left-typed').textContent, /\u201cread more books\u201d/)
})

for (const [why, opts, code, says] of [
  ['Ruby refuses the save', { preview: () => new Error('409: {"ok":false,"code":"work_content"}') }, 'work_content', /Not saved\. You left this page while Ruby was reading your goal\./],
  ['the save does not go through', { commit: () => new Error('503: {"ok":false,"code":"ruby_unavailable"}') }, 'ruby_unavailable', /Not saved\./],
  ['Ruby wants a yes for it', { preview: (b) => ({ ...pvFor(b), warning: 'look at this first' }) }, 'needs_your_yes', /Ruby needs your yes before she saves this change\./]]) {
  test(`on: Goals is left while Ruby is reading and ${why}: nothing is saved, and what was typed is kept and put back in the form`, async () => {
    const { ctx, el, answer } = await reading(opts)
    await nav.openPlace(el, 'style')
    await answer(ASK)
    assert.equal(sent(ctx).includes('/goals/commit'), 'commit' in opts)
    await nav.openPlace(el, 'helps', 'goals')
    const note = hook(el, 'goal-left')
    assert.equal(note.getAttribute('data-saved'), 'false'); assert.equal(note.getAttribute('data-code'), code)
    assert.match(note.textContent, says); assert.match(note.textContent, /What you typed is kept here\./)
    assert.equal(hook(el, 'goal-left-typed').textContent, 'What you typed: \u201cread more books\u201d, finish by 2027-05-01, why it matters: For the long winter')
    assert.equal(q(el, '#rc-g-title').value, 'read more books')
    assert.equal(q(el, '#rc-g-why').value, 'For the long winter'); assert.equal(q(el, '#rc-g-target').value, '2027-05-01')
    assert.equal(hook(el, 'goal-add').disabled, false, 'it can be saved again from here')
  })
}

test('on: the page goes away, the save is refused, and the page is opened again: what was typed is shown, as text', async () => {
  let answer
  const ctx = goalsCtx({ check: () => new Promise((r) => { answer = r }), preview: () => new Error('409: {"ok":false,"code":"stale_revision"}') })
  const el = await openGoals(ctx)
  await typeNew(el, 'read <b>more</b> books')
  await click(hook(el, 'goal-add'))
  for (const r of roots.splice(0)) await act(async () => r.unmount())
  await act(async () => { answer(ASK) }); await settle(); await settle()
  assert.deepEqual(sent(ctx), ['/goals/check', '/goals/preview'])
  const again = await openGoals(ctx)
  assert.equal(hook(again, 'goal-left').getAttribute('data-saved'), 'false')
  assert.equal(hook(again, 'goal-left-typed').textContent, 'What you typed: \u201cread <b>more</b> books\u201d')
  assert.equal(hook(again, 'goal-left').querySelectorAll('b').length, 0)
  assert.equal(q(again, '#rc-g-title').value, 'read <b>more</b> books')
  assert.equal(hook(await openGoals(goalsCtx()), 'goal-left'), null, 'another plugin context has no such note')
})

test('on: a goal that was not saved while the page was left is saved from the form it was put back in, and the note goes', async () => {
  const box = { refuse: true }
  const { ctx, el, answer } = await reading({ preview: (b) => (box.refuse ? new Error('409: {"ok":false,"code":"stale_revision"}') : pvFor(b)) })
  await nav.openPlace(el, 'style')
  await answer(REWRITE)
  await nav.openPlace(el, 'helps', 'goals')
  assert.equal(hook(el, 'goal-left').getAttribute('data-saved'), 'false')
  box.refuse = false
  const from = ctx.calls.length
  await click(hook(el, 'goal-add'))
  await answer({ ok: true, check: null })
  assert.deepEqual(sent(ctx, from), ['/goals/check', '/goals/preview', '/goals/commit'])
  assert.deepEqual(ctx.calls.filter((c) => c.path === '/goals/commit')[0].body.op, TYPED)
  assert.equal(hook(el, 'goal-left'), null)
  assert.match(hook(el, 'b-note').textContent, /Saved by Ruby: your new goal\./)
})

test('on: a changed name of an existing goal is saved as typed too when its page is left while Ruby is reading', async () => {
  let answer
  const ctx = goalsCtx({ check: () => new Promise((r) => { answer = r }) })
  const el = await openGoals(ctx, { goal: true })
  await type(q(el, '#rc-e-title'), 'run 10k under 60')
  await click(hook(el, 'goal-save'))
  await nav.openPlace(el, 'style')
  await act(async () => { answer({ ok: true, check: { verdict: 'rewrite', title: 'Run a 10 km race in under 60 minutes', target: '2027-05-01' } }) }); await settle(); await settle()
  assert.deepEqual(sent(ctx), ['/goals/check', '/goals/preview', '/goals/commit'])
  assert.deepEqual(bodyOf(ctx, '/goals/commit').op, { op: 'update', goal: GOAL, title: 'run 10k under 60' })
  await nav.openPlace(el, 'helps', 'goals')
  assert.equal(hook(el, 'goal-left-typed').textContent, 'What you typed: \u201crun 10k under 60\u201d')
})

for (const [what, reply] of [['question', ASK], ['clearer wording', REWRITE]]) {
  test(`on: her ${what} is on screen and Goals is left before he chooses: nothing is saved, and what he typed comes back with "Not saved"`, async () => {
    const { ctx, el, answer } = await reading()
    await answer(reply)
    assert.ok(hook(el, 'goal-check'))
    await nav.openPlace(el, 'style'); await nav.openPlace(el, 'helps', 'goals')
    assert.deepEqual(sent(ctx), ['/goals/check'], 'nothing is saved without his choice')
    assert.equal(hook(el, 'goal-check'), null)
    const note = hook(el, 'goal-left')
    assert.equal(note.getAttribute('data-saved'), 'false'); assert.equal(note.getAttribute('data-code'), 'not_chosen')
    assert.match(note.textContent, /Not saved\. You left this page before you chose what to do with your goal\. What you typed is kept here\./)
    assert.equal(q(el, '#rc-g-title').value, 'read more books')
    assert.equal(q(el, '#rc-g-why').value, 'For the long winter'); assert.equal(q(el, '#rc-g-target').value, '2027-05-01')
    assert.equal(hook(el, 'goal-add').disabled, false)
  })
}

test('on: her question is on screen and the whole page goes away: what he typed is there when the page is opened again', async () => {
  const { ctx, answer } = await reading()
  await answer(ASK)
  for (const r of roots.splice(0)) await act(async () => r.unmount())
  const again = await openGoals(ctx)
  assert.deepEqual(sent(ctx), ['/goals/check'])
  assert.equal(hook(again, 'goal-left').getAttribute('data-code'), 'not_chosen')
  assert.equal(q(again, '#rc-g-title').value, 'read more books')
})

test('on: staying on Goals, a question still waits for his choice and nothing is saved before it', async () => {
  const { ctx, el, answer } = await reading()
  await answer(ASK)
  assert.deepEqual(sent(ctx), ['/goals/check'])
  assert.ok(hook(el, 'goal-check') && !hook(el, 'goal-left') && !hook(el, 'goal-behind'))
  assert.equal(q(el, '#rc-g-title').value, 'read more books')
})
