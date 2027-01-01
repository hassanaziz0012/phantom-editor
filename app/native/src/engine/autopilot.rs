//! Work the app does by itself, and publishing.
//! - Autopilot keeps numbers fresh and starts the edit of a new recording. Nothing it starts publishes.
//! - Publisher does the upload of a video and the posts and email about it. What has been asked for and how far it got is
//!   on disk before anything starts, so nothing is ever sent twice.
use super::{e, jobs, library, project::{self, Project, video_id}, util::*};
use crate::json::J;
use serde_json::{Map, Value, json};
use std::{collections::HashMap, fs, path::{Path, PathBuf}, sync::{Condvar, Mutex}, time::{Duration, Instant}};

const HOUR: u64 = 3600;
/// How often it looks, and how long a recording must be unchanged before its edit starts. The tests can't wait that long.
fn minute() -> u64 { static M: std::sync::OnceLock<u64> = std::sync::OnceLock::new(); *M.get_or_init(|| std::env::var("PHANTOM_APP_TEST_MINUTE").ok().and_then(|m| m.parse().ok()).unwrap_or(60)) }
pub const CHANNELS: [(&str, &str); 3] = [("x", "X"), ("substack", "Substack"), ("email", "email")];
pub fn label(c: &str) -> &'static str { CHANNELS.iter().find(|x| x.0 == c).map_or("", |x| x.1) }

/// Running on a battery below 30 percent.
fn battery_low() -> bool { listed(Path::new("/sys/class/power_supply")).iter().any(|s| { let r = |f: &str| read_text(&s.join(f)).trim().to_string(); r("type") == "Battery" && r("status") == "Discharging" && r("capacity").parse::<i32>().is_ok_and(|c| c < 30) }) }
/// An edit started from a terminal or by Claude: two at once would fight for the processor.
pub fn edit_running_elsewhere() -> bool { fs::read_dir("/proc").into_iter().flatten().flatten().any(|d| d.file_name().as_encoded_bytes()[0].is_ascii_digit() && fs::read(d.path().join("cmdline")).is_ok_and(|c| c.split(|b| *b == 0).any(|w| w == b"projects.process_video"))) }

