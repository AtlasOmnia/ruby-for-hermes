// "Overnight ideas" (issue #27): the review card and its line on Home. It shows Ruby's exact sentence, keeps one answer per
// press, never sends or turns anything on, and says so. Invented ideas only.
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


const settle = async () => { for (let i = 0; i < 3; i++) await act(async () => { await new Promise((r) => setTimeout(r, 0)) }) }
const SAY = ['\u201cDentist\u201d is tomorrow at 9:00 AM. A short checklist might help. I haven\u2019t prepared anything.', '\u201cBook club\u201d is today at 7:00 PM. A one-page summary might help. I haven\u2019t prepared anything.']
const prepOf = (o = {}) => ({ on: true, nights: 14, looked: 11, quiet: 2, found: 2, later: 0, missed: 0, reviewed: 0, useful: 0, span: 0, met: false, bar: { reviews: 20, share: 70, days: 14 }, ideas: SAY.map((text, i) => ({ id: 7 - i, text, day: `2026-12-2${3 - i}` })), ...o })
function ruby(prep) {
  const box = { prep, offers: undefined, calls: [], said: {}, hook: null, stale: false }
  const ctx = { source: 'plugin:ruby-controls', box, register: () => () => {}, registerMany: () => () => {}, onDispose: () => {}, storage: { get: (k, d) => (k === 'start.hidden' ? true : d), set: () => {}, remove: () => {} },
    setInterval: (f) => { ctx.poll = f; return () => {} }, setTimeout: (f, ms) => { const x = setTimeout(f, ms); x.unref(); return () => clearTimeout(x) },
    rest: async (path, opts = {}) => {
      const body = opts.body === undefined ? undefined : clone(opts.body)
      box.calls.push({ path, method: opts.method || 'GET', body })
      const run = () => {
        if (path === '/state') return state4
        if (path === '/v5/state') { if (box.stale) throw new Error('timeout'); return v5state(fx('v5/status')) }
        if (path === '/prep/state') { if (!box.prep) throw restError(501, { ok: false, code: 'needs_prep' }); return { ok: true, prep: clone(box.prep), ...(box.offers === undefined ? {} : { offers: clone(box.offers) }) } }
        if (path === '/prep/offers') {
          const p = box.prep
          if (body.on && !p.met) throw restError(409, { ok: false, code: 'prep_bar' })
          box.offers = { ...box.offers, on: body.on, held: null }
          return { ok: true, kind: 'prep_offers', saved: true, on: body.on, reviewed: p.reviewed, useful: p.useful, span: p.span, met: p.met, bar: clone(p.bar) }
        }
        if (path === '/prep/review') {
          const p = box.prep, had = box.said[body.id]
          if (!had && !p.ideas.some((x) => x.id === body.id)) throw restError(404, { ok: false, code: 'not_found' })
          if (!had) p.reviewed += 1
          p.useful += (body.answer === 'useful') - (had === 'useful')
          box.said[body.id] = body.answer; p.ideas = p.ideas.filter((x) => x.id !== body.id)
          return { ok: true, kind: 'prep', saved: true, id: body.id, answer: body.answer, reviewed: p.reviewed, useful: p.useful, span: p.span, met: p.met, bar: clone(p.bar) }
        }
        throw new Error('404: {"detail":"Not Found"}')
      }
      return box.hook ? box.hook(path, body, run) : run()
    } }
  return ctx
}
const roots = []
async function mount(ctx, open = true) {
  for (const r of roots.splice(0)) await act(async () => r.unmount())
  document.body.innerHTML = ''
  const el = document.createElement('div'); document.body.appendChild(el)
  const root = createRoot(el); roots.push(root)
  await act(async () => { root.render(React.createElement(mod.ControlsRoot, { ctx })) })
  await settle()
  if (open) { await nav.openPlace(el, 'helps'); await click(el.querySelector('[data-sub="routines"]')) }
  return el
}
const hook = (el, n) => el.querySelector(`[data-rc="${n}"]`)
const click = async (n) => { assert.ok(n, 'the button is there'); await act(async () => { n.focus(); n.dispatchEvent(new window.MouseEvent('click', { bubbles: true })) }); await settle() }
const row = (el, id) => el.querySelector(`[data-idea-id="${id}"]`)
const pick = (el, id, a) => row(el, id).querySelector(`[data-answer="${a}"]`)
const reads = (ctx) => ctx.box.calls.filter((c) => c.path === '/prep/state').length
const posts = (ctx) => ctx.box.calls.filter((c) => c.method === 'POST')
test.beforeEach(() => { sdk.host.state.profile.set('ruby') })
test.afterEach(async () => { for (const r of roots.splice(0)) await act(async () => r.unmount()) })

