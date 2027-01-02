// Conversation Memory (Setup): the optional ruby-context/v1 card. jsdom with the host Desktop's own React, plugin.js
// unmodified; the backend is a synthetic double of the contract. No network.
import test, { afterEach } from 'node:test'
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
const nav = await import('./nav.mjs')
const { act } = React

const GET = '/conversation-memory'
const PREVIEW = '/conversation-memory/preview'
const CONFIRM = '/conversation-memory/confirm'
const K = 1024
const SIZES = { light: [32, 24], standard: [64, 48], balanced: [96, 70], extended: [128, 96], deep: [192, 144], maximum: [256, 192] }
const option = (mode) => ({ mode, window: SIZES[mode][0] * K, threshold: SIZES[mode][1] * K })
const usage = (over = {}) => ({ used: 48 * K, limit: 96 * K, as_of: 1790000000, compressions: 2, history: [{ at: 1789990000, count: 1 }, { at: 1789999000, count: 2 }], basis: 'prompt', ...over })
const state = (over = {}) => ({ ok: true, contract: 'ruby-context/v1', revision: 'rev-1', window: 96 * K, threshold: 70 * K, ratio: 0.9, enabled: true, capacity: 256 * K,
  source: 'provider', mode: 'balanced', options: Object.keys(SIZES).map(option), writable: true, reason: '', usage: usage(), ...over })
const soon = () => Math.floor(Date.now() / 1000) + 120
const preview = (over = {}) => (b) => {
  const o = b.mode === 'custom' ? b : b.mode === 'automatic' ? { window: 256 * K, threshold: 128 * K } : option(b.mode)
  return { ok: true, review: 'review-1', mode: b.mode, window: o.window, threshold: o.threshold, expires: soon(), ...over }
}
const fail = (status, code) => new Error(`${status}: ${JSON.stringify({ ok: false, code })}`)
const later = () => { let done; const wait = new Promise((r) => { done = r }); return { wait, done } }

const roots = []
const realNow = Date.now
afterEach(async () => {
  Date.now = realNow
  delete document.hidden
  for (const r of roots.splice(0)) await act(async () => r.unmount())
  document.body.replaceChildren()
  sdk.host.state.profile.set('ruby')
})
const settle = async () => { for (let i = 0; i < 2; i++) await act(async () => { await new Promise((r) => setTimeout(r, 0)) }) }
async function mount(script, Comp = mod.ConversationMemory) {
  const calls = []
  const api = { current: null }
  const ctx = { calls, intervals: [], registerMany: () => {}, onDispose: () => {},
    setInterval: (f) => { ctx.intervals.push(f); return () => { ctx.intervals = ctx.intervals.filter((x) => x !== f) } },
    setTimeout: (f, ms) => { const t = setTimeout(f, ms); t.unref(); return () => clearTimeout(t) },
    rest: async (path, opts = {}) => {
      calls.push({ path, method: opts.method || 'GET', body: opts.body })
      const r = typeof script[path] === 'function' ? await script[path](opts.body) : script[path]
      if (r instanceof Error) throw r
      if (r === undefined) throw new Error('404: {"detail":"Not Found"}')
      return structuredClone(r)
    } }
  const el = document.createElement('div')
  document.body.append(el)
  const root = createRoot(el)
  roots.push(root)
  await act(async () => root.render(React.createElement(Comp, { ctx, api })))
  await settle()
  return { el, ctx, calls, root, poll: async () => { await act(async () => { await api.current.poll() }); await settle() } }
}
const rc = (el, name) => el.querySelector(`[data-rc="${name}"]`)
const said = (el, name) => { const n = rc(el, name); return n ? n.textContent : null }
const press = async (n) => { assert.ok(n, 'the control exists'); assert.ok(!n.disabled, `${n.textContent} is enabled`); await act(async () => n.dispatchEvent(new window.MouseEvent('click', { bubbles: true }))); await settle() }
const type = async (n, value) => {
  assert.ok(n && !n.disabled, 'the field can be used')
  await act(async () => { Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set.call(n, String(value)); n.dispatchEvent(new window.Event('input', { bubbles: true })) })
}
const slider = (el) => el.querySelector('input[type=range]')
const kind = (el, v) => el.querySelector(`[data-rc=seg-memory-kind] [data-value=${v}]`)
const yes = (el) => el.querySelector('[data-rc=confirm-yes]')
const posts = (m) => m.calls.filter((c) => c.method === 'POST')
const reads = (m) => m.calls.filter((c) => c.method === 'GET').length
const reviewDeep = async (m) => { await type(slider(m.el), 4); await press(rc(m.el, 'memory-review')) }

