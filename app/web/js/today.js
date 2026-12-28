// What needs him now.
import { html, useData, longDate, ago, when, num, short, pct, oops, videoRoute, plural, cls } from './lib.js';
import { Btn, Link, Thumb, Icon, Bar, run, Empty } from './ui.js';

const KIND_ICON = { job_failed: 'warn', claude_question: 'ask', recording_unsorted: 'videos', shorts_pick: 'shorts', shorts_review: 'shorts', shorts_post: 'shorts', ideas_review: 'ideas', upload_window: 'channel', schedule_gap: 'channel', sheets_error: 'warn', peer_offline: 'offline' };

export function Verdict({ next }) {
  if (!next) return html`<p class="dim">No upload advice yet.</p>`;
  const now = next.verdict === 'upload_now', slot = next.suggested_slot;
  return html`<p class="verdict">${now ? 'Good time to upload' : next.verdict === 'wait' ? (slot ? html`Wait until <b>${when(slot)}</b>` : 'Wait for now') : "Can't tell yet"}</p>
    <p class="dim">${now ? `The last video has gone quiet.${slot ? ` Best slot: ${when(slot)}.` : ''}` : next.verdict === 'wait' ? 'The last video is still getting pushed.' : 'The channel numbers are behind.'}</p>`;
}
export function Delta({ now, was, points }) {
  if (now == null || was == null || (!points && !was)) return null;
  const d = points ? now - was : ((now - was) / Math.abs(was)) * 100;
  if (Math.abs(d) < 0.05) return html`<small class="delta">same</small>`;
  return html`<small class=${cls('delta', d > 0 ? 'up' : 'down')}>${d > 0 ? '+' : '−'}${Math.abs(d).toFixed(points || Math.abs(d) < 10 ? 1 : 0)}${points ? ' pts' : '%'}</small>`;
}

function Item({ a, first, thumbs }) {
  const id = a.project || decodeURIComponent((a.action?.route || '').match(/\/video\/([^/]+)/)?.[1] || '');
  const act = (x) => run(x, a).catch(oops);
  const pic = id ? html`<${Thumb} src=${thumbs[id]} w=${first ? 640 : 240} eager=${first} />` : html`<span class="thumb blank"><${Icon} n=${KIND_ICON[a.kind] || 'today'} s=${first ? 28 : 20} /></span>`;
  return html`<li class=${cls('need', first && 'first', !id && 'bare')}>
    ${id ? html`<${Link} to=${videoRoute(id)} class="pic" tabindex="-1" aria-hidden="true">${pic}<//>` : html`<span class="pic">${pic}</span>`}
    <div class="body"><h2>${a.title}</h2><p>${a.detail}</p></div>
    <div class="acts">${a.action && html`<${Btn} kind=${first ? 'go' : ''} onClick=${() => act(a.action)}>${a.action.label}<//>`}
      ${a.secondary && html`<${Btn} kind="plain" onClick=${() => act(a.secondary)}>${a.secondary.label}<//>`}</div></li>`;
}

export default function Today({ state: st }) {
  const { data } = useData('/api/projects');
  if (!st) return html`<div class="page" />`;
  const thumbs = Object.fromEntries((data?.projects || []).map((p) => [p.id, p.thumb]));
  const live = (st.jobs || []).filter((j) => ['running', 'queued', 'waiting_pc'].includes(j.status));
  const c = st.channel, t = c?.totals, p = c?.previous, v = c?.newest_video || c?.last_video || c?.newest || c?.video;
  const list = st.today || [];
  return html`<div class="page today"><header class="top"><h1>Today</h1><p>${longDate(new Date())}</p></header>
    <div class="split"><section aria-label="Needs you">
      ${list.length ? html`<ul class="needs">${list.map((a, i) => html`<${Item} key=${a.id} a=${a} first=${i === 0} thumbs=${thumbs} />`)}</ul>`
        : html`<${Empty} title="All clear" action=${html`<div class="row"><${Link} class="btn" to="/ideas">Look through ideas<//><${Link} class="btn plain" to="/videos">All videos<//></div>`}>Nothing needs you right now.${live.length ? ` ${plural(live.length, 'job')} still going.` : ''}${c?.next_upload?.suggested_slot ? ` Next good upload slot: ${when(c.next_upload.suggested_slot)}.` : ''}<//>`}
    </section>
    <aside class="brief">
      ${live.length > 0 && html`<section><h3>Working on</h3><ul class="live">${live.slice(0, 6).map((j) => html`<li key=${j.id}><${Link} to=${'/jobs/' + j.id}><span class="t">${j.title}</span>
        ${j.status === 'running' ? html`<${Bar} v=${j.progress} /><small><span>${j.progress_text || 'Running'}</span>${j.progress != null && html`<b>${Math.round(j.progress * 100)}%</b>`}</small>` : html`<small>${j.status === 'waiting_pc' ? 'Waiting for the PC' : 'In line'}</small>`}<//></li>`)}</ul></section>`}
      <section><h3>Next upload</h3><${Verdict} next=${c?.next_upload} /></section>
      ${v && html`<section><h3>Last video</h3><a class="last" href=${v.project ? '#' + videoRoute(v.project) : '#/channel'}><${Thumb} src=${v.thumb || thumbs[v.project]} w=${240} /><span><b class="t">${v.title}</b><small>${ago(v.published)}</small></span></a>
        <dl class="nums"><div><dt>Views</dt><dd>${short(v.views)}</dd></div><div><dt>Clicked</dt><dd>${pct(v.ctr)}</dd></div><div><dt>Watched</dt><dd>${pct(v.avg_view_pct)}</dd></div></dl></section>`}
      ${t && html`<section><h3><${Link} to="/channel">Channel, last 28 days<//></h3><dl class="lines">
        <div><dt>Views</dt><dd>${num(t.views)} <${Delta} now=${t.views} was=${p?.views} /></dd></div>
        <div><dt>Subscribers</dt><dd>${t.subscribers > 0 ? '+' : ''}${num(t.subscribers)} <${Delta} now=${t.subscribers} was=${p?.subscribers} /></dd></div>
        <div><dt>Click rate</dt><dd>${pct(t.ctr)} <${Delta} now=${t.ctr} was=${p?.ctr} points /></dd></div></dl></section>`}
    </aside></div></div>`;
}
