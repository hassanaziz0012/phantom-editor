// Every video: list grouped by stage, or a board.
import { html, useState, useMemo, useData, useKeys, when, ago, clock, toDate, size, day, plural, api, load, toast, oops, videoRoute, cls } from './lib.js';
import { Btn, Link, Thumb, Icon, Track, Bar, Tabs, run, Empty, Problem, useMore } from './ui.js';

// Most actionable first; the words say what the group is waiting for
export const STAGES = [
  [9, 'Needs Repackaging', 'a new title or thumbnail'], [6, 'Ready to Schedule', 'pick a date and upload'], [7, 'Scheduled', 'has a date, not on YouTube yet'],
  [5, 'Reviewed', 'needs title and details'], [4, 'Recorded', 'needs processing'], [3, 'Added Thumbnail', 'needs recording'],
  [2, 'Scripted', 'needs a thumbnail'], [1, 'New', 'needs an outline'], [10, 'Repurpose', 'make Shorts from it'], [8, 'Uploaded', 'done'],
];
const BOARD = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10];

function Row({ p, job }) {
  return html`<li class="vrow"><${Link} class="pic" to=${videoRoute(p.id)} tabindex="-1" aria-hidden="true"><${Thumb} src=${p.thumb} w=${240} /><//>
    <div class="body"><${Link} class="t" to=${videoRoute(p.id)}>${p.title || p.name}<//>
      ${job ? html`<div class="working"><${Bar} v=${job.progress} /><small>${job.progress_text || (job.status === 'running' ? 'Working on it' : 'In line')}</small></div>` : html`<p>${p.next}</p>`}</div>
    <div class="len" title="Length">${p.duration != null && clock(p.duration)}</div><div class="when">${p.public_at && toDate(p.public_at) > new Date() ? when(p.public_at) : p.uploaded_date ? day(p.uploaded_date) : ago(p.updated)}</div>
    <${Track} steps=${p.steps} />
    <div class="acts">${p.action && !job && html`<${Btn} onClick=${() => run(p.action, p).catch(oops)}>${p.action.label}<//>`}</div></li>`;
}

function Group({ stage: [n, name, hint], list, jobs, all }) {
  const [open, setOpen] = useState(n !== 8);
  const show = open || all ? list : list.slice(0, 5);
  const [lim, sentinel] = useMore(show.length);
  return html`<section class="group"><h2>${name}<span>${hint}</span><b>${list.length}</b></h2>
    <ul class="rows">${show.slice(0, lim).map((p) => html`<${Row} key=${p.id} p=${p} job=${jobs[p.job]} />`)}</ul>${sentinel}
    ${show.length < list.length && html`<${Btn} kind="plain" icon="down" onClick=${() => setOpen(true)}>Show ${list.length - show.length} more<//>`}</section>`;
}

function Board({ projects, jobs }) {
  return html`<div class="board" tabindex="0" aria-label="Board, scrolls sideways">${BOARD.map((n) => {
    const s = STAGES.find((x) => x[0] === n), list = projects.filter((p) => p.stage_num === n);
    return html`<section key=${n} class=${cls(!list.length && 'none')}><h2>${s[1]}<b>${list.length}</b></h2><ul>${list.slice(0, 40).map((p) => html`<li key=${p.id}><${Link} to=${videoRoute(p.id)}><${Thumb} src=${p.thumb} w=${320} dur=${p.duration} /><span class="t">${p.title || p.name}</span>${jobs[p.job] ? html`<${Bar} v=${jobs[p.job].progress} />` : n !== 8 && html`<small>${p.next}</small>`}<//></li>`)}</ul></section>`;
  })}</div>`;
}

function Recordings({ data }) {
  const [pick, setPick] = useState({});
  if (!data?.recordings?.length) return null;
  const assign = async (r) => {
    await api('POST', '/api/recordings/assign', { file: r.file, project: pick[r.file] });
    toast('Recording filed', pick[r.file]);
    load('/api/recordings'); load('/api/projects');
  };
  return html`<section class="recs"><h2>${plural(data.recordings.length, 'recording')} to file</h2><ul class="rows">${data.recordings.map((r) => html`<li key=${r.file}>
    <span class="thumb kind recording_unsorted"><${Icon} n="recording" fill /></span><span class="t"><b>${when(r.recorded_at)}</b><small>${size(r.size)}${r.has_mistakes ? ', mistakes marked' : ''}</small></span>
    ${r.writing ? html`<small class="dim">Still recording</small>` : html`<select aria-label=${'Video for the recording from ' + when(r.recorded_at)} value=${pick[r.file] || ''} onChange=${(e) => setPick({ ...pick, [r.file]: e.target.value })}><option value="" disabled>Which video is this?</option>${(data.candidates || []).map((c) => html`<option key=${c.id || c} value=${c.id || c}>${c.name || c.id || c}</option>`)}</select>
    <${Btn} disabled=${!pick[r.file]} onClick=${() => assign(r)}>File it<//>`}</li>`)}</ul></section>`;
}

export default function Videos({ state, newVideo }) {
  const { data, error, reload } = useData('/api/projects');
  const recs = useData('/api/recordings');
  const [view, setView] = useState(() => localStorage.videosView || 'list');
  const [q, setQ] = useState('');
  useKeys({ b: () => change(view === 'list' ? 'board' : 'list') });
  const change = (v) => { localStorage.videosView = v; setView(v); };
  const jobs = Object.fromEntries((state?.jobs || []).filter((j) => ['running', 'queued'].includes(j.status)).map((j) => [j.id, j]));
  const all = recs.data || recs.error ? data?.projects : null; // both at once, so the list doesn't jump
  const hits = useMemo(() => { const w = q.toLowerCase().split(/\s+/).filter(Boolean); return (all || []).filter((p) => w.every((x) => `${p.title || ''} ${p.name} ${p.stage_name}`.toLowerCase().includes(x))); }, [all, q]);
  return html`<div class=${cls('page videos', view)}><header class="top"><h1>Videos</h1>
      <input type="search" placeholder="Filter" aria-label="Filter videos" value=${q} onInput=${(e) => setQ(e.target.value)} />
      <${Tabs} label="View" class="seg" value=${view} onChange=${change} items=${[['list', 'List'], ['board', 'Board']]} />
      <${Btn} icon="plus" onClick=${newVideo}>New video<//></header>
    ${error && !all && html`<${Problem} error=${error} retry=${reload} />`}
    ${view === 'list' && !q && html`<${Recordings} data=${recs.data} />`}
    ${all && (!all.length ? html`<${Empty} icon="videos" title="No videos yet" action=${html`<${Btn} kind="go" onClick=${newVideo}>New video<//>`}>Make the first one and its outline opens right away.<//>`
      : !hits.length ? html`<${Empty} icon="search" title="No match">No video has "${q}" in its name.<//>`
      : view === 'board' ? html`<${Board} projects=${hits} jobs=${jobs} />`
      : STAGES.map((s) => { const list = hits.filter((p) => p.stage_num === s[0]); return list.length ? html`<${Group} key=${s[0]} stage=${s} list=${list} jobs=${jobs} all=${!!q} />` : null; }))}</div>`;
}
