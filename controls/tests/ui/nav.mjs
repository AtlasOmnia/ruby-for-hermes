// Shared navigation for the UI suites (not a suite itself): the five places of the Beta 7 layout and the sub-sections
// of Goals & routines. Import it AFTER the suite has put its jsdom globals in place, like the suites import React:
//   const nav = await import('./nav.mjs')
// Every function takes the element ControlsRoot was rendered into. Places are found by their stable hooks
// (role=tab + data-section / data-sub), never by label text, so a wording change does not break navigation.
//
//   data-section: home | schedule | helps | style | setup      (labels: Home, Schedule, Goals & routines, Style, Setup)
//   data-sub (inside helps): goals | routines | prep           (labels: Goals, Routines, Prep work)
//
// Where the old tabs went: Today -> home (status, Pause, Just for now, How it's going) and schedule (level, hours, Day
// by hour); Today > Advanced -> style (Follow-through style) and setup (Limits, Permissions); Goals -> helps/goals;
// Ideas -> helps/routines; Missions -> helps/prep; Steering -> style; Activity and Choices -> setup.
import * as React from 'react'

const { act } = React

export const PLACE_IDS = ['home', 'schedule', 'helps', 'style', 'setup']
export const PLACE_LABELS = { home: 'Home', schedule: 'Schedule', helps: 'Goals & routines', style: 'Style', setup: 'Setup' }
export const SUB_IDS = ['goals', 'routines', 'prep']
export const SUB_LABELS = { goals: 'Goals', routines: 'Routines', prep: 'Prep work' }

const tick = async () => { await act(async () => { await new Promise((r) => setTimeout(r, 0)) }) }
const press = async (node) => { await act(async () => { node.dispatchEvent(new globalThis.window.MouseEvent('click', { bubbles: true })) }); await tick() }
const labelOf = (b) => { const l = b.querySelector('.rc-tab-label'); return (l || b).textContent }

// The tab button of a place / sub-section, or null when it is not offered.
export const placeTab = (el, id) => el.querySelector(`[role=tablist] [role=tab][data-section="${id}"]`)
export const subTab = (el, id) => el.querySelector(`[role=tablist] [role=tab][data-sub="${id}"]`)

// What the tab bar offers, in order: ids and visible labels (badges left out). [] when no tab bar is drawn.
export const places = (el) => [...el.querySelectorAll('[role=tablist] [role=tab][data-section]')].map((b) => b.dataset.section)
export const placeLabels = (el) => [...el.querySelectorAll('[role=tablist] [role=tab][data-section]')].map(labelOf)
// The sub-bar of Goals & routines: [] when it is not drawn (another place is open, or only one sub-section is live).
export const subs = (el) => [...el.querySelectorAll('[role=tablist] [role=tab][data-sub]')].map((b) => b.dataset.sub)
export const subLabels = (el) => [...el.querySelectorAll('[role=tablist] [role=tab][data-sub]')].map(labelOf)

// The place / sub-section on screen. Without a tab bar the one place is Home. currentSub is null outside helps; with
// one live sub-section (no sub-bar) it comes from the shell's data-sub.
export const currentPlace = (el) => { const b = el.querySelector('[role=tab][data-section][aria-selected=true]'); return b ? b.dataset.section : 'home' }
export const currentSub = (el) => {
  const b = el.querySelector('[role=tab][data-sub][aria-selected=true]')
  if (b) return b.dataset.sub
  const shell = el.querySelector('.rc-shell[data-view=helps]')
  return shell ? shell.dataset.sub || null : null
}

// Badges: Setup carries Activity's problem count, Goals & routines (and its Prep work button) Missions' ready count.
export const placeBadge = (el, id) => { const b = placeTab(el, id); return b ? b.querySelector('.rc-badge') : null }
export const subBadge = (el, id) => { const b = subTab(el, id); return b ? b.querySelector('.rc-badge') : null }

// Open a sub-section of Goals & routines (the place must be open). With one live sub-section there is no sub-bar and
// nothing to press: that sub-section is already on screen.
export async function openSub(el, sub) {
  const b = subTab(el, sub)
  if (!b) {
    if (currentSub(el) === sub) return
    throw new Error(`nav: sub-section "${sub}" is not offered (offered: ${subs(el).join(', ') || 'no sub-bar'}; on screen: ${currentSub(el)})`)
  }
  await press(b)
}

// Open a place, and optionally a sub-section of Goals & routines: openPlace(el, 'helps', 'routines').
export async function openPlace(el, id, sub = null) {
  const b = placeTab(el, id)
  if (!b) {
    if (id === 'home' && places(el).length === 0) return   // no tab bar: the one place is Home
    throw new Error(`nav: place "${id}" is not offered (offered: ${places(el).join(', ') || 'no tab bar'})`)
  }
  await press(b)
  if (sub) await openSub(el, sub)
}
