// "First goal and topics" (issue #26): the skippable first step on Home and Setup. It must use Ruby's own goal and notes
// writes, show the exact text and wait for a confirm, change nothing when skipped, never touch what is already there, and
// never save anything twice. The double below keeps goals and one notes page the way Ruby does. Invented goals only.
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
const restError = (status, body) => new Error(`${status}: ${JSON.stringify(body)}`)

let nonce = 0
const shaOf = (t) => (t === null ? 'absent' : `sha-${t.length}-${[...t].reduce((a, c) => (a * 31 + c.codePointAt(0)) % 1000003, 7)}`)
function ruby({ page = null, goals = [], goalsOver = {}, steerOver = {}, storage = {}, more = null } = {}) {
  const box = { page, goals: goals.map((g, i) => ({ status: 'active', milestones: [], category: 'other', slug: `old-${i}`, ...g })), rev: goals.length, calls: [], hook: null, stored: { ...storage }, minted: new Map() }
  const status = () => {
    const st = fx('v5/status')
    const row = fx('v5/status').goals.goals[0]
    st.goals = { ok: true, switch: 'on', writable: true, revision: box.rev, active: box.goals.length, completed: 0,
      goals: box.goals.map((g) => ({ ...row, slug: g.slug, title: g.title, category: g.category, status: g.status, parent: null, milestones_total: g.milestones.length, milestones_done: 0 })), ...goalsOver }
    const text = box.page === null ? '' : box.page
    st.steering = { ...st.steering, exists: box.page !== null, text, chars: text.length, sha: shaOf(box.page), switch: 'on', ...steerOver }
    return st
  }
  const mint = (kind, body, base) => { const intent = `n${++nonce}`.padEnd(32, 'x'); box.minted.set(intent, JSON.stringify([kind, body, base])); return intent }
  const redeem = (kind, b, body, base) => { const ok = box.minted.get(b.intent) === JSON.stringify([kind, body, base]); box.minted.delete(b.intent); if (!ok) throw restError(409, { ok: false, code: 'intent_invalid' }) }
  const norm = (op) => Object.fromEntries(Object.entries(op).map(([k, v]) => [k, String(v).split(/\s+/).join(' ').trim()]))
  const h = {
    '/state': () => state4, '/v5/state': () => v5state(status()),
    '/goals/preview': (b) => ({ ok: true, kind: 'goals', intent: mint('goals', b.op, box.rev), expires_in_s: 120, digest: 'd', normalized: norm(b.op), effects: ['Ruby says what it does.'], base_revision: box.rev, target_profile: 'ruby' }),
    '/goals/commit': (b) => {
      redeem('goals', b, b.op, b.base_revision)
      assert.equal(b.base_revision, box.rev)
      box.rev += 1
      if (b.op.op === 'create') { const slug = `new-${box.rev}`; box.goals.push({ slug, title: norm(b.op).title, category: b.op.category, status: 'active', milestones: [] }); return { ok: true, kind: 'goals', saved: true, revision: box.rev, goal: slug, line: 'Saved goal.' } }
      box.goals.find((g) => g.slug === b.op.goal).milestones.push({ id: box.rev, title: b.op.title, done_at: null })
      return { ok: true, kind: 'goals', saved: true, revision: box.rev, line: 'Added.' }
    },
    '/goals/show': (b) => ({ ok: true, goal: clone(box.goals.find((g) => g.slug === b.goal)), revision: box.rev }),
    '/steering/preview': (b) => ({ ok: true, kind: 'steering', intent: mint('steering', b.text, shaOf(box.page)), expires_in_s: 120, digest: 'd', base_sha: shaOf(box.page), normalized: b.text.trimEnd() ? `${b.text.trimEnd()}\n` : '', effects: ['Ruby says what it does.'], target_profile: 'ruby' }),
    '/steering/commit': (b) => { redeem('steering', b, b.text, b.base_sha); box.page = b.text; return { ok: true, kind: 'steering', saved: true, sha: shaOf(box.page), chars: b.text.length } }
  }
  if (more) Object.assign(h, more(box, { mint, redeem }))
  const ctx = { source: 'plugin:ruby-controls', box, running: 0, register: () => () => {}, registerMany: () => () => {}, onDispose: () => {},
    storage: { get: (k, d) => (k in box.stored ? box.stored[k] : d), set: (k, v) => { box.stored[k] = v }, remove: (k) => { delete box.stored[k] } },
    setInterval: (f) => { ctx.poll = f; ctx.running += 1; return () => { ctx.running -= 1 } }, setTimeout: (f, ms) => { const x = setTimeout(f, ms); x.unref(); return () => clearTimeout(x) },
    rest: async (path, opts = {}) => {
      const body = opts.body === undefined ? undefined : clone(opts.body)
      box.calls.push({ path, method: opts.method || 'GET', body })
      const run = async () => { if (!h[path]) throw new Error('404: {"detail":"Not Found"}'); return clone(await h[path](body)) }
      return box.hook ? box.hook(path, body, run) : run()
    } }
  return ctx
}
const settle = async () => { for (let i = 0; i < 3; i++) await act(async () => { await new Promise((r) => setTimeout(r, 0)) }) }
const roots = []
async function mount(ctx) {
  for (const r of roots.splice(0)) await act(async () => r.unmount())   // one page at a time: its field ids are unique
  document.body.innerHTML = ''
  const el = document.createElement('div'); document.body.appendChild(el)
  const root = createRoot(el); roots.push(root)
  await act(async () => { root.render(React.createElement(mod.ControlsRoot, { ctx })) })
  await settle()
  return el
}
const hook = (el, n) => el.querySelector(`[data-rc="${n}"]`)
const click = async (n) => { assert.ok(n, 'the button is there'); await act(async () => { n.dispatchEvent(new window.MouseEvent('click', { bubbles: true })) }); await settle() }
async function type(el, id, v) {
  const n = el.querySelector(`#rc-s-${id}`)
  const proto = n.tagName === 'SELECT' ? window.HTMLSelectElement.prototype : window.HTMLInputElement.prototype
  Object.getOwnPropertyDescriptor(proto, 'value').set.call(n, v)
  await act(async () => { n.dispatchEvent(new window.Event(n.tagName === 'SELECT' ? 'change' : 'input', { bubbles: true })) })
}
const fill = async (el, o) => { for (const [k, v] of Object.entries(o)) await type(el, k, v) }
const phase = (el) => hook(el, 'start').dataset.phase
const posts = (ctx) => ctx.box.calls.filter((c) => c.method === 'POST')
const commits = (ctx) => posts(ctx).filter((c) => c.path.endsWith('/commit'))
const rows = (el) => [...hook(el, 'start-list').children].map((d) => [d.querySelector('dt').textContent, d.querySelector('dd').textContent])
const openSetup = async (el) => { await nav.openPlace(el, 'setup'); await click(hook(el, 'start-open')) }
const ALL = { title: '  Read one   book a month ', cat: 'interests', step: ' Choose the  first book', tell: 'Birthdays  coming up', never: 'Sports scores' }
const PAGE = '## Tell me about\n- Birthdays coming up\n\n## Never tell me about\n- Sports scores\n'

