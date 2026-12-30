//! A newer version of the app. Once a day the engine looks at the newest release on GitHub (app/shell/release-app.sh makes them);
//! one click has app/shell/update-app.sh install it on this computer. That script outlives the engine it replaces.
use super::{autopilot, e, repo, util::*};
use crate::{VERSION, json::J, re};
use serde_json::{Value, json};
use std::{os::unix::process::CommandExt, path::PathBuf, process::{Command, Stdio}, sync::{Mutex, atomic::Ordering::Relaxed}, time::Duration};

const EVERY: f64 = 86400.; const AGAIN: f64 = 3600.; // after a look that failed
const LONG: f64 = 1200.; // an update that says nothing for this long isn't running any more

/// update.json: {"checked": when, "tried": when, "found": the newest release, "wanted": he asked for it while something was running}
pub struct Updates { file: PathBuf, run: PathBuf, s: Mutex<Value>, look: Mutex<()> }
fn number(v: &str) -> Option<[u32; 3]> { let m = re!(r"^(\d+)\.(\d+)\.(\d+)").captures(v)?; Some([m[1].parse().ok()?, m[2].parse().ok()?, m[3].parse().ok()?]) }
fn newer(a: &str, b: &str) -> bool { number(a) > number(b) }
/// What release-app.sh wrote, if it's all there. Nothing else gets as far as the window.
fn release(v: &Value) -> Option<Value> { if !re!(r"^\d+\.\d+\.\d+$").is_match(v.s("version")) { return None } Some(json!({"version": v["version"], "notes": cut(v.s("notes"), 8000), "published": v.s("published")})) }

