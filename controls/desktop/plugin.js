// Ruby Controls — desktop control board (disk plugin; plain ESM, no JSX, no build step).
// Imports only the three specifiers the Hermes loader allows. Every colour is a host theme variable.
// The backend (dashboard/plugin_api.py) is authenticated by the host and only calls Ruby's own code; this page
// separates the last tick acknowledgement (ruby-controls/v1) from v2's clock-resolved current budget.
// A saved boost applies on save, not on acknowledgement; the runtime status, never the draft, supplies its caps.
// v3 (0.3.0): daily Max support hours (support_schedule), saved through the same preview -> confirm -> save path.
// v4 (0.4.0): when Ruby describes ruby-controls/v4 the page is V4Board (slider with Max, hours, just-for-now, the
// Advanced day-by-hour strip); with an older Ruby the v1-v3 page below is unchanged.
// Beta 7 layout: ControlsRoot draws five places (Home, Schedule, Goals & routines, Style, Setup). ControlsPage stays
// mounted under every place, so the one v4 settings draft (V4Board) survives moving between them.
import * as React from 'react'
import * as J from 'react/jsx-runtime'
import { host, useValue, gatewayActivationEpoch, ROUTES_AREA, SIDEBAR_NAV_AREA, PALETTE_AREA } from '@hermes/plugin-sdk'

const ID = 'ruby-controls'
const PATH = '/ruby-controls'
const TARGET = 'ruby'
const SCHEMA = 'ruby-controls/v1'
const SCHEMA_V2 = 'ruby-controls/v2'
const SCHEMA_V3 = 'ruby-controls/v3'
const STYLE_ID = 'ruby-controls-style'
const POLL_MS = 15000
const LABEL = { current: 'Current (installed)', quiet: 'Quiet', balanced: 'Balanced', active: 'Active', close: 'Close support' }
const BAND = { weekday: 'weekdays', evening: 'evenings', weekend: 'weekends' }
const TONE_LABEL = { default: 'Default', brief: 'Brief', direct: 'Direct', gentle: 'Gentle' }
// Check-in style (Ruby follow_through.check_in_style; offered only when Ruby's v4 description lists check_in_styles).
export const CHECK_IN_STYLE_LABEL = {
  adaptive: 'Adaptive \u2014 everyday questions, a short reply hint only when it helps',
  conversational: 'Conversational \u2014 everyday questions, never a reply menu',
  quick_replies: 'Quick replies \u2014 the done \u00b7 +30 \u00b7 later \u00b7 skip menu every time'
}
export const CHECK_IN_STYLE_NOTE = 'How Ruby asks whether a planned task is done. Replies like done, +30, later and skip work in every style. Wording only: it never changes when or how often Ruby texts, or what it may do.'
export const checkInStyleOf = (ft, desc) => (ft && ft.check_in_style) || (desc && desc.check_in_style_default) || 'quick_replies'
const DEFAULT_WINDOWS = { weekday: { start: '22:00', end: '07:00' }, weekend: { start: '23:00', end: '08:00' } }
const BOOST_MINUTES = [30, 60, 120, 240, 480]
const CHANNEL_LABEL = { telegram: 'Telegram', imessage: 'iMessage' }
const KIND_LABEL = { checkin: 'agreed check-in', reminder: 'reminder', reset: 'reset', conversation: 'conversation reply' }
// Fixed suppression codes (contract v2 §3/§5); any other code is shown as the code itself, never guessed.
const REASON_LABEL = { quiet: 'quiet hours', held: 'paused or held', controls_dnd: 'do not disturb',
  controls_busy: 'busy calendar event', day_cap: 'daily limit reached', hour_cap: 'hourly limit reached',
  gap: 'too soon after the last text', reset_day_cap: 'reset limit for today', reset_gap: 'too soon after the last reset',
  checkin_day_cap: 'check-in limit for today', conversation_window: 'outside the reply window',
  conversation_hour_cap: 'conversation hourly limit', conversation_day_cap: 'conversation daily limit',
  unknown_channel: 'unknown channel' }
// Fail-closed backend refusals (dashboard/plugin_api.py) that can reach any write: the same plain words everywhere.
const TOPOLOGY_TEXT = 'This review was made by a different dashboard process (the dashboard restarted, or it runs more than one worker). Nothing was changed. Reload the page and review again; if it keeps happening, run the dashboard as a single process.'
const CONTRACT_TEXT = 'Ruby and Ruby Controls no longer agree on the controls contract. Nothing was changed. Update Ruby or Ruby Controls so they match, then reload the page.'
const CODE_TEXT = {
  resume_failed: () => 'Ruby could not resume safely. Check the hold status and available disk space before retrying.',
  unsupported_topology: () => `${TOPOLOGY_TEXT} (unsupported_topology)`,
  contract_mismatch: () => `${CONTRACT_TEXT} (contract_mismatch)`,
  digest_required: () => 'Ruby needs the previewed version before it saves Max support (digest_required). Review again.',
  'invalid:support_boost': (desc) => {
    const sb = (desc && desc.support_budget) || {}
    const dm = sb.duration_minutes || { min: 15, max: 480 }
    return `Ruby refused the Max support window (invalid:support_boost): it must last ${dm.min} min\u2013${dm.max / 60} h, start now, stay within today and end by ${sb.quiet_start || '22:00'}.`
  },
  'invalid:support_schedule': (desc) => {
    const a = (desc && desc.support_schedule && desc.support_schedule.allowed) || ['08:00', '22:00']
    return `Ruby refused the Max support hours (invalid:support_schedule): start and end must be between ${a[0]} and ${a[1]}, the start before the end, at least 15 min apart. Quiet hours (${a[1]}\u2013${a[0]}) never change.`
  }
}
const FOLLOW_ROWS = [
  ['one_thing', 'One thing at a time', 'Enforced by Ruby: no new nudge while the last one (3 h) is unanswered.'],
  ['starting_help', 'Help me get started', 'Guidance to Ruby\u2019s local model: suggest a tiny first step.'],
  ['transition_reminders', 'Transition reminders', 'Enforced by Ruby: Day Driver transition pings are held when off.'],
  ['no_reply_followup', 'Follow up when I don\u2019t reply', 'Enforced by Ruby: follow-up nudges are refused when off.'],
  ['dismissed_stay_dismissed', 'Dismissed reminders stay dismissed', 'Enforced by Ruby: a dismissed topic stays muted.']
]

const { useState, useEffect, useRef, useCallback } = React

function e(type, props, ...kids) {
  // Holes (null/false) are kept so sibling positions stay stable across renders (no remounts, focus kept).
  const children = kids.flat()
  const { key, ...p } = props || {}
  if (children.length === 0) return J.jsx(type, p, key)
  if (children.length === 1) return J.jsx(type, { ...p, children: children[0] }, key)
  return J.jsxs(type, { ...p, children }, key)
}

const CSS = `
.rc{max-width:880px;margin:0 auto;padding:20px 20px 96px;font-size:13px;line-height:1.45;color:var(--ui-text-primary)}
.rc h1{font-size:18px;font-weight:600;margin:0}
.rc h2{font-size:15px;font-weight:600;margin:0 0 8px}
.rc .rc-head{display:flex;flex-wrap:wrap;align-items:center;gap:8px;margin-bottom:16px}
.rc .rc-chip{border:1px solid var(--ui-stroke-secondary);border-radius:999px;padding:2px 10px;font-size:12px;color:var(--ui-text-secondary)}
.rc .rc-chip[data-tone=ok]{border-color:var(--ui-success);color:var(--ui-success)}
.rc .rc-chip[data-tone=warn]{border-color:var(--ui-warning);color:var(--ui-warning)}
.rc .rc-chip[data-tone=bad]{border-color:var(--ui-danger);color:var(--ui-danger)}
.rc .rc-grid{display:grid;grid-template-columns:1fr;gap:12px}
.rc[data-wide=true] .rc-grid{grid-template-columns:1fr 1fr}
.rc .rc-card{border:1px solid var(--ui-stroke-secondary);border-radius:10px;padding:14px 16px;background:var(--ui-bg-card);min-width:0}
.rc .rc-grid>*{min-width:0}
.rc .rc-scroll{overflow-x:auto;max-width:100%}
.rc .rc-span{grid-column:1/-1}
.rc .rc-options{border:0;padding:0;margin:10px 0;display:grid;gap:6px;min-width:0}
.rc .rc-options legend{font-size:12px;color:var(--ui-text-secondary);padding:0;margin-bottom:4px}
.rc .rc-muted{color:var(--ui-text-secondary);font-size:12px}
.rc .rc-row{display:flex;flex-wrap:wrap;align-items:center;gap:8px;margin:6px 0}
.rc label.rc-check{display:flex;gap:8px;align-items:flex-start;margin:8px 0}
.rc label.rc-check span{display:flex;flex-direction:column}
.rc input,.rc select,.rc button{font:inherit;color:inherit}
.rc input[type=range]{width:100%;accent-color:var(--ui-accent)}
.rc input[type=checkbox]{accent-color:var(--ui-accent);margin-top:3px}
.rc select,.rc input[type=time]{background:var(--ui-bg-elevated);color:var(--ui-text-primary);border:1px solid var(--ui-stroke-secondary);border-radius:6px;padding:3px 6px}
.rc .rc-win{display:grid;grid-template-columns:max-content minmax(0,1fr) auto minmax(0,1fr);max-width:420px;align-items:center;gap:6px 8px;margin:6px 0}
.rc .rc-win input[type=time]{min-width:0;width:100%;box-sizing:border-box}
.rc .rc-win label.rc-check{margin:0}
.rc button{background:transparent;border:1px solid var(--ui-stroke-secondary);border-radius:7px;padding:5px 12px;cursor:pointer}
.rc button:hover:not(:disabled){border-color:var(--ui-accent)}
.rc button[data-kind=primary]{border-color:var(--ui-accent);color:var(--ui-accent);font-weight:600}
.rc button[data-kind=danger]{border-color:var(--ui-danger);color:var(--ui-danger)}
.rc button:disabled{opacity:.5;cursor:default}
.rc :is(select,input):disabled{opacity:.5;cursor:not-allowed}
.rc :focus-visible{outline:2px solid var(--ui-accent);outline-offset:2px}
.rc .rc-stops{display:grid;grid-template-columns:repeat(var(--rc-n),minmax(0,1fr));gap:2px;font-size:11px;color:var(--ui-text-tertiary);margin-top:2px;text-align:center;overflow-wrap:anywhere}
.rc .rc-stops span:first-child{text-align:left}
.rc .rc-stops span:last-child{text-align:right}
.rc .rc-stops span[data-on=true]{color:var(--ui-text-primary);font-weight:600}
.rc table{width:100%;border-collapse:collapse;font-size:12px;margin-top:8px}
.rc td,.rc th{text-align:left;padding:3px 6px;border-bottom:1px solid var(--ui-stroke-tertiary)}
.rc th{color:var(--ui-text-tertiary);font-weight:500}
.rc td[data-changed=true]{color:var(--ui-accent);font-weight:600}
.rc .rc-note{border-left:3px solid var(--ui-accent);padding:6px 10px;margin-top:10px;color:var(--ui-text-secondary)}
.rc .rc-msg{padding:8px 12px;border-radius:8px;border:1px solid var(--ui-stroke-secondary);margin:10px 0}
.rc .rc-msg[data-tone=bad]{border-color:var(--ui-danger)}
.rc .rc-msg[data-tone=warn]{border-color:var(--ui-warning)}
.rc .rc-msg[data-tone=ok]{border-color:var(--ui-success)}
.rc .rc-bar{position:sticky;bottom:0;display:flex;flex-wrap:wrap;gap:8px;align-items:center;justify-content:flex-end;padding:10px 0;margin-top:12px;border-top:1px solid var(--ui-stroke-secondary);background:var(--ui-bg-editor)}
.rc dl{display:grid;grid-template-columns:max-content 1fr;gap:4px 12px;margin:0}
.rc dt{color:var(--ui-text-tertiary)}
.rc dd{margin:0;min-width:0;overflow-wrap:anywhere}
.rc ul.rc-list{margin:4px 0 0;padding-left:18px;overflow-wrap:anywhere}
.rc ul.rc-list li{margin:2px 0}
.rc .rc-now{font-size:14px;margin:0 0 10px}
.rc .rc-in-force{margin:0 0 6px;font-weight:600}
.rc .rc-slider-label{display:block;margin:4px 0 2px;color:var(--ui-text-secondary)}
.rc .rc-unsaved{margin:10px 0 0;padding:6px 10px;border-left:3px solid var(--ui-warning);color:var(--ui-text-primary)}
.rc .rc-strip{display:flex;flex-wrap:wrap;gap:3px;align-items:stretch;margin:6px 0}
.rc .rc-strip-label{width:72px;font-weight:600;align-self:center}
.rc .rc-cell{display:flex;flex-direction:column;align-items:center;min-width:44px;border:1px solid var(--ui-stroke-tertiary);border-radius:6px;padding:2px;font-size:11px}
.rc .rc-cell[data-level=outside]{opacity:.35}
.rc .rc-cell[data-level=max]{border-color:var(--ui-accent);color:var(--ui-accent)}
.rc .rc-cell[data-level=off]{border-style:dashed;color:var(--ui-text-tertiary)}
.rc .rc-cell[data-mixed=true]{border-color:var(--ui-warning)}
.rc .rc-cell-h{color:var(--ui-text-tertiary)}
.rc .rc-cell-b button{padding:0 5px;margin:0 1px;font-size:11px}
.rc-tabs{display:flex;flex-wrap:wrap;gap:4px;max-width:880px;margin:0 auto;padding:12px 20px 0;border-bottom:1px solid var(--ui-stroke-secondary);font-size:13px}
.rc-tabs button{border:1px solid transparent;border-bottom:none;border-radius:8px 8px 0 0;background:transparent;color:var(--ui-text-secondary);padding:4px 12px;cursor:pointer}
.rc-tabs button[aria-selected=true]{border-color:var(--ui-stroke-secondary);color:var(--ui-text-primary);background:var(--ui-bg-card);font-weight:600}
.rc-tabs button:focus-visible{outline:2px solid var(--ui-accent)}
.rc-tabs .rc-badge{margin-left:6px;border-radius:999px;padding:0 6px;font-size:11px;border:1px solid var(--ui-danger);color:var(--ui-danger)}
.rc-tabs .rc-v5-off{color:var(--ui-text-tertiary);font-size:12px;align-self:center;margin-left:auto}
.rc .rc-form{display:grid;grid-template-columns:max-content minmax(0,1fr);gap:6px 10px;align-items:center;margin:8px 0}
.rc .rc-form input,.rc .rc-form select,.rc textarea{min-width:0;width:100%;box-sizing:border-box;background:var(--ui-bg-input);color:var(--ui-text-primary);border:1px solid var(--ui-stroke-secondary);border-radius:6px;padding:4px 6px;font:inherit}
.rc textarea{min-height:220px}
.rc pre.rc-notes{white-space:pre-wrap;overflow-wrap:anywhere;max-height:320px;overflow:auto;border:1px solid var(--ui-stroke-tertiary);border-radius:6px;padding:8px;font-size:12px}
.rc .rc-goal{display:block;width:100%;text-align:left;background:transparent;border:1px solid var(--ui-stroke-tertiary);border-radius:8px;padding:8px 10px;margin:6px 0;color:var(--ui-text-primary);cursor:pointer}
.rc .rc-goal[data-open=true]{border-color:var(--ui-accent)}
.rc .rc-job[data-red=true]{color:var(--ui-danger)}
.rc table.rc-table{border-collapse:collapse;width:100%;font-size:12px}
.rc table.rc-table td,.rc table.rc-table th{text-align:left;padding:3px 6px;border-bottom:1px solid var(--ui-stroke-tertiary)}

/* Quiet wayfinding. Text follows the host ink even when a skin has pale accents. */
.rc-shell{container:rcpane / inline-size;--rc-blue:var(--ui-blue,var(--ui-accent));--rc-green:var(--ui-green,var(--ui-success));--rc-amber:var(--ui-orange,var(--ui-warning));--rc-plum:var(--ui-purple,var(--ui-accent));--rc-red:var(--ui-red,var(--ui-danger));--rc-hue:var(--rc-blue);overflow-wrap:anywhere}
/* The host theme defines no --ui-danger / --ui-warning (and --ui-success only in one scope): inside the shell every tone takes the shell's own hues. */
.rc-shell .rc{--ui-danger:var(--rc-red);--ui-warning:var(--rc-amber)}
.rc-shell .rc .rc-chip[data-tone=ok]{border-color:var(--rc-green);color:var(--rc-green)}
.rc-shell .rc .rc-msg[data-tone=ok]{border-color:var(--rc-green)}
.rc-shell .rc .rc-pill[data-tone=ok]{--ink:var(--rc-green)}
.rc-shell [data-section=helps],.rc-shell[data-view=helps]{--rc-hue:var(--rc-green)}
.rc-shell[data-view=helps][data-sub=routines]{--rc-hue:var(--rc-amber)}
.rc-shell[data-view=helps][data-sub=prep]{--rc-hue:var(--rc-blue)}
.rc-shell [data-section=style],.rc-shell[data-view=style]{--rc-hue:var(--rc-plum)}
.rc-shell [data-section=setup],.rc-shell[data-view=setup]{--rc-hue:var(--ui-cyan,var(--ui-accent))}
.rc-shell [data-section=home],.rc-shell [data-section=schedule]{--rc-hue:var(--rc-blue)}
.rc-shell .rc-tabs{display:grid;grid-auto-flow:column;grid-auto-columns:minmax(0,1fr);border:none;gap:4px;padding:14px 20px 0}
.rc-shell .rc-tabs button{display:flex;position:relative;align-items:center;justify-content:center;gap:7px;font:inherit;font-size:14px;min-height:44px;padding:6px 2px;border:0;border-radius:9px;font-weight:500;color:var(--ui-text-secondary)}
.rc-shell .rc-icon{flex:none;color:color-mix(in srgb,var(--rc-hue) 80%,var(--ui-text-primary))}
.rc-shell .rc-tabs button:hover,.rc-shell .rc button:not(:disabled):hover{background-color:color-mix(in srgb,var(--rc-hue) 7%,transparent);color:var(--ui-text-primary)}
.rc-shell .rc-tabs button[aria-selected=true]{font-weight:650;background:color-mix(in srgb,var(--rc-hue) 13%,transparent);color:var(--ui-text-primary);box-shadow:inset 0 -2px color-mix(in srgb,var(--rc-hue) 80%,var(--ui-text-primary))}
.rc-shell .rc-tabs .rc-badge{display:inline-grid;place-items:center;min-width:17px;height:17px;padding:0 4px;margin:0;background:color-mix(in srgb,var(--rc-red) 15%,transparent);border:none;font-weight:650;color:color-mix(in srgb,var(--rc-red) 45%,var(--ui-text-primary))}
.rc-shell .rc{font-size:14px;line-height:1.48}
.rc-shell .rc h1{font-size:20px;letter-spacing:-.025em}
.rc-shell .rc h2{font-size:16px;line-height:1.35;letter-spacing:-.012em}
.rc-shell .rc .rc-head{margin-bottom:14px;gap:10px}
.rc-shell .rc-head>.rc-chip:first-of-type{border:none;margin-left:auto;padding-right:0;color:var(--ui-text-secondary)}
.rc-shell .rc-card{border-radius:12px;padding:16px 18px}
.rc-shell .rc-card>h2:first-child{display:flex;align-items:center;gap:9px}
.rc-shell .rc-card>h2:first-child:before{content:'';width:4px;height:16px;flex:none;background:var(--rc-hue);border-radius:3px}
.rc-shell .rc-card[aria-label='When is Ruby on']{--rc-hue:var(--rc-plum)}
.rc-shell .rc-card[aria-label='Just for now']{--rc-hue:var(--rc-amber)}
.rc-shell .rc-card[aria-label='How closely']{background:color-mix(in srgb,var(--rc-blue) 4%,var(--ui-bg-card))}
.rc-shell .rc .rc-note{border-color:var(--rc-hue);background:color-mix(in srgb,var(--rc-hue) 5%,transparent);border-radius:0 7px 7px 0;margin:6px 0;padding:9px 12px}
.rc-shell .rc .rc-muted{font-size:13px;line-height:1.5}
.rc-shell .rc .rc-chip[data-tone],.rc-shell .rc-state{--ink:var(--ui-text-secondary);display:inline-flex;align-items:center;gap:6px;font-size:12px;font-weight:550;padding:3px 9px;border:0;border-radius:7px;background:color-mix(in srgb,var(--ink) 12%,transparent);color:color-mix(in srgb,var(--ink) 38%,var(--ui-text-primary))}
.rc-shell .rc [data-tone=ok]:is(.rc-chip,.rc-state){--ink:var(--rc-green)}
.rc-shell .rc [data-tone=warn]:is(.rc-chip,.rc-state){--ink:var(--rc-amber)}
.rc-shell .rc [data-tone=bad]:is(.rc-chip,.rc-state){--ink:var(--rc-red)}
.rc-shell .rc .rc-goal{display:grid;grid-template-columns:auto minmax(0,1fr);align-items:center;gap:12px;border-radius:10px;margin:10px 0 0;padding:12px;background:var(--ui-bg-editor);--rc-hue:var(--rc-blue)}
.rc-shell .rc-goal[data-category=health]{--rc-hue:var(--rc-green)}
.rc-shell .rc-goal[data-category=interests]{--rc-hue:var(--rc-plum)}
.rc-shell .rc .rc-goal[data-open=true]{border-color:var(--rc-hue);background:color-mix(in srgb,var(--rc-hue) 8%,transparent)}
.rc-shell .rc-mark{display:grid;place-items:center;width:36px;height:36px;border-radius:10px;background:color-mix(in srgb,var(--rc-hue) 12%,transparent)}
.rc-shell .rc-goal .rc-row{justify-content:space-between;margin:0 0 4px;gap:5px}
.rc-shell .rc-goal strong{font-size:15px;font-weight:620}
.rc-shell .rc .rc-form{gap:10px 14px}
.rc-shell .rc-form input,.rc-shell .rc-form select{min-height:34px}
.rc-shell .rc button[data-kind=primary],.rc-shell .rc-idea button{color:color-mix(in srgb,var(--rc-hue) 35%,var(--ui-text-primary));border-color:color-mix(in srgb,var(--rc-hue) 38%,var(--ui-stroke-secondary));background:color-mix(in srgb,var(--rc-hue) 9%,transparent)}
.rc-shell .rc-idea{display:flex;flex-direction:column;gap:6px}
.rc-shell .rc-idea p,.rc-shell .rc-idea>h2{margin:0}
.rc-shell .rc-idea summary{cursor:pointer;font-size:13px;font-weight:550;color:var(--ui-text-secondary);padding:5px 0;list-style:revert}
.rc-shell .rc-idea summary:focus-visible{outline:2px solid var(--ui-text-primary);outline-offset:2px}
.rc-shell .rc-idea details{margin:0 0 8px}.rc-shell .rc-idea details p{margin:6px 0}
.rc-shell .rc .rc-form input,.rc-shell .rc .rc-form select,.rc-shell .rc textarea{background:var(--ui-bg-editor);padding:7px 9px;color:var(--ui-text-primary)}
.rc-shell .rc :is(input,textarea)::placeholder{color:var(--ui-text-secondary);opacity:1}
.rc-shell .rc-tabs .rc-badge{color:var(--ui-text-primary);background:color-mix(in srgb,var(--rc-red) 24%,transparent)}
.rc-shell .rc-tabs .rc-badge[data-tone=ok]{background:color-mix(in srgb,var(--rc-green) 24%,transparent)}
.rc-shell .rc-idea>button{align-self:start;margin-top:auto}
.rc-shell .rc-idea>p:last-of-type{margin-bottom:6px}
.rc-shell .rc .rc-job[data-red=true]{color:var(--ui-text-primary);background:color-mix(in srgb,var(--rc-red) 5%,transparent)}
.rc-shell .rc table.rc-table td{padding:10px 6px;font-size:13px;font-variant-numeric:tabular-nums}
.rc-shell .rc table.rc-table td:first-child{font-weight:600}
.rc-shell :is(button,input,textarea,select):focus-visible{outline:2px solid var(--ui-text-primary);outline-offset:2px}
@container rcpane (min-width:720px){.rc-shell[data-view=helps][data-sub=routines] .rc-grid{grid-template-columns:repeat(2,minmax(0,1fr))}}
/* Ideas engine v1: calm amber, host ink for text; tints only. */
.rc-shell .rc-ideas{align-items:start}
.rc-shell .rc-ideas>.rc-card{background:color-mix(in srgb,var(--rc-hue) 3%,var(--ui-bg-editor));border-color:color-mix(in srgb,var(--rc-hue) 14%,var(--ui-stroke-secondary))}
.rc-shell .rc-ideas>.rc-section-title{margin:10px 0 -2px;font-size:13px;font-weight:600;letter-spacing:.01em;color:var(--ui-text-secondary)}
.rc-shell .rc-ideas>.rc-ideas-hero{background:color-mix(in srgb,var(--rc-hue) 10%,var(--ui-bg-editor));border-color:color-mix(in srgb,var(--rc-hue) 26%,var(--ui-stroke-secondary));padding:20px 22px}
.rc-shell .rc .rc-ideas-hero>h2:first-child{font-size:19px;letter-spacing:-.02em;margin-bottom:6px}
.rc-shell .rc .rc-ideas-hero>h2:first-child:before{height:20px}
.rc-shell .rc-ideas-hero p{margin:0;max-width:62ch}
.rc-shell .rc-cap{margin:2px 0;padding:8px 10px;border-radius:8px;background:color-mix(in srgb,var(--rc-hue) 8%,var(--ui-bg-editor));color:var(--ui-text-primary);font-size:13px}
.rc-shell .rc-cap strong{font-weight:600}
.rc-shell .rc-routine{display:flex;flex-direction:column;gap:8px}
.rc-shell .rc-ideas>.rc-routine[data-enabled=false]{background:var(--ui-bg-editor);border-style:dashed}
.rc-shell .rc-routine-top{display:grid;grid-template-columns:auto minmax(0,1fr) auto;align-items:center;gap:10px}
.rc-shell .rc-routine-id h3{margin:0;font-size:15px;font-weight:620}
.rc-shell .rc-routine-id p{margin:0}
.rc-shell .rc-routine[data-enabled=false] .rc-mark{filter:grayscale(1);opacity:.7}
.rc-shell .rc-sched{margin:0;font-weight:600;font-variant-numeric:tabular-nums;color:var(--ui-text-primary)}
.rc-shell .rc-quote{margin:0;padding:2px 0 2px 10px;border-left:2px solid var(--ui-stroke-secondary);color:var(--ui-text-secondary);white-space:pre-wrap}
.rc-shell .rc-result{border-radius:9px;padding:9px 12px;background:var(--ui-bg-editor);border:1px solid color-mix(in srgb,var(--rc-hue) 18%,var(--ui-stroke-tertiary))}
.rc-shell .rc-result p{margin:0}
.rc-shell .rc-result-head{font-size:12px;font-weight:600;color:var(--ui-text-secondary);margin-bottom:3px!important}
.rc-shell .rc-result-body{white-space:pre-wrap;max-height:180px;overflow:auto}
.rc-shell .rc-actions{margin:2px 0 0}
.rc-shell .rc-routine-form{display:flex;flex-direction:column;gap:6px;margin-top:4px}
.rc-shell .rc-routine-form p{margin:0}
.rc-shell .rc textarea.rc-short{min-height:64px;resize:vertical}
.rc-shell .rc-days{margin:0;flex-wrap:nowrap}.rc-shell .rc-days select{flex:1 1 0}
.rc-shell .rc-review{display:flex;flex-direction:column;gap:6px;margin-top:4px;padding:12px 14px;border-radius:10px;border:1px solid color-mix(in srgb,var(--rc-hue) 45%,var(--ui-stroke-secondary));background:color-mix(in srgb,var(--rc-hue) 8%,var(--ui-bg-editor))}
.rc-shell .rc-review:focus{outline:none}.rc-shell .rc-review:focus-visible{outline:2px solid var(--ui-text-primary);outline-offset:2px}
.rc-shell .rc-review p,.rc-shell .rc-review ul{margin:0}
.rc-shell .rc-review-head{font-weight:650;font-size:14px}
.rc-shell .rc-review .rc-sched{display:inline-block;align-self:start;padding:3px 9px;border-radius:7px;background:color-mix(in srgb,var(--rc-hue) 16%,transparent)}
.rc-shell .rc-review button[data-kind=primary]{font-weight:650}
.rc-shell .rc button[data-kind=danger]{color:color-mix(in srgb,var(--rc-red) 55%,var(--ui-text-primary));border-color:color-mix(in srgb,var(--rc-red) 40%,var(--ui-stroke-secondary))}
.rc-shell .rc-chat-only .rc-chat-idea{padding:8px 0;border-top:1px solid var(--ui-stroke-tertiary);display:flex;flex-direction:column;gap:4px;align-items:start}
.rc-shell .rc-chat-only .rc-chat-idea .rc-row{margin:0;gap:4px 10px}
.rc-shell .rc-chat-only .rc-note{margin:2px 0 0;align-self:stretch}
@container rcpane (max-width:610px){
.rc-shell .rc-tabs{padding:8px 6px 0;gap:2px}.rc-shell .rc-tabs button{flex-direction:column;gap:4px;min-height:56px;font-size:12px}
.rc-shell .rc-tabs .rc-badge{position:absolute;top:1px;right:1px;font-size:10px}
.rc-shell .rc{padding:16px 12px 92px}.rc-shell .rc-card{padding:13px}.rc-shell .rc .rc-goal{align-items:start;gap:9px;padding:10px}.rc-shell .rc-mark{width:28px;height:28px}
.rc-shell .rc .rc-form{grid-template-columns:minmax(0,1fr);gap:5px}.rc-shell .rc .rc-form label{margin-top:4px}
.rc-shell .rc table:has(.rc-job) tr{display:grid;grid-template-columns:1fr 1fr;align-items:center;border-bottom:1px solid var(--ui-stroke-secondary);padding:6px 0}
.rc-shell .rc table:has(.rc-job) td{border:0;padding:4px;font-size:12px}.rc-shell .rc table:has(.rc-job) td:nth-child(2){text-align:right}
.rc-shell .rc-ideas>.rc-ideas-hero{padding:15px 14px}.rc-shell .rc .rc-ideas-hero>h2:first-child{font-size:17px}
.rc-shell .rc-review{padding:10px}.rc-shell .rc-review .rc-row>button,.rc-shell .rc-routine-form .rc-row>button{flex:1 1 100%;min-height:40px}
.rc-shell .rc-actions>button{flex:1 1 0;min-height:36px}}
@media(forced-colors:active){.rc-shell [aria-selected=true]{outline:2px solid Highlight}.rc-shell .rc-icon{color:ButtonText}}
/* Five places (Beta 7). Five tabs share one row at every width (grid-auto-flow:column above): about 74px each in a
   390px pane (icon over a label that may wrap to two lines), about 165px each at 900px. The sub-bar is a flex row. */
.rc-shell .rc-tab-label{min-width:0}
.rc-shell>.rc-v5-off{display:block;box-sizing:border-box;max-width:920px;margin:6px auto 0;padding:0 20px;font-size:12px;color:var(--ui-text-tertiary)}
.rc-shell .rc-subtabs{display:flex;box-sizing:border-box;max-width:920px;margin:12px auto 0;padding:0 20px;font-size:14px}
.rc-shell .rc-subtabs .rc-seg{display:flex;flex:1 1 auto;max-width:520px}
.rc-shell .rc-subtabs .rc-seg button{flex:1 1 0;display:flex;align-items:center;justify-content:center;gap:6px}
.rc-shell .rc-subtabs .rc-badge{display:inline-grid;place-items:center;min-width:17px;height:17px;padding:0 4px;border-radius:999px;font-size:11px;font-weight:650;color:var(--ui-text-primary);background:color-mix(in srgb,var(--rc-green) 24%,transparent)}
/* One frame per place. The settings owner's dock is ordered last and sticks to the bottom of the whole place. */
.rc-shell>.rc-place-head{box-sizing:border-box;max-width:920px;margin:0 auto;padding:20px 20px 0;font-size:14px;line-height:1.48;color:var(--ui-text-primary)}
.rc-shell>.rc-place-head h1{font-size:20px;line-height:1.25;letter-spacing:-.01em;margin:0}
.rc-shell>.rc-place-head p{margin:2px 0 0;color:var(--ui-text-secondary)}
.rc-shell>.rc-place-head~.rc-place>.rc:first-child{padding-top:14px}
@container rcpane (max-width:610px){.rc-shell>.rc-place-head{padding:16px 12px 0}}
.rc-place{min-width:0}
.rc-shell .rc-place{display:flex;flex-direction:column}
.rc-shell .rc-place>.rc{box-sizing:border-box;width:100%;max-width:920px}
.rc-shell .rc-place>.rc:not(.rc-dock){padding-bottom:20px}
.rc-shell .rc-place>.rc+.rc:not(.rc-dock){padding-top:0}
.rc.rc-dock{position:sticky;bottom:0;z-index:2;order:1;padding:0 20px;background:var(--ui-bg-editor)}
.rc.rc-dock:empty{display:none}
.rc.rc-dock .rc-bar{position:static;margin-top:0}
.rc.rc-dock>.rc-msg,.rc.rc-dock>.rc-confirm{margin:8px 0}
.rc.rc-dock>.rc-unsaved{margin:8px 0}
.rc-shell .rc-place>.rc.rc-dock{padding:0 20px}
@container rcpane (max-width:610px){
.rc-shell .rc-tabs button{text-align:center;line-height:1.15}
.rc-shell .rc-subtabs{padding:0 12px;font-size:13px}.rc-shell .rc-subtabs .rc-seg{max-width:none}.rc-shell .rc-subtabs .rc-seg button{padding:6px 4px}
.rc-shell .rc-place>.rc.rc-dock{padding:0 12px}}

/* Shared kit (uiSwitch, uiSegmented, uiPill, uiOptionCards, uiConfirm, uiDock). Host theme variables only. */
.rc .rc-switch{display:inline-flex;align-items:center;flex:none;box-sizing:border-box;width:44px;height:26px;padding:3px;border:1px solid var(--ui-stroke-secondary);border-radius:13px;background:color-mix(in srgb,var(--ui-text-secondary) 22%,transparent);cursor:pointer;transition:background-color .15s}
.rc .rc-switch:before{content:'';box-sizing:border-box;width:18px;height:18px;border-radius:50%;background:var(--ui-bg-card);border:1px solid var(--ui-stroke-secondary);transition:transform .15s}
.rc .rc-switch[aria-checked=true]{background:var(--ui-accent);border-color:var(--ui-accent)}
.rc .rc-switch[aria-checked=true]:before{transform:translateX(18px)}
.rc .rc-switch-row{display:flex;gap:12px;align-items:flex-start;padding:10px 0;border-top:1px solid var(--ui-stroke-tertiary)}
.rc .rc-switch-row:first-of-type{border-top:0}
.rc .rc-switch-text{flex:1;min-width:0;display:flex;flex-direction:column}
.rc .rc-switch-text strong{font-weight:600}
.rc .rc-switch-text span{font-size:13px;color:var(--ui-text-secondary)}
.rc-seg{display:inline-flex;max-width:100%;border:1px solid var(--ui-stroke-secondary);border-radius:9px;overflow:hidden;background:var(--ui-bg-card)}
.rc-seg button{flex:1 1 auto;min-width:0;min-height:36px;padding:6px 12px;border:0;border-left:1px solid var(--ui-stroke-secondary);border-radius:0;background:transparent;color:var(--ui-text-secondary);font:inherit;font-weight:600;cursor:pointer}
.rc-seg button:first-child{border-left:0}
.rc-seg button:is([aria-pressed=true],[aria-selected=true]){color:var(--ui-text-primary);background:color-mix(in srgb,var(--rc-hue,var(--ui-accent)) 16%,transparent);box-shadow:inset 0 -2px color-mix(in srgb,var(--rc-hue,var(--ui-accent)) 80%,var(--ui-text-primary))}
.rc-seg button:disabled{opacity:.5;cursor:default}
.rc .rc-seg button:hover:not(:disabled){border-color:var(--ui-stroke-secondary)}
.rc-shell .rc-seg button:focus-visible{outline:2px solid var(--ui-text-primary);outline-offset:-2px}
.rc .rc-pill{--ink:var(--rc-hue,var(--ui-accent));display:inline-flex;align-items:center;gap:6px;padding:2px 10px;border-radius:999px;font-size:12px;font-weight:600;white-space:nowrap;background:color-mix(in srgb,var(--ink) 14%,transparent);color:color-mix(in srgb,var(--ink) 40%,var(--ui-text-primary))}
.rc .rc-pill[data-tone=ok]{--ink:var(--ui-success)}
.rc .rc-pill[data-tone=warn]{--ink:var(--ui-warning)}
.rc .rc-pill[data-tone=bad]{--ink:var(--ui-danger)}
.rc .rc-pill[data-tone=none]{--ink:var(--ui-text-secondary)}
.rc .rc-pill button{border:0;border-radius:999px;background:transparent;padding:0 2px;color:inherit;line-height:1}
.rc .rc-pills{display:flex;flex-wrap:wrap;gap:6px;margin:8px 0}
.rc .rc-opts{display:grid;grid-template-columns:repeat(var(--rc-cols,3),minmax(0,1fr));gap:8px;margin:10px 0}
.rc .rc-opt{display:flex;flex-direction:column;align-items:flex-start;gap:4px;min-width:0;padding:12px;text-align:left;border:1px solid var(--ui-stroke-secondary);border-radius:11px;background:var(--ui-bg-card)}
.rc .rc-opt[aria-checked=true]{border-color:color-mix(in srgb,var(--rc-hue,var(--ui-accent)) 70%,var(--ui-stroke-secondary));background:color-mix(in srgb,var(--rc-hue,var(--ui-accent)) 10%,var(--ui-bg-card));box-shadow:inset 0 0 0 1px color-mix(in srgb,var(--rc-hue,var(--ui-accent)) 70%,var(--ui-stroke-secondary))}
.rc .rc-opt-title{font-size:15px;font-weight:600}
.rc .rc-opt-hint{font-size:12.5px;line-height:1.35;color:var(--ui-text-secondary)}
.rc .rc-confirm{--ink:var(--ui-warning);display:flex;flex-direction:column;gap:6px;margin:8px 0;padding:12px 14px;border-radius:10px;border:1px solid color-mix(in srgb,var(--ink) 45%,var(--ui-stroke-secondary));background:color-mix(in srgb,var(--ink) 8%,var(--ui-bg-editor))}
.rc .rc-confirm[data-tone=bad]{--ink:var(--ui-danger)}
.rc .rc-confirm[data-tone=info]{--ink:var(--rc-hue,var(--ui-accent))}
.rc .rc-confirm:focus{outline:none}
.rc .rc-confirm:focus-visible{outline:2px solid var(--ui-text-primary);outline-offset:2px}
.rc .rc-confirm p,.rc .rc-confirm ul,.rc .rc-confirm .rc-row{margin:0}
.rc .rc-confirm-title{font-weight:650}
@container rcpane (max-width:610px){
.rc-shell .rc .rc-opts{grid-template-columns:minmax(0,1fr)}.rc-shell .rc .rc-opt{flex-direction:row;align-items:center;gap:10px}.rc-shell .rc .rc-opt-hint{flex:1}
.rc-shell .rc-seg{display:flex}.rc-shell .rc-seg button{flex:1 1 0;padding:6px}}
@media(prefers-reduced-motion:reduce){.rc .rc-switch,.rc .rc-switch:before{transition:none}}
/* Wave-2 lanes: add CSS only under your own marker, so the three lanes merge without conflicts. */
/* lane:a */
.rc .rc-lab{overflow-wrap:anywhere}
.rc .rc-lab :is(input[type=text],textarea){display:block;box-sizing:border-box;width:100%;margin:6px 0;padding:8px;background:var(--ui-bg-elevated);color:var(--ui-text-primary);border:1px solid var(--ui-stroke-secondary);border-radius:6px;font:inherit;font-size:14px}
.rc .rc-lab label{min-width:0}
.rc .rc-lab summary{cursor:pointer;padding:6px 0}
.rc .rc-lab button{white-space:normal;min-height:32px}
.rc .rc-lab :focus-visible{outline:2px solid var(--ui-accent);outline-offset:2px}
.rc .rc-v4{display:flex;flex-direction:column;gap:12px}
.rc .rc-v4>.rc-msg{margin:0}
.rc .rc-v4 .rc-grid>:only-child{grid-column:1/-1}
.rc .rc-intro{margin:2px 0 4px}
.rc .rc-title{font-size:20px;line-height:1.25;letter-spacing:-.01em;margin:0}
.rc .rc-lead{margin:2px 0 0;color:var(--ui-text-secondary)}
.rc .rc-sub{margin:0 0 8px;color:var(--ui-text-secondary)}
.rc .rc-sp{flex:1 1 0}
.rc .rc-card h3{font-size:14px;font-weight:600;margin:16px 0 6px}
.rc .rc-a-ic{flex:none}
.rc-shell .rc-card[data-rc=right-now]{--rc-hue:var(--rc-amber)}
.rc button.rc-link{border:0;border-radius:6px;background:transparent;padding:2px 4px;font-weight:600;text-decoration:underline;text-underline-offset:2px;color:color-mix(in srgb,var(--rc-hue,var(--ui-accent)) 55%,var(--ui-text-primary))}
.rc button.rc-big{display:inline-flex;align-items:center;justify-content:center;gap:8px;min-height:44px;padding:9px 18px;font-size:15px;font-weight:600}
.rc .rc-linked{position:relative}
.rc .rc-card-link{position:absolute;top:14px;right:14px}
.rc .rc-hero{--ink:var(--rc-green,var(--ui-green,var(--ui-success)));display:grid;grid-template-columns:minmax(0,1fr) auto;gap:12px 20px;align-items:center;padding:20px;border-color:color-mix(in srgb,var(--ink) 40%,var(--ui-stroke-secondary));background:linear-gradient(180deg,color-mix(in srgb,var(--ink) 12%,var(--ui-bg-card)),var(--ui-bg-card) 70%)}
.rc .rc-hero[data-state=held]{--ink:var(--rc-amber,var(--ui-orange,var(--ui-warning)))}
.rc .rc-hero[data-state=off]{--ink:var(--ui-text-secondary);border-color:var(--ui-stroke-secondary);background:var(--ui-bg-card)}
.rc .rc-hero h2{display:flex;align-items:center;gap:10px;margin:0;font-size:22px;line-height:1.2;letter-spacing:-.015em}
.rc .rc-dot{flex:none;width:11px;height:11px;border-radius:50%;background:var(--ink)}
.rc .rc-hero-sub{margin:6px 0 0;font-size:16px}
.rc .rc-hero .rc-muted{margin:8px 0 0}
.rc .rc-facts{display:flex;flex-wrap:wrap;gap:4px 18px;margin:10px 0 0;padding:0;list-style:none;color:var(--ui-text-secondary)}
.rc .rc-acts{display:flex;flex-direction:column;gap:8px;align-items:stretch;min-width:170px}
.rc .rc-acts:empty{display:none}
.rc .rc-hero>.rc-ask,.rc .rc-hero>.rc-confirm{grid-column:1/-1;margin:0}
.rc .rc-ask{display:flex;flex-wrap:wrap;align-items:center;gap:8px;margin:10px 0 0;padding:10px 12px;border:1px solid var(--ui-stroke-secondary);border-radius:10px;background:var(--ui-bg-card)}
.rc .rc-ask:focus{outline:none}
.rc .rc-ask:focus-visible{outline:2px solid var(--ui-text-primary);outline-offset:2px}
.rc .rc-picks{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px;margin:10px 0 0}
.rc button.rc-pick{display:flex;align-items:center;gap:12px;min-width:0;padding:12px 14px;text-align:left;border-radius:11px;background:var(--ui-bg-card)}
.rc button.rc-pick[aria-pressed=true]{border-color:color-mix(in srgb,var(--rc-hue,var(--ui-accent)) 70%,var(--ui-stroke-secondary));background:color-mix(in srgb,var(--rc-hue,var(--ui-accent)) 10%,var(--ui-bg-card))}
.rc .rc-pick-text{display:flex;flex-direction:column;min-width:0}
.rc .rc-pick-text strong{font-weight:600}
.rc .rc-pick-text span{font-size:13px;color:var(--ui-text-secondary)}
.rc details.rc-more{margin-top:10px}
.rc details.rc-more>summary{cursor:pointer;font-weight:600;color:color-mix(in srgb,var(--rc-hue,var(--ui-accent)) 55%,var(--ui-text-primary))}
.rc details.rc-more p{margin:6px 0 0;color:var(--ui-text-secondary)}
.rc .rc-wk{margin-top:10px}
.rc .rc-wk[data-now=true]{margin-top:26px}
.rc .rc-wk-row,.rc .rc-wk-axis{display:grid;grid-template-columns:62px minmax(0,1fr);gap:10px;align-items:center;margin-bottom:6px}
.rc .rc-wk-label{font-size:13px;font-weight:600;white-space:nowrap}
.rc .rc-wk-bar{position:relative;height:32px}
.rc .rc-wk-segs{display:flex;box-sizing:border-box;height:100%;overflow:hidden;border:1px solid var(--ui-stroke-secondary);border-radius:8px}
.rc .rc-wk-seg{display:grid;place-items:center;min-width:0;overflow:hidden;white-space:nowrap;font-size:12px;font-weight:600;color:var(--ui-text-primary);box-shadow:inset -1px 0 color-mix(in srgb,var(--ui-text-primary) 22%,transparent)}
.rc .rc-wk-seg:last-child{box-shadow:none}
.rc :is(.rc-wk-seg,.rc-legend i)[data-level=quiet]{background:color-mix(in srgb,var(--rc-hue,var(--ui-accent)) 10%,var(--ui-bg-card))}
.rc :is(.rc-wk-seg,.rc-legend i)[data-level=balanced]{background:color-mix(in srgb,var(--rc-hue,var(--ui-accent)) 20%,var(--ui-bg-card))}
.rc :is(.rc-wk-seg,.rc-legend i):is([data-level=active],[data-level=current],[data-level=custom]){background:color-mix(in srgb,var(--rc-hue,var(--ui-accent)) 32%,var(--ui-bg-card))}
.rc :is(.rc-wk-seg,.rc-legend i)[data-level=close]{background:color-mix(in srgb,var(--rc-hue,var(--ui-accent)) 44%,var(--ui-bg-card))}
.rc :is(.rc-wk-seg,.rc-legend i)[data-level=max]{background:color-mix(in srgb,var(--rc-hue,var(--ui-accent)) 56%,var(--ui-bg-card))}
.rc :is(.rc-wk-seg,.rc-legend i)[data-level=off]{color:var(--ui-text-secondary);background:repeating-linear-gradient(135deg,transparent 0 5px,var(--ui-stroke-secondary) 5px 6px)}
.rc .rc-wk-now{position:absolute;top:-3px;bottom:-3px;width:2px;border-radius:1px;background:var(--ui-text-primary)}
.rc .rc-wk-now span{position:absolute;top:-17px;left:1px;transform:translateX(-50%);white-space:nowrap;overflow-wrap:normal;font-size:11px;font-weight:700}
.rc .rc-wk-axis{margin:0;font-size:11.5px;color:var(--ui-text-secondary)}
.rc .rc-wk-ticks{position:relative;height:18px}
.rc .rc-wk-ticks span{position:absolute;top:2px;transform:translateX(-50%);white-space:nowrap}
.rc .rc-wk-ticks span:first-child{transform:none}
.rc .rc-wk-ticks span:last-child{transform:translateX(-100%)}
.rc .rc-legend{display:flex;flex-wrap:wrap;gap:6px 12px;margin:10px 0 0;padding:0;list-style:none;font-size:12.5px;color:var(--ui-text-secondary)}
.rc .rc-legend i{display:inline-block;width:14px;height:14px;margin-right:5px;vertical-align:-2px;border-radius:4px;border:1px solid var(--ui-stroke-secondary)}
.rc .rc-lvl-bars{display:flex;gap:3px;align-items:flex-end;height:18px;order:-1;flex:none}
.rc .rc-lvl-bars i{width:5px;border-radius:2px;background:var(--ui-stroke-secondary)}
.rc .rc-lvl-bars i[data-on=true]{background:color-mix(in srgb,var(--rc-hue,var(--ui-accent)) 75%,var(--ui-text-primary))}
.rc .rc-plain{margin:8px 0 0;padding:10px 12px;border-radius:10px;font-size:15px;background:color-mix(in srgb,var(--ui-text-secondary) 9%,transparent)}
.rc .rc-hrow{display:grid;grid-template-columns:auto 92px minmax(0,1fr);gap:10px;align-items:center;padding:8px 0;border-top:1px solid var(--ui-stroke-tertiary)}
.rc .rc-hrow:first-child{border-top:0}
.rc .rc-hrow .rc-row{margin:0}
.rc .rc-hrow select,.rc .rc-builder select,.rc .rc-switch-row select{min-height:34px}
.rc .rc-hrows+.rc-switch-row{border-top:1px solid var(--ui-stroke-tertiary)}
.rc .rc-hours-foot{margin:8px 0 0}
.rc .rc-builder{display:flex;flex-wrap:wrap;align-items:center;gap:8px;margin-top:10px;padding:10px 12px;border-radius:10px;background:color-mix(in srgb,var(--ui-text-secondary) 9%,transparent)}
.rc .rc-bubble{align-self:stretch;margin-top:4px;padding:8px 10px;border-radius:12px 12px 12px 3px;font-size:13.5px;line-height:1.4;color:var(--ui-text-primary);background:color-mix(in srgb,var(--ui-text-secondary) 11%,transparent)}
.rc .rc-switch-row select{flex:none;max-width:45%}
.rc .rc-switch-row{align-items:center}
.rc ul.rc-foryou{list-style:none;margin:8px 0 0;padding:0}
.rc ul.rc-foryou li{display:flex;flex-wrap:wrap;align-items:center;gap:10px;padding:9px 0;border-top:1px solid var(--ui-stroke-tertiary)}
.rc ul.rc-foryou li:first-child{border-top:0}
.rc .rc-foryou-text{flex:1 1 0;min-width:120px}
.rc .rc-fold>details>summary{display:flex;align-items:center;gap:9px;cursor:pointer;list-style:none}
.rc .rc-fold>details>summary::-webkit-details-marker{display:none}
.rc .rc-fold>details>summary:before{content:'';flex:none;width:4px;height:16px;border-radius:3px;background:var(--rc-hue,var(--ui-accent))}
.rc .rc-fold>details>summary:after{content:'+';margin-left:auto;font-size:18px;font-weight:600;color:var(--ui-text-secondary)}
.rc .rc-fold>details[open]>summary:after{content:'\\2212'}
.rc .rc-fold h2{margin:0}
.rc .rc-fold p{margin:8px 0 0}
.rc .rc-save{display:flex;flex-wrap:wrap;align-items:center;gap:10px 14px;box-sizing:border-box;margin:8px 0 12px;padding:12px 14px;border-radius:12px;border:1px solid color-mix(in srgb,var(--ui-accent) 60%,var(--ui-stroke-secondary));background:var(--ui-bg-card);box-shadow:0 6px 22px color-mix(in srgb,var(--ui-text-primary) 14%,transparent)}
.rc .rc-save[data-state=refused]{border-color:var(--rc-red,var(--ui-red,var(--ui-danger)))}
.rc .rc-save-text{flex:1 1 260px;min-width:0;max-height:38vh;overflow:auto}
.rc .rc-save-text p,.rc .rc-save-text ul{margin:2px 0 0}
.rc .rc-save-text .rc-msg{margin:6px 0 0}
.rc .rc-save-title{font-weight:650}
.rc :is(.rc-v4,.rc-save)>.rc-msg[data-tone=ok],.rc.rc-dock>.rc-msg[data-tone=ok],.rc .rc-save-text>.rc-msg[data-tone=ok]{border-color:var(--rc-green,var(--ui-green,var(--ui-success)))}
.rc .rc-v4>.rc-msg[data-tone=warn],.rc.rc-dock>.rc-msg[data-tone=warn]{border-color:var(--rc-amber,var(--ui-orange,var(--ui-warning)))}
.rc .rc-v4>.rc-msg[data-tone=bad],.rc.rc-dock>.rc-msg[data-tone=bad],.rc .rc-save-text>.rc-msg[data-tone=bad]{border-color:var(--rc-red,var(--ui-red,var(--ui-danger)))}
.rc .rc-hero>.rc-confirm{--ink:var(--rc-amber,var(--ui-orange,var(--ui-warning)))}
.rc .rc-foryou .rc-pill[data-tone=ok]{--ink:var(--rc-green,var(--ui-green,var(--ui-success)))}
.rc .rc-foryou .rc-pill[data-tone=warn]{--ink:var(--rc-amber,var(--ui-orange,var(--ui-warning)))}
.rc .rc-foryou .rc-pill[data-tone=bad]{--ink:var(--rc-red,var(--ui-red,var(--ui-danger)))}
.rc .rc-save-btns{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin-left:auto}
@container rcpane (max-width:610px){
.rc-shell .rc .rc-hero{grid-template-columns:minmax(0,1fr);padding:16px 14px}.rc-shell .rc .rc-hero h2{font-size:20px}
.rc-shell .rc .rc-picks{grid-template-columns:minmax(0,1fr)}
.rc-shell .rc .rc-hrow{grid-template-columns:auto minmax(0,1fr)}.rc-shell .rc .rc-hrow>.rc-times{grid-column:1/-1}
.rc-shell .rc .rc-wk-row,.rc-shell .rc .rc-wk-axis{grid-template-columns:44px minmax(0,1fr);gap:6px}.rc-shell .rc .rc-wk-label{font-size:12px}.rc-shell .rc .rc-wk-seg{font-size:10.5px}
.rc-shell .rc .rc-wk-ticks span[data-tick='1']{display:none}
.rc-shell .rc .rc-switch-row select{max-width:50%}
.rc-shell .rc .rc-save{gap:8px;padding:10px 12px}.rc-shell .rc .rc-save-text{flex:1 0 100%;max-height:26vh;font-size:13px}.rc-shell .rc .rc-save-btns{flex:1 0 100%}.rc-shell .rc .rc-save-btns button{flex:1 1 0}}
/* Repair wave (ra), appended. The Save bar: compact at rest; "See what will change" scrolls inside the bar (capped at
   half the pane, --rc-save-max is set from the pane's height); controls in the place keep clear of the bar. */
.rc .rc-save{flex-direction:column;flex-wrap:nowrap;align-items:stretch;gap:6px;margin:6px 0 10px;padding:8px 12px 8px 14px;max-height:var(--rc-save-max,50vh);overflow:hidden}
.rc .rc-save-top{display:flex;align-items:center;gap:8px 14px;flex:none;min-width:0}
.rc .rc-save-text{flex:1 1 0;max-height:none;overflow:visible}
.rc .rc-save-text p{margin:0}
.rc .rc-save-line{display:flex;flex-wrap:wrap;align-items:baseline;gap:0 10px}
.rc .rc-save-first{min-width:0}
.rc .rc-save-first:has(+.rc-save-first):after{content:'\\00b7';margin-left:10px;color:var(--ui-text-tertiary)}
.rc .rc-save-count{white-space:nowrap;color:var(--ui-text-secondary)}
.rc .rc-save-state{display:flex;flex-wrap:wrap;align-items:baseline;gap:0 10px;font-size:13px;color:var(--ui-text-secondary)}
.rc .rc-save-btns{flex:none;margin-left:0}
.rc .rc-save button.rc-big{min-height:38px;padding:6px 18px}
.rc .rc-save>.rc-msg,.rc .rc-save>.rc-save-note{flex:none;margin:0}
.rc .rc-save-detail{flex:0 1 auto;min-height:0;overflow:auto;padding:8px 0 2px;border-top:1px solid var(--ui-stroke-tertiary)}
.rc .rc-save-detail[hidden]{display:none}
.rc .rc-save-detail p,.rc .rc-save-detail ul{margin:2px 0 0}
.rc .rc-save-detail:focus-visible{outline:2px solid var(--ui-text-primary);outline-offset:-2px}
.rc details.rc-code{margin-top:4px}
.rc details.rc-code>summary{font-size:12px;font-weight:500;color:var(--ui-text-secondary)}
.rc details.rc-code p{margin:2px 0 0;font-size:12px}
.rc-place:has(>.rc-dock>.rc-save)>:not(.rc-dock) :is(button,select,input,textarea,summary,a[href],[tabindex]){scroll-margin-bottom:112px}
@container rcpane (max-width:610px){
.rc-shell .rc .rc-save{gap:6px;padding:8px 10px}.rc-shell .rc .rc-save-top{flex-wrap:wrap}.rc-shell .rc .rc-save-text{max-height:none}
.rc-shell .rc-place:has(>.rc-dock>.rc-save)>:not(.rc-dock) :is(button,select,input,textarea,summary,a[href],[tabindex]){scroll-margin-bottom:168px}
.rc-shell .rc :is([data-rc=opts-tone],[data-rc=opts-check-in-style]) .rc-opt{flex-direction:column;align-items:stretch;gap:4px}
.rc-shell .rc :is([data-rc=opts-tone],[data-rc=opts-check-in-style]) .rc-opt-hint{flex:none}}
/* One disclosure style for a collapsed card (also used by Connections' "Good to know"):
   e('details', { className: 'rc-card rc-fold' }, e('summary', null, e('h2', null, title)), ...body) */
.rc details.rc-fold>summary{display:flex;align-items:center;gap:9px;cursor:pointer;list-style:none;border-radius:6px}
.rc details.rc-fold>summary::-webkit-details-marker{display:none}
.rc details.rc-fold>summary:before{content:'';flex:none;width:4px;height:16px;border-radius:3px;background:var(--rc-hue,var(--ui-accent))}
.rc details.rc-fold>summary:after{content:'+';margin-left:auto;font-size:18px;font-weight:600;line-height:1;color:var(--ui-text-secondary)}
.rc details.rc-fold[open]>summary:after{content:'\\2212'}
.rc details.rc-fold>summary h2{margin:0}
.rc details.rc-fold[open]>summary{margin-bottom:8px}
.rc details.rc-fold>summary:focus-visible{outline:2px solid var(--ui-text-primary);outline-offset:2px}
.rc details.rc-fold>:not(summary){margin-top:8px;margin-bottom:0}
/* The hero's colour comes from its own ink only (green on, amber paused or held), over the pane, not over the card tint. */
.rc .rc-hero{border-color:color-mix(in srgb,var(--ink) 50%,transparent);background:linear-gradient(180deg,color-mix(in srgb,var(--ink) 15%,transparent),color-mix(in srgb,var(--ink) 4%,transparent) 70%)}
.rc [data-rc=rules] .rc-pill{padding-right:3px}
.rc [data-rc=rules] .rc-pill button{display:inline-grid;place-items:center;min-width:24px;min-height:24px;font-size:15px;cursor:pointer}
.rc [data-rc=rules] .rc-pill button:disabled{cursor:default}
.rc .rc-note>details.rc-code,.rc .rc-msg>details.rc-code{margin-top:4px}
.rc [data-rc=settings]:focus,.rc [data-rc=settings]:focus-visible,.rc .rc-save:focus,.rc .rc-dock .rc-msg:focus{outline:none}
.rc .rc-save:focus-visible,.rc .rc-dock .rc-msg:focus-visible{outline:2px solid var(--ui-text-primary);outline-offset:2px}
/* lane:b */
.rc .rc-b-top{display:flex;flex-wrap:wrap;align-items:center;gap:6px 12px;margin:0 0 6px}
.rc .rc-b-top>h2{margin:0;flex:1 1 auto;display:flex;align-items:center;gap:9px}
.rc-shell .rc .rc-b-top>h2:before{content:'';width:4px;height:16px;flex:none;background:var(--rc-hue);border-radius:3px}
.rc :is(.rc-b-goal-body,[data-rc=topics],[data-rc=health]) h3{font-size:14px;font-weight:600;margin:14px 0 6px}
.rc .rc-b-add{display:flex;flex-wrap:wrap;align-items:center;gap:8px;margin:6px 0}
.rc .rc-b-add :is(input,select){min-width:0;box-sizing:border-box;min-height:34px;padding:6px 9px;border:1px solid var(--ui-stroke-secondary);border-radius:6px;background:var(--ui-bg-editor);color:var(--ui-text-primary);font:inherit}
.rc .rc-b-add input:not([type=date]){flex:1 1 160px}
.rc .rc-b-add button{min-height:34px}
.rc .rc-b-new{display:flex;flex-direction:column;gap:4px;margin:8px 0;padding:12px 14px;border-radius:10px;border:1px dashed color-mix(in srgb,var(--rc-hue,var(--ui-accent)) 55%,var(--ui-stroke-secondary));background:color-mix(in srgb,var(--rc-hue,var(--ui-accent)) 6%,transparent)}
.rc .rc-b-new p{margin:0}
.rc details.rc-b-more{margin:10px 0 0}
.rc details.rc-b-more>summary{cursor:pointer;font-size:13px;font-weight:600;color:var(--ui-text-secondary);padding:4px 0}
.rc details.rc-b-more>p{margin:6px 0}
.rc details.rc-b-more section{margin:6px 0 12px}
.rc .rc-msg>details.rc-b-more{margin:4px 0 0}
.rc .rc-b-goal{margin:10px 0 0;border:1px solid var(--ui-stroke-tertiary);border-radius:10px;background:var(--ui-bg-editor);min-width:0}
.rc .rc-b-goal[data-child=true]{margin-left:18px}
.rc .rc-b-goal[data-open=true]{border-color:color-mix(in srgb,var(--rc-hue,var(--ui-accent)) 60%,var(--ui-stroke-secondary))}
.rc .rc-b-goal>.rc-goal,.rc-shell .rc .rc-b-goal>.rc-goal{display:grid;grid-template-columns:auto minmax(0,1fr) auto;align-items:center;gap:12px;width:100%;margin:0;padding:12px;border:0;border-radius:10px;background:transparent}
.rc .rc-b-goal-id{display:flex;flex-direction:column;gap:2px;min-width:0}
.rc .rc-b-goal-body{padding:2px 14px 14px;border-top:1px solid var(--ui-stroke-tertiary)}
.rc .rc-b-goal-body>div>p{margin:8px 0 0}
.rc ul.rc-b-steps{list-style:none;margin:0;padding:0}
.rc .rc-b-step{display:flex;flex-wrap:wrap;align-items:center;gap:6px 10px;padding:5px 0;cursor:pointer}
.rc .rc-b-step input{width:18px;height:18px;margin:0;flex:none}
.rc li[data-done=true] .rc-b-step{cursor:default}
.rc li[data-done=true] .rc-b-step>span:first-of-type{text-decoration:line-through;color:var(--ui-text-secondary)}
.rc .rc-b-close{justify-content:space-between;margin-top:14px}
.rc .rc-b-topics{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:6px 18px}
.rc .rc-b-topics h3{margin-top:6px}
.rc .rc-b-topics .rc-pill{white-space:normal;overflow-wrap:anywhere}
.rc .rc-b-topics .rc-pill button{flex:none;min-width:24px;min-height:24px;cursor:pointer}
.rc textarea.rc-b-else{min-height:84px;resize:vertical}
.rc .rc-b-line{display:flex;align-items:flex-start;gap:12px;padding:10px 0;border-top:1px solid var(--ui-stroke-tertiary)}
.rc .rc-b-top+.rc-b-line{border-top:0}
.rc .rc-b-line-text{flex:1;min-width:0;display:flex;flex-direction:column}
.rc .rc-b-line-text strong{font-weight:600}
.rc .rc-b-dot{flex:none;width:10px;height:10px;margin-top:6px;border-radius:50%;background:var(--ui-text-tertiary)}
.rc .rc-b-dot[data-tone=ok]{background:var(--rc-green,var(--ui-success))}
.rc .rc-b-dot[data-tone=bad]{background:var(--rc-red,var(--ui-danger))}
.rc .rc-b-line .rc-state{flex:none;white-space:nowrap}
/* lane b: the host theme has no --ui-warning / --ui-danger / --ui-success at the page, so inside this lane's cards the kit's confirm box and pills, and this lane's message boxes, take their ink from the shell's --rc-* hues. */
.rc-shell .rc :is([data-rc=goals],[data-rc=topics],[data-rc=health]) .rc-confirm{--ink:var(--rc-amber)}
.rc-shell .rc :is([data-rc=goals],[data-rc=topics],[data-rc=health]) .rc-confirm[data-tone=bad]{--ink:var(--rc-red)}
.rc-shell .rc :is([data-rc=goals],[data-rc=topics],[data-rc=health]) .rc-pill[data-tone=ok]{--ink:var(--rc-green)}
.rc-shell .rc :is([data-rc=goals],[data-rc=topics],[data-rc=health]) .rc-pill[data-tone=warn]{--ink:var(--rc-amber)}
.rc-shell .rc :is([data-rc=goals],[data-rc=topics],[data-rc=health]) .rc-pill[data-tone=bad]{--ink:var(--rc-red)}
.rc-shell .rc .rc-b-msg{--ink:var(--ui-text-secondary);border-color:color-mix(in srgb,var(--ink) 55%,var(--ui-stroke-secondary));background:color-mix(in srgb,var(--ink) 7%,transparent)}
.rc-shell .rc .rc-b-msg[data-tone=ok]{--ink:var(--rc-green)}
.rc-shell .rc .rc-b-msg[data-tone=warn]{--ink:var(--rc-amber)}
.rc-shell .rc .rc-b-msg[data-tone=bad]{--ink:var(--rc-red)}
@container rcpane (max-width:610px){
.rc-shell .rc .rc-b-goal>.rc-goal{grid-template-columns:auto minmax(0,1fr);align-items:start;gap:9px;padding:10px}.rc-shell .rc .rc-b-goal>.rc-goal>.rc-pill{grid-column:2;justify-self:start}
.rc-shell .rc .rc-b-goal-body{padding:2px 10px 12px}.rc-shell .rc .rc-b-topics{grid-template-columns:minmax(0,1fr)}
.rc-shell .rc .rc-b-add:has(>select,>input[type=date])>input:not([type=date]){flex-basis:100%}.rc-shell .rc .rc-b-add>button{min-height:38px}}
.rc .rc-b2-stack{display:grid;grid-template-columns:minmax(0,1fr);gap:12px}
.rc .rc-b2-stack>*{min-width:0;margin-top:0;margin-bottom:0}
.rc .rc-cq-quote{display:grid;grid-template-columns:repeat(auto-fit,minmax(130px,1fr));gap:8px;align-items:end;margin:6px 0;padding:8px 10px;border:1px solid var(--ui-stroke-tertiary);border-radius:8px}
.rc .rc-cq-quote>div{display:flex;flex-direction:column;gap:3px;min-width:0}
.rc .rc-cq-quote input{min-width:0;width:100%;box-sizing:border-box;min-height:34px;padding:6px 9px;border:1px solid var(--ui-stroke-secondary);border-radius:6px;background:var(--ui-bg-editor);color:var(--ui-text-primary);font:inherit}
.rc .rc-cq-scroll{overflow-x:auto}
.rc ol.rc-list{margin:4px 0 0;padding-left:22px;overflow-wrap:anywhere}
.rc [data-rc=assignment-result]{display:flex;flex-direction:column;gap:6px}
.rc [data-rc=assignment-result] p{margin:0}
.rc .rc-b2-list{list-style:none;margin:8px 0 0;padding:0}
.rc .rc-b2-item{display:flex;flex-direction:column;gap:8px;margin:0;padding:12px 0;border-top:1px solid var(--ui-stroke-tertiary)}
.rc .rc-b2-list>.rc-b2-item:first-child{border-top:0;padding-top:4px}
.rc .rc-b2-list>.rc-b2-item:last-child{padding-bottom:2px}
.rc .rc-b2-line{display:flex;flex-wrap:wrap;gap:8px 12px;align-items:flex-start}
.rc .rc-b2-line>.rc-switch{margin-top:1px}
.rc .rc-b2-text{flex:1 1 180px;min-width:0}
.rc .rc-b2-text h3{margin:0;font-size:15px;font-weight:620;line-height:1.35}
.rc .rc-b2-text p{margin:2px 0 0}
.rc .rc-b2-item .rc-row,.rc .rc-b2-item>p,.rc .rc-b2-item .rc-msg,.rc .rc-b2-item .rc-confirm{margin:0}
.rc .rc-b2-item .rc-sched{font-weight:500}
.rc button.rc-b2-link{border-color:transparent;background:transparent;padding:4px 8px;font-weight:600;color:color-mix(in srgb,var(--rc-hue,var(--ui-accent)) 40%,var(--ui-text-primary))}
.rc button.rc-b2-link[data-kind=danger]{border-color:transparent;color:color-mix(in srgb,var(--ui-danger) 60%,var(--ui-text-primary))}
.rc .rc-b2-sub{margin:12px 0 0;font-size:13px;font-weight:600;color:var(--ui-text-secondary)}
.rc .rc-b2-cap{flex-wrap:wrap;align-items:center}
.rc .rc-b2-cap .rc-switch-text{flex:1 1 220px}
.rc .rc-b2-more{margin-top:8px}
.rc :is(.rc-b2-more,.rc-b2-code)>summary{cursor:pointer;font-size:13px;font-weight:600;color:var(--ui-text-secondary);padding:3px 0}
.rc :is(.rc-b2-more,.rc-b2-code)>summary:focus-visible{outline:2px solid var(--ui-text-primary);outline-offset:2px}
.rc .rc-b2-more p{margin:6px 0 0}
.rc .rc-b2-code{margin-top:4px}
.rc .rc-b2-code>summary{font-size:12px;font-weight:500}
.rc :is(.rc-b2-code,.rc-b2-more) code{font-size:12px;overflow-wrap:anywhere;color:var(--ui-text-secondary)}
.rc .rc-b2-stack .rc-card>.rc-msg{margin:8px 0}
@container rcpane (max-width:610px){
.rc-shell .rc .rc-b2-cap .rc-seg{flex:1 1 100%}
.rc-shell .rc .rc-b2-item .rc-actions>button:not(.rc-b2-link){flex:1 1 auto;min-height:36px}
.rc-shell .rc .rc-b2-item .rc-actions>button.rc-b2-link{flex:0 0 auto}
.rc-shell .rc .rc-b2-stack .rc-confirm .rc-row>button{flex:1 1 100%;min-height:40px}}
/* lane b repair: the new goal's kind label sits beside its select; disabled editor fields read as locked. */
.rc .rc-b-add>label.rc-b-kind{font-size:13px;color:var(--ui-text-secondary)}
.rc [data-rc=topics] :is(input,textarea):disabled{opacity:.6;cursor:not-allowed}
/* Overnight ideas */
.rc [data-rc=night] h3{font-size:14px;font-weight:600;margin:16px 0 4px}
.rc .rc-night-idea{border:1px solid var(--ui-stroke-tertiary);border-radius:8px;padding:11px 13px;margin:0 0 10px}
.rc .rc-night-idea p{margin:0 0 4px}
.rc .rc-night-said{font-weight:600;overflow-wrap:anywhere}
.rc .rc-night-idea>.rc-row{margin-top:9px;align-items:center}
.rc .rc-night-bar{height:8px;border-radius:4px;background:var(--ui-stroke-tertiary);overflow:hidden;margin:4px 0 8px}
.rc .rc-night-bar i{display:block;height:100%;background:var(--rc-hue,var(--ui-text-primary))}
/* About your goals (goal help), inside Overnight ideas */
.rc .rc-goal-note{border:1px solid var(--ui-stroke-tertiary);border-radius:8px;padding:11px 13px;margin:0 0 10px}
.rc .rc-goal-note p{margin:0 0 4px}
.rc .rc-goal-said{font-weight:600;overflow-wrap:anywhere}
.rc .rc-goal-note>.rc-row{margin-top:9px;align-items:center}
.rc .rc-goal-note label{display:block;margin:8px 0 0}
.rc .rc-goal-note label input{display:block;width:100%;margin-top:3px}
.rc .rc-goal-brief textarea{display:block;width:100%;min-height:220px;margin-top:9px;font-family:ui-monospace,monospace;font-size:12px}
.rc .rc-goal-result{margin-top:9px}
.rc .rc-goal-result td,.rc .rc-goal-result th{overflow-wrap:anywhere;white-space:pre-wrap}
/* First goal and topics */
.rc-shell .rc [data-rc=start]>h2:focus{outline:none}
.rc [data-rc=start] h3{font-size:14px;font-weight:600;margin:16px 0 4px}
.rc [data-rc=start] label{display:block;margin:8px 0 3px}
.rc [data-rc=start] :is(input,select){width:100%;min-width:0;box-sizing:border-box;min-height:34px;padding:6px 9px;border:1px solid var(--ui-stroke-secondary);border-radius:6px;background:var(--ui-bg-editor);color:var(--ui-text-primary);font:inherit}
.rc [data-rc=start]>.rc-row{margin-top:14px}
.rc .rc-start-two{display:grid;grid-template-columns:minmax(0,1fr) 180px;gap:0 12px}
.rc dl.rc-start-list{display:block;margin:10px 0 12px;border:1px solid var(--ui-stroke-tertiary);border-radius:8px}
.rc .rc-start-list>div{padding:9px 12px}
.rc .rc-start-list>div+div{border-top:1px solid var(--ui-stroke-tertiary)}
.rc .rc-start-list dd{font-weight:600}
@container rcpane (max-width:610px){.rc .rc-start-two{grid-template-columns:minmax(0,1fr)}}
/* lane:c */
.rc .rc-c-rows{display:flex;flex-direction:column;min-width:0}
.rc .rc-c-item{min-width:0;padding:12px 0;border-top:1px solid var(--ui-stroke-tertiary)}
.rc .rc-c-rows>.rc-c-item:first-child{border-top:0}
.rc .rc-c-rows>.rc-c-item:last-child{padding-bottom:0}
.rc .rc-c-row{display:flex;flex-wrap:wrap;align-items:center;gap:8px 12px}
.rc .rc-c-text{flex:1 1 220px;min-width:0;display:flex;flex-direction:column}
.rc .rc-c-text strong{font-weight:600}
.rc .rc-c-text span{font-size:13px;color:var(--ui-text-secondary)}
.rc .rc-c-item>p{margin:6px 0 0}
.rc .rc-c-item .rc-pill{white-space:normal;max-width:100%;overflow-wrap:anywhere}
.rc .rc-c-item>.rc-msg,.rc .rc-c-item>.rc-confirm{margin:8px 0 0}
.rc .rc-c-picker{min-width:0;margin:10px 0 0;padding:10px 12px;border-radius:10px;border:1px solid var(--ui-stroke-tertiary);background:var(--ui-bg-editor)}
.rc .rc-c-picker .rc-options{margin:0 0 6px}
.rc .rc-c-picker label.rc-row{flex-wrap:nowrap;align-items:flex-start;margin:0;padding:6px 0}
.rc .rc-c-picker label.rc-row>span{min-width:0}
.rc .rc-c-picker input:is([type=radio],[type=checkbox]){flex:none;margin-top:3px;accent-color:var(--ui-accent)}
.rc .rc-c-picker>p{margin:6px 0 0}
.rc .rc-c-picker>.rc-row{margin:10px 0 0}
.rc .rc-c-picker>ul.rc-list{margin:0 0 10px}
.rc .rc-c-fold{min-width:0;margin:6px 0 0}
.rc .rc-c-fold>summary{cursor:pointer;padding:4px 0;font-size:13px;font-weight:600;color:var(--ui-text-secondary)}
.rc .rc-c-fold p{margin:6px 0}
.rc .rc-c-fold code{display:block;padding:6px 8px;border-radius:6px;border:1px solid var(--ui-stroke-tertiary);background:var(--ui-bg-editor);font-size:12px;white-space:pre-wrap;overflow-wrap:anywhere}
/* The host defines no --ui-warning / --ui-danger, so tones here take the shell's own hues (as its chips do). */
.rc-shell .rc-c :is(.rc-pill,.rc-msg)[data-tone=ok]{--ink:var(--rc-green);border-color:var(--rc-green)}
.rc-shell .rc-c :is(.rc-pill,.rc-msg,.rc-confirm)[data-tone=warn]{--ink:var(--rc-amber);border-color:var(--rc-amber)}
.rc-shell .rc-c :is(.rc-pill,.rc-msg,.rc-confirm)[data-tone=bad]{--ink:var(--rc-red);border-color:var(--rc-red)}
.rc-shell .rc-c .rc-confirm:is([data-tone=warn],[data-tone=bad]){border-color:color-mix(in srgb,var(--ink) 45%,var(--ui-stroke-secondary))}
@container rcpane (max-width:610px){
.rc-shell .rc .rc-c-text{flex-basis:100%}
.rc-shell .rc .rc-c-row>:is(button,.rc-switch){margin-left:auto}
.rc-shell .rc .rc-c-row>button,.rc-shell .rc .rc-c-picker>.rc-row>button{min-height:40px}
.rc-shell .rc .rc-c-picker>.rc-row>button{flex:1 1 0}}
.rc .rc-c .rc-grid>details.rc-fold{grid-column:1/-1;min-width:0}
.rc .rc-c-fold>summary:focus-visible{outline:2px solid var(--ui-text-primary);outline-offset:2px}
.rc .rc-c-fold .rc-c-fold{margin-left:12px}
.rc .rc-c-fold>ul.rc-list{margin:6px 0}
.rc .rc-c-folds{display:flex;flex-wrap:wrap;align-items:flex-start;gap:0 18px;min-width:0;margin:4px 0 0}
.rc .rc-c-folds:empty{display:none}
.rc .rc-c-folds>.rc-c-fold{margin:0;min-width:0}
.rc .rc-c-folds>.rc-c-fold[open]{flex:1 1 100%}
.rc .rc-c-note{min-width:0;margin:8px 0 0}
.rc .rc-c-note>.rc-msg{margin:0}
.rc .rc-c-item>p.rc-msg{margin:8px 0 0}
.rc .rc-c>.rc-grid>.rc-msg>.rc-c-fold{margin:4px 0 0}
.rc .rc-c-picker>.rc-c-fold{margin:0 0 8px}
.rc-shell .rc :is(.rc-chat-idea,.rc-b2-idea) button[aria-expanded]{color:color-mix(in srgb,var(--rc-hue) 35%,var(--ui-text-primary));border-color:color-mix(in srgb,var(--rc-hue) 38%,var(--ui-stroke-secondary));background:color-mix(in srgb,var(--rc-hue) 9%,transparent);font-weight:600}
/* Conversation Memory (Setup). Its own meter and slider scale; everything else is the shared kit. */
.rc .rc-mem h3{font-size:14px;font-weight:600;margin:18px 0 6px}
.rc .rc-mem>p{margin:6px 0 0}
.rc .rc-mem-use{margin:12px 0 0;padding:12px 14px;border:1px solid var(--ui-stroke-tertiary);border-radius:10px;background:var(--ui-bg-editor)}
.rc .rc-mem-use h3{margin:0}
.rc .rc-mem-use p{margin:4px 0 0}
.rc .rc-mem-num{font-size:16px;font-weight:600;font-variant-numeric:tabular-nums}
.rc .rc-mem-meter{position:relative;height:10px;margin:10px 0 6px;border-radius:5px;background:color-mix(in srgb,var(--ui-text-secondary) 20%,transparent)}
.rc .rc-mem-meter i{display:block;height:100%;min-width:4px;border-radius:5px;background:color-mix(in srgb,var(--rc-hue,var(--ui-accent)) 75%,var(--ui-text-primary))}
.rc .rc-mem-meter b{position:absolute;top:-3px;bottom:-3px;width:2px;border-radius:1px;background:var(--ui-text-primary)}
.rc .rc-mem .rc-seg{margin:2px 0 4px}
.rc .rc-mem-pick{display:flex;flex-wrap:wrap;align-items:baseline;gap:0 10px;margin:12px 0 0}
.rc .rc-mem-pick strong{font-size:18px;letter-spacing:-.01em}
.rc .rc-mem-slide{margin:8px 0 0;--rc-thumb:16px}
.rc .rc-mem-slide input{display:block;box-sizing:border-box;margin:0;min-height:28px;cursor:pointer}
.rc .rc-mem-slide[data-idle=true] input:not(:disabled){opacity:.65}
.rc .rc-mem-scale{position:relative;height:34px;margin:0 calc(var(--rc-thumb)/2);font-size:12px;line-height:1.3;color:var(--ui-text-secondary)}
.rc .rc-mem-scale span{position:absolute;top:0;left:var(--rc-at);transform:translateX(-50%);text-align:center;white-space:nowrap}
.rc .rc-mem-scale span:first-child{transform:none;text-align:left;margin-left:calc(var(--rc-thumb)/-2)}
.rc .rc-mem-scale span:last-child{transform:translateX(-100%);text-align:right;margin-left:calc(var(--rc-thumb)/2)}
.rc .rc-mem-scale span[data-on=true]{font-weight:650;color:var(--ui-text-primary)}
.rc .rc-mem-scale small{display:block;font-size:11px;font-weight:400}
.rc .rc-mem-impact{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:8px;margin:10px 0 0}
.rc .rc-mem-impact>div{min-width:0;padding:10px 12px;border-radius:10px;background:color-mix(in srgb,var(--rc-hue,var(--ui-accent)) 7%,transparent)}
.rc .rc-mem-impact dt{font-size:12px;color:var(--ui-text-secondary)}
.rc .rc-mem-impact dd{margin:2px 0 0;font-weight:600}
.rc .rc-mem-custom{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px;margin:12px 0 0}
.rc .rc-mem-custom>div{display:flex;flex-direction:column;gap:4px;min-width:0}
.rc .rc-mem-custom label{font-weight:600}
.rc .rc-mem-custom input{box-sizing:border-box;width:100%;min-height:36px;padding:7px 9px;border:1px solid var(--ui-stroke-secondary);border-radius:6px;background:var(--ui-bg-editor);color:var(--ui-text-primary);font-variant-numeric:tabular-nums}
.rc .rc-mem-custom input[aria-invalid=true]{border-color:var(--ui-danger)}
.rc .rc-mem-acts{margin:14px 0 0}
.rc .rc-mem>:is(.rc-msg,.rc-confirm){margin:12px 0 0}
.rc .rc-mem>.rc-msg:focus{outline:none}
.rc .rc-mem>.rc-msg:focus-visible{outline:2px solid var(--ui-text-primary);outline-offset:2px}
@container rcpane (max-width:610px){
.rc-shell .rc .rc-mem .rc-seg{display:flex}
.rc-shell .rc .rc-mem-scale span:not(:first-child,:last-child,[data-on=true]){display:none}
.rc-shell .rc .rc-mem-scale[data-mid=true] span:is(:first-child,:last-child) small{display:none}
.rc-shell .rc .rc-mem-impact{grid-template-columns:minmax(0,1fr);gap:6px}
.rc-shell .rc .rc-mem-impact>div{display:grid;grid-template-columns:112px minmax(0,1fr);gap:8px;padding:8px 10px}
.rc-shell .rc .rc-mem-impact dd{margin:0}
.rc-shell .rc .rc-mem-custom{grid-template-columns:minmax(0,1fr)}
.rc-shell .rc .rc-mem-acts>button{flex:1 1 auto;min-height:40px}}
/* Spaces */
.rc-shell [data-section=spaces],.rc-shell[data-view=spaces]{--rc-hue:var(--ui-cyan,var(--rc-blue))}
.rc-shell .rc-sp{display:flex;flex-direction:column;gap:12px}
.rc-shell .rc-sp>*{margin-top:0;margin-bottom:0;min-width:0}
.rc-shell .rc-sp>.rc-link{align-self:flex-start}
.rc .rc-sp-head{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:10px 16px}
.rc .rc-sp-head>div:first-child{flex:1 1 260px;min-width:0}
.rc .rc-sp-head h1:focus{outline:none}
.rc .rc-sp-head .rc-pills{margin:0}
.rc .rc-sp-tools{display:flex;flex-wrap:wrap;align-items:center;gap:8px}
.rc .rc-sp-tools :is(button,select){min-height:34px}
.rc .rc-sp-show{display:inline-flex;align-items:center;gap:8px}
.rc ul.rc-sp-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(220px,1fr));gap:10px;margin:0;padding:0;list-style:none}
.rc .rc-card ul.rc-sp-grid{margin-top:12px}
.rc details>ul.rc-sp-grid{margin-top:8px}
.rc button.rc-sp-tile{display:flex;flex-direction:column;align-items:flex-start;gap:4px;box-sizing:border-box;width:100%;height:100%;min-height:76px;padding:14px;text-align:left;border-radius:12px;background:var(--ui-bg-card);border-left:4px solid color-mix(in srgb,var(--rc-hue) 70%,var(--ui-stroke-secondary))}
.rc .rc-sp-tile strong{font-size:15px;font-weight:620}
.rc .rc-sp-tile span{font-size:13px;color:var(--ui-text-secondary)}
.rc .rc-sp-parts{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px;align-items:start}
.rc .rc-sp-parts>*{min-width:0;margin:0}
.rc .rc-sp-parts>[data-wide=true]{grid-column:1/-1}
.rc.rc-sp h3{font-size:14px;font-weight:600;margin:0 0 6px}
.rc .rc-sp-empty{margin:4px 0}
.rc .rc-sp-fields{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:10px 12px}
.rc .rc-sp-field{display:flex;flex-direction:column;gap:3px;min-width:0}
.rc .rc-sp-field[data-type=note]{grid-column:1/-1}
.rc.rc-sp :is(label,legend){font-size:13px;font-weight:600;color:var(--ui-text-secondary)}
.rc.rc-sp :is(input:not([type=checkbox]),select,textarea){box-sizing:border-box;min-width:0;max-width:100%;min-height:36px;padding:7px 9px;border:1px solid var(--ui-stroke-secondary);border-radius:7px;background:var(--ui-bg-editor);color:var(--ui-text-primary);font:inherit}
.rc.rc-sp :is(.rc-sp-field,.rc-sp-quiz,.rc-sp-words) :is(input:not([type=checkbox]),select,textarea){width:100%}
.rc.rc-sp input[type=checkbox]{flex:none;width:18px;height:18px;margin:0}
.rc.rc-sp [aria-invalid=true]{border-color:var(--rc-red)}
.rc .rc-sp-bad{margin:4px 0 0;font-size:13px;font-weight:600;color:color-mix(in srgb,var(--rc-red) 55%,var(--ui-text-primary))}
.rc .rc-sp-list{margin:0;padding:0;list-style:none}
.rc .rc-sp-list>li{padding:6px 0;border-top:1px solid var(--ui-stroke-tertiary)}
.rc .rc-sp-list>li:first-child{border-top:0}
.rc label.rc-sp-tick{display:flex;align-items:center;gap:10px;min-height:32px;font-size:14px;font-weight:500;color:var(--ui-text-primary);cursor:pointer}
.rc li[data-done=true]>.rc-sp-tick>span{text-decoration:line-through;color:var(--ui-text-secondary)}
.rc .rc-sp-count{display:flex;align-items:center;gap:8px;min-height:36px}
.rc .rc-sp-count>span:first-child{flex:1;min-width:0}
.rc .rc-sp-count button{min-width:36px;min-height:36px;padding:0;font-size:18px;line-height:1}
.rc .rc-sp-count output{min-width:44px;text-align:center;font-size:18px;font-weight:650;font-variant-numeric:tabular-nums}
.rc .rc-sp-count output[data-changed=true]{text-decoration:underline;text-underline-offset:4px}
.rc .rc-sp-big{margin:0 0 6px;font-size:15px}
.rc .rc-sp-big strong{font-size:28px;font-weight:650;letter-spacing:-.02em;font-variant-numeric:tabular-nums}
.rc .rc-sp-bars{display:grid;gap:8px;margin:0;padding:0;list-style:none}
.rc .rc-sp-bars li{display:grid;grid-template-columns:minmax(0,3fr) minmax(0,5fr) auto;align-items:center;gap:10px}
.rc .rc-sp-bars strong{text-align:right;font-variant-numeric:tabular-nums}
.rc .rc-sp-bar{display:block;height:12px;border-radius:6px;overflow:hidden;background:color-mix(in srgb,var(--ui-text-secondary) 14%,transparent)}
.rc .rc-sp-bar i{display:block;height:100%;border-radius:6px;background:color-mix(in srgb,var(--rc-hue) 75%,var(--ui-text-primary))}
.rc .rc-sp-bar i[data-neg=true]{background:color-mix(in srgb,var(--rc-red) 75%,var(--ui-text-primary))}
.rc .rc-sp-note{padding:10px 0;border-top:1px solid var(--ui-stroke-tertiary)}
.rc .rc-sp-note:first-child{border-top:0;padding-top:0}
.rc .rc-sp-pre{margin:0 0 4px;white-space:pre-wrap}
.rc .rc-sp-board{display:grid;grid-auto-flow:column;grid-auto-columns:minmax(180px,1fr);gap:10px;overflow-x:auto;padding-bottom:4px}
.rc .rc-sp-col{display:flex;flex-direction:column;gap:8px;min-width:0;padding:10px;border:1px solid transparent;border-radius:10px;background:color-mix(in srgb,var(--rc-hue) 6%,var(--ui-bg-editor))}
.rc .rc-sp-col[data-over=true]{border-color:var(--rc-hue)}
.rc .rc-sp-cardlet{display:flex;flex-direction:column;gap:4px;min-width:0;padding:10px;border:1px solid var(--ui-stroke-secondary);border-radius:9px;background:var(--ui-bg-card)}
.rc .rc-sp-cardlet[draggable=true]{cursor:grab}
.rc-shell .rc table.rc-sp-table{margin:0}
.rc-shell .rc table.rc-sp-table :is(th,td){padding:8px;vertical-align:top;overflow-wrap:break-word}
.rc .rc-sp-table td>span{display:-webkit-box;max-width:34ch;max-height:6em;overflow:hidden;-webkit-box-orient:vertical;-webkit-line-clamp:4;white-space:pre-wrap}
.rc .rc-sp-table td:is([data-type=text],[data-type=note])>span{min-width:130px}
.rc .rc-sp-table :is(th,td):is([data-type=number],[data-type=money]){text-align:right}
.rc .rc-sp-table td:is([data-type=number],[data-type=money],[data-type=date])>span{display:inline;white-space:nowrap}
.rc button.rc-sp-sort{min-height:32px;padding:2px 0;border:0;background:transparent;font-weight:600;white-space:nowrap;color:var(--ui-text-secondary)}
.rc .rc-sp-acts{white-space:nowrap}
.rc td.rc-sp-acts{text-align:right}
.rc .rc-sp-acts button{min-height:32px;padding:3px 10px;margin-left:6px}
.rc-shell .rc table.rc-sp-table td.rc-sp-under{font-weight:400;padding:12px;background:color-mix(in srgb,var(--rc-hue) 5%,transparent)}
/* A wide table scrolls; the form and review under a row stay in view, as wide as the part. */
.rc .rc-sp-scroll{container-type:inline-size}
.rc .rc-sp-under>div{position:sticky;left:12px;box-sizing:border-box;width:calc(100cqi - 24px)}
.rc .rc-sp-summary{max-height:min(60vh,480px);overflow:auto;margin:0 0 8px;padding:10px 12px;border:1px solid var(--ui-stroke-secondary);border-radius:8px;background:var(--ui-bg-editor);font-size:13px;line-height:1.5;white-space:pre-wrap;overflow-wrap:anywhere}
.rc .rc-sp-change{max-height:320px;overflow:auto;white-space:pre-wrap}
.rc .rc-sp-editor{display:flex;flex-direction:column;gap:14px;margin-top:12px}
.rc .rc-sp-editor fieldset{min-width:0;margin:0;padding:0;border:0}
.rc .rc-sp-editor legend{padding:0;font-size:15px;color:var(--ui-text-primary)}
.rc .rc-sp-line{display:grid;grid-template-columns:repeat(2,minmax(0,1fr)) auto;gap:8px 12px;align-items:end;margin:8px 0;padding:10px 12px;border:1px solid var(--ui-stroke-tertiary);border-radius:10px;background:var(--ui-bg-editor)}
.rc .rc-sp-line>.rc-sp-field:has(textarea){grid-column:1/-1}
.rc .rc-sp-words{margin-top:12px}
.rc .rc-sp-words label{font-size:15px;color:var(--ui-text-primary)}
.rc .rc-sp-words p{margin:2px 0 8px}
.rc button.rc-sp-eg{border-radius:999px;font-size:13px}
.rc label.rc-sp-question{display:block;margin:6px 0;font-size:18px;font-weight:620;color:var(--ui-text-primary)}
.rc .rc-sp-sr{position:absolute;width:1px;height:1px;overflow:hidden;clip-path:inset(50%);white-space:nowrap}
.rc-shell .rc-sp :focus-visible{outline:2px solid var(--ui-text-primary);outline-offset:2px}
@container rcpane (max-width:610px){
.rc-shell .rc .rc-sp-parts{grid-template-columns:minmax(0,1fr)}
.rc-shell .rc .rc-sp-line{grid-template-columns:minmax(0,1fr)}
.rc-shell .rc .rc-sp-tools>button{flex:1 1 auto;min-height:40px}
.rc-shell .rc.rc-sp :is(input:not([type=checkbox]),select,textarea){min-height:40px;font-size:16px}
.rc-shell .rc .rc-sp-bars li{grid-template-columns:minmax(0,1fr) auto}.rc-shell .rc .rc-sp-bars .rc-sp-bar{grid-column:1/-1;order:1}
.rc-shell .rc .rc-sp-board{grid-auto-columns:minmax(200px,78%)}
.rc-shell .rc.rc-sp .rc-seg{flex-wrap:wrap}.rc-shell .rc.rc-sp .rc-seg button{flex:1 1 45%;min-height:40px}}
/* Spaces: asking in plain words, and the Tech News page */
.rc .rc-ask label{display:block;margin:0 0 2px;font-size:15px;color:var(--ui-text-primary)}
.rc .rc-ask-line{display:flex;flex-wrap:wrap;gap:8px;margin:8px 0}
.rc .rc-ask-line input{flex:1 1 240px}
.rc .rc-ask-pick{margin-top:10px;padding:12px;border:1px solid var(--ui-stroke-secondary);border-radius:10px;background:color-mix(in srgb,var(--rc-hue) 6%,var(--ui-bg-editor))}
.rc .rc-ask-pick:focus{outline:none}
.rc .rc-ask-pick ul{display:flex;flex-direction:column;gap:8px;margin:8px 0;padding:0;list-style:none}
.rc .rc-ask-pick li button{width:100%;min-height:40px;text-align:left;white-space:normal;overflow-wrap:anywhere}
.rc .rc-news-nav{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:4px 12px}
.rc .rc-news-nav>div{display:flex;flex-wrap:wrap;gap:4px 12px}
.rc .rc-news-opts{display:flex;flex-wrap:wrap;align-items:center;gap:8px 12px;padding:10px 12px;border:1px solid var(--ui-stroke-tertiary);border-radius:10px}
.rc .rc-news-opts>*{margin:0}
.rc .rc-news{display:flex;flex-direction:column;gap:12px;min-width:0}
.rc .rc-news>*{margin-top:0;margin-bottom:0;min-width:0}
.rc .rc-news p{margin:0}
.rc .rc-news-top{display:flex;flex-wrap:wrap;align-items:end;justify-content:space-between;gap:8px 16px;padding-bottom:10px;border-bottom:3px double var(--ui-stroke-secondary)}
.rc .rc-news-top>div:first-child{flex:1 1 300px;min-width:0}
.rc .rc-news-name{display:flex;flex-wrap:wrap;align-items:baseline;gap:0 12px}
.rc .rc-news-name h1{font-size:26px;line-height:1.15;font-weight:720;letter-spacing:-.025em}
.rc .rc-news-name h1:focus{outline:none}
.rc .rc-news-date{font-size:14px;font-weight:600}
.rc .rc-news-meta{font-size:13px;color:var(--ui-text-secondary)}
.rc .rc-news-find{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:8px 16px}
.rc .rc-news-find>input{flex:1 1 190px;max-width:300px}
.rc .rc-news-find .rc-seg button{min-height:34px;padding:4px 11px;font-size:13px}
.rc .rc-news-where{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:4px 12px}
.rc .rc-news-kicker{font-size:12px;font-weight:700;color:color-mix(in srgb,var(--rc-topic) 55%,var(--ui-text-primary))}
.rc button.rc-news-open{display:inline;min-height:0;padding:0;border:0;background:transparent;color:inherit;font:inherit;text-align:left;white-space:normal;overflow-wrap:anywhere;cursor:pointer}
.rc button.rc-news-open:hover{text-decoration:underline;text-underline-offset:3px}
.rc .rc-news [data-topic]{--rc-topic:var(--rc-blue)}
.rc .rc-news [data-topic=ai]{--rc-topic:var(--rc-plum)}
.rc .rc-news [data-topic=startups]{--rc-topic:var(--rc-amber)}
.rc .rc-news [data-topic=gadgets]{--rc-topic:var(--ui-cyan,var(--rc-blue))}
.rc .rc-news [data-topic=funding]{--rc-topic:var(--rc-green)}
.rc .rc-news-art{display:block;position:relative;overflow:hidden;aspect-ratio:4/3;border-radius:8px;background:color-mix(in srgb,var(--rc-topic) 15%,var(--ui-bg-editor))}
.rc .rc-news-art :is(img,svg){display:block;position:absolute;inset:0;width:100%;height:100%;max-width:none;object-fit:cover}
.rc-news-art .a{fill:color-mix(in srgb,var(--rc-topic) 82%,var(--ui-bg-editor))}
.rc-news-art .b{fill:color-mix(in srgb,var(--rc-topic) 38%,var(--ui-text-primary))}
.rc-news-art .c{fill:color-mix(in srgb,var(--rc-topic) 6%,var(--ui-bg-editor))}
.rc-news-art .d{fill:color-mix(in srgb,var(--rc-topic) 45%,var(--ui-bg-editor))}
.rc-news-art .e{fill:color-mix(in srgb,var(--rc-topic) 27%,var(--ui-bg-editor))}
.rc-news-art :is(.l,.m){fill:none;stroke-width:4;stroke-linecap:round;stroke-linejoin:round}
.rc-news-art .l{stroke:color-mix(in srgb,var(--rc-topic) 38%,var(--ui-text-primary))}
.rc-news-art .m{stroke:color-mix(in srgb,var(--rc-topic) 6%,var(--ui-bg-editor))}
.rc .rc-news-front{display:grid;grid-template-columns:minmax(0,1fr);gap:16px 24px;align-items:start}
.rc .rc-news-front[data-two=true]{grid-template-columns:minmax(0,2fr) minmax(200px,1fr)}
.rc .rc-news-lead{display:grid;grid-template-columns:minmax(0,2fr) minmax(0,3fr);gap:8px 18px;align-items:start;min-width:0}
.rc .rc-news-lead .rc-news-art{border-radius:10px}
.rc .rc-news-front[data-two=false] .rc-news-art{aspect-ratio:16/10}
.rc .rc-news-lead>div{display:flex;flex-direction:column;gap:6px;min-width:0}
.rc.rc-sp .rc-news-lead h2{margin:0;font-size:24px;line-height:1.18;font-weight:700;letter-spacing:-.02em}
.rc.rc-sp .rc-news-front[data-two=true] .rc-news-lead h2{font-size:21px}
.rc .rc-news-sum{display:-webkit-box;overflow:hidden;-webkit-box-orient:vertical;-webkit-line-clamp:2;font-size:13.5px;line-height:1.45;color:var(--ui-text-secondary);overflow-wrap:anywhere}
.rc .rc-news-lead .rc-news-sum{-webkit-line-clamp:3;font-size:15px}
.rc .rc-news-why{padding-left:10px;border-left:3px solid var(--rc-hue);font-size:14px}
.rc .rc-news-match{display:flex;flex-direction:column;gap:10px;min-width:0;padding:12px 14px;border-radius:10px;background:color-mix(in srgb,var(--rc-hue) 8%,var(--ui-bg-card))}
.rc .rc-news-match h2{margin:0;font-size:15px}
.rc .rc-news-match ul{display:flex;flex-direction:column;gap:10px;margin:0;padding:0;list-style:none}
.rc .rc-news-match li+li{padding-top:10px;border-top:1px solid var(--ui-stroke-tertiary)}
.rc .rc-news-match li strong{display:block;font-size:14px;line-height:1.3;font-weight:650}
.rc .rc-news-match li p{margin-top:3px;font-size:13.5px;line-height:1.45}
.rc .rc-news-match .rc-news-meta{font-size:12px}
.rc .rc-news-match>button{align-self:flex-start}
.rc .rc-news-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:0 24px}
.rc .rc-news-item{display:grid;grid-template-columns:104px minmax(0,1fr);gap:0 12px;align-items:start;min-width:0;padding:12px 0;border-top:1px solid var(--ui-stroke-tertiary)}
.rc .rc-news-item>div{display:flex;flex-direction:column;gap:3px;min-width:0}
.rc.rc-sp .rc-news-item h3{margin:0;font-size:15px;line-height:1.3;font-weight:650}
.rc .rc-news-foot{display:flex;align-items:center;justify-content:space-between;gap:8px;font-size:12px}
.rc .rc-news-foot>span{min-width:0;color:var(--ui-text-secondary)}
.rc .rc-news-foot button{flex:none;min-height:30px;padding:2px 10px}
.rc .rc-news-foot button[aria-pressed=true]{border-color:var(--rc-hue);font-weight:650;background:color-mix(in srgb,var(--rc-hue) 12%,transparent)}
.rc .rc-news button[aria-disabled=true]{opacity:.55;cursor:default}
.rc .rc-news-start{display:flex;flex-direction:column;align-items:flex-start;gap:8px;padding:16px;border-radius:12px;background:color-mix(in srgb,var(--rc-hue) 8%,var(--ui-bg-card))}
.rc .rc-news-start h2{margin:0}
.rc .rc-news-settings{display:flex;flex-direction:column;gap:12px}
.rc .rc-news-settings .rc-opts{margin:0}
.rc .rc-news-topics{display:flex;flex-direction:column;gap:6px}
.rc .rc-news-topics>div:first-of-type{display:flex;gap:8px}
.rc.rc-sp .rc-news-topics input{flex:1 1 auto;width:auto}
.rc .rc-news-topics .rc-pills{margin:0}
.rc .rc-news-topics .rc-pill{white-space:normal;overflow-wrap:anywhere}
.rc .rc-news-topics .rc-pill button{min-width:24px;min-height:24px}
@container rcpane (max-width:610px){
.rc-shell .rc .rc-news-lead{grid-template-columns:minmax(0,1fr)}
.rc-shell .rc .rc-news-front .rc-news-lead>.rc-news-art{aspect-ratio:21/9}
.rc-shell .rc.rc-sp .rc-news-lead h2{font-size:21px}
.rc-shell .rc .rc-news-grid{grid-template-columns:minmax(0,1fr)}
.rc-shell .rc .rc-news-item{grid-template-columns:88px minmax(0,1fr)}
.rc-shell .rc .rc-news-front{grid-template-columns:minmax(0,1fr)}
.rc-shell .rc .rc-news-find>input{flex:1 1 130px;max-width:none}
.rc-shell .rc.rc-sp .rc-news-find .rc-seg button{flex:1 1 auto}
.rc-shell .rc .rc-news-foot button{min-height:40px}}
`

// ---------- pure helpers (exported for tests) ----------

export function parseRestError(err) {
  const m = /^(\d{3}):\s*(\{.*\})\s*$/s.exec(String((err && err.message) || err || ''))
  if (!m) return { status: 0, code: 'unreachable' }
  try {
    const body = JSON.parse(m[2])
    return { status: Number(m[1]), code: body.code || body.detail || 'error', ...body }
  } catch {
    return { status: Number(m[1]), code: 'error' }
  }
}

export function valueText(desc, level) {
  const c = desc.checks[level]
  const n = desc.nudges[level]
  return `${LABEL[level]}: checks every ${c.weekday} min on weekdays, at most ${n.weekday} texts per weekday, ${n.hour} per hour`
}

export const isV2 = (desc) => !!(desc && (desc.schema === SCHEMA_V2 || desc.schema === SCHEMA_V3) && desc.support_budget && desc.support_budget.nudges)
export const isV3 = (desc) => !!(isV2(desc) && desc.schema === SCHEMA_V3 && desc.support_schedule && Array.isArray(desc.support_schedule.allowed))

const HHMM = /^([01]\d|2[0-3]):([0-5]\d)$/
const hm = (v) => { const m = HHMM.exec(String(v)); return m ? Number(m[1]) * 60 + Number(m[2]) : null }
// Ruby's own rule for daily Max hours (support_budget.validate_schedule), only to explain before sending; Ruby
// re-checks at preview and save. null = fine.
export function scheduleProblem(start, end, desc) {
  const a = (desc && desc.support_schedule && desc.support_schedule.allowed) || ['08:00', '22:00']
  const s = hm(start), e = hm(end), lo = hm(a[0]), hi = hm(a[1])
  if (s === null || e === null) return 'Choose a start and an end time.'
  if (s < lo || e > hi) return `Max support hours must stay between ${a[0]} and ${a[1]}; quiet hours (${a[1]}\u2013${a[0]}) never change.`
  if (e - s < 15) return 'The start must be before the end, at least 15 min apart.'
  return null
}

// "08:00" wall time of an ISO instant in Ruby's bands timezone (never the device zone), with today / tomorrow / weekday.
export function wallText(iso, tz, nowMs = Date.now()) {
  const f = zoneFormatter(tz)
  const ms = Date.parse(iso)
  if (!f || !Number.isFinite(ms)) return '\u2014'
  const w = wallAt(f, ms)
  const today = wallAt(f, nowMs)
  const tomorrow = wallAt(f, Date.UTC(today.y, today.mo - 1, today.d) + 36 * 3600000)
  const hh = String(Math.floor(w.dayMs / 3600000)).padStart(2, '0')
  const mm = String(Math.floor((w.dayMs % 3600000) / 60000)).padStart(2, '0')
  const day = w.date === today.date ? 'today' : w.date === tomorrow.date ? 'tomorrow'
    : new Date(ms).toLocaleDateString('en-US', { timeZone: tz, weekday: 'short' })
  return { time: `${hh}:${mm}`, day }
}

// The headline for daily Max hours from Ruby's status (support_budget.schedule), never from the draft.
export function scheduleNowText(st, tz, nowMs = Date.now()) {
  const sc = st && st.support_budget && st.support_budget.schedule
  if (!sc || typeof sc !== 'object') return 'Max support hours: off.'
  const until = sc.until ? wallText(sc.until, tz, nowMs) : null
  const next = sc.next_start ? wallText(sc.next_start, tz, nowMs) : null
  const nextT = next && next.time ? `next starts ${next.time}${next.day === 'today' ? '' : ` ${next.day}`}` : 'next start unknown'
  switch (sc.state) {
    case 'active': return until && until.time ? `Max on now until ${until.time}.` : 'Max on now.'
    case 'off_hours': return `Max off now \u2014 ${nextT}.`
    case 'held': return `Max paused while Ruby is paused or held \u2014 resumes inside today\u2019s hours when the hold ends; ${nextT}.`
    case 'stopped': return `Max off for the rest of today (Stop) \u2014 ${nextT}.`
    case 'superseded': return `Max not in use while a temporary change is active \u2014 ${nextT}.`
    default: return `Unknown (${String(sc.state)}) \u2014 treat Max support hours as not confirmed.`
  }
}

// Wall clock in a named zone, from Intl only (never the client's own offset). Formatters are cached per zone; an
// invalid or missing zone gives null so callers refuse instead of silently using the client's zone.
const ZONE_FMT = new Map()
function zoneFormatter(tz) {
  if (typeof tz !== 'string' || !tz) return null
  if (!ZONE_FMT.has(tz)) {
    if (ZONE_FMT.size > 16) ZONE_FMT.clear()
    let f = null
    try {
      f = new Intl.DateTimeFormat('en-US', { timeZone: tz, hourCycle: 'h23', year: 'numeric', month: '2-digit', day: '2-digit',
        hour: '2-digit', minute: '2-digit', second: '2-digit' })
    } catch (_) { f = null }
    ZONE_FMT.set(tz, f)
  }
  return ZONE_FMT.get(tz)
}
function wallAt(f, ms) {
  const p = {}
  for (const x of f.formatToParts(new Date(ms))) p[x.type] = x.value
  const frac = ((ms % 1000) + 1000) % 1000
  const y = Number(p.year), mo = Number(p.month), d = Number(p.day)
  const dayMs = ((Number(p.hour) % 24) * 3600 + Number(p.minute) * 60 + Number(p.second)) * 1000 + frac
  return { y, mo, d, date: `${y}-${mo}-${d}`, dayMs, offset: Date.UTC(y, mo - 1, d) + dayMs - ms }
}
// The single instant at which the zone's wall clock reads <date> hh:mm, using the offset in force AT that instant
// (not now). Returns { ms } or { error: 'nonexistent' | 'ambiguous' } (DST gap / repeated hour): never a guess.
function instantAtWall(f, w, minuteOfDay) {
  const W = Date.UTC(w.y, w.mo - 1, w.d) + minuteOfDay * 60000
  const offsets = new Set([-36, -15, 0, 15, 36].map((h) => wallAt(f, W + h * 3600000).offset))
  const hits = [...new Set([...offsets].map((o) => W - o))].filter((t) => {
    const x = wallAt(f, t)
    return x.date === w.date && x.dayMs === minuteOfDay * 60000
  })
  if (hits.length === 1) return { ms: hits[0] }
  return { error: hits.length ? 'ambiguous' : 'nonexistent' }
}

// Durations a boost may have right now, with Ruby's own rule (support_budget.validate/check_save): 15 min-8 h of real
// time, ending on the same local date in the bands timezone at a wall time no later than quiet_start (22:00). "Until
// 22:00" is the instant 22:00 occurs today in that zone; on a day where it does not occur, or occurs twice, it is not
// offered. Ruby re-checks all of this at save; this only avoids offering or sending refusable choices.
export function boostOptions(desc, nowMs) {
  const sb = desc.support_budget
  const dm = sb.duration_minutes
  const qs = sb.quiet_start || '22:00'
  const tz = desc.bands_timezone
  const f = zoneFormatter(tz)
  const qm = /^([01]\d|2[0-3]):([0-5]\d)$/.exec(qs)
  const label = (n) => (n < 60 ? `${n} min` : `${n / 60} hour${n === 60 ? '' : 's'}`)
  const fixed = BOOST_MINUTES.filter((n) => n >= dm.min && n <= dm.max)
  const refuse = (why) => ({
    available: false, remainingMs: null, why,
    options: [...fixed.map((n) => ({ value: String(n), minutes: n, ok: false, label: label(n) })),
      { value: 'eod', minutes: 0, ok: false, label: `Until ${qs} today` }],
    expiresFor: () => null
  })
  if (!f) return refuse(`Max support cannot be offered: Ruby\u2019s timezone \u201c${String(tz)}\u201d is not a valid time zone here (invalid_timezone).`)
  if (!qm) return refuse(`Max support cannot be offered: Ruby\u2019s end-of-day time \u201c${String(qs)}\u201d is not a valid HH:MM time (invalid_quiet_start).`)
  if (!Number.isFinite(nowMs)) return refuse('Max support cannot be offered: the current time is unknown (invalid_clock).')
  const quietMin = Number(qm[1]) * 60 + Number(qm[2])
  const today = wallAt(f, nowMs)
  const endsInWindow = (end) => { const w = wallAt(f, end); return w.date === today.date && w.dayMs <= quietMin * 60000 }
  const inRange = (ms) => ms >= dm.min * 60000 && ms <= dm.max * 60000
  const options = fixed.map((n) => ({ value: String(n), minutes: n, ok: endsInWindow(nowMs + n * 60000), label: label(n) }))
  const target = instantAtWall(f, today, quietMin)
  const remainingMs = target.error ? null : target.ms - nowMs
  const eodOk = remainingMs !== null && inRange(remainingMs)
  const note = target.error === 'nonexistent' ? ` (${qs} does not occur today in ${tz})`
    : target.error === 'ambiguous' ? ` (${qs} occurs twice today in ${tz})`
      : remainingMs > dm.max * 60000 ? ` (over ${dm.max / 60} h away)` : ''
  options.push({ value: 'eod', minutes: remainingMs === null ? 0 : Math.max(0, Math.floor(remainingMs / 60000)), ok: eodOk,
    label: `Until ${qs} today${note}` })
  const available = options.some((o) => o.ok)
  return {
    available, options, remainingMs,
    why: available ? null : `Max support must end by ${qs} (${tz}) and last at least ${dm.min} min, so it is not available again today.`,
    // Only a choice that is valid now has an expiry; anything else is refused (null), never sent.
    expiresFor: (v) => {
      const o = options.find((x) => x.value === v)
      if (!o || !o.ok) return null
      return v === 'eod' ? target.ms : nowMs + o.minutes * 60000
    }
  }
}

function boostInWindow(status) {
  const s = status && status.settings
  const sb = status && status.support_budget
  if (!s || !s.support_boost || !sb || !['active', 'held', 'superseded'].includes(sb.state)) return null
  const now = Date.parse(status.now) || Date.now()
  return Date.parse(s.support_boost.expires_at) > now ? { ...s.support_boost } : null
}

export function draftFrom(status, desc) {
  const s = status && status.settings
  const dnd = (s && s.dnd) || desc.dnd_default
  return {
    support: { ...((s && s.support) || desc.support_default) },
    customize: !!(s && s.support && s.support.preset === 'custom'),
    override: s && s.override && status.override && status.override.active ? { ...s.override } : null,
    overrideLevel: '',
    overrideDuration: '60',
    dnd: {
      enabled: !!dnd.enabled,
      timezone: dnd.timezone || desc.dnd_default.timezone,
      weekdayOn: dnd.weekday !== null || !s,
      weekday: { ...(dnd.weekday || DEFAULT_WINDOWS.weekday) },
      weekendOn: dnd.weekend !== null || !s,
      weekend: { ...(dnd.weekend || DEFAULT_WINDOWS.weekend) }
    },
    busy_suppression: !!(s && s.busy_suppression),
    follow_through: { ...desc.follow_defaults, ...((s && s.follow_through) || {}) },
    // v2 only: a saved boost still in its window is carried unchanged; a new one needs the explicit opt-in.
    boost: isV2(desc) ? boostInWindow(status) : null,
    boostOn: false,
    boostDuration: '60',
    // v3 only: daily Max support hours (default 08:00-22:00 until the user saves other hours).
    scheduleOn: !!(isV3(desc) && s && s.support_schedule),
    schedule: {
      start: (s && s.support_schedule && s.support_schedule.start) || (isV3(desc) && desc.support_schedule.default && desc.support_schedule.default.start) || '08:00',
      end: (s && s.support_schedule && s.support_schedule.end) || (isV3(desc) && desc.support_schedule.default && desc.support_schedule.default.end) || '22:00'
    }
  }
}

function overrideFromDraft(d, nowMs) {
  if (d.overrideLevel) {
    let end
    if (d.overrideDuration === 'eod') {
      const t = new Date(nowMs)
      t.setHours(22, 0, 0, 0)
      end = t.getTime()
    } else {
      end = nowMs + Number(d.overrideDuration) * 60000
    }
    return { level: d.overrideLevel, set_at: new Date(nowMs).toISOString(), expires_at: new Date(end).toISOString() }
  }
  return d.override ? { ...d.override } : null
}

export function settingsFromDraft(d, nowMs = Date.now(), desc = null) {
  let boost = null
  if (desc && isV2(desc)) {
    if (d.boostOn) {
      const opts = boostOptions(desc, nowMs)
      const exp = opts.expiresFor(d.boostDuration)
      if (exp === null) {
        const err = new Error('boost_window_unavailable')
        err.code = 'boost_window_unavailable'
        err.why = opts.why
        throw err
      }
      boost = { level: 'max', set_at: new Date(nowMs).toISOString(), expires_at: new Date(exp).toISOString() }
    } else if (d.boost) boost = { ...d.boost }
  }
  const schedule = desc && isV3(desc) && d.scheduleOn
    ? { level: 'max', start: String(d.schedule.start), end: String(d.schedule.end) } : null
  // Without daily hours the document is v2 with a boost, else an exact ruby-controls/v1 document (v1 digest, v1
  // rollback). Daily hours make it v3 (which also carries any boost).
  const out = {
    schema: schedule ? SCHEMA_V3 : boost ? SCHEMA_V2 : SCHEMA,
    profile: TARGET,
    support: { ...d.support },
    override: boost ? null : overrideFromDraft(d, nowMs),
    dnd: {
      enabled: d.dnd.enabled,
      timezone: d.dnd.timezone,
      weekday: d.dnd.weekdayOn ? { ...d.dnd.weekday } : null,
      weekend: d.dnd.weekendOn ? { ...d.dnd.weekend } : null
    },
    busy_suppression: d.busy_suppression,
    follow_through: { ...d.follow_through }
  }
  if (boost || schedule) out.support_boost = boost
  if (schedule) out.support_schedule = schedule
  return out
}

function fmtTime(iso) {
  if (!iso) return '\u2014'
  const t = new Date(iso)
  if (Number.isNaN(t.getTime())) return '\u2014'
  return t.toLocaleString(undefined, { weekday: 'short', hour: '2-digit', minute: '2-digit' })
}

function errText(code, desc) {
  return CODE_TEXT[code] ? CODE_TEXT[code](desc) : code
}

function backTo(sb) {
  const r = sb && sb.restores_to
  if (!r || !r.nudges) return 'back to your saved setting'
  return `back to ${LABEL[r.nudges_level] || r.nudges_level} (${r.nudges.weekday} per weekday, ${r.nudges.weekend} per weekend day, ${r.nudges.hour} per hour)`
}

// The settings revision a preview is based on (same rule as review()).
const settingsRevision = (st) => (typeof st.revision === 'number' ? st.revision : (st.settings ? st.settings.revision : 0))

// Current budget is independent of effective.json (the last tick's historical acknowledgement).
// Never fill an absent/invalid runtime budget with describe defaults or stale tick values.
function currentBudget(st) {
  const sb = st.support_budget
  const ef = sb && sb.effective
  const n = ef && ef.nudges
  if (!sb || sb.schema !== 'ruby-support-budget/v1' ||
      !['none', 'active', 'expired', 'held', 'stopped', 'superseded'].includes(sb.state) ||
      !ef || ef.active !== (sb.state === 'active') || !n ||
      !['weekday', 'weekend', 'hour', 'gap_min'].every((k) => Number.isInteger(n[k]) && n[k] >= 0)) return null
  return ef
}

// A boost Ruby reported as active whose end time has passed by this device's clock: the mounted response is stale.
// Ruby's next response decides what is in force; until then nothing is affirmed (no new policy is inferred here).
function boostPastExpiry(st, nowMs = Date.now()) {
  const sb = st && st.support_budget
  const end = sb && sb.state === 'active' ? Date.parse(sb.expires_at) : NaN
  return Number.isFinite(end) && end <= nowMs
}

// Counters are measured only when Ruby read its store: the native serializer marks anything else with a `state`
// discriminator (e.g. no_store) and zero-filled values, which must never read as known zero usage.
function countersText(c) {
  if (!c || typeof c !== 'object' || c.state !== undefined) {
    const why = c && typeof c === 'object' ? String(c.state) : 'not reported'
    return `Unknown (${why}) \u2014 Ruby could not read today\u2019s usage${c && c.day_cap != null ? `; limits ${c.day_cap} today \u00b7 ${c.hour_cap ?? '?'} this hour` : ''}`
  }
  return `${c.counted_today ?? 0} of ${c.day_cap ?? '?'} today \u00b7 ${c.counted_hour ?? 0} of ${c.hour_cap ?? '?'} this hour`
}

// Ruby resolves the saved policy on every budget check, including before the first tick acknowledgement.
// Anything unrecognised is "unknown", never "none".
export function boostStateText(st, nowMs = Date.now()) {
  const sb = st.support_budget
  if (!sb || typeof sb !== 'object') return 'Unavailable \u2014 Ruby did not report the support budget.'
  if (!currentBudget(st)) return `Unknown (${String(sb.state)}) \u2014 Ruby did not report a valid current budget.`
  switch (sb.state) {
    case 'none': return 'No temporary Max support is saved.'
    case 'active': return boostPastExpiry(st, nowMs)
      ? `Ended at ${fmtTime(sb.expires_at)} by this device\u2019s clock \u2014 waiting for Ruby to confirm it is ${backTo(sb)}.`
      : `In effect until ${fmtTime(sb.expires_at)}; then ${backTo(sb)}.`
    case 'held': return `Suspended while Ruby is paused or held; resumes only if the hold ends before ${fmtTime(sb.expires_at)}.`
    case 'stopped': return `Ended by Stop at ${fmtTime(sb.restored_at)}; ${backTo(sb)}.`
    case 'expired': return `Ended at ${fmtTime(sb.restored_at)}; ${backTo(sb)}.`
    case 'superseded': return 'Not in use while a temporary change is active.'
    default: return `Unknown (${String(sb.state)}) \u2014 treat Max support as not confirmed.`
  }
}

// Read-only behaviour view (contract v2 §5). Missing, invalid or failed providers are unknown with Ruby's code. A
// view Ruby reported without a code is a valid provider: a section it did not report is "not_reported"; an unknown
// next check-in whose open promises are ALL deferred with no send time is known — nothing is scheduled — and shows
// "No check-in scheduled" (with the deferred rows). Anything inconsistent stays invalid_provider.
function behaviorView(st) {
  const b = st.behavior && st.behavior.schema === 'ruby-controls-behavior/v1' ? st.behavior : null
  const code = (b && (b.code || 'not_reported')) || (st.behavior ? 'invalid_provider' : 'not_reported')
  const unknown = `Unknown (${code})`
  const nc = b && b.next_checkin
  const nstate = st.next_checkin_state || (nc && nc.state)
  const p = b && b.promises
  const promises = p && p.state === 'ok' && Array.isArray(p.items) ? p : null
  const s = b && b.suppression
  const supp = s && s.state === 'ok' && Array.isArray(s.last) ? s : null
  let next = unknown
  if (nstate === 'scheduled' && (st.next_checkin || (nc && nc.at))) {
    next = `${fmtTime(st.next_checkin || nc.at)} \u00b7 ${KIND_LABEL[nc && nc.kind] || 'check-in'}`
  } else if (nstate === 'none') next = 'None agreed'
  else if (b && !b.code && nstate === 'unknown' && p && p.state !== 'unknown') {
    const allDeferred = promises && promises.items.length > 0 &&
      promises.items.every((it) => it && it.state === 'deferred' && it.will_send_at === null)
    next = allDeferred ? 'No check-in scheduled' : 'Unknown (invalid_provider)'
  } else if (b && !b.code && nstate !== 'unknown') next = 'Unknown (invalid_provider)'
  return { next, unknown, promises, supp }
}

function zones(current) {
  let list = []
  try {
    list = typeof Intl.supportedValuesOf === 'function' ? Intl.supportedValuesOf('timeZone') : []
  } catch {
    list = []
  }
  const set = new Set(list.length ? list : ['UTC', 'America/New_York', 'America/Chicago', 'America/Denver', 'America/Los_Angeles', 'Europe/London'])
  if (current) set.add(current)
  return [...set].sort()
}

// ---------- page ----------

// place: which of the five places is on screen (the shell passes it; alone, the page is Home). The page stays mounted
// under every place: with a v4 Ruby it hands the place to V4Board, which draws only that place's cards and keeps the
// one settings draft; with an older Ruby the v1-v3 page is drawn under Home only. hosted: the shell's one interval
// polls through api.current.load, so this page registers no interval of its own. onCaps(true|false|null) tells the
// shell whether Ruby describes v4 (null: no usable answer, keep what was known).
export function ControlsPage({ ctx, place = 'home', hosted = false, onCaps = null, onZone = null, api = null, forYou = [], go = null }) {
  const profile = useValue(host.state.profile)
  const viewport = useValue(host.state.viewport)
  const [view, setView] = useState({ phase: 'loading' })
  const [draft, setDraft] = useState(null)
  const [dirty, setDirty] = useState(false)
  const [confirm, setConfirm] = useState(null)
  const [pendingAction, setPendingAction] = useState(null)
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState(null)
  const [conflict, setConflict] = useState(null)
  const seqs = useRef({ read: 0, write: 0 })
  const dirtyRef = useRef(false)
  dirtyRef.current = dirty
  const sawV4 = useRef(false)
  const v4Unsaved = useRef(false)   // V4Board reports here whether its draft has unsaved changes

  const epoch = () => (typeof gatewayActivationEpoch === 'function' ? gatewayActivationEpoch() : 0)
  const ticket = (kind) => ({ kind, seq: ++seqs.current[kind], profile: host.state.profile.get(), epoch: epoch() })
  const alive = (t) => seqs.current[t.kind] === t.seq && host.state.profile.get() === t.profile && epoch() === t.epoch

  // A settings read that fails while the v4 page holds unsaved changes must not throw them away: the last good view
  // stays (marked stale, which blocks Save and Pause and is said in the Save bar) until a read succeeds again.
  const keepV4 = (failed) => setView((cur) => (cur.phase === 'ready' && isV4(cur.describe) && v4Unsaved.current
    ? { ...cur, stale: failed.code || (failed.error && failed.error.code) || 'no_answer' } : failed))
  const load = useCallback(async (resetDraft = false) => {
    if (host.state.profile.get() !== TARGET) return
    const t = ticket('read')
    try {
      const r = await ctx.rest('/state')
      if (!alive(t)) return
      if (!r.scope || r.scope.state !== 'ruby') return setView({ phase: 'scope', scope: r.scope || {} })
      if (!r.describe || !r.status) return keepV4({ phase: 'ruby_error', code: (r.ruby && r.ruby.code) || 'ruby_unavailable' })
      setView({ phase: 'ready', describe: r.describe, status: r.status })
      // The "waiting" note is retired once Ruby's own acknowledgement covers that revision (the chip says Loaded).
      const ack = r.status.loaded && r.status.effective ? r.status.effective.revision : null
      setMsg((m) => (m && m.waitRev && typeof ack === 'number' && ack >= m.waitRev ? null : m))
      if (resetDraft || !dirtyRef.current) {
        setDraft(isV4(r.describe) ? { v4: true } : draftFrom(r.status, r.describe))
        setDirty(false)
      }
    } catch (err) {
      if (!alive(t)) return
      keepV4({ phase: 'error', error: parseRestError(err) })
    }
  }, [ctx])

  useEffect(() => {
    seqs.current.read += 1
    seqs.current.write += 1
    setConfirm(null)
    setPendingAction(null)
    setMsg(null)
    setConflict(null)
    setDraft(null)
    setDirty(false)
    setBusy(false)
    sawV4.current = false
    if (profile !== TARGET) {
      setView({ phase: 'not_ruby' })
      return undefined
    }
    setView({ phase: 'loading' })
    load(true)
    return undefined
  }, [profile, ctx, load])
  // The poll is this page's own while it stands alone. Under the five-place shell (hosted) the shell's single
  // interval calls load through api, so one timer decides what the visible place needs.
  useEffect(() => {
    if (profile !== TARGET || hosted) return undefined
    const stop = ctx.setInterval(() => load(false), POLL_MS)
    return () => { if (typeof stop === 'function') stop() }
  }, [profile, ctx, load, hosted])
  if (api) api.current = { load }
  if (view.phase === 'ready') sawV4.current = isV4(view.describe)
  useEffect(() => {
    if (onCaps && view.phase !== 'loading') onCaps(view.phase === 'ready' ? isV4(view.describe) : null)
  }, [view, onCaps])
  // Issue #3: whether a time zone was ever saved, for the first-run step (startZoneInfo). A stale view says nothing.
  useEffect(() => {
    if (onZone && view.phase !== 'loading') onZone(view.phase === 'ready' && !view.stale ? startZoneInfo(view.status, view.describe) : null)
  }, [view, onZone])

  const edit = (fn) => {
    setDraft((d) => fn(structuredCloneSafe(d)))
    setDirty(true)
    setConfirm(null)
    setConflict(null)
  }

  // An open Confirm save is bound to the revision it was reviewed on: a poll that brings another one withdraws it.
  const curRev = view.phase === 'ready' && view.status ? settingsRevision(view.status) : null
  useEffect(() => {
    if (confirm && curRev !== null && curRev !== confirm.base_revision) {
      setConfirm(null)
      setMsg({ tone: 'warn', text: `Ruby\u2019s settings changed since you reviewed them (now rev ${curRev}). Nothing was saved; your draft is kept. Review again.` })
    }
  }, [curRev])

  const review = async () => {
    if (!draft || view.phase !== 'ready') return
    let settings
    try {
      settings = settingsFromDraft(draft, Date.now(), view.describe)
    } catch (err) {
      if (!err || err.code !== 'boost_window_unavailable') throw err
      setConfirm(null)
      setMsg({ tone: 'bad', text: `Not sent: the chosen Max support window is no longer available (boost_window_unavailable)${err.why ? ` \u2014 ${String(err.why).replace(/\.$/, '')}` : ''}. Choose again. Nothing was sent.` })
      return
    }
    const st = view.status
    const base = typeof st.revision === 'number' ? st.revision : (st.settings ? st.settings.revision : 0)
    const t = ticket('write')
    setBusy(true)
    setMsg(null)
    try {
      const pv = await ctx.rest('/preview', { method: 'POST', body: { target_profile: TARGET, base_revision: base, settings } })
      if (!alive(t)) return
      if (settings.support_boost) {
        const sb = pv.effects && pv.effects.support_budget
        if (!sb || !sb.nudges || sb.permissions_change !== false || sb.quiet_override !== false) {
          setMsg({ tone: 'bad', text: 'Ruby did not confirm the Max support numbers in its preview, so this cannot be saved. Nothing was saved.' })
          return
        }
      }
      if (settings.support_schedule) {
        const sc = pv.effects && pv.effects.support_schedule
        if (!sc || !sc.nudges || sc.permissions_change !== false || sc.quiet_override !== false ||
            sc.start !== settings.support_schedule.start || sc.end !== settings.support_schedule.end) {
          setMsg({ tone: 'bad', text: 'Ruby did not confirm the Max support hours in its preview, so this cannot be saved. Nothing was saved.' })
          return
        }
      }
      setConfirm({ ...pv, settings, base_revision: base, hadSchedule: !!(st.settings && st.settings.support_schedule) })
    } catch (err) {
      if (!alive(t)) return
      const x = parseRestError(err)
      setMsg({ tone: 'bad', text: `Not saved: ${errText(x.code, view.describe)}` })
    } finally {
      if (alive(t)) setBusy(false)
    }
  }

  const commit = async () => {
    if (!confirm) return
    const t = ticket('write')
    setBusy(true)
    try {
      const r = await ctx.rest('/commit', { method: 'POST', body: { target_profile: TARGET, intent: confirm.intent,
        base_revision: confirm.base_revision, digest: confirm.digest, settings: confirm.settings } })
      if (!alive(t)) return
      setConfirm(null)
      setDirty(false)
      setMsg({ tone: 'ok', waitRev: r.revision, text: isV2(view.describe)
        ? `Saved rev ${r.revision} \u2014 budget policy applies on save; waiting for Ruby's next tick acknowledgement. Current limits are reported below.`
        : `Saved rev ${r.revision} \u2014 waiting for Ruby to load it at its next check.` })
      await load(true)
    } catch (err) {
      if (!alive(t)) return
      const x = parseRestError(err)
      setConfirm(null)
      if (x.code === 'stale_revision') setConflict(x.current_revision)
      else setMsg({ tone: 'bad', text: `Not saved: ${errText(x.code, view.describe)}` })
    } finally {
      if (alive(t)) setBusy(false)
    }
  }

  const runControl = async (action) => {
    const t = ticket('write')
    setBusy(true)
    try {
      const it = await ctx.rest('/control/intent', { method: 'POST', body: { target_profile: TARGET, action } })
      if (!alive(t)) return
      const r = await ctx.rest('/control', { method: 'POST', body: { target_profile: TARGET, action, intent: it.intent } })
      if (!alive(t)) return
      const text = { hold_set: action === 'pause_1h' ? `Paused until ${fmtTime(r.expires_at)}.` : `Stopped until ${fmtTime(r.expires_at)}; pending asks cancelled.`,
        hold_kept: r.stop ? 'Ruby kept the existing hold and cancelled pending questions.' : 'Ruby kept the existing hold.', lifted: 'Resumed.', none: 'Ruby was not paused.',
        refused: 'Held by the operator \u2014 only rubyctl on the Mac can lift it.' }[r.outcome] || r.outcome
      setMsg({ tone: r.outcome === 'refused' || r.outcome === 'hold_kept' ? 'warn' : 'ok', text })
      setPendingAction(null)
      await load(false)
    } catch (err) {
      if (!alive(t)) return
      setMsg({ tone: 'bad', text: `Not done: ${errText(parseRestError(err).code, view.describe)}` })
    } finally {
      if (alive(t)) setBusy(false)
    }
  }

  const wide = viewport && typeof viewport.width === 'number' ? viewport.width >= 760 : true
  const shell = (...kids) => e('div', { className: 'rc', 'data-wide': String(wide), role: 'region', 'aria-label': 'Ruby Controls' },
    e('div', { className: 'rc-head' }, e('h1', null, 'Ruby Controls'), e('span', { className: 'rc-chip' }, `Profile: ${TARGET}`)), ...kids)

  // Without a usable v4 answer the page has one thing to say; it says it under Home, and under Schedule / Style
  // only when those places were offered because Ruby described v4 before (so they never go blank).
  if (!(view.phase === 'ready' && draft && isV4(view.describe)) && place !== 'home' && !(sawV4.current && view.phase !== 'ready' && (place === 'schedule' || place === 'style'))) return null
  if (view.phase === 'not_ruby') {
    return shell(e('div', { className: 'rc-msg', 'data-tone': 'warn' },
      `This window is on the \u201c${profile}\u201d profile. Switch to the Ruby profile to change Ruby\u2019s controls. Nothing here can change another profile.`))
  }
  if (view.phase === 'loading' || (view.phase === 'ready' && !draft)) return shell(e('p', { className: 'rc-muted' }, 'Loading Ruby\u2019s controls\u2026'))
  if (view.phase === 'error') {
    return shell(e('div', { className: 'rc-msg', 'data-tone': 'bad' },
      `The Ruby Controls backend is not available for this profile (${view.error.status || 'no answer'}: ${view.error.code}). It must be installed and enabled for the Ruby profile.`),
      e('button', { type: 'button', onClick: () => load(true) }, 'Retry'))
  }
  if (view.phase === 'scope') {
    const s = view.scope
    const text = s.state === 'not_ruby_profile' ? `This backend serves the \u201c${s.profile}\u201d profile. Switch to the Ruby profile to change Ruby\u2019s controls.`
      : s.state === 'ruby_not_installed' ? 'Ruby is not installed in this profile (no ruby_controls.py).' : `Refused: ${s.state}.`
    return shell(e('div', { className: 'rc-msg', 'data-tone': 'warn' }, text))
  }
  if (view.phase === 'ruby_error') {
    return shell(e('div', { className: 'rc-msg', 'data-tone': 'bad' }, `Ruby did not answer (${view.code}). Nothing was changed.`),
      e('button', { type: 'button', onClick: () => load(true) }, 'Retry'))
  }

  if (isV4(view.describe)) return e(V4Board, { ctx, desc: view.describe, st: view.status, reload: load, place, wide, forYou, go, stale: view.stale || null, unsaved: v4Unsaved })

  const desc = view.describe
  const st = view.status
  const stops = desc.dims
  const d = draft
  const eff = st.effective
  const saved = st.settings
  const hold = st.hold || { held: false }
  const disabled = busy

  const v2 = isV2(desc)
  // Header chips describe acknowledgement, not whether the current budget applies.
  const runtimeChip = hold.held
    ? (hold.by === 'operator' ? ['Held by the operator', 'bad']
      : [hold.command === 'stop_today' ? `Stopped until ${fmtTime(hold.expires_at)}` : `Paused until ${fmtTime(hold.expires_at)}`, 'warn'])
    : [`Running \u00b7 ${(st.permissions && st.permissions.mode && st.permissions.mode.mode) || 'mode unknown'}`, 'ok']
  let loadChip
  if (st.settings_state === 'invalid') loadChip = [`Settings unreadable (${st.settings_code}) \u2014 Ruby uses installed behaviour`, 'bad']
  else if (saved && st.loaded && eff) loadChip = [`Loaded rev ${eff.revision} \u00b7 ${fmtTime(eff.observed_at)}${v2 ? ' (last tick acknowledgement)' : ''}`, 'ok']
  else if (saved) loadChip = [`Saved rev ${saved.revision} \u00b7 waiting for Ruby${v2 ? "'s next tick acknowledgement" : ''}`, 'warn']
  else loadChip = [eff ? `Using installed behaviour \u00b7 seen ${fmtTime(eff.observed_at)}` : 'Using installed behaviour', null]

  // numbers
  const curC = eff && eff.applied ? eff.applied.checks_level : 'current'
  const curN = eff && eff.applied ? eff.applied.nudges_level : 'current'
  const sbEff = v2 ? currentBudget(st) : null
  const nowN = v2 ? (sbEff && sbEff.nudges) : desc.nudges[curN]
  const tag = sbEff && sbEff.active ? ' (Max support)' : ''
  const staleBoost = v2 && boostPastExpiry(st)
  const limit = (key, prefix, suffix = '') => staleBoost ? 'Unknown \u2014 Max support ended; awaiting Ruby'
    : nowN ? `${prefix}${nowN[key]}${suffix}${tag}` : 'Unknown (not reported)'
  const rows = [
    ...['weekday', 'evening', 'weekend'].map((b) => [`Check-ins, ${BAND[b]}`, v2 && !(eff && eff.applied) ? 'Not yet acknowledged' : `every ${desc.checks[curC][b]} min`, `every ${desc.checks[d.support.checks][b]} min`]),
    ['Texts per weekday', limit('weekday', 'at most '), `at most ${desc.nudges[d.support.nudges].weekday} per weekday`],
    ['Texts per weekend day', limit('weekend', 'at most '), `at most ${desc.nudges[d.support.nudges].weekend}`],
    ['Texts per hour', limit('hour', 'at most '), `at most ${desc.nudges[d.support.nudges].hour}`],
    ['Gap between texts', limit('gap_min', '', ' min'), `${desc.nudges[d.support.nudges].gap_min} min`]
  ]
  const presetIdx = Math.max(0, stops.indexOf(d.support.preset === 'custom' ? 'current' : d.support.preset))
  const setLevel = (key) => (ev) => {
    const lvl = stops[Number(ev.target.value)] || 'current'
    edit((x) => {
      if (key === 'intensity') x.support = { preset: lvl, checks: lvl, nudges: lvl }
      else {
        x.support[key] = lvl
        x.support.preset = x.support.checks === x.support.nudges ? x.support.checks : 'custom'
      }
      return x
    })
  }
  const slider = (name, idx, label) => e('div', null,
    e('label', { htmlFor: `rc-${name}`, className: 'rc-muted' }, label),
    e('datalist', { id: `rc-${name}-ticks` }, stops.map((s, i) => e('option', { key: s, value: String(i), label: LABEL[s] }))),
    e('input', { id: `rc-${name}`, type: 'range', name, list: `rc-${name}-ticks`, min: 0, max: stops.length - 1, step: 1, value: String(idx), disabled: disabled || (name === 'intensity' && d.customize),
      'aria-valuetext': valueText(desc, stops[idx]), onChange: setLevel(name) }),
    e('div', { className: 'rc-stops', 'aria-hidden': 'true', style: { '--rc-n': stops.length } }, stops.map((s, i) => e('span', { key: s, 'data-on': String(i === idx) }, LABEL[s]))))

  const check = (name, checked, onChange, title, note) => e('label', { className: 'rc-check' },
    e('input', { type: 'checkbox', name, checked: !!checked, disabled, onChange }),
    e('span', null, e('span', null, title), note ? e('span', { className: 'rc-muted' }, note) : null))

  const counters = st.counters || {}
  const ov = st.override || {}
  const perms = st.permissions || {}
  const boostChosen = v2 && !!(d.boostOn || d.boost)
  const overrideChosen = !!(d.overrideLevel || d.override)

  // ---------- v2: temporary Max support ----------
  let maxCard = null
  if (v2) {
    const pol = desc.support_budget
    const n = pol.nudges
    const hc = pol.hard_ceiling
    const dp = pol.dayplan || {}
    const kl = pol.kind_limits || {}
    const dm = pol.duration_minutes
    const sq = pol.support_quiet || []
    const savedBoost = saved && saved.support_boost
    const opts = boostOptions(desc, Date.now())
    const endedInDraft = !d.boost && boostInWindow(st)
    const channels = (pol.channels || []).map((c) => CHANNEL_LABEL[c] || c).join(' and ')
    let editor
    if (d.boost) {
      editor = e('div', { className: 'rc-row' },
        e('button', { type: 'button', disabled, onClick: () => edit((x) => { x.boost = null; return x }) }, 'End Max support now'),
        e('span', { className: 'rc-muted' }, `Saved until ${fmtTime(d.boost.expires_at)}; ending it takes a save.`))
    } else if (endedInDraft) {
      editor = e('div', { className: 'rc-row' },
        e('span', null, 'Max support ends when you save.'),
        e('button', { type: 'button', disabled, onClick: () => edit((x) => { x.boost = boostInWindow(st); return x }) }, 'Keep Max support'))
    } else {
      const offReason = overrideChosen ? 'Max support is not available while a temporary change is chosen; clear that first.'
        : (!opts.available ? opts.why : null)
      editor = e('div', null,
        e('div', { className: 'rc-row' },
          e('label', { className: 'rc-check' },
            e('input', { type: 'checkbox', name: 'boost_on', checked: !!d.boostOn, disabled: disabled || (!d.boostOn && !!offReason),
              onChange: () => edit((x) => {
                x.boostOn = !x.boostOn
                if (x.boostOn && !opts.options.some((o) => o.ok && o.value === x.boostDuration)) x.boostDuration = (opts.options.find((o) => o.ok) || {}).value || '60'
                return x
              }) }),
            e('span', null, e('span', null, 'Turn on temporary Max support'),
              e('span', { className: 'rc-muted' }, 'Off unless you turn it on here and confirm the save. Ends by itself.'))),
          e('label', { htmlFor: 'rc-bd' }, 'For'),
          e('select', { id: 'rc-bd', name: 'boost_duration', value: d.boostDuration, disabled: disabled || !d.boostOn,
            onChange: (ev) => { const v = ev.target.value; edit((x) => { x.boostDuration = v; return x }) } },
            opts.options.map((o) => e('option', { key: o.value, value: o.value, disabled: !o.ok }, o.label)))),
        offReason && !d.boostOn ? e('p', { className: 'rc-muted' }, offReason) : null,
        d.boostOn ? e('p', { className: 'rc-muted' }, opts.expiresFor(d.boostDuration) !== null
          ? `Would end at ${fmtTime(new Date(opts.expiresFor(d.boostDuration)).toISOString())} if saved now.`
          : 'This choice is not available now; choose another.') : null)
    }
    maxCard = e('section', { className: 'rc-card rc-span', 'aria-label': 'Temporary Max support' },
      e('h2', null, 'Temporary Max support'),
      e('p', { 'data-rc': 'boost-saved' }, savedBoost ? `Saved: Max support ${fmtTime(savedBoost.set_at)} \u2013 ${fmtTime(savedBoost.expires_at)}` : 'Saved: none'),
      e('p', { 'data-rc': 'boost-state' }, boostStateText(st)),
      editor,
      e('p', null, `While on: at most ${n.weekday} texts per weekday, ${n.weekend} per weekend day, ${n.hour} per hour, at least ${n.gap_min} min apart` +
        (dp.weekday ? ` (Day Driver ${dp.weekday} per weekday, ${dp.weekend} per weekend day, ${dp.per_hour} per hour).` : '.')),
      e('p', { className: 'rc-muted' }, [
        kl.reset ? `Resets: ${kl.reset.day} a day, at least ${kl.reset.min_gap_min / 60} h apart.` : '',
        kl.checkin ? `Agreed check-ins: ${kl.checkin.day} a day.` : '',
        kl.conversation ? `Replies in a conversation: only within ${kl.conversation.window_min} min of your reply, ${kl.conversation.hour} per hour, ${kl.conversation.day} a day.` : '',
        `All of them count toward one shared daily and hourly limit${channels ? ` across ${channels}` : ''}.`].filter(Boolean).join(' ')),
      e('p', { className: 'rc-muted' }, `Hard ceiling: ${hc.weekday} per weekday, ${hc.weekend} per weekend day, ${hc.per_hour} per hour. Lasts ${dm.min} min to ${dm.max / 60} h and ends by ${pol.quiet_start || '22:00'} (${desc.bands_timezone}); then Ruby returns to your saved level by itself.`),
      e('div', { className: 'rc-note' }, `Never changes: quiet hours, check-in cadence, permissions, grants, privacy rules, pause and stop. Resets and check-ins are never sent ${sq[0] || '22:30'}\u2013${sq[1] || '08:00'}.`))
  }

  // ---------- v3: daily Max support hours ----------
  let hoursCard = null
  if (isV3(desc)) {
    const pol = desc.support_schedule
    const n = desc.support_budget.nudges
    const tz = desc.bands_timezone
    const savedSched = saved && saved.support_schedule
    const problem = d.scheduleOn ? scheduleProblem(d.schedule.start, d.schedule.end, desc) : null
    const setT = (k) => (ev) => { const v = ev.target.value; edit((x) => { x.schedule[k] = v; return x }) }
    hoursCard = e('section', { className: 'rc-card rc-span', 'aria-label': 'Max support hours' },
      e('h2', null, 'Max support hours'),
      e('p', { 'data-rc': 'hours-now' }, scheduleNowText(st, tz)),
      e('p', { className: 'rc-muted', 'data-rc': 'hours-saved' }, savedSched ? `Saved: every day ${savedSched.start}\u2013${savedSched.end} (${tz})` : 'Saved: off'),
      check('schedule_on', d.scheduleOn, () => edit((x) => { x.scheduleOn = !x.scheduleOn; return x }), 'Max support every day',
        'Repeats every day in these hours until you turn it off here and save.'),
      e('div', { className: 'rc-win' },
        e('span', null, 'From'),
        e('input', { type: 'time', name: 'schedule_start', 'aria-label': 'Max support start', value: d.schedule.start, min: pol.allowed[0], max: pol.allowed[1], step: 900,
          disabled: disabled || !d.scheduleOn, onChange: setT('start') }),
        e('span', null, 'to'),
        e('input', { type: 'time', name: 'schedule_end', 'aria-label': 'Max support end', value: d.schedule.end, min: pol.allowed[0], max: pol.allowed[1], step: 900,
          disabled: disabled || !d.scheduleOn, onChange: setT('end') })),
      problem ? e('p', { className: 'rc-muted', 'data-rc': 'hours-problem', role: 'alert' }, problem) : null,
      e('p', null, `In these hours: at most ${n.weekday} texts per weekday, ${n.weekend} per weekend day, ${n.hour} per hour, at least ${n.gap_min} min apart; outside them Ruby uses your saved level.`),
      e('div', { className: 'rc-note' }, `Between ${pol.allowed[0]} and ${pol.allowed[1]} (${tz}) only: quiet hours never change, and Max never messages ${pol.allowed[1]}\u2013${pol.allowed[0]}. Pause and Stop always win (Stop ends Max for the rest of that day). Permissions never change.`))
  }

  // ---------- v2: behaviour view ----------
  let runtimeRows
  if (v2) {
    const bv = behaviorView(st)
    const kl = desc.support_budget.kind_limits || {}
    const sup = counters.support || {}
    runtimeRows = [
      e('dt', { key: 'a' }, 'Next check slot'), e('dd', { key: 'b', 'data-rc': 'next-slot' }, st.next_check ? `${fmtTime(st.next_check)} \u2014 when Ruby next looks; not a promised text` : (hold.held ? 'after the hold is lifted' : '\u2014')),
      e('dt', { key: 'c' }, 'Next promised check-in'), e('dd', { key: 'd', 'data-rc': 'next-promise' }, bv.next),
      e('dt', { key: 'e' }, 'Open promises'), e('dd', { key: 'f', 'data-rc': 'promises' }, bv.promises
        ? [bv.promises.items.length ? `${typeof bv.promises.open === 'number' ? bv.promises.open : bv.promises.items.length} open` : 'None open',
          bv.promises.items.length ? e('ul', { key: 'l', className: 'rc-list' }, bv.promises.items.map((it, i) => e('li', { key: i },
            `due ${fmtTime(it.due_at)} \u00b7 ${it.will_send_at ? `will send ${fmtTime(it.will_send_at)}` : 'send time not scheduled'} \u00b7 ${KIND_LABEL[it.kind] || it.kind} \u00b7 ${it.state}`))) : null]
        : bv.unknown),
      e('dt', { key: 'g' }, 'Recently held back'), e('dd', { key: 'h', 'data-rc': 'suppression' }, bv.supp
        ? (bv.supp.last.length ? e('ul', { className: 'rc-list' }, bv.supp.last.map((it, i) => e('li', { key: i },
          `${fmtTime(it.at)} \u00b7 ${KIND_LABEL[it.kind] || it.kind} \u00b7 ${REASON_LABEL[it.reason] || it.reason}`))) : 'Nothing held back recently')
        : bv.unknown),
      e('dt', { key: 'i' }, 'Texts'), e('dd', { key: 'j' }, `${countersText(st.counters)}${counters.boost ? (staleBoost ? ' (Max support caps as last reported; ended, awaiting Ruby)' : ' (Max support caps)') : ''}`),
      e('dt', { key: 'k' }, 'Support texts today'), e('dd', { key: 'l' }, counters.state !== undefined || !st.counters ? `Unknown (${st.counters ? String(counters.state) : 'not reported'})`
        : kl.reset && kl.checkin && kl.conversation
        ? `resets ${sup.reset ?? 0} of ${kl.reset.day} \u00b7 check-ins ${sup.checkin ?? 0} of ${kl.checkin.day} \u00b7 conversation ${sup.conversation ?? 0} of ${kl.conversation.day}` : 'unavailable'),
      e('dt', { key: 'm' }, 'Last tick acknowledgement'), e('dd', { key: 'n' }, eff ? `rev ${eff.revision} at ${fmtTime(eff.observed_at)} (${eff.source_state})` : 'not yet'),
      e('dt', { key: 'o' }, 'Quiet hours now'), e('dd', { key: 'p' }, st.dnd_active ? 'on' : 'off')]
  }

  return shell(
    e('div', { className: 'rc-head' },
      e('span', { className: 'rc-chip', 'data-tone': runtimeChip[1] }, runtimeChip[0]),
      e('span', { className: 'rc-chip', 'data-rc': 'load', 'data-tone': loadChip[1] || undefined }, loadChip[0])),
    msg ? e('div', { className: 'rc-msg', 'data-tone': msg.tone, role: 'status' }, msg.text) : null,
    conflict !== null ? e('div', { className: 'rc-msg', 'data-tone': 'warn', role: 'alert' },
      `Changed elsewhere (now rev ${conflict}). Your draft is kept; reload to see the latest before saving again.`,
      ' ', e('button', { type: 'button', onClick: () => { setConflict(null); load(true) } }, 'Reload latest')) : null,
    e('div', { className: 'rc-grid' },
      e('section', { className: 'rc-card rc-span', 'aria-label': 'Pause and resume' },
        e('h2', null, 'Pause or stop'),
        e('div', { className: 'rc-row' },
          pendingAction ? [
            e('span', { key: 'q' }, { pause_1h: 'Pause Ruby for 1 hour?', stop_today: 'Stop Ruby until 04:00 tomorrow and cancel pending asks?', resume: 'Resume Ruby now?' }[pendingAction]),
            e('button', { key: 'y', type: 'button', 'data-kind': pendingAction === 'stop_today' ? 'danger' : 'primary', disabled, onClick: () => runControl(pendingAction) },
              { pause_1h: 'Confirm pause', stop_today: 'Confirm stop', resume: 'Confirm resume' }[pendingAction]),
            e('button', { key: 'n', type: 'button', disabled, onClick: () => setPendingAction(null) }, 'Cancel')
          ] : [
            e('button', { key: 'p', type: 'button', disabled: disabled || (hold.held && hold.by === 'operator'), onClick: () => setPendingAction('pause_1h') }, 'Pause 1 hour'),
            e('button', { key: 's', type: 'button', 'data-kind': 'danger', disabled: disabled || (hold.held && hold.by === 'operator'), onClick: () => setPendingAction('stop_today') }, 'Stop for today'),
            e('button', { key: 'r', type: 'button', disabled: disabled || !hold.held || !hold.liftable_from_ui, onClick: () => setPendingAction('resume') }, 'Resume')
          ]),
        hold.held && hold.by === 'operator' ? e('p', { className: 'rc-muted' }, 'Held by the operator (rubyctl or an automatic safety stop). Only rubyctl on the Mac can lift it.') : null),

      e('section', { className: 'rc-card rc-span', 'aria-label': 'Support intensity' },
        e('h2', null, 'Support intensity'),
        d.support.preset === 'current' ? e('p', { className: 'rc-muted' }, 'Current (installed) \u2014 Ruby\u2019s behaviour as installed. Move the slider to choose a level; nothing changes until you save.') : null,
        slider('intensity', presetIdx, 'How often Ruby checks in and how many texts it may send'),
        check('customize', d.customize, () => edit((x) => { x.customize = !x.customize; return x }), 'Adjust check-ins and nudges separately'),
        d.customize ? e('div', { className: 'rc-grid' },
          slider('checks', Math.max(0, stops.indexOf(d.support.checks)), 'Check-ins (observation cadence; each check is light, the local model runs only when something changed)'),
          slider('nudges', Math.max(0, stops.indexOf(d.support.nudges)), 'Nudges (texts Ruby may send)')) : null,
        e('div', { className: 'rc-scroll' }, e('table', null,
          e('thead', null, e('tr', null, e('th', null, ''), e('th', null, 'Now in effect'), e('th', null, 'Your draft'))),
          e('tbody', null, (v2 ? rows.slice(3) : rows).map(([k, a, b]) => e('tr', { key: k }, e('td', null, k), e('td', null, a), e('td', { 'data-changed': String(!b.startsWith(a)) }, b)))))),
        v2 ? e('p', { className: 'rc-muted' }, 'Current text limits are resolved by Ruby from saved policy now, independently of the last tick. Pause, quiet hours and other gates can still prevent sending. The gap applies to unsolicited texts; agreed check-ins and conversation replies skip only this gap.') : null,
        v2 ? e('div', { className: 'rc-scroll' }, e('table', { 'aria-label': 'Check-in cadence acknowledgement' },
          e('thead', null, e('tr', null, e('th', null, 'Check-in cadence'), e('th', null, 'Last tick acknowledgement'), e('th', null, 'Your draft'))),
          e('tbody', null, rows.slice(0, 3).map(([k, a, b]) => e('tr', { key: k }, e('td', null, k), e('td', null, a), e('td', null, b)))))) : null,
        e('p', { className: 'rc-muted' }, `Upper limit for every level: ${desc.envelope.weekday} texts per weekday, ${desc.envelope.weekend} per weekend day, ${desc.envelope.per_hour} per hour; the first morning brief, plan and digest stay as installed; overnight stays silent.${isV3(desc) ? ' Only Max support (below: your daily hours or a temporary window) goes above this.' : v2 ? ' Only temporary Max support (below) goes above this, for a few hours at most.' : ''}`),
        e('div', { className: 'rc-note' }, 'Write permissions never change here \u2014 sources, grants, action levels and privacy rules stay exactly as configured with rubyctl.')),

      hoursCard,

      maxCard,

      e('section', { className: 'rc-card', 'aria-label': 'Temporary change' },
        e('h2', null, 'Temporary change'),
        ov.active ? e('p', null, `Active: ${LABEL[ov.level]} until ${fmtTime(ov.expires_at)}, then back to your saved setting.`) : null,
        ov.expired ? e('p', { className: 'rc-muted' }, `Last temporary change ended ${fmtTime(ov.expires_at)}; your saved setting is back.`) : null,
        e('div', { className: 'rc-row' },
          e('label', { htmlFor: 'rc-ovl' }, 'Level'),
          e('select', { id: 'rc-ovl', name: 'override_level', value: d.overrideLevel, disabled: disabled || boostChosen, onChange: (ev) => { const v = ev.target.value; edit((x) => { x.overrideLevel = v; return x }) } },
            e('option', { value: '' }, d.override ? 'Keep current temporary change' : 'None'),
            desc.presets.map((l) => e('option', { key: l, value: l }, LABEL[l]))),
          e('label', { htmlFor: 'rc-ovd' }, 'For'),
          e('select', { id: 'rc-ovd', name: 'override_duration', value: d.overrideDuration, disabled: disabled || !d.overrideLevel, onChange: (ev) => { const v = ev.target.value; edit((x) => { x.overrideDuration = v; return x }) } },
            e('option', { value: '60' }, '1 hour'), e('option', { value: '180' }, '3 hours'), e('option', { value: 'eod' }, 'Until 22:00 today'))),
        d.override ? e('button', { type: 'button', disabled, onClick: () => edit((x) => { x.override = null; x.overrideLevel = ''; return x }) }, 'Clear temporary change') : null,
        boostChosen ? e('p', { className: 'rc-muted' }, 'Not available while temporary Max support is on or saved.') : null,
        e('p', { className: 'rc-muted' }, 'Returns to your saved setting automatically, also after a restart.')),

      e('section', { className: 'rc-card', 'aria-label': 'Quiet hours' },
        e('h2', null, 'Quiet hours'),
        check('dnd_enabled', d.dnd.enabled, () => edit((x) => { x.dnd.enabled = !x.dnd.enabled; return x }), 'Do not disturb', 'Only makes Ruby quieter; it never opens hours outside Ruby\u2019s schedule.'),
        e('div', { className: 'rc-row' },
          e('label', { htmlFor: 'rc-tz' }, 'Time zone'),
          e('select', { id: 'rc-tz', name: 'dnd_timezone', value: d.dnd.timezone, disabled: disabled || !d.dnd.enabled, onChange: (ev) => { const v = ev.target.value; edit((x) => { x.dnd.timezone = v; return x }) } },
            zones(d.dnd.timezone).map((z) => e('option', { key: z, value: z }, z)))),
        ['weekday', 'weekend'].map((k) => e('div', { key: k, className: 'rc-win' },
          e('label', { className: 'rc-check' }, e('input', { type: 'checkbox', name: `dnd_${k}_on`, checked: d.dnd[`${k}On`], disabled: disabled || !d.dnd.enabled,
            onChange: () => edit((x) => { x.dnd[`${k}On`] = !x.dnd[`${k}On`]; return x }) }), e('span', null, k === 'weekday' ? 'Mon\u2013Fri nights' : 'Sat\u2013Sun nights')),
          e('input', { type: 'time', name: `dnd_${k}_start`, 'aria-label': `${k} quiet start`, value: d.dnd[k].start, disabled: disabled || !d.dnd.enabled || !d.dnd[`${k}On`],
            onChange: (ev) => { const v = ev.target.value; edit((x) => { x.dnd[k].start = v; return x }) } }),
          e('span', null, 'to'),
          e('input', { type: 'time', name: `dnd_${k}_end`, 'aria-label': `${k} quiet end`, value: d.dnd[k].end, disabled: disabled || !d.dnd.enabled || !d.dnd[`${k}On`],
            onChange: (ev) => { const v = ev.target.value; edit((x) => { x.dnd[k].end = v; return x }) } }))),
        e('p', { className: 'rc-muted' }, 'A window that ends earlier than it starts runs past midnight and belongs to the day it starts.'),
        check('busy_suppression', d.busy_suppression, () => edit((x) => { x.busy_suppression = !x.busy_suppression; return x }), 'Hold texts during busy calendar events', 'Enforced by Ruby from its calendar snapshot; no effect without a calendar source.')),

      e('section', { className: 'rc-card', 'aria-label': 'Follow-through' },
        e('h2', null, 'Follow-through'),
        FOLLOW_ROWS.map(([k, t, note]) => e('div', { key: k }, check(k, d.follow_through[k], () => edit((x) => { x.follow_through[k] = !x.follow_through[k]; return x }), t, note))),
        e('div', { className: 'rc-row' },
          e('label', { htmlFor: 'rc-tone' }, 'Tone'),
          e('select', { id: 'rc-tone', name: 'tone', value: d.follow_through.tone, disabled, onChange: (ev) => { const v = ev.target.value; edit((x) => { x.follow_through.tone = v; return x }) } },
            desc.tones.map((t) => e('option', { key: t, value: t }, TONE_LABEL[t] || t)))),
        e('p', { className: 'rc-muted' }, 'Tone and starting help are guidance to Ruby\u2019s local model, not guarantees.')),

      e('section', { className: 'rc-card', 'aria-label': 'Runtime' },
        e('h2', null, 'Runtime'),
        v2 ? e('dl', null, runtimeRows) : e('dl', null,
          e('dt', null, 'Next check'), e('dd', null, st.next_check ? fmtTime(st.next_check) : (hold.held ? 'after the hold is lifted' : '\u2014')),
          e('dt', null, 'Texts'), e('dd', null, countersText(st.counters)),
          e('dt', null, 'Last seen by Ruby'), e('dd', null, eff ? `rev ${eff.revision} at ${fmtTime(eff.observed_at)} (${eff.source_state})` : 'not yet'),
          e('dt', null, 'Quiet hours now'), e('dd', null, st.dnd_active ? 'on' : 'off'))),

      e('section', { className: 'rc-card', 'aria-label': 'Permissions and sources (read only)' },
        e('h2', null, 'Permissions & sources (read only)'),
        e('dl', null,
          e('dt', null, 'Mode'), e('dd', null, perms.mode && perms.mode.state === 'ok' ? `${perms.mode.mode} \u00b7 ramp ${perms.mode.ramp}` : 'unavailable'),
          e('dt', null, 'Sources'), e('dd', null, perms.sources && perms.sources.state === 'ok' ? (perms.sources.configured.join(', ') || 'none configured') : 'unavailable (no collectors config readable)'),
          e('dt', null, 'Action levels'), e('dd', null, perms.actions && perms.actions.state === 'ok'
            ? (Object.entries(perms.actions.levels).map(([a, l]) => `${a}: ${l}`).join(', ') || 'none') : 'unavailable')),
        e('p', { className: 'rc-muted' }, perms.note || 'Read only. Change sources and permissions with rubyctl; consent is given per action in Ruby\u2019s own chat.'))),

    e('div', { className: 'rc-bar' },
      confirm ? [
        e('span', { key: 'c', className: 'rc-muted', 'data-rc': 'confirm' }, confirmText(confirm, v2 ? boostInWindow(st) : null)),
        e('button', { key: 'x', type: 'button', disabled, onClick: () => setConfirm(null) }, 'Cancel'),
        e('button', { key: 'y', type: 'button', 'data-kind': 'primary', disabled, onClick: commit }, 'Confirm save')
      ] : [
        dirty ? e('button', { key: 'r', type: 'button', disabled, onClick: () => { setDraft(draftFrom(st, desc)); setDirty(false) } }, 'Revert') : null,
        e('button', { key: 's', type: 'button', 'data-kind': 'primary', disabled, onClick: review }, 'Review changes')
      ]))
}


// ======================================================================================================
// v4 (0.4.0): one slider with Max, "When is Ruby on", "Just for now", the day-by-hour strip (Beta 7: spread over
// Home, Schedule, Style and Setup by V4Board's place; see ControlsRoot).
// Rendered only when Ruby describes ruby-controls/v4 (an older Ruby keeps the v1-v3 page above).
// Every number comes from Ruby's describe / preview / status; every time is shown in Ruby's timezone.
// ======================================================================================================
const SCHEMA_V4 = 'ruby-controls/v4'

// W2: the v4 hours zone picker. ICU lists some zones under their old names (Asia/Calcutta, Asia/Katmandu, no UTC);
// the picker offers the current IANA names instead and keeps the saved zone even when it is not listed. Only names
// this runtime can format are offered; Ruby validates again on preview and save and refuses anything else.
// The same list as ZONE_RENAMED in core/rubyctl.py (the install note); a core test compares the two. The UTC family
// (Etc/GMT, GMT, Zulu, ...) is named UTC.
const ZONE_RENAMED = { 'Asia/Calcutta': 'Asia/Kolkata', 'Asia/Katmandu': 'Asia/Kathmandu', 'Asia/Saigon': 'Asia/Ho_Chi_Minh',
  'Asia/Rangoon': 'Asia/Yangon', 'Europe/Kiev': 'Europe/Kyiv', 'America/Godthab': 'America/Nuuk', 'Atlantic/Faeroe': 'Atlantic/Faroe',
  'Asia/Ulan_Bator': 'Asia/Ulaanbaatar', 'Pacific/Enderbury': 'Pacific/Kanton', 'Pacific/Truk': 'Pacific/Chuuk',
  'Pacific/Ponape': 'Pacific/Pohnpei', 'Asia/Dacca': 'Asia/Dhaka', 'Asia/Thimbu': 'Asia/Thimphu',
  'America/Buenos_Aires': 'America/Argentina/Buenos_Aires', 'America/Cordoba': 'America/Argentina/Cordoba',
  'America/Catamarca': 'America/Argentina/Catamarca', 'America/Jujuy': 'America/Argentina/Jujuy',
  'America/Mendoza': 'America/Argentina/Mendoza', 'America/Indianapolis': 'America/Indiana/Indianapolis',
  'America/Louisville': 'America/Kentucky/Louisville', 'America/Coral_Harbour': 'America/Atikokan', 'Africa/Asmera': 'Africa/Asmara',
  'Etc/UTC': 'UTC', 'Etc/UCT': 'UTC', 'Etc/GMT': 'UTC', 'Etc/GMT0': 'UTC', 'Etc/GMT+0': 'UTC', 'Etc/GMT-0': 'UTC',
  'Etc/Greenwich': 'UTC', 'Etc/Universal': 'UTC', 'Etc/Zulu': 'UTC', 'GMT': 'UTC', 'GMT0': 'UTC', 'GMT+0': 'UTC', 'GMT-0': 'UTC',
  'Greenwich': 'UTC', 'UCT': 'UTC', 'Universal': 'UTC', 'Zulu': 'UTC' }
const formats = (z) => { try { new Intl.DateTimeFormat('en-US', { timeZone: z }); return true } catch { return false } }
let HOURS_ZONES = null
export function hoursZones(current) {
  if (!HOURS_ZONES) {
    let list = []
    try {
      list = typeof Intl.supportedValuesOf === 'function' ? Intl.supportedValuesOf('timeZone') : []
    } catch {
      list = []
    }
    const set = new Set(['UTC', 'America/New_York'])
    for (const z of list.length ? list : ['America/Chicago', 'America/Denver', 'America/Los_Angeles', 'Europe/London']) {
      const name = ZONE_RENAMED[z] && formats(ZONE_RENAMED[z]) ? ZONE_RENAMED[z] : z
      set.add(name)
    }
    HOURS_ZONES = [...set].sort()
  }
  return typeof current === 'string' && current && !HOURS_ZONES.includes(current) ? [...HOURS_ZONES, current].sort() : HOURS_ZONES
}
// "22:00" today, "08:00 tomorrow", "09:00 Sat" — Ruby's timezone, never the device's.
export const rt = (iso, tz, nowMs = Date.now()) => { const w = wallText(iso, tz, nowMs); return typeof w === 'string' ? w : w.day === 'today' ? w.time : `${w.time} ${w.day}` }
export const LEVELS5 = ['quiet', 'balanced', 'active', 'close', 'max']
export const STRIP = ['off', 'quiet', 'balanced', 'active', 'close', 'max']
export const DAYS = ['mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun']
const WEEKDAYS = DAYS.slice(0, 5)
const WEEKENDS = DAYS.slice(5)
const DAY_LABEL = { mon: 'Mon', tue: 'Tue', wed: 'Wed', thu: 'Thu', fri: 'Fri', sat: 'Sat', sun: 'Sun' }
export const NAME5 = { off: 'Off', current: 'Starting settings', quiet: 'Quiet', balanced: 'Balanced', active: 'Active', close: 'Close', max: 'Max', custom: 'Custom' }
const JUST_MINUTES = [60, 120, 180, 240]
export const isV4 = (desc) => !!(desc && desc.schema === SCHEMA_V4 && desc.level_table && Array.isArray(desc.strip_levels))
export const mins = (s) => { const [h, m] = String(s).split(':'); return Number(h) * 60 + Number(m) }
export const hhmm = (m) => `${String(Math.floor(m / 60)).padStart(2, '0')}:${String(m % 60).padStart(2, '0')}`

// Same words as Ruby's intensity.summary(): "8 am\u20135 pm: Max", "5\u20137 pm: Balanced".
export function clock12(m) {
  if (m === 1440) return 'midnight'
  const h = Math.floor(m / 60) % 24; const mm = m % 60
  const suf = h < 12 ? 'am' : 'pm'
  const h12 = h % 12 || 12
  return `${h12}${mm ? ':' + String(mm).padStart(2, '0') : ''} ${suf}`
}
export function rangeText(s, e) {
  let a = clock12(s); const b = clock12(e)
  // "9–11 am" when both ends share am / pm and run forwards; an end before its start keeps both ("11 pm–9 pm").
  if (a.split(' ').pop() === b.split(' ').pop() && e !== 1440 && s < e) a = a.split(' ').slice(0, -1).join(' ')
  return `${a}\u2013${b}`
}

// Display only: Ruby's HH:MM as a 12-hour clock ('17:00' -> '5 pm', '09:30' -> '9:30 am', '24:00' -> 'midnight').
// Values sent to Ruby keep HH:MM. Anything that is not HH:MM is returned as it came.
const T12 = /^(?:([01]\d|2[0-3]):([0-5]\d)|24:00)$/
export const t12 = (v) => (T12.test(String(v)) ? clock12(mins(v)) : String(v))
// '09:00', '17:00' -> '9 am\u20135 pm'; '17:00', '19:00' -> '5\u20137 pm' (rangeText's words, the same as Ruby's summary).
export const t12Range = (start, end) => (T12.test(String(start)) && T12.test(String(end)) ? rangeText(mins(start), mins(end)) : `${start}\u2013${end}`)

const dayWin = (hours, day) => { const v = hours.days[day]; return v === 'off' || !v ? null : [mins(v.start), mins(v.end)] }

// Half-hour plan of one day (what Ruby's preview summarises): [[start, end, level], ...] over the day's hours.
export function daySegments(hours, intensity, day) {
  const w = dayWin(hours, day)
  if (!w) return []
  const out = []
  for (let m = w[0]; m < w[1]; m += 30) {
    let lvl = intensity.default
    for (const r of intensity.schedule) if (r.days.includes(day) && mins(r.start) <= m && m < mins(r.end)) lvl = r.level
    const last = out[out.length - 1]
    if (last && last[2] === lvl && last[1] === m) last[1] = m + 30
    else out.push([m, m + 30, lvl])
  }
  return out
}
export const daySummary = (hours, intensity, day) => daySegments(hours, intensity, day).map(([s, e, l]) => `${rangeText(s, e)}: ${NAME5[l] || l}`)

// ---- the hour strip: grid <-> rules ----
// grid[day][i] = level of the half hour starting at i*30 min (i = 0..47; null = outside the day's hours: greyed,
// cannot be raised). The strip SHOWS 24 hour cells, but the grid and the compiler work in half hours (Ruby refuses
// rule and hours edges off the half hour), so compiling is lossless: a press on one hour never moves a half-hour edge
// (an hours edge or a rule edge such as 21:30) anywhere else in the week.
export const HALVES = 48
export function gridFromRules(hours, intensity) {
  const g = {}
  for (const day of DAYS) {
    const w = dayWin(hours, day)
    g[day] = Array.from({ length: HALVES }, (_, i) => {
      const at = i * 30
      if (!w || at < w[0] || at >= w[1]) return null
      let lvl = intensity.default
      for (const r of intensity.schedule) if (r.days.includes(day) && mins(r.start) <= at && at < mins(r.end)) lvl = r.level
      return lvl
    })
  }
  return g
}

// Compile: per day, merge adjacent equal half hours (null = outside the hours), drop runs equal to the default, then
// merge identical [start, end, level] segments across days into one rule {days, start, end, level}.
export function rulesFromGrid(hours, dflt, grid) {
  const segs = new Map()
  for (const day of DAYS) {
    const w = dayWin(hours, day)
    if (!w) continue
    let cur = null
    const flush = () => {
      if (cur && cur.level !== dflt) {
        const k = `${cur.s}|${cur.e}|${cur.level}`
        if (!segs.has(k)) segs.set(k, { days: [], start: hhmm(cur.s), end: hhmm(cur.e), level: cur.level })
        segs.get(k).days.push(day)
      }
      cur = null
    }
    for (let i = 0; i < HALVES; i++) {
      const lvl = grid[day][i]
      if (lvl === null || lvl === undefined) { flush(); continue }
      const s = i * 30; const e = s + 30
      if (cur && cur.level === lvl && cur.e === s) cur.e = e
      else { flush(); cur = { s, e, level: lvl } }
    }
    flush()
  }
  return [...segs.values()].sort((a, b) => mins(a.start) - mins(b.start) || DAYS.indexOf(a.days[0]) - DAYS.indexOf(b.days[0]) || STRIP.indexOf(a.level) - STRIP.indexOf(b.level))
}
export const canonRules = (hours, intensity) => rulesFromGrid(hours, intensity.default, gridFromRules(hours, intensity))

// The level an hour cell shows for one day: its first half hour inside the day's hours (null if neither is).
const hourLevel = (g, day, h) => (g[day][2 * h] !== null ? g[day][2 * h] : g[day][2 * h + 1])

// One -/+ press on hour h for every day in `days` (a row: weekdays, weekends or one day). Both half hours of that hour
// (those inside the day's hours) take the shown level one step up or down; nothing else in the grid changes.
export function stepHour(hours, intensity, days, h, delta) {
  const g = gridFromRules(hours, intensity)
  for (const day of days) {
    const cur = hourLevel(g, day, h)
    if (cur === null) continue
    const i = Math.max(0, STRIP.indexOf(cur === 'current' || cur === 'custom' ? 'close' : cur))
    const next = STRIP[Math.min(STRIP.length - 1, Math.max(0, i + delta))]
    for (const k of [2 * h, 2 * h + 1]) if (g[day][k] !== null) g[day][k] = next
  }
  return { ...intensity, schedule: rulesFromGrid(hours, intensity.default, g) }
}

export function rowCells(hours, intensity, days) {
  const g = gridFromRules(hours, intensity)
  return Array.from({ length: 24 }, (_, h) => {
    const halves = days.flatMap((d) => [g[d][2 * h], g[d][2 * h + 1]])
    if (halves.every((v) => v === null)) return { h, level: null, mixed: false }
    const vals = days.map((d) => hourLevel(g, d, h))
    const set = new Set(halves.filter((v) => v !== null))
    return { h, level: set.size === 1 ? [...set][0] : vals.find((v) => v !== null), mixed: set.size > 1 || vals.includes(null) }
  })
}
const sameDays = (hours, intensity, days) => {
  const g = gridFromRules(hours, intensity)
  return days.every((d) => JSON.stringify(g[d]) === JSON.stringify(g[days[0]]) && JSON.stringify(hours.days[d]) === JSON.stringify(hours.days[days[0]]))
}
export const needsPerDay = (hours, intensity) => !(sameDays(hours, intensity, WEEKDAYS) && sameDays(hours, intensity, WEEKENDS))

const daysText = (days) => {
  const k = DAYS.filter((d) => days.includes(d)).join(',')
  if (k === DAYS.join(',')) return 'Every day'
  if (k === WEEKDAYS.join(',')) return 'Weekdays'
  if (k === WEEKENDS.join(',')) return 'Weekends'
  return days.map((d) => DAY_LABEL[d]).join(', ')
}

// ---- draft <-> settings ----
export function v4DraftFrom(status, desc) {
  const s = status && status.settings
  if (s && s.schema === SCHEMA_V4) {
    return { intensity: structuredCloneSafe(s.intensity), hours: structuredCloneSafe(s.hours), keepOverride: s.override,
      justNow: null, clearOverride: false, follow: structuredCloneSafe(s.follow_through), perDay: needsPerDay(s.hours, s.intensity) }
  }
  // v1-v3 or no settings: Ruby's OWN upgrade (status {"contract": v4} -> v4_upgrade, made by controls.to_v4: DND
  // windows, a running override or boost included). The page never re-derives it.
  const up = status && status.v4_upgrade
  if (up && up.schema === SCHEMA_V4) {
    const follow = { ...up.follow_through }
    if (!follow.timings) follow.timings = { ...desc.timings_default }   // what Ruby fills in when absent
    return { intensity: structuredCloneSafe(up.intensity), hours: structuredCloneSafe(up.hours), keepOverride: up.override || null,
      justNow: null, clearOverride: false, follow, perDay: needsPerDay(up.hours, up.intensity), upgrading: true }
  }
  // Ruby gave no upgrade (refused, or did not offer one): a DISPLAY-ONLY approximation; nothing can be saved from it.
  const sup = s && s.support ? s.support : { preset: 'current', checks: 'current', nudges: 'current' }
  const rules = s && s.support_schedule ? [{ days: [...DAYS], start: s.support_schedule.start, end: s.support_schedule.end, level: 'max' }] : []
  let hours = structuredCloneSafe(desc.hours_default)
  if (rules.length) hours.days = Object.fromEntries(DAYS.map((d) => [d, { start: rules[0].start, end: rules[0].end }]))
  hours.busy_suppression = !!(s && s.busy_suppression)
  const follow = s && s.follow_through ? { ...s.follow_through } : { ...desc.follow_defaults }
  follow.timings = { ...desc.timings_default }
  return { intensity: { default: sup.preset, schedule: rules, custom: sup.preset === 'custom' ? { checks: sup.checks, nudges: sup.nudges } : null },
    hours, keepOverride: null, justNow: null, clearOverride: false, follow, perDay: false, upgrading: true,
    upgradeRefused: (status && status.v4_upgrade_refused) || 'not_offered' }
}

export function v4SettingsFromDraft(d, nowMs = Date.now(), todayEndIso = null) {
  let override = d.clearOverride ? null : d.keepOverride || null
  if (override && Date.parse(override.expires_at) <= nowMs) override = null
  if (d.justNow) {
    const end = d.justNow.minutes === 'end' && todayEndIso ? Date.parse(todayEndIso) : nowMs + Number(d.justNow.minutes) * 60000
    override = { level: d.justNow.level, set_at: new Date(nowMs).toISOString().replace(/\.\d{3}Z$/, '+00:00'),
      expires_at: new Date(end).toISOString().replace(/\.\d{3}Z$/, '+00:00') }
  }
  return { schema: SCHEMA_V4, profile: TARGET, intensity: d.intensity, override, hours: d.hours, follow_through: d.follow }
}

export function levelSentence(desc, level) {
  const t = desc.level_table && desc.level_table[level]
  if (!t) return level === 'current' ? 'Ruby is using the settings it started with. Pick a level to change that.' : 'Custom check and text limits are saved. Pick a level to replace them.'
  const c = t.checks; const n = t.nudges
  const looks = c.weekday === c.evening && c.evening === c.weekend ? `looks every ${c.weekday} min` : `looks every ${c.weekday} min on weekdays, ${c.evening} in the evening, ${c.weekend} at weekends`
  return `${NAME5[level]}: ${looks}, up to ${n.weekday} texts a weekday (${n.weekend} on a weekend day), at most ${n.hour} an hour, at least ${n.gap_min} min apart${t.follow_through ? '; agreed check-backs and resets on' : ''}.`
}
// The short sentence under the level cards: Ruby's own numbers for that level (desc.level_table), fewer of them.
export function levelPlain(desc, level) {
  const t = desc.level_table && desc.level_table[level]
  if (!t) return levelSentence(desc, level)
  return `${NAME5[level]}: up to ${t.nudges.weekday} texts on a weekday (${t.nudges.weekend} on a weekend day), never more than ${t.nudges.hour} in an hour.`
}
// What the level does besides its numbers, in Ruby's own words (describe v4 `level_does`, Ruby c15 and later). null when
// Ruby sends none for that level (an older Ruby core): the page then shows only the numbers, as before. Plain text.
export function levelDoes(desc, level) {
  const m = desc && desc.level_does
  const v = m && typeof m === 'object' && Object.prototype.hasOwnProperty.call(m, level) ? m[level] : null
  return typeof v === 'string' && v.trim() ? v : null
}

const timeOptions = (fromM, toM, step = 30) => { const o = []; for (let m = fromM; m <= toM; m += step) o.push(hhmm(m === 1440 ? 1440 : m)); return o }
const sel = (props, opts) => e('select', props, ...opts.map(([v, l]) => e('option', { key: v, value: v }, l)))

// 0.4.1 (Ruby Phase A): “How it’s going” — Ruby's own read-only acceptance summary (status {contract: v4}
// → acceptance, schema ruby-acceptance/v1). Counts only; a rate only from 10 finished nudges. Older Rubies send none.
const ACCEPT_PARTS = [['useful', 'useful'], [['acted', 'edited'], 'acted on'], ['replied', 'replied'],
  ['dismissed', 'didn\u2019t help'], ['unsure', 'unsure'], ['ignored', 'no response'], ['pending', 'still open'],
  ['unknown', 'unknown']]
function acceptanceParts(counts) {
  return ACCEPT_PARTS.map(([keys, label]) => [[].concat(keys).reduce((n, k) => n + (Number(counts[k]) || 0), 0), label])
    .filter(([n]) => n > 0).map(([n, label]) => `${n} ${label}`)
}
export function acceptanceText(a) {
  if (!a || typeof a !== 'object') return null
  // No data: a plain line; Ruby's code goes with it for the card's closed Technical details.
  if (a.ok === false) {
    const code = String(a.code || 'not_reported')
    return { summary: code === 'no_store' ? 'Nothing to show yet.' : 'Ruby could not read this just now.', rate: null, rhythm: null, code }
  }
  if (a.schema !== 'ruby-acceptance/v1' || !a.counts || typeof a.nudges !== 'number') {
    return { summary: 'Ruby could not read this just now.', rate: null, rhythm: null, code: 'invalid_summary' }
  }
  const days = a.window_days || 7
  const summary = a.nudges === 0 ? `Last ${days} days: no nudges sent`
    : [`Last ${days} days: ${a.nudges} nudge${a.nudges === 1 ? '' : 's'}`, ...acceptanceParts(a.counts)].join(', ')
  const r = a.rates
  const rate = a.enough && r ? `Helped or acted on: ${r.accepted_pct}% \u00b7 didn\u2019t help: ${r.false_alarm_min_pct}\u2013${r.false_alarm_max_pct}% (no response counted as not helping at the top end)`
    : a.nudges > 0 ? 'Not enough yet for a rate (Ruby shows one after 10 finished nudges).' : null
  const rh = a.rhythm && a.rhythm.nudges > 0 && a.rhythm.counts
    ? [`Daily messages: ${a.rhythm.nudges} sent`, ...acceptanceParts(a.rhythm.counts)].join(', ') : null
  return { summary, rate, rhythm: rh }
}
function acceptanceCard(st) {
  const t = acceptanceText(st && st.acceptance)
  if (!t) return null
  return e('section', { className: 'rc-card', 'aria-label': 'How it\u2019s going' },
    e('h2', null, 'How it\u2019s going'),
    e('p', { 'data-acceptance': 'summary' }, t.summary),
    t.rate ? e('p', { className: 'rc-muted', 'data-acceptance': 'rate' }, t.rate) : null,
    t.rhythm ? e('p', { className: 'rc-muted', 'data-acceptance': 'rhythm' }, t.rhythm) : null,
    t.code ? aCodeBox(t.code) : e('p', { className: 'rc-muted' }, 'From your replies and what you did afterwards.'))
}

// 0.4.2 (Ruby R6): what is in force right now, next to the slider (the slider sets the level OUTSIDE the schedule
// and "Just for now", so the slider can show Close while Ruby runs on Max from the schedule). Every word and number
// comes from Ruby's own status (v4 view + R6 limits); an older Ruby without ``limits`` gets the line without numbers.
const SOURCE_TEXT = { schedule: 'from your schedule', override: 'your choice for right now', default: 'your everyday level' }
export function inForceText(st, tz, nowMs = Date.now()) {
  const v = st && st.v4
  if (!v) return null
  if (st.hold && st.hold.held) return 'Right now: on hold \u2014 Pause / Stop wins over every level.'
  if (v.off_now || !v.hours_open) return 'Right now: quiet (outside Ruby\u2019s hours or an Off hour).'
  const why = SOURCE_TEXT[v.source] || v.source
  const until = v.until ? `, until ${rt12(v.until, tz, nowMs)}` : ''
  const lim = st.limits
  let nums = ''
  if (lim && typeof lim.cap === 'number') {
    nums = lim.source === 'controls'
      ? ` \u00b7 up to ${typeof lim.day_cap === 'number' ? lim.day_cap : lim.cap} texts ${lim.weekend ? 'on a weekend day' : 'today'}${reserveText(lim)}, ${lim.hour_cap} an hour, ${gapText(lim)}`
      : ` \u00b7 installed limits: up to ${lim.cap} texts in this part of the day, nudges usually at least ${lim.spacing_min} min apart`
  }
  return `Right now: ${NAME5[v.level] || v.level} (${why}${until})${nums}`
}

// 0.4.2: Ruby enforces the gap between every unprompted text only above the installed
// 30 min (Quiet, Balanced) and under Max; at Close / Active (30 min) it spaces the tick's nudges, but an urgent nudge or
// another kind of text can come sooner, so the line says "usually" there.
export function gapText(lim) {
  const hard = lim.level === 'max' || lim.spacing_min > 30
  return hard ? `at least ${lim.spacing_min} min apart` : `nudges usually at least ${lim.spacing_min} min apart`
}

// 0.4.2: Ruby keeps a share of the day for the day plan's nudges and agreed check-ins; the
// numbers are Ruby's own (``limits.cap`` = the nudges' share, ``limits.reserve`` = kept, ``limits.urgent`` = the part
// of a Max day only urgent items may use). Older Ruby: no clause.
export function reserveText(lim) {
  return typeof lim.reserve === 'number' && lim.reserve > 0 && typeof lim.day_cap === 'number'
    ? ` (nudges up to ${lim.cap}, ${lim.reserve} kept for your plan and check-ins${lim.urgent > 0 ? `, ${lim.urgent} for urgent items` : ''})`
    : ''
}

export function sliderLabel(intensity) {
  return intensity && intensity.schedule && intensity.schedule.length ? 'Outside your schedule' : 'All day (no schedule set)'
}

// A dirty page asks before the browser leaves it. Not inside the Electron desktop app: there a cancelled
// beforeunload silently blocks closing / reloading the whole window (no dialog), so the visible hint is the warning.
export function beforeUnloadAllowed() {
  return typeof window !== 'undefined' && typeof navigator !== 'undefined' && !/Electron\//.test(navigator.userAgent || '')
}

// W2: the zone every time on the v4 page is shown in: the one Ruby reports it runs on now (status v4.timezone,
// from the effective hours), else the saved v4 hours zone, else Ruby's describe default. Never the device's zone,
// and never a draft zone that is not saved yet. Unknown / unloadable names fall through to the next source.
export function v4Zone(st, desc) {
  const saved = st && st.settings && st.settings.schema === SCHEMA_V4 && st.settings.hours ? st.settings.hours.timezone : null
  for (const z of [st && st.v4 ? st.v4.timezone : null, saved, desc && desc.runtime_timezone]) if (zoneFormatter(z)) return z
  return desc && desc.runtime_timezone
}

// W2: the hours card's time zone line. The draft zone is what the card's start/end times mean; when it differs from
// the zone Ruby runs on, say that it applies only after a save Ruby confirms and that scheduled jobs follow it only
// after the operator's explicit `rubyctl reschedule` (a save never moves jobs).
export function zoneNote(draftZone, runningZone) {
  if (!draftZone || draftZone === runningZone) return null
  return `Not saved yet: after you save, Ruby uses ${aZoneName(draftZone)} time for these hours (now ${aZoneName(runningZone)} time). Messages Ruby already has on its schedule keep ${aZoneName(runningZone)} time until the person who set Ruby up moves them.`
}
// The same fact in the operator's words, for the note's closed Technical details.
export function zoneNoteDetail(draftZone, runningZone) {
  if (!draftZone || draftZone === runningZone) return null
  return `New zone: ${draftZone}; Ruby runs on ${runningZone}. Ruby\u2019s scheduled jobs keep ${runningZone} until the operator runs rubyctl reschedule on the Mac.`
}

// ---- lane a: Home, Schedule and Style (settings) ----
// The Save bar asks Ruby to check the draft this long after the last edit (through ctx.setTimeout, the host timer).
export const SAVE_CHECK_MS = 700
// How long a preview nonce may be presented when Ruby's answer does not say (the backend's documented 120 s).
const SAVE_NONCE_S = 120
export const UNSAVED_TEXT = 'Not saved yet'
// A "right now" choice is built from the clock when Ruby checks it ("1 hour" = one hour from that check). Save commits
// such a check only while it is younger than this; older, Save asks Ruby to check the draft again from the current
// moment and waits for another press, so a time-limited choice is never saved with much less time than the bar shows.
export const SAVE_FRESH_S = 60
// Refusals that say nothing about the draft itself (a spent or unknown nonce, another dashboard process, no answer):
// after one of these on Save, Ruby is asked to check again instead of leaving Save disabled until the draft changes.
const A_RETRY = new Set(['intent_expired', 'intent_invalid', 'unsupported_topology', 'unreachable'])
// Plain sentences for the codes Ruby (or the backend) refuses settings or a Pause with. The code itself is shown only
// inside a closed "Technical details" (aCodeBox).
const A_REFUSAL = {
  resume_failed: CODE_TEXT.resume_failed(),
  'invalid:hours': 'Each day needs a start time before its end time, at least 30 minutes apart. Change the hours.',
  'invalid:intensity_outside_hours': 'One of your busier or calmer times falls outside that day\u2019s hours. Change the hours or that time.',
  'invalid:intensity_schedule': 'Two of your busier or calmer times overlap, or one ends before it starts. Change or remove one.',
  'invalid:hours_timezone': 'Ruby cannot use that time zone. Pick another one, or keep the saved one.',
  'invalid:hours_conflict': 'One of Ruby\u2019s daily messages (morning, midday, wrap-up or digest) would fall outside these hours. Widen the hours.',
  'invalid:override': 'That \u201cright now\u201d choice has already ended. Choose it again.',
  'invalid:check_in_style': 'Ruby does not know that check-in wording. Close and reopen this page, then choose again.',
  schema_downgrade: 'Your saved settings are newer than this page. Close and reopen this page.',
  field_drop: 'This page would lose your saved check-in wording. Close and reopen this page.',
  digest_required: 'Ruby needs to check these changes again before it can save them.',
  stale_revision: 'Your settings were changed somewhere else in the meantime. Ruby checks your changes again as soon as it has read the new settings.',
  intent_expired: 'Ruby\u2019s check of this is too old to use.',
  intent_invalid: 'Ruby no longer knows the check it made of this.',
  unreachable: 'Ruby did not answer.',
  unsupported_topology: TOPOLOGY_TEXT,
  contract_mismatch: CONTRACT_TEXT
}
// A refusal for the Save bar: the sentence, and the code (with what it conflicts with) for the disclosure. pressed:
// Save was pressed, so the sentence starts by saying nothing was saved; an automatic check only says what to change.
const aRefusal = (x, pressed = false) => ({ text: `${pressed ? 'Not saved. ' : ''}${A_REFUSAL[x.code] || 'Ruby did not accept these changes.'}`,
  code: `${x.code}${x.conflicts && x.conflicts.length ? ' (' + x.conflicts.join(', ') + ')' : ''}` })
const aCodeBox = (code) => e('details', { className: 'rc-more rc-code', 'data-rc': 'refused-code' }, e('summary', null, 'Technical details'),
  e('p', { className: 'rc-muted' }, `Ruby\u2019s code: ${code}`))

// Display only: an ISO instant as a 12-hour wall time in Ruby's zone: '10 pm', '8 am tomorrow', '9:30 am Sat'.
export const rt12 = (iso, tz, nowMs = Date.now()) => { const w = wallText(iso, tz, nowMs); return typeof w === 'string' ? w : `${t12(w.time)}${w.day === 'today' ? '' : ` ${w.day}`}` }
const aMinutes = (m) => (m < 60 ? `${m} minutes` : m % 60 === 0 ? `${m / 60} hour${m === 60 ? '' : 's'}` : `${Math.floor(m / 60)} h ${m % 60} min`)
const aDur = (m) => (m === 'end' ? 'the rest of today\u2019s hours' : aMinutes(Number(m)))
const aZoneName = (z) => String(z).split('/').pop().replace(/_/g, ' ')
const aStable = (v) => JSON.stringify(v, (k, x) => (x && typeof x === 'object' && !Array.isArray(x) ? Object.fromEntries(Object.keys(x).sort().map((n) => [n, x[n]])) : x))
// What a draft would make Ruby do, as one comparable string: two drafts with the same key need no save. The level
// times are compared as the half-hour plan they compile to, so re-adding a removed time is not a change.
const aDraftKey = (d) => aStable({ level: d.intensity.default, custom: d.intensity.custom || null, plan: gridFromRules(d.hours, d.intensity),
  hours: d.hours, follow: d.follow, just: d.justNow || null, end: !!(d.clearOverride && d.keepOverride) })

const A_LEVEL_TAG = { quiet: 'Only the essentials', balanced: 'A steady, light rhythm', active: 'Regular nudges through the day',
  close: 'Keeps up evenings and weekends too', max: 'Right alongside you all day' }
const A_HERO_HEAD = { current: 'Ruby is on, using its starting settings', quiet: 'Ruby is on, keeping it quiet', balanced: 'Ruby is on, at a steady pace', active: 'Ruby is on and checking in regularly',
  close: 'Ruby is on and keeping close', max: 'Ruby is on and staying right with you' }
// Examples only (the cards say so): the same reminder in each tone, and the same question in each check-in wording.
const A_TONE_EX = { default: 'Your 10:00 review is coming up. Want to start on the slides now?', brief: '10:00 review soon. Start slides?',
  direct: 'The slides are not started and the review is at 10:00. Start now.',
  gentle: 'No rush. When you are ready, the slides for your 10:00 review could use a first pass.' }
const A_CHECKIN_EX = { adaptive: 'Did the slides get done?', conversational: 'How did the slides go?', quick_replies: 'Slides: done \u00b7 +30 \u00b7 later \u00b7 skip' }
const A_FOLLOW = [
  ['one_thing', 'One thing at a time', 'No new nudge until you have answered the last one.'],
  ['starting_help', 'Help me get started', 'Suggest a tiny first step when a task looks stuck.'],
  ['transition_reminders', 'Remind me when it is time to switch', 'A heads-up as one block of your day ends and the next begins.'],
  ['no_reply_followup', 'Follow up if I do not reply', 'Ask once more when a check-in goes unanswered.'],
  ['dismissed_stay_dismissed', 'Dismissed means dismissed', 'A reminder you wave away does not come back.']
]
const A_ICON = { pause: 'M9 5v14M15 5v14', space: 'M20 14.5A8 8 0 0 1 9.5 4 8 8 0 1 0 20 14.5z', close: 'M12 20s-7-4.4-7-10a4 4 0 0 1 7-2.6A4 4 0 0 1 19 10c0 5.6-7 10-7 10z' }
const aIcon = (k) => e('svg', { className: 'rc-a-ic', width: 20, height: 20, viewBox: '0 0 24 24', fill: 'none', stroke: 'currentColor', strokeWidth: 2, strokeLinecap: 'round', strokeLinejoin: 'round', 'aria-hidden': true }, e('path', { d: A_ICON[k] }))

// Pause lengths offered on Home: up to three sensible hour counts inside the range Ruby allows (desc.pause_hours).
export function pauseChoices(range) {
  const okRange = Array.isArray(range) && range.length === 2 && range.every(Number.isInteger) && range[0] >= 1 && range[0] <= range[1]
  const [lo, hi] = okRange ? range : [1, 1]
  const nice = [1, 2, 4, 8, 12, 24].filter((h) => h >= lo && h <= hi).slice(0, 3)
  return nice.length ? nice : [...new Set([lo, hi])]
}

// Today in Ruby's zone: the weekday key and the minute of the day (for the "now" marker). null without a usable zone.
function aToday(tz, nowMs = Date.now()) {
  const f = zoneFormatter(tz)
  if (!f) return null
  const w = wallAt(f, nowMs)
  return { day: DAYS[(new Date(Date.UTC(w.y, w.mo - 1, w.d)).getUTCDay() + 6) % 7], min: Math.floor(w.dayMs / 60000) }
}
// The level the saved schedule gives the half hour starting at an instant (null: outside the hours; undefined: unknown).
function aLevelAt(plan, tz, iso) {
  const ms = Date.parse(iso)
  if (!plan || !Number.isFinite(ms)) return undefined
  const at = aToday(tz, ms)
  return at ? gridFromRules(plan.hours, plan.intensity)[at.day][Math.floor(at.min / 30)] : undefined
}

// The Home hero: one sentence from Ruby's own status (st.v4, st.hold, counters). plan = the saved settings as a draft
// (only to say what comes after "until"); every time is Ruby's zone, 12-hour.
export function heroText(st, tz, plan = null, nowMs = Date.now()) {
  const v = st && st.v4
  const hold = (st && st.hold) || { held: false }
  const c = (st && st.counters) || {}
  if (hold.held) {
    const resume = hold.liftable_from_ui !== false
    const back = hold.expires_at ? rt12(hold.expires_at, tz, nowMs) : null
    if (hold.by === 'operator') return { state: 'held', title: 'Ruby is on hold', sub: 'The operator put Ruby on hold. Nothing is sent until the operator lifts it.', facts: [], resume }
    return { state: 'held', title: hold.command === 'stop_today' ? 'Ruby is off for the rest of today' : 'Ruby is paused',
      sub: back ? `Back at ${back}. Nothing is sent until then.` : 'Nothing is sent while Ruby is paused.', facts: [], resume }
  }
  const facts = []
  if (typeof c.counted_today === 'number' && typeof c.day_cap === 'number') facts.push(`${c.counted_today} of up to ${c.day_cap} texts sent today`)
  if (st && st.next_check) facts.push(`Next check-in around ${rt12(st.next_check, tz, nowMs)}`)
  // A profile nothing was ever saved for: Ruby runs on what it started with (it has not said whether it is inside its hours).
  if (!v && st && !st.settings && st.v4_upgrade) return { state: 'off', title: 'Ruby is using its starting settings', sub: 'Pick how closely Ruby should keep up with you, then Save.', facts, resume: false }
  if (!v) return { state: 'off', title: 'Ruby has not reported what it is doing', sub: 'This fills in after Ruby\u2019s next check-in.', facts: [], resume: false }
  if (v.off_now && v.until) {
    return { state: 'off', title: 'Ruby is quiet right now', facts: [], resume: false,
      sub: `An Off time in your schedule. Quiet until ${rt12(v.today && v.until === v.today.end && v.next_start ? v.next_start : v.until, tz, nowMs)}.` }
  }
  if (!v.hours_open) {
    return { state: 'off', title: 'Ruby is off right now', facts: [], resume: false,
      sub: `It is outside the hours you set. Nothing is checked and nothing is sent.${v.next_start ? ` Back at ${rt12(v.next_start, tz, nowMs)}.` : ''}` }
  }
  const name = NAME5[v.level] || v.level
  const title = v.source === 'override' ? (v.level === 'quiet' ? 'Ruby is giving you space' : v.level === 'max' ? 'Ruby is staying close' : `Ruby is on (${name})`)
    : A_HERO_HEAD[v.level] || `Ruby is on (${name})`
  let sub = name
  if (v.until) {
    sub += ` until ${rt12(v.until, tz, nowMs)}`
    const next = v.source === 'override' ? undefined : aLevelAt(plan, tz, v.until)
    if (v.source === 'override') sub += ', then back to your usual schedule'
    else if (next === null) sub += v.today && v.until === v.today.end ? ', then quiet for the night' : ', then quiet'
    else if (next === 'off') sub += ', then quiet (an Off time)'
    else if (next && next !== v.level) sub += `, then ${NAME5[next] || next}`
  }
  return { state: 'on', title, sub: `${sub}.`, facts, resume: false }
}

// One day as bar segments from `from` to midnight: runs of the same level on the half-hour plan. Outside the day's
// hours and an Off time are both 'off' (hatched).
export function weekSegments(hours, intensity, day, from = 360, to = 1440) {
  const row = gridFromRules(hours, intensity)[day]
  const out = []
  for (let m = from; m < to; m += 30) {
    const lv = row[m / 30]
    const level = lv === null || lv === undefined ? 'off' : lv
    const last = out[out.length - 1]
    if (last && last.level === level) last.e = m + 30
    else out.push({ s: m, e: m + 30, level })
  }
  return out
}
const aTick = (m) => (m === 720 ? 'noon' : clock12(m))
// The week picture: one horizontal bar per row ([label, days]). Each bar is an image with the day in words
// (daySummary, the same words as Ruby's preview). nowMin draws the "now" marker (Home's today row).
function aWeek({ rows, hours, intensity, nowMin = null, legend = false }) {
  const g = gridFromRules(hours, intensity)
  const early = rows.some(([, days]) => days.some((x) => g[x].slice(0, 12).some((lv) => lv !== null)))
  const from = early ? 0 : 360
  const ticks = early ? [0, 360, 720, 1080, 1440] : [360, 540, 720, 900, 1080, 1260, 1440]
  const pct = (m) => ((m - from) / (1440 - from)) * 100
  return e('div', { className: 'rc-wk', 'data-rc': 'week', 'data-now': String(nowMin !== null) },
    ...rows.map(([label, days]) => {
      const differ = days.some((x) => JSON.stringify(g[x]) !== JSON.stringify(g[days[0]]))
      const words = daySummary(hours, intensity, days[0]).join(', ') || 'Off all day'
      return e('div', { key: label, className: 'rc-wk-row', 'data-row': label },
        e('span', { className: 'rc-wk-label' }, label),
        e('div', { className: 'rc-wk-bar', role: 'img', 'aria-label': `${label}: ${words}${differ ? ' (some of these days differ)' : ''}` },
          e('div', { className: 'rc-wk-segs' }, ...weekSegments(hours, intensity, days[0], from).map((s) => {
            const w = pct(s.e) - pct(s.s)
            return e('span', { key: s.s, className: 'rc-wk-seg', 'data-level': s.level, title: `${rangeText(s.s, s.e)}: ${NAME5[s.level] || s.level}`, style: { flex: `0 0 ${w}%` } }, w > 11 ? NAME5[s.level] || s.level : null)
          })),
          nowMin !== null && nowMin >= from ? e('div', { className: 'rc-wk-now', 'data-rc': 'week-now', style: { left: `${pct(nowMin)}%` } }, e('span', null, 'now')) : null))
    }),
    e('div', { className: 'rc-wk-axis', 'aria-hidden': 'true' }, e('span', null), e('div', { className: 'rc-wk-ticks' }, ...ticks.map((m, i) => e('span', { key: m, 'data-tick': String(i % 2), style: { left: `${pct(m)}%` } }, aTick(m))))),
    legend ? e('ul', { className: 'rc-legend', 'aria-label': 'What the colours mean' }, ...STRIP.map((l) => e('li', { key: l }, e('i', { 'data-level': l }), l === 'off' ? 'Quiet hours (off)' : NAME5[l]))) : null)
}

// The Save bar's list: what differs between the saved settings (a) and the draft (b), in plain words.
export function v4Changes(a, b) {
  const out = []
  const lv = (l) => NAME5[l] || l
  if (a.intensity.default !== b.intensity.default || aStable(a.intensity.custom || null) !== aStable(b.intensity.custom || null)) out.push(`Everyday level: ${lv(a.intensity.default)} \u2192 ${lv(b.intensity.default)}`)
  const win = (h, day) => { const w = h.days[day]; return w === 'off' || !w ? 'off' : t12Range(w.start, w.end) }
  for (const [label, days] of [['Weekdays', WEEKDAYS], ['Weekends', WEEKENDS]]) {
    const same = (h) => days.every((x) => win(h, x) === win(h, days[0]))
    if (same(a.hours) && same(b.hours)) {
      if (win(a.hours, days[0]) !== win(b.hours, days[0])) out.push(`${label}: ${win(a.hours, days[0])} \u2192 ${win(b.hours, days[0])}`)
    } else for (const x of days) if (win(a.hours, x) !== win(b.hours, x)) out.push(`${DAY_LABEL[x]}: ${win(a.hours, x)} \u2192 ${win(b.hours, x)}`)
  }
  if (a.hours.timezone !== b.hours.timezone) out.push(`Time zone: ${a.hours.timezone} \u2192 ${b.hours.timezone}`)
  if (!!a.hours.busy_suppression !== !!b.hours.busy_suppression) out.push(`Stay quiet while my calendar shows I\u2019m busy: ${b.hours.busy_suppression ? 'on' : 'off'}`)
  // Level times: the half hours whose level changed while open before and after (hours changes are listed above; half
  // hours that only follow a changed everyday level are covered by that line).
  const ga = gridFromRules(a.hours, a.intensity); const gb = gridFromRules(b.hours, b.intensity)
  const moved = {}
  for (const day of DAYS) {
    moved[day] = gb[day].map((l, i) => (l === null || ga[day][i] === null || l === ga[day][i] || (ga[day][i] === a.intensity.default && l === b.intensity.default) ? null : l))
  }
  for (const r of rulesFromGrid(b.hours, null, moved)) out.push(`${daysText(r.days)} ${t12Range(r.start, r.end)}: ${lv(r.level)}`)
  if (b.justNow) out.push(`Right now: ${lv(b.justNow.level)} for ${aDur(b.justNow.minutes)}`)
  if (b.clearOverride && a.keepOverride && !b.justNow) out.push('End the \u201cright now\u201d level that is running')
  const fa = a.follow || {}; const fb = b.follow || {}
  if (fa.tone !== fb.tone) out.push(`Tone: ${TONE_LABEL[fb.tone] || fb.tone}`)
  if (fa.check_in_style !== fb.check_in_style) out.push(`Check-in wording: ${(CHECK_IN_STYLE_LABEL[fb.check_in_style] || String(fb.check_in_style)).split(' \u2014 ')[0]}`)
  for (const [k, label] of A_FOLLOW) if (!!fa[k] !== !!fb[k]) out.push(`${label}: ${fb[k] ? 'on' : 'off'}`)
  const ta = fa.timings || {}; const tb = fb.timings || {}
  if (ta.reminder_after_min !== tb.reminder_after_min && tb.reminder_after_min !== undefined) out.push(`Remind me again after ${aMinutes(tb.reminder_after_min)}`)
  if (ta.one_thing_window_min !== tb.one_thing_window_min && tb.one_thing_window_min !== undefined) out.push(`One thing at a time: wait up to ${aMinutes(tb.one_thing_window_min)}`)
  return out
}

// Ruby's own answer to a check, for the Save bar's "See what will change": the check-in wording Ruby will use and,
// only when the change itself adds Max time (maxIn), Ruby's limits for Max. The week follows below it. Permissions
// are not mentioned: a preview that would change them is refused outright (aUnconfirmed).
// Ruby's limits for Max, from its own preview; '' when the preview does not go above Close.
export function v4MaxText(c) {
  const fx = (c && c.effects) || {}
  const n = fx.above_close ? desc4Max(fx) : null
  return n ? `Max: at most ${n.weekday} per weekday, ${n.weekend} per weekend day, ${n.hour} per hour, at least ${n.gap_min} min apart.` : ''
}
function v4ResultText(c, maxIn = false) {
  const fx = c.effects || {}
  let t = 'Ruby checked these changes.'
  if (fx.check_in_style) t += ` Check-ins: ${(CHECK_IN_STYLE_LABEL[fx.check_in_style] || fx.check_in_style).split(' \u2014 ')[0]}.`
  if (maxIn && v4MaxText(c)) t += ` ${v4MaxText(c)}`
  return t
}
// Does the draft (b) put Ruby on Max at a time the saved settings (a) do not? Then Max is part of the change.
const aMaxInChange = (a, b) => {
  if ((b.justNow && b.justNow.level === 'max') || (b.intensity.default === 'max' && a.intensity.default !== 'max')) return true
  const ga = gridFromRules(a.hours, a.intensity); const gb = gridFromRules(b.hours, b.intensity)
  return DAYS.some((day) => gb[day].some((l, i) => l === 'max' && ga[day][i] !== 'max'))
}
// A preview that cannot be saved whatever the draft says: it would change what Ruby may do, or Ruby did not confirm it.
const aUnconfirmed = (pv) => (pv.effects && pv.effects.permissions_change === true
  ? { phase: 'refused', text: 'These changes would also change what Ruby is allowed to do. That cannot be saved from this page.' }
  : !pv.effects || pv.effects.permissions_change !== false || !pv.effects.week
    ? { phase: 'refused', text: 'Ruby did not confirm these settings in its preview, so they cannot be saved. Nothing was saved.' } : null)
// How far a control reaches under the dock, in px (0: clear of it). rect: the control's box; dockTop: the dock's top.
export const coveredBy = (rect, dockTop, gap = 8) => Math.max(0, Math.ceil(rect.bottom + gap - dockTop))
// The element the page scrolls in (the Desktop pane), seen from n.
const aScroller = (n) => {
  for (let p = n && n.parentElement; p; p = p.parentElement) {
    const o = typeof getComputedStyle === 'function' ? getComputedStyle(p).overflowY : ''
    if ((o === 'auto' || o === 'scroll') && p.scrollHeight > p.clientHeight) return p
  }
  return typeof document !== 'undefined' ? document.scrollingElement || document.documentElement : null
}
// Scroll a control that sits behind the dock clear of it. Controls inside the dock, or outside its place, are left.
const aKeepClear = (dockEl, el) => {
  if (!dockEl || !el || typeof el.getBoundingClientRect !== 'function' || dockEl.contains(el) || !dockEl.parentNode || !dockEl.parentNode.contains(el)) return
  const box = el.getBoundingClientRect()
  if (!box.height) return
  const by = coveredBy(box, dockEl.getBoundingClientRect().top)
  const pane = aScroller(dockEl)
  if (by > 0 && pane && typeof pane.scrollBy === 'function') pane.scrollBy(0, by)
}
const desc4Max = (fx) => fx.level_table && fx.level_table.max && fx.level_table.max.nudges
// Ruby's week (effects.week: Ruby's own words per day), with neighbouring days that read the same on one line.
export function v4WeekLines(week) {
  const runs = []
  for (const day of DAYS) {
    if (!week || !Object.hasOwn(week, day)) continue
    const text = (week[day] || []).join(' \u00b7 ') || 'Off'
    const last = runs[runs.length - 1]
    if (last && last.text === text && DAYS.indexOf(last.days[last.days.length - 1]) === DAYS.indexOf(day) - 1) last.days.push(day)
    else runs.push({ days: [day], text })
  }
  return runs.map((r) => `${r.days.length === 7 ? 'Every day' : r.days.length > 1 ? `${DAY_LABEL[r.days[0]]}\u2013${DAY_LABEL[r.days[r.days.length - 1]]}` : DAY_LABEL[r.days[0]]}: ${r.text}`)
}

// The one owner of the v4 settings draft. It stays mounted under all five places and draws only the cards of the
// place on screen: home = hero with Pause, Right now, Today, For you, How it's going; schedule = everyday level,
// hours, Busier or calmer times with the week picture; style = tone, check-in wording, follow-through; setup = Limits
// that never change, Permissions and sources (collapsed); helps = nothing of its own. It returns two siblings: the
// place's region (key own) and the dock (key dock) with the Save bar, drawn under EVERY place while the draft differs
// from what is saved or a settings answer ("Saved", a refusal) is waiting to be read.
//
// Saving (one rule set): an edit starts a SAVE_CHECK_MS timer; when it runs, the draft is sent to Ruby's preview
// (one in flight at a time; an answer for an older draft is dropped). Save commits exactly the previewed settings
// with that preview's nonce and digest. A nonce older than its life is renewed first, with the same settings, and
// committed only if Ruby's digest is unchanged. A refusal keeps Save disabled until the draft changes. A poll that
// brings another revision withdraws the check (the draft is kept and checked again on the new revision).
// forYou: [{ key, tone, tag, text, actionLabel, onAction }] for Home's "For you"; go(place, sub?) for the links.
// stale: the code of a settings read that failed while this draft was unsaved (ControlsPage keeps the last good
// status): Save and Pause are locked and nothing is asked of Ruby until a read succeeds. unsaved: a ref this board
// keeps true while its draft has unsaved changes.
export function V4Board({ ctx, desc, st, reload, place = 'home', wide = true, forYou = [], go = null, stale = null, unsaved = null }) {
  const tz = v4Zone(st, desc)
  const [draft, setDraft] = useState(() => v4DraftFrom(st, desc))
  const [dirty, setDirty] = useState(false)
  const [check, setCheck] = useState(null)     // null | { phase: 'checking' } | { phase: 'ok', pv, at } | { phase: 'refused', text }
  const [ask, setAsk] = useState(null)         // { action: 'choose' | 'stop_today', hold }: the open Pause question
  const [busy, setBusy] = useState(false)      // a commit or a Pause / Resume is running: every control is locked
  const [msg, setMsg] = useState(null)         // Pause / Resume answers (Home, under the hero)
  const [note, setNote] = useState(null)       // settings answers (the dock, every place)
  const [pick, setPick] = useState(null)       // Right now: the level chosen, waiting for a length
  const [zoneOpen, setZoneOpen] = useState(false)
  const [newRule, setNewRule] = useState({ days: 'wk', start: '09:00', end: '17:00', level: 'max' })
  const [ruleNote, setRuleNote] = useState(null)
  const [redo, setRedo] = useState(null)       // { why: 'time' | 'again', code }: Save could not use the check; Ruby is asked again
  const [moreOpen, setMoreOpen] = useState(false) // the Save bar's "See what will change"
  const dockRef = useRef(null)
  const live = useRef(true)
  const gen = useRef(0)        // the draft's generation: every edit, Undo, Save and revision change bumps it
  const done = useRef(-1)      // the generation Ruby has answered for
  const flight = useRef(false) // a preview is in flight
  const again = useRef(false)  // the timer ran while a preview was in flight
  const waiting = useRef(false) // a check was due while Ruby was not answering (stale)
  const hoursMemo = useRef({})  // day -> the hours it had when its row was switched off
  const regionRef = useRef(null)
  const hostRef = useRef(null)  // the place this board's dock sits in
  const lastEdit = useRef(null) // the control the latest edit came from
  const want = useRef(null)     // where focus should go once the page has redrawn (see giveFocus)
  const timer = useRef(null)
  const latest = useRef(null)
  const stopTimer = () => { if (timer.current) { timer.current(); timer.current = null } }
  useEffect(() => { live.current = true; return () => { live.current = false; stopTimer() } }, [])
  const saved = React.useMemo(() => v4DraftFrom(st, desc), [st, desc])
  // A clean draft follows Ruby's status; the per-day view the user opened stays open.
  useEffect(() => { if (!dirty) setDraft((x) => (x && x.perDay && !saved.perDay ? { ...structuredCloneSafe(saved), perDay: true } : structuredCloneSafe(saved))) }, [saved])

  const v = st.v4 || null
  const base = typeof st.revision === 'number' ? st.revision : (st.settings ? st.settings.revision : 0)
  const d = draft
  // Settings Ruby has not stored in the v4 format yet always differ from what is saved (saving stores the upgrade).
  const differs = !!d.upgrading || aDraftKey(d) !== aDraftKey(saved)
  const pending = dirty && differs
  const locked = !!d.upgradeRefused
  // Nothing was ever saved for this profile: Ruby runs on what it started with (not an older format to move).
  const fresh = !st.settings && !!d.upgrading && !locked
  latest.current = { draft: d, base, pending, locked, v, stale: !!stale }
  if (unsaved) unsaved.current = pending
  useEffect(() => () => { if (unsaved) unsaved.current = false }, [])
  // Edited back to what is saved: nothing is left to save.
  useEffect(() => { if (dirty && !differs) { gen.current += 1; stopTimer(); setDirty(false); setCheck(null) } }, [dirty, differs])
  useEffect(() => { if (!pending) setMoreOpen(false) }, [pending])
  useEffect(() => {
    if (!pending || !beforeUnloadAllowed()) return undefined
    const onLeave = (ev) => { ev.preventDefault(); ev.returnValue = ''; return '' }
    window.addEventListener('beforeunload', onLeave)
    return () => window.removeEventListener('beforeunload', onLeave)
  }, [pending])

  // Ask Ruby to check the latest draft (POST /preview, the body unchanged). Runs from the timer, so it reads refs.
  // why: Save asked for this check ({ why: 'time' | 'again', code }); the bar says so. The check's age (at) counts
  // from before the request, as the nonce's life does on the server. A choice that has already ended is never sent.
  const runCheck = async (force = false, why = null) => {
    const cur = latest.current
    if (!(cur.pending || force) || cur.locked || done.current === gen.current) return
    const tag = why ? { why: why.why, code: why.code } : {}
    if (cur.stale) { waiting.current = true; return }   // Ruby is not answering: checked once a read succeeds (below)
    if (flight.current) { again.current = true; setCheck({ phase: 'checking', ...tag }); return }
    if (!zoneFormatter(cur.draft.hours.timezone)) {
      done.current = gen.current
      setCheck({ phase: 'refused', ...aRefusal({ code: 'invalid:hours_timezone' }) })
      return
    }
    const at = Date.now()
    const settings = v4SettingsFromDraft(cur.draft, at, cur.v && cur.v.today ? cur.v.today.end : null)
    if (settings.override && !(Date.parse(settings.override.expires_at) > at)) {
      done.current = gen.current
      setCheck({ phase: 'refused', ...aRefusal({ code: 'invalid:override' }) })
      return
    }
    const g = gen.current
    const base0 = cur.base
    flight.current = true
    again.current = false
    setCheck({ phase: 'checking', ...tag })
    let next = null
    try {
      const pv = await ctx.rest('/preview', { method: 'POST', body: { target_profile: TARGET, base_revision: base0, settings } })
      if (g === gen.current) {
        next = aUnconfirmed(pv) || { phase: 'ok', pv: { ...pv, settings, base_revision: base0 }, at, rel: !!cur.draft.justNow, ...tag }
      }
    } catch (ex) {
      if (g === gen.current) next = { phase: 'refused', ...aRefusal(parseRestError(ex)) }
    } finally { flight.current = false }
    if (!live.current) return
    if (next) { done.current = g; setCheck(next) } else if (again.current) runCheck()   // an older draft's answer is dropped; the newest is checked
    else setCheck((c) => (c && c.phase === 'checking' ? null : c))
  }
  const arm = () => {
    stopTimer()
    const fire = () => { timer.current = null; if (live.current) runCheck() }
    if (typeof ctx.setTimeout === 'function') { const stop = ctx.setTimeout(fire, SAVE_CHECK_MS); timer.current = typeof stop === 'function' ? stop : null } else { const t = setTimeout(fire, SAVE_CHECK_MS); timer.current = () => clearTimeout(t) }
  }
  const edit = (fn) => {
    const from = typeof document !== 'undefined' ? document.activeElement : null
    lastEdit.current = from && from !== document.body ? from : null
    gen.current += 1
    setDraft((x) => fn(structuredCloneSafe(x)))
    setDirty(true); setCheck(null); setNote(null)
    arm()
  }
  // Focus never falls to the page body. When something that may hold focus is about to go away (the Save bar, a
  // chooser, a confirm, a removed pill), its handler names where focus belongs next: giveFocus(candidates...), each an
  // element or a function returning one. After the redraw (and once nothing is busy) the first candidate that is on
  // screen and enabled takes focus, but only if focus really was lost; a control the user moved to keeps it.
  const giveFocus = (...cands) => { want.current = cands }
  const inRegion = (sel) => () => (regionRef.current ? regionRef.current.querySelector(sel) : null)
  const inDock = (sel) => () => (dockRef.current ? dockRef.current.querySelector(sel) : null)
  // The control the last edit came from (for a card in a radio group: the card that is checked now).
  const backToEdit = () => {
    const n = lastEdit.current
    if (!n || !n.isConnected) return null
    return n.getAttribute('role') === 'radio' ? n.parentNode.querySelector('[role=radio][aria-checked=true]') || n : n
  }
  const elsewhere = [() => regionRef.current, () => { const sh = hostRef.current && hostRef.current.closest('.rc-shell'); return sh ? sh.querySelector('[role=tab][aria-selected=true]') : null }]
  useEffect(() => {
    if (!want.current || busy) return
    const cands = want.current
    want.current = null
    const a = document.activeElement
    if (a && a !== document.body && a.isConnected && !a.disabled) return
    for (const c of cands) {
      const n = typeof c === 'function' ? c() : c
      if (n && n.isConnected && !n.disabled && typeof n.focus === 'function') { n.focus(); if (document.activeElement === n) return }
    }
  })
  // A view choice (the per-day rows): part of the draft object, but nothing to save.
  const view = (fn) => setDraft((x) => fn(structuredCloneSafe(x)))
  const undo = () => { giveFocus(backToEdit, ...elsewhere); gen.current += 1; stopTimer(); setDraft(structuredCloneSafe(saved)); setDirty(false); setCheck(null); setNote(null); setPick(null); setRuleNote(null) }
  // Settings an older Ruby file holds: nothing is asked of Ruby until this button is pressed.
  const checkNow = () => { gen.current += 1; stopTimer(); setDirty(true); setCheck(null); setNote(null); runCheck(true) }

  // A check is bound to the revision it was made on, and an open Pause question to the hold state it was asked on: a
  // poll that brings another one withdraws it (fail closed; the draft is kept).
  const baseSeen = useRef(base)
  useEffect(() => {
    if (baseSeen.current === base) return
    baseSeen.current = base
    if (!check && !flight.current) return
    gen.current += 1
    setCheck(null)
    if (latest.current.pending) {
      setNote({ tone: 'warn', text: 'Ruby\u2019s settings changed while you were editing. Nothing was saved; your changes are kept, and Ruby is checking them again.' })
      arm()
    }
  }, [base])
  // Save could not use the check it had (see save): Ruby checks the draft as it is now. Never followed by a commit.
  useEffect(() => {
    if (!redo) return
    gen.current += 1
    stopTimer()
    setCheck(null)
    runCheck(false, redo)
  }, [redo])
  useEffect(() => { if (!stale && waiting.current) { waiting.current = false; if (latest.current.pending) arm() } }, [stale])
  const holdKey = JSON.stringify(st.hold || null)
  useEffect(() => {
    if (ask && ask.hold !== holdKey) {
      giveFocus(inRegion('[data-rc=resume]'), inRegion('[data-rc=pause]'), ...elsewhere)
      setAsk(null)
      setMsg({ tone: 'warn', text: 'Ruby\u2019s pause state changed since you asked. Nothing was done; choose again.' })
    }
  }, [holdKey])
  // "Saved" is retired once Ruby's own acknowledgement covers that revision (as on the v1-v3 page).
  const ackRev = st.loaded && st.effective && typeof st.effective.revision === 'number' ? st.effective.revision : null
  useEffect(() => { if (ackRev !== null) setNote((n) => (n && n.waitRev && ackRev >= n.waitRev ? null : n)) }, [ackRev])
  // Leaving a place closes what was open there and retires answers that have been read.
  const placeSeen = useRef(place)
  useEffect(() => {
    if (placeSeen.current === place) return
    placeSeen.current = place
    setAsk(null); setPick(null); setMsg(null); setRuleNote(null)
    setNote((n) => (n && n.tone === 'ok' ? null : n))
  }, [place])

  // Save commits exactly what Ruby checked and the bar showed, or nothing:
  // - a check whose times were built from the clock (a "right now" choice) and is SAVE_FRESH_S old or older, and any
  //   check carrying a level that has ended since, is not committed and not renewed: Ruby checks the draft again from
  //   now (redo) and the page waits for another press;
  // - otherwise a nonce older than its life is renewed with the same settings and committed only on the same digest;
  // - a commit refused for a reason that is not about the draft (A_RETRY) leads to a fresh check, never a dead end.
  // No path commits after a re-check without another press.
  const save = async () => {
    const c = check
    if (!c || c.phase !== 'ok' || busy || stale || flight.current || c.pv.base_revision !== base) return
    const g = gen.current
    let pv = c.pv
    const life = typeof pv.expires_in_s === 'number' && pv.expires_in_s > 0 ? pv.expires_in_s : SAVE_NONCE_S
    const ended = () => !!pv.settings.override && !(Date.parse(pv.settings.override.expires_at) > Date.now())
    // Still unsaved afterwards: Save again, else the refusal, else the bar. Saved: the changed control, else "Saved".
    giveFocus(inDock('[data-rc=savebar-save]'), inDock('[data-rc=savebar-refused]'), inDock('[data-rc=savebar]'), backToEdit, inDock('[data-rc=savebar-msg]'), ...elsewhere)
    if (ended() || (c.rel && Date.now() - c.at >= Math.min(life, SAVE_FRESH_S) * 1000)) { setRedo({ why: 'time' }); return }
    setBusy(true)
    try {
      if (Date.now() - c.at >= life * 1000) {
        // The nonce is too old to present. Ask again about exactly the settings the bar showed; commit only the same digest.
        flight.current = true
        const at = Date.now()
        let fresh
        try {
          fresh = await ctx.rest('/preview', { method: 'POST', body: { target_profile: TARGET, base_revision: pv.base_revision, settings: pv.settings } })
        } finally { flight.current = false }
        if (!live.current || g !== gen.current) return
        if (aUnconfirmed(fresh)) { setCheck(aUnconfirmed(fresh)); return }
        const renewed = { ...fresh, settings: pv.settings, base_revision: pv.base_revision }
        if (fresh.digest !== pv.digest) { setCheck({ phase: 'ok', pv: renewed, at, renewed: true, rel: false }); return }
        pv = renewed
        if (ended()) { setRedo({ why: 'time' }); return }
      }
      const r = await ctx.rest('/commit', { method: 'POST', body: { target_profile: TARGET, intent: pv.intent,
        base_revision: pv.base_revision, digest: pv.digest, settings: pv.settings } })
      if (!live.current) return
      gen.current += 1
      setCheck(null); setDirty(false)
      setNote({ tone: 'ok', waitRev: r && typeof r.revision === 'number' ? r.revision : null, text: 'Saved. Ruby follows this from its next check-in.' })
      await reload(true)
    } catch (ex) {
      if (!live.current) return
      const x = parseRestError(ex)
      if (A_RETRY.has(x.code)) {
        // Not about the draft, and with no answer it is not even certain nothing was saved: read Ruby's settings again,
        // then have Ruby check the draft again. The bar waits for another press.
        setCheck({ phase: 'checking', why: 'again', code: x.code })
        await reload(false)
        if (live.current) setRedo({ why: 'again', code: x.code })
      } else setCheck({ phase: 'refused', ...aRefusal(x, true) })
    } finally { if (live.current) setBusy(false) }
  }
  const closeAsk = () => { giveFocus(inRegion('[data-rc=pause]'), ...elsewhere); setAsk(null) }
  const closePick = (level) => { giveFocus(inRegion(`[data-rc=now-pick][data-level="${level}"]`), inRegion('#rc-jn-level'), ...elsewhere); setPick(null) }
  const runControl = async (action, hours) => {
    giveFocus(inRegion('[data-rc=resume]'), inRegion('[data-rc=pause]'), ...elsewhere)
    setAsk(null)
    setBusy(true)
    try {
      const body = { target_profile: TARGET, action, ...(action === 'pause' ? { hours } : {}) }
      const it = await ctx.rest('/control/intent', { method: 'POST', body })
      const r = await ctx.rest('/control', { method: 'POST', body: { ...body, intent: it.intent } })
      if (!live.current) return
      const text = { hold_set: action === 'stop_today' ? `Ruby is off until ${rt12(r.expires_at, tz)}. The questions it was waiting on are cancelled.` : `Paused until ${rt12(r.expires_at, tz)}.`,
        hold_kept: r.stop ? 'Ruby kept the existing hold and cancelled pending questions.' : 'Ruby kept the existing hold.', lifted: 'Ruby is back on.', none: 'Ruby was not paused.',
        refused: 'The operator has Ruby on hold. Only the operator can lift it, on the Mac.' }[r.outcome]
      if (text) setMsg({ tone: r.outcome === 'refused' || r.outcome === 'hold_kept' ? 'warn' : 'ok', text })
      else setMsg({ tone: 'warn', text: 'Ruby answered in a way this page does not know. The line above shows what Ruby is doing now.', code: String(r.outcome) })
      await reload(false)
    } catch (ex) {
      if (live.current) { const x = parseRestError(ex); setMsg({ tone: 'bad', text: `Not done. ${A_REFUSAL[x.code] || 'Ruby did not do that.'}`, code: x.code }) }
    } finally { if (live.current) setBusy(false) }
  }

  const hold = st.hold || { held: false }
  const settingsPlace = place === 'home' || place === 'schedule' || place === 'style'
  const sp = () => e('span', { className: 'rc-sp' })
  const lv = (l) => NAME5[l] || l
  const intro = (title, lead) => e('div', { className: 'rc-intro' }, e('h1', { className: 'rc-title' }, title), e('p', { className: 'rc-lead' }, lead))

  // ---- Home: hero and Pause ----
  const askRef = useFocusOnOpen(ask && ask.action === 'choose' ? 'choose' : null)
  const stopRef = useFocusOnOpen(ask && ask.action === 'stop_today' ? 'stop' : null)
  const H = heroText(st, tz, saved.upgradeRefused ? null : saved)
  const askBox = !ask ? null : ask.action === 'choose'
    ? e('div', { className: 'rc-ask', role: 'group', 'aria-label': 'Pause for how long', 'data-rc': 'pause-ask', tabIndex: -1, ref: askRef },
      e('strong', null, 'Pause for how long?'),
      ...pauseChoices(desc.pause_hours).map((h) => e('button', { key: h, type: 'button', 'data-rc': 'pause-hours', 'data-hours': String(h), disabled: busy || !!stale, onClick: () => runControl('pause', h) }, `${h} hour${h === 1 ? '' : 's'}`)),
      e('button', { type: 'button', 'data-rc': 'pause-rest', disabled: busy || !!stale, onClick: () => setAsk({ action: 'stop_today', hold: holdKey }) }, 'Rest of today'),
      sp(), e('button', { type: 'button', className: 'rc-link', 'data-rc': 'pause-cancel', disabled: busy, onClick: closeAsk }, 'Never mind'))
    : uiConfirm({ label: 'Stop for the rest of today', title: 'Stop for the rest of today?', lines: ['This also cancels the questions Ruby is waiting on you for.'],
      confirmLabel: 'Yes, stop for today', cancelLabel: 'Never mind', danger: true, busy, blocked: !!stale, name: 'stop', boxRef: stopRef,
      onConfirm: () => runControl('stop_today'), onCancel: closeAsk })
  const hero = e('section', { className: 'rc-card rc-hero', 'aria-label': 'Ruby right now', 'data-rc': 'hero', 'data-state': H.state,
    onKeyDown: (ev) => { if (ev.key === 'Escape' && ask && !busy) { ev.stopPropagation(); closeAsk() } } },
    e('div', { className: 'rc-hero-main' },
      e('h2', { 'data-rc': 'hero-title' }, e('span', { className: 'rc-dot', 'aria-hidden': 'true' }), H.title),
      e('p', { className: 'rc-hero-sub', 'data-rc': 'hero-sub' }, H.sub),
      H.facts.length ? e('ul', { className: 'rc-facts', 'data-rc': 'hero-facts' }, ...H.facts.map((t, i) => e('li', { key: i }, t))) : null,
      st.settings && !st.loaded && !d.upgrading ? e('p', { className: 'rc-muted', 'data-rc': 'hero-waiting' }, 'Ruby picks up your latest saved changes at its next check-in.') : null),
    e('div', { className: 'rc-acts' },
      hold.held && H.resume ? e('button', { type: 'button', className: 'rc-big', 'data-kind': 'primary', 'data-rc': 'resume', disabled: busy || !!stale, onClick: () => runControl('resume') }, 'Resume now') : null,
      hold.held ? null : e('button', { type: 'button', className: 'rc-big', 'data-rc': 'pause', 'aria-expanded': String(!!ask), disabled: busy || !!ask || !!stale, onClick: () => setAsk({ action: 'choose', hold: holdKey }) }, aIcon('pause'), 'Pause Ruby'),
      H.state === 'off' && !hold.held && v && go ? e('button', { type: 'button', 'data-rc': 'go-hours', onClick: () => go('schedule') }, 'Change hours') : null,
      fresh && !hold.held && go ? e('button', { type: 'button', 'data-kind': 'primary', 'data-rc': 'go-level', onClick: () => go('schedule') }, 'Choose a level') : null),
    askBox)
  const msgBox = msg ? e('div', { className: 'rc-msg', 'data-tone': msg.tone, role: 'status', 'data-rc': 'hero-msg', 'data-code': msg.code || undefined }, msg.text, msg.code ? aCodeBox(msg.code) : null) : null
  // Shown under each settings place (Home, Schedule, Style): they explain why a save is offered or refused.
  const upgradeNotes = [
    d.upgrading && !d.upgradeRefused && !fresh ? e('div', { key: 'up', className: 'rc-msg', 'data-tone': 'warn' }, 'Your current settings are shown in the new layout, as Ruby itself converts them (Do-not-disturb times and a running temporary level included). Saving here stores them in the new format (Ruby previews it first).') : null,
    d.upgradeRefused ? e('div', { key: 'no', className: 'rc-msg', 'data-tone': 'bad', 'data-upgrade-refused': d.upgradeRefused },
      'Ruby cannot bring your current settings into this page, so nothing can be saved here. What you see is only an approximation. The person who set Ruby up can move the settings on the Mac.',
      e('details', { className: 'rc-more rc-code' }, e('summary', null, 'Technical details'),
        e('p', { className: 'rc-muted' }, `Ruby\u2019s code: ${d.upgradeRefused}. The installer\u2019s settings step (apply_v4.py --migrate-only) moves the settings to the new format.`))) : null]

  // ---- Home: Right now ----
  const ovr = d.clearOverride ? null : d.keepOverride
  const ovrLive = !!(ovr && Date.parse(ovr.expires_at) > Date.now())
  const nowAsk = (l) => (l === 'quiet' ? 'Give me space' : l === 'max' ? 'Stay close' : lv(l))
  const nowDoing = (l) => (l === 'quiet' ? 'Giving you space' : l === 'max' ? 'Staying close' : lv(l))
  const lengths = [...JUST_MINUTES, ...(v && v.today && v.today.end ? ['end'] : [])]
  const rightNowCard = e('section', { className: 'rc-card', 'aria-label': 'Right now', 'data-rc': 'right-now',
    onKeyDown: (ev) => { if (ev.key === 'Escape' && pick && !d.justNow) { ev.stopPropagation(); closePick(pick) } } },
    e('h2', null, 'Need something different right now?'),
    e('p', { className: 'rc-sub' }, 'Just for a while. It ends by itself and your schedule takes over again. Ruby\u2019s hours and Off times still win.'),
    d.justNow ? e('div', { className: 'rc-ask', role: 'group', 'aria-label': 'Your choice for right now', tabIndex: -1, 'data-rc': 'now-chosen' },
      e('span', null, e('strong', null, nowAsk(d.justNow.level)), ` for ${aDur(d.justNow.minutes)}. It starts when you save.`), sp(),
      e('button', { type: 'button', className: 'rc-link', disabled: busy, onClick: () => { giveFocus(inRegion('[data-rc=now-pick]'), ...elsewhere); edit((x) => { x.justNow = null; return x }) } }, 'Cancel'))
      : ovrLive ? e('div', { className: 'rc-ask', 'data-rc': 'now-running' },
        e('span', null, e('strong', null, nowDoing(ovr.level)), ` until ${rt12(ovr.expires_at, tz)}.`), sp(),
        e('button', { type: 'button', disabled: busy, onClick: () => { giveFocus(inRegion('[data-rc=now-pick]'), ...elsewhere); edit((x) => { x.clearOverride = true; return x }) } }, 'End it now'))
        : d.clearOverride && d.keepOverride ? e('p', { className: 'rc-muted', 'data-rc': 'now-ending' }, 'It ends when you save.') : null,
    d.justNow ? null : e('div', { className: 'rc-picks' },
      ...[['quiet', 'space', 'Give me space', 'Only the essentials for a while.'], ['max', 'close', 'Stay close', 'More check-ins while I get through something.']].map(([l, icon, title, hint]) =>
        e('button', { key: l, type: 'button', className: 'rc-pick', 'data-rc': 'now-pick', 'data-level': l, 'aria-pressed': String(pick === l), disabled: busy, onClick: () => setPick(pick === l ? null : l) },
          aIcon(icon), e('span', { className: 'rc-pick-text' }, e('strong', null, title), e('span', null, hint))))),
    pick && !d.justNow ? e('div', { className: 'rc-ask', role: 'group', 'aria-label': `${nowAsk(pick)}: for how long`, 'data-rc': 'now-lengths' },
      e('strong', null, `${nowAsk(pick)} for`),
      ...lengths.map((m) => e('button', { key: m, type: 'button', 'data-minutes': String(m), disabled: busy,
        onClick: () => { const level = pick; giveFocus(inRegion('[data-rc=now-chosen]'), ...elsewhere); setPick(null); edit((x) => { x.justNow = { level, minutes: m }; x.clearOverride = false; return x }) } }, m === 'end' ? 'The rest of today' : aMinutes(m))),
      sp(), e('button', { type: 'button', className: 'rc-link', onClick: () => closePick(pick) }, 'Never mind')) : null,
    d.justNow ? null : e('details', { className: 'rc-more' }, e('summary', null, 'Another level'),
      e('div', { className: 'rc-row' }, e('label', { htmlFor: 'rc-jn-level' }, 'Use this level for a while'),
        sel({ id: 'rc-jn-level', name: 'jn-level', value: pick || '', disabled: busy, onChange: (ev) => setPick(ev.target.value || null) }, [['', 'Choose a level'], ...LEVELS5.map((l) => [l, NAME5[l]])]))))

  // ---- Home: Today, For you, How it's going ----
  const today = aToday(tz)
  const todayCard = saved.upgradeRefused || !today ? null : e('section', { className: 'rc-card rc-linked', 'aria-label': 'Today' },
    e('h2', null, 'Today'),
    go ? e('button', { type: 'button', className: 'rc-link rc-card-link', 'data-rc': 'go-schedule', onClick: () => go('schedule') }, 'Change schedule') : null,
    aWeek({ rows: [[DAY_LABEL[today.day], [today.day]]], hours: saved.hours, intensity: saved.intensity, nowMin: today.min }))
  const items = Array.isArray(forYou) ? forYou.filter((x) => x && x.text) : []
  const forYouCard = items.length ? e('section', { className: 'rc-card', 'aria-label': 'For you', 'data-rc': 'for-you' },
    e('h2', null, 'For you'),
    e('ul', { className: 'rc-foryou' }, ...items.map((it, i) => e('li', { key: it.key || i, 'data-key': it.key || undefined },
      it.tag ? uiPill(it.tag, { tone: it.tone || null }) : null,
      e('span', { className: 'rc-foryou-text' }, it.text),
      it.actionLabel && typeof it.onAction === 'function' ? e('button', { type: 'button', onClick: it.onAction }, it.actionLabel) : null)))) : null
  const accCard = acceptanceCard(st)

  // ---- Schedule ----
  const rowsSpec = d.perDay ? DAYS.map((x) => [DAY_LABEL[x], [x]]) : [['Weekdays', WEEKDAYS], ['Weekends', WEEKENDS]]
  const setHours = (days, key, val) => edit((x) => { for (const day of days) { const cur = x.hours.days[day] === 'off' ? { start: '08:00', end: '22:00' } : x.hours.days[day]; x.hours.days[day] = { ...cur, [key]: val } } return x })
  // Switching a row off remembers each day's hours (for as long as the page is open, across a save), so switching it
  // on again brings them back and leaves nothing to save.
  const setOff = (days, off) => {
    if (off) for (const day of days) { const w = d.hours.days[day]; if (w && w !== 'off') hoursMemo.current[day] = { start: w.start, end: w.end } }
    edit((x) => { for (const day of days) x.hours.days[day] = off ? 'off' : { ...(hoursMemo.current[day] || { start: '08:00', end: '22:00' }) }; return x })
  }
  const firstOpen = (days) => days.map((x) => d.hours.days[x]).find((w) => w !== 'off')
  const inForce = inForceText(st, tz)
  const hc = desc.hard_ceiling
  const levelOn = LEVELS5.includes(d.intensity.default)
  const levelCard = e('section', { className: 'rc-card', 'aria-label': 'How closely', 'data-rc': 'levels' },
    e('h2', null, 'How closely should Ruby keep up with you?'),
    e('p', { className: 'rc-sub' }, 'Your everyday level. Pick the one that sounds right.'),
    levelOn ? null : e('p', { className: 'rc-note', 'data-rc': 'level-note' }, e('strong', null, `${lv(d.intensity.default)}. `), levelSentence(desc, d.intensity.default)),
    uiOptionCards({ label: 'Everyday level', name: 'levels', value: d.intensity.default, columns: 5, disabled: busy,
      options: LEVELS5.map((l, i) => ({ value: l, title: NAME5[l], hint: A_LEVEL_TAG[l],
        extra: e('span', { className: 'rc-lvl-bars', 'aria-hidden': 'true' }, ...[0, 1, 2, 3, 4].map((n) => e('i', { key: n, 'data-on': String(n <= i), style: { height: `${6.8 + n * 2.8}px` } }))) })),
      onChange: (l) => edit((x) => { x.intensity.default = l; x.intensity.custom = null; return x }) }),
    e('p', { className: 'rc-muted', 'data-slider-label': 'true' }, sliderLabel(d.intensity),
      d.intensity.schedule.length ? ' \u2014 your busier or calmer times and a \u201cright now\u201d choice take over when they apply' : null),
    levelOn && levelDoes(desc, d.intensity.default) ? e('p', { className: 'rc-plain', 'data-rc': 'level-does' }, levelDoes(desc, d.intensity.default)) : null,
    levelOn ? e('p', { className: 'rc-plain', 'data-rc': 'level-plain' }, levelPlain(desc, d.intensity.default)) : null,
    e('details', { className: 'rc-more' }, e('summary', null, 'Show the exact numbers'),
      e('p', { className: 'rc-level-text' }, levelSentence(desc, d.intensity.default)),
      inForce ? e('p', { 'data-in-force': 'true' }, inForce) : null,
      hc ? e('p', null, `Limits that never change: at most ${hc.weekday} texts a weekday, ${hc.weekend} a weekend day, ${hc.per_hour} an hour, at least ${hc.min_gap_min} min apart. Pause and Stop always win.`) : null))

  const zoneShown = zoneOpen || d.hours.timezone !== saved.hours.timezone || !zoneFormatter(d.hours.timezone)
  const perDayStuck = d.perDay && needsPerDay(d.hours, d.intensity)
  const hoursCard = e('section', { className: 'rc-card', 'aria-label': 'When is Ruby on' },
    e('h2', null, 'When is Ruby on?'),
    e('p', { className: 'rc-sub' }, 'Outside these hours Ruby is completely quiet. No checking, no texts.'),
    e('div', { className: 'rc-hrows' }, ...rowsSpec.map(([label, days]) => {
      const w = firstOpen(days)
      const allOff = days.every((x) => d.hours.days[x] === 'off')
      return e('div', { key: label, className: 'rc-hrow', 'data-row': label },
        uiSwitch({ checked: !allOff, onChange: (on) => setOff(days, !on), label: `${label}: Ruby is on`, disabled: busy, name: `on-${label}` }),
        e('strong', null, label),
        allOff ? e('span', { className: 'rc-muted rc-times' }, 'Off. Ruby stays quiet.') : e('span', { className: 'rc-row rc-times' },
          sel({ name: `start-${label}`, 'aria-label': `${label} start`, value: w ? w.start : '08:00', disabled: busy, onChange: (ev) => setHours(days, 'start', ev.target.value) }, timeOptions(0, 1410).map((t) => [t, t12(t)])),
          e('span', null, 'to'),
          sel({ name: `end-${label}`, 'aria-label': `${label} end`, value: w ? w.end : '22:00', disabled: busy, onChange: (ev) => setHours(days, 'end', ev.target.value) }, timeOptions(30, 1440).map((t) => [t, t12(t)]))))
    })),
    uiSwitchRow({ checked: !!d.hours.busy_suppression, onChange: (on) => edit((x) => { x.hours.busy_suppression = on; return x }),
      label: 'Stay quiet while my calendar shows I\u2019m busy', hint: 'Texts wait until the meeting is over.', disabled: busy, name: 'busy' }),
    e('p', { className: 'rc-muted rc-hours-foot' },
      e('span', { 'data-rc': 'hours-zone', 'data-zone': d.hours.timezone, title: d.hours.timezone }, `Times are ${aZoneName(d.hours.timezone)} time. `),
      zoneShown ? null : e('button', { type: 'button', className: 'rc-link', 'data-rc': 'zone-change', disabled: busy || locked, onClick: () => setZoneOpen(true) }, 'Change'),
      zoneShown ? null : ' \u00b7 ',
      e('button', { type: 'button', className: 'rc-link', 'data-rc': 'perday', 'aria-pressed': String(!!d.perDay), disabled: busy || perDayStuck, onClick: () => view((x) => { x.perDay = !x.perDay; return x }) },
        d.perDay ? 'Use the same hours for weekdays and for weekends' : 'Use different hours for each day')),
    zoneShown ? e('div', { className: 'rc-row' },
      e('label', { htmlFor: 'rc-hours-tz' }, 'Time zone'),
      sel({ id: 'rc-hours-tz', name: 'hours-timezone', value: d.hours.timezone, disabled: busy || locked,
        onChange: (ev) => { const z = ev.target.value; edit((x) => { x.hours.timezone = z; return x }) } },
      hoursZones(d.hours.timezone).map((z) => [z, z]))) : null,
    zoneNote(d.hours.timezone, tz) ? e('div', { className: 'rc-note', 'data-zone-note': 'true' }, zoneNote(d.hours.timezone, tz),
      e('details', { className: 'rc-more rc-code' }, e('summary', null, 'Technical details'), e('p', { className: 'rc-muted' }, zoneNoteDetail(d.hours.timezone, tz)))) : null,
    perDayStuck ? e('p', { className: 'rc-muted', 'data-perday-why': 'true' }, 'Some days differ from the others in their row, so each day keeps its own row until they match again.') : null)

  const ruleDays = (k) => (k === 'wk' ? WEEKDAYS : k === 'we' ? WEEKENDS : k === 'all' ? DAYS : [k])
  const addRule = () => {
    const s = mins(newRule.start); const en = mins(newRule.end)
    if (en <= s) { setRuleNote('The end time needs to be after the start time.'); return }
    const g = gridFromRules(d.hours, d.intensity)
    let hit = 0
    for (const day of ruleDays(newRule.days)) for (let i = 0; i < HALVES; i++) if (g[day][i] !== null && g[day][i] !== newRule.level && i * 30 >= s && i * 30 < en) { g[day][i] = newRule.level; hit += 1 }
    if (!hit) { setRuleNote('Nothing changed: that time is outside Ruby\u2019s hours, or already at that level.'); return }
    setRuleNote(null)
    edit((x) => { x.intensity.schedule = rulesFromGrid(x.hours, x.intensity.default, g); return x })
  }
  const timesCard = e('section', { className: 'rc-card', 'aria-label': 'Busier or calmer times' },
    e('h2', null, 'Busier or calmer times'),
    e('p', { className: 'rc-sub' }, 'Want more help during work hours, or less in the evening? Add a time.'),
    e('div', { className: 'rc-pills', 'data-rc': 'rules' }, ...(d.intensity.schedule.length ? d.intensity.schedule.map((r, i) => {
      const words = `${daysText(r.days)} \u00b7 ${t12Range(r.start, r.end)} \u00b7 ${lv(r.level)}`
      return e('span', { key: i, 'data-rule': i }, uiPill(words, { disabled: busy, removeLabel: `Remove this time: ${words}`, onRemove: () => { giveFocus(inRegion('[data-rc=rule-add]')); edit((x) => { x.intensity.schedule.splice(i, 1); return x }) } }))
    }) : [e('span', { key: 'none', className: 'rc-muted' }, 'None yet. Ruby uses your everyday level all day.')])),
    e('div', { className: 'rc-builder', role: 'group', 'aria-label': 'Add a time' },
      e('span', null, 'On'),
      sel({ name: 'rule-days', 'aria-label': 'Days', value: newRule.days, disabled: busy, onChange: (ev) => setNewRule({ ...newRule, days: ev.target.value }) }, [['wk', 'Weekdays'], ['we', 'Weekends'], ['all', 'Every day'], ...DAYS.map((x) => [x, DAY_LABEL[x]])]),
      e('span', null, 'from'),
      sel({ name: 'rule-start', 'aria-label': 'From', value: newRule.start, disabled: busy, onChange: (ev) => setNewRule({ ...newRule, start: ev.target.value }) }, timeOptions(0, 1410).map((t) => [t, t12(t)])),
      e('span', null, 'to'),
      sel({ name: 'rule-end', 'aria-label': 'To', value: newRule.end, disabled: busy, onChange: (ev) => setNewRule({ ...newRule, end: ev.target.value }) }, timeOptions(30, 1440).map((t) => [t, t12(t)])),
      e('span', null, 'be'),
      sel({ name: 'rule-level', 'aria-label': 'Level', value: newRule.level, disabled: busy, onChange: (ev) => setNewRule({ ...newRule, level: ev.target.value }) }, STRIP.map((l) => [l, NAME5[l]])),
      e('button', { type: 'button', 'data-kind': 'primary', 'data-rc': 'rule-add', disabled: busy, onClick: addRule }, 'Add this time')),
    ruleNote ? e('p', { className: 'rc-note', role: 'status', 'data-rc': 'rule-note' }, ruleNote) : null,
    e('h3', null, 'Your week at a glance'),
    aWeek({ rows: d.perDay ? DAYS.map((x) => [DAY_LABEL[x], [x]]) : [['Mon\u2013Fri', WEEKDAYS], ['Sat\u2013Sun', WEEKENDS]], hours: d.hours, intensity: d.intensity, legend: true }))

  // ---- Style ----
  const ft = d.follow
  const tm = ft.timings || desc.timings_default
  const tb = desc.timings_bounds || {}
  const stepOpts = (k) => { const [lo, hi, s] = tb[k] || [30, 720, 30]; const o = []; for (let m = lo; m <= hi; m += s) o.push([String(m), aMinutes(m)]); return o }
  const bubble = (t) => (t ? e('span', { className: 'rc-bubble' }, t) : null)
  const toneCard = e('section', { className: 'rc-card', 'aria-label': 'Tone' },
    e('h2', null, 'Tone'),
    e('p', { className: 'rc-sub' }, 'The same message, in each tone. Examples only: Ruby\u2019s real wording varies.'),
    uiOptionCards({ label: 'Tone', name: 'tone', value: ft.tone, columns: Math.min(4, (desc.tones || []).length || 1), disabled: busy,
      options: (desc.tones || []).map((t) => ({ value: t, title: TONE_LABEL[t] || t, extra: bubble(A_TONE_EX[t]) })),
      onChange: (t) => edit((x) => { x.follow.tone = t; return x }) }))
  const styles = Array.isArray(desc.check_in_styles) ? desc.check_in_styles : []
  const styleWords = (k) => { const [title, hint] = (CHECK_IN_STYLE_LABEL[k] || k).split(' \u2014 '); return { title, hint: hint ? hint.charAt(0).toUpperCase() + hint.slice(1) + '.' : null } }
  const checkinCard = styles.length ? e('section', { className: 'rc-card', 'aria-label': 'Check-ins', 'data-check-in-style': checkInStyleOf(ft, desc) },
    e('h2', null, 'When Ruby asks \u201cdid you do it?\u201d'),
    e('p', { className: 'rc-sub', 'data-check-in-note': 'true' }, CHECK_IN_STYLE_NOTE),
    uiOptionCards({ label: 'Check-in wording', name: 'check-in-style', value: checkInStyleOf(ft, desc), columns: Math.min(3, styles.length), disabled: busy,
      options: styles.map((k) => ({ value: k, ...styleWords(k), extra: bubble(A_CHECKIN_EX[k]) })),
      onChange: (k) => edit((x) => { x.follow.check_in_style = k; return x }) })) : null
  const followCard = e('section', { className: 'rc-card', 'aria-label': 'Follow-through style' },
    e('h2', null, 'Follow-through'),
    ...A_FOLLOW.map(([k, label, hint]) => uiSwitchRow({ checked: !!ft[k], label, hint, disabled: busy, name: `ft-${k}`,
      onChange: (on) => edit((x) => { x.follow[k] = on; return x }) })),
    e('div', { className: 'rc-switch-row' },
      e('span', { className: 'rc-switch-text' }, e('strong', null, e('label', { htmlFor: 'rc-reminder-after' }, 'Remind me again after')), e('span', null, 'When you have not answered a check-in.')),
      sel({ id: 'rc-reminder-after', name: 'reminder-after', value: String(tm.reminder_after_min), disabled: busy, onChange: (ev) => edit((x) => { x.follow.timings = { ...tm, reminder_after_min: Number(ev.target.value) }; return x }) }, stepOpts('reminder_after_min'))),
    e('div', { className: 'rc-switch-row' },
      e('span', { className: 'rc-switch-text' }, e('strong', null, e('label', { htmlFor: 'rc-one-thing-window' }, 'One thing at a time: wait up to')), e('span', null, 'How long Ruby waits for your answer before it sends something new.')),
      sel({ id: 'rc-one-thing-window', name: 'one-thing-window', value: String(tm.one_thing_window_min), disabled: busy, onChange: (ev) => edit((x) => { x.follow.timings = { ...tm, one_thing_window_min: Number(ev.target.value) }; return x }) }, stepOpts('one_thing_window_min'))))

  // ---- Setup: two collapsed cards ----
  const fold = (label, title, text) => e('details', { className: 'rc-card rc-fold', 'aria-label': label }, e('summary', null, e('h2', null, title)), e('p', { className: 'rc-muted' }, text))
  const limitsCard = fold('Limits that never change', 'Limits that never change',
    `At most ${desc.hard_ceiling.weekday} texts a weekday, ${desc.hard_ceiling.weekend} a weekend day, ${desc.hard_ceiling.per_hour} an hour, at least ${desc.hard_ceiling.min_gap_min} min apart. Stop, Hold and Pause always win. Nothing is sent outside Ruby\u2019s hours. Controls never change what Ruby may read or do.`)
  const permsCard = fold('Permissions', 'Permissions and sources (read-only)', (st.permissions && st.permissions.note) || 'Not reported.')

  const own = place === 'home' ? [hero, msgBox, ...upgradeNotes, stale ? null : e(OutputFeedback, { key: `feedback-${outputEpoch()}`, ctx }), rightNowCard, todayCard,
    forYouCard || accCard ? e('div', { className: 'rc-grid' }, forYouCard, accCard) : null]
    : place === 'schedule' ? [intro('When and how much', 'Set it once. Ruby follows it every day until you change it.'), ...upgradeNotes, levelCard, hoursCard, timesCard]
      : place === 'style' ? [intro('How Ruby talks to you', 'This changes Ruby\u2019s wording. It never changes how often Ruby texts.'), ...upgradeNotes, toneCard, checkinCard, !stale && e(CheckinModeCard, { key: 'checkin-mode', ctx }), followCard]
        : place === 'setup' ? [limitsCard, permsCard, !stale && e(TriageModeCard, { key: 'triage-mode', ctx }), !stale && e(ResearchModeCard, { key: 'research-mode', ctx }), !stale && e(AdaptiveGoalsCard, { key: 'adaptive-goals', ctx }), !stale && e(AutonomyModeCard, { key: 'autonomy-mode', ctx }), !stale && e(NotesSetup, { key: 'notes', ctx }), !stale && e(PracticeLab, { key: labEpoch(), ctx })]
          : null
  const region = own ? e('div', { key: 'own', className: 'rc', 'data-wide': String(wide), role: 'region', 'aria-label': 'Ruby Controls', 'data-rc': 'settings', tabIndex: -1, ref: regionRef },
    e('div', { key: place, className: 'rc-v4', 'data-v4': 'true', 'data-place': place }, ...own)) : null

  // ---- the dock: settings answers and the Save bar ----
  // At rest the bar is one compact block: "Not saved yet", the first two changes (and how many more), one state line, Undo
  // changes and Save. Everything else (the whole list, Ruby's week and limits) is inside "See what will change",
  // which scrolls inside the bar instead of growing over the page. A refusal is shown in the bar itself.
  const ok = check && check.phase === 'ok' ? check : null
  const phase = !pending ? null : locked ? 'locked' : check ? check.phase : 'idle'
  const maxIn = pending && aMaxInChange(saved, d)
  const renewedNow = !!(ok && ok.renewed)
  useEffect(() => { if (renewedNow) setMoreOpen(true) }, [renewedNow])   // a changed answer is put in front of the user
  const changes = pending ? v4Changes(saved, d) : []
  const list = [...(!d.upgrading || locked ? [] : fresh ? (changes.length ? [] : ['Keep Ruby\u2019s starting settings']) : ['Your settings move to the new format']), ...changes]
  // A refusal that is not about the draft (Ruby did not answer, a spent nonce) can be asked again with one press.
  const retry = phase === 'refused' && !!check.code && A_RETRY.has(String(check.code).split(' ')[0])
  const stateText = stale && phase !== 'locked' ? 'Ruby did not answer. Your changes are still here; trying again\u2026'
    : phase === 'idle' ? 'Ruby checks this in a moment.'
      : phase === 'checking' ? (check.why === 'again' ? 'Ruby needs to check this again\u2026' : check.why === 'time' ? 'Checking the timing with Ruby again\u2026' : 'Checking with Ruby\u2026')
        : phase === 'locked' ? 'Nothing can be saved from this page. Home explains why.'
          : phase === 'refused' ? (retry ? 'Nothing was saved. You can ask Ruby again.' : 'Change something to check again, or undo your changes.')
            : 'Ruby checked these changes'
  const saveBar = pending ? e('div', { className: 'rc-save', role: 'region', 'aria-label': 'Unsaved changes', tabIndex: -1, 'data-rc': 'savebar', 'data-state': phase, 'data-open': String(moreOpen) },
    e('div', { className: 'rc-save-top' },
      e('div', { className: 'rc-save-text' },
        e('p', { className: 'rc-save-line' },
          e('strong', { className: 'rc-save-title', 'data-unsaved': 'true' }, UNSAVED_TEXT),
          list.length ? e('span', { className: 'rc-save-first', 'data-rc': 'savebar-first' }, list[0]) : null,
          list.length > 1 ? e('span', { className: 'rc-save-first', 'data-rc': 'savebar-second' }, list[1]) : null,
          list.length > 2 ? e('span', { className: 'rc-save-count', 'data-rc': 'savebar-count' }, `+${list.length - 2} more`) : null),
        e('p', { className: 'rc-save-state' },
          e('span', { role: 'status', 'data-rc': 'savebar-status', 'data-stale': stale || undefined }, stateText),
          e('button', { type: 'button', className: 'rc-link', 'data-rc': 'savebar-more', 'aria-expanded': String(moreOpen), 'aria-controls': 'rc-save-detail', onClick: () => setMoreOpen(!moreOpen) }, 'See what will change'))),
      e('div', { className: 'rc-save-btns' },
        retry ? e('button', { type: 'button', 'data-rc': 'savebar-recheck', disabled: busy || !!stale, onClick: () => setRedo({ why: 'again', code: check.code }) }, 'Check again') : null,
        e('button', { type: 'button', 'data-rc': 'savebar-undo', disabled: busy, onClick: undo }, 'Undo changes'),
        e('button', { type: 'button', className: 'rc-big', 'data-kind': 'primary', 'data-rc': 'savebar-save', disabled: busy || !ok || !!stale, onClick: save }, busy && ok ? 'Saving\u2026' : 'Save'))),
    phase === 'refused' ? e('div', { className: 'rc-msg', 'data-tone': 'bad', role: 'alert', tabIndex: -1, 'data-rc': 'savebar-refused', 'data-code': check.code || undefined },
      e('span', { 'data-rc': 'refused-text' }, check.text), check.code ? aCodeBox(check.code) : null) : null,
    // Never behind a closed panel: Ruby's limits for Max when the change adds Max time, and an answer that changed.
    ok && maxIn && v4MaxText(ok.pv) ? e('p', { className: 'rc-save-note', 'data-rc': 'savebar-max' }, v4MaxText(ok.pv)) : null,
    ok && ok.renewed ? e('p', { className: 'rc-save-note', role: 'status', 'data-rc': 'savebar-renewed' }, 'Ruby\u2019s answer is different from the one you saw. It is shown below. Look again, then press Save.') : null,
    ok && ok.why === 'time' ? e('p', { className: 'rc-save-note', role: 'status', 'data-rc': 'savebar-renewed' }, 'That was a while ago, so Ruby checked the timing again: it now counts from this moment. Nothing is saved yet. Press Save.') : null,
    ok && ok.why === 'again' ? e('div', { className: 'rc-save-note', role: 'status', 'data-rc': 'savebar-renewed' },
      e('span', { 'data-rc': 'refused-text' }, 'Ruby needed to check this again, and has. Nothing is saved yet. Press Save.'), ok.code ? aCodeBox(ok.code) : null) : null,
    e('div', { className: 'rc-save-detail', id: 'rc-save-detail', 'data-rc': 'savebar-detail', hidden: !moreOpen, role: 'group', 'aria-label': 'What will change', tabIndex: moreOpen ? 0 : undefined },
      e('ul', { className: 'rc-list', 'data-rc': 'savebar-changes' }, ...list.map((t, i) => e('li', { key: i }, t))),
      ok ? e('p', { 'data-rc': 'savebar-result' }, v4ResultText(ok.pv, maxIn)) : null,
      ok ? e('p', { className: 'rc-muted' }, 'The week Ruby will follow:') : null,
      ok ? e('ul', { className: 'rc-list', 'data-rc': 'savebar-week', 'aria-label': 'The week Ruby will follow' }, ...v4WeekLines(ok.pv.effects.week).map((t, i) => e('li', { key: i }, t))) : null)) : null
  const upBar = !pending && d.upgrading && !locked && settingsPlace ? e('div', { className: 'rc-save', role: 'region', 'aria-label': fresh ? 'Starting settings' : 'Older settings format', 'data-rc': 'savebar', 'data-state': 'upgrade' },
    e('div', { className: 'rc-save-top' },
      e('div', { className: 'rc-save-text' },
        e('p', { className: 'rc-save-title' }, fresh ? 'Nothing is chosen yet' : 'Your settings are still in the older format'),
        e('p', { className: 'rc-muted' }, fresh ? 'Pick how closely Ruby should keep up with you, then Save. Until then Ruby keeps its starting settings.'
          : 'Ruby can store them in the new format. It checks them first, and nothing is saved until you press Save.')),
      e('div', { className: 'rc-save-btns' },
        e('button', { type: 'button', 'data-kind': fresh ? undefined : 'primary', 'data-rc': 'savebar-check', disabled: busy, onClick: checkNow }, fresh ? 'Keep the starting settings' : 'Check with Ruby')))) : null
  const noteBox = note ? e('div', { className: 'rc-msg', 'data-tone': note.tone, role: 'status', tabIndex: -1, 'data-rc': 'savebar-msg' }, note.text) : null
  const hasDock = !!(noteBox || saveBar || upBar)
  // Nothing in use may sit behind the dock: a control that takes focus, or is in use when the dock appears or grows,
  // is scrolled clear of it (the CSS scroll margin does the same for the browser's own focus scrolling). An open
  // "See what will change" is capped at half the pane it scrolls in.
  useEffect(() => {
    const dockEl = dockRef.current
    const host = dockEl && dockEl.parentNode
    if (!host) return undefined
    hostRef.current = host
    const onFocus = (ev) => aKeepClear(dockEl, ev.target)
    host.addEventListener('focusin', onFocus)
    return () => host.removeEventListener('focusin', onFocus)
  }, [hasDock, place])
  useEffect(() => {
    const dockEl = dockRef.current
    if (!dockEl) return
    const pane = aScroller(dockEl)
    if (pane && pane.clientHeight) dockEl.style.setProperty('--rc-save-max', `${Math.round(pane.clientHeight / 2) - 16}px`)
    aKeepClear(dockEl, document.activeElement)
  }, [hasDock, phase, moreOpen, place])
  const dock = hasDock ? uiDock({ key: 'dock', role: 'group', 'aria-label': 'Settings changes', ref: dockRef }, noteBox, saveBar || upBar) : null
  return [region, dock]
}

function confirmText(c, runningBoost) {
  const fx = c.effects || {}
  const yn = (v) => (v === false ? 'no' : v === true ? 'YES' : 'not reported')
  let t = `Ruby checked these settings (digest ${String(c.digest).slice(0, 8)}\u2026) for revision ${c.base_revision + 1}. Permissions change: ${yn(fx.permissions_change)}.`
  const sb = fx.support_budget
  if (c.settings.support_boost && sb && sb.nudges) {
    const n = sb.nudges
    t += ` Max support until ${fmtTime(sb.expires_at)}: at most ${n.weekday} per weekday, ${n.weekend} per weekend day, ${n.hour} per hour, at least ${n.gap_min} min apart; then ${backTo(sb)}. Quiet hours change: ${yn(sb.quiet_override)}.`
  } else if (runningBoost && !c.settings.support_boost) {
    t += ' Max support ends when this is saved.'
  }
  const sc = fx.support_schedule
  if (c.settings.support_schedule && sc && sc.nudges) {
    const n = sc.nudges
    t += ` Max support every day ${sc.start}\u2013${sc.end}: at most ${n.weekday} per weekday, ${n.weekend} per weekend day, ${n.hour} per hour, at least ${n.gap_min} min apart; outside those hours ${backTo(sc)}. Quiet hours change: ${yn(sc.quiet_override)}.`
  } else if (c.hadSchedule && !c.settings.support_schedule) {
    t += ' Daily Max support hours end when this is saved.'
  }
  return t
}

function structuredCloneSafe(v) {
  return JSON.parse(JSON.stringify(v))
}

// ---------------------------------------------------------------- shared UI kit (Beta 7 layout)
// Small building blocks for the five places. Each returns a plain element (call them, do not mount them), takes its
// colours from the host theme variables through the rc-* classes at the end of CSS, and carries a data-rc hook.

// On/off switch: a real button with role=switch. label is its accessible name. onChange(nextChecked).
export function uiSwitch({ checked, onChange, label, disabled = false, name = null, describedBy = null }) {
  return e('button', { type: 'button', role: 'switch', className: 'rc-switch', 'data-rc': name ? `switch-${name}` : 'switch', name: name || undefined,
    'aria-checked': String(!!checked), 'aria-label': label, 'aria-describedby': describedBy || undefined, disabled, onClick: () => onChange(!checked) })
}
// A switch with its visible label and an optional hint line, as one row (text first, switch at the end).
export function uiSwitchRow({ checked, onChange, label, hint = null, disabled = false, name = null }) {
  const hintId = hint && name ? `rc-sw-${name}-hint` : null
  return e('div', { className: 'rc-switch-row', 'data-rc': name ? `switch-row-${name}` : 'switch-row' },
    e('span', { className: 'rc-switch-text' }, e('strong', null, label), hint ? e('span', { id: hintId || undefined }, hint) : null),
    uiSwitch({ checked, onChange, label, disabled, name, describedBy: hintId }))
}
// Segmented control: one of a few short choices. options: [[value, text], ...]. onChange(value) only on a change.
export function uiSegmented({ label, value, options, onChange, disabled = false, name = null }) {
  return e('div', { className: 'rc-seg', role: 'group', 'aria-label': label, 'data-rc': name ? `seg-${name}` : 'seg' },
    ...options.map(([v, text]) => e('button', { key: v, type: 'button', 'data-value': v, 'aria-pressed': String(v === value), disabled,
      onClick: () => { if (v !== value) onChange(v) } }, text)))
}
// Pill / chip. tone: ok | warn | bad | none (default: the section hue). onRemove adds a small remove button.
export function uiPill(text, { tone = null, onRemove = null, removeLabel = null, disabled = false, key = undefined } = {}) {
  return e('span', { key, className: 'rc-pill', 'data-rc': 'pill', 'data-tone': tone || undefined }, text,
    onRemove ? e('button', { type: 'button', 'aria-label': removeLabel || `Remove ${text}`, disabled, onClick: onRemove }, '\u00d7') : null)
}
// Option cards: a radio group of cards. options: [{ value, title, hint, extra }]. One tab stop (the checked card, or
// the first); arrow keys move and choose, as in a native radio group. columns sets the wide-pane column count.
export function uiOptionCards({ label, value, options, onChange, disabled = false, name = null, columns = null }) {
  const at = options.findIndex((o) => o.value === value)
  const onKey = (ev, i) => {
    const step = ev.key === 'ArrowRight' || ev.key === 'ArrowDown' ? 1 : ev.key === 'ArrowLeft' || ev.key === 'ArrowUp' ? -1 : 0
    if (!step || disabled) return
    ev.preventDefault()
    const n = (i + step + options.length) % options.length
    const next = ev.currentTarget.parentNode.querySelectorAll('[role=radio]')[n]
    if (next && typeof next.focus === 'function') next.focus()
    if (options[n].value !== value) onChange(options[n].value)
  }
  return e('div', { className: 'rc-opts', role: 'radiogroup', 'aria-label': label, 'data-rc': name ? `opts-${name}` : 'opts', style: columns ? { '--rc-cols': columns } : undefined },
    ...options.map((o, i) => e('button', { key: o.value, type: 'button', role: 'radio', className: 'rc-opt', 'data-value': o.value, 'aria-checked': String(o.value === value),
      tabIndex: (at < 0 ? i === 0 : i === at) ? 0 : -1, disabled, onClick: () => { if (o.value !== value) onChange(o.value) }, onKeyDown: (ev) => onKey(ev, i) },
    e('span', { className: 'rc-opt-title' }, o.title), o.hint ? e('span', { className: 'rc-opt-hint' }, o.hint) : null, o.extra || null)))
}
// Inline confirm box, placed next to the control that opened it. lines: Ruby's own preview words, one per item.
// tone: warn (default) | bad | info. boxRef: pass useFocusOnOpen(key) so focus moves to the box when it opens.
// blocked disables only the confirm button (an expired or stale review); kids go between the lines and the buttons.
export function uiConfirm({ label, title = null, lines = [], tone = 'warn', confirmLabel = 'Confirm', cancelLabel = 'Cancel', onConfirm, onCancel,
  busy = false, blocked = false, danger = false, boxRef = null, name = null }, ...kids) {
  return e('div', { className: 'rc-confirm', role: 'group', 'aria-label': label, 'data-rc': name ? `confirm-${name}` : 'confirm', 'data-tone': tone, tabIndex: -1, ref: boxRef || undefined },
    title ? e('p', { className: 'rc-confirm-title' }, title) : null,
    lines.length ? e('ul', { className: 'rc-list', 'data-rc': 'confirm-lines' }, ...lines.map((t, i) => e('li', { key: String(i) }, t))) : null,
    ...kids,
    e('div', { className: 'rc-row' },
      e('button', { type: 'button', 'data-kind': danger ? 'danger' : 'primary', 'data-rc': 'confirm-yes', disabled: busy || blocked, onClick: onConfirm }, confirmLabel),
      e('button', { type: 'button', 'data-rc': 'confirm-no', disabled: busy, onClick: onCancel }, cancelLabel)))
}
// A ref that takes focus whenever key changes to a non-null value (a confirm box that just opened).
// The control that last had keyboard focus on the page. A browser drops focus to the page body, without an event,
// when the focused button is disabled (as the opening button is while Ruby is asked), so "what has focus when the box
// opens" is too late: this remembers it from the moment it was focused.
let rcLastFocus = null
let rcFocusWatch = false
function watchFocus() {
  if (rcFocusWatch || typeof document === 'undefined') return
  rcFocusWatch = true
  document.addEventListener('focusin', (ev) => { if (ev.target && ev.target !== document.body) rcLastFocus = ev.target }, true)
}
export function useFocusOnOpen(key) {
  const ref = useRef(null)
  const opener = useRef(null)   // what had focus when the box was asked for: it gets focus back when the box closes
  const near = useRef(null)     // where the box stood and what the opener said, for an opener the page redraws
  useEffect(() => { watchFocus() }, [])
  useEffect(() => {
    const doc = typeof document === 'undefined' ? null : document
    if (!doc) return undefined
    const lost = () => !doc.activeElement || doc.activeElement === doc.body
    if (key != null) {
      if (!opener.current) {
        opener.current = !lost() ? doc.activeElement : rcLastFocus
        const o = opener.current
        near.current = o && ref.current ? { at: ref.current.parentElement, tag: o.tagName, label: o.textContent } : null
      }
      if (ref.current && typeof ref.current.focus === 'function') ref.current.focus()
      return undefined
    }
    let back = opener.current
    const was = near.current
    opener.current = null
    near.current = null
    // Some places take the opening button off the page while the box is open and draw a new one when it closes
    // (a routine's Remove). Then focus goes to the one control of the same kind and name in the place the box stood,
    // and nowhere if that is not exactly one (never to a look-alike elsewhere on the page).
    if (back && !back.isConnected && was && was.at && was.at.isConnected && was.label) {
      const same = [...was.at.querySelectorAll(was.tag)].filter((n) => n.textContent === was.label)
      back = same.length === 1 ? same[0] : null
    }
    if (!back) return undefined
    // Only when focus was left nowhere (the box is gone): never pull it away from where the user has moved it. The
    // opening button may still be disabled for a moment (Ruby is saving): try again briefly until it can take focus.
    let tries = 0
    let timer = null
    const give = () => {
      timer = null
      if (!lost() || !back.isConnected) return
      if (!back.disabled && typeof back.focus === 'function') { back.focus(); return }
      if (++tries <= 20) timer = setTimeout(give, 100)
    }
    give()
    return () => { if (timer) clearTimeout(timer) }
  }, [key])
  return ref
}
// Sticky bottom dock: ordered last in its place and stuck to the bottom of the pane (see .rc-dock). V4Board's
// Confirm box, unsaved hint and Revert / Review changes bar live in it.
export function uiDock(props, ...kids) {
  return e('div', { className: 'rc rc-dock', 'data-rc': 'dock', ...(props || {}) }, ...kids)
}

// ---------------------------------------------------------------- v5 (0.5.0): Goals, Ideas, Steering, Activity
// Served by Ruby's separate entry ruby_controls_goals.py through /v5/state; writes are preview -> nonce -> commit
// per kind (goals / steering). With a Ruby that has no v5 entry the page is exactly the v1-v4 page (no tabs).
function sectionIcon(id) {
  const paths = {
    home: 'M3 11l9-7 9 7v9a1 1 0 0 1-1 1h-5v-6H9v6H4a1 1 0 0 1-1-1z',
    schedule: 'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M12 7v5l3 2',
    helps: 'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M17 12a5 5 0 1 1-10 0 5 5 0 1 1 10 0M12 12h.1',
    style: 'M4 5h16v11H9l-5 4z',
    spaces: 'M4 4h7v7H4zM13 4h7v7h-7zM4 13h7v7H4zM16.5 13v7M13 16.5h7',
    setup: 'M4 7h9m6 0h1M4 17h3m6 0h7M18.5 7a2.5 2.5 0 1 1-5 0 2.5 2.5 0 1 1 5 0M12.5 17a2.5 2.5 0 1 1-5 0 2.5 2.5 0 1 1 5 0',
    goals: 'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M17 12a5 5 0 1 1-10 0 5 5 0 1 1 10 0M12 12h.1',
    ideas: 'M9 17c0-4-4-4-4-9a7 7 0 0 1 14 0c0 5-4 5-4 9zM9 20h6m-4 2h2',
    health: 'M12 21 4 13C-3 5 7-1 12 6c5-7 15-1 8 7Z',
    finance: 'M3 19h18M5 15l6-6 3 3 6-7m-6 0h6v6',
    completed: 'M4 12l5 5L20 6'
  }
  return e('svg', { className:'rc-icon', width:18, height:18, viewBox:'0 0 24 24', fill:'none', stroke:'currentColor', strokeWidth:2, strokeLinecap:'round', strokeLinejoin:'round', 'aria-hidden':true }, e('path',{d:Object.hasOwn(paths,id) ? paths[id] : paths.goals}))
}
// The five places, in tab order, and the sub-sections of Goals & routines. A place is offered only when something
// it shows is live: Home always; Schedule when Ruby describes v4; Goals & routines with v5 or the Missions route;
// Style with v4 or v5; Setup with v5 or the provider-choices route. Old tabs: Today -> home + schedule (+ style and
// setup for what was under Advanced), Goals -> helps/goals, Ideas -> helps/routines, Missions -> helps/prep,
// Steering -> style, Activity and Choices -> setup.
export const PLACES = [['home', 'Home'], ['schedule', 'Schedule'], ['helps', 'Goals & routines'], ['style', 'Style'], ['setup', 'Setup']]
export const HELP_SUBS = [['goals', 'Goals'], ['routines', 'Routines'], ['prep', 'Prep work']]
// Spaces is the optional sixth place, between Goals & routines and Style, offered only when Ruby reports active Spaces or an eligible first use.
export const SPACES_PLACE = ['spaces', 'Spaces']
export function placesFor({ v4 = false, v5 = false, missions = false, providers = false, spaces = false } = {}) {
  const on = { home: true, schedule: v4, helps: v5 || missions, spaces, style: v4 || v5, setup: v5 || providers }
  return PLACES.toSpliced(3, 0, SPACES_PLACE).map(([id]) => id).filter((id) => on[id])
}
export const helpSubsFor = ({ v5 = false, missions = false } = {}) => HELP_SUBS.map(([id]) => id).filter((id) => (id === 'prep' ? missions : v5))
// One sentence per code that Goals, the notes, Routines and Prep work all get from Ruby. They fit a press that had
// a confirm and one that had none (rule C), so none of them says "review".
const B_NEEDS_V5 = 'This needs a newer Ruby, one that has Goals.'
const B_RETRY_TEXT = {
  stale_revision: 'This changed somewhere else since Ruby checked it. Nothing was changed; try again.',
  digest_mismatch: 'What was sent is not what Ruby checked. Nothing was changed; try again.',
  intent_expired: 'Ruby\u2019s check was too old to use. Nothing was changed; try again.',
  intent_invalid: 'Ruby\u2019s check is no longer valid. Nothing was changed; try again.'
}
const V5_CODE_TEXT = {
  goals_off: 'Goals are off in Ruby. Nothing was changed.',
  ...B_RETRY_TEXT,
  steering_secret: 'The text looks like it contains a secret (password, key or token). Remove it.',
  work_content: 'The text echoes a protected work record. Keep work details out of it.',
  work_text: 'The text echoes a protected work record. Keep work details out of it.',
  not_found: 'Not found (it may have been deleted elsewhere).', needs_v5: B_NEEDS_V5,
  goal_closed: 'This goal is closed.', title_too_long: 'Title is too long.', text_too_long: 'Text is too long.',
  unsupported_topology: TOPOLOGY_TEXT, contract_mismatch: CONTRACT_TEXT
}
const MOMENTUM_LABEL = { on_track: 'On track', at_risk: 'At risk', behind: 'Behind', unknown: 'No status yet' }
const MOMENTUM_TONE = { on_track: 'ok', at_risk: 'warn', behind: 'bad' }
export const v5ErrText = (x) => `${x.code}${V5_CODE_TEXT[x.code] ? ' \u2014 ' + V5_CODE_TEXT[x.code] : ''}${x.field ? ' (' + x.field + ')' : ''}`
const unknown = (code) => `Unknown (${code || 'not_reported'})`
const day = (iso) => (typeof iso === 'string' && iso.length >= 10 ? iso.slice(0, 10) : '\u2014')
const when = (iso) => (typeof iso === 'string' ? fmtTime(iso) : '\u2014')

// ---- lane b1 display helpers (Goals, "What Ruby should bring up", "Is everything working?"). Display only: nothing
// here changes a value sent to Ruby. unknown / day / when / jobStateText above and below keep their 8df875e output
// because the Routines and Connections code calls them too.
const B_MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']
// '2027-05-01' -> 'May 1' in the current year, else 'May 1, 2027'. A plain date is read as written (no zone shift);
// a moment in time ('2026-12-17T00:30:00+00:00') is shown as the day it was on this computer's clock, so something done
// in the evening is not dated tomorrow.
export function bDate(iso, nowMs = Date.now()) {
  const m = typeof iso === 'string' ? /^(\d{4})-(\d{2})-(\d{2})(T\d{2}:\d{2})?/.exec(iso) : null
  if (!m || Number(m[2]) < 1 || Number(m[2]) > 12) return '\u2014'
  let [y, mo, d] = [Number(m[1]), Number(m[2]), Number(m[3])]
  if (m[4]) {
    const t = new Date(iso)
    if (!Number.isNaN(t.getTime())) [y, mo, d] = [t.getFullYear(), t.getMonth() + 1, t.getDate()]
  }
  return `${B_MONTHS[mo - 1]} ${d}${y === new Date(nowMs).getFullYear() ? '' : ', ' + y}`
}
// An ISO time on this computer's clock: '2:30 pm' today, otherwise 'Dec 12, 2:30 pm' (the year only when it differs).
export function bStamp(iso, nowMs = Date.now()) {
  const t = typeof iso === 'string' ? new Date(iso) : null
  if (!t || Number.isNaN(t.getTime())) return '\u2014'
  const n = new Date(nowMs)
  const clock = t12(hhmm(t.getHours() * 60 + t.getMinutes()))
  if (t.toDateString() === n.toDateString()) return clock
  return `${B_MONTHS[t.getMonth()]} ${t.getDate()}${t.getFullYear() === n.getFullYear() ? '' : ', ' + t.getFullYear()}, ${clock}`
}
const bWords = (s) => String(s == null ? '' : s).replace(/_/g, ' ')
const bCap = (s) => { const t = bWords(s); return t ? t[0].toUpperCase() + t.slice(1) : t }
const bCount = (n, one) => `${n} ${one}${n === 1 ? '' : 's'}`

export function goalLine(g, nowMs = Date.now()) {
  const bits = [bCap(g.category)]
  if (g.target_date) bits.push(`by ${bDate(g.target_date, nowMs)}`)
  if (g.milestones_total) bits.push(`${g.milestones_done} of ${bCount(g.milestones_total, 'step')} done`)
  if (g.entries) bits.push(`${bCount(g.entries, 'update')}, last ${bDate(g.last_entry_at, nowMs)}`)
  if (g.status !== 'active' && g.status !== 'completed') bits.push(bWords(g.status))
  if (g.notes_changed_outside) bits.push('notes edited outside Ruby')
  return bits.join(' \u00b7 ')
}

export function jobStateText(j) {
  if (j.state === 'paused') return 'paused'
  if (j.state === 'failed') return `failed (${j.last_status || 'error'})${j.failure_streak ? ` \u00b7 ${j.failure_streak} in a row` : ''}`
  if (j.state === 'ok') return 'ok'
  if (j.state === 'not_run') return 'not run yet'
  return unknown(j.state)
}

// The inbox line in plain words. Ruby's codes are not in the sentence: they are listed under Technical details.
export function inboxText(ib, nowMs = Date.now()) {
  if (!ib) return 'Ruby did not report on your inbox.'
  if (ib.state === 'ok') return `Last read ${bStamp(ib.last_check_at, nowMs)}${ib.items == null ? '' : `, ${bCount(ib.items, 'item')} found`}.`
  if (ib.state === 'dark') return ib.last_ok_at ? `Not read since ${bStamp(ib.last_ok_at, nowMs)}.` : 'Not read in any recent check.'
  if (ib.state === 'failed') return `The last read failed (${bStamp(ib.last_check_at, nowMs)}).`
  if (ib.state === 'not_configured') return 'Mail is not among the things Ruby checks.'
  return 'Ruby did not report on your inbox.'
}

// SPEC saving rule C: THE one list of operations sent to Ruby in one press, by write kind. Change it here and nowhere
// else. Every operation NOT listed keeps an explicit confirm showing Ruby's own preview words next to the control that
// asked (rule D): goals `complete` and `delete`; routines (kind `ideas`) `create`, `edit` and `remove`; and the whole
// `steering` kind (the "Save these notes" page save). An operation taken off the list gets that confirm back.
// One press never skips Ruby's preview, and a refused preview is never committed. The commit rule, per kind:
//   goals - the commit is sent at once only when the preview is a plain ok (previewPlainOk: ok, the asked kind, a
//           nonce, a digest, Ruby's sentences, the base revision, and no key this page does not know) and the user is
//           still on the place that asked. A refused or unusable preview is shown and nothing is committed; a usable
//           preview that is not plain opens a confirm with Ruby's words and waits for a press.
//   ideas - (routines) the commit is sent at once only when the preview is usable (previewUsable: ok, a nonce, a
//           digest, Ruby's sentences and a time limit), the time limit counted from before the request has not run
//           out, Ruby is still reachable, its routines are still at the revision the preview was made on, the nonce
//           was never used before, and the Routines page is still on screen. Anything else is shown next to the
//           switch and nothing is committed; the next press asks Ruby again.
export const ONE_PRESS = Object.freeze({
  goals: Object.freeze(['create', 'milestone_add', 'milestone_done', 'progress', 'note', 'update']),
  ideas: Object.freeze(['pause', 'resume'])
})
// Is this operation one press? The one place that decides, for both kinds: a goals body names its operation in
// op.op, a routines body in op.action. list is ONE_PRESS unless a caller hands in another (the panels pass theirs on).
export const onePress = (kind, body, list = ONE_PRESS) => {
  const op = body && body.op
  const name = op && (kind === 'ideas' ? op.action : op.op)
  return typeof name === 'string' && !!list && Object.hasOwn(list, kind) && Array.isArray(list[kind]) && list[kind].includes(name)
}
// What the backend's preview answer holds today. A plain ok is exactly that and nothing else: ok true, the asked
// kind, a nonce, a digest, the base it was made on and Ruby's effects as sentences. An answer carrying anything this
// page does not know (a warning, a flag from a newer Ruby) is NOT plain, so it is shown and waits.
const B_PREVIEW_KEYS = ['ok', 'kind', 'intent', 'expires_in_s', 'digest', 'normalized', 'effects', 'base_revision', 'base_sha', 'target_profile']
const bStr = (v) => typeof v === 'string' && v !== ''
// Can this answer be confirmed at all? (A nonce, a digest and sentences to show: never a bare yes.)
const previewUsable5 = (pv) => !!pv && typeof pv === 'object' && pv.ok === true && bStr(pv.intent) && bStr(pv.digest)
  && Array.isArray(pv.effects) && pv.effects.length > 0 && pv.effects.every(bStr)
export function previewPlainOk(pv, kind) {
  return previewUsable5(pv) && pv.kind === kind && Object.keys(pv).every((k) => B_PREVIEW_KEYS.includes(k))
    && (kind === 'goals' ? Number.isInteger(pv.base_revision) && !Object.hasOwn(pv, 'base_sha') : bStr(pv.base_sha) && !Object.hasOwn(pv, 'base_revision'))
}

// "What Ruby should bring up" is ONE text page (Ruby's steering page). The two lists and the "Anything else" box are
// offered only for a page that is empty or that topicsParse reads and topicsText writes back byte for byte; any other
// page is shown, and saved, as the plain text it is. The page layout this editor writes:
//   ## Tell me about\n- topic\n- topic\n\n## Never tell me about\n- topic\n\n## Anything else Ruby should know\n<text>\n
// A list with no topic and an "Anything else" of nothing but white space are left out; an empty editor is the empty
// page ''.
export const TOPICS_HEADS = Object.freeze({ tell: '## Tell me about', never: '## Never tell me about', extra: '## Anything else Ruby should know' })
export function topicsText(m) {
  const parts = []
  for (const k of ['tell', 'never']) if (m[k].length) parts.push(`${TOPICS_HEADS[k]}\n${m[k].map((t) => `- ${t}`).join('\n')}`)
  if (m.extra.trim() !== '') parts.push(`${TOPICS_HEADS.extra}\n${m.extra}`)
  return parts.length ? `${parts.join('\n\n')}\n` : ''
}
// A topic is one line with something in it and no space at either end. null = this text cannot be a topic.
export const topicClean = (v) => { const t = String(v == null ? '' : v).replace(/\s+/g, ' ').trim(); return t === '' ? null : t }
// -> { tell: [...], never: [...], extra } when the page round-trips byte for byte, else null (show the text box).
export function topicsParse(text) {
  if (typeof text !== 'string') return null
  const m = { tell: [], never: [], extra: '' }
  let rest = text
  for (const k of ['tell', 'never']) {
    if (!rest.startsWith(`${TOPICS_HEADS[k]}\n`)) continue
    rest = rest.slice(TOPICS_HEADS[k].length + 1)
    while (rest.startsWith('- ')) {
      const nl = rest.indexOf('\n')
      if (nl < 0) return null
      const t = rest.slice(2, nl)
      if (topicClean(t) !== t) return null
      m[k].push(t)
      rest = rest.slice(nl + 1)
    }
    if (rest.startsWith('\n')) rest = rest.slice(1)
    else if (rest !== '') return null
  }
  if (rest !== '') {
    if (!rest.startsWith(`${TOPICS_HEADS.extra}\n`) || !rest.endsWith('\n')) return null
    m.extra = rest.slice(TOPICS_HEADS.extra.length + 1, -1)
  }
  return topicsText(m) === text ? m : null
}

export const V5_OFF_TEXT = { needs_v5: 'Goals, routines and topics need a newer version of Ruby.', other: 'Goals, routines and topics are not available right now.' }
export const PLACE_HEAD = {
  helps: ['What Ruby helps with', 'Your goals, the things Ruby does on a schedule, and work Ruby can get ready ahead of time.'],
  setup: ['Setup', 'Things you set up once. You should rarely need this page.']
}
// Tabs: Left / Right, Home and End move to another tab and select it; only the selected tab is in
// the Tab order, as a tab list should be.
export function tabKeys(ids, current, select, attr) {
  return (ev) => {
    const at = ids.indexOf(current)
    const to = ev.key === 'ArrowRight' ? (at + 1) % ids.length
      : ev.key === 'ArrowLeft' ? (at - 1 + ids.length) % ids.length
        : ev.key === 'Home' ? 0 : ev.key === 'End' ? ids.length - 1 : -1
    if (at < 0 || to < 0 || ev.altKey || ev.ctrlKey || ev.metaKey) return
    ev.preventDefault()
    select(ids[to])
    const next = ev.currentTarget.querySelector(`[role=tab][${attr}="${ids[to]}"]`)
    if (next) next.focus()
  }
}

// Home's "For you" list, from what the other places already read: prep work ready to read, overnight ideas to
// review (never on an answer that is out of date), then how Ruby is
// running (the same verdict Setup shows). Nothing is listed for a section Ruby did not report.
export function forYouItems({ ready = 0, activity = null, night = 0, goals = 0, go = null }) {
  const nav = (place, s) => (typeof go === 'function' ? () => go(place, s) : null)
  const out = []
  if (ready > 0) out.push({ key: 'prep', tone: 'ok', tag: 'Ready', text: ready === 1 ? 'Something Ruby prepared is ready to read.' : `${ready} things Ruby prepared are ready to read.`, actionLabel: 'Open', onAction: nav('helps', 'prep') })
  if (night > 0) out.push({ key: 'night', tone: null, tag: 'To review', text: `Ruby has ${night} overnight ${night === 1 ? 'idea' : 'ideas'} for you to review.`, actionLabel: 'Review', onAction: nav('helps', 'routines') })
  if (goals > 0) out.push({ key: 'goal-notes', tone: null, tag: 'About your goals', text: goals === 1 ? 'Ruby has one thing about your goals for you to look at.' : `Ruby has ${goals} things about your goals for you to look at.`, actionLabel: 'Look', onAction: nav('helps', 'routines') })
  if (activity && typeof activity === 'object') {
    const v = healthVerdict(activity, healthLines(activity))
    if (v.tone === 'ok') out.push({ key: 'health', tone: 'ok', tag: 'All good', text: 'Everything Ruby reports is working.', actionLabel: 'Details', onAction: nav('setup') })
    else if (v.tone === 'bad') out.push({ key: 'health', tone: 'bad', tag: 'Needs a look', text: 'Something is not working as it should.', actionLabel: 'See what', onAction: nav('setup') })
    else out.push({ key: 'health', tone: null, tag: 'Not sure', text: 'Ruby has not reported on everything yet.', actionLabel: 'Details', onAction: nav('setup') })
  }
  return out
}

const CONVERSATION_SKIP_TEXT = {
  automated: 'Automated', app_off: 'App switched off', group_identity_unavailable: 'Group (an earlier Ruby skipped every group)',
  chat_type_unknown: 'Chat type is not saved or not understood', ruby_ask: 'Ruby’s own assistant request',
  group_not_confirmed: 'Group messages written by someone else, or saved without who wrote them',
  group_no_direct_chat: 'Group in an app with no direct chat to match you with: message the assistant directly in that app once',
  group_several_people: 'Group in an app where several people chat with the assistant directly, so Ruby cannot tell which one is you',
  group_records_unknown: 'Group in a Hermes store that does not save who wrote each message in a form Ruby knows'
}

export function ConversationsPanel({ ctx }) {
  const profile = useValue(host.state.profile)
  const [st, setSt] = useState(null)
  const [draft, setDraft] = useState(null)
  const [error, setError] = useState(null)
  const [hidden, setHidden] = useState(false)
  const [review, setReview] = useState(false)
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('')
  const [appName, setAppName] = useState('')
  const generation = useRef(0)
  const load = useCallback(async () => {
    if (host.state.profile.get() !== TARGET) return
    const n = ++generation.current
    try {
      const r = await ctx.rest('/conversations/state')
      if (n !== generation.current || host.state.profile.get() !== TARGET) return
      if (!r || !r.ok || !r.conversations) throw new Error(`409: ${JSON.stringify(r || {})}`)
      setSt(r.conversations); setDraft(r.conversations.choice || null); setError(null); setHidden(false)
    } catch (err) {
      if (n !== generation.current || host.state.profile.get() !== TARGET) return
      const x = parseRestError(err)
      setHidden(x.status === 404 || x.code === 'needs_conversations')
      setError(x.code || 'unreachable'); setSt(null); setDraft(null)
    }
  }, [ctx])
  useEffect(() => {
    setSt(null); setDraft(null); setReview(false); setMessage(''); setHidden(false)
    if (profile === TARGET) load()
    return () => { generation.current++ }
  }, [profile, load])
  if (profile !== TARGET || hidden) return null
  const wrap = (...kids) => e('section', { className: 'rc', role: 'region', 'aria-label': 'Ruby Conversations' },
    e('section', { className: 'rc-card' }, e('h2', null, 'Conversations'), ...kids))
  if (error) return wrap(e('p', { role: 'alert' }, 'Conversation settings could not be read. Their state is unknown; nothing can be changed here.'),
    e('button', { onClick: load }, 'Retry conversations'))
  if (!st) return wrap(e('p', null, 'Reading conversation settings…'))
  if (!st.configured) return wrap(e('p', null, 'Conversation scanning is not configured. Set up scan.json locally first; this page does not start a scan.'))
  const locked = busy || review
  const change = (kind, name, on) => {
    if (locked) return
    setDraft(d => ({ ...d, [kind]: { ...d[kind], [name]: on } })); setMessage('')
  }
  const changed = JSON.stringify(draft) !== JSON.stringify(st.choice)
  const save = async () => {
    if (busy || !review || host.state.profile.get() !== TARGET) return
    setBusy(true)
    const n = generation.current
    let text = 'Saved. Applies to the next scan.'
    try {
      const r = await ctx.rest('/conversations/save', { method: 'POST', body: { target_profile: TARGET, revision: st.revision, choice: draft } })
      if (!r || !r.ok || !r.saved) text = 'Ruby could not confirm that the choices were saved. Read the current settings before trying again.'
    } catch { text = 'Ruby could not confirm that the choices were saved. Read the current settings before trying again.' }
    if (n !== generation.current || host.state.profile.get() !== TARGET) return
    setReview(false); await load(); setBusy(false); setMessage(text)
  }
  const switchRow = (label, name, on, disabled, run) => e('label', { key: name, style: { display: 'block', margin: '8px 0' } },
    e('input', { type: 'checkbox', checked: !!on, disabled: locked || disabled, 'aria-label': label, onChange: ev => run(ev.target.checked) }), ' ', name)
  const apps = [...new Set([...st.apps.map(a => a.name), ...Object.keys(draft.apps)])].sort()
  return wrap(
    e('p', null, st.enabled ? 'Choose the assistant conversations Ruby reads. This never reads chats without a Hermes assistant.' : 'Scheduled conversation scanning is off in scan.json. These choices do not turn it on.'),
    switchRow('Read direct chats from every app', 'Read direct chats from every app', draft.mode === 'direct', false,
      on => { if (!locked) { setDraft(d => ({ ...d, mode: on ? 'direct' : 'legacy' })); setMessage('') } }),
    e('p', { className: 'rc-muted' }, draft.mode === 'direct' ? 'New apps are included automatically when Hermes saves the chat as direct. In groups Ruby reads only the messages Hermes saved as sent by you (the person in your direct chat with the assistant in the same app) and the assistant’s replies to them. Older group messages saved without who wrote them are skipped.' : 'Your previous app and group settings are kept. Select the new choice above to include direct chats from every app and, in groups, only the messages Hermes saved as sent by you.'),
    e('h3', null, 'Profiles'),
    ...st.profiles.map(p => switchRow(`Read profile ${p.name}`, `${p.name} · ${p.lane.toUpperCase()}`, draft.profiles[p.name] ?? p.enabled, !p.available,
      on => change('profiles', p.name, on))),
    e('p', { className: 'rc-muted' }, 'WORK profiles stay protected. Profiles disabled in the older settings must be enabled there first. Extra profiles are declared in scan.json.'),
    e('h3', null, 'Apps'),
    ...apps.map(name => switchRow(`Read app ${name}`, name, draft.apps[name] ?? (draft.mode === 'direct' || st.apps.find(a => a.name === name)?.enabled),
      draft.mode !== 'direct' && !st.apps.find(a => a.name === name)?.enabled, on => change('apps', name, on))),
    e('label', null, 'Another app’s saved name ', e('input', { value: appName, disabled: locked, 'aria-label': 'Another app name',
      onChange: ev => { if (!locked) setAppName(ev.target.value) } })),
    e('button', { disabled: locked || !/^[a-z][a-z0-9_-]{0,63}$/.test(appName), onClick: () => { if (!locked) { change('apps', appName, false); setAppName('') } } }, 'Switch off this app'),
    e('h3', null, 'Skipped in the last scan'),
    e('p', { className: 'rc-muted' }, 'Counts cover only that scan’s bounded window, not all history. One conversation can be counted again in a later scan. No messages or other people’s names are shown.'),
    !st.counts_available ? e('p', null, 'No count report yet. The next scan after choosing the new mode reports its reasons.')
      : e('ul', null, ...Object.entries(st.skipped).flatMap(([p, counts]) => Object.entries(counts).map(([reason, count]) =>
        e('li', { key: `${p}:${reason}` }, `${p}: ${count} — ${CONVERSATION_SKIP_TEXT[reason] || 'Skipped'}`)))),
    review ? e('div', { role: 'group', 'aria-label': 'Review conversation choices' },
      e('p', null, `Use ${draft.mode === 'direct' ? 'direct chats from every app' : 'the previous reading mode'} with the choices shown above? Changes apply to the next scan. In direct mode, group messages are read only when Hermes saved them as sent by you. Existing age and volume limits still apply; switching scope may reread recent chats, never months of history.`),
      e('button', { disabled: busy, onClick: save }, 'Yes, save conversation choices'),
      e('button', { disabled: busy, onClick: () => setReview(false) }, 'Cancel conversation changes'))
      : e('button', { disabled: !changed || busy, onClick: () => setReview(true) }, 'Review conversation changes'),
    message ? e('p', { role: 'status' }, message) : null)
}

export function ControlsRoot({ ctx }) {
  const profile = useValue(host.state.profile)
  const [tab, setTab] = useState('home')       // the place asked for; the place shown falls back to Home
  const [sub, setSub] = useState('goals')      // the Goals & routines sub-section asked for
  const [caps, setCaps] = useState(null)       // { v4 } from the settings read; null until it has answered
  const page = useRef(null)                    // ControlsPage's { load }: the settings read, polled from here
  const memory = useRef(null)                  // ConversationMemory's { poll } while it is on screen
  const quotes = useRef(null)                  // AssignmentsPanel's { poll } while it is on screen
  const onCaps = useCallback((v) => setCaps((c) => { const v4 = v === null ? !!(c && c.v4) : v; return c && c.v4 === v4 ? c : { v4 } }), [])
  const [v5, setV5] = useState(null)
  const [ms, setMs] = useState(null)   // Missions: null = this backend has no missions route (older Controls)
  const seq = useRef(0)
  const mseq = useRef(0)
  const mflight = useRef(0)   // Missions reads still running: a poll never stacks another adapter run on a slow host
  const load5 = useCallback(async () => {
    if (host.state.profile.get() !== TARGET) return
    const n = ++seq.current
    const p = host.state.profile.get()
    try {
      const r = await ctx.rest('/v5/state')
      if (n !== seq.current || host.state.profile.get() !== p) return
      // A poll that fails (or answers without a usable v5) while the tabs are live keeps the last good state on
      // screen, marked stale: unsaved Goals/Steering text survives and writes stay blocked until Ruby answers again.
      setV5((cur) => (r && r.v5 && r.v5.ok ? { desc: r.v5.describe, st: r.v5.status }
        : cur && !cur.off ? { ...cur, stale: (r && r.v5 && r.v5.code) || 'needs_v5' } : { off: (r && r.v5 && r.v5.code) || 'needs_v5' }))
    } catch (err) {
      const code = parseRestError(err).code || 'needs_v5'
      if (n === seq.current) setV5((cur) => (cur && !cur.off ? { ...cur, stale: code } : { off: code }))
    }
  }, [ctx])
  // Missions: a separate section with its own route. A failed poll keeps the last good view, marked stale (writes
  // blocked); a backend without the route (404) shows no Prep work section at all.
  const loadMs = useCallback(async (poll = false) => {
    if (host.state.profile.get() !== TARGET || (poll === true && mflight.current > 0)) return
    const n = ++mseq.current
    const p = host.state.profile.get()
    mflight.current += 1
    try {
      const r = await ctx.rest('/missions/state')
      if (n !== mseq.current || host.state.profile.get() !== p) return
      const m = r && r.scope && r.scope.state === 'ruby' && r.missions && typeof r.missions === 'object' ? r.missions : null
      setMs((cur) => (m ? { m } : cur ? { ...cur, stale: (r && r.scope && r.scope.state) || 'unreachable' } : null))
    } catch (err) {
      if (n !== mseq.current) return
      const x = parseRestError(err)
      setMs((cur) => (cur ? { ...cur, stale: x.code || 'unreachable' } : null))
    } finally { mflight.current -= 1 }
  }, [ctx])
  // Provider choices: a separate section with its own route, like Missions. A backend without the route (404) shows
  // no provider choices under Setup at all; a failed poll keeps the last good view, marked stale (changes blocked).
  const [pvs, setPvs] = useState(null)
  const pseq = useRef(0)
  const pflight = useRef(0)
  const loadPv = useCallback(async (poll = false) => {
    if (host.state.profile.get() !== TARGET || (poll === true && pflight.current > 0)) return
    const n = ++pseq.current
    const pr = host.state.profile.get()
    pflight.current += 1
    try {
      const r = await ctx.rest('/providers/state')
      if (n !== pseq.current || host.state.profile.get() !== pr) return
      const got = r && r.scope && r.scope.state === 'ruby' && r.providers && typeof r.providers === 'object' ? r.providers : null
      setPvs((cur) => (got ? { p: got } : cur ? { ...cur, stale: (r && r.scope && r.scope.state) || 'unreachable' } : null))
    } catch (err) {
      if (n !== pseq.current) return
      const x = parseRestError(err)
      setPvs((cur) => (cur ? { ...cur, stale: x.code || 'unreachable' } : null))
    } finally { pflight.current -= 1 }
  }, [ctx])
  // An eligible first use is not an active list. Only the desktop status response can offer it, on this connection.
  const [spaceMode, setSpaceMode] = useState(null)
  const [suggestSpaces, setSuggestSpaces] = useState(true)   // this visit only; never store a preference or draft
  const firstSpace = spaceMode?.first && spaceMode.epoch === outputEpoch()
  const spaces = useRef(null)   // SpacesPanel's { poll, confirming } while it is on screen
  const sseq = useRef(0)
  const loadSpaces = useCallback(async () => {
    if (host.state.profile.get() !== TARGET) return
    const n = ++sseq.current
    const epoch = outputEpoch()
    const current = () => n === sseq.current && host.state.profile.get() === TARGET && epoch === outputEpoch()
    try {
      const r = await ctx.rest('/spaces/status')
      if (!current()) return
      // A poll can see the new Space before its receipt arrives. Let the receipt open the right tracker.
      const active = spacesOn(r)
      if (active && spaces.current?.confirming.current) return
      setSpaceMode((m) => {
        if (active) return m && !m.first && !m.created ? m : { first: false }
        if (spacesFirst(r)) return m?.first && m.epoch === epoch ? m : { first: true, epoch }
        return null
      })
    } catch (err) {
      const { status } = parseRestError(err)
      if (current()) setSpaceMode((m) => (m?.first || (status > 0 && status < 500) ? null : m))
    }
  }, [ctx])
  // Issue #3: { fresh, running } from the settings read: may the first-run step ask for the time zone, and the zone
  // Ruby runs on now. null while unknown. Kept only when it changes, so a poll does not redraw the shell.
  const [zinfo, setZinfo] = useState(null)
  const onZone = useCallback((z) => setZinfo((c) => (JSON.stringify(c) === JSON.stringify(z) ? c : z)), [])
  // After the step saves, the goals and notes (v5) and the settings (the zone) are read again.
  const reloadStart = useCallback(async () => { await load5(); if (page.current) await page.current.load(false) }, [load5])
  const start = useStart({ ctx, v5, profile, zinfo, reload: reloadStart })   // the first-run step: offered on Home, kept under Setup
  useEffect(() => {
    seq.current += 1
    mseq.current += 1
    pseq.current += 1
    sseq.current += 1
    setSpaceMode(null)
    setTab('home')
    setSub('goals')
    setCaps(null)
    setV5(null)
    setMs(null)
    setPvs(null)
    if (profile === TARGET) { load5(); loadMs(); loadPv(); loadSpaces() }
    return undefined
  }, [profile, load5, loadMs, loadPv, loadSpaces])
  const live5 = !!(v5 && !v5.off)
  const night = useNight({ ctx, on: live5, profile })
  const loadNight = night.load
  const about = useGoalNotes({ ctx, on: live5, profile })
  const loadAbout = about.load
  const liveMs = !!ms
  const livePv = !!pvs
  const v4 = !!(caps && caps.v4)
  // Until v5 and the settings read have both answered (ok or not) the tab bar is not drawn, so it never grows under
  // the pointer. A bar that would hold Home alone is not drawn either: an older Ruby keeps its page as it was.
  const list = profile === TARGET && v5 !== null && caps !== null ? placesFor({ v4, v5: live5, missions: liveMs, providers: livePv, spaces: !!spaceMode && (!spaceMode.first || firstSpace) }) : ['home']
  const hosted = list.length > 1
  const shown = list.includes(tab) ? tab : 'home'
  const subs = helpSubsFor({ v5: live5, missions: liveMs })
  const shownSub = shown !== 'helps' ? null : subs.includes(sub) ? sub : subs[0]
  const onPrep = shownSub === 'prep'
  const onSpaces = shown === 'spaces'
  useEffect(() => {
    if (onSpaces) setSuggestSpaces(false)
    else setSpaceMode((m) => (m?.created ? { first: false } : m))
  }, [onSpaces])
  const createdSpace = (id) => {
    sseq.current += 1   // a status read from before the save cannot put us back into first use
    const epoch = outputEpoch()
    setSpaceMode((m) => (m?.first && m.epoch === epoch ? { first: false, created: id, epoch } : m))
  }
  // What the visible place needs from Ruby: the settings read (/state) everywhere it draws settings; v5 for Goals,
  // Routines, Steering and Activity; Missions for Prep work; provider choices for Setup.
  // The settings read runs on every place once Ruby describes v4: the Save bar is on all of them, and a read that
  // failed must be able to recover wherever the user is. Home reads v5 too, because its "For you" list says how
  // Ruby is running right now.
  const needsState = shown === 'home' || v4
  const needs5 = live5 && (shown === 'home' || shown === 'style' || shown === 'setup' || (shown === 'helps' && !onPrep))
  const needsPv = livePv && shown === 'setup'
  // A first Goals read that FAILED (Ruby answered with an error, not "this Ruby has no Goals") is asked again at each
  // poll until it answers, so Goals & routines, the notes and the health card are not missing for the whole visit.
  const retry5 = !!(v5 && v5.off && v5.off !== 'needs_v5')
  // Opening Prep work always re-reads Ruby: a Stop or Pause pressed on Home must show there at once, not at the
  // next poll (the backend refuses enabling either way; this keeps the page from looking more permissive).
  const needsNight = live5 && (shown === 'home' || (shown === 'helps' && shownSub === 'routines'))
  useEffect(() => { if (onPrep) loadMs() }, [onPrep, loadMs])
  useEffect(() => { if (needsPv) loadPv() }, [needsPv, loadPv])
  // Coming back to a place that draws settings from one that does not (where /state was not polled) re-reads it.
  const statePolled = useRef(true)
  useEffect(() => {
    if (needsState && !statePolled.current && page.current) page.current.load(false)
    statePolled.current = needsState
  }, [needsState])
  // One interval for the whole shell (ControlsPage registers none while hosted): it polls what the place needs.
  useEffect(() => {
    if (!hosted) return undefined
    const stop = ctx.setInterval(() => Promise.all([
      needsState && page.current ? page.current.load(false) : null,
      needs5 || retry5 ? load5() : null,
      onPrep ? loadMs(true) : null,
      quotes.current ? quotes.current.poll() : null,
      memory.current ? memory.current.poll() : null,
      onSpaces ? loadSpaces() : null,
      onSpaces && spaces.current ? spaces.current.poll() : null,
      needsNight ? loadNight(true) : null,
      needsNight ? loadAbout(true) : null,
      needsPv ? loadPv(true) : null]), POLL_MS)
    return () => { if (typeof stop === 'function') stop() }
  }, [hosted, needsState, needs5, retry5, onPrep, onSpaces, needsPv, needsNight, ctx, load5, loadMs, loadPv, loadSpaces, loadNight, loadAbout])

  const alerts = live5 ? (v5.st.activity && v5.st.activity.alerts) || 0 : 0
  const nightN = night.p && live5 && !v5.stale && !night.stale ? night.p.ideas.length : 0
  const readyMs = liveMs && ms.m && ms.m.ok === true ? missionReadyCount(ms.m) : 0
  // Home's links and its "For you" list: only what Ruby reported (never "all good" about something unread).
  const go = useCallback((place, s = null) => { setTab(place); if (s) setSub(s) }, [])
  const aboutN = live5 && !v5.stale && !about.stale ? goalNotesCount(about.v) : 0
  const forYou = React.useMemo(() => forYouItems({ ready: readyMs, activity: live5 ? v5.st.activity : null, night: nightN, goals: aboutN, go }), [readyMs, live5, v5, nightN, aboutN, go])
  const problems = alerts ? e('span', { className: 'rc-badge', 'aria-label': `${alerts} problem${alerts === 1 ? '' : 's'}` }, String(alerts)) : null
  const ready = () => (readyMs ? e('span', { className: 'rc-badge', 'data-tone': 'ok', 'aria-label': `${readyMs} ready to read` }, String(readyMs)) : null)
  const label = (pairs, id) => pairs.find(([x]) => x === id)[1]
  const bar = hosted ? e('div', { className: 'rc-tabs', role: 'tablist', 'aria-label': 'Ruby Controls sections', onKeyDown: tabKeys(list, shown, setTab, 'data-section') },
    ...list.map((id) => e('button', { key: id, type: 'button', role: 'tab', 'data-section': id, 'aria-selected': String(shown === id), tabIndex: shown === id ? 0 : -1, onClick: () => setTab(id) },
      sectionIcon(id), e('span', { className: 'rc-tab-label' }, label([...PLACES, SPACES_PLACE], id)), id === 'setup' ? problems : id === 'helps' ? ready() : null))) : null
  // One live sub-section needs no sub-bar.
  const subBar = hosted && shown === 'helps' && subs.length > 1 ? e('div', { className: 'rc-subtabs' },
    e('div', { className: 'rc-seg', role: 'tablist', 'aria-label': 'Goals & routines sections', onKeyDown: tabKeys(subs, shownSub, setSub, 'data-sub') },
      ...subs.map((id) => e('button', { key: id, type: 'button', role: 'tab', 'data-sub': id, 'aria-selected': String(shownSub === id), tabIndex: shownSub === id ? 0 : -1, onClick: () => setSub(id) },
        e('span', { className: 'rc-tab-label' }, label(HELP_SUBS, id)), id === 'prep' ? ready() : null)))) : null
  const offText = profile === TARGET && v5 && v5.off ? (v5.off === 'needs_v5' ? V5_OFF_TEXT.needs_v5 : V5_OFF_TEXT.other) : null
  const offNote = offText ? e('span', { className: 'rc-v5-off', title: v5.off === 'needs_v5' ? undefined : String(v5.off) }, offText) : null
  const off = !offNote ? null : hosted ? offNote : e('div', { className: 'rc-tabs' }, offNote)
  // Goals & routines and Setup open with a heading, as Schedule and Style do (theirs are drawn with the settings).
  const headText = hosted ? PLACE_HEAD[shown] : null
  const head = headText ? e('div', { className: 'rc-place-head', 'data-rc': 'place-head' }, e('h1', null, headText[0]), e('p', null, headText[1])) : null
  // The place: keyed siblings in one frame, so a panel that stays on screen keeps its state when the order changes.
  // ControlsPage is always among them (it owns the settings draft); V4Board's dock is ordered last by CSS.
  const v5Panel = (t) => (live5 ? e(V5Panel, { key: 'v5', ctx, tab: t, desc: v5.desc, st: v5.st, stale: v5.stale || null, reload: load5 }) : null)
  const settings = e(ControlsPage, { key: 'page', ctx, place: shown, hosted, onCaps, onZone, api: page, forYou: hosted ? forYou : [], go: hosted ? go : null })
  const suggestion = firstSpace && suggestSpaces && shownSub === 'goals' ? e('aside', { key: 'suggest-space', className: 'rc', 'aria-label': 'Spaces suggestion' },
    e('div', { className: 'rc-row' }, e('span', null, 'Want a checklist or a tracker alongside your goals?'),
      e('button', { type: 'button', onClick: () => go('spaces') }, 'Explore Spaces'),
      e('button', { type: 'button', onClick: () => setSuggestSpaces(false) }, 'Not now'))) : null
  const kids = shown === 'helps' ? [suggestion, onPrep ? e(MissionsPanel, { key: 'ms', ctx, m: ms.m, stale: ms.stale || null, reload: loadMs })
    : shownSub === 'routines' && live5 ? e(NightIdeas, { key: 'night', night, stale: !!v5.stale, about }) : null,
    shownSub === 'routines' && live5 && !onPrep ? e(DayPicks, { key: 'picks', ctx }) : null,
    onPrep ? null : v5Panel(shownSub === 'routines' ? 'ideas' : 'goals'),
    shownSub === 'goals' && live5 ? e(AssignmentsPanel, { key: 'assignments', ctx, api: quotes, goals: v5.st.goals && v5.st.goals.ok ? v5.st.goals.goals : null }) : null, settings]
    : onSpaces ? [e(SpacesPanel, { key: firstSpace ? `first-${spaceMode.epoch}` : 'spaces', ctx, api: spaces, onOff: loadSpaces,
      first: firstSpace, onCreated: createdSpace, onDecline: () => go('home'), created: spaceMode.epoch === outputEpoch() ? spaceMode.created : null }), settings]
    : shown === 'style' ? [settings, v5Panel('steering')]
      : shown === 'setup' ? [e(ConversationMemory, { key: 'memory', ctx, api: memory }), e(CollectorsSetupSection, { key: 'collectors-setup', ctx }), live5 && v5.desc?.conversations_contract?.schema === 'ruby-controls/v5-conversations' ? e(ConversationsPanel, { key: 'conversations', ctx }) : null, live5 ? e(StartSetup, { key: 'start', start }) : null, live5 ? e(CalendarSetup, { key: 'calendar', ctx }) : null, v5Panel('activity'), livePv ? e(ProvidersPanel, { key: 'pv', ctx, p: pvs.p, stale: pvs.stale || null, reload: loadPv }) : null, settings]
        : [hosted && live5 ? e(StartHome, { key: 'start', start, go }) : null, settings]
  return e('div', hosted ? { className: 'rc-shell', 'data-view': shown, 'data-sub': shownSub || undefined } : {}, bar, head, subBar, off,
    e('div', { className: 'rc-place', 'data-place': shown }, kids.filter(Boolean)))
}

// What a confirm box asks, per operation that keeps one (rule D), and the words used when a one-press operation's
// preview was not a plain ok and so waits for a press (rule C's fallback). Ruby's own preview sentences are the lines.
const B_ASK = {
  complete: { title: 'Mark this goal as done?', yes: 'Yes, mark it done', no: 'Not yet' },
  delete: { title: 'Delete this goal?', yes: 'Yes, delete', no: 'Keep it', danger: true },
  steering: { title: 'Save these notes?', yes: 'Yes, save these notes', no: 'Not now' },
  check: { title: 'Ruby wants you to check this first', yes: 'Yes, go ahead', no: 'Cancel' }
}
const B_REFUSED = 'Ruby did not accept this. Nothing was changed.'
// A message: plain words first; Ruby's own record line (it names things by their internal id) and Ruby's code (and
// field), when there is one, under a small closed disclosure.
function bNote(m) {
  return e('div', { className: 'rc-msg rc-b-msg', 'data-tone': m.tone, role: m.tone === 'bad' ? 'alert' : 'status', 'data-rc': 'b-note', 'data-code': m.code || undefined },
    e('span', null, m.text),
    m.code || m.more ? e('details', { className: 'rc-b-more' }, e('summary', null, 'Technical details'),
      m.more ? e('p', { className: 'rc-muted', 'data-rc': 'b-note-more' }, `Ruby\u2019s record: ${m.more}`) : null,
      m.code ? e('p', { className: 'rc-muted' }, `Ruby\u2019s code: ${m.code}${m.field ? ` (${m.field})` : ''}`) : null) : null)
}
// What a saved goal operation says on the line. Ruby's own sentence about it goes under the disclosure, word for word.
const B_SAVED = { create: 'your new goal.', milestone_add: 'the new step.', milestone_done: 'the step is marked done.', progress: 'your progress.',
  note: 'your note.', update: 'your changes to this goal.', complete: 'the goal is marked as done.', delete: 'the goal was deleted.' }
const bRefusal = (x, at) => ({ tone: 'bad', at, code: x && x.code ? String(x.code) : null, field: x && x.field ? String(x.field) : null,
  text: `Not saved. ${(x && V5_CODE_TEXT[x.code]) || B_REFUSED}` })

// Goal check at entry (Ruby's "goal help"): what the page may show of Ruby's answer to POST /goals/check, or null.
// A clearer wording (verdict rewrite: a title within Ruby's limit and a date or none) or one or two questions (verdict
// ask). Anything else, including no answer and an older Ruby or backend, is null: the goal then saves as it always has.
const GOAL_DATE = /^\d{4}-\d{2}-\d{2}$/
export function goalCheckShown(r, titleMax = 120) {
  const c = r && r.ok === true && r.check && typeof r.check === 'object' ? r.check : null
  if (!c) return null
  if (c.verdict === 'rewrite' && bStr(c.title) && c.title.trim() && c.title.length <= titleMax && (c.target == null || (typeof c.target === 'string' && GOAL_DATE.test(c.target)))) {
    return { verdict: 'rewrite', title: c.title, target: c.target || null }
  }
  if (c.verdict === 'ask' && Array.isArray(c.questions) && c.questions.length >= 1 && c.questions.length <= 2 && c.questions.every((q) => bStr(q) && q.trim() && q.length <= 140)) {
    return { verdict: 'ask', questions: [...c.questions] }
  }
  return null
}

// What became of a goal whose page was left while Ruby was still reading it (the goal check): saved as typed, or not
// saved, with what was typed. Kept in memory for this plugin context only, so it is still there when Goals is next
// opened, even after the panel itself was taken down. Never written anywhere.
const GOAL_LEFT = new WeakMap()
const goalTyped = (op) => [bStr(op.title) ? `\u201c${op.title}\u201d` : null, bStr(op.target) ? `finish by ${op.target}` : null, bStr(op.why) ? `why it matters: ${op.why}` : null].filter(Boolean).join(', ')

export function V5Panel({ ctx, tab, desc, st, stale = null, reload, onePressList = ONE_PRESS }) {
  const [confirm, setConfirm] = useState(null)   // { kind, pv, body, rev, at, ask }: drawn by slot(at), next to its control
  const [check, setCheck] = useState(null)       // goal check at entry: { fields, body, at, onSaved, fill, c }, drawn by slot(at)
  const [left, setLeft] = useState(() => GOAL_LEFT.get(ctx) || null)   // { saved, op, code }: see GOAL_LEFT
  const [behind, setBehind] = useState(null)     // the goal op still being read or saved for a page that was left; writes wait for it
  const reading = useRef(null)                   // the goal op Ruby is reading now
  const away = useRef(null)                      // that op, once its page was left while she was reading
  const shown = useRef(null)                     // the goal check on screen now, for the moment the page is left
  shown.current = check
  const behindN = useRef(0)                      // saves on their way for a page that was left
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState(null)           // { tone, text, at, code, field }: at null = the top of the panel
  const [open, setOpen] = useState(null)
  const [detail, setDetail] = useState(null)
  const [setup, setSetup] = useState(null)
  const [saved, setSaved] = useState(0)          // Steering saves so far: the editor drops its draft at each one
  const live = useRef(true)
  const flight = useRef(false)                   // 'preview' | 'commit' while one is on its way: nothing else is sent meanwhile
  const asked = useRef(0)                        // counts previews asked and places left: an answer to an older count is dropped
  const gseq = useRef(0)                         // the newest goal read wins
  // Her question or wording is on screen and he has not chosen: nothing is saved without his choice, so when the page
  // is left what he typed is kept, to be shown again with "Not saved".
  const unchosen = () => (shown.current ? { saved: false, op: shown.current.body({}).op, code: 'not_chosen' } : null)
  useEffect(() => () => { live.current = false; const note = unchosen(); if (note) GOAL_LEFT.set(ctx, note) }, [])
  // Leaving a place (or a sub-section) withdraws its open question and message, and a preview still on its way is
  // dropped when it answers: it opens no confirm, commits nothing and does not lock the place the user is in now.
  // A commit already on its way cannot be taken back; it finishes, and nothing else is sent until it has.
  // A goal check still on its way is different: what was typed is not dropped. It is saved as typed when Ruby has
  // answered (saveBehind), and until then Goals says so and takes no other change.
  useEffect(() => {
    const note = unchosen()
    if (note) { GOAL_LEFT.set(ctx, note); setLeft(note) }
    setConfirm(null); setMsg(null); setCheck(null)
    asked.current += 1
    if (flight.current === 'check' && reading.current) { away.current = reading.current; behindN.current += 1; setBehind(reading.current) }
    if (flight.current === 'preview' || flight.current === 'check') { flight.current = false; setBusy(false) }
  }, [tab])
  const leave = (note) => {
    if (note) GOAL_LEFT.set(ctx, note); else GOAL_LEFT.delete(ctx)
    if (live.current) setLeft(note)
  }
  // An open confirm is bound to what it was made on: a newer Goals revision or Steering page withdraws it, and so does
  // losing contact with Ruby (the text being edited stays; only the confirm goes).
  const goalsRev = st.goals ? st.goals.revision : null
  const steerSha = st.steering ? st.steering.sha : null
  const revOf = (kind) => (kind === 'goals' ? goalsRev : steerSha)
  useEffect(() => {
    if (confirm && revOf(confirm.kind) !== confirm.rev) {
      setMsg({ tone: 'warn', at: confirm.at, text: 'Changed in Ruby since you were asked, so this can no longer be confirmed. Nothing was saved; your text is kept. Try again.' })
      setConfirm(null)
    }
  }, [goalsRev, steerSha])
  useEffect(() => {
    if (stale && confirm) {
      setMsg({ tone: 'warn', at: confirm.at, text: 'The open question was withdrawn because Ruby could not be reached. Nothing was saved; your text is kept.' })
      setConfirm(null)
    }
  }, [stale])

  // keep = refresh the goal that is already open without blanking it (after a save), so focus stays where it was.
  const loadGoal = async (slug, keep = false) => {
    const n = ++gseq.current
    setOpen(slug)
    if (!keep) setDetail(null)
    try {
      const r = await ctx.rest('/goals/show', { method: 'POST', body: { target_profile: TARGET, goal: slug } })
      if (live.current && n === gseq.current) setDetail(r.goal)
    } catch (err) { if (live.current && n === gseq.current) setDetail({ error: parseRestError(err) }) }
  }
  // Opening or closing a goal withdraws a question or message that sat inside the goal that was open.
  const showGoal = (slug) => {
    if (flight.current) return undefined
    if (confirm && confirm.at !== 'top') setConfirm(null)
    if (check && check.at !== 'top') setCheck(null)
    if (msg && msg.at != null && msg.at !== 'top') setMsg(null)
    if (slug !== open) return loadGoal(slug)
    gseq.current += 1
    setOpen(null)
    setDetail(null)
    return undefined
  }
  // The commit: exactly the previewed body with Ruby's nonce, digest and base. Resolves true when Ruby saved it.
  const send = async (c) => {
    const { kind, pv, body, at } = c
    setBusy(true)
    try {
      const base = kind === 'goals' ? { base_revision: pv.base_revision } : { base_sha: pv.base_sha }
      const r = await ctx.rest(`/${kind}/commit`, { method: 'POST', body: { target_profile: TARGET, intent: pv.intent, digest: pv.digest, ...base, ...body } })
      if (!live.current) return true
      const op = kind === 'goals' && body.op ? body.op.op : null
      setConfirm(null)
      if (kind === 'goals') leave(null)
      setMsg(kind === 'goals' ? { tone: 'ok', at: op === 'delete' ? 'top' : at, text: `Saved by Ruby: ${B_SAVED[op] || 'your change.'}`, more: bStr(r.line) ? r.line : null }
        : { tone: 'ok', at, text: `Saved by Ruby: your notes (${r.chars} characters).` })
      if (op === 'delete') { gseq.current += 1; setOpen(null); setDetail(null) }
      if (c.onSaved) c.onSaved(r)
      await reload()
      if (!live.current) return true
      if (kind === 'steering') setSaved((n) => n + 1)
      // A new goal opens when Ruby names it; otherwise the open goal is read again.
      const next = op === 'create' && bStr(r.goal) ? r.goal : op === 'delete' ? null : open
      if (kind === 'goals' && next) await loadGoal(next, next === open)
      return true
    } catch (err) {
      if (live.current) { setConfirm(null); setMsg(bRefusal(parseRestError(err), at)) }
      return false
    } finally { flight.current = false; if (live.current) setBusy(false) }
  }
  // Every write starts here: ask Ruby to preview, then either commit at once (rule C: the operation is in ONE_PRESS and
  // the preview is a plain ok) or open a confirm at the control that asked (rule D, and anything that is not plain).
  // A refused or unusable preview is shown and nothing is committed. at names the slot; ask the confirm's words.
  const run = async (kind, body, at, ask = B_ASK.check, onSaved = null) => {
    if (stale || busy || confirm || flight.current || behindN.current) return false
    flight.current = 'preview'
    const n = ++asked.current
    const rev = revOf(kind)
    setBusy(true)
    setMsg(null)
    let pv = null
    try {
      pv = await ctx.rest(`/${kind}/preview`, { method: 'POST', body: { target_profile: TARGET, ...body } })
    } catch (err) {
      if (!live.current || n !== asked.current) return false
      flight.current = false
      setMsg(bRefusal(parseRestError(err), at)); setBusy(false)
      return false
    }
    // The user left the place this was asked from (or the page is gone): the answer is dropped, whatever it says.
    if (!live.current || n !== asked.current) return false
    if (!previewUsable5(pv)) {
      flight.current = false
      setMsg(bRefusal(pv && typeof pv === 'object' ? pv : null, at))
      setBusy(false)
      return false
    }
    const c = { kind, pv, body, rev, at, ask, onSaved }
    if (onePress(kind, body, onePressList) && previewPlainOk(pv, kind)) { flight.current = 'commit'; return send(c) }
    flight.current = false
    setConfirm(c)
    setBusy(false)
    return false
  }
  const commit = () => {
    if (!confirm || stale || flight.current || behindN.current) return false
    flight.current = 'commit'
    return send(confirm)
  }
  // ---- Goal check at entry. Off unless Ruby's goals view says check: 'on' (her switch, set in a terminal); while it
  // is off, saveGoal is run() and nothing else. On: before a new goal, or a changed name or date, is saved, Ruby reads
  // it once. If she has a clearer wording or a question, a box opens at the control that asked and nothing is saved until
  // one of its buttons is pressed. If she has nothing, cannot be reached or does not answer in time, the goal saves as
  // it always has. If the page was left meanwhile, or is gone, the goal is saved as typed all the same (saveBehind).
  // Nothing that was typed is dropped on any of these paths. s = { fields (what Ruby reads; null = no check), body(over) (the op to save, with her wording put
  // over the typed one), at, onSaved, fill(over) (puts her wording in the form) }.
  const checkOn = !!(st.goals && st.goals.ok && st.goals.check === 'on')
  const saveGoal = async (s) => {
    const plain = () => run('goals', s.body({}), s.at, B_ASK.check, s.onSaved)
    if (!checkOn || !s.fields) return plain()
    if (stale || busy || confirm || check || flight.current || behindN.current) return false
    flight.current = 'check'
    const n = ++asked.current
    const op = s.body({}).op
    reading.current = op
    setBusy(true)
    setMsg({ tone: 'info', at: s.at, text: 'Ruby is reading your goal\u2026' })
    let c = null
    try {
      const typed = Object.fromEntries(Object.entries(s.fields).filter(([, v]) => v !== '' && v != null))
      c = goalCheckShown(await ctx.rest('/goals/check', { method: 'POST', body: { target_profile: TARGET, ...typed } }), desc.goals.title_max)
    } catch (err) { c = null }
    if (reading.current === op) reading.current = null
    // Goals was left while she was reading, or the page is gone: what was typed is saved as typed.
    if (!live.current || n !== asked.current) return saveBehind(op, away.current === op)
    flight.current = false
    if (!c) return plain()
    setMsg(null)
    setBusy(false)
    setCheck({ ...s, c })
    return false
  }
  // The save for a page that was left while Ruby was reading: what was typed, as typed, by the same preview and commit
  // as with the check off. Her answer is not used: there is nobody to show it to. When Ruby will not save it in one
  // press (she refuses, wants a yes, or does not answer), nothing is saved and what was typed is kept for Goals to
  // show again with "Not saved" (GOAL_LEFT). counted: leaving the page already counted this save in behindN.
  const saveBehind = async (op, counted) => {
    const body = { op }
    if (!counted) behindN.current += 1
    let note = null
    try {
      const pv = await ctx.rest('/goals/preview', { method: 'POST', body: { target_profile: TARGET, ...body } })
      if (onePress('goals', body, onePressList) && previewPlainOk(pv, 'goals')) {
        await ctx.rest('/goals/commit', { method: 'POST', body: { target_profile: TARGET, intent: pv.intent, digest: pv.digest, base_revision: pv.base_revision, ...body } })
        note = { saved: true, op }
      } else note = { saved: false, op, code: previewUsable5(pv) ? 'needs_your_yes' : pv && bStr(pv.code) ? pv.code : null }
    } catch (err) { note = { saved: false, op, code: parseRestError(err).code || null } }
    behindN.current -= 1
    leave(note)
    if (live.current) { setBehind(null); if (note.saved) await reload() }
    return note.saved
  }
  // What Goals shows of a save that was finished, or could not be, while the page was left. The typed text is drawn as text.
  const leftBox = () => e('div', { className: 'rc-msg rc-b-msg', 'data-tone': left.saved ? 'ok' : 'bad', role: left.saved ? 'status' : 'alert', 'data-rc': 'goal-left', 'data-saved': String(left.saved), 'data-code': left.code || undefined },
    e('span', null, left.saved ? 'You left this page while Ruby was reading your goal, so Ruby saved it as you typed it.'
      : left.code === 'not_chosen' ? 'Not saved. You left this page before you chose what to do with your goal. What you typed is kept here.'
      : `Not saved. You left this page while Ruby was reading your goal. ${left.code === 'needs_your_yes' ? 'Ruby needs your yes before she saves this change.' : V5_CODE_TEXT[left.code] || B_REFUSED} What you typed is kept here.`),
    goalTyped(left.op) ? e('p', { 'data-rc': 'goal-left-typed' }, 'What you typed: ', goalTyped(left.op)) : null,
    e('div', { className: 'rc-row' }, e('button', { type: 'button', 'data-rc': 'goal-left-close', onClick: () => leave(null) }, 'Close')))
  const behindBox = () => e('div', { className: 'rc-msg rc-b-msg', 'data-tone': 'info', role: 'status', 'data-rc': 'goal-behind' },
    'Ruby is still reading the goal you typed before you left the Goals page. It will be saved as you typed it', goalTyped(behind) ? `: ${goalTyped(behind)}.` : '.', ' Other changes here wait until then.')
  const checkRef = useFocusOnOpen(check ? `check|${check.at}|${check.c.verdict}` : null)
  const checkBox = () => {
    const { c } = check
    const over = c.verdict === 'rewrite' ? { title: c.title, ...(c.target ? { target: c.target } : {}) } : {}
    // Every button closes the box. Saving goes through the same preview and commit as any other goal change.
    const save = (o) => { const s = check; setCheck(null); if (o) s.fill(o); return run('goals', s.body(o || {}), s.at, B_ASK.check, s.onSaved) }
    const edit = (o) => { const s = check; setCheck(null); if (o) s.fill(o) }
    const off = busy || !!stale
    return e('div', { className: 'rc-confirm', role: 'group', 'aria-label': 'Ruby read your goal', 'data-rc': 'goal-check', 'data-verdict': c.verdict, 'data-tone': 'info', tabIndex: -1, ref: checkRef },
      c.verdict === 'rewrite'
        ? e('p', { 'data-rc': 'goal-check-wording' }, e('span', { className: 'rc-confirm-title' }, 'Clearer wording: '), c.title, c.target ? ` (finish by ${c.target})` : '')
        : e('ul', { className: 'rc-list', 'data-rc': 'goal-check-questions' }, ...c.questions.map((q, i) => e('li', { key: String(i) }, q))),
      e('p', { className: 'rc-muted' }, c.verdict === 'rewrite' ? 'Ruby read your goal once. Nothing is saved until you choose.' : 'Ruby read your goal once and has a question. Nothing is saved until you choose.'),
      c.verdict === 'rewrite'
        ? e('div', { className: 'rc-row' },
          e('button', { type: 'button', 'data-kind': 'primary', 'data-rc': 'goal-check-use', disabled: off, onClick: () => save(over) }, 'Use this'),
          e('button', { type: 'button', 'data-rc': 'goal-check-edit', disabled: busy, onClick: () => edit(over) }, 'Edit'),
          e('button', { type: 'button', 'data-rc': 'goal-check-keep', disabled: off, onClick: () => save(null) }, 'Keep mine'))
        : e('div', { className: 'rc-row' },
          e('button', { type: 'button', 'data-kind': 'primary', 'data-rc': 'goal-check-edit', disabled: busy, onClick: () => edit(null) }, 'Edit my goal'),
          e('button', { type: 'button', 'data-rc': 'goal-check-keep', disabled: off, onClick: () => save(null) }, 'Save as it is')))
  }
  const boxRef = useFocusOnOpen(confirm ? `${confirm.at}|${confirm.pv.intent}` : null)
  const confirmBox = () => uiConfirm({ label: confirm.ask.title, title: confirm.ask.title, lines: confirm.pv.effects, tone: confirm.ask.danger ? 'bad' : 'warn',
    confirmLabel: confirm.ask.yes, cancelLabel: confirm.ask.no, onConfirm: commit, onCancel: () => setConfirm(null), busy, blocked: !!stale,
    danger: !!confirm.ask.danger, boxRef, name: confirm.kind === 'goals' ? confirm.body.op.op : confirm.kind })
  // What belongs at a control: its open confirm, else the last message about it. any() is for a place that stands in
  // when the control itself is not on screen (a goal that was closed or could not be read).
  const slot = (at) => (confirm && confirm.at === at ? confirmBox() : check && check.at === at ? checkBox() : msg && msg.at === at ? bNote(msg) : null)
  const any = () => (confirm ? confirmBox() : check ? checkBox() : msg && msg.at != null ? bNote(msg) : null)
  const staleBox = stale ? e('div', { className: 'rc-msg rc-b-msg', 'data-tone': 'warn', role: 'alert', 'data-rc': 'stale', 'data-code': String(stale) },
    'Ruby Controls could not refresh from Ruby. What you see may be out of date; your unsaved text is kept, and saving is paused until Ruby answers again.',
    e('details', { className: 'rc-b-more' }, e('summary', null, 'Technical details'), e('p', { className: 'rc-muted' }, `Ruby\u2019s code: ${stale}`))) : null
  // The regions are named with the words on screen (not the older tab names Ideas, Steering and Activity).
  const wrap = (label, ...kids) => e('div', { className: 'rc', role: 'region', 'aria-label': label },
    staleBox, msg && msg.at == null ? bNote(msg) : null, ...kids)

  const locked = busy || !!confirm || !!check || !!stale || !!behind
  // A new goal that could not be saved behind his back goes back into the form it was typed in.
  const restore = left && !left.saved && left.op.op === 'create' ? left.op : null
  if (tab === 'goals') return wrap('Ruby Goals', behind ? behindBox() : null, left ? leftBox() : null,
    e(GoalsTab, { desc, g: st.goals, open, detail, busy: locked, showGoal, run, saveGoal, slot, any, restore }))
  if (tab === 'ideas') return wrap('Ruby Routines', e(IdeasTab, { ctx, ideas: st.ideas, setup, setSetup, reload, stale, onePressList }))
  // frozen: Ruby is checking or saving, or a confirm is open. The notes editor cannot change under any of them.
  if (tab === 'steering') return wrap('What Ruby should bring up', behind ? behindBox() : null, e(SteeringTab, { desc, s: st.steering, busy: locked, frozen: busy || !!confirm, stale: !!stale, run, slot, saved }))
  return wrap('Is everything working', e(ActivityTab, { a: st.activity }))
}

function useForm(init) {
  const [f, setF] = useState(init)
  const bind = (k, props = {}) => ({ value: f[k] == null ? '' : f[k], onChange: (ev) => { const v = ev.target.value; setF((x) => ({ ...x, [k]: v })) }, ...props })
  return [f, setF, bind]
}
const opBody = (op, fields) => {
  const o = { op }
  for (const [k, v] of Object.entries(fields)) if (v !== '' && v != null) o[k] = v
  return { op: o }
}
// Ruby could not be read: plain words, with the code Ruby gave under a disclosure.
const bUnread = (what, code) => bNote({ tone: 'bad', text: `Ruby did not report on ${what}.`, code: code || 'not_reported' })
// Enter in an add field does what its button does. An Enter that only accepts an input method's candidate (the text
// is still being composed: isComposing, or keyCode 229 where the browser does not set it) is left to the input method.
const bComposing = (ev) => !!(ev.isComposing || (ev.nativeEvent && ev.nativeEvent.isComposing) || ev.keyCode === 229)
const bEnter = (fn) => (ev) => { if (ev.key === 'Enter' && !bComposing(ev)) { ev.preventDefault(); fn() } }
const B_NEW_GOAL = { title: '', category: 'health', why: '', target: '', parent: '' }

function GoalsTab({ desc, g, open, detail, busy, showGoal, run, saveGoal, slot, any, restore = null }) {
  const [c, setC, cb] = useForm(B_NEW_GOAL)
  const [adding, setAdding] = useState(false)
  // restore: a new goal typed here that was not saved while the page was left. It goes back into the form, unless
  // something else is being typed there now (then the note above the form still shows it).
  useEffect(() => {
    if (!restore) return
    setC((x) => (x.title.trim() ? x : { ...B_NEW_GOAL, ...Object.fromEntries(Object.keys(B_NEW_GOAL).filter((k) => bStr(restore[k])).map((k) => [k, restore[k]])) }))
    setAdding(true)
  }, [restore])
  if (!g || !g.ok) return bUnread('your goals', g && g.code)
  const cats = desc.goals.categories
  const ro = !g.writable
  const tops = g.goals.filter((x) => !x.parent && x.status === 'active')
  const titles = Object.fromEntries(g.goals.map((x) => [x.slug, x.title]))
  const canAdd = !busy && !ro && !!c.title.trim()
  // With Ruby's goal check off, saveGoal is run('goals', opBody('create', c), 'top', ...) and nothing else.
  const add = () => { if (canAdd) saveGoal({ fields: { title: c.title, target: c.target, why: c.why }, body: (o) => opBody('create', { ...c, ...o }), at: 'top',
    onSaved: () => { setC(B_NEW_GOAL); setAdding(false) }, fill: (o) => setC((x) => ({ ...x, ...o })) }) }
  const ready = !!(open && detail && !detail.error && g.goals.some((x) => x.slug === open))
  return e('div', { className: 'rc-grid' },
    ro ? e('div', { className: 'rc-msg rc-b-msg rc-span', 'data-tone': 'warn', 'data-rc': 'goals-readonly', 'data-code': g.switch === 'off' ? undefined : String(g.switch) }, g.switch === 'off'
      ? 'Goals are off in Ruby. You can read them here; changes are refused until goals are turned on in Ruby.'
      : 'Ruby could not tell whether goals are on, so changes are refused. You can still read them here.') : null,
    e('section', { className: 'rc-card rc-span', 'aria-label': 'Your goals', 'data-rc': 'goals' },
      e('div', { className: 'rc-b-top' }, e('h2', null, 'Your goals'),
        e('span', { className: 'rc-muted' }, `${g.active} active, ${g.completed} completed`),
        e('button', { type: 'button', 'data-kind': 'primary', 'data-rc': 'goal-new', 'aria-expanded': adding, disabled: ro, onClick: () => setAdding(!adding) }, adding ? 'Close' : '+ New goal')),
      adding ? e('div', { className: 'rc-b-new', role: 'group', 'aria-label': 'New goal' },
        e('label', { htmlFor: 'rc-g-title' }, e('strong', null, 'What do you want to achieve?')),
        e('div', { className: 'rc-b-add' },
          e('input', { id: 'rc-g-title', maxLength: desc.goals.title_max, placeholder: 'For example: read one book a month', onKeyDown: bEnter(add), ...cb('title') }),
          // The kind a goal is filed under is always on screen, with its label, before Add goal is pressed.
          e('label', { htmlFor: 'rc-g-cat', className: 'rc-b-kind' }, 'What is it about?'),
          e('select', { id: 'rc-g-cat', ...cb('category') }, ...cats.map((k) => e('option', { key: k, value: k }, bCap(k)))),
          e('button', { type: 'button', 'data-kind': 'primary', 'data-rc': 'goal-add', disabled: !canAdd, onClick: add }, 'Add goal')),
        e('details', { className: 'rc-b-more' }, e('summary', null, 'Add a date, a reason or a bigger goal it belongs to'),
          e('div', { className: 'rc-form' },
            e('label', { htmlFor: 'rc-g-why' }, 'Why it matters'), e('input', { id: 'rc-g-why', maxLength: desc.goals.why_max, ...cb('why') }),
            e('label', { htmlFor: 'rc-g-target' }, 'Finish by'), e('input', { id: 'rc-g-target', type: 'date', ...cb('target') }),
            e('label', { htmlFor: 'rc-g-parent' }, 'Part of'), e('select', { id: 'rc-g-parent', ...cb('parent') }, e('option', { value: '' }, '(a goal of its own)'), ...tops.map((x) => e('option', { key: x.slug, value: x.slug }, x.title))))),
        e('p', { className: 'rc-muted' }, 'You can add steps afterwards.')) : null,
      slot('top') || (ready ? null : any()),
      g.goals.length ? null : e('p', { className: 'rc-muted' }, 'No goals yet.'),
      ...g.goals.map((x) => {
        const on = open === x.slug
        const done = x.status === 'completed'
        return e('div', { key: x.slug, className: 'rc-b-goal', 'data-goal': x.slug, 'data-open': String(on), 'data-child': x.parent ? 'true' : undefined },
          e('button', { type: 'button', className: 'rc-goal', 'data-category': x.category, 'aria-expanded': on, 'data-open': String(on), onClick: () => showGoal(x.slug) },
            e('span', { className: 'rc-mark' }, sectionIcon(done ? 'completed' : x.category)),
            e('span', { className: 'rc-b-goal-id' }, e('strong', null, `${x.parent ? '\u21b3 ' : ''}${x.title}`), e('span', { className: 'rc-muted' }, goalLine(x))),
            uiPill(done ? 'Done' : MOMENTUM_LABEL[x.momentum] || bCap(x.momentum), { tone: done ? 'ok' : MOMENTUM_TONE[x.momentum] || 'none' })),
          on ? e('div', { className: 'rc-b-goal-body' }, e(GoalDetail, { key: x.slug, desc, d: detail, ro, busy, run, saveGoal, slot, titles })) : null)
      }),
      e('details', { className: 'rc-b-more' }, e('summary', null, 'How goals are kept'), e('p', { className: 'rc-muted' }, desc.mechanism.goals),
        g.check === 'on' ? e('p', { className: 'rc-muted', 'data-rc': 'goal-check-on' }, 'Goal check is on: when you add a goal or change its name or date, Ruby reads it once and may suggest a clearer wording or ask up to two questions. You choose. When the model is busy this can take up to a minute, and then the goal is saved as you typed it; the same if you leave this page while Ruby is reading. It is turned off in a terminal with \u201crubyctl.py goals help check off\u201d.') : null)))
}

function GoalDetail({ desc, d, ro, busy, run, saveGoal, slot, titles }) {
  const [f, setF] = useState({})   // edits not sent yet, by field; a field that was not touched shows Ruby's value
  const [p, setP, pb] = useForm({ text: '', note: '', mtitle: '', mdue: '' })
  if (!d) return e('p', { className: 'rc-muted' }, 'Loading goal\u2026')
  if (d.error) return bNote({ tone: 'bad', text: `This goal could not be read. ${V5_CODE_TEXT[d.error.code] || ''}`.trim(), code: d.error.code || 'error', field: d.error.field })
  const closed = d.status !== 'active'
  const off = busy || ro || closed
  const cur = { title: d.title || '', why: d.why || '', target: d.target_date || '', category: d.category || '' }
  const changed = {}
  for (const k of Object.keys(cur)) if (f[k] !== undefined && f[k] !== cur[k]) changed[k] = f[k]
  const fb = (k) => ({ value: f[k] !== undefined ? f[k] : cur[k], onChange: (ev) => { const v = ev.target.value; setF((x) => ({ ...x, [k]: v })) } })
  const goal = d.slug
  const at = (k) => `${goal}/${k}`   // a slot inside this goal: a confirm or message never shows under another goal
  const clear = (...keys) => () => setP((x) => ({ ...x, ...Object.fromEntries(keys.map((k) => [k, ''])) }))
  const addStep = () => { if (!off && p.mtitle.trim()) run('goals', opBody('milestone_add', { goal, title: p.mtitle, due: p.mdue }), at('steps'), B_ASK.check, clear('mtitle', 'mdue')) }
  const logIt = () => { if (!off && p.text.trim()) run('goals', opBody('progress', { goal, text: p.text }), at('progress'), B_ASK.check, clear('text')) }
  const addNote = () => { if (!off && p.note.trim()) run('goals', opBody('note', { goal, text: p.note }), at('note'), B_ASK.check, clear('note')) }
  const family = [d.parent ? `Part of \u201c${titles[d.parent] || d.parent}\u201d` : null,
    d.subgoals.length ? `Smaller goals: ${d.subgoals.map((s) => titles[s] || s).join(', ')}` : null].filter(Boolean).join(' \u00b7 ')
  return e('div', { 'data-rc': 'goal-detail', role: 'group', 'aria-label': `Goal ${d.title}` },
    closed ? e('p', { className: 'rc-muted', 'data-rc': 'goal-closed' }, `This goal is ${d.status === 'completed' ? 'done' : bWords(d.status)}, so it can no longer be changed.`) : null,
    d.why ? e('p', null, `Why: ${d.why}`) : null,
    family ? e('p', { className: 'rc-muted' }, family) : null,
    e('h3', null, 'Steps'),
    d.milestones.length ? e('ul', { className: 'rc-b-steps' }, ...d.milestones.map((m) => e('li', { key: String(m.id), 'data-step': String(m.id), 'data-done': String(!!m.done_at) },
      e('label', { className: 'rc-b-step' },
        e('input', { type: 'checkbox', checked: !!m.done_at, disabled: off || !!m.done_at,
          onChange: () => { if (!m.done_at && !off) run('goals', opBody('milestone_done', { goal, milestone: String(m.id) }), at(`step:${m.id}`)) } }),
        e('span', null, m.title),
        m.done_at || m.due ? e('span', { className: 'rc-muted' }, m.done_at ? `done ${bDate(m.done_at)}` : `due ${bDate(m.due)}`) : null),
      slot(at(`step:${m.id}`))))) : e('p', { className: 'rc-muted' }, 'No steps yet.'),
    e('div', { className: 'rc-b-add' },
      e('input', { id: 'rc-m-title', 'aria-label': 'Add a step', placeholder: 'Add a step', maxLength: desc.goals.milestone_max, onKeyDown: bEnter(addStep), ...pb('mtitle') }),
      e('label', { htmlFor: 'rc-m-due', className: 'rc-muted' }, 'Due'), e('input', { id: 'rc-m-due', type: 'date', ...pb('mdue') }),
      e('button', { type: 'button', 'data-rc': 'step-add', disabled: off || !p.mtitle.trim(), onClick: addStep }, 'Add')),
    slot(at('steps')),
    e('h3', null, 'Progress'),
    d.entries.length ? e('ul', { className: 'rc-list', 'data-rc': 'goal-log' }, ...d.entries.map((x) => e('li', { key: String(x.id) }, `${bDate(x.at)} (${x.provenance === 'told' ? 'you said' : 'Ruby inferred'}): ${x.text}`))) : e('p', { className: 'rc-muted' }, 'Nothing logged yet.'),
    e('div', { className: 'rc-b-add' },
      e('input', { id: 'rc-p-text', 'aria-label': 'Log progress', placeholder: 'What did you do?', maxLength: desc.goals.text_max, onKeyDown: bEnter(logIt), ...pb('text') }),
      e('button', { type: 'button', 'data-rc': 'progress-add', disabled: off || !p.text.trim(), onClick: logIt }, 'Log it')),
    slot(at('progress')),
    e('h3', null, 'How is it going?'),
    uiSegmented({ label: 'How is it going?', value: d.momentum, name: 'momentum', disabled: off,
      options: desc.goals.momentum.map((k) => [k, MOMENTUM_LABEL[k] || bCap(k)]), onChange: (v) => run('goals', opBody('update', { goal, momentum: v }), at('status')) }),
    slot(at('status')),
    e('details', { className: 'rc-b-more', 'data-rc': 'goal-edit' }, e('summary', null, 'Change the name, date or reason'),
      e('div', { className: 'rc-form' },
        e('label', { htmlFor: 'rc-e-title' }, 'Name'), e('input', { id: 'rc-e-title', maxLength: desc.goals.title_max, ...fb('title') }),
        e('label', { htmlFor: 'rc-e-why' }, 'Why it matters'), e('input', { id: 'rc-e-why', maxLength: desc.goals.why_max, ...fb('why') }),
        e('label', { htmlFor: 'rc-e-target' }, 'Finish by'), e('input', { id: 'rc-e-target', type: 'date', ...fb('target') }),
        e('label', { htmlFor: 'rc-e-cat' }, 'About'), e('select', { id: 'rc-e-cat', ...fb('category') }, ...desc.goals.categories.map((k) => e('option', { key: k, value: k }, bCap(k))))),
      // Ruby's goal check reads the goal only when its name or date changed; her wording replaces only what differs.
      e('button', { type: 'button', 'data-rc': 'goal-save', disabled: off || !Object.keys(changed).length,
        onClick: () => saveGoal({ fields: 'title' in changed || 'target' in changed ? { title: fb('title').value, target: fb('target').value, why: fb('why').value } : null,
          body: (o) => opBody('update', { goal, ...Object.fromEntries(Object.entries({ ...changed, ...o }).filter(([k, v]) => v !== cur[k])) }),
          at: at('edit'), onSaved: () => setF({}), fill: (o) => setF((x) => ({ ...x, ...o })) }) }, 'Save changes to this goal'),
      slot(at('edit'))),
    e('details', { className: 'rc-b-more', 'data-rc': 'goal-notes' }, e('summary', null, 'Notes'),
      d.notes_changed_outside ? e('p', { className: 'rc-muted' }, 'These notes were edited outside Ruby.') : null,
      d.notes_truncated ? e('p', { className: 'rc-muted' }, `Showing the first part of ${d.notes_chars} characters.`) : null,
      d.notes == null ? e('p', { className: 'rc-muted' }, 'There is no notes page for this goal.') : e('pre', { className: 'rc-notes' }, d.notes),
      e('div', { className: 'rc-b-add' },
        e('input', { id: 'rc-n-text', 'aria-label': 'Add a dated note', placeholder: 'Add a dated note', maxLength: desc.goals.text_max, onKeyDown: bEnter(addNote), ...pb('note') }),
        e('button', { type: 'button', 'data-rc': 'note-add', disabled: off || !p.note.trim(), onClick: addNote }, 'Add note')),
      slot(at('note')),
      d.notes_path ? e('details', { className: 'rc-b-more', 'data-rc': 'goal-notes-where' }, e('summary', null, 'Where these notes are kept'),
        e('p', { className: 'rc-muted' }, `Kept in ${d.notes_path}`)) : null),
    e('div', { className: 'rc-row rc-b-close' },
      e('button', { type: 'button', 'data-rc': 'goal-complete', disabled: off, onClick: () => run('goals', opBody('complete', { goal }), at('close'), B_ASK.complete) }, 'Mark goal as done'),
      e('button', { type: 'button', 'data-kind': 'danger', 'data-rc': 'goal-delete', disabled: busy || ro, onClick: () => run('goals', opBody('delete', { goal }), at('close'), B_ASK.delete) }, 'Delete')),
    slot(at('close')))
}

// ---- Quote comparisons (Ruby's docs/design/assignments-v1.md): the person types in the quotes, reads what Ruby may use
// and when she stops, then starts it. Ruby's scheduled job does one step at a time and may ask for what a quote leaves
// out. GET /assignments lists them, again at each poll; every press is one POST that answers with the new list.
// An older Ruby or backend has no such route: nothing is drawn and it is not asked again.
const CQ_STATE = { draft: ['Not started', 'none'], active: ['Started', 'ok'], waiting: ['Needs your answer', 'warn'], paused: ['Paused', 'warn'],
  compared: ['Result ready', 'ok'], closed: ['Closed', 'none'], cancelled: ['Cancelled', 'none'] }
const CQ_FIELD = { title: 'what you are comparing', budget: 'the most you want to pay', currency: 'the currency', deadline: 'the date you need it by',
  stop_on: 'the date to stop', max_checks: 'the number of checks', quotes: 'the quotes', vendor: 'a vendor', as_of: 'the date of a quote', goods: 'a goods amount',
  delivery_fee: 'a delivery fee', tax: 'a tax amount', delivers_by: 'an arrival date' }
const CQ_CODE = { stale_revision: 'It changed in Ruby since you opened it.', bad_state: 'It has already moved on.', not_found: 'Ruby no longer has it.',
  goal_not_found: 'That goal no longer exists.', past_stop: 'Its stop date has passed.', limit_reached: 'Ruby does not have enough checks left.', stale_quote: 'Ruby already has a newer version of that quote.', too_many: 'You have 20 open comparisons. Close or cancel one first.',
  no_store: 'Ruby has not run in this profile yet.', store_busy: 'Ruby was busy. Try again in a moment.' }
const cqUnknown = (x) => x.status === 0 || x.code === 'error' || x.code === 'assignments_unavailable'
const cqWhy = (code) => {
  const f = /^invalid:(.+)$/.exec(code)
  return f ? `Check ${CQ_FIELD[f[1]] || 'what you entered'}.` : CQ_CODE[code] || 'Ruby did not accept this.'
}
const CQ_QUOTE = { vendor: '', as_of: '', currency: null, goods: '', delivery_fee: '', tax: '', delivers_by: '' }
const CQ_COLS = [['vendor', 'vendor', 'Vendor', 'text'], ['as_of', 'date of the quote', 'Quote date', 'date'], ['goods', 'goods', 'Goods', 'text'],
  ['delivery_fee', 'delivery fee', 'Delivery fee', 'text'], ['tax', 'tax', 'Tax', 'text'], ['delivers_by', 'arrives by', 'Arrives by', 'date']]
const CQ_AMOUNTS = ['goods', 'delivery_fee', 'tax']
const CQ_ENTRY = [CQ_COLS[0], CQ_COLS[1], ['currency', 'currency', 'Currency', 'text'], ...CQ_COLS.slice(2)]   // what a quote's fields ask for
const cqCode = (v) => v.trim().toUpperCase()
const cqMax = (k, type) => (k === 'currency' ? 3 : type === 'text' ? 80 : undefined)
const cqForeign = (quotes, currency) => quotes.filter((q) => q.currency !== currency)
// Checks from here to a result: read and compare, and read once more when these quotes leave something to ask for (Ruby's steps_left).
const cqChecks = (quotes, currency) => (cqForeign(quotes, currency).length || quotes.some((q) => [...CQ_AMOUNTS, 'delivers_by'].some((k) => !q[k])) ? 3 : 2)
const CQ_NEW = () => ({ title: '', goal: '', currency: 'USD', budget: '', deadline: '', stop_on: '', max_checks: '10', quotes: [1, 2, 3].map(() => ({ ...CQ_QUOTE })) })
const CQ_NOTE = 'Ruby buys nothing, contacts no one and never marks a goal as done.'
// What Start allows, from what Ruby saved (never from the form).
export const assignmentReview = (x) => [
  `Ruby may use only the ${x.quotes.length} quotes you entered: ${x.quotes.map((q) => (q.currency === x.currency ? q.vendor : `${q.vendor} (in ${q.currency})`)).join(', ')}. No web search, no other files and no AI model.`,
  ...(cqForeign(x.quotes, x.currency).length ? [`Ruby does not convert currencies. She ranks nothing until you enter the amounts in ${x.currency} for ${cqForeign(x.quotes, x.currency).map((q) => q.vendor).join(', ')}.`] : []),
  `You get a dated shortlist here: which quotes stay within ${x.budget} ${x.currency} in total and arrive by ${bDate(x.deadline)}, or what is missing.`,
  `Ruby works in her scheduled checks, one step each time, and asks you here for anything a quote leaves out. She stops after ${bDate(x.stop_on)}, or sooner after ${bCount(x.max_checks, 'check')}.`,
  CQ_NOTE]

function AssignmentForm({ goals, busy, onSave, onClose }) {
  const [f, setF, fb] = useForm(CQ_NEW)
  // A quote shows the currency of the comparison until an amount is typed; from then on only its own field changes it.
  const setQ = (i, k, v) => setF((x) => ({ ...x, quotes: x.quotes.map((q, n) => (n === i ? { ...q, currency: q.currency === null && CQ_AMOUNTS.includes(k) ? x.currency : q.currency, [k]: v } : q)) }))
  const field = (k, label, props = {}) => [e('label', { key: `${k}l`, htmlFor: `rc-cq-${k}` }, label), e('input', { key: k, id: `rc-cq-${k}`, ...fb(k, props) })]
  const currency = cqCode(f.currency)
  const quotes = f.quotes.map((q, i) => ({ id: `q${i + 1}`, revision: 1, ...Object.fromEntries(CQ_COLS.map(([k]) => [k, q[k].trim() || null])), currency: cqCode(q.currency ?? f.currency) }))
  const least = cqChecks(quotes, currency)
  const few = !!f.max_checks.trim() && Number(f.max_checks) < least
  const ready = [f.title, f.currency, f.budget, f.deadline, f.stop_on, f.max_checks].every((v) => v.trim()) && quotes.every((q) => q.vendor && q.as_of && q.currency) && !few
  const save = () => onSave({ title: f.title, goal_id: f.goal ? Number(f.goal) : null, currency, budget: f.budget.trim(), deadline: f.deadline,
    stop_on: f.stop_on, max_checks: Number(f.max_checks), quotes })
  return e('div', { className: 'rc-b-new', role: 'group', 'aria-label': 'New comparison' },
    e('div', { className: 'rc-form' },
      ...field('title', 'What are you comparing?', { maxLength: 120, placeholder: 'For example: twelve task chairs' }),
      goals.length ? e('label', { htmlFor: 'rc-cq-goal' }, 'Part of a goal') : null,
      goals.length ? e('select', { id: 'rc-cq-goal', ...fb('goal') }, e('option', { value: '' }, '(no goal)'), ...goals.map((g) => e('option', { key: g.id, value: String(g.id) }, g.title))) : null,
      ...field('budget', 'Most you want to pay', { inputMode: 'decimal', placeholder: '1500.00' }),
      ...field('currency', 'Currency', { maxLength: 3 }),
      ...field('deadline', 'Needed by', { type: 'date' }),
      ...field('stop_on', 'Stop working on this after', { type: 'date' }),
      ...field('max_checks', 'Most checks Ruby may make', { type: 'number', min: least, max: 100 })),
    e('p', { className: 'rc-muted' }, 'Ruby needs 2 checks to read and compare complete quotes, and 1 more each time she has to ask you for something. A quote you revise after the result takes 2 more. You cannot raise this limit later.'),
    ...f.quotes.map((q, i) => e('fieldset', { key: i, className: 'rc-cq-quote' }, e('legend', null, `Quote ${i + 1}`),
      ...CQ_ENTRY.map(([k, name, label, type]) => e('div', { key: k }, e('span', { 'aria-hidden': 'true', className: 'rc-muted' }, label),
        e('input', { type, 'aria-label': `Quote ${i + 1}: ${name}`, maxLength: cqMax(k, type), value: q[k] ?? f.currency, onChange: (ev) => setQ(i, k, ev.target.value) }))),
      f.quotes.length > 2 ? e('button', { type: 'button', onClick: () => setF((x) => ({ ...x, quotes: x.quotes.filter((_, n) => n !== i) })) }, `Remove quote ${i + 1}`) : null)),
    e('p', { className: 'rc-muted' }, 'Leave an amount or the arrival date empty when the quote does not state it. Enter 0 only when it says it is free. Give each quote in its own currency: Ruby does not convert, and ranks nothing until you have every amount in the currency of the comparison.'),
    few ? e('p', { role: 'status', 'data-rc': 'assignment-least' }, `Allow at least ${least} checks${least > 2 ? ': a quote leaves something out or is in another currency, so Ruby has to ask you' : ''}.`) : null,
    e('div', { className: 'rc-row' },
      e('button', { type: 'button', disabled: f.quotes.length >= 10, onClick: () => setF((x) => ({ ...x, quotes: [...x.quotes, { ...CQ_QUOTE }] })) }, 'Add a quote'),
      e('button', { type: 'button', 'data-kind': 'primary', disabled: busy || !ready, onClick: save }, 'Save draft'),
      e('button', { type: 'button', disabled: busy, onClick: onClose }, 'Close')))
}

// What a waiting comparison still lacks, one group per quote. A quote in another currency needs all its amounts again.
const cqGroups = (x) => x.quotes.map((q) => {
  const asked = x.needs.filter((n) => n.quote === q.id).map((n) => n.field)
  const foreign = asked.includes('currency')
  return { q, foreign, fields: CQ_COLS.filter(([k]) => asked.includes(k) || (foreign && CQ_AMOUNTS.includes(k))) }
}).filter((g) => g.fields.length)
// Whether Ruby has the checks to take these quotes as they are now. The buttons that open a form already ask for two.
const cqEnough = (x, quotes) => x.checks_used + cqChecks(quotes, x.currency) <= x.max_checks
// A form can stay open while Ruby uses more checks, so this counts what is left now.
const cqLast = (x) => {
  const left = Math.max(0, x.max_checks - x.checks_used)
  return left > 2 ? null : e('p', null, `Ruby has ${left ? `only ${bCount(left, 'check')}` : 'no checks'} left. ${left === 2 ? 'That is enough only when no quote leaves anything out and all are in the currency of the comparison.' : 'Comparing changed quotes takes at least 2, so this cannot be saved.'}`)
}
const cqToday = () => { const d = new Date(); return [d.getFullYear(), d.getMonth() + 1, d.getDate()].map((n) => String(n).padStart(2, '0')).join('-') }

function AssignmentAnswer({ x, busy, blocked, boxRef, onSave, onClose }) {
  const [f, , fb] = useForm(() => ({}))
  const [day, setDay] = useState(cqToday)
  const groups = cqGroups(x)
  const value = (g, k) => (f[`${g.q.id}.${k}`] || '').trim()
  const given = groups.filter((g) => g.fields.some(([k]) => value(g, k)))
  // Only new amounts change the currency of a quote: an arrival date alone leaves its amounts as they were.
  const priced = (g) => !g.foreign || CQ_AMOUNTS.some((k) => value(g, k))
  const quotes = given.map((g) => ({ ...g.q, revision: g.q.revision + 1, as_of: day, currency: priced(g) ? x.currency : g.q.currency,
    ...Object.fromEntries(g.fields.filter(([k]) => priced(g) || !CQ_AMOUNTS.includes(k)).map(([k]) => [k, value(g, k) || null])) }))
  const enough = cqEnough(x, x.quotes.map((q) => quotes.find((n) => n.id === q.id) || q))
  return e('div', { className: 'rc-confirm', role: 'group', 'aria-label': 'Answer', 'data-rc': 'assignment-answer', 'data-tone': 'info', tabIndex: -1, ref: boxRef },
    ...groups.map((g) => e('fieldset', { key: g.q.id, className: 'rc-cq-quote' }, e('legend', null, g.foreign ? `${g.q.vendor}: the amounts in ${x.currency}, from the vendor` : g.q.vendor),
      ...g.fields.map(([k, name, label, type]) => e('div', { key: k }, e('span', { 'aria-hidden': 'true', className: 'rc-muted' }, label),
        e('input', { type, 'aria-label': `${g.q.vendor}: ${name}`, maxLength: type === 'text' ? 80 : undefined, ...fb(`${g.q.id}.${k}`) }))))),
    e('div', { className: 'rc-form' }, e('label', { htmlFor: `rc-cq-day-${x.id}` }, 'When the vendor told you'),
      e('input', { id: `rc-cq-day-${x.id}`, type: 'date', value: day, onChange: (ev) => setDay(ev.target.value) })),
    e('p', { className: 'rc-muted' }, 'Enter 0 only when it is free. Leave empty what you still do not know, and Ruby will ask again.'),
    cqLast(x),
    e('div', { className: 'rc-row' },
      e('button', { type: 'button', 'data-kind': 'primary', disabled: busy || blocked || !given.length || !day || !enough, onClick: () => onSave(quotes) }, 'Save and continue'),
      e('button', { type: 'button', disabled: busy, onClick: onClose }, 'Not now')))
}

// A newer version of one quote. Ruby works out that quote again and ranks all of them again; the other quotes stay as read.
function AssignmentRevise({ x, busy, blocked, boxRef, onSave, onClose }) {
  const filled = (q) => ({ id: q.id, as_of: cqToday(), currency: q.currency, delivers_by: q.delivers_by || '', ...Object.fromEntries(CQ_AMOUNTS.map((k) => [k, q[k] ?? ''])) })
  const [f, setF, fb] = useForm(() => filled(x.quotes[0]))
  const q = x.quotes.find((n) => n.id === f.id)
  const next = { ...q, revision: q.revision + 1, currency: cqCode(f.currency), as_of: f.as_of, ...Object.fromEntries([...CQ_AMOUNTS, 'delivers_by'].map((k) => [k, f[k].trim() || null])) }
  const enough = cqEnough(x, x.quotes.map((n) => (n.id === q.id ? next : n)))
  // An amount from the old version must not be read in a new currency.
  const setCurrency = (v) => setF((cur) => ({ ...cur, currency: v, ...(cqCode(v) === q.currency ? {} : Object.fromEntries(CQ_AMOUNTS.filter((k) => cur[k] === q[k]).map((k) => [k, '']))) }))
  return e('div', { className: 'rc-confirm', role: 'group', 'aria-label': 'Revise a quote', 'data-rc': 'assignment-revise', 'data-tone': 'info', tabIndex: -1, ref: boxRef },
    e('div', { className: 'rc-form' }, e('label', { htmlFor: `rc-cq-which-${x.id}` }, 'Which quote changed?'),
      e('select', { id: `rc-cq-which-${x.id}`, value: f.id, onChange: (ev) => setF(filled(x.quotes.find((n) => n.id === ev.target.value))) }, ...x.quotes.map((n) => e('option', { key: n.id, value: n.id }, n.vendor)))),
    e('fieldset', { className: 'rc-cq-quote' }, e('legend', null, `${q.vendor}: the new version`),
      ...CQ_ENTRY.filter(([k]) => k !== 'vendor').map(([k, name, label, type]) => e('div', { key: k }, e('span', { 'aria-hidden': 'true', className: 'rc-muted' }, label),
        e('input', { type, 'aria-label': `New version: ${name}`, maxLength: cqMax(k, type), ...fb(k), ...(k === 'currency' ? { onChange: (ev) => setCurrency(ev.target.value) } : {}) })))),
    e('p', { className: 'rc-muted' }, `${x.result ? 'When you save, the result you see is taken back. ' : ''}Ruby works out this quote again and ranks all of them again, in two checks. Leave empty what the new version does not state. If you change the currency, the old amounts are cleared. Ruby does not convert: she ranks nothing until every amount is in ${x.currency}.`),
    cqLast(x),
    e('div', { className: 'rc-row' },
      e('button', { type: 'button', 'data-kind': 'primary', disabled: busy || blocked || !f.as_of || !next.currency || !enough, onClick: () => onSave([next]) }, 'Save and compare again'),
      e('button', { type: 'button', disabled: busy, onClick: onClose }, 'Not now')))
}

// The one current result: when, which quotes and why, from which version of each quote, and what is left to the person.
const CQ_OUT = { over_budget: 'costs more than you want to pay', late: 'arrives too late' }
function AssignmentResult({ x }) {
  const r = x.result
  const line = (id) => {
    const q = x.quotes.find((n) => n.id === id), s = r.sources[id]
    return [e('strong', { key: 'v' }, q.vendor), `: ${r.totals[id]} ${x.currency} in total (${q.goods} goods, ${q.delivery_fee} delivery, ${q.tax} tax), arrives ${bDate(q.delivers_by)}. `,
      e('span', { key: 's', className: 'rc-muted' }, `From the quote of ${bDate(s.as_of)}${s.revision > 1 ? `, version ${s.revision}` : ''}, checked ${bStamp(r.checked[id])}.`)]
  }
  const out = x.quotes.filter((q) => r.excluded[q.id])
  // Ruby ranks by total, then arrival, then quote id. The id is no reason to prefer a quote, so it is not given as one.
  const arrives = (id) => x.quotes.find((q) => q.id === id).delivers_by
  const ties = r.ranking.slice(1).map((id, i) => [r.ranking[i], id]).filter(([a, b]) => r.totals[a] === r.totals[b]).map(([a, b]) => arrives(a) === arrives(b))
  return e('div', { 'data-rc': 'assignment-result' },
    e('p', null, e('strong', null, `Result of ${bDate(r.at)}`), `: ${r.ranking.length ? `${r.ranking.length} of ${x.quotes.length} quotes within your limits${r.ranking.length > 1 ? ', lowest total first' : ''}.` : 'no quote is within your limits.'}`,
      ties.includes(false) ? ' Where totals are equal, the earlier arrival comes first.' : null,
      ties.includes(true) ? ' Quotes with the same total and arrival date are in no particular order.' : null),
    r.ranking.length ? e('ol', { className: 'rc-list' }, ...r.ranking.map((id) => e('li', { key: id }, ...line(id)))) : null,
    out.length ? e('p', null, 'Left out:') : null,
    out.length ? e('ul', { className: 'rc-list' }, ...out.map((q) => e('li', { key: q.id }, ...line(q.id), ` It ${r.excluded[q.id].map((w) => CQ_OUT[w] || w).join(' and ')}.`))) : null,
    x.state === 'compared' ? e('p', { 'data-rc': 'assignment-decision' }, r.decision === 'choose'
      ? 'Your decision: which quote to take, if any. Ruby compared only price and arrival. Close this when you have decided.'
      : 'Your decision: enter a better version of a quote, or close this and start a new comparison with other limits.') : null)
}

export function AssignmentsPanel({ ctx, goals = null, api = null }) {
  const profile = useValue(host.state.profile)
  const [st, setSt] = useState(null)         // { items, scheduled, stale } | { error } | { hidden }; null until Ruby answers
  const [adding, setAdding] = useState(false)
  const [ask, setAsk] = useState(null)       // { id, op, revision }: the open review
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState(null)       // { text, code } of the last refusal
  const gen = useRef(0)
  const flight = useRef(false)
  const boxRef = useFocusOnOpen(ask ? `${ask.op}${ask.id}` : null)
  const current = (n) => n === gen.current && host.state.profile.get() === TARGET
  // A poll that fails keeps the list on screen, and what is being typed, and says that it may be out of date.
  const load = useCallback(async (poll = false) => {
    const n = ++gen.current
    const failed = (next) => setSt((cur) => (poll === true && cur && cur.items ? { ...cur, stale: true } : next))
    try {
      const r = await ctx.rest('/assignments')
      if (!current(n)) return
      if (r && r.ok === true && Array.isArray(r.items)) setSt({ items: r.items, scheduled: r.scheduled })
      else failed({ error: 'error' })
    } catch (err) {
      const x = parseRestError(err)
      if (current(n)) failed(x.status === 404 || x.code === 'needs_assignments' ? { hidden: true } : { error: x.code })
    }
  }, [ctx])
  // The shell's one interval calls this. It never runs beside a press or another poll, and not where there is no card.
  const polling = useRef(false)
  const shown = !!(st && !st.hidden)
  useEffect(() => {
    if (!api || !shown) return undefined
    api.current = { poll: async () => {
      if (flight.current || polling.current) return
      polling.current = true
      try { await load(true) } finally { polling.current = false }
    } }
    return () => { api.current = null }
  }, [api, shown, load])
  useEffect(() => {
    setSt(null); setAdding(false); setAsk(null); setMsg(null); setBusy(false); flight.current = false
    if (profile === TARGET) load()
    return () => { gen.current++ }
  }, [profile, load])
  if (profile !== TARGET || !st || st.hidden) return null
  const wrap = (...kids) => e('div', { className: 'rc', role: 'region', 'aria-label': 'Compare quotes' },
    e('section', { className: 'rc-card', 'data-rc': 'assignments' }, ...kids))
  if (st.error) return wrap(e('h2', null, 'Compare quotes'), e('p', { role: 'alert' }, 'Your comparisons could not be read, so their state is not known. Nothing can be changed here.'),
    b2Code(st.error), e('button', { type: 'button', onClick: () => load() }, 'Try again'))
  const send = async (op, fields) => {
    if (flight.current) return
    flight.current = true
    const n = ++gen.current     // a read that started before this press must not overwrite its answer
    setBusy(true); setMsg(null)
    try {
      const r = await ctx.rest('/assignments', { method: 'POST', body: { target_profile: TARGET, op, ...fields } })
      if (!current(n)) return
      if (!r || r.ok !== true || !Array.isArray(r.items)) throw new Error('unusable answer')
      setSt({ items: r.items, scheduled: r.scheduled }); setAsk(null)
      if (op === 'create') setAdding(false)
    } catch (err) {
      if (!current(n)) return
      const x = parseRestError(err)
      setAsk(null)
      setMsg({ code: x.code, text: cqUnknown(x) ? 'Ruby could not confirm whether this was saved. The list below shows what Ruby has now.' : `${cqWhy(x.code)} Nothing was changed.` })
      if (op !== 'create' || cqUnknown(x)) await load()
    } finally { flight.current = false; setBusy(false) }
  }
  const active = (goals || []).filter((g) => g.status === 'active')
  const locked = busy || !!ask
  const goalText = (g) => {
    if (g.state !== 'linked') return 'The linked goal no longer exists. This comparison is kept.'
    const known = (goals || []).find((x) => x.id === g.id)
    return known ? `Part of your goal: ${known.title}` : `Linked to goal ${g.id}`
  }
  const row = (x) => {
    const [text, tone] = Object.hasOwn(CQ_STATE, x.state) ? CQ_STATE[x.state] : ['Unknown state', 'warn']
    const idle = x.state === 'draft' || x.state === 'paused'
    const mine = ask && ask.id === x.id ? ask : null
    const review = (op) => () => { setMsg(null); setAsk({ id: x.id, op, revision: x.revision }) }
    const revisable = ['active', 'waiting', 'compared'].includes(x.state) && !x.past_stop && x.checks_used + 2 <= x.max_checks
    const over = !['draft', 'active', 'waiting', 'paused'].includes(x.state) ? null : x.past_stop ? 'The stop date has passed'
      : x.checks_used >= x.max_checks ? `Ruby has used all ${x.max_checks} checks`
        : x.checks_used + x.checks_needed > x.max_checks ? `Ruby has ${bCount(x.max_checks - x.checks_used, 'check')} left and needs ${x.checks_needed} for a result` : null
    return e('li', { key: x.id, className: 'rc-b2-item', 'data-assignment': x.id, 'data-state': x.state },
      e('div', { className: 'rc-b2-line' }, e('div', { className: 'rc-b2-text' }, e('strong', null, x.title)), over && !idle ? uiPill('Stopped', { tone: 'warn' }) : uiPill(text, { tone })),
      e('p', { className: 'rc-muted' }, `Up to ${x.budget} ${x.currency}, needed by ${bDate(x.deadline)}. Ruby stops after ${bDate(x.stop_on)} or ${bCount(x.max_checks, 'check')}${x.checks_used ? ` (${x.checks_used} used)` : ''}.`),
      x.state === 'waiting' ? e('p', null, `Ruby cannot compare these yet. Still missing: ${cqGroups(x).map((g) => `${g.q.vendor} (${g.foreign ? `amounts in ${x.currency}` : g.fields.map(([, name]) => name).join(', ')})`).join('; ')}.`) : null,
      x.result ? e(AssignmentResult, { x }) : null,
      x.goal ? e('p', { className: 'rc-muted' }, goalText(x.goal)) : null,
      x.state === 'compared' && !revisable ? e('p', { className: 'rc-muted' }, `${x.past_stop ? 'The stop date has passed' : 'Too few checks are left'}, so Ruby cannot compare a revised quote here.`) : null,
      over ? e('p', null, `${over}, so ${idle ? 'this can no longer be started' : 'Ruby no longer works on this'}.`) : null,
      e('details', { className: 'rc-b2-more' }, e('summary', null, `The ${x.quotes.length} quotes you entered`),
        e('div', { className: 'rc-cq-scroll' }, e('table', { className: 'rc-table' },
          e('thead', null, e('tr', null, ...CQ_COLS.map(([k, , label]) => e('th', { key: k, scope: 'col' }, label)))),
          e('tbody', null, ...x.quotes.map((q) => e('tr', { key: q.id }, e('td', null, q.vendor), e('td', null, bDate(q.as_of)),
            ...['goods', 'delivery_fee', 'tax'].map((k) => e('td', { key: k }, q[k] === null ? 'not stated' : `${q[k]} ${q.currency}`)),
            e('td', null, q.delivers_by === null ? 'not stated' : bDate(q.delivers_by)))))))),
      mine ? null : e('div', { className: 'rc-row rc-actions' },
        idle ? e('button', { type: 'button', 'data-kind': 'primary', disabled: locked || !!over, onClick: review('start') },
          x.state === 'draft' ? 'Review and start\u2026' : 'Review and continue\u2026') : null,
        x.state === 'waiting' && !over ? e('button', { type: 'button', 'data-kind': 'primary', disabled: locked, onClick: review('answer') }, 'Answer\u2026') : null,
        x.state === 'compared' ? e('button', { type: 'button', 'data-kind': 'primary', disabled: locked, onClick: review('close') }, 'Close comparison\u2026') : null,
        revisable ? e('button', { type: 'button', disabled: locked, onClick: review('revise') }, 'Revise a quote\u2026') : null,
        x.state === 'active' ? e('button', { type: 'button', disabled: locked, onClick: () => send('pause', { id: x.id }) }, 'Pause') : null,
        !['compared', 'closed', 'cancelled'].includes(x.state) ? e('button', { type: 'button', disabled: locked, onClick: review('cancel') }, 'Cancel comparison\u2026') : null),
      mine && mine.op === 'start' ? uiConfirm({ label: 'Review this comparison', name: 'assignment-start', title: x.state === 'draft' ? 'Start this comparison?' : 'Continue this comparison?',
        lines: assignmentReview(x), confirmLabel: x.state === 'draft' ? 'Start' : 'Continue', cancelLabel: 'Not now', busy, boxRef, blocked: mine.revision !== x.revision,
        onConfirm: () => send('start', { id: x.id, revision: mine.revision }), onCancel: () => setAsk(null) }) : null,
      mine && mine.op === 'answer' ? e(AssignmentAnswer, { x, busy, boxRef, blocked: mine.revision !== x.revision,
        onSave: (quotes) => send('answer', { id: x.id, revision: mine.revision, quotes }), onClose: () => setAsk(null) }) : null,
      mine && mine.op === 'revise' ? e(AssignmentRevise, { x, busy, boxRef, blocked: mine.revision !== x.revision,
        onSave: (quotes) => send('revise', { id: x.id, revision: mine.revision, quotes }), onClose: () => setAsk(null) }) : null,
      mine && mine.op === 'close' ? uiConfirm({ label: 'Close this comparison', name: 'assignment-close', title: 'Close this comparison?', tone: 'info',
        lines: ['The result stays in this list. Quotes can no longer be revised.', 'Ruby orders nothing and does not mark a goal as done.'], confirmLabel: 'Yes, close it', cancelLabel: 'Not yet', busy, boxRef, blocked: mine.revision !== x.revision,
        onConfirm: () => send('close', { id: x.id, revision: mine.revision }), onCancel: () => setAsk(null) }) : null,
      mine && mine.op === 'cancel' ? uiConfirm({ label: 'Cancel this comparison', name: 'assignment-cancel', title: 'Cancel this comparison?', tone: 'bad', danger: true,
        lines: ['Ruby stops working on it. It stays in this list and cannot be started again.'], confirmLabel: 'Yes, cancel it', cancelLabel: 'Keep it', busy, boxRef,
        onConfirm: () => send('cancel', { id: x.id }), onCancel: () => setAsk(null) }) : null)
  }
  return wrap(
    e('div', { className: 'rc-b-top' }, e('h2', null, 'Compare quotes'),
      adding ? null : e('button', { type: 'button', 'data-kind': 'primary', disabled: locked, onClick: () => { setMsg(null); setAdding(true) } }, 'New comparison')),
    e('p', { className: 'rc-muted' }, `Enter quotes you already have and what matters to you. Nothing starts until you review it. ${CQ_NOTE}`),
    msg ? e('div', { className: 'rc-msg', 'data-tone': 'bad', role: 'alert' }, e('span', null, msg.text), b2Code(msg.code)) : null,
    st.stale ? e('p', { role: 'status' }, 'Ruby did not answer just now, so this list may be out of date.') : null,
    st.scheduled === false && st.items.some((x) => ['draft', 'active', 'waiting', 'paused'].includes(x.state)) ? e('div', { 'data-rc': 'assignments-off' }, e('p', null, 'Ruby\u2019s scheduled checks are off, so nothing here moves on. To turn them on, run this in a terminal, in the folder of Ruby\u2019s checkout: ',
      e('code', null, `${START_CLI} missions enable`), ' (on Windows or in Docker, see the user guide). They also run Prep work, if you turned that on.')) : null,
    adding ? e(AssignmentForm, { goals: active, busy, onSave: (f) => send('create', f), onClose: () => setAdding(false) }) : null,
    st.items.length ? e('ul', { className: 'rc-b2-list' }, ...st.items.map(row)) : adding ? null : e('p', { className: 'rc-muted' }, 'No comparisons yet.'))
}

// ---------------------------------------------------------------- Ideas engine v1 (routines)
// Served by the same /v5/state (ideas.engine === 'v1', revision, routines, capabilities); writes go
// POST /ideas/preview -> explicit approval naming the schedule -> POST /ideas/commit with the previewed intent+digest.
// A Ruby without the engine (engine missing / 'none' / malformed) gets the read-only Ideas page below, unchanged.
export const ROUTINE_DAYS = ['mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun']
const ROUTINE_DAY_NAME = { mon: 'Monday', tue: 'Tuesday', wed: 'Wednesday', thu: 'Thursday', fri: 'Friday', sat: 'Saturday', sun: 'Sunday' }
export const ROUTINE_TITLE_MAX = 80
export const ROUTINE_DESCRIPTION_MAX = 280   // Ruby's engine (ruby/ideas.py DESC_MAX); the bridge allows more
const IDEAS_CODE_TEXT = {
  ...B_RETRY_TEXT,
  intent_used: 'This was already confirmed once. Nothing more was changed.',
  replay: 'This was already confirmed once. Nothing more was changed.',
  unsupported_recipe: 'Ruby cannot run this idea as a routine yet.',
  invalid_time: 'Choose a time.',
  'invalid:time': 'Choose a time.',
  invalid_days: 'Choose every day, weekdays, or one day a week.',
  'invalid:days': 'Choose every day, weekdays, or one day a week.',
  invalid_title: 'The name is missing or too long.',
  'invalid:title': 'The name is missing, too long (80 characters at most) or contains line breaks.',
  invalid_description: 'The description is missing or too long.',
  'invalid:description': 'The description is missing, too long (280 characters at most) or contains unusual characters.',
  invalid_op: 'Ruby did not accept this change.',
  'invalid:op': 'Ruby did not accept this change.',
  'invalid:field': 'Ruby did not accept one of the fields. Nothing was changed.',
  'invalid:id': 'That routine is not one of Ruby\u2019s.',
  'invalid:base_revision': 'Ruby\u2019s routines could not be read. Reload and try again.',
  'invalid:digest': 'This was incomplete. Nothing was changed; try again.',
  not_found: 'That routine no longer exists (it may have been removed elsewhere).',
  no_change: 'Nothing would change.',
  limit: 'Ruby already has the most routines she keeps (12). Remove one first.',
  job_missing: 'The scheduled job behind this routine is gone. Remove the routine and set it up again.',
  job_drift: 'The scheduled job behind this routine was changed outside Ruby, so Ruby leaves it alone. You can remove the routine.',
  runner_missing: 'The part of Ruby that runs routines is not installed. Nothing was changed.',
  scheduler_unavailable: 'Ruby cannot reach the scheduler right now. Nothing was changed.',
  scheduler_error: 'The scheduler refused the change. Nothing was changed.',
  busy: 'Ruby is busy with another change. Try again in a moment.',
  engine_unavailable: 'Ruby cannot work on routines right now. Nothing was changed.',
  engine_error: 'Ruby cannot work on routines right now. Nothing was changed.',
  needs_ideas: 'This Ruby does not support routines yet. Nothing was changed.',
  needs_ideas_engine: 'This Ruby does not support routines yet. Nothing was changed.',
  contract_mismatch: 'Ruby and Ruby Controls are different versions and disagree about routines. Nothing was changed. Update Ruby or Ruby Controls so they match, then reload the page.',
  unsupported_topology: TOPOLOGY_TEXT,
  needs_v5: B_NEEDS_V5,
  steering_secret: 'The text looks like it contains a secret (password, key or token). Remove it.',
  ideas_secret: 'The text looks like it contains a secret (password, key or token). Remove it.',
  secret_content: 'The text looks like it contains a secret (password, key or token). Remove it.',
  work_content: 'The text echoes a protected work record. Keep work details out of it.',
  unreachable: 'Ruby Controls did not answer. Nothing was changed.'
}
// scheduler_incompatible:<name> (ruby/ideas.py cron_capability): this Hermes' cron.jobs.<name> has a call shape Ruby
// does not support. Only a plain identifier is woven into the sentence; anything else gets the generic wording.
function schedulerIncompatibleText(code) {
  const name = String(code).slice('scheduler_incompatible:'.length)
  const what = /^[a-z_][a-z0-9_]{0,63}$/.test(name) ? `Hermes\u2019 cron.jobs.${name}` : 'Hermes\u2019 scheduler'
  return `${what} has a call signature Ruby does not support, so routines cannot be set up, changed or turned back on from here. Nothing was changed. Install a Hermes version Ruby supports or update Ruby.`
}
// The plain sentence for a code Ruby returned. On screen the code is never part of the sentence: b2Code() keeps it
// one click away. ideasErrText (sentence + code) stays for logs and tests.
export const ideasErrPlain = (code) => (isStr(code) && (code === 'scheduler_incompatible' || code.startsWith('scheduler_incompatible:'))
  ? schedulerIncompatibleText(code) : isStr(code) && Object.hasOwn(IDEAS_CODE_TEXT, code) ? IDEAS_CODE_TEXT[code] : 'Ruby refused this change. Nothing was changed.')
export const ideasErrText = (code) => `${ideasErrPlain(code)} (${code || 'error'})`

const isStr = (v) => typeof v === 'string'
// The routine actions that apply in one press: an alias of ONE_PRESS.ideas (the one list, and its commit rule, are
// at ONE_PRESS). Nothing decides from this name: the onePress function does, in IdeasBoard.preview.
export const ROUTINE_ONE_PRESS = ONE_PRESS.ideas
// The engine fields only count when all of them are present and well-formed; anything else is an older backend.
export function ideasEngine(ideas) {
  if (!ideas || ideas.engine !== 'v1' || !isStr(ideas.revision) || !Array.isArray(ideas.routines)) return false
  const caps = ideas.capabilities
  if (!caps || typeof caps !== 'object' || Array.isArray(caps)) return false
  if (!Object.values(caps).every(isStr)) return false
  return ideas.routines.every((r) => r && isStr(r.id) && isStr(r.recipe) && isStr(r.title) && isStr(r.time) && isStr(r.days) && typeof r.enabled === 'boolean')
}

const HHMM_RE = /^([01]\d|2[0-3]):([0-5]\d)$/
export function parseDays(days) {
  if (days === 'daily' || days === 'weekdays') return { kind: days, day: 'mon' }
  const m = /^weekly:([a-z]{3})$/.exec(String(days))
  if (m && ROUTINE_DAYS.includes(m[1])) return { kind: 'weekly', day: m[1] }
  return { kind: 'raw', day: 'mon', raw: String(days) }
}
export const composeDays = (f) => (f.kind === 'weekly' ? `weekly:${f.day}` : f.kind === 'raw' ? f.raw : f.kind)
export function routineDaysText(days) {
  const p = parseDays(days)
  if (p.kind === 'daily') return 'Every day'
  if (p.kind === 'weekdays') return 'Weekdays'
  if (p.kind === 'weekly') return `Every ${ROUTINE_DAY_NAME[p.day]}`
  return `Days: ${p.raw}`
}
// Display only (12-hour clock); the time sent to Ruby keeps HH:MM.
export const routineScheduleText = (time, days) => `${routineDaysText(days)} at ${t12(time)}`

// Local checks only so the person is told before anything is sent; Ruby re-validates everything at preview/commit.
export function routineProblem(f, custom = f.recipe === 'custom') {
  if (!String(f.title || '').trim()) return 'Give it a name.'
  if (String(f.title).length > ROUTINE_TITLE_MAX) return `Keep the name under ${ROUTINE_TITLE_MAX} characters.`
  if (!String(f.description || '').trim()) {
    if (f.recipe === 'habit-nudge') return 'Describe the habit you want to check in on.'
    if (custom) return 'Describe in your own words what Ruby should check in with you about.'
  }
  if (String(f.description || '').length > ROUTINE_DESCRIPTION_MAX) return `Keep the description under ${ROUTINE_DESCRIPTION_MAX} characters.`
  if (!HHMM_RE.test(String(f.time))) return 'Choose a time.'
  const p = parseDays(composeDays(f))
  if (p.kind === 'raw') return 'Choose every day, weekdays, or one day a week.'
  return null
}

// Exactly the contract's op shapes: create/edit carry all fields (edit also the id); pause/resume/remove only action,id.
export function ideasOp(action, f) {
  if (action === 'create' || action === 'edit') {
    const op = { action, recipe: f.recipe, title: String(f.title).trim(), description: String(f.description || '').trim(), time: f.time, days: composeDays(f) }
    return action === 'edit' ? { action, id: f.id, recipe: op.recipe, title: op.title, description: op.description, time: op.time, days: op.days } : op
  }
  return { action, id: f.id }
}

// A preview is only approvable when Ruby returned everything the approval binds to.
export function previewUsable(pv) {
  return !!(pv && pv.ok === true && isStr(pv.intent) && pv.intent && isStr(pv.digest) && pv.digest &&
    Array.isArray(pv.effects) && pv.effects.length > 0 && pv.effects.every(isStr) &&
    typeof pv.expires_in_s === 'number' && pv.expires_in_s > 0)
}

// What the confirm button says. The schedule a routine runs on is named in the confirm box, right above the button.
export function approveLabel(op, routine) {
  if (op.action === 'create') return 'Turn it on'
  if (op.action === 'resume') return 'Turn it back on'
  if (op.action === 'edit') return routine && !routine.enabled ? 'Save changes (stays paused)' : 'Save changes'
  if (op.action === 'pause') return 'Pause it'
  if (op.action === 'remove') return 'Yes, remove it'
  return 'Confirm'
}

async function ideasCall(ctx, path, body) {
  let r
  try {
    r = await ctx.rest(path, { method: 'POST', body })
  } catch (err) {
    const x = parseRestError(err)
    throw { code: x.code || 'error' }
  }
  if (!r || r.ok !== true) throw { code: (r && r.code) || 'invalid_response' }
  return r
}

const blankForm = (recipe, title) => ({ recipe, title: title || '', description: '', time: '08:00', kind: 'daily', day: 'mon', raw: '' })
const formFromRoutine = (r) => { const p = parseDays(r.days); return { id: r.id, recipe: r.recipe, title: r.title, description: r.description || '', time: r.time, kind: p.kind, day: p.day, raw: p.raw || '' } }
// A time Ruby reported, written like everywhere else on the page (7:30 am; the date only when it is not today).
const whenText = (s) => (isStr(s) && Number.isFinite(Date.parse(s)) ? bStamp(s) : isStr(s) && s ? s : '\u2014')
// The line above the list: how many routines are on, as a sentence.
export function routineCountsText(on, total) {
  const all = total === 2 ? 'Both of your routines are' : `All ${total} of your routines are`
  if (total === 1) return on ? 'Your routine is on.' : 'Your routine is paused.'
  if (on === total) return `${all} on.`
  if (on === 0) return `${all} paused.`
  return `${on} of your ${total} routines ${on === 1 ? 'is' : 'are'} on; ${total - on} ${total - on === 1 ? 'is' : 'are'} paused.`
}

// A code Ruby returned, kept out of the sentence (SPEC rule 9): a small closed disclosure beside it.
function b2Code(code) {
  return isStr(code) && code ? e('details', { className: 'rc-b2-code', 'data-rc': 'code' }, e('summary', null, 'Technical details'), e('code', null, code)) : null
}
// One result line { tone, text, code }, drawn next to the control it belongs to.
function b2Msg(msg, rc) {
  return e('div', { className: 'rc-msg', 'data-tone': msg.tone, role: 'status', 'data-rc': rc }, e('span', { 'data-rc': 'msg-text' }, msg.text), b2Code(msg.code))
}
const ROUTINE_INCOMPLETE = 'Ruby did not give a complete answer (when it runs, what it does and where the result goes), so nothing was changed. Try again.'

function RoutineForm({ form, setForm, custom, busy, onPreview, onCancel, capability, editing }) {
  const set = (k) => (ev) => { const v = ev.target.value; setForm((x) => ({ ...x, [k]: v })) }
  const habit = form.recipe === 'habit-nudge'
  const problem = routineProblem(form, custom)
  const idp = `rc-r-${editing ? 'e' : 'n'}-${form.recipe}`
  return e('div', { className: 'rc-routine-form', 'data-form': editing ? 'edit' : 'create' },
    capability ? e('p', { className: 'rc-cap' }, e('strong', null, 'What you get: '), capability) : null,
    e('div', { className: 'rc-form' },
      e('label', { htmlFor: `${idp}-title` }, 'Name'),
      e('input', { id: `${idp}-title`, name: 'routine_title', maxLength: ROUTINE_TITLE_MAX, value: form.title, disabled: busy, onChange: set('title') }),
      e('label', { htmlFor: `${idp}-desc` }, habit ? 'Your habit (required)' : custom ? 'In your own words (required)' : 'Note (optional)'),
      e('textarea', { id: `${idp}-desc`, name: 'routine_description', className: 'rc-short', required: habit || custom,
        maxLength: ROUTINE_DESCRIPTION_MAX, value: form.description, disabled: busy, onChange: set('description'),
        placeholder: habit ? 'e.g. Take a walk after lunch.' : custom ? 'e.g. How was my week? What do I want to focus on next?' : 'A note for yourself, not instructions for Ruby.' }),
      e('label', { htmlFor: `${idp}-time` }, 'Time'),
      e('input', { id: `${idp}-time`, name: 'routine_time', type: 'time', step: 60, value: form.time, disabled: busy, onChange: set('time') }),
      e('label', { htmlFor: `${idp}-days` }, 'Repeats'),
      e('div', { className: 'rc-row rc-days' },
        e('select', { id: `${idp}-days`, name: 'routine_days', value: form.kind, disabled: busy, onChange: set('kind') },
          e('option', { value: 'daily' }, 'Every day'), e('option', { value: 'weekdays' }, 'Weekdays (Mon\u2013Fri)'), e('option', { value: 'weekly' }, 'Once a week'),
          form.kind === 'raw' ? e('option', { value: 'raw' }, `Keep: ${form.raw}`) : null),
        form.kind === 'weekly' ? e('select', { name: 'routine_weekday', 'aria-label': 'Day of the week', value: form.day, disabled: busy, onChange: set('day') },
          ...ROUTINE_DAYS.map((d) => e('option', { key: d, value: d }, ROUTINE_DAY_NAME[d]))) : null)),
    custom ? e('p', { className: 'rc-muted' }, 'Ruby keeps these words as the topic of a regular check-in for you. They are never run as commands or instructions.') : null,
    e('p', { className: 'rc-muted', 'data-rc': 'form-schedule' }, problem || `${routineScheduleText(form.time, composeDays(form))}, your local time. ${editing ? 'Nothing changes until you save it.' : 'Nothing starts until you turn it on.'}`),
    e('div', { className: 'rc-row' },
      e('button', { type: 'button', 'data-kind': 'primary', 'data-rc': 'form-next', disabled: busy || !!problem, onClick: onPreview }, editing ? 'See what will change' : 'See what will happen'),
      e('button', { type: 'button', 'data-rc': 'form-cancel', disabled: busy, onClick: onCancel }, 'Cancel')))
}

function IdeasBoard({ ctx, ideas, reload, setup, setSetup, stale = null, onePressList = ONE_PRESS }) {
  const [form, setForm] = useState(null)       // { target: 'card:<recipe>' | 'routine:<id>', ... fields }
  const [pending, setPending] = useState(null) // { target, op, base_revision, pv, at, heading, schedule, approve, routine }
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState(null)         // { tone, text, code, at: target | 'list' }
  const [, setTick] = useState(0)
  const live = useRef(true)
  const used = useRef(new Set())
  const flight = useRef(false)                 // a request for Ruby's preview is running: a second press in the same instant is ignored
  const seen = useRef(null)                    // what the latest render knows; a one-press commit checks it again
  seen.current = { revision: ideas.revision, stale }
  const boxRef = useFocusOnOpen(pending ? pending.pv.intent : null)   // focus moves to the confirm box when it opens
  useEffect(() => () => { live.current = false }, [])
  // A preview is bound to the revision it was made on: a newer revision invalidates it (fail closed).
  useEffect(() => {
    if (pending && pending.base_revision !== ideas.revision) {
      setMsg({ tone: 'warn', at: pending.target, text: 'Ruby\u2019s routines changed while this was open, so it can no longer be confirmed. Nothing was changed; try again.' })
      setPending(null)
    }
  }, [ideas.revision])
  useEffect(() => {
    if (!pending || typeof ctx.setTimeout !== 'function') return undefined
    const left = pending.at + pending.pv.expires_in_s * 1000 - Date.now()
    const stop = ctx.setTimeout(() => { if (live.current) setTick((n) => n + 1) }, Math.max(0, left) + 50)
    return () => { if (typeof stop === 'function') stop() }
  }, [pending])

  const caps = ideas.capabilities
  const byRecipe = Object.fromEntries((ideas.catalog || []).map((i) => [i.id, i]))
  const recipeName = (id) => (id === 'custom' ? 'Your own check-in' : (byRecipe[id] && byRecipe[id].title) || id)
  const locked = busy || !!pending || !!stale   // stale: the last poll failed, so nothing new is previewed or approved
  const expired = !!(pending && Date.now() >= pending.at + pending.pv.expires_in_s * 1000)
  const titleOf = (op, routine) => (op.title ? op.title : routine ? routine.title : 'This routine')
  const doneText = (op, routine, schedule) => ({ create: `\u201c${op.title}\u201d is on. ${schedule}.`, edit: `\u201c${op.title}\u201d was updated.`,
    pause: `\u201c${titleOf(op, routine)}\u201d is paused.`, resume: `\u201c${titleOf(op, routine)}\u201d is back on. ${schedule}.`,
    remove: `\u201c${titleOf(op, routine)}\u201d was removed.` }[op.action])

  // Every change starts with Ruby's own preview. One-press actions (ONE_PRESS.ideas) commit it at once under the
  // rule stated at ONE_PRESS; the rest open the confirm box next to the control and wait for the person.
  const preview = async (target, op, routine) => {
    if (busy || stale || flight.current) return
    flight.current = true
    const base = ideas.revision
    const one = onePress('ideas', { op }, onePressList)
    const sched = op.time ? routineScheduleText(op.time, op.days) : routine ? routineScheduleText(routine.time, routine.days) : null
    const schedule = op.action === 'pause' || op.action === 'remove' ? null : `${sched}, your local time`
    const still = one ? `\u201c${titleOf(op, routine)}\u201d is still ${op.action === 'pause' ? 'on' : 'paused'}. ` : ''
    const sent = Date.now()   // Ruby's clock for the preview starts before its answer arrives
    let committing = false
    setBusy(true); setMsg(null)
    try {
      const pv = await ideasCall(ctx, '/ideas/preview', { target_profile: TARGET, base_revision: base, op })
      if (!live.current) return
      if (!previewUsable(pv)) {
        setMsg({ tone: 'bad', at: target, text: `${still}${ROUTINE_INCOMPLETE}` })
        return
      }
      if (!one) {
        const heading = { create: 'What will happen', edit: 'What will change', pause: `Pause \u201c${titleOf(op, routine)}\u201d?`,
          resume: `Turn \u201c${titleOf(op, routine)}\u201d back on?`, remove: `Remove \u201c${titleOf(op, routine)}\u201d?` }[op.action]
        setPending({ target, op, base_revision: base, pv, at: Date.now(), heading, routine, schedule, approve: approveLabel(op, routine) })
        return
      }
      if (Date.now() >= sent + pv.expires_in_s * 1000) {
        setMsg({ tone: 'bad', at: target, text: `${still}Ruby\u2019s answer came back too late to use, so nothing was changed. Try again.` })
        return
      }
      if (seen.current.stale || seen.current.revision !== base) {
        setMsg({ tone: 'warn', at: target, text: `${still}Ruby\u2019s routines changed while this was being checked, so nothing was changed. Try again.` })
        return
      }
      if (used.current.has(pv.intent)) {   // Ruby's previews are single-use: one that was already spent is never sent again
        setMsg({ tone: 'bad', at: target, text: `${still}Ruby\u2019s answer had already been used, so nothing was changed. Try again.` })
        return
      }
      used.current.add(pv.intent)   // one press, one commit: never re-sent
      committing = true
      await ideasCall(ctx, '/ideas/commit', { target_profile: TARGET, base_revision: base, op, intent: pv.intent, digest: pv.digest })
      if (!live.current) return
      setMsg({ tone: 'ok', at: target, text: doneText(op, routine, schedule) })
      await reload()
    } catch (x) {
      const code = (x && x.code) || 'error'
      if (live.current) setMsg({ tone: 'bad', at: target, code, text: `${committing ? '' : still}${ideasErrPlain(code)}` })
    } finally { flight.current = false; if (live.current) setBusy(false) }
  }

  const approve = async () => {
    if (!pending || busy || stale) return
    const p = pending
    if (Date.now() >= p.at + p.pv.expires_in_s * 1000) return
    if (used.current.has(p.pv.intent)) return
    if (p.base_revision !== ideas.revision) { setPending(null); return }
    used.current.add(p.pv.intent)   // one approval, one request: never re-sent
    setBusy(true); setMsg(null)
    try {
      await ideasCall(ctx, '/ideas/commit', { target_profile: TARGET, base_revision: p.base_revision, op: p.op, intent: p.pv.intent, digest: p.pv.digest })
      if (!live.current) return
      setPending(null); setForm(null)
      setMsg({ tone: 'ok', at: p.op.action === 'create' || p.op.action === 'remove' ? 'list' : p.target, text: doneText(p.op, p.routine, p.schedule) })
      await reload()
    } catch (x) {
      const code = (x && x.code) || 'error'
      if (live.current) { setPending(null); setMsg({ tone: 'bad', at: p.target, code, text: ideasErrPlain(code) }) }
    } finally { if (live.current) setBusy(false) }
  }

  const cancel = () => { setPending(null) }
  // The confirm box (rule D), drawn in the row that opened it: Ruby's own preview words, then the schedule it names.
  const confirmFor = (target) => {
    if (!pending || pending.target !== target) return null
    const a = pending.op.action
    return uiConfirm({ label: 'Check before Ruby changes anything', name: `routine-${a}`, title: pending.heading, lines: pending.pv.effects,
      tone: a === 'remove' ? 'bad' : 'info', danger: a === 'remove', confirmLabel: pending.approve,
      cancelLabel: a === 'create' || a === 'edit' ? 'Back' : a === 'remove' ? 'Keep it' : 'Cancel',
      onConfirm: approve, onCancel: cancel, busy, blocked: !!stale || expired, boxRef },
    pending.schedule ? e('p', { className: 'rc-sched', 'data-rc': 'review-schedule' }, pending.schedule) : null,
    expired ? e('p', { className: 'rc-muted', role: 'alert', 'data-rc': 'expired' }, 'This is too old to confirm now. Go back and try again.')
      : e('p', { className: 'rc-muted' }, `Nothing changes until you press \u201c${pending.approve}\u201d.`))
  }
  const formFor = (target, opts) => (form && form.target === target && !(pending && pending.target === target)
    ? e(RoutineForm, { form, setForm, busy: locked, onCancel: () => setForm(null), ...opts }) : null)

  const routines = ideas.routines
  const catalog = (ideas.catalog || [])
  const supported = catalog.filter((i) => Object.hasOwn(caps, i.id))
  const chatOnly = catalog.filter((i) => !Object.hasOwn(caps, i.id))
  const hasCustom = Object.hasOwn(caps, 'custom')
  // A result line sits in the row it is about; when that row is gone (removed) or it is about the list, on top.
  const rows = new Set([...routines.map((r) => `routine:${r.id}`), ...supported.map((i) => `card:${i.id}`), ...(hasCustom ? ['card:custom'] : [])])
  const msgAt = (target) => (msg && msg.at === target ? b2Msg(msg, 'routine-msg') : null)
  const msgTop = msg && !rows.has(msg.at) ? b2Msg(msg, 'routine-msg') : null

  const routineRow = (r) => {
    const target = `routine:${r.id}`
    const editing = !!(form && form.target === target)
    const mine = !!(pending && pending.target === target)
    const runs = Object.hasOwn(caps, r.recipe)
    return e('div', { key: r.id, className: 'rc-b2-item rc-b2-routine', role: 'group', 'aria-label': `Routine ${r.title}`, 'data-routine': r.id, 'data-enabled': String(r.enabled) },
      e('div', { className: 'rc-b2-line' },
        // On = running on its schedule, off = paused. One press: Ruby checks first, then it is done.
        uiSwitch({ checked: r.enabled, label: r.title, name: `routine-${r.id}`, disabled: locked || !!form || (!r.enabled && !runs),
          onChange: (next) => preview(target, ideasOp(next ? 'resume' : 'pause', r), r) }),
        e('div', { className: 'rc-b2-text' },
          e('h3', null, r.title),
          e('p', { className: 'rc-sched' }, `${routineScheduleText(r.time, r.days)}${r.enabled ? '' : ' \u00b7 paused'}`),
          // The kind of routine, only when it says something the name does not (a "Morning plan" is not named twice).
          recipeName(r.recipe) === r.title ? null : e('p', { className: 'rc-muted', 'data-rc': 'routine-kind' }, recipeName(r.recipe))),
        editing || mine ? null : e('div', { className: 'rc-row rc-actions' },
          e('button', { type: 'button', className: 'rc-b2-link', disabled: locked || !!form || !runs, onClick: () => setForm({ target, ...formFromRoutine(r) }) }, 'Edit'),
          e('button', { type: 'button', className: 'rc-b2-link', 'data-kind': 'danger', disabled: locked || !!form, onClick: () => preview(target, ideasOp('remove', r), r) }, 'Remove'))),
      runs ? null : e('p', { className: 'rc-muted', 'data-rc': 'routine-unsupported' }, r.enabled ? 'Ruby can no longer change this kind of routine. You can pause or remove it.'
        : 'Ruby can no longer run this kind of routine, so it stays paused. You can remove it.'),
      r.description ? e('p', { className: 'rc-quote', 'data-rc': 'description' }, r.description) : null,
      e('div', { className: 'rc-result', 'data-rc': 'result' },
        e('p', { className: 'rc-result-head' }, isStr(r.last_result) && r.last_result ? `Latest result \u00b7 ${whenText(r.last_run)}` : 'Latest result'),
        isStr(r.last_result) && r.last_result ? e('p', { className: 'rc-result-body' }, r.last_result)
          : r.last_result_withheld ? e('p', { className: 'rc-muted', 'data-rc': 'withheld' }, `Ruby kept the latest result off this page because it looked like a password, key or token${r.last_run ? ` (ran ${whenText(r.last_run)})` : ''}.`)
          : e('p', { className: 'rc-muted' }, r.last_run ? `Last ran ${whenText(r.last_run)}; no result recorded.` : 'No result yet. It appears here after the first run.')),
      editing ? formFor(target, { custom: r.recipe === 'custom', capability: caps[r.recipe] || null, editing: true,
        onPreview: () => preview(target, ideasOp('edit', form), r) }) : null,
      confirmFor(target),
      msgAt(target))
  }

  // One recipe Ruby can run as a routine. The words under the title are Ruby's own (capabilities), not the chat catalog's.
  const ideaRow = (id, title, custom) => {
    const target = `card:${id}`
    const open = !!(form && form.target === target)
    const mine = !!(pending && pending.target === target)
    return e('div', { key: id, className: 'rc-b2-item rc-b2-idea', role: 'group', 'aria-label': `Routine you can add: ${title}`, 'data-idea': id, 'data-supported': 'true' },
      e('div', { className: 'rc-b2-line' },
        e('div', { className: 'rc-b2-text' },
          e('h3', null, title),
          custom ? e('p', { className: 'rc-muted' }, 'A regular check-in in your own words.') : null,
          open || mine ? null : e('p', { className: 'rc-muted', 'data-rc': 'capability' }, caps[id])),
        open || mine ? null : e('button', { type: 'button', 'data-kind': 'primary', disabled: locked || !!form, 'aria-label': `Set up ${title}`,
          onClick: () => setForm({ target, ...blankForm(id, custom ? '' : title) }) }, 'Set up')),
      formFor(target, { custom, capability: caps[id], editing: false, onPreview: () => preview(target, ideasOp('create', form)) }),
      confirmFor(target),
      msgAt(target))
  }

  const on = routines.filter((r) => r.enabled).length
  return e('div', { className: 'rc-b2-stack', 'data-engine': 'v1', 'data-rc': 'routines' },
    e('section', { className: 'rc-card', 'aria-label': 'Your routines', 'data-rc': 'your-routines' },
      e('h2', null, 'Your routines'),
      e('p', { className: 'rc-muted' }, 'Things Ruby does for you on a schedule. Results appear on this page; routines send no messages.'),
      routines.length ? e('p', { className: 'rc-muted', 'data-rc': 'routine-counts' }, routineCountsText(on, routines.length)) : null,
      msgTop,
      routines.length ? e('div', { className: 'rc-b2-list' }, ...routines.map(routineRow))
        : e('p', { className: 'rc-muted', 'data-rc': 'routines-empty' }, 'None yet. Pick one below.')),
    e('section', { className: 'rc-card', 'aria-label': 'Add a routine', 'data-rc': 'add-routine' },
      e('h2', null, 'Add a routine'),
      e('p', { className: 'rc-muted' }, 'These are the routines Ruby can run. Pick one and a time; Ruby shows what will happen, and nothing starts until you turn it on.'),
      supported.length || hasCustom ? e('div', { className: 'rc-b2-list' }, ...supported.map((i) => ideaRow(i.id, i.title, false)), hasCustom ? ideaRow('custom', 'Your own check-in', true) : null)
        : e('p', { className: 'rc-muted' }, 'Ruby has no routines to offer right now.')),
    chatOnly.length ? e('section', { className: 'rc-card rc-chat-only', 'aria-label': 'Ask Ruby in chat' },
      e('h2', null, 'Ask Ruby in chat'),
      e('p', { className: 'rc-muted' }, 'Ruby cannot run these from this page yet. You can set them up by talking to Ruby; nothing is sent or set up from here.'),
      ...chatOnly.map((i) => e('div', { key: i.id, className: 'rc-chat-idea', 'data-idea': i.id, 'data-supported': 'false' },
        e('div', { className: 'rc-row' }, e('strong', null, i.title), e('span', { className: 'rc-muted' }, i.one_liner)),
        e('button', { type: 'button', 'aria-expanded': String(setup === i.id), onClick: () => setSetup(setup === i.id ? null : i.id) }, 'Set up in chat'),
        setup === i.id ? e('div', { className: 'rc-note' }, 'Send Ruby this message in chat (nothing was sent or set up from here):', e('p', null, e('strong', null, i.setup_phrase)),
          i.invariant ? e('p', { className: 'rc-muted' }, i.invariant) : null) : null))) : null,
    ideas.installed && ideas.installed.length ? e('details', { className: 'rc-b2-more', 'data-rc': 'routine-jobs' },
      e('summary', null, 'Technical details'),
      e('p', { className: 'rc-muted' }, 'Other scheduled jobs (read only)'),
      e('ul', { className: 'rc-list' }, ...ideas.installed.map((j) => e('li', { key: j.name, className: 'rc-job', 'data-red': String(!!j.red) }, `${j.name}: ${jobStateText(j)} \u00b7 last run ${when(j.last_run_at)}`)))) : null)
}

function IdeasTab({ ctx, ideas, setup, setSetup, reload, stale = null, onePressList = ONE_PRESS }) {
  if (!ideas) return e('div', { className: 'rc-msg', 'data-tone': 'bad', 'data-rc': 'routines-unknown' }, e('span', null, 'Ruby did not report its routines, so none can be shown here.'), b2Code('not_reported'))
  if (ideasEngine(ideas)) return e(IdeasBoard, { ctx, ideas, reload, setup, setSetup, stale, onePressList })
  return e(IdeasReadOnly, { ideas, setup, setSetup })
}

// A Ruby without the routine engine (or one whose routine data this page cannot read): ideas are set up in chat only.
function IdeasReadOnly({ ideas, setup, setSetup }) {
  return e('div', { className: 'rc-b2-stack', 'data-rc': 'routines-readonly' },
    ideas.engine === 'v1' ? e('div', { className: 'rc-msg', 'data-tone': 'warn', 'data-rc': 'engine-unreadable' }, 'Ruby described its routines in a way this page does not understand, so they are shown read-only and nothing can be changed here.') : null,
    e('section', { className: 'rc-card', 'aria-label': 'Ideas to set up in chat' },
      e('h2', null, 'Ideas to set up in chat'),
      e('p', { className: 'rc-muted' }, 'Nothing on this page installs, schedules or turns anything on. To start one, send Ruby its message in chat.'),
      ideas.mechanism ? e('p', { className: 'rc-note' }, `Ruby says: ${String(ideas.mechanism).replace(/\.$/, '')}.`) : null,
      e('div', { className: 'rc-b2-list' }, ...(ideas.catalog || []).map((i) => e('div', { key: i.id, className: 'rc-b2-item rc-b2-idea', role: 'group', 'aria-label': `Routine to set up in chat: ${i.title}`, 'data-idea': i.id },
        e('div', { className: 'rc-b2-line' },
          e('div', { className: 'rc-b2-text' }, e('h3', null, i.title), e('p', { className: 'rc-muted' }, i.one_liner)),
          e('button', { type: 'button', 'aria-expanded': String(setup === i.id), onClick: () => setSetup(setup === i.id ? null : i.id) }, 'Set up in chat')),
        setup === i.id ? e('div', { className: 'rc-note' }, 'Send Ruby this message in chat (nothing was sent or set up from here):', e('p', null, e('strong', null, i.setup_phrase))) : null,
        e('details', { key: setup === i.id ? 'setup' : 'info', className: 'rc-b2-more', open: setup === i.id || undefined },
          e('summary', null, 'What it reads and what needs your yes'),
          e('p', { className: 'rc-muted' }, `Reads: ${i.reads.join(', ')}`),
          e('p', { className: 'rc-muted' }, `Would create: ${i.creates.join(', ')}`),
          e('p', { className: 'rc-muted' }, i.never_without_yes.length ? `Never without your yes (${i.approval}): ${i.never_without_yes.join(', ')}` : 'Sends nothing to anyone but you.'),
          i.invariant ? e('p', { className: 'rc-muted' }, i.invariant) : null))))),
    e('details', { className: 'rc-b2-more', 'data-rc': 'routine-jobs' },
      e('summary', null, 'Technical details'),
      e('p', { className: 'rc-muted' }, 'Scheduled jobs (read only)'),
      ideas.installed && ideas.installed.length ? e('ul', { className: 'rc-list' }, ...ideas.installed.map((j) => e('li', { key: j.name, className: 'rc-job', 'data-red': String(!!j.red) }, `${j.name}: ${jobStateText(j)} \u00b7 last run ${when(j.last_run_at)}`)))
        : e('p', { className: 'rc-muted' }, 'None installed.')))
}

// "What Ruby should bring up": Ruby's one steering page. A page that is empty or that this editor can read and
// write back byte for byte (topicsParse) is shown as two lists and "Anything else Ruby should know"; any other page,
// and a page Ruby had to cut short, is shown as the plain text it is. Either way one text is saved, through the
// steering preview and an explicit confirm next to "Save these notes" (rule D).
function SteeringTab({ desc, s, busy, frozen = false, stale = false, run, slot, saved }) {
  const [d, setD] = useState(null)   // unsaved edits: { m } (lists) or { text } (plain text); null = showing Ruby's page
  const [add, setAdd] = useState({ tell: '', never: '' })
  // After a save the editor shows Ruby's page again, but only once that page has been read back: if the read after
  // the save failed, the saved text stays on screen until Ruby answers (or the user edits it further).
  const shownSave = useRef(saved)
  useEffect(() => { if (saved !== shownSave.current && !stale) { shownSave.current = saved; setD(null) } }, [saved, stale])
  // While Ruby is checking or saving the notes, and while "Save these notes?" is open, nothing in the editor can
  // change: what is on screen is what Ruby was asked about. Every control is disabled and every handler refuses.
  const change = (next) => { if (frozen) return; shownSave.current = saved; setD(next) }
  const typeAdd = (k, v) => { if (!frozen) setAdd((x) => ({ ...x, [k]: v })) }
  if (!s || !s.ok) return bUnread('your notes for Ruby', s && s.code)
  const max = desc.steering.max_chars
  const page = typeof s.text === 'string' ? s.text : ''
  const savedM = s.too_long ? null : topicsParse(page)
  const lists = d ? !!d.m : !!savedM
  const m = lists ? (d ? d.m : savedM) : null
  const text = lists ? topicsText(m) : d ? d.text : page   // the one text that would be saved
  const dirty = d !== null && text !== page
  const over = text.length > max
  const edit = (next) => change({ m: { ...m, ...next } })
  const addTopic = (k) => {
    const t = topicClean(add[k])
    if (frozen || t === null) return
    if (!m[k].includes(t)) edit({ [k]: [...m[k], t] })
    setAdd((x) => ({ ...x, [k]: '' }))
  }
  const list = (k, title, addLabel) => e('div', { 'data-rc': `topics-${k}` },
    e('h3', null, title),
    e('div', { className: 'rc-pills' }, m[k].length
      ? m[k].map((t, i) => uiPill(t, { key: `${i}:${t}`, tone: k === 'never' ? 'none' : null, removeLabel: `Remove ${t}`, disabled: frozen, onRemove: () => edit({ [k]: m[k].filter((_, j) => j !== i) }) }))
      : e('span', { className: 'rc-muted' }, 'Nothing added.')),
    e('div', { className: 'rc-b-add' },
      e('input', { 'aria-label': addLabel, placeholder: 'Add a topic', value: add[k], disabled: frozen, onChange: (ev) => typeAdd(k, ev.target.value), onKeyDown: bEnter(() => addTopic(k)) }),
      e('button', { type: 'button', 'data-rc': `topic-add-${k}`, disabled: frozen || topicClean(add[k]) === null, onClick: () => addTopic(k) }, 'Add')))
  return e('div', { className: 'rc-grid' },
    e('section', { className: 'rc-card rc-span', 'aria-label': 'What Ruby should bring up', 'data-rc': 'topics', 'data-mode': lists ? 'lists' : 'text' },
      e('h2', null, 'What Ruby should bring up'),
      lists ? e('div', { className: 'rc-b-topics' },
        list('tell', 'Tell me about', 'Add a topic to tell me about'),
        list('never', 'Never tell me about', 'Add a topic to never tell me about')) : null,
      lists ? e('h3', null, 'Anything else Ruby should know') : null,
      lists ? e('textarea', { className: 'rc-b-else', 'aria-label': 'Anything else Ruby should know', placeholder: 'For example: mornings are for deep work, save small stuff for after lunch.',
        value: m.extra, disabled: frozen, onChange: (ev) => edit({ extra: ev.target.value }) }) : null,
      lists ? null : e('p', { className: 'rc-muted', 'data-rc': 'topics-plain' }, 'These notes are written in their own way, so they are shown as plain text. Ruby reads them just as they are.'),
      !lists && s.too_long ? e('div', { className: 'rc-msg rc-b-msg', 'data-tone': 'warn', 'data-rc': 'topics-long' }, `The page has ${s.chars} characters; only the first ${s.max_chars} are shown and a save keeps only what is here.`) : null,
      lists ? null : e('textarea', { 'aria-label': 'What Ruby should bring up, as plain text', maxLength: max, value: text, disabled: frozen, onChange: (ev) => change({ text: ev.target.value }) }),
      e('div', { className: 'rc-row' },
        e('button', { type: 'button', 'data-kind': 'primary', 'data-rc': 'topics-save', disabled: busy || !dirty || over, onClick: () => run('steering', { text }, 'steering', B_ASK.steering) }, 'Save these notes'),
        e('button', { type: 'button', 'data-rc': 'topics-undo', disabled: busy || d === null, onClick: () => { if (frozen) return; shownSave.current = saved; setD(null); setAdd({ tell: '', never: '' }) } }, 'Undo my edits'),
        e('span', { className: 'rc-muted', 'data-rc': 'topics-count', 'data-over': String(over) }, over ? `Too long: ${text.length} of ${max} characters. Shorten it to save.` : `${text.length} of ${max} characters`)),
      slot('steering'),
      // Whether Ruby's check-ins use the notes, in one plain line when Ruby says so (in_ruby_prompts). Ruby's own
      // sentence can name a switch and a file, so it is one click away, word for word.
      typeof s.in_ruby_prompts === 'boolean' ? e('p', { className: 'rc-muted', 'data-rc': 'topics-use-plain' },
        s.in_ruby_prompts ? 'Ruby uses these notes in its check-ins and daily messages.' : s.switch === 'on' ? 'Ruby is not using these notes right now.' : 'Ruby is not using these notes yet.') : null,
      bStr(s.mechanism) ? e('details', { className: 'rc-b-more', 'data-rc': 'topics-how' }, e('summary', null, 'How Ruby uses these notes'),
        e('p', { className: 'rc-muted', 'data-rc': 'topics-use' }, s.mechanism)) : null),
    bMutes(s.mutes))
}
// ---- First goal and topics (issue #26): a short, skippable step for a new user. It keeps nothing of its own: a goal and
// its first step go through the goals preview and commit, topics through the notes preview and commit, all after one
// confirm that shows the exact text. It has no route, no job, no permission and no setting. Only "hide the card on
// Home" is remembered, by the Hermes app on this computer (ctx.storage), never by Ruby.
const START_HIDE = 'start.hidden'
const START_EMPTY = { title: '', category: 'other', step: '', tell: '', never: '', zone: null }   // zone null: not chosen, filled in
const START_TOPIC_MAX = 200
const START_CLI = '~/.hermes/hermes-agent/venv/bin/python core/rubyctl.py'
// Issue #3: the time zone. It is asked here only of someone this step treats as new (startIsNew) whose Ruby has never
// saved settings (startZoneInfo). It is filled in with this computer's own zone, and saved after the same confirm
// through the settings preview and commit the Schedule page's hours card uses: Ruby's own starting settings
// (v4DraftFrom) with only hours.timezone changed. No new file, permission or job; a save moves no job, and the step
// says so. An install with saved settings is never asked.
export function startZoneInfo(status, desc) {
  const up = status && status.v4_upgrade
  const fresh = isV4(desc) && !!status && !status.settings && status.settings_state === 'absent' && !status.v4_upgrade_refused && !!up && up.schema === SCHEMA_V4
  return { fresh, running: isV4(desc) ? v4Zone(status, desc) || null : null }
}
// This computer's zone under its current IANA name, when Ruby's zone list offers it (ICU still reports some zones by
// their old names, such as Asia/Calcutta). -> { zone, raw, why: null | 'unread' | 'unsupported' }
export function startComputerZone(read = () => Intl.DateTimeFormat().resolvedOptions().timeZone) {
  let raw = null
  try { raw = read() } catch { raw = null }
  if (typeof raw !== 'string' || !raw || raw === 'Etc/Unknown') return { zone: null, raw: null, why: 'unread' }
  const name = ZONE_RENAMED[raw] || raw
  return hoursZones().includes(name) ? { zone: name, raw, why: null } : { zone: null, raw, why: 'unsupported' }
}
const startZoneSaid = (c, running) => {
  const until = `Until you save one, Ruby uses ${aZoneName(running || 'America/New_York')} time.`
  if (c.zone) return `Filled in with this computer\u2019s time zone. Change it if Ruby should use another one. ${until}`
  if (c.why === 'unsupported') return `This computer\u2019s time zone (${c.raw}) is not one Ruby can use, so nothing is filled in. Choose yours from the list. ${until}`
  return `Ruby Controls could not read this computer\u2019s time zone, so nothing is filled in. Choose yours from the list. ${until}`
}
const START_ZONE_ELSEWHERE = 'Ruby\u2019s settings were saved from somewhere else in the meantime, so the time zone is left as it is. You can change it under Schedule.'
const START_ZONE_UNCONFIRMED = 'Ruby did not confirm the time zone in her check, so it can\u2019t be saved here.'
const START_ZONE_CODE = { 'invalid:hours_timezone': 'Ruby cannot use that time zone. Choose another one.', stale_revision: START_ZONE_ELSEWHERE }
// A save moves no job: Ruby's evening summary and overnight jobs keep the zone they were set up on until the operator
// runs reschedule (as the hours card says too).
const startJobsNote = (zone, running) => e('p', { className: 'rc-muted', 'data-rc': 'start-zone-jobs' },
  `Ruby\u2019s hours and check-ins use ${aZoneName(zone)} time from her next check-in. Her evening summary and overnight jobs keep ${aZoneName(running || 'America/New_York')} time until the person who set Ruby up runs this in a terminal, in the folder of Ruby\u2019s checkout: `,
  e('code', null, `${START_CLI} reschedule`), ' (on Windows or in Docker, see the user guide)')
const startHidden = (ctx) => { try { return !!(ctx.storage && ctx.storage.get(START_HIDE, false)) } catch { return false } }
const startHide = (ctx) => { try { if (ctx.storage) ctx.storage.set(START_HIDE, true) } catch { /* the card is offered again next time */ } }
// Offered on Home only to someone who has never had a goal or a notes page (a Ruby with no store yet has had neither).
export function startIsNew(st) {
  const g = st && st.goals; const s = st && st.steering
  const none = !!g && (g.ok ? g.goals.length === 0 && g.revision === 0 : g.code === 'no_store')
  return none && !!s && s.ok === true && s.exists === false
}
// The notes page as the two lists, or null when it is written in its own way: then this step never touches it. A page
// Ruby's save would tidy (trailing blank lines) counts as its own way too, so what is there stays byte for byte.
export function startLists(s) {
  if (!s || !s.ok || s.too_long || typeof s.text !== 'string') return null
  const m = topicsParse(s.text)
  return m && !s.text.includes('\r') && (s.text === '' || s.text === `${s.text.trimEnd()}\n`) ? m : null
}
// -> { text, add } (the whole page with the new topics at the end of their lists), or { error }.
export function startTopics(s, { tell, never }, max) {
  const m = startLists(s)
  if (!m) return { error: s && s.ok ? 'Your notes are written in their own way, so this step leaves them alone. Add the topic under Style.' : 'Ruby did not report on your notes, so the topics can\u2019t be saved right now.' }
  const same = (a, b) => a.toLowerCase() === b.toLowerCase()
  const want = { tell: topicClean(tell), never: topicClean(never) }
  if (want.tell && want.never && same(want.tell, want.never)) return { error: 'The same topic can\u2019t be both mentioned and left alone. Change one of them.' }
  const add = {}
  for (const [k, other] of [['tell', 'never'], ['never', 'tell']]) {
    if (!want[k]) continue
    if (m[other].some((t) => same(t, want[k]))) return { error: `\u201c${want[k]}\u201d is already under \u201c${other === 'tell' ? 'Tell me about' : 'Never tell me about'}\u201d. Change it under Style, or choose another topic.` }
    if (!m[k].some((t) => same(t, want[k]))) add[k] = want[k]
  }
  const text = topicsText({ tell: add.tell ? [...m.tell, add.tell] : m.tell, never: add.never ? [...m.never, add.never] : m.never, extra: m.extra })
  if (text.length > max) return { error: 'Your notes are full. Shorten them under Style first.' }
  return { text, add }
}
const START_PART = { zone: 'your time zone', goal: 'your goal', step: 'the first step', topics: 'the topics' }
const startAnd = (xs) => (xs.length < 2 ? xs.join('') : `${xs.slice(0, -1).join(', ')} and ${xs[xs.length - 1]}`)
const startCap = (t) => t[0].toUpperCase() + t.slice(1)
// Why one part was refused, without a "Nothing was changed": other parts of the same save may have been kept.
const startWhy = (x, key = null) => {
  const t = x && ((key === 'zone' && (START_ZONE_CODE[x.code] || A_REFUSAL[x.code])) || V5_CODE_TEXT[x.code])
  return t ? t.replace(/\s*Nothing was changed(; try again)?\./, '').trim() : null
}
// What the page says after a save that did not finish. parts: [{ key, state: 'saved' | 'no' | 'unsure', why }]
export function startOutcome(parts) {
  const of = (state) => parts.filter((p) => p.state === state).map((p) => START_PART[p.key])
  const was = (xs, not = '') => `${startCap(startAnd(xs))} ${xs.length > 1 || xs[0] === START_PART.topics ? 'were' : 'was'}${not}`
  const saved = of('saved'); const no = of('no'); const unsure = of('unsure')
  const out = []
  if (saved.length) out.push(`${was(saved)} saved.`)
  if (no.length) out.push(saved.length || unsure.length ? `${was(no, ' not')} saved.` : 'Nothing was saved.')
  if (unsure.length) out.push(`Ruby did not confirm ${startAnd(unsure)}.`)
  const why = [...new Set(parts.map((p) => p.why).filter(Boolean))]
  out.push(...why)
  out.push(unsure.length ? 'Try again checks what was saved first, so nothing is saved twice.' : saved.length ? 'Try again to save only what is missing.' : 'You can try again.')
  return out.join(' ')
}

// The step's state belongs to the plugin (one per ctx), not to the page: a confirmed save finishes, and its outcome and
// any unsaved text are still there, when the user goes to another place or leaves Ruby Controls and comes back.
const START_CLOSED = { phase: 'closed', form: START_EMPTY, review: null, error: null, note: null, busy: false }
const startStores = new WeakMap()
function startStore(ctx) {
  let q = startStores.get(ctx)
  if (!q) {
    // flight: 'check' | 'save' while one runs. run: a newer one drops an older check's answer. moved: the user changed
    // the screen, so its heading takes focus. shown: the card is on screen.
    q = { s: { ...START_CLOSED, hidden: startHidden(ctx) }, subs: new Set(), flight: false, run: 0, epoch: null, profile: null, moved: false, shown: false }
    q.set = (patch) => { q.s = { ...q.s, ...patch }; q.subs.forEach((f) => f()) }
    startStores.set(ctx, q)
  }
  return q
}
// A save that kept (or may have kept) only part of what was confirmed.
const startCut = (r) => !!r && r.parts.some((p) => p.state !== 'no') && r.parts.some((p) => p.state !== 'saved')
const startEpoch = () => (typeof gatewayActivationEpoch === 'function' ? gatewayActivationEpoch() : 0)

function useStart({ ctx, v5, profile, zinfo = null, reload }) {
  const q = startStore(ctx)
  const [, draw] = useState(0)
  useEffect(() => { const f = () => draw((n) => n + 1); q.subs.add(f); f(); return () => { q.subs.delete(f) } }, [q])
  const st = v5 && !v5.off ? v5.st : null
  const desc = v5 && !v5.off ? v5.desc : null
  const stale = !!(v5 && v5.stale)
  const { phase, form, review, hidden } = q.s
  const goalOk = !!(st && st.goals && st.goals.ok && st.goals.writable)
  const topicsOk = !!(st && startLists(st.steering))
  const zoneAsk = !!(zinfo && zinfo.fresh === true && st && startIsNew(st))
  const computer = startComputerZone()
  const zoneVal = form.zone === null || form.zone === undefined ? computer.zone || '' : form.zone
  // Another profile starts clean. A save on its way stops before its next write and keeps its outcome to show later.
  useEffect(() => {
    if (q.profile !== null && q.profile !== profile && q.flight !== 'save' && q.s.phase !== 'failed' && !startCut(q.s.review)) { q.run += 1; q.flight = false; q.set({ ...START_CLOSED }) }
    q.profile = profile
  }, [q, profile])
  const preview = (kind, body) => ctx.rest(`/${kind}/preview`, { method: 'POST', body: { target_profile: TARGET, ...body } })
  const refused = (x) => ({ code: x && x.code ? String(x.code) : null, text: (x && V5_CODE_TEXT[x.code]) || B_REFUSED })
  const go = (patch) => { q.moved = true; q.set(patch) }
  const reset = (patch) => { q.run += 1; q.flight = false; go({ ...START_CLOSED, ...patch }) }
  // After a save the form holds only what was left out of it; closed otherwise means an empty form.
  const open = () => { if (!q.flight && (phase === 'closed' || phase === 'done')) go({ ...START_CLOSED, form, phase: 'form' }) }
  const close = () => { if (!q.flight) reset(phase === 'done' ? { form } : {}) }
  const skip = () => { if (q.flight !== 'save') { startHide(ctx); reset({ hidden: true, note: 'skipped' }) } }
  const back = () => { if (!q.flight) go({ review: null, error: null, phase: 'form' }) }
  const change = (k, v) => { if (!q.flight) q.set({ form: { ...q.s.form, [k]: v }, error: null }) }
  // What can be saved right now: text in a part Ruby cannot take at the moment stays on the form and is left out.
  const text = { title: goalOk ? topicClean(form.title) : null, step: goalOk ? topicClean(form.step) : null, tell: topicsOk ? topicClean(form.tell) : null, never: topicsOk ? topicClean(form.never) : null,
    zone: zoneAsk && zoneVal ? zoneVal : null }
  const stepAlone = !!text.step && !text.title
  const can = !q.s.busy && !stale && !stepAlone && !!(text.zone || text.title || text.tell || text.never)
  // The time zone: the settings Ruby has now, and the document the hours card would save from them with only the zone
  // changed. -> { settings, base } while nothing was ever saved, else { had: the saved zone or null }.
  const zoneDoc = async (zone) => {
    const r = await ctx.rest('/state')
    if (!(r && r.scope && r.scope.state === 'ruby' && r.describe && r.status)) throw new Error('unreachable')
    const s = r.status
    if (!startZoneInfo(s, r.describe).fresh) return { had: s.settings && s.settings.schema === SCHEMA_V4 && s.settings.hours ? s.settings.hours.timezone : null }
    const d = v4DraftFrom(s, r.describe)
    d.hours.timezone = zone
    return { settings: v4SettingsFromDraft(d, Date.now(), null), base: typeof s.revision === 'number' ? s.revision : 0 }
  }
  // Ruby's check of that document (nothing is written): null unless it confirms the very zone and changes no permission.
  const zonePreview = async (doc) => {
    const pv = await ctx.rest('/preview', { method: 'POST', body: { target_profile: TARGET, base_revision: doc.base, settings: doc.settings } })
    return pv && !aUnconfirmed(pv) && pv.normalized && pv.normalized.hours && pv.normalized.hours.timezone === doc.settings.hours.timezone ? pv : null
  }
  // Ask Ruby to check the text (nothing is written) and show exactly what she would keep.
  const check = async () => {
    if (q.flight || !can) return
    q.flight = 'check'
    const n = ++q.run
    q.epoch = startEpoch()
    q.set({ busy: true, error: null })
    const left = { ...form, ...(text.title ? { title: '', category: 'other', step: '' } : {}), ...(topicsOk ? { tell: '', never: '' } : {}) }
    const fail = (x) => { if (n === q.run) { q.flight = false; q.set({ busy: false, error: x }) } }
    try {
      const next = { zone: null, running: null, goal: null, step: null, topics: null, before: [], slug: null, parts: [], left }
      if (text.zone) {
        try {
          const doc = await zoneDoc(text.zone)
          if (!doc.settings) return fail({ text: START_ZONE_ELSEWHERE })
          if (!(await zonePreview(doc))) return fail({ text: START_ZONE_UNCONFIRMED })
        } catch (err) {
          const x = parseRestError(err)
          return fail({ code: x && x.code ? String(x.code) : null, text: (x && (START_ZONE_CODE[x.code] || A_REFUSAL[x.code])) || B_REFUSED })
        }
        next.zone = text.zone
        next.running = zinfo.running
        next.parts.push({ key: 'zone', state: 'no' })
      }
      if (text.title) {
        if (startHas(st.goals, text.title)) return fail({ text: START_HAS })
        // The step can only be added to a goal that exists, so Ruby checks its words here as this goal's "why" (the same
        // rules for text; a preview, never saved) and it is shown the way she would keep it.
        const pv = await preview('goals', opBody('create', { title: text.title, category: form.category, why: text.step }))
        if (!previewPlainOk(pv, 'goals') || !pv.normalized || (text.step && !bStr(pv.normalized.why))) return fail(refused(pv))
        next.goal = { title: pv.normalized.title, category: pv.normalized.category }
        next.before = st.goals.goals.map((g) => g.slug)
        next.parts.push({ key: 'goal', state: 'no' })
        if (text.step) { next.step = pv.normalized.why; next.parts.push({ key: 'step', state: 'no' }) }
      }
      if (text.tell || text.never) {
        const t = startTopics(st.steering, text, desc.steering.max_chars)
        if (t.error) return fail({ text: t.error })
        if (t.add.tell || t.add.never) {
          const pv = await preview('steering', { text: t.text })
          if (!previewPlainOk(pv, 'steering') || pv.normalized !== t.text) return fail(refused(pv))
          next.topics = t.add
          next.parts.push({ key: 'topics', state: 'no' })
        }
      }
      if (n !== q.run) return undefined
      if (!next.parts.length) return fail({ text: 'Ruby already has this. There is nothing to save.' })
      q.flight = false
      go({ busy: false, review: next, phase: 'review' })
      q.moved = q.shown
    } catch (err) { return fail(refused(parseRestError(err))) }
    return undefined
  }
  const fresh = async () => {
    const r = await ctx.rest('/v5/state')
    if (!(r && r.v5 && r.v5.ok)) throw new Error('unreachable')
    return r.v5.status
  }
  // Each part: a fresh preview that must say exactly what was confirmed, then a look at what Ruby holds NOW, then the
  // commit. The commit carries the base of that preview, so if anything lands after the look (an earlier try whose
  // answer was lost, another window), Ruby refuses it as stale instead of keeping the same thing twice.
  // -> null when Ruby has it, else { code, why }.
  const write = {
    zone: async (r, send) => {
      const doc = await zoneDoc(r.zone)
      if (!doc.settings) return doc.had === r.zone ? null : { why: START_ZONE_ELSEWHERE }   // Ruby has it: an earlier try landed
      const pv = await zonePreview(doc)
      if (!pv) return { why: START_ZONE_UNCONFIRMED }
      await send('settings', pv, doc)
      return null
    },
    goal: async (r, send) => {
      const body = opBody('create', r.goal)
      const pv = await preview('goals', body)
      if (!previewPlainOk(pv, 'goals') || pv.normalized.title !== r.goal.title || pv.normalized.category !== r.goal.category) return pv
      const g = (await fresh()).goals
      if (!g.ok) throw new Error('unreachable')
      const find = (gs) => gs.find((x) => x.title === r.goal.title && x.category === r.goal.category && !r.before.includes(x.slug))
      const hit = find(g.goals)
      if (hit) { r.slug = hit.slug; return null }
      if (startHas(g, r.goal.title)) return { why: START_HAS }
      const got = await send('goals', pv, body)
      const mine = bStr(got.goal) ? { slug: got.goal } : find((await fresh()).goals.goals)
      if (!mine) throw new Error('unreachable')
      r.slug = mine.slug
      return null
    },
    step: async (r, send) => {
      const body = opBody('milestone_add', { goal: r.slug, title: r.step })
      const pv = await preview('goals', body)
      if (!previewPlainOk(pv, 'goals') || pv.normalized.title !== r.step || pv.normalized.goal !== r.slug) return pv
      const g = (await ctx.rest('/goals/show', { method: 'POST', body: { target_profile: TARGET, goal: r.slug } })).goal
      if (g.title !== r.goal.title) return { why: 'Ruby has no goal with that name now, so the step has nowhere to go.' }
      if (!g.milestones.some((m) => m.title === r.step)) await send('goals', pv, body)
      return null
    },
    topics: async (r, send) => {
      const s = (await fresh()).steering   // the page as it is now: a note added meanwhile stays
      const t = startTopics(s, { tell: r.topics.tell, never: r.topics.never }, r.max)
      if (t.error) return { why: t.error }
      if (!t.add.tell && !t.add.never) return null
      const pv = await preview('steering', { text: t.text })
      if (!previewPlainOk(pv, 'steering') || pv.normalized !== t.text) return pv
      if (pv.base_sha !== s.sha) return { code: 'stale_revision' }
      await send('steering', pv, { text: t.text })
      return null
    }
  }
  const save = async () => {
    if (q.flight || !review || stale || !desc) return
    // Hermes connected again (a profile switch does that too), so this may be another Ruby: nothing more is sent on the
    // old confirm. Before anything was sent the text is checked once more; a save that was cut short shows what is still
    // missing and asks again.
    if (q.epoch !== startEpoch()) {
      if (review.parts.every((p) => p.state === 'no')) go({ phase: 'form', review: null, error: { text: 'Hermes connected again since Ruby checked this. Your text is kept; check it once more.' } })
      else {
        q.epoch = startEpoch()
        const again = phase === 'review'   // already asking: say why the press did nothing, and leave focus where it is
        ;(again ? q.set : go)({ phase: 'review', error: { text: again ? 'Hermes connected again, so nothing was sent. Select \u201cYes, save this\u201d once more.' : 'Hermes connected again before Ruby confirmed everything. This is what she has not confirmed yet. Confirm it to save it to the Ruby you are connected to now; what is already there is not saved twice.' } })
      }
      return
    }
    q.flight = 'save'
    go({ busy: true, phase: 'saving', error: null })
    const r = { ...review, max: desc.steering.max_chars, parts: review.parts.map((p) => ({ ...p })) }
    const here = () => host.state.profile.get() === TARGET && q.epoch === startEpoch()
    let code = null
    for (const p of r.parts) {
      if (p.state === 'saved') continue
      p.why = null
      const no = p.state === 'unsure' ? 'unsure' : 'no'   // a refusal now says nothing about an earlier try that got no answer
      if (!here() || (p.key === 'step' && !r.slug)) continue
      let sent = false
      const send = (kind, pv, body) => {
        if (!here()) throw new Error('left')
        sent = true
        if (kind === 'settings') return ctx.rest('/commit', { method: 'POST', body: { target_profile: TARGET, intent: pv.intent, base_revision: body.base, digest: pv.digest, settings: body.settings } })
        const base = kind === 'goals' ? { base_revision: pv.base_revision } : { base_sha: pv.base_sha }
        return ctx.rest(`/${kind}/commit`, { method: 'POST', body: { target_profile: TARGET, intent: pv.intent, digest: pv.digest, ...base, ...body } })
      }
      try {
        const bad = await write[p.key](r, send)
        p.state = bad ? no : 'saved'
        if (bad) { p.why = bad.why || startWhy(bad, p.key); code = code || bad.code || null }
      } catch (err) {
        const x = parseRestError(err)
        code = code || x.code
        // Only a refusal Ruby gave (a 4xx with a code) means "not saved". No answer, or a failure on the way, does not.
        const refusal = x.status >= 400 && x.status < 500 && bStr(x.code)
        p.state = sent && !refusal ? 'unsure' : no
        if (refusal) p.why = startWhy(x, p.key)
      }
    }
    await reload()
    q.flight = false
    q.moved = q.shown
    if (r.parts.every((p) => p.state === 'saved')) { startHide(ctx); q.set({ busy: false, review: r, hidden: true, phase: 'done', form: r.left }); return }
    q.set({ busy: false, review: r, error: { text: startOutcome(r.parts), code }, phase: 'failed' })
  }
  return { ...q.s, q, desc, st, stale, goalOk, topicsOk, stepAlone, can, open, close, skip, change, check, save, back,
    zoneAsk, computer, zoneVal, running: zinfo ? zinfo.running : null,
    offer: !!st && !hidden && phase === 'closed' && startIsNew(st) }
}
const START_HAS = 'You already have this goal. Open Goals & routines to change it or add a step.'
const startHas = (g, title) => g.goals.some((x) => x.status === 'active' && x.title.toLowerCase() === title.toLowerCase())

const startWrap = (...kids) => e('div', { className: 'rc', role: 'region', 'aria-label': 'First goal and topics' }, ...kids)
const START_SKIPPED = 'Skipped. Nothing was changed. You can open this again from Setup.'
// Focus goes to what replaced the pressed button, once, and only after a press here: opening a place never takes it.
function useStartFocus(q, key) {
  const ref = useRef(null)
  useEffect(() => { if (q.moved && ref.current) { q.moved = false; ref.current.focus() } }, [q, key])
  return ref
}
function StartHome({ start, go }) {
  const said = useStartFocus(start.q, String(start.note))
  if (start.offer) {
    return startWrap(e('section', { className: 'rc-card', 'aria-label': 'Give Ruby a starting point', 'data-rc': 'start-offer' },
      e('h2', null, 'Give Ruby a starting point'),
      e('p', null, `Tell Ruby ${start.zoneAsk ? 'your time zone, ' : ''}one goal, one topic to mention and one topic to leave alone. You can leave any of them out.`),
      e('div', { className: 'rc-row' },
        e('button', { type: 'button', 'data-kind': 'primary', 'data-rc': 'start-go', onClick: () => { start.open(); go('setup') } }, 'Get started'),
        e('button', { type: 'button', 'data-rc': 'start-not-now', onClick: start.skip }, 'Not now'))))
  }
  return start.note ? startWrap(e('div', { className: 'rc-msg rc-b-msg', 'data-tone': 'ok', role: 'status', 'data-rc': 'start-skipped', tabIndex: -1, ref: said }, START_SKIPPED)) : null
}

function StartSetup({ start }) {
  const { phase, form, review, error, busy, desc, st, stale, q, goalOk, topicsOk } = start
  const head = useStartFocus(q, phase)
  useEffect(() => { q.shown = true; return () => { q.shown = false } }, [q])
  const h2 = (t) => e('h2', { ref: head, tabIndex: -1 }, t)
  const card = (...kids) => startWrap(e('section', { className: 'rc-card', 'aria-label': 'First goal and topics', 'data-rc': 'start', 'data-phase': phase }, ...kids))
  const problem = error ? e('div', { className: 'rc-msg rc-b-msg', 'data-tone': 'warn', role: 'alert', 'data-rc': 'start-error', 'data-code': error.code || undefined }, error.text) : null
  const say = (key, text, cmd) => e('div', { className: 'rc-msg rc-b-msg', 'data-tone': 'warn', 'data-rc': key, id: `rc-${key}` }, e('span', null, text),
    cmd ? e('p', null, 'To turn that on, run this in a terminal, in the folder of Ruby\u2019s checkout: ', e('code', null, `${START_CLI} ${cmd}`), ' (on Windows or in Docker, see the user guide)') : null)
  const paused = stale ? say('start-stale', 'Ruby Controls could not refresh from Ruby. Your text is kept, and saving is paused until Ruby answers again.') : null
  if (phase === 'closed') {
    return card(h2('First goal and topics'),
      e('p', null, start.zoneAsk ? 'Choose your time zone, and add a goal with its first step, a topic Ruby should mention and a topic she should leave alone.'
        : 'Add a goal with its first step, a topic Ruby should mention and a topic she should leave alone.'),
      start.note ? e('div', { className: 'rc-msg rc-b-msg', 'data-tone': 'ok', role: 'status', 'data-rc': 'start-skipped' }, START_SKIPPED) : null,
      e('div', { className: 'rc-row' }, e('button', { type: 'button', 'data-kind': 'primary', 'data-rc': 'start-open', onClick: start.open }, 'Open')))
  }
  if (phase === 'done') {
    return card(h2('First goal and topics'), e('div', { className: 'rc-msg rc-b-msg', 'data-tone': 'ok', role: 'status', 'data-rc': 'start-saved' }, 'Saved.'),
      review && review.zone ? e('p', null, 'To change these later, open ', e('strong', null, 'Goals & routines'), ' for the goal, ', e('strong', null, 'Style'), ' for the topics, or ', e('strong', null, 'Schedule'), ' for the time zone.')
        : e('p', null, 'To change these later, open ', e('strong', null, 'Goals & routines'), ' for the goal, or ', e('strong', null, 'Style'), ' for the topics.'),
      review && review.zone && review.zone !== review.running ? startJobsNote(review.zone, review.running) : null,
      ['title', 'step', 'tell', 'never'].some((k) => topicClean(form[k])) ? e('p', { className: 'rc-muted', 'data-rc': 'start-left' }, 'Text that couldn\u2019t be saved is still in the form for now.') : null,
      e('div', { className: 'rc-row' }, e('button', { type: 'button', 'data-rc': 'start-close', onClick: start.close }, 'Close')))
  }
  if (phase === 'failed') {
    const some = review.parts.some((p) => p.state !== 'no')
    return card(h2('First goal and topics'), problem, paused,
      e('div', { className: 'rc-row' }, e('button', { type: 'button', 'data-kind': 'primary', 'data-rc': 'start-retry', disabled: busy || stale, onClick: start.save }, 'Try again'),
        some ? null : e('button', { type: 'button', 'data-rc': 'start-back', onClick: start.back }, 'Go back'),
        e('button', { type: 'button', 'data-rc': 'start-close', onClick: start.close }, 'Close')))
  }
  if (phase === 'review' || phase === 'saving') {
    const t = review.topics || {}
    const left = (k) => review.parts.some((p) => p.key === k && p.state !== 'saved')
    const some = startCut(review)   // part of it is (or may be) saved: no way back to the form, and no "nothing was changed"
    const rows = [left('zone') ? ['Time zone', review.zone] : null, left('goal') ? ['Goal', `${review.goal.title} (${bCap(review.goal.category)})`] : null, left('step') ? [left('goal') ? 'First step' : `First step for \u201c${review.goal.title}\u201d`, review.step] : null,
      left('topics') && t.tell ? ['Tell me about', t.tell] : null, left('topics') && t.never ? ['Never tell me about', t.never] : null].filter(Boolean)
    return card(h2('Save this?'), e('p', null, 'This is the exact text Ruby will keep.'),
      e('dl', { className: 'rc-start-list', 'data-rc': 'start-list' }, ...rows.map(([k, v]) => e('div', { key: k }, e('dt', null, k), e('dd', null, v)))),
      left('zone') && review.zone !== review.running ? startJobsNote(review.zone, review.running) : null,
      e('p', { className: 'rc-muted' }, 'Goals and topics you already have stay as they are. The topics guide what Ruby says; they don\u2019t block a subject completely. Ruby uses the goal in day planning and the Morning summary routine, if you have them on.'),
      e('p', { className: 'rc-muted' }, 'Saving gives Ruby no new permissions, starts no jobs, changes no message limits and sends nothing.'),
      problem, paused,
      e('div', { className: 'rc-row' },
        e('button', { type: 'button', 'data-kind': 'primary', 'data-rc': 'start-save', disabled: busy || stale, onClick: start.save }, 'Yes, save this'),
        some ? e('button', { type: 'button', 'data-rc': 'start-close', disabled: busy, onClick: start.close }, 'Close') : e('button', { type: 'button', 'data-rc': 'start-back', disabled: busy, onClick: start.back }, 'Go back'),
        some ? null : e('button', { type: 'button', 'data-rc': 'start-skip', disabled: busy, onClick: start.skip }, 'Skip')))
  }
  const g = st ? st.goals : null
  const s = st ? st.steering : null
  const goalNote = goalOk ? null : g && g.ok ? say('start-goals-off', 'Goals are turned off in Ruby, so a goal can\u2019t be saved here yet. You can still add topics.', 'goals on')
    : g && (g.code === 'no_store' || g.code === 'goals_config') ? say('start-goals-off', 'Ruby isn\u2019t ready to keep goals, so a goal can\u2019t be saved here yet. You can still add topics.', 'goals on')
      : say('start-goals-off', 'Ruby did not report on your goals, so a goal can\u2019t be saved here right now.')
  const topicNote = !topicsOk ? say('start-notes-own', startTopics(s, form, 0).error)
    : s.switch === undefined || s.switch === 'on' ? null : say('start-notes-off', 'Ruby\u2019s check-ins aren\u2019t using your topics yet. You can save them now, but they have no effect on check-ins until that is turned on.', 'notes on')
  const f = (k) => {
    const topic = k === 'tell' || k === 'never'
    return { value: form[k], disabled: busy || !(topic ? topicsOk : goalOk), 'aria-describedby': (topic ? topicNote && topicNote.props.id : goalNote && goalNote.props.id) || undefined,
      onChange: (ev) => start.change(k, ev.target.value), onKeyDown: k === 'category' ? undefined : bEnter(start.check) }
  }
  const cats = desc ? ['other', ...desc.goals.categories.filter((k) => k !== 'other')] : ['other']
  // Issue #3: the time zone first, filled in with this computer's zone; blank when it cannot be read or used.
  const zone = start.zoneAsk ? e(React.Fragment, null,
    e('h3', null, 'Your time zone'),
    e('label', { htmlFor: 'rc-s-zone' }, 'Which time zone are you in?'),
    e('select', { id: 'rc-s-zone', value: start.zoneVal, disabled: busy, 'aria-describedby': 'rc-start-zone-note', onChange: (ev) => start.change('zone', ev.target.value) },
      e('option', { value: '' }, 'Choose a time zone'), ...hoursZones(start.zoneVal || null).map((z) => e('option', { key: z, value: z }, z))),
    e('p', { className: 'rc-muted', 'data-rc': 'start-zone-note', id: 'rc-start-zone-note' }, startZoneSaid(start.computer, start.running))) : null
  return card(h2('Give Ruby a starting point'),
    e('p', null, 'Fill in what you like and leave the rest blank. Nothing is saved until you confirm it on the next screen.'),
    paused, zone, goalNote,
    e('h3', null, 'A goal'),
    e('div', { className: 'rc-start-two' },
      e('div', null, e('label', { htmlFor: 'rc-s-title' }, 'What do you want to achieve?'), e('input', { id: 'rc-s-title', maxLength: desc ? desc.goals.title_max : 120, placeholder: 'For example: read one book a month', ...f('title') })),
      e('div', null, e('label', { htmlFor: 'rc-s-cat' }, 'What is it about?'), e('select', { id: 'rc-s-cat', ...f('category') }, ...cats.map((k) => e('option', { key: k, value: k }, bCap(k)))))),
    e('label', { htmlFor: 'rc-s-step' }, 'What is the first step?'),
    e('input', { id: 'rc-s-step', maxLength: desc ? desc.goals.milestone_max : 160, placeholder: 'For example: choose the first book', ...f('step') }),
    start.stepAlone ? e('p', { className: 'rc-muted', role: 'status', 'data-rc': 'start-step-alone' }, 'A first step needs a goal. Add the goal, or clear the step.') : null,
    e('h3', null, 'Topics'), topicNote,
    e('label', { htmlFor: 'rc-s-tell' }, 'What should Ruby mention?'), e('input', { id: 'rc-s-tell', maxLength: START_TOPIC_MAX, placeholder: 'For example: birthdays coming up', ...f('tell') }),
    e('label', { htmlFor: 'rc-s-never' }, 'What should Ruby leave alone?'), e('input', { id: 'rc-s-never', maxLength: START_TOPIC_MAX, placeholder: 'For example: sports scores', ...f('never') }),
    problem,
    e('div', { className: 'rc-row' },
      e('button', { type: 'button', 'data-kind': 'primary', 'data-rc': 'start-check', disabled: !start.can, onClick: start.check }, 'See what will be saved'),
      e('button', { type: 'button', 'data-rc': 'start-skip', onClick: start.skip }, 'Skip')))
}

// ---- Overnight ideas (issue #27): the review of what Ruby's nightly pass came up with. Ruby builds each sentence (the
// item's title and time plus fixed words) and keeps only the answer. Reaching the bar turns nothing on: it only counts.
// Drawn when Ruby reports the pass as on (GET /prep/state, contract v5-prep). The switch (contract v5-prep-offers) keeps the
// user's choice to be sent one a day; Ruby refuses it below the bar and does the sending. An older Ruby has no switch.
const NIGHT_MS = 300000   // the ideas change once a night and the read goes through two weeks of records: not every poll
const NIGHT_SAVE_MS = 45000   // longer than the backend's own limits, so a save that never answers cannot block the card
const nightInt = (v) => Number.isInteger(v) && v >= 0
const nightCounts = (p) => !!p && !!p.bar && [p.reviewed, p.useful, p.span, p.bar.reviews, p.bar.share, p.bar.days].every(nightInt) && p.useful <= p.reviewed && typeof p.met === 'boolean'
export function nightIdeas(p) {
  if (!nightCounts(p) || p.on !== true || !Array.isArray(p.ideas) || ![p.looked, p.quiet, p.nights, p.found, p.later, p.missed].every(nightInt)) return null
  return p.ideas.every((i) => !!i && Number.isInteger(i.id) && bStr(i.text) && bStr(i.day)) ? p : null
}
const nightShare = (p) => Math.floor((100 * p.useful) / p.reviewed)   // rounded down, so it never shows the bar as reached too early
export function nightCount(p) {
  if (!p.reviewed) return `0 of ${p.bar.reviews} reviewed.`
  return `${p.reviewed < p.bar.reviews ? `${p.reviewed} of ${p.bar.reviews}` : p.reviewed} reviewed. ${p.useful} useful, ${p.reviewed - p.useful} not useful (${nightShare(p)}% useful).`
}
// What still keeps the bar from being met once there are enough reviews (before that, the count says it).
export function nightGap(p) {
  if (p.met || p.reviewed < p.bar.reviews) return null
  const out = []
  if (p.useful * 100 < p.reviewed * p.bar.share) out.push(`Fewer than ${p.bar.share}% are marked useful so far.`)
  if (p.span < p.bar.days) out.push(`The ideas you reviewed span ${p.span} of ${p.bar.days} nights so far.`)
  return out.join(' ') || null
}
// 'Wednesday, December 23' from '2026-12-23' (a plain date, read as written).
export function nightDay(iso) {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(iso)
  return m ? new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3])).toLocaleDateString('en-US', { weekday: 'long', month: 'long', day: 'numeric' }) : iso
}
export function nightEmpty(p) {
  if (p.later) return 'Nothing to review right now. Some ideas may show up here closer to the event.'
  if (p.reviewed && !p.missed) return 'You\u2019ve reviewed them all. New ones can appear after Ruby\u2019s next night run.'
  if (p.reviewed || p.missed || p.found) return 'Nothing to review right now. New ideas can appear after Ruby\u2019s next night run.'
  if (!p.looked) return 'No ideas to review yet. Ruby hasn\u2019t finished a night run in the last two weeks.'
  if (p.looked === p.quiet) return `No ideas to review yet. Ruby looked at ${p.looked} of the last ${p.nights} nights, and nothing was coming up.`
  return `No ideas to review yet. Ruby looked at ${p.looked} of the last ${p.nights} nights and found nothing she could back up with enough evidence.`
}
// #37 "Today's tasks" (contract v5-dayplan-picks): the undated tasks Ruby saw at her last check of your task list
// (a list without due dates, such as Kanban). Ticked ones go into today's plan; a pick ends with the day. The page
// reads no task list and changes nothing in one. An older Ruby names no addendum: the card is not drawn.
export function picksOf(r) {
  if (!r || r.ok !== true || r.kind !== 'dayplan_picks' || !/^\d{4}-\d{2}-\d{2}$/.test(String(r.date)) || !Number.isInteger(r.max) || !Array.isArray(r.tasks)) return null
  const ok = r.tasks.every((t) => !!t && bStr(t.ref) && typeof t.title === 'string' && typeof t.picked === 'boolean')
  return ok ? { date: r.date, max: r.max, tasks: r.tasks.map((t) => ({ ref: t.ref, title: t.title, picked: t.picked })) } : null
}
// #45: no credentials cross this component. Every action is reviewed then confirmed with a single-use intent.
export function CalendarSetup({ ctx }) {
  const [v, setV] = useState(null)
  const [choices, setChoices] = useState([])
  const [zone, setZone] = useState('UTC')
  const [review, setReview] = useState(null)
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState(null)
  const [canDelete, setCanDelete] = useState(false)
  const live = useRef(true)
  const load = useCallback(async () => {
    try {
      const r = await ctx.rest('/calendar/state')
      if (live.current) setV(r && r.ok === true && r.kind === 'calendar' && typeof r.installed === 'boolean' ? r : null)
    } catch (_e) { if (live.current) setV(null) }
  }, [ctx])
  useEffect(() => { live.current = true; load(); return () => { live.current = false } }, [load])
  const prepare = async (op) => {
    if (busy) return
    setBusy(true); setMsg(null); setReview(null)
    try {
      const r = await ctx.rest('/calendar/preview', { method: 'POST', body: { target_profile: TARGET, op } })
      if (live.current) {
        if (r && r.ok === true && typeof r.intent === 'string' && r.review && typeof r.review.message === 'string') setReview({ op, ...r })
        else setMsg('Ruby could not confirm the review. Nothing is shown as changed.')
      }
    } catch (_e) { if (live.current) setMsg('Ruby could not confirm the review. Nothing is shown as changed.') }
    if (live.current) setBusy(false)
  }
  const commit = async () => {
    if (busy || !review) return
    setBusy(true)
    try {
      const r = await ctx.rest('/calendar/commit', { method: 'POST', body: { target_profile: TARGET, op: review.op, intent: review.intent } })
      if (!live.current) return
      if (!r || r.ok !== true || !r.result || typeof r.result !== 'object') setMsg('Ruby could not confirm the result. Check before trying again.')
      else {
        const p = r.result
        if (Array.isArray(p.choices)) setChoices(p.choices.filter((c) => c && c.choice === 1 && typeof c.name === 'string'))
        if (review.op.action === 'create' && p.choice === 1) setChoices([{ choice: 1, name: p.name || 'Ruby' }])
        if (review.op.action === 'remove_all') {
          setCanDelete(p.can_delete === true)
          setMsg(`Removed ${p.removed} Ruby blocks (confirmed). ${p.refused} left in place; ${p.unconfirmed} could not be confirmed.`)
        } else setMsg(p.message || (p.deleted === true ? 'The empty Ruby-created calendar was deleted (confirmed).' : 'Ruby confirmed this step.'))
        await load()
      }
    } catch (_e) { if (live.current) setMsg('Ruby could not confirm the result. Check before trying again.') }
    if (live.current) { setReview(null); setBusy(false) }
  }
  if (!v) return null // old Ruby: no card and no new ability
  const button = (label, op) => e('button', { key: label, type: 'button', disabled: busy || !!review, onClick: () => prepare(op) }, label)
  const changed = review && Array.isArray(review.review.changed) ? review.review.changed : []
  return e('section', { className: 'rc-card', 'data-rc': 'calendar-setup', 'aria-label': 'Ruby calendar setup' },
    e('h2', null, 'Ruby calendar'), e('p', { role: 'status' }, v.message),
    e('p', null, v.access), e('p', { className: 'rc-muted' }, 'Optional and separate from ruby-hands. No task token is shared. Tested against a stand-in for Google, not a real account.'),
    v.supported === false ? null : !v.installed ? button('Install optional calendar profile', { action: 'install' }) : e('div', null,
      e('p', null, 'Google sign-in stays in your terminal. Set GOOGLE_CLIENT_SECRET to your desktop client file, then run:'),
      e('pre', null, v.oauth_command), e('p', null, v.oauth_next),
      button('Check Google sign-in', { action: 'check_google' }),
      e('label', null, 'Calendar time zone ', e('input', { value: zone, disabled: busy || !!review, onChange: (ev) => { if (!busy && !review) setZone(ev.target.value) } })),
      button('Make Ruby calendar', { action: 'create', zone }), button('List Ruby calendars by name', { action: 'choices' }),
      choices.length ? e('div', { role: 'group', 'aria-label': 'Ruby calendars' }, ...choices.map((c) => button(`Choose ${c.name}`, { action: 'select', choice: c.choice, zone }))) : null,
      e('p', null, v.enabled ? 'Poll job is on. Blocks still need your exact go reply.' : 'Poll job is off.'),
      button(v.enabled ? 'Turn poll job off' : 'Turn poll job on', { action: v.enabled ? 'off' : 'on' }),
      button('Review removal of every Ruby block', { action: 'remove_all', include_changed: false }),
      canDelete ? button('Delete the empty Ruby-created calendar', { action: 'delete_calendar' }) : null,
      button('Upgrade calendar profile', { action: 'upgrade' }), button('Uninstall calendar profile (keep Google calendar)', { action: 'uninstall' })),
    review ? e('div', { role: 'group', 'aria-label': 'Confirm calendar change' },
      e('p', null, review.review.message), e('p', null, review.review.access),
      review.op.action === 'remove_all' ? e('p', null, `Reviewed count: ${review.review.count}. ${review.op.include_changed ? 'Including the edited or uncertain owned blocks listed here.' : 'Edited or uncertain owned blocks are not included in this first choice.'}`) : null,
      changed.length ? e('ul', null, ...changed.map((id) => e('li', { key: id }, id))) : null,
      changed.length && !review.op.include_changed ? e('button', { type: 'button', disabled: busy, onClick: () => prepare({ action: 'remove_all', include_changed: true }) }, 'Review removing edited Ruby blocks too') : null,
      e('button', { type: 'button', disabled: busy, onClick: commit }, 'Confirm calendar change'),
      e('button', { type: 'button', disabled: busy, onClick: () => setReview(null) }, 'Cancel')) : null,
    msg ? e('p', { role: 'status' }, msg) : null)
}

export function DayPicks({ ctx }) {
  const [v, setV] = useState(null)          // picksOf(read) or null (not drawn)
  const [sel, setSel] = useState(null)      // the refs ticked on this visit (null = as Ruby read them)
  const [msg, setMsg] = useState(null)      // { tone, text }
  const [busy, setBusy] = useState(false)
  const live = useRef(true)
  const load = useCallback(async () => {
    try {
      const got = picksOf(await ctx.rest('/dayplan/picks'))
      if (live.current) { setV(got); setSel(null) }
    } catch (_e) { if (live.current) setV(null) }
  }, [ctx])
  useEffect(() => { live.current = true; load(); return () => { live.current = false } }, [load])
  if (!v) return null
  const chosen = sel || v.tasks.filter((t) => t.picked).map((t) => t.ref)
  const flip = (ref) => { setMsg(null); setSel(chosen.includes(ref) ? chosen.filter((r) => r !== ref) : [...chosen, ref]) }
  const save = async () => {
    if (busy) return
    setBusy(true)
    let text = null
    try {
      const r = await ctx.rest('/dayplan/picks', { method: 'POST', body: { target_profile: TARGET, refs: chosen } })
      text = r && r.ok === true && r.saved === true && r.picked === chosen.length ? null : 'Ruby didn\u2019t confirm your choice. Try again.'
    } catch (err) {
      const code = parseRestError(err).code
      text = code === 'not_found' ? 'One of these tasks is no longer in your list, so nothing was saved.' : 'Ruby didn\u2019t confirm your choice. Try again.'
    }
    if (!live.current) return
    setBusy(false)
    setMsg(text ? { tone: 'warn', text } : { tone: 'ok', text: `Saved: ${chosen.length} task${chosen.length === 1 ? '' : 's'} for today\u2019s plan.` })
    if (!text) load()
  }
  const over = chosen.length > v.max
  return e('section', { className: 'rc-card', 'data-rc': 'day-picks', 'aria-labelledby': 'rc-day-picks-h' },
    e('h2', { id: 'rc-day-picks-h' }, 'Today\u2019s tasks'),
    e('p', { className: 'rc-muted' }, 'Tasks without a due date that Ruby saw at her last check. Tick the ones that belong in today\u2019s day plan; your picks end with the day. Ruby changes nothing in your task list here.'),
    v.tasks.length ? e('div', { role: 'group', 'aria-label': 'Tasks for today' }, ...v.tasks.map((t) => e('label', { key: t.ref, className: 'rc-check' },
      e('input', { type: 'checkbox', name: 'pick', value: t.ref, checked: chosen.includes(t.ref), disabled: busy, onChange: () => flip(t.ref) }),
      e('span', null, t.title || 'Untitled task'))))
      : e('p', null, 'No tasks to pick right now. Ruby lists tasks without a due date after her next check of your task list.'),
    v.tasks.length ? e('div', { className: 'rc-row' },
      e('button', { type: 'button', 'data-rc': 'day-picks-save', disabled: busy || over, onClick: save }, 'Save today\u2019s tasks'),
      over ? e('span', { className: 'rc-muted' }, `At most ${v.max} tasks a day.`) : null) : null,
    msg ? e('div', { className: 'rc-msg', 'data-tone': msg.tone, role: msg.tone === 'warn' ? 'alert' : 'status' }, msg.text) : null)
}
// The review's own read and write, kept by the root so Home can count. A read that started before a save ended is
// dropped (it may not know the answer yet); a failed read keeps the last good one, marked stale.
function useNight({ ctx, on, profile }) {
  const [st, setSt] = useState(null)         // { p, offers, stale }
  const [saving, setSaving] = useState(false)   // kept here, so leaving and coming back during a save still locks the card
  const seq = useRef(0)
  const run = useRef({ at: 0, reading: 0, saving: false, stale: false, has: false })
  const load = useCallback(async (poll = false) => {
    const r0 = run.current
    if (host.state.profile.get() !== TARGET || r0.saving || (poll && (r0.reading === seq.current || (!r0.stale && Date.now() - r0.at < NIGHT_MS)))) return
    const n = ++seq.current
    r0.reading = n; r0.at = Date.now()
    try {
      const r = await ctx.rest('/prep/state')
      if (n !== seq.current) return
      const p = r && r.ok === true ? nightIdeas(r.prep) : null
      r0.stale = false; r0.has = !!p
      setSt(p ? { p, offers: r.offers && typeof r.offers.on === 'boolean' ? { on: r.offers.on, practice: r.offers.practice === true, held: r.offers.held } : null } : null)
    } catch (_e) {
      if (n !== seq.current) return
      const x = parseRestError(_e)   // asked again at the next poll, except when waiting does not help (an older Ruby)
      r0.stale = r0.has || !(x.status === 404 || x.status === 501 || x.code === 'contract_mismatch')
      setSt((cur) => (cur ? { ...cur, stale: true } : null))
    } finally { if (r0.reading === n) r0.reading = 0 }
  }, [ctx])
  useEffect(() => {
    seq.current += 1; run.current = { at: 0, reading: 0, saving: false, stale: false, has: false }; setSt(null); setSaving(false)
    if (on) load()
  }, [on, profile, load])
  // One write at a time. good(r): Ruby's reply says exactly what was asked. done(cur, r): the view after it.
  const send = useCallback(async (post, good, done) => {
    const r0 = run.current
    if (r0.saving) return { busy: true }
    r0.saving = true; seq.current += 1; setSaving(true)
    let code = null
    let stop = null
    try {
      const late = new Promise((_, no) => { stop = ctx.setTimeout(() => no(new Error('timeout')), NIGHT_SAVE_MS) })
      const r = await Promise.race([post(), late])
      if (!r || r.ok !== true || r.saved !== true || !good(r) || !nightCounts(r)) code = 'unconfirmed'
      else if (run.current === r0) setSt((cur) => (cur ? done({ ...cur, p: { ...cur.p, reviewed: r.reviewed, useful: r.useful, span: r.span, met: r.met, bar: r.bar } }) : cur))
    } catch (err) { code = parseRestError(err).code || 'unconfirmed' }
    if (typeof stop === 'function') stop()
    r0.saving = false
    if (run.current === r0) setSaving(false)
    if (code || run.current !== r0) load()   // another profile meanwhile: what was read there may not know this answer
    return { code }
  }, [ctx, load])
  const save = useCallback((id, answer) => send(() => ctx.rest('/prep/review', { method: 'POST', body: { target_profile: TARGET, id, answer } }), (r) => r.id === id && r.answer === answer,
    (cur) => ({ ...cur, p: { ...cur.p, ideas: cur.p.ideas.filter((i) => i.id !== id) } })), [ctx, send])
  const choose = useCallback((on) => send(() => ctx.rest('/prep/offers', { method: 'POST', body: { target_profile: TARGET, on } }), (r) => r.on === on, (cur) => ({ ...cur, offers: { ...cur.offers, on, held: null } })), [ctx, send])
  return { p: st && st.p, offers: st && st.offers, stale: !!(st && st.stale), saving, load, save, choose }
}
const NIGHT_FAILED = { not_found: 'Ruby can no longer show this idea, so your answer was not saved.', prep_off: 'Ruby\u2019s overnight pass was turned off, so your answer was not saved.' }
const goneFor = (k) => !!k.failed && (k.failed.code === 'not_found' || k.failed.code === 'prep_off')
// What the switch says under its name. The bar is Ruby's: below it the switch cannot go on, and one that is on sends nothing.
const nightNeeds = (p) => `It needs at least ${p.bar.reviews} reviewed ideas from a span of at least ${p.bar.days} nights, with ${p.bar.share}% marked useful.`
export function nightOffersHint(p, on, practice = false) {
  if (!p.met && !on) return `Not available yet. ${nightNeeds(p)} Even then, it stays off until you turn it on.`
  if (!p.met) return 'Paused: your reviews no longer meet the bar, so Ruby sends none. She starts again if they meet it, unless you turn this off.'
  const does = practice ? 'Ruby writes down at most one a day and sends none while practice mode is on. After that, she sends at most one a day' : 'Ruby sends at most one a day'
  return on ? `${does}, worded like the ideas here, within your usual hours and message limits. She leaves out ideas that touch a \u201cNever tell me about\u201d topic, and still doesn\u2019t prepare anything.`
    : `Off. If you turn it on, ${does}, worded like the ideas here, within your usual hours and message limits. She leaves out ideas that touch a \u201cNever tell me about\u201d topic.`
}
// Why none arrives although the switch is on, as Ruby reported it at one of her checks in the past day.
const NIGHT_HELD = {
  work: 'Ruby held back an idea at a recent check. She also looked at work items that night, so its ideas go by iMessage only, and your messages don\u2019t go by iMessage.',
  source: 'Ruby held back an idea at a recent check, because she couldn\u2019t read one of your connected sources. She tries again at her next check.' }
// ---- About your goals (Ruby's "goal help"): a short list inside the Overnight ideas card, read with GET /goal-notes.
// A fact row is the plain sentence Ruby's code wrote about one goal, with Useful / Not useful. An offer row is Ruby's
// code-written offer of one piece of legwork, with a box for each thing only the user can supply, "Yes, write the
// brief" and "No thanks". The yes is preview -> commit with Ruby's nonce, as a goal change is; then the brief is shown
// with "Copy brief" for the user to paste into the main assistant. Ruby starts nothing. When a result file is in, it is
// drawn as a table under the offer. Everything Ruby or a result file supplies is drawn as text (React text nodes), never
// as HTML. Both parts are off until switched on with rubyctl; while they are off the read lists nothing and nothing is drawn.
const GOAL_NOTES_MAX = 20
const GOAL_RESULT_ROWS = 200
const GOAL_RESULT_COLUMNS = 8
const GOAL_ANSWER_MAX = 200
const GOAL_OFFER_STATES = ['offered', 'accepted', 'brief_ready', 'result_in']
const goalOfferId = (v) => typeof v === 'string' && /^of[0-9a-f]{12}$/.test(v)
const goalSaid = (o) => o.state === 'brief_ready' || o.state === 'result_in'   // the user already said yes: only then is there a brief
// What the page may show of GET /goal-notes: the facts and offers of a part Ruby reports as on, or null when there is nothing.
export function goalNotes(r) {
  if (!r || r.ok !== true || !r.on || !Array.isArray(r.facts) || !Array.isArray(r.offers)) return null
  const facts = r.on.fact !== true ? [] : r.facts.filter((f) => !!f && Number.isInteger(f.id) && f.id > 0 && bStr(f.text)).slice(0, GOAL_NOTES_MAX)
    .map((f) => ({ id: f.id, text: f.text, title: bStr(f.title) ? f.title : null }))
  const offers = r.on.offers !== true ? [] : r.offers.filter((o) => !!o && goalOfferId(o.id) && bStr(o.text) && GOAL_OFFER_STATES.includes(o.state) && Array.isArray(o.needs) && o.needs.length <= 2 && o.needs.every(bStr)).slice(0, GOAL_NOTES_MAX)
    .map((o) => ({ id: o.id, text: o.text, goal: bStr(o.goal) ? o.goal : null, state: o.state, needs: o.needs, result_file: o.result_file === true }))
  return facts.length || offers.length ? { facts, offers } : null
}
// The table the page may draw of GET /goal-offers/result: at most 200 rows and 8 columns, every cell a string; else null.
export function goalResult(r) {
  if (!r || r.ok !== true || !Array.isArray(r.columns) || !Array.isArray(r.rows)) return null
  if (!r.columns.length || r.columns.length > GOAL_RESULT_COLUMNS || r.rows.length > GOAL_RESULT_ROWS) return null
  return [r.columns, ...r.rows].every((row) => Array.isArray(row) && row.length === r.columns.length && row.every((c) => typeof c === 'string')) ? { columns: r.columns, rows: r.rows } : null
}
// Home's count: facts not answered yet, offers waiting for a yes or no, and results that came in and were not opened yet.
export const goalNotesCount = (v) => (v ? v.facts.length + v.offers.filter((o) => o.state === 'offered' || (o.state === 'brief_ready' && o.result_file)).length : 0)
const GOAL_FAILED = { goal_help_off: 'This was switched off in Ruby, so nothing was saved.', not_found: 'Ruby no longer has this, so nothing was saved.', expired: 'This offer has expired.', wrong_state: 'Ruby already has another answer for this offer.',
  needs_missing: 'Fill in every box first.', needs_mismatch: 'Fill in every box first.', needs_refused: 'Ruby can\u2019t put that in a brief. Leave out anything like a password or a code.', work_content: 'Ruby can\u2019t put a protected work item in a brief.', goal_gone: 'The goal this offer was for is closed.',
  write_failed: 'Ruby couldn\u2019t write the brief. Try again.' }
const GOAL_RESULT_FAILED = { result_too_large: 'it is larger than 256 KB', result_too_long: 'it has more than 200 rows', result_too_wide: 'it has more than 8 columns', result_formula: 'a cell looks like a spreadsheet formula', result_binary: 'it is not plain text', result_bad_csv: 'it is not a plain CSV file', result_empty: 'it is empty', result_invalid: 'it is not a plain table' }
const goalFailed = (code) => GOAL_FAILED[code] || 'Ruby didn\u2019t confirm that. Try again.'
// The list's own read and writes, kept by the root so Home can count. A failed read keeps the last good one, marked stale.
function useGoalNotes({ ctx, on, profile }) {
  const [st, setSt] = useState(null)   // { v, stale }
  const [said, setSaid] = useState({})   // rows answered on this visit, by row key: they stay on the card, with the answer, until the card is left
  const seq = useRef(0)
  const run = useRef({ at: 0, reading: 0, stale: false })
  const keep = useCallback((key, row, answer) => setSaid((m) => ({ ...m, [key]: { ...row, answer } })), [])
  const forget = useCallback(() => setSaid((m) => (Object.keys(m).length ? {} : m)), [])
  const load = useCallback(async (poll = false) => {
    const r0 = run.current
    if (host.state.profile.get() !== TARGET || (poll && (r0.reading === seq.current || (!r0.stale && Date.now() - r0.at < NIGHT_MS)))) return
    const n = ++seq.current
    r0.reading = n; r0.at = Date.now()
    try {
      const v = goalNotes(await ctx.rest('/goal-notes'))
      if (n !== seq.current) return
      r0.stale = false
      setSt(v ? { v, stale: false } : null)
    } catch (_e) {
      if (n !== seq.current) return
      const x = parseRestError(_e)   // an older Ruby or an older Controls backend has no such read: nothing is drawn, and it is not asked for again at every poll
      const gone = x.status === 404 || x.status === 501 || x.code === 'contract_mismatch'
      r0.stale = !gone
      setSt((cur) => (cur && !gone ? { ...cur, stale: true } : null))
    } finally { if (r0.reading === n) r0.reading = 0 }
  }, [ctx])
  useEffect(() => {
    seq.current += 1; run.current = { at: 0, reading: 0, stale: false }; setSt(null); setSaid({})
    if (on) load()
  }, [on, profile, load])
  // One request to Ruby; { code } when she refused or did not confirm, else her answer.
  const ask = useCallback(async (path, body, good) => {
    try {
      const r = await ctx.rest(path, body === undefined ? {} : { method: 'POST', body: { target_profile: TARGET, ...body } })
      return r && r.ok === true && good(r) ? { r } : { code: 'unconfirmed' }
    } catch (err) { return { code: parseRestError(err).code || 'unconfirmed' } }
  }, [ctx])
  const review = useCallback((id, useful) => ask('/goal-notes/review', { id, useful }, (r) => r.saved === true && r.id === id && r.useful === useful), [ask])
  const decline = useCallback((id) => ask('/goal-offers/decline', { id }, (r) => r.saved === true && r.id === id && r.state === 'declined'), [ask])
  // The yes: Ruby previews exactly this offer and these answers, and the commit carries her nonce and digest back.
  const accept = useCallback(async (id, needs) => {
    const pv = await ask('/goal-offers/preview', { id, needs }, (r) => bStr(r.intent) && bStr(r.digest))
    if (pv.code) return pv
    return ask('/goal-offers/accept', { id, needs, digest: pv.r.digest, intent: pv.r.intent }, (r) => r.saved === true && r.id === id && bStr(r.brief))
  }, [ask])
  const brief = useCallback((id) => ask(`/goal-offers/brief?id=${encodeURIComponent(id)}`, undefined, (r) => r.id === id && bStr(r.brief)), [ask])
  const result = useCallback((id) => ask(`/goal-offers/result?id=${encodeURIComponent(id)}`, undefined, (r) => r.id === id), [ask])
  const copy = useCallback(async (text) => {
    try {
      if (ctx.os && typeof ctx.os.writeClipboard === 'function') return (await ctx.os.writeClipboard(text)) === true
      if (typeof navigator !== 'undefined' && navigator.clipboard && typeof navigator.clipboard.writeText === 'function') { await navigator.clipboard.writeText(text); return true }
    } catch (_e) { /* told below: select and copy by hand */ }
    return false
  }, [ctx])
  const v = st && st.v
  return { v, stale: !!(st && st.stale), shown: !!v || Object.keys(said).length > 0, said, keep, forget, load, review, decline, accept, brief, result, copy }
}
const GOAL_NONE = Object.freeze({ facts: [], offers: [] })
function GoalNotes({ about, locked = false }) {
  const [typed, setTyped] = useState({})     // { offer id: { need: text } }
  const [briefs, setBriefs] = useState({})   // { offer id: the brief Ruby returned } - only ever after a yes
  const [tables, setTables] = useState({})   // { offer id: { table } | { code } }
  const [wrong, setWrong] = useState({})     // { row key: what went wrong }
  const [copied, setCopied] = useState(null) // { id, ok }
  const [busy, setBusy] = useState(null)
  const live = useRef(true)
  const flight = useRef(false)
  const asked = useRef({})                   // result files already asked for, by offer id and state
  const { said, keep, forget, result: readResult } = about
  useEffect(() => { live.current = true; return () => { live.current = false; forget() } }, [forget])
  const v = about.v || GOAL_NONE
  // A result file that is in is read once per state, and drawn under its offer.
  useEffect(() => {
    for (const o of v.offers) {
      if (!(o.state === 'result_in' || (o.state === 'brief_ready' && o.result_file)) || asked.current[o.id] === o.state) continue
      asked.current[o.id] = o.state
      readResult(o.id).then((got) => {
        if (!live.current) return
        const table = got.r ? goalResult(got.r) : null
        setTables((m) => ({ ...m, [o.id]: table ? { table } : { code: got.code || 'result_invalid' } }))
      })
    }
  }, [v, readResult])
  const act = async (key, call, done) => {
    if (flight.current || locked) return
    flight.current = true; setBusy(key); setWrong((m) => ({ ...m, [key]: null }))
    const got = await call()
    flight.current = false
    if (!live.current) return
    if (got.code) setWrong((m) => ({ ...m, [key]: goalFailed(got.code) }))
    else done(got.r)
    setBusy(null)
    about.load()
  }
  const off = locked || busy !== null
  const failed = (key) => (wrong[key] ? e('div', { className: 'rc-msg rc-b-msg', 'data-tone': 'warn', role: 'alert', 'data-rc': 'goal-failed' }, wrong[key]) : null)
  const mine = Object.entries(said)
  const facts = [...v.facts.filter((f) => !said[`f${f.id}`]), ...mine.filter(([k]) => k.startsWith('f')).map(([, r]) => r)].sort((a, b) => a.id - b.id)
  const offers = [...v.offers.filter((o) => said[o.id] === undefined), ...mine.filter(([k]) => !k.startsWith('f')).map(([, r]) => r)]
  const factRow = (f) => {
    const key = `f${f.id}`
    const say = `rc-goal-fact-${f.id}`
    const answer = (useful, text) => e('button', { type: 'button', 'data-answer': useful ? 'useful' : 'not_useful', 'aria-describedby': say, disabled: off, onClick: () => act(key, () => about.review(f.id, useful), () => keep(key, f, useful ? 'useful' : 'not_useful')) }, text)
    return e('div', { key, className: 'rc-goal-note', role: 'group', 'aria-labelledby': say, 'data-goal-fact': f.id },
      e('p', { className: 'rc-goal-said', id: say }, f.text),
      f.title ? e('p', { className: 'rc-muted' }, `About your goal \u201c${f.title}\u201d`) : null,
      failed(key),
      f.answer ? e('p', { role: 'status' }, f.answer === 'useful' ? 'You said: useful' : 'You said: not useful')
        : e('div', { className: 'rc-row' }, answer(true, 'Useful'), answer(false, 'Not useful')))
  }
  const offerRow = (o) => {
    const say = `rc-goal-offer-${o.id}`
    const mineTyped = typed[o.id] || {}
    const needs = Object.fromEntries(o.needs.map((n) => [n, (mineTyped[n] || '').trim()]))
    const ready = o.needs.every((n) => needs[n] !== '')
    const brief = goalSaid(o) || o.answer === 'yes' ? briefs[o.id] : undefined   // never before the yes
    const tb = tables[o.id]
    const open = !o.answer && !goalSaid(o)
    return e('div', { key: o.id, className: 'rc-goal-note', role: 'group', 'aria-labelledby': say, 'data-goal-offer': o.id, 'data-state': o.answer === 'yes' ? 'brief_ready' : o.state },
      e('p', { className: 'rc-goal-said', id: say }, o.text),
      o.goal ? e('p', { className: 'rc-muted' }, `For your goal \u201c${o.goal}\u201d`) : null,
      ...(open ? o.needs.map((n, i) => e('label', { key: `need${i}` }, e('span', null, n),
        e('input', { type: 'text', 'data-need': i, maxLength: GOAL_ANSWER_MAX, value: mineTyped[n] || '', disabled: off, onChange: (ev) => { const text = ev.target.value; setTyped((m) => ({ ...m, [o.id]: { ...(m[o.id] || {}), [n]: text } })) } }))) : []),
      failed(o.id),
      open ? e('div', { className: 'rc-row' },
        e('button', { type: 'button', 'data-rc': 'goal-offer-yes', 'aria-describedby': say, disabled: off || !ready, onClick: () => act(o.id, () => about.accept(o.id, needs), (r) => { setBriefs((m) => ({ ...m, [o.id]: r.brief })); keep(o.id, o, 'yes') }) }, 'Yes, write the brief'),
        e('button', { type: 'button', 'data-rc': 'goal-offer-no', 'aria-describedby': say, disabled: off, onClick: () => act(o.id, () => about.decline(o.id), () => keep(o.id, o, 'no')) }, 'No thanks')) : null,
      o.answer === 'no' ? e('p', { role: 'status' }, 'You said: no thanks. Nothing was started.') : null,
      !open && o.answer !== 'no' && brief === undefined ? e('div', { className: 'rc-row' },
        e('button', { type: 'button', 'data-rc': 'goal-brief-show', 'aria-describedby': say, disabled: off, onClick: () => act(o.id, () => about.brief(o.id), (r) => setBriefs((m) => ({ ...m, [o.id]: r.brief }))) }, 'Show the brief')) : null,
      brief !== undefined ? e('div', { className: 'rc-goal-brief', 'data-rc': 'goal-brief' },
        e('textarea', { readOnly: true, rows: 14, value: brief, 'aria-label': 'The brief for your main assistant' }),
        e('div', { className: 'rc-row' },
          e('button', { type: 'button', 'data-rc': 'goal-brief-copy', onClick: async () => { const ok = await about.copy(brief); if (live.current) setCopied({ id: o.id, ok }) } }, 'Copy brief'),
          copied && copied.id === o.id ? e('span', { role: 'status' }, copied.ok ? 'Copied.' : 'Couldn\u2019t copy it. Select the text in the box and copy it yourself.') : null),
        e('p', null, 'Paste this brief into your main assistant. Ruby starts nothing herself; when the result file is in, it shows here as a table. The brief holds your goal\u2019s title, the task, the column names and the box labels in Ruby\u2019s words (which can repeat details you wrote under that goal), what you typed and a folder path that usually includes your computer user name. An assistant that uses a cloud model sends all of that there, so read it before you paste it.')) : null,
      tb && tb.table ? e('div', { className: 'rc-cq-scroll rc-goal-result', 'data-rc': 'goal-result' }, e('table', { className: 'rc-table' },
        e('thead', null, e('tr', null, ...tb.table.columns.map((c, i) => e('th', { key: String(i), scope: 'col' }, c)))),
        e('tbody', null, ...tb.table.rows.map((row, i) => e('tr', { key: String(i) }, ...row.map((c, j) => e('td', { key: String(j) }, c)))))),
        e('p', { className: 'rc-muted' }, `${tb.table.rows.length} ${tb.table.rows.length === 1 ? 'row' : 'rows'}, shown as plain text exactly as the file has them.`)) : null,
      tb && tb.code && tb.code !== 'no_result' ? e('p', { 'data-rc': 'goal-result-refused' }, `A result file is there, but Ruby Controls doesn\u2019t show it${GOAL_RESULT_FAILED[tb.code] ? `: ${GOAL_RESULT_FAILED[tb.code]}` : ''}.`) : null)
  }
  return e('div', { 'data-rc': 'goal-notes', role: 'group', 'aria-labelledby': 'rc-goal-notes-h' },
    e('h3', { id: 'rc-goal-notes-h' }, 'About your goals'),
    e('p', { className: 'rc-muted' }, 'A fact is arithmetic on your own numbers and dates. An offer is one piece of legwork your main assistant could do: nothing starts unless you say yes, and Ruby starts nothing herself.'),
    locked ? e('div', { className: 'rc-msg rc-b-msg', 'data-tone': 'warn', role: 'alert', 'data-rc': 'goal-notes-stale' }, 'Ruby Controls could not refresh from Ruby, so answers can\u2019t be saved until Ruby answers again.') : null,
    ...facts.map(factRow), ...offers.map(offerRow))
}
function NightIdeas({ night, stale = false, about = null }) {
  const [flipped, setFlipped] = useState({})   // the last press of the switch: { wrong } when it did not work
  const [kept, setKept] = useState({})       // rows pressed on this visit stay, with their answer or what went wrong
  const [change, setChange] = useState(null)
  const [busy, setBusy] = useState(null)
  const live = useRef(true)
  const box = useRef(null)
  const focus = useRef(null)                 // { id, to }: the button that takes the place of the pressed one
  const last = useRef(null)
  const flight = useRef(false)               // two presses in one frame
  useEffect(() => { live.current = true; return () => { live.current = false } }, [])
  useEffect(() => {
    if (!focus.current || busy !== null) return
    const { id, to } = focus.current; focus.current = null
    const n = box.current && box.current.querySelector(id === undefined ? to : `[data-idea-id="${id}"] ${to}`)
    const at = document.activeElement
    const sw = n && id === undefined ? n.querySelector('button:not([disabled])') : null   // the switch, or its row when it is locked now
    if (n && (!at || at === document.body || box.current.contains(at))) (sw || n).focus()   // not if moved elsewhere meanwhile
  })
  if (night.p) last.current = night.p
  const off = !night.p
  const p = night.p || (Object.values(kept).some((k) => k.failed) ? last.current : null)   // turned off: what went wrong stays readable
  // "About your goals" (goal help): drawn only when Ruby reports a fact or an offer. Without the overnight pass the card holds that list alone.
  const goalList = about && about.shown ? e(GoalNotes, { key: 'goal-notes', about, locked: !!stale || about.stale }) : null
  if (!p) return goalList ? e('div', { className: 'rc', role: 'region', 'aria-label': 'Overnight ideas' }, e('section', { className: 'rc-card', 'data-rc': 'night' }, e('h2', null, 'Overnight ideas'), goalList)) : null
  const press = async (i, answer) => {
    if (flight.current || locked || night.saving) return
    flight.current = true
    setBusy(i.id)
    setKept((m) => ({ ...m, [i.id]: { ...i, failed: null } }))
    const r = await night.save(i.id, answer)
    flight.current = false
    if (!live.current) return
    const ok = !r.busy && !r.code
    setKept((m) => ({ ...m, [i.id]: { ...i, answer: ok ? answer : i.answer, failed: ok ? null : { from: last.current, code: r.code || 'busy', text: NIGHT_FAILED[r.code] || 'Ruby didn\u2019t confirm your answer. Try again.' } } }))
    if (ok) setChange(null)
    focus.current = { id: i.id, to: ok ? '[data-rc="night-change"]' : '[data-rc="night-failed"]' }   // the message stays whatever the buttons do
    setBusy(null)
  }
  const locked = !!stale || night.stale || off
  // "Can no longer be shown" holds until a later read lists the idea again.
  const back = (k) => goneFor(k) && night.p && night.p !== k.failed.from && night.p.ideas.some((i) => i.id === k.id)
  const mine = Object.values(kept).filter((k) => !back(k))
  const rows = [...p.ideas.filter((i) => !mine.some((k) => k.id === i.id)), ...mine].sort((a, b) => (a.day === b.day ? b.id - a.id : a.day < b.day ? 1 : -1))   // newest first
  const row = (i) => {
    const pick = !i.answer || change === i.id
    const say = `rc-night-${i.id}`
    const gone = goneFor(i)
    const answer = (a, text) => e('button', { type: 'button', 'data-answer': a, 'aria-describedby': say, 'aria-pressed': i.answer ? String(i.answer === a) : undefined, disabled: locked || busy !== null || night.saving, onClick: () => press(i, a) }, text)
    return e('div', { key: i.id, className: 'rc-night-idea', role: 'group', 'aria-labelledby': say, 'data-idea-id': i.id },
      e('p', { className: 'rc-night-said', id: say }, i.text),
      e('p', { className: 'rc-muted' }, `Idea from ${nightDay(i.day)}`),
      i.failed ? e('div', { className: 'rc-msg rc-b-msg', 'data-tone': 'warn', role: 'alert', tabIndex: -1, 'data-rc': 'night-failed', 'data-code': i.failed.code }, i.failed.text) : null,
      gone ? null : e('div', { className: 'rc-row' }, ...(pick ? [answer('useful', 'Useful'), answer('not_useful', 'Not useful')]
        : [e('span', { role: 'status', key: 'said' }, i.answer === 'useful' ? 'You said: useful' : 'You said: not useful'),
          e('button', { type: 'button', key: 'change', 'data-rc': 'night-change', 'aria-describedby': say, disabled: locked || busy !== null || night.saving, onClick: () => { focus.current = { id: i.id, to: `[data-answer="${i.answer}"]` }; setChange(i.id) } }, 'Change')])))
  }
  const offers = night.offers || null
  const sending = !!offers && offers.on && p.met
  const flip = async (on) => {
    if (flight.current || locked || night.saving) return
    flight.current = true; setFlipped({})
    const r = await night.choose(on)
    flight.current = false
    if (!live.current) return
    focus.current = { to: '[data-rc="night-offers"]' }   // a button that is locked during the save loses the focus
    if (!r.busy && !r.code) setFlipped({})
    else setFlipped({ wrong: r.code === 'prep_bar' ? 'Ruby didn\u2019t turn this on, because your reviews don\u2019t meet the bar.' : 'Ruby didn\u2019t confirm the change. The switch shows what she last reported.' })
  }
  const intro = rows.length ? `At night, Ruby looks at the next two days for things you may want ready. ${sending ? (offers.practice ? 'In practice mode, she writes down at most one of these ideas a day. She sends none and prepares nothing.' : 'She sends you at most one of these ideas a day and prepares nothing.') : 'She doesn\u2019t send these ideas or prepare anything.'} Tell her which ones would have been useful.`
    : p.met ? null : nightEmpty(p)
  const gap = nightGap(p)
  return e('div', { className: 'rc', role: 'region', 'aria-label': 'Overnight ideas' }, e('section', { className: 'rc-card', 'data-rc': 'night', ref: box },
    e('h2', null, 'Overnight ideas'),
    p.met ? e('div', { className: 'rc-msg rc-b-msg', 'data-tone': 'ok', role: 'status', 'data-rc': 'night-met' }, `Ruby\u2019s ideas have met the bar: ${p.useful} of ${p.reviewed} were useful (${nightShare(p)}%).`) : null,
    intro ? e('p', { 'data-rc': 'night-intro' }, intro) : null,
    locked && !off ? e('div', { className: 'rc-msg rc-b-msg', 'data-tone': 'warn', role: 'alert', 'data-rc': 'night-stale' }, 'Ruby Controls could not refresh from Ruby, so answers can\u2019t be saved until Ruby answers again.') : null,
    ...rows.map(row),
    goalList,
    p.met ? (offers ? null : e('p', null, 'Nothing changes by itself. Ruby still sends none of these. Sending needs a newer version of Ruby.')) : p.reviewed || rows.length ? e(React.Fragment, null,
      e('h3', null, 'Your reviews so far'),
      e('div', { className: 'rc-night-bar', 'aria-hidden': true }, e('i', { style: { width: `${Math.min(100, (100 * p.reviewed) / p.bar.reviews)}%` } })),
      e('p', { role: 'status', 'data-rc': 'night-count' }, nightCount(p)),
      gap ? e('p', { 'data-rc': 'night-gap' }, gap) : null,
      offers ? null : e('p', { className: 'rc-muted' }, `Sending isn\u2019t available yet. ${nightNeeds(p)} Even then, it would stay off until you turn it on.`)) : null,
    offers ? e('div', { 'data-rc': 'night-offers', tabIndex: -1 }, uiSwitchRow({ name: 'night-offers', label: 'Send me one idea a day', checked: offers.on, hint: nightOffersHint(p, offers.on, offers.practice), disabled: locked || night.saving || (!p.met && !offers.on), onChange: flip })) : null,
    sending && Object.hasOwn(NIGHT_HELD, offers.held) ? e('p', { 'data-rc': 'night-held' }, NIGHT_HELD[offers.held]) : null,
    flipped.wrong ? e('div', { className: 'rc-msg rc-b-msg', 'data-tone': 'warn', role: 'alert', 'data-rc': 'night-offers-failed' }, flipped.wrong) : null,
    e('p', { className: 'rc-muted' }, 'Work items are left out. Your answers stay on this computer.')))
}

// What the user muted, as Ruby reports it (kind, where it came from and when; never the muted item itself).
function bMutes(mu) {
  const m = mu || {}
  return e('section', { className: 'rc-card rc-span', 'aria-label': 'What you have muted', 'data-rc': 'mutes' },
    e('h2', null, 'What you have muted'),
    m.ok ? e('p', { className: 'rc-muted' }, m.mutes_total
      ? `Ruby stays quiet about ${bCount(m.mutes_total, 'thing')} you muted. They are not named here, and they cannot be changed on this page.`
      : 'Nothing is muted.') : bUnread('what you muted', m.code),
    m.ok && m.mutes.length ? e('ul', { className: 'rc-list' }, ...m.mutes.map((x, i) => e('li', { key: String(i) }, `${bCap(x.kind)} from ${bWords(x.source)}, muted ${bDate(x.muted_at)}`))) : null,
    m.ok && m.rhythm_mutes.length ? e('p', null, `Daily check-ins you muted: ${m.rhythm_mutes.map((x) => bWords(x.slot)).join(', ')}`) : null)
}

// "Is everything working?": one plain line each for Ruby's model, the inbox and the scheduled check-ins, each with a
// dot AND a word (never colour alone). Job names, codes and the two tables are under Technical details.
const B_HEALTH_WORD = { ok: 'Working', bad: 'Problem', none: 'Not set up', unknown: 'Not known' }
export function healthLines(a, nowMs = Date.now()) {
  const mh = a.model_health || {}
  const ib = a.inbox || null
  const cron = a.cron || null
  const jobs = (cron && cron.jobs) || []
  const broken = jobs.filter((j) => j.red || j.state === 'failed')
  const paused = jobs.filter((j) => j.state === 'paused').length
  const last = jobs.map((j) => Date.parse(j.last_run_at)).filter(Number.isFinite).sort((x, y) => y - x)[0]
  const next = jobs.map((j) => Date.parse(j.next_run_at)).filter((t) => Number.isFinite(t) && t >= nowMs).sort((x, y) => x - y)[0]
  // Whole sentences only. When all is well the next run is part of the main sentence; otherwise it is its own.
  const lastText = last !== undefined ? `Last ran ${bStamp(new Date(last).toISOString(), nowMs)}.` : null
  const nextAt = next !== undefined ? bStamp(new Date(next).toISOString(), nowMs) : null
  const fine = !!cron && cron.ok !== false && !broken.length && jobs.length > 0
  const first = mh.code === 'no_ticks'   // Ruby has not run a check yet: nothing is known, nothing is wrong
  const model = { key: 'model', title: 'Ruby\u2019s thinking',
    tone: mh.state === 'ok' ? 'ok' : mh.state && !first ? 'bad' : 'unknown',   // Ruby counts every other reported state as a problem
    text: mh.summary || (first ? 'Ruby has not run her first check yet.' : mh.state === 'ok' ? 'The AI model is answering.' : mh.state ? 'Ruby could not check its AI model.' : 'Ruby did not report on its AI model.'),
    more: mh.state && mh.state !== 'ok' && mh.since ? `Since ${bStamp(mh.since, nowMs)}. ${bCount(mh.failed_checks || 0, 'check')} failed.` : null }
  const inbox = { key: 'inbox', title: 'Reading your inbox',
    tone: !ib ? 'unknown' : ib.state === 'ok' ? 'ok' : ['dark', 'failed'].includes(ib.state) ? 'bad' : ib.state === 'not_configured' ? 'none' : 'unknown',
    text: inboxText(ib, nowMs), more: ib && ib.scope ? `What Ruby reads: ${ib.scope}` : null }
  const checks = { key: 'checks', title: 'Checking in on schedule',
    tone: !cron || cron.ok === false ? 'unknown' : broken.length ? 'bad' : jobs.length ? 'ok' : 'none',
    text: !cron || cron.ok === false ? 'Ruby could not read its schedule.'
      : broken.length ? `${broken.length} of Ruby\u2019s ${bCount(jobs.length, 'scheduled check')} ${broken.length === 1 ? 'has' : 'have'} a problem. Open Technical details to see which.`
        : jobs.length ? `${jobs.length === 1 ? 'Ruby\u2019s scheduled check is' : `All ${jobs.length} of Ruby\u2019s scheduled checks are`} fine${paused ? ` (${paused} paused)` : ''}${nextAt ? `, and the next one is at ${nextAt}` : ''}.` : 'Ruby has nothing scheduled yet.',
    more: cron && cron.ok !== false && jobs.length ? [lastText, !fine && nextAt ? `The next one is at ${nextAt}.` : null].filter(Boolean).join(' ') || null : null }
  return [model, inbox, checks]
}
// The answer to the card's question. Ruby's own count of problems wins; an unknown line is never "all good".
export function healthVerdict(a, lines) {
  const n = Number.isInteger(a.alerts) && a.alerts > 0 ? a.alerts : 0
  if (n) return { tone: 'bad', text: `${n} problem${n === 1 ? '' : 's'}` }
  if (lines.some((l) => l.tone === 'bad')) return { tone: 'bad', text: 'Needs a look' }
  if (lines.some((l) => l.tone === 'unknown')) return { tone: 'none', text: 'Not sure' }
  return { tone: 'ok', text: 'Yes, all good' }
}

function ActivityTab({ a }) {
  if (!a) return bUnread('how it is running')
  const mh = a.model_health || {}
  const ib = a.inbox || {}
  const jobs = (a.cron && a.cron.jobs) || []
  const lines = healthLines(a)
  const verdict = healthVerdict(a, lines)
  const codes = [['AI model', [mh.state, mh.code, mh.cause, mh.notice]], ['Inbox', [ib.state, ib.code]], ['Schedule', [a.cron && a.cron.ok === false ? a.cron.code || 'error' : null]],
    ['Recent checks', [a.ticks && a.ticks.ok === false ? a.ticks.code || 'error' : null]]]
    .map(([k, v]) => [k, v.filter(bStr)]).filter(([, v]) => v.length)
  return e('div', { className: 'rc-grid' },
    e('section', { className: 'rc-card rc-span', 'aria-label': 'Is everything working?', 'data-rc': 'health' },
      e('div', { className: 'rc-b-top' }, e('h2', null, 'Is everything working?'), uiPill(verdict.text, { tone: verdict.tone })),
      ...lines.map((l) => e('div', { key: l.key, className: 'rc-b-line', 'data-rc': `health-${l.key}`, 'data-tone': l.tone },
        e('span', { className: 'rc-b-dot', 'data-tone': l.tone, 'aria-hidden': true }),
        e('span', { className: 'rc-b-line-text' }, e('strong', null, l.title), e('span', null, l.text), l.more ? e('span', { className: 'rc-muted' }, l.more) : null),
        e('span', { className: 'rc-state', 'data-tone': l.tone === 'ok' || l.tone === 'bad' ? l.tone : 'neutral', 'data-rc': 'health-word' }, B_HEALTH_WORD[l.tone]))),
      e('details', { className: 'rc-b-more', 'data-rc': 'tech' }, e('summary', null, 'Technical details'),
        e('section', { 'aria-label': 'Jobs' }, e('h3', null, 'Jobs'),
          a.cron && a.cron.ok === false ? e('p', { className: 'rc-muted' }, unknown(a.cron.code)) : null,
          jobs.length ? e('div', { className: 'rc-scroll' }, e('table', { className: 'rc-table' }, e('tbody', null, ...jobs.map((j) => e('tr', { key: j.name, className: 'rc-job', 'data-red': String(!!j.red) },
            e('td', null, j.name), e('td', null, e('span', { className: 'rc-state', 'data-tone': j.red ? 'bad' : j.state === 'ok' ? 'ok' : 'neutral' }, jobStateText(j))), e('td', null, `last ${when(j.last_run_at)}`), e('td', null, `next ${when(j.next_run_at)}`))))))
            : (a.cron && a.cron.ok ? e('p', { className: 'rc-muted' }, 'No jobs.') : null)),
        e('section', { 'aria-label': 'Recent checks' }, e('h3', null, 'Recent checks'),
          a.ticks && a.ticks.ok && a.ticks.recent.length ? e('div', { className: 'rc-scroll' }, e('table', { className: 'rc-table' }, e('tbody', null, ...a.ticks.recent.map((t, i) => e('tr', { key: String(i) },
            e('td', null, when(t.at)), e('td', null, t.decision || '\u2014'), e('td', null, t.outcome || '\u2014'))))))
            : e('p', { className: 'rc-muted' }, a.ticks && a.ticks.ok ? 'No checks recorded yet.' : unknown(a.ticks && a.ticks.code))),
        codes.length ? e('section', { 'aria-label': 'What Ruby reported', 'data-rc': 'health-codes' }, e('h3', null, 'What Ruby reported'),
          e('ul', { className: 'rc-list' }, ...codes.map(([k, v]) => e('li', { key: k }, `${k}: ${v.join(', ')}`)))) : null)))
}

// ---------------------------------------------------------------- Missions (Beta 5)
// Served by GET /missions/state (Ruby's mission adapter, summary only: ids, states, kinds, failure codes, modes, revision). Every
// change goes POST /missions/intent (Ruby's current revision, plain effects, a single-use intent) -> explicit Confirm
// -> POST /missions/commit with exactly the reviewed op and payload. This page never shows mission text, titles or
// paths, and never approves prepared work: that happens only in Ruby's local tool with an interactive check.
export const MISSION_CAPS = ['local_brief', 'local_drafts', 'deadline_check', 'public_research']
export const MISSION_MODES = ['off', 'ask', 'auto']
export const MISSION_LABELS = ['useful', 'not_useful', 'too_late', 'incorrect']
const MISSION_CAP_TEXT = {
  local_brief: ['A short brief', 'For an upcoming event or deadline, made from what is on this computer.'],
  local_drafts: ['Draft messages', 'Unsent drafts, such as two introductions for a conference. Ruby never sends them.'],
  deadline_check: ['A deadline checklist', 'What is still open before a deadline.'],
  public_research: ['Public research', 'Reading public agenda and speaker pages for an event you approved.']
}
const MISSION_MODE_TEXT = { off: 'Off', ask: 'Ask me first', auto: 'Automatic' }
const MISSION_LABEL_TEXT = { useful: 'Useful', not_useful: 'Not useful', too_late: 'Too late', incorrect: 'Incorrect' }
const MISSION_KIND_TEXT = { conference: 'Conference packet', meeting: 'Meeting packet', deadline: 'Deadline checklist',
  comparison: 'Options comparison' }
const MISSION_STATE_TEXT = {
  proposed: ['Proposed', 'neutral'], ready: ['Ready to prepare', 'neutral'], running: ['Preparing', 'neutral'],
  verifying: ['Checking the result', 'neutral'], complete: ['Ready to read', 'ok'],
  waiting_approval: ['Waiting for your approval in Ruby\u2019s local tool', 'warn'], blocked: ['Blocked', 'warn'],
  retry_at: ['Will try again later', 'warn'], needs_review: ['Needs your review in Ruby\u2019s local tool', 'warn'],
  cancelled: ['Cancelled', 'neutral'], expired: ['Expired', 'neutral'], failed: ['Failed', 'bad'],
  superseded: ['Replaced by a newer version', 'neutral'], undone: ['Undone', 'neutral']
}
// Why it ended as `failed`, when Ruby says so: [short label, tone, plain sentence]. Finding too little is an answer, not a fault.
const MISSION_REASON_TEXT = {
  insufficient_evidence: ['Not enough found', 'warn', 'Ruby did not find enough in the material for this, so there is no packet. It will not try again by itself. Add material or make the goals clearer in Ruby\u2019s local setup, and a later run prepares a new version.'],
  transient_error: ['Failed', 'bad', 'Something Ruby needed could not be read, even after several tries. It will not try this version again.'],
  prepare_error: ['Failed', 'bad', 'Ruby could not prepare this. It will not try this version again.']
}
const missionReason = (x) => (x.state === 'failed' && isStr(x.reason) && Object.hasOwn(MISSION_REASON_TEXT, x.reason) ? MISSION_REASON_TEXT[x.reason] : null)
const MISSION_PROPOSAL_TEXT = { raise_priority: 'Prepare things like this one earlier',
  lower_priority: 'Prepare things like this one later' }
const MISSION_ACTIVE = ['proposed', 'ready', 'running', 'verifying', 'waiting_approval', 'blocked', 'retry_at', 'needs_review']
const MISSION_CODE_TEXT = {
  needs_missions: 'This Ruby cannot do prep work yet: the copy Ruby was installed from does not include it. Nothing runs.',
  missions_unpinned: 'This version of Ruby Controls does not trust any prep work code yet. Prep work stays unavailable until Ruby and Ruby Controls are updated together.',
  contract_mismatch: 'Ruby\u2019s prep work code is not the version this Ruby Controls was built for, so it was not started. Update Ruby or Ruby Controls so they match.',
  unsafe_path: 'Ruby\u2019s install record or its folder failed the safety check (a link, another owner, or writable by others), so nothing was started.',
  crlf_checkout: 'Ruby\u2019s checkout has Windows (CRLF) line endings, so its prep work files do not match what Ruby Controls trusts and nothing was started. Ruby itself is not out of date: clone it again with LF line endings (for example git -c core.autocrlf=false clone) or use the release ZIP, then reinstall.',
  checkout_group_writable: 'Ruby\u2019s checkout can be changed by your group or by other users (usual after a clone made with umask 002), so nothing was started. Use a fresh private clone with umask 077, then reload this page.',
  mission_unavailable: 'Ruby did not answer about prep work in time. Nothing was changed.',
  mission_bad_reply: 'Ruby answered about prep work in a form this page does not accept. Nothing was changed.',
  mission_denied: 'Ruby refused without a reason this page can show. Nothing was changed.',
  ...B_RETRY_TEXT,
  no_change: 'Nothing would change.',
  not_found: 'That is no longer there (it may have changed somewhere else).',
  disclosure_required: 'Automatic public research needs its sources set up and the disclosure accepted in Ruby\u2019s own local setup first. Nothing was changed.',
  unsupported_topology: TOPOLOGY_TEXT,
  not_ruby_profile: 'Prep work belongs to Ruby\u2019s own profile. Switch to it to see it.',
  not_set_up: 'Prep work is not set up yet. Use Ruby\u2019s local setup to choose events, sources and limits.',
  missions_held: 'Ruby is paused, so prep work cannot be turned on now. Turning it off or cancelling something still works. Nothing was changed.',
  missions_stopped: 'Your Stop pauses prep work, and saving with prep work on cannot start it again. To start it again, turn prep work off and save, then turn it on and save. Nothing was changed.',
  invalidate_failed: 'Ruby could not confirm that the prep work approvals it passed on were withdrawn, so it refused this change. Nothing was changed.',
  bridge_unavailable: 'The part of Ruby that passes on prep work approvals did not answer, so Ruby refused this change. Nothing was changed.',
  unreachable: 'Ruby Controls did not answer. Nothing was changed.'
}
// Ruby's own gate codes (optional in the summary) that mean the user paused Ruby or its control state is unreadable.
const MISSION_HELD_GATES = ['held', 'stop_invalid', 'control_unavailable']
// The plain sentence for a code Ruby returned; on screen the code sits beside it in b2Code(). missionErrText (sentence + code) stays for logs and tests.
export const missionErrPlain = (code) => (isStr(code) && Object.hasOwn(MISSION_CODE_TEXT, code) ? MISSION_CODE_TEXT[code] : 'Ruby refused this change. Nothing was changed.')
export const missionErrText = (code) => `${missionErrPlain(code)} (${isStr(code) && code ? code : 'error'})`
export const missionStateText = (s) => (Object.hasOwn(MISSION_STATE_TEXT, s) ? MISSION_STATE_TEXT[s][0] : 'Unknown state')
export const missionKindText = (k) => (Object.hasOwn(MISSION_KIND_TEXT, k) ? MISSION_KIND_TEXT[k] : 'Unrecognised kind')

// The summary only counts when every field has the frozen shape; anything else is read-only and unusable.
export function missionsUsable(m) {
  if (!m || m.ok !== true || !Number.isInteger(m.revision) || m.revision < 0 || typeof m.enabled !== 'boolean') return false
  const c = m.capabilities
  if (!c || typeof c !== 'object' || Array.isArray(c) || Object.keys(c).length !== MISSION_CAPS.length) return false
  if (!MISSION_CAPS.every((k) => MISSION_MODES.includes(c[k]))) return false
  if (!Array.isArray(m.missions) || !Array.isArray(m.proposals)) return false
  if (Object.hasOwn(m, 'gate') && m.gate !== null && !isStr(m.gate)) return false
  for (const k of ['hold', 'stop', 'held', 'revocations_pending']) if (Object.hasOwn(m, k) && typeof m[k] !== 'boolean') return false
  return m.missions.every((x) => x && isStr(x.id) && isStr(x.state) && isStr(x.kind)) &&
    m.proposals.every((x) => x && isStr(x.id) && isStr(x.kind))
}

// One plain line for the activity count: what Ruby is doing, by state, never by content.
export function missionCountsText(list) {
  if (!list.length) return 'Nothing prepared yet.'
  const n = new Map()
  for (const x of list) { const t = (missionReason(x) || [missionStateText(x.state)])[0]; n.set(t, (n.get(t) || 0) + 1) }
  const parts = [...n].map(([t, k]) => `${k} ${t.toLowerCase()}`)
  return `${list.length} ${list.length === 1 ? 'piece' : 'pieces'} of prep work: ${parts.join(', ')}.`
}

// What Ruby actually does. Held: Ruby's gate reports a hold, or the backend's reading of the markers by Ruby's own
// rule (`held`; an expired Pause no longer holds). A HOLD marker alone counts only when neither says otherwise.
// Stopped: Ruby reports that its STOP pauses Missions; they resume only by turning them off, saving, and turning them
// on again (never by a mode change).
export function missionGate(m) {
  const gate = m && Object.hasOwn(m, 'gate') ? m.gate : undefined
  const rubyClear = gate === null || gate === 'stopped'   // Ruby's gate looked at its HOLD and found none in force
  return {
    notSetUp: m.revision === 0,
    held: MISSION_HELD_GATES.includes(gate) || (typeof m.held === 'boolean' ? m.held : m.hold === true && !rubyClear),
    stopped: gate === 'stopped',
    stopOnRecord: m.stop === true && gate === undefined,
    // any other closing code Ruby reports while Missions are on (environment_changed, firewall_refused, ...)
    blocked: m.enabled && isStr(gate) && !['disabled', 'not_set_up', 'stopped', ...MISSION_HELD_GATES].includes(gate) ? gate : null,
    on: m.enabled && gate !== 'stopped'
  }
}
// The switch shows Ruby's own setting; a STOP that pauses Missions is shown beside it.
const draftOf = (m) => ({ base: m.revision, enabled: m.enabled, capabilities: { ...m.capabilities } })
const draftDirty = (d, m) => d.enabled !== m.enabled || MISSION_CAPS.some((k) => d.capabilities[k] !== m.capabilities[k])
const SAFE_ID = /^[A-Za-z0-9._:-]{1,128}$/
// Short labels that tell missions of the same kind apart: the id without its `m-` / `p-` prefix, cut to the shortest
// length (at least 6) at which every label in the list is different. Ids are Ruby's random codes, never content.
export function missionShortIds(list) {
  const ids = list.map((x) => String(x.id))
  const base = ids.map((id) => id.replace(/^[a-z]-/, ''))
  const distinct = new Set(ids).size
  let n = 6
  while (n < 128 && new Set(base.map((b, i) => `${ids[i].slice(0, 2)}${b.slice(0, n)}`)).size < distinct) n += 1
  return new Map(ids.map((id, i) => [id, base[i].slice(0, n)]))
}
export const missionReadyCount = (m) => (missionsUsable(m) ? m.missions.filter((x) => x.state === 'complete').length : 0)
const PENDING_TEXT = 'Ruby has not confirmed that the prep work approvals it passed on were withdrawn. What this page shows is Ruby\u2019s state on this computer; nothing outside this computer is confirmed as cancelled.'
// "Was it useful?" answers, in the order Ruby lists its feedback labels.
const MISSION_ANSWER_TEXT = { useful: 'Yes', not_useful: 'No', too_late: 'Too late', incorrect: 'It was wrong' }
const MISSION_NEVER = [
  'Buy or delete anything, whatever the settings say, while preparing a packet.',
  'Send messages, change your calendar or create tasks. Ruby has no approved way to do that here.',
  'Change Todoist. That only happens through Ruby\u2019s own exact approval, never from this page.',
  'Approve its own work. You do that, in Ruby\u2019s local tool on this computer; nothing on this page approves a prepared packet.',
  'Research the web on its own. Public research needs its sources set up and a disclosure accepted in Ruby\u2019s local setup first.',
  'Show the text, titles or file paths of prepared work here. You read prepared packets in Ruby\u2019s local viewer.'
]

// ---------------------------------------------------------------- Personal meeting briefs (Beta 8)
// One approval inside Prep work: Ruby may prepare previews of briefs for personal meetings only, for 7 days. Served by
// GET /proactive/state. Every change goes POST /proactive/intent (Ruby's review: its fresh state, plain effects and a
// short-lived single-use intent) -> an explicit confirm with its own unticked boxes -> POST /proactive/commit with
// exactly the reviewed op, that intent and the two acknowledgements the review asked for. Afterwards the state is read
// again and shown as Ruby reports it. A backend without the route (404) shows nothing. Nothing is sent on render or
// reload; this page never shows previews and never clears a Stop or a Pause.
export const PROACTIVE_STATES = ['off', 'on', 'expired', 'stopped', 'invalid']
export const PROACTIVE_INTENT_S = 120
const PROACTIVE_KEYS = ['state', 'setup_required', 'enable_required', 'stop_at', 'expires_at', 'can_enable', 'can_disable', 'reason']
export const PROACTIVE_SCOPE = [
  'This approval covers meetings in your personal calendar and dated personal tasks only. Turning on prep work can also resume choices you already made.',
  'Briefs turn off 7 days after approval. They never renew on their own.',
  'Ruby looks up to 72 hours ahead, makes at most 3 previews a day, and asks the model on this computer at most 12 times each time it runs.',
  'No web search for briefs. Use a local model you trust not to forward data.',
  'For briefs, Ruby never sends, books, accepts or replies to anything, and gets no new permissions.',
  'Previews stay on this computer. This page never shows them.',
  'Consent is local to your operating system account. Other software running under your operating system account can also record consent.'
]
const PROACTIVE_STATE_TEXT = {
  off: ['Off. Ruby prepares no personal meeting briefs.', 'neutral'],
  on: ['On. Ruby can prepare previews for personal meetings and dated personal tasks on this computer only.', 'ok'],
  expired: ['Your 7-day approval has ended, so Ruby prepares no briefs. It does not renew on its own.', 'neutral'],
  stopped: ['Your Stop is in force, so Ruby prepares no briefs.', 'warn'],
  invalid: ['Ruby could not verify the current brief settings.', 'warn']
}
const CLEANUP_NOTICE = 'Personal meeting briefs are off, but some local previews may remain. Ruby could not confirm deletion.'
const proactiveRestricted = (code) => code === 'caller_unknown' || code === 'scope_mismatch' || code === 'cleanup_blocked'
const cleanupPending = (s) => s.state === 'off' && s.reason === 'cleanup_pending'
// These explanations also appear on reads and after writes. Only a review is known to be read-only.
const PROACTIVE_CODE_TEXT = {
  caller_unknown: 'You are signed in, but this host cannot verify who is making the change. Open Ruby directly in Hermes. Hosted plugins and API tokens cannot manage briefs.',
  scope_mismatch: 'Ruby has a different approval on file. It stays unchanged. Use Ruby\u2019s local tool to manage that approval.',
  cleanup_blocked: 'Ruby blocked deletion because the preview folder contents changed or could not be checked safely. Some local previews may remain. Ruby will not delete unrelated files.',
  'partial_disable:cleanup_pending': CLEANUP_NOTICE,
  review_stale: 'This review expired or the settings changed. Review again.',
  state_changed: 'The settings changed during this request. Check them before reviewing again.',
  stale_revision: 'Prep work changed since this review. Review again.',
  config_changed: 'Prep work settings changed. Check the current choices.',
  stop_changed: 'Your Stop changed. Check the new status before reviewing again.',
  disclosure_changed: 'The terms of approval changed. Read the new terms before approving.',
  already_on: 'Ruby already has an approval for these briefs.',
  local_model_required: 'Check proactive-model.json in your Ruby workspace. Set up the local model before approving briefs. If you changed models, turn briefs off and review again.',
  already_off: 'Personal meeting briefs are already off.',
  missions_off: 'Prep work is off or needs to resume before briefs can run.',
  disabled: 'Prep work is switched off.',
  revocations_pending: 'Ruby is still withdrawing earlier permissions. Check again later.',
  missions_web_mode: 'Public research is selected. Turn it off in prep work before approving local briefs.',
  missions_lanes_wider: 'Your prep work includes more than personal items. This review cannot turn it on.',
  environment_changed: 'The profile or privacy settings changed since prep work was set up. Check them first.',
  firewall_refused: 'Ruby could not verify the privacy rules for prep work.',
  firewall_unconfigured: 'Set up the privacy rules for prep work first.',
  control_unavailable: 'Ruby could not check your Pause and Stop settings.',
  gate_error: 'Ruby could not check whether prep work can run.',
  invalidate_failed: 'Ruby could not confirm that earlier prep work approvals were withdrawn.',
  bridge_unavailable: 'Ruby could not reach the service that manages prep work approvals.',
  busy: 'Prep work is busy. Wait a moment, then check again.',
  proactive_busy: 'Another change to briefs is in progress. Wait for it to finish and review again.',
  commit_unverified: 'Ruby could not verify which changes took effect.',
  not_in_force: 'Ruby could not verify that the new setting took effect.',
  cannot_enable: 'Ruby cannot turn on personal meeting briefs right now.',
  cannot_disable: 'Ruby cannot turn off personal meeting briefs right now.',
  ack_missions_required: 'Review and agree to the prep work changes separately.',
  ack_missions_unexpected: 'The review did not ask for a change to prep work. Review again.',
  ack_stop_required: 'Review and agree separately to running after your Stop.',
  ack_stop_unexpected: 'The review did not ask to run after a Stop. Review again.',
  proactive_invalid: 'The saved brief approval is invalid. Check the local settings.',
  proactive_unreadable: 'Ruby could not read the saved brief approval.',
  config_invalid: 'The saved prep work settings are invalid.',
  config_unreadable: 'Ruby could not read the prep work settings.',
  config_too_large: 'The prep work settings are too large to read safely.',
  bad_data_dir: 'Ruby could not verify its local data folder.',
  no_data_dir: 'Ruby could not find its local data folder.',
  bad_profile: 'Ruby could not verify the profile for prep work.',
  bad_now: 'Ruby could not check the current time.',
  bad_revision: 'Ruby could not verify the version of the prep work settings.',
  unsupported_platform: 'Ruby cannot check private file permissions on this system.',
  needs_missions: 'This copy of Ruby does not include prep work. Update Ruby to use it.',
  missions_unpinned: 'Ruby Controls cannot verify the installed prep work code. Update Ruby and Ruby Controls together.',
  contract_mismatch: 'The installed Ruby and Ruby Controls versions do not match. Update them together.',
  crlf_checkout: 'The line endings in the installed Ruby files differ from the verified copy. Reinstall from the release ZIP.',
  checkout_group_writable: 'Other users may be able to edit this copy of Ruby. Use a private installation.',
  mission_unavailable: 'Ruby did not answer about prep work in time.',
  mission_bad_reply: 'Ruby Controls could not read the reply about prep work.',
  mission_denied: 'Ruby did not give a reason this page can show for the prep work problem.',
  proactive_unsupported: 'This version of Ruby does not support meeting brief approvals. Update Ruby and Ruby Controls together.',
  unknown_op: 'This version of Ruby does not recognise the requested operation.',
  refused: 'Ruby could not allow this request with the current settings.',
  bad_action: 'Ruby did not recognise the requested change to briefs.',
  bad_payload: 'Ruby could not read the requested brief settings.',
  'invalid:body': 'The request did not match this review. Reload the page and review again.',
  'invalid:op': 'The requested change is not available for briefs.',
  'invalid:ack': 'Ruby could not read the confirmation boxes. Review again.',
  bad_json: 'Ruby Controls could not read the request.',
  too_large: 'The request was too large for Ruby Controls.',
  wrong_profile: 'This request is for a different profile. Switch to Ruby and review again.',
  ruby_not_installed: 'Ruby is not installed in this profile.',
  ruby_unavailable: 'Ruby is not responding. Check again later.',
  cleanup_pending: CLEANUP_NOTICE,
  intent_expired: 'Ruby\u2019s review was too old to use.',
  intent_invalid: 'Ruby\u2019s review is no longer valid: something changed, or it was already used.',
  stale_state: 'Something changed in Ruby since you reviewed this.',
  ack_required: 'Ruby needs every box in the review ticked.',
  ack_mismatch: 'The boxes sent do not match what Ruby\u2019s review asked for.',
  held: 'Ruby is paused, so briefs cannot be turned on now. Turning them off still works.',
  missions_held: 'Ruby is paused, so briefs cannot be turned on now. Turning them off still works.',
  stopped: 'Your Stop is in force.',
  missions_stopped: 'Your Stop is in force.',
  stop_invalid: 'Ruby could not read your Stop, so it treats it as in force.',
  stop_future: 'Your Stop carries a time in the future, so Ruby treats it as in force.',
  not_set_up: 'Prep work is not set up.',
  permission_missing: 'Ruby does not have the permission it needs for this.',
  permission_unsupported: 'Ruby\u2019s permission for this is of a kind this version does not support.',
  unsafe_combination: 'Your current prep work settings cannot be combined with this safely.',
  unsafe_path: 'A Ruby file or folder failed the safety check.',
  not_ruby_profile: 'Personal meeting briefs belong to Ruby\u2019s own profile.',
  forbidden: 'Ruby Controls could not confirm that this request came from this page.',
  unsupported_topology: 'This review was made by a different dashboard process. Reload the page and review again.',
  proactive_unavailable: 'Ruby did not answer in time.',
  proactive_bad_reply: 'Ruby answered in a form this page does not accept.',
  no_change: 'That is already how it is.',
  unreachable: 'Ruby Controls did not answer.'
}
function proactiveReason(code) {
  if (!isStr(code)) return null
  if (Object.hasOwn(PROACTIVE_CODE_TEXT, code)) return PROACTIVE_CODE_TEXT[code]
  if (code.startsWith('internal_')) return 'Ruby ran into an internal error while checking or saving these settings.'
  if (code.startsWith('ledger_')) return 'Ruby could not safely access its local prep work records.'
  if (code.startsWith('settings_')) return 'Ruby could not validate the saved prep work choices.'
  return null
}
const proactiveStop = (iso) => {
  const when = proactiveWhen(iso)
  return when ? `Stop from ${when}` : 'Stop'
}
const readbackFailed = 'Ruby Controls could not read the result back. Check again before relying on it.'
// partial_<step> names the last completed step, not the step that failed. Keep that history separate
// from the current state: the Stop, the approval or prep work may have changed again in the meantime.
function partialResult(code, review, now) {
  const [step, cause] = code.split(':')
  const stop = review && review.stop_at !== null ? proactiveStop(review.stop_at) : null
  const parts = []
  if (step === 'partial_setup') {
    parts.push('Prep work was set up. Ruby could not confirm turning it on' + (stop ? ` or resuming after your ${stop}.` : '.'))
  } else if (step === 'partial_rollback') {
    parts.push('Approval for briefs failed, so Ruby turned prep work back off.')
    if (stop) parts.push(`Your ${stop} stayed on record.`)
    if (review && review.setup_required) parts.push('First-time setup may still be saved.')
  } else if (step === 'partial_missions' || step === 'partial_consent') {
    if (step === 'partial_missions' || (review && (review.setup_required || review.enable_required))) {
      parts.push(review && review.setup_required ? 'Prep work was set up and turned on.'
        : stop ? 'Prep work was enabled with the choices you reviewed.' : 'Prep work was turned on.')
      if (stop) parts.push(`Your ${stop} stayed on record but no longer paused prep work.`)
    }
    if (step === 'partial_consent') parts.push('Ruby recorded your approval for briefs but could not confirm it took effect.')
  } else if (step === 'partial_disable') {
    parts.push('Ruby could not confirm turning briefs off or deleting all local previews.')
  } else {
    parts.push('Ruby completed only part of the change. Check both prep work and briefs before trying again.')
  }
  if (step === 'partial_setup' || step === 'partial_missions') {
    parts.push(now && now.state === 'off' ? 'Personal meeting briefs are off.' : 'Ruby could not confirm approval for briefs.')
  }
  const why = proactiveReason(cause)
  if (cause !== 'not_in_force' && why) parts.push(why)
  if (step === 'partial_rollback') {
    parts.push('Check the current status of prep work and briefs before trying again.')
  } else if (step === 'partial_missions' || (review && (review.setup_required || review.enable_required) && step !== 'partial_disable')) {
    parts.push('To turn prep work off, use its switch above and save the settings.')
  }
  if (!now) parts.push(readbackFailed)
  return parts.join(' ')
}
export const proactiveErrPlain = (code, phase = 'review', review = null, now = null) => {
  const base = proactiveReason(code)
  if (proactiveRestricted(code)) return base
  if (code === 'partial_disable:cleanup_pending' || code === 'cleanup_pending') {
    return phase === 'commit' && !now ? `${base} ${readbackFailed}` : base
  }
  if (isStr(code) && code.startsWith('partial_')) return partialResult(code, review, now)
  if (phase !== 'commit') return base ? `${base} Nothing was changed.` : 'Ruby Controls could not get a review. Check the settings and try again.'
  const text = base || 'Ruby Controls could not confirm what changed.'
  const uncertain = !now || !base || code.startsWith('internal_') || ['commit_unverified', 'mission_bad_reply', 'mission_unavailable',
    'unreachable', 'proactive_unavailable', 'proactive_bad_reply'].includes(code)
  const risk = uncertain && review && (review.setup_required || review.enable_required)
    ? ` Prep work may have been ${review.setup_required ? 'set up and ' : ''}turned on${review.stop_at !== null ? ' and may now run after your Stop' : ''}.` : ''
  return `${text}${risk} ${now ? 'Ruby Controls asked Ruby again: the status above is what Ruby reports now.' : readbackFailed}`
}
// Every key of the fixed contract, with its exact type: anything else is not shown as a state.
export function proactiveUsable(s) {
  if (!s || typeof s !== 'object' || s.ok !== true || !PROACTIVE_STATES.includes(s.state)) return false
  for (const k of ['setup_required', 'enable_required', 'can_enable', 'can_disable']) if (typeof s[k] !== 'boolean') return false
  for (const k of ['stop_at', 'expires_at', 'reason']) if (!Object.hasOwn(s, k) || (s[k] !== null && !isStr(s[k]))) return false
  return true
}
// The two acknowledgements, exactly as the contract says, from the state Ruby's review was made on.
export const proactiveAcks = (op, s) => ({
  ack_missions: op === 'enable' && (s.setup_required === true || s.enable_required === true),
  ack_stop: op === 'enable' && s.stop_at !== null
})
export function proactiveWhen(iso) {
  const d = isStr(iso) && iso ? new Date(iso) : null
  if (!d || Number.isNaN(d.getTime())) return null
  return d.toLocaleString(undefined, { weekday: 'short', month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' })
}
const proactiveStateOf = (x) => ({ ok: true, ...Object.fromEntries(PROACTIVE_KEYS.map((k) => [k, x[k]])) })

// An approval can still be on file when prep work cannot run.
function proactivePause(s, m, g) {
  if (s.reason === 'stop_invalid' || s.reason === 'stop_future') return proactiveReason(s.reason)
  if (s.reason === 'held' || s.reason === 'missions_held' || (g && g.held)) return 'Ruby is paused.'
  if ((s.stop_at && s.enable_required) || (g && g.stopped)) return 'Your Stop pauses prep work.'
  if (s.reason === 'missions_off' || s.enable_required || (g && !m.enabled)) return 'Prep work is off.'
  const reason = s.reason && s.reason !== 'already_on' ? s.reason : g && g.blocked
  return reason ? proactiveReason(reason) || 'Ruby cannot run prep work right now.' : null
}

export function ProactiveCard({ ctx, m = null, stale = null, blocked = false, reload = null, onLock = null, onSetup = null }) {
  const [st, setSt] = useState(null)          // null: not read yet | { absent } | { s, stale } | { err }
  const [pending, setPending] = useState(null) // { op, pv, at }
  const [ticks, setTicks] = useState({})       // the confirm's boxes: all unticked whenever a review opens
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState(null)         // { tone, text, code }
  const [, setTick] = useState(0)
  const live = useRef(true)
  const used = useRef(new Set())
  const flight = useRef(false)
  const seq = useRef(0)
  const started = useRef(false)
  const skip = useRef(false)                   // the Prep work reload right after a commit: this card has just read
  const boxRef = useFocusOnOpen(pending ? pending.pv.intent : null)
  useEffect(() => () => { live.current = false }, [])
  useEffect(() => { if (typeof onLock === 'function') onLock(busy || !!pending) }, [busy, pending])

  // Ruby's state, read only: never a write, on first show or on any later read.
  const read = async (afterCommit = false) => {
    const failed = (code) => setSt((cur) => !afterCommit && cur && cur.s ? { ...cur, stale: code } : { err: code })
    const n = ++seq.current
    try {
      const r = await ctx.rest('/proactive/state')
      if (!live.current || n !== seq.current) return null
      if (proactiveUsable(r)) { setSt({ s: proactiveStateOf(r) }); return proactiveStateOf(r) }
      const code = r && r.ok === false && isStr(r.code) && r.code ? r.code : 'proactive_bad_reply'
      failed(code)
    } catch (err) {
      if (!live.current || n !== seq.current) return null
      const x = parseRestError(err)
      if (!afterCommit && x.status === 404 && x.ok !== false) { setSt({ absent: true }); return null }   // an older backend: no card
      const code = isStr(x.code) && x.code ? x.code : 'unreachable'
      failed(code)
    }
    return null
  }
  // First show, then every Prep work read (each poll gives a new summary) while the route exists and nothing is open.
  useEffect(() => {
    if (skip.current) { skip.current = false; return }
    if (!started.current) { started.current = true; read(); return }
    if (st && !st.absent && !pending && !busy && !flight.current) read()
  }, [m])
  useEffect(() => {
    if (stale && pending && !busy) { setMsg({ tone: 'warn', text: 'This was closed because Ruby could not be reached. Nothing was changed.' }); setPending(null) }
  }, [stale])
  useEffect(() => {
    if (!pending || typeof ctx.setTimeout !== 'function') return undefined
    const left = pending.at + PROACTIVE_INTENT_S * 1000 - Date.now()
    const stop = ctx.setTimeout(() => { if (live.current) setTick((n) => n + 1) }, Math.max(0, left) + 50)
    return () => { if (typeof stop === 'function') stop() }
  }, [pending])

  const s = st && st.s
  const restriction = [st && st.err, st && st.stale, s && s.reason, msg && msg.code].find(proactiveRestricted)
  const offersSetup = !!(s && s.setup_required && s.can_enable && !cleanupPending(s) && !st.stale && !stale && !restriction)
  useEffect(() => { if (onSetup) onSetup(offersSetup) }, [onSetup, offersSetup])
  if (!st || st.absent) return null
  const cleanup = s && cleanupPending(s)
  const expired = !!(pending && Date.now() >= pending.at + PROACTIVE_INTENT_S * 1000)
  const locked = busy || !!pending || !!stale || !!blocked || !s || !!st.stale

  const review = async (op) => {
    if (locked || restriction || flight.current) return
    ++seq.current   // an older read must not replace the state used for this review
    flight.current = true
    const at = Date.now()   // the review's age counts from before Ruby was asked
    setBusy(true); setMsg(null)
    try {
      const pv = await ctx.rest('/proactive/intent', { method: 'POST', body: { target_profile: TARGET, op } })
      if (!live.current) return
      if (pv && pv.ok === false) { setMsg({ tone: 'bad', code: isStr(pv.code) && pv.code ? pv.code : 'error', text: proactiveErrPlain(pv.code) }); return }
      if (!proactiveUsable(pv) || !isStr(pv.intent) || !pv.intent || !Array.isArray(pv.effects) || !pv.effects.length || !pv.effects.every(isStr)) {
        setMsg({ tone: 'bad', text: 'Ruby did not give a complete answer, so this cannot be confirmed. Nothing was changed.' })
        return
      }
      setSt({ s: proactiveStateOf(pv) })   // the review carries Ruby's fresh state: the page shows that one
      if (proactiveRestricted(pv.reason)) return
      if (cleanup !== cleanupPending(pv) || (cleanup && op !== 'disable')) {
        setMsg({ tone: 'warn', text: proactiveErrPlain('stale_state') })
        return
      }
      if (op === 'enable' ? !pv.can_enable : !pv.can_disable) {
        setMsg({ tone: 'warn', code: pv.reason, text: proactiveErrPlain(pv.reason || `cannot_${op}`) })
        return
      }
      setTicks({})
      setPending({ op, pv, at })
    } catch (err) {
      const code = parseRestError(err).code
      if (live.current) setMsg({ tone: 'bad', code: isStr(code) && code ? code : 'error', text: proactiveErrPlain(code) })
    } finally { flight.current = false; if (live.current) setBusy(false) }
  }

  const need = pending ? proactiveAcks(pending.op, pending.pv) : null
  const g = missionsUsable(m) ? missionGate(m) : null
  const onButStopped = g && m.enabled && s && s.enable_required && s.stop_at !== null
  const boxes = pending && pending.op === 'enable' ? [
    ['approve', 'I approve personal meeting briefs only, for 7 days, within the limits listed above.'],
    need.ack_missions ? ['missions', pending.pv.setup_required
      ? 'Also set up and turn on prep work for personal briefs only, with every other kind of prep work off.'
      : onButStopped ? 'Also resume prep work with the choices listed above, including any automatic modes.'
      : 'Also turn prep work on, with its other choices kept exactly as listed above.'] : null,
    need.ack_stop ? ['stop', `My ${proactiveStop(pending.pv.stop_at)} stays on record. ` + (need.ack_missions
      ? 'Let prep work (with the choices listed above) and briefs run after it.' : 'Let briefs run after it.')] : null
  ].filter(Boolean) : []
  const allTicked = boxes.every(([k]) => ticks[k] === true)

  const confirm = async () => {
    const p = pending
    if (!p || busy || stale || blocked || !allTicked || Date.now() >= p.at + PROACTIVE_INTENT_S * 1000) return
    if (used.current.has(p.pv.intent)) return
    used.current.add(p.pv.intent)   // one confirmation, one request: never re-sent
    const acks = proactiveAcks(p.op, p.pv)
    setBusy(true); setMsg(null)
    let r = null
    let code = null
    try {
      r = await ctx.rest('/proactive/commit', { method: 'POST', body: { target_profile: TARGET, op: p.op, intent: p.pv.intent, ack_missions: acks.ack_missions, ack_stop: acks.ack_stop } })
      if (r && r.ok === false) code = isStr(r.code) && r.code ? r.code : 'error'
      else if (!proactiveUsable(r)) code = 'proactive_bad_reply'
      else if (proactiveRestricted(r.reason) || cleanupPending(r)) code = r.reason
    } catch (err) {
      const c = parseRestError(err).code
      code = isStr(c) && c ? c : 'error'
    }
    if (!live.current) return
    setPending(null)
    // Whatever Ruby answered, read its state again and say what it is now: a partial result is never shown as done.
    const now = await read(true)
    if (typeof reload === 'function') { skip.current = true; await reload() }
    if (!live.current) return
    const reached = (x) => !proactiveRestricted(x.reason) && (p.op === 'enable'
      ? x.state === 'on' && !x.setup_required && !x.enable_required && !proactivePause(x, null, null)
      : x.state === 'off' && !cleanupPending(x))
    if (code) setMsg({ tone: 'bad', code, text: proactiveErrPlain(code, 'commit', p.op === 'enable' ? p.pv : null, now) })
    else if (!now) setMsg({ tone: 'warn', text: readbackFailed })
    else if (cleanupPending(now)) setMsg({ tone: 'warn', code: now.reason, text: CLEANUP_NOTICE })
    else if (!reached(r) || !reached(now)) setMsg({ tone: 'warn', code: now.reason, text: 'Ruby answered, but what it reports now is not what you approved. The status above is what Ruby reports now.' })
    else setMsg(p.op === 'enable'
      ? { tone: 'ok', text: `Approved. Personal meeting briefs are on${proactiveWhen(now.expires_at) ? ` until ${proactiveWhen(now.expires_at)}` : ''}.` }
      : { tone: 'ok', text: cleanup ? 'Local previews deleted. Personal meeting briefs are still off.' : 'Personal meeting briefs are off. Prep work itself was not turned off.' })
    setBusy(false)
  }

  const head = e('h2', null, 'Personal meeting briefs')
  const again = e('button', { type: 'button', 'data-rc': 'proactive-refresh', disabled: busy || !!pending, onClick: async () => { if (await read()) setMsg(null) } }, 'Check again')
  const card = (...kids) => e('section', { className: 'rc-card', 'aria-label': 'Personal meeting briefs', 'data-rc': 'proactive', 'data-state': s ? s.state : 'unreadable' }, head, ...kids)
  if (restriction) {
    const blockedCleanup = restriction === 'cleanup_blocked'
    const other = msg && msg.code !== restriction && !(blockedCleanup && msg.tone === 'ok')
    const confirmedOff = s && !st.stale && s.reason === restriction && s.state === 'off'
    return card(blockedCleanup ? e('p', { 'data-rc': 'proactive-status' }, confirmedOff
      ? 'Personal meeting briefs are off.' : 'Check again to verify the current status of briefs.') : null,
      other ? b2Msg(msg, 'proactive-msg') : null,
      b2Msg({ tone: 'bad', code: restriction, text: proactiveErrPlain(restriction) }, other ? 'proactive-restriction' : 'proactive-msg'),
      e('div', { className: 'rc-row' }, again))
  }
  if (!s) {
    return card(e('div', { className: 'rc-msg', 'data-tone': 'warn', role: 'alert', 'data-rc': 'proactive-unreadable' },
      e('span', null, proactiveReason(st.err) || 'Ruby Controls could not read personal meeting briefs from Ruby, so nothing can be changed here.'), b2Code(st.err)),
    e('div', { className: 'rc-row' }, again), msg ? b2Msg(msg, 'proactive-msg') : null)
  }

  const until = proactiveWhen(s.expires_at)
  const pause = proactivePause(s, m, g)
  const [stText, stTone] = cleanup ? [CLEANUP_NOTICE, 'warn'] : s.state === 'on' && pause
    ? [`Approved${until ? ` until ${until}` : ''}, but not running: ${pause}`, 'warn'] : PROACTIVE_STATE_TEXT[s.state]
  const stLine = s.state === 'on' && !pause && until ? `${stText} Until ${until}.` : s.state === 'expired' && until ? `${stText} It ended ${until}.` : stText
  const cleanupResult = cleanup && msg && (msg.code === 'partial_disable:cleanup_pending' || msg.code === 'cleanup_pending')
  const status = cleanupResult ? e('div', { 'data-rc': 'proactive-status' }, b2Msg(msg, 'proactive-msg'))
    : e('div', { className: stTone === 'warn' ? 'rc-msg' : 'rc-muted', 'data-tone': stTone, 'data-rc': 'proactive-status' },
      e('span', null, stLine), b2Code(s.reason))
  const staleBox = st.stale ? e('div', { className: 'rc-msg', 'data-tone': 'warn', role: 'alert', 'data-rc': 'proactive-stale' },
    e('span', null, 'Ruby Controls could not refresh personal meeting briefs. What you see may be out of date; changes are paused until Ruby answers again.'), b2Code(st.stale)) : null
  const scope = e('div', { 'data-rc': 'proactive-scope' }, e('h3', { className: 'rc-b2-sub' }, 'What you approve'),
    e('ul', { className: 'rc-list' }, ...PROACTIVE_SCOPE.map((t, i) => e('li', { key: String(i) }, t))))
  const stopAt = proactiveWhen(s.stop_at)
  const notes = cleanup ? [] : [
    s.can_enable && s.setup_required ? e('p', { key: 'setup', className: 'rc-msg', 'data-tone': 'warn', 'data-rc': 'proactive-setup' },
      'First-time setup: prep work is not set up in this profile yet. Approving also sets it up, for personal briefs only. Every other kind of prep work stays off, and nothing is cleaned up on its own. You must separately agree to set up and turn on prep work in the review.') : null,
    s.can_enable && !s.setup_required && s.enable_required ? e('div', { key: 'enable', className: 'rc-msg', 'data-tone': 'warn', 'data-rc': 'proactive-missions' },
      e('p', null, onButStopped
        ? 'Prep work is on but paused by your Stop. Approving also lets these choices resume, including any automatic modes:'
        : 'Approving also turns prep work on with these saved choices, including any automatic modes:'),
      g && !g.notSetUp ? e('ul', { className: 'rc-list', 'data-rc': 'proactive-modes' }, ...MISSION_CAPS.map((k) => e('li', { key: k }, `${MISSION_CAP_TEXT[k][0]}: ${MISSION_MODE_TEXT[m.capabilities[k]]}`)))
        : e('p', { className: 'rc-muted' }, 'Ruby Controls could not read them here; Ruby\u2019s review lists what changes.')) : null,
    s.stop_at !== null ? e('p', { key: 'stop', className: 'rc-msg', 'data-tone': 'warn', 'data-rc': 'proactive-stop' },
      `A Stop${stopAt ? ` from ${stopAt}` : ''} is on record${stopAt ? '' : ', but its time could not be read'}. Ruby never removes a Stop.` +
      (s.can_enable ? ` With your separate agreement, ${s.enable_required || s.setup_required ? 'prep work (with the choices in the review) and ' : ''}briefs can run after it. A newer Stop pauses them again.` : '')) : null
  ].filter(Boolean)
  const cannot = !s.can_enable && s.state !== 'on' ? e('p', { className: 'rc-muted', role: 'note', 'data-rc': 'proactive-cannot' },
    proactiveReason(s.reason) || 'Ruby cannot turn briefs on right now.') : null
  const yesLabel = cleanup ? 'Yes, delete remaining previews' : pending && pending.op === 'enable' ? 'Yes, turn them on' : 'Yes, turn them off'
  const confirmBox = pending ? uiConfirm({ label: 'Check before Ruby changes anything', name: `proactive-${pending.op}`,
    title: cleanup ? 'Delete any remaining local previews? Briefs will stay off.' : pending.op === 'enable' ? 'Turn on personal meeting briefs for 7 days?' : 'Turn off personal meeting briefs and delete their previews on this computer?',
    lines: pending.pv.effects, tone: pending.op === 'enable' ? 'warn' : 'bad', danger: pending.op !== 'enable', confirmLabel: yesLabel, cancelLabel: 'Never mind',
    onConfirm: confirm, onCancel: () => setPending(null), busy, blocked: !!stale || !!blocked || expired || !allTicked, boxRef },
  ...boxes.map(([k, text]) => e('label', { key: k, className: 'rc-check', 'data-rc': `proactive-ack-${k}` },
    e('input', { type: 'checkbox', checked: ticks[k] === true, disabled: busy || expired, onChange: (ev) => { const v = ev.target.checked; setTicks((x) => ({ ...x, [k]: v })) } }),
    e('span', null, text))),
  expired ? e('p', { className: 'rc-muted', role: 'alert', 'data-rc': 'proactive-expired' }, 'This review is too old to confirm now. Close it and review again.')
    : e('p', { className: 'rc-muted' }, `Ruby says this is what will happen. Nothing changes until you ${boxes.length ? 'tick every box and ' : ''}press \u201c${yesLabel}\u201d.`)) : null
  return card(status, staleBox, cleanup ? null : scope, ...notes, cleanup ? null : cannot,
    e('p', { className: 'rc-muted', 'data-rc': 'proactive-off-note' }, cleanup
      ? (s.can_disable ? 'Review deletion to try again without turning briefs back on. Prep work settings stay unchanged.' : 'Deletion cannot be retried here right now.')
      : 'Turning briefs off also asks Ruby to delete their previews on this computer. It does not turn prep work off: prep work has its own switch above.'),
    pending ? null : e('div', { className: 'rc-row' },
      !cleanup && (s.can_enable || s.state !== 'on') ? e('button', { type: 'button', 'data-kind': 'primary', 'data-rc': 'proactive-enable', disabled: locked || !s.can_enable, onClick: () => review('enable') },
        s.state === 'on' ? 'Review a new 7 days\u2026' : 'Review turning them on\u2026') : null,
      s.can_disable ? e('button', { type: 'button', 'data-rc': 'proactive-disable', disabled: locked, onClick: () => review('disable') }, cleanup ? 'Review deleting remaining previews\u2026' : 'Turn off and delete previews\u2026') : null,
      st.stale ? again : null),
    confirmBox,
    msg && !cleanupResult ? b2Msg(msg, 'proactive-msg') : null)
}

export function MissionsPanel({ ctx, m, stale = null, reload }) {
  const usable = missionsUsable(m)
  const [draft, setDraft] = useState(usable ? draftOf(m) : null)
  const [pending, setPending] = useState(null)   // { where, op, payload, pv, at, label, done, yes, danger }
  const [busy, setBusy] = useState(false)
  const [briefsOpen, setBriefsOpen] = useState(false)   // the briefs card has a review open or is waiting for Ruby
  const [briefsSetup, setBriefsSetup] = useState(false)
  const [msg, setMsg] = useState(null)           // { tone, text, code, where }
  const [, setTick] = useState(0)
  const live = useRef(true)
  const used = useRef(new Set())
  const flight = useRef(false)                   // a request for Ruby's review is running: a second press in the same instant is ignored
  const boxRef = useFocusOnOpen(pending ? pending.pv.intent : null)   // focus moves to the confirm box when it opens
  useEffect(() => () => { live.current = false }, [])
  const rev = usable ? m.revision : null
  // Ruby's revision moved (another tab, the worker, the CLI): an open review is withdrawn; an untouched draft follows.
  useEffect(() => {
    if (!usable) return
    if (pending && pending.payload.revision !== rev) {
      setMsg({ tone: 'warn', where: pending.where, text: 'Prep work changed in Ruby while this was open, so it can no longer be confirmed. Nothing was changed; try again.' })
      setPending(null)
    }
    setDraft((d) => (!d || !draftDirty(d, m) ? draftOf(m) : d))   // edits in progress are kept (they stay bound to their base)
  }, [rev, usable])
  useEffect(() => {
    if (stale && pending) {
      setMsg({ tone: 'warn', where: pending.where, text: 'This was closed because Ruby could not be reached. Nothing was changed.' })
      setPending(null)
    }
  }, [stale])
  useEffect(() => {
    if (!pending || typeof ctx.setTimeout !== 'function') return undefined
    const left = pending.at + pending.pv.expires_in_s * 1000 - Date.now()
    const stop = ctx.setTimeout(() => { if (live.current) setTick((n) => n + 1) }, Math.max(0, left) + 50)
    return () => { if (typeof stop === 'function') stop() }
  }, [pending])

  const never = e('details', { className: 'rc-b2-more', 'data-rc': 'mission-restrictions' },
    e('summary', null, 'What Ruby will never do here'),
    e('ul', { className: 'rc-list' }, ...MISSION_NEVER.map((t, i) => e('li', { key: String(i) }, t))))
  const staleBox = stale ? e('div', { className: 'rc-msg', 'data-tone': 'warn', role: 'alert', 'data-rc': 'stale' },
    e('span', null, 'Ruby Controls could not refresh prep work from Ruby. What you see may be out of date; changes are paused until Ruby answers again.'), b2Code(stale)) : null
  const wrap = (...kids) => e('div', { className: 'rc', role: 'region', 'aria-label': 'Ruby Prep work' },
    e('div', { className: 'rc-b2-stack' }, staleBox, ...kids))
  // Personal meeting briefs: its own card and route; while Prep work has a review open, the briefs card waits (and
  // the other way round), so only one confirm is ever open on the page.
  const briefs = e(ProactiveCard, { key: 'briefs', ctx, m, stale, blocked: busy || !!pending, reload, onLock: setBriefsOpen, onSetup: setBriefsSetup })

  if (!m || m.ok !== true) {
    return wrap(e('section', { className: 'rc-card', 'aria-label': 'Prep work', 'data-rc': 'missions-unavailable' },
      e('h2', null, 'Prep work is not available'),
      e('p', null, missionErrPlain(m && m.code)),
      b2Code(isStr(m && m.code) && m.code ? m.code : 'error'),
      e('p', { className: 'rc-muted' }, 'General prep work settings cannot be changed here while this is shown.'),
      never), briefs)
  }
  if (!usable || !draft) {
    return wrap(e('section', { className: 'rc-card', 'aria-label': 'Prep work', 'data-rc': 'missions-unreadable' },
      e('h2', null, 'Prep work cannot be shown'),
      e('p', null, 'Ruby described prep work in a way this page does not understand, so nothing can be changed here.'),
      never), briefs)
  }

  const expired = !!(pending && Date.now() >= pending.at + pending.pv.expires_in_s * 1000)
  const locked = busy || !!pending || !!stale || briefsOpen
  // Every change (rule D): Ruby's review first, then an explicit confirm drawn next to the control that asked (where).
  const review = async (where, op, payload, label, done, yes, danger = false) => {
    if (busy || stale || pending || briefsOpen || flight.current) return
    flight.current = true
    setBusy(true); setMsg(null)
    try {
      const pv = await ctx.rest('/missions/intent', { method: 'POST', body: { target_profile: TARGET, op, payload } })
      if (!live.current) return
      if (!pv || pv.ok !== true || !isStr(pv.intent) || !pv.intent || !Array.isArray(pv.effects) || !pv.effects.length ||
          !pv.effects.every(isStr) || typeof pv.expires_in_s !== 'number' || pv.expires_in_s <= 0) {
        setMsg({ tone: 'bad', where, text: 'Ruby did not give a complete answer, so this cannot be confirmed. Nothing was changed.' })
        return
      }
      setPending({ where, op, payload, pv, at: Date.now(), label, done, yes, danger })
    } catch (err) {
      const code = parseRestError(err).code
      if (live.current) setMsg({ tone: 'bad', where, code: isStr(code) && code ? code : 'error', text: missionErrPlain(code) })
    } finally { flight.current = false; if (live.current) setBusy(false) }
  }
  const confirm = async () => {
    const p = pending
    if (!p || busy || stale || Date.now() >= p.at + p.pv.expires_in_s * 1000) return
    if (used.current.has(p.pv.intent) || p.payload.revision !== m.revision) return
    used.current.add(p.pv.intent)   // one confirmation, one request: never re-sent
    setBusy(true); setMsg(null)
    try {
      const r = await ctx.rest('/missions/commit', { method: 'POST', body: { target_profile: TARGET, op: p.op, payload: p.payload, intent: p.pv.intent } })
      if (!live.current) return
      setPending(null)
      setMsg(r && r.revocations_pending === true
        ? { tone: 'warn', where: p.where, text: `Done on this computer. ${p.done} ${PENDING_TEXT}` }
        : { tone: 'ok', where: p.where, text: p.done })
      await reload()
    } catch (err) {
      const code = parseRestError(err).code
      if (live.current) { setPending(null); setMsg({ tone: 'bad', where: p.where, code: isStr(code) && code ? code : 'error', text: missionErrPlain(code) }) }
    } finally { if (live.current) setBusy(false) }
  }
  const confirmAt = (where) => (pending && pending.where === where ? uiConfirm({ label: 'Check before Ruby changes anything', name: `prep-${pending.op}`,
    title: pending.label, lines: pending.pv.effects, tone: pending.danger ? 'bad' : 'warn', danger: pending.danger, confirmLabel: pending.yes, cancelLabel: 'Never mind',
    onConfirm: confirm, onCancel: () => setPending(null), busy, blocked: !!stale || expired, boxRef },
  expired ? e('p', { className: 'rc-muted', role: 'alert', 'data-rc': 'expired' }, 'This is too old to confirm now. Close it and try again.')
    : e('p', { className: 'rc-muted' }, `Ruby says this is what will happen. Nothing changes until you press \u201c${pending.yes}\u201d.`)) : null)

  const d = draft.base === m.revision || draftDirty(draft, m) ? draft : draftOf(m)
  const dirty = draftDirty(d, m)
  const g = missionGate(m)
  // A STOP pauses Missions that are on (Ruby says so, or it reports no gate and a STOP is on record): only turning
  // them off, saving, then on again resumes them; Ruby Controls refuses any other save with them on (missions_stopped).
  const stopPaused = m.enabled && (g.stopped || g.stopOnRecord)
  // Not set up: nothing here can change Missions. Held: Missions can be turned off (and modes changed with them
  // off), never turned on; Ruby Controls refuses that too (missions_held). Stop-paused: modes change only with them off.
  const capsLocked = locked || g.notSetUp || ((g.held || stopPaused) && d.enabled)
  const lockReason = g.notSetUp || locked ? null
    : g.held && d.enabled ? 'Ruby is paused: these choices stay locked while prep work is on. Turn prep work off to change them; turning it on waits until Ruby resumes.'
    : g.held ? 'Ruby is paused, so prep work cannot be turned on until Ruby resumes.'
    : stopPaused && d.enabled ? 'Your Stop pauses prep work. To start it again, turn prep work off and save, then turn it on and save: each step is checked on its own, and changing a choice never starts it again.'
    : null
  const setCap = (k, v) => setDraft((x) => ({ ...x, capabilities: { ...x.capabilities, [k]: v } }))

  const [statusText, statusTone, statusCode = null] = g.notSetUp
    ? [briefsSetup ? 'Prep work is not set up. For personal meeting briefs only, use the review below.' : 'Prep work is not set up.', 'neutral']
    : g.held ? ['Ruby is paused, so no prep work is done. You can turn prep work off or cancel something here; turning it on waits until Ruby resumes.', 'warn']
    : g.stopped && m.enabled ? ['Prep work is stopped: Ruby has prepared nothing since your Stop. To start it again, turn prep work off and save, then turn it on and save.', 'warn']
    : g.blocked ? ['Prep work is on, but Ruby says it cannot run right now. Nothing is prepared until Ruby\u2019s own check passes again.', 'warn', g.blocked]
    : m.enabled && g.stopOnRecord ? ['Prep work is on in your settings and a Stop is on record, but Ruby did not say whether that Stop pauses it, so treat it as stopped. To start it again, turn prep work off and save, then turn it on and save.', 'warn']
    : m.enabled ? ['Prep work is on. Ruby prepares things only within the choices below and its own limits.', 'ok']
    : ['Prep work is off.', 'neutral']
  // A result line sits next to the control it is about; when that row is gone, on top of the page.
  const rows = new Set(['settings', 'reset', ...m.missions.map((x) => `mission:${x.id}`), ...m.proposals.map((q) => `proposal:${q.id}`)])
  const msgAt = (where) => (msg && msg.where === where ? b2Msg(msg, 'prep-msg') : null)
  const msgTop = msg && !rows.has(msg.where) ? b2Msg(msg, 'prep-msg') : null

  const settings = e('section', { className: 'rc-card', 'aria-label': 'Prep work', 'data-rc': 'mission-settings' },
    e('h2', null, 'Prep work'),
    uiSwitchRow({ checked: d.enabled, name: 'prep', label: 'Let Ruby prepare things ahead of a deadline',
      hint: 'A meeting or conference packet, a checklist, a comparison of options. Ruby stops at the deadline.',
      disabled: locked || g.notSetUp || (g.held && !d.enabled), onChange: (v) => setDraft((x) => ({ ...x, enabled: v })) }),
    e(statusTone === 'warn' ? 'div' : 'p', { className: statusTone === 'warn' ? 'rc-msg' : 'rc-muted', 'data-tone': statusTone, 'data-rc': 'missions-status' },
      e('span', null, statusText), b2Code(statusCode)),
    stopPaused && d.enabled ? e('p', { 'data-rc': 'missions-stop-chip' }, uiPill('Paused by your Stop', { tone: 'warn' })) : null,
    e('h3', { className: 'rc-b2-sub' }, 'What Ruby may prepare'),
    ...MISSION_CAPS.map((k) => e('div', { key: k, className: 'rc-switch-row rc-b2-cap', 'data-rc': `prep-cap-${k}` },
      e('span', { className: 'rc-switch-text' }, e('strong', null, MISSION_CAP_TEXT[k][0]),
        e('span', null, MISSION_CAP_TEXT[k][1], k === 'public_research' ? ' Automatic stays off until its sources and disclosure are set up in Ruby\u2019s local setup.' : '')),
      uiSegmented({ label: MISSION_CAP_TEXT[k][0], name: `prep-${k}`, value: d.capabilities[k], disabled: capsLocked,
        options: MISSION_MODES.map((v) => [v, MISSION_MODE_TEXT[v]]), onChange: (v) => setCap(k, v) }))),
    lockReason ? e('p', { className: 'rc-muted', role: 'note', 'data-rc': 'missions-locked-reason' }, lockReason) : null,
    !g.notSetUp && !g.held && d.enabled && !m.enabled && m.stop === true ? e('p', { className: 'rc-muted', 'data-rc': 'missions-consent-note' }, 'A Stop is on record. Turning prep work on is your fresh consent from now: that Stop no longer pauses prep work.') : null,
    dirty && d.base !== m.revision ? e('p', { className: 'rc-muted', role: 'status' }, 'Ruby\u2019s prep work settings changed while you were editing. Discard your prep work changes to see the current ones, or save them to find out whether yours still apply.') : null,
    g.notSetUp ? e('div', { className: 'rc-muted', 'data-rc': 'missions-setup-note' },
      briefsSetup ? 'Other prep work needs Ruby\u2019s local setup to choose events, sources and limits.' : 'Use Ruby\u2019s local setup to choose events, sources and limits for prep work.',
      briefsSetup ? null : e('details', { className: 'rc-b2-code' }, e('summary', null, 'Show the command'), e('code', null, 'ruby_mission_setup.py'))) : null,
    e('div', { className: 'rc-row' },
      e('button', { type: 'button', 'data-kind': 'primary', 'data-rc': 'prep-save', disabled: locked || !dirty || g.notSetUp || ((g.held || stopPaused) && d.enabled),
        onClick: () => review('settings', 'configure', { revision: d.base, enabled: d.enabled, capabilities: { ...d.capabilities } }, 'Save these prep work settings?', 'Prep work settings saved.', 'Yes, save them') }, 'Save prep work settings\u2026'),
      // Named for prep work on purpose: the settings Save bar ("Not saved yet", Undo changes, Save) can be on the same screen.
      e('button', { type: 'button', 'data-rc': 'prep-undo', disabled: locked || !dirty, onClick: () => setDraft(draftOf(m)) }, 'Discard prep work changes'),
      dirty ? e('span', { className: 'rc-muted', 'data-rc': 'prep-unsaved' }, 'Prep work changes not saved yet.') : null),
    confirmAt('settings'),
    msgAt('settings'),
    never)

  const shortIds = missionShortIds(m.missions)
  const row = (x) => {
    const reason = missionReason(x)
    const [stText, tone] = reason || (Object.hasOwn(MISSION_STATE_TEXT, x.state) ? MISSION_STATE_TEXT[x.state] : ['Unknown state', 'neutral'])
    // The short label tells prep work of the same kind apart; Ruby's full code stays in its title.
    const name = `${missionKindText(x.kind)} #${shortIds.get(String(x.id))}`
    const where = `mission:${x.id}`
    const mine = !!(pending && pending.where === where)
    return e('li', { key: x.id, className: 'rc-b2-item rc-mission', 'data-mission': x.id, 'data-state': x.state },
      e('div', { className: 'rc-b2-line' },
        e('div', { className: 'rc-b2-text' },
          e('strong', null, missionKindText(x.kind)), ' ',
          e('span', { className: 'rc-muted', 'data-rc': 'mission-short', title: `Ruby\u2019s code for it: ${x.id}` }, `#${shortIds.get(String(x.id))}`)),
        uiPill(stText, { tone: tone === 'neutral' ? 'none' : tone })),
      reason ? e('p', { className: 'rc-muted', 'data-rc': 'mission-reason' }, reason[2]) : null,
      x.state === 'waiting_approval' ? e('p', { className: 'rc-muted' }, 'Approve or decline it in Ruby\u2019s local tool. This page cannot approve.') : null,
      x.state === 'complete' && SAFE_ID.test(String(x.id)) ? e('details', { className: 'rc-b2-more', 'data-rc': 'mission-viewer' },
        e('summary', null, 'How to read it'),
        e('p', { className: 'rc-muted' }, 'Read it in Ruby\u2019s local viewer on this computer: ',
          e('code', null, `ruby_mission_setup.py --data-dir <Ruby workspace> inspect ${x.id}`), ' lists its files, then ',
          e('code', null, 'ruby_mission_setup.py --data-dir <Ruby workspace> read a-<file id>'), ' shows one in your terminal.')) : null,
      mine ? null : x.state === 'complete' ? e('div', { className: 'rc-row rc-actions', role: 'group', 'aria-label': `Feedback for ${name}` },
        e('span', { className: 'rc-muted' }, 'Was it useful?'),
        ...MISSION_LABELS.map((v) => e('button', { key: v, type: 'button', disabled: locked, 'data-feedback': v, 'aria-label': `Feedback for ${name}: ${MISSION_LABEL_TEXT[v]}`,
          onClick: () => review(where, 'feedback', { revision: m.revision, id: x.id, label: v }, `Feedback for ${name}: ${MISSION_LABEL_TEXT[v]}`, `Thanks. Ruby recorded your feedback for ${name}.`, 'Send feedback') }, MISSION_ANSWER_TEXT[v])),
        e('button', { type: 'button', className: 'rc-b2-link', disabled: locked, 'aria-label': `Undo ${name}`,
          onClick: () => review(where, 'undo', { revision: m.revision, id: x.id }, `Undo ${name}?`, `${name} was undone.`, 'Yes, undo it') }, 'Undo\u2026')) : null,
      mine || !MISSION_ACTIVE.includes(x.state) ? null : e('div', { className: 'rc-row rc-actions' },
        e('button', { type: 'button', 'data-kind': 'danger', disabled: locked, 'aria-label': `Cancel ${name}`,
          onClick: () => review(where, 'cancel', { revision: m.revision, id: x.id }, `Cancel ${name}?`, `${name} was cancelled.`, 'Yes, cancel it', true) }, 'Cancel\u2026')),
      confirmAt(where),
      msgAt(where))
  }
  const ready = m.missions.filter((x) => x.state === 'complete').length
  const ordered = [...m.missions.filter((x) => x.state === 'complete'), ...m.missions.filter((x) => x.state !== 'complete')]
  const activity = e('section', { className: 'rc-card', 'aria-label': 'Ready for you', 'data-rc': 'mission-activity' },
    e('h2', null, 'Ready for you'),
    ready ? e('p', { 'data-rc': 'missions-ready' }, `${ready} prepared ${ready === 1 ? 'packet is' : 'packets are'} ready to read. Open ${ready === 1 ? 'it' : 'them'} in Ruby\u2019s local viewer on this computer (see \u201cHow to read it\u201d below); this page never shows their text.`) : null,
    e('p', { className: 'rc-muted', 'data-rc': 'mission-counts' }, missionCountsText(m.missions)),
    m.missions.length ? e('ul', { className: 'rc-b2-list' }, ...ordered.map(row))
      : e('p', { className: 'rc-muted', 'data-rc': 'missions-empty' }, g.notSetUp
        ? 'Nothing is set up, so Ruby prepares nothing.'
        : m.enabled
        ? 'Ruby prepares packets for events or deadlines you choose in Ruby\u2019s local setup.'
        : 'Prep work is off, so Ruby prepares nothing. Turn it on above to let Ruby get things ready before your deadlines.'))
  const learning = e('section', { className: 'rc-card', 'aria-label': 'Suggestions from Ruby', 'data-rc': 'mission-learning' },
    e('h2', null, 'Suggestions from Ruby'),
    e('p', { className: 'rc-muted' }, 'Ruby learns only from your answers to \u201cWas it useful?\u201d. After the same answer a few times it suggests a change here, and nothing changes until you accept. Learning never widens what Ruby may do.'),
    m.proposals.length ? e('ul', { className: 'rc-b2-list' }, ...m.proposals.map((q, i) => {
      const known = Object.hasOwn(MISSION_PROPOSAL_TEXT, q.kind)
      const what = known ? MISSION_PROPOSAL_TEXT[q.kind] : 'Unrecognised suggestion'
      const where = `proposal:${q.id}`
      return e('li', { key: q.id, className: 'rc-b2-item', 'data-proposal': q.id },
        e('div', { className: 'rc-b2-line' },
          e('div', { className: 'rc-b2-text' }, e('strong', { title: `Ruby\u2019s code for it: ${q.id}` }, what)),
          pending && pending.where === where ? null : e('div', { className: 'rc-row rc-actions' },
            e('button', { type: 'button', disabled: locked || !known, 'aria-label': `Accept suggestion ${i + 1}: ${what}`,
              onClick: () => review(where, 'decide', { revision: m.revision, id: q.id, accept: true }, `Accept: ${what}?`, 'Suggestion accepted.', 'Yes, accept it') }, 'Accept\u2026'),
            e('button', { type: 'button', disabled: locked, 'aria-label': `Reject suggestion ${i + 1}: ${what}`,
              onClick: () => review(where, 'decide', { revision: m.revision, id: q.id, accept: false }, `Reject: ${what}?`, 'Suggestion rejected.', 'Yes, reject it') }, 'No thanks\u2026'))),
        confirmAt(where),
        msgAt(where))
    })) : e('p', { className: 'rc-muted', 'data-rc': 'proposals-empty' }, 'No suggestions.'),
    e('button', { type: 'button', 'data-rc': 'prep-reset', disabled: locked || g.notSetUp,
      onClick: () => review('reset', 'reset', { revision: m.revision }, 'Forget what Ruby has learned from your answers?', 'Ruby forgot what it had learned.', 'Yes, forget it') }, 'Forget what Ruby learned\u2026'),
    confirmAt('reset'),
    msgAt('reset'))

  const expiredHold = m.hold === true && !g.held && !g.notSetUp
    ? e('p', { className: 'rc-muted', 'data-rc': 'missions-hold-expired' }, Object.hasOwn(m, 'gate') && m.gate === null
      ? 'A pause is still on record, but it has ended: Ruby says prep work is running.'
      : 'A pause is still on record, but it has ended, so it does not pause prep work.') : null
  const pendingBox = m.revocations_pending === true ? e('div', { className: 'rc-msg', 'data-tone': 'warn', role: 'status', 'data-rc': 'missions-revocations' }, PENDING_TEXT) : null
  return wrap(expiredHold, pendingBox, msgTop, settings, briefs, activity, learning)
}

// ---------- Provider choices (Beta 6): task manager, model, private messages ----------
// Ruby's provider_setup service decides through dashboard/plugin_api.py; the options are what this Hermes profile
// already has connected (supplied by Hermes on the server side, never by this page). Every change is review -> one
// confirm; nothing here signs in, asks for a credential or grants the model permission.

const PROVIDER_ROLES = [['tasks', 'Task manager'], ['model', 'Model'], ['messages', 'Private messages']]
const PROVIDER_FEATURE_TEXT = { read: 'read tasks', edit: 'edit tasks', complete: 'complete tasks', chat: 'answer prompts',
  structured: 'give structured answers', notify: 'send you private messages', feedback: 'read your replies as feedback' }
const PROVIDER_STATE_LABEL = { off: 'Not chosen', selected: 'Chosen', unavailable: 'Unavailable', changed: 'Changed in Hermes',
  needs_confirmation: 'Needs confirmation', unverified: 'Cannot be checked here' }
const PROVIDER_STATE_TONE = { selected: 'ok', unavailable: 'bad', changed: 'warn', needs_confirmation: 'warn', unverified: 'warn' }
const PROVIDER_CHANGED_TEXT = { binding: 'what it connects to', location: 'where it runs', rights: 'what it may do' }
const PROVIDER_GRANT_TEXT = {
  granted: ['ok', 'Model permission: granted for this exact route. Ruby still checks its daily limits before every request.'],
  missing: ['warn', 'Not active yet: Ruby has no model permission for this route, so it does not use it. That permission (label, model and daily limits) is granted outside this page.'],
  stale: ['warn', 'Not active: the model permission no longer matches what it was granted for, so Ruby does not use this model until it is granted again outside this page.'],
  outdated: ['warn', 'Not active: Ruby\u2019s model permission now names the provider and endpoint, and the one you gave earlier does not. Review the new disclosure and confirm it again outside this page; Ruby uses no model until then.'],
  other_route: ['warn', 'Not active: Ruby\u2019s model permission is for a different route (another provider or endpoint), so Ruby does not use this one.'],
  unverified: ['warn', 'Ruby Controls cannot check the model permission here, so this model is not shown as active.'],
  unreadable: ['bad', 'Ruby could not read its model permission, so it does not use this model.']
}
const PROVIDER_LEGACY_TASK = { todoist: 'Todoist settings', reminders: 'Reminders settings', unreadable: 'settings Ruby Controls could not read' }
const PROVIDER_LEGACY_MODEL = { 'llama.cpp': 'a local model server (llama.cpp)', 'openai-local': 'a local compatible model server', hermes: 'a model connected through Hermes', unreadable: 'model settings Ruby Controls could not read' }
const PROVIDER_CODE_TEXT = {
  needs_providers: 'This Ruby cannot offer connections yet (or its install record is missing). Update Ruby, then reload this page.',
  contract_mismatch: 'Ruby\u2019s connection files do not match the version Ruby Controls trusts. Nothing was changed. Update Ruby or Ruby Controls so they match, then reload.',
  crlf_checkout: 'Ruby\u2019s checkout has Windows line endings, so Ruby Controls does not trust its provider files. Check it out with LF line endings.',
  checkout_group_writable: 'Ruby\u2019s checkout can be changed by other users, so Ruby Controls does not run its provider code. Remove group and other write permission from it.',
  unsafe_path: 'A Ruby path is a link or is not private, so Ruby Controls does not use it. Nothing was changed.',
  invalid_settings: 'Ruby\u2019s saved connection choices are damaged, so Ruby uses none of them. \u201cTechnical details\u201d shows how to reset them.',
  unsafe_storage: 'Ruby\u2019s saved connection choices are not private to you (or are a link), so Ruby uses none of them. \u201cTechnical details\u201d shows how to fix this.',
  no_workspace: 'Ruby\u2019s workspace is missing. Install or repair Ruby first.',
  invalid_inventory: 'Hermes reported connection details that Ruby does not accept, so nothing can be chosen. Nothing was changed.',
  host_unavailable: 'Hermes has not told Ruby Controls what is connected, so nothing can be chosen right now.',
  unavailable: 'That option is not connected in Hermes right now. Nothing was changed.',
  confirm_cloud: 'A cloud model needs its disclosure confirmed first. Nothing was changed.',
  confirm_cloud_mismatch: 'The cloud disclosure changed since you read it. Read it again and confirm. Nothing was changed.',
  confirmation_not_applicable: 'Only cloud models need a disclosure confirmation. Nothing was changed.',
  no_change: 'That is already how it is. Nothing was changed.',
  intent_invalid: 'Something changed in Ruby or Hermes since you reviewed this, so it was not done. Review again.',
  intent_expired: 'This review expired. Review again.',
  unsupported_topology: TOPOLOGY_TEXT,
  provider_unavailable: 'Ruby could not be reached for your connections right now. Nothing was changed.',
  provider_bad_reply: 'Ruby answered in a form this page does not understand, so nothing can be changed here.',
  provider_host_error: 'Hermes could not tell Ruby Controls what is connected right now. Nothing was changed.',
  ruby_not_installed: 'Ruby is not installed in this profile.',
  not_ruby_profile: 'Connections are only available in the Ruby profile.'
}
// The file name and the command behind a plain sentence above: drawn only inside a closed "Technical details".
const PROVIDER_CODE_TECH = {
  invalid_settings: 'The file is providers.json. Reset it with \u201crubyctl.py providers disconnect all\u201d.',
  unsafe_storage: 'Make providers.json owner-only, or reset it with \u201crubyctl.py providers disconnect all\u201d.'
}
// The sentence never carries the code; providerErrTech is what the disclosure under it shows.
const providerErrText = (code) => PROVIDER_CODE_TEXT[code] || 'Not available right now.'
const providerErrTech = (code) => [PROVIDER_CODE_TECH[code], `Code: ${code || 'unknown'}`].filter(Boolean)
const PROVIDER_LIMITS = [
  'Each choice is optional. Ruby works with any of them left unchosen.',
  'Choosing is not permission: Ruby checks the account, recipient, cost and content again every time it uses a choice.',
  'No sign-in here. Ruby reuses what Hermes already authorized, and this page never asks for a password, token or account.',
  'Ruby never switches to another provider on its own. If a choice stops being available, it shows here and Ruby does not use it.',
  'Choosing a model does not grant Ruby permission to use it. That permission (label, model and daily limits) is granted outside this page; the row shows the command once a model is chosen. The label is your own name for it, kept in Ruby; it does not choose a Hermes account.',
  'Ruby treats every Hermes model route as remote, even one on this computer: it cannot verify where an endpoint processes requests. Work and local-only items are never sent to it, and a different provider or endpoint always needs a new confirmation.',
  'Disconnecting works even when Hermes cannot be reached, and changes nothing in Hermes.'
]

// control7: where the model permission is granted. This page shows the state only; the owner CLI previews the
// exact disclosure and grants it only for the code that preview showed (docs/PROVIDERS.md).
export function providerGrantHow(key, permission, cloud = false) {
  if (!['missing', 'stale', 'outdated', 'other_route'].includes(permission)) return null
  const cost = cloud ? ' --daily-cost-usd \u2026 --reserve-usd \u2026' : ''
  return `To give Ruby this permission, run \u201crubyctl.py providers permit model ${key} --label \u2026 --model \u2026 --scope judge --daily-requests \u2026 --daily-tokens \u2026${cost}\u201d where Ruby is installed. --label is your own name for this permission, kept in Ruby; it is not a Hermes auth profile and is not sent. It shows the exact data-sharing and cost disclosure, naming the provider and endpoint, and a code, and grants nothing until you repeat it with that code. This page does not grant it.`
}

// controls8: without a host, the same choice from the owner's terminal. Ruby's own rubyctl asks this profile's Hermes
// directly (the Python that runs Hermes, its checkout on PYTHONPATH, HERMES_HOME = the Ruby profile); tested in
// tests/test_backend_discovery.py. Shown for the default ~/.hermes install; docs/PROVIDERS.md has the general form.
export const PROVIDER_CLI = {
  status: 'HERMES_HOME=~/.hermes/profiles/ruby PYTHONPATH=~/.hermes/hermes-agent ~/.hermes/hermes-agent/venv/bin/python rubyctl.py providers status',
  select: 'HERMES_HOME=~/.hermes/profiles/ruby PYTHONPATH=~/.hermes/hermes-agent ~/.hermes/hermes-agent/venv/bin/python rubyctl.py providers select tasks <key>',
  selectModel: 'HERMES_HOME=~/.hermes/profiles/ruby PYTHONPATH=~/.hermes/hermes-agent ~/.hermes/hermes-agent/venv/bin/python rubyctl.py providers select model <key> --confirm-cloud <code>'
}
export const PROVIDER_TASKS_EXAMPLE = 'For example, Hermes Kanban appears here once this profile has the kanban toolset turned on in Hermes. Ruby only reads its board.'
function providerCliBox() {
  return cCommand('providers-cli',
    e('p', null, 'You can still choose from a terminal, in the folder of Ruby\u2019s checkout. This asks this profile\u2019s Hermes directly and changes only Ruby\u2019s choice:'),
    e('p', null, e('code', { 'data-rc': 'providers-cli-status' }, PROVIDER_CLI.status)),
    e('p', null, e('code', { 'data-rc': 'providers-cli-select' }, PROVIDER_CLI.select)),
    e('p', null, e('code', { 'data-rc': 'providers-cli-select-model' }, PROVIDER_CLI.selectModel)),
    e('p', { className: 'rc-muted' }, 'status shows what Hermes has connected, with a key for each. Use the key that status lists. For a model, status also shows the provider, the endpoint, the disclosure and its confirmation code; read it, then select with that code. If Hermes is installed somewhere else, use those paths and add --hermes-home <Hermes folder>. Reload this page afterwards to see the choice.'))
}

// controls11: how a model route's endpoint descriptor is named (the same words as Ruby's hermes_model.endpoint_text).
export function providerEndpointText(endpoint) {
  if (!isStr(endpoint) || !endpoint) return 'an endpoint Ruby Controls was not told'
  return endpoint.startsWith('hermes:') ? `Hermes\u2019 built-in endpoint for provider ${endpoint.slice(7)}` : endpoint
}
export function providerRouteText(o) {
  return isStr(o.provider) && o.provider ? `provider ${o.provider} at ${providerEndpointText(o.endpoint)}` : ''
}
export function providerOptionText(role, o) {
  const where = o.location === 'cloud' ? (role === 'model' ? 'treated as remote' : 'cloud') : o.location === 'local' ? 'local' : ''
  const route = role === 'model' ? providerRouteText(o) : ''
  const may = (o.features || []).map((f) => PROVIDER_FEATURE_TEXT[f] || f).join(', ')
  return `${o.key}${where ? ` \u00b7 ${where}` : ''}${route ? ` \u00b7 ${route}` : ''} \u00b7 may ${may}`
}


// A name a person would recognise: the option's own label when Ruby or Hermes supplies one, otherwise the key with
// its separators turned into spaces and each word capitalised ("hermes_kanban" -> "Hermes Kanban"). Display only:
// every request, and the "Technical details" of the row, keep the key.
export function providerName(key, label = null) {
  if (isStr(label) && label.trim() && label.trim().length <= 64) return label.trim()
  const words = String(key ?? '').split(/[_\-\s]+/).filter(Boolean)
  return words.length ? words.map((w) => w[0].toUpperCase() + w.slice(1)).join(' ') : String(key ?? '')
}
// The names of one row's options and saved choice. Two that would read the same keep their keys instead, so one can
// never be picked for the other; the order is Ruby's, and nothing is ranked or marked as preferred.
export function providerNames(row) {
  const names = new Map((row.options || []).map((o) => [o.key, providerName(o.key, o.label)]))
  if (row.selected && !names.has(row.selected)) names.set(row.selected, providerName(row.selected))
  const seen = new Map()
  for (const n of names.values()) seen.set(n.toLowerCase(), (seen.get(n.toLowerCase()) || 0) + 1)
  for (const [k, n] of names) if (seen.get(n.toLowerCase()) > 1) names.set(k, k)
  return names
}
const PROVIDER_WHERE = { local: 'on this computer', cloud: 'cloud service', model_cloud: 'handled as a cloud service' }
// The line a person chooses from. The key, the provider, the endpoint and "treated as remote" are providerOptionText,
// in the row's Technical details; the sentences that say where the data goes are in the cloud disclosure, in the open.
export function providerOptionPlain(role, o, name = providerName(o.key, o.label)) {
  const where = o.location === 'cloud' ? PROVIDER_WHERE[role === 'model' ? 'model_cloud' : 'cloud'] : o.location === 'local' ? PROVIDER_WHERE.local : ''
  const may = (o.features || []).map((f) => PROVIDER_FEATURE_TEXT[f] || f).join(', ')
  return `${name}${where ? ` \u00b7 ${where}` : ''} \u00b7 may ${may}`
}

// The one short line under a row's title, or null when the pill already says it (not chosen; a chosen model, whose
// permission line is its state).
export function providerStateText(role, row, host, permission = null) {
  const name = providerNames(row).get(row.selected) || ''
  if (row.state === 'off') {
    if (host !== 'supplied') return 'Nothing can be chosen here right now. To choose from a terminal, see \u201cShow the command\u201d above.'
    return row.options.length ? null : 'Nothing to choose yet. Connect one in Hermes and it appears here.'
  }
  if (row.state === 'selected' && role === 'model') return null
  if (row.state === 'selected') {
    const o = row.options.find((x) => x.key === row.selected)
    const may = o ? (o.features || []).map((f) => PROVIDER_FEATURE_TEXT[f] || f).join(', ') : ''
    return may ? `Ruby may use it to ${may}.` : 'Ruby may use it.'
  }
  if (row.state === 'unavailable') return `${name} is no longer available in Hermes, so Ruby does not use it. Reconnect it in Hermes, or choose another one or disconnect it here. Ruby will not switch on its own.`
  if (row.state === 'changed') return `${name} changed in Hermes since you chose it (${(row.changed || []).map((c) => PROVIDER_CHANGED_TEXT[c] || c).join(', ') || 'details'}), so Ruby does not use it. Review it and choose it again, or disconnect it.${role === 'model' && (row.changed || []).includes('binding') ? ' For a model this means its provider or endpoint changed: your earlier confirmation and model permission do not cover the new one.' : ''}`
  if (row.state === 'needs_confirmation') return `The cloud disclosure for ${name} changed, so Ruby does not use it until you read and confirm the new one.`
  if (row.state === 'unverified') return `${name} is saved, but Hermes has not told Ruby Controls what is connected, so it cannot be checked here and is not shown as in use. You can still disconnect it.`
  return 'Ruby reported a state this page does not know, so nothing here is shown as in use.'
}

// Secondary notes about an earlier setup: [sentence, what Technical details adds]. Folded under "More about this".
function providerLegacyText(role, legacy) {
  if (role === 'tasks' && legacy.tasks.includes('reminders')) return ['Reminders is already set up for Ruby. Check Almanac below before changing it. A to-do list chosen here takes priority.', 'Reminders is configured in collectors.json.']
  if (role === 'tasks' && legacy.tasks.length) return [`Earlier setup found: ${legacy.tasks.map((t) => PROVIDER_LEGACY_TASK[t] || t).join(' and ')}. It is kept as it is; this page does not read its credentials or change it.`, null]
  if (role === 'model' && legacy.model) return [`Earlier setup found: ${PROVIDER_LEGACY_MODEL[legacy.model] || legacy.model}. It is kept as it is; this page does not change it.`, 'The earlier model settings are in router.json.']
  if (role === 'messages') return ['If Ruby was set up before this screen, its earlier delivery settings stay where they are; this page does not read or change them.', null]
  return null
}

const providersUsable = (p) => !!(p && p.ok === true && p.roles && PROVIDER_ROLES.every(([r]) => p.roles[r] && Array.isArray(p.roles[r].options)))

const ALMANAC_STATUS = {
  detected: 'Almanac detected on this Mac.',
  absent: 'Almanac was not found on this Mac.',
  unsupported: 'Almanac is not supported on this system.',
  custom: 'A custom Almanac setup is in place. Ruby will not replace it.',
  unavailable: 'Ruby could not check for Almanac.'
}
const ALMANAC_BLOCK = {
  calendar_conflict: 'A Hermes calendar is already configured. Ruby will not replace it.',
  tasks_conflict: 'Todoist or a saved task choice (even one on hold) is already configured. Ruby will not replace it.',
  needs_calendar: 'Turn on Almanac Calendar first.',
  legacy_travel: 'Your manual travel setup has an OSRM fallback. If Apple Maps cannot estimate a route, Ruby may use OSRM. Connections leaves that setup intact.',
  settings_invalid: 'Ruby cannot verify the current settings, so do not rely on what is shown here.',
  unavailable: 'This source is unavailable.',
  demo: 'You cannot turn this on in demo mode.'
}
const ALMANAC_BLOCK_TECH = { settings_invalid: 'Pause jobs and check collectors.json before relying on this status.' }
// Shown when a source is being turned on (in its review) and under the card's "More about this".
const ALMANAC_PERMISSION = 'Access not checked. This page reads settings only. Almanac needs macOS permission for Calendars or Reminders when Ruby reads them. Enabling a source does not grant permission.'
const ALMANAC_MORE = 'Any calendar or reminder list Ruby has not been told about is treated as work. Ruby keeps other setups intact. For new Almanac selections in Connections, Ruby does not fall back to another source if a read fails.'
const ALMANAC_SOURCES = [
  ['calendar', 'Calendar', 'Ruby reads event titles, times and locations from Apple Calendar, plus calendar and account labels.'],
  ['reminders', 'Reminders', 'Ruby reads open reminder titles, lists and due dates from Apple Reminders. It discards any note previews returned by Almanac.'],
  ['travel', 'Travel', 'Almanac uses Apple Maps to estimate travel times from home or a previous event to event locations. Route locations may be sent to Apple Maps, including events Ruby later filters out.']
]

// ---- lane c (Beta 7 wave 2): Setup > Connections. One row per thing Ruby can use, a plain state line and a Change
// button that opens the picker inside the row; Ruby's own review opens right under the control that asked for it.
// Helpers here are lane-local (prefix c); the shared kit above is only called, never changed.
const C_ROLE_TEXT = {
  tasks: ['To-do list', 'Where Ruby reads your tasks.'],
  model: ['Ruby\u2019s thinking', 'The AI model that reads and writes for Ruby.'],
  messages: ['Where Ruby texts you', 'The private chat Ruby uses to reach you.']
}
// A state pill with its own hook (uiPill's hook is fixed). The words carry the state; the tone only supports them.
function cPill(text, tone, rc, props = null) {
  return e('span', { className: 'rc-pill', 'data-rc': rc, 'data-tone': tone || undefined, ...(props || {}) }, text)
}
// The top line of a row: title and one plain sentence, then whatever sits at its end (state pill, button, switch).
function cRowHead(title, desc, ...end) {
  return e('div', { className: 'rc-c-row' },
    e('span', { className: 'rc-c-text' }, e('strong', null, title), desc ? e('span', null, desc) : null), ...end)
}
function cChangeButton(open, title, rc, onClick) {
  return e('button', { type: 'button', 'data-rc': rc, 'aria-expanded': String(!!open), 'aria-label': `${open ? 'Done' : 'Change'}: ${title}`, onClick }, open ? 'Done' : 'Change')
}
// A plainly named disclosure, closed until asked for: command-line instructions ("Show the command"), secondary
// caveats ("More about this") and everything a person should not have to read ("Technical details": keys, endpoints,
// file names, Ruby's codes). A real <details>, so a keyboard and a screen reader reach it.
function cFold(label, rc, ...kids) {
  return e('details', { className: 'rc-c-fold', 'data-rc': rc || undefined }, e('summary', null, label), ...kids)
}
const cCommand = (rc, ...kids) => cFold('Show the command', rc, ...kids)
const cTech = (rc, lines) => {
  const kids = (lines || []).filter(Boolean)
  return kids.length ? cFold('Technical details', rc, ...kids.map((t, i) => e('p', { key: String(i), className: 'rc-muted' }, t))) : null
}
// A Unix time as the rest of the page prints times (t12), with the day in front.
const cStamp = (x) => {
  const d = new Date(x * 1000)
  return `${d.toLocaleDateString(undefined, { month: 'short', day: 'numeric' })}, ${t12(`${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`)}`
}

// Issue #39: Ruby's own reader for Apple Calendar and Reminders (macOS's calendar framework, no extra app). Only a
// Ruby that reports `reader` gets these rows; an older view keeps the Almanac card exactly as it was.
const BUILTIN_PERMISSION = 'Access not checked. This page reads settings only. Before Ruby can read Calendar or Reminders, macOS must allow it: run `rubyctl.py apple setup` once in Terminal. macOS then asks whether osascript may access them; osascript is the Apple program Hermes runs its background checks under. If you said no, open System Settings > Privacy & Security > Calendars (and Reminders) and turn on osascript.'
const BUILTIN_SOURCES = {
  calendar: 'Ruby reads event titles, times and locations from Apple Calendar, plus calendar and account labels. Every date of a repeating event is included.',
  reminders: 'Ruby reads open reminder titles, lists and due dates from Apple Reminders. Notes are not read.'
}
function readerRow(a, locked, review, slot) {
  const builtin = a.reader === 'builtin'
  const other = builtin ? 'almanac' : 'builtin'
  const ready = other === 'builtin' ? a.builtin === 'available' : a.availability === 'detected'
  const action = other === 'builtin' ? 'Use the built-in reader' : 'Use Almanac instead'
  const desc = builtin
    ? 'Built-in: Ruby reads Calendar and Reminders itself, with macOS\u2019s own calendar framework. No extra app is needed.'
    : 'Almanac: Ruby asks the Almanac app. The built-in reader needs no extra app; Almanac is needed only for Apple Maps travel times.'
  return e('div', { key: 'reader', className: 'rc-c-item', role: 'group', 'aria-label': 'Reader', 'data-rc': 'almanac-reader' },
    cRowHead('Reader', desc,
      cPill(builtin ? 'Built-in' : 'Almanac', 'ok', 'almanac-reader-state'),
      ready && a.availability !== 'custom' ? e('button', { type: 'button', 'data-rc': 'almanac-reader-turn', 'aria-label': action, disabled: locked,
        onClick: () => review('reader', { reader: other }, action, other === 'builtin' ? 'Ruby now uses the built-in reader.' : 'Ruby now uses Almanac.',
          'almanac-reader', other === 'builtin' ? BUILTIN_PERMISSION : ALMANAC_PERMISSION) }, `${action}\u2026`) : null),
    slot('almanac-reader'))
}

function almanacCard(a, locked, review, slot) {
  if (!a) return null
  const status = Object.hasOwn(ALMANAC_STATUS, a.availability) ? ALMANAC_STATUS[a.availability] : ALMANAC_STATUS.unavailable
  const chosen = a.reader === 'builtin' || a.reader === 'almanac'
  const builtin = a.reader === 'builtin'
  return e('section', { className: 'rc-card rc-span', 'aria-label': chosen ? 'Apple Calendar and Reminders' : 'Almanac', 'data-rc': 'provider-almanac' },
    e('h2', null, chosen ? 'Apple Calendar and Reminders' : 'Almanac'),
    e('p', { 'data-rc': 'almanac-intro' }, builtin ? 'Ruby reads them itself, with macOS\u2019s own calendar framework.' : status, ' Ruby only reads from it.'),
    cFold('More about this', 'almanac-more', e('p', { className: 'rc-muted', 'data-rc': 'almanac-permission' }, builtin ? BUILTIN_PERMISSION : ALMANAC_PERMISSION),
      chosen && !builtin ? e('p', { className: 'rc-muted', 'data-rc': 'almanac-builtin-permission' }, BUILTIN_PERMISSION) : null,
      e('p', { className: 'rc-muted' }, ALMANAC_MORE)),
    e('div', { className: 'rc-c-rows' }, chosen ? readerRow(a, locked, review, slot) : null, ...ALMANAC_SOURCES.map(([source, title, almanacDetail]) => {
      const own = builtin && source !== 'travel'
      const detail = own ? BUILTIN_SOURCES[source] : almanacDetail
      const row = a.sources?.[source]
      const on = row?.enabled === true
      const cascade = on && source === 'calendar' && a.sources.travel?.enabled === true
      // Refusals apply to turning on only. A saved source can be removed even if Almanac is gone.
      const ready = own ? a.builtin === 'available' : a.availability === 'detected'
      const blocked = !on && (row?.enabled !== false || row.block !== null || !ready)
      const held = on && source === 'reminders' && row.block === 'tasks_conflict'
      const reason = Object.hasOwn(ALMANAC_BLOCK, row?.block) ? ALMANAC_BLOCK[row.block] : ALMANAC_BLOCK.unavailable
      const action = own ? `Turn ${on ? 'off' : 'on'} ${title}` : `Turn ${on ? 'off' : 'on'} Almanac ${title}`
      const where = `almanac-${source}`
      const state = row?.block === 'settings_invalid' ? 'Unknown' : held ? 'Configured' : on ? 'On' : row?.enabled === false ? 'Off' : 'Unknown'
      // A button, not a switch: a press only asks. Ruby previews the change in the review that opens under it, and
      // the pill moves when Ruby reports the saved setting.
      return e('div', { key: source, className: 'rc-c-item', role: 'group', 'aria-label': title, 'data-rc': where },
        cRowHead(title, detail,
          cPill(state, state === 'On' ? 'ok' : state === 'Off' ? 'none' : 'warn', 'almanac-state'),
          e('button', { type: 'button', 'data-rc': 'almanac-turn', 'aria-label': action, disabled: locked || blocked,
            onClick: () => review('almanac', { source, enabled: !on },
              cascade ? `Turn off ${own ? '' : 'Almanac '}Calendar and Almanac Travel` : action,
              cascade ? `${own ? '' : 'Almanac '}Calendar and Travel turned off.` : `${own ? '' : 'Almanac '}${title} turned ${on ? 'off' : 'on'}.`, where, on ? null : own ? BUILTIN_PERMISSION : ALMANAC_PERMISSION) },
          on ? 'Turn off\u2026' : 'Turn on\u2026')),
        cascade ? e('p', { className: 'rc-muted' }, 'Turning off Calendar also turns off Almanac Travel.') : null,
        held ? e('p', { className: 'rc-muted' }, 'A saved Hermes task choice may be holding Reminders. Ruby may not read them even though they are configured.') : null,
        blocked || row?.block === 'legacy_travel' ? e('p', { className: 'rc-muted' }, reason) : null,
        blocked ? cTech('almanac-tech', [ALMANAC_BLOCK_TECH[row?.block]]) : null,
        slot(where))
    })))
}

// Separate from provider setup: no provider, permissions, scheduler or real booking involved.
function practiceView(v) {
  const ref = x => typeof x === 'string' && /^[0-9a-f]{64}$/.test(x)
  const stamp = x => Number.isSafeInteger(x) && x >= 0 && x <= 253402300799
  if (!v || Object.keys(v).length !== 3 || !['off', 'on', 'paused', 'revoked'].includes(v.state) || !ref(v.grant) ||
      !Array.isArray(v.watches) || v.watches.length > 128 || (['off', 'revoked'].includes(v.state) && v.watches.length)) return null
  return v.watches.every(w => w && Object.keys(w).length === 5 && ref(w.token) && ref(w.evidence) &&
    [w.checked_at, w.next_check, w.deadline].every(stamp) && w.checked_at <= w.next_check && w.next_check < w.deadline) ? v : null
}

const PRACTICE_STATE = { on: ['On', 'ok'], paused: ['Paused', 'warn'], revoked: ['Revoked', 'none'], off: ['Off', 'none'] }

// Synthetic practice is explicitly opened, not a new subscriber to the settings poll.
// The settings preview shares this route but never this body or confirmation flow.
const labEpoch = () => typeof gatewayActivationEpoch === 'function' ? gatewayActivationEpoch() : 0
const labFeatures = { personal: 'Personal preferences', community: 'Community capabilities' }
const labNames = { refund: 'Refund Watch', travel: 'Travel Guardian', subscription: 'Subscription Watch',
  meeting: 'Meeting Ready', warranty: 'Warranty Watch', family: 'Family Coordinator', price: 'Price Protection' }
const labText = x => typeof x === 'string' && x.length > 0
const labWords = xs => Array.isArray(xs) && xs.every(labText)
const labCodes = xs => xs.map(x => x.replaceAll('_', ' ')).join(', ') || 'none'
const labDate = x => x == null ? 'not yet' : new Date(x * 1000).toLocaleString()
const labRow = (...kids) => e('div', { className: 'rc-row' }, ...kids)
const labNote = text => e('p', { className: 'rc-muted' }, text)
const labButton = (label, onClick, kind, disabled = false) => e('button', { type: 'button', 'data-kind': kind, disabled, onClick }, label)
const labArea = (label, value, change, maxLength) => e('label', null, label, e('textarea', { value, rows: 4,
  readOnly: !change, maxLength, autoComplete: 'off', spellCheck: false, onChange: change ? ev => change(ev.target.value) : undefined }))
const labConfig = c => c && Number.isInteger(c.days) && c.days >= 1 && c.days <= 90 &&
  Number.isInteger(c.min_cents) && c.min_cents >= 0 && c.min_cents <= 100000000
const labPackage = p => p && typeof p.topic === 'string' && Object.hasOwn(labNames, p.topic) && labText(p.id) && Number.isInteger(p.version) &&
  p.approval === 'always' && p.stop === 'verified' && labConfig(p.defaults) && labText(p.complete) &&
  [p.permissions, p.require, p.triggers].every(a => labWords(a) && a.length) &&
  [p.interval, p.limit, p.schema, p.engine].every(Number.isInteger)
function labState(feature, v) {
  if (feature === 'personal') return typeof v?.can_undo === 'boolean' && Array.isArray(v.preferences) && v.preferences.every(r =>
    r && [r.id, r.summary, r.kind, r.source, r.rule].every(labText) && labWords(r.contexts) && labWords(r.topics) &&
    Number.isFinite(r.confidence) && r.evidence && Object.values(r.evidence).every(Number.isInteger) &&
    typeof r.enabled === 'boolean' && typeof r.active === 'boolean')
  return Array.isArray(v?.catalog) && v.catalog.every(labPackage) && Array.isArray(v.installed) && v.installed.every(i =>
    labPackage(i?.package) && labConfig(i.config) && typeof i.enabled === 'boolean' && labText(i.status) &&
    (i.rollback === null || labPackage(i.rollback))) && Array.isArray(v.activity) &&
    v.activity.every(a => labText(a?.id) && labText(a.event) && Number.isInteger(a.count) && Number.isInteger(a.at))
}
function labResult(feature, op, r, state) {
  if (op === 'propose') return labText(r?.summary) && Object.keys(r).length === 3 && labText(r.rule) && (r.threshold_cents === null || Number.isInteger(r.threshold_cents))
  if (op === 'simulate') return Array.isArray(r?.findings) && r.findings.every(f => labText(f?.status) && labWords(f.evidence))
  if (op === 'export') return labPackage(r?.package)
  if (op !== 'preview') return labState(feature, r)
  if (!labPackage(r?.package) || !labText(r.review) || !labWords(r.permissions) || !labWords(r.added)) return false
  const p = r.package, old = state.installed.find(i => i.package.id === p.id)
  const same = (a, b) => a.length === b.length && a.every(x => b.includes(x)) && b.every(x => a.includes(x))
  return same(r.permissions, p.permissions) && same(r.added, p.permissions.filter(x => !old?.package.permissions.includes(x))) &&
    (!old ? r.action === 'install' : old.package.topic === p.topic && (r.action === 'update' ? p.version > old.package.version
      : r.action === 'rollback' && old.rollback?.version === p.version))
}

async function labRequest(ctx, feature, request, revision, state) {
  const r = await ctx.rest('/preview', { method: 'POST', body: { target_profile: TARGET, feature, request, revision } })
  if (r?.ok !== true || !labText(r.revision) || !labResult(feature, request.op, r.result, state)) throw new Error('unverified')
  return { feature, revision: r.revision, result: r.result }
}

function PracticeLab({ ctx }) {
  const [view, show] = useState({ phase: 'closed' })
  const generation = useRef(0)
  const title = useRef(null)
  const epoch = labEpoch()
  React.useLayoutEffect(() => {
    show({ phase: 'closed' })
    return () => { generation.current++ }
  }, [ctx, epoch])
  React.useLayoutEffect(() => {
    if (view.phase !== 'closed' && view.phase !== 'busy') title.current?.focus()
  }, [view])
  const ticket = generation.current
  function current() {
    if (ticket !== generation.current) return false
    if (host.state.profile.get() === TARGET && epoch === labEpoch()) return true
    generation.current++
    show({ phase: 'closed' })
    return false
  }
  function move(next) {
    if (!current()) return
    generation.current++
    show(next)
  }
  async function run(request, feature = view.feature, draft = view.page) {
    if (!current()) return
    const started = Date.now(), n = ++generation.current
    const accept = next => {
      if (n !== generation.current) return
      show(host.state.profile.get() === TARGET && epoch === labEpoch() ? next : { phase: 'closed' })
    }
    show({ phase: 'busy' })
    const op = request.op
    try {
      if (op === 'state' && !feature) {
        const all = await Promise.allSettled(Object.keys(labFeatures).map(f => labRequest(ctx, f, request, '')))
        const found = all.filter(x => x.status === 'fulfilled').map(x => x.value)
        if (!found.length) return accept({ phase: 'absent' })
        const first = found[0]
        return accept({ phase: 'open', available: found.map(x => x.feature), feature: first.feature, state: first.result, revision: first.revision })
      }
      const { result, revision } = await labRequest(ctx, feature, request, op === 'state' ? '' : view.revision, view.state)
      const base = { phase: 'open', feature, available: view.available, revision }
      if (['propose', 'simulate', 'preview', 'export'].includes(op)) {
        accept({ ...base, state: view.state, page: { op, result, started, draft, subject: request.package } })
      } else accept({ ...base, state: result, saved: op !== 'state' })
    } catch {
      // A lost acknowledgement is not proof of rollback. Never keep or replay the prior intent.
      accept({ phase: 'error', op, feature, available: view.available })
    }
  }
  if (view.phase === 'closed') return labButton('Explore fictional practice', () => run({ op: 'state' }))
  if (view.phase === 'absent') return e('p', { role: 'status' }, 'Fictional practice is not available here.')
  const { phase, feature, state, page, available } = view
  const base = { phase: 'open', feature, state, available, revision: view.revision }
  const go = page => move({ ...base, page })
  const refresh = () => run({ op: 'state' }, feature)
  const personal = feature === 'personal'
  const error = view.op === 'propose' ? 'Could not review this preference. Reload and try one of the example phrases.'
    : view.op === 'preview' ? 'Could not review this definition. Check its format, topic and version, then reload.'
      : 'The result is unknown. Settings may have changed. Reload before trying again.'
  return e('section', { className: 'rc-card rc-lab', 'aria-label': 'Fictional practice' },
    e('h2', { tabIndex: -1, ref: title }, feature ? labFeatures[feature] : 'Fictional practice'),
    labNote('Fictional practice only. Use made-up examples. Nothing here grants access, sends alerts or runs live.'),
    labRow(...(available || []).filter(f => f !== feature).map(f => labButton(labFeatures[f], () => run({ op: 'state' }, f))),
      phase === 'open' && labButton('Reload practice', refresh), labButton('Close practice', () => move({ phase: 'closed' }))),
    phase === 'busy' ? e('p', { role: 'status' }, 'Checking practice…') : phase === 'error'
      ? e('div', null, e('p', { role: 'alert' }, error), labButton('Reload practice', refresh))
      : e(React.Fragment, null, view.saved && e('p', { role: 'status' }, 'Practice settings saved.'),
        e(personal ? PersonalLab : CommunityLab, { key: ticket, state, page, go, run })))
}

const labExamples = {
  'Family time': "Don't interrupt me with routine work matters during family time.",
  'Savings': "Be more aggressive about saving me money, but don't bother me with anything under $25 unless there's a deadline.",
  'Solo trips': "When I'm travelling alone, prioritize convenience over hotel amenities.",
  'Family trips': 'When travelling with family, prefer refundable reservations, two beds and breakfast included.',
  'Work': 'Prioritize routine work during professional time.',
  'Personal time': "Don't interrupt me with routine work matters during personal time."
}
function labPreferenceStatus(r) {
  if (!r.enabled) return 'Disabled'
  if (r.kind === 'inferred' && !r.active) {
    // Older engines describe a pause only in the summary. Never derive its end from review_at.
    const pause = Number.isSafeInteger(r.pause_until) && r.pause_until > 0 && r.pause_until <= 253402300799
      ? `Temporary pause until ${labDate(r.pause_until)} (as of last refresh). ` : ''
    return `${pause}No lasting preference learned from feedback. Disable turns off this entire preference, including any pause.`
  }
  return `${r.active ? 'Active' : 'Inactive'} · ${r.kind} · ${r.source} · ${Math.round(r.confidence * 100)}% confidence`
}

function PersonalLab({ state, page, go, run }) {
  const [text, setText] = useState(page?.text || '')
  const back = labButton('Cancel', () => go())
  if (page?.op === 'delete') return e('div', null, e('strong', null, page.row.summary),
    e('p', null, 'Deleting clears undo history and cannot be undone.'),
    labRow(back, labButton('Delete permanently', () => run({ op: 'delete', id: page.row.id }), 'danger')))
  if (page?.op === 'propose') {
    const proposal = page.result, id = page.draft.id
    const old = state.preferences.find(r => id ? r.id === id : r.rule === proposal.rule)
    return e('div', null, e('h3', null, 'Review this instruction'), old && e('p', null, `Replaces: ${old.summary}`),
      e('strong', null, proposal.summary), e('p', null, 'Saving turns this on and replaces overlapping learned patterns.'),
      labRow(back, labButton('Revise wording', () => go(page.draft)), labButton(id ? 'Save changes' : 'Save preference',
        () => run(id ? { op: 'edit', id, proposal } : { op: 'confirm', proposal }), 'primary')))
  }
  const target = page?.id && state.preferences.find(r => r.id === page.id)
  if (target && ['pattern', 'exact'].includes(target.rule)) {
    const choose = choice => go({ op: 'correct', id: target.id, choice })
    return e('div', null, e('h3', null, 'Correct this preference'),
      e('p', null, `Current: ${target.summary}`),
      e('p', null, `Only for this situation · ${labCodes(target.topics)} · exact contexts: ${labCodes(target.contexts)}.`),
      labNote('This keeps the routine and deadline conditions above. It turns on an explicit preference that takes priority over general rules.'),
      page.choice ? e(React.Fragment, null,
        e('strong', null, page.choice === 'prioritize' ? 'Prioritize these suggestions.' : 'Lower priority and defer only when there is no deadline.'),
        labRow(back, labButton('Save changes', () => run({ op: 'edit', id: target.id, proposal: { choice: page.choice } }), 'primary')))
        : labRow(back, labButton('Prioritize', () => choose('prioritize')), labButton('Lower priority', () => choose('lower'))))
  }
  const draft = { op: 'draft', text, id: page?.id }
  return e('div', null,
    page?.id && e('p', null, `Replace: ${state.preferences.find(r => r.id === page.id).summary}`),
    e('p', null, 'Choose a phrase to start. You can change the dollar amount. Ruby checks the wording before you save.'),
    labRow(...Object.entries(labExamples).map(([label, phrase]) => labButton(label, () => setText(phrase)))),
    labArea('What should Ruby remember?', text, setText, 512),
    labRow(page && back, labButton('Review preference', () => run({ op: 'propose', text }, undefined, draft), 'primary', !text.trim()),
      !page && state.can_undo && labButton('Undo last change', () => run({ op: 'undo' }))),
    !page && e('h3', null, 'What Ruby remembers'),
    !page && !state.preferences.length && labNote('No preferences yet.'),
    !page && state.preferences.map(r => e('section', { key: r.id, className: 'rc-c-item', 'aria-label': r.summary },
      e('strong', null, r.summary), e('p', null, labPreferenceStatus(r)),
      e('p', null, `Applies to ${labCodes(r.topics)} · ${r.contexts.length ? labCodes(r.contexts) : 'all contexts'}`),
      Object.keys(r.evidence).length > 0 && e('p', null, Object.entries(r.evidence).map(([k, v]) => `${k}: ${v}`).join(' · ')),
      labNote(`Created ${labDate(r.created_at)} · Updated ${labDate(r.updated_at)} · Last confirmed: ${labDate(r.last_confirmed)} · Review ${labDate(r.review_at)}`),
      labRow(labButton('Edit preference', () => go({ op: 'draft', id: r.id })),
        r.enabled && labButton('Disable preference', () => run({ op: 'disable', id: r.id })),
        labButton('Delete preference', () => go({ op: 'delete', row: r }), 'danger')))))
}

const labMoney = cents => `$${(cents / 100).toFixed(2)}`
const labTitle = p => `${labNames[p.topic]} · v${p.version} · ${p.id}`
function labCutoff(p) {
  if (p.topic === 'price') return labNote('Minimum saving is the old price minus the new price. A verified, eligible drop at or above this amount can match without a due date. Personal preferences may still keep it quiet.')
  if (p.topic === 'subscription' && p.triggers.includes('increase')) return labNote('For a verified increase, Minimum applies to the rise in price. An increase can match without a due date. A renewal alone needs a date. Personal preferences may still keep a match quiet.')
  return null
}
const labWatchStatus = status => status === 'ready' ? 'Watch matched before personal preferences'
  : status === 'limit' ? 'Watch match limit reached' : status === 'missing_grants' ? 'Missing permissions' : labCodes([status])
function labActivity(a) {
  // Scan counts combine openings and closures, not just new matches.
  if (a.event !== 'ready' && a.event !== 'limit') return `${labCodes([a.event])}${a.count ? ` (${a.count})` : ''}`
  return `${a.count} watch result${a.count === 1 ? '' : 's'} before personal preferences${a.event === 'limit' ? ' · match limit reached' : ''}`
}
const labDefinition = p => e('div', null,
  labCutoff(p),
  e('p', null, `Sources: ${labCodes(p.permissions)}. Always ask for approval.`),
  e('p', null, `Require all: ${labCodes(p.require)}. Check when any apply: ${labCodes(p.triggers)}. Stop on verified completion: ${labCodes([p.complete])}.`),
  labNote(`Defaults: ${p.defaults.days} days ahead · minimum ${labMoney(p.defaults.min_cents)} · interval ${p.interval} seconds · up to ${p.limit} findings per scan · format ${p.schema}, engine ${p.engine}`))

function LabBuilder({ page, run, back }) {
  const p = page.pkg, configure = page.op === 'configure'
  const cfg = page.config || p.defaults
  const [days, setDays] = useState(String(cfg.days))
  const [amount, setAmount] = useState((cfg.min_cents / 100).toFixed(2))
  const [triggers, setTriggers] = useState(page.triggers || p.triggers)
  const [docs, setDocs] = useState(page.docs ?? p.permissions.includes('documents'))
  const [invalid, setInvalid] = useState(false)
  const config = { days: Number(days), min_cents: Math.round(Number(amount) * 100) }
  const valid = labConfig(config) && /^\d{1,2}$/.test(days) && /^\d{1,7}(?:\.\d{1,2})?$/.test(amount) && triggers.length > 0
  const definition = { ...p, defaults: config, triggers, version: page.next || p.version }
  if (!configure && p.topic === 'meeting' && !docs) {
    definition.permissions = ['calendar']
    definition.require = ['meeting']
  }
  const submit = simulate => {
    if (!valid) return setInvalid(true)
    if (simulate) return run({ op: 'simulate', package: configure ? p : definition, config }, undefined, { ...page, config, triggers, docs })
    run(configure ? { op: 'configure', id: p.id, config } : { op: 'preview', raw: JSON.stringify(definition) })
  }
  return e('div', null, e('h3', null, labTitle(configure ? p : definition)), labCutoff(configure ? p : definition),
    labRow(e('label', null, 'Look ahead (1–90 days)', e('input', { type: 'text', inputMode: 'numeric', value: days, onChange: ev => setDays(ev.target.value) })),
      e('label', null, p.topic === 'price' ? 'Minimum saving ($0–1,000,000)' : 'Minimum ($0–1,000,000)', e('input', { type: 'text', inputMode: 'decimal', value: amount, onChange: ev => setAmount(ev.target.value) }))),
    !configure && e('fieldset', { className: 'rc-options' }, e('legend', null, 'Check when any apply (choose at least one)'),
      ...p.triggers.map(t => e('label', { key: t, className: 'rc-check' }, e('input', { type: 'checkbox', checked: triggers.includes(t),
        onChange: ev => setTriggers(ev.target.checked ? [...triggers, t] : triggers.filter(x => x !== t)) }), labCodes([t]))),
      p.topic === 'meeting' && p.permissions.includes('documents') && e('label', { className: 'rc-check' },
        e('input', { type: 'checkbox', checked: docs, onChange: ev => setDocs(ev.target.checked) }), 'Require research, documents and talking points')),
    invalid && !valid && e('p', { role: 'alert' }, 'Use whole days, a dollar amount with at most two decimals and at least one condition.'),
    labRow(back, labButton('Test these settings', () => submit(true)),
      labButton(configure ? 'Save configuration' : 'Review definition', () => submit(false), 'primary')))
}

function CommunityLab({ state, page, go, run }) {
  const [raw, setRaw] = useState('')
  const back = labButton('Back to library', () => go())
  const p = page?.result?.package || page?.pkg
  const { catalog, installed, activity } = state
  const simulate = (pkg, config) => labButton('Simulate', () => run({ op: 'simulate', package: pkg, ...(config ? { config } : {}) }))
  if (page?.op === 'import') return e('div', null,
    labArea('Paste an exported definition (JSON)', raw, setRaw, 12000),
    labRow(back, labButton('Review import', () => run({ op: 'preview', raw }), 'primary', !raw.trim())))
  if (page?.op === 'export') return e('div', null, labNote('Copy this definition to share it. Settings and activity are not included.'),
    labArea('Exported definition', JSON.stringify(p, null, 2)), back)
  if (page?.op === 'simulate') return e('div', null, e('h3', null, `Simulation: ${labTitle(page.subject)}`),
    e('p', null, 'Made-up evidence only. No access requested. This tests the watch before personal preferences, not final previews.'),
    labCutoff(page.subject),
    !page.result.findings.length && e('p', null, 'No match for this example.'),
    ...page.result.findings.map((f, i) => e('p', { key: i }, `${f.status === 'ready' ? 'Watch match' : f.status} · ${labCodes(f.evidence)}${f.cents == null ? '' : ` · ${labMoney(f.cents)}`}${f.due == null ? '' : ` · due ${labDate(f.due)}`}`)),
    labRow(back, page.draft && labButton(page.draft.op === 'preview' ? 'Return to review' : 'Return to settings', () => go(page.draft))))
  if (page?.op === 'preview') {
    const { action, review, added, permissions } = page.result
    const old = installed.find(i => i.package.id === p.id)?.package
    const removed = (old?.permissions || []).filter(s => !permissions.includes(s))
    const commit = () => {
      const age = Date.now() - page.started
      if (age < 0 || age >= 900000) return go({ op: 'expired' })
      run(action === 'rollback' ? { op: action, id: p.id, review } : { op: action, package: p, review })
    }
    return e('div', null, e('h3', null, labTitle(p)), old && labNote(`Replaces version ${old.version}`),
      e('strong', null, `Added: ${labCodes(added)} · Removed: ${labCodes(removed)}`), labDefinition(p),
      e('p', null, 'Starts disabled with the defaults above. No permissions granted. Review valid for up to 15 minutes.'),
      labRow(back, simulate(p), labButton({ install: 'Install disabled', update: 'Update disabled', rollback: 'Roll back disabled' }[action], commit, 'primary')))
  }
  if (page?.op === 'expired') return e('div', null, e('p', { role: 'alert' }, 'Review expired. Review the definition again.'), back)
  if (page?.op === 'uninstall') return e('div', null, e('strong', null, labTitle(p)),
    e('p', null, 'This removes the capability, its settings, previous version and activity.'),
    labRow(back, labButton('Confirm uninstall', () => run({ op: 'uninstall', id: p.id }), 'danger')))
  if (page) return e(LabBuilder, { page, run, back })
  const item = (pkg, entry) => {
    const id = pkg.id
    return e('section', { key: id, className: 'rc-c-item', 'aria-label': labTitle(pkg) },
      e('strong', null, labTitle(pkg)),
      entry && e('p', null, `${entry.enabled ? 'On for practice' : 'Off'} · ${labWatchStatus(entry.status)} · Last check: ${labDate(entry.last_scan)}`),
      entry && labNote(`Current: ${entry.config.days} days ahead · minimum ${labMoney(entry.config.min_cents)}`),
      e('details', null, e('summary', null, 'Requirements and permissions'), labDefinition(pkg)),
      labRow(simulate(pkg, entry?.config), entry ? e(React.Fragment, null,
        labButton('Configure', () => go({ op: 'configure', pkg, config: entry.config })),
        labButton(entry.enabled ? 'Disable for practice' : 'Enable for practice', () => run({ op: entry.enabled ? 'disable' : 'enable', id })),
        labButton('Export', () => run({ op: 'export', id })),
        labButton('Create update', () => go({ op: 'build', pkg, next: pkg.version + 1 })),
        entry.rollback && labButton('Review rollback', () => run({ op: 'preview', raw: JSON.stringify(entry.rollback) })),
        labButton('Uninstall', () => go({ op: 'uninstall', pkg }), 'danger'))
        : e(React.Fragment, null, labButton('Customize template', () => go({ op: 'build', pkg })),
          labButton('Review installation', () => run({ op: 'preview', raw: JSON.stringify(pkg) }), 'primary'))))
  }
  return e('div', null, labRow(labButton('Import definition', () => go({ op: 'import' })), labNote('One capability per topic. Import a newer version to update.')),
    e('h3', null, 'Installed for practice'), !installed.length && labNote('Choose a template below to get started.'),
    ...installed.map(i => item(i.package, i)),
    e('details', null, e('summary', null, `Activity (${activity.length})`), activity.length ? labNote('Watch results count matches and can include resolved items. They are not final preview counts.') : labNote('No activity yet.'),
      ...activity.map((a, i) => e('p', { key: i }, `${labDate(a.at)} · ${a.id} · ${labActivity(a)}`))),
    e('h3', null, 'Available templates'), ...catalog.filter(x => !installed.some(i => i.package.topic === x.topic)).map(x => item(x)))
}

function PracticePanel({ ctx, stale }) {
  const [view, setView] = useState(null)
  const [pending, setPending] = useState(null)   // { id, where (a watch token, or null for the whole card), label, explain, body }
  const [busy, setBusy] = useState(false)
  const [failed, setFailed] = useState(false)   // false, or the reason (a code) Ruby's answer could not be used
  const seq = useRef(0)
  const pid = useRef(0)
  const boxRef = useFocusOnOpen(pending ? pending.id : null)
  const request = useCallback(async body => {
    const n = ++seq.current
    setBusy(true)
    setPending(null)
    try {
      const result = practiceView(await ctx.rest('/practice', body ? { method: 'POST', body } : {}))
      if (n === seq.current) { setView(result); setFailed(result ? false : 'bad_reply') }
    } catch (err) {
      const x = parseRestError(err)
      if (n === seq.current) { setView(null); setFailed(x.status !== 404 && (isStr(x.code) && NOTICE_SAFE_CODE.test(x.code) ? x.code : 'error')) }
    } finally { if (n === seq.current) setBusy(false) }
  }, [ctx])
  useEffect(() => { request(); return () => { seq.current++ } }, [request])
  useEffect(() => { if (stale) setPending(null) }, [stale])
  if (!view && !failed) return null
  const locked = busy || !!stale
  const button = (label, op, explain, token) => e('button', { type: 'button', 'data-rc': `practice-${op}`,
    disabled: locked || !!pending, onClick: () => setPending({ id: ++pid.current, where: token || null, label, explain,
      body: { op, target_profile: TARGET, grant: view.grant, ...(token ? { token } : {}) } }) }, label)
  // The confirm opens next to the button that asked: under the card's own buttons, or inside that watch's row.
  const confirmAt = (where) => (pending && pending.where === where ? uiConfirm({ label: 'Review practice change', name: 'practice', title: pending.explain,
    confirmLabel: `Confirm: ${pending.label}`, onConfirm: () => request(pending.body), onCancel: () => setPending(null), busy, blocked: !!stale, boxRef }) : null)
  const state = view?.state
  return e('section', { className: 'rc-card rc-span', 'aria-label': 'Practice watches', 'data-rc': 'practice', 'data-state': state || 'unavailable' },
    e('h2', null, 'Practice watches'),
    e('p', null, 'Fictional personal bookings only. No accounts are read, no messages are sent and no bookings change.'),
    e('div', { className: 'rc-row' },
      // Ruby answering "not available" is an expected answer, not a failure: a neutral pill and one calm line.
      failed ? cPill('Not available', 'none', 'practice-state', { role: 'status' })
        : cPill(PRACTICE_STATE[state][0], PRACTICE_STATE[state][1], 'practice-state', { role: 'status' }),
      e('button', { type: 'button', disabled: busy, onClick: () => request() }, 'Refresh watches'),
      view && (state === 'on' ? button('Pause', 'pause', 'Stop checks and keep the evidence for review.')
        : button(state === 'paused' ? 'Resume' : 'Opt in', 'opt-in', 'Allow local checks of fictional evidence in practice mode.')),
      ['on', 'paused'].includes(state) && button('Revoke', 'revoke', 'Stop checks and clear all active practice evidence.')),
    failed ? e('p', { className: 'rc-muted' }, 'Practice watches are not available right now.') : null,
    failed ? cTech('practice-tech', ['Unavailable or changed. Refresh in a strict synthetic shadow profile to check the current state.', `Code: ${failed}`]) : null,
    confirmAt(null),
    view && view.watches.length === 128 && e('p', null, 'Showing the first 128 watches by deadline. Pause and revoke apply to all watches.'),
    view && !view.watches.length && e('p', null, 'No active practice watches.'),
    view && view.watches.length ? e('div', { className: 'rc-c-rows' }, ...view.watches.map((w, i) => e('div', { key: w.token, className: 'rc-c-item', role: 'group', 'aria-label': `Watch ${i + 1}`, 'data-rc': 'practice-watch' },
      e('details', { className: 'rc-c-fold' }, e('summary', null, `Watch ${i + 1}: show details`),
        e('p', { style: { overflowWrap: 'anywhere' } }, `Evidence reference: ${w.evidence}`),
        e('p', null, `Verified: ${cStamp(w.checked_at)} \u00b7 Next check: ${cStamp(w.next_check)} \u00b7 Deadline: ${cStamp(w.deadline)}`)),
      e('div', { className: 'rc-row' },
        button('Correct', 'correct', `Dismiss incorrect watch ${i + 1}. No replacement text is saved.`, w.token),
        button('Forget', 'forget', `Remove the evidence for watch ${i + 1} and suppress its replay.`, w.token)),
      confirmAt(w.token)))) : null)
}

export function ProvidersPanel({ ctx, p, stale = null, reload }) {
  const [fullText, setFullText] = useState(false)
  const [pick, setPick] = useState({})          // role -> option key being considered
  const [ack, setAck] = useState({})            // role -> confirm code of the disclosure the user ticked as read
  const [open, setOpen] = useState(null)        // the role whose picker is open: one at a time, never preset
  const [pending, setPending] = useState(null)  // { op, payload, pv, at, label, done, fp, where, note }
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState(null)          // { tone, text, where, code }: drawn in the row it is about
  const [, setTick] = useState(0)
  const live = useRef(true)
  const used = useRef(new Set())
  const reviewRef = useFocusOnOpen(pending ? pending.pv.intent : null)
  useEffect(() => () => { live.current = false }, [])
  const fp = p && p.fingerprint
  // Ruby or Hermes changed what the review was made on: it is withdrawn (the backend refuses it anyway).
  useEffect(() => {
    if (pending && pending.fp !== fp) {
      setPending(null)
      setMsg({ tone: 'warn', where: pending.where, text: 'Your connections changed in Ruby or Hermes since you reviewed this, so it can no longer be confirmed. Nothing was changed; review again.' })
    }
  }, [fp])
  useEffect(() => {
    if (stale && pending) {
      setPending(null)
      setMsg({ tone: 'warn', where: pending.where, text: 'The open review was withdrawn because Ruby could not be reached. Nothing was changed.' })
    }
  }, [stale])
  useEffect(() => {
    if (!pending || typeof ctx.setTimeout !== 'function') return undefined
    const left = pending.at + pending.pv.expires_in_s * 1000 - Date.now()
    const stop = ctx.setTimeout(() => { if (live.current) setTick((n) => n + 1) }, Math.max(0, left) + 50)
    return () => { if (typeof stop === 'function') stop() }
  }, [pending])

  // The same collapsed card as Setup's "Limits that never change" and "Permissions and sources" (.rc-fold is theirs).
  const limits = e('details', { className: 'rc-card rc-fold', 'aria-label': 'Good to know about connections', 'data-rc': 'provider-limits' },
    e('summary', null, e('h2', null, 'Good to know')),
    e('ul', { className: 'rc-list' }, ...PROVIDER_LIMITS.map((t, i) => e('li', { key: String(i) }, t))))
  // The reason code is not part of the sentence; it is in a disclosure, so a keyboard and a screen reader reach it.
  const staleBox = stale ? e('div', { className: 'rc-msg rc-span', 'data-tone': 'warn', role: 'alert', 'data-rc': 'stale' },
    e('span', null, 'Ruby Controls could not refresh your connections. What you see may be out of date; changes are paused until Ruby answers again.'),
    cTech('stale-tech', [`Code: ${String(stale)}`])) : null
  const wrap = (...kids) => e('div', { className: 'rc rc-c', role: 'region', 'aria-label': 'Ruby Connections' },
    e('div', { className: 'rc-grid' }, staleBox, ...kids, e(PracticePanel, { key: 'practice', ctx, stale }), limits))

  if (!p || p.ok !== true) {
    return wrap(e('section', { className: 'rc-card rc-span', 'aria-label': 'Connections', 'data-rc': 'providers-unavailable' },
      e('h2', null, 'Connections'),
      e('p', null, e('strong', null, 'Connections are not available right now.')),
      e('p', { 'data-rc': 'provider-reason' }, providerErrText(p && p.code)),
      e('p', { className: 'rc-muted' }, 'Nothing on this page can choose or change a connection while this is shown.'),
      cTech('provider-tech', providerErrTech(p && p.code))))
  }
  if (!providersUsable(p)) {
    return wrap(e('section', { className: 'rc-card rc-span', 'aria-label': 'Connections' },
      e('h2', null, 'Connections'),
      e('div', { className: 'rc-msg', 'data-tone': 'warn', 'data-rc': 'providers-unreadable' },
        'Ruby reported your connections in a form this page does not understand, so nothing can be changed here.')))
  }

  const expired = !!(pending && Date.now() >= pending.at + pending.pv.expires_in_s * 1000)
  const locked = busy || !!pending || !!stale
  // where: the row that asked (a role, or almanac-<source>); the review and its outcome are drawn there.
  const review = async (op, payload, label, done, where, note = null) => {
    if (busy || stale) return
    setBusy(true); setMsg(null)
    try {
      const pv = await ctx.rest('/providers/intent', { method: 'POST', body: { target_profile: TARGET, op, payload } })
      if (!live.current) return
      if (!pv || pv.ok !== true || !isStr(pv.intent) || !pv.intent || !Array.isArray(pv.effects) || !pv.effects.length ||
          !pv.effects.every(isStr) || typeof pv.expires_in_s !== 'number' || pv.expires_in_s <= 0) {
        setMsg({ tone: 'bad', where, text: 'Ruby Controls did not return a complete review, so this cannot be confirmed. Nothing was changed.' })
        return
      }
      setPending({ op, payload, pv, at: Date.now(), label, done, fp, where, note })
    } catch (err) {
      const code = parseRestError(err).code
      if (live.current) setMsg({ tone: 'bad', where, code, text: `Not reviewed: ${providerErrText(code)}` })
    } finally { if (live.current) setBusy(false) }
  }
  const confirm = async () => {
    const q = pending
    if (!q || busy || stale || Date.now() >= q.at + q.pv.expires_in_s * 1000 || q.fp !== fp) return
    if (used.current.has(q.pv.intent)) return
    used.current.add(q.pv.intent)   // one confirmation, one request: never re-sent
    setBusy(true); setMsg(null)
    try {
      const r = await ctx.rest('/providers/commit', { method: 'POST', body: { target_profile: TARGET, op: q.op, payload: q.payload, intent: q.pv.intent } })
      if (!live.current) return
      setPending(null)
      setPick({}); setAck({}); setOpen(null)
      setMsg(r && r.model_permission === 'unconfirmed'
        ? { tone: 'warn', where: q.where, text: `Done by Ruby \u2014 ${q.done} Ruby could not confirm that its model permission was withdrawn; it uses no model it cannot confirm.` }
        : { tone: 'ok', where: q.where, text: `Done by Ruby \u2014 ${q.done}` })
      await reload()
    } catch (err) {
      const code = parseRestError(err).code
      if (live.current) { setPending(null); setMsg({ tone: 'bad', where: q.where, code, text: `Not changed: ${providerErrText(code)}` }) }
    } finally { if (live.current) setBusy(false) }
  }
  // Ruby's own preview words and the one Confirm, placed by slot() in the row that asked.
  const reviewBox = pending ? uiConfirm({ label: 'Review before Ruby changes anything', title: pending.label, name: `provider-${pending.op}`, tone: 'info',
    boxRef: reviewRef, onConfirm: confirm, onCancel: () => setPending(null), busy, blocked: !!stale || expired },
  e('p', { className: 'rc-muted' }, 'Ruby says this change will:'),
  e('ul', { className: 'rc-list', 'data-rc': 'effects' }, ...pending.pv.effects.map((t, i) => e('li', { key: String(i) }, t))),
  pending.note ? e('p', { 'data-rc': 'review-note' }, pending.note) : null,
  expired ? e('p', { className: 'rc-muted', role: 'alert', 'data-rc': 'expired' }, 'This review expired. Cancel and review again.')
    : e('p', { className: 'rc-muted' }, `Nothing changes unless you confirm. This review is valid for ${Math.max(1, Math.round(pending.pv.expires_in_s / 60))} min.`)) : null
  // A refusal says what happened in a sentence; Ruby's code for it is in the disclosure right under the message.
  const msgAt = (where) => (msg && (msg.where || null) === where ? e('div', { className: 'rc-c-note' },
    e('div', { className: 'rc-msg', 'data-tone': msg.tone, role: 'status', 'data-rc': 'provider-msg' }, msg.text),
    msg.code ? cTech('provider-msg-tech', providerErrTech(msg.code)) : null) : null)
  const slot = (where) => [msgAt(where), pending && pending.where === where ? reviewBox : null]

  const hostBox = p.host === 'supplied' ? null
    : e('div', { className: 'rc-msg rc-span', 'data-tone': 'warn', role: 'status', 'data-rc': 'providers-host' },
      p.host === 'error'
        ? 'Hermes could not tell Ruby Controls what is connected just now, so nothing can be chosen here. Saved choices are not shown as in use. Disconnecting still works.'
        : 'Hermes has not told Ruby Controls what is connected, so nothing can be chosen here yet. Saved choices are shown but cannot be checked. Disconnecting still works.')
  const cliBox = p.host === 'supplied' ? null : providerCliBox()
  // Opening or closing a picker forgets what was picked and ticked: nothing is carried over or pre-confirmed.
  const toggle = (role) => { setOpen((o) => (o === role ? null : role)); setPick({}); setAck({}) }

  const item = ([role]) => {
    const [title, desc] = C_ROLE_TEXT[role]
    const row = p.roles[role]
    const opts = row.options
    const names = providerNames(row)
    const isOpen = open === role
    const want = isOpen && pick[role] !== undefined && opts.some((o) => o.key === pick[role]) ? pick[role] : null
    const opt = want ? opts.find((o) => o.key === want) : null
    const cloud = !!(opt && opt.location === 'cloud')
    const acked = cloud && ack[role] === opt.confirm_code
    const same = want !== null && want === row.selected && row.state === 'selected'
    const legacy = providerLegacyText(role, p.legacy)
    const grant = role === 'model' && row.state === 'selected' ? (PROVIDER_GRANT_TEXT[p.model_permission || 'unverified'] || PROVIDER_GRANT_TEXT.unverified) : null
    // The option text names what the alias is bound to NOW; shown as the current choice only while it is that choice.
    const chosen = row.selected && row.state === 'selected' ? opts.find((o) => o.key === row.selected) : null
    const how = grant ? providerGrantHow(row.selected, p.model_permission, !!(chosen && chosen.location === 'cloud')) : null
    // The pill names the choice only while Ruby may use it; a model without its permission is never shown as in use.
    const inUse = row.state === 'selected' && (role !== 'model' || p.model_permission === 'granted')
    const known = Object.hasOwn(PROVIDER_STATE_LABEL, row.state)
    const explain = providerStateText(role, row, p.host, p.model_permission)
    const name = `rc-pv-${role}`
    // Secondary caveats: in the open inside the picker (where a choice or a disconnect is made), folded at rest.
    const caveats = [
      legacy ? e('p', { key: 'legacy', className: 'rc-muted', 'data-rc': `legacy-${role}` }, legacy[0]) : null,
      role === 'tasks' && row.state === 'off' && p.host === 'supplied' && !opts.length
        ? e('p', { key: 'example', className: 'rc-muted', 'data-rc': 'provider-example' }, PROVIDER_TASKS_EXAMPLE) : null,
      role === 'tasks' && p.almanac ? e('p', { key: 'hold', className: 'rc-muted', 'data-rc': 'provider-hold' }, 'Disconnecting a to-do list chosen here puts older task sources on hold until you explicitly re-enable them.') : null
    ].filter(Boolean)
    // Everything raw: the key, and for a model its provider, its endpoint and "treated as remote". The options are
    // listed only while the picker is open, so a changed choice is never described by what it is bound to now.
    const tech = [
      row.selected ? e('p', { key: 'current', className: 'rc-muted' }, 'Your choice: ', e('span', { 'data-rc': 'provider-current' }, chosen ? providerOptionText(role, chosen) : row.selected)) : null,
      isOpen && opts.length ? e('p', { key: 'offered', className: 'rc-muted' }, 'Connected in Hermes:') : null,
      isOpen && opts.length ? e('ul', { key: 'options', className: 'rc-list rc-muted', 'data-rc': 'provider-tech-options' }, ...opts.map((o) => e('li', { key: o.key }, providerOptionText(role, o)))) : null,
      legacy && legacy[1] ? e('p', { key: 'legacy', className: 'rc-muted' }, legacy[1]) : null,
      known ? null : e('p', { key: 'state', className: 'rc-muted' }, `State: ${String(row.state)}`)
    ].filter(Boolean)
    const picker = isOpen ? e('div', { className: 'rc-c-picker', role: 'group', 'aria-label': `Choose: ${title}`, 'data-rc': 'provider-picker' },
      opts.length ? e('fieldset', { className: 'rc-options', disabled: locked },
        e('legend', null, `Already connected in Hermes (${opts.length})`),
        ...opts.map((o) => e('label', { key: o.key, className: 'rc-row' },
          e('input', { type: 'radio', name, value: o.key, checked: want === o.key, disabled: locked,
            onChange: () => setPick((x) => ({ ...x, [role]: o.key })) }),
          e('span', null, providerOptionPlain(role, o, names.get(o.key)), o.key === row.selected ? ' (your choice)' : '')))) : null,
      // Where the data goes: Ruby's own disclosure and the route sentence, word for word and never folded.
      cloud ? e('div', { className: 'rc-msg', 'data-tone': 'warn', role: 'group', 'aria-label': `Cloud disclosure for ${names.get(opt.key)}`, 'data-rc': 'cloud-disclosure' },
        role === 'model' ? e('p', { 'data-rc': 'model-route' }, `Requests go to ${providerRouteText(opt) || 'a provider Ruby Controls was not told'}. Ruby treats this route as remote, even when the endpoint is on this computer, because it cannot verify where requests are processed. Work and local-only items are never sent to it.`) : null,
        e('p', null, opt.disclosure),
        e('label', { className: 'rc-row' },
          e('input', { type: 'checkbox', 'data-rc': 'cloud-ack', checked: acked, disabled: locked,
            onChange: (ev) => { const v = ev.target.checked; setAck((x) => ({ ...x, [role]: v ? opt.confirm_code : null })) } }),
          e('span', null, `I have read this. Confirmation code ${opt.confirm_code}.`))) : null,
      e('div', { className: 'rc-row' },
        e('button', { type: 'button', 'data-kind': 'primary', 'data-rc': 'provider-review', disabled: locked || p.host !== 'supplied' || !want || same || (cloud && !acked),
          onClick: () => review('select', { role, key: want, ...(cloud ? { confirm_cloud: opt.confirm_code } : {}) },
            `${title}: ${row.selected && row.selected !== want ? 'change to' : 'use'} ${names.get(want)}`,
            `${title} is now ${names.get(want)}.`, role) }, row.selected && row.selected !== want ? 'Review change' : 'Review choice'),
        e('button', { type: 'button', 'data-rc': 'provider-disconnect', disabled: locked || !row.selected,
          onClick: () => review('disconnect', { role }, `${title}: disconnect ${names.get(row.selected)}`, `${title} disconnected.`, role) }, 'Disconnect')),
      p.host === 'supplied' ? e('p', { className: 'rc-muted' }, 'Not listed? Connect it in Hermes first, then it appears here.') : null,
      ...caveats) : null
    return e('div', { key: role, className: 'rc-c-item', role: 'group', 'aria-label': title, 'data-rc': `provider-${role}`, 'data-state': row.state },
      cRowHead(title, desc,
        cPill(inUse ? names.get(row.selected) : known ? PROVIDER_STATE_LABEL[row.state] : 'Unknown',
          row.state === 'off' ? 'none' : row.state === 'selected' && !inUse ? 'warn' : (PROVIDER_STATE_TONE[row.state] || (known ? 'none' : 'warn')), 'provider-state'),
        cChangeButton(isOpen, title, 'provider-change', () => toggle(role))),
      explain ? e('p', { 'data-rc': 'provider-explain' }, explain) : null,
      grant ? e('p', { className: 'rc-msg', 'data-tone': grant[0], 'data-rc': 'model-permission' }, grant[1]) : null,
      picker,
      // One quiet line of closed disclosures; an opened one takes the full width under it.
      e('div', { className: 'rc-c-folds' },
        how ? cCommand(null, e('p', { className: 'rc-muted', 'data-rc': 'model-permission-how' }, how)) : null,
        !isOpen && caveats.length ? cFold('More about this', 'provider-more', ...caveats) : null,
        tech.length ? cFold('Technical details', 'provider-tech', ...tech) : null),
      slot(role))
  }
  return wrap(
    e('section', { className: 'rc-card rc-span', 'aria-label': 'Connections', 'data-rc': 'connections' },
      e('h2', null, 'Connections'),
      e('p', { className: 'rc-muted' }, 'Ruby uses whatever you have connected in Hermes. Pick one for each, or leave any of them empty.'),
      hostBox, cliBox, msgAt(null),
      e('div', { className: 'rc-c-rows' }, item(PROVIDER_ROLES[0]),
        e(TickTickSection, { key: 'ticktick', ctx, refresh: p, locked }), ...PROVIDER_ROLES.slice(1).map(item),
        e(NoticesSection, { key: 'notices', ctx, refresh: p, stale, messages: p.roles.messages, fullText }),
        e(WorkChannelsSection, { key: 'work-channels', ctx, onState: setFullText }),
        e(RelaySection, { key: 'relay', ctx }))),
    almanacCard(p.almanac, locked, review, slot))
}



// ---------------------------------------------------------------- Conversation Memory (Setup; optional route)
// GET /conversation-memory (ruby-context/v1) says how much of a chat Hermes keeps in view for the Ruby profile and when it
// summarizes older messages. A change is always preview -> confirm with Ruby's own one-use review; nothing here is
// written by moving the slider. It has nothing to do with how often Ruby texts. An older backend without the route
// shows no card at all. Sizes are tokens; 1K = 1,024.
const MEMORY_CONTRACT = 'ruby-context/v1'
const MEMORY_NAMED = ['light', 'standard', 'balanced', 'extended', 'deep', 'maximum']
export const MEMORY_LABEL = { automatic: 'Automatic', light: 'Light', standard: 'Standard', balanced: 'Balanced', extended: 'Extended', deep: 'Deep', maximum: 'Maximum', custom: 'Custom' }
export const MEMORY_MIN_WINDOW = 8192
export const MEMORY_MIN_THRESHOLD = 4096
const MEMORY_RECOMMENDED_MAX = 96 * 1024
const MEMORY_HISTORY_ROWS = 20
const MEMORY_SAFE_CODE = /^[a-z][a-z0-9_]{0,63}$/
const memCount = (v) => Number.isSafeInteger(v) && v >= 0
const memSize = (v) => Number.isSafeInteger(v) && v > 0
const memOr = (test, v) => v === null || test(v)
const memNumber = (n) => String(n).replace(/\B(?=(\d{3})+$)/g, ',')
export const memTokens = (n) => (n >= 1024 && n % 1024 === 0 ? `${memNumber(n / 1024)}K` : memNumber(n))
// The highest summarizing point Ruby accepts for a size: 85% of it, rounded down (whole-number arithmetic).
export const memThresholdMax = (window) => Math.floor((window * 85) / 100)

// The HTTP status decides before the body does: a refused sign-in is a refusal even with an empty or broken body, and
// Electron may put its own words in front of the status. A page instead of JSON is how a backend without the route answers.
export function memoryError(err) {
  const text = String((err && err.message) || err || '')
  const m = /^(?:Error invoking remote method '[^']*': (?:Error: )?)?(\d{3}):/.exec(text)
  const status = m ? Number(m[1]) : /but got HTML \(status 200\)/.test(text) ? 404 : 0
  let code = null
  try { const b = JSON.parse(text.slice(text.indexOf('{'))); if (b && typeof b.code === 'string' && MEMORY_SAFE_CODE.test(b.code)) code = b.code } catch { /* the status is enough */ }
  return { status, code }
}

// Ruby's answer, or null when any part of it is not what the contract says: then the settings are unknown, never guessed.
export function memoryStatus(v) {
  if (!v || v.ok !== true || v.contract !== MEMORY_CONTRACT || typeof v.revision !== 'string' || !v.revision) return null
  if (![v.window, v.threshold, v.capacity].every((x) => memOr(memSize, x)) || !Number.isFinite(v.ratio)) return null
  if (typeof v.enabled !== 'boolean' || typeof v.writable !== 'boolean' || typeof v.reason !== 'string') return null
  if (!['provider', 'model', 'configured', 'unknown'].includes(v.source) || !Object.hasOwn(MEMORY_LABEL, v.mode)) return null
  if (!Array.isArray(v.options) || !v.options.every((o) => o && MEMORY_NAMED.includes(o.mode) && memSize(o.window) && memSize(o.threshold) && o.threshold < o.window)) return null
  if (new Set(v.options.map((o) => o.mode)).size !== v.options.length) return null
  const u = v.usage
  if (!u || ![u.used, u.as_of, u.compressions].every((x) => memOr(memCount, x)) || !memOr(memSize, u.limit)) return null
  if (!['prompt', 'estimate', 'unknown'].includes(u.basis) || !Array.isArray(u.history) || !u.history.every((h) => h && memCount(h.at) && memCount(h.count))) return null
  const options = [...v.options].sort((a, b) => a.window - b.window || MEMORY_NAMED.indexOf(a.mode) - MEMORY_NAMED.indexOf(b.mode))
  return { ...v, options }
}

// Automatic needs a limit Ruby knows apart from the size already set here; otherwise it could only repeat that size.
export const memoryCanAuto = (st) => memSize(st.capacity) && (st.source === 'provider' || st.source === 'model')
// What "Restore recommended" asks for: Automatic, or else the largest offered size up to 96K (a named size before Maximum).
export function memoryRecommended(st, autoOk = memoryCanAuto(st)) {
  if (autoOk) return { mode: 'automatic' }
  const fit = st.options.filter((o) => o.window <= MEMORY_RECOMMENDED_MAX)
  const named = fit.filter((o) => o.mode !== 'maximum')
  const best = (named.length ? named : fit).at(-1)
  return best ? { mode: best.mode } : null
}
const memTyped = (s) => { const t = String(s).replace(/[,\s]/g, ''); return /^\d{1,12}$/.test(t) ? Number(t) : null }
// What is wrong with the typed numbers: { field, text }, or null.
export function memoryCustomProblem(window, threshold, capacity, minimum = 64000) {
  const w = memTyped(window)
  const t = memTyped(threshold)
  if (w === null) return { field: 'window', text: 'Enter the conversation size as a whole number of tokens.' }
  if (w < minimum || w > capacity) return { field: 'window', text: `The conversation size must be from ${memNumber(minimum)} to ${memNumber(capacity)} tokens.` }
  if (t === null) return { field: 'threshold', text: 'Enter the summarizing point as a whole number of tokens.' }
  if (t < MEMORY_MIN_THRESHOLD || t > memThresholdMax(w)) return { field: 'threshold', text: `For this size, the summarizing point must be from ${memNumber(MEMORY_MIN_THRESHOLD)} to ${memNumber(memThresholdMax(w))} tokens (85% of the size).` }
  return null
}
// Direction only, from the size alone: no prices, no speeds, nothing measured.
export function memoryImpact(window) {
  if (!window) return null
  const at = window <= 48 * 1024 ? 0 : window <= 96 * 1024 ? 1 : window <= 160 * 1024 ? 2 : 3
  return [['Remembers', ['Mostly recent messages', 'A good stretch of a chat', 'Long chats in detail', 'Very long chats in detail'][at]],
    ['Cost and wait', ['Lowest in long chats', 'Moderate in long chats', 'Higher in long chats', 'Highest in long chats'][at]],
    ['Summarizes', ['Often', 'Sometimes', 'Less often', 'Least often'][at]]]
}
const MEMORY_SOURCE = {
  provider: (c) => `The connection\u2019s settings in Hermes list a limit of ${c} for this model.`,
  model: (c) => `Hermes\u2019s model information lists a limit of ${c}.`,
  configured: (c) => `The only limit Ruby knows is the one already set here (${c}), so nothing larger is offered.`,
  unknown: (c) => `Ruby has a limit of ${c} but does not know where it comes from.`
}
const MEMORY_UNPROVEN = 'A listed limit does not prove that the server can handle it. A model on your own computer also needs enough memory for a larger size.'
const MEMORY_OPEN_CHATS = 'Chats already open may keep their old settings. If you change only the summary point, restart the Ruby runtime for it to take effect.'
const memSizes = (window, threshold) => (window === null ? 'Hermes chooses the size from the model\u2019s limit' : `${memTokens(window)} tokens${threshold === null ? '' : `, summarizes at or before ${memTokens(threshold)}`}`)
const memStamp = (s) => { const d = new Date(s * 1000); return Number.isNaN(d.getTime()) ? 'an unknown time' : bStamp(d.toISOString()) }
// Does Ruby's answer say what was asked for? Two names can stand for the same size (Maximum and Extended on a 128K model).
const memMatches = (x, want) => (want.mode === 'automatic' ? x.mode === 'automatic' : x.mode !== 'automatic' && x.window === want.window && x.threshold === want.threshold)
const memEpoch = () => (typeof gatewayActivationEpoch === 'function' ? gatewayActivationEpoch() : 0)

function memoryUsage(st) {
  const configured = st.usage.limit === null && st.window !== null
  const u = configured ? { ...st.usage, limit: st.window } : st.usage
  const both = u.used !== null && u.limit !== null
  const pct = both ? Math.round((100 * u.used) / u.limit) : null
  const mark = both && st.enabled && st.threshold !== null && u.limit === st.window && st.threshold < u.limit ? (100 * st.threshold) / u.limit : null
  const how = { prompt: 'Counted from the last request to the model.', estimate: 'This is an estimate, not an exact count.', unknown: 'Ruby does not know how this was counted.' }[u.basis]
  const shown = [...u.history].sort((a, b) => b.at - a.at).slice(0, MEMORY_HISTORY_ROWS)
  return e('div', { className: 'rc-mem-use', role: 'group', 'aria-label': 'Ruby\u2019s chat now', 'data-rc': 'memory-usage' },
    e('h3', null, 'Ruby\u2019s chat now'),
    u.used === null ? e('p', { 'data-rc': 'memory-used' }, 'How full the chat is has not been reported.')
      : e('p', { className: 'rc-mem-num', 'data-rc': 'memory-used' }, both ? `${u.basis === 'prompt' ? '' : 'About '}${memTokens(u.used)} of ${memTokens(u.limit)} tokens (${pct}%)${configured ? "; configured size, chat limit not reported" : ""}` : `${u.basis === 'prompt' ? '' : 'About '}${memTokens(u.used)} tokens; the limit was not reported`),
    both ? e('div', { className: 'rc-mem-meter', role: 'meter', 'aria-label': 'How full Ruby\u2019s chat is', 'aria-valuemin': 0, 'aria-valuemax': 100, 'aria-valuenow': Math.min(100, pct), 'aria-valuetext': `${pct}% of ${memTokens(u.limit)} tokens` },
      e('i', { style: { width: `${Math.min(100, pct)}%` } }), mark === null ? null : e('b', { 'data-rc': 'memory-mark', style: { left: `${mark}%` } })) : null,
    mark === null ? null : e('p', { className: 'rc-muted' }, `The line marks ${memTokens(st.threshold)}, the configured summary point. Hermes can summarize earlier.`),
    u.used === null ? null : e('p', { className: 'rc-muted', 'data-rc': 'memory-basis' }, `${how} ${u.as_of === null ? 'When it was counted was not reported.' : `Reported ${memStamp(u.as_of)}.`}`),
    both && st.window !== null && u.limit !== st.window ? e('p', { className: 'rc-muted', 'data-rc': 'memory-differs' }, `The chat reports a limit of ${memTokens(u.limit)}, not the ${memTokens(st.window)} in your settings. An open chat can keep an earlier size.`) : null,
    e('p', { 'data-rc': 'memory-compressions' }, u.compressions === null ? 'How often this chat was summarized has not been reported.' : u.compressions === 0 ? 'This chat has not been summarized yet.' : `This chat has been summarized ${u.compressions === 1 ? 'once' : `${memNumber(u.compressions)} times`}.`),
    cFold('Summary history', 'memory-history',
      shown.length ? e('table', { className: 'rc-table' }, e('thead', null, e('tr', null, e('th', { scope: 'col' }, 'When'), e('th', { scope: 'col' }, 'Summaries at that time'))),
        e('tbody', null, ...shown.map((h, i) => e('tr', { key: String(i) }, e('td', null, memStamp(h.at)), e('td', null, memNumber(h.count)))))) : e('p', { className: 'rc-muted' }, 'No dated history was reported.'),
      u.history.length > shown.length ? e('p', { className: 'rc-muted' }, `Showing the latest ${shown.length} of ${u.history.length}.`) : null))
}

export function ConversationMemory({ ctx, api = null }) {
  const profile = useValue(host.state.profile)
  const epoch = memEpoch()
  const [view, setView] = useState(null)       // { phase: ready | failed | denied | absent, st, stale, epoch }; null while first read
  const [draft, setDraft] = useState(null)     // null: as saved. { kind: automatic } | { kind: size, mode } | { kind: custom, window, threshold }
  const [review, setReview] = useState(null)   // { pv, want, from }: Ruby's one-use review, never sent twice
  const [busy, setBusy] = useState(null)       // null | review | save
  const [msg, setMsg] = useState(null)         // { tone, text, code }
  const [noAuto, setNoAuto] = useState(null)   // the revision Ruby refused Automatic for
  const [, setTick] = useState(0)
  const seq = useRef(0)                        // the newest request; an older answer is dropped
  const reading = useRef(0)                    // the read still running: a poll never stacks another
  const working = useRef(false)
  const now = useRef({})
  now.current = { view, review }
  const boxRef = useFocusOnOpen(review ? review.pv.review : null)
  const msgRef = useRef(null)

  const wipe = () => { setDraft(null); setReview(null); setMsg(null); setNoAuto(null) }
  const ticket = () => {
    const n = ++seq.current
    const at = memEpoch()
    return { n, at, ok: () => n === seq.current && host.state.profile.get() === TARGET && memEpoch() === at }
  }
  // Access lost: everything Ruby said goes off the page at once, unsent choices included, and polling stops.
  const deny = (at) => { wipe(); setView({ phase: 'denied', epoch: at }) }
  const show = (st, at) => {
    const was = now.current
    if (was.review && was.review.from !== st.revision) {
      setReview(null)
      setMsg({ tone: 'warn', text: 'These settings changed since you reviewed them, so the review was withdrawn. Nothing was saved. Review again.' })
    }
    setView({ phase: 'ready', st, stale: false, epoch: at })
  }
  const load = useCallback(async () => {
    if (host.state.profile.get() !== TARGET) return
    const t = ticket()
    reading.current = t.n
    try {
      const st = memoryStatus(await ctx.rest('/conversation-memory'))
      if (!t.ok()) return
      if (!st) throw new Error('unusable')
      show(st, t.at)
    } catch (err) {
      if (!t.ok()) return
      const x = memoryError(err)
      if (x.status === 401 || x.status === 403) { deny(t.at); return }
      if (x.status === 404) { wipe(); setView({ phase: 'absent', epoch: t.at }); return }
      if (now.current.review) {
        setReview(null)
        setMsg({ tone: 'warn', text: 'The review was withdrawn because Ruby could not be reached. Nothing was saved.' })
      }
      setView((cur) => (cur && cur.phase === 'ready' && cur.epoch === t.at ? { ...cur, stale: true } : { phase: 'failed', epoch: t.at }))
    } finally { if (reading.current === t.n) reading.current = 0 }
  }, [ctx])
  useEffect(() => {
    wipe(); setView(null); setBusy(null)
    working.current = false
    reading.current = 0
    if (profile === TARGET) load()
    return () => { seq.current += 1 }
  }, [profile, epoch, load])
  // The shell's one interval calls poll() while Setup is on screen. Nothing is read for a hidden window, while a review
  // or save is running, or once the route or the access is gone.
  const poll = useCallback(() => {
    const v = now.current.view
    if (v && v.epoch !== memEpoch()) { setTick((n) => n + 1); return undefined }
    if (working.current || reading.current || !v || v.phase === 'absent' || v.phase === 'denied' || document.hidden) return undefined
    return load()
  }, [load])
  useEffect(() => {
    if (!api) return undefined
    const mine = { poll }
    api.current = mine
    return () => { if (api.current === mine) api.current = null }
  }, [api, poll])
  useEffect(() => {
    const seen = () => { if (!document.hidden) poll() }
    document.addEventListener('visibilitychange', seen)
    return () => document.removeEventListener('visibilitychange', seen)
  }, [poll])
  const expired = (r) => Date.now() >= r.pv.expires * 1000
  useEffect(() => {
    if (!review || typeof ctx.setTimeout !== 'function') return undefined
    const stop = ctx.setTimeout(() => setTick((n) => n + 1), Math.min(2147483647, Math.max(0, review.pv.expires * 1000 - Date.now()) + 50))
    return () => { if (typeof stop === 'function') stop() }
  }, [review])
  // An answer takes focus only when the button that asked for it has gone or cannot hold it.
  useEffect(() => {
    if (msg && msgRef.current && (!document.activeElement || document.activeElement === document.body)) msgRef.current.focus()
  }, [msg])

  if (profile !== TARGET || (view && (view.epoch !== epoch || view.phase === 'absent')) || !view) return null
  const wrap = (pill, ...kids) => e('div', { className: 'rc rc-c', role: 'region', 'aria-label': 'Conversation Memory' },
    e('section', { className: 'rc-card rc-mem', 'aria-label': 'Conversation Memory settings', 'data-rc': 'memory', 'data-state': view.stale ? 'stale' : view.phase },
      e('div', { className: 'rc-b-top' }, e('h2', null, 'Conversation Memory'), pill), ...kids))
  const again = (text) => e('div', { className: 'rc-row' }, e('button', { type: 'button', 'data-rc': 'memory-retry', onClick: () => { setMsg(null); load() } }, text))
  if (view.phase === 'denied') {
    return wrap(cPill('No access', 'bad', 'memory-state'),
      e('p', { role: 'alert' }, 'Ruby Controls is not allowed to read this right now, so nothing is shown. Sign in to Hermes again, then check.'), again('Check again'))
  }
  if (view.phase === 'failed') {
    return wrap(cPill('Not known', 'warn', 'memory-state'),
      e('p', { role: 'alert' }, 'Ruby Controls could not read these settings. They are unknown, and nothing can be changed here until Ruby answers.'), again('Read again'))
  }

  const { st, stale } = view
  const autoOk = memoryCanAuto(st) && noAuto !== st.revision
  const minimum = memSize(st.minimum) ? Math.max(MEMORY_MIN_WINDOW, st.minimum) : 64000
  const canCustom = memSize(st.capacity) && st.capacity >= minimum
  const open = st.enabled && st.writable
  const locked = !open || stale || !!busy || !!review
  const typed = { kind: 'custom', window: st.window === null ? '' : String(st.window), threshold: st.threshold === null ? '' : String(st.threshold) }
  const saved = st.mode === 'automatic' && autoOk ? { kind: 'automatic' } : ['automatic', 'custom'].includes(st.mode) ? typed : { kind: 'size', mode: st.mode }
  const pick = draft && open && !(draft.kind === 'size' && !st.options.some((o) => o.mode === draft.mode)) && !(draft.kind === 'automatic' && !autoOk) ? draft : saved
  // The slider stands at the picked size, or at the largest offered size that is not above what is in force.
  const near = Math.max(0, st.options.findLastIndex((o) => st.window !== null && o.window <= st.window))
  const exact = pick.kind === 'size' ? st.options.findIndex((o) => o.mode === pick.mode) : -1
  const idx = exact < 0 ? near : exact
  const problem = pick.kind === 'custom' && canCustom ? memoryCustomProblem(pick.window, pick.threshold, st.capacity, minimum) : null
  const size = pick.kind === 'size' ? st.options[exact] || { window: st.window, threshold: st.threshold }
    : pick.kind === 'custom' ? (problem ? { window: null, threshold: null } : { window: memTyped(pick.window), threshold: memTyped(pick.threshold) })
      : st.mode === 'automatic' ? { window: st.window, threshold: st.threshold } : { window: null, threshold: null }
  const mode = pick === saved ? st.mode : pick.kind === 'size' ? pick.mode : pick.kind
  const want = { mode, window: size.window, threshold: size.threshold }
  const changed = pick !== saved && !problem && !memMatches(st, want)
  const choose = (d) => { if (!locked) { setDraft(d); setMsg(null) } }

  const ask = async (w) => {
    if (locked || working.current) return
    working.current = true
    const t = ticket()
    const from = st.revision
    setBusy('review'); setMsg(null)
    const end = () => { if (t.ok()) { working.current = false; setBusy(null) } }
    try {
      const pv = await ctx.rest('/conversation-memory/preview', { method: 'POST', body: { revision: from, mode: w.mode, ...(w.mode === 'custom' ? { window: w.window, threshold: w.threshold } : {}) } })
      if (!t.ok()) return
      const good = pv && pv.ok === true && typeof pv.review === 'string' && pv.review && memSize(pv.expires) && memOr(memSize, pv.window) && memOr(memSize, pv.threshold) && Object.hasOwn(MEMORY_LABEL, pv.mode) && memMatches(pv, w)
      if (!good) setMsg({ tone: 'bad', text: 'Ruby\u2019s review did not match this choice, so it cannot be confirmed. Nothing was saved.' })
      else if (Date.now() >= pv.expires * 1000) setMsg({ tone: 'warn', text: 'The review had already run out when it arrived. Nothing was saved. Check that this computer\u2019s clock is right, then review again.' })
      else setReview({ pv, want: w, from })
      end()
    } catch (err) {
      if (!t.ok()) return
      const x = memoryError(err)
      if (x.status === 401 || x.status === 403) { working.current = false; setBusy(null); deny(t.at); return }
      if (x.status === 409) setMsg({ tone: 'warn', text: 'These settings changed since this page read them. Nothing was saved. Look at the current settings, then review again.', code: x.code })
      else if (x.status >= 400 && x.status < 500) {
        if (w.mode === 'automatic') setNoAuto(from)
        setMsg({ tone: 'bad', text: w.mode === 'automatic' ? 'Ruby cannot use Automatic here because it has no safe limit for this model. Nothing was saved. Choose a size instead.' : 'Ruby did not accept this choice. Nothing was saved.', code: x.code })
      } else setMsg({ tone: 'bad', text: 'Ruby could not review this just now. Nothing was saved.', code: x.code })
      end()
      if (x.status === 409) await load()
    }
  }
  // One press, one request. Whatever comes back, the review is used up and is never sent again.
  const save = async () => {
    if (!review || working.current || !open || stale) return
    if (expired(review)) { setTick((n) => n + 1); return }
    working.current = true
    const { pv, want: w } = review
    const t = ticket()
    setBusy('save'); setMsg(null)
    const end = () => { working.current = false; now.current = { ...now.current, review: null }; setBusy(null); setReview(null) }
    let x = { status: 0, code: null }
    try {
      const got = memoryStatus(await ctx.rest('/conversation-memory/confirm', { method: 'POST', body: { review: pv.review } }))
      if (!t.ok()) return
      if (got) {
        end()
        setView({ phase: 'ready', st: got, stale: false, epoch: t.at })
        setDraft(null)
        setMsg(memMatches(got, w) ? { tone: 'ok', text: `Saved for the Ruby profile: ${MEMORY_LABEL[w.mode]}. ${MEMORY_OPEN_CHATS}` }
          : { tone: 'warn', text: 'Ruby answered, but the settings it read back are not the ones you confirmed. This card shows what Ruby reports now.' })
        return
      }
    } catch (err) {
      if (!t.ok()) return
      x = memoryError(err)
    }
    end()
    if (x.status === 401 || x.status === 403) { deny(t.at); return }
    setMsg(x.status === 409 ? { tone: 'warn', text: 'The settings changed or the review ran out, so Ruby did not save it. Look at the current settings, then review again.', code: x.code }
      : { tone: 'bad', text: 'Ruby did not confirm whether this was saved. It will not be sent again. Check the current settings before you try again.', code: x.code })
    await load()
  }

  const segs = [autoOk ? ['automatic', 'Automatic'] : null, st.options.length ? ['size', 'Choose a size'] : null, canCustom ? ['custom', 'Custom'] : null].filter(Boolean)
  const toKind = (k) => choose(k === saved.kind ? null : k === 'automatic' ? { kind: k } : k === 'size' ? { kind: k, mode: st.options[idx].mode }
    : { ...typed, window: String(size.window || st.window || ''), threshold: String(size.threshold || st.threshold || '') })
  const field = (key, label, hint) => {
    const bad = !!(problem && problem.field === key)
    return e('div', null, e('label', { htmlFor: `rc-mem-${key}` }, label),
      e('input', { id: `rc-mem-${key}`, name: `memory-${key}`, type: 'text', inputMode: 'numeric', autoComplete: 'off', maxLength: 15, value: pick[key], disabled: locked,
        'aria-invalid': bad ? 'true' : undefined, 'aria-describedby': bad ? `rc-mem-${key}-hint rc-mem-problem` : `rc-mem-${key}-hint`, onChange: (ev) => choose({ ...pick, [key]: ev.target.value }) }),
      e('span', { id: `rc-mem-${key}-hint`, className: 'rc-muted' }, hint))
  }
  const stops = st.options
  const slider = pick.kind !== 'custom' && stops.length > 1 ? e('div', { className: 'rc-mem-slide', 'data-idle': String(exact < 0) },
    e('input', { id: 'rc-mem-slider', name: 'memory-size', type: 'range', min: 0, max: stops.length - 1, step: 1, value: String(idx), disabled: locked, 'aria-label': 'Conversation size',
      'aria-valuetext': exact < 0 ? `${MEMORY_LABEL[mode]} is chosen. Move to choose a size yourself.` : `${MEMORY_LABEL[stops[idx].mode]}: ${memSizes(stops[idx].window, stops[idx].threshold)}`,
      onChange: (ev) => { const o = stops[Number(ev.target.value)]; if (o) choose({ kind: 'size', mode: o.mode }) } }),
    e('div', { className: 'rc-mem-scale', 'aria-hidden': 'true', 'data-mid': String(exact > 0 && exact < stops.length - 1) }, ...stops.map((o, i) => e('span', { key: o.mode, 'data-on': String(i === exact), style: { '--rc-at': `${(100 * i) / (stops.length - 1)}%` } },
      MEMORY_LABEL[o.mode], e('small', null, memTokens(o.window)))))) : null
  const impact = st.enabled ? memoryImpact(size.window) : null   // with summaries off, no size summarizes more or less
  const best = memoryRecommended(st, autoOk)
  const bestSize = best && (best.mode === 'automatic' ? { window: null, threshold: null } : stops.find((o) => o.mode === best.mode))
  const atBest = best && memMatches(st, { ...bestSize, ...best })
  const late = review && expired(review)
  const larger = review && review.pv.window !== null && (st.window === null || review.pv.window > st.window)
  return wrap(cPill(stale ? 'Out of date' : MEMORY_LABEL[st.mode], stale ? 'warn' : 'none', 'memory-state'),
    e('p', { className: 'rc-sub' }, 'How much of a conversation Ruby keeps in view before Hermes summarizes the older part. This does not change how often Ruby texts you.'),
    stale ? e('div', { className: 'rc-msg', 'data-tone': 'warn', role: 'alert', 'data-rc': 'memory-stale' }, 'Ruby did not answer the last check. What you see may be out of date, and changes are paused until Ruby answers again.') : null,
    memoryUsage(st),
    e('h3', null, 'Conversation size'),
    !st.enabled ? e('p', { className: 'rc-msg', 'data-tone': 'warn', 'data-rc': 'memory-readonly' }, 'Automatic summaries are switched off in Hermes for this profile. Ruby Controls leaves that as it is, so the size can only be viewed here.')
      : !st.writable ? e('div', { className: 'rc-msg', 'data-tone': 'warn', 'data-rc': 'memory-readonly' }, 'Ruby Controls can show this setting but cannot change it here.',
        MEMORY_SAFE_CODE.test(st.reason) ? cTech('memory-reason', [`Code: ${st.reason}`]) : null) : null,
    segs.length > 1 ? uiSegmented({ label: 'How the size is chosen', name: 'memory-kind', value: pick.kind, options: segs, onChange: toKind, disabled: locked }) : null,
    e('p', { className: 'rc-mem-pick', 'data-rc': 'memory-pick' }, e('strong', null, MEMORY_LABEL[mode]),
      problem ? null : e('span', null, memSizes(size.window, st.enabled ? size.threshold : null)), changed ? cPill('Not saved yet', 'warn', 'memory-unsaved') : null),
    slider,
    pick.kind === 'custom' && canCustom ? e('div', { className: 'rc-mem-custom' },
      field('window', 'Conversation size (tokens)', `From ${memNumber(minimum)} to ${memNumber(st.capacity)}`),
      field('threshold', 'Summarize at (tokens)', problem && problem.field === 'window' ? 'Up to 85% of the size' : `From ${memNumber(MEMORY_MIN_THRESHOLD)} to ${memNumber(memThresholdMax(memTyped(pick.window)))}`)) : null,
    e('p', { id: 'rc-mem-problem', role: 'status', 'data-rc': 'memory-problem' }, problem ? problem.text : ''),
    impact ? e('dl', { className: 'rc-mem-impact', 'data-rc': 'memory-impact' }, ...impact.map(([k, v]) => e('div', { key: k }, e('dt', null, k), e('dd', null, v)))) : null,
    impact ? e('p', { className: 'rc-muted' }, 'A general guide, not a measurement. Cost and speed depend on your model and how long the chat gets.') : null,
    e('p', { className: 'rc-muted', 'data-rc': 'memory-capacity' }, st.capacity === null ? 'This model\u2019s limit is not known.' : `${MEMORY_SOURCE[st.source](`${memTokens(st.capacity)} tokens`)} ${MEMORY_UNPROVEN}`),
    autoOk ? null : e('p', { className: 'rc-muted', 'data-rc': 'memory-no-auto' }, 'Automatic is not offered because Ruby cannot confirm this model\u2019s limit independently.'),
    msg ? e('div', { className: 'rc-msg', 'data-tone': msg.tone, role: msg.tone === 'ok' ? 'status' : 'alert', tabIndex: -1, ref: msgRef, 'data-rc': 'memory-msg' }, e('span', null, msg.text), msg.code ? cTech('memory-code', [`Code: ${msg.code}`]) : null) : null,
    review ? uiConfirm({ label: 'Review Conversation Memory change', name: 'memory', title: `Change Conversation Memory to ${MEMORY_LABEL[review.want.mode]}?`, boxRef,
      lines: [`Now: ${MEMORY_LABEL[st.mode]} (${memSizes(st.window, st.threshold)})`, `After: ${MEMORY_LABEL[review.want.mode]} (${memSizes(review.pv.window, review.pv.threshold)})`,
        'Applies to the whole Ruby profile, including Bot Chat. Other profiles stay as they are.',
        'If you use a hosted model, a larger setting may send more of your chat history to its provider.', MEMORY_OPEN_CHATS, larger ? MEMORY_UNPROVEN : null].filter(Boolean),
      confirmLabel: busy === 'save' ? 'Saving\u2026' : 'Save this change', busy: !!busy, blocked: late || stale || !open, onConfirm: save, onCancel: () => { if (!working.current) setReview(null) } },
    e('p', { className: 'rc-muted', role: 'status', 'data-rc': 'memory-expiry' }, late ? 'This review has run out. Nothing was saved. Cancel it, then review again.' : `Nothing is saved yet. You can confirm until ${memStamp(review.pv.expires)}.`)) : null,
    open ? e('div', { className: 'rc-row rc-mem-acts' },
      e('button', { type: 'button', 'data-kind': 'primary', 'data-rc': 'memory-review', disabled: locked || !changed, onClick: () => ask(want) }, busy === 'review' ? 'Checking\u2026' : 'Review change'),
      draft && !review ? e('button', { type: 'button', 'data-rc': 'memory-undo', disabled: locked, onClick: () => choose(null) }, 'Undo') : null,
      best ? e('button', { type: 'button', 'data-rc': 'memory-restore', disabled: locked || atBest, onClick: () => ask({ ...bestSize, ...best }) }, best.mode === 'automatic' ? 'Restore recommended settings' : `Restore recommended (${MEMORY_LABEL[best.mode]}, ${memTokens(bestSize.window)})`) : null) : null,
    e('p', { className: 'rc-muted' }, `Applies to the whole Ruby profile, including Bot Chat. ${MEMORY_OPEN_CHATS} 1K = 1,024 tokens.`))
}
// Optional route: no city lookup until Search is pressed, no automatic save.
export function CollectorsSetupSection({ ctx }) {
  const [view, setView] = useState(null)
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('Checking collector settings…')
  const [query, setQuery] = useState('')
  const [places, setPlaces] = useState([])
  const [place, setPlace] = useState(null)
  const [unit, setUnit] = useState('fahrenheit')
  const [weatherOn, setWeatherOn] = useState(false)
  const [path, setPath] = useState('')
  const [billsOn, setBillsOn] = useState(false)
  const [offer, setOffer] = useState(null)     // a strict firewall's declaration Ruby offered: { op, declare }
  const seq = useRef(0)
  // The shared revision always moves on; only the saved source's draft is rebased (`only`), so an unsaved draft of
  // the other source is kept. The first load fills both.
  function accept(v, only) {
    if (v?.contract !== 'ruby-collectors-setup/v1' || !v.weather || !v.bills || typeof v.revision !== 'string') return false
    setView(v)
    if (only !== 'bills') {
      setUnit(v.weather.temperature_unit); setWeatherOn(v.weather.enabled)
      setPlace(v.weather.lat == null || v.weather.lon == null ? null : { lat: v.weather.lat, lon: v.weather.lon, label: v.weather.city || 'Saved coordinates' })
    }
    if (only !== 'weather') { setPath(v.bills.path); setBillsOn(v.bills.enabled) }
    return true
  }
  useEffect(() => {
    const id = ++seq.current
    ctx.rest('/collectors-setup').then(v => {
      if (id !== seq.current) return
      setMessage(accept(v) ? '' : 'Weather and bills setup is unavailable. Existing settings have not been changed.')
    }).catch(() => { if (id === seq.current) setMessage('Weather and bills setup is unavailable. Existing settings have not been changed.') })
    return () => { ++seq.current }
  }, [ctx])
  async function search() {
    if (busy || !view) return
    setBusy(true); setMessage(''); setPlaces([]); setPlace(null)
    try {
      const v = await ctx.rest('/collectors-setup', { method: 'POST', body: { target_profile: TARGET, op: 'search', query } })
      if (v?.contract !== 'ruby-collectors-setup/v1' || !Array.isArray(v.places)) throw new Error()
      setPlaces(v.places); setMessage(v.places.length ? 'Choose the right place below. Nothing is saved yet.' : 'No matching cities. Try a nearby city or a different spelling.')
    } catch { setMessage('City search could not be completed. Nothing was saved.') }
    finally { setBusy(false) }
  }
  // `declare`: only the declaration Ruby offered for this source, sent after the person pressed its own button.
  async function save(op, declare) {
    if (busy || !view || (op === 'weather' && !place)) return
    setBusy(true); setMessage(''); setOffer(null)
    const fields = op === 'weather' ? { lat: place.lat, lon: place.lon, city: place.label, temperature_unit: unit, enabled: weatherOn }
      : { path, enabled: billsOn }
    try {
      const v = await ctx.rest('/collectors-setup', { method: 'POST', body: { target_profile: TARGET, op, revision: view.revision, ...fields, ...(declare ? { declare } : {}) } })
      if (!accept(v, op)) {
        if (v?.code === 'collectors_invalid') {
          setMessage(v.message || 'Settings were refused. Check your selection.')
          if (!declare && v.declare && typeof v.declare.source === 'string' && typeof v.declare.environment === 'string') setOffer({ op, declare: v.declare })
          return
        }
        throw new Error()
      }
      setMessage('Saved. Scheduled reads use this choice. No bill contents were changed.')
    } catch {
      setView(null); setMessage('Could not confirm the save. Reopen Setup to read the latest settings before trying again.')
    } finally { setBusy(false) }
  }
  const disabled = busy || !view
  return e('section', { className: 'rc-card', 'aria-label': 'Weather and bills setup' },
    e('h3', null, 'Weather and bills'),
    e('p', { role: 'status' }, message),
    offer ? e('div', { 'data-rc': 'collectors-declare' },
      e('p', null, `Your settings have a strict firewall that does not name ${offer.declare.source}. Ruby can declare ${offer.declare.source} as ${offer.declare.environment} data and save your ${offer.op} choice with it, in one step. Nothing else in the firewall changes.`),
      e('button', { type: 'button', disabled: busy, onClick: () => save(offer.op, offer.declare) }, `Declare ${offer.declare.source} as ${offer.declare.environment} data and save`)) : null,
    e('fieldset', { disabled }, e('legend', null, 'Weather · Open-Meteo'),
      e('p', null, 'Search sends only the city name to Open-Meteo. Saving permits scheduled forecast reads for the selected coordinates. No account is needed.'),
      e('label', null, 'City name', e('input', { value: query, maxLength: 100, onChange: ev => { if (!disabled) { setQuery(ev.target.value); setPlaces([]); setPlace(null) } } })),
      e('button', { type: 'button', disabled: disabled || query.trim().length < 2, onClick: search }, 'Search cities'),
      ...places.map((p, i) => e('label', { key: i }, e('input', { type: 'radio', name: 'weather-city', checked: place === p, onChange: () => { if (!disabled) setPlace(p) } }), `${p.label} (${p.lat}, ${p.lon})`)),
      place ? e('p', null, `Selected: ${place.label}`) : null,
      e('label', null, 'Temperature unit', e('select', { value: unit, onChange: ev => { if (!disabled) setUnit(ev.target.value) } },
        e('option', { value: 'fahrenheit' }, 'Fahrenheit (°F)'), e('option', { value: 'celsius' }, 'Celsius (°C)'))),
      e('label', null, e('input', { type: 'checkbox', checked: weatherOn, onChange: ev => { if (!disabled) setWeatherOn(ev.target.checked) } }), 'Read weather on scheduled runs'),
      e('button', { type: 'button', disabled: disabled || !place, onClick: () => save('weather') }, 'Save weather')),
    e('fieldset', { disabled }, e('legend', null, 'Bills file'),
      e('p', null, 'Choose a local bills-register/v1 Markdown file. Ruby checks it before saving and only reads it; no bank or biller connection.'),
      e('label', null, 'Bills file path', e('input', { value: path, onChange: ev => { if (!disabled) setPath(ev.target.value) } })),
      e('label', null, e('input', { type: 'checkbox', checked: billsOn, onChange: ev => { if (!disabled) setBillsOn(ev.target.checked) } }), 'Read bills on scheduled runs'),
      e('button', { type: 'button', disabled: disabled || (billsOn && !path), onClick: () => save('bills') }, 'Save bills')))
}

// Phase 1: Style > Proactive check-in mode (opt-in, off/strict by default).
export function CheckinModeCard({ ctx }) {
  const [state, setState] = useState(null)
  const [busy, setBusy] = useState(false)
  const [note, setNote] = useState('')
  useEffect(() => {
    let live = true
    ctx.rest('/checkin-mode').then((v) => {
      if (live && v && v.ok && v.checkins) setState(v.checkins)
    }, () => { if (live) setState(null) })
    return () => { live = false }
  }, [ctx])
  if (!state) return null
  const update = async (key, value) => {
    setBusy(true); setNote('')
    try {
      const r = await ctx.rest('/checkin-mode', { method: 'POST', body: { target_profile: TARGET, key, value } })
      if (r && r.ok && r.checkins) { setState(r.checkins); setNote('Saved.') }
      else setNote('Could not save that change.')
    } catch { setNote('Could not save that change.') }
    finally { setBusy(false) }
  }
  return e('section', { className: 'rc-card', 'aria-label': 'Proactive check-in prose', 'data-checkin-mode': state.prose_mode },
    e('h2', null, 'Proactive check-in prose'),
    e('p', { className: 'rc-sub' }, 'Opt-in controls for stronger models. Hard safety guards (privacy, work lane, action approval, unverified bookings) always stay on.'),
    uiOptionCards({
      label: 'Prose filtering', name: 'checkin-prose-mode', value: state.prose_mode, columns: 2, disabled: busy,
      options: [
        { value: 'strict', title: 'Strict (default)', hint: 'Ruby strips pressure words and rewrites unverified deadline clauses.' },
        { value: 'model_first', title: 'Model-first', hint: 'Keep the model\u2019s clear prose and safety steps for personal items.' },
      ],
      onChange: (v) => update('prose_mode', v),
    }),
    uiOptionCards({
      label: 'Check-in length', name: 'checkin-max-chars', value: String(state.max_chars), columns: 3, disabled: busy,
      options: [
        { value: '320', title: '320 chars (default)', hint: 'Short single-sentence heads-up.' },
        { value: '600', title: '600 chars', hint: 'Room for context and next steps.' },
        { value: '800', title: '800 chars', hint: 'Detailed check-ins and multi-item context.' },
      ],
      onChange: (v) => update('max_chars', Number(v)),
    }),
    uiSwitchRow({
      checked: state.multi_item === 'on', disabled: busy, name: 'checkin-multi-item',
      label: 'Allow related second item',
      hint: 'Let Ruby mention one closely related record when it changes the decision.',
      onChange: (on) => update('multi_item', on ? 'on' : 'off'),
    }),
    note ? e('p', { className: 'rc-muted', role: 'status' }, note) : null)
}


// Phase 2: Setup > Autonomous background research & deliverables (opt-in, off by default).
export function ResearchModeCard({ ctx }) {
  const [state, setState] = useState(null)
  const [jobs, setJobs] = useState([])
  const [busy, setBusy] = useState(false)
  const [note, setNote] = useState('')
  useEffect(() => {
    let live = true
    ctx.rest('/research-mode').then((v) => {
      if (live && v && v.ok && v.research) {
        setState(v.research)
        setJobs(Array.isArray(v.jobs) ? v.jobs : [])
      }
    }, () => { if (live) setState(null) })
    return () => { live = false }
  }, [ctx])
  if (!state) return null
  const update = async (key, value) => {
    setBusy(true); setNote('')
    try {
      const r = await ctx.rest('/research-mode', { method: 'POST', body: { target_profile: TARGET, key, value } })
      if (r && r.ok && r.research) { setState(r.research); setJobs(Array.isArray(r.jobs) ? r.jobs : []); setNote('Saved.') }
      else setNote('Could not save that change.')
    } catch { setNote('Could not save that change.') }
    finally { setBusy(false) }
  }
  const toggleSource = (src, on) => {
    const cur = Array.isArray(state.sources) ? state.sources : ['web']
    const next = on ? [...new Set([...cur, src])] : cur.filter((s) => s !== src)
    if (next.length) update('sources', next)
  }
  return e('section', { className: 'rc-card', 'aria-label': 'Background research', 'data-research-mode': state.mode },
    e('h2', null, 'Background research & deliverables'),
    e('p', { className: 'rc-sub' }, 'Opt-in read-only research worker. Off by default. Never posts, buys, signs in, or touches secrets.'),
    uiOptionCards({
      label: 'Research mode', name: 'research-mode', value: state.mode, columns: 3, disabled: busy,
      options: [
        { value: 'off', title: 'Off (default)', hint: 'Manual copy-paste briefs only.' },
        { value: 'offer_only', title: 'Run on my yes', hint: 'Accepting a goal offer runs research automatically.' },
        { value: 'auto_prepare', title: 'Auto-prepare', hint: 'Prepare cited briefs and CSVs overnight within caps.' },
      ],
      onChange: (v) => update('mode', v),
    }),
    uiOptionCards({
      label: 'Daily run cap', name: 'research-daily-runs', value: String(state.daily_runs), columns: 4, disabled: busy,
      options: [
        { value: '1', title: '1 / day' }, { value: '3', title: '3 / day' },
        { value: '5', title: '5 / day' }, { value: '10', title: '10 / day' },
      ],
      onChange: (v) => update('daily_runs', Number(v)),
    }),
    uiOptionCards({
      label: 'Daily spend cap', name: 'research-max-budget', value: String(state.max_budget_usd), columns: 4, disabled: busy,
      options: [
        { value: '0.5', title: '$0.50' }, { value: '1', title: '$1.00' },
        { value: '2.5', title: '$2.50' }, { value: '5', title: '$5.00' },
      ],
      onChange: (v) => update('max_budget_usd', Number(v)),
    }),
    ...[['web', 'Web search (read-only)'], ['local_docs', 'Allowed local files'], ['mail', 'Allowed personal mail']].map(([src, label]) =>
      uiSwitchRow({
        checked: (state.sources || []).includes(src),
        disabled: busy || ((state.sources || []).length <= 1 && (state.sources || []).includes(src)),
        name: `research-src-${src}`, label, hint: 'Read-only source allowlist for background research.',
        onChange: (on) => toggleSource(src, on),
      })),
    uiSwitchRow({
      checked: state.auto_deliver === 'on', disabled: busy, name: 'research-auto-deliver',
      label: 'Send a short notice when finished',
      hint: 'Otherwise completed briefs and CSVs wait quietly in Ruby Controls.',
      onChange: (on) => update('auto_deliver', on ? 'on' : 'off'),
    }),
    jobs.length ? e('div', { className: 'rc-muted' }, `Recent research jobs: ${jobs.length} (latest: ${jobs[0].state})`) : null,
    note ? e('p', { className: 'rc-muted', role: 'status' }, note) : null)
}


// Phase 3: Setup > Adaptive goals & living routines (opt-in, off by default).
export function AdaptiveGoalsCard({ ctx }) {
  const [state, setState] = useState(null)
  const [rows, setRows] = useState([])
  const [busy, setBusy] = useState(false)
  const [note, setNote] = useState('')
  useEffect(() => {
    let live = true
    ctx.rest('/adaptive-goals').then((v) => {
      if (live && v && v.ok && v.adaptive_goals) {
        setState(v.adaptive_goals)
        setRows(Array.isArray(v.adaptations) ? v.adaptations : [])
      }
    }, () => { if (live) setState(null) })
    return () => { live = false }
  }, [ctx])
  if (!state) return null
  const update = async (key, value) => {
    setBusy(true); setNote('')
    try {
      const r = await ctx.rest('/adaptive-goals', { method: 'POST', body: { target_profile: TARGET, key, value } })
      if (r && r.ok && r.adaptive_goals) { setState(r.adaptive_goals); setRows(Array.isArray(r.adaptations) ? r.adaptations : []); setNote('Saved.') }
      else setNote('Could not save that change.')
    } catch { setNote('Could not save that change.') }
    finally { setBusy(false) }
  }
  return e('section', { className: 'rc-card', 'aria-label': 'Adaptive goals', 'data-adaptive-goals': state.mode },
    e('h2', null, 'Adaptive goals & living routines'),
    e('p', { className: 'rc-sub' }, 'Opt-in temporary routine adjustments when life gets busy. Base schedules are never permanently overwritten.'),
    uiOptionCards({
      label: 'Adaptation mode', name: 'adaptive-goals-mode', value: state.mode, columns: 3, disabled: busy,
      options: [
        { value: 'off', title: 'Off (default)', hint: 'Static goals and schedules.' },
        { value: 'suggest', title: 'Suggest first', hint: 'Propose lighter restart steps and temporary exceptions.' },
        { value: 'auto_adjust_temp', title: 'Auto-adjust (temp)', hint: 'Apply bounded temporary exceptions with undo.' },
      ],
      onChange: (v) => update('mode', v),
    }),
    uiOptionCards({
      label: 'Max temporary exception', name: 'adaptive-goals-days', value: String(state.max_exception_days), columns: 4, disabled: busy,
      options: [
        { value: '3', title: '3 days' }, { value: '5', title: '5 days' },
        { value: '7', title: '7 days' }, { value: '14', title: '14 days' },
      ],
      onChange: (v) => update('max_exception_days', Number(v)),
    }),
    uiSwitchRow({
      checked: state.allow_difficulty_step_down === 'on', disabled: busy, name: 'adaptive-step-down',
      label: 'Offer lighter restart steps',
      hint: 'Suggest a small 5-minute restart step when a goal slips instead of repeating full reminders.',
      onChange: (on) => update('allow_difficulty_step_down', on ? 'on' : 'off'),
    }),
    uiSwitchRow({
      checked: state.spawn_prep_work === 'on', disabled: busy, name: 'adaptive-spawn-prep',
      label: 'Spawn background prep work',
      hint: 'Let active goals queue read-only background research when Background research is also on.',
      onChange: (on) => update('spawn_prep_work', on ? 'on' : 'off'),
    }),
    rows.length ? e('div', { className: 'rc-muted' }, `Recent adaptations: ${rows.length} (latest: ${rows[0].state})`) : null,
    note ? e('p', { className: 'rc-muted', role: 'status' }, note) : null)
}


// Phase 4: Setup > Scoped execution & opportunity discovery (opt-in, off by default).
export function AutonomyModeCard({ ctx }) {
  const [state, setState] = useState(null)
  const [actions, setActions] = useState([])
  const [opps, setOpps] = useState([])
  const [busy, setBusy] = useState(false)
  const [note, setNote] = useState('')
  useEffect(() => {
    let live = true
    ctx.rest('/autonomy-mode').then((v) => {
      if (live && v && v.ok && v.autonomy) {
        setState(v.autonomy)
        setActions(Array.isArray(v.actions) ? v.actions : [])
        setOpps(Array.isArray(v.opportunities) ? v.opportunities : [])
      }
    }, () => { if (live) setState(null) })
    return () => { live = false }
  }, [ctx])
  if (!state) return null
  const update = async (key, value) => {
    setBusy(true); setNote('')
    try {
      const r = await ctx.rest('/autonomy-mode', { method: 'POST', body: { target_profile: TARGET, key, value } })
      if (r && r.ok && r.autonomy) {
        setState(r.autonomy)
        setActions(Array.isArray(r.actions) ? r.actions : [])
        setOpps(Array.isArray(r.opportunities) ? r.opportunities : [])
        setNote('Saved.')
      } else setNote('Could not save that change.')
    } catch { setNote('Could not save that change.') }
    finally { setBusy(false) }
  }
  const toggleCat = (cat, on) => {
    const cur = Array.isArray(state.scan_categories) ? state.scan_categories : ['bills_renewals']
    const next = on ? [...new Set([...cur, cat])] : cur.filter((c) => c !== cat)
    if (next.length) update('scan_categories', next)
  }
  return e('section', { className: 'rc-card', 'aria-label': 'Scoped execution & discovery', 'data-autonomy-scans': state.opportunity_scans },
    e('h2', null, 'Scoped execution & opportunity discovery'),
    e('p', { className: 'rc-sub' }, 'Opt-in per-capability autonomy. Hard blocks on auto-sending messages, payments, secrets, and work-lane records always stay on.'),
    uiOptionCards({
      label: 'Drafts (email & messages)', name: 'autonomy-drafts', value: state.drafts, columns: 3, disabled: busy,
      options: [
        { value: 'off', title: 'Off (default)', hint: 'Never create drafts.' },
        { value: 'ask', title: 'Ask first', hint: 'Prepare a draft only after your yes.' },
        { value: 'auto_draft', title: 'Auto-draft', hint: 'Stage drafts for your review (never auto-sends).' },
      ],
      onChange: (v) => update('drafts', v),
    }),
    uiOptionCards({
      label: 'Tasks & calendar', name: 'autonomy-tasks-cal', value: state.tasks_calendar, columns: 3, disabled: busy,
      options: [
        { value: 'off', title: 'Off (default)', hint: 'No autonomous edits.' },
        { value: 'ask', title: 'Ask first', hint: 'Confirm each edit before applying.' },
        { value: 'act_with_undo', title: 'Act with undo', hint: 'Apply reversible edits with an undo token.' },
      ],
      onChange: (v) => update('tasks_calendar', v),
    }),
    uiOptionCards({
      label: 'Browser / Sidecar legwork', name: 'autonomy-browser', value: state.browser_legwork, columns: 3, disabled: busy,
      options: [
        { value: 'off', title: 'Off (default)', hint: 'No browser automation.' },
        { value: 'read_only', title: 'Read-only', hint: 'Gather public facts only.' },
        { value: 'ask_interactive', title: 'Ask before interacting', hint: 'Explicit approval before any form or click.' },
      ],
      onChange: (v) => update('browser_legwork', v),
    }),
    uiSwitchRow({
      checked: state.opportunity_scans === 'on', disabled: busy, name: 'autonomy-scans',
      label: 'Background opportunity discovery',
      hint: 'Investigate bill spikes, renewals, and price drops before surfacing a concrete offer.',
      onChange: (on) => update('opportunity_scans', on ? 'on' : 'off'),
    }),
    ...[['bills_renewals', 'Bills & renewals'], ['price_watch', 'Price watch']].map(([cat, label]) =>
      uiSwitchRow({
        checked: (state.scan_categories || []).includes(cat),
        disabled: busy || ((state.scan_categories || []).length <= 1 && (state.scan_categories || []).includes(cat)),
        name: `autonomy-cat-${cat}`, label, hint: 'Opportunity scan category.',
        onChange: (on) => toggleCat(cat, on),
      })),
    uiSwitchRow({
      checked: state.require_risk_review === 'on', disabled: busy, name: 'autonomy-risk-review',
      label: 'Separate pre-action risk review (recommended)',
      hint: 'Run an independent risk check before staging non-read-only actions.',
      onChange: (on) => update('require_risk_review', on ? 'on' : 'off'),
    }),
    (actions.length || opps.length) ? e('div', { className: 'rc-muted' }, `Recent actions: ${actions.length} · Opportunity findings: ${opps.length}`) : null,
    note ? e('p', { className: 'rc-muted', role: 'status' }, note) : null)
}


// Opt-in GLiDE 9B local triage tier (off by default).
export function TriageModeCard({ ctx }) {
  const [state, setState] = useState(null)
  const [busy, setBusy] = useState(false)
  const [note, setNote] = useState('')
  useEffect(() => {
    let live = true
    ctx.rest('/triage-mode').then((v) => {
      if (live && v && v.ok && v.triage) setState(v.triage)
    }, () => { if (live) setState(null) })
    return () => { live = false }
  }, [ctx])
  if (!state) return null
  const update = async (key, value) => {
    setBusy(true); setNote('')
    try {
      const r = await ctx.rest('/triage-mode', { method: 'POST', body: { target_profile: TARGET, key, value } })
      if (r && r.ok && r.triage) { setState(r.triage); setNote('Saved.') }
      else setNote('Could not save that change.')
    } catch { setNote('Could not save that change.') }
    finally { setBusy(false) }
  }
  return e('section', { className: 'rc-card', 'aria-label': 'Local GLiDE 9B triage', 'data-triage-mode': state.mode },
    e('h2', null, 'Local GLiDE 9B triage tier'),
    e('p', { className: 'rc-sub' }, 'Opt-in fast local first-stage gate (~230 ms on RTX 5070 Ti). Short-circuits quiet checks before calling your main/cloud model.'),
    uiOptionCards({
      label: 'Triage mode', name: 'triage-mode', value: state.mode, columns: 2, disabled: busy,
      options: [
        { value: 'off', title: 'Off (default)', hint: 'Send every wake check straight to the main model.' },
        { value: 'glide9_triage', title: 'GLiDE 9B triage', hint: 'Score locally first; escalate only when p >= threshold.' },
      ],
      onChange: (v) => update('mode', v),
    }),
    uiOptionCards({
      label: 'Escalation threshold', name: 'triage-threshold', value: String(state.threshold), columns: 4, disabled: busy,
      options: [
        { value: '0.15', title: '0.15 (cautious)' },
        { value: '0.2', title: '0.20 (default)' },
        { value: '0.25', title: '0.25 (per-task)' },
        { value: '0.3', title: '0.30 (stricter)' },
      ],
      onChange: (v) => update('threshold', Number(v)),
    }),
    uiSwitchRow({
      checked: state.fail_open === 'on', disabled: busy, name: 'triage-fail-open',
      label: 'Fail open when worker is offline',
      hint: 'Fall through to the main model if the local GLiDE worker is unavailable.',
      onChange: (on) => update('fail_open', on ? 'on' : 'off'),
    }),
    e('p', { className: 'rc-muted' }, `Worker endpoint: ${state.endpoint}`),
    note ? e('p', { className: 'rc-muted', role: 'status' }, note) : null)
}


// Issue #40: Setup › Notes. GET /notes-setup -> { contract: 'ruby-notes-setup/v1', revision, apps: [{ kind, label,
// enabled, how, location_key, location, folders, unmapped_lane }], not_possible: [{ kind, label, why }] }. POST
// /notes-setup { target_profile, op: 'preview', kind, folders, unmapped_lane, location } -> { rows: [{ folder, treated }],
// other, no_folder, listed, more } (reads only the chosen folder on this computer), and { ..., op: 'save', enabled,
// revision } -> the refreshed status. A save is offered only for the exact draft the preview showed. No field here is a
// password, token or address: sign-ins stay in Hermes (hermes -p ruby mcp login <server>).
export const NOTES_LANES = ['personal', 'business', 'work', 'ignore']
const NOTES_LANE_TEXT = { personal: 'Personal', business: 'Business', work: 'Work', ignore: 'Not read' }
const NOTES_WHERE = { vault: 'Notes folder on this computer', export_dir: 'Unzipped Google Takeout folder', server: 'Hermes MCP server name',
  key_file: 'Key file from your administrator (its path on this computer; Ruby never shows or copies it)' }
const notesStatus = (v) => v && v.contract === 'ruby-notes-setup/v1' && Array.isArray(v.apps) && /^[0-9a-f]{64}$/.test(v.revision || '') ? v : null

export function NotesSetup({ ctx }) {
  const [status, setStatus] = useState(undefined)
  const [open, setOpen] = useState(null)
  const [tick, setTick] = useState(0)
  useEffect(() => {
    let live = true
    ctx.rest('/notes-setup').then((v) => { if (live) setStatus(notesStatus(v)) }, () => { if (live) setStatus(null) })
    return () => { live = false }
  }, [ctx, tick])
  const [note, setNote] = useState(null)
  const done = (view, said) => { setStatus(notesStatus(view)); setOpen(null); setNote(said || null) }
  return e('section', { className: 'rc-card rc-span', 'aria-label': 'Notes', 'data-rc': 'notes' },
    e('h2', null, 'Notes'),
    e('p', { className: 'rc-muted' }, 'Ruby only reads notes; she never changes them. Notes without a folder count as work, and work notes are never sent to a Hermes model.'),
    status === undefined ? e('p', { role: 'status' }, 'Checking…') : null,
    status === null ? e('p', { role: 'status', 'data-rc': 'notes-unavailable' }, 'Notes settings are unavailable here. Check that Ruby and Controls are up to date.') : null,
    status && status.all_off ? e('p', { role: 'status', 'data-rc': 'notes-all-off' }, status.all_off_why || 'Notes are switched off for every notes app.') : null,
    note ? e('p', { role: 'status', 'data-rc': 'notes-saved' }, note) : null,
    status ? e('div', { className: 'rc-c-rows' },
      ...status.apps.map((app) => e(NotesApp, { key: app.kind, ctx, app, revision: status.revision, open: open === app.kind,
        toggle: () => setOpen(open === app.kind ? null : app.kind), done, reload: () => setTick((n) => n + 1) })),
      ...(status.not_possible || []).map((np) => e('div', { key: np.kind, className: 'rc-c-item', role: 'group', 'aria-label': np.label, 'data-rc': `notes-${np.kind}` },
        cRowHead(np.label, np.why, cPill('Not possible', 'none', 'notes-state'))))) : null)
}

function NotesApp({ ctx, app, revision, open, toggle, done, reload }) {
  const [draft, setDraft] = useState(() => ({ location: app.location || '', unmapped: app.unmapped_lane || 'work', mailbox: app.mailbox || '',
    rows: Object.entries(app.folders || {}).map(([folder, lane]) => ({ folder, lane })) }))
  const labels = app.labels !== false            // Google Keep for Workspace: Google's API gives no labels
  const asksMailbox = 'mailbox' in app
  const [shown, setShown] = useState(null)
  const [error, setError] = useState(null)
  const [busy, setBusy] = useState(false)
  const [confirmed, setConfirmed] = useState(false)   // all notes off: the person confirmed which apps stay off
  const [offer, setOffer] = useState(null)           // a strict firewall's declaration Ruby offered
  const where = app.location_key
  const folders = {}
  for (const r of draft.rows) if (r.folder.trim()) folders[r.folder.trim()] = r.lane
  const body = { kind: app.kind, folders, unmapped_lane: draft.unmapped, location: where ? draft.location.trim() : null,
    ...(asksMailbox ? { mailbox: draft.mailbox.trim() } : {}) }
  const key = JSON.stringify(body)
  const edit = (f) => { setDraft((d) => f({ ...d, rows: d.rows.map((r) => ({ ...r })) })); setShown(null); setError(null); setConfirmed(false); setOffer(null) }
  async function send(op, extra) {
    setBusy(true); setError(null); setOffer(null)
    try {
      return await ctx.rest('/notes-setup', { method: 'POST', body: { target_profile: TARGET, op, ...body, ...extra } })
    } catch (err) {
      const why = parseRestError(err)
      setError(why.code === 'notes_invalid' && why.message ? why.message : 'Could not reach Ruby. Nothing was changed.')
      if (op === 'save' && !extra.declare && why.declare && typeof why.declare.source === 'string' && typeof why.declare.environment === 'string') setOffer({ enabled: extra.enabled, declare: why.declare })
      if (op === 'save') reload()
      return null
    } finally { setBusy(false) }
  }
  async function preview() { const pv = await send('preview', {}); if (pv && Array.isArray(pv.rows)) { setShown({ key, pv }); setConfirmed(false) } }
  // All notes off: the save names exactly the apps the preview listed (`confirm_off`); they stay off.
  const wake = (ready) => ready && shown.pv.all_off && Array.isArray(shown.pv.wake) ? shown.pv.wake : null
  async function save(enabled, declare) {
    const list = enabled ? wake(shown && shown.key === key) : null
    const v = await send('save', { enabled, revision, ...(list ? { confirm_off: list.map((w) => w.kind) } : {}), ...(declare ? { declare } : {}) })
    if (v) done(v, enabled && list ? `${app.label} is on. Notes are on again for ${app.label} only` + (list.length ? `; ${list.map((w) => w.label).join(', ')} stay off.` : '.') : null)
  }
  const ready = shown && shown.key === key
  const held = ready && shown.pv.all_off
  const laneSelect = (value, onChange, label) => e('select', { value, 'aria-label': label, disabled: busy, onChange: (ev) => onChange(ev.target.value) },
    ...NOTES_LANES.map((l) => e('option', { key: l, value: l }, NOTES_LANE_TEXT[l])))
  return e('div', { className: 'rc-c-item', role: 'group', 'aria-label': app.label, 'data-rc': `notes-${app.kind}` },
    cRowHead(app.label, app.how, cPill(app.enabled ? 'On' : app.held ? 'Off: notes are switched off for every app' : 'Off', app.enabled ? 'ok' : 'none', 'notes-state'),
      cChangeButton(open, app.label, 'notes-change', toggle)),
    open ? e('div', { className: 'rc-c-picker', 'data-rc': 'notes-setup' },
      where ? e('label', { className: 'rc-row' }, NOTES_WHERE[where],
        e('input', { type: 'text', value: draft.location, maxLength: 1000, disabled: busy, 'data-rc': 'notes-location',
          onChange: (ev) => { const v = ev.target.value; edit((d) => ({ ...d, location: v })) } })) : null,
      asksMailbox ? e('label', { className: 'rc-row' }, 'Google Workspace email address to read (one)',
        e('input', { type: 'email', value: draft.mailbox, maxLength: 254, disabled: busy, 'data-rc': 'notes-mailbox',
          onChange: (ev) => { const v = ev.target.value; edit((d) => ({ ...d, mailbox: v })) } })) : null,
      labels ? e('fieldset', { className: 'rc-options' }, e('legend', null, 'Folders, notebooks or labels'),
        ...draft.rows.map((r, i) => e('div', { key: String(i), className: 'rc-row' },
          e('input', { type: 'text', value: r.folder, maxLength: 200, disabled: busy, 'aria-label': 'Folder name', 'data-rc': 'notes-folder',
            onChange: (ev) => { const v = ev.target.value; edit((d) => { d.rows[i].folder = v; return d }) } }),
          laneSelect(r.lane, (v) => edit((d) => { d.rows[i].lane = v; return d }), 'How it is treated'),
          e('button', { type: 'button', disabled: busy, onClick: () => edit((d) => { d.rows.splice(i, 1); return d }) }, 'Remove'))),
        e('button', { type: 'button', disabled: busy, 'data-rc': 'notes-add', onClick: () => edit((d) => { d.rows.push({ folder: '', lane: 'personal' }); return d }) }, 'Add a folder')) : null,
      labels ? e('label', { className: 'rc-row' }, 'Every other folder', laneSelect(draft.unmapped, (v) => edit((d) => ({ ...d, unmapped: v })), 'Every other folder')) : null,
      e('div', { className: 'rc-row' }, e('button', { type: 'button', disabled: busy, 'data-rc': 'notes-preview', onClick: preview }, 'Show what Ruby will read')),
      error ? e('p', { role: 'alert', 'data-rc': 'notes-error' }, error) : null,
      ready ? e('div', { 'data-rc': 'notes-shown' },
        e('p', null, shown.pv.listed ? 'Ruby will read these folders like this:' : labels ? 'Ruby cannot list this app\u2019s folders before it is connected. These rules apply:' : 'This app gives Ruby no folders or labels. These rules apply:'),
        typeof shown.pv.allowing === 'string' ? e('p', { 'data-rc': 'notes-allowing' }, shown.pv.allowing) : null,
        e('ul', null, ...shown.pv.rows.map((r) => e('li', { key: r.folder }, `${r.folder}: ${r.treated}`)),
          labels ? e('li', { key: '_other' }, `Every other folder: ${shown.pv.other}`) : null,
          shown.pv.no_folder ? e('li', { key: '_none' }, labels ? `Notes without a folder: ${shown.pv.no_folder}` : `Every note: ${shown.pv.no_folder}`) : null),
        shown.pv.more ? e('p', { className: 'rc-muted' }, 'More folders are treated the same way as “Every other folder” or their parent.') : null,
        held ? e('div', { 'data-rc': 'notes-wake' },
          e('p', null, `Notes are switched off for every app. Turning on ${app.label} turns notes back on for ${app.label} only.`),
          (shown.pv.wake || []).length ? e('p', null, `These apps have saved settings and are saved as off in the same step: ${shown.pv.wake.map((w) => w.label).join(', ')}.`) : null,
          e('label', { className: 'rc-row' }, e('input', { type: 'checkbox', checked: confirmed, disabled: busy, 'data-rc': 'notes-confirm-off', onChange: (ev) => setConfirmed(ev.target.checked) }),
            `Turn on ${app.label} only`)) : null,
        e('div', { className: 'rc-row' },
          e('button', { type: 'button', 'data-kind': 'primary', disabled: busy || (held && !confirmed), 'data-rc': 'notes-save', onClick: () => save(true) }, app.enabled ? 'Save these settings' : `Turn on ${app.label}`))) : null,
      offer ? e('div', { 'data-rc': 'notes-declare' },
        e('p', null, `Your settings have a strict firewall that does not name ${offer.declare.source}. Ruby can declare ${offer.declare.source} as ${offer.declare.environment} data and save ${app.label} with it, in one step. Nothing else in the firewall changes.`),
        e('button', { type: 'button', disabled: busy, 'data-rc': 'notes-declare-save', onClick: () => save(offer.enabled, offer.declare) }, `Declare ${offer.declare.source} as ${offer.declare.environment} data and save`)) : null,
      app.enabled ? e('div', { className: 'rc-row' }, e('button', { type: 'button', disabled: busy, 'data-rc': 'notes-off', onClick: () => save(false) }, `Turn off ${app.label}`)) : null) : null)
}

// Independent of the editable task manager. This row changes only Ruby's read consent.
const tickLanes = ['personal', 'business', 'work']
const tickAlias = (v) => typeof v === 'string' && /^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$/.test(v)
function tickStatus(v) {
  if (!v || typeof v.enabled !== 'boolean' || typeof v.configured !== 'boolean' || Object.keys(v).length !== 4) return null
  if (tickAlias(v.server) && tickLanes.includes(v.lane)) return v
  return !v.enabled && v.server === null && v.lane === null ? v : null
}

function TickTickSection({ ctx, refresh, locked }) {
  const [status, setStatus] = useState(undefined)
  const [open, setOpen] = useState(false)
  const [busy, setBusy] = useState(false)
  const [failed, setFailed] = useState(false)
  const seq = useRef(0)
  useEffect(() => {
    if (busy) return
    const id = ++seq.current
    async function load() {
      let view = null
      try { view = tickStatus(await ctx.rest('/ticktick')) } catch { /* unavailable is not Off */ }
      if (id === seq.current) setStatus(view)
    }
    load()
    return () => { ++seq.current }
  }, [ctx, refresh, busy])

  async function save(enabled, server, lane) {
    if (!status || busy || locked) return
    ++seq.current
    setBusy(true); setFailed(false)
    try {
      const body = { target_profile: TARGET, enabled, server, lane, consent_today_only: enabled, expected: status }
      const view = tickStatus(await ctx.rest('/ticktick', { method: 'POST', body }))
      if (!view || view.enabled !== enabled || (enabled && (view.server !== server || view.lane !== lane))) throw new Error()
      setStatus(view)
    } catch {
      setStatus(null); setFailed(true)
    } finally {
      setBusy(false); setOpen(false) // refresh from disk even on a lost reply; never replay consent
    }
  }
  const on = status?.enabled
  const label = status === undefined ? 'Checking…' : !status ? 'Unknown' : on ? (status.configured ? 'On' : 'Check setup') : 'Off'
  return e('div', { className: 'rc-c-item', role: 'group', 'aria-label': 'TickTick', 'data-rc': 'ticktick' },
    cRowHead('TickTick', 'Read today’s unfinished tasks. Disconnect other task readers first.',
      cPill(label, on ? (status.configured ? 'ok' : 'warn') : status ? 'none' : 'warn', 'ticktick-state'),
      status && !on ? cChangeButton(open, 'TickTick', 'ticktick-change', () => setOpen(!open)) : null),
    failed ? e('p', { role: 'alert' }, 'Could not confirm the change. Check the latest status before trying again.') : null,
    status === null ? e('p', { role: 'status' }, 'TickTick settings are unavailable. Check that Ruby and Controls are up to date.') : null,
    on ? e('div', { className: 'rc-row' },
      e('span', null, `${status.server} · ${status.lane} · Today only, no writes. Turning off leaves Hermes sign-in intact.`),
      e('button', { type: 'button', 'data-rc': 'ticktick-disable', disabled: busy || locked,
        onClick: () => save(false, status.server, status.lane) }, 'Turn off TickTick')) : null,
    open && status && !on ? e(TickTickSetup, { key: JSON.stringify([status.server, status.lane, status.configured]),
      initial: status.server || 'ticktick', save, disabled: busy || locked }) : null)
}

function TickTickSetup({ initial, save, disabled }) {
  const [server, setServer] = useState(initial)
  const [lane, setLane] = useState('')
  const [consent, setConsent] = useState(false)
  const valid = tickAlias(server)
  const ready = !disabled && valid && tickLanes.includes(lane) && consent
  return e('div', { className: 'rc-c-picker' },
    e('p', null, 'First follow docs/TICKTICK.md. In the ruby profile, use the official MCP server https://mcp.ticktick.com with OAuth restricted to oauth.scope: tasks:read. Then sign in from a terminal:'),
    e('p', null, e('code', null, `hermes -p ruby mcp login ${valid ? server : 'ticktick'}`)),
    e('p', { className: 'rc-muted' }, 'Check the requested permissions before approving. Controls does not sign in, check credentials or change Hermes settings.'),
    e('label', { className: 'rc-row' }, 'MCP server name',
      e('input', { type: 'text', value: server, maxLength: 64, disabled, 'aria-invalid': !valid,
        onChange: ev => { setServer(ev.target.value); setConsent(false) } })),
    !valid ? e('p', { role: 'alert' }, 'Use a server name, not a URL. Start with a letter or number; use only letters, numbers, underscores and hyphens.') : null,
    e('label', { className: 'rc-row' }, 'Task lane',
      e('select', { value: lane, disabled, onChange: ev => { setLane(ev.target.value); setConsent(false) } },
        e('option', { value: '' }, 'Choose a lane'), ...tickLanes.map(v => e('option', { key: v, value: v }, v)))),
    e('label', { className: 'rc-row' },
      e('input', { type: 'checkbox', disabled: disabled || !valid || !lane, checked: consent, onChange: ev => setConsent(ev.target.checked) }),
      e('span', null, 'Allow Ruby to read TickTick tasks due today only on each check. No writes to TickTick.')),
    e('div', { className: 'rc-row' }, e('button', { type: 'button', disabled: !ready, 'data-kind': 'primary', 'data-rc': 'ticktick-save',
      onClick: () => { if (ready) save(true, server, lane) } }, 'Turn on TickTick')))
}

// native1215: inbox notifications. Instead of Ruby's usual messaging path, Hermes sends one fixed generic alert to
// the home channel of ONE platform the owner chose; the suggestion itself is read locally (rubyctl notices review).
// GET /notices -> exactly { state, selected, options: [{ platform, code }], revision }. POST /notices with
// { target_profile, op: 'select', platform, code } or { target_profile, op: 'disconnect' | 'resume', revision } (the Controls
// profile guard, as on every other write) -> the refreshed status dict; a refusal is the usual { ok: false, code }.
// The page sends only the code or revision from the GET a review was made on: never a default, never a retry, never
// another platform. Codes and revisions are opaque and never drawn; no chat id, target or token ever reaches here.
export const NOTICE_TEXT = 'Ruby has a suggestion. Open Ruby to review it.'
const NOTICE_STATES = ['off', 'active', 'paused', 'changed', 'unavailable', 'invalid', 'held']
const NOTICE_OPAQUE = /^[A-Za-z0-9_-]{16,128}$/     // the backend's own bound for Ruby's opaque code / revision
const NOTICE_PLATFORM = /^[a-z][a-z0-9_]{0,31}$/
const NOTICE_SAFE_CODE = /^[a-z][a-z0-9_]{0,63}(:[a-z][a-z0-9_]{0,63})?$/
const NOTICE_STATE_LABEL = { off: 'Not chosen', active: 'On', paused: 'Paused', changed: 'Changed in Hermes', unavailable: 'Unavailable', invalid: 'Damaged', held: 'Off and held' }
const NOTICE_STATE_TONE = { active: 'ok', paused: 'warn', changed: 'warn', unavailable: 'bad', invalid: 'bad', held: 'warn' }
const NOTICE_PLATFORM_LABEL = { telegram: 'Telegram', discord: 'Discord', slack: 'Slack', whatsapp: 'WhatsApp', signal: 'Signal',
  matrix: 'Matrix', mattermost: 'Mattermost', email: 'Email', sms: 'SMS', imessage: 'iMessage' }
const noticePlatformText = (k) => NOTICE_PLATFORM_LABEL[k] || providerName(k)
const NOTICE_READ = 'How to read a suggestion'
const NOTICE_ABOUT = [
  'Optional, and separate from \u201cWhere Ruby texts you\u201d. Ruby changes nothing until you choose a platform here.',
  `Instead of Ruby\u2019s usual messages, Hermes sends one fixed, generic alert to the home channel this profile has set for the platform you choose: \u201c${NOTICE_TEXT}\u201d Nothing else is ever in it.`,
  `Only for personal, non-work suggestions. You read the suggestion itself on this computer (see \u201c${NOTICE_READ}\u201d below); it is never sent.`,
  'The alert is one-way: Ruby reads no replies, and nothing there approves, answers or does anything.',
  'It goes to the platform\u2019s Hermes home channel, which may be a group: anyone who can see that channel sees the alert.',
  'Earlier delivery settings (from before this screen) stay where they are; this page does not read or change them. While notices are chosen, Ruby uses neither them nor any other messaging path.',
  'Ruby never picks a platform for you and never switches to another one. If your choice stops being available, Ruby sends nothing.',
  'Turning notices off holds Ruby\u2019s messages: nothing is sent anywhere until you choose a platform here again or press \u201cSend normal messages again\u201d.'
]
const NOTICE_ERR_TEXT = {
  stale_choice: 'Ruby\u2019s notification settings changed since you reviewed this. Review again.',
  stale_revision: 'Ruby\u2019s notification settings changed since you reviewed this. Review again.',
  notices_unpinned: 'Ruby Controls does not trust this Ruby\u2019s notification files yet. Update Ruby or Ruby Controls so they match.',
  unsafe_path: 'A Ruby notification file is a link or is not private, so Ruby Controls does not use it.',
  nothing_to_change: 'Ruby\u2019s messages are not on hold here.',
  host_relay_present: 'Another assistant delivers Ruby\u2019s messages through the host relay. Disconnect the relay first.',
  duplicate_job: 'Another Hermes job also runs Ruby\u2019s alert. Remove that copy in Hermes first.',
  not_eligible: 'That platform cannot receive notices in Hermes right now.',
  unavailable: 'Notifications are not available in Hermes right now.',
  private_channel_selected: 'Something is chosen under \u201cWhere Ruby texts you\u201d; disconnect it first.',
  unsupported_topology: TOPOLOGY_TEXT,
  intent_invalid: 'Something changed in Ruby or Hermes since you reviewed this. Review again.',
  intent_expired: 'This review expired. Review again.'
}
// A write whose outcome is unknown (no answer, a server error, or a change Ruby made but could not re-read) is never
// reported as "not changed": the page re-reads and shows what Ruby reports.
const NOTICE_UNSURE = ['unreachable', 'error', 'refresh_failed']
const safeNoticeCode = (code) => (isStr(code) && NOTICE_SAFE_CODE.test(code) ? code : 'error')
// The sentence never carries Ruby's code: the row shows it under "Technical details" (safeNoticeCode).
const noticeErrText = (code) => {
  const c = safeNoticeCode(code)
  if (NOTICE_UNSURE.includes(c)) return 'Ruby Controls could not confirm what happened. What Ruby reports now is shown here.'
  return `Not changed: ${NOTICE_ERR_TEXT[c] || 'Ruby refused it.'} Nothing was changed.`
}
// Shown for the default ~/.hermes install, the same form as PROVIDER_CLI.
const NOTICE_CLI_BASE = 'HERMES_HOME=~/.hermes/profiles/ruby PYTHONPATH=~/.hermes/hermes-agent ~/.hermes/hermes-agent/venv/bin/python rubyctl.py notices'
export const NOTICE_CLI = { status: `${NOTICE_CLI_BASE} status`, select: `${NOTICE_CLI_BASE} select <platform> --confirm <code>`,
  disconnect: `${NOTICE_CLI_BASE} disconnect --revision <revision>`, resume: `${NOTICE_CLI_BASE} resume --revision <revision>`, review: `${NOTICE_CLI_BASE} review` }

const OUTPUT_KINDS = { suggestion: 'Suggestion', brief: 'Morning brief', midday: 'Midday check-in', wrap: 'Daily wrap-up', digest: 'Digest',
  checkin: 'Plan check-in', followup: 'Follow-up', reminder: 'Reminder', reset: 'Reset' }
function validOutputs(page) {
  if (!exactKeys(page, ['items', 'next']) || !Array.isArray(page.items) || page.items.length > 20 ||
      !(page.next === null || (isStr(page.next) && page.next.length))) return false
  const seen = new Set()
  for (const row of page.items) {
    if (!exactKeys(row, ['key', 'revision', 'kind', 'at', 'text', 'state', 'rating']) ||
        !isStr(row.key) || !/^[srdpfmbaz]:[0-9]+$/.test(row.key) || seen.has(row.key) ||
        !isStr(row.revision) || !/^[a-f0-9]{64}$/.test(row.revision) ||
        !isStr(row.kind) || !Object.hasOwn(OUTPUT_KINDS, row.kind) ||
        !isStr(row.at) || !Number.isFinite(Date.parse(row.at)) || !(row.text === null || isStr(row.text)) ||
        !['confirmed', 'unconfirmed'].includes(row.state) || ![null, 'useful', 'not_useful'].includes(row.rating)) return false
    seen.add(row.key)
  }
  return true
}

// Private rows live only in this Home card. No effect or shell poll loads them.
const outputEpoch = () => typeof gatewayActivationEpoch === 'function' ? gatewayActivationEpoch() : 0
function OutputFeedback({ ctx }) {
  const [view, setView] = useState(null)
  const flight = useRef(null)
  React.useLayoutEffect(() => () => { flight.current = null }, [ctx])
  function hide() { flight.current = null; setView(null) }
  async function request(before, row, rating) {
    if (flight.current || host.state.profile.get() !== TARGET) return
    const ticket = {}
    flight.current = ticket
    const epoch = outputEpoch()
    if (row && view.epoch !== epoch) { hide(); return }
    const current = () => flight.current === ticket && host.state.profile.get() === TARGET && outputEpoch() === epoch
    const post = body => ctx.rest('/output-feedback', { method: 'POST', body: { target_profile: TARGET, ...body } })
    setView({ busy: true, message: row ? 'Saving rating…' : 'Loading outputs…' })
    let saved = false
    try {
      if (row) {
        const answer = await post({ op: 'rate', key: row.key, revision: row.revision, rating })
        if (!current()) return
        if (!exactKeys(answer, ['saved']) || answer.saved !== true) throw new Error('unconfirmed')
        saved = true
      }
      const page = await post({ op: 'list', before })
      if (!current()) return
      if (!validOutputs(page) || (before && page.next === before)) throw new Error('invalid page')
      setView({ page, before, epoch, message: saved ? 'Rating saved.' : '' })
    } catch {
      if (current()) setView({ error: true, message: saved ? 'Rating saved, but the list could not refresh.'
        : row ? 'Ruby could not confirm your rating. Reload to check the latest version.' : 'Ruby could not load outputs.' })
    } finally {
      if (flight.current === ticket) {
        if (!current()) setView(null)
        flight.current = null
      }
    }
  }
  const page = view && view.page
  return e('section', { className: 'rc-card', 'aria-label': 'Feedback' },
    e('div', { className: 'rc-hrow' }, e('h2', null, 'Feedback'),
      e('button', { type: 'button', 'aria-expanded': !!view, onClick: view ? hide : () => request(null) }, view ? 'Hide outputs' : 'Review outputs')),
    !view ? e('p', { className: 'rc-muted' }, 'See and rate Ruby’s suggestions, check-ins and digests. Opening this list may show private text.') : null,
    view && view.message ? e('p', { role: view.error ? 'alert' : 'status' }, view.message) : null,
    view && view.error ? e('button', { type: 'button', onClick: () => request(null) }, 'Reload outputs') : null,
    page && !page.items.length ? e('p', null, 'No outputs to review here.') : null,
    page ? page.items.map(row => {
      const label = `${OUTPUT_KINDS[row.kind]} · ${new Date(row.at).toLocaleString()}`
      const choice = (value, text) => e('button', { type: 'button', 'aria-pressed': row.rating === value,
        disabled: row.rating === value, onClick: () => request(view.before, row, value) }, text)
      return e('article', { key: row.key, 'aria-label': label, className: 'rc-b2-item' },
        e('strong', null, label),
        row.state === 'unconfirmed' ? e('p', { className: 'rc-muted' }, 'Delivery unconfirmed') : null,
        e('p', { dir: 'auto', style: { whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' } }, row.text ?? 'Text unavailable or private'),
        e('div', { className: 'rc-row' }, choice('useful', 'Useful'), choice('not_useful', 'Not useful'),
          row.rating ? e('span', { className: 'rc-muted' }, row.rating === 'useful' ? 'Rated useful' : 'Rated not useful') : null))
    }) : null,
    page ? e('div', { className: 'rc-row' },
      view.before ? e('button', { type: 'button', onClick: () => request(null) }, 'Latest outputs') : null,
      page.next ? e('button', { type: 'button', onClick: () => request(page.next) }, 'Older outputs') : null) : null)
}

const exactKeys = (o, keys) => !!o && typeof o === 'object' && !Array.isArray(o) && Object.keys(o).length === keys.length && keys.every((k) => Object.hasOwn(o, k))
// The exact native status dict, or null: an extra key, a duplicate platform or an unknown state is not guessed at.
export function noticesStatus(s) {
  if (!exactKeys(s, ['state', 'selected', 'options', 'revision']) || !NOTICE_STATES.includes(s.state) || !isStr(s.selected) ||
      !isStr(s.revision) || !NOTICE_OPAQUE.test(s.revision) || !Array.isArray(s.options) || s.options.length > 32) return null
  if ((s.selected && !NOTICE_PLATFORM.test(s.selected)) || ((s.state === 'active' || s.state === 'paused') && !s.selected) || (s.state === 'off' && s.selected)) return null
  const seen = new Set()
  for (const o of s.options) {
    if (!exactKeys(o, ['platform', 'code']) || !isStr(o.platform) || !NOTICE_PLATFORM.test(o.platform) || !isStr(o.code) ||
        !NOTICE_OPAQUE.test(o.code) || seen.has(o.platform)) return null
    seen.add(o.platform)
  }
  return { state: s.state, selected: s.selected, options: s.options.map((o) => ({ platform: o.platform, code: o.code })), revision: s.revision }
}

export function noticesStateText(s) {
  const name = noticePlatformText(s.selected)
  if (s.state === 'off') return s.options.length ? 'Not chosen. Nothing changes until you press Change and choose a platform.'
    : 'No platform with a Hermes home channel Ruby can use is set up yet. Set a home channel in Hermes and it appears here. Ruby works without notices.'
  if (s.state === 'active') return `On: Ruby sends the fixed alert to your ${name} home channel, and no other messages.`
  if (s.state === 'paused') return `Your ${name} alert is chosen, but its job in Hermes is paused, so Ruby sends nothing. Once Ruby\u2019s checks are running, press Change and choose ${name} again to start it.`
  if (s.state === 'changed') return `Your ${name} home channel changed in Hermes since you chose it, so Ruby sends nothing. Choose again to keep notices on, or turn them off.`
  if (s.state === 'unavailable') return s.selected
    ? `${name} is no longer available in Hermes, so Ruby sends nothing and does not switch to another platform. Reconnect it in Hermes, choose again, or turn notices off.`
    : 'Notifications are not available in Hermes right now, so nothing can be chosen. Nothing is sent.'
  if (s.state === 'invalid') return 'Ruby\u2019s notification settings are damaged or not private, so Ruby sends no notices and no other messages. Turn notices off to reset them.'
  return 'Off and held: Ruby sends nothing on any channel. Press \u201cSend normal messages again\u201d to go back to Telegram or iMessage, or Change to choose a platform for the alert.'
}

function noticesCliBox() {
  return cCommand('notices-cli',
    e('p', null, 'You can do the same from a terminal, in the folder of Ruby\u2019s checkout:'),
    e('p', null, e('code', { 'data-rc': 'notices-cli-status' }, NOTICE_CLI.status)),
    e('p', null, e('code', { 'data-rc': 'notices-cli-select' }, NOTICE_CLI.select)),
    e('p', null, e('code', { 'data-rc': 'notices-cli-disconnect' }, NOTICE_CLI.disconnect)),
    e('p', null, e('code', { 'data-rc': 'notices-cli-resume' }, NOTICE_CLI.resume)),
    e('p', null, e('code', { 'data-rc': 'notices-cli-review' }, NOTICE_CLI.review)),
    e('p', { className: 'rc-muted' }, 'status lists each platform with its confirmation code and the current revision; select, turn off or resume only with the values it shows. resume ends the hold after turning off. review shows waiting suggestions on this computer only. Reload this page afterwards.'))
}

// The suggestion is read on this computer; how is a command, so it sits under its own plainly named disclosure.
function noticesReadBox() {
  return cFold(NOTICE_READ, 'notices-read-cli',
    e('p', null, 'In a terminal, in the folder of Ruby\u2019s checkout:'),
    e('p', null, e('code', null, NOTICE_CLI.review)),
    e('p', { className: 'rc-muted' }, 'It shows waiting suggestions on this computer only.'))
}

const NOTICE_TITLE = 'Alert when a suggestion is waiting'
const NOTICE_LEAD = 'One short generic alert. The suggestion itself stays on this computer.'

// A row of the Connections card (ProvidersPanel mounts it after the three role rows).
// Optional #38 Controls addendum. No raw identity or capability is sent by the page. Opening the page reads only what
// is saved on this computer (GET); Telegram, Discord and Matrix are asked only when Check my channels is pressed.
export function WorkChannelsSection({ ctx, onState = null }) {
  const [st, setSt] = useState(null)
  const [pick, setPick] = useState('')
  const [review, setReview] = useState(null)
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState(null)
  const lock = useRef(false)
  const okDoc = doc => doc?.ok && doc.contract === 'ruby-work-channels/v1' && Array.isArray(doc.options)
  const read = async () => {
    const doc = await ctx.rest('/work-channels')
    if (!okDoc(doc)) throw new Error('unavailable')
    setSt(doc); setPick(''); onState?.(doc.revision > 0 && !!doc.personal?.current)
    return doc
  }
  const check = async () => {
    if (lock.current) return
    lock.current = true; setBusy(true); setMessage(null)
    try {
      const doc = await ctx.rest('/work-channels', { method: 'POST', body: { target_profile: 'ruby', op: 'check' } })
      if (!okDoc(doc)) throw new Error('unavailable')
      setSt(doc); onState?.(doc.revision > 0 && !!doc.personal?.current)
    } catch (_) {
      setMessage('Ruby could not check the channels. Try again.')
    } finally { lock.current = false; setBusy(false) }
  }
  useEffect(() => { let live = true; ctx.rest('/work-channels').then(doc => {
    if (live && okDoc(doc)) { setSt(doc); onState?.(doc.revision > 0 && !!doc.personal?.current) }
  }).catch(() => {}); return () => { live = false } }, [ctx])
  if (!st) return null // older Ruby: leave the existing Setup page alone
  const option = st.options.find(o => o.choice === pick)
  const where = value => value ? `${value.platform} · ${value.destination}${value.current ? '' : ' (unavailable)'}` : 'None'
  const save = async body => {
    if (lock.current) return
    lock.current = true; setBusy(true); setMessage(null); setReview(null)
    try {
      const answer = await ctx.rest('/work-channels', { method: 'POST', body: { target_profile: 'ruby', ...body } })
      if (!answer?.ok || !(answer.saved || answer.disabled || answer.disconnected)) throw new Error('unconfirmed')
      await read()
      setMessage('Saved. The destination and work permission are checked again before sending.')
    } catch (_) {
      setMessage('Ruby could not confirm the change. Refresh before trying again.')
    } finally { lock.current = false; setBusy(false) }
  }
  return e('section', { className: 'rc-card', 'aria-label': 'Full messages and work', 'data-rc': 'work-channels' },
    e('h3', null, 'Full messages and work'),
    e('p', null, `Personal messages: ${where(st.personal)}`),
    e('p', null, `Work messages: ${where(st.work)}`),
    st.held ? e('p', { role: 'status' }, 'The chosen channel is unavailable or disconnected. Ruby will not use a backup.') : null,
    st.checked ? null : e('p', { className: 'rc-muted', 'data-rc': 'work-not-checked' },
      'Ruby has not asked Telegram, Discord or Matrix anything yet. Check my channels asks them which private destinations you can choose.'),
    st.checked ? e('label', null, 'Private channel ', e('select', { 'data-rc': 'work-pick', value: pick, disabled: busy || !!review,
      onChange: ev => { if (!review && !busy) setPick(ev.target.value) } },
      e('option', { value: '' }, 'Choose a private destination'),
      ...st.options.map(o => e('option', { key: o.choice, value: o.choice }, `${o.platform} · ${o.destination}`)))) : null,
    option && !option.replies ? e('p', { className: 'rc-muted' }, 'One-way full text. Interactive day plans and follow-ups need verified replies and will not run here.') : null,
    e('button', { type: 'button', 'data-rc': 'work-select', disabled: !option || busy || !!review,
      onClick: () => setReview({ op: 'select', option }) }, 'Use for personal messages'),
    e('button', { type: 'button', 'data-rc': 'work-on', disabled: !option || busy || !!review || option.work_enabled,
      onClick: () => setReview({ op: 'work_on', option }) }, 'Allow work messages'),
    e('button', { type: 'button', 'data-rc': 'work-off', disabled: busy,
      onClick: () => save({ op: 'work_off' }) }, 'Turn work messages off'),
    e('button', { type: 'button', disabled: busy || !!review,
      onClick: () => save({ op: 'disconnect' }) }, 'Disconnect full messages'),
    e('button', { type: 'button', 'data-rc': 'work-check', disabled: busy || !!review,
      onClick: () => { check() } }, 'Check my channels'),
    review ? e('div', { className: 'rc-msg', 'data-tone': 'warn', 'data-rc': 'work-confirm', role: 'group', 'aria-label': 'Confirm channel change' },
      e('p', null, `${review.option.platform} · ${review.option.destination}`),
      e('p', null, review.op === 'work_on' ? review.option.disclosure : 'Send full personal messages to this exact private destination. Work starts off. Ruby will not use a backup.'),
      e('button', { type: 'button', 'data-rc': 'work-confirm-yes', onClick: () => save({ op: review.op, choice: review.option.choice,
        ...(review.op === 'work_on' ? { confirmation: review.option.confirmation } : {}) }) }, 'Confirm'),
      e('button', { type: 'button', onClick: () => setReview(null) }, 'Cancel')) : null,
    ...(st.unavailable || []).map(o => e('p', { key: o.platform, className: 'rc-muted' }, `${o.platform}: ${o.reason}`)),
    message ? e('p', { role: 'status' }, message) : null)
}

// #43 optional addendum (ruby-relay-assistant/v1): speak through the main assistant. The page sends only names and
// opaque choices it was given; the assistant, chat and person are always re-read by Ruby.
const RELAY_CONTRACT = 'ruby-relay-assistant/v1'
const RELAY_TEST = { waiting: 'Waiting for the assistant to send it.', taken: 'The assistant is sending it.',
  sent: 'Sent. Reply to it in that chat (any word).', not_sent: 'Not sent. Is the assistant running? Try again.',
  unknown: 'Unknown: it may have arrived. Check the chat before trying again.' }
// The assistant's own check before each message (it asks the chat service itself): why it sent nothing.
const RELAY_REFUSED = {
  not_private: 'The chat is no longer a private chat between you and your assistant (someone else may be in it), so nothing was sent there. Turn this off and set it up again with a private chat.',
  other_person: 'Someone other than the person who confirmed this chat is in it now, so nothing was sent there.',
  no_proof: 'Your assistant could not check with the chat service that this chat is still private, so nothing was sent. Ruby checks again with the next message.',
  matrix_encrypted: 'This Matrix room is encrypted (or your assistant\u2019s Matrix encryption is not off). Ruby only uses unencrypted Matrix rooms for now, so nothing was sent.',
  unsupported_platform: 'This chat service is not supported yet. Ruby works with Telegram, Discord and unencrypted Matrix.',
  too_long: 'A message was too long to send in one piece there, so it was not sent.',
  chat_unknown: 'Your assistant no longer knows this chat, so nothing was sent.',
  late: 'A message could no longer reach you in time after your assistant\u2019s check, so it was not sent. Ruby never sends it later.',
  check_failed: 'Your assistant could not ask Ruby whether a message may still go out just before sending it, so nothing was sent. Ruby asks again with the next message.' }
const RELAY_CLEANUP = { hands: 'ruby-hands', calendar: 'your Ruby calendar profile' }
const relayOk = d => d?.ok === true && d.contract === RELAY_CONTRACT && Array.isArray(d.assistants) && d.relay
const RELAY_APPROVALS = {
  on: p => `Approvals through your assistant: on. ${p} can approve Ruby\u2019s suggested changes there (go, undo, the choices Ruby offers), as in Ruby\u2019s own chat.`,
  off: () => 'Approvals through your assistant: off. Ruby sends only plain suggestions there, nothing that would change something.',
  hands_missing: () => 'Approvals were allowed, but ruby-hands no longer lists them, so nothing can be approved there. Stop them, then allow them again.',
  left: () => 'Approvals through your assistant are off, but Ruby\u2019s entry is still in ruby-hands. Press Stop approvals to remove it.' }
// Day-plan calendar blocks through the assistant (Ruby's own calendar profile only; #43 with #45)
const RELAY_CALENDAR = {
  on: () => 'Day plans you accept there can add blocks to your Ruby calendar.',
  missing: () => 'Your Ruby calendar profile does not list this chat, so day plans you accept there add nothing to your calendar. Stop approvals, then allow them again.',
  left: () => 'Ruby\u2019s entry is still in your Ruby calendar profile. Press Stop approvals to remove it.' }
const relayLeftovers = ans => [ans.hands_entry_removed === false ? 'ruby-hands' : null,
  ans.calendar_entry_removed === false ? 'your Ruby calendar profile' : null].filter(Boolean)
const RELAY_BLOCKED = { 'relay:hands_not_installed': 'Set up ruby-hands first: it makes the changes you approve.',
  'relay:hands_sources_full': 'ruby-hands already lists two chats that may approve. Remove one there first.',
  'relay:hands_config_invalid': 'ruby-hands\u2019 settings file could not be read, so Ruby will not change it.',
  'relay:hands_config_unsafe': 'ruby-hands\u2019 settings file is not a plain file, so Ruby will not change it.',
  ...Object.fromEntries([['home', 'Hermes folder'], ['profiles', 'Hermes profiles folder'], ['state', 'Hermes state folder']]
    .map(([k, what]) => [`relay:unsafe_folder:${k}`, `Your ${what} can be changed by other users of this computer, so Ruby adds no approvals and uses none. Make it writable only by you (for example: chmod go-w on that folder), then reload this page.`])) }

export function RelaySection({ ctx }) {
  const [st, setSt] = useState(null)
  const [profile, setProfile] = useState('')
  const [chat, setChat] = useState('')
  const [review, setReview] = useState(null)
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState(null)
  const lock = useRef(false)
  const read = async () => {
    const doc = await ctx.rest('/relay')
    if (!relayOk(doc)) throw new Error('unavailable')
    setSt(doc)
    return doc
  }
  useEffect(() => { let live = true; ctx.rest('/relay').then(doc => { if (live && relayOk(doc)) setSt(doc) })
    .catch(() => {}); return () => { live = false } }, [ctx])
  if (!st) return null // older Ruby: no card
  const post = async (body, done) => {
    if (lock.current) return null
    lock.current = true; setBusy(true); setMessage(null)
    try {
      const answer = await ctx.rest('/relay', { method: 'POST', body: { target_profile: 'ruby', ...body } })
      if (!answer?.ok) throw new Error(answer?.code || 'unconfirmed')
      if (done) setMessage(done(answer))
      await read()
      return answer
    } catch (err) {
      setMessage(`Ruby could not confirm the change (${String(err?.message || 'unconfirmed')}). Refresh before trying again.`)
      return null
    } finally { lock.current = false; setBusy(false) }
  }
  const r = st.relay
  const on = r.state !== 'off'
  const a = st.assistants.find(x => x.profile === profile)
  const c = a?.chats.find(x => x.chat === chat)
  const preview = async (op, extra = {}) => { const pv = await post({ op, ...extra }); if (pv?.confirm) setReview({ op, ...extra, ...pv }) }
  const confirmText = rv => rv.op === 'on'
    ? `Ruby's messages will go through ${st.pairing?.profile} to ${st.pairing?.chat_name}, each starting with “Ruby:”. When you turn this off, Ruby goes back to: ${rv.earlier}.`
    : rv.op === 'approvals' ? rv.says
      : `Turn off and go back to: ${rv.earlier}.${rv.restores ? '' : ' Ruby will not send messages anywhere until you choose a way.'}`
  const left = ans => relayLeftovers(ans).length ? ` Ruby could not remove its entry from ${relayLeftovers(ans).join(' and ')}; ${rv0(ans)}` : ''
  const rv0 = ans => ans.off ? 'press Remove Ruby\u2019s leftover entries to try again.' : 'press Stop approvals again.'
  const doneText = (rv, ans) => Array.isArray(ans.cleanup) && !on ? (ans.cleanup.length
      ? `Ruby could not remove its entry from ${ans.cleanup.map(k => RELAY_CLEANUP[k] || k).join(' and ')} yet; press Remove Ruby\u2019s leftover entries again.`
      : 'Ruby removed its leftover entries. Nothing else changed.')
    : rv.op === 'on' ? 'On. Ruby speaks through your assistant now.'
    : rv.op === 'approvals' ? (rv.on
      ? (ans.calendar_entry === 'failed' ? 'Approvals through your assistant are on for suggested changes. Ruby could not add its entry to your Ruby calendar profile, so day plans there add nothing to your calendar.'
        : 'Approvals through your assistant are on.')
      : 'Approvals through your assistant are off.' + left(ans))
      : (ans.restored ? `Off. Messages go back to: ${ans.restored}.` : 'Off. Ruby is holding messages until you choose a way.') + left(ans)
  const confirmBox = review ? e('div', { className: 'rc-msg', 'data-tone': 'warn', 'data-rc': 'relay-confirm', role: 'group',
    'aria-label': review.op === 'on' ? 'Confirm turning on' : review.op === 'approvals' ? 'Confirm approvals' : 'Confirm turning off' },
    e('p', null, confirmText(review)),
    e('button', { type: 'button', 'data-rc': 'relay-confirm-yes', disabled: busy, onClick: () => {
      const rv = review; setReview(null)
      post({ op: rv.op, ...(rv.op === 'approvals' ? { on: rv.on } : {}), confirm: rv.confirm }, ans => doneText(rv, ans))
    } }, 'Confirm'),
    e('button', { type: 'button', onClick: () => setReview(null) }, 'Cancel')) : null
  const counts = r.texts ? `Last 7 days: ${r.texts.sent} delivered, ${r.texts.not_sent} not sent, ${r.texts.unknown} unknown (may have arrived).` : null
  const body = on ? [
    e('p', { key: 'who', 'data-rc': 'relay-where' }, r.bound ? `Through ${r.profile} · ${r.chat_name} · replies from ${r.person}` : 'Set up without a confirmed person: replies cannot approve anything.'),
    r.assistant !== 'running' ? e('p', { key: 'off', role: 'status', 'data-rc': 'relay-assistant-off' },
      'The assistant is off or not checking for Ruby\u2019s messages. Nothing is being delivered, and Ruby does not count those messages as sent.') : null,
    counts ? e('p', { key: 'n', className: 'rc-muted', 'data-rc': 'relay-counts' }, counts) : null,
    r.bound && RELAY_APPROVALS[r.approvals] ? e('p', { key: 'ap', 'data-rc': 'relay-approvals' }, RELAY_APPROVALS[r.approvals](r.person)) : null,
    r.bound && RELAY_CALENDAR[r.calendar] ? e('p', { key: 'apc', 'data-rc': 'relay-calendar' }, RELAY_CALENDAR[r.calendar]()) : null,
    RELAY_REFUSED[r.refused] ? e('p', { key: 'rf', role: 'status', 'data-rc': 'relay-refused' }, RELAY_REFUSED[r.refused]) : null,
    r.bound && r.approvals === 'off' && r.approvals_blocked && RELAY_BLOCKED[r.approvals_blocked]
      ? e('p', { key: 'apb', className: 'rc-muted', 'data-rc': 'relay-approvals-blocked' }, RELAY_BLOCKED[r.approvals_blocked]) : null,
    r.bound && r.approvals === 'off' ? e('button', { key: 'apon', type: 'button', 'data-rc': 'relay-approvals-on',
      disabled: busy || !!review || !!r.approvals_blocked, onClick: () => preview('approvals', { on: true }) }, `Allow approvals from ${r.person}`) : null,
    r.bound && (['on', 'hands_missing', 'left'].includes(r.approvals) || r.calendar === 'left') ? e('button', { key: 'apoff', type: 'button', 'data-rc': 'relay-approvals-off',
      disabled: busy || !!review, onClick: () => preview('approvals', { on: false }) }, 'Stop approvals') : null,
    e('button', { key: 'b', type: 'button', 'data-rc': 'relay-off', disabled: busy || !!review, onClick: () => preview('off') }, 'Turn off')]
  : [
    ...(r.cleanup?.length ? [e('p', { key: 'cl', role: 'status', 'data-rc': 'relay-cleanup' },
      `Ruby\u2019s entry is still in ${r.cleanup.map(k => RELAY_CLEANUP[k] || k).join(' and ')}. It allows nothing; press Remove Ruby\u2019s leftover entries to try again.`),
    e('button', { key: 'clb', type: 'button', 'data-rc': 'relay-cleanup-retry', disabled: busy || !!review,
      onClick: () => preview('approvals', { on: false }) }, 'Remove Ruby\u2019s leftover entries')] : []),
    st.full_text_selected ? e('p', { key: 'ft', role: 'status' }, 'Disconnect Full messages first: Ruby uses one way to send at a time.') : null,
    e('label', { key: 'a' }, 'Assistant ', e('select', { 'data-rc': 'relay-profile', value: profile, disabled: busy,
      onChange: ev => { setProfile(ev.target.value); setChat('') } },
      e('option', { value: '' }, 'Choose your main assistant'),
      ...st.assistants.map(x => e('option', { key: x.profile, value: x.profile }, x.profile)))),
    a && a.plugin !== 'enabled' ? e('button', { key: 'i', type: 'button', 'data-rc': 'relay-install', disabled: busy,
      onClick: () => post({ op: 'install', profile }, ans => ans.enabled
        ? `Installed in ${profile}. Restart ${profile} so it loads the plugin.` : `Copied to ${profile}, but Hermes did not enable it. Run: hermes plugins enable ruby_relay (in ${profile}).`) },
      a.plugin === 'outdated' ? `Update the Ruby plugin in ${profile}` : `Install the Ruby plugin in ${profile}`) : null,
    a && a.plugin !== 'absent' ? e('button', { key: 'u', type: 'button', 'data-rc': 'relay-uninstall', disabled: busy,
      onClick: () => post({ op: 'uninstall', profile }, () => `Removed from ${profile}.`) }, `Remove the Ruby plugin from ${profile}`) : null,
    a && a.plugin === 'enabled' ? e('label', { key: 'c' }, 'Private chat ', e('select', { 'data-rc': 'relay-chat', value: chat, disabled: busy,
      onChange: ev => setChat(ev.target.value) }, e('option', { value: '' }, 'Choose the private chat'),
      ...a.chats.map(x => e('option', { key: x.chat, value: x.chat }, `${x.name} (${x.platform})`)))) : null,
    a && a.plugin === 'enabled' && !a.chats.length ? e('p', { key: 'nc', className: 'rc-muted' }, 'No private chat found. Send your assistant a message first, then refresh.') : null,
    c ? e('button', { key: 't', type: 'button', 'data-rc': 'relay-test', disabled: busy,
      onClick: () => post({ op: 'pair', profile, platform: c.platform, chat: c.chat }) }, 'Send a test message') : null,
    st.pairing ? e('p', { key: 'p', role: 'status', 'data-rc': 'relay-test-state' }, st.pairing.person
      ? `Test reply received from ${st.pairing.person} in ${st.pairing.chat_name}.` : `Test message to ${st.pairing.chat_name}: ${RELAY_REFUSED[st.pairing.reason] ? 'Not sent. ' + RELAY_REFUSED[st.pairing.reason] : RELAY_TEST[st.pairing.test] || RELAY_TEST.not_sent}`) : null,
    st.pairing?.person ? e('button', { key: 'on', type: 'button', 'data-rc': 'relay-on', disabled: busy || !!review || st.full_text_selected,
      onClick: () => preview('on') }, 'Turn on') : null]
  return e('section', { className: 'rc-card', 'aria-label': 'Speak through your main assistant', 'data-rc': 'relay' },
    e('h3', null, 'Speak through your main assistant'),
    e('p', { className: 'rc-muted' }, 'Ruby\u2019s messages arrive in your assistant\u2019s private chat, each starting with \u201cRuby:\u201d. Replies to them, and an exact answer to Ruby\u2019s one waiting question, go to Ruby; everything else stays with your assistant. The assistant itself can never approve anything: only your own replies can, and only after you allow approvals here.'),
    e('p', { className: 'rc-muted', 'data-rc': 'relay-excluded' }, st.excluded),
    e('p', { className: 'rc-muted', 'data-rc': 'relay-platforms' }, 'Works with Telegram, Discord and unencrypted Matrix private chats. Other chat services are not supported yet. Before each message your assistant checks with the chat service that the chat is still private between you and it; if it cannot, nothing is sent.'),
    ...body, confirmBox,
    e('button', { type: 'button', disabled: busy, onClick: () => read().catch(() => setMessage('Ruby could not refresh this.')) }, 'Refresh'),
    message ? e('p', { role: 'status', 'data-rc': 'relay-message' }, message) : null)
}

export function NoticesSection({ ctx, refresh = null, stale = null, messages = null, fullText = false }) {
  const [st, setSt] = useState(null)              // null = reading | { s } | { err }
  const [pick, setPick] = useState(null)          // platform being considered; never preset
  const [open, setOpen] = useState(false)         // the picker; closed until Change is pressed
  const [pending, setPending] = useState(null)    // { id, op, body, revision, label, effects }
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState(null)            // { tone, text, cli, code }
  const live = useRef(true)
  const seq = useRef(0)
  const rid = useRef(0)
  const used = useRef(new Set())
  const reviewRef = useFocusOnOpen(pending ? pending.id : null)
  useEffect(() => () => { live.current = false }, [])
  const load = useCallback(async () => {
    const n = ++seq.current
    try {
      const r = await ctx.rest('/notices')
      if (!live.current || n !== seq.current) return
      const s = noticesStatus(r)
      setSt(s ? { s } : { err: r && isStr(r.error) ? r.error : 'notices_bad_reply' })
    } catch (err) {
      if (!live.current || n !== seq.current) return
      const x = parseRestError(err)
      setSt({ err: x.status === 404 || x.code === 'needs_notices' ? 'notices_unsupported' : x.code })
    }
  }, [ctx])
  // Re-read whenever Connections re-reads (each successful poll hands down a new providers view).
  useEffect(() => { load() }, [load, refresh])
  const s = st && st.s ? st.s : null
  const rev = s ? s.revision : null
  useEffect(() => {
    if (pending && pending.revision !== rev) {
      setPending(null)
      setMsg({ tone: 'warn', text: 'Ruby\u2019s notification settings changed since you reviewed this, so it can no longer be confirmed. Nothing was changed; review again.' })
    }
  }, [rev])
  useEffect(() => {
    if (stale && pending) {
      setPending(null)
      setMsg({ tone: 'warn', text: 'The open review was withdrawn because Ruby could not be reached. Nothing was changed.' })
    }
  }, [stale])

  // Where the alert goes and who can see it. In the open while choosing; folded, not removed, the rest of the time.
  const about = e('ul', { className: 'rc-list', 'data-rc': 'notices-about' }, ...(fullText ? [NOTICE_ABOUT[0], NOTICE_ABOUT[2], NOTICE_ABOUT[3], NOTICE_ABOUT[4], 'The separate Full messages and work choice can carry supported daily messages. Its destination, availability, permission and limits still apply. Turning the alert off does not choose a different full-text destination.'] : NOTICE_ABOUT).map((t, i) => e('li', { key: String(i) }, t)))
  const aboutFold = cFold('What this alert does and does not do', 'notices-about-fold', about, noticesReadBox())
  const box = (state, ...kids) => e('div', { className: 'rc-c-item', role: 'group', 'aria-label': NOTICE_TITLE, 'data-rc': 'notices', 'data-state': state }, ...kids)
  if (st === null) return box('reading', cRowHead(NOTICE_TITLE, NOTICE_LEAD), e('p', { className: 'rc-muted' }, 'Reading notification choices\u2026'), aboutFold)
  if (!s) {
    const code = isStr(st.err) && NOTICE_SAFE_CODE.test(st.err) ? st.err : 'error'
    const text = code === 'notices_unsupported' ? 'This Ruby Controls does not offer notification choices yet, so nothing here can turn them on.'
      : code === 'notices_bad_reply' ? 'Ruby reported notification choices in a form this page does not understand, so nothing can be chosen here.'
        : 'Ruby Controls could not read notification choices, so nothing can be chosen here right now.'
    return box('unknown', cRowHead(NOTICE_TITLE, NOTICE_LEAD),
      e('p', { className: 'rc-msg', 'data-tone': 'warn', role: 'status', 'data-rc': 'notices-unavailable' }, text),
      cTech('notices-tech', [`Code: ${code}`]), noticesCliBox(), aboutFold)
  }

  const privateChosen = !!(messages && isStr(messages.selected) && messages.selected)
  const locked = busy || !!pending || !!stale
  const want = open && pick && s.options.some((o) => o.platform === pick) ? pick : null
  const same = want !== null && s.state === 'active' && want === s.selected
  const canSelect = !locked && !!want && !same && !privateChosen && s.state !== 'invalid'
  const canResume = !locked && s.state === 'held'
  const canOff = !locked && (!!s.selected || s.state === 'invalid')

  const reviewSelect = () => {
    const o = s.options.find((x) => x.platform === want)
    if (!o || !canSelect) return
    const name = noticePlatformText(o.platform)
    setMsg(null)
    setPending({ id: ++rid.current, op: 'select', revision: s.revision, body: { target_profile: TARGET, op: 'select', platform: o.platform, code: o.code },
      label: `Send Ruby notices to your ${name} home channel`,
      effects: [
        `Hermes sends only this fixed alert to the home channel this profile has set for ${name}: \u201c${NOTICE_TEXT}\u201d`,
        `Only for personal, non-work suggestions. The suggestion stays on this computer; see \u201c${NOTICE_READ}\u201d above.`,
        fullText ? 'Personal suggestions use the fixed alert. Supported daily messages use the separately confirmed full-text channel; its own permission and limits still apply.' : 'This replaces Ruby\u2019s usual messaging path: while notices are on, Ruby sends no other messages anywhere.',
        'Ruby reads no replies there, and nothing there approves, answers or does anything.',
        `If that home channel changes in Hermes or ${name} stops being available, Ruby sends nothing and does not switch to another platform. Anyone who can see that channel can see the alert.`,
        ...(s.selected && s.selected !== o.platform ? [`Your current choice, ${noticePlatformText(s.selected)}, is replaced.`] : [])
      ] })
  }
  const reviewOff = () => {
    if (!canOff) return
    setMsg(null)
    setPending({ id: ++rid.current, op: 'disconnect', revision: s.revision, body: { target_profile: TARGET, op: 'disconnect', revision: s.revision },
      label: s.selected ? `Turn off notices to ${noticePlatformText(s.selected)}` : 'Turn off notices',
      effects: [
        'Ruby stops sending notices.',
        fullText ? 'The alert stops. The separate full-text choice is not changed; supported daily messages remain subject to its own settings.' : 'Ruby\u2019s messages stay held: Ruby sends nothing on any channel, including earlier delivery settings, until you choose a platform again or press \u201cSend normal messages again\u201d.',
        'Earlier delivery settings are not changed or removed.'
      ] })
  }
  const reviewResume = () => {
    if (!canResume) return
    setMsg(null)
    setPending({ id: ++rid.current, op: 'resume', revision: s.revision, body: { target_profile: TARGET, op: 'resume', revision: s.revision },
      label: 'Send normal messages again',
      effects: [
        fullText ? 'The notice hold ends. Full messages still use the separately confirmed destination, not an earlier connection.' : 'Ruby can send its usual messages again, through the Telegram or iMessage connection you set up before. If you never set one up, Ruby still sends nothing.',
        'Your messages will carry their full text again, not the generic alert.',
        'Practice mode, a pause, your hours and your limits still apply. This does not turn on live messages.',
        'If the evening digest is running, it can post to Telegram again, even in practice mode.',
        'The alert stays off.'
      ] })
  }
  const confirm = async () => {
    const q = pending
    if (!q || busy || stale || q.revision !== rev || used.current.has(q.id)) return
    used.current.add(q.id)   // one confirmation, one request: never re-sent
    setBusy(true); setMsg(null)
    try {
      const r = await ctx.rest('/notices', { method: 'POST', body: q.body })
      if (!live.current) return
      setPending(null); setPick(null); setOpen(false)
      const s2 = noticesStatus(r)
      if (!s2) {
        const code = safeNoticeCode(r && isStr(r.error) ? r.error : 'error')
        setMsg({ tone: 'bad', cli: true, code, text: noticeErrText(code) })
        await load()
        return
      }
      seq.current += 1   // a read still in flight answers an older state
      setSt({ s: s2 })
      const name = noticePlatformText(s2.selected)
      if (q.op === 'select') {
        setMsg(s2.state === 'paused' && s2.selected === q.body.platform
          ? { tone: 'warn', text: `Saved, but the alert is paused because Ruby\u2019s own checks are paused. After you start them, choose ${name} here again.` }
          : s2.state === 'active' && s2.selected === q.body.platform
          ? { tone: 'ok', text: `Done by Ruby \u2014 notices go to your ${name} home channel. Ruby sends only the fixed alert there.` }
          : { tone: 'warn', text: `Ruby answered, but notices are not on (${NOTICE_STATE_LABEL[s2.state]}). The row shows what Ruby reports.` })
      } else if (q.op === 'resume') {
        setMsg(s2.state !== 'held'
          ? { tone: 'ok', text: 'Done by Ruby \u2014 the hold is over. Ruby can send its usual messages again.' }
          : { tone: 'warn', text: 'Ruby answered, but its messages are still on hold. The row shows what Ruby reports.' })
      } else {
        setMsg(s2.state === 'held' || s2.state === 'off'
          ? { tone: 'ok', text: `Done by Ruby \u2014 notices are off.${s2.state === 'held' ? ' Ruby\u2019s messages are on hold until you choose a platform again or press \u201cSend normal messages again\u201d.' : ''}` }
          : { tone: 'warn', text: `Ruby answered, but notices are not off (${NOTICE_STATE_LABEL[s2.state]}). The row shows what Ruby reports.` })
      }
    } catch (err) {
      if (!live.current) return
      setPending(null)
      const code = safeNoticeCode(parseRestError(err).code)
      setMsg({ tone: 'bad', cli: true, code, text: noticeErrText(code) })
      await load()
    } finally { if (live.current) setBusy(false) }
  }

  const reviewBox = pending ? uiConfirm({ label: 'Review before Ruby changes notifications', title: pending.label, name: `notices-${pending.op}`,
    tone: pending.op === 'select' ? 'info' : 'warn', boxRef: reviewRef, onConfirm: confirm, onCancel: () => setPending(null), busy, blocked: !!stale },
  e('p', { className: 'rc-muted' }, 'If you confirm:'),
  e('ul', { className: 'rc-list', 'data-rc': 'effects' }, ...pending.effects.map((t, i) => e('li', { key: String(i) }, t))),
  e('p', { className: 'rc-muted' }, 'Nothing changes unless you confirm.')) : null
  const picker = open ? e('div', { className: 'rc-c-picker', role: 'group', 'aria-label': `Choose: ${NOTICE_TITLE}`, 'data-rc': 'notices-picker' },
    about, noticesReadBox(),
    s.options.length ? e('fieldset', { className: 'rc-options', disabled: locked },
      e('legend', null, `Platforms with a Hermes home channel (${s.options.length})`),
      ...s.options.map((o) => e('label', { key: o.platform, className: 'rc-row' },
        e('input', { type: 'radio', name: 'rc-notices', value: o.platform, checked: want === o.platform, disabled: locked,
          onChange: () => setPick(o.platform) }),
        e('span', null, `${noticePlatformText(o.platform)} \u00b7 its Hermes home channel`, o.platform === s.selected ? ' (your choice)' : '')))) : null,
    e('div', { className: 'rc-row' },
      e('button', { type: 'button', 'data-kind': 'primary', 'data-rc': 'notices-review', disabled: !canSelect, onClick: reviewSelect },
        s.selected && want && want !== s.selected ? 'Review change' : 'Review choice'),
      e('button', { type: 'button', 'data-rc': 'notices-disconnect', disabled: !canOff, onClick: reviewOff }, 'Turn off'))) : aboutFold
  // At rest: title, the one line about where the suggestion stays, the pill and the button. A state line only when
  // the pill does not say it all; it names the chosen platform, so there is no separate "Your choice" line.
  const explain = fullText ? `Alert: ${NOTICE_STATE_LABEL[s.state]}. The separate full-text destination can carry supported daily messages, subject to its own settings.` : s.state === 'off' && s.options.length ? null : noticesStateText(s)
  return box(s.state,
    cRowHead(NOTICE_TITLE, NOTICE_LEAD,
      cPill(NOTICE_STATE_LABEL[s.state], NOTICE_STATE_TONE[s.state] || 'none', 'notices-state'),
      cChangeButton(open, NOTICE_TITLE, 'notices-change', () => { setOpen((o) => !o); setPick(null) })),
    explain ? e('p', { 'data-rc': 'notices-explain' }, explain) : null,
    s.state === 'held' ? e('div', { className: 'rc-row' },
      e('button', { type: 'button', 'data-rc': 'notices-resume', disabled: !canResume, onClick: reviewResume }, 'Send normal messages again')) : null,
    s.state === 'invalid' ? cTech('notices-tech', ['The settings file is native-notices.json. \u201crubyctl.py notices status\u201d shows what Ruby reads.']) : null,
    privateChosen ? e('p', { className: 'rc-msg', 'data-tone': 'warn', 'data-rc': 'notices-conflict' },
      `${providerNames(messages).get(messages.selected)} is chosen under \u201cWhere Ruby texts you\u201d. The alert replaces it and cannot be chosen alongside it: disconnect it above first.`) : null,
    picker,
    msg ? e('div', { className: 'rc-msg', 'data-tone': msg.tone, role: msg.tone === 'bad' ? 'alert' : 'status' }, msg.text) : null,
    msg && msg.code ? cTech('notices-msg-tech', [`Code: ${msg.code}`]) : null,
    msg && msg.cli ? noticesCliBox() : null,
    reviewBox)
}

// ---------------------------------------------------------------- Asking in plain words, and Tech News (Spaces v2)
// Two more bodies for POST /spaces/request. assistant: the user's words, or a choice Ruby offered, become a list, a
// Space to open, a question, or a review; it never saves, and a review is confirmed like any other. news: the saved
// front page of a Tech News Space and the user's own presses on it, each bound to the version on screen. Everything
// from Ruby is checked whole and drawn as text; articles open only through the host, only over https. Every headline
// and update time is the computer's own; the saved time zone is for the 7:00 am schedule alone.
const spaceAsk = (intent) => ({ op: 'assistant', intent })
const spaceNews = (id, action, more = {}) => ({ op: 'news', id, action, ...more })
// Each action and the one kind of change it may come back as (null: any of them, or none).
const ASK_KIND = { ask: null, list: null, open: null, create: 'create', news: 'create', redesign: 'revise', chart: 'revise', add: 'add', update: 'update', remove: 'remove', undo: 'undo' }
const ASK_KINDS = new Set(Object.values(ASK_KIND).filter(Boolean))
const ASK_EXAMPLES = ['Make a Space about tech news', 'Make a Space for AI news only', 'Show my Spaces']
const ASK_SAYS = {
  ambiguous: 'Ruby could not tell what to do with that. Name the Space and say one thing at a time. Nothing was changed.',
  unsupported: 'Ruby cannot do that in a Space. She can show, make, change and undo Spaces and their entries. Nothing was changed.',
  not_found: 'Ruby found no Space by that name. Nothing was changed.',
  row_not_found: 'Ruby found no such entry in that Space. Nothing was changed.'
}
const NEWS_FOCUS = [['top', 'Daily top headlines', 'The main technology stories of the day'], ['ai_only', 'AI only', 'Models, research and AI products, without general startup funding'],
  ['ai_startups', 'AI and startups', 'Models, research, new companies and funding'], ['gadgets', 'Big Tech, gadgets and deals', 'Devices, large companies and offers']]
const NEWS_FOCUS_NAME = Object.fromEntries(NEWS_FOCUS)
const NEWS_KIND = { ai: 'AI', startups: 'Startups', tech: 'Tech', gadgets: 'Gadgets', funding: 'Funding' }
const NEWS_OLD_S = 36 * 3600

const askError = (code, unsure) => (Object.hasOwn(ASK_SAYS, code) ? ASK_SAYS[code] : spaceError(code, unsure))
const askIntentOk = (x) => spObj(x) && spOnly(x, ['action', 'target', 'row', 'values', 'text', 'focus']) && isStr(x.action) && Object.hasOwn(ASK_KIND, x.action) &&
  ['target', 'row', 'text'].every((k) => x[k] === undefined || isStr(x[k])) && (x.values === undefined || spObj(x.values)) && (x.focus === undefined || (isStr(x.focus) && Object.hasOwn(NEWS_FOCUS_NAME, x.focus)))
// Ruby's answer to the words, or null when it is not one of the four this page knows.
export function spaceAskResult(r) {
  if (!spObj(r)) return null
  if (r.type === 'list') return Array.isArray(r.spaces) && r.spaces.every(spaceSummaryOk) ? r : null
  if (r.type === 'open') return isStr(r.id) && SPACE_ID_RE.test(r.id) ? r : null
  if (r.type === 'review') return spObj(r.review) && r.review.ok === true && spObj(r.review.change) ? r : null
  if (r.type !== 'choose' || !spWords(r.question) || !spFits(r.question, SPACE_MAX.text) || !Array.isArray(r.choices) || !r.choices.length || r.choices.length > 100) return null
  return r.choices.every((c) => spObj(c) && spWords(c.label) && spFits(c.label, SPACE_MAX.text) && askIntentOk(c.intent)) ? r : null
}

// A Tech News Space is an ordinary definition of exactly this shape; anything else keeps the ordinary page.
export function spaceIsNews(d) {
  const [f, w] = [d.fields[0], d.widgets[0]]
  return d.title === 'Tech News' && d.fields.length === 1 && d.widgets.length === 1 && f.type === 'text' && f.label === 'Coverage' && f.key.startsWith('tech_news_') && Object.hasOwn(NEWS_FOCUS_NAME, f.key.slice(10)) &&
    w.type === 'table' && w.title === 'Headlines' && w.field === undefined && w.group === undefined
}
function newsUrlOk(t) {
  if (!isStr(t) || t.length > 2048 || !/^https:\/\/[^\s\\]+$/.test(t)) return false
  try { const u = new URL(t); return u.protocol === 'https:' && !u.username && !u.password && !u.port && u.hostname.includes('.') } catch { return false }
}
const newsStoryOk = (s) => spObj(s) && isStr(s.id) && /^[0-9a-f]{64}$/.test(s.id) && spWords(s.title) && spFits(s.title, SPACE_MAX.text) && isStr(s.summary) && spFits(s.summary, SPACE_MAX.note) &&
  isStr(s.category) && Object.hasOwn(NEWS_KIND, s.category) && spWords(s.source) && spFits(s.source, SPACE_MAX.text) && newsUrlOk(s.url) && spInt(s.published)
const newsStoriesOk = (a) => Array.isArray(a) && a.length <= 2000 && a.every(newsStoryOk) && new Set(a.map((s) => s.id)).size === a.length
// Up to 8 short, plain names of projects or topics.
const NEWS_TOPICS = { most: 8, min: 2, max: 48 }
const newsTopicsOk = (a) => Array.isArray(a) && a.length <= NEWS_TOPICS.most && a.every((t) => spWords(t) && spFits(t, NEWS_TOPICS.max)) && new Set(a.map(newsFold)).size === a.length
// A picture only as base64 of a whole JPEG, spelled the one canonical way; anything else gets Ruby's own artwork.
const NEWS_PIC_MAX = 16000
function newsPicOk(t) {
  if (!isStr(t) || t.length > NEWS_PIC_MAX || !/^[A-Za-z0-9+/]+={0,2}$/.test(t)) return false
  try { const b = atob(t); return btoa(b) === t && b.startsWith('\xff\xd8\xff') && b.endsWith('\xff\xd9') } catch { return false }
}
// The saved front page exactly as the contract describes it, or null. An older Ruby sends no interests, highlights,
// thumbnails or zone_set. A highlight or picture that does not fit is left out; interests that cannot be read refuse
// the page, because saving settings sends them back.
export function spaceFeed(f) {
  if (!(spObj(f) && isStr(f.focus) && Object.hasOwn(NEWS_FOCUS_NAME, f.focus) && typeof f.daily === 'boolean' && typeof f.brief === 'boolean' && typeof f.pending === 'boolean' &&
    isStr(f.zone) && f.zone.length > 0 && f.zone.length <= 64 && spInt(f.version) && spInt(f.updated) && isStr(f.error) && /^[a-z0-9_:]{0,80}$/.test(f.error) && newsStoriesOk(f.stories) && newsStoriesOk(f.saved) &&
    (f.interests === undefined || newsTopicsOk(f.interests)))) return null
  const here = new Set(f.stories.map((s) => s.id))
  const highlights = []
  for (const h of Array.isArray(f.highlights) ? f.highlights.slice(0, 3) : []) if (spObj(h) && here.delete(h.id) && spWords(h.reason) && spFits(h.reason, 400)) highlights.push({ id: h.id, reason: h.reason })
  const pics = spObj(f.thumbnails) ? f.thumbnails : {}
  const thumbnails = new Map([...f.stories, ...f.saved].filter((s) => Object.hasOwn(pics, s.id) && newsPicOk(pics[s.id])).map((s) => [s.id, pics[s.id]]))
  return { ...f, highlights, thumbnails, zone_set: typeof f.zone_set === 'boolean' ? f.zone_set : null }
}

const newsDate = (s, zone, how) => new Date(s * 1000).toLocaleString('en-US', { ...how, timeZone: formats(zone) ? zone : 'UTC' })
const NEWS_AT = { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit', timeZoneName: 'short' }
function newsWhen(s, zone) {
  const m = Math.floor((Date.now() / 1000 - s) / 60)
  if (!s) return ''
  const at = newsDate(s, zone, NEWS_AT)
  return m < 0 || m >= 1440 ? at : `${m < 60 ? `${Math.max(1, m)} min ago` : `${Math.floor(m / 60)} h ago`} \u00b7 ${at}`
}
// What the clock here says when it is next 7:00 am in the schedule's zone; null when that is the same zone.
function newsSeven(zone, here) {
  if (zone === here || !formats(zone)) return null
  const there = new Intl.DateTimeFormat('en-US', { timeZone: zone, hour: '2-digit', minute: '2-digit', hourCycle: 'h23' })
  const start = Math.ceil(Date.now() / 900000) * 900
  for (let s = start; s < start + 90000; s += 900) if (there.format(s * 1000) === '07:00') return newsDate(s, here, { hour: 'numeric', minute: '2-digit', timeZoneName: 'short' })
  return null
}
const newsFold = (t) => t.normalize('NFKC').toLowerCase()
// zone '' : none was ever chosen. Ruby keeps UTC until then; an older Ruby cannot say, so UTC with nothing scheduled counts.
const newsSettings = (f) => ({ focus: f.focus, daily: f.daily, brief: f.brief, zone: f.zone === 'UTC' && !f.zone_set && !f.daily && !f.brief ? '' : f.zone, interests: f.interests || [] })
const newsOnOff = (on) => (on ? 'On' : 'Off')
function newsSettingLines(a, b) {
  const row = (name, x, y) => (x === y ? null : `${name}: ${x} \u2192 ${y}`)
  return [row('Coverage', NEWS_FOCUS_NAME[a.focus], NEWS_FOCUS_NAME[b.focus]), row('Daily update at 7:00 am', newsOnOff(a.daily), newsOnOff(b.daily)), row('Short morning brief', newsOnOff(a.brief), newsOnOff(b.brief)), row('Schedule time zone', a.zone || 'not chosen yet', b.zone || 'not chosen yet'),
    row('Your interests', a.interests.join(', ') || 'none', b.interests.join(', ') || 'none')].filter(Boolean)
}
// The list with what was typed added (commas separate), or what is wrong with it.
function newsTopicsWith(list, typed) {
  const out = [...list]
  for (const part of typed.split(',')) {
    const t = part.normalize('NFKC').trim().replace(/\s+/g, ' ')
    if (!t || out.some((x) => newsFold(x) === newsFold(t))) continue
    const n = [...t].length
    if (n < NEWS_TOPICS.min || n > NEWS_TOPICS.max) return { bad: `Use ${NEWS_TOPICS.min} to ${NEWS_TOPICS.max} characters for each interest.` }
    if (!/\p{L}/u.test(t) || t.split(' ').some((w) => w !== '&' && !/^\.net$/i.test(w) && !/^[\p{L}\p{N}][\p{L}\p{M}\p{N}.+#&'’/-]*$/u.test(w)) || /\/\/|\bwww\.|\.\w{2,}\/|\.(com|org|gov|edu|info|dev|app|xyz)\b|[A-Za-z0-9+/-]{25,}/i.test(t)) return { bad: 'Use a plain project or topic name, such as local models or iOS. No links, codes or commands.' }
    out.push(t)
  }
  return out.length > NEWS_TOPICS.most ? { bad: `Ruby keeps up to ${NEWS_TOPICS.most} interests. Remove one first.` } : { list: out }
}
const newsCode = (code) => (code ? e('details', { className: 'rc-more rc-code' }, e('summary', null, 'Technical details'), e('p', null, `Code: ${String(code).slice(0, 80)}`)) : null)

// Ruby's own artwork for a story without a picture: [shape, tone, geometry] on a 160 by 100 canvas, the subject in the
// middle so a narrow crop keeps it. A word in the headline picks the subject, else its topic does.
const NEWS_ART = {
  model: [['path', 'l', 'M48 30 80 50 48 72M80 50 114 26M80 50 114 74M48 30V72M114 26V74'], ['circle', 'b', 48, 30, 8], ['circle', 'd', 48, 72, 8], ['circle', 'a', 80, 50, 13], ['circle', 'd', 114, 26, 8], ['circle', 'b', 114, 74, 8], ['circle', 'c', 80, 50, 5]],
  chat: [['rect', 'b', 72, 46, 54, 32, 10], ['path', 'b', 'M108 74v14L94 74z'], ['rect', 'a', 36, 18, 62, 38, 11], ['path', 'a', 'M48 52v16l16-16z'], ['circle', 'c', 54, 37, 4], ['circle', 'c', 67, 37, 4], ['circle', 'c', 80, 37, 4]],
  chip: [['path', 'l', 'M66 22v-8M80 22v-8M94 22v-8M66 86v-8M80 86v-8M94 86v-8M52 36h-8M52 50h-8M52 64h-8M116 36h-8M116 50h-8M116 64h-8'], ['rect', 'b', 52, 22, 56, 56, 9], ['rect', 'a', 63, 33, 34, 34, 5], ['path', 'm', 'M72 58V46h16M80 58v-4M88 58v-2']],
  robot: [['path', 'l', 'M80 30V18'], ['circle', 'a', 80, 15, 5], ['rect', 'b', 42, 44, 12, 18, 4], ['rect', 'b', 106, 44, 12, 18, 4], ['rect', 'a', 50, 28, 60, 48, 13], ['circle', 'c', 68, 48, 7], ['circle', 'c', 92, 48, 7], ['circle', 'b', 69, 48, 3], ['circle', 'b', 93, 48, 3], ['path', 'm', 'M70 64h20']],
  code: [['rect', 'b', 34, 18, 92, 64, 9], ['rect', 'c', 39, 32, 82, 45, 4], ['circle', 'd', 43, 25, 2.5], ['circle', 'd', 51, 25, 2.5], ['path', 'l', 'M64 44 53 54l11 10M96 44l11 10-11 10M85 42l-10 25']],
  laptop: [['rect', 'b', 46, 20, 68, 48, 6], ['rect', 'd', 51, 25, 58, 38, 2], ['rect', 'a', 57, 31, 20, 14, 2], ['rect', 'c', 82, 32, 20, 4, 2], ['rect', 'c', 82, 41, 14, 4, 2], ['rect', 'c', 57, 52, 45, 4, 2], ['path', 'a', 'M34 72h92l-7 9H41z']],
  globe: [['circle', 'a', 80, 50, 33], ['path', 'm', 'M47 50h66M80 17c-20 18-20 48 0 66M80 17c20 18 20 48 0 66M53 33c16 8 38 8 54 0M53 67c16-8 38-8 54 0'], ['circle', 'b', 108, 27, 7]],
  phone: [['rect', 'd', 84, 22, 34, 62, 7], ['rect', 'b', 52, 12, 42, 76, 8], ['rect', 'c', 57, 18, 32, 60, 3], ['rect', 'a', 61, 23, 11, 11, 3], ['rect', 'd', 75, 23, 11, 11, 3], ['rect', 'a', 61, 39, 25, 18, 3], ['rect', 'd', 61, 62, 25, 4, 2], ['rect', 'd', 61, 69, 16, 4, 2]],
  sound: [['path', 'l', 'M48 60V50a32 32 0 0 1 64 0v10'], ['rect', 'a', 40, 54, 20, 30, 8], ['rect', 'a', 100, 54, 20, 30, 8], ['rect', 'b', 55, 56, 7, 26, 3], ['rect', 'b', 98, 56, 7, 26, 3], ['path', 'l', 'M74 62v12M80 56v24M86 62v12']],
  watch: [['rect', 'd', 64, 4, 32, 92, 8], ['rect', 'b', 54, 24, 52, 52, 15], ['circle', 'a', 80, 50, 19], ['path', 'm', 'M80 39v11l8 5']],
  rocket: [['path', 'd', 'M69 68h22L80 95z'], ['path', 'b', 'M64 46 48 68l17 2zM96 46l16 22-17 2z'], ['path', 'a', 'M80 8c18 14 22 38 16 62H64C58 46 62 22 80 8z'], ['circle', 'c', 80, 38, 9], ['circle', 'b', 80, 38, 4]],
  office: [['rect', 'a', 84, 38, 36, 48, 3], ['rect', 'b', 44, 16, 46, 70, 4], ['path', 'm', 'M55 30h6M73 30h6M55 44h6M73 44h6M55 58h6M73 58h6M102 52h6M102 66h6'], ['path', 'l', 'M34 86h92']],
  growth: [['rect', 'd', 40, 62, 18, 22, 3], ['rect', 'd', 66, 50, 18, 34, 3], ['rect', 'a', 92, 36, 18, 48, 3], ['path', 'l', 'M40 46l26-16 14 7 32-21M98 14h16v15'], ['circle', 'b', 49, 74, 5]],
  shield: [['path', 'a', 'M80 10l34 12v25c0 21-15 35-34 43-19-8-34-22-34-43V22z'], ['path', 'b', 'M80 10l34 12v25c0 21-15 35-34 43z'], ['path', 'm', 'M65 50l11 11 20-23']],
  car: [['path', 'a', 'M34 68V58c0-7 4-10 12-12l11-16c2-3 5-5 9-5h25c4 0 8 2 11 5l13 16c8 1 13 5 13 12v10z'], ['path', 'c', 'M58 46l8-12h11v12zM83 34h9l11 12H83z'], ['circle', 'b', 54, 69, 11], ['circle', 'b', 107, 69, 11], ['circle', 'd', 54, 69, 4], ['circle', 'd', 107, 69, 4]],
  tag: [['path', 'd', 'M52 30h32l38 32-28 30-44-32z'], ['path', 'a', 'M42 16h34l42 38-32 34-46-40z'], ['circle', 'c', 55, 30, 6], ['path', 'm', 'M73 62l16-20M75 46h.1M87 58h.1']],
  lab: [['path', 'd', 'M70 14h20v26l24 40a7 7 0 0 1-6 10H52a7 7 0 0 1-6-10l24-40z'], ['path', 'a', 'M62 54h36l16 26a7 7 0 0 1-6 10H52a7 7 0 0 1-6-10z'], ['path', 'l', 'M65 14h30'], ['circle', 'c', 72, 74, 5], ['circle', 'c', 88, 66, 3.5]]
}
const NEWS_ART_WORDS = [['shield', /\b(security|hack\w*|breach\w*|malware|privacy|ransomware|vulnerabilit\w+|passwords?)\b/i], ['robot', /\b(robot\w*|humanoids?|drones?)\b/i], ['chip', /\b(chips?|chipmakers?|gpus?|cpus?|semiconductors?|processors?)\b/i],
  ['car', /\b(cars?|evs?|vehicles?|robotaxis?|self-driving)\b/i], ['watch', /\b(watch|watches|wearables?|smartwatch\w*)\b/i], ['phone', /\b(phones?|smartphones?|iphones?|android|pixel|ios)\b/i], ['sound', /\b(headphones?|earbuds|airpods|speakers?|audio|music)\b/i],
  ['laptop', /\b(laptops?|macbooks?|pcs?|windows|tablets?|ipads?)\b/i], ['code', /\b(code|coding|developers?|programming|github|open.source|software)\b/i], ['chat', /\b(chatbots?|chatgpt|assistants?|claude|gemini)\b/i],
  ['lab', /\b(research\w*|stud(y|ies)|scien\w+|labs?)\b/i], ['tag', /\b(deals?|sales?|discounts?|\d+% off)\b/i], ['growth', /\b(raises?|funding|ipo|valuation|revenue|shares)\b/i]]
const NEWS_ART_KIND = { ai: ['model', 'chat'], startups: ['rocket', 'office'], tech: ['laptop', 'globe'], gadgets: ['phone', 'sound'], funding: ['growth', 'office'] }
const NEWS_ART_BACK = [[['circle', 'e', 128, 16, 46], ['circle', 'e', 26, 92, 30]], [['path', 'e', 'M0 100 70 0h34L34 100zM92 100 160 2v46l-36 52z']], [['path', 'e', 'M0 66c30-18 54 14 84-2s50-20 76-8v44H0z'], ['circle', 'e', 32, 24, 13]]]
const newsShape = ([tag, tone, ...g], i) => e(tag, { key: i, className: tone, ...(tag === 'path' ? { d: g[0] } : tag === 'circle' ? { cx: g[0], cy: g[1], r: g[2] } : { x: g[0], y: g[1], width: g[2], height: g[3], rx: g[4] }) })
// Decoration only: the headline beside it says everything, so neither kind is announced.
function NewsArt({ story, pic }) {
  const [bad, setBad] = useState(null)   // the picture that would not draw
  const n = parseInt(story.id.slice(-4), 16)
  const word = NEWS_ART_WORDS.find(([, re]) => re.test(story.title))
  const art = word ? word[0] : NEWS_ART_KIND[story.category][n % 2]
  return e('span', { className: 'rc-news-art', 'aria-hidden': true, 'data-art': pic && pic !== bad ? 'photo' : art },
    pic && pic !== bad ? e('img', { src: `data:image/jpeg;base64,${pic}`, alt: '', decoding: 'async', draggable: false, onError: () => setBad(pic) })
      : e('svg', { viewBox: '0 0 160 100', preserveAspectRatio: 'xMidYMid slice', focusable: 'false' }, e('g', null, ...NEWS_ART_BACK[(n >> 1) % 3].map(newsShape)), e('g', null, ...NEWS_ART[art].map(newsShape))))
}

// ask, run: the panel's own request and its one-write-at-a-time guard, so HOLD, lost access or another connection
// clears this page like any other Space. held: a review is open, or the panel waits for Ruby. title: the Space's own
// heading, kept in one place so it holds the focus while the news arrives.
function SpaceNewsPage({ ctx, id, title, ask, run, held, api }) {
  const uid = React.useId()
  const [feed, setFeed] = useState(null)
  const [fail, setFail] = useState(null)       // { code, keep }: keep = the last good page is still shown, locked
  const [msg, setMsg] = useState(null)
  const [only, setOnly] = useState('all')      // all | one category | saved
  const [find, setFind] = useState('')
  const [edit, setEdit] = useState(null)       // the settings touched so far; the others follow Ruby's
  const [review, setReview] = useState(null)   // { from, to }: the settings it was made from, and the ones to save
  const [topic, setTopic] = useState('')       // an interest still being typed
  const [topicBad, setTopicBad] = useState(null)
  const [allFor, setAllFor] = useState(false)  // every match for the reader, not only the first
  const page = useRef(null)
  // The token never enters render state. Retire it synchronously before sending, closing or replacing a review.
  const ticket = useRef(null)
  const [checking, setChecking] = useState(false)
  const forget = useCallback(() => {
    const old = ticket.current
    ticket.current = null
    if (old) { old.token = null; if (old.cancel) old.cancel() }
    setChecking(false); setReview(null)
  }, [])
  useEffect(() => { if (held) forget() }, [held, forget])
  const topicBox = useRef(null)
  const toTopic = useRef(false)
  const alive = useRef(false)
  const seq = useRef(0)                        // only the newest request may draw
  const live = useRef(null)
  live.current = feed
  const told = useRef(null)
  const box = useFocusOnOpen(review ? 'news-settings' : null)

  const load = useCallback(async () => {
    const n = ++seq.current
    const r = await ask(spaceNews(id, 'read'))
    if (r.gone || !alive.current || n !== seq.current) return null
    const f = r.ok === true ? spaceFeed(r.result) : null
    const active = ticket.current
    if (active && (!f || active.version !== f.version || newsSettingLines(active.from, newsSettings(f)).length)) {
      forget()
      setMsg({ tone: 'warn', text: 'These settings may have changed somewhere else in the meantime. Check them and review again.' })
    }
    if (f) { live.current = f; setFeed(f); setFail(null); return f }
    const keep = (r.ok === true || r.unsure) && !!live.current
    if (!keep) { setFeed(null); setEdit(null); setReview(null); setMsg(null); setTopic('') }
    setFail({ code: r.ok === true ? 'unreadable_answer' : r.code, keep })
    return null
  }, [ask, id, forget])
  useEffect(() => {
    alive.current = true; load()
    return () => {
      alive.current = false; seq.current += 1
      if (ticket.current) {
        ticket.current.token = null
        if (ticket.current.cancel) ticket.current.cancel()
        ticket.current = null
      }
    }
  }, [load])
  useEffect(() => { api.current = { poll: load }; return () => { api.current = null } }, [api, load])
  useEffect(() => { const a = document.activeElement; if (msg && told.current && (!a || a === document.body)) told.current.focus({ preventScroll: true }) }, [msg])
  useEffect(() => { if (toTopic.current && topicBox.current) { toTopic.current = false; topicBox.current.focus() } })

  // One press: sent once with the version on screen. It counts as done only when Ruby's own page shows it.
  const press = (action, more, shows, text, next = false) => {
    if (held || fail || !live.current) return
    run(async () => {
      if (action === 'settings_confirm' && (!review || ticket.current?.review !== review)) return
      forget()
      seq.current += 1
      setMsg(null)
      const r = await ask(spaceNews(id, action, action === 'settings_confirm' ? more : { ...more, version: live.current.version }))
      if (r.gone || !alive.current) return
      let f = r.ok === true ? spaceFeed(r.result) : null
      if (f) { setFeed(f); setFail(null) } else f = await load()
      if (!alive.current) return
      const unsure = r.ok === true || r.unsure
      if (action === 'settings_confirm' && unsure && f && shows(f)) setEdit(null)
      if (unsure && f && shows(f)) setMsg({ tone: 'ok', text, next })
      else if (unsure) setMsg({ tone: 'warn', text: f ? 'Ruby did not confirm this. What is shown is what she has now; check it before trying again.' : 'Ruby did not confirm this, so it may or may not be saved. Check again when she answers.', code: r.ok !== true ? r.code : spaceFeed(r.result) ? null : 'unreadable_answer' })
      else setMsg({ tone: 'bad', text: spaceError(r.code), code: r.code })
    })
  }
  const open = async (s) => {
    let ok = false
    try { ok = !!(ctx.os && typeof ctx.os.openExternal === 'function') && (await ctx.os.openExternal(s.url)) === true } catch { /* said below */ }
    if (alive.current) setMsg(ok ? null : { tone: 'warn', text: `The article could not be opened from here. Its address is ${s.url}` })
  }
  const failed = fail ? e('div', { className: 'rc-msg rc-b-msg', 'data-tone': 'warn', role: 'alert', 'data-rc': 'news-fail' }, e('p', null, fail.keep ? `${spaceError(fail.code, true)} These are the headlines she last sent.` : spaceError(fail.code)),
    e('button', { type: 'button', onClick: () => load() }, 'Read the news again'), newsCode(fail.code)) : null
  const clock = startComputerZone()
  const here = clock.zone || (clock.raw && formats(clock.raw) ? clock.raw : feed ? feed.zone : 'UTC')   // for reading; the schedule has its own
  const top = (date, meta, tools) => e('div', { key: 'top', className: 'rc-news-top' }, e('div', null, e('div', { className: 'rc-news-name' }, title, date), meta), tools)
  if (!feed) return e('section', { className: 'rc-news', 'data-rc': 'news', 'aria-label': 'Tech News' }, top(null, null, null), failed || e('p', { role: 'status' }, 'Opening the news\u2026'))

  const off = held || !!fail
  const kinds = Object.keys(NEWS_KIND).filter((k) => feed.stories.some((s) => s.category === k))
  const shown = only === 'saved' || kinds.includes(only) ? only : 'all'
  const words = newsFold(find).split(/\s+/).filter(Boolean)
  const list = (shown === 'saved' ? feed.saved : feed.stories).filter((s) => (shown === 'all' || shown === 'saved' || s.category === shown) && words.every((w) => newsFold(`${s.title} ${s.summary} ${s.source}`).includes(w)))
  const kept = new Set(feed.saved.map((s) => s.id))
  const front = shown === 'all' && !words.length
  const lead = shown !== 'saved' && !words.length ? list[0] : null
  const why = front && lead ? feed.highlights.find((h) => h.id === lead.id) : null
  const link = (s) => e('button', { type: 'button', role: 'link', className: 'rc-news-open', title: s.url, onClick: () => open(s) }, s.title)
  const byline = (s) => [s.source, newsWhen(s.published, here)].filter(Boolean).join(' \u00b7 ')
  const story = (s) => {
    const on = kept.has(s.id)
    return e('article', { key: s.id, className: s === lead ? 'rc-news-lead' : 'rc-news-item', 'data-story': s.id, 'data-topic': s.category },
      e(NewsArt, { story: s, pic: feed.thumbnails.get(s.id) }),
      e('div', null, e('p', { className: 'rc-news-kicker' }, s === lead ? `Top story \u00b7 ${NEWS_KIND[s.category]}` : NEWS_KIND[s.category]),
        e(s === lead ? 'h2' : 'h3', { dir: 'auto' }, link(s)),
        s.summary ? e('p', { className: 'rc-news-sum', dir: 'auto' }, s.summary) : null,
        s === lead && why ? e('p', { className: 'rc-news-why', 'data-rc': 'news-why', dir: 'auto' }, e('strong', null, 'Why it matters to you: '), why.reason) : null,
        e('div', { className: 'rc-news-foot' }, e('span', { dir: 'auto' }, byline(s)),
          e('button', { type: 'button', 'aria-pressed': String(on), 'aria-label': `Save ${s.title}`, disabled: off,
            onClick: () => press(on ? 'unsave' : 'save', { story: s.id }, (f) => f.saved.some((x) => x.id === s.id) !== on, on ? 'Removed from Saved.' : 'Saved.') }, on ? 'Saved' : 'Save'))))
  }

  const at = feed.updated
  const now = newsSettings(feed)
  const want = { ...now, zone: now.zone || clock.zone || 'UTC', ...edit }
  const still = off || !!review || checking
  const touch = (x) => { if (still) return; setMsg(null); setEdit((o) => ({ ...o, ...x })) }
  const openSettings = () => { if (still) return; setMsg(null); setEdit((o) => o || {}); toTopic.current = true }
  const closeSettings = () => { forget(); setEdit(null); setMsg(null); setTopic(''); setTopicBad(null) }
  const refresh = () => { if (!feed.pending) press('refresh', {}, (f) => f.pending || f.updated > at, 'Refresh asked for.') }
  const addTopic = () => {
    if (still) return null
    const got = newsTopicsWith(want.interests, topic)
    setTopicBad(got.bad || null)
    if (got.bad) return null
    setTopic('')
    if (got.list.length !== want.interests.length) touch({ interests: got.list })
    return got.list
  }
  const propose = (ev) => {
    ev.preventDefault()
    if (still || ticket.current || live.current !== feed) return
    const interests = addTopic()   // what is still in the field counts too
    if (!interests) { if (topicBox.current) topicBox.current.focus(); return }
    const to = { ...want, interests }
    if (!newsSettingLines(now, to).length) { setMsg({ tone: 'bad', text: 'Nothing is different yet.' }); return }
    if (!formats(to.zone)) { setMsg({ tone: 'bad', text: 'Choose a time zone from the list first.' }); return }
    run(async () => {
      const active = { version: feed.version, from: now }
      ticket.current = active
      const until = Date.now() + 120000
      seq.current += 1
      setMsg(null); setChecking(true)
      const r = await ask(spaceNews(id, 'settings_preview', { ...to, version: feed.version }))
      if (!alive.current || ticket.current !== active) return
      setChecking(false)
      const result = r.ok === true && r.result
      const proposed = spObj(result) && result.settings
      if (r.gone || !spObj(proposed) || Object.keys(result).length !== 3 || Object.keys(proposed).length !== 5 ||
        !isStr(result.token) || !result.token.trim() || result.version !== feed.version || Date.now() >= until ||
        !isStr(proposed.focus) || !Object.hasOwn(NEWS_FOCUS_NAME, proposed.focus) || proposed.daily !== to.daily || proposed.brief !== to.brief ||
        !isStr(proposed.zone) || !formats(proposed.zone) || !newsTopicsOk(proposed.interests)) {
        forget()
        if (!r.gone) setMsg({ tone: 'bad', text: r.ok === false ? spaceError(r.code) : 'Ruby could not review these settings. Nothing was saved.' })
        if (r.code === 'stale') await load()
        return
      }
      active.review = { from: now, to: proposed, until }
      active.token = result.token
      active.cancel = ctx.setTimeout(() => {
        if (ticket.current !== active) return
        forget(); setMsg({ tone: 'warn', text: 'This review expired. Review your settings again.' })
      }, until - Date.now())
      setReview(active.review)
    })
  }
  const save = () => {
    if (!review || ticket.current?.review !== review || off || !alive.current) return
    const { from, to, until } = review
    if (Date.now() >= until || ticket.current.version !== live.current.version || newsSettingLines(from, newsSettings(live.current)).length) {
      forget(); setMsg({ tone: 'warn', text: 'This review is out of date. Check your settings and review again.' }); return
    }
    press('settings_confirm', { token: ticket.current.token }, (f) => !newsSettingLines(to, { ...newsSettings(f), zone: f.zone }).length, 'Settings saved.', from.focus !== to.focus)
  }
  const local = newsDate(Date.now() / 1000, here, { timeZoneName: 'short' }).split(' ').pop()
  const settings = () => e('form', { className: 'rc-card rc-news-settings', 'data-rc': 'news-settings', 'aria-label': 'News settings', noValidate: true, onSubmit: propose },
    e('h2', null, 'News settings'),
    uiOptionCards({ label: 'Coverage', value: want.focus, name: 'news-focus', columns: 2, disabled: still, options: NEWS_FOCUS.map(([value, name, hint]) => ({ value, title: name, hint })), onChange: (focus) => touch({ focus }) }),
    e('div', { className: 'rc-news-topics', 'data-rc': 'news-interests' }, e('label', { htmlFor: `${uid}-i` }, `Your interests (${want.interests.length} of ${NEWS_TOPICS.most})`),
      e('div', null, e('input', { id: `${uid}-i`, ref: topicBox, type: 'text', autoComplete: 'off', placeholder: 'Add a topic, for example robotics', value: topic, disabled: still, 'aria-describedby': `${uid}-ih`, 'aria-invalid': topicBad ? 'true' : undefined,
        onChange: (ev) => { if (still) return; setTopicBad(null); setTopic(ev.target.value) }, onKeyDown: (ev) => { if (ev.key === 'Enter' && topic.trim() && !ev.nativeEvent.isComposing) { ev.preventDefault(); addTopic() } } }),
      e('button', { type: 'button', disabled: still || !topic.trim(), onClick: addTopic }, 'Add')),
      topicBad ? e('p', { role: 'alert', className: 'rc-sp-bad' }, topicBad) : null,
      want.interests.length ? e('div', { className: 'rc-pills' }, ...want.interests.map((t) => uiPill(t, { key: t, disabled: still, onRemove: () => { touch({ interests: want.interests.filter((x) => x !== t) }); toTopic.current = true } }))) : null,
      e('p', { id: `${uid}-ih`, className: 'rc-muted' }, 'Plain project or topic names. Ruby keeps them with this Space and uses them only to point out headlines; they are not sent to news sites or chat.')),
    uiSwitchRow({ label: 'Daily update at 7:00 am', name: 'news-daily', checked: want.daily, disabled: still, onChange: (daily) => touch({ daily }), hint: 'New headlines every morning at about 7:00 am in the schedule time zone.' }),
    uiSwitchRow({ label: 'Short morning brief', name: 'news-brief', checked: want.brief, disabled: still, onChange: (brief) => touch({ brief }), hint: 'Refreshes at about 7:00 am even with daily updates off. The brief is kept in this Space, not sent in chat.' }),
    e('div', { className: 'rc-sp-field' }, e('label', { htmlFor: `${uid}-z` }, 'Schedule time zone'),
      e('select', { id: `${uid}-z`, value: want.zone, disabled: still, 'aria-describedby': `${uid}-zh`, onChange: (ev) => touch({ zone: ev.target.value }) }, ...hoursZones(want.zone).map((z) => e('option', { key: z, value: z }, z))),
      e('p', { id: `${uid}-zh`, className: 'rc-muted', 'data-rc': 'news-zone-about' }, `Only for the 7:00 am update and brief. Headlines always show this computer\u2019s local time (${local}).`,
        now.zone ? null : clock.zone ? ' No schedule time zone was chosen yet, so this computer\u2019s is filled in; it counts once you save.' : ' This computer\u2019s time zone could not be used, so choose yours from the list.',
        now.zone === 'UTC' && feed.zone_set === false ? ' Ruby uses UTC because none was chosen.' : null)),
    formats(want.zone) ? null : e('p', { role: 'alert', className: 'rc-sp-bad' }, `This computer does not know the time zone ${want.zone}, so the 7:00 am schedule cannot be shown. Choose one from the list.`),
    clock.zone && clock.zone !== want.zone ? e('button', { type: 'button', className: 'rc-link', disabled: still, onClick: () => touch({ zone: clock.zone }) }, `Use this computer\u2019s time zone (${clock.zone})`) : null,
    review ? uiConfirm({ label: 'Save these news settings?', title: 'Save these news settings?', name: 'news', tone: 'info', lines: newsSettingLines(review.from, review.to), confirmLabel: 'Save settings', blocked: off, boxRef: box, onConfirm: save, onCancel: () => { if (ticket.current?.review === review) forget() } },
      e('p', null, `Coverage: ${NEWS_FOCUS_NAME[review.to.focus]}. Daily update: ${newsOnOff(review.to.daily)}. Short morning brief: ${newsOnOff(review.to.brief)}. Schedule time zone: ${review.to.zone}. Your interests: ${review.to.interests.join(', ') || 'none'}.`),
      review.from.focus === review.to.focus ? null : e('p', { 'data-rc': 'news-focus-about' }, 'The headlines from the old coverage go; saved ones stay.'),
      e('p', { className: 'rc-muted' }, 'Nothing is saved until you confirm.'))
      : e('div', { className: 'rc-row' }, e('button', { type: 'submit', 'data-kind': 'primary', disabled: still }, checking ? 'Checking settings…' : 'Review settings'), e('button', { type: 'button', onClick: closeSettings }, 'Close')))

  // The reader's own matches. The lead is already at the top of the page, so its reason stands there instead.
  const basis = [now.interests.length ? 'the interests you listed' : null, feed.saved.length ? 'the headlines you saved' : null].filter(Boolean).join(' and ')
  const personalize = e('button', { type: 'button', className: 'rc-link', disabled: still, onClick: openSettings }, 'Personalize')
  const matches = () => {
    const rest = feed.highlights.filter((h) => h !== why)
    const see = allFor ? rest : rest.slice(0, 1)
    return e('section', { key: 'match', className: 'rc-news-match', 'data-rc': 'news-match', 'aria-labelledby': `${uid}-m` }, e('h2', { id: `${uid}-m` }, 'What matters to you today'),
      see.length ? e('ul', { id: `${uid}-ml` }, ...see.map((h) => { const s = feed.stories.find((x) => x.id === h.id); return e('li', { key: h.id, 'data-match': h.id }, e('strong', { dir: 'auto' }, link(s)), e('p', { dir: 'auto' }, h.reason), e('p', { className: 'rc-news-meta', dir: 'auto' }, byline(s))) })) : null,
      rest.length > 1 ? e('button', { type: 'button', className: 'rc-link', 'aria-expanded': String(allFor), 'aria-controls': `${uid}-ml`, onClick: () => setAllFor(!allFor) }, allFor ? 'Show fewer' : `Show ${rest.length - 1} more`) : null,
      why && !rest.length ? e('p', null, 'Your match today is the top story.') : null,
      feed.highlights.length ? basis ? e('p', { className: 'rc-news-meta', 'data-rc': 'news-basis' }, `Based only on ${basis}.`) : null
        : e(React.Fragment, null, e('p', null, basis ? `No headline today matches ${basis}.` : 'Name the projects and topics you follow, and Ruby points out the headlines that touch them.'), personalize))
  }
  const forYou = front && lead && (feed.interests !== undefined || feed.highlights.length > 0)
  const toFront = () => {
    setOnly('all'); setFind('')
    const b = page.current && page.current.querySelector('[data-rc=seg-news] [data-value=all]')
    if (b) b.focus()
  }

  const seven = feed.daily || feed.brief ? newsSeven(feed.zone, here) : null
  const old = at > 0 && Date.now() / 1000 - at > NEWS_OLD_S
  const line = (rc, ...kids) => e('p', { className: 'rc-muted', 'data-rc': rc, role: rc === 'news-off' ? undefined : 'status' }, ...kids)
  return e('section', { className: 'rc-news', 'data-rc': 'news', 'aria-label': 'Tech News', ref: page },
    top(e('p', { className: 'rc-news-date' }, at ? newsDate(at, here, { weekday: 'long', month: 'long', day: 'numeric', year: 'numeric' }) : 'No headlines yet'),
      e('p', { className: 'rc-news-meta', 'data-rc': 'news-meta' }, [NEWS_FOCUS_NAME[feed.focus], at ? `updated ${newsDate(at, here, NEWS_AT)}, ${clock.raw ? 'your local time' : 'not your local time'}` : null,
        feed.daily ? `daily at 7:00 am, ${feed.zone}` : null, feed.brief ? `morning brief on${feed.daily ? '' : `, 7:00 am ${feed.zone}`}` : null, seven ? `${seven} here` : null].filter(Boolean).join(' \u00b7 ')),
      e('div', { className: 'rc-sp-tools' }, e('button', { type: 'button', 'data-kind': 'primary', disabled: off, 'aria-disabled': feed.pending ? 'true' : undefined, onClick: refresh }, 'Refresh'),
        e('button', { type: 'button', disabled: off, 'aria-expanded': String(!!edit), onClick: () => { if (review) return; if (edit) closeSettings(); else { setEdit({}); setMsg(null) } } }, 'News settings'))),
    !feed.pending ? line('news-queue-info', 'Refresh queues a request for up to an hour. A separate worker can fetch headlines and publisher images.') : null,
    failed,
    msg ? e('div', { className: 'rc-msg rc-b-msg', 'data-rc': 'news-msg', 'data-tone': msg.tone, ref: told, tabIndex: -1, role: msg.tone === 'bad' ? 'alert' : 'status' }, e('span', null, msg.text),
      msg.next && !feed.pending ? e('p', { 'data-rc': 'news-next' }, `Nothing was fetched yet for ${NEWS_FOCUS_NAME[feed.focus]}. `, e('button', { type: 'button', className: 'rc-link', disabled: off, onClick: refresh }, 'Refresh now')) : null, newsCode(msg.code)) : null,
    feed.pending ? line('news-pending', 'A refresh is waiting for up to an hour. A separate worker fetches headlines and optional publisher images.') : null,
    feed.error ? e('div', { className: 'rc-msg rc-b-msg', 'data-tone': 'warn', 'data-rc': 'news-error', role: 'status' }, e('span', null, feed.stories.length ? 'The last update did not work. These are the headlines from before it.' : 'Ruby could not get the news. Try Refresh again later.'), newsCode(feed.error)) : null,
    old && !feed.error ? line('news-old', 'These headlines are more than a day old.') : null,
    edit ? settings() : null,
    feed.brief && typeof feed.inbox?.text === 'string' ? e('details', null, e('summary', null, 'Latest morning brief'), ...feed.inbox.text.split('\n').map((t, i) => e('p', { key: i }, t))) : null,
    feed.stories.length || feed.saved.length ? e('div', { className: 'rc-news-find' },
      uiSegmented({ label: 'Show', name: 'news', value: shown, options: [['all', 'All'], ...kinds.map((k) => [k, NEWS_KIND[k]]), ['saved', `Saved (${feed.saved.length})`]], onChange: setOnly }),
      e('label', { className: 'rc-sp-sr', htmlFor: `${uid}-q` }, 'Search headlines'), e('input', { id: `${uid}-q`, type: 'search', autoComplete: 'off', placeholder: 'Search headlines', value: find, onChange: (ev) => setFind(ev.target.value) })) : null,
    front ? null : e('div', { className: 'rc-news-where' }, words.length ? line('news-count', `${list.length} ${list.length === 1 ? 'headline' : 'headlines'} found.`) : e('p', { className: 'rc-muted' }, shown === 'saved' ? 'Kept until you remove them.' : `${NEWS_KIND[shown]} headlines`),
      e('button', { type: 'button', className: 'rc-link', onClick: toFront }, '\u2190 Front page')),
    lead ? e('div', { className: 'rc-news-front', 'data-two': String(!!forYou) }, story(lead), forYou ? matches() : null) : null,
    list.length > (lead ? 1 : 0) ? e('div', { className: 'rc-news-grid' }, ...list.filter((s) => s !== lead).map(story)) : null,
    list.length || words.length ? null : shown === 'saved' ? spEmpty('Nothing saved yet. Press Save on a headline to keep it here.')
      : e('section', { className: 'rc-news-start', 'data-rc': 'news-start', 'aria-labelledby': `${uid}-s` }, e('h2', { id: `${uid}-s` }, feed.pending ? 'Refresh queued' : 'Fill your front page'),
        e('p', null, `${feed.pending ? '' : 'Press Refresh above for today\u2019s headlines. '}${now.interests.length ? 'Ruby will point out the ones that touch your interests.' : 'You can also name the projects and topics you follow, so Ruby can point out what matters to you.'}`),
        now.interests.length || feed.interests === undefined ? null : personalize),
    feed.daily || feed.brief || edit ? null : line('news-off', 'Daily updates are off. Press Refresh to queue an update. News settings has the 7:00 am update and the short morning brief.'))
}

// The one line for plain words, above the list and above every Space. The words live in the panel, so they survive
// moving between the two and go when access does.
function SpaceAskBar({ words, setWords, pick, onPick, onClose, locked, onSubmit, examples, children }) {
  const uid = React.useId()
  const [say, setSay] = useState(null)
  const box = useFocusOnOpen(pick ? pick.n : null)
  const send = (ev) => {
    ev.preventDefault()
    const text = words.trim()
    if (locked || !text) return
    const bad = spFits(text, SPACE_MAX.describe) ? null : spLong(SPACE_MAX.describe)
    setSay(bad)
    if (!bad) onSubmit({ action: 'ask', text })
  }
  return e('section', { className: 'rc-card rc-ask', 'data-rc': 'spaces-ask', 'aria-label': 'Ask Ruby about Spaces' },
    e('form', { onSubmit: send }, e('label', { htmlFor: uid }, 'Tell Ruby what you want'),
      e('p', { id: `${uid}-h`, className: 'rc-muted' }, 'For example: add Netflix at $24.99 a month to Subscriptions. You review every change before it is saved.'),
      e('div', { className: 'rc-ask-line' }, e('input', { id: uid, type: 'text', autoComplete: 'off', value: words, disabled: locked, 'aria-describedby': `${uid}-h`, onChange: (ev) => { setSay(null); setWords(ev.target.value) } }),
        e('button', { type: 'submit', 'data-kind': 'primary', disabled: locked || !words.trim() }, 'Ask Ruby')),
      examples ? e('div', { className: 'rc-pills' }, ...ASK_EXAMPLES.map((x) => e('button', { key: x, type: 'button', className: 'rc-sp-eg', disabled: locked, onClick: () => setWords(x) }, x))) : null,
      say ? e('p', { role: 'alert', className: 'rc-sp-bad' }, say) : null),
    pick ? e('div', { className: 'rc-ask-pick', role: 'group', 'aria-label': pick.question, 'data-rc': 'spaces-choose', tabIndex: -1, ref: box }, e('strong', { dir: 'auto' }, pick.question),
      e('ul', null, ...pick.choices.map((c, i) => e('li', { key: String(i) }, e('button', { type: 'button', dir: 'auto', disabled: locked, onClick: () => onPick(c.intent) }, c.label)))),
      e('button', { type: 'button', className: 'rc-link', disabled: locked, onClick: onClose }, 'Never mind')) : null,
    children)
}

// ---------------------------------------------------------------- Spaces (ruby-spaces/v1)
// Small tools the user describes once: named fields plus a fixed list of parts (table, board, chart, ...). Ruby owns
// the records; this page keeps none. Two routes: GET /spaces/status, and POST /spaces/request whose body is exactly
// one contract request. Every change is preview -> the user reads the exact change -> confirm with Ruby's one-use
// token. Titles, labels and values are only ever drawn as text. Off is hidden unless Ruby explicitly offers first use.
const SPACES_CONTRACT = 'ruby-spaces/v1'
const SPACE_PAGE = 50
const SPACE_REVIEW_MS = 120000
const SPACE_MAX = { fields: 24, widgets: 12, name: 100, text: 2000, note: 8000, template: 32768, describe: 2000 }
const SPACE_KEY_RE = /^[a-z][a-z0-9_]{0,31}$/
const SPACE_ID_RE = /^[A-Za-z0-9_-]{1,64}$/
const SPACE_DATE_RE = /^(\d{4})-(\d{2})-(\d{2})$/
const SPACE_KEY_AVOID = /^(constructor|prototype|valueof|tostring|class|function|import|eval|exec|script|return|id|row|rev)$/
const SPACE_TYPES = [['text', 'Short text'], ['note', 'Long note'], ['number', 'Number'], ['money', 'Money'], ['date', 'Date'], ['bool', 'Yes or no'], ['enum', 'Choice']]
const SPACE_TYPE_NAME = Object.fromEntries(SPACE_TYPES)
// Each part: its name, what it is for, which field types it reads, and whether that field is required.
export const SPACE_PARTS = {
  table: { name: 'Table', hint: 'Every entry, in rows' },
  form: { name: 'Form', hint: 'Add a new entry' },
  checklist: { name: 'Checklist', hint: 'Tick entries off', field: ['bool'], need: true },
  note: { name: 'Notes', hint: 'Read and write longer text', field: ['note'], need: true },
  board: { name: 'Board', hint: 'A column for each choice', field: ['enum'], need: true },
  chart: { name: 'Chart', hint: 'Compare amounts', field: ['number', 'money'], need: true, group: ['text', 'enum', 'date'] },
  summary: { name: 'Summary', hint: 'A total, or a count', field: ['number', 'money'] },
  counter: { name: 'Counter', hint: 'Count up and down', field: ['number'], need: true },
  progress: { name: 'Progress', hint: 'How much is done', field: ['bool'], need: true },
  quiz: { name: 'Quiz', hint: 'Practise questions and answers', field: ['text'], need: true, group: ['text'], needGroup: true }
}
const SPACE_VIS = [['always', 'Every day'], ['weekdays', 'Weekdays'], ['weekends', 'Weekends'], ['hidden', 'Hidden']]
const SPACE_VIS_NAME = Object.fromEntries(SPACE_VIS)
const SPACE_SOURCE = { goals: 'your goals', research: 'your research' }

const spObj = (v) => !!v && typeof v === 'object' && !Array.isArray(v)
const spOnly = (o, keys) => Object.keys(o).every((k) => keys.includes(k))
// Lengths are counted in characters (code points), as Ruby counts them: never in UTF-16 units, so never by maxlength.
const spFits = (t, max) => t.length <= max || (t.length <= max * 2 && [...t].length <= max)
const spLong = (max) => `Keep this under ${max.toLocaleString('en-US')} characters.`
const spWords = (v) => isStr(v) && v.trim() !== ''
const spShort = (v) => spFits(v.trim(), SPACE_MAX.name)
const spName = (v) => spWords(v) && spShort(v)
const spInt = (v, min = 0) => Number.isSafeInteger(v) && v >= min
const spGet = (values, key) => (Object.hasOwn(values, key) && values[key] !== null ? values[key] : undefined)
const spTypes = (types) => types.map((t) => SPACE_TYPE_NAME[t].toLowerCase()).join(' or ')

export const spacesOn = (r) => spObj(r) && r.ok === true && r.enabled === true && r.contract === SPACES_CONTRACT && (r.first_use === undefined || r.first_use === false)
const spacesFirst = (r) => spObj(r) && r.ok === true && r.enabled === false && r.contract === SPACES_CONTRACT && r.first_use === true &&
  spOnly(r, ['ok', 'contract', 'enabled', 'first_use'])
// What is wrong with a definition, as one sentence for the person editing it, or null. Ruby checks it again.
export function spaceProblem(doc) {
  if (!spObj(doc) || doc.schema !== SPACES_CONTRACT || !Array.isArray(doc.fields) || !Array.isArray(doc.widgets)) return 'This is not a Space template.'
  if (!spOnly(doc, ['schema', 'title', 'fields', 'widgets'])) return 'This has something a Space template cannot contain.'
  if (!spName(doc.title)) return `Give the Space a name of up to ${SPACE_MAX.name} characters.`
  if (!doc.fields.length || doc.fields.length > SPACE_MAX.fields) return `A Space needs 1 to ${SPACE_MAX.fields} fields.`
  if (!doc.widgets.length || doc.widgets.length > SPACE_MAX.widgets) return `A Space needs 1 to ${SPACE_MAX.widgets} parts.`
  const types = new Map()
  for (const f of doc.fields) {
    if (!spObj(f) || !spOnly(f, ['key', 'label', 'type', 'options']) || !isStr(f.key) || !SPACE_KEY_RE.test(f.key)) return 'One of the fields is not valid.'
    if (!spWords(f.label)) return 'Give every field a name.'
    if (!spShort(f.label)) return `Keep every field name within ${SPACE_MAX.name} characters.`
    if (types.has(f.key)) return 'Two fields are the same.'
    if (!isStr(f.type) || !Object.hasOwn(SPACE_TYPE_NAME, f.type)) return `\u201c${f.label}\u201d has a type this page does not know.`
    if (f.type === 'enum') {
      if (!Array.isArray(f.options) || !f.options.length || !f.options.every(spWords)) return `\u201c${f.label}\u201d needs at least one choice, one on each line.`
      if (!f.options.every(spShort)) return `Keep every choice of \u201c${f.label}\u201d within ${SPACE_MAX.name} characters.`
      if (new Set(f.options).size !== f.options.length) return `\u201c${f.label}\u201d lists the same choice twice.`
    } else if (f.options !== undefined) return `\u201c${f.label}\u201d cannot have choices.`
    types.set(f.key, f.type)
  }
  for (const w of doc.widgets) {
    if (!spObj(w) || !spOnly(w, ['type', 'title', 'field', 'group']) || !isStr(w.type) || !Object.hasOwn(SPACE_PARTS, w.type)) return 'One of the parts is not one this page knows.'
    const p = SPACE_PARTS[w.type]
    if (!spWords(w.title)) return `Give the ${p.name.toLowerCase()} part a title.`
    if (!spShort(w.title)) return `Keep the title of the ${p.name.toLowerCase()} part within ${SPACE_MAX.name} characters.`
    if (w.field === undefined ? p.need : !(p.field || []).includes(types.get(w.field))) return p.field ? `\u201c${w.title}\u201d needs a field of type ${spTypes(p.field)}.` : `\u201c${w.title}\u201d cannot use a field.`
    if (w.group === undefined ? p.needGroup : !(p.group || []).includes(types.get(w.group))) return p.group ? `\u201c${w.title}\u201d needs a ${w.type === 'quiz' ? 'second' : 'grouping'} field of type ${spTypes(p.group)}.` : `\u201c${w.title}\u201d cannot be grouped.`
    if (w.type === 'quiz' && w.field === w.group) return `\u201c${w.title}\u201d needs two different fields: the question and the answer.`
  }
  return null
}
function spaceValueOk(f, v) {
  if (v === null || v === undefined) return true
  if (f.type === 'bool') return typeof v === 'boolean'
  if (f.type === 'number') return typeof v === 'number' && Number.isFinite(v)
  if (f.type === 'money') return Number.isSafeInteger(v)
  return isStr(v)
}
const spaceSummaryOk = (s) => spObj(s) && isStr(s.id) && SPACE_ID_RE.test(s.id) && spName(s.title) && spInt(s.rev, 1) &&
  typeof s.archived === 'boolean' && typeof s.pinned === 'boolean' && Object.hasOwn(SPACE_VIS_NAME, s.visibility)
const spaceRowIdOk = (id) => (isStr(id) && id.length > 0 && id.length <= 128) || spInt(id)
// One page of a Space exactly as the contract describes it, or null. A half-understood answer is never drawn.
export function spaceDetail(s, id, offset = 0) {
  if (!spaceSummaryOk(s) || s.id !== id || spaceProblem(s.definition) || !Array.isArray(s.rows) || s.rows.length > SPACE_PAGE ||
      !spInt(s.total) || !spInt(s.updated) || s.offset !== offset) return null
  const fields = s.definition.fields
  const seen = new Set()
  for (const r of s.rows) {
    if (!spObj(r) || !spaceRowIdOk(r.id) || seen.has(r.id) || !spObj(r.values) || !fields.every((f) => spaceValueOk(f, spGet(r.values, f.key)))) return null
    seen.add(r.id)
  }
  const p = s.projection
  if (p !== null && !(spObj(p) && isStr(p.source) && spInt(p.as_of) && Array.isArray(p.items) && p.items.every((x) => spObj(x) && isStr(x.title) && isStr(x.status)))) return null
  return s
}

// Money is whole cents end to end: typed text becomes cents without passing through a fraction.
export const spaceMoney = (c) => (Number.isSafeInteger(c) ? `${c < 0 ? '\u2212' : ''}${Math.floor(Math.abs(c) / 100).toLocaleString('en-US')}.${String(Math.abs(c) % 100).padStart(2, '0')}` : 'Too large to show')
const spaceNumber = (n) => n.toLocaleString('en-US', { maximumFractionDigits: 10 }).replace('-', '\u2212')
const spaceDay = (iso) => { const m = SPACE_DATE_RE.exec(iso); return m ? new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3])).toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric' }) : iso }
export function spaceText(f, v) {
  if (v === undefined || v === null || v === '') return ''
  if (f.type === 'bool') return v ? 'Yes' : 'No'
  if (f.type === 'money') return spaceMoney(v)
  if (f.type === 'number') return spaceNumber(v)
  return f.type === 'date' ? spaceDay(v) : v
}
const spaceWhen = (s) => new Date(s * 1000).toLocaleString('en-US', { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' })
const spaceRaw = (f, v) => {
  if (f.type === 'bool') return v === true
  if (v === undefined || v === null) return ''
  if (f.type === 'money') return `${v < 0 ? '-' : ''}${Math.floor(Math.abs(v) / 100)}.${String(Math.abs(v) % 100).padStart(2, '0')}`
  return String(v)
}
// Typed text -> { v } (null: left empty) or { error }.
export function spaceParse(f, raw) {
  if (f.type === 'bool') return { v: raw === true }
  const t = f.type === 'note' ? raw : raw.trim()
  if (t.trim() === '') return { v: null }
  if (f.type === 'number' || f.type === 'money') {
    const n = /^[+-]?\d{1,3}(,\d{3})+(\.\d*)?$/.test(t) ? t.replaceAll(',', '') : t
    if (f.type === 'number') {
      if (!/^[+-]?(\d+\.?\d*|\.\d+)(e[+-]?\d{1,3})?$/i.test(n)) return { error: 'Enter a number, like 12 or 3.5.' }
      const v = Number(n)
      return Number.isFinite(v) && (!Number.isInteger(v) || Number.isSafeInteger(v)) ? { v } : { error: 'This number is too large.' }
    }
    const m = /^([+-]?)(\d+)(?:\.(\d{1,2}))?$/.exec(n)
    if (!m) return { error: 'Enter an amount, like 12 or 12.50.' }
    const v = Number(m[2]) * 100 + Number((m[3] || '').padEnd(2, '0'))
    return Number.isSafeInteger(v) ? { v: m[1] === '-' && v ? -v : v } : { error: 'This amount is too large.' }
  }
  if (f.type === 'date') {
    const m = SPACE_DATE_RE.exec(t)
    const d = m && new Date(Date.UTC(Number(m[1]), Number(m[2]) - 1, Number(m[3])))
    return d && d.toISOString().slice(0, 10) === t ? { v: t } : { error: 'Enter a date.' }
  }
  if (f.type === 'enum') return f.options.includes(t) ? { v: t } : { error: 'Pick one of the choices.' }
  const max = f.type === 'note' ? SPACE_MAX.note : SPACE_MAX.text
  return spFits(t, max) ? { v: t } : { error: spLong(max) }
}
export function spaceKey(label, taken) {
  let base = label.normalize('NFKD').toLowerCase().replace(/[^a-z0-9]+/g, '_').replace(/^[^a-z]+|_+$/g, '').slice(0, 28).replace(/_+$/, '') || 'field'
  if (SPACE_KEY_AVOID.test(base)) base = `${base}_field`
  let key = base
  for (let n = 2; taken.has(key); n++) key = `${base}_${n}`
  return key
}
export const spaceToday = (s, day = new Date().getDay()) => s.visibility === 'always' || (s.visibility === 'weekdays' && day > 0 && day < 6) || (s.visibility === 'weekends' && (day === 0 || day === 6))
function spaceRowName(d, row) {
  const f = d.definition.fields.find((x) => x.type === 'text' && spGet(row.values, x.key)) || d.definition.fields.find((x) => x.type !== 'bool' && spaceText(x, spGet(row.values, x.key)))
  const t = f ? spaceText(f, spGet(row.values, f.key)) : ''
  return t ? (spFits(t, 80) ? t : `${[...t].slice(0, 79).join('')}\u2026`) : 'Unnamed entry'
}

// The bars of a chart: one per entry, or the total of each group. At most 12: many dates are added up by month and the
// latest kept; otherwise the largest are shown and the rest added up in one bar, so nothing is dropped silently.
export function spaceChart(d, w) {
  const field = d.definition.fields.find((f) => f.key === w.field)
  const group = w.group ? d.definition.fields.find((f) => f.key === w.group) : null
  const rows = d.rows.filter((r) => spGet(r.values, w.field) !== undefined)
  let bars = rows.map((r) => ({ label: spaceRowName(d, r), value: spGet(r.values, w.field) }))
  let note = null
  if (group) {
    const add = (keyOf) => { const m = new Map(); for (const r of rows) { const k = keyOf(spGet(r.values, group.key)); m.set(k, (m.get(k) || 0) + spGet(r.values, w.field)) } return m }
    let sums = add((v) => (v === undefined ? '' : v))
    if (group.type === 'date') {
      const monthly = sums.size > 12
      if (monthly) sums = add((v) => (v === undefined ? '' : v.slice(0, 7)))
      const keys = [...sums.keys()].sort()
      if (monthly) note = keys.length > 12 ? 'Added up by month; the latest 12 are shown.' : 'Added up by month.'
      const name = (k) => (!k ? 'No date' : monthly ? new Date(Number(k.slice(0, 4)), Number(k.slice(5, 7)) - 1, 1).toLocaleDateString('en-US', { month: 'short', year: 'numeric' }) : spaceDay(k))
      return { field, bars: keys.slice(-12).map((k) => ({ label: name(k), value: sums.get(k) })), note }
    }
    const order = group.type === 'enum' ? [...group.options, ...[...sums.keys()].filter((k) => !group.options.includes(k))].filter((k) => sums.has(k)) : [...sums.keys()]
    bars = order.map((k) => ({ label: k || 'Not set', value: sums.get(k) }))
  }
  if (bars.length > 12) {
    const top = [...bars].sort((a, b) => Math.abs(b.value) - Math.abs(a.value))
    note = `The 11 largest are shown; the other ${top.length - 11} are added together.`
    bars = [...top.slice(0, 11), { label: `${top.length - 11} others`, value: top.slice(11).reduce((a, b) => a + b.value, 0) }]
  }
  return { field, bars, note }
}
export function spaceStats(d, key) {
  const v = d.rows.map((r) => spGet(r.values, key)).filter((x) => x !== undefined)
  return v.length ? { n: v.length, total: v.reduce((a, b) => a + b, 0), min: v.reduce((a, b) => Math.min(a, b)), max: v.reduce((a, b) => Math.max(a, b)) } : { n: 0 }
}

const spPartLine = (w, name) => `${SPACE_PARTS[w.type].name} \u201c${w.title}\u201d${w.field ? `, using ${name(w.field)}` : ''}${w.group ? (w.type === 'quiz' ? ` and ${name(w.group)}` : `, by ${name(w.group)}`) : ''}`
const spFieldLine = (f) => `${f.label} (${SPACE_TYPE_NAME[f.type].toLowerCase()}${f.type === 'enum' ? `: ${f.options.join(', ')}` : ''})`
const spNamer = (def) => (key) => { const f = def.fields.find((x) => x.key === key); return f ? f.label : key }
// The exact change Ruby will make, in words. Built from Ruby's normalized change, never from what was typed.
export function spaceChangeLines(c, d) {
  if (c.kind === 'create' || c.kind === 'revise') {
    const to = c.definition
    const was = c.kind === 'revise' ? d.definition : null
    const parts = (def) => def.widgets.map((w) => spPartLine(w, spNamer(def)))
    if (!was) return [`Name: ${to.title}`, ...to.fields.map((f) => `Field: ${spFieldLine(f)}`), ...parts(to).map((x) => `Part: ${x}`)]
    const out = was.title === to.title ? [] : [`Name: ${was.title} \u2192 ${to.title}`]
    for (const f of to.fields) {
      const o = was.fields.find((x) => x.key === f.key)
      if (!o) out.push(`New field: ${spFieldLine(f)}`)
      else if (spFieldLine(o) !== spFieldLine(f)) out.push(`Field: ${spFieldLine(o)} \u2192 ${spFieldLine(f)}`)
    }
    for (const o of was.fields) if (!to.fields.some((f) => f.key === o.key)) out.push(`Removed field: ${spFieldLine(o)}`)
    const [a, b] = [parts(was), parts(to)]
    const left = [...a]
    for (const x of b) { const at = left.indexOf(x); if (at < 0) out.push(`New part: ${x}`); else left.splice(at, 1) }
    for (const x of left) out.push(`Removed part: ${x}`)
    const order = (x, y) => JSON.stringify(x) !== JSON.stringify(y)
    if (!out.length && order(was, to)) out.push('The order of the fields or parts changes.')
    return out.length ? out : ['Nothing would look different.']
  }
  if (c.kind === 'preferences') return [`Pinned: ${c.pinned ? 'Yes' : 'No'}`, `Shown: ${SPACE_VIS_NAME[c.visibility]}`]
  if (c.kind === 'archive') return ['It moves to Archived and stops updating. Its entries are kept.']
  if (c.kind === 'restore') return ['It comes back to your list with its entries.']
  if (c.kind === 'duplicate') return ['The copy gets your own entries. Anything Ruby is allowed to add here is not carried over.']
  if (c.kind === 'undo') return []
  const row = c.row === undefined ? null : d.rows.find((r) => r.id === c.row)
  const { fields } = d.definition
  if (c.kind === 'remove') return row ? fields.filter((f) => spaceText(f, spGet(row.values, f.key))).map((f) => `${f.label}: ${spaceText(f, spGet(row.values, f.key))}`) : []
  const shown = (f, v) => spaceText(f, v) || 'empty'
  const lines = fields.filter((f) => Object.hasOwn(c.values, f.key)).map((f) => (c.kind === 'add' ? `${f.label}: ${shown(f, c.values[f.key])}`
    : `${f.label}: ${row ? shown(f, spGet(row.values, f.key)) : 'not known'} \u2192 ${shown(f, c.values[f.key])}`))
  return row ? [`Entry: ${spaceRowName(d, row)}`, ...lines] : lines
}
// Ruby's answer to a preview, or null when it is not a review of exactly what was asked (then nothing can be confirmed).
export function spaceReview(r, asked, d, askedAt) {
  const c = r && r.change
  const kind = { describe: 'create', redesign: 'revise' }[asked.kind] || asked.kind
  if (!spObj(c) || !isStr(r.token) || r.token.length < 16 || r.token.length > 512 || !isStr(r.summary) || !spInt(r.expires, 1) || c.kind !== kind) return null
  if (kind === 'undo' && !r.summary.trim()) return null   // only Ruby can say what an undo puts back
  if (kind !== 'create' && (!d || c.id !== asked.id || c.id !== d.id || c.rev !== asked.rev)) return null
  if ((kind === 'create' || kind === 'revise') && spaceProblem(c.definition)) return null
  if ((kind === 'update' || kind === 'remove') && c.row !== asked.row) return null
  if (kind === 'preferences' && (c.pinned !== asked.pinned || c.visibility !== asked.visibility)) return null
  if (kind === 'add' || kind === 'update') {
    const { fields } = d.definition
    if (!spObj(c.values) || !Object.keys(c.values).every((k) => { const f = fields.find((x) => x.key === k); return f && spaceValueOk(f, c.values[k]) })) return null
  }
  return { token: r.token, summary: r.summary, change: c, until: Math.min(r.expires * 1000, askedAt + SPACE_REVIEW_MS) }
}

// Ruby's fixed refusal codes (service, builder, schema and the Controls route), each with what to do about it. Whole
// codes only: a code not listed gets the general sentence, and the code itself is always offered.
const SPACE_ERRORS = [
  ['stale', 'This Space changed somewhere else since you opened it. Nothing was changed; check it and try again.'],
  ['expired unknown_token new_event_required cancelled', 'That review is no longer valid. Nothing was changed; review it again.'],
  ['already_applied', 'This was already saved, so it was not done a second time.'],
  ['held', 'Ruby is paused or stopped, so Spaces is closed for now. Resume Ruby, then try again.'],
  ['disabled', 'Spaces is switched off in Ruby.'],
  ['secret', 'This looks like it contains a password, key or token. Take it out and try again.'],
  ['private_content', 'A name in this Space holds an email address, or a phone or account number, so it cannot become a template. Rename that first.'],
  ['data_loss would_lose_data', 'That would lose something your entries already hold, so Ruby refused it. Nothing was changed. Keep those fields and choices, or empty them first.'],
  ['limit', 'Something here is too long, or there are too many fields, parts or choices. Nothing was changed; shorten it and try again.'],
  ['too_large', 'This is too large to send in one go. Nothing was changed; make it shorter and try again.'],
  ['space_limit', 'Ruby keeps up to 50 Spaces, archived ones included, and you have reached that. Nothing was changed.'],
  ['row_limit', 'This Space is full: it holds up to 2,000 entries. Remove some, or start another Space.'],
  ['storage_full', 'The disk Ruby uses is full. Free some space on it, then try again.'],
  ['response_too_large', 'Ruby\u2019s answer was too large to show here.'],
  ['ambiguous', 'Ruby could not tell what to build from that. Say it more simply, or set up the fields and parts by hand.'],
  ['unsupported', 'A Space only records and shows things, so Ruby cannot build part of that. Leave that part out, or set up the fields and parts by hand.'],
  ['needs_fields', 'Ruby needs to know what each entry should remember. Name a few things, such as a name, a cost and a date.'],
  ['needs_options', 'A board needs a field with choices. Say what the choices are, or set up the fields and parts by hand.'],
  ['no_change', 'This Space is already like that. Nothing was changed.'],
  ['not_found', 'Ruby no longer has this. Nothing was changed.'],
  ['row_not_found', 'That entry is no longer there. Nothing was changed.'],
  ['archived', 'This Space is archived. Restore it first, then change it.'],
  ['not_archived', 'This Space is not archived, so there is nothing to restore.'],
  ['nothing_to_undo', 'There is nothing to undo.'],
  ['source_unavailable', 'Ruby cannot add anything from there right now. Nothing was changed.'],
  ['forbidden not_enrolled caller_unknown session_unverified wrong_profile not_ruby_profile wrong_origin actor_not_allowed op_not_allowed invalid_identity invalid_context bad_context',
    'Ruby did not accept this connection for Spaces. Nothing was changed. Connect to Ruby\u2019s own profile again, then try again.'],
  ['needs_spaces spaces_unpinned contract_mismatch ruby_not_installed', 'The Ruby on this computer does not match these controls, so Spaces is closed. Update Ruby, then try again.'],
  ['invalid_definition', 'Ruby cannot keep this layout. Give every field and choice a different name, in plain words without links or code.'],
  ['invalid_interests', 'Use up to 8 short topic names, 2–48 characters each, without links, commands or private keys.'],
  ['invalid_values', 'Ruby cannot keep one of these values. Use plain text, and numbers and dates that fit their field.'],
  ['invalid_change invalid_request invalid:payload invalid:op bad_request bad_json wrong_type unknown_op', 'Ruby did not understand this page. Nothing was changed. Update Ruby and Ruby Controls to the same version.'],
  ['store_corrupt unsupported_store unsafe_storage unsafe_path no_workspace', 'Ruby cannot safely open where she keeps Spaces. Check Ruby\u2019s setup on this computer.'],
  ['storage_error internal unavailable', 'Ruby ran into a problem of her own. Try again in a moment.'],
  ['unreachable spaces_unavailable ruby_unavailable busy', 'Ruby did not answer. Try again in a moment.'],
  ['unreadable_answer', 'Ruby\u2019s answer could not be read.']
]
const SPACE_SAYS = new Map(SPACE_ERRORS.flatMap(([codes, text]) => codes.split(' ').map((c) => [c, text])))
export const spaceError = (code, unsure = false) => SPACE_SAYS.get(code) || (unsure ? SPACE_SAYS.get('unreachable') : 'Ruby did not accept this. Nothing was changed.')
// HOLD, Spaces off, or no right to it: nothing private may stay on the page, whichever request found out.
const SPACE_SHUT = new Set(SPACE_ERRORS.filter(([c]) => /^(held|disabled|forbidden|needs_spaces)\b/.test(c)).flatMap(([c]) => c.split(' ')))
const SPACE_UNSAFE = new Set(['store_corrupt', 'unsupported_store', 'unsafe_storage', 'unsafe_path', 'no_workspace'])
// Trouble on Ruby's side rather than a refusal: a confirm that ends like this may still have been saved.
const SPACE_UNSURE = new Set(['busy', 'internal', 'storage_error', 'storage_full', 'unavailable'])
const SPACE_ASK = {
  create: ['Create this Space?', 'Create Space', 'Created.'], revise: ['Change this Space?', 'Save changes', 'Saved.'],
  add: ['Add this entry?', 'Add entry', 'Added.'], update: ['Change this entry?', 'Save change', 'Saved.'],
  remove: ['Remove this entry?', 'Remove entry', 'Removed.'], archive: ['Archive this Space?', 'Archive', 'Archived.'],
  restore: ['Bring this Space back?', 'Restore', 'Restored.'], duplicate: ['Make a copy of this Space?', 'Make a copy', 'This is the copy.'],
  undo: ['Undo the last change?', 'Undo it', 'Undone.'], preferences: ['Change how this Space is listed?', 'Save', 'Saved.']
}

const spDef = (title, fields, widgets) => ({ schema: SPACES_CONTRACT, title,
  fields: fields.map(([key, label, type, options]) => ({ key, label, type, ...(options ? { options } : {}) })),
  widgets: widgets.map(([type, t, field, group]) => ({ type, title: t, ...(field ? { field } : {}), ...(group ? { group } : {}) })) })
export const SPACE_TEMPLATES = [
  ['Leads and clients, stage by stage', spDef('Client pipeline', [['name', 'Name', 'text'], ['stage', 'Stage', 'enum', ['New', 'Talking', 'Proposal', 'Won', 'Lost']], ['worth', 'Worth', 'money'], ['next_step', 'Next step', 'text'], ['due', 'Due', 'date']],
    [['board', 'Pipeline', 'stage'], ['summary', 'Total worth', 'worth'], ['chart', 'Worth by stage', 'worth', 'stage'], ['form', 'Add a client'], ['table', 'All clients']])],
  ['What you pay for, and when it renews', spDef('Subscriptions', [['name', 'Name', 'text'], ['cost', 'Monthly cost', 'money'], ['category', 'Category', 'enum', ['Home', 'Work', 'Fun', 'Health', 'Other']], ['renews', 'Renews on', 'date']],
    [['summary', 'Each month', 'cost'], ['chart', 'Cost by category', 'cost', 'category'], ['form', 'Add a subscription'], ['table', 'All subscriptions']])],
  ['Findings and open questions on a topic', spDef('Research watch', [['name', 'Finding', 'text'], ['insight', 'Insight', 'note'], ['status', 'Status', 'enum', ['Open', 'Reading', 'Settled']], ['seen', 'Seen on', 'date']],
    [['board', 'Where things stand', 'status'], ['note', 'Insights', 'insight'], ['form', 'Add a finding']])],
  ['Tick things off before you go', spDef('Packing list', [['name', 'Item', 'text'], ['packed', 'Packed', 'bool']],
    [['progress', 'Packed so far', 'packed'], ['checklist', 'To pack', 'packed'], ['form', 'Add an item']])],
  ['Keep score for a game night', spDef('Scorekeeper', [['name', 'Player', 'text'], ['points', 'Points', 'number']],
    [['counter', 'Scores', 'points'], ['chart', 'Standings', 'points'], ['form', 'Add a player']])],
  ['Questions and answers to practise', spDef('Quiz cards', [['question', 'Question', 'text'], ['answer', 'Answer', 'text']],
    [['quiz', 'Practise', 'question', 'answer'], ['form', 'Add a card'], ['table', 'All cards']])]
]
const SPACE_EXAMPLES = ['A client pipeline', 'Track my subscriptions with cost and renewal date', 'A packing checklist for my trip']

function spaceInput(f, id, value, onChange, disabled, bad) {
  const p = { id, name: `space_${f.key}`, disabled, 'aria-invalid': bad ? 'true' : undefined, 'aria-describedby': bad ? `${id}-bad` : undefined }
  const typed = { ...p, value, onChange: (ev) => onChange(ev.target.value) }
  if (f.type === 'bool') return e('input', { ...p, type: 'checkbox', checked: value === true, onChange: (ev) => onChange(ev.target.checked) })
  if (f.type === 'note') return e('textarea', { ...typed, className: 'rc-short' })
  if (f.type === 'enum') return e('select', typed, e('option', { value: '' }, 'Not set'), ...[...new Set([...f.options, ...(value ? [value] : [])])].map((o) => e('option', { key: o, value: o }, o)))
  if (f.type === 'date') return e('input', { ...typed, type: 'date' })
  return e('input', { ...typed, type: 'text', autoComplete: 'off', inputMode: f.type === 'text' ? undefined : 'decimal', placeholder: f.type === 'money' ? '0.00' : undefined })
}
// One entry: a new one (row null) or an edit, which sends only what was changed. If the entry changed elsewhere while
// this form was open, the first press says so instead of writing over it.
function SpaceEntry({ sp, fields, row = null, slot, submit, onCancel = null }) {
  const uid = React.useId()
  const [typed, setTyped] = useState({})   // { key: { raw, was } }: touched fields only, so the others follow the entry
  const now = (f) => (row ? spGet(row.values, f.key) : undefined)
  const rawOf = (f) => (typed[f.key] ? typed[f.key].raw : spaceRaw(f, now(f)))
  const [bad, setBad] = useState({})
  const [say, setSay] = useState(null)
  const send = (ev) => {
    ev.preventDefault()
    if (sp.locked) return
    const errors = {}
    const values = {}
    const clash = []
    let some = false
    for (const f of fields) {
      if (row && rawOf(f) === spaceRaw(f, now(f))) continue
      const p = spaceParse(f, rawOf(f))
      if (p.error) { errors[f.key] = p.error; continue }
      if (!row && p.v === null) continue
      if (row && now(f) !== typed[f.key].was) clash.push(f)
      values[f.key] = p.v
      if (row || f.type !== 'bool' || p.v) some = true
    }
    setBad(errors)
    if (Object.keys(errors).length) { setSay('Check the marked fields.'); return }
    if (!some) { setSay(row ? 'Nothing is different yet.' : 'Fill in at least one field.'); return }
    if (clash.length) {
      setTyped((m) => ({ ...m, ...Object.fromEntries(clash.map((f) => [f.key, { raw: m[f.key].raw, was: now(f) }])) }))
      setSay(`Changed somewhere else in the meantime: ${clash.map((f) => `${f.label} is now ${spaceText(f, now(f)) || 'empty'}`).join('; ')}. Press again to use what you typed.`)
      return
    }
    setSay(null)
    sp.change(slot, row ? { kind: 'update', row: row.id, values } : { kind: 'add', values })
  }
  return e('form', { className: 'rc-sp-form', onSubmit: send, noValidate: true, 'aria-label': row ? `Edit ${spaceRowName(sp.d, row)}` : 'New entry' },
    e('div', { className: 'rc-sp-fields' }, ...fields.map((f) => {
      const id = `${uid}-${f.key}`
      return e('div', { key: f.key, className: 'rc-sp-field', 'data-type': f.type }, e('label', { htmlFor: id }, f.label),
        spaceInput(f, id, rawOf(f), (v) => setTyped((m) => ({ ...m, [f.key]: { raw: v, was: m[f.key] ? m[f.key].was : now(f) } })), sp.locked, bad[f.key]),
        bad[f.key] ? e('p', { id: `${id}-bad`, className: 'rc-sp-bad' }, bad[f.key]) : null)
    })),
    say ? e('p', { role: 'alert', className: 'rc-sp-bad' }, say) : null,
    e('div', { className: 'rc-row' }, e('button', { type: 'submit', 'data-kind': 'primary', disabled: sp.locked }, submit),
      onCancel ? e('button', { type: 'button', disabled: sp.locked, onClick: onCancel }, 'Close') : null))
}
const spEmpty = (text) => e('p', { className: 'rc-muted rc-sp-empty' }, text)
const spPartial = (sp) => (sp.d.rows.length < sp.d.total ? e('p', { className: 'rc-muted' }, `Only the first ${sp.d.rows.length} of ${sp.d.total} entries are counted here.`) : null)
// A row editor closes itself once Ruby has saved the change it asked for.
function useSpaceEdit(sp, slot) {
  const [edit, setEdit] = useState(null)
  useEffect(() => { if (sp.done.slot && sp.done.slot.startsWith(`${slot}:`)) setEdit(null) }, [sp.done, slot])
  return [edit, setEdit]
}

function SpaceTable({ sp, w, slot }) {
  const [edit, setEdit] = useSpaceEdit(sp, slot)
  const [sort, setSort] = useState(null)   // { key, down }: how this page lists the rows; nothing is saved
  const { fields } = sp.d.definition
  const by = sort && fields.find((f) => f.key === sort.key)
  const rows = [...sp.d.rows]
  if (by) {
    rows.sort((a, b) => {
      const [x, y] = [spGet(a.values, by.key), spGet(b.values, by.key)]
      if (x === undefined || y === undefined) return (x === undefined) - (y === undefined)   // empty last, either way
      const n = by.type === 'enum' ? by.options.indexOf(x) - by.options.indexOf(y) : isStr(x) ? x.localeCompare(y, undefined, { numeric: true }) : x - y
      return sort.down ? -n : n
    })
  }
  if (!rows.length) return spEmpty('No entries yet.')
  return e('div', { className: 'rc-scroll rc-sp-scroll', tabIndex: 0, role: 'group', 'aria-label': `${w.title}, scrolls sideways` },
    e('table', { className: 'rc-table rc-sp-table', 'aria-label': w.title },
      e('thead', null, e('tr', null, ...fields.map((f) => e('th', { key: f.key, scope: 'col', 'data-type': f.type, 'aria-sort': by === f ? (sort.down ? 'descending' : 'ascending') : undefined },
        e('button', { type: 'button', className: 'rc-sp-sort', onClick: () => setSort(by === f ? (sort.down ? null : { key: f.key, down: true }) : { key: f.key, down: false }) }, f.label,
          e('span', { 'aria-hidden': true }, by === f ? (sort.down ? ' \u2193' : ' \u2191') : '')))),
        sp.fixed ? null : e('th', { scope: 'col' }, e('span', { className: 'rc-sp-sr' }, 'Actions')))),
      e('tbody', null, ...rows.flatMap((r) => {
        const at = `${slot}:${r.id}`
        const name = spaceRowName(sp.d, r)
        return [e('tr', { key: `r${r.id}`, 'data-row': r.id }, ...fields.map((f) => e('td', { key: f.key, 'data-type': f.type }, e('span', { dir: 'auto' }, spaceText(f, spGet(r.values, f.key)) || '\u2014'))),
          sp.fixed ? null : e('td', { className: 'rc-sp-acts' }, e('button', { type: 'button', 'aria-label': `Edit ${name}`, 'aria-expanded': String(edit === r.id), disabled: sp.locked, onClick: () => setEdit(edit === r.id ? null : r.id) }, 'Edit'),
            e('button', { type: 'button', 'data-kind': 'danger', 'aria-label': `Remove ${name}`, disabled: sp.locked, onClick: () => sp.change(at, { kind: 'remove', row: r.id }) }, 'Remove'))),
        edit === r.id || sp.at(at) ? e('tr', { key: `e${r.id}` }, e('td', { colSpan: fields.length + 1, className: 'rc-sp-under' }, e('div', null,
          edit === r.id ? e(SpaceEntry, { sp, fields, row: r, slot: at, submit: 'Review change', onCancel: () => setEdit(null) }) : null, sp.box(at)))) : null]
      }))))
}
function SpaceChecklist({ sp, w, slot }) {
  if (!sp.d.rows.length) return spEmpty('Nothing to tick off yet.')
  return e('ul', { className: 'rc-sp-list' }, ...sp.d.rows.map((r) => {
    const on = spGet(r.values, w.field) === true
    const at = `${slot}:${r.id}`
    return e('li', { key: r.id, 'data-done': String(on) },
      e('label', { className: 'rc-sp-tick' }, e('input', { type: 'checkbox', checked: on, disabled: sp.locked || sp.fixed, onChange: () => sp.change(at, { kind: 'update', row: r.id, values: { [w.field]: !on } }) }),
        e('span', { dir: 'auto' }, spaceRowName(sp.d, r))), sp.box(at))
  }))
}
function SpaceNotes({ sp, w, slot }) {
  const [edit, setEdit] = useSpaceEdit(sp, slot)
  const field = sp.d.definition.fields.find((f) => f.key === w.field)
  const rows = sp.d.rows.filter((r) => spGet(r.values, w.field))
  return e('div', null, rows.length ? null : spEmpty('No notes yet.'),
    ...rows.map((r) => {
      const at = `${slot}:${r.id}`
      const name = spaceRowName(sp.d, r)
      return e('article', { key: r.id, className: 'rc-sp-note', 'aria-label': name },
        sp.d.definition.fields.some((f) => f.type === 'text') ? e('h3', { dir: 'auto' }, name) : null,
        edit === r.id ? e(SpaceEntry, { sp, fields: [field], row: r, slot: at, submit: 'Review change', onCancel: () => setEdit(null) })
          : e('p', { dir: 'auto', className: 'rc-sp-pre' }, spGet(r.values, w.field)),
        edit === r.id || sp.fixed ? null : e('button', { type: 'button', className: 'rc-link', 'aria-label': `Edit note: ${name}`, disabled: sp.locked, onClick: () => setEdit(r.id) }, 'Edit'), sp.box(at))
    }),
    sp.fixed ? null : edit === 'new' ? e('div', null, e(SpaceEntry, { sp, fields: [...sp.d.definition.fields.filter((f) => f.type === 'text').slice(0, 1), field], slot: `${slot}:new`, submit: 'Review note', onCancel: () => setEdit(null) }), sp.box(`${slot}:new`))
      : e('button', { type: 'button', disabled: sp.locked, onClick: () => setEdit('new') }, 'Write a note'))
}
function SpaceBoard({ sp, w, slot }) {
  const drag = useRef(null)
  const [over, setOver] = useState(null)
  const field = sp.d.definition.fields.find((f) => f.key === w.field)
  const rest = sp.d.definition.fields.filter((f) => f.key !== w.field && f.type !== 'note')
  const of = (r) => { const v = spGet(r.values, w.field); return v === undefined ? '' : v }
  const extra = [...new Set(sp.d.rows.map(of))].filter((v) => !field.options.includes(v))
  const free = !sp.locked && !sp.fixed
  const move = (r, to) => { if (free && r && of(r) !== to) sp.change(`${slot}:${r.id}`, { kind: 'update', row: r.id, values: { [w.field]: to || null } }) }
  return e('div', { className: 'rc-sp-board', tabIndex: 0, role: 'group', 'aria-label': `${w.title}, scrolls sideways` }, ...[...field.options, ...extra].map((col) => {
    const rows = sp.d.rows.filter((r) => of(r) === col)
    const drop = field.options.includes(col)
    return e('section', { key: col, className: 'rc-sp-col', 'aria-label': `${col || 'Not set'}, ${rows.length}`, 'data-over': over === col ? 'true' : undefined,
      onDragOver: (ev) => { if (drop && free && drag.current !== null) { ev.preventDefault(); if (over !== col) setOver(col) } },
      onDragLeave: (ev) => { if (!ev.currentTarget.contains(ev.relatedTarget)) setOver(null) },
      onDrop: (ev) => { ev.preventDefault(); const r = sp.d.rows.find((x) => x.id === drag.current); drag.current = null; setOver(null); if (drop) move(r, col) } },
    e('h3', null, col || 'Not set', ' ', e('span', { className: 'rc-muted' }, String(rows.length))),
    ...rows.map((r) => {
      const name = spaceRowName(sp.d, r)
      const facts = rest.map((f) => [f, spaceText(f, spGet(r.values, f.key))]).filter(([, t]) => t && t !== name).slice(0, 3)
      return e('div', { key: r.id, className: 'rc-sp-cardlet', 'data-row': r.id, draggable: free,
        onDragStart: (ev) => { drag.current = r.id; if (ev.dataTransfer) { ev.dataTransfer.effectAllowed = 'move'; ev.dataTransfer.setData('text/plain', '') } }, onDragEnd: () => { drag.current = null; setOver(null) } },
      e('strong', { dir: 'auto' }, name), ...facts.map(([f, t]) => e('span', { key: f.key, className: 'rc-muted', dir: 'auto' }, `${f.label}: ${t}`)),
      sp.fixed ? null : e('select', { 'aria-label': `Move ${name} to`, value: col, disabled: sp.locked, onChange: (ev) => move(r, ev.target.value) },
        ...[...field.options, ...(drop ? [] : [col])].map((o) => e('option', { key: o, value: o }, o || 'Not set'))), sp.box(`${slot}:${r.id}`))
    }))
  }))
}
function SpaceBars({ sp, w }) {
  const { field, bars, note } = spaceChart(sp.d, w)
  if (!bars.length) return spEmpty('Nothing to chart yet.')
  const top = Math.max(...bars.map((b) => Math.abs(b.value))) || 1
  return e('div', null, e('ul', { className: 'rc-sp-bars' }, ...bars.map((b, i) => e('li', { key: String(i) },
    e('span', { className: 'rc-sp-bar-name', dir: 'auto' }, b.label), e('span', { className: 'rc-sp-bar', 'aria-hidden': true },
      e('i', { 'data-neg': b.value < 0 ? 'true' : undefined, style: { width: `${Math.round(Math.abs(b.value) / top * 1000) / 10}%` } })), e('strong', null, spaceText(field, b.value))))),
  note ? e('p', { className: 'rc-muted' }, note) : null, spPartial(sp))
}
function SpaceTotals({ sp, w }) {
  if (!w.field) return e('p', { className: 'rc-sp-big' }, e('strong', null, String(sp.d.total)), ' ', sp.d.total === 1 ? 'entry' : 'entries')
  const field = sp.d.definition.fields.find((f) => f.key === w.field)
  const s = spaceStats(sp.d, w.field)
  if (!s.n) return spEmpty(`No ${field.label.toLowerCase()} yet.`)
  const avg = field.type === 'money' ? Math.round(s.total / s.n) : s.total / s.n
  return e('div', null, e('p', { className: 'rc-sp-big' }, e('strong', null, spaceText(field, s.total)), ' total'),
    e('p', { className: 'rc-muted' }, `Average ${spaceText(field, avg)} \u00b7 lowest ${spaceText(field, s.min)} \u00b7 highest ${spaceText(field, s.max)} \u00b7 ${s.n} ${s.n === 1 ? 'entry' : 'entries'}`), spPartial(sp))
}
// Presses add up on the page; one review saves the result. Presses that may already be saved are dropped: Ruby's number
// is read again and may include them.
function SpaceCounter({ sp, w, slot }) {
  const [steps, setSteps] = useState({})
  useEffect(() => { const s = sp.done.slot || sp.done.unsure; if (s && s.startsWith(`${slot}:`)) setSteps((m) => ({ ...m, [s.slice(slot.length + 1)]: 0 })) }, [sp.done, slot])
  if (!sp.d.rows.length) return spEmpty('Nothing to count yet.')
  return e('ul', { className: 'rc-sp-list' }, ...sp.d.rows.map((r) => {
    const name = spaceRowName(sp.d, r)
    const by = steps[r.id] || 0
    const now = Number(((spGet(r.values, w.field) || 0) + by).toPrecision(15))
    const step = (n) => setSteps((m) => ({ ...m, [r.id]: (m[r.id] || 0) + n }))
    return e('li', { key: r.id }, e('div', { className: 'rc-sp-count', role: 'group', 'aria-label': name }, e('span', { dir: 'auto' }, name),
      sp.fixed ? null : e('button', { type: 'button', 'aria-label': `One less for ${name}`, disabled: sp.locked, onClick: () => step(-1) }, '\u2212'),
      e('output', { 'data-changed': String(by !== 0) }, spaceNumber(now)),
      sp.fixed ? null : e('button', { type: 'button', 'aria-label': `One more for ${name}`, disabled: sp.locked, onClick: () => step(1) }, '+')),
    by && !sp.at(`${slot}:${r.id}`) ? e('div', { className: 'rc-row' }, e('button', { type: 'button', 'data-kind': 'primary', disabled: sp.locked, onClick: () => sp.change(`${slot}:${r.id}`, { kind: 'update', row: r.id, values: { [w.field]: now } }) }, 'Review change'),
      e('button', { type: 'button', disabled: sp.locked, onClick: () => step(-by) }, 'Reset')) : null, sp.box(`${slot}:${r.id}`))
  }))
}
function SpaceProgress({ sp, w }) {
  const all = sp.d.rows.length
  if (!all) return spEmpty('Nothing to measure yet.')
  const done = sp.d.rows.filter((r) => spGet(r.values, w.field) === true).length
  return e('div', null, e('p', { className: 'rc-sp-big' }, e('strong', null, `${Math.floor(done / all * 100)}%`), ` ${done} of ${all} done`),
    e('div', { className: 'rc-sp-bar', role: 'progressbar', 'aria-label': w.title, 'aria-valuemin': 0, 'aria-valuemax': all, 'aria-valuenow': done, 'aria-valuetext': `${done} of ${all} done` }, e('i', { style: { width: `${done / all * 100}%` } })), spPartial(sp))
}
const spAnswer = (t) => t.normalize('NFKC').toLowerCase().replace(/\s+/g, ' ').replace(/[.!?]+\s*$/, '').trim()
// Practice only: answers are checked here and nothing about them is saved.
function SpaceQuiz({ sp, w }) {
  const cards = sp.d.rows.filter((r) => spGet(r.values, w.field) && spGet(r.values, w.group))
  const [at, setAt] = useState(0)
  const [typed, setTyped] = useState('')
  const [told, setTold] = useState(null)   // null | 'right' | 'wrong' | 'shown'
  const [score, setScore] = useState(0)
  const uid = React.useId()
  if (!cards.length) return spEmpty('Add a question and its answer to start.')
  if (at >= cards.length) return e('div', { role: 'status' }, e('p', { className: 'rc-sp-big' }, e('strong', null, `${Math.min(score, cards.length)} of ${cards.length}`), ' right'),
    e('button', { type: 'button', onClick: () => { setAt(0); setScore(0); setTyped(''); setTold(null) } }, 'Start again'))
  const c = cards[at]
  const answer = spGet(c.values, w.group)
  const check = (ev) => { ev.preventDefault(); if (told || !typed.trim()) return; const ok = spAnswer(typed) === spAnswer(answer); setTold(ok ? 'right' : 'wrong'); if (ok) setScore((n) => n + 1) }
  return e('form', { onSubmit: check, className: 'rc-sp-quiz' }, e('p', { className: 'rc-muted' }, `Question ${at + 1} of ${cards.length} \u00b7 nothing here is saved`),
    e('label', { htmlFor: uid, dir: 'auto', className: 'rc-sp-question' }, spGet(c.values, w.field)),
    e('input', { id: uid, type: 'text', autoComplete: 'off', value: typed, readOnly: !!told, onChange: (ev) => setTyped(ev.target.value) }),
    e('p', { role: 'status' }, told ? e('strong', null, told === 'right' ? 'Right. ' : told === 'wrong' ? 'Not quite. ' : '') : null, told ? `The answer is ${answer}` : null),
    e('div', { className: 'rc-row' }, told ? e('button', { key: 'n', type: 'button', 'data-kind': 'primary', onClick: () => { setAt(at + 1); setTyped(''); setTold(null) } }, at + 1 < cards.length ? 'Next question' : 'See the result')
      : e('button', { key: 'c', type: 'submit', 'data-kind': 'primary', disabled: !typed.trim() }, 'Check'), told ? null : e('button', { type: 'button', onClick: () => setTold('shown') }, 'Show the answer')))
}
const SPACE_VIEWS = { table: SpaceTable, checklist: SpaceChecklist, note: SpaceNotes, board: SpaceBoard, chart: SpaceBars, summary: SpaceTotals, counter: SpaceCounter, progress: SpaceProgress, quiz: SpaceQuiz,
  form: ({ sp, slot }) => (sp.fixed ? spEmpty('Restore this Space to add entries.') : e('div', null, e(SpaceEntry, { key: sp.done.by[slot] || 0, sp, fields: sp.d.definition.fields, slot, submit: 'Review entry' }), sp.box(slot))) }

// Fields and parts, edited by hand. Parts point at fields by this form's own ids, so renaming a field keeps them; a
// field Ruby already has keeps its key whatever it is called.
let spUid = 0
const spNew = (x) => ({ uid: ++spUid, ...x })
function spEditorState(def) {
  const fields = def.fields.map((f) => spNew({ key: f.key, label: f.label, type: f.type, options: (f.options || []).join('\n') }))
  const ref = (key) => { const f = fields.find((x) => x.key === key); return f ? String(f.uid) : '' }
  return { title: def.title, fields, widgets: def.widgets.map((w) => spNew({ type: w.type, title: w.title, field: ref(w.field), group: ref(w.group) })) }
}
function spEditorDoc(s) {
  const taken = new Set(s.fields.map((f) => f.key).filter(Boolean))
  const keys = new Map(s.fields.map((f) => { const key = f.key || spaceKey(f.label, taken); taken.add(key); return [String(f.uid), { key, type: f.type }] }))
  const ref = (uid, types) => { const k = types && keys.get(uid); return k && types.includes(k.type) ? k.key : undefined }
  return { schema: SPACES_CONTRACT, title: s.title.trim(),
    fields: s.fields.map((f) => ({ key: keys.get(String(f.uid)).key, label: f.label.trim(), type: f.type, ...(f.type === 'enum' ? { options: f.options.split('\n').map((x) => x.trim()).filter(Boolean) } : {}) })),
    widgets: s.widgets.map((w) => { const p = SPACE_PARTS[w.type]; const [a, b] = [ref(w.field, p.field), ref(w.group, p.group)]; return { type: w.type, title: w.title.trim(), ...(a ? { field: a } : {}), ...(b ? { group: b } : {}) } }) }
}
const SPACE_BLANK = spDef('', [['name', 'Name', 'text']], [['table', 'All entries'], ['form', 'Add an entry']])
function SpaceEditor({ start = null, locked, onSubmit, submit, onCancel = null }) {
  const uid = React.useId()
  const first = useRef(start)
  const [s, setS] = useState(() => spEditorState(start || SPACE_BLANK))
  const [say, setSay] = useState(null)
  const moved = !!start && JSON.stringify(start) !== JSON.stringify(first.current)
  const put = (list, i, x) => setS((o) => ({ ...o, [list]: o[list].map((y, n) => (n === i ? { ...y, ...x } : y)) }))
  const swap = (list, i, by) => setS((o) => { const a = [...o[list]]; [a[i], a[i + by]] = [a[i + by], a[i]]; return { ...o, [list]: a } })
  const cut = (list, i) => setS((o) => ({ ...o, [list]: o[list].filter((_, n) => n !== i) }))
  const send = (ev) => {
    ev.preventDefault()
    if (locked || moved) return
    const doc = spEditorDoc(s)
    const bad = spaceProblem(doc) || (start && JSON.stringify(doc) === JSON.stringify(start) ? 'Nothing is different yet.' : null)
    setSay(bad)
    if (!bad) onSubmit(doc)
  }
  const tools = (list, i, name) => e('div', { className: 'rc-sp-acts' },
    e('button', { type: 'button', 'aria-label': `Move ${name} up`, disabled: locked || i === 0, onClick: () => swap(list, i, -1) }, '\u2191'),
    e('button', { type: 'button', 'aria-label': `Move ${name} down`, disabled: locked || i === s[list].length - 1, onClick: () => swap(list, i, 1) }, '\u2193'),
    e('button', { type: 'button', 'aria-label': `Remove ${name}`, disabled: locked || s[list].length === 1, onClick: () => cut(list, i) }, '\u00d7'))
  const pick = (id, label, value, options, onChange) => e('div', { className: 'rc-sp-field' }, e('label', { htmlFor: id }, label), e('select', { id, value, disabled: locked, onChange: (ev) => onChange(ev.target.value) }, ...options.map(([v, t]) => e('option', { key: v, value: v }, t))))
  const text = (id, label, value, onChange, props = {}) => e('div', { className: 'rc-sp-field' }, e('label', { htmlFor: id }, label), e(props.rows ? 'textarea' : 'input', { id, value, disabled: locked, autoComplete: 'off', onChange: (ev) => onChange(ev.target.value), ...props }))
  const refs = (types, blank) => [['', blank], ...s.fields.filter((f) => types.includes(f.type)).map((f) => [String(f.uid), f.label || 'Unnamed field'])]
  const held = (ref, types) => (s.fields.some((f) => String(f.uid) === ref && types.includes(f.type)) ? ref : '')
  return e('form', { className: 'rc-sp-editor', onSubmit: send, noValidate: true, 'data-rc': 'space-editor' },
    text(`${uid}-t`, 'Name of the Space', s.title, (title) => setS((o) => ({ ...o, title }))),
    e('fieldset', null, e('legend', null, 'Fields'), e('p', { className: 'rc-muted' }, 'What each entry remembers.'),
      ...s.fields.map((f, i) => e('div', { key: f.uid, className: 'rc-sp-line', 'data-rc': 'space-field' },
        text(`${uid}-f${f.uid}`, 'Field name', f.label, (label) => put('fields', i, { label })),
        pick(`${uid}-y${f.uid}`, 'Kind', f.type, SPACE_TYPES, (type) => put('fields', i, { type })), tools('fields', i, f.label || 'this field'),
        f.type === 'enum' ? text(`${uid}-o${f.uid}`, 'Choices, one on each line', f.options, (options) => put('fields', i, { options }), { rows: 4, className: 'rc-short' }) : null)),
      e('button', { type: 'button', disabled: locked || s.fields.length >= SPACE_MAX.fields, onClick: () => setS((o) => ({ ...o, fields: [...o.fields, spNew({ label: '', type: 'text', options: '' })] })) }, 'Add a field')),
    e('fieldset', null, e('legend', null, 'Parts'), e('p', { className: 'rc-muted' }, 'What you see on the page, from top to bottom. All parts share the same entries.'),
      ...s.widgets.map((w, i) => {
        const p = SPACE_PARTS[w.type]
        return e('div', { key: w.uid, className: 'rc-sp-line', 'data-rc': 'space-part' },
          pick(`${uid}-w${w.uid}`, 'Part', w.type, Object.entries(SPACE_PARTS).map(([v, x]) => [v, `${x.name}: ${x.hint.toLowerCase()}`]), (type) => put('widgets', i, { type })),
          text(`${uid}-n${w.uid}`, 'Title', w.title, (title) => put('widgets', i, { title })), tools('widgets', i, w.title || 'this part'),
          p.field ? pick(`${uid}-a${w.uid}`, w.type === 'quiz' ? 'Question' : 'Uses the field', held(w.field, p.field), refs(p.field, p.need ? `Pick a field (${spTypes(p.field)})` : 'None: count entries'), (field) => put('widgets', i, { field })) : null,
          p.group ? pick(`${uid}-g${w.uid}`, w.type === 'quiz' ? 'Answer' : 'Grouped by', held(w.group, p.group), refs(p.group, p.needGroup ? 'Pick a field' : 'Not grouped'), (group) => put('widgets', i, { group })) : null)
      }),
      e('button', { type: 'button', disabled: locked || s.widgets.length >= SPACE_MAX.widgets, onClick: () => setS((o) => ({ ...o, widgets: [...o.widgets, spNew({ type: 'summary', title: '', field: '', group: '' })] })) }, 'Add a part')),
    moved ? e('div', { className: 'rc-msg', 'data-tone': 'warn', role: 'alert' }, 'This layout was changed somewhere else while you were editing. ',
      e('button', { type: 'button', onClick: () => { first.current = start; setS(spEditorState(start)); setSay(null) } }, 'Start from the current layout')) : null,
    say ? e('p', { role: 'alert', className: 'rc-sp-bad' }, say) : null,
    e('div', { className: 'rc-row' }, e('button', { type: 'submit', 'data-kind': 'primary', disabled: locked || moved }, submit), onCancel ? e('button', { type: 'button', disabled: locked, onClick: onCancel }, 'Close') : null))
}
function SpaceWords({ label, hint, examples = [], submit, locked, onSubmit }) {
  const uid = React.useId()
  const [text, setText] = useState('')
  const [say, setSay] = useState(null)
  const send = (ev) => {
    ev.preventDefault()
    const t = text.trim()
    if (locked || !t) return
    const bad = spFits(t, SPACE_MAX.describe) ? null : spLong(SPACE_MAX.describe)
    setSay(bad)
    if (!bad) onSubmit(t)
  }
  return e('form', { className: 'rc-sp-words', onSubmit: send },
    e('label', { htmlFor: uid }, label), e('p', { className: 'rc-muted', id: `${uid}-h` }, hint),
    e('textarea', { id: uid, className: 'rc-short', value: text, disabled: locked, autoComplete: 'off', 'aria-invalid': say ? 'true' : undefined,
      'aria-describedby': say ? `${uid}-h ${uid}-error` : `${uid}-h`, onChange: (ev) => { setText(ev.target.value); if (say && spFits(ev.target.value.trim(), SPACE_MAX.describe)) setSay(null) } }),
    examples.length ? e('div', { className: 'rc-pills' }, ...examples.map((x) => e('button', { key: x, type: 'button', className: 'rc-sp-eg', disabled: locked, onClick: () => { setSay(null); setText(x) } }, x))) : null,
    say ? e('p', { id: `${uid}-error`, role: 'alert', className: 'rc-sp-bad' }, say) : null,
    e('div', { className: 'rc-row' }, e('button', { type: 'submit', 'data-kind': 'primary', disabled: locked || !text.trim() }, submit)))
}
function SpacePaste({ locked, onSubmit }) {
  const uid = React.useId()
  const [text, setText] = useState('')
  const [say, setSay] = useState(null)
  const send = (ev) => {
    ev.preventDefault()
    if (locked) return
    let doc = null
    try { doc = new TextEncoder().encode(text).length <= SPACE_MAX.template ? JSON.parse(text) : null } catch { /* said below */ }
    const bad = spaceProblem(doc)
    setSay(bad)
    if (!bad) onSubmit(doc)
  }
  return e('form', { className: 'rc-sp-words', onSubmit: send }, e('label', { htmlFor: uid }, 'Template text'),
    e('p', { className: 'rc-muted' }, 'Paste a template copied from another Space. A template is only a layout: it has no entries and gives Ruby no permissions.'),
    e('textarea', { id: uid, className: 'rc-short', value: text, disabled: locked, spellCheck: false, onChange: (ev) => setText(ev.target.value) }),
    say ? e('p', { role: 'alert', className: 'rc-sp-bad' }, say) : null,
    e('div', { className: 'rc-row' }, e('button', { type: 'submit', 'data-kind': 'primary', disabled: locked || !text.trim() }, 'Review template')))
}
const SPACE_WAYS = [['describe', 'Describe it'], ['templates', 'Templates'], ['build', 'Build it yourself'], ['paste', 'Paste']]

export function SpacesPanel({ ctx, api = null, onOff = null, first = false, onCreated, onDecline, created = null }) {
  // A new panel is mounted when admission changes. Only a successful first_confirm starts at a particular id.
  const [initialId] = useState(created)
  const [view, setView] = useState(first ? { at: 'first' } : initialId ? { at: 'space', id: initialId } : { at: 'list' })
  const confirming = useRef(false)
  const [way, setWay] = useState('describe')
  const [list, setList] = useState(null)             // { items, old } : old = archived ones, null until asked for
  const [space, setSpace] = useState(null)           // the contract's detail, with every page read so far in rows
  const [fail, setFail] = useState(null)             // { code, keep } : keep = the last good answer is still on screen
  const [review, setReview] = useState(null)
  const [late, setLate] = useState(false)
  const [msg, setMsg] = useState(initialId ? { slot: 'space', tone: 'ok', text: SPACE_ASK.create[2] } : null)
  const [busy, setBusy] = useState(false)
  const [done, setDone] = useState({ slot: null, by: {} })   // the change saved last (unsure: one that may be saved), and how many each place has saved (a form empties on its own)
  const [open, setOpen] = useState(null)             // the Space's own tools: null | 'customize' | 'template'
  const [template, setTemplate] = useState(null)
  const [words, setWords] = useState('')             // what is typed for Ruby, until it is done or access is lost
  const [pick, setPick] = useState(null)             // { n, question, choices } : what Ruby asked back
  const [more, setMore] = useState(null)             // what the Tech News page keeps folded away: null | 'ask' | 'options'
  const news = useRef(null)      // the Tech News page's { poll } while it is on screen
  const alive = useRef(false)
  const seq = useRef(0)          // reads: only the newest may draw
  const work = useRef(false)     // one write conversation at a time
  const shuts = useRef(0)        // times access was lost: answers asked for before that are dropped
  const maybe = useRef([])       // the change whose confirm got no answer (as asked, as reviewed), so asking for it again says so
  const epoch = useRef(outputEpoch())
  const live = useRef({})
  live.current = { view, space, list, review }
  const head = useRef(null)
  const toHead = useRef(!!initialId)
  const told = useRef(null)
  const box = useFocusOnOpen(review ? review.token : null)

  const shut = useCallback((r) => {
    seq.current += 1; shuts.current += 1; maybe.current = []
    setWords(''); setPick(null); setReview(null); setSpace(null); setList(null); setTemplate(null); setOpen(null)
    setMsg((m) => (m && m.unsure ? { ...m, slot: 'top' } : null))
    setView((v) => (v.at === 'new' ? { at: 'list' } : v))
    setFail({ code: r.code, said: SPACE_SHUT.has(r.code) || SPACE_UNSAFE.has(r.code) ? r.code : 'forbidden', keep: false })
    if (onOff) onOff()
  }, [onOff])
  // One contract request. gone: the page, profile or connection moved on, or access was lost (then the page is already
  // cleared), so there is nothing left to do with the answer.
  const ask = useCallback(async (body) => {
    if (host.state.profile.get() !== TARGET) return { gone: true }
    const at = outputEpoch()
    const before = shuts.current
    let r
    let status = 0
    try { r = await ctx.rest('/spaces/request', { method: 'POST', body }) } catch (err) {
      const x = parseRestError(err)
      const bare = x.status ? null : /^(401|403)\b/.exec(String((err && err.message) || err || ''))   // a refusal without a body
      status = bare ? Number(bare[1]) : x.status
      r = { ok: false, code: bare ? `http_${status}` : isStr(x.code) ? x.code : 'error', unsure: status === 0 || status >= 500 }
    }
    if (host.state.profile.get() !== TARGET || shuts.current !== before) return { gone: true }
    if (outputEpoch() !== at) {
      if (first && alive.current) shut({ code: 'session_unverified' })
      return { gone: true }
    }
    if (!alive.current) {
      // Leaving during preview must not leave an actionable first review behind. Never forward it to a new connection.
      if (body.op === 'first_preview' && r?.ok === true && isStr(r.token)) ask({ op: 'first_cancel', token: r.token })
      return { gone: true }
    }
    if (spObj(r) && r.ok === true) return r
    if (!spObj(r) || r.ok !== false || !isStr(r.code)) return { ok: false, code: 'unreadable_answer', unsure: true }
    if (status === 401 || status === 403 || SPACE_SHUT.has(r.code) || (first && SPACE_UNSAFE.has(r.code))) { shut(r); return { gone: true } }
    return { ok: false, code: r.code, unsure: r.unsure === true || SPACE_UNSURE.has(r.code) }
  }, [ctx, shut, first])
  // A Space with at least `want` entries (all pages up to there, or up to entry `row`), read at one version: a change
  // half-way starts over.
  const read = useCallback(async (id, want, row = null) => {
    let d = null
    for (let tries = 0; tries < 3;) {
      const offset = d ? d.rows.length : 0
      const r = await ask(offset ? { op: 'show', id, offset } : { op: 'show', id })
      if (r.gone || r.ok !== true) return r
      if (d && spObj(r.space) && r.space.rev !== d.rev) { d = null; tries += 1; continue }
      const s = spaceDetail(r.space, id, offset)
      if (!s || (d && s.rows.some((x) => d.rows.some((y) => y.id === x.id)))) return { ok: false, code: 'unreadable_answer', unsure: true }
      d = { ...s, offset: 0, rows: d ? [...d.rows, ...s.rows] : s.rows }
      if (!s.rows.length || d.rows.length >= s.total || (row === null ? d.rows.length >= want : d.rows.some((x) => x.id === row))) return { ok: true, d }
    }
    return { ok: false, code: 'busy', unsure: true }
  }, [ask])
  // A refused read takes what was shown off the page (access may have been withdrawn); no answer keeps it, locked.
  const refused = useCallback((r, had) => {
    if (r.unsure && had) { setFail({ code: r.code, keep: true }); return }
    setPick(null); setSpace(null); setList(null); setTemplate(null)
    setFail({ code: r.code, keep: false })
    if (onOff) onOff()
  }, [onOff])
  const loadList = useCallback(async (old = false) => {
    const n = ++seq.current
    const had = live.current.list
    const r = await ask({ op: 'list' })
    if (r.gone || n !== seq.current) return
    const good = (x) => x.ok === true && Array.isArray(x.spaces) && x.spaces.every(spaceSummaryOk)
    if (!good(r)) { refused(r.ok ? { code: 'unreadable_answer', unsure: true } : r, had); return }
    let away = null
    if (old || (had && had.old)) {
      const a = await ask({ op: 'list', archived: true })
      if (a.gone || n !== seq.current) return
      if (!good(a)) { refused(a.ok ? { code: 'unreadable_answer', unsure: true } : a, had); return }
      away = a.spaces.filter((s) => s.archived)
    }
    setFail(null)
    setList({ items: r.spaces.filter((s) => !s.archived), old: away })
  }, [ask, refused])
  const loadSpace = useCallback(async (id, want = SPACE_PAGE) => {
    const n = ++seq.current
    const had = live.current.space && live.current.space.id === id
    const r = await read(id, want)
    if (r.gone || n !== seq.current) return
    if (r.ok !== true) {
      if (!r.unsure && /not_found|missing/.test(r.code)) {
        setSpace(null); setView({ at: 'list' }); setMsg({ slot: 'top', tone: 'warn', text: 'Ruby no longer has that Space.', code: r.code }); loadList(); return
      }
      refused(r, had); return
    }
    setFail(null)
    setSpace(r.d)
  }, [read, refused, loadList])
  const drop = useCallback((rv) => {
    if (rv && rv.epoch === outputEpoch() && !confirming.current) ask(first ? { op: 'first_cancel', token: rv.token } : { op: 'cancel', token: rv.token })
  }, [ask, first])   // best effort: it also runs out by itself
  // The connection now leads to another Ruby: nothing on this page belongs to it.
  const reset = useCallback(() => {
    epoch.current = outputEpoch()
    seq.current += 1; work.current = false; maybe.current = []
    setBusy(false); setWords(''); setPick(null); setReview(null); setMsg(null); setSpace(null); setList(null); setTemplate(null); setOpen(null); setFail(null); setView({ at: 'list' })
    if (first) { setFail({ code: 'session_unverified' }); onOff() } else loadList()
  }, [first, onOff, loadList])
  const moved = useCallback(() => { if (outputEpoch() === epoch.current) return false; reset(); return true }, [reset])
  useEffect(() => {
    alive.current = true
    if (initialId) loadSpace(initialId)
    else if (!first) loadList()
    return () => { alive.current = false; drop(live.current.review); seq.current += 1 }
  }, [first, initialId, loadSpace, loadList, drop])
  // The shell's one interval calls this while the place is on screen; never under an open review. One that ran out may
  // stand for hours, so then Ruby is only asked whether this page may still show anything (ask clears it if not).
  const poll = useCallback(async () => {
    if (moved() || work.current || first) return
    if (live.current.review) { if (Date.now() >= live.current.review.until) await ask({ op: 'list' }); return }
    const { view: v, space: d } = live.current
    if (v.at === 'list') { await loadList(); return }
    if (v.at !== 'space') return
    if (!d) { await loadSpace(v.id); return }
    const n = ++seq.current
    const r = await ask({ op: 'show', id: d.id })
    if (r.gone || n !== seq.current) return
    const s = r.ok === true ? spaceDetail(r.space, d.id) : null
    if (s && s.rev === d.rev) { setFail(null); setSpace({ ...s, rows: s.total === d.total ? d.rows : s.rows }) } else await loadSpace(d.id, Math.max(SPACE_PAGE, d.rows.length))
    if (news.current && !work.current) await news.current.poll()
  }, [ask, loadList, loadSpace, moved, first])
  useEffect(() => { if (!api) return undefined; api.current = { poll, confirming }; return () => { api.current = null } }, [api, poll])
  useEffect(() => {
    setLate(false)
    if (!review) return undefined
    const stop = ctx.setTimeout(() => setLate(true), Math.max(0, review.until - Date.now()))
    return () => { if (typeof stop === 'function') stop() }
  }, [review, ctx])
  useEffect(() => { if (toHead.current && head.current) { toHead.current = false; head.current.focus() } })
  // The control that asked may be gone once the change is made (a removed entry, a closed editor): then focus goes to
  // what came of it, a moment after useFocusOnOpen has had its chance to give it back.
  useEffect(() => {
    if (busy || !msg) return undefined
    const stop = ctx.setTimeout(() => { const a = document.activeElement; if (told.current && (!a || a === document.body)) told.current.focus({ preventScroll: true }) }, 250)
    return () => { if (typeof stop === 'function') stop() }
  }, [busy, msg, ctx])

  const go = (next, keep = false) => {
    if (work.current || moved()) return
    drop(live.current.review)
    seq.current += 1; toHead.current = true
    setPick(null); setReview(null); if (!keep) setMsg(null)
    setOpen(null); setMore(null); setTemplate(null); setSpace(null); setFail(null); setView(next)
    if (next.at === 'space') loadSpace(next.id); else if (next.at === 'list') loadList()
  }
  const say = (slot, r) => setMsg({ slot, tone: 'bad', text: spaceError(r.code, r.unsure), code: r.code })
  const same = ({ rev, ...c }) => JSON.stringify(c, (k, v) => (spObj(v) ? Object.fromEntries(Object.entries(v).sort(([a], [b]) => (a < b ? -1 : 1))) : v))
  const twice = (...changes) => changes.some((c) => maybe.current.includes(same(c)))
  const busyWith = async (fn) => {
    if (work.current || host.state.profile.get() !== TARGET || moved()) return
    work.current = true; setBusy(true)
    try { await fn() } finally { work.current = false; if (alive.current) setBusy(false) }
  }
  const propose = (slot, change) => busyWith(async () => {
    const d = live.current.space
    drop(live.current.review)
    seq.current += 1   // a read still on its way must not redraw what is being reviewed
    setMsg(null); setReview(null)
    const at = Date.now()
    const r = await ask(first ? { op: 'first_preview', change } : { op: 'preview', change })
    if (r.gone) return
    if (r.ok !== true) {
      say(slot, r)
      if (['stale', 'not_found', 'row_not_found', 'archived', 'not_archived'].includes(r.code) && d) await loadSpace(d.id, Math.max(SPACE_PAGE, d.rows.length))
      return
    }
    const rv = spaceReview(r, change, d, at)
    // First use can only create an empty local tracker. A selected template must come back unchanged, even if the
    // server serializes its keys in a different order. Descriptions are reviewed as the full returned definition.
    if (!rv || (first && (!spOnly(r, ['ok', 'token', 'summary', 'change', 'expires']) || !spWords(rv.token) || !spWords(rv.summary) ||
      !spOnly(rv.change, ['kind', 'definition']) || rv.change.kind !== 'create' || spaceIsNews(rv.change.definition) ||
      (change.kind === 'create' && same(rv.change) !== same(change))))) {
      if (isStr(r.token)) drop({ token: r.token, epoch: outputEpoch() })
      setMsg({ slot, tone: 'bad', text: 'Ruby\u2019s check did not match what you asked for, so it cannot be confirmed. Nothing was changed.', code: 'review_mismatch' })
      return
    }
    setReview({ ...rv, slot, asked: change, about: slot === 'ask' && d && change.kind !== 'create' ? d.title : null, epoch: outputEpoch(), lines: spaceChangeLines(rv.change, d), twice: twice(change, rv.change) })
  })
  // Plain words, or a choice Ruby offered. Nothing is saved here: a change comes back as a review, shown with the Space
  // it is about, as Ruby has it now, and is confirmed like any other.
  const converse = (intent) => busyWith(async () => {
    setMsg(null); setPick(null)
    const asked = Date.now()
    const r = await ask(spaceAsk(intent))
    if (r.gone) return
    const bad = (code, unsure = false, text = askError(code, unsure)) => setMsg({ slot: 'ask', tone: 'bad', text, code })
    if (r.ok !== true) { bad(r.code, r.unsure); return }
    const got = spaceAskResult(r.result)
    if (!got) {
      const t = spObj(r.result) && spObj(r.result.review) && r.result.review.token
      if (isStr(t)) drop({ token: t, epoch: outputEpoch() })
      bad('unreadable_answer'); return
    }
    if (got.type === 'choose') { setPick({ n: asked, question: got.question, choices: got.choices }); return }
    const leave = () => { seq.current += 1; setOpen(null); setTemplate(null); setFail(null) }
    if (got.type === 'list') {
      leave(); toHead.current = true
      setWords(''); setSpace(null); setView({ at: 'list' }); setList((l) => ({ items: got.spaces.filter((s) => !s.archived), old: l ? l.old : null }))
      return
    }
    if (got.type === 'open') {
      leave(); toHead.current = true
      setWords(''); setSpace(null); setView({ at: 'space', id: got.id })
      await loadSpace(got.id)
      return
    }
    const c = got.review.change
    const no = (code, unsure, text) => { if (isStr(got.review.token)) drop({ token: got.review.token, epoch: outputEpoch() }); bad(code, unsure, text) }
    const mismatch = () => no('review_mismatch', false, 'Ruby\u2019s check did not match what you asked for, so it cannot be confirmed. Nothing was changed.')
    if (!ASK_KINDS.has(c.kind) || (ASK_KIND[intent.action] && c.kind !== ASK_KIND[intent.action])) { mismatch(); return }
    let d = null
    if (c.kind !== 'create') {
      const row = c.kind === 'update' || c.kind === 'remove' ? c.row : null
      if (!isStr(c.id) || !SPACE_ID_RE.test(c.id) || row === undefined) { mismatch(); return }
      const x = await read(c.id, SPACE_PAGE, row)
      if (x.gone) return
      if (x.ok !== true) { no(x.code, x.unsure); return }
      d = x.d
      if (d.rev !== c.rev) { no('stale'); return }
      if (row !== null && !d.rows.some((y) => y.id === row)) { no('row_not_found'); return }
    }
    const rv = spaceReview(got.review, c, d, asked)
    if (!rv) { mismatch(); return }
    if (d) { leave(); setSpace(d); setView({ at: 'space', id: d.id }) } else seq.current += 1
    setReview({ ...rv, slot: 'ask', asked: c, about: d ? d.title : null, epoch: outputEpoch(), lines: spaceChangeLines(c, d), twice: twice(c) })
  })
  const change = (slot, c) => { const d = live.current.space; if (d) propose(slot, { ...c, id: d.id, rev: d.rev }) }
  const confirm = () => busyWith(async () => {
    const rv = live.current.review
    if (!rv) return
    if (Date.now() >= rv.until) { setLate(true); return }
    const d = live.current.space
    seq.current += 1
    confirming.current = first
    const r = await ask(first ? { op: 'first_confirm', token: rv.token } : { op: 'confirm', token: rv.token })
    if (r.gone) { confirming.current = false; return }
    setReview(null)
    const kind = rv.change.kind
    const makes = kind === 'create' || kind === 'duplicate'
    const saved = r.ok === true ? isStr(r.id) && SPACE_ID_RE.test(r.id) && spInt(r.rev, 1) && (makes || (d && r.id === d.id)) : r.code === 'already_applied' && !makes
    if (first) {
      if (saved && spOnly(r, ['ok', 'id', 'rev'])) { onCreated(r.id); return }
      confirming.current = false
      // Never retry a submitted token or ask for records while this is still a first-use connection.
      if (r.ok === true || r.unsure || r.code === 'already_applied') {
        setMsg({ slot: 'first', tone: 'warn', unsure: true, text: 'This Space may already be saved. Check Spaces before trying again.' })
      } else say('first', r)
      onOff()
      return
    }
    const text = saved ? SPACE_ASK[kind][2] : null
    if (saved) { maybe.current = []; if (rv.slot === 'ask') setWords('') }
    if (saved && makes) {
      toHead.current = true
      setOpen(null); setTemplate(null); setSpace(null); setView({ at: 'space', id: r.id }); setMsg({ slot: 'space', tone: 'ok', text })
      await loadSpace(r.id)
      return
    }
    if (saved) {   // read first, so "Saved" never stands beside the old value
      await loadSpace(d.id, Math.max(SPACE_PAGE, d.rows.length))
      if (!alive.current || live.current.view.id !== d.id) return
      setDone((x) => ({ slot: rv.slot, by: { ...x.by, [rv.slot]: (x.by[rv.slot] || 0) + 1 } }))
      if (kind === 'revise') setOpen(null)
      setMsg({ slot: kind === 'revise' ? 'space' : rv.slot, tone: 'ok', text })
      return
    }
    if (r.ok === true || r.unsure) {
      maybe.current = [same(rv.asked), same(rv.change)]
      setDone((x) => ({ slot: null, by: x.by, unsure: rv.slot }))
      setMsg({ slot: rv.slot, tone: 'warn', unsure: true, text: 'Ruby did not confirm this, so it may or may not be saved. Check what is shown before trying again.', code: r.ok ? 'unreadable_answer' : r.code })
    } else say(rv.slot, r)
    if (d) await loadSpace(d.id, Math.max(SPACE_PAGE, d.rows.length)); else await loadList()
  })
  const cancel = () => { if (!work.current) { drop(review); setReview(null) } }
  const again = () => { const { slot, asked } = review; if (asked.id) { const { id, rev, ...c } = asked; change(slot, c) } else propose(slot, asked) }
  const showTemplate = () => {
    if (open === 'template') { setOpen(null); return }
    busyWith(async () => {
      setMsg(null)
      const r = await ask({ op: 'export', id: live.current.space.id })
      if (r.gone) return
      if (r.ok !== true || spaceProblem(r.definition)) { say('space', r.ok ? { code: 'unreadable_answer' } : r); return }
      setTemplate({ text: JSON.stringify(r.definition, null, 2), copied: null }); setOpen('template')
    })
  }
  const copy = async () => {
    let ok = false
    try {
      if (ctx.os && typeof ctx.os.writeClipboard === 'function') ok = (await ctx.os.writeClipboard(template.text)) === true
      else if (typeof navigator !== 'undefined' && navigator.clipboard) { await navigator.clipboard.writeText(template.text); ok = true }
    } catch { /* said below: copy by hand */ }
    if (alive.current) setTemplate((t) => (t ? { ...t, copied: ok } : t))
  }

  const locked = busy || !!review || !!(fail && fail.keep)
  const note = (m) => e('div', { className: 'rc-msg rc-b-msg', 'data-rc': 'spaces-msg', 'data-tone': m.tone, ref: told, tabIndex: -1, role: m.tone === 'bad' ? 'alert' : 'status' }, e('span', null, m.text),
    m.code ? e('details', { className: 'rc-more rc-code' }, e('summary', null, 'Technical details'), e('p', null, `Code: ${String(m.code).slice(0, 80)}`)) : null)
  const reviewBox = () => {
    const [title, yes] = SPACE_ASK[review.change.kind]
    const gone = ['remove', 'archive'].includes(review.change.kind)
    return uiConfirm({ label: title, title, name: 'spaces', tone: gone ? 'warn' : 'info', danger: review.change.kind === 'remove', confirmLabel: yes, onConfirm: confirm, onCancel: cancel, busy, blocked: late, boxRef: box },
      first ? e('p', null, 'This creates an empty tracker on this Mac. It does not link chat or schedule updates.') : null,
      review.about ? e('p', null, 'Space: ', e('strong', { dir: 'auto' }, review.about)) : null,
      review.change.kind === 'undo' ? e('div', { className: 'rc-sp-summary', 'data-rc': 'spaces-summary', role: 'group', tabIndex: 0, 'aria-label': 'Everything the undo changes', dir: 'auto' }, review.summary)
        : review.summary ? e('p', { dir: 'auto' }, review.summary) : null,
      review.twice ? e('p', { role: 'alert' }, 'Ruby did not answer when you confirmed this before, so it may already be saved. Check first: confirming could do it twice.') : null,
      review.lines.length ? e('ul', { className: 'rc-list rc-sp-change', 'data-rc': 'spaces-change', tabIndex: 0, 'aria-label': 'Changes to review' }, ...review.lines.map((t, i) => e('li', { key: String(i), dir: 'auto' }, t))) : null,
      review.change.kind === 'create' && spaceIsNews(review.change.definition) ? e('p', { 'data-rc': 'news-about' }, 'This makes the page only; nothing is fetched or sent yet. Once it is open, press Refresh for headlines. The 7:00 am daily update and the short morning brief start off: turn on either in News settings.') : null,
      late ? e('p', { role: 'alert' }, 'This review ran out. ', e('button', { type: 'button', disabled: busy, onClick: again }, 'Review it again')) : e('p', { className: 'rc-muted' }, 'Nothing is saved until you confirm. This review lasts two minutes.'))
  }
  // A review stands where its change was asked for; what came of it stands at the top of that part.
  const at = (slot) => !!review && review.slot === slot
  const boxAt = (slot) => (at(slot) ? reviewBox() : null)
  const msgAt = (slot) => (msg && msg.slot && msg.slot.split(':')[0] === slot ? note(msg) : null)
  const failed = fail ? e('div', { className: 'rc-msg rc-b-msg', 'data-tone': 'warn', role: 'alert', 'data-rc': 'spaces-fail' }, e('p', null, fail.keep ? `${spaceError(fail.code, true)} This is what she last sent; changes wait until she answers.` : spaceError(fail.said || fail.code)),
    first ? null : e('button', { type: 'button', disabled: busy, onClick: () => { if (!moved()) (view.at === 'space' ? loadSpace(view.id) : loadList()) } }, 'Try again'),
    e('details', { className: 'rc-more rc-code' }, e('summary', null, 'Technical details'), e('p', null, `Code: ${String(fail.code).slice(0, 80)}`))) : null
  const h1 = (text) => e('h1', { ref: head, tabIndex: -1, dir: 'auto', className: 'rc-title' }, text)
  const wrap = (...kids) => e('section', { className: 'rc rc-sp', role: 'region', 'aria-label': 'Ruby Spaces', 'data-rc': 'spaces', 'data-at': view.at, 'aria-busy': String(busy) }, ...kids)
  const back = e('button', { type: 'button', className: 'rc-link', disabled: busy, onClick: () => go({ at: 'list' }) }, '\u2190 All Spaces')
  const askBar = (examples) => e(SpaceAskBar, { key: 'ask', words, setWords, pick, onPick: converse, onClose: () => setPick(null), locked, onSubmit: converse, examples }, msgAt('ask'), boxAt('ask'))

  const templates = (make) => e('ul', { key: 't', className: 'rc-sp-grid', 'aria-label': 'Space templates' }, ...SPACE_TEMPLATES.map(([about, def]) =>
    e('li', { key: def.title }, e('button', { type: 'button', className: 'rc-sp-tile', disabled: locked, 'data-template': def.title,
      'aria-label': first ? `Review ${def.title} template: ${about}` : undefined, onClick: () => make({ kind: 'create', definition: def }) },
    e('strong', null, def.title), e('span', null, about), e('span', { className: 'rc-muted' }, [...new Set(def.widgets.map((w) => SPACE_PARTS[w.type].name))].join(' \u00b7 '))))))
  if (first) {
    const decline = e('button', { type: 'button', className: 'rc-link', disabled: confirming.current, onClick: onDecline }, fail ? 'Back to Home' : 'Not now')
    if (fail) return wrap(failed, decline)
    return wrap(e('div', { className: 'rc-sp-head' }, e('div', null, h1('Create your first Space'),
      e('p', { className: 'rc-lead' }, 'A Space is a tracker you keep on this Mac. Nothing is saved until you choose Create Space.')), decline),
    msgAt('first'),
    e('section', { className: 'rc-card', 'aria-label': 'Describe your Space' },
      e(SpaceWords, { label: 'What would you like to keep track of?', hint: 'Type a description or paste one from chat. Include what to remember for each entry.',
        examples: SPACE_EXAMPLES, submit: 'Review Space', locked, onSubmit: (text) => propose('first', { kind: 'describe', text }) })),
    busy ? e('p', { role: 'status' }, confirming.current ? 'Creating your Space\u2026' : 'Preparing your review\u2026') : null,
    boxAt('first'),
    e('section', { className: 'rc-card', 'aria-label': 'Start from a template' }, e('h2', null, 'Or choose a template to review'), templates((c) => propose('first', c))))
  }

  if (view.at === 'new') {
    const make = (c) => propose('new', c)
    return wrap(back, e('div', { className: 'rc-sp-head' }, e('div', null, h1('New Space'), e('p', { className: 'rc-lead' }, 'You see exactly what will be made before anything is created.'))),
      e('section', { className: 'rc-card', 'aria-label': 'New Space' }, uiSegmented({ label: 'How to start', value: way, options: SPACE_WAYS, disabled: locked, onChange: (v) => { setWay(v); setMsg(null) }, name: 'spaces-way' }),
        msgAt('new'),
        way === 'describe' ? e(SpaceWords, { key: 'd', label: 'What do you want to keep track of?', hint: 'Say what each entry should remember and how you want to see it.', examples: SPACE_EXAMPLES, submit: 'Review Space', locked, onSubmit: (text) => make({ kind: 'describe', text }) })
          : way === 'templates' ? templates(make)
            : way === 'build' ? e(SpaceEditor, { key: 'b', locked, submit: 'Review Space', onSubmit: (definition) => make({ kind: 'create', definition }) })
              : e(SpacePaste, { key: 'p', locked, onSubmit: (definition) => make({ kind: 'create', definition }) }),
        boxAt('new')))
  }

  if (view.at === 'space') {
    if (!space) return wrap(back, msgAt('top'), failed || e('p', { role: 'status' }, 'Opening\u2026'))
    const d = space
    const { fields, widgets } = d.definition
    const sp = { d, locked, fixed: d.archived, change, at, box: boxAt, done }
    const wide = (t) => ['table', 'board', 'form', 'note'].includes(t)
    const has = (t) => widgets.some((w) => w.type === t)
    const tool = (text, onClick, more = {}) => e('button', { type: 'button', disabled: locked, onClick, ...more }, text)
    const visId = 'rc-sp-visibility'
    const want = (n) => busyWith(() => loadSpace(d.id, n))
    const isNews = spaceIsNews(d.definition)   // its own page instead of the table; its settings live there
    const paper = isNews && !d.archived   // the news leads: asking and the Space's own tools fold away above it
    const asking = more === 'ask' || !!pick || at('ask') || !!(msg && msg.slot === 'ask')
    const about = e('p', { className: 'rc-lead' }, `Version ${d.rev} \u00b7 changed ${spaceWhen(d.updated)} \u00b7 ${d.total} ${d.total === 1 ? 'entry' : 'entries'}`)
    const pills = e('div', { className: 'rc-pills' }, d.archived ? uiPill('Archived', { tone: 'none' }) : null, d.pinned ? uiPill('Pinned') : null, d.visibility === 'always' ? null : uiPill(SPACE_VIS_NAME[d.visibility], { tone: 'none' }))
    const tools = e('div', { className: 'rc-sp-tools', role: 'group', 'aria-label': 'Space tools' },
      d.archived ? tool('Restore', () => change('space', { kind: 'restore' }), { 'data-kind': 'primary' }) : [
        isNews ? null : tool('Customize', () => setOpen(open === 'customize' ? null : 'customize'), { key: 'c', 'aria-expanded': String(open === 'customize') }),
        tool('Undo last change', () => change('space', { kind: 'undo' }), { key: 'u' }),
        tool(d.pinned ? 'Unpin' : 'Pin', () => change('space', { kind: 'preferences', pinned: !d.pinned, visibility: d.visibility }), { key: 'p' }),
        e('span', { key: 'v', className: 'rc-sp-show' }, e('label', { htmlFor: visId }, 'Show'), e('select', { id: visId, value: d.visibility, disabled: locked, onChange: (ev) => change('space', { kind: 'preferences', pinned: d.pinned, visibility: ev.target.value }) }, ...SPACE_VIS.map(([v, t]) => e('option', { key: v, value: v }, t))))],
      tool('Make a copy', () => change('space', { kind: 'duplicate' })), tool('Template', showTemplate, { 'aria-expanded': String(open === 'template') }),
      d.archived ? null : tool('Archive', () => change('space', { kind: 'archive' })))
    const fold = (id, text, on, was) => e('button', { type: 'button', className: 'rc-link', 'aria-expanded': String(on), 'aria-controls': `rc-news-${id}`, onClick: () => { setMore(!on ? id : more === id ? null : more); if (on && was) was() } }, text)
    return wrap(...(paper ? [
      e('div', { className: 'rc-news-nav' }, back, e('div', null, fold('ask', 'Ask for a change', asking, () => setMsg((m) => (m && m.slot === 'ask' ? null : m))), fold('options', 'Space options', more === 'options'))),
      e('div', { id: 'rc-news-ask', hidden: !asking }, askBar(false)),
      e('div', { id: 'rc-news-options', hidden: more !== 'options' }, e('div', { className: 'rc-news-opts' }, about, pills, tools))]
      : [back, askBar(false), e('div', { className: 'rc-sp-head' }, e('div', null, h1(d.title), about), pills), tools]),
      failed, msgAt('space'), boxAt('space'),
      open === 'customize' && !d.archived ? e('section', { className: 'rc-card', 'aria-label': 'Customize' }, e('h2', null, 'Customize'),
        e(SpaceWords, { label: 'Say what to change', hint: 'For example: add a due date, or show it as a board. Your entries are kept.', submit: 'Review change', locked, onSubmit: (text) => change('customize', { kind: 'redesign', text }) }),
        msgAt('customize'), boxAt('customize'),
        e('details', { className: 'rc-b-more', 'data-rc': 'space-by-hand' }, e('summary', null, 'Change fields and parts by hand'),
          e(SpaceEditor, { start: d.definition, locked, submit: 'Review changes', onSubmit: (definition) => change('customize', { kind: 'revise', definition }) }))) : null,
      open === 'template' && template ? e('section', { className: 'rc-card', 'aria-label': 'Template' }, e('h2', null, 'Template'),
        e('p', null, 'This is the layout only. It has none of your entries, schedules or permissions. Use Paste under New Space to start another one from it.'),
        e('textarea', { readOnly: true, className: 'rc-short', 'aria-label': 'Template text', value: template.text, spellCheck: false }),
        e('div', { className: 'rc-row' }, e('button', { type: 'button', onClick: copy }, 'Copy template'), e('span', { role: 'status', className: 'rc-muted' }, template.copied === null ? '' : template.copied ? 'Copied.' : 'Could not copy. Select the text and copy it yourself.'))) : null,
      isNews ? (d.archived ? spEmpty('Restore this Space to see its news.') : e(SpaceNewsPage, { key: `news-${d.id}-${d.rev}`, ctx, id: d.id, title: h1(d.title), ask, run: busyWith, held: !!review || !!(fail && fail.keep), api: news })) : null,
      d.rows.length < d.total ? e('div', { className: 'rc-msg rc-b-msg', 'data-rc': 'spaces-pages', role: 'status' }, e('p', null, `Showing ${d.rows.length} of ${d.total} entries. Totals and charts cover only these.`),
        e('div', { className: 'rc-row' }, tool('Show 50 more', () => want(d.rows.length + SPACE_PAGE)), tool('Show all', () => want(d.total)))) : null,
      isNews && !d.total ? null : e('div', { className: 'rc-sp-parts' }, ...widgets.map((w, i) => e('section', { key: `${i}-${w.type}`, className: 'rc-card', 'data-widget': w.type, 'data-wide': wide(w.type) ? 'true' : undefined, 'aria-label': w.title },
        e('h2', { dir: 'auto' }, w.title), msgAt(`w${i}`), e(SPACE_VIEWS[w.type], { sp, w, slot: `w${i}` }))),
      d.projection ? e('section', { key: 'projection', className: 'rc-card', 'data-wide': 'true', 'data-rc': 'spaces-projection', 'aria-label': 'Added by Ruby' }, e('h2', null, 'Added by Ruby'),
        e('p', { className: 'rc-muted' }, `From ${Object.hasOwn(SPACE_SOURCE, d.projection.source) ? SPACE_SOURCE[d.projection.source] : d.projection.source}, as of ${spaceWhen(d.projection.as_of)}. Kept apart from your own entries.`),
        d.projection.items.length ? e('ul', { className: 'rc-sp-list' }, ...d.projection.items.map((x, i) => e('li', { key: String(i) }, e('div', { className: 'rc-sp-count' }, e('span', { dir: 'auto' }, x.title), uiPill(x.status, { tone: 'none' }))))) : spEmpty('Nothing right now.')) : null,
      isNews || (has('table') && has('form')) ? null : e('details', { key: 'entries', className: 'rc-card rc-fold', 'data-wide': 'true', 'data-rc': 'spaces-entries' }, e('summary', null, e('h2', null, has('table') ? 'Add an entry' : 'All entries')),
        e('div', null, msgAt('entries'), msgAt('add'),
          has('table') ? null : e(SpaceTable, { sp, w: { title: 'All entries' }, slot: 'entries' }), has('form') || d.archived ? null : e('div', null, e('h3', null, 'Add an entry'), e(SPACE_VIEWS.form, { sp, slot: 'add' }))))))
  }

  const card = (s) => e('li', { key: s.id }, e('button', { type: 'button', className: 'rc-sp-tile', 'data-space': s.id, disabled: busy, onClick: () => go({ at: 'space', id: s.id }) },
    e('strong', { dir: 'auto' }, s.title), e('span', { className: 'rc-muted' }, [s.pinned ? 'Pinned' : null, s.visibility === 'always' ? null : SPACE_VIS_NAME[s.visibility], `Version ${s.rev}`].filter(Boolean).join(' \u00b7 '))))
  const grid = (items) => e('ul', { className: 'rc-sp-grid' }, ...items.map(card))
  const items = list ? [...list.items].sort((a, b) => Number(b.pinned) - Number(a.pinned)) : []
  const now = items.filter((s) => spaceToday(s))
  const later = items.filter((s) => s.visibility !== 'hidden' && !spaceToday(s))
  const hidden = items.filter((s) => s.visibility === 'hidden')
  const fold = (name, rc, inside, props = {}) => e('details', { className: 'rc-b-more', 'data-rc': rc, ...props }, e('summary', null, name), inside)
  return wrap(e('div', { className: 'rc-sp-head' }, e('div', null, h1('Spaces'), e('p', { className: 'rc-lead' }, 'Small tools you describe once and keep using. Ruby keeps them on this computer.')),
    list ? e('button', { type: 'button', 'data-kind': 'primary', className: 'rc-big', 'data-rc': 'spaces-new', disabled: locked, onClick: () => go({ at: 'new' }) }, 'New Space') : null),
  failed, msgAt('top'), list ? askBar(true) : null, !list && !fail ? e('p', { role: 'status' }, 'Reading your Spaces\u2026') : null,
  list && !items.length ? e('section', { className: 'rc-card rc-sp-first' }, e('h2', null, 'Nothing here yet'), e('p', null, 'Track clients, subscriptions, a trip, a score, or anything else you would put in a small list. Choose New Space to describe it or start from a template.')) : null,
  now.length ? grid(now) : items.length ? spEmpty('None of your Spaces are set to show today.') : null,
  later.length ? fold(`Not shown today (${later.length})`, 'spaces-later', grid(later)) : null,
  hidden.length ? fold(`Hidden (${hidden.length})`, 'spaces-hidden', grid(hidden)) : null,
  list ? fold('Archived', 'spaces-archived', list.old ? (list.old.length ? grid(list.old) : spEmpty('Nothing is archived.')) : e('p', { role: 'status' }, 'Reading\u2026'),
    { onToggle: (ev) => { if (ev.currentTarget.open && !list.old && !fail) loadList(true) } }) : null)
}

export default {
  id: ID,
  name: 'Ruby Controls',
  register(ctx) {
    if (typeof document !== 'undefined' && !document.getElementById(STYLE_ID)) {
      const style = document.createElement('style')
      style.id = STYLE_ID
      style.textContent = CSS
      document.head.appendChild(style)
      ctx.onDispose(() => style.remove())
    }
    ctx.registerMany([
      { id: 'page', area: ROUTES_AREA, data: { path: PATH }, render: () => J.jsx(ControlsRoot, { ctx }) },
      { id: 'nav', area: SIDEBAR_NAV_AREA, data: { path: PATH, label: 'Ruby Controls', codicon: 'settings' } },
      { id: 'open', area: PALETTE_AREA, data: { id: 'ruby-controls.open', label: 'Open Ruby Controls', keywords: ['ruby', 'controls', 'pause', 'quiet'], run: () => host.navigate(PATH) } }
    ])
  }
}