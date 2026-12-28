// What needs him now.
import { html, useData, longDate, ago, when, num, short, pct, oops, videoRoute, plural, cls } from './lib.js';
import { Btn, Split, Link, Thumb, Icon, Bar, Wave, run, Empty } from './ui.js';

const KIND_ICON = { job_failed: 'warn', claude_question: 'ask', recording_unsorted: 'recording', shorts_pick: 'shorts', shorts_review: 'shorts', shorts_post: 'shorts', ideas_review: 'ideas', upload_window: 'channel', schedule_gap: 'channel', sheets_error: 'warn', peer_offline: 'offline' };

export function Verdict({ next }) {
  if (!next) return html`<p class="dim">No upload advice yet.</p>`;
  const now = next.verdict === 'upload_now', slot = next.suggested_slot;
  return html`<p class="verdict">${now ? 'Good time to upload' : next.verdict === 'wait' ? (slot ? html`Wait until <b>${when(slot)}</b>` : 'Wait for now') : "Can't tell yet"}</p>
    <p class="dim">${now ? `The last video has gone quiet.${slot ? ` Best slot: ${when(slot)}.` : ''}` : next.verdict === 'wait' ? 'The last video is still getting pushed.' : 'The channel numbers are behind.'}</p>`;
}
/** How a number moved, always with a sign. `worse`: it clearly fell, by 5% or more. */
export function change(now, was, points) {
  if (now == null || was == null || (!points && !was)) return null;
  const d = points ? now - was : ((now - was) / Math.abs(was)) * 100;
  if (Math.abs(d) < 0.05) return { text: 'same', dir: '' };
  return { text: `${d > 0 ? '+' : '−'}${Math.abs(d).toFixed(points || Math.abs(d) < 10 ? 1 : 0)}${points ? ' pts' : '%'}`, dir: d > 0 ? 'up' : 'down', worse: !!was && (now - was) / Math.abs(was) <= -0.05 };
}
export function Delta({ now, was, points }) {
  const d = change(now, was, points);
  return d && html`<small class=${cls('delta', d.dir)}>${d.text}</small>`;
}
function Tile({ label, value, now, was, points, stat }) {
  const d = change(now, was, points);
  return html`<${Link} to="/channel" class=${cls('tile', stat ? 'stat' : d?.worse && 'fell')} title="Channel, last 28 days"><span>${label}</span><b>${value}</b>${d && html`<small>${d.text}${stat && d.dir ? ' on the month before' : ''}</small>`}<//>`;
}
/** Big numbers have to fit their tile: 98,765 stays, 123,456 becomes 123K. */
const big = (n, room) => (n == null || Math.abs(n) < room ? num(n) : Math.abs(n) < 1e6 ? Math.round(n / 1e3) + 'K' : (n / 1e6).toFixed(1) + 'M').replace('-', '−');

const idOf = (a) => a.project || decodeURIComponent((a.action?.route || '').match(/\/video\/([^/]+)/)?.[1] || '');
/** The video's picture, or a tile that says what kind of thing this is. */
function Pic({ a, id, thumbs, first }) {
  const kind = html`<span class=${cls('thumb', 'kind', a.kind)}><${Icon} n=${KIND_ICON[a.kind] || 'today'} s=${first ? 48 : 24} fill /></span>`;
  if (!id) return html`<span class="pic">${kind}</span>`;
  return html`<${Link} to=${videoRoute(id)} class="pic" tabindex="-1" aria-hidden="true">${thumbs && !thumbs[id] ? kind : html`<${Thumb} src=${thumbs?.[id]} w=${first ? 960 : 240} eager=${first} />`}<//>`;
}
const act = (x, a) => run(x, a).catch(oops);

