// Every phantom command, for the rare things without a screen.
import { html, useState, useMemo, useRef, useEffect, useData, load, oops } from './lib.js';
import { Btn, Problem, Empty, confirm, startJob } from './ui.js';
import { Log, Answer } from './jobs.js';

/** Split like a shell would: quotes keep words together. Null when a quote isn't closed. */
export function words(s) {
  const out = [];
  let cur = '', q = '', any = false;
  for (let i = 0; i < s.length; i++) {
    const c = s[i];
    if (q) { if (c === q) q = ''; else if (c === '\\' && q === '"' && '"\\'.includes(s[i + 1])) cur += s[++i]; else cur += c; }
    else if (c === '"' || c === "'") { q = c; any = true; }
    else if (c === '\\' && i + 1 < s.length) cur += s[++i];
    else if (/\s/.test(c)) { if (cur || any) out.push(cur); cur = ''; any = false; }
    else cur += c;
  }
  if (cur || any) out.push(cur);
  return q ? null : out;
}
const full = (c) => [c.group, c.name].filter(Boolean).join(' ');

function Run({ c }) {
  const [args, setArgs] = useState('');
  const [id, setId] = useState(null);
  const jobs = useData(id ? '/api/jobs' : null).data?.jobs;
  const job = id && jobs?.find((j) => j.id === id);
  const argv = words(args);
  const go = async (e) => {
    e.preventDefault();
    if (!argv || (c.needs_args && !argv.length)) return;
    const line = `phantom ${full(c)} ${args}`.trim();
    if (c.publishes && !argv.some((a) => a === '--dry-run' || a === '--help') && !await confirm({ title: 'This goes public', body: 'Other people will see the result of this command.', list: [line], yes: 'Run and publish' })) return;
    const j = await startJob({ type: 'command', argv: [...full(c).split(' '), ...argv], title: line.replace(/^phantom /, '') }, true);
    load('/api/jobs'); setId(j?.id);
  };
  const run = (e) => go(e).catch(oops);
  return html`<section class="cmd"><h2>${full(c)}</h2><pre class="usage">${c.usage || 'Takes no options.'}</pre>
    ${c.interactive ? html`<p class="say">This one asks questions while it runs, so it needs a terminal. Run it there:</p><pre class="usage">phantom ${full(c)}</pre>`
      : html`<form onSubmit=${run}><label class="field"><span>Options</span><input class="mono" value=${args} spellcheck="false" autocomplete="off" placeholder=${c.needs_args ? 'Needed for this one' : 'Optional'} onInput=${(e) => setArgs(e.target.value)} aria-invalid=${!argv} /></label>
        <p class=${argv ? 'hint' : 'err'}>${!argv ? 'A quote is not closed.' : 'Put quotes around text with spaces.'}</p><div class="row"><${Btn} kind="go" class="big" type="submit" disabled=${!argv || (c.needs_args && !argv.length)}>${c.publishes ? 'Run and publish' : 'Run'}<//>${c.publishes && html`<small class="dim">Asks once more first.</small>`}</div></form>`}
    ${job && html`<h3>${{ running: 'Running', queued: 'In line', done: 'Finished', failed: 'Failed', cancelled: 'Stopped', needs_answer: 'Has a question', waiting_pc: 'Waiting for the PC' }[job.status]}</h3>${job.status === 'needs_answer' && html`<${Answer} job=${job} />`}<${Log} key=${job.id} job=${job} />`}</section>`;
}
export default function Commands() {
  const { data, error, reload } = useData('/api/commands');
  const [q, setQ] = useState('');
  const [at, setAt] = useState(null);
  const list = useRef(null);
  const all = data?.commands || [];
  const hits = useMemo(() => { const w = q.toLowerCase().split(/\s+/).filter(Boolean); return all.filter((c) => w.every((x) => `${full(c)} ${c.usage}`.toLowerCase().includes(x))); }, [data, q]);
  const cur = hits.find((c) => full(c) === at) || hits[0];
  useEffect(() => { list.current?.querySelector('[aria-current=true]')?.scrollIntoView({ block: 'nearest' }); }, [cur]);
  const keys = (e) => { const d = e.key === 'ArrowDown' ? 1 : e.key === 'ArrowUp' ? -1 : 0; if (d && hits.length) { e.preventDefault(); setAt(full(hits[Math.max(0, Math.min(hits.length - 1, hits.indexOf(cur) + d))])); } };
  let g = null;
  return html`<div class="page fill commands"><header class="top"><h1>All commands</h1><input type="search" autofocus placeholder="Search" aria-label="Search commands" value=${q} onInput=${(e) => { setQ(e.target.value); setAt(null); }} onKeyDown=${keys} /></header>
    ${error && !data && html`<${Problem} error=${error} retry=${reload} />`}
    ${data && (hits.length ? html`<div class="pair"><ul class="clist" ref=${list}>${hits.map((c) => { const head = c.group !== g; g = c.group; return html`${head && html`<li class="qh" key=${'g' + g}>${g || 'general'}</li>`}<li key=${full(c)}><button type="button" class="item hov" aria-current=${c === cur} onClick=${() => setAt(full(c))}><span>${c.name}</span>${(c.publishes || c.interactive) && html`<small>${c.publishes ? 'publishes' : 'terminal'}</small>`}</button></li>`; })}</ul><${Run} key=${full(cur)} c=${cur} /></div>` : html`<${Empty} icon="search" title="No match">No command has "${q}" in it.<//>`)}</div>`;
}
