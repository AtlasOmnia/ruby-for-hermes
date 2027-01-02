import assert from 'node:assert/strict'

// Contract double: only a token can redeem the reviewed settings, once.
export function reviewNews(owner, feed, body, bad) {
  const { op, action, id, version, token, ...settings } = body
  if (action === 'settings') return bad('invalid_request')
  if (action === 'settings_preview') {
    assert.deepEqual(Object.keys(body).sort(), ['action', 'brief', 'daily', 'focus', 'id', 'interests', 'op', 'version', 'zone'])
    if (version !== feed.version) return bad('stale')
    const key = `review-${owner.serial = (owner.serial || 0) + 1}`
    owner.pendingReview = { id, version, settings, token: key }
    return { result: { version, settings, token: key } }
  }
  assert.equal(action, 'settings_confirm')
  assert.deepEqual(Object.keys(body).sort(), ['action', 'id', 'op', 'token'])
  const pending = owner.pendingReview
  if (!pending || pending.token !== token || pending.id !== id) return bad('expired')
  owner.pendingReview = null
  if (pending.version !== feed.version) return bad('stale')
  if (pending.settings.focus !== feed.focus) Object.assign(feed, { stories: [], updated: 0, highlights: [], thumbnails: {} })
  Object.assign(feed, pending.settings, { version: feed.version + 1, zone_set: true })
  ;(owner.savedSettings ||= []).push(pending.settings)
  return { result: feed }
}