pub struct Autopilot { file: PathBuf, s: Mutex<State>, stop: Mutex<bool>, bell: Condvar }
struct State { disk: Value, seen: HashMap<String, (Value, Instant)>, today: Option<Vec<Value>> }
impl Autopilot {
    pub fn new(file: PathBuf) -> Self { let disk = read_cache(&file); Autopilot { file, s: Mutex::new(State { disk, seen: Default::default(), today: None }), stop: Default::default(), bell: Condvar::new() } }
    /// One thread, asleep until the next task is due.
    pub fn start(&'static self) {
        type Work = (u64, u64, fn(&'static Autopilot)); let tasks: [Work; 6] = [(2, minute(), Self::files), (1, 10 * minute(), Self::sheets), (5, HOUR / 4, Self::channel), (20, HOUR / 4, Self::status), (5 * minute(), HOUR, Self::extras), (10, minute(), Self::today)];
        go("scheduler", move || { let t0 = Instant::now(); let mut due: Vec<Instant> = tasks.iter().map(|t| t0 + Duration::from_secs(t.0)).collect(); loop {
            let i = (0..due.len()).min_by_key(|i| due[*i]).unwrap(); let mut stop = lock(&self.stop); while !*stop && due[i] > Instant::now() { stop = self.bell.wait_timeout(stop, due[i].saturating_duration_since(Instant::now())).unwrap().0 } if *stop { return } drop(stop);
            due[i] = Instant::now() + Duration::from_secs(tasks[i].1); if std::panic::catch_unwind(|| tasks[i].2(self)).is_err() { println!("scheduled task {i} failed") } } })
    }
    pub fn stop(&self) { *lock(&self.stop) = true; self.bell.notify_all() }
    fn on(&self, name: &str) -> bool { !e().role_laptop() && e().config.get("autopilot").b(name) && !battery_low() }
    /// Whether it last ran `every` seconds ago or more, also counting time before a restart.
    fn due(&self, name: &str, every: u64) -> bool { unix() - lock(&self.s).disk["last"].f(name).unwrap_or(0.) >= every as f64 }
    fn note(&self, f: impl FnOnce(&mut Value)) { let mut s = lock(&self.s); f(&mut s.disk); let _ = write_json(&self.file, &s.disk, 2); }
    fn ran(&self, name: &str) { self.note(|d| { if !d["last"].is_object() { d["last"] = json!({}) } d["last"][name] = unix().into() }) }

    // ── Keeping things fresh ──────────────────────────────────────────────
    fn files(&self) { let edit = self.on("process"); if edit || e().hub.listening() { e().library.scan() } if edit { self.process() } }
    /// Videos whose Shorts are out: start their week, and delete the folders whose week is over.
    pub fn look_at_finished(&self) { self.ran("finished"); let _ = super::finished::start(); }
    fn sheets(&self) { if self.on("refresh") { e().sheets.refresh() } }
    fn channel(&self) { if self.on("refresh") && self.due("channel", 3 * HOUR) { self.ran("channel"); e().channel.refresh() } }
    /// The 48 hour check of new videos, and the project rows of the sheet. Never on the laptop.
    fn status(&self) { if self.on("refresh") && self.due("status", 3 * HOUR) { self.run_status() } }
    pub fn run_status(&self) { if e().jobs.active().iter().any(|j| j["_meta"]["type"] == "status") { return } self.ran("status"); let _ = e().submit(&json!({"type": "command", "argv": ["projects", "status", "--less"], "title": "Check videos"}), super::How { meta: json!({"type": "status"}), hidden: true, ..Default::default() }); }
    fn extras(&self) {
        if self.on("fetch_ideas") && self.due("ideas", 24 * HOUR) { self.ran("ideas"); let _ = e().submit(&json!({"type": "command", "argv": ["ideas", "from-x"], "title": "Look for ideas"}), super::How { quiet: true, ..Default::default() }); }
        if !e().role_laptop() && self.due("finished", 6 * HOUR) { self.look_at_finished() }
        if self.on("plan_shorts") && !e().jobs.lane_busy("claude") { let had = lock(&self.s).disk.a("planned").to_vec(); if let Some(p) = e().library.projects().into_iter().find(|p| p.stage == 11 && !p.planned && !had.contains(&json!(p.name))) { self.note(|d| { if !d["planned"].is_array() { d["planned"] = json!([]) } d["planned"].as_array_mut().unwrap().push(p.name.clone().into()) }); let _ = e().submit(&json!({"type": "claude", "task": "shorts_plan", "project": p.name}), Default::default()); } } // one at a time
    }
    /// Things become due with time alone (a video goes public, 10:30 passes), so look once a minute.
    fn today(&self) { let items = super::attention::build(); let new = { let mut s = lock(&self.s); let new = s.today.as_ref() != Some(&items); if new { s.today = Some(items.clone()) } new }; if new { e().publish("change", json!({"what": ["today"]})) } if !e().role_laptop() { e().notify.check(&items) } } // the laptop shows the PC's notifications

    // ── Editing new recordings ────────────────────────────────────────────
    fn process(&self) {
        // These move recordings or render: no edit next to them
        let rendering = e().jobs.active().iter().any(|j| ["organize", "shorts_broll", "long_broll"].contains(&j["_spec"].s("task"))); if e().jobs.lane_busy("heavy") || rendering || edit_running_elsewhere() { return }
        for p in e().library.projects() { if self.refusal(&p).is_none() { let _ = e().submit(&library::process_spec(&p.name, "raw.mp4"), Default::default()); return } } // one at a time; submit() notes the attempt
    }
    /// Why this project's edit isn't started by itself, or None to start it. Same rules as organize-recordings.
    pub fn refusal(&self, p: &Project) -> Option<&'static str> {
        let raw = p.path.join("raw.mp4"); let Ok(m) = fs::metadata(&raw) else { lock(&self.s).seen.remove(&p.name); return Some("no recording") }; if p.yt.is_some() { return Some("already on YouTube") } if p.last.as_ref().and_then(|f| fs::metadata(f).ok()).is_some_and(|f| stamp(&f) >= stamp(&m)) { return Some("already edited") } if library::finished(&p.path).is_some() { return Some("already finished") }
        if p.path.join("mistakes.txt").exists() && !p.path.join("cuts.txt").exists() { return Some("waiting for cuts") } if library::is_draft(&p.path) { return Some("cuts not approved") }
        let look = json!([m.len(), stamp(&m)]); if lock(&self.s).disk["tried"][&p.name] == look { return Some("already tried") } if !e().jobs.active_for(&p.name).is_empty() { return Some("busy") }
        { let mut s = lock(&self.s); match s.seen.get(&p.name) { Some(x) if x.0 == look => if x.1.elapsed().as_secs_f64() < minute() as f64 * 0.9 { return Some("still changing") }, _ => { s.seen.insert(p.name.clone(), (look, Instant::now())); return Some("just appeared") } } }
        if unix() - mtime(&m) < minute() as f64 || raw.canonicalize().is_ok_and(|r| library::open_for_writing().contains(&r)) { return Some("still changing") } None
    }
    /// An edit of this recording was started, by hand or not: if it fails, only he starts it again.
    pub fn tried(&self, project: &str) { if let Ok(m) = fs::metadata(e().projects.join(project).join("raw.mp4")) { self.note(|d| { if !d["tried"].is_object() { d["tried"] = json!({}) } d["tried"][project] = json!([m.len(), stamp(&m)]) }) } }
}

// ── Publishing ────────────────────────────────────────────────────────────
/// One record per upload: job, state (uploading or up), publish_at, url, title, text, description, created, and
/// channels: {channel: {state, job, at, error}}. A channel goes pending, sending, sent, or failed or dismissed. "sending" is
/// on disk before its job exists, so after a crash the worst case is a post that wasn't sent and asks him to check.
pub struct Publisher { file: PathBuf, all: Mutex<Map<String, Value>>, broken: bool }
/// How the error of twitter/post_tweet.py starts when the tweet is certainly not out.
const NOT_POSTED: &str = "Not posted, safe to retry";
/// Whether a failed post is known not to be out, so it can be sent again without a look first.
pub fn not_posted(c: &Value) -> bool { c["state"] == "failed" && c.s("error").starts_with(NOT_POSTED) }

/// How youtube_api/upload_video.py starts the line that says the video is there already, from an upload outside the app.
const REFUSED: &str = "❌ This video is already on YouTube:";
/// The error of a post that the other upload may have sent.
pub const ELSEWHERE: &str = "The video was uploaded outside the app, so this may be out already.";

impl Publisher {
    pub fn new(file: PathBuf) -> Self { let r = read_json(&file); Publisher { broken: r.is_err(), file, all: Mutex::new(r.ok().flatten().and_then(|v| v.as_object().cloned()).unwrap_or_default()) } }
    fn save(&self, all: &Map<String, Value>) -> Res<()> { if self.broken { return Err(Fail::Broke(format!("{} is damaged, so nothing is published", self.file.display()))) } Ok(write_json(&self.file, &Value::Object(all.clone()), 2)?) }
    pub fn uploading(&self) -> bool { lock(&self.all).values().any(|r| r["state"] == "uploading") }

