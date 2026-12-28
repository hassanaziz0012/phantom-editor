// Channel numbers: one chart, the videos behind it, and when to upload next.
import { html, useState, useRef, useLayoutEffect, useData, useMemo, api, toast, num, short, pct, clock, ago, day, when, toDate, videoRoute, cls } from './lib.js';
import { Btn, Link, Out, Thumb, Problem, Empty } from './ui.js';
import { Verdict, Delta, change } from './today.js';

const METRICS = [['views', 'Views', num], ['impressions', 'Times shown', num], ['ctr', 'Click rate', pct], ['subscribers', 'Subscribers', (n) => (n > 0 ? '+' : '') + num(n)]];
const nice = (max) => { const p = 10 ** Math.floor(Math.log10(max || 1)); return [1, 1.5, 2, 3, 4, 5, 6, 8, 10].map((m) => m * p).find((x) => x >= max) || max; };

function Chart({ rows, k, f, videos }) {
  const box = useRef(null);
  const [w, setW] = useState(0);
  const [i, setI] = useState(null);
  useLayoutEffect(() => { const ro = new ResizeObserver(([e]) => setW(Math.round(e.contentRect.width))); ro.observe(box.current); return () => ro.disconnect(); }, []);
  const H = 240, L = 46, R = 10, T = 14, B = 26;
  const vals = rows.map((r) => r[k]);
  const known = vals.filter((v) => v != null);
  const top = nice(Math.max(...known, 0)), low = Math.min(0, ...known) < 0 ? -nice(-Math.min(...known)) : 0;
  const x = (n) => L + (n / Math.max(1, rows.length - 1)) * (w - L - R), y = (v) => T + (1 - (v - low) / (top - low || 1)) * (H - T - B);
  let line = '', pen = false;
  vals.forEach((v, n) => { if (v == null) { pen = false; return; } line += `${pen ? 'L' : 'M'}${x(n).toFixed(1)} ${y(v).toFixed(1)}`; pen = true; });
  const every = Math.max(1, Math.ceil(rows.length / Math.max(2, Math.floor((w - L) / 90))));
  const dots = (videos || []).map((v) => ({ v, n: rows.findIndex((r) => r.date === (v.published || '').slice(0, 10)) })).filter((d) => d.n >= 0);
  const hit = (e) => { const r = box.current.getBoundingClientRect(); setI(Math.max(0, Math.min(rows.length - 1, Math.round(((e.clientX - r.left - L) / (w - L - R)) * (rows.length - 1))))); };
  const keys = (e) => { const d = e.key === 'ArrowLeft' ? -1 : e.key === 'ArrowRight' ? 1 : 0; if (d) { e.preventDefault(); setI((n) => Math.max(0, Math.min(rows.length - 1, (n ?? rows.length - 1) + (n == null ? 0 : d)))); } };
  const out = i != null && dots.filter((d) => d.n === i);
  return html`<div class="chart" ref=${box} tabindex="0" role="group" aria-label="Daily chart. Left and right arrows read each day." onPointerMove=${hit} onPointerLeave=${() => setI(null)} onKeyDown=${keys} onBlur=${() => setI(null)}>
    ${w > 0 && html`<svg width=${w} height=${H} aria-hidden="true">
      ${[low, low + (top - low) / 2, top].map((v) => html`<g key=${v}><path class="grid" d=${`M${L} ${y(v)}H${w - R}`} /><text x=${L - 8} y=${y(v) + 4} text-anchor="end">${k === 'ctr' ? v.toFixed(v % 1 ? 1 : 0) + '%' : short(v)}</text></g>`)}
      ${rows.map((r, n) => n % every === 0 && (n === 0 || x(n) < w - 40) && html`<text key=${r.date} x=${x(n)} y=${H - 6} text-anchor=${n ? 'middle' : 'start'}>${day(r.date)}</text>`)}
      ${dots.map((d) => html`<path key=${d.v.video_id} class="pub" d=${`M${x(d.n)} ${H - B}v-7`} />`)}
      <path class="area" d=${known.length === vals.length && line ? `${line}L${x(rows.length - 1)} ${y(low)}L${x(0)} ${y(low)}Z` : ''} /><path class="plot" d=${line} />
      ${i != null && html`<path class="cross" d=${`M${x(i)} ${T}V${H - B}`} />${vals[i] != null && html`<circle cx=${x(i)} cy=${y(vals[i])} r="4" />`}`}</svg>`}
    ${i != null && html`<div class=${cls('ctip', x(i) > w * 0.7 && 'l')} style=${`left:${x(i)}px`} role="status"><b>${f(vals[i])}</b> ${day(rows[i].date)}${out.map((d) => html`<small key=${d.v.video_id}>Published: ${d.v.title}</small>`)}</div>`}</div>`;
}

