// Style > "What Ruby should bring up" (Ruby's one steering page) in the Beta 7 layout. The page is offered as two lists
// plus "Anything else Ruby should know" ONLY when the saved page is empty or round-trips byte for byte through the
// editor's own parse / serialize; any other page is shown and saved as the plain text it is. It is still one text,
// saved through today's steering preview and an explicit confirm (rule D), never in one press. jsdom with the host
// Desktop's own React, plugin.js unmodified. Fixtures are the frozen real Ruby outputs plus in-test edits; no network.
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
const NONCE = 's'.repeat(32)
const DIGEST = 'e'.repeat(64)
const { tell: TELL, never: NEVER, extra: ELSE } = mod.TOPICS_HEADS
const MAX = DESC5.steering.max_chars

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
// A Ruby whose steering page holds `page` (null = no page yet). A commit is stored the way Ruby stores it (trailing
// space removed, one final newline: ruby_controls_goals.normalize_steering) and served by the next read.
const shaOf = (t) => (t === null ? 'absent' : `sha-${t.length}-${[...t].reduce((a, c) => (a * 31 + c.codePointAt(0)) % 1000003, 7)}`)
function pageCtx(page = null, { preview = null, commit = null, over = {} } = {}) {
  const box = { page, fail: null }
  const status = () => {
    const st = fx('v5/status')
    const t = box.page === null ? '' : box.page
    st.steering = { ...st.steering, exists: box.page !== null, text: t.slice(0, MAX), chars: t.length, too_long: t.length > MAX, sha: shaOf(box.page), ...over }
    return st
  }
  const ctx = makeCtx({ '/state': state4, '/v5/state': () => (box.fail ? box.fail : v5state(status())),
    '/steering/preview': preview || ((b) => ({ ok: true, kind: 'steering', intent: NONCE, expires_in_s: 120, digest: DIGEST, base_sha: shaOf(box.page), normalized: b.text,
      effects: [`Save ${b.text.length} characters to Ruby's steering page (${box.page === null ? 'creating' : 'replacing'} it).`, 'It is guidance to her chat agent only.'], target_profile: 'ruby' })),
    '/steering/commit': commit || ((b) => { box.page = b.text.trimEnd() === '' ? '' : `${b.text.trimEnd()}\n`; return { ok: true, kind: 'steering', saved: true, sha: shaOf(box.page), chars: box.page.length } }) })
  ctx.box = box
  return ctx
}
const settle = async () => { await act(async () => { await new Promise((r) => setTimeout(r, 0)) }) }
const roots = []
async function openTopics(ctx) {
  const el = document.createElement('div')
  document.body.appendChild(el)
  const root = createRoot(el)
  roots.push(root)
  await act(async () => { root.render(React.createElement(mod.ControlsRoot, { ctx })) })
  await settle(); await settle()
  await nav.openPlace(el, 'style')
  return el.querySelector('.rc[role=region][aria-label="What Ruby should bring up"]')   // the region; the card inside it carries the same words
}
const none = (x, msg) => assert.ok(!x, msg || 'expected no element')
const q = (el, s) => el.querySelector(s)
const hook = (el, name) => el.querySelector(`[data-rc="${name}"]`)
const byText = (n, t) => [...n.querySelectorAll('button')].find((b) => b.textContent.trim() === t)
async function click(n) { assert.ok(n, 'element to click exists'); await act(async () => { n.dispatchEvent(new window.MouseEvent('click', { bubbles: true })) }); await settle() }
async function type(n, v) {
  assert.ok(n, 'field exists')
  const proto = n.tagName === 'TEXTAREA' ? window.HTMLTextAreaElement.prototype : window.HTMLInputElement.prototype
  Object.getOwnPropertyDescriptor(proto, 'value').set.call(n, String(v))
  await act(async () => { n.dispatchEvent(new window.Event('input', { bubbles: true })) })
}
async function enter(n) { assert.ok(n, 'field exists'); await act(async () => { n.dispatchEvent(new window.KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true })) }); await settle() }
const poll = async (ctx) => { await act(async () => { await ctx.poll() }); await settle() }
const writes = (ctx, from = 0) => ctx.calls.slice(from).filter((c) => c.method === 'POST')
const mode = (el) => hook(el, 'topics').dataset.mode
const pills = (el, k) => [...hook(el, `topics-${k}`).querySelectorAll('[data-rc=pill]')].map((p) => p.firstChild.textContent)
const addField = (el, k) => q(el, `input[aria-label="Add a topic to ${k === 'tell' ? 'tell me about' : 'never tell me about'}"]`)
const elseBox = (el) => q(el, 'textarea[aria-label="Anything else Ruby should know"]')
const plainBox = (el) => q(el, 'textarea[aria-label="What Ruby should bring up, as plain text"]')
const save = (el) => hook(el, 'topics-save')
async function addTopic(el, k, text, how = 'button') {
  await type(addField(el, k), text)
  if (how === 'enter') await enter(addField(el, k)); else await click(hook(el, `topic-add-${k}`))
}

test.beforeEach(() => { sdk.host.state.profile.set('ruby'); document.body.innerHTML = '' })
test.afterEach(async () => { for (const r of roots.splice(0)) await act(async () => r.unmount()) })

// ---------------------------------------------------------------- the round-trip rule, as a pure rule