test.beforeEach(() => { sdk.host.state.profile.set('ruby'); document.body.innerHTML = '' })
test.afterEach(async () => { for (const r of roots.splice(0)) await act(async () => r.unmount()) })

test('a new user: Home offers it, the exact text is confirmed, and only then are the goal, its step and the topics saved', async () => {
  const ctx = ruby()
  const el = await mount(ctx)
  assert.match(hook(el, 'start-offer').textContent, /^Give Ruby a starting pointTell Ruby one goal, one topic to mention and one topic to leave alone\. You can leave any of them out\.Get startedNot now$/)
  await click(hook(el, 'start-go'))
  assert.equal(nav.currentPlace(el), 'setup')
  assert.equal(phase(el), 'form')
  assert.ok(document.activeElement === hook(el, 'start').querySelector('h2'), 'focus is on the heading')
  assert.equal(el.querySelector('#rc-s-cat').value, 'other')
  await fill(el, ALL)
  assert.deepEqual(posts(ctx), [], 'typing asks Ruby nothing')
  await click(hook(el, 'start-check'))
  assert.equal(phase(el), 'review')
  assert.deepEqual(rows(el), [['Goal', 'Read one book a month (Interests)'], ['First step', 'Choose the first book'], ['Tell me about', 'Birthdays coming up'], ['Never tell me about', 'Sports scores']])
  assert.match(hook(el, 'start').textContent, /Saving gives Ruby no new permissions, starts no jobs, changes no message limits and sends nothing\./)
  assert.deepEqual(commits(ctx), [])
  assert.equal(ctx.box.goals.length, 0); assert.equal(ctx.box.page, null)
  await click(hook(el, 'start-save'))
  assert.equal(phase(el), 'done')
  assert.deepEqual(ctx.box.goals.map((g) => [g.title, g.category, g.milestones.map((m) => m.title)]), [['Read one book a month', 'interests', ['Choose the first book']]])
  assert.equal(ctx.box.page, PAGE)
  assert.deepEqual([...new Set(posts(ctx).map((c) => c.path))].sort(), ['/goals/commit', '/goals/preview', '/goals/show', '/steering/commit', '/steering/preview'], 'goals/show only reads')
  assert.deepEqual(commits(ctx).map((c) => c.path), ['/goals/commit', '/goals/commit', '/steering/commit'])
  assert.ok(posts(ctx).every((c) => c.body.target_profile === 'ruby'))
  await nav.openPlace(el, 'home')
  assert.ok(!hook(el, 'start-offer'))
})

test('skipping, from Home, the form or the confirm, writes nothing; Setup opens it again, also after a restart', async () => {
  for (const at of ['home', 'form', 'review']) {
    const ctx = ruby()
    const el = await mount(ctx)
    if (at === 'home') await click(hook(el, 'start-not-now'))
    else {
      await click(hook(el, 'start-go')); await fill(el, ALL)
      if (at === 'review') await click(hook(el, 'start-check'))
      await click(hook(el, 'start-skip'))
    }
    assert.equal(hook(el, 'start-skipped').textContent, 'Skipped. Nothing was changed. You can open this again from Setup.')
    assert.deepEqual(commits(ctx), []); assert.equal(ctx.box.page, null); assert.equal(ctx.box.goals.length, 0)
    if (at !== 'review') assert.deepEqual(posts(ctx), [])
    const later = ruby({ storage: ctx.box.stored })
    const el2 = await mount(later)
    assert.ok(!hook(el2, 'start-offer'), 'Home does not ask again')
    await openSetup(el2)
    assert.equal(phase(el2), 'form'); assert.equal(el2.querySelector('#rc-s-title').value, '')
  }
})

test('who sees the Home card: only someone who never had a goal or a notes page', async () => {
  const s = (o) => { const st = clone(fx('v5/status')); st.goals = { ok: true, goals: [], revision: 0, ...o.goals }; st.steering = { ok: true, exists: false, text: '', ...o.steering }; return st }
  assert.equal(mod.startIsNew(s({})), true)
  assert.equal(mod.startIsNew({ ...s({}), goals: { ok: false, code: 'no_store' } }), true)
  assert.equal(mod.startIsNew(s({ goals: { goals: [{}] } })), false)
  assert.equal(mod.startIsNew(s({ goals: { revision: 3 } })), false, 'every goal deleted: not new')
  assert.equal(mod.startIsNew({ ...s({}), goals: { ok: false, code: 'store_version' } }), false)
  assert.equal(mod.startIsNew(s({ steering: { exists: true } })), false, 'a cleared page: not new')
  assert.equal(mod.startIsNew(s({ steering: { ok: false } })), false)
  assert.equal(mod.startIsNew(null), false)
  const el = await mount(ruby({ goals: [{ title: 'Learn to swim' }], page: PAGE }))
  assert.ok(!hook(el, 'start-offer'))
  await nav.openPlace(el, 'setup')
  assert.equal(phase(el), 'closed')
})

test('an existing user: what is there stays, new topics join their lists, and a note added meanwhile is kept', async () => {
  const old = `## Tell me about\n- Bills\n\n## Never tell me about\n- Newsletters\n\n## Anything else Ruby should know\nMornings are for deep work.\n`
  const ctx = ruby({ page: old, goals: [{ title: 'Learn to swim' }] })
  const before = clone(ctx.box.goals)
  const el = await mount(ctx)
  await openSetup(el)
  await fill(el, { tell: 'Birthdays', never: 'newsletters' })
  await click(hook(el, 'start-check'))
  assert.deepEqual(rows(el), [['Tell me about', 'Birthdays']], 'only what is new is listed')
  ctx.box.page = old.replace('- Bills\n', '- Bills\n- Rent\n')
  await click(hook(el, 'start-save'))
  assert.equal(phase(el), 'done')
  assert.equal(ctx.box.page, old.replace('- Bills\n', '- Bills\n- Rent\n- Birthdays\n'))
  assert.deepEqual(ctx.box.goals, before)
})

test('notes written in their own way, or that a save would tidy, are never touched; a goal still works', async () => {
  for (const page of ['Tell me about bills.\n', '## Tell me about\n- Bills', '## Anything else Ruby should know\nx\n\n\n', '## Anything else Ruby should know\na\r\nb\n']) {
    const ctx = ruby({ page })
    const el = await mount(ctx)
    await openSetup(el)
    assert.match(hook(el, 'start-notes-own').textContent, /written in their own way/)
    assert.ok(el.querySelector('#rc-s-tell').disabled && el.querySelector('#rc-s-never').disabled)
    await fill(el, { title: 'Learn to swim' })
    await click(hook(el, 'start-check')); await click(hook(el, 'start-save'))
    assert.equal(ctx.box.goals.length, 1)
    assert.equal(ctx.box.page, page)
  }
})

