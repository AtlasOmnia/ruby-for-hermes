// "About your goals" (Ruby's "goal help") inside the Overnight ideas card, and its line on Home. A fact row is Ruby's
// plain sentence with Useful / Not useful. An offer row is Ruby's code-written offer with one box per thing only the
// user can supply, "Yes, write the brief" and "No thanks"; the yes is preview -> accept with Ruby's nonce and digest,
// then the brief is shown with "Copy brief" and one line saying to paste it into the main assistant. A result file is
// drawn as a table under its offer. Everything from Ruby or a result file is drawn as text, never as HTML. With both
// parts off, or an older Ruby, nothing is drawn and the page is as before. Every test pins the requests the page sends.
// jsdom with the host Desktop's own React, plugin.js unmodified. Invented goals, loan lists and results only; no network.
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
const settle = async () => { for (let i = 0; i < 4; i++) await act(async () => { await new Promise((r) => setTimeout(r, 0)) }) }

const NONCE = 'n'.repeat(32)
const DIGEST = 'd'.repeat(64)
const OFFER = 'of0123456789ab'
const NEED = 'the name of the county'
const BRIEF = 'A brief from Ruby\n\nGoal: Find three more cellos for the youth orchestra\nTask: Go through the loan list <b>slowly</b>.\nFrom the owner: the name of the county: Harrow Vale\n\n1. Read only. Change nothing anywhere.\n7. Then stop.\n'
const FACT = { id: 3, title: 'Save 450 for the school kiln', day: '2026-12-12', text: 'From your own numbers: weeks of saving = 15 (450 / 30).' }
const HTML_FACT = { id: 4, title: 'Tidy <i>the</i> shed', day: '2026-12-11', text: 'The <b>12</b> boxes & 3 shelves leave 9. <img src=x onerror="window.pwned=1">' }
const offerOf = (o = {}) => ({ id: OFFER, goal: 'Find three more cellos for the youth orchestra', state: 'offered', needs: [NEED], returns: 'table', columns: ['Instrument', 'Holder', 'Contact'], expires_at: '2026-12-26T14:00:00+00:00', result_file: false,
  text: 'I could ask your main assistant to go through the county music service\u2019s loan list and list the cellos that are free to borrow. You would get back a table with Instrument, Holder and Contact. Nothing starts unless you say yes.', ...o })
const notesOf = (o = {}) => ({ ok: true, on: { fact: true, offers: true }, facts: [], offers: [], ...o })
const TABLE = { ok: true, kind: 'goal_offer', id: OFFER, state: 'result_in', goal: 'g', text_only: true, count: 2, columns: ['Instrument', 'Holder', 'Contact'],
  rows: [['Cello & bow', '<img src=x onerror="window.pwned=1">', '555-0100'], ['Viola', '<b>Ada</b>', '=SUM(A1)']] }
const prepOf = () => ({ on: true, nights: 14, looked: 11, quiet: 2, found: 1, later: 0, missed: 0, reviewed: 0, useful: 0, span: 0, met: false, bar: { reviews: 20, share: 70, days: 14 },
  ideas: [{ id: 7, text: '\u201cDentist\u201d is tomorrow at 9:00 AM. A short checklist might help. I haven\u2019t prepared anything.', day: '2026-12-23' }] })

