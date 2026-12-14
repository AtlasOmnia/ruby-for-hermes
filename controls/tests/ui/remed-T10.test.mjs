// T10 remediation (issue #2, Controls UI): the UI runner proves every discovered suite runs exactly once (Ideas via
// v5.test.mjs); v4 Stop for today / Pause / Resume ask before acting; an open confirmation is withdrawn when a poll
// brings a newer revision (v1-v3 settings, v4 settings, v5 Goals and Steering) or a changed hold; a failed v5 poll keeps
// unsaved Goals/Steering text on screen but blocks writes until Ruby answers again; scheduler_incompatible:<name> is
// explained in plain words. jsdom with the host Desktop's own React, plugin.js unmodified by the test. Synthetic data
// only: fixtures are the existing real Ruby outputs under tests/ui/fixtures plus in-test edits; no network.
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync, readdirSync, mkdtempSync, mkdirSync, writeFileSync, copyFileSync, chmodSync, rmSync } from 'node:fs'
import { spawnSync } from 'node:child_process'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'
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

const ROOT = fileURLToPath(new URL('../../', import.meta.url))
const SCRIPT = join(ROOT, 'scripts', 'run_ui_tests.sh')
const read = (u) => JSON.parse(readFileSync(u, 'utf8'))
const clone = (v) => JSON.parse(JSON.stringify(v))
const fx = (n) => read(new URL(`./fixtures/${n}.json`, import.meta.url))
const SCOPE = { state: 'ruby', profile: 'ruby', target: 'ruby' }
const DESC1 = fx('describe')
const DESC4 = fx('v4/describe')
const DESC5 = fx('v5/describe')
const state1 = (status) => ({ ok: true, plugin: 'ruby-controls', version: '0.1.0', contract_sha256: DESC1.contract_sha256, scope: SCOPE, describe: DESC1, status })
const state4 = (status) => ({ ok: true, plugin: 'ruby-controls', version: '0.5.0', contract: 'ruby-controls/v4', contract_sha256: DESC4.contract_sha256, scope: SCOPE, describe: DESC4, status })
const v5state = (status) => ({ ok: true, plugin: 'ruby-controls', version: '0.5.0', scope: SCOPE,
  v5: { ok: true, contract: 'ruby-controls/v5', contract_sha256: DESC5.contract_sha256, describe: DESC5, status } })
const ENGINE = (() => { const { _note, ...x } = fx('ideas/engine-v1'); return x })()
const engineStatus = () => { const st = fx('v5/status'); st.ideas = { ...st.ideas, ...clone(ENGINE) }; return st }
const restError = (status, body) => new Error(`${status}: ${JSON.stringify(body)}`)