test('text that cannot be right is said on the form and nothing is sent to be saved', async () => {
  const cases = [[{ tell: 'Sports', never: ' sports ' }, /can\u2019t be both/], [{ tell: 'NEWSLETTERS' }, /already under \u201cNever tell me about\u201d/], [{ never: 'bills' }, /already under \u201cTell me about\u201d/],
    [{ tell: 'Bills' }, /already has this/], [{ title: 'learn to SWIM' }, /already have this goal/]]
  for (const [o, want] of cases) {
    const ctx = ruby({ page: '## Tell me about\n- Bills\n\n## Never tell me about\n- Newsletters\n', goals: [{ title: 'Learn to swim' }] })
    const el = await mount(ctx)
    await openSetup(el); await fill(el, o); await click(hook(el, 'start-check'))
    assert.equal(phase(el), 'form'); assert.match(hook(el, 'start-error').textContent, want); assert.deepEqual(commits(ctx), [])
  }
  const ctx = ruby()
  const el = await mount(ctx)
  await openSetup(el)
  assert.ok(hook(el, 'start-check').disabled, 'nothing filled in')
  await fill(el, { step: 'Buy goggles' })
  assert.equal(hook(el, 'start-step-alone').textContent, 'A first step needs a goal. Add the goal, or clear the step.')
  assert.ok(hook(el, 'start-check').disabled)
  assert.match(mod.startTopics({ ok: true, text: '' }, { tell: 'x'.repeat(50), never: '' }, 40).error, /full/)
  // Ruby's own refusal (a secret) is shown before anything can be confirmed.
  ctx.box.hook = (p, b, run) => { if (p === '/steering/preview') throw restError(400, { ok: false, code: 'steering_secret' }); return run() }
  await fill(el, { step: '', tell: 'something' }); await click(hook(el, 'start-check'))
  assert.equal(phase(el), 'form'); assert.match(hook(el, 'start-error').textContent, /looks like it contains a secret/); assert.deepEqual(commits(ctx), [])
})

test('switched off in Ruby: said plainly with the command; the page never turns anything on', async () => {
  const ctx = ruby({ goalsOver: { switch: 'off', writable: false }, steerOver: { switch: 'off' } })
  const el = await mount(ctx)
  await openSetup(el)
  assert.match(hook(el, 'start-goals-off').textContent, /^Goals are turned off in Ruby, so a goal can\u2019t be saved here yet\. You can still add topics\..*: ~\/\.hermes\/hermes-agent\/venv\/bin\/python core\/rubyctl\.py goals on \(on Windows or in Docker, see the user guide\)$/)
  assert.match(hook(el, 'start-notes-off').textContent, /have no effect on check-ins until that is turned on\..*rubyctl\.py notes on /)
  assert.ok(['title', 'cat', 'step'].every((k) => el.querySelector(`#rc-s-${k}`).disabled))
  await fill(el, { tell: 'Birthdays' }); await click(hook(el, 'start-check')); await click(hook(el, 'start-save'))
  assert.equal(phase(el), 'done'); assert.deepEqual(commits(ctx).map((c) => c.path), ['/steering/commit'])
  const el2 = await mount(ruby({ goalsOver: { ok: false, code: 'no_store', goals: undefined, writable: false } }))
  assert.ok(hook(el2, 'start-offer')); await click(hook(el2, 'start-go'))
  assert.match(hook(el2, 'start-goals-off').textContent, /isn\u2019t ready to keep goals.*goals on /)
})

test('a step Ruby refuses does not lose the rest; Try again sends only the step', async () => {
  const ctx = ruby()
  const el = await mount(ctx)
  await openSetup(el); await fill(el, ALL); await click(hook(el, 'start-check'))
  ctx.box.hook = (p, b, run) => { if (p === '/goals/preview' && b.op.op === 'milestone_add') throw restError(400, { ok: false, code: 'work_content' }); return run() }
  await click(hook(el, 'start-save'))
  assert.equal(phase(el), 'failed')
  assert.match(hook(el, 'start-error').textContent, /^Your goal and the topics were saved\. The first step was not saved\. The text echoes a protected work record\..*Try again to save only what is missing\.$/)
  assert.ok(!hook(el, 'start-back'), 'nothing to go back to once something is saved')
  assert.equal(ctx.box.goals.length, 1); assert.equal(ctx.box.page, PAGE)
  ctx.box.hook = null
  const n = commits(ctx).length
  await click(hook(el, 'start-retry'))
  assert.equal(phase(el), 'done')
  assert.deepEqual(commits(ctx).slice(n).map((c) => c.body.op && c.body.op.op), ['milestone_add'])
  assert.equal(ctx.box.goals.length, 1)
})

for (const [what, match] of [['goal', (p, b) => p === '/goals/commit' && b.op.op === 'create'], ['step', (p, b) => p === '/goals/commit' && b.op.op === 'milestone_add'], ['topics', (p) => p === '/steering/commit']]) {
  test(`the answer to saving the ${what} is lost after Ruby kept it: it is found again and never saved twice`, async () => {
    const ctx = ruby()
    const el = await mount(ctx)
    await openSetup(el); await fill(el, ALL); await click(hook(el, 'start-check'))
    let lost = false; let blind = true
    ctx.box.hook = async (p, b, run) => {
      if (lost && blind && (p === '/v5/state' || p === '/goals/show')) throw new Error('timeout')
      if (match(p, b) && !lost) { await run(); lost = true; throw new Error('timeout') }
      return run()
    }
    await click(hook(el, 'start-save'))
    assert.equal(phase(el), 'failed')
    assert.match(hook(el, 'start-error').textContent, /Ruby did not confirm .*Try again checks what was saved first, so nothing is saved twice\.$/)
    blind = false
    await click(hook(el, 'start-retry'))   // Ruby Controls was marked stale by the blind poll: it recovers first
    if (phase(el) === 'failed') { await act(async () => { await ctx.poll() }); await settle(); await click(hook(el, 'start-retry')) }
    assert.equal(phase(el), 'done')
    assert.deepEqual(ctx.box.goals.map((g) => [g.title, g.milestones.map((m) => m.title)]), [['Read one book a month', ['Choose the first book']]])
    assert.equal(ctx.box.page, PAGE)
  })
}

test('nothing saved: says so, keeps the text and can go back to it', async () => {
  const ctx = ruby()
  const el = await mount(ctx)
  await openSetup(el); await fill(el, { title: 'Learn to swim' }); await click(hook(el, 'start-check'))
  ctx.box.hook = (p, b, run) => { if (p === '/goals/commit') throw restError(409, { ok: false, code: 'goals_off' }); return run() }
  await click(hook(el, 'start-save'))
  assert.equal(hook(el, 'start-error').textContent, 'Nothing was saved. Goals are off in Ruby. You can try again.')
  await click(hook(el, 'start-back'))
  assert.equal(el.querySelector('#rc-s-title').value, 'Learn to swim')
})

