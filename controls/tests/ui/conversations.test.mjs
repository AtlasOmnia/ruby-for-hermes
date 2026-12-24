import test from 'node:test'
import assert from 'node:assert/strict'
import { JSDOM } from 'jsdom'
const dom = new JSDOM('<!doctype html><html><body></body></html>', { pretendToBeVisual: true })
globalThis.window = dom.window; globalThis.document = dom.window.document
globalThis.HTMLElement = dom.window.HTMLElement; globalThis.Node = dom.window.Node
Object.defineProperty(globalThis, 'navigator', { value: dom.window.navigator, configurable: true })
globalThis.IS_REACT_ACT_ENVIRONMENT = true
const React = await import('react'); const { createRoot } = await import('react-dom/client')
const mod = await import('../../desktop/plugin.js'); const sdk = await import('@hermes/plugin-sdk')
const { act } = React
const tick = async () => act(async () => { await new Promise(r => setTimeout(r, 0)) })
const saved = () => ({ configured: true, revision: 'a'.repeat(64), enabled: true,
  choice: { mode: 'legacy', apps: {}, profiles: {} },
  profiles: [{ name: 'default', lane: 'personal', enabled: true, available: true }, { name: 'work', lane: 'work', enabled: true, available: true }],
  apps: [{ name: 'slack', enabled: true }], counts_available: true,
  skipped: { default: { group_identity_unavailable: 3, automated: 2, group_not_confirmed: 4, group_no_direct_chat: 1 } } })
async function mount(over = {}) {
  assert.equal(typeof mod.ConversationsPanel, 'function', 'Conversations block is implemented')
  sdk.host.state.profile.set('ruby')
  let state = saved(); const posts = []; let reads = 0
  const ctx = { rest: async (path, opts = {}) => {
    if (opts.method === 'POST') {
      posts.push(opts.body)
      if (over.saveError) throw new Error(over.saveError)
      state = { ...state, choice: opts.body.choice, revision: 'b'.repeat(64) }
      return { ok: true, saved: true }
    }
    reads++
    if (over.error) throw new Error(over.error)
    return { ok: true, conversations: over.state || state }
  } }
  const el = document.createElement('div'); document.body.append(el); const root = createRoot(el)
  await act(async () => root.render(React.createElement(mod.ConversationsPanel, { ctx }))); await tick()
  return { el, posts, reads: () => reads, close: async () => { await act(async () => root.unmount()); el.remove() } }
}
const click = async n => { assert.ok(n); await act(async () => n.dispatchEvent(new window.MouseEvent('click', { bubbles: true }))); await tick() }
const button = (el, name) => [...el.querySelectorAll('button')].find(n => n.textContent === name)

test('Conversations: defaults, count-only reasons, app and profile choices need confirmation', async () => {
  const m = await mount(); const { el, posts } = m
  assert.match(el.textContent, /Conversations/); assert.match(el.textContent, /3.*an earlier Ruby skipped every group/)
  assert.match(el.textContent, /4 — Group messages written by someone else, or saved without who wrote them/)
  assert.match(el.textContent, /1 — Group in an app with no direct chat to match you with: message the assistant directly in that app once/)
  assert.match(el.textContent, /2.*Automated/); assert.match(el.textContent, /work.*WORK/)
  assert.equal(posts.length, 0)
  await click(el.querySelector('[aria-label="Read direct chats from every app"]'))
  await click(el.querySelector('[aria-label="Read app slack"]'))
  await click(el.querySelector('[aria-label="Read profile work"]'))
  assert.equal(posts.length, 0)
  await click(button(el, 'Review conversation changes'))
  assert.match(el.textContent, /group messages are read only when Hermes saved them as sent by you/)
  assert.equal(posts.length, 0)
  await click(button(el, 'Yes, save conversation choices'))
  assert.deepEqual(posts, [{ target_profile: 'ruby', revision: 'a'.repeat(64),
    choice: { mode: 'direct', apps: { slack: false }, profiles: { work: false } } }])
  assert.equal(m.reads(), 2)
  assert.match(el.textContent, /Saved. Applies to the next scan/)
  await m.close()
})

test('Older Ruby or backend hides only the Conversations block', async () => {
  for (const error of ['404: {"detail":"Not Found"}', '409: {"code":"needs_conversations"}']) {
    const m = await mount({ error }); assert.equal(m.el.textContent, ''); assert.equal(m.posts.length, 0); await m.close()
  }
})

test('Unknown settings are never Off; no writes, retry available', async () => {
  const m = await mount({ error: '409: {"code":"scan_invalid"}' })
  assert.match(m.el.textContent, /could not be read/)
  assert.ok(button(m.el, 'Retry conversations'))
  assert.equal(m.el.querySelectorAll('input').length, 0)
  assert.equal(m.posts.length, 0); await m.close()
})

test('Cancel is read-only; a failed save is an unknown outcome and reloads', async () => {
  const m = await mount({ saveError: '503: {}' })
  await click(m.el.querySelector('[aria-label="Read direct chats from every app"]'))
  await click(button(m.el, 'Review conversation changes')); await click(button(m.el, 'Cancel conversation changes'))
  assert.equal(m.posts.length, 0)
  await click(button(m.el, 'Review conversation changes')); await click(button(m.el, 'Yes, save conversation choices'))
  assert.match(m.el.textContent, /could not confirm/)
  assert.equal(m.reads(), 2); await m.close()
})

test('No settings means not configured, not silently enabled', async () => {
  const m = await mount({ state: { configured: false, revision: 'absent' } })
  assert.match(m.el.textContent, /not configured/); assert.equal(m.posts.length, 0); await m.close()
})