function makeCtx(script = {}) {
  const calls = []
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
async function mount(ctx, Comp) {
  const el = document.createElement('div')
  document.body.appendChild(el)
  const root = createRoot(el)
  await act(async () => { root.render(React.createElement(Comp, { ctx })) })
  await settle(); await settle()
  return { el, root }
}
// Never hand a DOM node to assert: a failing message would inspect the whole jsdom tree.
const none = (x, msg) => assert.ok(!x, msg || 'expected no element')
const byText = (n, t) => [...n.querySelectorAll('button')].find((b) => b.textContent.trim() === t)
const tab = (el, name) => [...el.querySelectorAll('[role=tab]')].find((b) => b.textContent.startsWith(name))
async function click(n) { assert.ok(n, 'element to click exists'); await act(async () => { n.dispatchEvent(new window.MouseEvent('click', { bubbles: true })) }); await settle() }
async function type(n, v) {
  assert.ok(n, 'field exists')
  const proto = n.tagName === 'TEXTAREA' ? window.HTMLTextAreaElement.prototype : n.tagName === 'SELECT' ? window.HTMLSelectElement.prototype : window.HTMLInputElement.prototype
  Object.getOwnPropertyDescriptor(proto, 'value').set.call(n, String(v))
  await act(async () => { n.dispatchEvent(new window.Event(n.tagName === 'SELECT' ? 'change' : 'input', { bubbles: true })); n.dispatchEvent(new window.Event('change', { bubbles: true })) })
}
const poll = async (ctx) => { await act(async () => { await ctx.poll() }); await settle() }
const posts = (ctx, path) => ctx.calls.filter((c) => c.method === 'POST' && c.path === path)
const realNow = Date.now
const atClock = (iso) => { const ms = Date.parse(iso); Date.now = () => ms }

test.beforeEach(() => { sdk.host.state.profile.set('ruby'); document.body.innerHTML = '' })

// ---------------------------------------------------------------- the UI runner: discovered == executed, once each

function stubNode() {
  const dir = mkdtempSync(join(tmpdir(), 'rc-t10-node-'))
  writeFileSync(join(dir, 'node'), '#!/bin/sh\necho NODE-STUB-INVOKED\nfor a in "$@"; do echo "ARG $a"; done\n')
  chmodSync(join(dir, 'node'), 0o755)
  return dir
}
function runScript(script, args, nodeDir) {
  const r = spawnSync('sh', [script, ...args], { encoding: 'utf8', timeout: 30000,
    env: { ...process.env, PATH: `${nodeDir}:${process.env.PATH}`, HERMES_CORE: join(tmpdir(), 'rc-t10-no-core') } })
  return { status: r.status, out: `${r.stdout || ''}${r.stderr || ''}` }
}
const discovered = () => readdirSync(join(ROOT, 'tests', 'ui')).filter((n) => n.endsWith('.test.mjs')).sort()
const importsOf = (name) => [...readFileSync(join(ROOT, 'tests', 'ui', name), 'utf8').matchAll(/^\s*(?:(?:await\s+)?import\(['"]\.\/([^'"]+\.test\.mjs)['"]\)|import\s+['"]\.\/([^'"]+\.test\.mjs)['"])/gm)].map((m) => m[1] || m[2])

test('runner: every discovered suite is executed exactly once, Ideas only through v5.test.mjs', () => {
  const nodeDir = stubNode()
  try {
    const r = runScript(SCRIPT, [], nodeDir)
    assert.equal(r.status, 0, r.out)
    const args = r.out.split('\n').filter((l) => l.startsWith('ARG tests/ui/') && l.endsWith('.test.mjs')).map((l) => l.slice('ARG tests/ui/'.length))
    assert.equal(new Set(args).size, args.length, `a suite is passed twice: ${args}`)
    const ran = new Map(args.map((n) => [n, 1]))
    for (const n of args) for (const imp of importsOf(n)) ran.set(imp, (ran.get(imp) || 0) + 1)
    assert.deepEqual([...ran.keys()].sort(), discovered(), 'executed suites (direct + imported) equal the discovered ones')
    for (const [n, k] of ran) assert.equal(k, 1, `${n} runs ${k} times`)
    assert.ok(!args.includes('ideas.test.mjs'), 'ideas.test.mjs is not passed directly (v5.test.mjs imports it)')
    assert.ok(args.includes('v5.test.mjs') && importsOf('v5.test.mjs').includes('ideas.test.mjs'))
    assert.ok(args.includes('remed-T10.test.mjs'))
    assert.match(r.out, new RegExp(`${discovered().length} suites found`))
    assert.match(r.out, /tests\/ui\/ideas\.test\.mjs \(imported by tests\/ui\/v5\.test\.mjs\)/)
  } finally { rmSync(nodeDir, { recursive: true, force: true }) }
})

test('runner --check: reports coverage and runs nothing', () => {
  const nodeDir = stubNode()
  try {
    const r = runScript(SCRIPT, ['--check'], nodeDir)
    assert.equal(r.status, 0, r.out)
    assert.doesNotMatch(r.out, /NODE-STUB-INVOKED/)
    assert.match(r.out, /each runs exactly once/)
  } finally { rmSync(nodeDir, { recursive: true, force: true }) }
})

test('runner refuses (before running anything) a suite that would never run, run twice, or is missing', () => {
  const nodeDir = stubNode()
  const tree = mkdtempSync(join(tmpdir(), 'rc-t10-tree-'))
  try {
    mkdirSync(join(tree, 'scripts')); mkdirSync(join(tree, 'tests', 'ui'), { recursive: true })
    const script = join(tree, 'scripts', 'run_ui_tests.sh')
    copyFileSync(SCRIPT, script)
    const ui = (n, body = '') => writeFileSync(join(tree, 'tests', 'ui', n), body)
    for (const n of discovered()) ui(n, n === 'v5.test.mjs' ? "await import('./ideas.test.mjs')\n" : '')
    let r = runScript(script, ['--check'], nodeDir)
    assert.equal(r.status, 0, `synthetic copy of the real layout passes: ${r.out}`)

    ui('orphan.test.mjs')
    r = runScript(script, [], nodeDir)
    assert.notEqual(r.status, 0)
    assert.match(r.out, /tests\/ui\/orphan\.test\.mjs is never run/)
    assert.doesNotMatch(r.out, /NODE-STUB-INVOKED/)
    rmSync(join(tree, 'tests', 'ui', 'orphan.test.mjs'))

    ui('plugin.test.mjs', "await import('./ideas.test.mjs')\n")   // ideas would now run twice
    r = runScript(script, [], nodeDir)
    assert.notEqual(r.status, 0)
    assert.match(r.out, /tests\/ui\/ideas\.test\.mjs would run 2 times/)
    assert.doesNotMatch(r.out, /NODE-STUB-INVOKED/)
    ui('plugin.test.mjs', '')

    rmSync(join(tree, 'tests', 'ui', 'style.test.mjs'))
    r = runScript(script, [], nodeDir)
    assert.notEqual(r.status, 0)
    assert.match(r.out, /listed suite tests\/ui\/style\.test\.mjs does not exist/)
    assert.doesNotMatch(r.out, /NODE-STUB-INVOKED/)
  } finally { rmSync(nodeDir, { recursive: true, force: true }); rmSync(tree, { recursive: true, force: true }) }
})

// ---------------------------------------------------------------- scheduler_incompatible

test('scheduler_incompatible:<name> is explained: what is wrong, that nothing changed, what to do', () => {
  const t = mod.ideasErrText('scheduler_incompatible:parse_schedule')
  assert.doesNotMatch(t, /^Ruby refused this change\./)
  assert.match(t, /cron\.jobs\.parse_schedule/)
  assert.match(t, /does not support/)
  assert.match(t, /Nothing was changed/)
  assert.match(t, /Install a Hermes version Ruby supports or update Ruby/)
  assert.match(t, /\(scheduler_incompatible:parse_schedule\)$/)
  const odd = mod.ideasErrText('scheduler_incompatible:<b>x</b> now')   // a malformed name is never woven into the sentence
  assert.match(odd, /^Hermes\u2019 scheduler has a call signature Ruby does not support/)
  assert.doesNotMatch(odd.replace(/\([^()]*\)$/, ''), /<b>/)
  assert.match(mod.ideasErrText('scheduler_incompatible'), /does not support/)
})

test('an Ideas preview refused with scheduler_incompatible shows the plain message and changes nothing', async () => {
  const ctx = makeCtx({ '/state': state4(fx('v4/status-v4-after')), '/v5/state': v5state(engineStatus()),
    '/ideas/preview': restError(409, { ok: false, code: 'scheduler_incompatible:compute_next_run' }), '/ideas/commit': { ok: true } })
  const { el, root } = await mount(ctx, mod.ControlsRoot)
  try {
    await click(tab(el, 'Ideas'))
    await click(byText(el.querySelector('[data-routine="rt-morning-1"]'), 'Pause'))
    const m = el.querySelector('.rc-msg[data-tone=bad]')
    assert.match(m.textContent, /Not previewed: Hermes\u2019 cron\.jobs\.compute_next_run has a call signature Ruby does not support/)
    assert.match(m.textContent, /Install a Hermes version Ruby supports or update Ruby/)
    assert.equal(posts(ctx, '/ideas/commit').length, 0)
  } finally { await act(async () => root.unmount()) }
})

// ---------------------------------------------------------------- v4 Stop for today / Pause / Resume ask first

const v4ctx = (status, extra = {}) => {
  let st = status
  const ctx = makeCtx({ '/state': () => state4(st),
    '/control/intent': (b) => ({ ok: true, intent: 'c'.repeat(32), action: b.action }),
    '/control': (b) => ({ ok: true, action: b.action, outcome: b.action === 'resume' ? 'lifted' : 'hold_set', expires_at: '2026-12-07T13:05:00-05:00', stop: b.action === 'stop_today' }),
    ...extra })
  ctx.set = (s) => { st = s }
  return ctx
}
const heldV4 = () => { const s = fx('v4/status-v4-active'); s.hold = { held: true, by: 'controls', command: 'pause', expires_at: '2026-12-07T13:05:00-05:00', liftable_from_ui: true }; return s }

test('v4: Stop for today, Pause and Resume each need a second, explicit confirmation', async () => {
  atClock('2026-12-07T10:05:00-05:00')
  const ctx = v4ctx(fx('v4/status-v4-active'))
  const { el, root } = await mount(ctx, mod.ControlsPage)
  try {
    const pauseRow = () => el.querySelector('[aria-label="Pause"]')
    await click(byText(el, 'Stop for today'))
    assert.equal(posts(ctx, '/control/intent').length + posts(ctx, '/control').length, 0, 'one click sends nothing')
    assert.match(pauseRow().textContent, /Stop Ruby for the rest of today and cancel pending asks\?/)
    await click(byText(el, 'Cancel'))
    assert.ok(byText(el, 'Stop for today'))
    assert.equal(ctx.calls.filter((c) => c.method === 'POST').length, 0, 'cancel sends nothing')

    await type(el.querySelector('select[name="pause-hours"]'), '3')
    await click(byText(el, 'Pause'))
    assert.equal(posts(ctx, '/control/intent').length, 0)
    assert.match(pauseRow().textContent, /Pause Ruby for 3 h\?/)
    none(el.querySelector('select[name="pause-hours"]'), 'the asked length cannot change under the confirmation')
    await click(byText(el, 'Confirm pause'))
    assert.deepEqual(posts(ctx, '/control/intent').map((c) => [c.body.action, c.body.hours]), [['pause', 3]])
    assert.deepEqual(posts(ctx, '/control').map((c) => c.body), [{ target_profile: 'ruby', action: 'pause', hours: 3, intent: 'c'.repeat(32) }])
    assert.match(el.textContent, /Paused until 13:05/)

    ctx.set(heldV4()); await poll(ctx)
    await click(byText(el, 'Resume'))
    assert.equal(posts(ctx, '/control').length, 1, 'Resume alone sends nothing')
    assert.match(pauseRow().textContent, /Resume Ruby now\?/)
    await click(byText(el, 'Confirm resume'))
    assert.deepEqual(posts(ctx, '/control').map((c) => c.body.action), ['pause', 'resume'])

    ctx.set(fx('v4/status-v4-active')); await poll(ctx)
    await click(byText(el, 'Stop for today'))
    await click(byText(el, 'Confirm stop'))
    assert.deepEqual(posts(ctx, '/control').map((c) => c.body.action), ['pause', 'resume', 'stop_today'])
    assert.match(el.textContent, /Stopped until 13:05; pending asks cancelled\./)
  } finally { await act(async () => root.unmount()); Date.now = realNow }
})

test('v4: a hold change arriving by poll withdraws an open Stop/Pause/Resume confirmation', async () => {
  atClock('2026-12-07T10:05:00-05:00')
  const ctx = v4ctx(heldV4())
  const { el, root } = await mount(ctx, mod.ControlsPage)
  try {
    await click(byText(el, 'Resume'))
    assert.ok(byText(el, 'Confirm resume'))
    await poll(ctx)                                    // same hold: the question stays
    assert.ok(byText(el, 'Confirm resume'))
    ctx.set(fx('v4/status-v4-active')); await poll(ctx)  // lifted elsewhere
    none(byText(el, 'Confirm resume'))
    assert.match(el.querySelector('.rc-msg[data-tone=warn]').textContent, /pause state changed.*Nothing was done/)
    assert.equal(ctx.calls.filter((c) => c.method === 'POST').length, 0)
  } finally { await act(async () => root.unmount()); Date.now = realNow }
})

// ---------------------------------------------------------------- a newer revision withdraws an open confirmation

test('v4: a newer settings revision arriving by poll withdraws the open Confirm; the same revision keeps it', async () => {
  atClock('2026-12-07T10:05:00-05:00')
  const pv = fx('v4/preview-v4')
  const ctx = v4ctx(fx('v4/status-v4-active'), {
    '/preview': (b) => ({ ok: true, intent: 'i'.repeat(32), digest: pv.digest, normalized: pv.normalized, effects: pv.effects, base_revision: b.base_revision }),
    '/commit': () => ({ ok: true, revision: 3, digest: pv.digest, loaded: false }) })
  const { el, root } = await mount(ctx, mod.ControlsPage)
  try {
    await click(byText(el, 'Choose'))
    await click(byText(el, 'Review changes'))
    assert.ok(byText(el, 'Confirm'))
    await poll(ctx)
    assert.ok(byText(el, 'Confirm'), 'same revision: still confirmable')
    const newer = fx('v4/status-v4-active'); newer.revision = 3; newer.settings.revision = 3
    ctx.set(newer); await poll(ctx)
    none(byText(el, 'Confirm'))
    assert.match(el.querySelector('.rc-msg[data-tone=warn]').textContent, /changed since you reviewed them \(now rev 3\)\. Nothing was saved/)
    assert.ok(el.querySelector('[data-unsaved=true]'), 'the draft is kept')
    assert.equal(posts(ctx, '/commit').length, 0)
    await click(byText(el, 'Review changes'))             // review again on the new revision, then one valid commit
    assert.equal(posts(ctx, '/preview').at(-1).body.base_revision, 3)
    await click(byText(el, 'Confirm'))
    assert.deepEqual(posts(ctx, '/commit').map((c) => c.body.base_revision), [3])
  } finally { await act(async () => root.unmount()); Date.now = realNow }
})

test('v1-v3: a newer settings revision arriving by poll withdraws the open Confirm save', async () => {
  let st = fx('status-loaded')
  const ctx = makeCtx({ '/state': () => state1(st),
    '/preview': (b) => ({ ok: true, intent: 'n'.repeat(32), digest: 'd'.repeat(64), base_revision: b.base_revision,
      effects: { checks: DESC1.checks.balanced, nudges: DESC1.nudges.balanced, checks_level: 'quiet', nudges_level: 'quiet', permissions_change: false }, normalized: b.settings }),
    '/commit': () => ({ ok: true, revision: 3, digest: 'd'.repeat(64), loaded: false }) })
  const { el, root } = await mount(ctx, mod.ControlsPage)
  try {
    const range = el.querySelector('input[type=range][name=intensity]')
    await act(async () => {
      Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set.call(range, '1')
      range.dispatchEvent(new window.Event('input', { bubbles: true })); range.dispatchEvent(new window.Event('change', { bubbles: true }))
    })
    await click(byText(el, 'Review changes'))
    assert.ok(byText(el, 'Confirm save'))
    await poll(ctx)
    assert.ok(byText(el, 'Confirm save'), 'same revision: still confirmable')
    st = fx('status-loaded'); st.revision = 2; st.settings.revision = 2
    await poll(ctx)
    none(byText(el, 'Confirm save'))
    assert.match(el.querySelector('.rc-msg[data-tone=warn]').textContent, /now rev 2/)
    assert.equal(posts(ctx, '/commit').length, 0)
  } finally { await act(async () => root.unmount()) }
})

// ---------------------------------------------------------------- v5 Goals / Steering

const goalsPv = (rev) => ({ ok: true, kind: 'goals', intent: 'n'.repeat(32), digest: 'd'.repeat(64), base_revision: rev,
  normalized: { op: 'create', title: 'Sleep by 11', category: 'health' }, effects: ['Create the goal \u201cSleep by 11\u201d (health) and its notes page.'] })
function v5ctx() {
  let mode = { st: fx('v5/status') }
  const ctx = makeCtx({ '/state': state4(fx('v4/status-v4-after')),
    '/v5/state': () => (mode.err ? mode.err : mode.off ? { ok: true, scope: SCOPE, v5: { ok: false, code: mode.off } } : v5state(mode.st)),
    '/goals/show': { ok: true, goal: fx('v5/show-run-a-10k').goal },
    '/goals/preview': () => goalsPv(mode.st.goals.revision),
    '/goals/commit': () => ({ ok: true, saved: true, revision: mode.st.goals.revision + 1, line: 'Saved goal sleep-by-11.' }),
    '/steering/preview': () => ({ ok: true, kind: 'steering', intent: 's'.repeat(32), digest: 'e'.repeat(64), base_sha: mode.st.steering.sha, normalized: 'x', effects: ['Save the page'] }),
    '/steering/commit': { ok: true, saved: true, chars: 9 } })
  ctx.mode = (m) => { mode = { st: mode.st, ...m } }
  ctx.status = () => mode.st
  return ctx
}

test('v5: a newer Goals revision or Steering page arriving by poll withdraws the open review', async () => {
  const ctx = v5ctx()
  const { el, root } = await mount(ctx, mod.ControlsRoot)
  try {
    await click(tab(el, 'Goals'))
    await type(el.querySelector('#rc-g-title'), 'Sleep by 11')
    await click(byText(el, 'Review new goal'))
    assert.ok(byText(el, 'Confirm save'))
    await poll(ctx)
    assert.ok(byText(el, 'Confirm save'), 'same revision: still confirmable')
    const st = fx('v5/status'); st.goals.revision = 8
    ctx.mode({ st }); await poll(ctx)
    none(byText(el, 'Confirm save'))
    assert.match(el.querySelector('.rc-msg[data-tone=warn]').textContent, /Changed in Ruby since you reviewed it.*Nothing was saved/)
    assert.equal(el.querySelector('#rc-g-title').value, 'Sleep by 11', 'the typed goal is kept')
    assert.equal(posts(ctx, '/goals/commit').length, 0)

    await click(tab(el, 'Steering'))
    await type(el.querySelector('textarea'), 'Tell me x')
    await click(byText(el, 'Review changes'))
    assert.ok(byText(el, 'Confirm save'))
    const st2 = fx('v5/status'); st2.goals.revision = 8; st2.steering = { ...st2.steering, sha: 'f'.repeat(64), exists: true, text: 'edited elsewhere', chars: 16 }
    ctx.mode({ st: st2 }); await poll(ctx)
    none(byText(el, 'Confirm save'))
    assert.equal(el.querySelector('textarea').value, 'Tell me x', 'the unsaved page text is kept')
    assert.equal(posts(ctx, '/steering/commit').length, 0)
  } finally { await act(async () => root.unmount()) }
})

test('v5: a failed poll keeps unsaved Goals/Steering text, blocks writes, and recovers to one valid commit', async () => {
  const ctx = v5ctx()
  const { el, root } = await mount(ctx, mod.ControlsRoot)
  try {
    await click(tab(el, 'Goals'))
    await type(el.querySelector('#rc-g-title'), 'Sleep by 11')
    await click([...el.querySelectorAll('button.rc-goal')][0])
    await type(el.querySelector('#rc-p-text'), 'Ran 6 km')
    await click(byText(el, 'Review new goal'))
    assert.ok(byText(el, 'Confirm save'))

    ctx.mode({ err: restError(503, { ok: false, code: 'ruby_unavailable' }) }); await poll(ctx)
    assert.ok(tab(el, 'Goals'), 'tabs stay: the page is not swapped for the v4 page')
    assert.match(el.querySelector('[data-rc=stale]').textContent, /could not refresh.*ruby_unavailable.*kept/)
    assert.equal(el.querySelector('#rc-g-title').value, 'Sleep by 11')
    assert.equal(el.querySelector('#rc-p-text').value, 'Ran 6 km')
    none(byText(el, 'Confirm save'), 'the open review is withdrawn')
    assert.equal(byText(el, 'Review new goal').disabled, true)
    assert.equal(byText(el, 'Review progress').disabled, true)

    ctx.mode({ err: null, off: 'needs_v5' }); await poll(ctx)   // an unusable answer while live is also stale, not an unmount
    assert.ok(tab(el, 'Goals'))
    assert.match(el.querySelector('[data-rc=stale]').textContent, /needs_v5/)
    assert.equal(el.querySelector('#rc-g-title').value, 'Sleep by 11')

    await click(tab(el, 'Steering'))
    await type(el.querySelector('textarea'), 'Tell me x')
    assert.equal(byText(el, 'Review changes').disabled, true)
    assert.equal(el.querySelector('textarea').value, 'Tell me x')
    await click(tab(el, 'Goals'))
    await type(el.querySelector('#rc-g-title'), 'Sleep by 11')
    const before = ctx.calls.filter((c) => c.method === 'POST' && /\/(preview|commit)$/.test(c.path)).length

    ctx.mode({ err: null, off: null }); await poll(ctx)          // recovery
    none(el.querySelector('[data-rc=stale]'))
    assert.equal(el.querySelector('#rc-g-title').value, 'Sleep by 11')
    assert.equal(before, 1, 'nothing was previewed or committed while stale (only the first review)')
    await click(byText(el, 'Review new goal'))
    await click(byText(el, 'Confirm save'))
    const commits = posts(ctx, '/goals/commit')
    assert.equal(commits.length, 1)
    assert.deepEqual(commits[0].body, { target_profile: 'ruby', intent: 'n'.repeat(32), digest: 'd'.repeat(64), base_revision: 7, op: { op: 'create', title: 'Sleep by 11', category: 'health' } })
    assert.match(el.textContent, /Saved by Ruby: Saved goal sleep-by-11/)
  } finally { await act(async () => root.unmount()) }
})

test('v5: while stale, an open Ideas preview cannot be approved; it can after recovery', async () => {
  let fail = false
  const st = engineStatus()
  const ctx = makeCtx({ '/state': state4(fx('v4/status-v4-after')), '/v5/state': () => (fail ? restError(503, { ok: false, code: 'ruby_unavailable' }) : v5state(st)),
    '/ideas/preview': { ok: true, intent: 'a'.repeat(32), digest: 'a'.repeat(64), expires_in_s: 300, effects: ['Pause it'] }, '/ideas/commit': { ok: true } })
  const { el, root } = await mount(ctx, mod.ControlsRoot)
  try {
    await click(tab(el, 'Ideas'))
    await click(byText(el.querySelector('[data-routine="rt-morning-1"]'), 'Pause'))
    assert.ok(byText(el, 'Approve pause'))
    fail = true; await poll(ctx)
    assert.ok(el.querySelector('[data-rc=stale]'))
    assert.equal(byText(el, 'Approve pause').disabled, true)
    await click(byText(el, 'Approve pause'))
    assert.equal(posts(ctx, '/ideas/commit').length, 0)
    fail = false; await poll(ctx)
    assert.equal(byText(el, 'Approve pause').disabled, false)
    await click(byText(el, 'Approve pause'))
    assert.equal(posts(ctx, '/ideas/commit').length, 1)
  } finally { await act(async () => root.unmount()) }
})

// ---------------------------------------------------------------- unsupported_topology / contract_mismatch in plain words

const TOPOLOGY = /different dashboard process.*Nothing was changed\. Reload the page and review again/
const CONTRACT = /Ruby and Ruby Controls no longer agree on the controls contract.*Nothing was changed\. Update Ruby or Ruby Controls so they match, then reload the page/
const badMsg = (el) => { const m = el.querySelector('.rc-msg[data-tone=bad]'); assert.ok(m, 'a refusal message is shown'); return m.textContent }

test('unsupported_topology and contract_mismatch are explained in every error table (v5, Ideas)', () => {
  for (const [code, re] of [['unsupported_topology', TOPOLOGY], ['contract_mismatch', CONTRACT]]) {
    const t = mod.v5ErrText({ code })
    assert.match(t, new RegExp(`^${code} \\u2014 `))
    assert.match(t, re)
  }
  const i = mod.ideasErrText('unsupported_topology')
  assert.doesNotMatch(i, /^Ruby refused this change\./)
  assert.match(i, TOPOLOGY)
  assert.match(i, /\(unsupported_topology\)$/)
  assert.match(mod.ideasErrText('contract_mismatch'), /Nothing was changed.*\(contract_mismatch\)$/)
})

test('v4: a commit refused as unsupported_topology and a preview refused as contract_mismatch say what to do', async () => {
  atClock('2026-12-07T10:05:00-05:00')
  const pv = fx('v4/preview-v4')
  let previewErr = null
  const ctx = v4ctx(fx('v4/status-v4-active'), {
    '/preview': (b) => previewErr || ({ ok: true, intent: 'i'.repeat(32), digest: pv.digest, normalized: pv.normalized, effects: pv.effects, base_revision: b.base_revision }),
    '/commit': restError(409, { ok: false, code: 'unsupported_topology' }) })
  const { el, root } = await mount(ctx, mod.ControlsPage)
  try {
    await click(byText(el, 'Choose'))
    await click(byText(el, 'Review changes'))
    await click(byText(el, 'Confirm'))
    assert.equal(posts(ctx, '/commit').length, 1)
    assert.match(badMsg(el), /^Not saved: unsupported_topology \u2014 /)
    assert.match(badMsg(el), TOPOLOGY)
    previewErr = restError(409, { ok: false, code: 'contract_mismatch' })
    await click(byText(el, 'Review changes'))
    assert.match(badMsg(el), /^Not saved: contract_mismatch \u2014 /)
    assert.match(badMsg(el), CONTRACT)
    none(byText(el, 'Confirm'), 'nothing to confirm after a refused preview')
    assert.equal(posts(ctx, '/commit').length, 1)
  } finally { await act(async () => root.unmount()); Date.now = realNow }
})

test('v4: Stop for today refused as unsupported_topology or contract_mismatch shows the plain message', async () => {
  atClock('2026-12-07T10:05:00-05:00')
  let code = 'unsupported_topology'
  const ctx = v4ctx(fx('v4/status-v4-active'), { '/control': () => restError(409, { ok: false, code }) })
  const { el, root } = await mount(ctx, mod.ControlsPage)
  try {
    await click(byText(el, 'Stop for today'))
    await click(byText(el, 'Confirm stop'))
    assert.match(badMsg(el), /^Not done: unsupported_topology \u2014 /)
    assert.match(badMsg(el), TOPOLOGY)
    code = 'contract_mismatch'
    await click(byText(el, 'Stop for today'))
    await click(byText(el, 'Confirm stop'))
    assert.match(badMsg(el), CONTRACT)
    assert.equal(posts(ctx, '/control').length, 2)
  } finally { await act(async () => root.unmount()); Date.now = realNow }
})

test('v1-v3: commit refused as unsupported_topology, preview and Pause refused as contract_mismatch, in plain words', async () => {
  let previewErr = null
  const ctx = makeCtx({ '/state': () => state1(fx('status-loaded')),
    '/preview': (b) => previewErr || ({ ok: true, intent: 'n'.repeat(32), digest: 'd'.repeat(64), base_revision: b.base_revision,
      effects: { checks: DESC1.checks.balanced, nudges: DESC1.nudges.balanced, checks_level: 'quiet', nudges_level: 'quiet', permissions_change: false }, normalized: b.settings }),
    '/commit': restError(409, { ok: false, code: 'unsupported_topology' }),
    '/control/intent': (b) => ({ ok: true, intent: 'c'.repeat(32), action: b.action }),
    '/control': restError(409, { ok: false, code: 'contract_mismatch' }) })
  const { el, root } = await mount(ctx, mod.ControlsPage)
  try {
    const range = el.querySelector('input[type=range][name=intensity]')
    await act(async () => {
      Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set.call(range, '1')
      range.dispatchEvent(new window.Event('input', { bubbles: true })); range.dispatchEvent(new window.Event('change', { bubbles: true }))
    })
    await click(byText(el, 'Review changes'))
    await click(byText(el, 'Confirm save'))
    assert.equal(posts(ctx, '/commit').length, 1)
    assert.match(badMsg(el), /^Not saved: /)
    assert.match(badMsg(el), TOPOLOGY)
    assert.match(badMsg(el), /\(unsupported_topology\)/)
    previewErr = restError(409, { ok: false, code: 'contract_mismatch' })
    await click(byText(el, 'Review changes'))
    assert.match(badMsg(el), CONTRACT)
    assert.match(badMsg(el), /\(contract_mismatch\)/)
    none(byText(el, 'Confirm save'))
    await click(byText(el, 'Pause 1 hour'))
    await click(byText(el, 'Confirm pause'))
    assert.match(badMsg(el), /^Not done: /)
    assert.match(badMsg(el), CONTRACT)
    assert.equal(posts(ctx, '/commit').length, 1)
  } finally { await act(async () => root.unmount()) }
})