test('Ruby answering with other words than the ones confirmed is never committed', async () => {
  const ctx = ruby()
  const el = await mount(ctx)
  await openSetup(el); await fill(el, ALL); await click(hook(el, 'start-check'))
  ctx.box.hook = async (p, b, run) => { const r = await run(); if (p === '/goals/preview') r.normalized.title += '!'; if (p === '/steering/preview') r.normalized += 'more\n'; return r }
  await click(hook(el, 'start-save'))
  assert.match(hook(el, 'start-error').textContent, /^Nothing was saved\./)
  assert.deepEqual(commits(ctx), []); assert.equal(ctx.box.goals.length, 0); assert.equal(ctx.box.page, null)
})

test('the text and the outcome survive moving between places; a double press saves once; another profile starts clean', async () => {
  const ctx = ruby()
  const el = await mount(ctx)
  await openSetup(el); await fill(el, ALL)
  await nav.openPlace(el, 'style'); await nav.openPlace(el, 'setup')
  assert.equal(el.querySelector('#rc-s-never').value, 'Sports scores')
  await click(hook(el, 'start-check'))
  let release; const gate = new Promise((r) => { release = r })
  ctx.box.hook = async (p, b, run) => { if (p === '/goals/commit') await gate; return run() }
  const b = hook(el, 'start-save')
  await act(async () => { b.dispatchEvent(new window.MouseEvent('click', { bubbles: true })); b.dispatchEvent(new window.MouseEvent('click', { bubbles: true })) })
  await nav.openPlace(el, 'home')
  release(); await settle(); await settle(); await settle()
  await nav.openPlace(el, 'setup')
  assert.equal(phase(el), 'done'); assert.equal(ctx.box.goals.length, 1)
  assert.equal(ctx.running, 1, 'one poll for the whole shell')
  await act(async () => { sdk.host.state.profile.set('assistant') }); await settle()
  await act(async () => { sdk.host.state.profile.set('ruby') }); await settle()
  await nav.openPlace(el, 'setup')
  assert.equal(phase(el), 'closed')
})

test('a profile change while saving stops before the next write', async () => {
  const ctx = ruby()
  const el = await mount(ctx)
  await openSetup(el); await fill(el, ALL); await click(hook(el, 'start-check'))
  let release; const gate = new Promise((r) => { release = r })
  ctx.box.hook = async (p, b, run) => { const r = await run(); if (p === '/goals/commit') await gate; return r }
  await click(hook(el, 'start-save'))
  await act(async () => { sdk.host.state.profile.set('assistant') }); await settle()
  release(); await settle(); await settle()
  assert.deepEqual(commits(ctx).length, 1)
  ctx.box.hook = null
  sdk.__bumpEpoch()   // the app connects again on every profile switch
  await act(async () => { sdk.host.state.profile.set('ruby') }); await settle()
  await nav.openPlace(el, 'setup')
  assert.match(hook(el, 'start-error').textContent, /^Your goal was saved\. The first step and the topics were not saved\. Try again to save only what is missing\.$/)
  await click(hook(el, 'start-retry')); assert.equal(phase(el), 'review'); await click(hook(el, 'start-save'))
  assert.equal(phase(el), 'done'); assert.equal(ctx.box.goals.length, 1); assert.equal(ctx.box.page, PAGE)
})

test('leaving Ruby Controls while it saves: the confirmed save finishes and says so on return', async () => {
  const ctx = ruby()
  let el = await mount(ctx)
  await openSetup(el); await fill(el, ALL); await click(hook(el, 'start-check'))
  let release; const gate = new Promise((r) => { release = r })
  ctx.box.hook = async (p, b, run) => { const r = await run(); if (p === '/goals/commit' && b.op.op === 'create') await gate; return r }
  await click(hook(el, 'start-save'))
  await act(async () => roots.splice(0)[0].unmount())
  release(); await settle(); await settle()
  assert.equal(ctx.box.page, PAGE); assert.equal(ctx.box.goals[0].milestones.length, 1)
  el = await mount(ctx)
  await nav.openPlace(el, 'setup')
  assert.equal(phase(el), 'done')
})

test('a save that lands after its answer was lost is never repeated, whenever it lands', async () => {
  for (const land of ['before the retry', 'during the retry']) {
    const ctx = ruby()
    const el = await mount(ctx)
    await openSetup(el); await fill(el, { title: 'Learn to swim' }); await click(hook(el, 'start-check'))
    let late = null
    ctx.box.hook = async (p, b, run) => { if (p === '/goals/commit' && !late) { late = run; throw new Error('timeout') } return run() }
    await click(hook(el, 'start-save'))
    assert.equal(hook(el, 'start-error').textContent, 'Ruby did not confirm your goal. Try again checks what was saved first, so nothing is saved twice.')
    assert.ok(!hook(el, 'start-back'))
    if (land === 'before the retry') { await late(); ctx.box.hook = null }
    else {   // after the retry has looked, right before its own commit: Ruby refuses the second one as out of date
      ctx.box.hook = async (p, b, run) => { if (p === '/goals/commit') { ctx.box.hook = null; await late() } if (p === '/goals/commit' && b.base_revision !== ctx.box.rev) throw restError(409, { ok: false, code: 'stale_revision' }); return run() }
    }
    await click(hook(el, 'start-retry'))
    if (land === 'during the retry') {
      assert.match(hook(el, 'start-error').textContent, /^Ruby did not confirm your goal\./); assert.ok(!hook(el, 'start-back'), 'never "nothing was saved" about a goal that may be there')
      await click(hook(el, 'start-retry'))
    }
    assert.equal(phase(el), 'done')
    assert.deepEqual(ctx.box.goals.map((g) => g.title), ['Learn to swim'])
  }
})

test('the same goal added in another window after the check is not added twice; an older one never counts as this save', async () => {
  const ctx = ruby({ goals: [{ title: 'Learn to swim', status: 'completed', category: 'other' }] })
  const el = await mount(ctx)
  await openSetup(el); await fill(el, { title: 'Learn to swim' }); await click(hook(el, 'start-check'))
  assert.equal(phase(el), 'review', 'a finished goal can be set again')
  await click(hook(el, 'start-save'))
  assert.equal(phase(el), 'done'); assert.equal(ctx.box.goals.length, 2)
  const two = ruby()
  const el2 = await mount(two)
  await openSetup(el2); await fill(el2, { title: 'Learn to swim' }); await click(hook(el2, 'start-check'))
  two.box.goals.push({ slug: 'elsewhere', title: 'Learn to Swim', category: 'health', status: 'active', milestones: [] }); two.box.rev += 1
  await click(hook(el2, 'start-save'))
  assert.match(hook(el2, 'start-error').textContent, /^Nothing was saved\. You already have this goal\./); assert.equal(two.box.goals.length, 1)
})

