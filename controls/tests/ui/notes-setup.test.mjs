// Ruby Controls, issue #40: Setup › Notes. Pins what the Notes block shows before connecting (which folders are read
// and how each is treated), the exact requests it sends, that a save is offered only for the previewed draft, that a
// refusal changes nothing, and that nothing asks for a password. jsdom with the host Desktop's own React; the backend
// is a scripted ctx.rest double in the shapes dashboard/plugin_api.py answers. Invented data only.
import test from 'node:test'
import assert from 'node:assert/strict'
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
const { act } = React

const REV1 = '1'.repeat(64)
const REV2 = '2'.repeat(64)
const app = (kind, label, where, over = {}) => ({ kind, label, enabled: false, how: `How ${label} is read.`, location_key: where,
  location: null, folders: {}, unmapped_lane: 'work', ...over })
const status = (rev = REV1, keep = {}) => ({ contract: 'ruby-notes-setup/v1', revision: rev, apps: [
  app('obsidian', 'Obsidian or any folder of Markdown files', 'vault'), app('apple', 'Apple Notes', null),
  app('notion', 'Notion', 'server'), app('evernote', 'Evernote', 'server'),
  app('keep', 'Google Keep (Google Takeout copy)', 'export_dir', keep)],
  not_possible: [{ kind: 'onenote', label: 'OneNote', why: 'Microsoft offers no OneNote connection that Hermes can use.' }] })
const httpErr = (st, body) => new Error(`${st}: ${JSON.stringify(body)}`)

function makeCtx(handler) {
  const calls = []
  return { calls, rest: async (path, opts = {}) => {
    calls.push({ path, method: opts.method || 'GET', body: opts.body })
    const r = await handler(path, opts.method || 'GET', opts.body)
    if (r instanceof Error) throw r
    return JSON.parse(JSON.stringify(r))
  } }
}
const settle = async () => { await act(async () => { await new Promise((r) => setTimeout(r, 0)) }) }
async function click(n) { assert.ok(n, 'element to click exists'); await act(async () => { n.dispatchEvent(new window.MouseEvent('click', { bubbles: true })) }); await settle() }
async function type(n, v) {
  assert.ok(n, 'field exists')
  const proto = n.tagName === 'SELECT' ? window.HTMLSelectElement.prototype : window.HTMLInputElement.prototype
  Object.getOwnPropertyDescriptor(proto, 'value').set.call(n, String(v))
  await act(async () => { n.dispatchEvent(new window.Event(n.tagName === 'SELECT' ? 'change' : 'input', { bubbles: true })) })
}
async function mount(handler) {
  const ctx = makeCtx(handler)
  const el = document.createElement('div')
  document.body.appendChild(el)
  await act(async () => { createRoot(el).render(React.createElement(mod.NotesSetup, { ctx })) })
  await settle(); await settle()
  return { ctx, el }
}
const row = (el, kind) => el.querySelector(`[data-rc="notes-${kind}"]`)
const q = (n, rc) => n.querySelector(`[data-rc="${rc}"]`)
const posts = (ctx) => ctx.calls.filter((c) => c.method === 'POST')

test.beforeEach(() => { document.body.innerHTML = '' })

test('every app is listed, OneNote says why it cannot connect, and nothing asks for a password', async () => {
  const { ctx, el } = await mount(() => status())
  assert.deepEqual(ctx.calls, [{ path: '/notes-setup', method: 'GET', body: undefined }])
  for (const kind of ['obsidian', 'apple', 'notion', 'evernote', 'keep']) assert.equal(q(row(el, kind), 'notes-state').textContent, 'Off')
  assert.equal(q(row(el, 'onenote'), 'notes-state').textContent, 'Not possible')
  assert.ok(row(el, 'onenote').textContent.includes('Microsoft offers no OneNote connection'))
  for (const kind of ['obsidian', 'apple', 'notion', 'evernote', 'keep']) await click(q(row(el, kind), 'notes-change'))
  assert.equal(el.querySelectorAll('input[type=password]').length, 0)
  assert.ok(![...el.querySelectorAll('input, label')].some((n) => /password|token|api key/i.test(n.outerHTML)))
  assert.equal(q(row(el, 'apple'), 'notes-location'), null)        // Apple Notes: nothing to type
  assert.equal(posts(ctx).length, 0)
})

test('unavailable is not Off', async () => {
  const { el } = await mount(() => httpErr(503, { ok: false, code: 'notes_unavailable' }))
  assert.ok(q(el, 'notes-unavailable'))
  assert.equal(el.querySelectorAll('[data-rc="notes-state"]').length, 0)
})