impl Updates {
    pub fn new(file: PathBuf) -> Self { let s = Mutex::new(read_cache(&file)); Updates { run: file.with_file_name("update-run.json"), file, s, look: Mutex::new(()) } }
    fn set(&self, f: impl FnOnce(&mut Value)) { let mut s = lock(&self.s); if !s.is_object() { *s = json!({}) } f(&mut s); let _ = write_json(&self.file, &s, 2); drop(s); e().publish("change", json!({"what": ["update"]})) }
    /// What the window shows: {"version", "checked", "whats_new", "next": null or {"version", "notes", "published", "state": "ready|waiting|running|failed", "text"}}
    pub fn status(&self) -> Value {
        let s = lock(&self.s).clone(); let f = &s["found"]; let run = read_cache(&self.run); let quiet = unix() - run.f("at").unwrap_or(0.); let mine = |r: &Value| ["", f.s("version")].contains(&r.s("version")); let next = if newer(f.s("version"), VERSION) {
            let (state, text) = if run["state"] == "running" && quiet < LONG { ("running", run.s("text")) } else if s.b("wanted") { ("waiting", "It starts when the work that's running is done.") } else if run["state"] == "running" && mine(&run) { ("failed", "The update stopped halfway.") } else if run["state"] == "failed" && mine(&run) { ("failed", run.s("text")) } else { ("ready", "") };
            let mut n = f.clone(); n["state"] = state.into(); n["text"] = text.into(); n } else { Value::Null };
        json!({"version": VERSION, "checked": s.f("checked").map(iso), "problem": s["problem"], "whats_new": if f["version"] == VERSION { f["notes"].clone() } else { Value::Null }, "next": next})
    }
    /// Looks on GitHub now. No release yet is an answer too.
    pub fn check(&self) -> Res<()> {
        if e().demo.is_some() { return Ok(()) } let _one = lock(&self.look); let test = std::env::var("PHANTOM_RELEASES_URL").ok().filter(|u| !u.is_empty());
        let url = test.clone().or_else(|| { let o = Command::new("git").args(["-C"]).arg(repo()).args(["remote", "get-url", "origin"]).stdin(Stdio::null()).output().ok()?; let o = String::from_utf8_lossy(&o.stdout).trim().to_string(); let m = re!(r"github\.com[:/]([\w.-]+/[\w.-]+?)(?:\.git)?/?$").captures(&o)?; Some(format!("https://github.com/{}/releases/latest/download", &m[1])) });
        let got = (|| { let Some(url) = url else { return Err("The code here doesn't come from GitHub, so there's nowhere to look.".to_string()) };
            let mut c = Command::new("curl"); c.args(["-fsSL", "--connect-timeout", "15", "--max-time", "40", "--max-filesize", "1000000"]); if test.is_none() { c.args(["--proto", "=https"]); } let o = c.arg(format!("{url}/phantom-app.json")).stdin(Stdio::null()).output().map_err(|x| format!("curl can't be run: {x}"))?;
            if o.status.code() == Some(22) && String::from_utf8_lossy(&o.stderr).contains("404") { return Ok(Value::Null) } if !o.status.success() { return Err("GitHub couldn't be reached.".into()) }
            serde_json::from_slice(&o.stdout).ok().as_ref().and_then(release).ok_or_else(|| "The newest release isn't described the way it should be.".into()) })();
        self.set(|s| { s["tried"] = unix().into(); s["problem"] = Value::Null; match &got { Ok(f) => { s["checked"] = unix().into(); s["found"] = f.clone() } Err(t) => s["problem"] = t.as_str().into() } }); got.map(|_| ()).map_err(|t| Fail::Say(502, t))
    }
    fn due(&self) -> bool { let s = lock(&self.s); let since = |k: &str| unix() - s.f(k).unwrap_or(0.); since("checked").abs() > EVERY && since("tried").abs() > AGAIN }
    /// One click. While something is running it waits: the update changes the code that work runs from.
    pub fn install(&self) -> Res<()> {
        let now = self.status(); let n = &now["next"]; if n.is_null() { return clash("You have the newest version.") } if n["state"] == "running" { return Ok(()) }
        if e().demo.is_some() { let v = n.s("version").to_string(); self.say("running", &v, &format!("Getting version {v}")); go("update", move || { std::thread::sleep(Duration::from_secs(6)); e().updates.say("failed", &v, "This is a demo, so nothing was installed."); e().updates.set(|_| {}) }); self.set(|_| {}); return Ok(()) }
        if self.busy() { self.set(|s| s["wanted"] = true.into()); return Ok(()) } self.begin()
    }
    pub fn cancel(&self) { self.set(|s| s["wanted"] = false.into()) }
    fn busy(&self) -> bool { e().jobs.active().iter().any(|j| j["status"] != "waiting_pc") || e().library.renders().iter().any(|r| r.1["state"] == "running") || autopilot::edit_running_elsewhere() }
    fn say(&self, state: &str, version: &str, text: &str) { let _ = write_json(&self.run, &json!({"state": state, "version": version, "text": text, "at": unix()}), 0); }
    fn begin(&self) -> Res<()> {
        let v = lock(&self.s)["found"].s("version").to_string(); self.say("running", &v, &format!("Getting version {v}")); let script = repo().join("app/shell/update-app.sh");
        // In a unit of its own: the engine's is about to be restarted, and its window shouldn't live in it
        let quiet = |c: &mut Command| c.stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null()).status().is_ok_and(|s| s.success()); let path = std::env::var("PATH").unwrap_or_default();
        let place = std::env::var("PHANTOM_RELEASES_URL").unwrap_or_default();
        let unit = quiet(Command::new("systemd-run").args(["--user", "--collect", "--quiet", "--property=KillMode=process"]).arg(format!("--setenv=PATH={path}")).arg(format!("--setenv=PHANTOM_UPDATE_STATUS={}", self.run.display())).arg(format!("--setenv=PHANTOM_RELEASES_URL={place}")).arg(&script));
        if !unit { let mut c = Command::new(&script); c.env("PHANTOM_UPDATE_STATUS", &self.run).stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null()); unsafe { c.pre_exec(|| { libc::setsid(); Ok(()) }); }
            match c.spawn() { Ok(mut p) => go("updating", move || { let _ = p.wait(); }), Err(x) => { self.say("failed", &v, &format!("The update couldn't be started: {x}")); self.set(|s| s["wanted"] = false.into()); return clash("The update couldn't be started.") } } }
        self.set(|s| s["wanted"] = false.into()); Ok(())
    }
    /// Asks once a day, starts what waits, and tells the window how an update goes.
    pub fn start(&'static self) {
        if e().demo.is_some() { let [a, b, _] = number(VERSION).unwrap_or_default(); return self.set(|s| *s = json!({"checked": unix(), "found": {"version": format!("{a}.{}.0", b + 1), "published": now(), "notes": "- A bar shows how far the B-roll render is\n- Videos can skip their B-roll\n- The app updates itself with one click"}})) }
        go("updates", || { let u = &e().updates; let mut was = Value::Null; let mut n = 0u32; loop {
            if e().jobs.stopping.load(Relaxed) { return } if n % 60 == 5 && u.due() { let _ = u.check(); } n = n.wrapping_add(1);
            if lock(&u.s).b("wanted") && !u.busy() { let _ = u.begin(); }
            let run = read_cache(&u.run); if run != was { if !was.is_null() { u.set(|_| {}) } was = run }
            std::thread::sleep(Duration::from_secs(1))
        } })
    }
}

#[cfg(test)] mod tests {
    use super::*;
    #[test] fn versions() {
        for (a, b, yes) in [("1.0.1", "1.0.0", true), ("1.10.0", "1.9.9", true), ("1.0.0", "1.0.0", false), ("1.0.0", "1.0.1", false), ("1.0.0", "1.0.0-3-gabc1234", false), ("1.0.1", "1.0.0-3-gabc1234", true), ("1.0.0", "0.0.0-abc1234", true), ("", "0.0.0", false)] { assert_eq!(newer(a, b), yes, "{a} {b}") }
        assert_eq!(release(&json!({"version": "1.2.3", "notes": "- x", "published": "p", "sha256": "s"})), Some(json!({"version": "1.2.3", "notes": "- x", "published": "p"}))); assert_eq!(release(&json!({"version": "1.2.3; rm"})), None); assert_eq!(release(&json!([])), None);
    }
}