test('no card without the route, or for another profile, and neither is asked again', async () => {
  for (const error of [undefined, new Error('404: Not Found'), new Error('Expected JSON from http://127.0.0.1/x but got HTML (status 200). The endpoint is likely missing on the Hermes backend.')]) {
    const m = await mount({ [GET]: error })
    assert.equal(m.el.textContent, '')
    await m.poll()
    assert.equal(reads(m), 1)
  }
  await act(async () => sdk.host.state.profile.set('other'))
  const m = await mount({ [GET]: state() })
  assert.equal(m.el.textContent, '')
  assert.equal(m.calls.length, 0)
})

test('the saved size, the use, the compression history and the limits are shown as reported', async () => {
  const m = await mount({ [GET]: state() })
  assert.equal(said(m.el, 'memory-state'), 'Balanced')
  assert.equal(said(m.el, 'memory-used'), '48K of 96K tokens (50%)')
  assert.match(said(m.el, 'memory-basis'), /^Counted from the last request to the model\. Reported /)
  assert.equal(m.el.querySelector('[role=meter]').getAttribute('aria-valuenow'), '50')
  assert.ok(rc(m.el, 'memory-mark'))
  assert.equal(said(m.el, 'memory-compressions'), 'This chat has been summarized 2 times.')
  const rows = [...m.el.querySelectorAll('[data-rc=memory-history] tbody tr')].map((r) => r.lastChild.textContent)
  assert.deepEqual(rows, ['2', '1'], 'newest first, exactly the reported entries')
  assert.match(said(m.el, 'memory-capacity'), /limit of 256K tokens.*does not prove that the server can handle it/)
  assert.match(m.el.textContent, /does not change how often Ruby texts you/)
  assert.match(m.el.textContent, /including Bot Chat/)
  assert.equal(posts(m).length, 0)
})

test('unknown use is said to be unknown, never zero; an estimate and another limit are labelled', async () => {
  const none = await mount({ [GET]: state({ usage: usage({ used: null, limit: null, as_of: null, compressions: null, history: [], basis: 'unknown' }) }) })
  assert.equal(said(none.el, 'memory-used'), 'How full the chat is has not been reported.')
  assert.equal(none.el.querySelector('[role=meter]'), null)
  assert.match(said(none.el, 'memory-compressions'), /has not been reported/)
  assert.match(said(none.el, 'memory-history'), /No dated history was reported/)
  const est = await mount({ [GET]: state({ usage: usage({ used: 70 * K, limit: 64 * K, basis: 'estimate', as_of: null }) }) })
  assert.match(said(est.el, 'memory-used'), /^About 70K of 64K tokens \(109%\)$/)
  assert.equal(est.el.querySelector('[role=meter]').getAttribute('aria-valuenow'), '100')
  assert.equal(rc(est.el, 'memory-mark'), null, 'the saved summarizing point is not drawn on a different limit')
  assert.match(said(est.el, 'memory-basis'), /estimate, not an exact count.*was not reported/)
  assert.match(said(est.el, 'memory-differs'), /64K, not the 96K/)
  const half = await mount({ [GET]: state({ usage: usage({ limit: null, compressions: 0 }) }) })
  assert.match(said(half.el, 'memory-used'), /configured size, chat limit not reported/)
  assert.match(said(half.el, 'memory-compressions'), /has not been summarized yet/)
})

