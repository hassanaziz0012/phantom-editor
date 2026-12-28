// The one review screen before a video goes out.
import { html, useState, api, go, load, toast, projectPath, videoRoute, when, ago, toInput, fromInput, toDate, pubDate, plural } from './lib.js';
import { Btn, Link, Icon, Switch, When } from './ui.js';
import { YouTubeCard } from './project.js';

export default function Upload({ p, state }) {
  const u = p.upload || {}, m = p.metadata || {};
  const planned = pubDate(u.publish_at || m.publishDate) || null;
  const slot = state?.channel?.next_upload?.suggested_slot;
  const [mode, setMode] = useState(planned ? 'date' : slot && toDate(slot) > new Date() ? 'date' : 'now');
  const [at, setAt] = useState(toInput(planned || slot));
  const [on, setOn] = useState({ x: true, substack: true, email: true });
  const [checks, setChecks] = useState(true);
  const [err, setErr] = useState('');
  const date = mode === 'date' ? toDate(at) : null;
  const badDate = mode === 'date' && (!date ? 'Pick a date and time.' : date <= new Date() ? 'That time has passed. Pick a later one.' : '');
  const posts = [on.x, on.substack, on.email].filter(Boolean).length;
  const then = posts === 1 && on.email ? '1 email' : posts ? plural(posts, 'post') : '';
  const label = (date && !badDate ? `Upload and schedule for ${when(date)}` : 'Upload and publish now') + (then ? `, then ${then}` : '');
  const problems = u.problems || [];
  const text = (u.post_text || m.tweetTemplate || '').replaceAll('{title}', m.title || p.title || '').replaceAll('{url}', 'youtu.be/…');
  const title = m.title || p.title;
  const send = async () => {
    setErr('');
    try {
      const job = await api('POST', `${projectPath(p.id)}/upload`, { keep_checks: checks, announce: on, publish_at: date ? fromInput(at) : null });
      load('/api/state'); load('/api/projects');
      toast('Upload started', title, 'info', { route: '/jobs' + (job?.id ? '/' + job.id : '') });
      go(videoRoute(p.id));
    } catch (e) { setErr(e.message); }
  };
  const flip = (k) => (v) => setOn({ ...on, [k]: v });
  return html`<div class="page upload"><header class="phead"><${Link} class="back" to=${videoRoute(p.id)}><${Icon} n="left" />${p.name}<//><h1>Review and upload</h1></header>
    ${p.yt_url && html`<div class="problem"><${Icon} n="warn" /><span>This video is already on YouTube. Uploading again makes a second copy.</span></div>`}
    <div class="cols"><section>
      ${problems.length > 0 && html`<div class="fix" role="alert"><h3><${Icon} n="warn" />Fix before uploading</h3><ul>${problems.map((x) => html`<li key=${x}>${x}</li>`)}</ul></div>`}
      ${u.warnings?.length > 0 && html`<ul class="warns">${u.warnings.map((x) => html`<li key=${x}><${Icon} n="warn" />${x}</li>`)}</ul>`}
      <fieldset><legend>When</legend>
        <label class="radio"><input type="radio" name="when" checked=${mode === 'date'} onChange=${() => setMode('date')} /><span>On a date</span></label>
        ${mode === 'date' && html`<div class="indent"><${When} label="Goes public" value=${at} onChange=${setAt} /><p class=${badDate ? 'err' : 'hint'}>${badDate || `${ago(date)}. It stays private until then.`}</p>
          ${slot && toInput(slot) !== at && toDate(slot) > new Date() && html`<${Btn} kind="plain" onClick=${() => setAt(toInput(slot))}>Use the best slot, ${when(slot)}<//>`}</div>`}
        <label class="radio"><input type="radio" name="when" checked=${mode === 'now'} onChange=${() => setMode('now')} /><span>Now, public right away</span></label></fieldset>
      <fieldset><legend>Tell people</legend><p class="hint">${date ? 'These wait until the video is public, then Today asks you to send them.' : 'These go out as soon as the video is up.'}</p>
        <${Switch} label="Post to X" on=${on.x} onChange=${flip('x')} /><${Switch} label="Post to Substack" on=${on.substack} onChange=${flip('substack')} />
        ${(on.x || on.substack) && html`<blockquote><small>${[on.x && 'X', on.substack && 'Substack'].filter(Boolean).join(' and ')}</small>${text || 'No post text yet. Add it under Details.'}</blockquote>`}
        <${Switch} label="Email your list" on=${on.email} onChange=${flip('email')} />
        ${on.email && html`<blockquote><small>Email</small><b>${title}</b><span>${(m.description || '').split('\n\n')[0]}</span><em>With a link to the video.</em></blockquote>`}</fieldset>
      <label class="check"><input type="checkbox" checked=${checks} onChange=${(e) => setChecks(e.target.checked)} />Check picture and sound before uploading</label>
      <div class="sendbar"><${Btn} kind="go" class="big" disabled=${problems.length > 0 || u.ready === false || !!badDate || !!p.job} onClick=${send}>${label}<//>
        ${p.job ? html`<p class="hint">Something is still running for this video.</p>` : err ? html`<p class="err" role="alert">${err}</p>` : problems.length > 0 && html`<p class="hint">Fix the ${problems.length === 1 ? 'problem' : 'problems'} above first.</p>`}</div></section>
    <aside class="preview" aria-label="Preview">
      <${YouTubeCard} p=${p} title=${title} date=${date && !badDate ? `Goes public ${when(date)}` : 'Goes public right after the upload'} />
      <div class="row"><${Link} class="btn plain" to=${videoRoute(p.id, 'package')}>Change title or thumbnail<//><${Link} class="btn plain" to=${videoRoute(p.id, 'details')}>Change description<//></div>
      <h3>Description</h3><pre class="desc" tabindex="0">${u.description_preview || m.description || 'No description yet.'}</pre></aside></div></div>`;
}