function Hero({ a, thumbs }) {
  const id = idOf(a);
  return html`<article class=${cls('hero', !id && 'bare')}><${Pic} a=${a} id=${id} thumbs=${thumbs} first />
    <div class="body"><h2>${a.title}</h2><p>${a.detail}</p>
      ${a.action && html`<${Split} class="big" icon=${/\/upload$/.test(a.action.route || '') ? 'upload' : undefined} onClick=${() => act(a.action, a)} items=${a.secondary && [[a.secondary.label, () => act(a.secondary, a)]]}>${a.action.label}<//>`}</div></article>`;
}
/** Only text that got cut off needs a tooltip with all of it. */
const whole = ({ currentTarget: x }) => { x.title = x.scrollWidth > x.clientWidth || x.scrollHeight > x.clientHeight + 1 ? x.textContent : ''; };
function Item({ a, thumbs }) {
  return html`<li class="need"><${Pic} a=${a} id=${idOf(a)} thumbs=${thumbs} />
    <div class="body"><h3 onMouseEnter=${whole}>${a.title}</h3><p onMouseEnter=${whole}>${a.detail}</p></div>
    <div class="acts">${a.action && html`<${Btn} onClick=${() => act(a.action, a)}>${a.action.label}<//>`}
      ${a.secondary && html`<${Btn} kind="plain" onClick=${() => act(a.secondary, a)}>${a.secondary.label}<//>`}</div></li>`;
}

export default function Today({ state: st, find }) {
  const { data } = useData('/api/projects');
  if (!st) return html`<div class="page" />`;
  const thumbs = data && Object.fromEntries((data.projects || []).map((p) => [p.id, p.thumb]));
  const live = (st.jobs || []).filter((j) => ['running', 'queued', 'waiting_pc'].includes(j.status));
  const c = st.channel, t = c?.totals, p = c?.previous, v = c?.newest_video || c?.last_video || c?.newest || c?.video;
  const [first, ...list] = st.today || [];
  return html`<div class="page today"><section class="agenda">
      <header class="top"><h1>Today</h1><p>${longDate(new Date())}</p><button type="button" class="find" onClick=${find}><${Icon} n="search" /><span>Go to anything</span><small>Ctrl K</small></button></header>
      ${first ? html`<${Hero} key=${first.id} a=${first} thumbs=${thumbs} />`
        : html`<${Empty} title="All clear" icon="check" action=${html`<div class="row"><${Link} class="btn" to="/ideas">Look through ideas<//><${Link} class="btn plain" to="/videos">All videos<//></div>`}>Nothing needs you right now.${live.length ? ` ${plural(live.length, 'job')} still going.` : ''}${c?.next_upload?.suggested_slot ? ` Next good upload slot: ${when(c.next_upload.suggested_slot)}.` : ''}<//>`}
      ${list.length > 0 && html`<h2 id="needs">Needs you</h2><ul class="rows" aria-labelledby="needs">${list.map((a) => html`<${Item} key=${a.id} a=${a} thumbs=${thumbs} />`)}</ul>`}
    </section>
    <aside class="brief">
      ${t?.views != null && html`<section class="tiles" aria-label="Channel, last 28 days">
        <${Tile} stat label="Views, last 28 days" value=${big(t.views, 1e5)} now=${t.views} was=${p?.views} />
        <${Tile} label="Subscribers" value=${(t.subscribers > 0 ? '+' : '') + big(t.subscribers, 1e3)} now=${t.subscribers} was=${p?.subscribers} />
        <${Tile} label="Click rate" value=${pct(t.ctr)} now=${t.ctr} was=${p?.ctr} points /></section>`}
      ${live.length > 0 && html`<section class="side-card"><h2>Working on</h2><ul class="live">${live.slice(0, 6).map((j) => html`<li key=${j.id}><${Link} to=${'/jobs/' + j.id}><span class="t">${j.title}</span>${j.status === 'running' && j.progress != null && html`<b>${Math.round(j.progress * 100)}%</b>`}
        <small>${j.status === 'running' ? j.progress_text || 'Running' : j.status === 'waiting_pc' ? 'Waiting for the PC' : 'In line'}</small>${j.status === 'running' && (j.progress == null ? html`<${Bar} />` : html`<${Wave} v=${j.progress} />`)}<//></li>`)}</ul></section>`}
      ${v && html`<section class="side-card"><h2>Last video<small>${ago(v.published)}</small></h2><a class="last" href=${v.project ? '#' + videoRoute(v.project) : '#/channel'}><${Thumb} src=${v.thumb || thumbs?.[v.project]} w=${640} /><b class="t">${v.title}</b></a>
        <dl class="nums"><div><dt>Views</dt><dd>${short(v.views)}</dd></div><div><dt>Clicked</dt><dd>${pct(v.ctr)}</dd></div><div><dt>Watched</dt><dd>${pct(v.avg_view_pct)}</dd></div></dl></section>`}
      <section class="side-card"><h2>Next upload</h2><${Verdict} next=${c?.next_upload} /></section>
    </aside></div>`;
}