test('Home names how many wait and leads to the card; the card shows the exact sentence and saves one answer per press', async () => {
  const ctx = ruby(prepOf())
  const el = await mount(ctx, false)
  assert.match(el.textContent, /Ruby has 2 overnight ideas for you to review\./)
  await click([...el.querySelectorAll('button')].find((b) => b.textContent === 'Review'))
  assert.equal(nav.currentPlace(el), 'helps')
  assert.deepEqual([...el.querySelectorAll('.rc-night-said')].map((n) => n.textContent), SAY)
  assert.match(row(el, 7).textContent, /Idea from Wednesday, December 23/)
  assert.equal(hook(el, 'night-count').textContent, '0 of 20 reviewed.')
  assert.deepEqual(posts(ctx), [])
  await click(pick(el, 7, 'useful'))
  assert.deepEqual(posts(ctx), [{ path: '/prep/review', method: 'POST', body: { target_profile: 'ruby', id: 7, answer: 'useful' } }])
  assert.match(row(el, 7).textContent, /You said: useful/)
  assert.equal(hook(el, 'night-count').textContent, '1 of 20 reviewed. 1 useful, 0 not useful (100% useful).')
  assert.ok(document.activeElement === row(el, 7).querySelector('[data-rc="night-change"]'), 'focus stays with the idea')
  await click(row(el, 7).querySelector('[data-rc="night-change"]'))
  assert.ok(document.activeElement === pick(el, 7, 'useful'))
  assert.equal(pick(el, 7, 'useful').getAttribute('aria-pressed'), 'true')
  assert.equal(posts(ctx).length, 1, 'Change alone saves nothing')
  await click(pick(el, 7, 'not_useful'))
  assert.equal(hook(el, 'night-count').textContent, '1 of 20 reviewed. 0 useful, 1 not useful (0% useful).')
  await nav.openPlace(el, 'home')
  assert.match(el.textContent, /Ruby has 1 overnight idea for you to review\./)
  await nav.openPlace(el, 'helps'); await click(el.querySelector('[data-sub="routines"]'))
  assert.ok(!row(el, 7) && row(el, 6), 'answered ideas leave the list on the next visit')
})

test('it says plainly that nothing is sent, prepared or turned on', async () => {
  const el = await mount(ruby(prepOf()))
  const t = hook(el, 'night').textContent
  for (const s of ['She doesn\u2019t send these ideas or prepare anything.', 'Sending isn\u2019t available yet. It needs at least 20 reviewed ideas from a span of at least 14 nights, with 70% marked useful. Even then, it would stay off until you turn it on.', 'Work items are left out. Your answers stay on this computer.']) assert.ok(t.includes(s), s)
  const met = await mount(ruby(prepOf({ ideas: [], reviewed: 21, useful: 16, span: 20, met: true })))
  assert.equal(hook(met, 'night-met').textContent, 'Ruby\u2019s ideas have met the bar: 16 of 21 were useful (76%).')
  assert.match(hook(met, 'night').textContent, /Nothing changes by itself\. Ruby still sends none of these\./)
  assert.equal(hook(met, 'night').querySelectorAll('button').length, 0)
})