    /// Start the upload, or say why it can't go out as it is.
    pub fn upload(&self, id: &str, body: &Value) -> Res<Value> {
        let p = e().library.project(id)?; let Some(tell) = body["announce"].as_object().filter(|a| a.iter().all(|(k, v)| !label(k).is_empty() && v.is_boolean())) else { return no("Say for each post whether it should go out.") }; if !matches!(body.get("keep_checks"), None | Some(Value::Bool(_))) { return no("keep_checks must be true or false.") }
        let list = match &body["playlist"] { Value::Null => "", Value::String(s) if s.chars().count() <= 200 => s.trim(), v if !full(v) => "", _ => return no("That playlist name can't be used.") }; let at = set_to(&body["publish_at"])?;
        if e().role_laptop() { return clash("The PC is offline. Upload when it's back: the finished video is there.") } let info = library::upload_info(&p); if full(&info["problems"]) { return clash(info.a("problems").iter().map(J::text).collect::<Vec<_>>().join(" ")) }
        if tell.get("x") == Some(&true.into()) && info.i("post_length") > 280 { return clash(format!("The post has {} characters. X allows 280.", info.i("post_length"))) }
        let job = jobs::new_id();
        { let mut all = lock(&self.all); if all.get(id).is_some_and(|r| r["state"] == "uploading") || !e().jobs.active_for(id).is_empty() { return clash("Something is already running for this video. Wait until it's done.") } e().library.set_publish_date(id, at.as_deref())?;
          let ch: Map<String, Value> = CHANNELS.iter().filter(|c| tell.get(c.0) == Some(&true.into())).map(|c| (c.0.into(), json!({"state": "waiting"}))).collect(); all.insert(id.into(), json!({"job": job, "state": "uploading", "publish_at": at, "url": null, "title": p.title, "text": "", "description": "", "created": now(), "channels": ch})); self.save(&all)? }
        let mut argv = vec!["publish".into(), "yt".into(), p.last.as_ref().map_or(String::new(), |f| f.to_string_lossy().into()), "--keep-title".into(), "--skip-socials".into(), "--skip-email".into()]; if !list.is_empty() { argv.push(format!("--playlist={list}")) } if body["keep_checks"] == false { argv.push("--skip-qc".into()) }
        e().submit(&json!({"type": "command", "argv": argv, "project": id, "title": "Upload to YouTube"}), super::How { meta: json!({"type": "upload", "body": body}), id: Some(job), internal: true, ..Default::default() }).inspect_err(|_| { let mut all = lock(&self.all); all.shift_remove(id); let _ = self.save(&all); })
    }
    /// However the job ended, what counts is whether the video is on YouTube.
    fn upload_ended(&self, id: &str, job: &str, output: &str, failed: bool) {
        let refused = failed && lines(output).iter().any(|l| l.starts_with(REFUSED)); // then the other upload may have sent the posts: he looks first
        if !lock(&self.all).get(id).is_some_and(|r| r["state"] == "uploading" && r["job"] == job) { return } // already dealt with
        e().library.invalidate(Some(id)); let mut url = e().library.project(id).ok().and_then(|p| p.yt); if url.is_none() && let Some(v) = uploaded_id(output) { let u = format!("https://youtu.be/{v}"); let _ = e().library.save_uploaded(id, &u); url = Some(u) }
        { let mut all = lock(&self.all); let Some(url) = url else { all.shift_remove(id); let _ = self.save(&all); return }; let m = library::metadata(&e().projects.join(id)).unwrap_or_default(); let r = &mut all[id]; let title = [text(&m["title"]), text(&r["title"]), id.into()].into_iter().find(|t| !t.is_empty()).unwrap(); let private = r["publish_at"].is_null() && full(&m["privacyStatus"]) && text(&m["privacyStatus"]) != "public"; let t = text(&m["tweetTemplate"]);
          let post = library::tweet(if t.is_empty() { project::DEFAULT_TWEET } else { &t }, &url, &title); jobs::set(r, json!({"state": "up", "url": url, "title": title, "description": text(&m["description"]), "private": private, "text": post})); if let Some(c) = r["channels"].as_object_mut() { for x in c.values_mut() { if refused { jobs::set(x, json!({"state": "failed", "at": now(), "error": ELSEWHERE})) } else { x["state"] = "pending".into() } } }
          r["send_now"] = (r["publish_at"].is_null() && !private && !refused).into(); let _ = self.save(&all); } // public already, so the switches he left on go out right away
        self.send_now(); e().publish("change", json!({"what": ["today", "projects"], "id": id}))
    }

