// Work in progress and what already ran.
import { html, useState, useEffect, useRef, useData, api, load, go, on, ago, toDate, clock, oops, cls } from './lib.js';
import { Btn, Link, Bar, Wave, Problem, Empty, confirm, startJob } from './ui.js';

const WORD = { queued: 'In line', waiting_pc: 'Waiting for the PC', running: 'Running', done: 'Done', failed: 'Failed', needs_answer: 'Has a question', cancelled: 'Stopped' };
const LIVE = ['running', 'queued', 'waiting_pc'];
const took = (j) => { const a = toDate(j.started), b = toDate(j.finished); return a && b ? clock((b - a) / 1000) : ''; };

/** The log grows only when the engine says the job moved; `job` events are the clock. */
export function Log({ job, tall }) {
  const [text, setText] = useState('');
  const box = useRef(null), stick = useRef(true);
  const r = useRef({ from: 0, busy: false }).current;
  const pull = async () => {
    if (r.busy) { r.again = true; return; }
    r.busy = true;
    try {
      for (let more = true; more && !r.off;) {
        const d = await api('GET', `/api/jobs/${job.id}/log?from=${r.from}`);
        more = !!d.text && d.next > r.from && d.text.length > 60000;
        r.from = d.next ?? r.from; r.done = d.done;
        if (d.text) setText((t) => (t + d.text).slice(-200000));
      }
    } catch (e) { if (e.status !== 404) r.err = e; }
    r.busy = false;
    if (r.again && !r.off) { r.again = false; pull(); }
  };
  useEffect(() => { pull(); }, [job.status, job.progress, job.progress_text]);
  useEffect(() => { const off = on('job', (d) => d.id === job.id && pull()); return () => { r.off = true; off(); }; }, []);
  // A quiet command sends no events while it prints, so look now and then, only while it runs and is on screen
  useEffect(() => { if (job.status !== 'running') return; const t = setInterval(() => !document.hidden && pull(), 2000); return () => clearInterval(t); }, [job.status]);
  useEffect(() => { if (stick.current && box.current) box.current.scrollTop = box.current.scrollHeight; }, [text]);
  return html`<pre class=${cls('log', tall && 'tall')} ref=${box} tabindex="0" aria-label="Output" onScroll=${(e) => { const x = e.target; stick.current = x.scrollHeight - x.scrollTop - x.clientHeight < 40; }}>${text.replace(/\x1b\[[0-9;?]*[A-Za-z]/g, '') || (LIVE.includes(job.status) ? 'No output yet.' : 'No output.')}</pre>`;
}
export function Answer({ job }) {
  const [v, set] = useState('');
  const send = async (e) => { e.preventDefault(); if (!v.trim()) return; try { await api('POST', `/api/jobs/${job.id}/answer`, { text: v.trim() }); set(''); load('/api/jobs'); load('/api/state'); } catch (x) { oops(x); } };
  return html`<form class="answer" onSubmit=${send}><h3>Claude asks</h3><p>${job.question}</p><label class="field"><span>Your answer</span><textarea rows="3" value=${v} onInput=${(e) => set(e.target.value)} onKeyDown=${(e) => (e.ctrlKey || e.metaKey) && e.key === 'Enter' && send(e)} /></label><${Btn} kind="go" type="submit" disabled=${!v.trim()}>Send answer<//></form>`;
}
function Detail({ job }) {
  const act = (what) => async () => { const r = await api('POST', `/api/jobs/${job.id}/${what}`, {}); load('/api/jobs'); load('/api/state'); const id = r?.id || r?.job?.id; if (what === 'retry' && id && id !== job.id) go('/jobs/' + id); };
  const stop = async () => { if (await confirm({ title: 'Stop this job?', body: `${job.title} stops right away. What it already made stays.`, yes: 'Stop it', no: 'Keep going', danger: true })) await act('cancel')(); };
  const drop = async () => { await api('DELETE', `/api/jobs/${job.id}`); load('/api/jobs'); go('/jobs'); };
  return html`<section class="jobd"><header><div><h2>${job.title}</h2><p class="dim"><span class=${'chip ' + job.status}>${WORD[job.status]}</span><span>${job.finished ? ago(job.finished) : job.started ? `started ${ago(job.started)}` : ''}${took(job) && `, took ${took(job)}`}${job.machine ? ` on ${job.machine}` : ''}</span></p></div>
      <div class="row">${job.project && html`<${Link} class="btn plain" to=${'/video/' + encodeURIComponent(job.project)}>Open video<//>`}${LIVE.includes(job.status) || job.status === 'needs_answer' ? html`<${Btn} onClick=${stop}>Stop<//>` : html`${['failed', 'cancelled'].includes(job.status) && html`<${Btn} kind="go" onClick=${act('retry')}>Try again<//>`}<${Btn} kind="plain" onClick=${drop}>Remove<//>`}</div></header>
    ${job.status === 'running' && html`<div class="prog"><${Wave} v=${job.progress} /><small>${job.progress_text || 'Working on it'}${job.progress != null ? `, ${Math.round(job.progress * 100)}%` : ''}</small></div>`}
    ${job.status === 'needs_answer' && html`<${Answer} key=${job.id} job=${job} />`}
    ${job.status === 'failed' && html`<${Problem} error=${job.error || 'It stopped with an error. The output below says why.'} />`}
    ${job.result && job.status !== 'failed' && html`<p class="result">${job.result}</p>`}
    <${Log} key=${job.id} job=${job} tall />
    ${job.command && html`<details><summary>What it ran</summary><code>${job.command}</code></details>`}</section>`;
}
function Ask({ close }) {
  const [v, set] = useState('');
  const send = async (e) => { e.preventDefault(); if (!v.trim()) return; try { const j = await startJob({ type: 'claude', task: 'custom', prompt: v.trim() }, true); load('/api/jobs'); close(); if (j?.id) go('/jobs/' + j.id); } catch (x) { oops(x); } };
  return html`<form class="answer" onSubmit=${send}><label class="field"><span>What should Claude do?</span><textarea rows="3" autofocus value=${v} onInput=${(e) => set(e.target.value)} /></label><p class="hint">It works on its own and asks here if it gets stuck. It never publishes.</p><div class="row"><${Btn} kind="go" type="submit" disabled=${!v.trim()}>Start<//><${Btn} kind="plain" onClick=${close}>Cancel<//></div></form>`;
}
export default function Jobs({ route: [, id] }) {
  const { data, error, reload } = useData('/api/jobs');
  const [asking, setAsking] = useState(false);
  const jobs = data?.jobs || [];
  const groups = [['Needs you', jobs.filter((j) => j.status === 'needs_answer')], ['Now', jobs.filter((j) => LIVE.includes(j.status)).sort((a, b) => LIVE.indexOf(a.status) - LIVE.indexOf(b.status))], ['Before', jobs.filter((j) => !LIVE.includes(j.status) && j.status !== 'needs_answer').slice(0, 100)]];
  const cur = jobs.find((j) => j.id === id) || (id ? null : groups.flatMap((g) => g[1])[0]);
  return html`<div class="page fill jobs"><header class="top"><h1>Jobs</h1><span class="grow" /><${Btn} icon="ask" onClick=${() => setAsking(!asking)}>Ask Claude<//></header>
    ${error && !data && html`<${Problem} error=${error} retry=${reload} />`}${asking && html`<${Ask} close=${() => setAsking(false)} />`}
    ${data && (!jobs.length ? html`<${Empty} icon="jobs" title="Nothing has run yet">Work you start from any screen shows up here.<//>` : html`<div class="pair"><div class="jlist">${groups.map(([t, l]) => l.length > 0 && html`<section key=${t}><h3>${t}</h3><ul>${l.map((j) => html`<li key=${j.id}><${Link} class="item hov" to=${'/jobs/' + j.id} aria-current=${j === cur ? 'true' : undefined}><span class="t">${j.title}</span>${j.status === 'running' ? html`<${Bar} v=${j.progress} />` : null}<small class=${j.status}>${WORD[j.status]}${j.finished ? ` ${ago(j.finished)}` : ''}</small><//></li>`)}</ul></section>`)}</div>
      ${cur ? html`<${Detail} key=${cur.id} job=${cur} />` : html`<${Empty} title="This job is gone">It was removed from the list.<//>`}</div>`)}</div>`;
}