test('not shown when the pass is off, unreported, unreadable or from an older Ruby', async () => {
  for (const p of [null, { on: false }, { on: false, code: 'prep_config' }, prepOf({ ideas: [{ id: 'x', text: 'a', day: 'b' }] }), prepOf({ useful: 5 }), prepOf({ bar: null }), prepOf({ later: undefined })]) {
    const el = await mount(ruby(p), false)
    assert.doesNotMatch(el.textContent, /overnight idea/)
    await nav.openPlace(el, 'helps'); await click(el.querySelector('[data-sub="routines"]'))
    assert.ok(!hook(el, 'night')); assert.ok(hook(el, 'routines') || hook(el, 'routines-readonly'), 'Routines is as it was')
  }
})

test('every empty state says why it is empty', async () => {
  for (const [o, want] of [[{ found: 0 }, /^No ideas to review yet\. Ruby looked at 11 of the last 14 nights and found nothing she could back up with enough evidence\.$/],
    [{ looked: 9, quiet: 9, found: 0 }, /^No ideas to review yet\. Ruby looked at 9 of the last 14 nights, and nothing was coming up\.$/],
    [{ looked: 0, quiet: 0, found: 0 }, /hasn\u2019t finished a night run/], [{ found: 1 }, /^Nothing to review right now\. New/], [{ found: 1, later: 1 }, /closer to the event\.$/],
    [{ reviewed: 3, useful: 1, span: 3 }, /^You\u2019ve reviewed them all\./], [{ reviewed: 3, useful: 1, span: 3, missed: 1 }, /^Nothing to review right now\. New/]]) {
    const el = await mount(ruby(prepOf({ ideas: [], ...o })))
    assert.match(hook(el, 'night-intro').textContent, want)
  }
})

test('an answer Ruby did not confirm is said, nothing is shown as saved, and focus stays on what was pressed', async () => {
  const reply = { ok: true, saved: true, id: 7, answer: 'not_useful', reviewed: 1, useful: 0, span: 1, met: false, bar: { reviews: 20, share: 70, days: 14 } }
  for (const fail of [() => { throw new Error('timeout') }, () => ({ ...reply, id: 6 }), () => ({ ...reply, answer: 'useful' }), () => ({ ...reply, useful: 9 }), () => ({ ...reply, saved: false })]) {
    const ctx = ruby(prepOf())
    const el = await mount(ctx)
    ctx.box.hook = (p, b, run) => (p === '/prep/review' ? fail() : run())
    await click(pick(el, 7, 'not_useful'))
    const f = hook(el, 'night-failed')
    assert.equal(f.textContent, 'Ruby didn\u2019t confirm your answer. Try again.'); assert.equal(f.getAttribute('role'), 'alert')
    assert.ok(row(el, 7).contains(f)); assert.doesNotMatch(row(el, 7).textContent, /You said/)
    assert.ok(document.activeElement === f, 'focus goes to the message, never to an answer that was not chosen')
    ctx.box.hook = null
    await click(pick(el, 7, 'not_useful')); assert.match(row(el, 7).textContent, /You said: not useful/); assert.ok(!hook(el, 'night-failed'))
  }
})

test('an answer that was kept although the reply was lost can be pressed again and counts once', async () => {
  const ctx = ruby(prepOf())
  const el = await mount(ctx)
  ctx.box.hook = (p, b, run) => { const r = run(); if (p === '/prep/review') throw new Error('timeout'); return r }
  await click(pick(el, 7, 'useful'))
  assert.ok(row(el, 7) && hook(el, 'night-failed'), 'the row and its message stay although Ruby no longer lists it')
  ctx.box.hook = null
  await click(pick(el, 7, 'useful'))
  assert.match(row(el, 7).textContent, /You said: useful/)
  assert.equal(hook(el, 'night-count').textContent, '1 of 20 reviewed. 1 useful, 0 not useful (100% useful).')
})

