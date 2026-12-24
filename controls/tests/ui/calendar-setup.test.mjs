// #45 calendar setup with invented replies. No Google connection or credential is used.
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
const roots = []
const settle = async () => act(async () => { await new Promise((r) => setTimeout(r, 0)) })
const button = (el, label) => [...el.querySelectorAll('button')].find((b) => b.textContent === label)
async function press(el, label) { const b = button(el, label); assert.ok(b, label); await act(async () => b.click()); await settle() }
const initial = { ok: true, kind: 'calendar', installed: false, enabled: false, message: 'Optional Ruby calendar profile is not installed.',
  access: 'This scope lets Ruby make her own calendars and change events only on those. It is not a grant for other calendars.',
  oauth_command: 'python calendarctl.py oauth -- --client-secret "$GOOGLE_CLIENT_SECRET"', oauth_next: 'Never paste a code or secret here.' }
function context(overrides = {}) {
  const calls = []; let state = { ...initial }
  return { calls, rest: async (path, opt) => {
    calls.push([path, opt])
    if (overrides[path]) return overrides[path](opt, calls)
    if (path === '/calendar/state') return state
    if (path === '/calendar/preview') return { ok: true, intent: 'invented-intent', review: { message: 'Review this calendar step.', access: state.access } }
    if (path === '/calendar/commit') {
      const a = opt.body.op.action
      if (a === 'install') state = { ...state, installed: true, message: 'No Ruby calendar is set up; nothing will be added.' }
      if (a === 'on' || a === 'off') state.enabled = a === 'on'
      return { ok: true, result: a === 'create' ? { choice: 1, name: 'Ruby' } : a === 'choices' ? { choices: [{ choice: 1, name: 'Ruby' }] } : { message: 'Step confirmed.' } }
    }
    throw new Error('unexpected route')
  } }
}
async function mount(ctx) {
  assert.equal(typeof mod.CalendarSetup, 'function', 'calendar setup is implemented')
  const el = document.createElement('div'); document.body.appendChild(el)
  const root = createRoot(el); roots.push(root)
  await act(async () => root.render(React.createElement(mod.CalendarSetup, { ctx }))); await settle()
  return el
}
test.afterEach(async () => { for (const root of roots.splice(0)) await act(async () => root.unmount()); document.body.innerHTML = '' })

test('browsing reads only; setup states access and never asks for a token or code', async () => {
  const ctx = context(); const el = await mount(ctx)
  assert.deepEqual(ctx.calls.map(([p]) => p), ['/calendar/state'])
  assert.match(el.textContent, /not installed/)
  assert.match(el.textContent, /not a grant for other calendars/)
  assert.match(el.textContent, /not a real account/)
  assert.equal(el.querySelectorAll('input').length, 0)
})

test('install, terminal sign-in check, create, choose by name, on/off all use review and confirm', async () => {
  const ctx = context(); const el = await mount(ctx)
  await press(el, 'Install optional calendar profile')
  assert.equal(ctx.calls.filter(([p]) => p === '/calendar/commit').length, 0)
  await press(el, 'Confirm calendar change')
  assert.match(el.textContent, /GOOGLE_CLIENT_SECRET/)
  assert.equal(el.querySelectorAll('input').length, 1, 'time zone only, no credential fields')
  for (const label of ['Check Google sign-in', 'Make Ruby calendar', 'List Ruby calendars by name', 'Choose Ruby', 'Turn poll job on', 'Turn poll job off']) {
    await press(el, label); await press(el, 'Confirm calendar change')
  }
  const commits = ctx.calls.filter(([p]) => p === '/calendar/commit')
  assert.deepEqual(commits.map(([, opt]) => opt.body.op.action), ['install', 'check_google', 'create', 'choices', 'select', 'on', 'off'])
  assert.ok(commits.every(([, opt]) => Object.keys(opt.body).sort().join(',') === 'intent,op,target_profile'))
  assert.ok(commits.every(([, opt]) => opt.body.target_profile === 'ruby'))
})

test('remove-all shows count and edited IDs, demands the second explicit choice, offers empty deletion only when verified', async () => {
  const ctx = context({ '/calendar/state': () => ({ ...initial, installed: true }),
    '/calendar/preview': () => ({ ok: true, intent: 'remove-intent', review: { message: 'Remove 19 unchanged Ruby blocks.', access: initial.access, count: 20, changed: ['blk-edited-0001'] } }),
    '/calendar/commit': () => ({ ok: true, result: { removed: 20, refused: 0, unconfirmed: 0, can_delete: true } }) })
  const el = await mount(ctx)
  assert.ok(!button(el, 'Delete the empty Ruby-created calendar'))
  await press(el, 'Review removal of every Ruby block')
  assert.match(el.textContent, /Reviewed count: 20/)
  assert.match(el.textContent, /blk-edited-0001/)
  assert.equal(ctx.calls.filter(([p]) => p === '/calendar/commit').length, 0)
  await press(el, 'Review removing edited Ruby blocks too')
  assert.match(el.textContent, /Including the edited/)
  await press(el, 'Confirm calendar change')
  const body = ctx.calls.find(([p]) => p === '/calendar/commit')[1].body
  assert.deepEqual(body.op, { action: 'remove_all', include_changed: true })
  assert.match(el.textContent, /Removed 20 Ruby blocks \(confirmed\)/)
  assert.ok(button(el, 'Delete the empty Ruby-created calendar'))
})

test('unknown outcome never becomes success or an empty-calendar deletion offer', async () => {
  const ctx = context({ '/calendar/state': () => ({ ...initial, installed: true }), '/calendar/commit': () => { throw new Error('timeout') } })
  const el = await mount(ctx)
  await press(el, 'Review removal of every Ruby block'); await press(el, 'Confirm calendar change')
  assert.match(el.textContent, /could not confirm the result/)
  assert.ok(!button(el, 'Delete the empty Ruby-created calendar'))
})

test('older core leaves the card absent and issues no write', async () => {
  const ctx = context({ '/calendar/state': () => ({ ok: false, code: 'needs_calendar' }) })
  const el = await mount(ctx)
  assert.equal(el.querySelector('[data-rc=calendar-setup]'), null)
  assert.equal(ctx.calls.length, 1)
})

test('finding P: a shared Hermes folder others can change is named in plain words and nothing can be pressed', async () => {
  const unsafe = { ...initial, supported: false, state: 'unsafe_folder', folder: 'profiles', choices: [],
    message: 'Ruby calendar setup is off because your Hermes profiles folder (/Users/sam/.hermes/profiles) can be changed by other users of this Mac. Make it writable only by you (for example: chmod go-w on that folder), then reload this page. Ruby changed nothing.' }
  const ctx = context({ '/calendar/state': () => unsafe }); const el = await mount(ctx)
  assert.match(el.querySelector('[role=status]').textContent, /Hermes profiles folder \(\/Users\/sam\/\.hermes\/profiles\) can be changed by other users/)
  assert.equal(el.querySelectorAll('button').length, 0)
  assert.deepEqual(ctx.calls.map(([p]) => p), ['/calendar/state'])
})