test('goals going away while the form is open leave the topics usable and the text in place', async () => {
  for (const gone of [{ writable: false, switch: 'off' }, { ok: false, code: 'store_version', goals: undefined, writable: false }]) {
    const over = {}
    const ctx = ruby({ goalsOver: over })
    const el = await mount(ctx)
    await openSetup(el); await fill(el, ALL)
    Object.assign(over, gone); await act(async () => { await ctx.poll() }); await settle()
    assert.ok(el.querySelector('#rc-s-title').disabled); assert.equal(el.querySelector('#rc-s-title').value, ALL.title)
    assert.equal(el.querySelector('#rc-s-title').getAttribute('aria-describedby'), hook(el, 'start-goals-off').id)
    await click(hook(el, 'start-check'))
    assert.deepEqual(rows(el).map((r) => r[0]), ['Tell me about', 'Never tell me about'])
    await click(hook(el, 'start-save')); assert.ok(hook(el, 'start-left'))
    await click(hook(el, 'start-close')); await click(hook(el, 'start-open'))
    assert.deepEqual(['title', 'cat', 'step', 'tell', 'never'].map((k) => el.querySelector(`#rc-s-${k}`).value), [ALL.title, 'interests', ALL.step, '', ''])
  }
})

test('the step is checked by Ruby before the confirm, and shown the way she would keep it', async () => {
  const ctx = ruby()
  const el = await mount(ctx)
  await openSetup(el); await fill(el, { title: 'Learn to swim', step: 'Buy goggles' })
  ctx.box.hook = (p, b, run) => { if (p === '/goals/preview' && b.op.why) throw restError(400, { ok: false, code: 'work_content' }); return run() }
  await click(hook(el, 'start-check'))
  assert.equal(phase(el), 'form'); assert.match(hook(el, 'start-error').textContent, /protected work record/)
  ctx.box.hook = null
  await click(hook(el, 'start-check')); await click(hook(el, 'start-save'))
  assert.ok(commits(ctx).every((c) => !('why' in (c.body.op || {}))), 'the step is never saved as the reason')
  assert.deepEqual(ctx.box.goals[0].milestones.map((m) => m.title), ['Buy goggles'])
})

test('each part is compared with what was confirmed: category, step and the notes page Ruby checked against', async () => {
  for (const [what, spoil] of [['category', (p, r) => { if (p === '/goals/preview') r.normalized.category = 'health' }], ['step', (p, r, b) => { if (p === '/goals/preview' && b.op.op === 'milestone_add') r.normalized.title = 'Else' }],
    ['base', (p, r) => { if (p === '/steering/preview') r.base_sha = 'sha-other' }]]) {
    const ctx = ruby()
    const el = await mount(ctx)
    await openSetup(el); await fill(el, ALL); await click(hook(el, 'start-check'))
    ctx.box.hook = async (p, b, run) => { const r = await run(); spoil(p, r, b); return r }
    await click(hook(el, 'start-save'))
    assert.equal(phase(el), 'failed', what)
    const sent = commits(ctx).map((c) => (c.body.op ? c.body.op.op : 'topics'))
    assert.deepEqual(sent, { category: ['topics'], step: ['create', 'topics'], base: ['create', 'milestone_add'] }[what])
  }
})

test('a check answered after Skip is dropped; typing and Skip cannot disturb a save', async () => {
  const ctx = ruby()
  const el = await mount(ctx)
  await openSetup(el); await fill(el, { tell: 'Birthdays' })
  let release; const gate = new Promise((r) => { release = r })
  ctx.box.hook = async (p, b, run) => { if (p === '/steering/preview') await gate; return run() }
  await click(hook(el, 'start-check')); await click(hook(el, 'start-skip'))
  release(); await settle()
  assert.equal(phase(el), 'closed'); assert.ok(!hook(el, 'start-error')); assert.deepEqual(commits(ctx), [])
})

test('keyboard and screen readers: Enter checks, labels name the fields, errors are alerts, focus moves only after a press', async () => {
  const ctx = ruby()
  const el = await mount(ctx)
  await openSetup(el)
  for (const k of ['title', 'cat', 'step', 'tell', 'never']) assert.ok(el.querySelector(`label[for="rc-s-${k}"]`), k)
  await fill(el, { tell: 'Sports', never: 'sports' })
  const enter = async (o = {}) => { await act(async () => { el.querySelector('#rc-s-never').dispatchEvent(new window.KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true, ...o })) }); await settle() }
  await enter({ isComposing: true }); assert.ok(!hook(el, 'start-error'))
  await enter(); assert.equal(hook(el, 'start-error').getAttribute('role'), 'alert')
  const tab = nav.placeTab(el, 'setup')
  await nav.openPlace(el, 'home'); tab.focus(); await nav.openPlace(el, 'setup')
  assert.ok(document.activeElement === tab, 'coming back to the place keeps focus on its tab')
  assert.equal(el.querySelector('#rc-s-tell').value, 'Sports')
  const home = await mount(ruby())
  await click(hook(home, 'start-not-now'))
  assert.ok(document.activeElement === hook(home, 'start-skipped'))
})

test('Ruby not answering: every screen says saving is paused, and nothing can be sent', async () => {
  const ctx = ruby()
  const el = await mount(ctx)
  await openSetup(el); await fill(el, ALL); await click(hook(el, 'start-check'))
  ctx.box.hook = (p, b, run) => { if (p === '/v5/state') throw new Error('timeout'); return run() }
  await act(async () => { await ctx.poll() }); await settle()
  assert.ok(hook(el, 'start-stale') && hook(el, 'start-save').disabled)
  await click(hook(el, 'start-back')); assert.ok(hook(el, 'start-stale') && hook(el, 'start-check').disabled)
})

test('Hermes connected again between the check and the save: it is checked once more, with the text kept', async () => {
  const ctx = ruby()
  const el = await mount(ctx)
  await openSetup(el); await fill(el, { tell: 'Birthdays' }); await click(hook(el, 'start-check'))
  sdk.__bumpEpoch()
  await click(hook(el, 'start-save'))
  assert.equal(phase(el), 'form'); assert.deepEqual(commits(ctx), []); assert.equal(el.querySelector('#rc-s-tell').value, 'Birthdays')
})

test('a host without plugin storage still works: the card can be skipped for this visit', async () => {
  const ctx = ruby(); delete ctx.storage
  const el = await mount(ctx)
  await click(hook(el, 'start-not-now'))
  assert.ok(hook(el, 'start-skipped') && !hook(el, 'start-offer'))
})

test('startOutcome: every mix is said truthfully', () => {
  const say = (o) => mod.startOutcome(Object.entries(o).map(([key, state]) => ({ key, state })))
  assert.equal(say({ goal: 'saved', step: 'no', topics: 'no' }), 'Your goal was saved. The first step and the topics were not saved. Try again to save only what is missing.')
  assert.equal(say({ goal: 'no', topics: 'saved' }), 'The topics were saved. Your goal was not saved. Try again to save only what is missing.')
  assert.equal(say({ goal: 'unsure', step: 'no' }), 'The first step was not saved. Ruby did not confirm your goal. Try again checks what was saved first, so nothing is saved twice.')
  assert.equal(say({ topics: 'no' }), 'Nothing was saved. You can try again.')
})