// Pages this editor reads and writes back byte for byte.
const CLEAN = [
  ['the empty page', '', { tell: [], never: [], extra: '' }],
  ['both lists and the free text', `${TELL}\n- Bills due this week\n- Family birthdays\n\n${NEVER}\n- Newsletters\n- Sports scores\n\n${ELSE}\nMornings are for deep work.\n`,
    { tell: ['Bills due this week', 'Family birthdays'], never: ['Newsletters', 'Sports scores'], extra: 'Mornings are for deep work.' }],
  ['one list', `${TELL}\n- Bills\n`, { tell: ['Bills'], never: [], extra: '' }],
  ['the other list', `${NEVER}\n- Sports\n`, { tell: [], never: ['Sports'], extra: '' }],
  ['only the free text', `${ELSE}\nSave small stuff for after lunch.\n`, { tell: [], never: [], extra: 'Save small stuff for after lunch.' }],
  ['a list and the free text', `${NEVER}\n- Sports\n\n${ELSE}\nx\n`, { tell: [], never: ['Sports'], extra: 'x' }],
  ['free text of several paragraphs, with a line that looks like a heading or a topic', `${TELL}\n- Bills\n\n${ELSE}\nFirst.\n\n${TELL}\n- not a topic\n\ttabbed \u2014 caf\u00e9 \ud83c\udf19\n`,
    { tell: ['Bills'], never: [], extra: `First.\n\n${TELL}\n- not a topic\n\ttabbed \u2014 caf\u00e9 \ud83c\udf19` }],
  ['free text that starts and ends with blank lines', `${ELSE}\n\nx\n\n`, { tell: [], never: [], extra: '\nx\n' }],
  ['topics with punctuation and other alphabets', `${TELL}\n- - a dash, a #hash & <tags>\n- \u00c5ngstr\u00f6m \u65e5\u672c\u8a9e\n`, { tell: ['- a dash, a #hash & <tags>', '\u00c5ngstr\u00f6m \u65e5\u672c\u8a9e'], never: [], extra: '' }]
]
// Pages it must NOT convert: each is shown as plain text, exactly as Ruby returned it.
const HAND = [
  ['free text with no heading', 'Tell me about bills. Never about sports.\n'],
  ['Ruby\u2019s older four-part page', '# Tell me about\nBills\n\n# Never tell me about\nSports\n\n# When\nMornings\n\n# How\nBriefly\n'],
  ['a title above the lists', `# My preferences\n\n${TELL}\n- Bills\n`],
  ['no final newline', `${TELL}\n- Bills`],
  ['two final newlines after a list', `${TELL}\n- Bills\n\n`],
  ['a blank line under a heading', `${TELL}\n\n- Bills\n`],
  ['a heading with nothing under it', `${TELL}\n`],
  ['an empty free-text part', `${TELL}\n- Bills\n\n${ELSE}\n`],
  ['a free-text part of nothing but white space', `${ELSE}\n \t\n`],
  ['the lists the other way round', `${NEVER}\n- Sports\n\n${TELL}\n- Bills\n`],
  ['a list twice', `${TELL}\n- Bills\n\n${TELL}\n- Rent\n`],
  ['star bullets', `${TELL}\n* Bills\n`],
  ['a bullet without a space', `${TELL}\n-Bills\n`],
  ['an empty bullet', `${TELL}\n- \n`],
  ['a bullet with a space at the end', `${TELL}\n- Bills \n`],
  ['a bullet with two spaces inside', `${TELL}\n- Bills  due\n`],
  ['an indented bullet', `${TELL}\n  - Bills\n`],
  ['text between the lists', `${TELL}\n- Bills\nand rent\n\n${NEVER}\n- Sports\n`],
  ['Windows line ends', `${TELL}\r\n- Bills\r\n`],
  ['a heading in other capitals', '## tell me about\n- Bills\n'],
  ['a heading with a space after it', `${TELL} \n- Bills\n`],
  ['only white space', ' \n'],
  ['one newline', '\n'],
  ['three hashes', `#${TELL}\n- Bills\n`]
]

test('the layout this editor writes: three fixed headings, in this order', () => {
  assert.deepEqual(mod.TOPICS_HEADS, { tell: '## Tell me about', never: '## Never tell me about', extra: '## Anything else Ruby should know' })
  assert.ok(Object.isFrozen(mod.TOPICS_HEADS))
})

test('round trip: every page that converts is written back byte for byte, and reads as the lists it shows', () => {
  for (const [name, text, want] of CLEAN) {
    const m = mod.topicsParse(text)
    assert.deepEqual(m, want, name)
    assert.equal(mod.topicsText(m), text, `${name}: byte for byte`)
    assert.equal(Buffer.from(mod.topicsText(m), 'utf8').compare(Buffer.from(text, 'utf8')), 0, `${name}: the same bytes`)
    assert.deepEqual(mod.topicsParse(mod.topicsText(want)), want, `${name}: and back`)
  }
})

test('round trip: a page that does not convert cleanly is never read as lists', () => {
  for (const [name, text] of HAND) assert.equal(mod.topicsParse(text), null, name)
  for (const bad of [null, undefined, 3, {}, []]) assert.equal(mod.topicsParse(bad), null)
})

test('round trip holds for every page the editor can produce: generated lists and free text', () => {
  // A small deterministic generator (no randomness from the clock): 400 models built from awkward pieces.
  const words = ['Bills', 'Family birthdays', '- dash', '## Tell me about', '# x', 'caf\u00e9', '\ud83c\udf19 night', 'a  b'.replace('  ', ' '), 'x'.repeat(60), '1', '*', TELL.slice(3)]
  const texts = ['', 'x', 'line one\nline two', `${NEVER}\n- inside the free text`, '\nleading blank', 'trailing blank\n', '\t tab', `${ELSE}\nagain`, '- looks like a topic']
  let seed = 20261216
  const next = (n) => { seed = (seed * 1103515245 + 12345) % 2147483648; return seed % n }
  for (let i = 0; i < 400; i += 1) {
    const pick = () => Array.from({ length: next(4) }, () => words[next(words.length)])
    const m = { tell: pick(), never: pick(), extra: texts[next(texts.length)] }
    const text = mod.topicsText(m)
    assert.deepEqual(mod.topicsParse(text), m, `model ${i}: ${JSON.stringify(m)}`)
    assert.equal(mod.topicsText(mod.topicsParse(text)), text, `model ${i}`)
  }
  assert.equal(mod.topicsText({ tell: [], never: [], extra: '' }), '', 'nothing in the editor is the empty page')
})