test('the slider offers only the supported sizes, in order, and moving it sends nothing', async () => {
  const m = await mount({ [GET]: state({ capacity: 192 * K, options: [option('deep'), option('light'), option('balanced')] }) })
  const s = slider(m.el)
  assert.deepEqual([s.min, s.max, s.value], ['0', '2', '1'])
  assert.deepEqual([...m.el.querySelectorAll('.rc-mem-scale span')].map((n) => n.firstChild.textContent), ['Light', 'Balanced', 'Deep'])
  assert.equal(s.getAttribute('aria-valuetext'), 'Balanced: 96K tokens, summarizes at or before 70K')
  const before = said(m.el, 'memory-impact')
  await type(s, 2)
  assert.match(said(m.el, 'memory-pick'), /^Deep192K tokens, summarizes at or before 144KNot saved yet$/)
  assert.notEqual(said(m.el, 'memory-impact'), before)
  assert.equal(said(m.el, 'memory-state'), 'Balanced', 'the saved setting is still named')
  assert.equal(posts(m).length, 0)
  await press(rc(m.el, 'memory-undo'))
  assert.equal(slider(m.el).value, '1')
  assert.ok(rc(m.el, 'memory-review').disabled)
})

test('a size is reviewed, then confirmed once, with exactly the contract bodies', async () => {
  const saved = state({ revision: 'rev-2', mode: 'deep', window: 192 * K, threshold: 144 * K })
  const m = await mount({ [GET]: state(), [PREVIEW]: preview(), [CONFIRM]: saved })
  await reviewDeep(m)
  assert.deepEqual(posts(m), [{ path: PREVIEW, method: 'POST', body: { revision: 'rev-1', mode: 'deep' } }])
  const box = rc(m.el, 'confirm-memory')
  assert.equal(document.activeElement, box)
  for (const t of [/Now: Balanced \(96K/, /After: Deep \(192K tokens, summarizes at or before 144K\)/, /including Bot Chat/, /hosted model.*more of your chat history/, /already open/, /does not prove/]) assert.match(box.textContent, t)
  assert.ok(slider(m.el).disabled, 'the choice cannot move under an open review')
  await act(async () => { for (let i = 0; i < 2; i++) yes(m.el).dispatchEvent(new window.MouseEvent('click', { bubbles: true })) })
  await settle()
  assert.deepEqual(posts(m).slice(1), [{ path: CONFIRM, method: 'POST', body: { review: 'review-1' } }])
  assert.match(said(m.el, 'memory-msg'), /^Saved for the Ruby profile: Deep\./)
  assert.equal(said(m.el, 'memory-state'), 'Deep')
  assert.equal(rc(m.el, 'confirm-memory'), null)
})

test('cancel writes nothing', async () => {
  const m = await mount({ [GET]: state(), [PREVIEW]: preview() })
  await reviewDeep(m)
  await press(rc(m.el, 'confirm-no'))
  assert.equal(rc(m.el, 'confirm-memory'), null)
  assert.deepEqual(posts(m).map((c) => c.path), [PREVIEW])
})

test('Restore recommended asks for a review of Automatic and never saves by itself', async () => {
  const m = await mount({ [GET]: state(), [PREVIEW]: preview(), [CONFIRM]: state({ mode: 'automatic', window: 256 * K, threshold: 128 * K, revision: 'rev-2' }) })
  assert.equal(said(m.el, 'memory-restore'), 'Restore recommended settings')
  await press(rc(m.el, 'memory-restore'))
  assert.deepEqual(posts(m).map((c) => [c.path, c.body]), [[PREVIEW, { revision: 'rev-1', mode: 'automatic' }]])
  await press(yes(m.el))
  assert.equal(said(m.el, 'memory-state'), 'Automatic')
  assert.ok(rc(m.el, 'memory-restore').disabled)
  assert.match(slider(m.el).getAttribute('aria-valuetext'), /Automatic is chosen/)
  await press(kind(m.el, 'size'))
  assert.match(said(m.el, 'memory-pick'), /^Maximum256K.*Not saved yet$/)
})

test('without an independent limit Automatic is not offered and the recommended size is at most 96K', async () => {
  const m = await mount({ [GET]: state({ source: 'configured', mode: 'deep', window: 192 * K, threshold: 144 * K }), [PREVIEW]: preview() })
  assert.equal(kind(m.el, 'automatic'), null)
  assert.ok(rc(m.el, 'memory-no-auto'))
  assert.match(said(m.el, 'memory-capacity'), /only limit Ruby knows is the one already set here/)
  assert.equal(said(m.el, 'memory-restore'), 'Restore recommended (Balanced, 96K)')
  await press(rc(m.el, 'memory-restore'))
  assert.deepEqual(posts(m)[0].body, { revision: 'rev-1', mode: 'balanced' })
  const pick = (over) => mod.memoryRecommended(mod.memoryStatus(state({ source: 'unknown', ...over })))
  assert.deepEqual(pick({ options: [option('light'), { mode: 'maximum', window: 40 * K, threshold: 30 * K }] }), { mode: 'light' })
  assert.deepEqual(pick({ options: [{ mode: 'maximum', window: 20 * K, threshold: 15 * K }] }), { mode: 'maximum' })
  assert.equal(pick({ options: [] }), null)
})

test('a refused Automatic is explained, and Restore then offers a size', async () => {
  const m = await mount({ [GET]: state(), [PREVIEW]: () => fail(400, 'automatic_unavailable') })
  await press(rc(m.el, 'memory-restore'))
  assert.match(said(m.el, 'memory-msg'), /no safe limit for this model\. Nothing was saved/)
  assert.equal(kind(m.el, 'automatic'), null)
  assert.ok(rc(m.el, 'memory-restore').disabled, 'Balanced is already the saved size')
  assert.equal(posts(m).length, 1)
})

test('custom numbers follow the contract limits and are sent as whole numbers', async () => {
  const bad = (w, t, cap = 256 * K) => (mod.memoryCustomProblem(w, t, cap) || {}).field || null
  assert.deepEqual([bad('64000', '4096'), bad('63999', '4096'), bad('262144', '222822'), bad('262145', '4096'), bad('262144', '222823'), bad('64000', '4095'), bad('1e5', '4096'), bad('9000.5', '4096'), bad('', ''), bad('100,000', '85,000')],
    [null, 'window', null, 'window', 'threshold', 'threshold', 'window', 'window', 'window', null])
  const m = await mount({ [GET]: state(), [PREVIEW]: preview() })
  await press(kind(m.el, 'custom'))
  const at = (n) => m.el.querySelector(`input[name=memory-${n}]`)
  assert.deepEqual([at('window').value, at('threshold').value], [String(96 * K), String(70 * K)])
  await type(at('threshold'), 96 * K)
  assert.equal(at('threshold').getAttribute('aria-invalid'), 'true')
  assert.match(said(m.el, 'memory-problem'), /to 83,558 tokens/)
  assert.ok(rc(m.el, 'memory-review').disabled)
  await type(at('window'), '100,000')
  await type(at('threshold'), '60000')
  assert.equal(said(m.el, 'memory-problem'), '')
  await press(rc(m.el, 'memory-review'))
  assert.deepEqual(posts(m)[0].body, { revision: 'rev-1', mode: 'custom', window: 100000, threshold: 60000 })
  const none = await mount({ [GET]: state({ capacity: null, source: 'unknown' }) })
  assert.equal(kind(none.el, 'custom'), null, 'no custom size without a known ceiling')
})

test('read-only: summaries switched off, or a setting Ruby may not write', async () => {
  const off = await mount({ [GET]: state({ enabled: false, writable: false, reason: 'compression_disabled' }) })
  assert.match(said(off.el, 'memory-readonly'), /switched off in Hermes/)
  assert.ok(!rc(off.el, 'memory-mark') && !/summarizes at/.test(off.el.textContent), 'no summarizing point while summaries are off')
  const held = await mount({ [GET]: state({ writable: false, reason: '/Users/someone/config.yaml' }) })
  assert.match(said(held.el, 'memory-readonly'), /cannot change it here/)
  assert.ok(!held.el.textContent.includes('/Users/'), 'an unexpected reason is never printed')
  for (const m of [off, held]) {
    assert.ok(slider(m.el).disabled)
    assert.ok([...m.el.querySelectorAll('[data-rc=seg-memory-kind] button')].every((b) => b.disabled))
    assert.equal(rc(m.el, 'memory-review'), null)
    assert.equal(rc(m.el, 'memory-restore'), null)
  }
  const script = { [GET]: state() }
  const turned = await mount(script)
  await type(slider(turned.el), 4)
  script[GET] = state({ writable: false, reason: 'managed' })
  await turned.poll()
  assert.match(said(turned.el, 'memory-pick'), /^Balanced/, 'an unsent choice is not shown as if it were set')
})

test('losing access clears the card whatever the body or the step, and polling stops', async () => {
  const denials = [fail(401, 'unauthorized'), new Error('403: '), new Error("Error invoking remote method 'hermes:api': Error: 401: <html>"), new Error('403: {"ok":false,"status":200}')]
  for (const denial of denials) {
    for (const step of [GET, PREVIEW, CONFIRM]) {
      const script = { [GET]: state(), [PREVIEW]: preview(), [CONFIRM]: denial }
      const m = await mount(script)
      if (step === PREVIEW) script[PREVIEW] = denial
      if (step === GET) { await type(slider(m.el), 4); script[GET] = denial; await m.poll() } else await reviewDeep(m)
      if (step === CONFIRM) await press(yes(m.el))
      assert.equal(said(m.el, 'memory-state'), 'No access')
      assert.ok(!/48K|96K|192K|Balanced|Deep/.test(m.el.textContent), 'nothing Ruby said is left')
      const n = m.calls.length
      await m.poll()
      assert.equal(m.calls.length, n)
      script[GET] = state()
      await press(rc(m.el, 'memory-retry'))
      assert.equal(said(m.el, 'memory-state'), 'Balanced')
      assert.equal(slider(m.el).value, '2', 'the earlier choice is not brought back')
    }
  }
})

test('a stale or expired confirmation is refused, read again and never repeated', async () => {
  const script = { [GET]: state(), [PREVIEW]: preview(), [CONFIRM]: fail(409, 'stale_review') }
  const m = await mount(script)
  await reviewDeep(m)
  script[GET] = state({ revision: 'rev-9', mode: 'light', window: 32 * K, threshold: 24 * K })
  await press(yes(m.el))
  assert.match(said(m.el, 'memory-msg'), /did not save it/)
  assert.equal(said(m.el, 'memory-state'), 'Light')
  assert.equal(rc(m.el, 'confirm-memory'), null)
  await m.poll()
  assert.equal(posts(m).filter((c) => c.path === CONFIRM).length, 1)
  await press(rc(m.el, 'memory-review'))
  assert.equal(posts(m).at(-1).body.revision, 'rev-9', 'a new review starts from what was read again')
})

test('an unknown outcome is never called saved and never sent again', async () => {
  for (const answer of [new Error('timed out'), fail(503, 'busy'), { ok: true }, { ok: false, code: 'x' }]) {
    const m = await mount({ [GET]: state(), [PREVIEW]: preview(), [CONFIRM]: answer })
    await reviewDeep(m)
    await press(yes(m.el))
    assert.match(said(m.el, 'memory-msg'), /did not confirm whether this was saved\. It will not be sent again/)
    assert.equal(reads(m), 2)
    await m.poll()
    assert.equal(posts(m).filter((c) => c.path === CONFIRM).length, 1)
  }
  const other = await mount({ [GET]: state(), [PREVIEW]: preview(), [CONFIRM]: state() })
  await reviewDeep(other)
  await press(yes(other.el))
  assert.match(said(other.el, 'memory-msg'), /not the ones you confirmed/)
})

test('a review that ran out cannot be confirmed, even before the page redraws', async () => {
  const m = await mount({ [GET]: state(), [PREVIEW]: preview(), [CONFIRM]: state() })
  await reviewDeep(m)
  Date.now = () => realNow() + 121000
  await press(yes(m.el))
  assert.match(said(m.el, 'memory-expiry'), /has run out/)
  assert.ok(yes(m.el).disabled)
  assert.deepEqual(posts(m).map((c) => c.path), [PREVIEW])
})

test('a review that does not match the choice is not offered for confirmation', async () => {
  for (const over of [{ window: 256 * K }, { threshold: 1 }, { mode: 'automatic' }, { review: '' }, { expires: null }, { expires: 1 }, { ok: false }]) {
    const m = await mount({ [GET]: state(), [PREVIEW]: preview(over) })
    await reviewDeep(m)
    assert.equal(rc(m.el, 'confirm-memory'), null)
    assert.match(said(m.el, 'memory-msg'), /Nothing was saved/)
  }
})

test('polling refreshes the use, keeps an unsaved choice and withdraws an outdated review', async () => {
  const script = { [GET]: state(), [PREVIEW]: preview() }
  const m = await mount(script)
  await type(slider(m.el), 4)
  script[GET] = state({ usage: usage({ used: 60 * K }) })
  await m.poll()
  assert.match(said(m.el, 'memory-used'), /^60K/)
  assert.equal(slider(m.el).value, '4')
  await press(rc(m.el, 'memory-review'))
  await m.poll()
  assert.ok(rc(m.el, 'confirm-memory'), 'an unchanged revision keeps the review')
  script[GET] = state({ revision: 'rev-2' })
  await m.poll()
  assert.equal(rc(m.el, 'confirm-memory'), null)
  assert.match(said(m.el, 'memory-msg'), /review was withdrawn/)
})

test('a failed poll keeps the last answer marked out of date and blocks changes until Ruby answers', async () => {
  const script = { [GET]: state(), [PREVIEW]: preview() }
  const m = await mount(script)
  await reviewDeep(m)
  script[GET] = state({ mode: 'unheard_of' })
  await m.poll()
  assert.ok(rc(m.el, 'memory-stale'))
  assert.equal(rc(m.el, 'confirm-memory'), null)
  assert.ok(slider(m.el).disabled && rc(m.el, 'memory-restore').disabled)
  script[GET] = state()
  await m.poll()
  assert.equal(rc(m.el, 'memory-stale'), null)
  assert.ok(!slider(m.el).disabled)
  const first = await mount({ [GET]: fail(500, 'boom') })
  assert.match(first.el.textContent, /They are unknown/)
  assert.equal(slider(first.el), null)
})

test('a hidden window is not polled, polls do not stack, and coming back reads once', async () => {
  const script = { [GET]: state() }
  const m = await mount(script)
  Object.defineProperty(document, 'hidden', { value: true, configurable: true })
  await m.poll()
  assert.equal(reads(m), 1)
  delete document.hidden
  const slow = later()
  script[GET] = () => slow.wait
  await act(async () => document.dispatchEvent(new window.Event('visibilitychange')))
  await act(async () => document.dispatchEvent(new window.Event('visibilitychange')))
  assert.equal(reads(m), 2)
  await act(async () => slow.done(state()))
})

test('late answers never return after a save, another profile or another gateway', async () => {
  const script = { [GET]: state(), [PREVIEW]: preview(), [CONFIRM]: state({ revision: 'rev-2', mode: 'deep', window: 192 * K, threshold: 144 * K }) }
  const m = await mount(script)
  await reviewDeep(m)
  const old = later()
  script[GET] = () => old.wait
  await act(async () => document.dispatchEvent(new window.Event('visibilitychange')))
  await press(yes(m.el))
  await act(async () => old.done(state()))
  await settle()
  assert.equal(said(m.el, 'memory-state'), 'Deep', 'a read from before the save is dropped')
  const slow = later()
  script[PREVIEW] = () => slow.wait
  script[GET] = state()
  await type(slider(m.el), 0)
  await press(rc(m.el, 'memory-review'))
  await act(async () => sdk.host.state.profile.set('other'))
  assert.equal(m.el.textContent, '')
  await act(async () => sdk.host.state.profile.set('ruby'))
  await settle()
  await act(async () => slow.done(preview()({ mode: 'light' })))
  await settle()
  assert.equal(rc(m.el, 'confirm-memory'), null)
  script[GET] = state({ mode: 'light', window: 32 * K, threshold: 24 * K })
  sdk.__bumpEpoch()
  await m.poll()
  assert.equal(said(m.el, 'memory-state'), 'Light', 'the new gateway is read from scratch')
  script[GET] = fail(403, 'scope_mismatch')
  await m.poll()
  assert.equal(said(m.el, 'memory-state'), 'No access')
  script[GET] = state()
  sdk.__bumpEpoch()
  await m.poll()
  assert.equal(said(m.el, 'memory-state'), 'Balanced', 'a refusal by one gateway does not stick to the next')
})

test('an answer that breaks the contract is unknown, not guessed', () => {
  assert.ok(mod.memoryStatus(state()))
  for (const over of [{ contract: 'ruby-context/v2' }, { revision: '' }, { window: '96' }, { window: 0 }, { ratio: null }, { enabled: 1 }, { source: 'url' }, { mode: 'huge' }, { writable: undefined }, { reason: null },
    { options: [{ ...option('light'), mode: 'custom' }] }, { options: [option('light'), option('light')] }, { options: [{ mode: 'light', window: 10, threshold: 10 }] },
    { usage: null }, { usage: usage({ used: -1 }) }, { usage: usage({ limit: 0 }) }, { usage: usage({ basis: 'sum' }) }, { usage: usage({ history: [{ at: 1 }] }) }]) {
    assert.equal(mod.memoryStatus(state(over)), null, JSON.stringify(over))
  }
})

test('on Setup the card uses the shell\u2019s one interval, and only while Setup is open', async () => {
  const fx = (n) => JSON.parse(readFileSync(new URL(`./fixtures/${n}.json`, import.meta.url), 'utf8'))
  const scope = { state: 'ruby', profile: 'ruby', target: 'ruby' }
  const m = await mount({ [GET]: state(), '/state': { ok: true, contract: 'ruby-controls/v4', scope, describe: fx('v4/describe'), status: fx('v4/status-v4-active') },
    '/v5/state': { ok: true, scope, v5: { ok: true, contract: 'ruby-controls/v5', describe: fx('v5/describe'), status: fx('v5/status') } } }, mod.ControlsRoot)
  const asked = () => m.calls.filter((c) => c.path === GET).length
  const beat = async () => { assert.equal(m.ctx.intervals.length, 1); await act(async () => { await m.ctx.intervals[0]() }); await settle() }
  await beat()
  assert.equal(asked(), 0)
  await nav.openPlace(m.el, 'setup')
  assert.ok(rc(m.el, 'memory'))
  assert.equal(asked(), 1)
  await beat()
  assert.equal(asked(), 2)
  await nav.openPlace(m.el, 'style')
  assert.equal(rc(m.el, 'memory'), null)
  await beat()
  assert.equal(asked(), 2)
})