test('before connecting: preview shows each folder and how it is treated; save sends exactly that draft', async () => {
  let current = status()
  const shown = { contract: 'ruby-notes-setup/v1', kind: 'keep', rows: [{ folder: 'Family', treated: 'personal' }, { folder: 'Office', treated: 'work' }],
    more: false, other: 'work', no_folder: 'work', listed: true, how: 'x' }
  const { ctx, el } = await mount((path, method, body) => {
    if (method === 'GET') return current
    if (body.op === 'preview') return shown
    current = status(REV2, { enabled: true, location: '/invented/Takeout', folders: { Family: 'personal' } })
    return current
  })
  const keep = () => row(el, 'keep')
  await click(q(keep(), 'notes-change'))
  assert.equal(q(keep(), 'notes-save'), null)                     // nothing to save before a preview
  await type(q(keep(), 'notes-location'), '/invented/Takeout')
  await click(q(keep(), 'notes-add'))
  await type(q(keep(), 'notes-folder'), 'Family')
  await click(q(keep(), 'notes-preview'))
  const draft = { kind: 'keep', folders: { Family: 'personal' }, unmapped_lane: 'work', location: '/invented/Takeout' }
  assert.deepEqual(posts(ctx).map((c) => c.body), [{ target_profile: 'ruby', op: 'preview', ...draft }])
  const list = [...q(keep(), 'notes-shown').querySelectorAll('li')].map((n) => n.textContent)
  assert.deepEqual(list, ['Family: personal', 'Office: work', 'Every other folder: work', 'Notes without a folder: work'])
  // editing the draft withdraws the save until it is previewed again
  await type(q(keep(), 'notes-folder'), 'Family2')
  assert.equal(q(keep(), 'notes-save'), null)
  await type(q(keep(), 'notes-folder'), 'Family')
  await click(q(keep(), 'notes-preview'))
  await click(q(keep(), 'notes-save'))
  assert.deepEqual(posts(ctx).at(-1).body, { target_profile: 'ruby', op: 'save', ...draft, enabled: true, revision: REV1 })
  assert.equal(q(keep(), 'notes-state').textContent, 'On')
  assert.equal(q(keep(), 'notes-setup'), null)                     // closed after a confirmed save
})

test('a refusal shows Ruby\u2019s reason and changes nothing', async () => {
  const { ctx, el } = await mount((path, method, body) => method === 'GET' ? status()
    : httpErr(400, { ok: false, code: 'notes_invalid', message: 'No Google Keep notes were found in that folder.' }))
  const keep = row(el, 'keep')
  await click(q(keep, 'notes-change'))
  await type(q(keep, 'notes-location'), '/invented/empty')
  await click(q(keep, 'notes-preview'))
  assert.equal(q(keep, 'notes-error').textContent, 'No Google Keep notes were found in that folder.')
  assert.equal(q(keep, 'notes-save'), null)
  assert.deepEqual(posts(ctx).map((c) => c.body.op), ['preview'])
})

test('remote apps: the preview says folders cannot be listed yet and shows the rules', async () => {
  const { el } = await mount((path, method, body) => method === 'GET' ? status() : {
    contract: 'ruby-notes-setup/v1', kind: 'notion', rows: [], more: false, other: 'not read', no_folder: 'not read', listed: false, how: 'x' })
  const notion = row(el, 'notion')
  await click(q(notion, 'notes-change'))
  await type(q(notion, 'notes-location'), 'notion')
  await type(notion.querySelector('select[aria-label="Every other folder"]'), 'ignore')
  await click(q(notion, 'notes-preview'))
  const box = q(notion, 'notes-shown')
  assert.ok(box.textContent.includes('cannot list this app\u2019s folders before it is connected'))
  assert.deepEqual([...box.querySelectorAll('li')].map((n) => n.textContent), ['Every other folder: not read', 'Notes without a folder: not read'])
})

// Beta 11.14 review revA1 F1: notes switched off for every app. The page names the condition; the preview lists every
// other app with saved settings that would otherwise wake up; the save needs the person's confirmation and names them.
const allOff = (rev = REV1) => ({ ...status(rev), all_off: true, all_off_why: 'Notes are switched off for every notes app.',
  apps: status(rev).apps.map((a) => a.kind === 'apple' ? { ...a, held: true } : a) })
const keepPreview = (over = {}) => ({ contract: 'ruby-notes-setup/v1', kind: 'keep', rows: [], more: false, other: 'work', no_folder: 'work',
  listed: true, how: 'x', all_off: true, wake: [{ kind: 'apple', label: 'Apple Notes' }, { kind: 'notion', label: 'Notion' }], ...over })

test('all notes off: the page says so and a held app says why it is off', async () => {
  const { el } = await mount(() => allOff())
  assert.equal(q(el, 'notes-all-off').textContent, 'Notes are switched off for every notes app.')
  assert.match(q(row(el, 'apple'), 'notes-state').textContent, /notes are switched off/i)
  assert.equal(q(row(el, 'keep'), 'notes-state').textContent, 'Off')
})