test('topicClean: a topic is one line with something in it', () => {
  assert.equal(mod.topicClean('  Bills   due\tthis week '), 'Bills due this week')
  assert.equal(mod.topicClean('a\nb'), 'a b')
  for (const empty of ['', '   ', '\n\t', null, undefined]) assert.equal(mod.topicClean(empty), null)
})

// ---------------------------------------------------------------- the editor

test('an empty page is offered as two lists and "Anything else"; saving sends one text through preview, a confirm, then commit', async () => {
  const ctx = pageCtx(null)
  const el = await openTopics(ctx)
  assert.equal(mode(el), 'lists')
  assert.equal(q(el, 'section.rc-card[aria-label="What Ruby should bring up"] h2').textContent, 'What Ruby should bring up')
  assert.deepEqual([...hook(el, 'topics').querySelectorAll('h3')].map((h) => h.textContent), ['Tell me about', 'Never tell me about', 'Anything else Ruby should know'])
  assert.deepEqual([pills(el, 'tell'), pills(el, 'never')], [[], []])
  assert.equal(hook(el, 'topics-tell').textContent.includes('Nothing added.'), true)
  none(plainBox(el))
  none(q(el, 'h1')); none(q(el, '.rc-head'))
  assert.equal(save(el).disabled, true, 'nothing to save yet')
  assert.equal(save(el).textContent, 'Save these notes')
  assert.equal(hook(el, 'topics-undo').disabled, true)

  await addTopic(el, 'tell', '  Bills due   this week ')
  await addTopic(el, 'tell', 'Family birthdays', 'enter')
  await addTopic(el, 'never', 'Newsletters')
  await addTopic(el, 'never', 'Newsletters')             // the same topic twice is one topic
  await addTopic(el, 'never', '   ')                     // nothing typed: nothing added
  assert.equal(hook(el, 'topic-add-never').disabled, true, 'Add waits for something to add')
  await type(elseBox(el), 'Mornings are for deep work.')
  assert.deepEqual([pills(el, 'tell'), pills(el, 'never')], [['Bills due this week', 'Family birthdays'], ['Newsletters']])
  assert.equal(addField(el, 'tell').value, '', 'the field empties after a topic is added')
  assert.deepEqual(writes(ctx), [], 'editing sends nothing')

  const text = `${TELL}\n- Bills due this week\n- Family birthdays\n\n${NEVER}\n- Newsletters\n\n${ELSE}\nMornings are for deep work.\n`
  assert.equal(hook(el, 'topics-count').textContent, `${text.length} of ${MAX} characters`)
  await click(save(el))
  assert.deepEqual(writes(ctx).map((c) => c.path), ['/steering/preview'], 'never one press: the preview is not committed')
  assert.deepEqual(writes(ctx)[0].body, { target_profile: 'ruby', text })
  assert.deepEqual(Object.keys(writes(ctx)[0].body).sort(), ['target_profile', 'text'], 'no new body key')
  const box = hook(el, 'confirm-steering')
  assert.equal(box.getAttribute('aria-label'), 'Save these notes?')
  assert.deepEqual([...box.querySelectorAll('[data-rc=confirm-lines] li')].map((li) => li.textContent),
    [`Save ${text.length} characters to Ruby's steering page (creating it).`, 'It is guidance to her chat agent only.'], 'Ruby\u2019s own preview words')
  assert.equal(save(el).parentNode.nextElementSibling, box, 'right under the button that asked')
  assert.equal(document.activeElement, box, 'focus moved to the question')
  assert.equal(q(box, '[data-rc=confirm-yes]').textContent, 'Yes, save these notes')
  assert.notEqual(save(el).textContent.trim(), 'Save', 'not labelled like the settings Save')
  assert.equal(save(el).disabled, true, 'one question at a time')

  await click(q(box, '[data-rc=confirm-no]'))
  assert.deepEqual(writes(ctx).map((c) => c.path), ['/steering/preview'], 'saying no sends nothing')
  assert.deepEqual(pills(el, 'tell'), ['Bills due this week', 'Family birthdays'], 'and keeps the edits')

  await click(save(el))
  await click(q(hook(el, 'confirm-steering'), '[data-rc=confirm-yes]'))
  assert.deepEqual(writes(ctx).map((c) => c.path), ['/steering/preview', '/steering/preview', '/steering/commit'])
  assert.deepEqual(writes(ctx)[2].body, { target_profile: 'ruby', intent: NONCE, digest: DIGEST, base_sha: 'absent', text })
  assert.deepEqual(Object.keys(writes(ctx)[2].body).sort(), ['base_sha', 'digest', 'intent', 'target_profile', 'text'])
  assert.equal(ctx.box.page, text, 'the test Ruby stored exactly that text')
  assert.match(q(el, '.rc-msg[data-tone=ok]').textContent, new RegExp(`^Saved by Ruby: your notes \\(${text.length} characters\\)\\.$`))
  // The editor now shows Ruby's saved page: still lists, nothing left to save.
  assert.equal(mode(el), 'lists')
  assert.deepEqual([pills(el, 'tell'), pills(el, 'never'), elseBox(el).value], [['Bills due this week', 'Family birthdays'], ['Newsletters'], 'Mornings are for deep work.'])
  assert.equal(save(el).disabled, true)
  assert.equal(hook(el, 'topics-undo').disabled, true)
})