test('what went wrong stays readable when the idea or the whole pass is gone', async () => {
  for (const [code, want] of [['not_found', /^Ruby can no longer show this idea, so your answer was not saved\.$/], ['prep_off', /overnight pass was turned off, so your answer was not saved\.$/]]) {
    const ctx = ruby(prepOf())
    const el = await mount(ctx)
    ctx.box.hook = (p, b, run) => {
      if (p !== '/prep/review') return run()
      if (code === 'prep_off') ctx.box.prep = { on: false }; else ctx.box.prep.ideas = ctx.box.prep.ideas.filter((i) => i.id !== 7)
      throw restError(code === 'prep_off' ? 409 : 404, { ok: false, code })
    }
    await click(pick(el, 7, 'useful'))
    assert.match(hook(el, 'night-failed').textContent, want)
    assert.equal(row(el, 7).querySelectorAll('button').length, 0)
    assert.ok(document.activeElement === hook(el, 'night-failed'), 'focus is not lost with the buttons')
  }
})

test('a read that started before a save cannot undo it on the page', async () => {
  const ctx = ruby(prepOf())
  const el = await mount(ctx)
  const old = clone(ctx.box.prep)
  let release; const gate = new Promise((r) => { release = r })
  ctx.box.hook = async (p, b, run) => { if (p === '/prep/state') { await gate; return { ok: true, prep: old } } return run() }
  const now = Date.now; Date.now = () => now() + 400000
  try { await act(async () => { ctx.poll(); await new Promise((r) => setTimeout(r, 0)) }) } finally { Date.now = now }
  assert.equal(reads(ctx), 2)
  await click(pick(el, 7, 'useful'))
  release(); await settle(); await settle()
  assert.match(row(el, 7).textContent, /You said: useful/)
  assert.match(hook(el, 'night-count').textContent, /^1 of 20/)
})

test('the ideas are read on their own and not at every poll; a failure leaves the rest of the page alone', async () => {
  const ctx = ruby(prepOf())
  const el = await mount(ctx)
  assert.equal(reads(ctx), 1)
  await act(async () => { await ctx.poll() }); await settle()
  assert.equal(reads(ctx), 1, 'not at a poll 15 seconds later')
  ctx.box.hook = (p, b, run) => { if (p === '/prep/state') throw restError(503, { ok: false, code: 'store_busy' }); return run() }
  const now = Date.now; Date.now = () => now() + 400000
  try { await act(async () => { await ctx.poll() }) } finally { Date.now = now }
  await settle()
  assert.ok(hook(el, 'night-stale') && pick(el, 6, 'useful').disabled)
  assert.ok(hook(el, 'routines') || hook(el, 'routines-readonly'))
  await nav.openPlace(el, 'home'); assert.doesNotMatch(el.textContent, /overnight idea/)
  ctx.box.hook = null
  await act(async () => { await ctx.poll() }); await settle()
  assert.match(el.textContent, /Ruby has 2 overnight ideas/, 'after a failure the next poll asks again')
})

test('a double press saves once, and leaving during a save keeps the count right', async () => {
  const ctx = ruby(prepOf())
  const el = await mount(ctx)
  let release; const gate = new Promise((r) => { release = r })
  ctx.box.hook = async (p, b, run) => { if (p === '/prep/review') await gate; return run() }
  await act(async () => { const c = () => new window.MouseEvent('click', { bubbles: true }); pick(el, 7, 'useful').dispatchEvent(c()); pick(el, 6, 'useful').dispatchEvent(c()) })
  assert.ok(pick(el, 6, 'useful').disabled)
  await nav.openPlace(el, 'home'); release(); await settle(); await settle()
  assert.equal(posts(ctx).length, 1)
  assert.match(el.textContent, /Ruby has 1 overnight idea for you/)
})

