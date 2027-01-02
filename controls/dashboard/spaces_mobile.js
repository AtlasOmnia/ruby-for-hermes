// Ruby Spaces: the phone page. One plain script, no build step and no dependencies, served next to the page that holds
// <div id="spaces"></div>. It talks to one address only: this page's own path with /mobile replaced by /request.
//
// Rules this file keeps:
// * Everything Ruby or a person wrote reaches the page as a text node. No HTML parsing, no inline style attributes.
// * Nothing is stored on the phone and nothing private goes into the address, the page title or the console.
// * Every change is previewed by Ruby, shown here exactly as Ruby will save it, and sent only after a tap on that review.
// * A review whose answer was lost is never sent twice: the page says so and asks to check.
// * Losing sign-in or access, on any request, clears everything: the page, the open sheet and the words typed in it.
// * A request handed over from chat (/mobile#request=...) is only a proposal. It leaves the address before anything is
//   sent, is asked for once access is proven, and ends in the same review as a change made here.
// * On a dashboard the address never picks a profile: one with ?profile= in it is refused before anything is sent, and a
//   request handed over in it is dropped. Only the older separate server, whose page is /mobile itself, still takes one.
// * /mobile#tech-news is the one address that can be kept. It names no person, space or request: it asks Ruby to open the
//   space called Tech News, after sign-in, and never creates or confirms anything.
// * The only outside addresses are the articles of a Tech News space: plain https links, opened in a new tab. Pictures
//   arrive inside Ruby's own answer as small JPEGs; none is ever fetched from another site.
(() => {
  'use strict'

  const SCHEMA = 'ruby-spaces/v1'
  const TIMEOUT_MS = 20000
  const REVIEW_SECONDS = 120
  const PAGE = 25
  const POLLS = 12
  const TYPES = { text: 'Text', note: 'Long text', number: 'Number', money: 'Amount', date: 'Date', bool: 'Yes or no', enum: 'Choice' }
  const WIDGETS = { table: 'Table', form: 'Entry form', checklist: 'Checklist', note: 'Notes', board: 'Board', chart: 'Chart', summary: 'Total', counter: 'Counter', progress: 'Progress', quiz: 'Quiz' }
  const SHOWN = { always: 'Every day', weekdays: 'Weekdays', weekends: 'Weekends', hidden: 'Hidden' }
  const SOURCES = { goals: 'your goals', research: 'your research' }
  const NEWS_TITLE = 'Tech News', NEWS_HASH = '#tech-news', PROFILE = /^[A-Za-z0-9_-]{1,64}$/
  const FOCUS = { top: 'Daily top headlines', ai_only: 'AI only', ai_startups: 'AI and startups', gadgets: 'Big Tech, gadgets and deals' }
  const SHORT = { ...FOCUS, top: 'Top headlines', gadgets: 'Gadgets and deals' }   // for the one line above the headlines
  const TOPICS = { ai: 'AI', startups: 'Startups', tech: 'Tech', gadgets: 'Gadgets', funding: 'Funding' }
  // What a picked choice may turn into. Free words may turn into anything the review can show.
  const LEADS = { create: 'create', redesign: 'revise', chart: 'revise', add: 'add', update: 'update', remove: 'remove', undo: 'undo' }
  const LOST = new Set(['offline', 'bad', 'unavailable', 'broken'])   // no clear answer: a change may have been saved
  const EXAMPLES = [
    ['Client pipeline', 'Track clients with name, stage (New, Talking, Won, Lost), value (money) and next follow-up date'],
    ['Subscriptions', 'Track subscriptions with name, monthly cost and renewal date, with a chart of cost'],
    ['Research log', 'Keep research notes with topic, insight and date'],
    ['Packing list', 'A packing checklist with item and packed'],
    ['Quiz cards', 'A quiz']
  ]
  const VERBS = {
    create: { title: 'Create this space?', go: 'Create space', busy: 'Creating…', done: 'Space created' },
    revise: { title: 'Change this space?', go: 'Save changes', busy: 'Saving…', done: 'Changes saved' },
    add: { title: 'Add this entry?', go: 'Add entry', busy: 'Adding…', done: 'Entry added' },
    update: { title: 'Change this entry?', go: 'Save changes', busy: 'Saving…', done: 'Changes saved' },
    remove: { title: 'Remove this entry?', go: 'Remove entry', busy: 'Removing…', done: 'Entry removed', danger: true },
    archive: { title: 'Archive this space?', go: 'Archive space', busy: 'Archiving…', done: 'Space archived', note: 'It moves to Archived with its entries. You can restore it later.' },
    restore: { title: 'Restore this space?', go: 'Restore space', busy: 'Restoring…', done: 'Space restored', note: 'It moves back to your active spaces.' },
    duplicate: { title: 'Duplicate this space?', go: 'Duplicate space', busy: 'Duplicating…', done: 'Space duplicated', note: 'The copy has its own entries. Links to your goals or research are not copied.' },
    undo: { title: 'Undo the last change?', go: 'Undo change', busy: 'Undoing…', done: 'Change undone', note: 'This reverses the latest change made by hand in this space.' },
    preferences: { title: 'Change when it shows?', go: 'Save changes', busy: 'Saving…', done: 'Changes saved' }
  }
  // Keys a normalized change of each kind may carry. Anything else is still shown, called out by name.
  const KEYS = { create: ['definition'], revise: ['id', 'rev', 'definition'], add: ['id', 'rev', 'values'], update: ['id', 'rev', 'row', 'values'],
    remove: ['id', 'rev', 'row'], archive: ['id', 'rev'], restore: ['id', 'rev'], duplicate: ['id', 'rev'], undo: ['id', 'rev'], preferences: ['id', 'rev', 'pinned', 'visibility'] }

  const CSS = `
:root{color-scheme:light dark;--ground:#f3f4f7;--card:#fff;--raise:#eceef2;--ink:#16181d;--soft:#545b67;--line:#d9dce3;--edge:#858d9b;--ruby:#ad1440;--tint:#fae8ee;--fill:#16181d;--on:#fff;--good:#1a7447;--warn:#7d4a00;--warnbg:#fff3dc;--bad:#b3261e;--shade:rgb(16 18 24/.45);--kb:0px;--vvh:100dvh}
@media (prefers-color-scheme:dark){:root{--ground:#101216;--card:#1a1d23;--raise:#272b34;--ink:#f1f2f4;--soft:#abb1bd;--line:#30353f;--edge:#7b8392;--ruby:#ff7596;--tint:#3a1a25;--fill:#f1f2f4;--on:#16181d;--good:#69cf98;--warn:#f3bf6b;--warnbg:#33270f;--bad:#ff8d84;--shade:rgb(0 0 0/.62)}}
html{background:var(--ground);scroll-padding:60px 0 96px;-webkit-text-size-adjust:100%;text-size-adjust:100%}
body{margin:0;background:var(--ground)}
#spaces{min-height:100dvh;color:var(--ink);font:400 16px/1.45 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,"Noto Sans","Apple SD Gothic Neo","Hiragino Sans","Noto Sans CJK KR",sans-serif;overflow-wrap:anywhere;-webkit-tap-highlight-color:transparent}
#spaces *,#spaces *::before{box-sizing:border-box}
#spaces :is(h1,h2,h3,p,ul,dl,dd,figure,fieldset){margin:0;padding:0;border:0;min-width:0}
#spaces ul{list-style:none}
#spaces :is(button,input,select,textarea){font:inherit;color:inherit;margin:0}
#spaces [hidden]{display:none!important}
#spaces button{cursor:pointer;touch-action:manipulation}
#spaces :focus{outline:none}
#spaces :focus-visible{outline:3px solid var(--ruby);outline-offset:2px}
#spaces [tabindex="-1"]:focus-visible{outline:none}
#spaces .vh{position:absolute;width:1px;height:1px;overflow:hidden;clip-path:inset(50%);white-space:nowrap}
#spaces svg{width:20px;height:20px;flex:none;fill:none;stroke:currentColor;stroke-width:2;stroke-linecap:round;stroke-linejoin:round}
.sp-page{max-width:1040px;margin:0 auto;padding:0 max(16px,env(safe-area-inset-right)) calc(32px + env(safe-area-inset-bottom)) max(16px,env(safe-area-inset-left))}
.sp-page.has-bar{padding-bottom:calc(112px + env(safe-area-inset-bottom))}
.sp-top{position:sticky;top:0;z-index:2;display:flex;align-items:center;gap:8px;margin:0 -16px;padding:calc(10px + env(safe-area-inset-top)) 16px 10px;background:var(--ground)}
.sp-top h1{flex:1;font-size:20px;line-height:1.25;font-weight:680;letter-spacing:-.01em;display:-webkit-box;-webkit-box-orient:vertical;-webkit-line-clamp:2;overflow:hidden}
.sp-top.is-home h1{font-size:30px;font-weight:740;letter-spacing:-.025em}
.sp-btn{display:inline-flex;align-items:center;justify-content:center;gap:8px;min-height:44px;padding:9px 16px;border:1px solid var(--edge);border-radius:10px;background:var(--card);font-weight:600;text-align:center}
.sp-btn:active,.sp-icon:active{background:var(--raise)}
#spaces .sp-btn.is-main{border-color:var(--fill);background:var(--fill);color:var(--on)}
#spaces .sp-btn.is-main:active{opacity:.82}
#spaces .sp-btn.is-bad{border-color:var(--bad);color:var(--bad)}
#spaces .sp-btn.is-wide{width:100%;min-height:50px}
#spaces [aria-disabled=true]{opacity:.55;cursor:default}
.sp-icon{display:inline-grid;place-items:center;flex:none;width:44px;height:44px;border:0;border-radius:10px;background:transparent}
.sp-link{min-width:44px;min-height:44px;padding:8px 0;border:0;background:transparent;color:var(--ink);font-weight:600;text-decoration:underline;text-decoration-color:var(--ruby);text-decoration-thickness:2px;text-underline-offset:4px;text-align:left}
#spaces .sp-link{color:var(--ink)}
.sp-seg{display:flex;gap:4px;margin:6px 0 14px;padding:3px;border-radius:11px;background:var(--raise);max-width:360px}
.sp-seg button{flex:1;min-height:44px;border:0;border-radius:8px;background:transparent;font-weight:600}
#spaces .sp-seg button{color:var(--soft)}
#spaces .sp-seg button[aria-pressed=true]{background:var(--card);color:var(--ink);box-shadow:0 1px 2px rgb(0 0 0/.14)}
.sp-list{border:1px solid var(--line);border-radius:14px;background:var(--card);overflow:hidden}
.sp-list>li+li{border-top:1px solid var(--line)}
.sp-item{display:flex;align-items:center;gap:12px;width:100%;min-height:64px;padding:12px 14px 12px 16px;border:0;background:transparent;text-align:left}
.sp-item:active{background:var(--raise)}
.sp-item>span{flex:1;min-width:0}
.sp-item b{display:block;font-size:17px;font-weight:620;line-height:1.3}
.sp-item small{display:block;margin-top:2px;font-size:14px;color:var(--soft)}
#spaces .sp-item svg{color:var(--soft)}
#spaces .sp-item svg.pin{color:var(--ruby);fill:currentColor}
.sp-page h2.sp-sub{margin:22px 0 8px;font-size:15px;font-weight:650;color:var(--soft)}
.sp-fold{margin-top:16px}
.sp-fold>summary{display:flex;align-items:center;gap:8px;min-height:48px;cursor:pointer;font-weight:640;list-style:none}
.sp-fold>summary::-webkit-details-marker{display:none}
.sp-fold>summary::before{content:'';width:8px;height:8px;margin:0 6px 0 3px;border:solid var(--soft);border-width:0 2px 2px 0;transform:rotate(-45deg)}
.sp-fold[open]>summary::before{transform:rotate(45deg)}
.sp-meta{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:0 12px;margin-bottom:6px;font-size:14px;color:var(--soft)}
.sp-note{margin:0 0 14px;padding:12px 14px;border-radius:12px;background:var(--warnbg);color:var(--warn);font-size:15px}
.sp-note .sp-btn{margin-top:10px}
.sp-grid{display:grid;gap:14px;grid-template-columns:minmax(0,1fr)}
#spaces .sp-grid.is-one{grid-template-columns:minmax(0,1fr)}
.sp-scroll{position:relative;overflow-x:auto}
.sp-card{min-width:0;padding:16px;border:1px solid var(--line);border-radius:14px;background:var(--card)}
.sp-card>h2{margin-bottom:12px;font-size:17px;font-weight:660;line-height:1.3}
.sp-card>h2.vh{margin:0}
.sp-soft,.sp-hint{color:var(--soft)}
.sp-hint{font-size:14px}
.sp-rows>li{display:flex;align-items:center;gap:4px;border-top:1px solid var(--line)}
.sp-rows>li:first-child{border-top:0}
.sp-row{flex:1;min-width:0;display:flex;align-items:center;gap:12px;min-height:52px;padding:8px 0;border:0;background:transparent;text-align:left}
.sp-row>span:last-child{min-width:0}
.sp-row b{display:block;font-weight:560}
.sp-row small{display:block;font-size:14px;color:var(--soft)}
.sp-tick{display:grid;place-items:center;flex:none;width:26px;height:26px;border:2px solid var(--edge);border-radius:8px}
#spaces .sp-tick svg{width:16px;height:16px;stroke-width:3;visibility:hidden}
[aria-checked=true]>.sp-tick{border-color:var(--ruby);background:var(--ruby);color:var(--card)}
#spaces [aria-checked=true]>.sp-tick svg{visibility:visible}
[aria-checked=true]>.sp-tick+span b{color:var(--soft);text-decoration:line-through}
.sp-big{font-size:38px;line-height:1.1;font-weight:720;letter-spacing:-.03em;font-variant-numeric:tabular-nums}
.sp-num{font-variant-numeric:tabular-nums}
.sp-bars{display:grid;gap:12px}
.sp-bars>li>div:first-child{display:flex;justify-content:space-between;gap:12px;font-size:15px}
.sp-bars>li>div:first-child>:last-child{flex:none;max-width:55%;font-weight:620;text-align:right}
.sp-bar{height:10px;margin-top:5px;border-radius:3px;background:var(--raise);overflow:hidden}
.sp-bar>i{display:block;height:100%;width:var(--w,0%);min-width:2px;border-radius:3px;background:var(--ruby)}
.sp-bar>i.is-neg{background:var(--soft)}
.sp-bar>i.is-zero{min-width:0;width:0}
.sp-done{height:14px;margin:10px 0 0;border-radius:7px}
.sp-board{position:relative;display:flex;gap:10px;margin:0 -16px;padding:0 16px 4px;overflow-x:auto;scroll-snap-type:x proximity;scroll-padding:0 16px;overscroll-behavior-x:contain}
.sp-col{flex:0 0 min(82%,280px);scroll-snap-align:start;padding:10px;border-radius:12px;background:var(--ground)}
.sp-col>h3{display:flex;justify-content:space-between;gap:8px;padding:2px 4px 8px;font-size:15px;font-weight:650}
.sp-col>h3>span{color:var(--soft);font-weight:560}
.sp-col>p{padding:8px 4px 10px;font-size:14px}
.sp-tile{padding:4px 12px 12px;border:1px solid var(--line);border-radius:10px;background:var(--card)}
.sp-tile+.sp-tile{margin-top:8px}
.sp-tile .sp-row{width:100%}
.sp-tile label{display:block;margin-bottom:4px;font-size:14px;color:var(--soft)}
.sp-notes>li{padding:4px 0 12px;border-top:1px solid var(--line)}
.sp-notes>li:first-child{border-top:0;padding-top:0}
.sp-notes p{white-space:pre-wrap;display:-webkit-box;-webkit-box-orient:vertical;-webkit-line-clamp:12;overflow:hidden}
.sp-count{display:grid;grid-template-columns:minmax(0,1fr) auto;align-items:center;gap:4px 12px;padding:10px 0;border-top:1px solid var(--line)}
.sp-count:first-child{border-top:0;padding-top:0}
.sp-step{display:flex;align-items:center;gap:4px}
.sp-step output{min-width:56px;padding:0 4px;text-align:center;font-size:22px;font-weight:700;font-variant-numeric:tabular-nums}
.sp-step .sp-icon{border:1px solid var(--edge);background:var(--card);font-size:22px}
.sp-count>.sp-pend{grid-column:1/-1;display:flex;flex-wrap:wrap;align-items:center;gap:8px;padding:8px 8px 8px 12px;border-radius:10px;background:var(--tint)}
.sp-pend>span{flex:1 1 100%}
.sp-pend>.sp-btn{flex:1}
.sp-quiz{display:grid;gap:14px}
.sp-quiz blockquote{margin:0;min-height:96px;display:grid;align-content:center;padding:16px;border-radius:12px;background:var(--ground);font-size:19px;font-weight:600;line-height:1.35}
.sp-quiz .sp-answer{padding:14px 16px;border-radius:12px;background:var(--tint);white-space:pre-wrap}
.sp-table{width:100%;border-collapse:collapse;font-size:15px}
.sp-table :is(th,td){padding:10px 12px 10px 0;border-top:1px solid var(--line);text-align:left;vertical-align:top;font-weight:400}
.sp-table thead th{border-top:0;padding-top:0;font-size:14px;font-weight:600;color:var(--soft)}
.sp-table .sp-num{text-align:right}
.sp-table .sp-link{padding:0;min-height:44px}
@media (max-width:699px){
.sp-table,.sp-table tbody,.sp-table tr,.sp-table td,.sp-table tbody th{display:block}
.sp-table thead{position:absolute;width:1px;height:1px;overflow:hidden;clip-path:inset(50%)}
.sp-table tr{padding:6px 0 10px;border-top:1px solid var(--line)}
.sp-table tbody tr:first-child{border-top:0;padding-top:0}
.sp-table :is(td,tbody th){padding:3px 0;border:0}
.sp-table td{display:flex;justify-content:space-between;gap:16px}
.sp-table td::before{content:attr(data-label);flex:0 1 auto;max-width:45%;color:var(--soft)}
.sp-table td>*{text-align:right;min-width:0}
.sp-table td.is-empty{display:none}
}
.sp-dock{position:fixed;inset:auto 0 0;z-index:3;padding:10px max(16px,env(safe-area-inset-right)) calc(10px + env(safe-area-inset-bottom)) max(16px,env(safe-area-inset-left));border-top:1px solid var(--line);background:var(--ground)}
.sp-dock .sp-btn{display:flex;max-width:440px;margin:0 auto}
.sp-wall{display:grid;align-content:center;justify-items:start;gap:12px;max-width:440px;min-height:72dvh;margin:0 auto}
.sp-wall h1{font-size:26px;line-height:1.2;font-weight:720;letter-spacing:-.02em}
.sp-empty{padding:20px 0 4px}
.sp-empty h2{font-size:20px;font-weight:680;margin-bottom:6px}
.sp-toast{position:fixed;left:16px;right:16px;bottom:calc(84px + env(safe-area-inset-bottom));z-index:4;display:grid;justify-items:center;pointer-events:none}
.sp-toast>p{padding:11px 18px;border-radius:10px;background:var(--fill);color:var(--on);font-weight:600}
.sp-sheet{position:fixed;inset:auto 0 var(--kb);width:100%;max-width:600px;height:auto;max-height:calc(var(--vvh) - 28px);margin:0 auto;padding:0;border:0;border-radius:18px 18px 0 0;background:var(--card);color:var(--ink);overflow:hidden}
.sp-sheet[open]{display:flex;flex-direction:column}
.sp-sheet::backdrop{background:var(--shade)}
.sp-stage{display:flex;flex-direction:column;min-height:0;flex:1}
.sp-head{display:flex;align-items:center;gap:8px;padding:10px 10px 6px 18px}
.sp-head h2{flex:1;font-size:20px;font-weight:690;line-height:1.25;letter-spacing:-.01em}
.sp-body{position:relative;flex:1;min-height:0;overflow-y:auto;overscroll-behavior:contain;padding:6px 18px 18px;display:grid;align-content:start;gap:16px}
.sp-foot{display:grid;gap:8px;padding:12px 18px calc(12px + env(safe-area-inset-bottom));border-top:1px solid var(--line)}
.sp-foot.is-pair{grid-template-columns:auto minmax(0,1fr)}
.sp-foot>p{grid-column:1/-1}
.sp-field>label,.sp-field>legend,.sp-lab{display:block;margin-bottom:6px;font-weight:600}
.sp-in{display:block;width:100%;min-height:48px;padding:11px 12px;border:1px solid var(--edge);border-radius:10px;background:var(--card);appearance:none;-webkit-appearance:none}
textarea.sp-in{min-height:112px;resize:vertical;line-height:1.45}
textarea.sp-in.is-code{min-height:200px;font-family:ui-monospace,Menlo,monospace;font-size:16px}
select.sp-in{padding-right:36px;background-image:linear-gradient(45deg,transparent 50%,currentColor 50%),linear-gradient(-45deg,transparent 50%,currentColor 50%);background-position:right 18px center,right 12px center;background-size:6px 6px;background-repeat:no-repeat}
.sp-in[aria-invalid=true]{border-color:var(--bad);box-shadow:inset 0 0 0 1px var(--bad)}
.sp-pair{display:flex;gap:8px}
.sp-pair>.sp-in{flex:1;min-width:0}
.sp-check{display:flex;align-items:center;gap:12px;min-height:48px;font-weight:600;cursor:pointer}
.sp-check input{flex:none;width:24px;height:24px;accent-color:var(--ruby)}
.sp-err{color:var(--bad);font-size:15px;font-weight:560}
.sp-field>.sp-err{margin-top:6px}
.sp-chips{display:flex;flex-wrap:wrap;gap:8px}
.sp-chips .sp-btn{font-weight:560}
#spaces .sp-chips [aria-pressed=true]{border-color:var(--fill);background:var(--fill);color:var(--on)}
.sp-said{white-space:pre-wrap;overflow-wrap:anywhere;unicode-bidi:plaintext}
.sp-facts>div{padding:10px 0;border-top:1px solid var(--line)}
.sp-facts>div:first-child{border-top:0;padding-top:0}
.sp-facts dt{font-size:14px;color:var(--soft)}
.sp-facts dd{white-space:pre-wrap}
.sp-facts del{display:block;color:var(--soft)}
.sp-facts ins{display:block;text-decoration:none;font-weight:620}
.sp-raw{margin:0;padding:12px;border-radius:10px;background:var(--ground);white-space:pre-wrap;font:13px/1.5 ui-monospace,Menlo,monospace}
.sp-menu>li+li{border-top:1px solid var(--line)}
.sp-menu .sp-row{width:100%;min-height:58px}
.sp-ask{margin:2px 0 10px}
.sp-ask>label{display:block;margin-bottom:6px;font-weight:600}
.sp-ask .sp-err{margin-top:6px}
.sp-page.is-news{max-width:720px;padding-bottom:calc(112px + env(safe-area-inset-bottom))}
.sp-page.is-news .sp-top{gap:0;margin:0 -16px;padding:calc(4px + env(safe-area-inset-top)) 6px 0}
.sp-page.is-news .sp-top h1{padding-left:2px;font-size:22px;font-weight:740;letter-spacing:-.02em;-webkit-line-clamp:1}
#spaces .sp-icon[aria-expanded=true]{background:var(--raise)}
#spaces .sp-icon[aria-disabled=true].is-busy{opacity:1;color:var(--ruby)}
.sp-line{min-height:18px;font-size:13px;line-height:18px;color:var(--soft)}
.sp-line b{color:var(--ink);font-weight:650}
.sp-find{display:grid;padding:6px 0 2px}
.sp-find .sp-in{min-height:44px;padding:8px 12px}
.sp-find .sp-in::-webkit-search-cancel-button{-webkit-appearance:auto}
.sp-tabs{display:flex;align-items:center;margin:0 -10px 0 -8px;border-bottom:1px solid var(--line)}
.sp-filter{position:relative;flex:1;min-width:0;display:flex;overflow-x:auto;overscroll-behavior-x:contain;scrollbar-width:none}
.sp-filter::-webkit-scrollbar{display:none}
.sp-filter button{flex:none;min-width:44px;min-height:44px;padding:0 9px;border:0;border-bottom:2px solid transparent;background:transparent;font-size:15px;font-weight:600}
#spaces .sp-filter button{color:var(--soft)}
#spaces .sp-filter button:focus-visible{outline-offset:-3px}
#spaces .sp-filter [aria-pressed=true]{border-color:var(--ruby);color:var(--ink)}
.is-news .sp-note{margin:8px 0;padding:8px 12px;font-size:14px}
.is-news .sp-note .sp-btn{margin-top:6px}
.sp-story{display:grid;grid-template-columns:minmax(0,1fr) 76px;gap:0 12px;padding:12px 0 6px;border-top:1px solid var(--line)}
.sp-stories>li:first-child>.sp-story{border-top:0}
.sp-side{display:grid;align-content:start;justify-items:end}
.sp-side .sp-icon{margin-right:-10px}
.sp-pic{display:block;width:76px;height:76px;border-radius:8px;background:var(--raise);overflow:hidden}
.sp-pic>img{display:block;width:100%;height:100%;object-fit:cover}
.sp-kick{display:flex;flex-wrap:wrap;gap:0 8px;font-size:13px;line-height:18px;color:var(--soft)}
.sp-kick>b{color:var(--ruby);font-weight:680}
.sp-story h2{margin:2px 0 3px;font-size:17px;line-height:1.25;font-weight:660;letter-spacing:-.01em}
.is-news a{color:var(--ink);text-decoration:none}
.is-news :is(h2,h3)>a{display:block}
.is-news :is(h2,h3)>a:active{color:var(--ruby)}
.sp-story .sp-sum{font-size:14px;line-height:1.4;color:var(--soft);display:-webkit-box;-webkit-box-orient:vertical;-webkit-line-clamp:2;overflow:hidden}
.sp-story.is-lead{grid-template-columns:minmax(0,1fr) 116px;padding-bottom:10px}
.sp-story.is-lead .sp-pic{width:116px;height:116px;border-radius:10px}
.sp-story.is-lead h2{margin:3px 0 5px;font-size:23px;line-height:1.15;font-weight:740;letter-spacing:-.022em}
.sp-story.is-lead .sp-sum{font-size:15px;-webkit-line-clamp:3}
#spaces .sp-story [aria-pressed=true] svg{color:var(--ruby);fill:currentColor}
.sp-why{font-size:14px;line-height:1.4}
.sp-why b{color:var(--ruby);font-weight:680}
.sp-story .sp-why{margin-top:5px}
.sp-mine{margin-bottom:2px;padding:10px 12px;border-radius:10px;background:var(--tint)}
.sp-mine>h2,.sp-mine h3{font-weight:680;letter-spacing:-.005em}
.sp-mine>h2{margin-bottom:4px;font-size:14px;line-height:1.3;color:var(--ruby)}
.sp-mine h3{padding:4px 0 1px;font-size:16px;line-height:1.28}
.sp-mine .sp-hint{margin-top:4px;font-size:13px;line-height:1.35}
.sp-mine .sp-fold{margin:0}
.sp-mine .sp-fold>summary{min-height:44px;font-size:14px}
.sp-mine .sp-fold li+li{margin-top:6px}
.sp-mine.is-row{display:flex;align-items:center;gap:12px;padding:4px 12px;font-size:14px;line-height:1.35}
.sp-mine.is-row>p{flex:1}
.sp-start{padding:20px 0 8px}
.sp-start h2{margin-bottom:4px;font-size:21px;font-weight:720;letter-spacing:-.015em}
.sp-start .sp-hint{margin-top:10px}
.sp-tools{display:flex;flex-wrap:wrap;gap:8px;margin-top:12px}
.sp-tail{display:flex;align-items:center;gap:12px;margin-top:8px;border-top:1px solid var(--line);font-size:14px}
.sp-tail>p{flex:1}
.sp-tail b{font-weight:650}
.is-news .sp-fold{margin-top:0;border-top:1px solid var(--line)}
.is-news .sp-mine .sp-fold{border:0}
.sp-keep{display:grid;gap:10px;padding-bottom:12px;font-size:15px}
.sp-brief{display:grid;gap:4px;padding-bottom:10px;font-size:15px}
#spaces svg.sp-art{display:block;width:100%;height:100%;stroke:none;background:var(--a0)}
.sp-art.is-turned{transform:scaleX(-1)}
#spaces .sp-art .a1{fill:var(--a1)}#spaces .sp-art .a2{fill:var(--a2)}#spaces .sp-art .a3{fill:var(--a3)}#spaces .sp-art .a4{fill:var(--a4)}
#spaces .sp-art .al{fill:none;stroke:var(--a3);stroke-width:2.5}
.sp-art{--a0:#dde4f8;--a1:#c6d1f3;--a2:#5f78d4;--a3:#2d3f8c;--a4:#ad1440}
.sp-art.is-startups{--a0:#deeede;--a1:#c5e0c7;--a2:#4f9a62;--a3:#28573a;--a4:#c98a3c}
.sp-art.is-tech{--a0:#e6e3f0;--a1:#d1cce4;--a2:#6a6490;--a3:#3a3659;--a4:#e0a03a}
.sp-art.is-gadgets{--a0:#fae4d9;--a1:#f5cdb9;--a2:#e07a52;--a3:#3c3f4d;--a4:#2b7f86}
.sp-art.is-funding{--a0:#f6ebca;--a1:#eddb9f;--a2:#d9a520;--a3:#6b4d0c;--a4:#2c7a52}
@media (prefers-color-scheme:dark){
.sp-art{--a0:#222b4b;--a1:#2e3a63;--a2:#6f88e4;--a3:#c3cff8;--a4:#ff7596}
.sp-art.is-startups{--a0:#1b3023;--a1:#264331;--a2:#5cad72;--a3:#b9e0c3;--a4:#e0a558}
.sp-art.is-tech{--a0:#29263c;--a1:#373351;--a2:#8f88bd;--a3:#d5d0ee;--a4:#eab055}
.sp-art.is-gadgets{--a0:#3c241a;--a1:#543326;--a2:#e58a64;--a3:#f2d9cd;--a4:#5cb7be}
.sp-art.is-funding{--a0:#352b12;--a1:#4b3d19;--a2:#dcae38;--a3:#f2dfa5;--a4:#5db586}
}
@media (max-width:339px){.sp-story.is-lead{grid-template-columns:minmax(0,1fr) 84px}.sp-story.is-lead .sp-pic{width:84px;height:84px}}
@media (min-width:700px){.sp-toast{bottom:92px}.sp-sheet{bottom:max(var(--kb),24px);border-radius:18px}}
@media (min-width:900px){.sp-grid{grid-template-columns:repeat(2,minmax(0,1fr))}.sp-grid>.is-full{grid-column:1/-1}}
@media (hover:hover){.is-news :is(h2,h3)>a:hover{text-decoration:underline;text-decoration-thickness:2px;text-underline-offset:3px;text-decoration-color:var(--ruby)}.sp-btn:hover,.sp-icon:hover,.sp-item:hover{background:var(--raise)}#spaces .sp-btn.is-main:hover{background:var(--fill);opacity:.9}}
@media (prefers-reduced-motion:no-preference){.sp-sheet[open]{animation:sp-up .18s ease-out}@keyframes sp-up{from{transform:translateY(24px)}}.is-busy svg{animation:sp-turn 1.2s linear infinite}@keyframes sp-turn{to{transform:rotate(360deg)}}}
@media (forced-colors:active){.sp-bar>i{background:Highlight}.sp-tick,.sp-seg button[aria-pressed=true]{border:2px solid}}
`

  // ---- Small DOM helpers. Strings always become text nodes ----
  const PATHS = { back: 'M15 5l-7 7 7 7', go: 'M9 5l7 7-7 7', plus: 'M12 5v14M5 12h14', minus: 'M5 12h14', close: 'M6 6l12 12M18 6L6 18', check: 'M5 12.5l4.5 4.5L19 7.5',
    more: 'M5 12h.01M12 12h.01M19 12h.01', save: 'M7 4h10v16l-5-4-5 4z', pin: 'M8 4h8l-1.5 6 3 3.5h-11l3-3.5zM12 13.500v6.500', edit: 'M4 20l1-4L16.500 4.500l3 3L8 19z',
    find: 'M10.500 4a6.500 6.500 0 1 0 0 13a6.500 6.500 0 1 0 0-13M15.500 15.500L20 20', again: 'M19.500 12a7.500 7.500 0 1 1-2.300-5.400M20 3.500V8h-4.500', tune: 'M4 8h9M19 8h1M4 16h1M11 16h9M16 5.500a2.500 2.500 0 1 0 0 5a2.500 2.500 0 1 0 0-5M8 13.500a2.500 2.500 0 1 0 0 5a2.500 2.500 0 1 0 0-5' }
  function svg(box, cls, ...kids) {
    const s = document.createElementNS('http://www.w3.org/2000/svg', 'svg')
    s.setAttribute('viewBox', box)
    s.setAttribute('aria-hidden', 'true')
    if (cls) s.setAttribute('class', cls)
    s.append(...kids)
    return s
  }
  function shape(d, cls) {
    const p = document.createElementNS('http://www.w3.org/2000/svg', 'path')
    p.setAttribute('d', d)
    if (cls) p.setAttribute('class', cls)
    return p
  }
  const icon = (name, cls) => svg('0 0 24 24', cls, shape(PATHS[name]))
  // Ruby's own small picture for each topic, for a story that came without a photo. Every shape is [class, path].
  const ring = (x, y, r) => `M${x - r} ${y}a${r} ${r} 0 1 0 ${2 * r} 0a${r} ${r} 0 1 0 ${-2 * r} 0`
  const ART = {
    ai: [['al', 'M20 50L35 35L54 47M35 35L28 15M35 35L56 20'], ['a2', ring(20, 50, 6) + ring(54, 47, 5)], ['a3', ring(28, 15, 4) + ring(56, 20, 6)], ['a4', ring(35, 35, 9)]],
    startups: [['a4', 'M18 54h36l-4 12H22z'], ['al', 'M36 54V30'], ['a2', 'M36 42C20 42 14 31 14 21C29 21 36 30 36 42z'], ['a3', 'M36 33C36 19 46 11 60 11C60 25 51 33 36 33z']],
    tech: [['al', 'M28 8v56M36 8v56M44 8v56M8 28h56M8 36h56M8 44h56'], ['a3', 'M22 17h28a5 5 0 0 1 5 5v28a5 5 0 0 1-5 5H22a5 5 0 0 1-5-5V22a5 5 0 0 1 5-5z'], ['a2', 'M27 25h18a2 2 0 0 1 2 2v18a2 2 0 0 1-2 2H27a2 2 0 0 1-2-2V27a2 2 0 0 1 2-2z'], ['a4', 'M32 31h8v10h-8z']],
    gadgets: [['a3', 'M19 9h20a5 5 0 0 1 5 5v44a5 5 0 0 1-5 5H19a5 5 0 0 1-5-5V14a5 5 0 0 1 5-5z'], ['a2', 'M18 15h22v38H18z'], ['a1', 'M18 41l8-9l6 6l8-10v25H18z'], ['a3', 'M45 28h12l2 8v14l-2 8H45l-2-8V36z'], ['a4', ring(51, 43, 10)]],
    funding: [['a3', 'M12 46h10v16H12zM27 38h10v24H27zM42 29h10v33H42z'], ['al', 'M11 34L27 22L37 27L56 11M46 10h11v11'], ['a2', ring(52, 52, 12)], ['a4', ring(52, 52, 6)]]
  }
  function artwork(x) {
    const n = parseInt(x.id.slice(-2), 16)   // a little variety, the same every time
    const design = x.category !== 'ai' ? x.category : /chip|gpu|processor|silicon/i.test(x.title) ? 'tech'
      : /phone|mobile|android|iphone/i.test(x.title) ? 'gadgets' : /invest|funding|billion/i.test(x.title) ? 'funding'
        : /founder|startup/i.test(x.title) ? 'startups' : ['ai', 'tech', 'ai', 'gadgets'][n % 4]
    return svg('0 0 72 72', `sp-art is-${x.category}${n % 2 ? ' is-turned' : ''}`, shape(ring([16, 54, 36][n % 3], [52, 18, 60][n % 3], 30), 'a1'), ...ART[design].map(([cls, d]) => shape(d, cls)))
  }
  function h(tag, props, ...kids) {
    const el = document.createElement(tag)
    for (const [k, v] of Object.entries(props || {})) {
      if (v === undefined || v === null || v === false) continue
      if (typeof v === 'function') el.addEventListener(k, v)
      else if (k === 'value') el.value = v
      else el.setAttribute(k, v === true ? '' : String(v))
    }
    for (const kid of kids.flat(Infinity)) if (kid !== null && kid !== undefined && kid !== false) el.append(kid)
    return el
  }
  // Text someone wrote: isolated, so a right-to-left title cannot reorder the words around it.
  const own = (s) => h('bdi', null, String(s))
  const btn = (label, click, props) => h('button', { type: 'button', class: 'sp-btn', click, ...props }, label)
  let ids = 0
  const uid = () => `sp-${++ids}`

  // ---- Requests ----
  class Fail extends Error { constructor(kind, code) { super(kind); this.kind = kind; this.code = code || '' } }
  const CODES = [
    ['applied', /^already_applied$/], ['unavailable', /^(needs_spaces|spaces_unpinned)$/], ['broken', /^(store_corrupt|storage_error|unsafe_(path|storage)|unsupported_store|no_workspace|internal)$/],
    ['signed_out', /signed_?out|unauthenticated|session_expired|login/], ['expired', /expired|token|consumed|replay|intent|^cancelled$|^new_event_required$/], ['stale', /stale|conflict|revision|rev_/],
    ['off', /disabled|not_enabled|(^|_)off$/], ['hold', /hold|held|paused|stopped/], ['denied', /denied|forbidden|unauthorized|unverified|owner|enrol|caller|profile|origin|actor|identity|_context$|not_allowed$/],
    ['missing', /not_found|missing|gone|unknown_(space|row|id)/], ['limit', /limit|too_|large|full/], ['busy', /busy|locked|rate_/],
    ['unavailable', /unavailable|mismatch|contract/], ['invalid', /invalid|unsupported|ambiguous|malformed|bad_|unsafe|secret|needs_|data_loss|would_lose_data|no_change|nothing_to_undo|private_content/]
  ]
  function classify(status, code) {
    if (status === 401) return 'signed_out'
    if (status === 403) return 'denied'
    const kind = (CODES.find(([, re]) => re.test(code)) || [])[0]
    // A code this page does not know is a plain refusal. It is never passed off as a change made on another device.
    return kind || { 404: 'unavailable', 413: 'limit', 423: 'busy', 429: 'busy' }[status] || (status >= 500 ? 'unavailable' : 'refused')
  }
  // Refusals that say what to do about them. Each is followed by "Nothing was saved."
  const WHY = {
    data_loss: 'This would lose details already saved in this space.', would_lose_data: 'This would lose details already saved in this space.',
    nothing_to_undo: 'There is no change left to undo.', no_change: 'This would not change anything.',
    archived: 'This space is archived. Restore it before changing it.', not_archived: 'This space is not archived.',
    needs_fields: 'Say what each entry should hold, for example “books with title, author and date read”.',
    needs_options: 'List the choices for that field, for example “stage (New, Talking, Won)”.',
    invalid_interests: 'Use up to 8 short topic names, 2–48 characters each, without links, commands or private keys.',
    secret: 'This looks like it holds a password or key, which Spaces does not keep.',
    private_content: 'The wording of this layout holds an email address or a phone or account number. Rename that part first.',
    row_limit: 'This space already has the most it can hold, 2,000 entries.', space_limit: 'You already have the most there can be, 50 spaces, counting archived ones.',
    storage_full: 'The computer that runs Ruby is out of storage.'
  }
  const misled = () => !/^\/mobile\/?$/.test(location.pathname) && new URLSearchParams(location.search).has('profile')
  // The older server picks a profile from ?profile=. Carry that one value so the request reaches the profile this page
  // came from. A dashboard address with one in it never gets this far.
  function carried() {
    const profile = new URLSearchParams(location.search).get('profile')
    return profile && PROFILE.test(profile) ? `?profile=${profile}` : ''
  }
  function endpoint() {
    const path = location.pathname.replace(/\/mobile\/?$/, '/request')
    if (path === location.pathname) throw new Fail('unavailable', 'page_address')
    if (misled()) throw new Fail('address')
    return path + carried()
  }
  const plain = (x) => !!x && typeof x === 'object' && !Array.isArray(x)
  // Every request goes through here, so a refusal of access clears the page whoever asked, even for an answer nobody
  // waits for any more. Only the first refusal of a batch counts: a late one must not undo a later "Try again".
  async function api(request) {
    const mine = epoch
    try { return await send(request) } catch (e) {
      if (WALLS.has(e.kind) && mine === epoch) wall(e, request)
      throw e
    }
  }
  async function send(request) {
    const url = endpoint()
    const ctl = new AbortController()
    const timer = setTimeout(() => ctl.abort(), TIMEOUT_MS)
    let res, text
    try {
      // referrerPolicy is explicit: under a no-referrer page the browser would send "Origin: null" and be refused.
      res = await fetch(url, { method: 'POST', mode: 'same-origin', credentials: 'same-origin', cache: 'no-store', redirect: 'manual', referrerPolicy: 'same-origin',
        headers: { 'Content-Type': 'application/json', Accept: 'application/json' }, body: JSON.stringify(request), signal: ctl.signal })
      if (res.type === 'opaqueredirect') throw new Fail('signed_out')
      // These two statuses are the whole answer. The page is cleared now, not when (or if) their body arrives.
      if (res.status === 401 || res.status === 403) { ctl.abort(); throw new Fail(classify(res.status)) }
      text = await res.text()
    } catch (e) {
      throw e instanceof Fail ? e : new Fail('offline')
    } finally { clearTimeout(timer) }
    let body = null
    try { body = JSON.parse(text) } catch { /* handled below: only the status is trusted */ }
    if (plain(body) && body.ok === true && res.ok) return body
    const code = plain(body) && typeof body.code === 'string' && /^[a-z0-9_:.-]{1,64}$/i.test(body.code) ? body.code : ''
    if (res.ok && !(plain(body) && body.ok === false)) throw new Fail('bad')
    throw new Fail(classify(res.status, code), code)
  }

  function readSpace(r, id) {
    const s = r.space
    if (!plain(s) || s.id !== id || !Number.isInteger(s.rev) || !plain(s.definition)) throw new Fail('bad')
    if (s.definition.schema !== SCHEMA) throw new Fail('newer')
    const okList = (a, f) => Array.isArray(a) && a.every(f)
    if (!okList(s.definition.fields, (f) => plain(f) && typeof f.key === 'string') || !okList(s.definition.widgets, plain) || !okList(s.rows, (x) => plain(x) && plain(x.values))) throw new Fail('bad')
    return { ...s, total: Number.isInteger(s.total) ? s.total : s.rows.length }
  }
  // Ruby reads the live section again for every answer, so the newest one replaces what is on screen right away, whoever
  // asked. A revocation advances rev even when an earlier request finishes its grant check last.
  // For changes within one revision, use request order. Never cross a denial or navigation boundary.
  let asked = 0
  let live = { n: 0 }
  async function showSpace(id, offset) {
    const n = ++asked, access = epoch, view = S.view
    const space = readSpace(await api(offset ? { op: 'show', id, offset } : { op: 'show', id }), id)
    if (access !== epoch || view !== S.view) throw new Fail('superseded')
    if (S.view.id === id && (live.id !== id || space.rev > live.rev || (space.rev === live.rev && n > live.n))) {
      live = { n, id, rev: space.rev, projection: space.projection }
      const items = (p) => plain(p) ? JSON.stringify([p.source, p.items]) : ''
      if (S.space && S.space.id === id && items(S.space.projection) !== items(live.projection)) { S.space = { ...S.space, projection: live.projection }; render() }
    }
    return space
  }
  // Put a space that was just read on the page. Counters that were waiting for their saved value have it now.
  function adopt(space) {
    S.space = live.id === space.id && live.rev >= space.rev ? { ...space, projection: live.projection } : space
    S.ui.sent = {}
  }
  // The whole space. Totals and charts need every row, and rows come 50 at a time; a revision change starts over.
  async function fetchSpace(id, alive, first) {
    for (let tries = 0; tries < 3; tries++) {
      const space = await showSpace(id)
      let moved = false
      if (space.rows.length < space.total && first && alive()) first({ ...space, loading: true })
      while (space.rows.length < space.total && !moved) {
        if (!alive()) return null
        let page
        try { page = await showSpace(id, space.rows.length) } catch (e) {
          if (WALLS.has(e.kind) || e.kind === 'missing') throw e
          return { ...space, partial: true }
        }
        moved = page.rev !== space.rev || page.total !== space.total
        if (moved) break
        if (!page.rows.length) return { ...space, partial: true }
        space.rows = space.rows.concat(page.rows)
      }
      if (!moved) return space
    }
    throw new Fail('busy')
  }

  // ---- Values ----
  const isNum = (v) => typeof v === 'number' && Number.isFinite(v)
  const isBlank = (v) => v === null || v === undefined || v === ''
  function centsText(v) {
    const n = String(Math.abs(v)).padStart(3, '0')
    return `${v < 0 ? '-' : ''}${n.slice(0, -2)}.${n.slice(-2)}`
  }
  function showMoney(v) {
    if (!Number.isSafeInteger(v)) return String(v)
    const n = Math.abs(v)
    const sep = (1.5).toLocaleString().replace(/[\d\u0660-\u0669\u06f0-\u06f9]/g, '') || '.'
    return `${v < 0 ? '\u2212' : ''}${Math.floor(n / 100).toLocaleString()}${sep}${(n % 100).toLocaleString(undefined, { minimumIntegerDigits: 2 })}`
  }
  const isoDay = (s) => { const m = /^(\d{4})-(\d\d)-(\d\d)$/.exec(s); return m ? new Date(+m[1], +m[2] - 1, +m[3]) : null }
  function show(field, v) {
    if (field.type === 'bool') return v === true ? 'Yes' : 'No'
    if (isBlank(v)) return 'Not set'
    if (field.type === 'money' && isNum(v)) return showMoney(v)
    if (field.type === 'number' && isNum(v)) return v.toLocaleString(undefined, { maximumFractionDigits: 10 })
    const d = field.type === 'date' && isoDay(String(v))
    return d ? d.toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' }) : String(v)
  }
  const when = (sec) => isNum(sec) && sec > 0 ? new Date(sec * 1000).toLocaleString(undefined, { day: 'numeric', month: 'short', hour: 'numeric', minute: '2-digit' }) : ''
  const labelOf = (f) => typeof f.label === 'string' && f.label ? f.label : f.key
  const fieldOf = (def, key) => def.fields.find((f) => f.key === key)
  const nameField = (def) => def.fields.find((f) => f.type === 'text') || def.fields[0]
  function rowName(def, row) {
    const all = [nameField(def), ...def.fields.filter((f) => f.type !== 'bool')]
    const f = all.find((x) => x && !isBlank(row.values[x.key]))
    const s = f ? show(f, row.values[f.key]) : ''
    return s ? (s.length > 120 ? `${s.slice(0, 119)}…` : s) : 'Untitled entry'
  }
  const sum = (list) => { const t = list.reduce((a, b) => a + b, 0); return Number.isInteger(t) && !Number.isSafeInteger(t) ? null : Number(t.toPrecision(15)) }

  // What someone typed for a number or an amount. Money goes text -> whole cents without floating point.
  function parseNumber(text, money) {
    const s = text.normalize('NFKC').replace(/[\u2212\u2013]/g, '-').replace(/\s/g, '')
    if (money) {
      const m = /^([+-]?)(\d+)(?:[.,](\d{1,2}))?$/.exec(s)
      const n = m ? Number(m[2] + (m[3] || '').padEnd(2, '0')) : NaN
      if (!Number.isSafeInteger(n)) return { error: 'Enter an amount like 1234.50, with no currency sign or thousands separator.' }
      return { value: m[1] === '-' && n ? -n : n }
    }
    const n = /^[+-]?(\d+([.,]\d*)?|[.,]\d+)(e[+-]?\d+)?$/i.test(s) && !/^[+-]?[1-9]\d{0,2},\d{3}$/.test(s) ? Number(s.replace(',', '.')) : NaN
    if (!Number.isFinite(n) || Math.abs(n) > Number.MAX_SAFE_INTEGER) return { error: 'Enter a number like 12 or 1234.5, with no thousands separator.' }
    return { value: n }
  }

  // ---- State. In memory only ----
  const WALLS = new Set(['signed_out', 'off', 'hold', 'denied'])
  const S = { view: { v: 'list' }, archived: false, spaces: null, space: null, wall: null, notice: null, ui: {}, words: '' }
  let seq = 0
  let epoch = 0   // how many times access was lost
  let root, page, toastBox, dialog
  let waiting = null   // one request to open once its page has loaded: { ticket } from chat, { news } from #tech-news, or { review } of a space
  let writing = null   // the news change on its way to Ruby
  const alive = (n) => () => n === seq

  const MESSAGES = {
    signed_out: ['You’re signed out', 'Sign in to Hermes again, then reload this page.'],
    off: ['Spaces is turned off', 'It can be turned on from the computer that runs Ruby.'],
    hold: ['Ruby is on hold', 'Spaces stay closed until the hold is lifted on the computer that runs Ruby.'],
    denied: ['This sign-in can’t open Spaces', 'Your spaces stay private until this sign-in is approved on the computer that runs Ruby.'],
    offline: ['No connection', 'Check your connection, then try again.'],
    unavailable: ['Spaces isn’t available', 'Ruby did not answer this page. Try again in a moment.'],
    busy: ['Ruby is busy', 'Something else is changing this space. Try again in a moment.'],
    address: ['This link can’t be used here', 'It names a Hermes profile, so nothing was opened or sent. Open your usual Spaces address instead, or ask Ruby for a new link in chat.'],
    newer: ['This space needs a newer page', 'It was made with a newer version of Ruby. Update Ruby Controls to open it here.'],
    missing: ['This space is gone', 'It may have been removed on another device.'],
    broken: ['Ruby can’t open its saved spaces', 'Check Ruby on the computer that runs it.'],
    bad: ['Ruby sent something unexpected', 'Nothing was changed. Try again.']
  }
  const message = (e) => MESSAGES[e.kind] || MESSAGES.bad
  const reference = (e) => e.code ? h('p', { class: 'sp-hint' }, `Reference: ${e.code}`) : null

  function toast(text) {
    clearTimeout(toast.timer)
    toastBox.replaceChildren(h('p', null, text))
    toast.timer = setTimeout(() => toastBox.replaceChildren(), 5000)
  }

  // Drop everything private, typed words included: an edited form also shows the saved entry it came from.
  function wall(e, request) {
    epoch += 1
    seq += 1
    const open = sheet
    const work = open && open.stages.some((s) => s.main || s.waiting)
    // A refused confirm saved nothing. One whose answer is lost, or still on its way, may have.
    const own = request.op === 'confirm' || request === writing
    const unsure = open && (open.saving && !own || open.unsure || open.stages.some((s) => s.check)) || !!writing && !own || !!(S.ui.news && S.ui.news.lost)
    e.left = !work && !unsure ? '' : unsure ? 'Your last change may or may not have been saved. Check it once you can open Spaces again.' : 'What you had open was closed to keep it private. Nothing in it was saved.'
    Object.assign(S, { spaces: null, space: null, notice: null, wall: e, ui: {}, words: '' })
    if (waiting && !waiting.news && (e.kind === 'hold' || waiting.review)) waiting = null   // a link from chat holds nothing private and is still unused
    live = { n: 0 }   // the epoch change fences every outstanding read
    toastBox.replaceChildren()
    if (open) { open.stages.forEach((s) => s.stop && s.stop()); closeSheet() }
    lastKey = null
    render()
  }

  // ---- Loading ----
  function failed(e, silent) {
    if (!(e instanceof Fail)) e = new Fail('bad')
    if (silent && e.kind !== 'missing') { S.notice = e; return render() }
    Object.assign(S, { wall: e, space: null, spaces: null, notice: null })
    render()
  }
  async function loadList(silent) {
    const n = ++seq
    S.wall = null
    if (!silent) { S.spaces = null; S.notice = null; render() }
    try {
      const r = await api(S.archived ? { op: 'list', archived: true } : { op: 'list' })
      if (n !== seq) return
      if (!Array.isArray(r.spaces) || !r.spaces.every((s) => plain(s) && typeof s.id === 'string')) throw new Fail('bad')
      Object.assign(S, { spaces: r.spaces.filter((s) => (s.archived === true) === S.archived), notice: null, wall: null })
      render()
      pump()
    } catch (e) { if (n === seq) failed(e, silent) }
  }
  async function loadSpace(id, silent) {
    const n = ++seq
    S.wall = null
    if (!silent) { S.space = null; S.notice = null; render() }
    try {
      const space = await fetchSpace(id, alive(n), silent ? null : (first) => { adopt(first); render() })
      if (n !== seq) return false
      adopt(space)
      Object.assign(S, { notice: space.partial ? new Fail('partial') : null, wall: null })
      render()
      if (newsFocus(space.definition) && !space.archived) readNews()
      pump()
      return true
    } catch (e) {
      if (n !== seq) return false
      // A bookmark kept with a space that is gone by now: back to the list, and Ruby looks for Tech News by name.
      if (e.kind === 'missing' && !silent && location.hash === NEWS_HASH) { S.archived = false; waiting = { news: true }; go({ v: 'list' }, 'replaceState') } else failed(e, silent)
      return false
    }
  }
  const load = (silent) => S.view.v === 'space' ? loadSpace(S.view.id, silent && !!S.space) : loadList(silent && !!S.spaces)
  function go(view, how) {
    live = { n: 0 }
    S.view = view.v === 'space' && typeof view.id === 'string' ? { v: 'space', id: view.id } : { v: 'list' }
    S.ui = {}
    toastBox.replaceChildren()
    if (how) history[how](how === 'pushState' ? { ...S.view, up: true } : S.view, '')
    load(false)
    scrollTo(0, 0)
    focusTitle()
  }
  const focusTitle = () => { const t = page.querySelector('h1'); if (t) t.focus({ preventScroll: true }) }

  // ---- Page ----
  const keyed = (k) => k ? [...page.querySelectorAll('[data-k]')].find((el) => el.dataset.k === k) : null
  function render() {
    const active = document.activeElement
    const had = active && page.contains(active) ? (active.dataset.k || 'title') : null
    const scrolls = [...page.querySelectorAll('.sp-board,.sp-filter')].map((b) => b.scrollLeft)
    page.className = 'sp-page'
    page.replaceChildren(...(S.wall ? wallView(S.wall) : S.view.v === 'space' ? spaceView(S.space) : listView()))
    page.querySelectorAll('.sp-board,.sp-filter').forEach((b, i) => { if (scrolls[i]) b.scrollLeft = scrolls[i] })
    if (had) { const el = keyed(had); if (el) el.focus({ preventScroll: true }); else focusTitle() }
    address()
  }
  // The address says #tech-news while that page is open, or while a link to it is still to be followed, so it can be
  // reloaded, bookmarked and shared. Every other page has none.
  const onNews = () => S.view.v === 'space' && !!S.space && !S.space.archived && !!newsFocus(S.space.definition)
  function address() {
    if (skipPop || S.view.v === 'space' && !S.space && !(waiting && waiting.news)) return   // not known yet
    const on = onNews() || !!(waiting && waiting.news)
    if (on !== (location.hash === NEWS_HASH)) history.replaceState(history.state, '', location.pathname + location.search + (on ? NEWS_HASH : ''))
  }
  const loading = (what) => h('p', { class: 'sp-soft', role: 'status' }, what)
  function wallView(e) {
    const [title, text] = message(e)
    const again = e.kind === 'signed_out' ? btn('Reload page', () => { if (waiting && waiting.ticket) history.replaceState(history.state, '', `#request=${waiting.ticket}`); location.reload() }, { class: 'sp-btn is-main' }) : btn('Try again', () => load(false), { class: 'sp-btn is-main' })
    return [h('main', { class: 'sp-wall' }, h('h1', { tabindex: '-1' }, title), h('p', { class: 'sp-soft' }, text), e.left ? h('p', null, e.left) : null, reference(e), again,
      S.view.v === 'space' && !WALLS.has(e.kind) ? h('button', { type: 'button', class: 'sp-link', click: () => go({ v: 'list' }, 'replaceState') }, 'All spaces') : null)]
  }
  function noticeView() {
    if (!S.notice) return null
    const text = S.notice.kind === 'partial' ? `Only ${S.space.rows.length} of ${S.space.total} entries loaded, so totals are incomplete.` : 'Could not refresh. This may be out of date.'
    return h('div', { class: 'sp-note', role: 'status' }, h('p', null, text), btn('Try again', () => load(true), { 'data-k': 'notice' }))
  }

  function shownToday(s) {
    const d = new Date().getDay()
    const weekend = d === 0 || d === 6
    return s.visibility === 'hidden' ? false : s.visibility === 'weekdays' ? !weekend : s.visibility === 'weekends' ? weekend : true
  }
  function listView() {
    const pick = (archived) => () => { if (S.archived === archived) return; S.archived = archived; loadList(false) }
    const seg = (label, archived) => h('button', { type: 'button', 'aria-pressed': String(S.archived === archived), 'data-k': `seg:${archived}`, click: pick(archived) }, label)
    const item = (s) => h('li', null, h('button', { type: 'button', class: 'sp-item', 'data-k': `space:${s.id}`, click: () => go({ v: 'space', id: s.id }, 'pushState') },
      s.pinned ? icon('pin', 'pin') : null,
      h('span', null, h('b', null, own(s.title)), s.pinned || s.visibility !== 'always' ? h('small', null, [s.pinned && 'Pinned', s.visibility !== 'always' && SHOWN[s.visibility]].filter(Boolean).join(', ')) : null), icon('go')))
    const list = (spaces) => h('ul', { class: 'sp-list' }, spaces.map(item))
    const out = [h('header', { class: 'sp-top is-home' }, h('h1', { tabindex: '-1' }, 'Spaces'), btn([icon('plus'), 'New space'], () => createSheet(), { class: 'sp-btn is-main', 'data-k': 'new' }))]
    const main = h('main', null, h('div', { class: 'sp-seg', role: 'group', 'aria-label': 'Which spaces' }, seg('Active', false), seg('Archived', true)), noticeView())
    if (!S.archived) main.prepend(askBar())
    if (S.spaces && !S.archived && !S.spaces.some((s) => s.title === NEWS_TITLE)) {
      S.ui.bar.after(h('button', { type: 'button', class: 'sp-link', 'data-k': 'ask:news', click: () => { typed = false; ask({ intent: { action: 'news' } }) } }, 'Make a tech news page'))
    }
    out.push(main)
    if (!S.spaces) { main.append(loading('Loading your spaces…')); return out }
    if (S.archived) {
      main.append(S.spaces.length ? list(S.spaces) : h('p', { class: 'sp-soft' }, 'No archived spaces.'))
      return out
    }
    if (!S.spaces.length) {
      main.append(h('section', { class: 'sp-empty' }, h('h2', null, 'Make your first space'),
        h('p', { class: 'sp-soft' }, 'Say what you want to keep track of and Ruby lays it out. Start from one of these or write your own.')),
      h('ul', { class: 'sp-list' }, EXAMPLES.map(([name, text]) => h('li', null, h('button', { type: 'button', class: 'sp-item', 'data-k': `example:${name}`, click: () => createSheet(text) }, h('span', null, h('b', null, name), h('small', null, text)), icon('go'))))))
      return out
    }
    const now = S.spaces.filter(shownToday).sort((a, b) => Number(b.pinned === true) - Number(a.pinned === true))
    const later = S.spaces.filter((s) => !shownToday(s))
    main.append(now.length ? list(now) : h('p', { class: 'sp-soft' }, 'Nothing is set to show today.'))
    if (later.length) main.append(fold('later', `Not shown today (${later.length})`, () => list(later), !now.length))
    return out
  }
  // A disclosure that stays as the person left it when the page is drawn again.
  function fold(key, title, body, open) {
    const is = S.ui[`fold:${key}`] ?? !!open
    return h('details', { class: 'sp-fold', open: is, toggle: (e) => { S.ui[`fold:${key}`] = e.target.open } }, h('summary', { 'data-k': `fold:${key}` }, title), body())
  }

  function spaceView(space) {
    const back = h('button', { type: 'button', class: 'sp-icon', 'aria-label': 'All spaces', 'data-k': 'back', click: () => go({ v: 'list' }, 'replaceState') }, icon('back'))
    if (!space) return [h('header', { class: 'sp-top' }, back, h('h1', { tabindex: '-1' }, 'Space')), h('main', null, loading('Loading this space…'))]
    const def = space.definition
    const news = newsFocus(def)
    if (news && !space.archived) page.className = 'sp-page is-news'
    const top = h('header', { class: 'sp-top' }, back, h('h1', { tabindex: '-1' }, own(space.title)), news && !space.archived ? newsTools() : null,
      h('button', { type: 'button', class: 'sp-icon', 'aria-label': 'Space options', 'data-k': 'options', click: optionsSheet }, icon('more')))
    const stamp = when(space.updated)
    const main = h('main', null, news ? null : h('div', { class: 'sp-meta' }, h('span', null, space.loading ? `Loading entries: ${space.rows.length} of ${space.total}` : stamp ? `Updated ${stamp}` : ''),
      h('button', { type: 'button', class: 'sp-link', 'data-k': 'refresh', click: () => load(true) }, 'Refresh')), noticeView())
    if (space.archived) main.append(h('div', { class: 'sp-note' }, h('p', null, 'This space is archived. Restore it to make changes.'), btn('Restore space', () => propose((s) => ({ kind: 'restore', id: s.id, rev: s.rev })), { 'data-k': 'restore' })))
    if (news) {
      main.append(...space.archived ? [] : newsView())
      if (space.total) main.append(fold('entries', `All entries (${space.total})`, () => h('section', { class: 'sp-card' }, table(space, 'all'))))
      return [top, main]
    }
    const grid = h('div', { class: 'sp-grid' })
    def.widgets.forEach((w, i) => {
      if (w.type === 'form') return   // the Add entry bar below opens it
      const wide = w.type === 'table' || w.type === 'board'
      const same = !w.title || w.title === space.title
      let body
      try { body = (DRAW[w.type] || unsupported)(space, w, i) } catch { body = unsupported() }
      grid.append(h('section', { class: `sp-card${wide ? ' is-full' : ''}`, 'data-widget': w.type }, h('h2', { class: same ? 'vh' : null }, own(w.title || WIDGETS[w.type] || 'Section')), body))
    })
    if (plain(space.projection)) grid.append(projectionCard(space.projection))
    main.append(grid)
    if (!def.widgets.some((w) => w.type === 'table')) main.append(fold('entries', `All entries (${space.total})`, () => h('section', { class: 'sp-card' }, table(space, 'all')), !grid.children.length))
    if (space.archived) return [top, main]
    page.className = 'sp-page has-bar'
    return [top, main, h('div', { class: 'sp-dock' }, btn([icon('plus'), 'Add entry'], () => entrySheet(null), { class: 'sp-btn is-main is-wide', 'data-k': 'add' }))]
  }

  // ---- Widgets ----
  const unsupported = () => h('p', { class: 'sp-soft' }, 'This part can’t be shown on this page. Its entries are listed under All entries.')
  const nothing = (text) => h('p', { class: 'sp-soft' }, text || 'No entries yet.')
  const set = (row, key, value) => (s) => {
    findRow(s, row.id)
    if (!fieldOf(s.definition, key)) throw new Gone('That field is no longer part of this space.')
    return { kind: 'update', id: s.id, rev: s.rev, row: row.id, values: { [key]: value } }
  }
  function capped(key, items, draw, wrap) {
    const n = S.ui[`more:${key}`] || PAGE
    const out = [wrap(items.slice(0, n).map(draw))]
    if (items.length > n) out.push(btn(`Show ${Math.min(PAGE, items.length - n)} more of ${items.length}`, () => { S.ui[`more:${key}`] = n + PAGE; render() }, { 'data-k': `more:${key}`, class: 'sp-btn is-wide' }))
    return h('div', { class: 'sp-grid is-one' }, out)
  }
  function details(space, row, skip) {
    const lead = nameField(space.definition)
    return space.definition.fields.filter((f) => f !== lead && !skip.includes(f.key) && f.type !== 'bool' && f.type !== 'note' && !isBlank(row.values[f.key])).slice(0, 3)
      .map((f) => h('small', null, own(labelOf(f)), ': ', own(show(f, row.values[f.key]))))
  }
  const entryButton = (space, row, key, skip) => h('button', { type: 'button', class: 'sp-row', 'data-k': `${key}:${row.id}`, click: () => entrySheet(row) }, h('span', null, h('b', null, own(rowName(space.definition, row))), details(space, row, skip || [])))

  function table(space, key) {
    if (!space.rows.length) return nothing()
    const def = space.definition
    const lead = nameField(def)
    const rest = def.fields.filter((f) => f !== lead)
    const num = (f) => f.type === 'number' || f.type === 'money' ? 'sp-num' : null
    const line = (row) => h('tr', { role: 'row' },
      h('th', { scope: 'row', role: 'rowheader' }, h('button', { type: 'button', class: 'sp-link', 'data-k': `${key}:${row.id}`, click: () => entrySheet(row) }, own(rowName(def, row)))),
      rest.map((f) => { const empty = isBlank(row.values[f.key]); return h('td', { role: 'cell', class: [num(f), empty && 'is-empty'].filter(Boolean).join(' ') || null, 'data-label': labelOf(f) }, h('span', { dir: 'auto' }, empty ? '' : show(f, row.values[f.key]))) }))
    // Explicit roles: on a phone the rows are stacked with CSS, which would otherwise drop the table semantics.
    return capped(key, space.rows, line, (rows) => h('div', { class: 'sp-scroll' }, h('table', { class: 'sp-table', role: 'table' }, h('thead', { role: 'rowgroup' }, h('tr', { role: 'row' }, [lead, ...rest].map((f) => h('th', { scope: 'col', role: 'columnheader', class: num(f) }, own(labelOf(f)))))), h('tbody', { role: 'rowgroup' }, rows))))
  }

  function groups(space, w) {
    const def = space.definition
    const f = fieldOf(def, w.field)
    const g = w.group ? fieldOf(def, w.group) : null
    const rows = space.rows.filter((r) => isNum(r.values[f.key]))
    if (!g) return rows.map((r) => ({ label: rowName(def, r), values: [r.values[f.key]] })).sort((a, b) => Math.abs(b.values[0]) - Math.abs(a.values[0]))
    let bucket = (v) => [v, isBlank(v) ? 'Not set' : show(g, v)]
    if (g.type === 'date') {
      const days = rows.map((r) => isoDay(String(r.values[g.key] ?? ''))).filter(Boolean).map(Number)
      if (days.length && Math.max(...days) - Math.min(...days) > 31 * 864e5) {
        bucket = (v) => { const d = isoDay(String(v ?? '')); return d ? [String(v).slice(0, 7), d.toLocaleDateString(undefined, { month: 'short', year: 'numeric' })] : ['', 'Not set'] }
      }
    }
    const out = new Map()
    for (const r of rows) {
      const [key, label] = bucket(r.values[g.key])
      const k = isBlank(key) ? '' : String(key)
      if (!out.has(k)) out.set(k, { key: k, label, values: [] })
      out.get(k).values.push(r.values[f.key])
    }
    const list = [...out.values()]
    if (g.type === 'date') return list.sort((a, b) => a.key < b.key ? -1 : 1)
    if (g.type === 'enum') { const at = (x) => { const i = (g.options || []).indexOf(x.key); return i < 0 ? 1e9 : i }; return list.sort((a, b) => at(a) - at(b)) }
    return list.sort((a, b) => Math.abs(sum(b.values) ?? 0) - Math.abs(sum(a.values) ?? 0))
  }

  const DRAW = {
    table: (space, w, i) => table(space, `table${i}`),
    checklist(space, w, i) {
      const f = fieldOf(space.definition, w.field)
      if (!space.rows.length) return nothing()
      return capped(`check${i}`, space.rows, (row) => {
        const on = row.values[f.key] === true
        const name = rowName(space.definition, row)
        return h('li', null,
          h('button', { type: 'button', role: 'checkbox', class: 'sp-row', 'aria-checked': String(on), 'aria-disabled': space.archived ? 'true' : null, 'data-k': `check${i}:${row.id}`, click: () => { if (!space.archived) propose(set(row, f.key, !on)) } },
            h('span', { class: 'sp-tick' }, icon('check')), h('span', null, h('b', null, own(name)), details(space, row, [f.key]))),
          h('button', { type: 'button', class: 'sp-icon', 'aria-label': `${space.archived ? 'Open' : 'Edit'} ${name}`, 'data-k': `checkedit${i}:${row.id}`, click: () => entrySheet(row) }, icon(space.archived ? 'go' : 'edit')))
      }, (rows) => h('ul', { class: 'sp-rows' }, rows))
    },
    note(space, w, i) {
      const rows = space.rows.filter((r) => !isBlank(r.values[w.field]))
      if (!fieldOf(space.definition, w.field)) return unsupported()
      if (!rows.length) return nothing('No notes yet.')
      return capped(`note${i}`, rows, (row) => h('li', null, entryButton(space, row, `note${i}`, [w.field]), h('p', { dir: 'auto' }, String(row.values[w.field]))), (list) => h('ul', { class: 'sp-notes' }, list))
    },
    board(space, w, i) {
      const f = fieldOf(space.definition, w.field)
      const options = f.options || []
      const col = (value, label) => {
        const rows = space.rows.filter((r) => value === null ? !options.includes(r.values[f.key]) : r.values[f.key] === value)
        if (value === null && !rows.length) return null
        const tile = (row) => {
          const id = uid()
          const pick = h('select', { id, class: 'sp-in', 'data-k': `move${i}:${row.id}`, change: (e) => { const to = e.target.value; e.target.value = value ?? ''; if (to && to !== value) propose(set(row, f.key, to)) } },
            value === null ? h('option', { value: '' }, 'Not set') : null, options.map((o) => h('option', { value: o }, o)))
          pick.value = value ?? ''
          return h('li', { class: 'sp-tile' }, entryButton(space, row, `tile${i}`, [f.key]), space.archived ? null : [h('label', { for: id }, own(labelOf(f)), h('span', { class: 'vh' }, ' for ', rowName(space.definition, row))), pick])
        }
        return h('section', { class: 'sp-col' }, h('h3', null, own(label), h('span', null, String(rows.length))), rows.length ? capped(`col${i}:${label}`, rows, tile, (list) => h('ul', null, list)) : h('p', { class: 'sp-soft' }, 'Nothing here'))
      }
      return h('div', { class: 'sp-board' }, options.map((o) => col(o, o)), col(null, 'Not set'))
    },
    chart(space, w) {
      const f = fieldOf(space.definition, w.field)
      let list = groups(space, w).map((x) => ({ label: x.label, total: sum(x.values), values: x.values }))
      if (!list.length) return nothing(`No ${f.type === 'money' ? 'amounts' : 'numbers'} yet.`)
      const g = w.group && fieldOf(space.definition, w.group)
      let cut = null
      if (list.length > 12) {
        if (g && g.type === 'date') { cut = `Latest 12 of ${list.length} dates`; list = list.slice(-12) } else {
          const rest = list.slice(11)
          list = [...list.slice(0, 11), { label: `${rest.length} others`, total: sum(rest.flatMap((x) => x.values)) }]
        }
      }
      const max = Math.max(...list.map((x) => Math.abs(x.total ?? 0))) || 1
      return h('div', null, h('ul', { class: 'sp-bars' }, list.map((x) => {
        const bar = h('i', { class: x.total < 0 ? 'is-neg' : x.total ? null : 'is-zero' })
        bar.style.setProperty('--w', `${Math.abs(x.total ?? 0) / max * 100}%`)
        return h('li', null, h('div', null, own(x.label), h('span', { class: 'sp-num' }, x.total === null ? 'Too large to add up' : show(f, x.total))), h('div', { class: 'sp-bar', 'aria-hidden': 'true' }, bar))
      })), cut ? h('p', { class: 'sp-hint' }, cut) : null)
    },
    summary(space, w) {
      const f = w.field ? fieldOf(space.definition, w.field) : null
      if (!f) return h('div', null, h('p', { class: 'sp-big' }, space.total.toLocaleString()), h('p', { class: 'sp-soft' }, space.total === 1 ? 'entry' : 'entries'))
      const values = space.rows.map((r) => r.values[f.key]).filter(isNum)
      const total = sum(values)
      return h('div', null, h('p', { class: 'sp-big' }, total === null ? 'Too large to add up' : show(f, total)), h('p', { class: 'sp-soft' }, own(labelOf(f)), ` across ${values.length === 1 ? '1 entry' : `${values.length} entries`}`))
    },
    counter(space, w, i) {
      const f = fieldOf(space.definition, w.field)
      if (!space.rows.length) return nothing()
      const pend = S.ui.pending || (S.ui.pending = {})
      const sent = S.ui.sent || (S.ui.sent = {})   // submitted, and the score on this page is still the one from before
      return capped(`count${i}`, space.rows, (row) => {
        const key = `${f.key}:${row.id}`
        const now = isNum(row.values[f.key]) ? row.values[f.key] : 0
        const by = pend[key] || 0
        const wait = sent[key] ? 'true' : null
        const next = Number((now + by).toPrecision(15))
        const name = rowName(space.definition, row)
        const step = (d) => () => { if (S.ui.sent[key]) return; pend[key] = by + d; if (!pend[key]) delete pend[key]; render() }
        // The step counts are applied to the latest saved value, so a score changed elsewhere is added to, not replaced.
        const review = () => propose((s) => { const cur = findRow(s, row.id).values[f.key]; return set(row, f.key, Number(((isNum(cur) ? cur : 0) + by).toPrecision(15)))(s) }, { saved: () => { delete pend[key]; S.ui.sent[key] = true; render() } })
        return h('li', { class: 'sp-count' }, entryButton(space, row, `count${i}`, [f.key]),
          space.archived ? h('b', { class: 'sp-num' }, show(f, now)) : h('div', { class: 'sp-step', role: 'group', 'aria-label': `${labelOf(f)}, ${name}` },
            h('button', { type: 'button', class: 'sp-icon', 'aria-label': `Take 1 from ${name}`, 'data-k': `less${i}:${row.id}`, 'aria-disabled': wait, click: step(-1) }, icon('minus')),
            h('output', null, wait ? '…' : show(f, next)),
            h('button', { type: 'button', class: 'sp-icon', 'aria-label': `Add 1 to ${name}`, 'data-k': `plus${i}:${row.id}`, 'aria-disabled': wait, click: step(1) }, icon('plus'))),
          by && !space.archived ? h('div', { class: 'sp-pend' }, h('span', { class: 'sp-num' }, `Not saved: ${show(f, now)} to ${show(f, next)}`),
            btn('Reset', () => { delete pend[key]; render() }, { 'aria-label': `Reset ${name}` }), btn('Review', review, { class: 'sp-btn is-main', 'aria-label': `Review ${name}`, 'data-k': `review${i}:${row.id}` })) : null,
          wait ? h('p', { class: 'sp-hint' }, 'Waiting for the saved value.') : null)
      }, (rows) => h('ul', null, rows))
    },
    progress(space, w) {
      const f = fieldOf(space.definition, w.field)
      const done = space.rows.filter((r) => r.values[f.key] === true).length
      const all = space.rows.length
      if (!all) return nothing()
      const part = Math.floor(done / all * 100)
      const bar = h('i', { class: done ? null : 'is-zero' })
      bar.style.setProperty('--w', `${done / all * 100}%`)
      return h('div', null, h('p', { class: 'sp-big' }, `${part}%`), h('p', { class: 'sp-soft' }, `${done} of ${all}, `, own(labelOf(f))),
        h('div', { class: 'sp-bar sp-done', role: 'progressbar', 'aria-label': labelOf(f), 'aria-valuemin': '0', 'aria-valuemax': String(all), 'aria-valuenow': String(done), 'aria-valuetext': `${done} of ${all}` }, bar))
    },
    quiz(space, w, i) {
      if (!fieldOf(space.definition, w.field)) return unsupported()
      const cards = space.rows.filter((r) => !isBlank(r.values[w.field]))
      if (!cards.length) return nothing('No questions yet.')
      const q = S.ui[`quiz${i}`] || (S.ui[`quiz${i}`] = { at: 0, right: 0, open: false })
      const draw = (focus) => { render(); const el = keyed(`quiz${i}:${focus}`); if (el) el.focus() }
      if (q.at >= cards.length) {
        return h('div', { class: 'sp-quiz' }, h('p', { class: 'sp-big', tabindex: '-1', 'data-k': `quiz${i}:end` }, `${q.right} of ${q.at}`), h('p', { class: 'sp-soft' }, 'right this time. Scores aren’t saved.'),
          btn('Start again', () => { S.ui[`quiz${i}`] = null; draw('card') }, { class: 'sp-btn is-main is-wide' }))
      }
      const row = cards[q.at]
      const answer = w.group ? row.values[w.group] : null
      const mark = (right) => () => { S.ui[`quiz${i}`] = { at: q.at + 1, right: q.right + (right ? 1 : 0), open: false }; draw(q.at + 1 >= cards.length ? 'end' : 'card') }
      return h('div', { class: 'sp-quiz' }, h('p', { class: 'sp-hint' }, `Question ${q.at + 1} of ${cards.length}`),
        h('blockquote', { dir: 'auto', tabindex: '-1', 'data-k': `quiz${i}:card` }, String(row.values[w.field])),
        q.open ? [h('p', { class: 'sp-answer', dir: 'auto', tabindex: '-1', 'data-k': `quiz${i}:answer` }, isBlank(answer) ? 'No answer was written for this one.' : String(answer)),
          h('div', { class: 'sp-pair' }, btn('Missed it', mark(false), { class: 'sp-btn is-wide' }), btn('Got it', mark(true), { class: 'sp-btn is-main is-wide' }))]
          : btn('Show answer', () => { q.open = true; draw('answer') }, { class: 'sp-btn is-main is-wide' }))
    }
  }
  function projectionCard(p) {
    const items = Array.isArray(p.items) ? p.items.filter(plain) : []
    const at = when(p.as_of)
    return h('section', { class: 'sp-card', 'data-widget': 'projection' }, h('h2', null, `From ${SOURCES[p.source] || 'Ruby'}`),
      items.length ? h('ul', { class: 'sp-rows' }, items.map((x) => h('li', null, h('div', { class: 'sp-row' }, h('span', null, h('b', null, own(x.title ?? '')), isBlank(x.status) ? null : h('small', null, own(x.status))))))) : nothing('Nothing to show right now.'),
      h('p', { class: 'sp-hint' }, `Read only${at ? `, as of ${at}` : ''}`))
  }

  // ---- Tech news: an ordinary space of exactly this shape is drawn as a front page. The headlines come from Ruby ----
  function newsFocus(def) {
    const [f] = def.fields, [w] = def.widgets
    if (def.title !== NEWS_TITLE || def.fields.length !== 1 || def.widgets.length !== 1 || !plain(f) || !plain(w)) return ''
    if (f.type !== 'text' || f.label !== 'Coverage' || w.type !== 'table' || w.title !== 'Headlines' || w.field || w.group) return ''
    return Object.keys(FOCUS).find((k) => f.key === `tech_news_${k}`) || ''
  }
  const isTime = (n) => Number.isInteger(n) && n >= 0 && n < 4102444800
  function articleUrl(text) {
    try {
      const u = new URL(text)
      return typeof text === 'string' && u.protocol === 'https:' && !u.username && !u.password && !u.port && /\.[a-z][a-z0-9-]*$/.test(u.hostname) && u.hostname !== location.hostname ? u.href : ''
    } catch { return '' }
  }
  function readStory(x) {
    if (!plain(x) || typeof x.id !== 'string' || !/^[0-9a-f]{64}$/.test(x.id) || !['title', 'summary', 'source', 'category'].every((k) => typeof x[k] === 'string')) return null
    const url = articleUrl(x.url)
    return url && x.title.trim() && Object.hasOwn(TOPICS, x.category) && isTime(x.published) ? { ...x, url } : null
  }
  // A small JPEG as plain base64, exactly as an encoder writes it. Anything else is left out and Ruby's own picture shows.
  function photo(text) {
    if (typeof text !== 'string' || text.length > 16000 || !/^\/9j\/[A-Za-z0-9+/]+={0,2}$/.test(text) || text.length % 4) return ''
    try { const raw = atob(text); return raw.endsWith('\xff\xd9') && btoa(raw) === text ? text : '' } catch { return '' }
  }
  const words = (x, max) => typeof x === 'string' && x.trim().length > 0 && x.length <= max && !/[\u0000-\u001f\u007f]/.test(x)
  function readFeed(r) {
    if (!plain(r) || !Object.hasOwn(FOCUS, String(r.focus)) || typeof r.daily !== 'boolean' || typeof r.brief !== 'boolean' || typeof r.zone !== 'string' || !Number.isInteger(r.version) ||
      !isTime(r.updated) || typeof r.pending !== 'boolean' || typeof r.error !== 'string' || !Array.isArray(r.stories) || !Array.isArray(r.saved)) throw new Fail('bad')
    const stories = r.stories.map(readStory).filter(Boolean), saved = r.saved.map(readStory).filter(Boolean)
    // The rest is newer than the first version of this page's service. What is missing or odd is left out, never fatal.
    const interests = (Array.isArray(r.interests) ? r.interests : []).filter((x) => words(x, 48)).slice(0, 8)
    const highlights = []
    for (const x of Array.isArray(r.highlights) ? r.highlights : []) {
      if (highlights.length < 3 && plain(x) && words(x.reason, 400) && stories.some((k) => k.id === x.id) && !highlights.some((k) => k.id === x.id)) highlights.push({ id: x.id, reason: x.reason.trim() })
    }
    const thumbnails = {}
    for (const { id } of [...stories, ...saved]) {
      if (Object.keys(thumbnails).length >= 10) break
      const ok = plain(r.thumbnails) && Object.hasOwn(r.thumbnails, id) && photo(r.thumbnails[id])
      if (ok) thumbnails[id] = ok
    }
    return { ...r, stories, saved, interests, highlights, thumbnails, personal: Array.isArray(r.highlights),
      // UTC that nobody chose: an older page never asked, and nothing is scheduled by it.
      unset: r.zone_set !== true && r.zone === 'UTC' && !r.daily && !r.brief,
      left: r.stories.length + r.saved.length - stories.length - saved.length }
  }
  // Everything about the open front page. It lives in S.ui, so leaving the page or losing access drops it, and an answer
  // for a dropped one is ignored.
  const newsBox = () => S.ui.news || (S.ui.news = { asked: 0, n: 0, mark: 0, feed: null, error: null, busy: false, lost: 0, said: '', polls: 0, topic: 'all', words: '', finding: false, moved: false, photos: {} })
  async function askNews(box, action, extra) {
    const n = ++box.asked
    const request = { op: 'news', id: S.view.id, action, ...extra }
    if (action !== 'read') writing = request
    try {
      const feed = readFeed((await api(request)).result)
      if (S.ui.news !== box) throw new Fail('superseded')
      // Of two answers that were on their way together the higher version wins. One asked for after the last answer
      // arrived is simply newer, even when Ruby's store started over with lower versions.
      if (!box.feed || n > box.mark || feed.version > box.feed.version || feed.version === box.feed.version && n > box.n) Object.assign(box, { feed, n, mark: box.asked })
      return n
    } finally { if (writing === request) writing = null }
  }
  // What the page shows of it. Compared with what was last drawn, so an answer that changes nothing redraws nothing.
  const look = (box) => JSON.stringify([box.feed, box.error && box.error.kind, box.lost, box.polls >= POLLS])
  async function readNews() {
    const box = newsBox()
    const n = box.asked + 1
    try {
      await askNews(box, 'read')
      const review = sheet && sheet.stages.at(-1)
      if (review && review.checkFeed) review.checkFeed()
      box.error = null
      if (box.lost && n > box.lost) Object.assign(box, { lost: 0, said: 'The last answer was lost. This is what Ruby has now.' })
    } catch (e) {
      if (S.ui.news !== box) return
      if (n === box.asked) box.error = e instanceof Fail ? e : new Fail('bad')
    }
    if (S.ui.news !== box) return
    if (look(box) !== box.drawn) render()
    poll(box)
  }
  // Ruby fetches in the background. Look again at growing intervals, then leave it to the person.
  function poll(box) {
    clearTimeout(box.timer)
    if (S.ui.news !== box || !box.feed || !box.feed.pending || box.polls >= POLLS || !S.space || S.space.archived) return
    box.timer = setTimeout(() => {
      if (S.ui.news !== box) return
      if (sheet || S.wall || document.visibilityState !== 'visible') return poll(box)
      box.polls += 1
      readNews()
    }, Math.min(30000, 4000 * 1.4 ** box.polls))
  }
  const newsReady = () => { const box = S.ui.news; return !!(box && box.feed && !box.busy && !box.lost) }
  // One tap, one request, made against the version on screen. It is never sent again from here.
  async function newsDo(action, extra, done) {
    if (!newsReady()) return
    const box = S.ui.news
    Object.assign(box, { busy: true, said: '' })
    render()
    let ok = false
    try {
      await askNews(box, action, { ...extra, version: box.feed.version })
      ok = true
      box.polls = 0
      if (action === 'refresh') box.moved = false
      toast(done)
    } catch (e) {
      if (S.ui.news !== box) return
      if (!(e instanceof Fail)) e = new Fail('bad')
      if (LOST.has(e.kind)) box.lost = box.asked
      else box.said = e.kind === 'stale' ? 'The page changed before this was saved. This is the latest. Try again.' : `${WHY[e.code] || (MESSAGES[e.kind] && e.kind !== 'missing' ? `${message(e)[0]}.` : 'Ruby did not accept this.')} Nothing was saved.`
    }
    box.busy = false
    render()
    if (ok) poll(box); else readNews()
  }

  const knownZone = (zone) => { try { return !!new Intl.DateTimeFormat(undefined, { timeZone: zone }) } catch { return false } }
  const zoneName = (zone) => zone.replace(/_/g, ' ')
  // Reading times are always this phone's own. The zone in the settings only says when 7:00 AM is for the daily work.
  const clock = (sec, opts) => new Date(sec * 1000).toLocaleString(undefined, opts)
  const HM = { hour: 'numeric', minute: '2-digit' }
  const phoneZone = () => { try { return Intl.DateTimeFormat().resolvedOptions().timeZone || '' } catch { return '' } }
  const zoneWarning = (zone, where) => knownZone(zone) ? null : h('p', { class: 'sp-err' }, 'This phone does not know the time zone ', own(zoneName(zone)), `. Choose another one${where}.`)
  function published(sec) {
    const m = Math.floor((Date.now() / 1000 - sec) / 60)
    if (m < -5 || m >= 1440) return clock(sec, { day: 'numeric', month: 'short', ...(Math.abs(m) > 300 * 1440 ? { year: 'numeric' } : {}), ...HM })
    return `${m < 1 ? 'Just now' : m < 60 ? `${m} min ago` : `${Math.floor(m / 60)} hr ago`}, ${clock(sec, HM)}`
  }
  const outside = (x) => h('a', { href: x.url, target: '_blank', rel: 'noopener noreferrer', referrerpolicy: 'no-referrer' }, own(x.title), h('span', { class: 'vh' }, ' (opens in a new tab)'))
  // The same picture element each time the page is drawn, so a photo does not blink.
  function picture(x, box) {
    const data = box.feed.thumbnails[x.id] || ''
    const had = box.photos[x.id]
    if (had && had.data === data) return had.el
    const el = h('span', { class: 'sp-pic', 'aria-hidden': 'true' })
    if (data) el.append(h('img', { src: `data:image/jpeg;base64,${data}`, alt: '', error: () => el.replaceChildren(artwork(x)) })); else el.append(artwork(x))
    box.photos[x.id] = { data, el }
    return el
  }
  function storyView(x, box, lead) {
    const kept = box.feed.saved.some((k) => k.id === x.id)
    const why = lead && box.feed.highlights.find((k) => k.id === x.id)
    const save = () => newsDo(kept ? 'unsave' : 'save', { story: x.id }, kept ? 'Removed from Saved' : 'Saved')
    return h('article', { class: `sp-story${lead ? ' is-lead' : ''}` }, h('div', null,
      h('p', { class: 'sp-kick' }, h('b', null, TOPICS[x.category]), own(x.source),
        h('time', { datetime: new Date(x.published * 1000).toISOString(), title: clock(x.published, { weekday: 'long', year: 'numeric', month: 'long', day: 'numeric', ...HM, timeZoneName: 'short' }) }, published(x.published))),
      h('h2', null, outside(x)),
      x.summary ? h('p', { class: 'sp-sum', dir: 'auto' }, x.summary) : null,
      why ? h('p', { class: 'sp-why' }, h('b', null, 'Why it matters to you: '), own(why.reason)) : null),
    h('div', { class: 'sp-side' }, picture(x, box),
      h('button', { type: 'button', class: 'sp-icon', 'aria-label': `Save ${x.title}`, 'aria-pressed': String(kept), 'aria-disabled': newsReady() ? null : 'true', 'data-k': `save:${x.id}`, click: save }, icon('save'))))
  }
  // Ruby's reasons, each beside its own headline. They come from the interests and saved stories kept here, and say so.
  function mattersView(box, lead) {
    const { feed } = box
    if (!feed.personal) return null   // an older service does not look for reasons
    const change = () => btn('Personalize', () => newsSettings(), { class: 'sp-link', 'data-k': 'news:personalize', 'aria-disabled': newsReady() ? null : 'true' })
    const found = feed.highlights.filter((k) => k.id !== lead.id).map((k) => [feed.stories.find((x) => x.id === k.id), k.reason])
    if (!feed.highlights.length) {
      return h('section', { class: 'sp-mine is-row', 'aria-label': 'What matters to you today' }, h('p', null, feed.interests.length ? 'None of these headlines match your interests.'
        : feed.saved.length ? 'None of these headlines relate to what you saved.' : 'Name your projects or topics to see why a story matters to you.'), change())
    }
    if (!found.length) return null   // the only reason is already beside the top story
    const item = ([x, reason]) => [h('h3', null, outside(x)), h('p', { class: 'sp-why' }, own(reason))]
    return h('section', { class: 'sp-mine' }, h('h2', null, 'What matters to you today'),
      storyView(found[0][0], box, false), h('p', { class: 'sp-why' }, own(found[0][1])),
      found.length > 1 ? fold('mine', `Show ${found.length - 1} more for you`, () => h('ul', null, found.slice(1).map((f) => h('li', null, item(f))))) : null,
      h('p', { class: 'sp-hint' }, `Picked by comparing headlines with ${feed.interests.length ? 'the interests you chose and stories you saved here' : 'the stories you saved here'}.`))
  }
  // Nothing to read yet: what to do next, here and back in the chat.
  function startView(box) {
    const { feed } = box
    const next = feed.daily || feed.brief ? 'You can wait for the 7:00 AM update or queue an earlier refresh.' : 'Ruby looks for headlines only when you ask.'
    return h('div', { class: 'sp-start' }, h('h2', null, box.moved ? `Coverage is now ${FOCUS[feed.focus]}` : S.ui.made ? 'Tech News is ready' : 'No headlines yet'), h('p', { class: 'sp-soft' }, next),
      h('div', { class: 'sp-tools' }, btn('Get headlines', refreshNews, { class: 'sp-btn is-main', 'data-k': 'news:first', 'aria-disabled': newsReady() ? null : 'true' }),
        btn('Personalize', () => newsSettings(), { 'data-k': 'news:personalize', 'aria-disabled': newsReady() ? null : 'true' })),
      h('p', { class: 'sp-hint' }, 'In your chat with Ruby, “open Tech News” brings you back here any time.'))
  }
  // Only the stories, so typing in the search field never redraws the field itself.
  function fillNews(box) {
    const flat = (t) => t.normalize('NFKC').toLocaleLowerCase()
    const words = flat(box.words).split(/\s+/).filter(Boolean)
    const from = box.topic === 'saved' ? box.feed.saved : box.feed.stories.filter((x) => box.topic === 'all' || x.category === box.topic)
    const list = from.filter((x) => { const t = flat(`${x.title} ${x.summary} ${x.source}`); return words.every((w) => t.includes(w)) })
    box.count.textContent = words.length ? `${list.length} ${list.length === 1 ? 'match' : 'matches'}` : ''
    if (list.length) {
      const lead = box.topic !== 'saved' && !words.length
      // The first non-lead recommendation already has a full story and save control in the feature.
      const featured = lead && box.topic === 'all' && box.feed.highlights.find((k) => k.id !== list[0].id)
      const rowsToShow = featured ? list.filter((x) => x.id !== featured.id) : list
      return box.list.replaceChildren(capped('news', rowsToShow, (x) => h('li', null, storyView(x, box, lead && x === list[0]), lead && box.topic === 'all' && x === list[0] ? mattersView(box, x) : null), (rows) => h('ul', { class: 'sp-stories' }, rows)))
    }
    if (!words.length && box.topic !== 'saved' && !box.feed.pending) return box.list.replaceChildren(startView(box))
    box.list.replaceChildren(h('div', { class: 'sp-empty' }, words.length
      ? [h('p', null, 'No headlines match “', own(box.words.trim()), '”.'), btn('Clear search', () => { box.search.value = box.words = ''; fillNews(box); box.search.focus() })]
      : h('p', { class: 'sp-soft' }, box.topic === 'saved' ? 'Nothing saved yet. Tap the bookmark on a story to keep it here.' : 'No headlines yet. The news worker must run before headlines can appear.')))
  }
  const refreshNews = () => { const box = S.ui.news; if (box && box.feed && !box.feed.pending) newsDo('refresh', {}, 'Requesting a refresh') }
  // In the top bar, beside the name of the space.
  function newsTools() {
    const box = newsBox(), { feed } = box
    if (!feed) return null
    const tool = (name, label, k, click, props) => h('button', { type: 'button', class: 'sp-icon', 'aria-label': label, 'data-k': k, click, ...props }, icon(name))
    const find = () => {
      box.finding = !box.finding
      if (!box.finding) { box.search.value = box.words = ''; S.ui['more:news'] = 0 }
      render()
      if (box.finding) box.search.focus()
    }
    return [tool('find', 'Search headlines', 'news:find', find, { 'aria-expanded': String(box.finding) }),
      tool('again', 'Refresh', 'news:refresh', refreshNews, { class: `sp-icon${feed.pending ? ' is-busy' : ''}`, 'aria-disabled': feed.pending || !newsReady() ? 'true' : null })]
  }
  function newsView() {
    const box = newsBox(), feed = box.feed
    box.drawn = look(box)
    const check = (label) => btn(label, () => { box.polls = 0; readNews() }, { 'data-k': 'news:check' })
    const note = (...kids) => h('div', { class: 'sp-note', role: 'status' }, kids)
    if (!feed) return [box.error ? note(h('p', null, `${message(box.error)[0]}. The headlines could not be loaded.`), reference(box.error), check('Try again')) : loading('Loading headlines…')]
    if (!box.search) {
      const id = uid()
      box.search = h('input', { id, class: 'sp-in', type: 'search', maxlength: '200', dir: 'auto', autocomplete: 'off', enterkeyhint: 'search', placeholder: 'Title, source or word', 'data-k': 'news:search', input: () => { box.words = box.search.value; S.ui['more:news'] = 0; fillNews(box) } })
      box.count = h('p', { class: 'sp-line', role: 'status' })
      box.find = h('div', { class: 'sp-find' }, h('label', { class: 'vh', for: id }, 'Search headlines'), box.search, box.count)
      box.list = h('div')
    }
    box.find.hidden = !box.finding
    const has = (k) => feed.stories.some((x) => x.category === k)
    const topics = Object.entries(TOPICS).filter(([k]) => has(k))
    if (box.topic !== 'saved' && (topics.length < 2 || !has(box.topic))) box.topic = 'all'
    const topic = (k, label) => h('button', { type: 'button', click: () => { box.topic = k; S.ui['more:news'] = 0; render() }, 'aria-pressed': String(box.topic === k), 'data-k': `topic:${k}` }, label)
    const off = newsReady() ? null : 'true'
    const settings = (label, k, props, ...kids) => h('button', { type: 'button', 'data-k': k, 'aria-label': label, 'aria-disabled': off, click: () => newsSettings(), ...props }, kids)
    const brief = feed.brief && plain(feed.inbox) && typeof feed.inbox.text === 'string' ? feed.inbox.text : ''
    const waits = feed.pending && box.polls < POLLS
    fillNews(box)
    return [
      h('p', { class: 'sp-line', role: waits ? 'status' : null }, waits ? 'Refresh queued for up to an hour. A separate worker can fetch headlines and publisher images.'
        : [h('b', null, SHORT[feed.focus]), feed.updated ? [' · Updated ', h('time', { datetime: new Date(feed.updated * 1000).toISOString() }, `${clock(feed.updated, { month: 'short', day: 'numeric' })}, ${clock(feed.updated, { ...HM, timeZoneName: 'short' })}`), ' (local)'] : '']),
      waits ? null : h('p', { class: 'sp-hint' }, 'Refresh queues a request for up to an hour. A separate worker can fetch headlines and publisher images.'),
      box.find,
      h('div', { class: 'sp-tabs' }, h('div', { class: 'sp-filter', role: 'group', 'aria-label': 'Which headlines' }, topic('all', 'All'), topics.length > 1 ? topics.map(([k, label]) => topic(k, label)) : null, topic('saved', 'Saved')),
        settings('Coverage and updates', 'news:settings', { class: 'sp-icon' }, icon('tune'))),
      box.lost ? note(h('p', null, 'The answer was lost, so your last tap may or may not have been saved.'), check('Check now')) : box.said ? note(h('p', null, box.said)) : null,
      box.error && !box.lost ? note(h('p', null, 'Could not check for headlines. This may be out of date.'), reference(box.error), check('Try again')) : null,
      feed.pending ? waits ? null : note(h('p', null, 'Still waiting. The request expires after an hour.'), check('Check now'))
        : feed.error ? note(h('p', null, 'The last update did not finish, so these headlines may be out of date.'), /^[a-z0-9_]{1,64}$/.test(feed.error) ? h('p', null, `Reference: ${feed.error}`) : null) : null,
      box.moved && feed.stories.length && !feed.pending ? note(h('p', null, `Coverage is now ${FOCUS[feed.focus]}. These headlines are from before.`), btn('Get headlines', refreshNews, { 'data-k': 'news:first', 'aria-disabled': off })) : null,
      zoneWarning(feed.zone, ' under Coverage and updates'),
      box.list,
      brief ? fold('brief', 'Latest morning brief', () => h('div', { class: 'sp-brief' }, brief.split('\n').map((t) => h('p', { dir: 'auto' }, t)))) : null,
      feed.left ? h('p', { class: 'sp-hint' }, `${feed.left} ${feed.left === 1 ? 'story was' : 'stories were'} left out because the address or details were not safe to show.`) : null,
      h('div', { class: 'sp-tail' }, h('p', null, 'Daily headlines ', h('b', null, feed.daily ? 'On' : 'Off'), ' · Morning brief ', h('b', null, feed.brief ? 'On' : 'Off')), settings('Change daily headlines and morning brief', 'news:updates', { class: 'sp-link' }, 'Change')),
      fold('keep', 'Back to chat, bookmark or share', keepView)
    ].filter(Boolean)
  }
  // The address of this page for a bookmark or another device: the page and the name of the front page, and on the older
  // server the profile it came from. Never anything else that was in the address.
  const newsLink = () => location.protocol === 'https:' ? location.origin + location.pathname.replace(/\/$/, '') + carried() + NEWS_HASH : ''
  function keepView() {
    const link = newsLink(), id = uid()
    const said = h('p', { role: 'status', class: 'sp-soft' })
    const field = h('input', { id, class: 'sp-in', type: 'text', readonly: true, dir: 'ltr', value: link })
    const manual = h('div', { class: 'sp-field', hidden: true }, h('label', { for: id }, 'Link to Tech News'), field)
    const copy = async () => {
      try { await navigator.clipboard.writeText(link); said.textContent = 'Link copied.' } catch { manual.hidden = false; field.focus(); field.select(); said.textContent = 'Selected. Use your phone’s Copy command.' }
    }
    return h('div', { class: 'sp-keep' }, h('p', null, 'Opened from a chat on iPhone? Tap Done or the close button in the browser bar to go back to Ruby.'),
      link ? [h('p', null, 'This link keeps working, so you can bookmark it. It only opens Tech News for someone already approved to sign in here; it holds no headlines or settings.'), h('div', null, btn('Copy link', copy, { 'data-k': 'news:copy' })), manual, said]
        : h('p', null, 'A link to keep can be copied when this page is opened over HTTPS.'))
  }

  const DAILY = 'Get new headlines every day at 7:00 AM', BRIEF = 'Keep a short morning brief here'
  const IDEAS = ['Local models', 'iOS', 'Ruby', 'Robotics', 'Open source', 'Security']
  // Up to eight short, plain names. Ruby checks them again.
  function readInterests(text) {
    const list = []
    for (const part of text.normalize('NFKC').split(/[,;\n]/)) {
      const x = part.trim().replace(/\s+/g, ' ')
      if (!x || list.some((k) => k.toLowerCase() === x.toLowerCase())) continue
      const size = [...x].length
      if (size < 2 || size > 48) return { error: 'Keep each interest between 2 and 48 characters, with commas between them.' }
      if (!/\p{L}/u.test(x) || x.split(' ').some((w) => w !== '&' && !/^\.net$/i.test(w) && !/^[\p{L}\p{N}][\p{L}\p{M}\p{N}.+#&'’/-]*$/u.test(w)) || /\/\/|\bwww\.|\.\w{2,}\/|\.(com|org|gov|edu|info|dev|app|xyz)\b|[A-Za-z0-9+/-]{25,}/i.test(x)) return { error: `Use a plain project or topic name instead of “${x.length > 30 ? `${x.slice(0, 29)}…` : x}”, with no links or keys.` }
      list.push(x)
    }
    return list.length > 8 ? { error: 'Choose up to 8 interests.' } : { value: list }
  }
  function newsSettings() {
    if (!newsReady()) return
    const { feed } = S.ui.news
    const name = uid(), id = uid(), about = uid()
    const phone = phoneZone()
    let zones = []
    try { zones = Intl.supportedValuesOf('timeZone') } catch { /* an older phone offers the few zones known here */ }
    const picks = Object.entries(FOCUS).map(([v, label]) => [v, label, h('input', { type: 'radio', name, value: v, checked: v === feed.focus })])
    const daily = h('input', { type: 'checkbox', checked: feed.daily }), brief = h('input', { type: 'checkbox', checked: feed.brief })
    const zone = h('select', { id, class: 'sp-in' }, [...new Set([feed.zone, phone, 'UTC', ...zones])].filter(Boolean).map((z) => h('option', { value: z }, zoneName(z))))
    // Nobody chose UTC yet and nothing runs by it: offer this phone's zone. It is saved only with the review.
    const offer = feed.unset && phone && phone !== feed.zone
    zone.value = offer ? phone : feed.zone
    const mine = h('input', { id: about, class: 'sp-in', type: 'text', maxlength: '420', dir: 'auto', autocomplete: 'off', placeholder: 'local models, iOS, robotics', 'aria-describedby': `${about}-h`, value: feed.interests.join(', ') })
    const held = () => readInterests(mine.value).value || []
    const ideas = IDEAS.map((x) => btn(x, () => {
      const now = held(), on = now.some((k) => k.toLowerCase() === x.toLowerCase())
      if (readInterests(mine.value).error) return mine.focus()
      mine.value = (on ? now.filter((k) => k.toLowerCase() !== x.toLowerCase()) : [...now, x]).join(', ')
      mark()
      say(settingsStage)
    }))
    const mark = () => ideas.forEach((b, i) => b.setAttribute('aria-pressed', String(held().some((k) => k.toLowerCase() === IDEAS[i].toLowerCase()))))
    const want = () => ({ focus: (picks.find((p) => p[2].checked) || picks[0])[0], daily: daily.checked, brief: brief.checked, zone: zone.value, interests: readInterests(mine.value).value || feed.interests })
    const differs = (a, b) => Object.keys(a).some((k) => JSON.stringify(a[k]) !== JSON.stringify(b[k]))
    const first = want(), start = mine.value
    const settingsStage = formStage('Coverage and updates', [
      h('fieldset', { class: 'sp-field' }, h('legend', null, 'Coverage'), picks.map(([, label, r]) => h('label', { class: 'sp-check' }, r, label))),
      h('div', { class: 'sp-field' }, h('label', { for: about }, 'Your interests'), mine, h('p', { id: `${about}-h`, class: 'sp-hint' }, 'Up to 8 projects or topics, with commas between them. Ruby compares them with headlines on the computer it runs on. They are never sent to news sites, chat or an AI model.'),
        h('div', { class: 'sp-chips', role: 'group', 'aria-label': 'Ideas for interests' }, ideas)),
      h('fieldset', { class: 'sp-field' }, h('legend', null, 'Updates'), h('label', { class: 'sp-check' }, daily, DAILY), h('label', { class: 'sp-check' }, brief, BRIEF),
        h('p', { class: 'sp-hint' }, 'Two separate choices. Either one refreshes headlines at about 7:00 AM. The brief stays here in this Space. No chat or phone messages.')),
      h('div', { class: 'sp-field' }, h('label', { for: id }, 'Time zone'), zone, zoneWarning(feed.zone, ''),
        h('p', { class: 'sp-hint' }, offer ? 'Filled in from this phone; save to keep it. It sets when 7:00 AM is. Times on the page always follow this phone.' : 'Sets when 7:00 AM is. Times on the page always follow this phone.'),
        phone && phone !== feed.zone && !offer ? btn(`Use this phone’s time zone, ${zoneName(phone)}`, () => { zone.value = phone }, { class: 'sp-link' }) : null,
        phone ? null : h('p', { class: 'sp-hint' }, 'This phone did not say which time zone it is in. Choose yours above.'))
    ], { typed: () => mine.value !== start || differs(want(), first), submit: (stage) => {
      const { error } = readInterests(mine.value)
      if (error) { mine.setAttribute('aria-invalid', 'true'); say(stage, error); return mine.focus() }
      if (!differs(want(), feed)) return say(stage, 'Nothing has changed yet.')
      if (sheet && sheet.stages.at(-1) === stage) previewNews(want())
    } })
    mark()
    mine.addEventListener('input', () => { mine.removeAttribute('aria-invalid'); mark(); say(settingsStage) })
    for (const el of [daily, brief, zone, ...picks.map((p) => p[2])]) el.addEventListener('change', () => say(settingsStage))
    openSheet(settingsStage)
  }
  // A pending stage can be dismissed. A late reply must never reopen it or replace another review.
  async function previewNews(draft) {
    const owner = sheet, box = S.ui.news, { feed } = box
    const pending = { name: 'Review settings', build: () => h('p', { role: 'status' }, 'Checking settings…') }
    openSheet(pending)
    const current = () => sheet === owner && owner.stages.at(-1) === pending && S.ui.news === box
    const until = performance.now() + 120000
    try {
      const { result } = await api({ op: 'news', id: S.view.id, action: 'settings_preview', ...draft, version: feed.version })
      if (!current()) return
      const to = plain(result) && result.settings
      if (!plain(to) || Object.keys(result).length !== 3 || Object.keys(to).length !== 5 ||
        typeof result.token !== 'string' || !result.token.trim() || result.version !== feed.version ||
        typeof to.focus !== 'string' || !Object.hasOwn(FOCUS, to.focus) || to.daily !== draft.daily || to.brief !== draft.brief ||
        !words(to.zone, 64) || !Array.isArray(to.interests) || !to.interests.every(x => words(x, 48)) ||
        JSON.stringify(readInterests(to.interests.join(', ')).value) !== JSON.stringify(to.interests) ||
        performance.now() >= until || box.feed.version !== feed.version) throw new Fail('bad')
      owner.stages.pop()
      openSheet(newsReview(box, feed, to, result.token, until))
    } catch (e) {
      if (!current()) return
      pop()
      say(owner.stages.at(-1), e.kind === 'stale' ? 'The news changed. Close settings and reopen the latest page before reviewing again.' : 'Ruby could not review these settings. Nothing was saved.')
      if (e.kind === 'stale') readNews()
    }
  }
  function newsReview(box, feed, want, token, until) {
    const main = btn('Save settings', save, { class: 'sp-btn is-main is-wide' })
    const stage = { name: 'Save these settings?', box: h('div', { role: 'alert' }), main }
    const clock = h('p', { class: 'sp-hint' }, 'Nothing is saved until you tap the button below.')
    const born = performance.now()
    const current = () => sheet && sheet.stages.at(-1) === stage && S.ui.news === box
    const expire = () => {
      if (!current() || !token) return
      stage.forget()
      swap('This review expired. Go back to review again.')
    }
    const timer = setTimeout(expire, until - performance.now())
    stage.leave = stage.forget = () => { token = null; clearTimeout(timer) }
    const swap = (...kids) => { clock.textContent = ''; main.hidden = true; say(stage, ...kids) }
    stage.checkFeed = () => {
      if (!current() || !token || box.feed.version === feed.version) return
      stage.forget()
      swap('This page changed. Go back and review again.')
    }
    async function latest() {
      if (!current() || sheet.busy) return
      const mine = sheet
      mine.busy = true
      await readNews()
      if (sheet !== mine || !current()) return
      mine.busy = false
      if (box.error) return swap('Could not read the latest settings. Nothing was saved.', btn('Try again', latest))
      mine.stages.pop()
      previewNews(want)
    }
    async function save() {
      // A quick double tap on the button before this one must not land here.
      if (!current() || !token || sheet.busy || performance.now() - born < 400) return
      if (performance.now() >= until) return expire()
      const once = token
      stage.forget()
      if (box.feed.version !== feed.version) return swap('This page changed. Go back and review again.')
      const mine = sheet
      mine.saving = true
      busy(stage, 'Saving…')
      try { await askNews(box, 'settings_confirm', { token: once }) } catch (e) {
        if (!current() || sheet !== mine) return   // access was lost and everything is closed
        mine.saving = false
        busy(stage, '')
        if (!(e instanceof Fail)) e = new Fail('bad')
        if (e.kind === 'stale') return swap('This page changed while you were reviewing. Nothing was saved.', btn('Use the latest version', latest, { class: 'sp-btn is-main is-wide' }))
        if (LOST.has(e.kind)) {
          box.lost = box.asked
          stage.check = (popped) => { closeSheet({ popped }); render(); readNews() }
          return swap('The answer was lost, so this may or may not have been saved. Check before you try again.', btn('Check now', () => stage.check(), { class: 'sp-btn is-main is-wide' }))
        }
        return swap(`${WHY[e.code] || 'Ruby did not accept these settings.'} Nothing was saved.`, reference(e))
      }
      if (!current() || sheet !== mine) return
      closeSheet()
      if (want.focus !== feed.focus) box.moved = true
      toast('Settings saved')
      load(true)
    }
    const onOff = (v) => v ? 'On' : 'Off'
    const row = (label, key, show) => fact(label, JSON.stringify(feed[key]) === JSON.stringify(want[key]) ? show(want[key]) : moved(show(feed[key]), show(want[key])))
    stage.build = () => h('div', { class: 'sp-stage' }, h('div', { class: 'sp-body' },
      h('dl', { class: 'sp-facts' }, row('Coverage', 'focus', (v) => FOCUS[v]), row('Your interests', 'interests', (v) => v.join(', ') || 'None'), row('Daily updates at 7:00 AM', 'daily', onOff), row('Short morning brief', 'brief', onOff), row('Time zone', 'zone', zoneName)),
      want.focus === feed.focus ? null : h('p', { class: 'sp-soft' }, `Saved stories stay. Headlines from the old coverage are cleared, and ${want.daily || want.brief ? 'the next update brings new ones' : 'nothing new is looked up until you tap Refresh'}.`),
      want.daily ? h('p', { class: 'sp-soft' }, `Ruby will look up public headlines in the background every day at 7:00 AM, ${zoneName(want.zone)} time.`) : null,
      want.brief ? h('p', { class: 'sp-soft' }, 'Ruby will refresh at 7:00 AM for the brief, even with daily updates off. The brief stays here, not in chat.') : null),
    h('div', { class: 'sp-foot' }, stage.box, clock, main))
    return stage
  }

  // ---- The sheet: one dialog, a stack of stages. Escape, the backdrop, the phone's Back and the corner button all pop one ----
  let sheet = null
  let skipPop = 0
  let lastKey = null   // the control last used on the page: iPhone buttons do not take focus when tapped
  class Gone extends Error {}
  const findRow = (s, id) => { const r = s.rows.find((x) => x.id === id); if (!r) throw new Gone('That entry was removed on another device.'); return r }

  function openSheet(stage) {
    if (!sheet) {
      sheet = { stages: [], from: lastKey, busy: false }
      history.pushState({ v: 'sheet', under: S.view }, '')
      dialog.showModal()
      document.documentElement.style.setProperty('overflow', 'hidden')
    }
    sheet.stages.push(stage)
    draw()
  }
  function draw() {
    const stage = sheet.stages.at(-1)
    const deep = sheet.stages.length > 1
    const title = uid()
    stage.title = stage.title || h('h2', { tabindex: '-1' }, stage.name)
    stage.title.id = title
    dialog.setAttribute('aria-labelledby', title)
    stage.el = stage.el || stage.build()
    dialog.replaceChildren(h('div', { class: 'sp-stage' }, h('div', { class: 'sp-head' }, stage.title, h('button', { type: 'button', class: 'sp-icon', 'aria-label': deep ? 'Back' : 'Close', click: () => pop() }, icon(deep ? 'back' : 'close'))), stage.el))
    stage.title.focus()
  }
  // Leave the top stage. Returns true while the sheet stays open.
  function pop(popped, sure) {
    const stage = sheet.stages.at(-1)
    if (sheet.saving) return true
    if (!sure && stage.typed && stage.typed()) { stage.ask(); return true }
    if (stage.check) { stage.check(popped); return !!sheet }
    if (sheet.unsure) { if (retreat()) return true; closeSheet({ popped }); return false }
    if (stage.leave) stage.leave()
    sheet.busy = false
    sheet.job = null
    if (sheet.stages.length > 1) { sheet.stages.pop(); draw(); return true }
    closeSheet({ popped })
    return false
  }
  // Once the answer to a confirm is lost, its sheet sends nothing more. Going back stops only at a form that still holds
  // typed words, which may be their only copy. Returns true while there is one.
  function retreat() {
    const typed = () => { const s = sheet.stages.at(-1); return s && s.typed && s.typed() }
    sheet.stages.pop()
    while (sheet.stages.length && !typed()) sheet.stages.pop()
    if (!sheet.stages.length) return false
    sheet.unsure = sheet.busy = true
    sheet.stages.at(-1).lock()
    draw()
    return true
  }
  function closeSheet({ popped, to } = {}) {
    if (!sheet) return
    const from = sheet.from
    sheet.stages.forEach(s => s.forget && s.forget())
    sheet = null
    if (dialog.open) dialog.close()
    dialog.replaceChildren()
    document.documentElement.style.removeProperty('overflow')
    if (to) return go(to, 'replaceState')
    if (!popped) { skipPop += 1; history.back() }
    const el = keyed(from)
    if (el) el.focus({ preventScroll: true }); else focusTitle()
  }
  function onPop(e) {
    if (skipPop) { skipPop -= 1; address(); return pump() }
    if (fromChat(e.state)) return   // the event's own state: WebKit leaves history.state as it was when the same link is tapped again
    if (sheet) { if (pop(true)) history.pushState({ v: 'sheet', under: S.view }, ''); else pump(); return }
    const st = e.state || {}
    go(st.v === 'sheet' ? st.under || {} : st)
  }

  // A stage holding a form: one submit at a time, errors beside the button, and a question before typed words are dropped.
  function formStage(name, fields, { submit, label, typed, after, lead }) {
    const box = h('div', { role: 'alert' })
    const main = h('button', { type: 'submit', class: 'sp-btn is-main is-wide' }, label || 'Review')
    const foot = h('div', { class: 'sp-foot' }, box, main)
    const stage = { name, typed, box, main }
    stage.ask = () => {
      const keep = btn('Keep editing', () => { q.remove(); foot.hidden = false; stage.title.focus() }, { class: 'sp-btn is-main is-wide' })
      const q = h('div', { class: 'sp-foot is-pair', 'data-ask': '' }, h('p', null, name === 'Coverage and updates' ? 'Discard your settings changes?' : 'Discard what you typed?'), btn('Discard', () => pop(false, true), { class: 'sp-btn is-bad' }), keep)
      if (foot.hidden) return
      foot.hidden = true
      foot.after(q)
      keep.focus()
    }
    stage.lock = () => {
      for (const el of [main, after].flat()) if (el) el.hidden = true
      say(stage, 'The answer was lost, so your change may or may not have been saved. Copy anything you still need, then close this to see what Ruby has.')
    }
    stage.build = () => h('form', { class: 'sp-stage', novalidate: true, submit: (e) => { e.preventDefault(); if (!sheet.busy) submit(stage) } }, h('div', { class: 'sp-body' }, lead ? h('p', { class: 'sp-soft' }, lead) : null, fields, after), foot)
    return stage
  }
  const say = (stage, ...kids) => stage.box.replaceChildren(...kids.filter(Boolean).map((k) => typeof k === 'string' ? h('p', { class: 'sp-err' }, k) : k))
  function busy(stage, text) {
    sheet.busy = !!text
    if (!stage || !stage.main) return
    if (text) { stage.main.dataset.label = stage.main.textContent; stage.main.textContent = text; stage.main.setAttribute('aria-disabled', 'true') } else {
      if (stage.main.dataset.label) stage.main.textContent = stage.main.dataset.label
      stage.main.removeAttribute('aria-disabled')
    }
  }

  // ---- Ask Ruby: ordinary words, a picked choice, or a request handed over from chat. Never more than a proposal ----
  const BROKEN_LINK = 'That link is not complete. Ask Ruby for it again in chat.'
  // The request in the address, taken out of it at once: null when there is none, '' when it is not a whole one.
  function chatLink(state = history.state) {
    if (!location.hash.startsWith('#request=')) return null
    const ticket = location.hash.slice(9)
    history.replaceState(state, '', location.pathname + location.search)
    return /^[0-9a-f]{32}$/.test(ticket) ? ticket : ''
  }
  // #tech-news as someone followed it, not as this page wrote it beside a space it had open.
  const linked = (state) => { const st = state || {}; return location.hash === NEWS_HASH && (st.v === 'sheet' ? st.under || {} : st).v !== 'space' }
  // A link tapped while this page is already open only changes the fragment. It waits behind an open sheet.
  function fromChat(state = history.state) {
    if (linked(state)) {
      history.replaceState(sheet ? { v: 'sheet', under: S.view } : { ...S.view, up: false }, '')
      if (onNews() && !S.wall) { if (!sheet) load(true); return true }
      if (waiting && waiting.review) drop(waiting.review.token)
      waiting = { news: true }
      pump()
      return true
    }
    const link = chatLink(sheet ? { v: 'sheet', under: S.view } : { ...S.view, up: false })
    if (link === null) return false
    if (link) { if (waiting && waiting.review) drop(waiting.review.token); waiting = { ticket: link }; pump() } else toast(BROKEN_LINK)
    return true
  }
  // Open what is waiting, once its page is there and nothing else is open.
  function pump() {
    if (!waiting || sheet || skipPop || S.wall) return
    const { ticket, news, review } = waiting
    const c = review && review.change
    if (c && (S.view.v !== 'space' || S.view.id !== c.id)) { waiting = null; return drop(review.token) }
    if (S.view.v === 'space' ? !S.space || S.space.loading : !S.spaces) return
    waiting = null
    if (ticket) { typed = false; return ask({ ticket }) }
    if (news) { typed = false; address(); return ask({ intent: { action: 'open', target: NEWS_TITLE } }, true) }
    if (S.space.rev === c.rev) return showReview(review, S.space)
    drop(review.token)
    propose(remake(c), { saved: said })
  }
  // The words in the bar are done once they led somewhere. A request from chat leaves words typed meanwhile alone.
  let typed = false
  const said = () => { if (typed) { S.words = ''; S.ui.bar = null } }
  const showReview = (review, space) => openSheet(reviewStage(review, space, remake(review.change, space), { saved: said }))
  // The same change again, for a review that ran out or whose space moved on. A whole layout is not put over a newer one.
  const remake = (c, was) => (s) => {
    if (c.kind === 'create') return c
    if (!s || s.id !== c.id) throw new Gone('This space is no longer open. Ask for it again.')
    if (c.kind === 'revise' && s.rev !== c.rev) throw new Gone('This space changed on another device, and this layout was made for the older one. Ask for it again.')
    if (c.row) findRow(s, c.row)
    for (const key of Object.keys(c.values || {})) {
      const f = fieldOf(s.definition, key), old = was && fieldOf(was.definition, key)
      if (!f || old && old.type !== f.type) throw new Gone('A field in this change is different now on another device. Ask for it again.')
    }
    return { ...c, rev: s.rev }
  }

  function askBar() {
    if (S.ui.bar) return S.ui.bar   // the same element each time, so drawing the page again leaves the caret alone
    const id = uid()
    const err = h('p', { id: `${id}-e`, class: 'sp-err', role: 'alert' })
    const ctl = h('input', { id, class: 'sp-in', type: 'text', maxlength: '2000', dir: 'auto', autocomplete: 'off', enterkeyhint: 'go', placeholder: 'Add Netflix at $24.99 to Subscriptions', 'aria-describedby': `${id}-e`, 'data-k': 'ask', value: S.words,
      input: () => { S.words = ctl.value; err.textContent = '' } })
    const submit = (e) => {
      e.preventDefault()
      if (sheet) return
      const text = ctl.value.trim()
      if (!text) { err.textContent = 'Say what you want to make, see or change.'; return ctl.focus() }
      lastKey = 'ask'
      typed = true
      ask({ intent: { action: 'ask', text } })
    }
    S.ui.bar = h('form', { class: 'sp-ask', novalidate: true, submit }, h('label', { for: id }, 'Ask Ruby to make, show or change a space'),
      h('div', { class: 'sp-pair' }, ctl, h('button', { type: 'submit', class: 'sp-btn is-main' }, 'Ask')), err)
    return S.ui.bar
  }

  // With link set the request is #tech-news itself: it may open a space or ask which one, and nothing else.
  async function ask(request, link) {
    const box = h('div', { role: 'alert' })
    const stage = { name: link ? 'Opening Tech News…' : 'Asking Ruby…', box, waiting: true,
      build: () => h('div', { class: 'sp-body' }, stage.wait = loading(link ? 'One moment.' : request.ticket ? 'Opening your request from chat. Nothing is saved without your review.' : 'Working out what to do. Nothing is saved without your review.'), box) }
    openSheet(stage)
    const mine = sheet
    const home = btn('Open my Spaces', () => { S.archived = false; closeSheet({ to: { v: 'list' } }) })
    const refuse = (...kids) => { stage.title.textContent = 'Not done'; stage.wait.hidden = true; say(stage, ...kids) }
    async function run() {
      const job = mine.job = {}
      mine.busy = true
      stage.title.textContent = stage.name
      stage.wait.hidden = false
      say(stage)
      const here = () => sheet === mine && mine.job === job
      let token = ''
      try {
        const r = (await api({ op: 'assistant', ...request })).result
        const review = plain(r) && r.type === 'review' && plain(r.review) ? r.review : null
        if (review && typeof review.token === 'string') token = review.token
        if (!here()) { if (token) drop(token); return }
        const next = answer(r, review, request.intent)
        mine.busy = false
        next()
      } catch (e) {
        // Refused before Ruby looked at it, so the link still works once access is back.
        if (request.ticket && e.kind !== 'hold' && WALLS.has(e.kind) && !waiting) waiting = { ticket: request.ticket }
        if (link && WALLS.has(e.kind) && !waiting) { waiting = { news: true }; address() }
        if (!here()) return
        mine.busy = false
        if (token) drop(token)
        if (!(e instanceof Fail)) e = new Fail('bad')
        const again = btn('Try again', () => { if (!mine.busy) run() })
        if (link && e.kind === 'missing') {
          refuse('You have no Tech News space yet, or it was archived.', h('div', { class: 'sp-tools' }, btn('Make a tech news page', () => { sheet.stages.pop(); ask({ intent: { action: 'news' } }) }, { class: 'sp-btn is-main' }), home))
          return void (stage.title.textContent = 'No Tech News to open')
        }
        if (link && !LOST.has(e.kind) && e.kind !== 'busy') return refuse('Ruby could not open Tech News from this link. Nothing was changed.', reference(e), home)
        if (LOST.has(e.kind) || e.kind === 'busy') return refuse(`${message(e)[0]}. Nothing was saved.`, reference(e), again)
        if (request.ticket && ['unknown_ticket', 'expired', 'invalid_request'].includes(e.code)) return refuse('This link has run out or was already used. Ask Ruby for it again in chat, or type it on your Spaces page. Nothing was saved.', reference(e), home)
        if (WHY[e.code]) return refuse(`${WHY[e.code]} Nothing was saved.`, reference(e))
        if (e.kind === 'stale') return refuse('This space changed on another device. Nothing was saved.', again)
        if (e.kind === 'missing') return refuse('Ruby found no space or entry by that name. Check the name and ask again. Nothing was saved.', reference(e))
        if (e.kind === 'limit') return refuse('This is too long or over a size limit. Nothing was saved.', reference(e))
        refuse('Ruby could not tell what to do with that. Name the space and the change, for example “Add Netflix at $24.99 to Subscriptions”. Nothing was saved.', reference(e))
      }
    }
    return run()
  }
  // What to do with Ruby's answer. Anything that is not exactly one of the four agreed kinds is refused.
  function answer(r, review, intent) {
    if (review) {
      const c = review.change
      const layout = (d) => plain(d) && Array.isArray(d.fields) && Array.isArray(d.widgets)
      const fits = !(intent && intent.action === 'open') && review.ok === true && review.token && typeof review.token === 'string' && plain(c) && typeof c.kind === 'string' && Object.hasOwn(VERBS, c.kind) &&
        (c.kind === 'create' || typeof c.id === 'string' && Number.isInteger(c.rev)) && (!['create', 'revise'].includes(c.kind) || layout(c.definition)) &&
        (!['add', 'update'].includes(c.kind) || plain(c.values)) && (!['update', 'remove'].includes(c.kind) || typeof c.row === 'string') &&
        (!intent || !Object.hasOwn(LEADS, intent.action) || LEADS[intent.action] === c.kind)
      if (!fits) throw new Fail('bad')
      const there = c.kind === 'create' || S.view.v === 'space' && S.view.id === c.id && S.space && !S.space.loading && S.space.rev === c.rev
      // A change to a space is reviewed on top of that space, read again, so was and now are both Ruby's.
      return there ? () => { sheet.stages.pop(); showReview(review, S.space) } : () => { waiting = { review }; closeSheet({ to: { v: 'space', id: c.id } }) }
    }
    if (plain(r) && r.type === 'list') return () => { said(); S.archived = false; closeSheet({ to: { v: 'list' } }) }
    if (plain(r) && r.type === 'open' && typeof r.id === 'string' && r.id) return () => { said(); closeSheet({ to: { v: 'space', id: r.id } }) }
    if (plain(r) && r.type === 'choose' && typeof r.question === 'string' && r.question && Array.isArray(r.choices) && r.choices.length &&
      r.choices.every((c) => plain(c) && typeof c.label === 'string' && c.label.trim() && plain(c.intent) && typeof c.intent.action === 'string')) {
      return () => { sheet.stages.pop(); openSheet({ name: r.question, build: () => h('div', { class: 'sp-body' },
        h('ul', { class: 'sp-menu' }, r.choices.map((c) => h('li', null, h('button', { type: 'button', class: 'sp-row', click: () => { if (!sheet.busy) ask({ intent: c.intent }) } }, h('span', null, h('b', null, own(c.label))))))),
        h('p', { class: 'sp-hint' }, 'Nothing is saved without your review.')) }) }
    }
    throw new Fail('bad')
  }

  // ---- Changes: build, preview, review, confirm ----
  // make(space) returns the change against the space as it is now, so "use the latest" can rebuild it on a newer revision
  // instead of forcing an old one through. From a form the preview runs behind its button; otherwise a small stage waits.
  async function propose(make, opts = {}) {
    let stage = opts.stage
    if (!stage) {
      const box = h('div', { role: 'alert' })
      stage = { name: 'Checking…', box, waiting: true, build: () => h('div', { class: 'sp-body' }, stage.wait = loading('Ruby is preparing this change.'), box) }
      openSheet(stage)
    }
    const mine = sheet
    const job = {}
    sheet.job = job
    busy(stage, 'Checking…')
    say(stage)
    if (stage.waiting) { stage.title.textContent = stage.name; stage.wait.hidden = false }
    const here = () => sheet === mine && mine.job === job
    const refuse = (...kids) => { busy(stage, ''); if (stage.waiting) { stage.title.textContent = 'Not changed'; stage.wait.hidden = true } say(stage, ...kids) }
    try {
      if (S.view.v === 'space' && (opts.latest || !S.space)) {
        const fresh = await fetchSpace(S.view.id, here)
        if (!here()) return
        seq += 1
        adopt(fresh)
        Object.assign(S, { notice: fresh.partial ? new Fail('partial') : null, wall: null })
        render()
      }
      const space = S.space
      const change = make(space)
      const r = await api({ op: 'preview', change })
      if (!here()) { if (typeof r.token === 'string') drop(r.token); return }
      const want = { describe: 'create', redesign: 'revise' }[change.kind] || change.kind
      const got = r.change
      const same = plain(got) && got.kind === want && ['id', 'rev', 'row'].every((k) => change[k] === undefined || got[k] === change[k])
      if (typeof r.token !== 'string' || !r.token) throw new Fail('bad')
      if (!same || (got.kind === 'create' || got.kind === 'revise') && !(plain(got.definition) && Array.isArray(got.definition.fields) && Array.isArray(got.definition.widgets)) || (got.kind === 'add' || got.kind === 'update') && !plain(got.values)) { drop(r.token); throw new Fail('bad') }
      busy(stage, '')
      if (stage.waiting) sheet.stages.pop()
      openSheet(reviewStage(r, space, make, opts))
    } catch (e) {
      if (!here()) return
      if (e instanceof Gone) return refuse(e.message, opts.stage ? null : btn('Close', () => pop()))
      if (!(e instanceof Fail)) e = new Fail('bad')
      const again = (latest) => btn(latest ? 'Use the latest version' : 'Try again', () => { if (!sheet.busy) propose(make, { ...opts, stage, latest }) })
      if (stage.waiting) stage.wait.hidden = true
      if (e.kind === 'stale') return refuse('This space changed on another device. Nothing was saved.', again(true))
      if (e.kind === 'missing') return refuse('This space or entry no longer exists. Nothing was saved.', reference(e))
      if (WHY[e.code]) return refuse(`${WHY[e.code]} Nothing was saved.`, reference(e))
      if (e.kind === 'refused') return refuse('Ruby did not accept this change. Nothing was saved.', reference(e))
      if (e.kind === 'invalid') return refuse(opts.invalid || 'Ruby did not accept this change. Nothing was saved.', reference(e))
      if (e.kind === 'limit') return refuse('This is over a size limit. Shorten it or remove something first. Nothing was saved.', reference(e))
      refuse(`${message(e)[0]}. Nothing was saved.`, reference(e), opts.stage ? null : again(false))
    }
  }
  const drop = (token) => { api({ op: 'cancel', token }).catch(() => {}) }   // it also runs out by itself

  function reviewStage(r, space, make, opts) {
    const change = r.change
    const verb = VERBS[change.kind]
    const token = r.token
    const box = h('div', { role: 'alert' })
    const clock = h('p', { class: 'sp-hint' })
    const main = btn(verb.go, confirm, { class: `sp-btn ${verb.danger ? 'is-bad' : 'is-main'} is-wide` })
    const stage = { name: verb.title, box, main }
    // The phone's clock may be wrong, so an implausible expiry falls back to the full two minutes from now.
    const left = isNum(r.expires) ? r.expires - Date.now() / 1000 : 0
    const seconds = left > 0 && left <= REVIEW_SECONDS ? left : REVIEW_SECONDS
    const born = performance.now()
    let spent = false
    const timer = setInterval(tick, 1000)
    function tick() {
      const rest = Math.ceil(seconds - (performance.now() - born) / 1000)
      if (rest <= 0) return expired()
      clock.textContent = rest <= 30 ? `This review closes in ${rest} seconds.` : 'Nothing is saved until you tap the button below.'
    }
    const end = () => { spent = true; clearInterval(timer) }
    const swap = (...kids) => { end(); clock.textContent = ''; main.hidden = true; say(stage, ...kids) }
    const redo = (label, latest) => btn(label, () => { if (sheet.busy) return; sheet.stages.pop(); const under = sheet.stages.at(-1); if (under) draw(); propose(make, { ...opts, latest, stage: under && under === opts.stage ? under : undefined }) }, { class: 'sp-btn is-main is-wide' })
    function expired() { if (!spent && !sheet.saving) swap('This review ran out. Nothing was saved.', redo('Review again', false)) }
    stage.stop = end
    stage.leave = () => { if (!spent) { end(); drop(token) } }
    async function confirm() {
      // A quick double tap on the button before this one must not land here.
      if (spent || sheet.busy || performance.now() - born < 400) return
      end()
      const mine = sheet
      mine.saving = true
      busy(stage, verb.busy)
      let saved
      try {
        saved = await api({ op: 'confirm', token })
      } catch (e) {
        if (sheet !== mine) return   // access was lost and everything is closed
        mine.saving = false
        busy(stage, '')
        if (!(e instanceof Fail)) e = new Fail('bad')
        if (e.kind === 'applied') { if (opts.saved) opts.saved(); finish(null); return toast(verb.done) }
        if (e.kind === 'stale') return swap('This space changed on another device while you were reviewing. Nothing was saved.', redo('Use the latest version', change.kind !== 'create'))
        if (e.kind === 'expired') return swap('This review is no longer valid. Nothing was saved by it.', redo('Review again', change.kind !== 'create'))
        // No clear answer: it may have been saved. Never send it again from here: the steps of a counter are dropped, and
        // every way out of this review reads the space again before anything of it is shown. Typed words stay in their form.
        if (LOST.has(e.kind)) {
          if (opts.saved) opts.saved()
          stage.check = (popped) => {
            if (!retreat()) return finish(null, { popped, unsure: true })
            if (change.kind === 'create') S.archived = false
            load(false)
          }
          return swap('The answer was lost, so this may or may not have been saved. Check before you try again.', btn('Check now', () => stage.check(), { class: 'sp-btn is-main is-wide' }))
        }
        if (WHY[e.code]) return swap(`${WHY[e.code]} Nothing was saved.`, reference(e))
        return swap('Ruby did not save this change.', reference(e), redo('Review again', change.kind !== 'create'))
      }
      if (sheet !== mine) return
      if (opts.saved) opts.saved()
      finish(saved)
    }
    function finish(saved, { popped, unsure } = {}) {
      sheet.saving = false
      sheet.busy = false
      const opens = saved && (change.kind === 'create' || change.kind === 'duplicate') && typeof saved.id === 'string'
      if (opens) { closeSheet({ to: { v: 'space', id: saved.id } }); S.ui.made = change.kind === 'create' }
      else if (change.kind === 'archive' || change.kind === 'create') { S.archived = false; closeSheet({ to: { v: 'list' } }) } else { closeSheet({ popped }); load(!unsure) }
      if (saved) toast(verb.done)
    }
    stage.build = () => {
      const extra = Object.keys(change).filter((k) => k !== 'kind' && !KEYS[change.kind].includes(k))
      tick()
      return h('div', { class: 'sp-stage' }, h('div', { class: 'sp-body' },
        typeof r.summary === 'string' && r.summary ? h('p', { class: 'sp-said', dir: 'auto' }, r.summary) : null, verb.note ? h('p', { class: 'sp-soft' }, verb.note) : null, facts(change, space),
        change.kind === 'create' && newsFocus(change.definition) ? h('p', { class: 'sp-soft' }, 'New headlines every day at 7:00 AM and a short morning brief are both off until you turn them on in the space, under Coverage and updates. Refresh works either way.') : null,
        extra.length ? h('p', { class: 'sp-err' }, `Ruby also included: ${extra.join(', ')}. See the exact change below.`) : null,
        h('details', { class: 'sp-fold', open: extra.length > 0 }, h('summary', null, 'Exact change'), h('pre', { class: 'sp-raw', dir: 'ltr' }, JSON.stringify(change, null, 2)))),
      h('div', { class: 'sp-foot' }, box, clock, main))
    }
    return stage
  }

  // What the change does, in words, from the change Ruby returned (never from what was typed here).
  const fact = (name, ...kids) => h('div', null, h('dt', null, own(name)), h('dd', null, kids))
  const moved = (was, now) => [h('del', null, h('span', { class: 'vh' }, 'Was '), own(was)), h('ins', null, h('span', { class: 'vh' }, 'Now '), own(now))]
  const fieldText = (f) => `${labelOf(f)} (${TYPES[f.type] || f.type}${Array.isArray(f.options) ? `: ${f.options.join(', ')}` : ''})`
  const widgetText = (def, w) => {
    const name = (k) => { const f = fieldOf(def, k); return f ? labelOf(f) : k }
    const uses = [w.field, w.group].filter(Boolean).map(name).join(', ')
    return `${WIDGETS[w.type] || w.type}: ${w.title || ''}${uses ? ` (${uses})` : ''}`
  }
  const lines = (list) => h('ul', null, list.map((x) => h('li', null, own(x))))
  function facts(change, space) {
    const list = h('dl', { class: 'sp-facts' })
    const kind = change.kind
    if (kind === 'create') {
      const d = change.definition
      if (newsFocus(d)) list.append(fact('Name', own(d.title)), fact('Coverage', FOCUS[newsFocus(d)]))
      else list.append(fact('Name', own(d.title)), fact('Each entry has', lines(d.fields.map(fieldText))), fact('Shown as', lines(d.widgets.map((w) => widgetText(d, w)))))
    } else if (kind === 'revise') {
      const a = space.definition, b = change.definition
      if (a.title !== b.title) list.append(fact('Name', moved(a.title, b.title)))
      for (const f of b.fields) {
        const old = fieldOf(a, f.key)
        if (!old) list.append(fact('New field', own(fieldText(f))))
        else if (fieldText(old) !== fieldText(f)) list.append(fact('Changed field', moved(fieldText(old), fieldText(f))))
      }
      for (const f of a.fields) if (!fieldOf(b, f.key)) list.append(fact('Removed field', own(fieldText(f))))
      const was = a.widgets.map((w) => widgetText(a, w)), now = b.widgets.map((w) => widgetText(b, w))
      if (JSON.stringify(was) !== JSON.stringify(now)) list.append(fact('Shown as', h('del', null, h('span', { class: 'vh' }, 'Was '), lines(was)), h('ins', null, h('span', { class: 'vh' }, 'Now '), lines(now))))
      if (!list.children.length) list.append(fact('Layout', 'No visible difference. See the exact change below.'))
    } else if (kind === 'add' || kind === 'update') {
      const row = kind === 'update' && space.rows.find((x) => x.id === change.row)
      if (row) list.append(fact('Entry', own(rowName(space.definition, row))))
      for (const [key, v] of Object.entries(change.values)) {
        const f = fieldOf(space.definition, key) || { key, type: 'text' }
        list.append(fact(labelOf(f), row ? moved(show(f, row.values[key]), show(f, v)) : own(show(f, v))))
      }
    } else if (kind === 'remove') {
      const row = space.rows.find((x) => x.id === change.row)
      for (const f of space.definition.fields) if (row && !isBlank(row.values[f.key])) list.append(fact(labelOf(f), own(show(f, row.values[f.key]))))
    } else if (kind === 'preferences') {
      const pin = (v) => v ? 'Yes' : 'No'
      if (space.pinned !== change.pinned) list.append(fact('Pinned', moved(pin(space.pinned), pin(change.pinned))))
      if (space.visibility !== change.visibility) list.append(fact('Show it', moved(SHOWN[space.visibility] || space.visibility, SHOWN[change.visibility] || change.visibility)))
      if (!list.children.length) list.append(fact('Settings', 'No visible difference.'))
    } else list.append(fact('Space', own(space.title)))
    return list
  }

  // ---- Forms ----
  function input(f, value) {
    const id = uid(), hint = `${id}-e`
    const err = h('p', { id: hint, class: 'sp-err', hidden: true })
    let ctl, extra = null
    const start = f.type === 'bool' ? value === true : isBlank(value) ? '' : f.type === 'money' && isNum(value) ? centsText(value) : String(value)
    if (f.type === 'bool') {
      ctl = h('input', { id, type: 'checkbox', checked: start })
      return { f, ctl, el: h('div', { class: 'sp-field' }, h('label', { class: 'sp-check', for: id }, ctl, own(labelOf(f)))), touched: () => ctl.checked !== start, read: () => ({ value: ctl.checked }) }
    }
    const common = { id, class: 'sp-in', 'aria-describedby': hint, dir: f.type === 'text' || f.type === 'note' ? 'auto' : null }
    if (f.type === 'note') ctl = h('textarea', { ...common, maxlength: '8000', rows: '4' })
    else if (f.type === 'enum') ctl = h('select', common, h('option', { value: '' }, 'Not set'), (f.options || []).map((o) => h('option', { value: o }, o)))
    else if (f.type === 'date') ctl = h('input', { ...common, type: 'date' })
    else if (f.type === 'number' || f.type === 'money') {
      ctl = h('input', { ...common, type: 'text', inputmode: 'decimal', autocomplete: 'off', placeholder: f.type === 'money' ? '0.00' : null })
      // The iPhone number pad has no minus key.
      extra = h('button', { type: 'button', class: 'sp-btn', 'aria-label': `Switch plus or minus for ${labelOf(f)}`, click: () => { ctl.value = /^\s*[-\u2212]/.test(ctl.value) ? ctl.value.replace(/^\s*[-\u2212]/, '') : `-${ctl.value.trim()}`; ctl.focus() } }, '+/\u2212')
    } else ctl = h('input', { ...common, type: 'text', maxlength: '2000', autocomplete: 'off' })
    ctl.value = start
    const read = () => {
      if (ctl.validity && ctl.validity.badInput) return { error: 'Enter a full date.' }
      const text = ctl.value
      if (f.type === 'number' || f.type === 'money') return text.trim() ? parseNumber(text, f.type === 'money') : { blank: true }
      return text.trim() ? { value: text } : { blank: true }
    }
    const check = () => { const e = read().error || ''; err.textContent = e; err.hidden = !e; if (e) ctl.setAttribute('aria-invalid', 'true'); else ctl.removeAttribute('aria-invalid'); return !e }
    ctl.addEventListener('blur', check)
    ctl.addEventListener('input', () => { if (!err.hidden) check() })
    return { f, ctl, check, read, touched: () => ctl.value !== start || !!(ctl.validity && ctl.validity.badInput), el: h('div', { class: 'sp-field' }, h('label', { for: id }, own(labelOf(f))), extra ? h('div', { class: 'sp-pair' }, ctl, extra) : ctl, err) }
  }

  function entrySheet(row) {
    const space = S.space
    const def = space.definition
    if (space.archived) {
      return openSheet({ name: rowName(def, row), build: () => h('div', { class: 'sp-body' }, h('dl', { class: 'sp-facts' }, def.fields.filter((f) => !isBlank(row.values[f.key])).map((f) => fact(labelOf(f), own(show(f, row.values[f.key])))))) })
    }
    const fields = def.fields.map((f) => input(f, row ? row.values[f.key] : null))
    const form = def.widgets.find((w) => w.type === 'form')
    const submit = (stage) => {
      const wrong = fields.filter((x) => x.touched() && x.check && !x.check())
      if (wrong.length) { say(stage, wrong.length === 1 ? 'One field needs attention.' : `${wrong.length} fields need attention.`); return wrong[0].ctl.focus() }
      const touched = fields.filter((x) => x.touched())
      const values = {}
      for (const x of touched) {
        const got = x.read()
        if (!got.blank) values[x.f.key] = got.value
        else if (row) values[x.f.key] = x.f.type === 'text' || x.f.type === 'note' ? '' : null   // cleared on purpose
      }
      if (!Object.keys(values).length) return say(stage, row ? 'Nothing has changed yet.' : 'Fill in at least one field.')
      propose((s) => {
        for (const x of touched) {
          const f = fieldOf(s.definition, x.f.key)
          if (!f || f.type !== x.f.type) throw new Gone(`The field “${labelOf(x.f)}” changed on another device. Close this form and open it again.`)
        }
        if (!row) return { kind: 'add', id: s.id, rev: s.rev, values }
        findRow(s, row.id)
        return { kind: 'update', id: s.id, rev: s.rev, row: row.id, values }
      }, { stage, invalid: 'Ruby did not accept one of these values. Nothing was saved.' })
    }
    const remove = row && btn('Remove entry', () => { if (!sheet.busy) propose((s) => { findRow(s, row.id); return { kind: 'remove', id: s.id, rev: s.rev, row: row.id } }) }, { class: 'sp-btn is-bad' })
    openSheet(formStage(row ? rowName(def, row) : form && form.title ? form.title : 'Add entry', fields.map((x) => x.el), { submit, typed: () => fields.some((x) => x.touched()), after: remove }))
  }

  function area(label, props, hintText) {
    const id = uid()
    const ctl = h('textarea', { id, class: 'sp-in', dir: 'auto', 'aria-describedby': hintText ? `${id}-h` : null, ...props })
    return { ctl, el: h('div', { class: 'sp-field' }, h('label', { for: id }, label), ctl, hintText ? h('p', { id: `${id}-h`, class: 'sp-hint' }, hintText) : null) }
  }
  function createSheet(text) {
    const a = area('What do you want to keep track of?', { rows: '4', maxlength: '4000' }, 'Name the details that matter, such as dates, amounts or stages.')
    a.ctl.value = text || ''
    const start = a.ctl.value
    const chips = h('div', null, h('p', { class: 'sp-lab' }, 'Start from an example'), h('div', { class: 'sp-chips' }, EXAMPLES.map(([name, t]) => btn(name, () => { a.ctl.value = t; a.ctl.focus() }))))
    const typed = () => a.ctl.value !== start && !!a.ctl.value.trim() && !EXAMPLES.some(([, t]) => t === a.ctl.value)
    a.ctl.addEventListener('input', () => { chips.hidden = typed() })   // an example must not replace someone's own words
    openSheet(formStage('New space', a.el, {
      typed,
      after: [chips, h('button', { type: 'button', class: 'sp-link', click: () => { if (!sheet.busy) templateStage() } }, 'Use a template instead')],
      submit: (stage) => {
        const words = a.ctl.value.trim()
        if (!words) { say(stage, 'Say what this space is for.'); return a.ctl.focus() }
        propose(() => ({ kind: 'describe', text: words }), { stage, invalid: 'Ruby could not turn that into a space. Name what each entry should hold, for example “books with title, author and date read”.' })
      }
    }))
  }
  function templateStage() {
    const a = area('Template', { rows: '8', class: 'sp-in is-code', dir: 'ltr', spellcheck: 'false', autocapitalize: 'off', autocomplete: 'off' }, 'Paste a template copied from another space. It holds a layout only, never entries.')
    openSheet(formStage('Use a template', a.el, {
      typed: () => !!a.ctl.value.trim(),
      submit: (stage) => {
        let d = null
        try { d = JSON.parse(a.ctl.value) } catch { /* reported below */ }
        if (!plain(d) || d.schema !== SCHEMA) { say(stage, 'That is not a Ruby Spaces template. Copy the whole template and paste it again.'); return a.ctl.focus() }
        propose(() => ({ kind: 'create', definition: d }), { stage, invalid: 'Ruby did not accept this template. Nothing was saved.' })
      }
    }))
  }

  function optionsSheet() {
    const space = S.space
    const simple = (kind) => () => propose((s) => ({ kind, id: s.id, rev: s.rev }))
    const item = (name, text, click) => h('li', null, h('button', { type: 'button', class: 'sp-row', click: () => { if (!sheet.busy) click() } }, h('span', null, h('b', null, name), h('small', null, text))))
    // Renaming or adding fields would turn the front page back into an ordinary table, so those two are not offered there.
    const news = newsFocus(space.definition), ready = news && newsReady()
    openSheet({ name: 'Space options', build: () => h('div', { class: 'sp-body' }, h('ul', { class: 'sp-menu' },
      space.archived ? item('Restore space', 'Move it back to your active spaces', simple('restore')) : [
        news ? ready && [item('Coverage and updates', 'Topics, interests, daily updates and the morning brief', newsSettings),
          item('Bookmark or share', 'Copy a link that opens Tech News', () => openSheet({ name: 'Keep Tech News handy', build: () => h('div', { class: 'sp-body' }, keepView()) }))]
          : [item('Change with words', 'Add a field, a chart or a new layout', redesignStage), item('Rename', 'Change the name of this space', renameStage)],
        item('Pin and schedule', 'Choose when it shows in your list', preferencesStage), item('Undo last change', 'Reverse the latest change made by hand', simple('undo'))],
      item('Duplicate', 'Make a separate copy with its entries', simple('duplicate')), item('Copy as template', 'Share the layout without any entries', exportStage),
      space.archived ? null : item('Archive', 'Put it away without deleting anything', simple('archive')))) })
  }
  function redesignStage() {
    const a = area('What should change?', { rows: '4', maxlength: '4000' }, 'For example: add a due date, or add a chart of cost.')
    openSheet(formStage('Change with words', a.el, {
      typed: () => !!a.ctl.value.trim(),
      submit: (stage) => {
        const words = a.ctl.value.trim()
        if (!words) { say(stage, 'Say what should change.'); return a.ctl.focus() }
        propose((s) => ({ kind: 'redesign', id: s.id, rev: s.rev, text: words }), { stage, invalid: 'Ruby could not turn that into a change. Name the field or view to add, rename or remove.' })
      }
    }))
  }
  function renameStage() {
    const id = uid()
    const start = S.space.title
    const ctl = h('input', { id, class: 'sp-in', type: 'text', maxlength: '100', dir: 'auto', autocomplete: 'off', value: start })
    openSheet(formStage('Rename', h('div', { class: 'sp-field' }, h('label', { for: id }, 'Name'), ctl), {
      typed: () => ctl.value !== start,
      submit: (stage) => {
        const title = ctl.value.trim()
        if (!title || title === start) { say(stage, title ? 'The name has not changed yet.' : 'Enter a name.'); return ctl.focus() }
        propose((s) => ({ kind: 'revise', id: s.id, rev: s.rev, definition: { ...s.definition, title } }), { stage })
      }
    }))
  }
  function preferencesStage() {
    const space = S.space
    const name = uid()
    const pin = h('input', { type: 'checkbox', checked: space.pinned === true })
    const picks = Object.entries({ always: 'Every day', weekdays: 'Weekdays', weekends: 'Weekends', hidden: 'Never, keep it folded away' }).map(([v, label]) => [v, label, h('input', { type: 'radio', name, value: v, checked: v === space.visibility })])
    const chosen = () => (picks.find((p) => p[2].checked) || picks[0])[0]
    const changed = () => pin.checked !== (space.pinned === true) || chosen() !== space.visibility
    openSheet(formStage('Pin and schedule', [h('label', { class: 'sp-check' }, pin, 'Pin to the top'), h('fieldset', { class: 'sp-field' }, h('legend', null, 'Show it'), picks.map(([, label, r]) => h('label', { class: 'sp-check' }, r, label)))], {
      typed: changed,
      submit: (stage) => {
        if (!changed()) return say(stage, 'Nothing has changed yet.')
        const pinned = pin.checked, visibility = chosen()
        propose((s) => ({ kind: 'preferences', id: s.id, rev: s.rev, pinned, visibility }), { stage })
      }
    }))
  }
  function exportStage() {
    const id = S.space.id
    const box = h('div', { role: 'status' }, 'Preparing the template…')
    const stage = { name: 'Copy as template', build: () => h('div', { class: 'sp-body' }, h('p', { class: 'sp-soft' }, 'This is the layout only. It has no entries and gives no one access.'), box) }
    openSheet(stage)
    const here = () => sheet && sheet.stages.includes(stage)
    api({ op: 'export', id }).then((r) => {
      if (!here()) return
      if (!plain(r.definition)) throw new Fail('bad')
      const a = area('Template', { rows: '8', class: 'sp-in is-code', dir: 'ltr', readonly: true })
      a.ctl.value = JSON.stringify(r.definition, null, 2)
      const said = h('p', { role: 'status', class: 'sp-soft' })
      const copy = btn('Copy template', async () => {
        try { await navigator.clipboard.writeText(a.ctl.value); said.textContent = 'Copied.' } catch { a.ctl.focus(); a.ctl.select(); said.textContent = 'Selected. Use your phone’s Copy command.' }
      }, { class: 'sp-btn is-main is-wide' })
      box.removeAttribute('role')
      box.className = 'sp-quiz'
      box.replaceChildren(a.el, copy, said)
    }).catch((e) => {
      if (!here()) return
      if (!(e instanceof Fail)) e = new Fail('bad')
      box.replaceChildren(h('p', { class: 'sp-err' }, WHY[e.code] || `${message(e)[0]}. ${message(e)[1]}`))
    })
  }

  // ---- Start ----
  function styles() {
    // A constructed stylesheet needs no style-src exception from the page's content policy.
    try {
      const sheetCss = new CSSStyleSheet()
      sheetCss.replaceSync(CSS)
      document.adoptedStyleSheets = [...document.adoptedStyleSheets, sheetCss]
    } catch { document.head.append(h('style', null, CSS)) }
  }
  function viewport() {
    const v = window.visualViewport
    if (!v) return
    const fit = () => {
      const st = document.documentElement.style
      const zoomed = Math.abs(v.scale - 1) > 0.01   // a pinch zoom is not a keyboard
      st.setProperty('--vvh', zoomed ? '100dvh' : `${Math.round(v.height)}px`)
      st.setProperty('--kb', zoomed ? '0px' : `${Math.max(0, Math.round(innerHeight - v.height - v.offsetTop))}px`)
    }
    v.addEventListener('resize', fit)
    v.addEventListener('scroll', fit)
    fit()
  }
  function start() {
    root = document.getElementById('spaces')
    if (!root) return
    if (!document.querySelector('meta[name=viewport]')) document.head.append(h('meta', { name: 'viewport', content: 'width=device-width, initial-scale=1, viewport-fit=cover' }))
    styles()
    page = h('div', { class: 'sp-page' })
    const used = (e) => { const el = e.target.closest && e.target.closest('[data-k]'); lastKey = el ? el.dataset.k : null }
    page.addEventListener('click', used, true)
    page.addEventListener('change', used, true)
    toastBox = h('div', { class: 'sp-toast', role: 'status' })
    dialog = h('dialog', { class: 'sp-sheet',
      cancel: (e) => { e.preventDefault(); if (sheet) pop() },
      keydown: (e) => { if (e.key === 'Escape' && !e.isComposing) { e.preventDefault(); if (sheet) pop() } },
      click: (e) => { if (e.target === dialog && sheet) pop() } })
    root.replaceChildren(page, toastBox, dialog)
    viewport()
    if (misled()) {
      // Nothing else starts. The next link tapped in this tab may change only the fragment, so that is cleared as well.
      const clear = () => history.replaceState(null, '', location.pathname + location.search)
      clear()
      window.addEventListener('hashchange', clear)
      return page.replaceChildren(h('main', { class: 'sp-wall' }, MESSAGES.address.map((text, i) => h(i ? 'p' : 'h1', null, text))))
    }
    window.addEventListener('popstate', onPop)
    // Coming back to the page checks again: access may have been withdrawn or the data changed elsewhere.
    // With a sheet open only the live section is taken from the answer, so the work in the sheet stays as it was; a refusal
    // still clears everything.
    const back = () => {
      if (document.visibilityState !== 'visible') return
      if (!sheet) return load(true)
      const check = S.view.v === 'space' ? showSpace(S.view.id) : api({ op: 'list' })
      check.catch(() => {})
    }
    document.addEventListener('visibilitychange', back)
    window.addEventListener('pageshow', (e) => { if (e.persisted) back() })
    window.addEventListener('hashchange', () => fromChat())
    const st = history.state || {}
    const link = chatLink()
    if (link) waiting = { ticket: link }; else if (linked(st)) waiting = { news: true }
    go((st.v === 'sheet' ? st.under : st) || {}, 'replaceState')
    if (link === '') toast(BROKEN_LINK)
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start, { once: true }); else start()
})()