for (const [name, text, want] of CLEAN.slice(1)) {
  test(`a saved page that converts (${name}) opens as lists, and changing nothing leaves it byte for byte`, async () => {
    const ctx = pageCtx(text)
    const el = await openTopics(ctx)
    assert.equal(mode(el), 'lists')
    assert.deepEqual([pills(el, 'tell'), pills(el, 'never'), elseBox(el).value], [want.tell, want.never, want.extra])
    assert.equal(hook(el, 'topics-count').textContent, `${text.length} of ${MAX} characters`, 'the editor holds exactly the saved text')
    assert.equal(save(el).disabled, true)
    await click(save(el))
    // Touch every part and put it back: the text the editor would save is the saved page again, so nothing is offered.
    await addTopic(el, 'tell', 'Zebra crossing')
    assert.equal(save(el).disabled, false)
    await click(q(hook(el, 'topics-tell'), 'button[aria-label="Remove Zebra crossing"]'))
    await addTopic(el, 'never', 'Zebra crossing')
    await click(q(hook(el, 'topics-never'), 'button[aria-label="Remove Zebra crossing"]'))
    await type(elseBox(el), `${want.extra} more`)
    await type(elseBox(el), want.extra)
    assert.equal(hook(el, 'topics-count').textContent, `${text.length} of ${MAX} characters`)
    assert.equal(save(el).disabled, true, 'back to the saved text: nothing to save')
    await click(save(el))
    await poll(ctx)
    assert.deepEqual(writes(ctx), [], 'no write was sent')
    assert.equal(ctx.box.page, text)
  })
}

test('changing one part of a saved page changes only that part of the text that is sent', async () => {
  const page = CLEAN[1][1]
  const ctx = pageCtx(page)
  const el = await openTopics(ctx)
  await click(q(hook(el, 'topics-never'), 'button[aria-label="Remove Newsletters"]'))
  await click(save(el))
  const sent = writes(ctx)[0].body.text
  assert.equal(sent, page.replace('- Newsletters\n', ''))
  assert.equal(sent, `${TELL}\n- Bills due this week\n- Family birthdays\n\n${NEVER}\n- Sports scores\n\n${ELSE}\nMornings are for deep work.\n`)
  await click(q(hook(el, 'confirm-steering'), '[data-rc=confirm-yes]'))
  assert.deepEqual(writes(ctx)[1].body, { target_profile: 'ruby', intent: NONCE, digest: DIGEST, base_sha: shaOf(page), text: sent })

  // Emptying a list drops its heading; emptying everything is the empty page.
  await click(q(hook(el, 'topics-never'), 'button[aria-label="Remove Sports scores"]'))
  await click(q(hook(el, 'topics-tell'), 'button[aria-label="Remove Bills due this week"]'))
  await click(q(hook(el, 'topics-tell'), 'button[aria-label="Remove Family birthdays"]'))
  await type(elseBox(el), '  \n ')
  assert.equal(hook(el, 'topics-count').textContent, `0 of ${MAX} characters`, 'white space alone is nothing')
  await click(save(el))
  assert.deepEqual(writes(ctx).at(-1).body, { target_profile: 'ruby', text: '' })
})

for (const [name, text] of HAND) {
  test(`a saved page that does not convert (${name}) is shown as plain text, exactly as it is`, async () => {
    const ctx = pageCtx(text)
    const el = await openTopics(ctx)
    assert.equal(mode(el), 'text')
    none(hook(el, 'topics-tell')); none(hook(el, 'topics-never')); none(elseBox(el))
    assert.equal(hook(el, 'topics').querySelectorAll('[data-rc=pill]').length, 0)
    // The DOM turns CR LF into LF inside a text box (as it did before this layout); everything else is the saved text.
    assert.equal(plainBox(el).value, text.replace(/\r\n/g, '\n'))
    assert.equal(plainBox(el).maxLength, MAX)
    assert.match(hook(el, 'topics-plain').textContent, /shown as plain text/)
    assert.equal(save(el).disabled, true)
    await click(save(el))
    assert.deepEqual(writes(ctx), [], 'changing nothing sends nothing')
  })
}

test('the plain text box saves exactly what is in it, as before: preview, confirm, commit', async () => {
  const page = 'Tell me about bills. Never about sports.\n'
  const ctx = pageCtx(page)
  const el = await openTopics(ctx)
  const text = `${page}\nAlso: mornings are for deep work.  \n\n`
  await type(plainBox(el), text)
  assert.equal(mode(el), 'text')
  await click(save(el))
  assert.deepEqual(writes(ctx).map((c) => [c.path, c.body]), [['/steering/preview', { target_profile: 'ruby', text }]], 'the text as typed, untouched')
  await click(q(hook(el, 'confirm-steering'), '[data-rc=confirm-yes]'))
  assert.deepEqual(writes(ctx)[1], { path: '/steering/commit', method: 'POST', body: { target_profile: 'ruby', intent: NONCE, digest: DIGEST, base_sha: shaOf(page), text } })
  assert.equal(mode(el), 'text', 'a hand-written page stays plain text after the save')
  assert.equal(plainBox(el).value, ctx.box.page)

  // Typing the editor's own layout into the box and saving it turns the page into lists from then on.
  const lists = `${TELL}\n- Bills\n`
  await type(plainBox(el), lists)
  assert.equal(mode(el), 'text', 'not while it is being typed')
  await click(save(el))
  await click(q(hook(el, 'confirm-steering'), '[data-rc=confirm-yes]'))
  assert.equal(mode(el), 'lists')
  assert.deepEqual(pills(el, 'tell'), ['Bills'])
})

test('a page Ruby had to cut short is always plain text, with Ruby\u2019s warning about what a save keeps', async () => {
  const long = `${TELL}\n${Array.from({ length: 400 }, (_, i) => `- Topic number ${i}`).join('\n')}\n`
  assert.ok(long.length > MAX)
  const ctx = pageCtx(long)
  const el = await openTopics(ctx)
  assert.equal(mode(el), 'text')
  assert.equal(plainBox(el).value, long.slice(0, MAX))
  assert.match(q(el, '.rc-msg[data-tone=warn]').textContent, new RegExp(`The page has ${long.length} characters; only the first ${MAX} are shown and a save keeps only what is here\\.`))
  // Even a cut that happens to convert is not offered as lists.
  const cut = pageCtx(`${TELL}\n- Bills\n`, { over: { too_long: true, chars: 9000 } })
  document.body.innerHTML = ''
  assert.equal(mode(await openTopics(cut)), 'text')
})