test('after a reconnect a cut-short save asks again, showing only what is missing, before anything more is sent', async () => {
  const ctx = ruby({ goals: [{ title: 'Learn to swim' }] })
  const el = await mount(ctx)
  await openSetup(el); await fill(el, ALL); await click(hook(el, 'start-check'))
  ctx.box.hook = (p, b, run) => { if (p === '/steering/preview') throw restError(503, { ok: false, code: 'ruby_unavailable' }); return run() }
  await click(hook(el, 'start-save')); assert.equal(phase(el), 'failed')
  sdk.__bumpEpoch(); ctx.box.hook = null
  ctx.box.goals.shift()   // an older goal deleted elsewhere does not get in the way
  const n = posts(ctx).length
  await click(hook(el, 'start-retry'))
  assert.equal(phase(el), 'review'); assert.equal(posts(ctx).length, n, 'nothing sent on the old confirm')
  assert.match(hook(el, 'start-error').textContent, /^Hermes connected again before Ruby confirmed everything\./)
  assert.deepEqual(rows(el), [['Tell me about', 'Birthdays coming up'], ['Never tell me about', 'Sports scores']])
  assert.ok(!hook(el, 'start-back') && !hook(el, 'start-skip') && hook(el, 'start-close'), 'no "nothing was changed" once part is saved')
  await click(hook(el, 'start-save'))
  assert.equal(phase(el), 'done'); assert.equal(ctx.box.page, PAGE)
  assert.deepEqual(ctx.box.goals.map((g) => g.title), ['Read one book a month'])
})

test('a check that finishes while another place is open does not take focus on return', async () => {
  const ctx = ruby()
  const el = await mount(ctx)
  await openSetup(el); await fill(el, { tell: 'Birthdays' })
  let release; const gate = new Promise((r) => { release = r })
  ctx.box.hook = async (p, b, run) => { if (p === '/steering/preview') await gate; return run() }
  await click(hook(el, 'start-check')); await nav.openPlace(el, 'home')
  release(); await settle()
  const tab = nav.placeTab(el, 'setup'); tab.focus(); await nav.openPlace(el, 'setup')
  assert.equal(phase(el), 'review'); assert.ok(document.activeElement === tab)
})

test('a cut-short save that asks again: survives a profile switch, names the goal of a lone step, and says why a press did nothing', async () => {
  const ctx = ruby()
  const el = await mount(ctx)
  await openSetup(el); await fill(el, { title: 'Learn to swim', step: 'Buy goggles' }); await click(hook(el, 'start-check'))
  ctx.box.hook = (p, b, run) => { if (p === '/goals/preview' && b.op.op === 'milestone_add') throw restError(503, { ok: false, code: 'ruby_unavailable' }); return run() }
  await click(hook(el, 'start-save')); ctx.box.hook = null
  sdk.__bumpEpoch(); await click(hook(el, 'start-retry'))
  assert.deepEqual(rows(el), [['First step for \u201cLearn to swim\u201d', 'Buy goggles']])
  await act(async () => { sdk.host.state.profile.set('assistant') }); await settle()
  sdk.__bumpEpoch()
  await act(async () => { sdk.host.state.profile.set('ruby') }); await settle()
  await nav.openPlace(el, 'setup'); assert.equal(phase(el), 'review')
  const n = posts(ctx).length
  await click(hook(el, 'start-save'))
  assert.equal(posts(ctx).length, n); assert.match(hook(el, 'start-error').textContent, /so nothing was sent\. Select/)
  ctx.box.goals[0].title = 'Something else'   // another Ruby whose goal has the same short name
  await click(hook(el, 'start-save'))
  assert.match(hook(el, 'start-error').textContent, /no goal with that name now/); assert.equal(ctx.box.goals[0].milestones.length, 0)
  ctx.box.goals[0].title = 'Learn to swim'
  await click(hook(el, 'start-retry')); assert.equal(phase(el), 'done')
  assert.deepEqual(ctx.box.goals[0].milestones.map((m) => m.title), ['Buy goggles'])
})

test('a confirmed save that kept nothing is still told, with the text, after a profile switch', async () => {
  for (const during of [true, false]) {
    const ctx = ruby()
    const el = await mount(ctx)
    await openSetup(el); await fill(el, { title: 'Learn to swim' }); await click(hook(el, 'start-check'))
    let release; const gate = new Promise((r) => { release = r })
    ctx.box.hook = async (p, b, run) => { if (p === '/goals/preview') { if (during) await gate; else throw restError(503, { ok: false, code: 'ruby_unavailable' }) } return run() }
    await click(hook(el, 'start-save'))
    await act(async () => { sdk.host.state.profile.set('assistant') }); await settle()
    release(); await settle(); await settle()
    sdk.__bumpEpoch(); ctx.box.hook = null
    await act(async () => { sdk.host.state.profile.set('ruby') }); await settle()
    await nav.openPlace(el, 'setup')
    assert.equal(phase(el), 'failed'); assert.match(hook(el, 'start-error').textContent, /^Nothing was saved\./); assert.deepEqual(commits(ctx), [])
    await click(hook(el, 'start-back')); assert.equal(el.querySelector('#rc-s-title').value, 'Learn to swim')
  }
})

test('Hermes connecting again in the middle of a save: nothing more is sent', async () => {
  const ctx = ruby()
  const el = await mount(ctx)
  await openSetup(el); await fill(el, ALL); await click(hook(el, 'start-check'))
  ctx.box.hook = async (p, b, run) => { const r = await run(); if (p === '/goals/commit') sdk.__bumpEpoch(); return r }
  await click(hook(el, 'start-save'))
  assert.deepEqual(commits(ctx).length, 1); assert.equal(phase(el), 'failed')
  assert.match(hook(el, 'start-error').textContent, /^Your goal was saved\. The first step and the topics were not saved\./)
  // The failed screen also says when saving is paused.
  ctx.box.hook = (p, b, run) => { if (p === '/v5/state') throw new Error('timeout'); return run() }
  await act(async () => { await ctx.poll() }); await settle()
  assert.ok(hook(el, 'start-stale') && hook(el, 'start-retry').disabled)
})

test('a save that finishes while another place is open does not take focus on return', async () => {
  const ctx = ruby()
  const el = await mount(ctx)
  await openSetup(el); await fill(el, { tell: 'Birthdays' }); await click(hook(el, 'start-check'))
  let release; const gate = new Promise((r) => { release = r })
  ctx.box.hook = async (p, b, run) => { if (p === '/steering/commit') await gate; return run() }
  await click(hook(el, 'start-save')); await nav.openPlace(el, 'home'); release(); await settle(); await settle()
  const tab = nav.placeTab(el, 'setup'); tab.focus(); await nav.openPlace(el, 'setup')
  assert.equal(phase(el), 'done'); assert.ok(document.activeElement === tab)
})

