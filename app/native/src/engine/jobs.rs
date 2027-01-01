//! The job queue: everything slow the app does runs here as its own process.
//!
//! A job must outlive the engine (a restart in the middle of a render would otherwise throw it away). So each one
//! runs in its own session with no input, writes to a log file, and a small wrapper writes its exit code to a file.
//! After a restart the engine finds the process again by its number and start time, or reads the exit code.
//! On disk, one folder per job: job.json, log, pid, exit, prompt (Claude). Keys starting with "_" never leave the engine.
use super::{claude, e, util::*};
use crate::{json::J, re};
use serde_json::{Value, json};
use std::{collections::HashMap, fs, io::{Read, Seek, SeekFrom}, os::unix::process::CommandExt, path::{Path, PathBuf}, process::{Child, Command, Stdio}, sync::{Mutex, atomic::{AtomicBool, Ordering::Relaxed}}, time::{Duration, Instant}};

const LANES: [(&str, usize); 4] = [("heavy", 1), ("publish", 1), ("claude", 1), ("light", 3)];
const KEEP: usize = 200;
const CHUNK: usize = 256 << 10;
/// Runs the job ("$@") and records its number and exit code. The script is fixed and the command comes in as separate
/// arguments, so nothing from a request is ever read by the shell.
const WRAPPER: &str = r#"d=$1; shift; echo $$ > "$d/pid"; "$@"; c=$?; echo $c > "$d/exit.tmp"; mv "$d/exit.tmp" "$d/exit"; exit $c"#;
pub fn is_active(j: &Value) -> bool { matches!(j.s("status"), "queued" | "waiting_pc" | "running") }
pub fn new_id() -> String { format!("{}{}", chrono::Local::now().format("%Y%m%d-%H%M%S-"), random(3)) }
pub fn plain(t: &str) -> String { re!(r"\x1b\[[0-9;?]*[A-Za-z]").replace_all(t, "").into_owned() }

/// /proc/<pid>/stat after the name: state, group, start time. None if it's gone or only waits to be cleaned up.
fn stat(pid: i64) -> Option<(i64, u64)> { let s = fs::read_to_string(format!("/proc/{pid}/stat")).ok()?; let f: Vec<&str> = s[s.rfind(')')? + 2..].split_whitespace().collect(); if f[0] == "Z" { return None } Some((f.get(2)?.parse().ok()?, f.get(19)?.parse().ok()?)) }
pub fn group_alive(group: i64) -> bool { fs::read_dir("/proc").into_iter().flatten().flatten().filter_map(|d| d.file_name().to_str()?.parse().ok()).any(|p| stat(p).is_some_and(|s| s.0 == group)) }
/// The job leads its own session, so its number is also the group of everything it started.
fn kill_group(pid: i64) { for sig in [libc::SIGTERM, libc::SIGKILL] { if !group_alive(pid) || unsafe { libc::killpg(pid as i32, sig) } != 0 { return } let t = Instant::now(); while t.elapsed() < Duration::from_secs(5) && group_alive(pid) { std::thread::sleep(Duration::from_millis(100)) } } }

/// Reads a command's output as it grows and says how far it is: the pipeline's "[Step 3/8] title" and "[DONE] Step 3"
/// lines (steps can finish out of order), and percentages.
#[derive(Default)] pub struct Progress { pub at: Option<f64>, pub text: String, ended: std::collections::BTreeSet<u32>, total: u32 }
impl Progress {
    pub fn feed(&mut self, l: &str) {
        let l = plain(l); let l = l.trim(); if !l.contains(|c: char| c.is_alphanumeric() || c == '_') { return }
        if let Some(m) = re!(r"\[Step (\d+)/(\d+)\]\s*(.*)").captures(l) { self.total = m[2].parse().unwrap_or(1).max(1); let t = m[3].trim_matches([' ', '-', ':']); self.text = if t.is_empty() { l } else { t }.into() }
        else if let Some(m) = re!(r"\[(?:DONE|SKIP)\] Step (\d+)").captures(l) { self.ended.extend(m[1].parse::<u32>()); }
        else if self.total == 0 { self.text = cut(l, 160); if let Some(m) = re!(r"(\d+)(?:\.\d+)?\s?%").captures_iter(l).find(|m| m[1].len() <= 3 && !l[..m.get(0).unwrap().start()].ends_with('.')) && let Ok(n) = m[1].parse::<f64>() && n <= 100. { self.at = Some(n / 100.) } }
        if self.total > 0 { self.at = Some((self.ended.len() as f64 / self.total as f64).min(1.)) }
    }
}
enum Follow { Steps(Progress), Claude(claude::Reader) }