test('too long to save: the button waits and says why; nothing is sent', async () => {
  const ctx = pageCtx(null)
  const el = await openTopics(ctx)
  await type(elseBox(el), 'x'.repeat(MAX))
  assert.equal(hook(el, 'topics-count').dataset.over, 'true')
  assert.match(hook(el, 'topics-count').textContent, new RegExp(`^Too long: ${MAX + ELSE.length + 2} of ${MAX} characters\\.`))
  assert.equal(save(el).disabled, true)
  await click(save(el))
  assert.deepEqual(writes(ctx), [])
  await type(elseBox(el), 'x'.repeat(MAX - ELSE.length - 2))
  assert.equal(hook(el, 'topics-count').dataset.over, 'false')
  assert.equal(save(el).disabled, false)
})

test('Undo my edits puts Ruby\u2019s saved page back and sends nothing', async () => {
  const page = CLEAN[1][1]
  const ctx = pageCtx(page)
  const el = await openTopics(ctx)
  await addTopic(el, 'tell', 'Rent')
  await type(elseBox(el), 'Something else')
  await type(addField(el, 'never'), 'half typed')
  assert.equal(save(el).disabled, false)
  await click(byText(el, 'Undo my edits'))
  assert.deepEqual([pills(el, 'tell'), pills(el, 'never'), elseBox(el).value, addField(el, 'never').value], [CLEAN[1][2].tell, CLEAN[1][2].never, CLEAN[1][2].extra, ''])
  assert.equal(save(el).disabled, true)
  assert.deepEqual(writes(ctx), [])
})

// ---------------------------------------------------------------- refusals, stale, changed elsewhere

test('a refused preview shows Ruby\u2019s reason in plain words, keeps the edits, and never commits', async () => {
  for (const [code, words] of [['steering_secret', /^Not saved\. The text looks like it contains a secret \(password, key or token\)\. Remove it\./],
    ['work_content', /^Not saved\. The text echoes a protected work record\. Keep work details out of it\./], ['invalid:steering', /^Not saved\. Ruby did not accept this\. Nothing was changed\./]]) {
    document.body.innerHTML = ''
    const ctx = pageCtx(null, { preview: () => restError(409, { ok: false, code }) })
    const el = await openTopics(ctx)
    await addTopic(el, 'tell', 'Bills')
    await click(save(el))
    assert.deepEqual(writes(ctx).map((c) => c.path), ['/steering/preview'], code)
    none(hook(el, 'confirm-steering'), 'nothing to confirm')
    const bad = q(el, '.rc-msg[data-tone=bad]')
    assert.match(bad.textContent, words)
    assert.equal(bad.dataset.code, code)
    assert.equal(save(el).parentNode.nextElementSibling, bad, 'next to the button')
    assert.deepEqual(pills(el, 'tell'), ['Bills'], 'the edits are kept')
    assert.equal(save(el).disabled, false)
  }
})

test('a refused commit shows the reason once, keeps the edits, and is not sent again by itself', async () => {
  const ctx = pageCtx(null, { commit: () => restError(409, { ok: false, code: 'stale_revision', current_sha: 'f'.repeat(64) }) })
  const el = await openTopics(ctx)
  await addTopic(el, 'never', 'Sports')
  await click(save(el))
  await click(q(hook(el, 'confirm-steering'), '[data-rc=confirm-yes]'))
  await poll(ctx)
  assert.deepEqual(writes(ctx).map((c) => c.path), ['/steering/preview', '/steering/commit'])
  none(hook(el, 'confirm-steering'))
  assert.match(q(el, '.rc-msg[data-tone=bad]').textContent, /^Not saved\. This changed somewhere else since Ruby checked it\. Nothing was changed; try again\./)
  assert.deepEqual(pills(el, 'never'), ['Sports'])
})

test('even a plain-ok preview of the page is not committed without the press; an unusable one offers nothing', async () => {
  const plain = { ok: true, kind: 'steering', intent: NONCE, digest: DIGEST, base_sha: 'absent', normalized: 'x\n', effects: ['Save it.'] }
  assert.equal(mod.previewPlainOk(plain, 'steering'), true)
  const ctx = pageCtx(null, { preview: () => plain })
  const el = await openTopics(ctx)
  await addTopic(el, 'tell', 'Bills')
  await click(save(el))
  await poll(ctx); await poll(ctx)
  assert.deepEqual(writes(ctx).map((c) => c.path), ['/steering/preview'])
  assert.ok(hook(el, 'confirm-steering'))

  document.body.innerHTML = ''
  const ctx2 = pageCtx(null, { preview: () => ({ ok: true, kind: 'steering', digest: DIGEST, base_sha: 'absent', effects: ['Save it.'] }) })   // no nonce
  const el2 = await openTopics(ctx2)
  await addTopic(el2, 'tell', 'Bills')
  await click(save(el2))
  none(hook(el2, 'confirm-steering'))
  assert.match(q(el2, '.rc-msg[data-tone=bad]').textContent, /^Not saved\./)
  assert.deepEqual(writes(ctx2).map((c) => c.path), ['/steering/preview'])
})