// ---- The time zone (issue #3): a new user is asked during this step, with the computer's own zone filled in (an old
// ICU name such as Asia/Calcutta given as its current name). It is saved through the same settings preview and commit
// as the Schedule page's hours card, only after the confirm; an install with saved settings is never asked.
const FRESH = fx('v4/status-v4-acceptance')   // a real v4 status of an install that never saved settings
const RO = Intl.DateTimeFormat.prototype.resolvedOptions
const onComputer = (z) => { Intl.DateTimeFormat.prototype.resolvedOptions = function () { return { ...RO.call(this), timeZone: z } } }
test.afterEach(() => { Intl.DateTimeFormat.prototype.resolvedOptions = RO })
function zoned(o = {}) {
  return ruby({ ...o, more: (box, { mint, redeem }) => {
    box.settings = null; box.srev = 0; box.refuse = o.refuse || null
    const status = () => {
      const s = clone(FRESH)
      if (box.settings) Object.assign(s, { settings: { ...clone(box.settings), revision: box.srev, digest: 'saved' }, settings_state: 'ok', revision: box.srev, v4_upgrade: undefined })
      return s
    }
    return {
      '/state': () => ({ ...state4, status: status() }),
      '/preview': (b) => {
        assert.equal(b.base_revision, box.srev)
        if (b.settings.hours.timezone === box.refuse) throw restError(400, { ok: false, code: 'invalid:hours_timezone' })
        return { ok: true, intent: mint('settings', b.settings, b.base_revision), expires_in_s: 120, digest: 'z', normalized: clone(b.settings), effects: { permissions_change: false, week: { mon: 'x' } }, base_revision: b.base_revision }
      },
      '/commit': (b) => { redeem('settings', b, b.settings, b.base_revision); assert.equal(b.base_revision, box.srev); box.srev += 1; box.settings = b.settings; return { ok: true, saved: true, revision: box.srev } }
    }
  } })
}
// What the hours card would save for this status with only the zone changed.
const cardDoc = (tz) => { const d = mod.v4DraftFrom(FRESH, DESC4); d.hours.timezone = tz; return mod.v4SettingsFromDraft(d) }
const zoneNote = (el) => hook(el, 'start-zone-note').textContent

test('a new user is asked for the time zone first, filled in with the computer\u2019s current zone name, and it is saved only after the confirm', async () => {
  onComputer('Asia/Calcutta')
  const ctx = zoned()
  const el = await mount(ctx)
  assert.equal(hook(el, 'start-offer').textContent, 'Give Ruby a starting pointTell Ruby your time zone, one goal, one topic to mention and one topic to leave alone. You can leave any of them out.Get startedNot now')
  await click(hook(el, 'start-go'))
  const sel = el.querySelector('#rc-s-zone')
  assert.ok(sel && sel.tagName === 'SELECT', 'the zone is a question in the step')
  assert.equal(sel.value, 'Asia/Kolkata', 'the computer\u2019s zone, under its current name')
  assert.ok(![...sel.options].some((o) => o.value === 'Asia/Calcutta'))
  assert.equal(zoneNote(el), 'Filled in with this computer\u2019s time zone. Change it if Ruby should use another one. Until you save one, Ruby uses New York time.')
  assert.equal(sel.getAttribute('aria-describedby'), 'rc-start-zone-note')
  assert.ok(!hook(el, 'start-check').disabled, 'the zone alone can be saved')
  await type(el, 'zone', 'Europe/London')
  assert.deepEqual(posts(ctx), [], 'choosing asks Ruby nothing')
  await click(hook(el, 'start-check'))
  assert.equal(phase(el), 'review')
  assert.deepEqual(rows(el), [['Time zone', 'Europe/London']])
  assert.equal(hook(el, 'start-zone-jobs').textContent, 'Ruby\u2019s hours and check-ins use London time from her next check-in. Her evening summary and overnight jobs keep New York time until the person who set Ruby up runs this in a terminal, in the folder of Ruby\u2019s checkout: ~/.hermes/hermes-agent/venv/bin/python core/rubyctl.py reschedule (on Windows or in Docker, see the user guide)')
  assert.deepEqual(commits(ctx), []); assert.equal(ctx.box.settings, null, 'nothing saved before the confirm')
  await click(hook(el, 'start-save'))
  assert.equal(phase(el), 'done')
  assert.deepEqual(ctx.box.settings, cardDoc('Europe/London'), 'the same settings document the hours card saves')
  assert.deepEqual(commits(ctx).map((c) => c.path), ['/commit'])
  assert.deepEqual(Object.keys(commits(ctx)[0].body).sort(), ['base_revision', 'digest', 'intent', 'settings', 'target_profile'])
  assert.match(hook(el, 'start').textContent, /or Schedule for the time zone\./)
  assert.ok(hook(el, 'start-zone-jobs'), 'the jobs note stays after the save')
  assert.equal(ctx.box.goals.length, 0); assert.equal(ctx.box.page, null)
  // Not asked again: the zone is saved now.
  await click(hook(el, 'start-close')); await click(hook(el, 'start-open'))
  assert.equal(phase(el), 'form'); assert.ok(!el.querySelector('#rc-s-zone'))
})

test('the zone, a goal and topics are confirmed together; a zone the same as Ruby\u2019s needs no jobs note', async () => {
  onComputer('America/New_York')
  const ctx = zoned()
  const el = await mount(ctx)
  await openSetup(el)
  assert.equal(el.querySelector('#rc-s-zone').value, 'America/New_York')
  await fill(el, ALL); await click(hook(el, 'start-check'))
  assert.deepEqual(rows(el), [['Time zone', 'America/New_York'], ['Goal', 'Read one book a month (Interests)'], ['First step', 'Choose the first book'], ['Tell me about', 'Birthdays coming up'], ['Never tell me about', 'Sports scores']])
  assert.ok(!hook(el, 'start-zone-jobs'))
  await click(hook(el, 'start-save'))
  assert.equal(phase(el), 'done')
  assert.deepEqual(ctx.box.settings, cardDoc('America/New_York'))
  assert.equal(ctx.box.goals.length, 1); assert.equal(ctx.box.page, PAGE)
  assert.deepEqual(commits(ctx).map((c) => c.path), ['/commit', '/goals/commit', '/goals/commit', '/steering/commit'])
})