// A Ruby whose /goal-notes answers box.notes (undefined: the route does not exist; an Error: thrown). box.on[path] overrides one answer.
function ruby({ notes, prep = prepOf() } = {}) {
  const box = { notes, prep, calls: [], on: {}, copied: [], clipboard: true }
  const ctx = { source: 'plugin:ruby-controls', box, register: () => () => {}, registerMany: () => () => {}, onDispose: () => {}, storage: { get: (k, d) => (k === 'start.hidden' ? true : d), set: () => {}, remove: () => {} },
    os: { writeClipboard: async (text) => { box.copied.push(text); return box.clipboard } },
    setInterval: (f) => { ctx.poll = f; return () => {} }, setTimeout: (f, ms) => { const x = setTimeout(f, ms); x.unref(); return () => clearTimeout(x) },
    rest: async (path, opts = {}) => {
      const body = opts.body === undefined ? undefined : clone(opts.body)
      box.calls.push({ path, method: opts.method || 'GET', body })
      const over = box.on[path.split('?')[0]]
      if (over !== undefined) { const r = typeof over === 'function' ? over(body, path) : over; if (r instanceof Error) throw r; return clone(r) }
      if (path === '/state') return state4
      if (path === '/v5/state') return v5state(fx('v5/status'))
      if (path === '/prep/state') { if (!box.prep) throw restError(501, { ok: false, code: 'needs_prep' }); return { ok: true, prep: clone(box.prep) } }
      if (path === '/goal-notes') { if (box.notes === undefined) throw new Error('404: {"detail":"Not Found"}'); if (box.notes instanceof Error) throw box.notes; return clone(box.notes) }
      if (path === '/goal-notes/review') { box.notes.facts = box.notes.facts.filter((f) => f.id !== body.id); return { ok: true, kind: 'goal_notes', saved: true, id: body.id, useful: body.useful } }
      if (path === '/goal-offers/preview') return { ok: true, kind: 'goal_offer', intent: NONCE, expires_in_s: 120, digest: DIGEST, normalized: { id: body.id, needs: body.needs }, effects: ['Ruby writes the brief.', 'Nothing is started.'], target_profile: 'ruby' }
      if (path === '/goal-offers/accept') { box.notes.offers = box.notes.offers.map((o) => (o.id === body.id ? { ...o, state: 'brief_ready' } : o)); return { ok: true, kind: 'goal_offer', saved: true, id: body.id, state: 'brief_ready', brief: BRIEF } }
      if (path === '/goal-offers/decline') { box.notes.offers = box.notes.offers.filter((o) => o.id !== body.id); return { ok: true, kind: 'goal_offer', saved: true, id: body.id, state: 'declined' } }
      if (path === `/goal-offers/brief?id=${OFFER}`) return { ok: true, kind: 'goal_offer', id: OFFER, brief: BRIEF }
      if (path === `/goal-offers/result?id=${OFFER}`) return TABLE
      throw new Error('404: {"detail":"Not Found"}')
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
async function type(n, v) {
  assert.ok(n, 'the box is there')
  Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set.call(n, String(v))
  await act(async () => { n.dispatchEvent(new window.Event('input', { bubbles: true })) })
}
const fact = (el, id) => el.querySelector(`[data-goal-fact="${id}"]`)
const offer = (el, id = OFFER) => el.querySelector(`[data-goal-offer="${id}"]`)
const posts = (ctx) => ctx.box.calls.filter((c) => c.method === 'POST')
const asked = (ctx, start) => ctx.box.calls.filter((c) => c.path.startsWith(start)).map((c) => c.path)
const HOME = /about your goals for you to look at\./
test.beforeEach(() => { sdk.host.state.profile.set('ruby'); delete window.pwned })
test.afterEach(async () => { for (const r of roots.splice(0)) await act(async () => r.unmount()) })

test('nothing is drawn while both parts are off, when Ruby lists nothing, or from an older Ruby: the card and Home are as before', async () => {
  const off = { ok: true, on: { fact: false, offers: false }, facts: [], offers: [] }
  const liar = { ok: true, on: { fact: false, offers: false }, facts: [FACT], offers: [offerOf()] }   // lists them although she says off: not drawn
  for (const notes of [undefined, off, liar, notesOf(), restError(501, { ok: false, code: 'needs_goal_notes' }), restError(409, { ok: false, code: 'contract_mismatch' }), { ok: true }, { ok: false, code: 'x' }, null]) {
    const ctx = ruby({ notes })
    const el = await mount(ctx, false)
    assert.doesNotMatch(el.textContent, HOME)
    assert.match(el.textContent, /Ruby has 1 overnight idea for you to review\./)
    await nav.openPlace(el, 'helps'); await click(el.querySelector('[data-sub="routines"]'))
    assert.ok(hook(el, 'night') && !hook(el, 'goal-notes'), 'the Overnight ideas card is there, without the list')
    assert.doesNotMatch(hook(el, 'night').textContent, /About your goals/)
    assert.deepEqual(posts(ctx), [])
    assert.deepEqual(asked(ctx, '/goal-offers'), [])
    const bare = await mount(ruby({ notes, prep: null }))
    assert.ok(!hook(bare, 'night'), 'no card at all without the overnight pass')
  }
})

test('a fact row is Ruby\u2019s plain sentence; one press saves Useful or Not useful; Home counts what waits', async () => {
  const ctx = ruby({ notes: notesOf({ facts: [FACT, HTML_FACT] }) })
  const el = await mount(ctx, false)
  assert.match(el.textContent, /Ruby has 2 things about your goals for you to look at\./)
  await click([...el.querySelectorAll('button')].find((b) => b.textContent === 'Look'))
  assert.equal(nav.currentPlace(el), 'helps')
  const list = hook(el, 'goal-notes')
  assert.ok(hook(el, 'night').contains(list), 'the list is inside the Overnight ideas card')
  assert.equal(list.querySelector('h3').textContent, 'About your goals')
  assert.equal(fact(el, 3).querySelector('.rc-goal-said').textContent, FACT.text)
  assert.match(fact(el, 3).textContent, /About your goal \u201cSave 450 for the school kiln\u201d/)
  assert.deepEqual([...fact(el, 3).querySelectorAll('button')].map((b) => b.textContent), ['Useful', 'Not useful'])
  assert.deepEqual(posts(ctx), [])
  await click(fact(el, 3).querySelector('[data-answer="useful"]'))
  assert.deepEqual(posts(ctx), [{ path: '/goal-notes/review', method: 'POST', body: { target_profile: 'ruby', id: 3, useful: true } }])
  assert.match(fact(el, 3).textContent, /You said: useful/)
  assert.equal(fact(el, 3).querySelectorAll('button').length, 0)
  await click(fact(el, 4).querySelector('[data-answer="not_useful"]'))
  assert.deepEqual(posts(ctx)[1].body, { target_profile: 'ruby', id: 4, useful: false })
  assert.match(fact(el, 4).textContent, /You said: not useful/)
  assert.ok(hook(el, 'goal-notes'), 'the answered rows stay for this visit although Ruby now lists none')
  await nav.openPlace(el, 'home')
  assert.doesNotMatch(el.textContent, HOME)
  await nav.openPlace(el, 'helps'); await click(el.querySelector('[data-sub="routines"]'))
  assert.ok(!hook(el, 'goal-notes'), 'answered facts are gone on the next visit')
})

test('a fact or a goal name that looks like HTML is drawn as text', async () => {
  const el = await mount(ruby({ notes: notesOf({ facts: [HTML_FACT] }) }))
  const row = fact(el, 4)
  assert.equal(row.querySelector('.rc-goal-said').textContent, HTML_FACT.text)
  assert.equal(row.querySelectorAll('b, i, img, script').length, 0)
  assert.match(row.textContent, /Tidy <i>the<\/i> shed/)
  assert.equal(window.pwned, undefined)
})

test('a refused or unconfirmed answer says so and the buttons stay', async () => {
  const ctx = ruby({ notes: notesOf({ facts: [FACT] }) })
  ctx.box.on['/goal-notes/review'] = restError(409, { ok: false, code: 'goal_help_off' })
  const el = await mount(ctx)
  await click(fact(el, 3).querySelector('[data-answer="useful"]'))
  assert.equal(hook(el, 'goal-failed').textContent, 'This was switched off in Ruby, so nothing was saved.')
  assert.equal(fact(el, 3).querySelectorAll('button').length, 2)
  ctx.box.on['/goal-notes/review'] = { ok: true, kind: 'goal_notes', saved: true, id: 99, useful: true }   // an answer about another fact
  await click(fact(el, 3).querySelector('[data-answer="useful"]'))
  assert.match(hook(el, 'goal-failed').textContent, /didn\u2019t confirm/)
  assert.doesNotMatch(fact(el, 3).textContent, /You said/)
})

test('an offer row: one box per need, the yes waits for them, then preview and accept with Ruby\u2019s nonce and digest, and the brief with Copy brief', async () => {
  const ctx = ruby({ notes: notesOf({ offers: [offerOf()] }) })
  const el = await mount(ctx, false)
  assert.match(el.textContent, /Ruby has one thing about your goals for you to look at\./)
  await nav.openPlace(el, 'helps'); await click(el.querySelector('[data-sub="routines"]'))
  const row = offer(el)
  assert.equal(row.querySelector('.rc-goal-said').textContent, offerOf().text)
  assert.match(row.textContent, /For your goal \u201cFind three more cellos for the youth orchestra\u201d/)
  assert.deepEqual([...row.querySelectorAll('label')].map((l) => l.querySelector('span').textContent), [NEED])
  assert.deepEqual([...row.querySelectorAll('button')].map((b) => b.textContent), ['Yes, write the brief', 'No thanks'])
  // before the yes: no brief, no way to ask for one, and none was read
  assert.ok(!hook(row, 'goal-brief') && !hook(row, 'goal-brief-show') && !row.querySelector('textarea'))
  assert.deepEqual(asked(ctx, '/goal-offers'), [])
  assert.equal(hook(row, 'goal-offer-yes').disabled, true, 'the yes waits for what the offer needs')
  await type(row.querySelector('input[data-need="0"]'), '   ')
  assert.equal(hook(offer(el), 'goal-offer-yes').disabled, true)
  await type(offer(el).querySelector('input[data-need="0"]'), ' Harrow Vale ')
  assert.equal(hook(offer(el), 'goal-offer-yes').disabled, false)
  assert.deepEqual(posts(ctx), [], 'typing sends nothing')
  await click(hook(offer(el), 'goal-offer-yes'))
  assert.deepEqual(posts(ctx), [
    { path: '/goal-offers/preview', method: 'POST', body: { target_profile: 'ruby', id: OFFER, needs: { [NEED]: 'Harrow Vale' } } },
    { path: '/goal-offers/accept', method: 'POST', body: { target_profile: 'ruby', id: OFFER, needs: { [NEED]: 'Harrow Vale' }, digest: DIGEST, intent: NONCE } }])
  const done = offer(el)
  assert.equal(hook(done, 'goal-brief').querySelector('textarea').value, BRIEF)
  assert.equal(hook(done, 'goal-brief').querySelector('textarea').readOnly, true)
  assert.equal(done.querySelectorAll('b').length, 0, 'the brief is text')
  assert.match(hook(done, 'goal-brief').textContent, /Paste this brief into your main assistant\. Ruby starts nothing herself/)
  // everything the brief holds is named, not only the title: the model-written task and the result path are in it too
  assert.match(hook(done, 'goal-brief').textContent, /The brief holds your goal\u2019s title, the task, the column names and the box labels in Ruby\u2019s words \(which can repeat details you wrote under that goal\), what you typed and a folder path that usually includes your computer user name\./)
  assert.match(hook(done, 'goal-brief').textContent, /sends all of that there, so read it before you paste it\./)
  assert.ok(!hook(done, 'goal-offer-yes') && !hook(done, 'goal-offer-no') && !done.querySelector('input'))
  assert.deepEqual(ctx.box.copied, [])
  await click(hook(done, 'goal-brief-copy'))
  assert.deepEqual(ctx.box.copied, [BRIEF])
  assert.match(hook(offer(el), 'goal-brief').textContent, /Copied\./)
  ctx.box.clipboard = false
  await click(hook(offer(el), 'goal-brief-copy'))
  assert.match(hook(offer(el), 'goal-brief').textContent, /Select the text in the box and copy it yourself\./)
  assert.deepEqual(asked(ctx, '/goal-offers/brief'), [], 'the brief came with the yes')
  await nav.openPlace(el, 'home')
  assert.doesNotMatch(el.textContent, HOME, 'a brief that waits for its result is not counted')
})

test('an offer that needs nothing can be accepted at once, with empty answers', async () => {
  const ctx = ruby({ notes: notesOf({ offers: [offerOf({ needs: [] })] }) })
  const el = await mount(ctx)
  assert.equal(offer(el).querySelectorAll('input').length, 0)
  await click(hook(offer(el), 'goal-offer-yes'))
  assert.deepEqual(posts(ctx).map((c) => [c.path, c.body.needs]), [['/goal-offers/preview', {}], ['/goal-offers/accept', {}]])
  assert.ok(hook(offer(el), 'goal-brief'))
})

test('a refused preview shows why, sends no accept and shows no brief; an unconfirmed accept shows no brief either', async () => {
  const ctx = ruby({ notes: notesOf({ offers: [offerOf()] }) })
  ctx.box.on['/goal-offers/preview'] = restError(409, { ok: false, code: 'needs_refused' })
  const el = await mount(ctx)
  await type(offer(el).querySelector('input[data-need="0"]'), 'password: hunter2hunter2')
  await click(hook(offer(el), 'goal-offer-yes'))
  assert.deepEqual(posts(ctx).map((c) => c.path), ['/goal-offers/preview'])
  assert.match(hook(offer(el), 'goal-failed').textContent, /can\u2019t put that in a brief/)
  assert.ok(!hook(offer(el), 'goal-brief') && hook(offer(el), 'goal-offer-yes'))
  for (const preview of [{ ok: true, kind: 'goal_offer', digest: DIGEST }, { ok: true, kind: 'goal_offer', intent: NONCE }, { ok: false, code: 'x' }]) {   // no nonce, no digest, not ok
    ctx.box.calls.length = 0; ctx.box.on['/goal-offers/preview'] = preview
    await click(hook(offer(el), 'goal-offer-yes'))
    assert.deepEqual(posts(ctx).map((c) => c.path), ['/goal-offers/preview'], 'an unusable preview is never committed')
  }
  delete ctx.box.on['/goal-offers/preview']
  for (const accept of [restError(409, { ok: false, code: 'intent_invalid' }), { ok: true, saved: true, id: OFFER, state: 'brief_ready' }, { ok: true, saved: true, id: 'of00000000000f', brief: BRIEF }]) {
    ctx.box.calls.length = 0; ctx.box.on['/goal-offers/accept'] = accept
    await click(hook(offer(el), 'goal-offer-yes'))
    assert.deepEqual(posts(ctx).map((c) => c.path), ['/goal-offers/preview', '/goal-offers/accept'])
    assert.ok(hook(offer(el), 'goal-failed') && !hook(offer(el), 'goal-brief') && !offer(el).querySelector('textarea'))
  }
})

test('No thanks sends one decline and starts nothing', async () => {
  const ctx = ruby({ notes: notesOf({ offers: [offerOf()] }) })
  const el = await mount(ctx)
  await click(hook(offer(el), 'goal-offer-no'))
  assert.deepEqual(posts(ctx), [{ path: '/goal-offers/decline', method: 'POST', body: { target_profile: 'ruby', id: OFFER } }])
  assert.match(offer(el).textContent, /You said: no thanks\. Nothing was started\./)
  assert.equal(offer(el).querySelectorAll('button, input, textarea').length, 0)
  assert.deepEqual(asked(ctx, '/goal-offers/brief'), [])
})

test('an offer already said yes to: the brief is read only on request; a result file that is in is drawn as a table of text under the offer', async () => {
  const ctx = ruby({ notes: notesOf({ offers: [offerOf({ state: 'brief_ready', result_file: true })] }) })
  const el = await mount(ctx, false)
  assert.match(el.textContent, /Ruby has one thing about your goals for you to look at\./, 'a result that came in counts on Home')
  await nav.openPlace(el, 'helps'); await click(el.querySelector('[data-sub="routines"]'))
  const row = offer(el)
  assert.ok(!hook(row, 'goal-offer-yes') && !hook(row, 'goal-offer-no') && !row.querySelector('input'))
  assert.deepEqual(asked(ctx, '/goal-offers/brief'), [])
  assert.deepEqual(asked(ctx, '/goal-offers/result'), [`/goal-offers/result?id=${OFFER}`])
  const table = hook(row, 'goal-result').querySelector('table')
  assert.deepEqual([...table.querySelectorAll('th')].map((n) => n.textContent), TABLE.columns)
  assert.deepEqual([...table.querySelectorAll('tbody tr')].map((tr) => [...tr.querySelectorAll('td')].map((n) => n.textContent)), TABLE.rows)
  assert.equal(table.querySelectorAll('img, b, script, a').length, 0, 'a cell that looks like HTML is text')
  assert.equal(window.pwned, undefined)
  assert.match(hook(row, 'goal-result').textContent, /2 rows, shown as plain text/)
  await click(hook(row, 'goal-brief-show'))
  assert.deepEqual(asked(ctx, '/goal-offers/brief'), [`/goal-offers/brief?id=${OFFER}`])
  assert.equal(hook(offer(el), 'goal-brief').querySelector('textarea').value, BRIEF)
  assert.deepEqual(posts(ctx), [])
})

test('a result is asked for only when a file is in, and one that is refused or beyond the caps is not drawn', async () => {
  const waiting = ruby({ notes: notesOf({ offers: [offerOf({ state: 'brief_ready', result_file: false })] }) })
  const el = await mount(waiting)
  assert.deepEqual(asked(waiting, '/goal-offers/result'), [])
  assert.ok(hook(offer(el), 'goal-brief-show') && !hook(offer(el), 'goal-result'))
  const open = ruby({ notes: notesOf({ offers: [offerOf()] }) })
  await mount(open)
  assert.deepEqual(asked(open, '/goal-offers'), [], 'nothing is read for an offer that waits for a yes')
  const wide = { ...TABLE, columns: [...'abcdefghi'], rows: [[...'123456789']] }
  const long = { ...TABLE, columns: ['a'], rows: Array.from({ length: 201 }, () => ['x']) }
  const number = { ...TABLE, rows: [['Cello', 7, '555']] }
  for (const [answer, says] of [[restError(409, { ok: false, code: 'result_too_long' }), /more than 200 rows/], [restError(409, { ok: false, code: 'result_formula' }), /looks like a spreadsheet formula/],
    [wide, /not a plain table/], [long, /not a plain table/], [number, /not a plain table/]]) {
    const ctx = ruby({ notes: notesOf({ offers: [offerOf({ state: 'result_in', result_file: true })] }) })
    ctx.box.on['/goal-offers/result'] = answer
    const page = await mount(ctx)
    assert.ok(!hook(offer(page), 'goal-result') && !offer(page).querySelector('table'))
    assert.match(hook(offer(page), 'goal-result-refused').textContent, says)
  }
})

test('without the overnight pass the card holds the list alone', async () => {
  const ctx = ruby({ notes: notesOf({ facts: [FACT], offers: [offerOf()] }), prep: null })
  const el = await mount(ctx, false)
  assert.match(el.textContent, /Ruby has 2 things about your goals for you to look at\./)
  assert.doesNotMatch(el.textContent, /overnight idea/)
  await nav.openPlace(el, 'helps'); await click(el.querySelector('[data-sub="routines"]'))
  assert.equal(hook(el, 'night').querySelector('h2').textContent, 'Overnight ideas')
  assert.ok(fact(el, 3) && offer(el) && !hook(el, 'night-count'))
})

test('only the part Ruby reports as on is drawn, and a read that fails later locks the rows', async () => {
  const half = await mount(ruby({ notes: { ok: true, on: { fact: true, offers: false }, facts: [FACT], offers: [offerOf()] } }))
  assert.ok(fact(half, 3) && !offer(half))
  const ctx = ruby({ notes: notesOf({ facts: [FACT], offers: [offerOf({ needs: [] })] }) })
  const el = await mount(ctx)
  ctx.box.notes = restError(503, { ok: false, code: 'ruby_unavailable' })
  await click(fact(el, 3).querySelector('[data-answer="useful"]'))        // the save works, the read after it does not
  assert.ok(hook(el, 'goal-notes-stale'))
  assert.equal(hook(offer(el), 'goal-offer-yes').disabled, true)
  await nav.openPlace(el, 'home')
  assert.doesNotMatch(el.textContent, HOME, 'Home counts nothing from an answer that is out of date')
})

test('goalNotes, goalResult, goalNotesCount and forYouItems: only well-formed rows, within the caps', () => {
  assert.equal(mod.goalNotes(null), null)
  assert.equal(mod.goalNotes({ ok: true, on: { fact: true, offers: true }, facts: [], offers: [] }), null)
  const v = mod.goalNotes(notesOf({
    facts: [FACT, { id: '5', text: 'x' }, { id: 6, text: '' }, { id: 0, text: 'x' }, null, { id: 8, text: 'kept', title: 7 }],
    offers: [offerOf(), offerOf({ id: 'of123' }), offerOf({ id: 'of00000000000a', state: 'declined' }), offerOf({ id: 'of00000000000b', needs: ['a', 'b', 'c'] }), offerOf({ id: 'of00000000000c', needs: [7] }), offerOf({ id: 'of00000000000d', text: '' }),
      offerOf({ id: 'of00000000000e', state: 'brief_ready', result_file: 'yes' })] }))
  assert.deepEqual(v.facts, [{ id: 3, text: FACT.text, title: FACT.title }, { id: 8, text: 'kept', title: null }])
  assert.deepEqual(v.offers.map((o) => [o.id, o.state, o.result_file]), [[OFFER, 'offered', false], ['of00000000000e', 'brief_ready', false]])
  assert.equal(mod.goalNotes(notesOf({ facts: Array.from({ length: 30 }, (_, i) => ({ id: i + 1, text: 'x' })) })).facts.length, 20)
  assert.equal(mod.goalNotesCount(null), 0)
  assert.equal(mod.goalNotesCount({ facts: [FACT], offers: [offerOf(), offerOf({ state: 'brief_ready' }), offerOf({ state: 'brief_ready', result_file: true }), offerOf({ state: 'result_in', result_file: true }), offerOf({ state: 'accepted' })] }), 3)
  const cells = (rows, cols) => ({ ok: true, columns: Array.from({ length: cols }, (_, i) => `c${i}`), rows: Array.from({ length: rows }, () => Array.from({ length: cols }, () => 'x')) })
  assert.ok(mod.goalResult(cells(200, 8)), 'the largest table still fits')
  assert.ok(mod.goalResult(cells(0, 1)), 'a header alone is a table')
  for (const bad of [cells(201, 8), cells(1, 9), cells(1, 0), { ...cells(1, 2), ok: false }, { ok: true, columns: ['a', 'b'], rows: [['1']] }, { ok: true, columns: ['a'], rows: [[1]] }, { ok: true, columns: ['a'], rows: 'x' }, { ok: true, columns: [1], rows: [] }, null])
    assert.equal(mod.goalResult(bad), null)
  assert.deepEqual(mod.forYouItems({ goals: 0 }), [])
  const [one] = mod.forYouItems({ goals: 1, go: () => {} })
  assert.deepEqual([one.key, one.tag, one.text, one.actionLabel, typeof one.onAction], ['goal-notes', 'About your goals', 'Ruby has one thing about your goals for you to look at.', 'Look', 'function'])
  assert.deepEqual(mod.forYouItems({ night: 2, goals: 3 }).map((i) => i.key), ['night', 'goal-notes'])
})

test('the page draws nothing of Ruby\u2019s as HTML', () => {
  const src = readFileSync(new URL('../../desktop/plugin.js', import.meta.url), 'utf8')
  const part = src.slice(src.indexOf('// ---- About your goals'), src.indexOf('function NightIdeas('))
  assert.ok(part.length > 2000)
  assert.doesNotMatch(part, /dangerouslySetInnerHTML|innerHTML|insertAdjacentHTML|document\.write/)
})