test('stale (Ruby stopped answering): the edits stay, saving waits, and an open confirm is withdrawn', async () => {
  const ctx = pageCtx(null)
  const el = await openTopics(ctx)
  await addTopic(el, 'tell', 'Bills')
  await click(save(el))
  assert.ok(hook(el, 'confirm-steering'))
  const from = ctx.calls.length
  ctx.box.fail = restError(503, { ok: false, code: 'ruby_unavailable' }); await poll(ctx)
  assert.ok(q(el, '[data-rc=stale]'))
  none(hook(el, 'confirm-steering'))
  assert.match(q(el, '.rc-msg[data-tone=warn]:not([data-rc=stale])').textContent, /withdrawn because Ruby could not be reached\. Nothing was saved/)
  assert.deepEqual(pills(el, 'tell'), ['Bills'])
  assert.equal(save(el).disabled, true)
  await click(save(el))
  await addTopic(el, 'never', 'Sports')                   // editing still works; it is only kept on the page
  assert.deepEqual(writes(ctx, from), [])
  ctx.box.fail = null; await poll(ctx)
  assert.equal(save(el).disabled, false)
  await click(save(el))
  assert.deepEqual(writes(ctx, from).map((c) => [c.path, c.body.text]), [['/steering/preview', `${TELL}\n- Bills\n\n${NEVER}\n- Sports\n`]])
})

test('the page changed elsewhere while it was being edited: the edits and their editor stay, the confirm goes, the new base is used next', async () => {
  const ctx = pageCtx(`${TELL}\n- Bills\n`)
  const el = await openTopics(ctx)
  await addTopic(el, 'tell', 'Rent')
  await click(save(el))
  assert.ok(hook(el, 'confirm-steering'))
  ctx.box.page = 'Rewritten by hand elsewhere.\n'           // a page that does not convert
  await poll(ctx)
  none(hook(el, 'confirm-steering'))
  assert.match(q(el, '.rc-msg[data-tone=warn]').textContent, /Changed in Ruby since you were asked.*Nothing was saved/)
  assert.equal(mode(el), 'lists', 'the lists being edited are not swapped for a text box under the user')
  assert.deepEqual(pills(el, 'tell'), ['Bills', 'Rent'])
  assert.deepEqual(writes(ctx).map((c) => c.path), ['/steering/preview'])
  await click(save(el))
  await click(q(hook(el, 'confirm-steering'), '[data-rc=confirm-yes]'))
  assert.deepEqual(writes(ctx).at(-1).body, { target_profile: 'ruby', intent: NONCE, digest: DIGEST, base_sha: shaOf('Rewritten by hand elsewhere.\n'), text: `${TELL}\n- Bills\n- Rent\n` })

  // Without edits the editor simply follows Ruby's page, whichever kind it is.
  ctx.box.page = 'By hand again.\n'; await poll(ctx)
  assert.equal(mode(el), 'text')
  assert.equal(plainBox(el).value, 'By hand again.\n')
  ctx.box.page = `${NEVER}\n- Sports\n`; await poll(ctx)
  assert.equal(mode(el), 'lists')
  assert.deepEqual(pills(el, 'never'), ['Sports'])
})

// ---------------------------------------------------------------- nothing changes under an open question (repair rb 1)

const deferred = () => { let resolve; const promise = new Promise((r) => { resolve = r }); return { promise, resolve } }
const editorControls = (el) => [...hook(el, 'topics').querySelectorAll('input, textarea, [data-rc^="topic-add-"], [data-rc=pill] button')]
const allFrozen = (el, why) => { const c = editorControls(el); assert.ok(c.length >= 3, 'the editor has controls'); for (const n of c) assert.equal(n.disabled, true, `${why}: ${n.getAttribute('aria-label') || n.dataset.rc || n.tagName} is disabled`) }

test('review F7: while "Save these notes?" is open nothing in the editor can change; Yes saves exactly what is on screen, and the editor then shows what Ruby saved', async () => {
  const ctx = pageCtx(null)
  const el = await openTopics(ctx)
  await addTopic(el, 'tell', 'walks')
  await type(elseBox(el), 'Mornings.')
  await click(save(el))
  assert.ok(hook(el, 'confirm-steering'), 'the confirm is open')
  allFrozen(el, 'under the open confirm')
  // The reviewer's scenario: a topic added, a topic removed and the text box changed while the confirm is open.
  await type(addField(el, 'tell'), 'birthdays')
  await click(hook(el, 'topic-add-tell'))
  await enter(addField(el, 'tell'))
  await click(q(hook(el, 'topics-tell'), 'button[aria-label="Remove walks"]'))
  await type(elseBox(el), 'Mornings. And evenings.')
  assert.ok(hook(el, 'confirm-steering'), 'the confirm is still the one Ruby checked')
  assert.deepEqual([pills(el, 'tell'), elseBox(el).value, addField(el, 'tell').value], [['walks'], 'Mornings.', ''], 'the page never showed a change it would not save')
  const shown = `${TELL}\n- walks\n\n${ELSE}\nMornings.\n`
  assert.equal(hook(el, 'topics-count').textContent, `${shown.length} of ${MAX} characters`)
  await click(q(hook(el, 'confirm-steering'), '[data-rc=confirm-yes]'))
  assert.deepEqual(writes(ctx).map((c) => [c.path, c.body.text]), [['/steering/preview', shown], ['/steering/commit', shown]], 'what was on screen is what was checked and what was saved')
  assert.match(q(el, '.rc-msg[data-tone=ok]').textContent, /^Saved by Ruby: your notes/)
  assert.equal(ctx.box.page, shown)
  assert.deepEqual([pills(el, 'tell'), elseBox(el).value], [['walks'], 'Mornings.'], 'the editor shows exactly what Ruby saved')
  assert.equal(save(el).disabled, true, 'nothing is left unsaved')
  for (const n of editorControls(el).filter((x) => x.dataset.rc !== 'topic-add-tell' && x.dataset.rc !== 'topic-add-never')) assert.equal(n.disabled, false, 'the editor is live again after the save')
  await addTopic(el, 'tell', 'birthdays')
  assert.deepEqual(pills(el, 'tell'), ['walks', 'birthdays'])
  assert.equal(save(el).disabled, false)
})