test('all notes off: turning one app on lists the apps that stay off and needs a confirmation', async () => {
  let current = allOff()
  const { ctx, el } = await mount((path, method, body) => {
    if (method === 'GET') return current
    if (body.op === 'preview') return keepPreview()
    current = status(REV2, { enabled: true, location: '/invented/Takeout' })
    return current
  })
  const keep = () => row(el, 'keep')
  await click(q(keep(), 'notes-change'))
  await type(q(keep(), 'notes-location'), '/invented/Takeout')
  await click(q(keep(), 'notes-preview'))
  const wake = q(keep(), 'notes-wake')
  assert.ok(wake.textContent.includes('Apple Notes') && wake.textContent.includes('Notion'))
  assert.equal(q(keep(), 'notes-save').disabled, true)              // not without the confirmation
  await click(q(keep(), 'notes-confirm-off'))
  assert.equal(q(keep(), 'notes-save').disabled, false)
  await click(q(keep(), 'notes-save'))
  assert.deepEqual(posts(ctx).at(-1).body, { target_profile: 'ruby', op: 'save', kind: 'keep', folders: {}, unmapped_lane: 'work',
    location: '/invented/Takeout', enabled: true, revision: REV1, confirm_off: ['apple', 'notion'] })
  assert.equal(q(keep(), 'notes-state').textContent, 'On')
  assert.match(q(el, 'notes-saved').textContent, /Apple Notes, Notion stay off/)
})

// Beta 11.14 review revA1 F3: a strict firewall that does not declare the app. Controls shows the source and the
// environment and offers one separate confirmation; nothing is declared without it.
test('strict firewall: the offered declaration is shown and sent only when the person confirms it', async () => {
  let current = status()
  let saves = 0
  const offer = { source: 'notes_keep', environment: 'production' }
  const { ctx, el } = await mount((path, method, body) => {
    if (method === 'GET') return current
    if (body.op === 'preview') return keepPreview({ all_off: false, wake: [] })
    saves += 1
    if (!body.declare) return httpErr(400, { ok: false, code: 'notes_invalid', message: 'Not saved: the strict firewall does not declare notes_keep.', declare: offer })
    current = status(REV2, { enabled: true, location: '/invented/Takeout' })
    return current
  })
  const keep = () => row(el, 'keep')
  await click(q(keep(), 'notes-change'))
  await type(q(keep(), 'notes-location'), '/invented/Takeout')
  await click(q(keep(), 'notes-preview'))
  await click(q(keep(), 'notes-save'))
  assert.equal(saves, 1)
  assert.ok(!('declare' in posts(ctx).at(-1).body))
  await click(q(keep(), 'notes-save'))                     // the ordinary save never carries the declaration
  assert.equal(saves, 2)
  assert.ok(!('declare' in posts(ctx).at(-1).body))
  const box = q(keep(), 'notes-declare')
  assert.ok(box.textContent.includes('notes_keep') && box.textContent.includes('production'))
  await click(q(keep(), 'notes-declare-save'))
  assert.deepEqual(posts(ctx).at(-1).body.declare, offer)
  assert.equal(q(keep(), 'notes-state').textContent, 'On')
})

// Beta 11.14 review revA1 F2: Google Keep for Google Workspace, live. Only the key file's path and one address are
// typed; no labels to map; the preview says what the administrator's key allows before anything is saved.
test('Keep for Workspace: path and address only, no labels, and the preview says what the key allows', async () => {
  let current = { ...status(), apps: [...status().apps, app('keepworkspace', 'Google Keep (Google Workspace, live)', 'key_file', { mailbox: null, labels: false })] }
  const allowing = 'The key file lets its service account read Google Keep for every person in your organization. Ruby asks only for reader@invented.example.'
  const { ctx, el } = await mount((path, method, body) => {
    if (method === 'GET') return current
    if (body.op === 'preview') return { contract: 'ruby-notes-setup/v1', kind: 'keepworkspace', rows: [], more: false, other: 'work', no_folder: 'work',
      listed: false, how: 'Every note counts as work.', all_off: false, wake: [], allowing }
    current = { ...current, revision: REV2, apps: current.apps.map((a) => a.kind === 'keepworkspace' ? { ...a, enabled: true, location: body.location, mailbox: body.mailbox } : a) }
    return current
  })
  const kw = () => row(el, 'keepworkspace')
  await click(q(kw(), 'notes-change'))
  assert.ok(q(kw(), 'notes-add') === null, 'no labels to map')
  assert.equal(kw().querySelectorAll('input[type=password]').length, 0)
  await type(q(kw(), 'notes-location'), '/invented/keys/ruby-keep.json')
  await type(q(kw(), 'notes-mailbox'), 'reader@invented.example')
  await click(q(kw(), 'notes-preview'))
  assert.deepEqual(posts(ctx)[0].body, { target_profile: 'ruby', op: 'preview', kind: 'keepworkspace', folders: {}, unmapped_lane: 'work',
    location: '/invented/keys/ruby-keep.json', mailbox: 'reader@invented.example' })
  assert.equal(q(kw(), 'notes-allowing').textContent, allowing)
  await click(q(kw(), 'notes-save'))
  assert.deepEqual(posts(ctx).at(-1).body, { target_profile: 'ruby', op: 'save', kind: 'keepworkspace', folders: {}, unmapped_lane: 'work',
    location: '/invented/keys/ruby-keep.json', mailbox: 'reader@invented.example', enabled: true, revision: REV1 })
  assert.equal(q(kw(), 'notes-state').textContent, 'On')
})