test('coming back during a save finds the card locked; an idea Ruby lists again can be answered again', async () => {
  const ctx = ruby(prepOf())
  const el = await mount(ctx)
  let release; const gate = new Promise((r) => { release = r })
  ctx.box.hook = async (p, b, run) => { if (p === '/prep/review') await gate; return run() }
  await click(pick(el, 7, 'useful'))
  await nav.openPlace(el, 'home'); await nav.openPlace(el, 'helps'); await click(el.querySelector('[data-sub="routines"]'))
  assert.ok(pick(el, 7, 'not_useful').disabled && pick(el, 6, 'useful').disabled)
  release(); await settle(); await settle()
  assert.ok(!row(el, 7) && !pick(el, 6, 'useful').disabled); assert.equal(posts(ctx).length, 1)
  const keep = clone(ctx.box.prep)
  ctx.box.hook = (p, b, run) => { if (p !== '/prep/review') return run(); ctx.box.prep.ideas = []; throw restError(404, { ok: false, code: 'not_found' }) }
  await click(pick(el, 6, 'useful')); assert.match(hook(el, 'night-failed').textContent, /no longer show/)
  ctx.box.prep = keep; ctx.box.hook = null
  const now = Date.now; Date.now = () => now() + 400000
  try { await act(async () => { await ctx.poll() }) } finally { Date.now = now }
  await settle()
  assert.ok(!hook(el, 'night-failed')); await click(pick(el, 6, 'useful')); assert.match(row(el, 6).textContent, /You said: useful/)
})

test('a save that never answers is given up; one that ends after a profile switch is read again', async () => {
  const ctx = ruby(prepOf())
  const timers = []; const real = ctx.setTimeout
  ctx.setTimeout = (f, ms) => { if (ms === 45000) { timers.push(f); return () => {} } return real(f, ms) }
  const el = await mount(ctx)
  ctx.box.hook = (p, b, run) => (p === '/prep/review' ? new Promise(() => {}) : run())
  await click(pick(el, 7, 'useful'))
  await act(async () => { timers[0]() }); await settle()
  assert.match(hook(el, 'night-failed').textContent, /didn\u2019t confirm/); assert.ok(!pick(el, 7, 'useful').disabled)
  let release; const gate = new Promise((r) => { release = r })
  ctx.box.hook = async (p, b, run) => { if (p === '/prep/review') await gate; return run() }
  await click(pick(el, 7, 'useful'))
  await act(async () => { sdk.host.state.profile.set('default') }); await settle()
  await act(async () => { sdk.host.state.profile.set('ruby') }); await settle()
  release(); await settle(); await settle()
  assert.match(el.textContent, /Ruby has 1 overnight idea for you/)
})

test('names, roles and state for a screen reader', async () => {
  const el = await mount(ruby(prepOf()))
  const r = row(el, 7), b = pick(el, 7, 'useful')
  assert.equal(r.getAttribute('role'), 'group')
  assert.equal(document.getElementById(r.getAttribute('aria-labelledby')).textContent, SAY[0])
  assert.equal(document.getElementById(b.getAttribute('aria-describedby')).textContent, SAY[0])
  assert.equal(b.getAttribute('aria-pressed'), null)
  assert.equal(hook(el, 'night-count').getAttribute('role'), 'status')
  await click(b); assert.equal(row(el, 7).querySelector('[role=status]').textContent, 'You said: useful')
  await click(row(el, 7).querySelector('[data-rc="night-change"]'))
  assert.deepEqual(['useful', 'not_useful'].map((a) => pick(el, 7, a).getAttribute('aria-pressed')), ['true', 'false'])
  const back = await mount(ruby(prepOf({ ideas: prepOf().ideas.map((i) => ({ ...i, id: 20 - i.id })) })))
  assert.deepEqual([...back.querySelectorAll('.rc-night-said')].map((x) => x.textContent), SAY, 'the newest night first, whatever the ids')
  const gap = await mount(ruby(prepOf({ ideas: [], reviewed: 20, useful: 18, span: 9 })))
  assert.match(hook(gap, 'night-gap').textContent, /9 of 14 nights/)
})

