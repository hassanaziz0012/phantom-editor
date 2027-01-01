//! The engine: one light process that holds everything together and answers the window, the phantom commands and the other
//! computer. Work that needs Google, YouTube or a browser runs as a separate process, so its memory is given back.
pub mod util; pub mod project; pub mod library; pub mod claude; pub mod jobs; pub mod sheets; pub mod channel; pub mod notify; pub mod autopilot; pub mod attention; pub mod api; pub mod server; pub mod previews; pub mod peer; pub mod renders; pub mod update; pub mod finished; pub mod phone;
use crate::{json::J, re};
use serde_json::{Value, json};
use std::{collections::HashMap, fs, path::{Path, PathBuf}, sync::{Mutex, OnceLock, atomic::{AtomicU16, Ordering::Relaxed}, mpsc}};
use util::*;

static ENGINE: OnceLock<Engine> = OnceLock::new();
pub fn e() -> &'static Engine { ENGINE.get().expect("the engine is made first") }
fn home(p: &str) -> PathBuf { match p.strip_prefix("~/") { Some(r) => PathBuf::from(std::env::var_os("HOME").unwrap_or_default()).join(r), None => p.into() } }
/// Where Phantom Editor itself is: the folder with the `phantom` script.
pub fn repo() -> &'static Path { static R: OnceLock<PathBuf> = OnceLock::new(); R.get_or_init(|| { if let Some(r) = std::env::var_os("PHANTOM_REPO") { return r.into() } let here = |p: &Path| p.join("phantom").is_file() && p.join("app").is_dir(); let exe = std::env::current_exe().and_then(|p| p.canonicalize()).unwrap_or_default(); exe.ancestors().find(|p| here(p)).map(Into::into).unwrap_or_else(|| std::env::current_dir().unwrap_or_default()) }) }
pub fn python() -> PathBuf { if let Some(p) = std::env::var_os("PHANTOM_PYTHON") { return p.into() } let p = repo().join(".venv/bin/python"); if p.exists() { p } else { "python3".into() } }