test('the editor is frozen while Ruby is checking the notes and while Ruby is saving them; "Not now" gives it back unchanged', async () => {
  const pv = deferred(); const cm = deferred()
  const ctx = pageCtx(null)
  const preview = ctx.script['/steering/preview']; const commit = ctx.script['/steering/commit']
  let slow = true
  ctx.script['/steering/preview'] = async (b) => { if (slow) await pv.promise; return preview(b) }
  ctx.script['/steering/commit'] = async (b) => { await cm.promise; return commit(b) }
  const el = await openTopics(ctx)
  await addTopic(el, 'never', 'Sports')
  await click(save(el))
  none(hook(el, 'confirm-steering'), 'Ruby has not answered yet')
  allFrozen(el, 'while Ruby checks the notes')
  await type(elseBox(el), 'typed while Ruby was checking')
  await type(addField(el, 'never'), 'News'); await enter(addField(el, 'never'))
  assert.deepEqual([pills(el, 'never'), elseBox(el).value], [['Sports'], ''])
  await act(async () => { pv.resolve() }); await settle()
  assert.ok(hook(el, 'confirm-steering'))
  allFrozen(el, 'under the confirm')
  await click(q(hook(el, 'confirm-steering'), '[data-rc=confirm-no]'))
  assert.equal(elseBox(el).disabled, false, '"Not now" gives the editor back')
  assert.deepEqual(pills(el, 'never'), ['Sports'], 'with the edits still there')
  slow = false
  await type(elseBox(el), 'Evenings are free.')
  const text = `${NEVER}\n- Sports\n\n${ELSE}\nEvenings are free.\n`
  await click(save(el))
  await click(q(hook(el, 'confirm-steering'), '[data-rc=confirm-yes]'))
  assert.deepEqual(writes(ctx).map((c) => c.path), ['/steering/preview', '/steering/preview', '/steering/commit'])
  allFrozen(el, 'while Ruby saves the notes')
  await type(elseBox(el), 'typed while Ruby was saving')
  assert.equal(elseBox(el).value, 'Evenings are free.')
  await act(async () => { cm.resolve() }); await settle(); await settle()
  assert.deepEqual(writes(ctx).at(-1).body.text, text)
  assert.equal(ctx.box.page, text)
  assert.deepEqual([pills(el, 'never'), elseBox(el).value, save(el).disabled], [['Sports'], 'Evenings are free.', true])
})

test('the plain text box is frozen under its confirm too, and shows Ruby\u2019s saved page afterwards', async () => {
  const page = 'Tell me about bills. Never about sports.\n'
  const ctx = pageCtx(page)
  const el = await openTopics(ctx)
  await type(plainBox(el), `${page}Also rent.`)
  await click(save(el))
  assert.ok(hook(el, 'confirm-steering'))
  assert.equal(plainBox(el).disabled, true)
  await type(plainBox(el), 'something else entirely')
  assert.equal(plainBox(el).value, `${page}Also rent.`)
  await click(q(hook(el, 'confirm-steering'), '[data-rc=confirm-yes]'))
  assert.equal(writes(ctx).at(-1).body.text, `${page}Also rent.`)
  assert.equal(plainBox(el).value, `${page}Also rent.\n`, 'Ruby\u2019s saved page (with the final newline Ruby adds)')
  assert.equal(plainBox(el).disabled, false)
})

test('saved, but Ruby could not be read back: the text stays on screen until Ruby\u2019s page is read again', async () => {
  const ctx = pageCtx(`${TELL}\n- Bills\n`)
  const commit = ctx.script['/steering/commit']
  ctx.script['/steering/commit'] = (b) => { const r = commit(b); ctx.box.fail = restError(503, { ok: false, code: 'ruby_unavailable' }); return r }
  const el = await openTopics(ctx)
  await addTopic(el, 'tell', 'Rent')
  await click(save(el))
  await click(q(hook(el, 'confirm-steering'), '[data-rc=confirm-yes]'))
  assert.match(q(el, '.rc-msg[data-tone=ok]').textContent, /^Saved by Ruby: your notes/)
  assert.ok(q(el, '[data-rc=stale]'), 'the read after the save failed')
  assert.deepEqual(pills(el, 'tell'), ['Bills', 'Rent'], 'what was saved is still on screen, not the page from before the save')
  ctx.box.fail = null; await poll(ctx)
  assert.deepEqual(pills(el, 'tell'), ['Bills', 'Rent'])
  assert.equal(save(el).disabled, true, 'and once Ruby is read again it is the saved page: nothing left to save')
  assert.equal(hook(el, 'topics-undo').disabled, true)
  assert.deepEqual(writes(ctx).map((c) => c.path), ['/steering/preview', '/steering/commit'])
})

test('review F3: Enter while an input method is composing does not add the topic; the next Enter does', async () => {
  const ctx = pageCtx(null)
  const el = await openTopics(ctx)
  for (const k of ['tell', 'never']) {
    for (const init of [{ isComposing: true, keyCode: 229 }, { isComposing: true }, { keyCode: 229 }]) {
      await type(addField(el, k), '\u3052\u3093\u304d')
      const ev = new window.KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true, ...init })
      await act(async () => { addField(el, k).dispatchEvent(ev) }); await settle()
      assert.equal(ev.defaultPrevented, false, 'the key is left to the input method')
      assert.deepEqual(pills(el, k), [], `${k}: nothing was added by ${JSON.stringify(init)}`)
      assert.equal(addField(el, k).value, '\u3052\u3093\u304d')
    }
    await enter(addField(el, k))
    assert.deepEqual(pills(el, k), ['\u3052\u3093\u304d'])
  }
  assert.deepEqual(writes(ctx), [])
})

// ---------------------------------------------------------------- what else the section says