test('the count and what is missing are never rounded in Ruby\u2019s favour', () => {
  const p = (o) => prepOf({ ideas: [], ...o })
  assert.equal(mod.nightCount(p({ reviewed: 23, useful: 16, span: 20 })), '23 reviewed. 16 useful, 7 not useful (69% useful).')
  assert.equal(mod.nightGap(p({ reviewed: 23, useful: 16, span: 20 })), 'Fewer than 70% are marked useful so far.')
  assert.equal(mod.nightGap(p({ reviewed: 20, useful: 18, span: 9 })), 'The ideas you reviewed span 9 of 14 nights so far.')
  assert.equal(mod.nightGap(p({ reviewed: 19, useful: 1 })), null)
  assert.equal(mod.nightDay('2026-12-23'), 'Wednesday, December 23')
})

// ---- the on/off choice for sending one a day (contract v5-prep-offers)
const MET = { reviewed: 21, useful: 16, span: 20, met: true }
const withOffers = (prep, on = false, more = {}) => { const ctx = ruby(prep); ctx.box.offers = { on, practice: false, held: null, ...more }; return ctx }
const sw = (el) => hook(el, 'switch-night-offers')
const hint = (el) => document.getElementById(sw(el).getAttribute('aria-describedby')).textContent

test('below the bar the switch is off, cannot be pressed and says why', async () => {
  const ctx = withOffers(prepOf())
  const el = await mount(ctx)
  assert.equal(sw(el).getAttribute('aria-checked'), 'false'); assert.ok(sw(el).disabled)
  assert.equal(sw(el).getAttribute('aria-label'), 'Send me one idea a day')
  assert.equal(hint(el), 'Not available yet. It needs at least 20 reviewed ideas from a span of at least 14 nights, with 70% marked useful. Even then, it stays off until you turn it on.')
  await click(sw(el)); assert.deepEqual(posts(ctx), [])
  assert.match(hook(el, 'night-intro').textContent, /She doesn\u2019t send these ideas or prepare anything\./)
})

test('over the bar it is still off; one press turns it on, one press turns it off', async () => {
  const ctx = withOffers(prepOf(MET))
  const el = await mount(ctx)
  assert.equal(sw(el).getAttribute('aria-checked'), 'false'); assert.ok(!sw(el).disabled); assert.match(hint(el), /^Off\. If you turn it on, Ruby sends at most one a day.*She leaves out ideas that touch a \u201cNever tell me about\u201d topic\.$/)
  assert.deepEqual(posts(ctx), [], 'reaching the bar turns nothing on')
  await click(sw(el))
  assert.deepEqual(posts(ctx), [{ path: '/prep/offers', method: 'POST', body: { target_profile: 'ruby', on: true } }])
  assert.equal(sw(el).getAttribute('aria-checked'), 'true'); assert.match(hint(el), /^Ruby sends at most one a day.*She leaves out ideas that touch a \u201cNever tell me about\u201d topic, and still doesn\u2019t prepare anything\.$/)
  assert.match(hook(el, 'night-intro').textContent, /at most one of these ideas a day and prepares nothing\./)
  assert.ok(document.activeElement === sw(el), 'focus stays on the switch')
  await click(sw(el)); assert.equal(sw(el).getAttribute('aria-checked'), 'false'); assert.equal(posts(ctx)[1].body.on, false)
})

test('when an answer takes the reviews below the bar it says it is paused and can only be turned off', async () => {
  const ctx = withOffers(prepOf({ ...MET, reviewed: 20, useful: 14 }), true)
  const el = await mount(ctx)
  ctx.box.hook = (p, b, run) => { if (p === '/prep/review') ctx.box.prep.met = false; return run() }
  await click(pick(el, 7, 'not_useful'))
  assert.equal(sw(el).getAttribute('aria-checked'), 'true'); assert.match(hint(el), /^Paused: your reviews no longer meet the bar, so Ruby sends none\./)
  assert.match(hook(el, 'night-intro').textContent, /She doesn\u2019t send these ideas/)
  assert.ok(!sw(el).disabled); await click(sw(el))
  assert.equal(sw(el).getAttribute('aria-checked'), 'false'); assert.ok(sw(el).disabled)
})