// ── Settings: app.json, and defaults for whatever it doesn't say ───────────
fn defaults() -> Value { json!({"autopilot": {"refresh": true, "process": true, "plan_shorts": false, "fetch_ideas": false}, "notify": {"jobs": true, "upload_window": true, "underperforming": true, "daily": true, "daily_at": "10:30"}, "schedule_goal_per_week": 3, "storage": {"delete_finished": true}, "claude": {"model": "", "permission_mode": "auto"}, "peer": {"role": "pc", "ssh_host": ""}}) }
/// `base` with its own keys taken from `extra` where it has them.
fn merge(base: &Value, extra: &Value) -> Value { let mut out = base.clone(); if let (Some(o), Some(x)) = (out.as_object_mut(), extra.as_object()) { for (k, v) in x { if let Some(b) = o.get_mut(k) { *b = if b.is_object() && v.is_object() { merge(b, v) } else { v.clone() } } } } out }
fn check_settings(s: &Value) -> Res<()> {
    fn known(s: &Value, d: &Value, at: &str) -> Res<()> { for (k, v) in s.as_object().unwrap() { let Some(w) = d.get(k) else { return no(format!("Unknown setting: {at}{k}")) }; if w.is_object() { if !v.is_object() { return no(format!("{at}{k} must be an object.")) } known(v, w, &format!("{at}{k}."))? } else if !(w.is_boolean() && v.is_boolean() || w.is_string() && v.is_string() || w.is_i64() && (v.is_i64() || v.is_u64())) { return no(format!("{at}{k} has the wrong kind of value.")) } } Ok(()) }
    if !s.is_object() { return no("Settings must be an object.") } known(s, &defaults(), "")?;
    if let Some(t) = s["notify"]["daily_at"].as_str() && !re!(r"^([01]\d|2[0-3]):[0-5]\d$").is_match(t) { return no("The daily time must look like 10:30.") } if !s["schedule_goal_per_week"].is_null() && !(0..=50).contains(&s["schedule_goal_per_week"].as_i64().unwrap_or(-1)) { return no("The weekly goal must be between 0 and 50.") }
    if !matches!(s["peer"]["role"].as_str(), None | Some("pc" | "laptop")) { return no("The role must be pc or laptop.") } let host = s["peer"].s("ssh_host"); if !host.is_empty() && !re!(r"^[A-Za-z0-9_][A-Za-z0-9_.@-]*$").is_match(host) { return no("That computer name can't be used.") } // it ends up in an ssh command line
    if !matches!(s["claude"]["permission_mode"].as_str(), None | Some("auto" | "acceptEdits" | "manual" | "dontAsk" | "plan" | "bypassPermissions")) { return no("Unknown permission mode.") } let model = s["claude"].s("model"); if model.starts_with('-') || !re!(r"^[A-Za-z0-9._\[\]-]*$").is_match(model) { return no("That model name can't be used.") } Ok(())
}
/// What app.json says, or the defaults and why it can't be read. Nothing is deleted then: it may have said so.
fn load_settings(file: &Path) -> (Value, Option<String>) {
    let text = match fs::read(file) { Err(x) if x.kind() == std::io::ErrorKind::NotFound => Ok(b"{}".to_vec()), t => t.map_err(Fail::from) };
    let read = text.and_then(|b| serde_json::from_slice::<Value>(&b).map_err(|x| Fail::Broke(format!("It isn't valid JSON: {x}.")))).and_then(|v| { if !v.is_object() { return no("It isn't a JSON object.") } let s = merge(&defaults(), &v); check_settings(&s).map(|_| s) });
    match read { Ok(s) => (s, None), Err(x) => { let mut s = defaults(); s["storage"]["delete_finished"] = false.into(); (s, Some(x.to_string())) } }
}
pub struct Config { file: PathBuf, pub data: PathBuf, pub cache: PathBuf, now: Mutex<(Value, Option<String>)> }
impl Config {
    fn new(root: Option<&Path>) -> Self {
        let dir = |var: &str, usual: &str, name: &str| { let d = root.map_or_else(|| std::env::var(var).ok().filter(|v| !v.is_empty()).map_or_else(|| home(usual), |v| home(&v)), |r| r.join(name)); let _ = fs::create_dir_all(&d); d };
        let (config, data, cache) = (dir("PHANTOM_APP_CONFIG_DIR", "~/.config/phantom", "config"), dir("PHANTOM_APP_DATA_DIR", "~/.local/share/phantom-app", "data"), dir("PHANTOM_APP_CACHE_DIR", "~/.cache/phantom-app", "cache")); let file = config.join("app.json");
        let now = Mutex::new(load_settings(&file)); Config { file, data, cache, now }
    }
    pub fn settings(&self) -> Value { lock(&self.now).0.clone() }
    pub fn get(&self, part: &str) -> Value { lock(&self.now).0[part].clone() }
    /// Why app.json can't be used, and where it is. Looked at again each time, so mending the file is enough.
    pub fn trouble(&self) -> Option<(String, String)> { let mut n = lock(&self.now); if n.1.is_some() { *n = load_settings(&self.file) } n.1.clone().map(|why| (why, self.file.display().to_string())) }
    /// A damaged file is never written over: what he had set would be lost.
    pub fn update(&self, part: &Value) -> Res<Value> { check_settings(part)?; if let Some((_, file)) = self.trouble() { return clash(format!("The settings file is damaged, so nothing was changed. Fix or delete {file} first.")) } let mut n = lock(&self.now); let new = merge(&n.0, part); write_json(&self.file, &new, 2)?; n.0 = new; Ok(n.0.clone()) }
}

/// Hands every event to every open event stream.
#[derive(Default)] pub struct Hub { open: Mutex<(u64, Vec<(u64, mpsc::SyncSender<std::sync::Arc<str>>)>)> }
impl Hub {
    pub fn open(&self) -> (u64, mpsc::Receiver<std::sync::Arc<str>>) { let (s, r) = mpsc::sync_channel(500); let mut o = lock(&self.open); o.0 += 1; let id = o.0; o.1.push((id, s)); (id, r) }
    pub fn close(&self, id: u64) { lock(&self.open).1.retain(|x| x.0 != id) }
    pub fn listening(&self) -> bool { !lock(&self.open).1.is_empty() }
    fn publish(&self, event: &str, data: &Value) { let mut o = lock(&self.open); if o.1.is_empty() { return } let m: std::sync::Arc<str> = format!("event: {event}\ndata: {}\n\n", String::from_utf8_lossy(&dump(data, 0))).into(); o.1.retain(|x| x.1.try_send(m.clone()).is_ok()) } // one that stopped reading reconnects and starts fresh
}