test('a zone the computer does not give, or that Ruby cannot use, fills in nothing and says so; left blank, no zone is saved', async () => {
  for (const [raw, said] of [[undefined, 'Ruby Controls could not read this computer\u2019s time zone, so nothing is filled in. Choose yours from the list. Until you save one, Ruby uses New York time.'],
    ['Mars/Olympus', 'This computer\u2019s time zone (Mars/Olympus) is not one Ruby can use, so nothing is filled in. Choose yours from the list. Until you save one, Ruby uses New York time.']]) {
    onComputer(raw)
    const ctx = zoned()
    const el = await mount(ctx)
    await openSetup(el)
    assert.equal(el.querySelector('#rc-s-zone').value, '')
    assert.equal(el.querySelector('#rc-s-zone').options[0].textContent, 'Choose a time zone')
    assert.equal(zoneNote(el), said)
    assert.ok(hook(el, 'start-check').disabled, 'nothing to save yet')
    await fill(el, { tell: 'Birthdays' }); await click(hook(el, 'start-check'))
    assert.deepEqual(rows(el), [['Tell me about', 'Birthdays']])
    await click(hook(el, 'start-save'))
    assert.equal(phase(el), 'done'); assert.equal(ctx.box.settings, null)
    assert.ok(!posts(ctx).some((c) => c.path === '/preview' || c.path === '/commit'))
  }
})

test('an install with saved settings, or someone who already has goals or notes, is not asked', async () => {
  onComputer('Europe/London')
  for (const ctx of [ruby(), zoned({ goals: [{ title: 'Learn to swim' }], page: PAGE })]) {
    const el = await mount(ctx)
    await openSetup(el)
    assert.equal(phase(el), 'form'); assert.ok(!el.querySelector('#rc-s-zone')); assert.ok(!hook(el, 'start-zone-note'))
    assert.ok(!/time zone/i.test(hook(el, 'start').textContent))
  }
  const ctx = zoned({ goals: [{ title: 'Learn to swim' }] })
  const el = await mount(ctx)
  assert.ok(!hook(el, 'start-offer'))
  await nav.openPlace(el, 'setup')
  assert.equal(hook(el, 'start').textContent, 'First goal and topicsAdd a goal with its first step, a topic Ruby should mention and a topic she should leave alone.Open')
})

test('Ruby refusing the zone, or settings saved elsewhere meanwhile, is said plainly and changes nothing', async () => {
  onComputer('Europe/London')
  const ctx = zoned({ refuse: 'Europe/London' })
  const el = await mount(ctx)
  await openSetup(el); await click(hook(el, 'start-check'))
  assert.equal(phase(el), 'form'); assert.equal(hook(el, 'start-error').textContent, 'Ruby cannot use that time zone. Choose another one.')
  ctx.box.refuse = null
  await click(hook(el, 'start-check'))
  assert.equal(phase(el), 'review')
  // The Schedule page saved another zone between the check and the confirm: the step keeps its hands off.
  ctx.box.settings = cardDoc('Asia/Tokyo'); ctx.box.srev = 1
  await click(hook(el, 'start-save'))
  assert.equal(phase(el), 'failed')
  assert.equal(hook(el, 'start-error').textContent, 'Nothing was saved. Ruby\u2019s settings were saved from somewhere else in the meantime, so the time zone is left as it is. You can change it under Schedule. You can try again.')
  assert.deepEqual(commits(ctx), []); assert.equal(ctx.box.settings.hours.timezone, 'Asia/Tokyo')
})

test('a zone save whose answer is lost is not saved twice', async () => {
  onComputer('Europe/London')
  const ctx = zoned()
  const el = await mount(ctx)
  await openSetup(el); await fill(el, { tell: 'Birthdays' }); await click(hook(el, 'start-check'))
  ctx.box.hook = async (p, b, run) => { const r = await run(); if (p === '/commit') throw new Error('timeout'); return r }
  await click(hook(el, 'start-save'))
  assert.equal(phase(el), 'failed')
  assert.match(hook(el, 'start-error').textContent, /^The topics were saved\. Ruby did not confirm your time zone\. Try again checks what was saved first, so nothing is saved twice\.$/)
  ctx.box.hook = null
  await click(hook(el, 'start-retry'))
  assert.equal(phase(el), 'done')
  assert.equal(commits(ctx).filter((c) => c.path === '/commit').length, 1)
  assert.equal(ctx.box.settings.hours.timezone, 'Europe/London')
})

test('the computer\u2019s zone: old names become current ones; unknown or unusable names give nothing', () => {
  assert.deepEqual(mod.startComputerZone(() => 'Asia/Calcutta'), { zone: 'Asia/Kolkata', raw: 'Asia/Calcutta', why: null })
  assert.deepEqual(mod.startComputerZone(() => 'Europe/Kiev'), { zone: 'Europe/Kyiv', raw: 'Europe/Kiev', why: null })
  assert.deepEqual(mod.startComputerZone(() => 'Etc/UTC'), { zone: 'UTC', raw: 'Etc/UTC', why: null })
  assert.deepEqual(mod.startComputerZone(() => 'America/Chicago'), { zone: 'America/Chicago', raw: 'America/Chicago', why: null })
  assert.deepEqual(mod.startComputerZone(() => undefined), { zone: null, raw: null, why: 'unread' })
  assert.deepEqual(mod.startComputerZone(() => { throw new Error('no Intl') }), { zone: null, raw: null, why: 'unread' })
  assert.deepEqual(mod.startComputerZone(() => 'Mars/Olympus'), { zone: null, raw: 'Mars/Olympus', why: 'unsupported' })
})

// Review 'rest' F5: ICU still reports nine more zones by old names; they are filled in and listed under their current
// IANA names, the same list `rubyctl install` uses (core/tests/test_install_zone_question.py compares the two).
const ICU_LEGACY = { 'America/Buenos_Aires': 'America/Argentina/Buenos_Aires', 'America/Indianapolis': 'America/Indiana/Indianapolis',
  'America/Louisville': 'America/Kentucky/Louisville', 'America/Cordoba': 'America/Argentina/Cordoba',
  'America/Catamarca': 'America/Argentina/Catamarca', 'America/Jujuy': 'America/Argentina/Jujuy',
  'America/Mendoza': 'America/Argentina/Mendoza', 'America/Coral_Harbour': 'America/Atikokan', 'Africa/Asmera': 'Africa/Asmara' }
test('the computer\u2019s zone: the nine further old ICU names and the GMT family get their current names', () => {
  for (const [old, now] of Object.entries(ICU_LEGACY)) {
    assert.deepEqual(mod.startComputerZone(() => old), { zone: now, raw: old, why: null }, old)
  }
  for (const utc of ['Etc/GMT', 'GMT', 'Etc/GMT0', 'Etc/GMT+0', 'Etc/GMT-0', 'GMT0', 'Etc/Greenwich', 'Greenwich', 'Etc/Zulu']) {
    assert.deepEqual(mod.startComputerZone(() => utc), { zone: 'UTC', raw: utc, why: null }, utc)
  }
  const listed = mod.hoursZones()
  for (const old of Object.keys(ICU_LEGACY)) assert.ok(!listed.includes(old), `${old} is offered under its old name`)
  for (const now of Object.values(ICU_LEGACY)) assert.ok(listed.includes(now), `${now} is not offered`)
})