test('Ruby\u2019s own sentence about how the notes are used is shown as Ruby wrote it; an unreadable page says so plainly', async () => {
  const use = 'In use: Ruby\u2019s check-ins and daily brief show this page to her local model as guidance.'
  let el = await openTopics(pageCtx(null, { over: { mechanism: use } }))
  assert.equal(hook(el, 'topics-use').textContent, use)
  // Drive 2d: Ruby's sentence (it can name a switch and a file) is one click away, not on the main screen.
  const how = hook(el, 'topics-how')
  assert.equal(how.tagName, 'DETAILS'); assert.equal(how.open, false)
  assert.equal(q(how, 'summary').textContent, 'How Ruby uses these notes')
  assert.ok(how.contains(hook(el, 'topics-use')))
  none(hook(el, 'topics-use-plain'), 'an older Ruby does not say whether the notes are in use: the page does not guess')

  document.body.innerHTML = ''
  const ctx = pageCtx(null, { over: { ok: false, code: 'unsafe_path' } })
  el = await openTopics(ctx)
  const bad = q(el, '.rc-msg[data-tone=bad]')
  assert.match(bad.textContent, /^Ruby did not report on your notes for Ruby\./)
  assert.equal(bad.dataset.code, 'unsafe_path')
  none(hook(el, 'topics')); none(q(el, 'textarea'))
  assert.deepEqual(writes(ctx), [])
})

test('drive 2d: whether Ruby uses the notes is one plain line; the switch and the file name stay under the disclosure', async () => {
  const off = 'Not read by Ruby\u2019s check-ins or daily messages (the steering switch is off, controls/steering.json): guidance to her chat agent only. Mutes and thumbs-down drops are the enforced part.'
  const unusable = 'Not in use right now (the page looks like it holds a secret): Ruby\u2019s check-ins and daily messages run as if there were no page. Mutes and thumbs-down drops are the enforced part.'
  const on = 'In use: Ruby\u2019s check-ins and daily brief, midday check and wrap-up show this page to her local model as guidance.'
  for (const [over, plain] of [
    [{ switch: 'off', in_ruby_prompts: false, use_code: 'off', mechanism: off }, 'Ruby is not using these notes yet.'],
    [{ switch: 'config', in_ruby_prompts: false, use_code: 'config', mechanism: off }, 'Ruby is not using these notes yet.'],
    [{ switch: 'on', in_ruby_prompts: false, use_code: 'secret', mechanism: unusable }, 'Ruby is not using these notes right now.'],
    [{ switch: 'on', in_ruby_prompts: true, use_code: 'ok', mechanism: on }, 'Ruby uses these notes in its check-ins and daily messages.']]) {
    document.body.innerHTML = ''
    const el = await openTopics(pageCtx(`${TELL}\n- Bills\n`, { over }))
    assert.equal(hook(el, 'topics-use-plain').textContent, plain)
    const how = hook(el, 'topics-how')
    assert.equal(how.open, false)
    assert.equal(hook(how, 'topics-use').textContent, over.mechanism, 'Ruby\u2019s own sentence, word for word, under the disclosure')
    const main = hook(el, 'topics').cloneNode(true)
    for (const d of main.querySelectorAll('details')) d.remove()
    assert.doesNotMatch(main.textContent, /steering|\.json|switch|chat agent|local model/i, 'no file, switch or internal name on the main screen')
  }
})

test('review 10: the regions and cards of Style\u2019s notes carry the new words, not the old tab names', async () => {
  const el = await openTopics(pageCtx(null))
  assert.ok(el, 'the region is named "What Ruby should bring up"')
  assert.deepEqual([...el.querySelectorAll('section.rc-card')].map((s) => [s.getAttribute('aria-label'), q(s, 'h2').textContent]),
    [['What Ruby should bring up', 'What Ruby should bring up'], ['What you have muted', 'What you have muted']])
  for (const n of document.querySelectorAll('[aria-label]')) assert.doesNotMatch(n.getAttribute('aria-label'), /Steering|Mutes \(read only\)/, n.getAttribute('aria-label'))
})

test('what you have muted: counts, kinds and dates in plain words, never the muted items; read only', async () => {
  const ctx = pageCtx(null, { over: { mutes: { ok: true, mutes_total: 3, mutes: [{ kind: 'mail_thread', source: 'thumbs_down', muted_at: '2026-12-01T09:00:00+00:00' }, { kind: 'calendar', source: 'chat', muted_at: '2025-11-02T09:00:00+00:00' }],
    rhythm_mutes: [{ slot: 'midday', muted_at: '2026-12-02T09:00:00+00:00' }, { slot: 'wrap_up', muted_at: '2026-12-03T09:00:00+00:00' }] } } })
  const el = await openTopics(ctx)
  const card = q(el, 'section.rc-card[aria-label="What you have muted"]')
  assert.equal(q(card, 'h2').textContent, 'What you have muted')
  assert.match(card.textContent, /Ruby stays quiet about 3 things you muted\. They are not named here, and they cannot be changed on this page\./)
  const year = new Date().getFullYear()
  assert.deepEqual([...card.querySelectorAll('li')].map((li) => li.textContent), [`Mail thread from thumbs down, muted ${mod.bDate('2026-12-01', Date.now())}`, `Calendar from chat, muted Nov 2${year === 2025 ? '' : ', 2025'}`])
  assert.match(card.textContent, /Daily check-ins you muted: midday, wrap up/)
  assert.equal(card.querySelectorAll('button, input, select, textarea').length, 0, 'nothing to press')

  document.body.innerHTML = ''
  const none0 = await openTopics(pageCtx(null))
  assert.match(q(none0, '[data-rc=mutes]').textContent, /Nothing is muted\./)
  document.body.innerHTML = ''
  const broken = await openTopics(pageCtx(null, { over: { mutes: { ok: false, code: 'no_store' } } }))
  assert.match(q(broken, '[data-rc=mutes] .rc-msg[data-tone=bad]').textContent, /^Ruby did not report on what you muted\./)
  assert.equal(q(broken, '[data-rc=mutes] .rc-msg').dataset.code, 'no_store')
})