/// How a job is to be run, besides what.
#[derive(Default)] pub struct How { pub meta: Value, pub id: Option<String>, pub hidden: bool, pub quiet: bool, pub internal: bool }
pub struct Engine { pub config: Config, pub port: AtomicU16, pub projects: PathBuf, pub videos: PathBuf, pub demo: Option<PathBuf>, pub hub: Hub, pub notify: notify::Notifier, pub jobs: jobs::Jobs, pub library: library::Library, pub sheets: sheets::Sheets, pub channel: channel::Channel, pub publisher: autopilot::Publisher, pub autopilot: autopilot::Autopilot, pub previews: previews::Previews, pub updates: update::Updates, pub peer: OnceLock<peer::Peer>, pub phones: phone::Phones }
impl Engine {
    fn new(demo: Option<PathBuf>) -> Self {
        let config = Config::new(demo.as_deref()); let projects = demo.as_ref().map_or_else(|| home(&std::env::var("PHANTOM_PROJECTS_DIR").ok().filter(|p| !p.is_empty()).unwrap_or("~/Videos/YT Projects".into())), |r| r.join("Videos/YT Projects")); let (data, cache) = (config.data.clone(), config.cache.clone());
        Engine { port: 0.into(), videos: projects.parent().map_or("/".into(), Into::into), projects, demo, hub: Default::default(), notify: notify::Notifier::new(data.join("notified.json")), jobs: jobs::Jobs::new(data.join("jobs")), library: Default::default(), sheets: sheets::Sheets::new(cache.join("sheets.json"), data.join("sheets_queue.json")), channel: channel::Channel::new(cache.join("channel.json"), cache.join("channel-thumbs")),
            publisher: autopilot::Publisher::new(data.join("announcements.json")), autopilot: autopilot::Autopilot::new(data.join("autopilot.json")), previews: previews::Previews::new(&cache, &data), updates: update::Updates::new(data.join("update.json")), peer: OnceLock::new(), phones: phone::Phones::new(data.join("phones.json")), config }
    }
    fn start(&'static self) {
        library::finish_moves(); self.library.scan(); self.jobs.load(); if !finished::on() { finished::call_off(false) } go("tidy", server::tidy); self.sheets.status_jobs_lost(&self.jobs.every().iter().filter(|j| j["_meta"]["type"] == "short_status" && !j.b("_reported")).map(|j| j.s("project").to_string()).collect());
        self.jobs.start(); self.publisher.recover(); self.sheets.start(); self.autopilot.start(); renders::start(); self.updates.start(); self.previews.cut_picks(); self.phones.start(); if let Some(p) = self.peer.get() { p.start() }
    }
    fn stop(&self) { if let Some(p) = self.peer.get() { p.stop() } self.previews.stop(); self.autopilot.stop(); self.sheets.stop(); self.jobs.stop() }

    // ── What's going on ───────────────────────────────────────────────────
    pub fn publish(&self, event: &str, data: Value) { self.hub.publish(event, &data) }
    pub fn role_laptop(&self) -> bool { self.config.get("peer")["role"] == "laptop" }
    pub fn machine(&self) -> &str { if self.demo.is_some() { "arch" } else { host() } }
    pub fn peer_status(&self) -> Value { if self.demo.is_some() { json!({"name": "laptop", "online": true, "last_seen": now()}) } else { self.peer.get().map_or(Value::Null, peer::Peer::status) } }
    pub fn machine_state(&self) -> Value { json!({"role": self.config.get("peer")["role"], "name": self.machine(), "demo": self.demo.is_some(), "peer": self.peer_status(), "app": self.updates.status()}) }
    pub fn state(&self) -> Value {
        let today = attention::build(); let jobs = self.jobs.list(); let clips = self.sheets.clips(); let n = |i: usize| Value::from(i);
        json!({"machine": self.machine_state(),
            "today": today, "jobs": jobs, "counts": {"today": today.len(), "videos": n(self.library.projects().iter().filter(|p| p.stage != 9).count()), "shorts": n(clips.iter().filter(|c| attention::undecided(c) || c["status"] == "Rendered").count()), "ideas": n(self.sheets.idea_list().iter().filter(|i| i.s("decision").is_empty()).count()),
                "jobs": n(jobs.iter().filter(|j| jobs::is_active(j) || j["status"] == "needs_answer").count())}, "channel": self.channel.brief(), "settings": self.config.settings()})
    }
    pub fn running_job(&self, project: &str) -> Option<String> { self.jobs.active_for(project).iter().filter(|j| !j.b("_hidden")).min_by_key(|j| j["status"] != "running").map(|j| j.s("id").into()) }