const COLS = [['title', 'Video', null], ['published', 'Published', (v) => (v.scheduled ? when(v.scheduled) : day(v.published))], ['views', 'Views', (v) => num(v.views)], ['ctr', 'Click rate', (v) => pct(v.ctr)], ['impressions', 'Shown', (v) => short(v.impressions)], ['avg_view_pct', 'Watched', (v) => (v.avg_view_pct == null ? '–' : Math.round(v.avg_view_pct) + '%')], ['likes', 'Likes', (v) => num(v.likes)], ['comments', 'Comments', (v) => num(v.comments)]];
function Table({ videos }) {
  const [s, setS] = useState(['published', -1]);
  const rows = useMemo(() => [...videos].sort((a, b) => { const g = (v) => (s[0] === 'published' ? v.scheduled || v.published : v[s[0]]), x = g(a), y = g(b); return x == null ? 1 : y == null ? -1 : (x < y ? -1 : x > y ? 1 : 0) * s[1]; }), [videos, s]);
  return html`<div class="scroll"><table class="vids"><thead><tr>${COLS.map(([k, l]) => html`<th key=${k} class=${k === 'title' ? '' : 'r'} aria-sort=${s[0] === k ? (s[1] > 0 ? 'ascending' : 'descending') : undefined}><button type="button" class="hov" onClick=${() => setS([k, s[0] === k ? -s[1] : k === 'title' ? 1 : -1])}>${l}</button></th>`)}</tr></thead>
    <tbody>${rows.map((v) => html`<tr key=${v.video_id}><td><span class="vt"><${Thumb} src=${v.thumb} w=${160} />${v.project ? html`<${Link} to=${videoRoute(v.project)}>${v.title}<//>` : html`<${Out} to=${`https://www.youtube.com/watch?v=${v.video_id}`}>${v.title}<//>`}</span></td>${COLS.slice(1).map(([k, , f]) => html`<td key=${k} class="r">${f(v)}${k === 'ctr' && v.check?.needs_repackaging && html`<small class="bad">low</small>`}</td>`)}</tr>`)}</tbody></table></div>`;
}

export default function Channel() {
  const { data: d, error, reload } = useData('/api/channel');
  const [m, setM] = useState('views');
  if (error && !d) return html`<div class="page"><${Problem} error=${error} retry=${reload} /></div>`;
  if (!d) return html`<div class="page" />`;
  const t = d.totals || {}, p = d.previous, n = d.next_upload, [, , f] = METRICS.find((x) => x[0] === m);
  const refresh = () => api('POST', '/api/refresh', { what: 'channel' }).then(() => toast('Getting new numbers'));
  return html`<div class="page channel"><header class="top"><h1>Channel</h1><p>last 28 days${d.fetched_at ? `, updated ${ago(d.fetched_at)}` : ''}</p><span class="grow" /><${Btn} icon="refresh" onClick=${refresh}>Refresh<//></header>
    ${d.error && html`<${Problem} error=${d.error} />`}
    <div class="metrics" role="tablist" aria-label="Metric">${METRICS.map(([k, l, g]) => { const c = change(t[k], p?.[k], k === 'ctr'); return html`<button key=${k} type="button" role="tab" class=${cls('tile', k === m ? 'stat' : c?.worse && 'fell')} aria-selected=${k === m} onClick=${() => setM(k)}><span>${l}</span><b>${g(t[k])}</b><small>${c?.text}</small></button>`; })}</div>
    <div class="panel">${d.daily?.length ? html`<${Chart} rows=${d.daily} k=${m} f=${f} videos=${d.videos} />` : html`<${Empty} icon="channel" title="No daily numbers yet" />`}
    <p class="also">Watch time <b>${t.watch_time_hours == null ? '–' : num(t.watch_time_hours) + ' h'}</b> <${Delta} now=${t.watch_time_hours} was=${p?.watch_time_hours} /><span />Average view <b>${t.avg_view_duration_ms == null ? '–' : clock(t.avg_view_duration_ms / 1000)}</b> <${Delta} now=${t.avg_view_duration_ms} was=${p?.avg_view_duration_ms} /></p></div>
    <div class="two"><section class="panel"><h2>When to upload next</h2><${Verdict} next=${n} />
        ${n && html`<dl class="facts">${n.last_video && html`<div><dt>Last video</dt><dd>${n.last_video.title}<small>${num(n.last_video.views_last_24h)} views in the last 24 h, ${num(n.last_video.views_best_24h)} at its best</small></dd></div>`}
          ${n.ready_between?.[0] && html`<div><dt>Goes quiet</dt><dd>between ${when(n.ready_between[0])} and ${when(n.ready_between[1])}</dd></div>`}
          ${n.typical_push_hours && html`<div><dt>Usual push</dt><dd>${(n.typical_push_hours / 24).toFixed(1)} days${n.history?.length ? `, from your last ${n.history.length} videos` : ''}</dd></div>`}
          ${n.still_running?.length > 0 && html`<div><dt>Still running</dt><dd>${n.still_running.map((v) => html`<span class="ln" key=${v.video_id}>${v.title}</span>`)}</dd></div>`}
          ${n.already_scheduled?.length > 0 && html`<div><dt>Scheduled</dt><dd>${n.already_scheduled.map((v) => html`<span class="ln" key=${v.video_id}>${v.title}<small>${toDate(v.scheduled) ? when(v.scheduled) : v.scheduled}</small></span>`)}</dd></div>`}</dl>
          ${n.notes?.map((x) => html`<p class="hint" key=${x}>${x}</p>`)}`}</section>
      <section class="panel"><h2>Comments to answer${d.comments?.length > 0 && html`<b>${d.comments.length}</b>`}</h2>${d.comments?.length ? html`<ul class="comments">${d.comments.map((c) => html`<li key=${c.id}><p>${c.text}</p><small><b>${c.author}</b> on ${c.video_title}, ${toDate(c.published) ? ago(c.published) : c.published} <${Out} to=${c.url}>Answer<//></small></li>`)}</ul>` : html`<p class="dim">${d.fetched_at ? "You've answered everyone." : 'Not loaded yet.'}</p>`}</section></div>
    ${d.videos?.length > 0 && html`<section class="panel"><h2>Recent videos</h2><${Table} videos=${d.videos} /></section>`}</div>`;
}