    // ── Posts and email ───────────────────────────────────────────────────
    fn is_public(&self, r: &Value) -> bool {
        if r["state"] != "up" { return false } let at = r["publish_at"].as_str().and_then(when); if at.is_some_and(|t| t > chrono::Local::now()) { return false }
        if let Some(v) = video_id(r.s("url")).and_then(|i| e().channel.video(&i)) && let Some(t) = at.or_else(|| when(r.s("created"))) && e().channel.fetched_after(t) { return v["privacy"] == "public" } !r.b("private") // Studio knows if the date was changed there
    }
    /// Records with something for him to send, or to check after a failure.
    pub fn due(&self) -> Vec<(String, Value)> { let all = lock(&self.all).clone(); all.into_iter().filter(|(_, r)| { let any = |s: &str| r["channels"].as_object().is_some_and(|c| c.values().any(|x| x["state"] == s)); any("failed") || (any("pending") && self.is_public(r) && !r.b("send_now")) }).collect() }
    /// The posts of one video, for its page.
    pub fn describe(&self, id: &str) -> Value { let Some(r) = lock(&self.all).get(id).cloned() else { return json!([]) }; let public = self.is_public(&r); r["channels"].as_object().into_iter().flatten().map(|(n, c)| json!({"channel": n, "label": label(n), "state": c["state"], "error": c["error"], "not_posted": not_posted(c), "at": c["at"], "job": c["job"], "can_send": matches!(c.s("state"), "pending" | "failed") && public, "text": if n == "email" { &r["description"] } else { &r["text"] }})).collect() }
    /// His click on one post, or on "all" the pending ones.
    pub fn act(&self, id: &str, channel: &str, action: &Value, checked: bool) -> Res<()> {
        if channel != "all" && label(channel).is_empty() { return Err(Fail::Gone) } let send = match action.as_str() { Some("send") => true, Some("dismiss") => false, _ => return no("Send or dismiss, nothing else.") };
        let r = lock(&self.all).get(id).cloned().ok_or(Fail::Gone)?; let public = self.is_public(&r); let names = { let mut all = lock(&self.all); let r = all.get_mut(id).ok_or(Fail::Gone)?; let ch = r["channels"].as_object_mut().ok_or(Fail::Gone)?; if channel != "all" && !ch.contains_key(channel) { return Err(Fail::Gone) }
            let names: Vec<String> = if channel == "all" { ch.iter().filter(|c| c.1["state"] == "pending").map(|c| c.0.clone()).collect() } else { vec![channel.into()] }; if names.is_empty() { return clash("There is nothing left to send.") }
            for n in &names { let s = ch[n].s("state"); if s == "sending" { return clash(format!("It's already being sent to {}.", label(n))) } if s == "sent" || s == "dismissed" { return clash(format!("That was already {s}.")) } if send && s == "failed" && !checked && !not_posted(&ch[n]) { return clash(format!("It may already have gone out. Look at {} first, then send again.", label(n))) } if send && !public { return clash("The video isn't public yet, so the link wouldn't work.") } }
            if !send { for n in &names { jobs::set(&mut ch[n], json!({"state": "dismissed", "at": now()})) } self.save(&all)? } names };
        if send { for n in names { self.send(id, &n)? } } e().publish("change", json!({"what": ["today", "projects"], "id": id})); Ok(())
    }
    /// Send what was switched on for videos that are public already.
    fn send_now(&self) { let wanted: Vec<(String, String)> = lock(&self.all).iter().filter(|r| r.1.b("send_now")).flat_map(|(p, r)| r["channels"].as_object().into_iter().flatten().filter(|c| c.1["state"] == "pending").map(|c| (p.clone(), c.0.clone())).collect::<Vec<_>>()).collect(); for (p, c) in wanted { let _ = self.send(&p, &c); } }
    fn send(&self, id: &str, channel: &str) -> Res<()> {
        let job = jobs::new_id(); let (argv, was) = { let mut all = lock(&self.all); let r = all.get_mut(id).ok_or(Fail::Gone)?; if !matches!(r["channels"][channel].s("state"), "pending" | "failed") { return Ok(()) }
            let was = r["channels"][channel].clone(); jobs::set(&mut r["channels"][channel], json!({"state": "sending", "job": job, "at": now(), "error": null})); let argv = argv(channel, r); self.save(&all)?; (argv, was) }; // on disk before the job exists: from here on it's never sent again by itself
        e().submit(&json!({"type": "command", "argv": argv, "project": id, "title": format!("Send to {}", label(channel))}), super::How { meta: json!({"type": "announce", "channel": channel}), id: Some(job.clone()), internal: true, ..Default::default() }).map(|_| ())
            .inspect_err(|_| { let mut all = lock(&self.all); if let Some(r) = all.get_mut(id).filter(|r| r["channels"][channel]["job"] == job) { r["channels"][channel] = was; r["send_now"] = false.into(); let _ = self.save(&all); } }) // there is no job, so it's his to send again
    }
    fn announce_ended(&self, id: &str, channel: &str, j: &Value) {
        let mut all = lock(&self.all); let Some(r) = all.get_mut(id) else { return }; let c = &mut r["channels"][channel]; if c["state"] != "sending" || c["job"] != j["id"] { return }
        if j["status"] == "done" { jobs::set(c, json!({"state": "sent", "at": now()})) } else if j["status"] == "cancelled" && j["started"].is_null() { c["state"] = "pending".into(); r["send_now"] = false.into() } else { jobs::set(c, json!({"state": "failed", "at": now(), "error": crate::json::or(j.s("error"), "It was stopped.")})) } let _ = self.save(&all); // pending: stopped before it ran
    }
    pub fn job_ended(&self, j: &Value, output: &str) { match j["_meta"].s("type") { "upload" => self.upload_ended(j.s("project"), j.s("id"), output, j["status"] == "failed"), "announce" => self.announce_ended(j.s("project"), j["_meta"].s("channel"), j), _ => {} } }
    /// After a restart: settle records whose job never got to exist, and send what was still to go.
    pub fn recover(&self) {
        let left: Vec<(String, String)> = lock(&self.all).iter().filter(|r| r.1["state"] == "uploading").map(|r| (r.0.clone(), r.1.s("job").into())).collect(); for (p, j) in left { if e().jobs.get(&j).is_none() { self.upload_ended(&p, &j, "", false) } }
        { let mut all = lock(&self.all); for r in all.values_mut() { if let Some(c) = r["channels"].as_object_mut() { for x in c.values_mut() { if x["state"] == "sending" && e().jobs.get(x.s("job")).is_none() { jobs::set(x, json!({"state": "failed", "at": now(), "error": "The app was closed at that moment."})) } } } } let _ = self.save(&all); } self.send_now()
    }
}
fn set_to(v: &Value) -> Res<Option<String>> { if v.is_null() || v == "" { return Ok(None) } let Some(t) = v.as_str().and_then(project::publish_date) else { return no("That date can't be read.") }; if t <= chrono::Local::now() + chrono::TimeDelta::minutes(5) { return no("Pick a time that hasn't passed yet.") } Ok(Some(project::minute(t))) }
/// The same as the upload command would run. Written so a text that starts with a dash isn't read as an option.
fn argv(channel: &str, r: &Value) -> Vec<String> { let t = |k: &str| r.s(k); match channel { "x" => vec!["publish".into(), "x".into(), "--".into(), t("text").into()], "substack" => vec!["publish".into(), "substack".into(), format!("--text={}", t("text"))], _ => vec!["publish".into(), "email".into(), format!("--title={}", t("title")), format!("--description={}", t("description")), format!("--url={}", t("url"))] } }
/// The video from the upload's own output, when metadata.json didn't get it.
fn uploaded_id(output: &str) -> Option<String> { lines(output).into_iter().rev().find_map(|l| ["Share URL: ", "Upload complete — video ID: "].iter().find_map(|m| l.split_once(m))).and_then(|x| video_id(x.1)) }