    // ── Doing things ──────────────────────────────────────────────────────
    /// Queue the job a POST /api/jobs body describes. `internal`: the app's own upload and posts.
    pub fn submit(&'static self, spec: &Value, how: How) -> Res<Value> {
        let away = self.role_laptop() && !self.projects.is_dir(); // the folder is on the PC, which checks the name when it gets the job
        let project = match &spec["project"] { v if !full(v) => None, Value::String(p) => { if !away && how.meta["type"] != "announce" { library::folder(p)?; } Some(p.as_str()) } _ => return no("The video must be a name.") }; let here = match spec.get("where") { None => false, Some(w) if w == "pc" => false, Some(w) if w == "local" => true, _ => return no("A job runs on the PC or here.") };
        let wanted = spec["title"].as_str().filter(|t| !t.is_empty());
        let (kind, title, lane, command, needs_pc) = if spec["type"] == "claude" { let t = api::check_claude(spec)?; ("claude", wanted.unwrap_or(t.title).to_string(), "claude", format!("claude: {}", t.key), true) }
        else if spec["type"] == "command" {
            let c = api::check_command(&spec["argv"], how.internal)?; let (usual, line) = api::describe_command(&c, &spec["argv"]); if c.lane == "publish" && self.role_laptop() && !here { return no("The PC is offline. Publish when it's back.") }
            if (c.group.as_str(), c.name.as_str()) == ("projects", "process") && let Some(p) = project { self.check_can_process(p, spec.a("argv").iter().any(|a| a == "-f" || a == "--force"))?; if !away { self.library.approve_cuts(p)? } self.autopilot.tried(p) } ("command", wanted.map_or(usual, Into::into), c.lane, line, c.needs_pc())
        } else { return no("A job is a command or a task for Claude.") };
        Ok(self.jobs.submit(jobs::Submit { kind, title: cut(&title, 200), project: project.map(Into::into), lane: lane.into(), command, spec: spec.clone(), meta: how.meta, id: how.id, hidden: how.hidden, quiet: how.quiet, needs_pc: needs_pc && !here }))
    }
    pub fn check_can_process(&self, project: &str, force: bool) -> Res<()> {
        if !force && let Some(why) = library::finished(&self.projects.join(project)) { return clash(format!("This video {why}. Editing it again would replace the finished video with one without B-roll, so nothing was changed. To do it anyway, run this in a terminal in the video's folder: phantom projects process raw.mp4 -f")) }
        if self.jobs.active_for(project).iter().any(|j| j["_spec"].a("argv").iter().take(2).map(J::text).eq(["projects", "process"])) { no("This video is already being edited.") } else { Ok(()) } }
    pub fn retry(&'static self, id: &str) -> Res<Value> {
        let j = self.jobs.get(id).ok_or(Fail::Gone)?; let project = j.s("project");
        match j["_meta"].s("type") { "announce" => return no("It may already have gone out. Check it on the video's upload page."), "upload" => { if !matches!(j.s("status"), "failed" | "cancelled") { return no("Only a failed or stopped job can be run again.") } let again = self.publisher.upload(project, &j["_meta"]["body"])?; self.jobs.delete(id)?; return Ok(again) } "finished" => { if !matches!(j.s("status"), "failed" | "cancelled") { return no("Only a failed or stopped job can be run again.") } let again = finished::start()?; self.jobs.delete(id)?; return Ok(again) } _ => {} } // an upload goes through all checks again, and a deletion asks anew what's being worked on
        if j["lane"] == "publish" && !j["started"].is_null() && j.s("command").starts_with("phantom publish") { return no("It may already have gone out. Check first, then start it again from All commands.") } if !project.is_empty() && j["title"] == "Edit the recording" { self.check_can_process(project, j["_spec"].a("argv").iter().any(|a| a == "-f" || a == "--force"))? } self.jobs.retry(id)
    }
    /// What a job really runs, where, with what environment and prompt.
    pub fn command_for(&self, j: &Value) -> Res<jobs::Run> {
        let spec = &j["_spec"]; let folder = j["project"].as_str().map(|p| self.projects.join(p)); if let Some(root) = &self.demo { return Ok(self.demo_command(root, j, folder)) } let mut env = jobs::environment();
        if spec["type"] == "command" { return Ok(jobs::Run { argv: jobs::phantom(&spec["argv"]), dir: folder.filter(|_| j["_meta"]["type"] != "announce").unwrap_or_else(|| if self.projects.is_dir() && j["_meta"]["type"] != "announce" { self.projects.clone() } else { repo().into() }), env, prompt: None }) }
        let t = claude::task(spec.s("task")).ok_or(Fail::Gone)?; let session = j["_session"].as_str(); let answer = j.s("_answer"); if !answer.is_empty() && session.is_none() { return no("Claude's session is gone. Start the task again.") } for k in ["ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"] { env.remove(k); }
        // Recordings lie next to the projects, so sorting them needs the folder above too
        Ok(jobs::Run { argv: claude::argv(&self.config.get("claude"), if t.key == "organize" { &self.videos } else { &self.projects }, session.filter(|_| !answer.is_empty())), dir: repo().into(), env, prompt: Some(if answer.is_empty() { claude::prompt(t, folder.as_deref(), &self.projects, spec.s("prompt")) } else { claude::answer(answer) }) })
    }
    /// Approve or reject through the command, which also checks the render and cleans up Drive.
    pub fn set_short_status(&'static self, project: &str, yes: Vec<String>, not: Vec<String>) {
        let job = |title: &str, command: String, spec: Value, clips: Vec<String>, hidden: bool, needs_pc: bool| self.jobs.submit(jobs::Submit { kind: "command", title: title.into(), project: Some(project.into()), lane: "light".into(), command, spec, meta: json!({"type": "short_status", "clips": clips}), id: None, hidden, quiet: false, needs_pc });
        if self.role_laptop() { for (list, s, t) in [(yes, "Approved", "Approve a Short"), (not, "Rejected", "Reject a Short")] { for c in list { job(t, String::new(), json!({"method": "PATCH", "path": format!("/api/shorts/{}/{}", quote(project, ""), quote(&c, "")), "body": {"status": s}}), vec![c], false, true); } } return }
        let mut argv = vec!["shorts".to_string(), "status".into(), self.projects.join(project).to_string_lossy().into()]; if !yes.is_empty() { argv.push(format!("--approve={}", yes.join(","))) } if !not.is_empty() { argv.push(format!("--reject={}", not.join(","))) } let argv = json!(argv); let line = api::check_command(&argv, true).map_or(String::new(), |c| api::describe_command(&c, &argv).1);
        job("Save your Shorts decisions", line, json!({"type": "command", "argv": argv, "project": project}), [yes, not].concat(), true, false);
    }
    /// After a job ends. Can run twice for one job if the engine is killed right here, so every step allows that.
    pub fn job_finished(&self, j: &Value) {
        let output = self.jobs.tail(j.s("id"), 512 << 10); let project = j.s("project"); let status = j.s("status");
        if j["_meta"]["type"] == "short_status" { self.sheets.status_done(project, j["_meta"].a("clips"), matches!(status, "done" | "handed_over"), &output, j.s("error")); if status == "failed" { return } } // status_done said why, clip by clip
        if j["_meta"]["type"] == "finished" { finished::ended() }
        self.publisher.job_ended(j, &output); if project.is_empty() { self.library.scan() } else { self.library.invalidate(Some(project)) }
        if status == "done" && (matches!(j["_spec"].a("argv").first().map(J::text), Some("shorts" | "ideas")) || matches!(j["_spec"].s("task"), "shorts_plan" | "shorts_broll")) { e().sheets.refresh() } self.notify.job_ended(j)
    }
    pub fn assign_recording(&self, file: &Value, project: &str) -> Res<()> { library::assign(file, &library::folder(project)?)?; self.library.invalidate(Some(project)); Ok(()) }
    pub fn refresh(&'static self, what: &Value) -> Res<()> { match what.as_str() { Some("sheets") => self.sheets.refresh(), Some("channel") => self.channel.refresh(), Some("status") if self.role_laptop() => return clash("The PC does this check. It's offline right now."), Some("status") => self.autopilot.run_status(), Some("peer") => if let Some(p) = self.peer.get() { p.refresh() }, _ => return no("Refresh sheets, channel, status or peer.") } Ok(()) }

    // ── The outside, or its stand-ins in demo mode (app/demo.py) ───────────
    fn demo_env(root: &Path) -> HashMap<String, String> { [("PATH", std::env::var("PATH").unwrap_or_default()), ("PYTHONUNBUFFERED", "1".into()), ("HOME", root.to_string_lossy().into()), ("LANG", "C.UTF-8".into())].into_iter().map(|(k, v)| (k.into(), v)).collect() }
    pub fn ask_sheet(&self, q: &Value) -> Result<Value, String> { let q = dump(q, 0); match &self.demo { Some(r) => jobs::worker("app.demo", &[Path::new("sheet"), r], Some(&q), 60, Some(Self::demo_env(r))), None => jobs::worker("app.sheets_worker", &[], Some(&q), 180, None) } }
    pub fn ask_studio(&self, thumbs: &Path) -> Result<Value, String> { match &self.demo { Some(r) => jobs::worker("app.demo", &[Path::new("studio"), r, thumbs], None, 60, Some(Self::demo_env(r))), None => jobs::worker("app.channel_worker", &[thumbs], None, 600, None) } }
    fn demo_command(&self, root: &Path, j: &Value, folder: Option<PathBuf>) -> jobs::Run {
        let spec = &j["_spec"]; let a: Vec<&str> = spec.a("argv").iter().map(J::text).collect(); let project = j.s("project"); let root_text = root.to_string_lossy();
        let what: Vec<&str> = if spec["type"] == "claude" { vec!["claude", spec.s("task"), if j.s("_answer").is_empty() { "first" } else { "answered" }] } else if !spec.s("demo").is_empty() { vec![spec.s("demo")] } else { match (a.first(), a.get(1)) { (Some(&"projects"), Some(&"process")) => vec!["process"], (Some(&"publish"), Some(&"yt")) => vec!["upload"], (Some(&"shorts"), Some(&"status")) => [vec!["verdict", &root_text, project], a.iter().skip(3).copied().collect()].concat(), _ => vec!["command"] } };
        let argv = [vec![python().to_string_lossy().into_owned()], ["-P", "-m", "app.demo", "job"].map(Into::into).to_vec(), what.into_iter().map(Into::into).collect()].concat(); let mut env = Self::demo_env(root); env.insert("PYTHONPATH".into(), repo().to_string_lossy().into()); jobs::Run { argv, dir: folder.unwrap_or_else(|| self.projects.clone()), env, prompt: (spec["type"] == "claude").then(String::new) }
    }
}
pub fn open_file(p: &Path) -> Res<()> { if e().demo.is_some() { return Ok(()) } use std::os::unix::process::CommandExt; let mut c = std::process::Command::new("xdg-open"); c.arg(p).stdin(std::process::Stdio::null()).stdout(std::process::Stdio::null()).stderr(std::process::Stdio::null()); unsafe { c.pre_exec(|| { libc::setsid(); Ok(()) }); } let mut p = c.spawn().map_err(|_| Fail::Say(500, "This computer can't open files from here.".into()))?; go("open", move || { let _ = p.wait(); }); Ok(()) }

/// The repo's .env, once, before anything reads the environment. What's set already wins.
fn load_env() { for l in read_text(&repo().join(".env")).lines() { let l = l.trim(); let l = l.strip_prefix("export ").unwrap_or(l); if l.starts_with('#') { continue } let Some((k, v)) = l.split_once('=') else { continue }; let (k, v) = (k.trim(), v.trim()); let v = match v.chars().next() { Some(q @ ('"' | '\'')) if v.len() > 1 => v[1..].split(q).next().unwrap_or(""), _ => v.split(" #").next().unwrap_or("").trim() }; if !k.is_empty() && std::env::var_os(k).is_none() { unsafe { std::env::set_var(k, v) } } } }
/// `phantom app serve`: runs in the foreground until it's asked to stop.
pub fn serve(demo: bool, port: Option<u16>) -> i32 {
    // Few arenas and small limits, so memory used for a moment goes back to the system
    unsafe { libc::mallopt(libc::M_ARENA_MAX, 2); libc::mallopt(libc::M_MMAP_THRESHOLD, 64 << 10); libc::mallopt(libc::M_TRIM_THRESHOLD, 128 << 10); }
    // A handler, not a blocked signal: every program started from here would start with it blocked too
    static BELL: std::sync::atomic::AtomicI32 = std::sync::atomic::AtomicI32::new(0); extern "C" fn stop(_: i32) { unsafe { libc::write(BELL.load(Relaxed), b"x".as_ptr().cast(), 1); } }
    let end = unsafe { let mut p = [0; 2]; libc::pipe2(p.as_mut_ptr(), libc::O_CLOEXEC); BELL.store(p[1], Relaxed); for s in [libc::SIGTERM, libc::SIGINT] { libc::signal(s, stop as extern "C" fn(i32) as usize); } p[0] };
    load_env(); let port = port.or_else(|| std::env::var("PHANTOM_APP_PORT").ok()?.parse().ok()).unwrap_or(8765);
    let listener = match std::net::TcpListener::bind(("127.0.0.1", port)) { Ok(l) => l, Err(x) => { println!("Can't use port {port}: {x}. Is the app already running?"); return 1 } }; let port = listener.local_addr().map_or(port, |a| a.port());
    let root = if demo { let r = jobs::worker("app.demo", &[Path::new("build")], None, 180, Some(std::env::vars().collect())); match r { Ok(r) if !r.s("root").is_empty() => Some(PathBuf::from(r.s("root"))), r => { println!("The demo couldn't be made: {r:?}"); return 1 } } } else { None };
    let _ = ENGINE.set(Engine::new(root)); e().port.store(port, Relaxed); let _ = write_atomic(&e().config.data.join("port"), format!("{port}\n").as_bytes(), None); println!("Phantom app on http://127.0.0.1:{port}{}", if demo { " (demo)" } else { "" });
    if !demo { e().peer.get_or_init(peer::Peer::new); }
    go("start", || e().start()); go("web", move || server::run(listener)); // the window can already load meanwhile
    unsafe { let mut b = 0u8; while libc::read(end, (&raw mut b).cast(), 1) != 1 {} }
    e().stop(); if let Some(r) = &e().demo { for j in e().jobs.active() { let _ = e().jobs.cancel(j.s("id")); } let t = std::time::Instant::now(); while t.elapsed().as_secs() < 6 && e().jobs.every().iter().any(|j| j["_pid"].as_i64().is_some_and(jobs::group_alive)) { std::thread::sleep(std::time::Duration::from_millis(100)) } let _ = fs::remove_dir_all(r); } 0
}
#[cfg(test)] mod tests { use super::*;
    #[test] fn settings() { let d = defaults(); assert!(check_settings(&d).is_ok()); for (bad, why) in [(json!({"x": 1}), "Unknown setting: x"), (json!({"notify": {"daily": "yes"}}), "notify.daily has the wrong kind of value."), (json!({"peer": {"ssh_host": "-oProxy"}}), "That computer name can't be used."), (json!({"schedule_goal_per_week": 2.5}), "schedule_goal_per_week has the wrong kind of value.")] { assert_eq!(check_settings(&bad).unwrap_err().to_string(), why) } assert_eq!(merge(&d, &json!({"peer": {"role": "laptop"}, "old": 1}))["peer"], json!({"role": "laptop", "ssh_host": ""})) }
    #[test] fn damaged_settings_delete_nothing() {
        let dir = std::env::temp_dir().join(format!("phantom-settings-{}", random(4))); let file = dir.join("app.json"); assert!(load_settings(&file).1.is_none() && load_settings(&file).0["storage"]["delete_finished"] == true);
        for bad in ["", "{\"storage\": {\"delete_fin", "[]", "{\"storage\": {\"delete_finished\": \"no\"}}", "{\"storage\": true}", "{\"schedule_goal_per_week\": 99}"] { write_atomic(&file, bad.as_bytes(), None).unwrap(); let (s, why) = load_settings(&file); assert!(why.is_some() && s["storage"]["delete_finished"] == false, "{bad}") }
        fs::remove_dir_all(dir).unwrap();
    }
}