test('a change Ruby refused or did not confirm is said, and the switch shows what she last reported', async () => {
  for (const [fail, want] of [[() => { throw restError(409, { ok: false, code: 'prep_bar' }) }, /^Ruby didn\u2019t turn this on, because your reviews/], [() => { throw new Error('timeout') }, /didn\u2019t confirm the change/],
    [() => ({ ok: true, saved: true, on: false, ...MET, bar: prepOf().bar }), /didn\u2019t confirm the change/]]) {
    const ctx = withOffers(prepOf(MET))
    const el = await mount(ctx)
    ctx.box.hook = (p, b, run) => (p === '/prep/offers' ? fail() : run())
    await click(sw(el))
    assert.match(hook(el, 'night-offers-failed').textContent, want); assert.equal(hook(el, 'night-offers-failed').getAttribute('role'), 'alert')
    assert.equal(sw(el).getAttribute('aria-checked'), 'false')
    ctx.box.hook = null; await click(sw(el))
    assert.ok(!hook(el, 'night-offers-failed')); assert.equal(sw(el).getAttribute('aria-checked'), 'true')
  }
})

test('two presses in one frame change it once; a stale page locks it', async () => {
  const ctx = withOffers(prepOf(MET))
  const el = await mount(ctx)
  await act(async () => { const c = () => new window.MouseEvent('click', { bubbles: true }); sw(el).dispatchEvent(c()); sw(el).dispatchEvent(c()) }); await settle()
  assert.equal(posts(ctx).length, 1)
  ctx.box.hook = (p, b, run) => { if (p === '/prep/state') throw restError(503, { ok: false, code: 'store_busy' }); return run() }
  const now = Date.now; Date.now = () => now() + 400000
  try { await act(async () => { await ctx.poll() }) } finally { Date.now = now }
  await settle(); assert.ok(hook(el, 'night-stale') && sw(el).disabled)
})

test('one plain line says why none arrives, only while the switch is on and the bar is met', async () => {
  for (const [held, want] of [['work', /also looked at work items that night, so its ideas go by iMessage only, and your messages don\u2019t go by iMessage\.$/], ['source', /couldn\u2019t read one of your connected sources\. She tries again at her next check\.$/]]) {
    const ctx = withOffers(prepOf(MET), true, { held })
    const el = await mount(ctx)
    assert.match(hook(el, 'night-held').textContent, want)
    await click(sw(el)); assert.ok(!hook(el, 'night-held'), 'gone with the choice')
    assert.ok(!hook(await mount(withOffers(prepOf(MET), false, { held })), 'night-held'))
    assert.ok(!hook(await mount(withOffers(prepOf(), true, { held })), 'night-held'))
  }
  for (const held of [null, undefined, 'topic', 'toString', 7]) assert.ok(!hook(await mount(withOffers(prepOf(MET), true, { held })), 'night-held'))
})

test('in practice mode the page never says that an idea is sent', async () => {
  const ctx = withOffers(prepOf(MET), false, { practice: true })
  const el = await mount(ctx)
  assert.match(hint(el), /^Off\. If you turn it on, Ruby writes down at most one a day and sends none while practice mode is on\./)
  await click(sw(el))
  assert.match(hint(el), /^Ruby writes down at most one a day and sends none while practice mode is on\./, 'still known after the press')
  assert.match(hook(el, 'night-intro').textContent, /In practice mode, she writes down at most one of these ideas a day\. She sends none and prepares nothing\./)
  assert.doesNotMatch(hook(el, 'night-intro').textContent, /sends you/)
})

test('an older Ruby reports no choice: no switch, and the page says sending is not there', async () => {
  for (const odd of [undefined, null, {}, { on: 'yes' }]) {
    const ctx = ruby(prepOf(MET)); ctx.box.offers = odd
    const el = await mount(ctx)
    assert.ok(!sw(el)); assert.match(hook(el, 'night').textContent, /Ruby still sends none of these\. Sending needs a newer version of Ruby\./)
  }
})
