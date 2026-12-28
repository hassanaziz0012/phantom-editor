// Autopilot, notifications, machines.
import { html, useData, useState, api, patch, load, toast, oops, ago, plural, cls } from './lib.js';
import { Btn, Switch, Time, Problem } from './ui.js';

const AUTO = [['refresh', 'Keep numbers fresh', 'Checks the channel, the sheets and your folders in the background.'], ['process', 'Process new recordings', 'Starts on its own when a recording is filed and any mistakes are cut.'], ['plan_shorts', 'Find Shorts', 'Asks Claude for candidates after each upload.'], ['fetch_ideas', 'Fetch ideas', 'Collects new video ideas regularly.']];
const TELL = [['jobs', 'Jobs', 'When something finishes, fails or has a question.'], ['upload_window', 'Time to upload', 'When the last video has gone quiet.'], ['underperforming', 'Video underperforming', 'When a new video gets fewer clicks than usual.'], ['daily', 'Waiting on you', 'One summary a day, only if something waits.']];

const Files = ({ names = [] }) => html`<ul class="names">${names.slice(0, 30).map((n) => html`<li key=${n}>${n}</li>`)}${names.length > 30 && html`<li>and ${names.length - 30} more</li>`}</ul>`;

export default function Settings({ state }) {
  const { data: s, error, reload } = useData('/api/settings');
  const [model, setModel] = useState(null);
  if (error && !s) return html`<div class="page"><${Problem} error=${error} retry=${reload} /></div>`;
  if (!s) return html`<div class="page" />`;
  const save = (group, change) => {
    const part = group ? { [group]: change } : change;
    patch('/api/settings', (d) => (group ? { ...d, [group]: { ...d[group], ...change } } : { ...d, ...change }));
    api('PATCH', '/api/settings', part).catch((e) => { oops(e); load('/api/settings'); });
  };
  const m = state?.machine, peer = m?.peer;
  const sync = () => api('POST', '/api/refresh', { what: 'sync' }).then(() => toast('Syncing now'));
  const goal = s.schedule_goal_per_week ?? 0;
  return html`<div class="page settings"><header class="top"><h1>Settings</h1></header>
    <section><h2>Autopilot</h2><p class="dim">What may start without a click. Nothing is ever published on its own.</p><div>${AUTO.map(([k, l, h]) => html`<${Switch} key=${k} label=${l} hint=${h} on=${s.autopilot?.[k]} onChange=${(v) => save('autopilot', { [k]: v })} />`)}</div></section>
    <section><h2>Notifications</h2><p class="dim">Everything else just shows up in the app.</p><div>${TELL.map(([k, l, h]) => html`<${Switch} key=${k} label=${l} hint=${h} on=${s.notify?.[k]} onChange=${(v) => save('notify', { [k]: v })} />`)}
      <div class="inline">Daily summary at <${Time} label="Daily summary at" value=${s.notify?.daily_at || '10:30'} disabled=${!s.notify?.daily} onChange=${(daily_at) => save('notify', { daily_at })} /></div></div></section>
    <section><h2>Schedule goal</h2><p class="dim">Today tells you when the week ahead has fewer.</p><div class="row stepper"><${Btn} icon="minus" label="One less" disabled=${goal <= 0} onClick=${() => save(null, { schedule_goal_per_week: goal - 1 })} /><b>${goal}</b><${Btn} icon="plus" label="One more" disabled=${goal >= 14} onClick=${() => save(null, { schedule_goal_per_week: goal + 1 })} /><span>${goal === 1 ? 'video' : 'videos'} a week</span></div></section>
    <section><h2>Claude</h2><p class="dim">Runs on your plan login.</p><div>
      <label class="field"><span>Model</span><input list="models" value=${model ?? s.claude?.model ?? ''} placeholder="Your Claude Code default" onInput=${(e) => setModel(e.target.value)} onBlur=${() => { if (model != null && model.trim() !== (s.claude?.model || '')) save('claude', { model: model.trim() }); setModel(null); }} /><datalist id="models">${['opus', 'sonnet', 'haiku'].map((x) => html`<option value=${x} />`)}</datalist></label>
      <label class="field"><span>What it may do</span><select value=${s.claude?.permission_mode || 'auto'} onChange=${(e) => save('claude', { permission_mode: e.target.value })}><option value="auto">Decide for itself, with safety checks</option><option value="acceptEdits">Edit files, nothing riskier</option><option value="plan">Only look and plan</option>${!['auto', 'acceptEdits', 'plan', undefined, ''].includes(s.claude?.permission_mode) && html`<option value=${s.claude.permission_mode}>${s.claude.permission_mode}</option>`}</select></label></div></section>
    <section><h2>Machines</h2><p class="dim">Small files stay the same on both.</p><div class="machines">
      ${m && html`<p><i class="dot on" /><span><b>${m.name}</b><small>${m.role === 'pc' ? 'The PC. Heavy work runs here.' : 'The laptop, this one.'}${m.demo ? ' Demo data, nothing here is real.' : ''}</small></span></p>`}
      ${peer ? html`<p><i class=${cls('dot', peer.online ? 'on' : 'off')} /><span><b>${peer.name}</b><small>${peer.online ? 'Connected' : `Offline, last seen ${ago(peer.last_seen)}`}. ${peer.syncing ? 'Syncing now.' : peer.last_sync ? `Last synced ${ago(peer.last_sync)}.` : 'Not synced yet.'}</small></span><${Btn} disabled=${peer.syncing || !peer.online} onClick=${sync}>Sync now<//></p>
        ${peer.problem && html`<div class="problem"><span><b>Syncing has a problem.</b> ${peer.problem}</span></div>`}
        ${peer.conflicts > 0 && html`<div class="problem"><span><b>${plural(peer.conflicts, 'file')} changed on both machines.</b> The newer version is in place. The other is kept next to it with "conflict" in its name.<${Files} names=${peer.conflict_files} /></span></div>`}
        ${peer.deleted?.length > 0 && html`<details class="gone"><summary>${plural(peer.deleted.length, 'file or folder', 'files or folders')} deleted on one machine only</summary><p class="dim">Nothing is deleted on the other one for you.</p><${Files} names=${peer.deleted} /></details>`}` : html`<p class="dim">No second machine is set up.</p>`}</div></section></div>`;
}