pub struct Submit { pub kind: &'static str, pub title: String, pub project: Option<String>, pub lane: String, pub command: String, pub spec: Value, pub meta: Value, pub id: Option<String>, pub hidden: bool, pub quiet: bool, pub needs_pc: bool }
pub struct Jobs { pub folder: PathBuf, all: Mutex<HashMap<String, Value>>, started: AtomicBool, pub stopping: AtomicBool }
impl Jobs {
    pub fn new(folder: PathBuf) -> Self { let _ = fs::create_dir_all(&folder); Jobs { folder, all: Default::default(), started: false.into(), stopping: false.into() } }
    fn dir(&self, id: &str) -> PathBuf { self.folder.join(id) }
    fn save(&self, j: &Value) { let _ = write_json(&self.dir(j.s("id")).join("job.json"), j, 2); }
    /// Change a job and keep it on disk. None if it's gone.
    fn change(&self, id: &str, f: impl FnOnce(&mut Value)) -> Option<Value> { let mut all = lock(&self.all); let j = all.get_mut(id)?; f(j); self.save(j); Some(j.clone()) }
    pub fn load(&self) { let mut all = lock(&self.all); for d in listed(&self.folder) { if let Some(j) = fs::read(d.join("job.json")).ok().and_then(|b| serde_json::from_slice::<Value>(&b).ok()).filter(|j| !j.s("id").is_empty()) { all.insert(j.s("id").into(), j); } } }
    /// Pick running jobs up again, report those that ended meanwhile, and start what was queued.
    pub fn start(&'static self) { self.started.store(true, Relaxed); for j in self.every() { if j["status"] == "running" { self.recover(&j) } else if !is_active(&j) && !j.b("_reported") { self.report(j.s("id")) } } self.pump() }
    pub fn stop(&self) { self.stopping.store(true, Relaxed) }
    fn recover(&'static self, j: &Value) {
        let id = j.s("id").to_string(); let pid = j["_pid"].as_i64().or_else(|| fs::read_to_string(self.dir(&id).join("pid")).ok()?.trim().parse().ok());
        if let Some(pid) = pid && self.exit_code(&id).is_none() && self.is_ours(j, pid) { self.change(&id, |j| { j["_pid"] = pid.into(); j["_started_ticks"] = json!(stat(pid).map(|s| s.1)) }); let cancelled = j.b("_cancelled"); go("job", move || self.watch(&id, pid, None)); if cancelled { go("stop", move || kill_group(pid)) } } else { self.finish(&id, None) }
    }
    fn is_ours(&self, j: &Value, pid: i64) -> bool { let Some((_, ticks)) = stat(pid) else { return false }; if let Some(t) = j["_started_ticks"].as_u64() { return t == ticks } // it died before noting the start time: the wrapper's arguments name this job
        let dir = self.dir(j.s("id")); fs::read(format!("/proc/{pid}/cmdline")).is_ok_and(|c| String::from_utf8_lossy(&c).contains(&*dir.to_string_lossy())) }

    // ── Reading ───────────────────────────────────────────────────────────
    pub fn public(j: &Value) -> Value { Value::Object(j.as_object().map(|o| o.iter().filter(|(k, _)| !k.starts_with('_')).map(|(k, v)| (k.clone(), v.clone())).collect()).unwrap_or_default()) }
    pub fn every(&self) -> Vec<Value> { let mut v: Vec<Value> = lock(&self.all).values().cloned().collect(); v.sort_by(|a, b| (a.s("created"), a.s("id")).cmp(&(b.s("created"), b.s("id")))); v }
    /// Every job he should see, newest first.
    pub fn list(&self) -> Vec<Value> { self.every().iter().rev().filter(|j| !j.b("_hidden") || j["status"] == "failed").map(Self::public).collect() }
    pub fn get(&self, id: &str) -> Option<Value> { lock(&self.all).get(id).cloned() }
    /// Queued, waiting and running jobs, with the queue's own keys.
    pub fn active(&self) -> Vec<Value> { lock(&self.all).values().filter(|j| is_active(j)).cloned().collect() }
    pub fn active_for(&self, project: &str) -> Vec<Value> { self.active().into_iter().filter(|j| j["project"] == project).collect() }
    pub fn lane_busy(&self, lane: &str) -> bool { lock(&self.all).values().any(|j| is_active(j) && j["lane"] == lane) }
    pub fn heavy_running(&self) -> bool { lock(&self.all).values().any(|j| j["status"] == "running" && j["lane"] == "heavy") }
    /// The log from byte `start`. Claude's JSON lines come back as readable text.
    pub fn log(&self, id: &str, start: u64) -> Res<Value> {
        let j = self.get(id).ok_or(Fail::Gone)?; let ended = !is_active(&j); let mut data = vec![]; let Ok(mut f) = fs::File::open(self.dir(id).join("log")) else { return Ok(json!({"text": "", "next": 0, "done": ended})) };
        f.seek(SeekFrom::Start(start))?; f.by_ref().take(CHUNK as u64).read_to_end(&mut data)?; let at_end = f.read(&mut [0u8; 1])? == 0;
        if !(ended && at_end) { let end = data.iter().rposition(|b| *b == b'\n').map_or(0, |i| i + 1); if end > 0 || data.len() < CHUNK { data.truncate(end) } } // stop at a line end, so nothing is cut in half
        let t = String::from_utf8_lossy(&data); let t = if j["kind"] == "claude" { lines(&t).into_iter().map(claude::readable).collect() } else { t.into_owned() }; Ok(json!({"text": plain(&t), "next": start + data.len() as u64, "done": ended && at_end}))
    }
    fn read_from(&self, id: &str, start: u64) -> Vec<u8> { let mut b = vec![]; if let Ok(mut f) = fs::File::open(self.dir(id).join("log")) && f.seek(SeekFrom::Start(start)).is_ok() { let _ = f.take(4 << 20).read_to_end(&mut b); } b }
    /// The end of the log, without colours.
    pub fn tail(&self, id: &str, size: u64) -> String { let n = fs::metadata(self.dir(id).join("log")).map_or(0, |m| m.len()); plain(&String::from_utf8_lossy(&self.read_from(id, n.saturating_sub(size)))) }

    // ── Changing ──────────────────────────────────────────────────────────
    /// Queue a job. `spec` says what to run and is what the PC is sent if it has to wait for it; `meta` is the app's own
    /// note. `hidden` jobs show only if they fail, `quiet` ones finish without a notification.
    pub fn submit(&'static self, s: Submit) -> Value {
        let waits = s.needs_pc && e().role_laptop();
        let j = json!({"id": s.id.unwrap_or_else(new_id), "kind": s.kind, "title": s.title, "project": s.project, "status": if waits { "waiting_pc" } else { "queued" }, "lane": s.lane, "command": s.command, "created": now(), "started": null, "finished": null, "progress": null,
            "progress_text": if waits { "Waiting for the PC" } else { "" }, "result": "", "question": null, "error": null, "machine": e().machine(), "_spec": s.spec, "_meta": if s.meta.is_null() { json!({}) } else { s.meta }, "_hidden": s.hidden, "_quiet": s.quiet, "_needs_pc": s.needs_pc});
        { let mut all = lock(&self.all); self.save(&j); all.insert(j.s("id").into(), j.clone()); let mut old: Vec<(String, String)> = all.values().filter(|j| matches!(j.s("status"), "done" | "failed" | "cancelled") && j.b("_reported")).map(|j| (j.s("created").into(), j.s("id").into())).collect(); old.sort(); for (_, id) in old.iter().take(old.len().saturating_sub(KEEP)) { self.remove(&mut all, id) } }
        self.changed(&j); self.pump(); Self::public(&j)
    }
    fn remove(&self, all: &mut HashMap<String, Value>, id: &str) { all.remove(id); let _ = fs::remove_dir_all(self.dir(id)); }
    pub fn waiting_for_pc(&self) -> Vec<Value> { self.every().into_iter().filter(|j| j["status"] == "waiting_pc").collect() }
    /// The PC took this waiting job, so it leaves the laptop's queue.
    pub fn handed_over(&self, id: &str) { let j = { let mut all = lock(&self.all); let Some(j) = all.get_mut(id).filter(|j| j["status"] == "waiting_pc") else { return }; j["status"] = "handed_over".into(); let j = j.clone(); self.remove(&mut all, id); j }; e().job_finished(&j); e().publish("change", json!({"what": ["jobs", "today"]})) }
    pub fn cancel(&'static self, id: &str) -> Res<Value> {
        let mut wrong = false; let mut running = false;
        let j = self.change(id, |j| { running = j["status"] == "running"; if running { j["_cancelled"] = true.into() } else if matches!(j.s("status"), "queued" | "waiting_pc" | "needs_answer") { set(j, json!({"status": "cancelled", "finished": now(), "question": null, "progress_text": "Stopped", "_reported": false})) } else { wrong = true } }).ok_or(Fail::Gone)?;
        if wrong { return no("This job has already ended.") } if running { if let Some(p) = j["_pid"].as_i64() { go("stop", move || kill_group(p)) } } else { self.changed(&j); self.report(id) } Ok(Self::public(&j))
    }
    /// Run a failed or stopped job again, as a new one.
    pub fn retry(&'static self, id: &str) -> Res<Value> {
        let j = { let mut all = lock(&self.all); let j = all.get(id).ok_or(Fail::Gone)?.clone(); if !matches!(j.s("status"), "failed" | "cancelled") { return no("Only a failed or stopped job can be run again.") } self.remove(&mut all, id); j };
        Ok(self.submit(Submit { kind: if j["kind"] == "claude" { "claude" } else { "command" }, title: j.s("title").into(), project: j["project"].as_str().map(Into::into), lane: j.s("lane").into(), command: j.s("command").into(), spec: j["_spec"].clone(), meta: j["_meta"].clone(), id: None, hidden: j.b("_hidden"), quiet: j.b("_quiet"), needs_pc: j.b("_needs_pc") }))
    }
    /// Reply to Claude's question: the same job continues the same session.
    pub fn answer(&'static self, id: &str, text: &str) -> Res<Value> {
        if text.trim().is_empty() { return no("Write an answer first.") } let mut wrong = false; let j = self.change(id, |j| if j["status"] == "needs_answer" { set(j, json!({"status": "queued", "question": null, "finished": null, "progress_text": "Answer sent", "_answer": text.trim(), "_reported": false})) } else { wrong = true }).ok_or(Fail::Gone)?;
        if wrong { return no("This job isn't waiting for an answer.") } self.changed(&j); self.pump(); Ok(Self::public(&j))
    }
    pub fn delete(&self, id: &str) -> Res<()> { let (j, dropped) = { let mut all = lock(&self.all); let j = all.get_mut(id).ok_or(Fail::Gone)?; if j["status"] == "running" { return no("Stop the job first.") } let dropped = matches!(j.s("status"), "queued" | "waiting_pc"); if dropped { j["status"] = "cancelled".into() } let j = j.clone(); self.remove(&mut all, id); (j, dropped) }; if dropped { e().job_finished(&j) } self.changed(&j); Ok(()) }
    fn changed(&self, j: &Value) { e().publish("change", if j["project"].is_null() { json!({"what": ["jobs", "today"]}) } else { json!({"what": ["jobs", "today", "projects"], "id": j["project"]}) }) }
    fn tell(&self, j: &Value) { e().publish("job", json!({"id": j["id"], "progress": j["progress"], "progress_text": j["progress_text"], "status": j["status"]})) }

    // ── Running ───────────────────────────────────────────────────────────
    /// Start queued jobs, oldest first, wherever a lane has room.
    fn pump(&'static self) {
        if !self.started.load(Relaxed) || self.stopping.load(Relaxed) { return } let mut starting = vec![];
        { let order = self.every(); let mut all = lock(&self.all); let mut busy: HashMap<String, usize> = HashMap::new(); for j in all.values() { if j["status"] == "running" { *busy.entry(j.s("lane").into()).or_default() += 1 } }
          for o in order { let Some(j) = all.get_mut(o.s("id")).filter(|j| j["status"] == "queued") else { continue }; let n = busy.entry(j.s("lane").into()).or_default(); if *n >= LANES.iter().find(|l| l.0 == j.s("lane")).map_or(1, |l| l.1) { continue } *n += 1;
            // Saved as running before the process exists: a crash in between must never run it twice
            for f in ["pid", "exit"] { let _ = fs::remove_file(self.dir(o.s("id")).join(f)); } let started = if j["started"].is_null() { now().into() } else { j["started"].clone() };
            set(j, json!({"status": "running", "started": started, "progress": null, "error": null, "progress_text": "Starting", "_pid": null, "_started_ticks": null, "_cancelled": false, "_reported": false})); self.save(j); starting.push(j.clone()) } }
        for j in starting { self.changed(&j); go("job", move || self.run(j)) }
    }
    fn run(&'static self, j: Value) {
        let id = j.s("id"); let dir = self.dir(id);
        let child = e().command_for(&j).and_then(|r| {
            let input: PathBuf = if let Some(p) = &r.prompt { write_atomic(&dir.join("prompt"), p.as_bytes(), Some(0o600))?; dir.join("prompt") } else { "/dev/null".into() }; let log = fs::OpenOptions::new().create(true).append(true).open(dir.join("log"))?;
            let mut c = Command::new("/bin/sh"); c.args(["-c", WRAPPER, "phantom-job"]).arg(&dir).args(&r.argv).current_dir(&r.dir).env_clear().envs(r.env).stdin(fs::File::open(input)?).stderr(log.try_clone()?).stdout(log); unsafe { c.pre_exec(|| { libc::setsid(); Ok(()) }); } Ok(c.spawn()?)
        });
        let child = match child { Ok(c) => c, Err(x) => return self.finish(id, Some(format!("It could not start: {x}"))) }; let pid = child.id() as i64;
        let cancelled = self.change(id, |j| { j["_pid"] = pid.into(); j["_started_ticks"] = json!(stat(pid).map(|s| s.1)) }).is_some_and(|j| j.b("_cancelled")); if cancelled { go("stop", move || kill_group(pid)) } // asked to stop before there was a process to stop
        self.watch(id, pid, Some(child))
    }
    /// Follow the log for progress until the process ends.
    fn watch(&'static self, id: &str, pid: i64, child: Option<Child>) {
        let Some(j) = self.get(id) else { return }; let mut follow = if j["kind"] == "claude" { Follow::Claude(Default::default()) } else { Follow::Steps(Default::default()) }; let mut at = j["_log_from"].as_u64().unwrap_or(0); drop(j);
        let fd = unsafe { libc::syscall(libc::SYS_pidfd_open, pid as i32, 0) } as i32; // below zero: it's gone already
        if fd >= 0 { let mut ended = false; while !ended && !self.stopping.load(Relaxed) { let mut p = libc::pollfd { fd, events: libc::POLLIN, revents: 0 }; ended = unsafe { libc::poll(&mut p, 1, 700) } > 0; at = self.progress(id, at, &mut follow) } unsafe { libc::close(fd); } if !ended { return } } // the engine is stopping, the job isn't
        if let Some(mut c) = child { let _ = c.wait(); } self.finish(id, None)
    }
    fn progress(&self, id: &str, at: u64, follow: &mut Follow) -> u64 {
        let data = self.read_from(id, at); let Some(end) = data.iter().rposition(|b| *b == b'\n' || *b == b'\r').map(|i| i + 1) else { return at }; let t = String::from_utf8_lossy(&data[..end]); let ls = t.split(['\r', '\n']).filter(|l| !l.is_empty());
        let (p, text, session) = match follow { Follow::Steps(f) => { ls.for_each(|l| f.feed(l)); (f.at.map(|x| round(x, 3)), f.text.clone(), None) } Follow::Claude(f) => { ls.for_each(|l| f.feed(l)); (None, f.text.clone(), f.session.clone()) } };
        let mut told = None; if let Some(j) = lock(&self.all).get_mut(id) { let (p, text) = (json!(p), if text.is_empty() { j["progress_text"].clone() } else { text.into() }); if j["progress"] != p || j["progress_text"] != text { j["progress"] = p; j["progress_text"] = text; told = Some(j.clone()) } if let Some(s) = session && j["_session"] != *s { j["_session"] = s.into(); self.save(j) } } if let Some(j) = told { self.tell(&j) }
        at + end as u64
    }
    fn exit_code(&self, id: &str) -> Option<i64> { fs::read_to_string(self.dir(id).join("exit")).ok()?.trim().parse().ok() }
    fn finish(&'static self, id: &str, error: Option<String>) {
        let code = self.exit_code(id); let mut done = false;
        let j = self.change(id, |j| {
            if j["status"] != "running" { return } done = true;
            if j.b("_cancelled") || code.is_none() && error.is_none() && j["_meta"]["type"] == "finished" { set(j, json!({"status": "cancelled", "progress_text": "Stopped"})) }
            else if error.is_some() || code.is_none() { set(j, json!({"status": "failed", "error": error.unwrap_or_else(|| "It was cut off before it finished. The computer may have been restarted.".into())})) }
            else if j["kind"] == "claude" { let log = self.read_all(id, j["_log_from"].as_u64().unwrap_or(0)); set(j, claude::outcome(&log, code.unwrap_or(1))) }
            else if code != Some(0) { let t = last_error(&self.tail(id, 64 << 10)); set(j, json!({"status": "failed", "error": if t.is_empty() { "It ended with an error. The log has the details.".into() } else { t }})) }
            else { set(j, json!({"status": "done", "progress": 1.0, "result": cut(told(&self.tail(id, 64 << 10)).last().map_or("", |l| l), 400), "progress_text": "Done"})) }
            j["finished"] = if j["status"] == "needs_answer" { Value::Null } else { now().into() }; if let Ok(m) = fs::metadata(self.dir(id).join("log")) { j["_log_from"] = m.len().into() } // a continued session appends
        });
        if let Some(j) = j.filter(|_| done) { self.tell(&j); self.changed(&j); self.report(id); self.pump() }
    }
    fn read_all(&self, id: &str, start: u64) -> String { let mut b = vec![]; if let Ok(mut f) = fs::File::open(self.dir(id).join("log")) && f.seek(SeekFrom::Start(start)).is_ok() { let _ = f.read_to_end(&mut b); } String::from_utf8_lossy(&b).into_owned() }
    /// Marked as reported only afterwards, so a crash in between repeats it instead of losing it.
    fn report(&self, id: &str) { let Some(j) = self.get(id) else { return }; e().job_finished(&j); self.change(id, |j| if !is_active(j) { j["_reported"] = true.into() }); }
}
pub fn set(j: &mut Value, with: Value) { if let Value::Object(o) = with { for (k, v) in o { j[k] = v } } }
fn told(t: &str) -> Vec<String> { t.split(['\r', '\n']).map(|l| l.trim().to_string()).filter(|l| l.contains(|c: char| c.is_alphanumeric() || c == '_')).collect() }
/// The line that says what went wrong: the last one marked as an error, else the last one.
fn last_error(t: &str) -> String { let all = told(t); let l = all.iter().rev().find(|l| l.starts_with('❌') || re!(r"(?i)^\[?(\w*Error|Failed)\b").is_match(l)).or(all.last()).cloned().unwrap_or_default(); cut(&re!(r"(?i)^(❌\s*)?(\[?Error\]?:?\s*)?").replace(&l, ""), 400) }

/// The environment jobs run in. A systemd service gets a bare PATH, without uv, claude or ~/.local/bin, and starts
/// before the desktop, so the Chrome that posts and scrapes couldn't open.
pub fn environment() -> HashMap<String, String> {
    let mut env: HashMap<String, String> = std::env::vars().collect(); env.insert("PYTHONUNBUFFERED".into(), "1".into()); env.insert("NO_COLOR".into(), "1".into()); let home = std::env::var("HOME").unwrap_or_default();
    let mut path: Vec<String> = env.get("PATH").map_or(vec![], |p| p.split(':').filter(|p| !p.is_empty()).map(Into::into).collect()); let had = path.clone(); for p in [format!("{home}/.local/bin"), format!("{home}/.cargo/bin"), format!("{home}/.npm-global/bin"), "/usr/local/bin".into(), "/usr/bin".into(), "/bin".into()] { if !had.contains(&p) { path.push(p) } } env.insert("PATH".into(), path.join(":"));
    if let Some(o) = output(Command::new("systemctl").args(["--user", "show-environment"]), 5) { for l in String::from_utf8_lossy(&o).lines() { if let Some((k, v)) = l.split_once('=') && ["DISPLAY", "WAYLAND_DISPLAY", "XAUTHORITY", "XDG_CURRENT_DESKTOP", "XDG_SESSION_TYPE", "SSH_AUTH_SOCK"].contains(&k) && !v.starts_with("$'") { env.insert(k.into(), v.into()); } } } env
}
/// What a short command prints. None if it fails or takes longer than `secs`.
pub fn output(c: &mut Command, secs: u64) -> Option<Vec<u8>> { let mut p = c.stdin(Stdio::null()).stdout(Stdio::piped()).stderr(Stdio::null()).spawn().ok()?; let mut o = p.stdout.take()?; let (send, get) = std::sync::mpsc::channel(); go("read", move || { let mut b = vec![]; let _ = o.read_to_end(&mut b); let _ = send.send(b); }); let b = get.recv_timeout(Duration::from_secs(secs)); if b.is_err() { let _ = p.kill(); } let ok = p.wait().is_ok_and(|s| s.success()); b.ok().filter(|_| ok) }
pub struct Run { pub argv: Vec<String>, pub dir: PathBuf, pub env: HashMap<String, String>, pub prompt: Option<String> }
pub fn phantom(argv: &Value) -> Vec<String> { let mut v = vec![super::repo().join("phantom").to_string_lossy().into_owned()]; v.extend(argv.as_array().into_iter().flatten().map(|a| a.text().to_string())); v }
/// One trip to Google or YouTube in its own Python process, so the memory of their libraries is given back.
pub fn worker(module: &str, args: &[&Path], input: Option<&[u8]>, secs: u64, quiet_env: Option<HashMap<String, String>>) -> Result<Value, String> {
    let mut p = Command::new(super::python()).args(["-P", "-m", "shared.launch", module]).args(args).current_dir(super::repo()).env_clear().envs(quiet_env.unwrap_or_else(environment)).env("PYTHONPATH", super::repo()).stdin(if input.is_some() { Stdio::piped() } else { Stdio::null() }).stdout(Stdio::piped()).stderr(Stdio::piped()).spawn().map_err(|x| x.to_string())?;
    let (mut o, mut r) = (p.stdout.take().unwrap(), p.stderr.take().unwrap()); let (a, get) = std::sync::mpsc::channel(); let b = a.clone(); go("read", move || { let mut t = vec![]; let _ = o.read_to_end(&mut t); let _ = a.send((0, t)); }); go("read", move || { let mut t = vec![]; let _ = r.read_to_end(&mut t); let _ = b.send((1, t)); });
    if let Some(i) = input && let Some(mut s) = p.stdin.take() { let _ = std::io::Write::write_all(&mut s, i); }
    let end = Instant::now() + Duration::from_secs(secs); let mut said = [vec![], vec![]]; for _ in 0..2 { match get.recv_timeout(end.saturating_duration_since(Instant::now())) { Ok((i, t)) => said[i] = t, Err(_) => { let _ = p.kill(); let _ = p.wait(); return Err("timed out".into()) } } } let _ = p.wait();
    let last = |b: &[u8]| String::from_utf8_lossy(b).trim().lines().last().unwrap_or("").to_string(); serde_json::from_str(&last(&said[0])).map_err(|_| last(&said[1]))
}

#[cfg(test)] mod tests {
    use super::*;
    #[test] fn progress() {
        let mut p = Progress::default(); for l in ["--- [Step 1/4] Speech ---", "[DONE] Step 1 (Speech)", "[SKIP] Step 3", "\x1b[32m60%\x1b[0m"] { p.feed(l) } assert_eq!((p.at, p.text.as_str()), (Some(0.5), "Speech")); let mut p = Progress::default(); p.feed("Uploading 45.5 %"); assert_eq!(p.at, Some(0.45)); p.feed("v1.200%"); assert_eq!(p.at, Some(0.01)); p.feed("x.200%"); assert_eq!(p.at, Some(0.01));
        assert_eq!(last_error("ok\n❌ Error: no disk\nbye"), "no disk"); assert_eq!(last_error("ValueError: x\n"), "ValueError: x"); assert_eq!(last_error("just this"), "just this");
    }
}
