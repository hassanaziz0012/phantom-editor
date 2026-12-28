// Ideas: one at a time, or as a list.
import { html, useState, useRef, useMemo, useData, useKeys, api, load, patch, toast, oops } from './lib.js';
import { Btn, Out, Tabs, Key, NewVideo, Problem, Empty, useMore } from './ui.js';

const TYPE = (t) => ({ youtube: 'YouTube', x: 'X', reddit: 'Reddit', comments: 'Comments', comment: 'Comments', outlier: 'Outliers' }[(t || '').toLowerCase()] || (t ? t[0].toUpperCase() + t.slice(1).replace(/[_-]/g, ' ') : 'Other'));
const said = (i) => (i.source || '').replace(/https?:\/\/\S+/g, '').trim();
const Src = ({ i }) => (i.source_url ? html`<${Out} to=${i.source_url}>${TYPE(i.source_type)}<//>` : html`<span>${TYPE(i.source_type)}</span>`);

export default function Ideas() {
  const { data, error, reload } = useData('/api/ideas');
  const [view, setView] = useState(() => localStorage.ideasView || 'one');
  const [type, setType] = useState('');
  const [show, setShow] = useState('open');
  const [q, setQ] = useState('');
  const [reason, setReason] = useState('');
  const [want, setWant] = useState(null); // the idea on screen, by id, so undo and new arrivals can't shift it
  const [last, setLast] = useState(null);
  const [make, setMake] = useState(null);
  const undo = useRef([]), why = useRef(null);
  const all = data?.ideas || [];
  const types = [...new Set(all.map((i) => i.source_type || ''))].sort();
  const mine = useMemo(() => all.filter((i) => !type || (i.source_type || '') === (type === '-' ? '' : type)), [data, type]);
  const open = useMemo(() => mine.filter((i) => !i.decision).sort((a, b) => (b.score || 0) - (a.score || 0)), [mine]);
  const at = Math.max(0, open.findIndex((i) => i.id === want));
  const cur = open[at];

  const send = (i, change) => {
    const before = { decision: i.decision || '', reason: i.reason || '' };
    const put = (x) => patch('/api/ideas', (d) => ({ ...d, ideas: d.ideas.map((y) => (y.id === i.id ? { ...y, ...x } : y)) }));
    put(change);
    api('PATCH', `/api/ideas/${encodeURIComponent(i.id)}`, change).then(() => load('/api/state'), (e) => { put(before); oops(e); });
    return before;
  };
  const decide = (i, decision) => {
    if (!i) return;
    undo.current.push({ i, before: send(i, { decision, ...(reason.trim() ? { reason: reason.trim() } : {}) }) });
    setReason(''); setLast({ i, decision });
    setWant((open[at + 1] || open[0]).id);
  };
  const back = () => { const u = undo.current.pop(); if (!u) return toast('Nothing to undo'); send(u.i, u.before); setLast(null); setWant(u.i.id); };
  const one = view === 'one';
  const move = (d) => { if (!one || open.length < 2) return false; setWant(open[(at + d + open.length) % open.length].id); setReason(''); };
  const D = (d) => () => (one && cur ? decide(cur, d) : false);
  useKeys({ y: D('Yes'), n: D('No'), m: D('Maybe'), r: () => { if (!one) return false; why.current?.focus(); }, j: () => move(1), k: () => move(-1), ArrowRight: () => move(1), ArrowLeft: () => move(-1), z: back, 'ctrl+z': back });
  const rows = useMemo(() => { const w = q.toLowerCase().split(/\s+/).filter(Boolean); return mine.filter((i) => (show === 'open' ? !i.decision : show === 'all' || i.decision === show) && w.every((x) => `${i.idea} ${i.source}`.toLowerCase().includes(x))).sort((a, b) => (b.score || 0) - (a.score || 0)); }, [mine, show, q]);
  const [lim, more, reset] = useMore(rows.length);
  if (error && !data) return html`<div class="page"><${Problem} error=${error} retry=${reload} /></div>`;
  return html`<div class="page desk ideas"><header class="top"><h1>Ideas</h1>
      <${Tabs} class="seg" label="View" value=${view} onChange=${(v) => { localStorage.ideasView = v; setView(v); }} items=${[['one', 'One at a time'], ['list', 'List']]} />
      <span class="grow" />${data?.pending_writes > 0 && html`<small class="dim">Saving ${data.pending_writes} to the sheet</small>`}
      <select aria-label="Where ideas come from" value=${type} onChange=${(e) => { setType(e.target.value); setWant(null); reset(); }}><option value="">All sources</option>${types.map((t) => html`<option key=${t} value=${t || '-'}>${TYPE(t)}</option>`)}</select></header>
    ${data?.error && html`<${Problem} error=${data.error} />`}
    ${data && one && (cur ? html`<div class="triage"><section class="card" key=${cur.id}><small class="dim">${at + 1} of ${open.length}</small><h2>${cur.idea}</h2>
        <p class="meta"><span class="chip"><${Src} i=${cur} /></span>${cur.score != null && html`<span class="chip">Score ${cur.score}</span>`}${cur.formats?.length > 0 && html`<span class="chip">${cur.formats.join(', ')}</span>`}</p>
        <p class="quote">${said(cur)}</p>
        <div class="yn"><${Btn} kind="go" onClick=${() => decide(cur, 'Yes')}>Yes <${Key} k="Y" /><//><${Btn} onClick=${() => decide(cur, 'Maybe')}>Maybe <${Key} k="M" /><//><${Btn} onClick=${() => decide(cur, 'No')}>No <${Key} k="N" /><//></div>
        <input ref=${why} class="reason" placeholder="Reason, if it helps (R)" aria-label="Reason" value=${reason} maxlength="300" onInput=${(e) => setReason(e.target.value)} onKeyDown=${(e) => { if (e.key === 'Enter' || e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); e.target.blur(); } }} /></section>
      <aside><h3>After this</h3><ol>${open.slice(at + 1, at + 7).map((i, n) => html`<li key=${i.id}><button type="button" class="hov" onClick=${() => setWant(i.id)}>${i.idea}</button></li>`)}</ol>${open.length <= at + 1 && html`<p class="dim">This is the last one.</p>`}</aside></div>`
      : html`<${Empty} icon="ideas" title="All ideas sorted" action=${html`<${Btn} onClick=${() => { setShow('Yes'); setView('list'); }}>See your yes list<//>`}>New ones show up here when they reach the sheet.<//>`)}
    ${one && html`<div class="lastline" role="status">${last && html`<span><b>${last.decision}</b> ${last.i.idea}</span>${last.decision === 'Yes' && html`<${Btn} icon="plus" onClick=${() => setMake(last.i)}>Make it a video<//>`}<${Btn} kind="plain" icon="undo" onClick=${back}>Undo<//>`}</div>`}
    ${data && !one && html`<div class="bar2"><${Tabs} class="line" label="Decision" value=${show} onChange=${(v) => { setShow(v); reset(); }} items=${[['open', 'Undecided', open.length], ['Yes', 'Yes', mine.filter((i) => i.decision === 'Yes').length], ['Maybe', 'Maybe', mine.filter((i) => i.decision === 'Maybe').length], ['No', 'No', mine.filter((i) => i.decision === 'No').length], ['all', 'All', mine.length]]} /><input type="search" placeholder="Filter" aria-label="Filter ideas" value=${q} onInput=${(e) => { setQ(e.target.value); reset(); }} /></div>
      ${rows.length ? html`<ul class="ilist rows">${rows.slice(0, lim).map((i) => html`<li key=${i.id}><b class="sc">${i.score ?? ''}</b><div><p>${i.idea}</p><small><${Src} i=${i} /> ${said(i)}</small>${i.reason && html`<small>Your reason: ${i.reason}</small>`}</div>
        <div class="tri" role="group" aria-label="Decision">${['Yes', 'Maybe', 'No'].map((d) => html`<button key=${d} type="button" class="hov" aria-pressed=${i.decision === d} onClick=${() => { undo.current.push({ i, before: send(i, { decision: i.decision === d ? '' : d }) }); }}>${d}</button>`)}</div>
        <${Btn} kind="plain" icon="plus" title="Make it a video" onClick=${() => setMake(i)}>Video<//></li>`)}</ul>${more}` : html`<p class="dim pad">Nothing here.</p>`}`}
    ${make && html`<${NewVideo} idea=${make} onClose=${() => setMake(null)} />`}</div>`;
}
