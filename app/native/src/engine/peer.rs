//! The laptop and PC link.
//!
//! On the laptop it keeps an ssh tunnel to the PC's engine up, sends the window's requests there (gateway), answers from the
//! last known state while the PC is off, relays the PC's events, runs the file sync and hands over jobs that waited. On the
//! PC it serves /api/peer/* (api). Which side this is comes from the settings (peer.role); PHANTOM_APP_PEER_URL points
//! straight at a PC engine without ssh (tests).
use super::{api, e, library, server::{Body, Reply, Rest, file, head, say}, sync::{self, Syncer, Trouble}, util::{self, *}};
use crate::json::{J, or};
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use std::{collections::{HashMap, HashSet}, fs, io::{self, BufRead, BufReader, Read, Write}, net::{TcpListener, TcpStream, ToSocketAddrs}, path::PathBuf, process::{Child, Command, Stdio}, sync::{Condvar, Mutex, MutexGuard}, time::{Duration, Instant}};

const PC_PORT: u16 = 8765; const ONLINE_POLL: u64 = 15; const SYNC_EVERY: u64 = 60;

/// The PC can't be reached. The flag says that the request may have arrived there.
#[derive(Debug)] struct Away(bool);
impl std::fmt::Display for Away { fn fmt(&self, f: &mut std::fmt::Formatter) -> std::fmt::Result { f.write_str("The PC is not reachable.") } } impl std::error::Error for Away {}
fn away(sent: bool) -> io::Error { io::Error::other(Away(sent)) }
fn sent(x: &io::Error) -> Option<bool> { x.get_ref()?.downcast_ref::<Away>().map(|a| a.0) }
pub fn is_remote(x: &io::Error) -> bool { sent(x).is_some() }

/// The PC's engine, seen from the laptop.
#[derive(Clone)] pub struct Remote { host: String, port: u16, me: String, name: String }
pub struct Answer { pub status: u16, pub headers: Vec<(String, String)>, from: BufReader<TcpStream>, left: Option<u64> }
impl Remote {
    pub fn call(&self, method: &str, path: &str, body: Option<&[u8]>, headers: &[(String, String)], secs: u64) -> io::Result<Answer> {
        let t = Duration::from_secs(secs); let to = (self.host.as_str(), self.port).to_socket_addrs().ok().and_then(|mut a| a.next()).ok_or_else(|| away(false))?; let mut s = TcpStream::connect_timeout(&to, t.min(Duration::from_secs(10))).map_err(|_| away(false))?;
        let go = || -> io::Result<Answer> {
            s.set_read_timeout(Some(t))?; s.set_write_timeout(Some(t))?; s.set_nodelay(true)?; let mut h = format!("{method} {path} HTTP/1.1\r\nHost: {}\r\nX-Phantom-Peer: {}\r\nConnection: close\r\n", self.name, self.me); if method != "GET" { h += &format!("X-Phantom: 1\r\nContent-Length: {}\r\n", body.map_or(0, <[u8]>::len)) } for (k, v) in headers { h += &format!("{k}: {v}\r\n") }
            s.write_all((h + "\r\n").as_bytes())?; if let Some(b) = body { s.write_all(b)? } let mut r = BufReader::new(s); let mut l = String::new(); r.read_line(&mut l)?; let status = l.split(' ').nth(1).and_then(|x| x.trim().parse().ok()).ok_or(io::ErrorKind::InvalidData)?; let mut headers = vec![];
            loop { l.clear(); if r.read_line(&mut l)? == 0 { return Err(io::ErrorKind::UnexpectedEof.into()) } if l.trim().is_empty() { break } if let Some((k, v)) = l.split_once(':') { headers.push((k.trim().into(), v.trim().into())) } } let left = head(&headers, "content-length").and_then(|n| n.parse().ok()); Ok(Answer { status, headers, from: r, left })
        }; go().map_err(|_| away(true))
    }
}
impl Answer { pub fn length(&self) -> Option<u64> { self.left } pub fn whole(&mut self) -> io::Result<Vec<u8>> { let mut b = vec![]; self.read_to_end(&mut b)?; Ok(b) } }
impl Read for Answer { fn read(&mut self, b: &mut [u8]) -> io::Result<usize> { let n = self.left.map_or(b.len(), |l| b.len().min(l as usize)); if n == 0 { return Ok(0) } let got = self.from.read(&mut b[..n]).map_err(|_| away(true))?; if got == 0 && self.left.is_some() { return Err(away(true)) } if let Some(l) = &mut self.left { *l -= got as u64 } Ok(got) } } // cut off before its end

/// Whether someone is at this machine, or null if the desktop doesn't tell.
fn in_use() -> Value { let Some(o) = super::jobs::output(Command::new("loginctl").args(["show-user", &unsafe { libc::getuid() }.to_string(), "-p", "IdleHint", "-p", "IdleSinceHint"]), 5) else { return Value::Null }; let o = String::from_utf8_lossy(&o); let v = |k: &str| o.lines().find_map(|l| l.strip_prefix(k)).unwrap_or(""); if matches!(v("IdleSinceHint="), "" | "0") { Value::Null } else { (v("IdleHint=") == "no").into() } } // never set: this desktop doesn't report idleness
/// Changes when the network does.
fn network() -> String { fs::read_to_string("/proc/net/route").unwrap_or_default() }

#[derive(Default)] struct Bell { on: Mutex<bool>, c: Condvar }
impl Bell { fn ring(&self) { *lock(&self.on) = true; self.c.notify_all() } fn wait(&self, secs: f64) -> bool { let g: MutexGuard<bool> = lock(&self.on); *self.c.wait_timeout_while(g, Duration::from_secs_f64(secs.clamp(0., 1e6)), |on| !*on).unwrap().0 } fn quiet(&self) -> bool { std::mem::take(&mut *lock(&self.on)) } fn rung(&self) -> bool { *lock(&self.on) } }
#[derive(Default)] struct State { online: bool, seen: Option<String>, syncing: bool, outdated: bool, sync_at: Option<Instant>, sheets_at: Option<Instant>, remote: Option<Remote>, ssh: Option<(Child, String)>, laptop: Value, told: Value }
#[derive(Default)] pub struct Peer { s: Mutex<State>, stopping: Bell, link: Bell, sync: Bell, syncer: Mutex<Option<Syncer>>, hashes: std::sync::OnceLock<sync::Hashes>, runs: Mutex<HashSet<String>>, patches: Mutex<()> }

/// B-roll renders that run on this laptop, laid over what the PC says. broll/ isn't synced, so the PC doesn't know of them.
fn renders_here(d: &mut Value, list: bool) {
    let ours: HashMap<String, Value> = e().library.renders().into_iter().filter(|r| !r.1.is_null()).collect(); if ours.is_empty() { return }
    let lay = |x: &mut Value| if let Some(r) = ours.get(x.s("id")) && (r["state"] == "running" || x["render"].is_null()) { x["render"] = r.clone() };
    if list { d["projects"].as_array_mut().into_iter().flatten().for_each(lay) } else { lay(d) }
}

impl Peer {
    pub fn new() -> Self { let p = Peer::default(); let c = &e().config; let _ = fs::create_dir_all(c.cache.join("peer-cache")); { let mut s = lock(&p.s); s.outdated = true; s.laptop = read_cache(&c.data.join("peer-laptop.json")); s.told = read_cache(&c.data.join("sync-state.json")); } let _ = p.hashes.set(sync::Hashes::new(c.cache.join("manifest-hashes.json"))); p }
    // ── Who am I ──────────────────────────────────────────────────────────
    fn url() -> Option<(String, u16)> { let u = std::env::var("PHANTOM_APP_PEER_URL").ok()?; let a = u.split_once("://")?.1.trim_end_matches('/'); let (h, p) = a.rsplit_once(':')?; Some((h.into(), p.parse().ok()?)) }
    fn laptop(&self) -> bool { Self::url().is_some() || { let p = e().config.get("peer"); p["role"] == "laptop" && !p.s("ssh_host").is_empty() } }
    fn pc(&self) -> String { or(e().config.get("peer").s("ssh_host"), "PC").into() }
    fn online(&self) -> Option<Remote> { let s = lock(&self.s); if s.online { s.remote.clone() } else { None } }

    // ── Life ──────────────────────────────────────────────────────────────
    pub fn start(&'static self) { go("link", || self.link_loop()); go("sync", || self.sync_loop()); go("peer events", || self.event_loop()); go("previews", || self.preview_loop()) }
    pub fn stop(&self) { self.stopping.ring(); self.link.ring(); self.sync.ring(); self.stop_ssh() }
    /// He asked: try the PC now and sync.
    fn refresh(&self) { self.link.ring(); self.request_sync(0.) }
    pub fn local_changed(&self) { self.request_sync(sync::SETTLE + 1.) } // files are copied once they have been still for a while
    fn request_sync(&self, delay: f64) { { let mut s = lock(&self.s); let t = Instant::now() + Duration::from_secs_f64(delay); s.sync_at = Some(s.sync_at.map_or(t, |a| a.min(t))) } self.sync.ring() }

    // ── The tunnel ────────────────────────────────────────────────────────
    fn stop_ssh(&self) { let ssh = lock(&self.s).ssh.take(); if let Some((mut p, _)) = ssh { unsafe { libc::kill(p.id() as i32, libc::SIGTERM); } for _ in 0..50 { if p.try_wait().is_ok_and(|s| s.is_some()) { return } std::thread::sleep(Duration::from_millis(100)) } let _ = p.kill(); let _ = p.wait(); } }
    /// Make sure there is something to talk to (start ssh if it isn't running).
    fn connect(&self) {
        let me = e().machine().to_string(); if let Some((host, port)) = Self::url() { lock(&self.s).remote = Some(Remote { name: format!("127.0.0.1:{port}"), host, port, me }); return } let host = self.pc();
        if lock(&self.s).ssh.as_mut().is_some_and(|(p, h)| *h == host && p.try_wait().is_ok_and(|s| s.is_none())) { return } self.stop_ssh(); let Some(port) = TcpListener::bind("127.0.0.1:0").ok().and_then(|l| l.local_addr().ok()).map(|a| a.port()) else { return };
        // The tunnel dies with the engine, even though the service only stops its main process
        let mut a = vec!["ssh".to_string(), "-N".into(), "-L".into(), format!("127.0.0.1:{port}:127.0.0.1:{PC_PORT}")]; for o in ["BatchMode=yes", "ConnectTimeout=8", "ServerAliveInterval=15", "ServerAliveCountMax=2", "ExitOnForwardFailure=yes", "ControlMaster=no", "ControlPath=none"] { a.extend(["-o".into(), o.into()]) } a.extend(["--".into(), host.clone()]);
        let mut c = Command::new(&a[0]); c.args(&a[1..]).stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null()); unsafe { use std::os::unix::process::CommandExt; c.pre_exec(|| { libc::prctl(libc::PR_SET_PDEATHSIG, libc::SIGTERM); Ok(()) }); } let Ok(p) = c.spawn() else { return };
        { let mut s = lock(&self.s); s.ssh = Some((p, host)); s.remote = Some(Remote { host: "127.0.0.1".into(), port, me, name: format!("127.0.0.1:{PC_PORT}") }) }
        for _ in 0..40 { if self.stopping.rung() || lock(&self.s).ssh.as_mut().is_none_or(|p| p.0.try_wait().is_ok_and(|s| s.is_some())) || TcpStream::connect(("127.0.0.1", port)).is_ok() { return } std::thread::sleep(Duration::from_millis(250)) }
    }
    /// Ask the PC if it is there.
    fn check(&self) -> bool { let r = lock(&self.s).remote.clone(); let ok = r.is_some_and(|r| r.call("GET", "/api/peer/hello", None, &[], 8).is_ok_and(|mut a| a.status == 200 && a.whole().is_ok())); self.set_online(ok); ok }
    fn set_online(&self, ok: bool) { let changed = { let mut s = lock(&self.s); if ok { s.seen = Some(now()) } let c = s.online != ok; s.online = ok; if c && ok { s.outdated = true } c }; if changed { println!("the PC is {}", if ok { "reachable" } else { "not reachable" }); if ok { self.request_sync(0.) } e().publish("change", json!({"what": ["peer", "projects", "shorts", "ideas", "channel", "jobs", "today"]})) } }
    fn link_loop(&self) {
        let mut delay = 5.; while !self.stopping.rung() {
            if !self.laptop() { self.stop_ssh(); self.link.wait(10.); self.link.quiet(); continue } self.connect(); if self.check() { delay = 5.; self.link.wait(ONLINE_POLL as f64); self.link.quiet(); continue }
            // While the PC is off this laptop reads the sheets itself, so Shorts and ideas can still be decided
            let read = { let mut s = lock(&self.s); let due = s.sheets_at.is_none_or(|t| t.elapsed().as_secs() >= 600); if due { s.sheets_at = Some(Instant::now()) } due }; if read { e().sheets.refresh() }
            // Off: wait longer each time, but start over when the network or he says so
            let (net, mut waited) = (network(), 0.); while waited < delay && !self.link.wait(f64::min(5., delay - waited)) { waited += 5.; if network() != net { break } } let woken = self.link.quiet() || waited < delay; delay = if woken { 5. } else { f64::min(120., delay * 2.) }
        }
    }

    // ── Events from the PC ────────────────────────────────────────────────
    // What changed there before the stream opened was never told, so the copies count as old
    fn event_loop(&self) { while !self.stopping.rung() { if let Some(r) = self.online().filter(|_| self.laptop()) && let Ok(a) = r.call("GET", "/api/events", None, &[], 90) && a.status == 200 { lock(&self.s).outdated = true; self.relay(a) } self.stopping.wait(2.); } }
    fn relay(&self, a: Answer) { let mut r = a.from; let (mut l, mut name, mut data) = (String::new(), String::from("message"), String::new()); while !self.stopping.rung() { l.clear(); if r.read_line(&mut l).unwrap_or(0) == 0 { return } let t = l.trim_end_matches(['\r', '\n']); if let Some(n) = t.strip_prefix("event:") { name = n.trim().into() } else if let Some(d) = t.strip_prefix("data:") { data += d.trim() } else if t.is_empty() && !data.is_empty() { if let Ok(v) = serde_json::from_str::<Value>(&data) { self.on_event(&name, v) } name = "message".into(); data.clear() } } }
    fn on_event(&self, name: &str, d: Value) {
        if !matches!(name, "change" | "job" | "render" | "toast" | "light") || !d.is_object() { return } if name == "change" { lock(&self.s).outdated = true; if d.a("what").contains(&json!("projects")) { self.request_sync(sync::SETTLE + 1.) } }
        if name == "toast" && d.b("desktop") { // shown here too, unless the PC says someone is using it right now
            let there = self.online().and_then(|r| r.call("GET", "/api/peer/presence", None, &[], 8).ok()).and_then(|mut a| serde_json::from_slice::<Value>(&a.whole().ok()?).ok()).is_some_and(|v| v["in_use"] == true); if !there { e().notify.show_remote(&d) } }
        e().publish(name, d)
    }

    // ── Sync, waiting jobs, previews ──────────────────────────────────────
    /// Fetch what the window reads, so there is something to show when the PC goes off, seen or not.
    fn keep_copies(&self, r: &Remote) -> io::Result<()> {
        lock(&self.s).outdated = false; let mut projects = Value::Null; for p in ["/api/state", "/api/projects", "/api/shorts", "/api/ideas", "/api/channel", "/api/jobs"] { let d = self.fetch(r, p)?; if p == "/api/projects" { projects = d } }
        for p in projects.a("projects") { let path = format!("/api/projects/{}", quote(p.s("id"), "")); if self.cached(&path).is_none_or(|c| c.0["updated"] != p["updated"]) { self.fetch(r, &path)?; } } Ok(())
    }
    fn fetch(&self, r: &Remote, path: &str) -> io::Result<Value> { let mut a = r.call("GET", path, None, &[], 60)?; let b = a.whole()?; if a.status != 200 { return Ok(Value::Null) } let d: Value = serde_json::from_slice(&b).unwrap_or_default(); self.store(path, &d); Ok(d) }
    /// One round. (it ran to the end, something was left for the next one)
    fn sync_now(&self, r: &Remote) -> Result<(bool, bool), Trouble> {
        let told = |on: bool| { lock(&self.s).syncing = on; e().publish("change", json!({"what": ["peer"]})) }; let c = &e().config; let mut g = lock(&self.syncer); let y = g.get_or_insert_with(|| Syncer::new(&e().projects, &c.data, &c.cache, e().machine(), &self.pc())); y.pc = self.pc(); told(true);
        let out = y.sync(r, &|p| e().library.invalidate(Some(p))); { let mut t = json!({"last_sync": y.state["last_sync"], "conflicts": y.state["conflicts"], "deleted": y.state["deleted"], "problems": y.state["problems"]}); t["problem"] = json!(y.problem); lock(&self.s).told = t } let busy = y.busy; told(false); let ran = out?; if ran && busy { self.request_sync(sync::SETTLE + 1.) } Ok((ran, busy))
    }
    fn sync_loop(&self) {
        while !self.stopping.rung() {
            let due = { let mut s = lock(&self.s); let d = s.sync_at; if d.is_some_and(|d| d <= Instant::now()) { s.sync_at = None } d }; if due.is_none_or(|d| d > Instant::now()) { let t = due.map_or(SYNC_EVERY as f64, |d| d.saturating_duration_since(Instant::now()).as_secs_f64().min(SYNC_EVERY as f64)); if self.sync.wait(t) { self.sync.quiet(); continue } if due.is_some() { continue } }
            let Some(r) = self.online().filter(|_| self.laptop()) else { continue };
            // Waiting jobs go only once the PC has the files they were made with
            let done = (|| -> Result<(), Trouble> { self.tell_ideas(&r)?; if self.sync_now(&r)? == (true, false) { self.hand_over(&r)? } let old = lock(&self.s).outdated; if old { self.keep_copies(&r)? } Ok(()) })(); match done { Err(Trouble::Io(x)) if is_remote(&x) => self.link.ring(), Err(x) => println!("sync: {x}"), Ok(()) => {} }
        }
    }
    /// Send the jobs that waited for the PC. The PC drops a repeat of the same key.
    fn hand_over(&self, r: &Remote) -> io::Result<()> {
        for j in e().jobs.waiting_for_pc() {
            let id = j.s("id"); let mut spec = j["_spec"].clone(); let mut q = if spec["method"].is_string() && spec["path"].is_string() { json!({"method": spec["method"], "path": spec["path"], "body": spec["body"]}) } else { if let Some(o) = spec.as_object_mut() { o.shift_remove("where"); } json!({"method": "POST", "path": "/api/jobs", "body": spec}) }; q["key"] = format!("{}:{id}", e().machine()).into();
            let mut a = r.call("POST", "/api/peer/run", Some(&dump(&q, 0)), &[("Content-Type".into(), "application/json".into())], 120)?; let b = a.whole()?; if a.status != 200 { println!("the PC did not take job {id}: HTTP {}", a.status); return Ok(()) } let v: Value = serde_json::from_slice(&b).unwrap_or_default(); if v.b("busy") { continue } e().jobs.handed_over(id);
            let wrong = if v.b("unknown") { "It may or may not have run. Check on the PC before trying again.".to_string() } else if v.i("status") >= 300 { or(v["body"].s("error"), "The PC refused it.").into() } else { continue }; let t = "A waiting job did not start"; e().notify.toast(t, &wrong, None, "error"); e().notify.send(&format!("peer-handover:{id}"), t, &wrong, None, "error")
        } Ok(())
    }
    fn preview_loop(&self) { while !self.stopping.wait(20.) { if self.laptop() { if let Some(r) = self.online() && let Err(x) = e().previews.fetch(&r) && !is_remote(&x) { println!("previews: {x}") } self.stopping.wait(280.); } else if e().previews.wanted() { e().previews.build_next() } } }

    // ── Status ────────────────────────────────────────────────────────────
    pub fn status(&self) -> Value {
        let s = lock(&self.s); if self.laptop() { let t = &s.told; let list = |k: &str, f: fn(&Value) -> String| t.a(k).iter().map(f).collect::<Vec<_>>();
            return json!({"name": self.pc(), "online": s.online, "last_seen": s.seen, "last_sync": t["last_sync"], "syncing": s.syncing, "conflicts": t.a("conflicts").len(), "conflict_files": list("conflicts", |c| format!("{} ({})", c.s("path"), c.s("side"))), "deleted": list("deleted", |d| format!("{} (gone on the {})", d.s("path"), d.s("on"))), "problem": if t["problem"].is_string() { t["problem"].clone() } else { t.a("problems").first().cloned().unwrap_or_default() }}) }
        let host = e().config.get("peer").s("ssh_host").to_string(); let n = or(s.laptop.s("name"), &host); if n.is_empty() { return Value::Null } let at = s.laptop.f("at").unwrap_or(0.);
        json!({"name": n, "online": unix() - at < 3. * ONLINE_POLL as f64, "last_seen": if at > 0. { chrono::DateTime::from_timestamp(at as i64, 0).map_or(Value::Null, |t| t.with_timezone(&chrono::Local).format("%Y-%m-%dT%H:%M:%S%:z").to_string().into()) } else { Value::Null }, "last_sync": null, "syncing": false, "conflicts": 0})
    }

    // ── /api/peer/* (both machines) ───────────────────────────────────────
    pub fn api(&self, method: &str, full: &str, h: &[(String, String)], body: &mut Rest) -> Reply {
        let (path, q) = full.split_once('?').unwrap_or((full, "")); if let Some(n) = head(h, "x-phantom-peer").filter(|n| !n.is_empty()) { let n = cut(&n, 64); let mut s = lock(&self.s); let old = std::mem::take(&mut s.laptop); let saved = old.f("saved").unwrap_or(0.); let write = unix() - saved > 60. || old["name"] != *n; s.laptop = json!({"name": n, "at": unix(), "saved": if write { unix() } else { saved }}); if write { let _ = write_json(&e().config.data.join("peer-laptop.json"), &s.laptop, 2); } }
        match (method, path) {
            ("GET", "/api/peer/hello") => say(200, json!({"name": e().machine(), "time": unix()})), ("GET", "/api/peer/presence") => say(200, json!({"in_use": in_use()})), ("POST", "/api/peer/run") => match body.all(4 << 20) { Ok(b) => self.run(&b), Err(_) => say(400, json!({"error": "Bad request."})) }, ("GET", "/api/peer/previews" | "/api/peer/preview") => e().previews.serve(path, &query(q)),
            _ => { let c = &e().config; let r = sync::serve(method, full, h, body, &e().projects, self.hashes.get().unwrap(), &c.data.join("sync-backups"), &|p| e().library.invalidate(Some(p))); let _ = io::copy(body, &mut io::sink()); r } // a refused upload still has to be read, or the laptop sees a cut line, not the reason
        }
    }
    /// Run a laptop's waiting request here, at most once per key.
    fn run(&self, raw: &[u8]) -> Reply {
        let bad = |s: u16, t: &str| say(s, json!({"error": t})); let q: Value = serde_json::from_slice(raw).unwrap_or_default(); let (key, method, path) = (text(&q["key"]), q.s("method"), q.s("path")); if key.is_empty() || method.is_empty() { return bad(400, "Bad request.") }
        if !["POST", "PUT", "PATCH"].contains(&method) || !["/api/jobs", "/api/projects", "/api/shorts/", "/api/ideas/", "/api/announcements/"].iter().any(|p| path.starts_with(p)) { return bad(400, "That can't be run for another machine.") } let store = e().config.data.join("peer-runs.json"); let broken = || bad(500, "The record of past jobs is damaged, so nothing was run.");
        { let mut on = lock(&self.runs); let Ok(r) = read_json(&store) else { return broken() }; let mut r = r.unwrap_or_else(|| json!({})); if let Some(x) = r.get(&key) { return if x.get("status").is_some() { say(200, x.clone()) } else if on.contains(&key) { say(200, json!({"busy": true})) } else { say(200, json!({"unknown": true})) } }
          let Some(o) = r.as_object_mut() else { return broken() }; let cut = unix() - 90. * 86400.; o.retain(|_, v| v.f("at").unwrap_or(0.) > cut); o.insert(key.clone(), json!({"at": unix()})); if write_json(&store, &r, 2).is_err() { return bad(500, "The record of past jobs couldn't be written, so nothing was run.") } on.insert(key.clone()); } // written first: a crash now must not run it twice
        let (status, out) = local(method, path, &if q["body"].is_null() { vec![] } else { dump(&q["body"], 0) }); let rec = json!({"at": unix(), "status": status, "body": out}); let mut on = lock(&self.runs); if let Ok(Some(mut r)) = read_json(&store) { r[&key] = rec.clone(); let _ = write_json(&store, &r, 2); } on.remove(&key); say(200, rec)
    }

    // ── The laptop's gateway ──────────────────────────────────────────────
    /// The answer of the PC, or of the last known state. None: this engine answers for itself.
    pub fn gateway(&self, method: &str, full: &str, h: &[(String, String)], body: &mut Rest) -> Option<Reply> {
        if head(h, "x-phantom-local").is_some() || !self.laptop() { return None } let path = full.split('?').next().unwrap_or(""); let parts: Vec<String> = path.trim_matches('/').split('/').map(unquote).collect(); let p: Vec<&str> = parts.iter().map(String::as_str).collect();
        if ["/media/", "/thumb/", "/light/"].iter().any(|x| path.starts_with(x)) { return self.media(method, full, h, &p) } if ["/api/events", "/api/settings", "/api/commands", "/api/update"].contains(&path) || p[1] == "projects" && p.last() == Some(&"open") || p[1] == "jobs" && p.len() > 2 && e().jobs.get(p[2]).is_some() { return None } // about the machine he sits at, or a job of its own
        let online = self.online(); if method == "GET" && path == "/api/recordings" && online.is_none() { return None } // recordings made on this laptop can be filed while the PC is off
        let mut given: Option<Vec<u8>> = None; let own = |b: &[u8]| { let (s, v) = local(method, full, b); say(s, v) };
        if method == "POST" && ["/api/refresh", "/api/jobs", "/api/recordings/assign", "/api/light"].contains(&path) {
            let raw = match body.all(4 << 20) { Ok(b) => b, Err(_) => return Some(say(413, json!({"error": "That is too big."}))) }; let want: Value = serde_json::from_slice(&raw).unwrap_or_default();
            if path == "/api/recordings/assign" && want["file"].as_str().is_some_and(|f| !f.contains('/') && e().videos.join(f).is_file()) { let a = own(&raw); self.local_changed(); return Some(a) }
            if path == "/api/light" { let u = want.s("url").split('?').next().unwrap_or("").strip_prefix("/media/").and_then(|u| u.split_once('/')).map(|(a, b)| (unquote(a), unquote(b))); if u.is_some_and(|(a, b)| library::file(&a, &b).is_ok()) { return Some(own(&raw)) } }
            if path == "/api/refresh" { self.refresh(); if want["what"] == "sync" || want["what"] == "status" && online.is_none() { return Some(say(200, json!({"ok": true}))) } } if online.is_none() || path == "/api/jobs" && want["where"] == "local" { return Some(own(&raw)) } given = Some(raw)
        }
        if let Some(r) = online {
            let b = match given { Some(b) => b, None => match body.all(64 << 20) { Ok(b) => b, Err(_) => return Some(say(413, json!({"error": "That is too big."}))) } }; match self.proxy(&r, method, full, h, &b) { Ok(a) => return Some(a), Err(x) => { self.link.ring(); self.set_online(false); if method != "GET" { return Some(if sent(&x) == Some(true) { say(502, json!({"error": "The PC went away. Check whether it happened before trying again."})) } else { say(503, json!({"error": "The PC just went offline. Try again."})) }) } } } }
        if method == "GET" { return self.offline(full, path, &p) }
        if method == "POST" && path == "/api/ideas" { let a = local(method, full, &body.all(4 << 20).unwrap_or_default()); if a.0 < 300 { let _g = lock(&self.patches); let f = self.dir().join("ideas-patches.json"); let mut all = read_cache(&f); if !all.is_object() { all = json!({}) } all[a.1.s("id")] = a.1.clone(); let _ = write_json(&f, &all, 2); } return Some(say(a.0, a.1)) }
        if method == "PATCH" && p.len() > 2 && matches!(p[1], "shorts" | "ideas") { let raw = body.all(4 << 20).unwrap_or_default(); let a = own(&raw); if a.status < 300 { let f = self.dir().join(format!("{}-patches.json", p[1])); let mut all = read_cache(&f); let k = p[2..].join("/"); if !all[&k].is_object() { all[&k] = json!({}) } if let Ok(Value::Object(o)) = serde_json::from_slice(&raw) { for (n, v) in o { all[&k][n] = v } let _ = write_json(&f, &all, 2); } } return Some(a) }
        self.local_changed(); None
    }
    fn proxy(&self, r: &Remote, method: &str, full: &str, h: &[(String, String)], body: &[u8]) -> io::Result<Reply> {
        let pass: Vec<(String, String)> = h.iter().filter(|x| !["host", "origin", "referer", "connection", "content-length", "accept-encoding", "x-phantom", "x-phantom-local", "x-phantom-peer", "transfer-encoding", "keep-alive", "expect"].contains(&x.0.to_lowercase().as_str())).cloned().collect(); let mut a = r.call(method, full, if body.is_empty() { None } else { Some(body) }, &pass, 120)?; let path = full.split('?').next().unwrap_or("");
        let ours = method == "GET" && a.status == 200 && ["/api/state", "/api/projects", "/api/shorts", "/api/ideas", "/api/channel", "/api/jobs", "/api/recordings"].iter().any(|c| path.starts_with(c)) && head(&a.headers, "content-type").is_some_and(|t| t.starts_with("application/json")) && !path.ends_with("/log");
        if ours { let mut d: Value = serde_json::from_slice(&a.whole()?).map_err(|_| away(true))?; self.store(full, &d);
            match path { "/api/state" => d = self.merge(d), "/api/jobs" => { let mut j = e().jobs.list(); j.extend(d.a("jobs").iter().cloned()); d["jobs"] = j.into() } "/api/recordings" => { let theirs: HashSet<String> = d.a("recordings").iter().map(|r| r.s("file").into()).collect(); let mut l = d.a("recordings").to_vec(); l.extend(library::recordings().into_iter().filter(|r| !theirs.contains(r.s("file")))); d["recordings"] = l.into() } "/api/shorts" => { let _ = fs::remove_file(self.dir().join("shorts-patches.json")); } "/api/ideas" => self.own_ideas(&mut d), "/api/projects" => renders_here(&mut d, true), _ if path.starts_with("/api/projects/") && path.matches('/').count() == 3 => renders_here(&mut d, false), _ => {} } return Ok(say(200, d)) }
        let headers = ["Content-Type", "Content-Length", "Content-Range", "Accept-Ranges", "Cache-Control", "ETag", "Last-Modified"].iter().filter_map(|k| Some((k.to_string(), head(&a.headers, k)?))).collect(); Ok(Reply { status: a.status, headers, body: Body::Stream(Box::new(a)) })
    }
    /// Of what was changed here while the PC was off, only the ideas he added stay, until the PC has them too.
    fn own_ideas(&self, d: &mut Value) {
        let _g = lock(&self.patches); let f = self.dir().join("ideas-patches.json"); let mut all = read_cache(&f); let Some(o) = all.as_object_mut().filter(|o| !o.is_empty()) else { return }; let there: HashSet<String> = d.a("ideas").iter().map(|i| i.s("id").into()).collect(); o.retain(|id, i| i["idea"].is_string() && !there.contains(id));
        if o.is_empty() { let _ = fs::remove_file(&f); return } if let Some(l) = d["ideas"].as_array_mut() { l.extend(o.values().cloned()) } let _ = write_json(&f, &all, 2);
    }
    /// Tell the PC the ideas he added here while it was off. It would find them in the sheet, but only at its next look.
    fn tell_ideas(&self, r: &Remote) -> io::Result<()> {
        let file = self.dir().join("ideas-patches.json"); let all = { let _g = lock(&self.patches); read_cache(&file) }; let json = [("Content-Type".to_string(), "application/json".to_string())];
        let ask = |method: &str, path: &str, q: Value| r.call(method, path, Some(&dump(&q, 0)), &json, 60).and_then(|mut a| { a.whole()?; Ok(a.status) });
        for (id, i) in all.as_object().into_iter().flatten().filter(|(_, i)| i["idea"].is_string()) {
            let there = e().sheets.idea_list().iter().any(|x| x["id"] == **id);
            let done = e().sheets.hand_new(id, |mine| {
                if !there { return Ok(true) } // out of the sheet again: archived
                if !matches!(ask("POST", "/api/ideas", json!({"idea": i["idea"], "note": i["source"]}))?, 200..=299 | 409) { return Ok(false) } // a PC that doesn't know how finds it in the sheet later
                let more: serde_json::Map<String, Value> = mine.iter().filter(|q| q["field"] == "decision" || q["field"] == "reason").map(|q| (q.s("field").into(), q["value"].clone())).collect(); if !more.is_empty() { ask("PATCH", &format!("/api/ideas/{id}"), more.into())?; } Ok(true)
            });
            match done { None => { self.request_sync(3.); continue } Some(Err(x)) => return Err(x), Some(Ok(false)) => continue, Some(Ok(true)) => {} }
            { let _g = lock(&self.patches); let mut now = read_cache(&file); if let Some(o) = now.as_object_mut() { o.shift_remove(id); let _ = write_json(&file, &now, 2); } } lock(&self.s).outdated = true; e().publish("change", json!({"what": ["ideas"]}))
        } Ok(())
    }
    fn dir(&self) -> PathBuf { e().config.cache.join("peer-cache") }
    fn file(&self, full: &str) -> PathBuf { self.dir().join(format!("{}.json", &hex(&Sha256::digest(unquote(full)))[..24])) } // the window and this file encode names differently
    fn store(&self, full: &str, d: &Value) { let _ = write_json(&self.file(full), &json!({"at": now(), "data": d}), 0); }
    fn cached(&self, full: &str) -> Option<(Value, Value)> { let mut c = read_cache(&self.file(full)); if c.get("data").is_some() { Some((c["data"].take(), c["at"].take())) } else { None } }
    /// The PC's state with this machine's own name, settings and jobs.
    fn merge(&self, mut d: Value) -> Value { let mut l = e().state(); let mut j = l.a("jobs").to_vec(); j.extend(d.a("jobs").iter().cloned()); d["jobs"] = j.into(); if d["counts"].is_object() { d["counts"]["jobs"] = (d["counts"].i("jobs") + l["counts"].i("jobs")).into() } d["machine"] = l["machine"].take(); d["settings"] = l["settings"].take(); d }
    /// The last known answer, with what was changed here since laid over it.
    fn offline(&self, full: &str, path: &str, p: &[&str]) -> Option<Reply> {
        let c = self.cached(full); let old = |mut d: Value, at: Value| { d["stale"] = true.into(); d["stale_since"] = at; Some(say(200, d)) };
        if path == "/api/jobs" { let (d, at) = c.unwrap_or_default(); let mut j = e().jobs.list(); j.extend(d.a("jobs").iter().cloned()); return old(json!({"jobs": j}), at) } if path == "/api/state" { let (d, at) = c?; let n = d["counts"]["jobs"].clone(); let mut d = self.merge(d); if d["counts"].is_object() { d["counts"]["jobs"] = n } return old(d, at) }
        if p[1] == "jobs" { return Some(say(503, json!({"error": "The PC is off, so its job log can't be read."}))) } let (mut d, at) = c?;
        d["render"] = Value::Null; if let Some(l) = d["projects"].as_array_mut() { for x in l { x["render"] = Value::Null } } // nobody knows how far the PC's are now
        match p[1] {
            "projects" if p.len() == 2 => { let mut mine = e().library.list(); let mut out = vec![]; for mut x in d.a("projects").to_vec() { if let Some(i) = mine.iter().position(|m| m["id"] == x["id"]) { let m = mine.remove(i); for k in ["title", "title_reviewed", "thumb"] { if util::full(&m[k]) { x[k] = m[k].clone() } } } out.push(x) } out.extend(mine); d["projects"] = out.into() } // the rest were made here while the PC was off
            "projects" => if let (200, l) = local("GET", full, &[]) { for (k, v) in l.as_object().into_iter().flatten() { if ["title", "title_reviewed", "titles", "cuts", "has_cuts", "has_mistakes", "mistakes", "has_outline", "thumb", "thumbnails"].contains(&k.as_str()) || k.starts_with("outline") || k.starts_with("metadata") { d[k] = v.clone() } }
                let mut mine = l.a("files").to_vec(); if let Some(f) = d["files"].as_array_mut() { for x in f.iter_mut() { if let Some(i) = mine.iter().position(|m| m["name"] == x["name"]) { *x = mine.remove(i) } } f.extend(mine) } },
            "shorts" | "ideas" => { let all = read_cache(&self.dir().join(format!("{}-patches.json", p[1]))); if let Some(rows) = d[if p[1] == "shorts" { "clips" } else { "ideas" }].as_array_mut() { for r in rows { let k = if p[1] == "shorts" { format!("{}/{}", r.s("project"), r.s("id")) } else { r.s("id").into() }; if let Some(o) = all[&k].as_object() { for (n, v) in o { r[n] = v.clone() } } } }
                if let Some(l) = d["ideas"].as_array_mut() { let there: HashSet<String> = l.iter().map(|i| i.s("id").into()).collect(); l.extend(all.as_object().into_iter().flatten().filter(|(id, i)| i["idea"].is_string() && !there.contains(*id)).map(|(_, i)| i.clone())) } } _ => {}
        } if p[1] == "projects" { renders_here(&mut d, p.len() == 2) } old(d, at)
    }

    // ── Videos and pictures ───────────────────────────────────────────────
    fn media(&self, method: &str, full: &str, h: &[(String, String)], p: &[&str]) -> Option<Reply> {
        let rel = p[1..].join("/"); let here = sync::resolve(&e().projects, &rel).ok()?; if here.is_file() || !matches!(method, "GET" | "HEAD") { return None } let thumb = p[0] == "thumb"; let saved = self.dir().join(format!("thumb-{}", &hex(&Sha256::digest(full))[..24])); let kind = |t: String, b: Vec<u8>| Reply { status: 200, headers: vec![("Content-Type".into(), t), ("Content-Length".into(), b.len().to_string())], body: Body::Bytes(b) };
        if let Some(r) = self.online() { match self.proxy(&r, method, full, h, &[]) { Ok(mut a) => { if thumb && a.status == 200 && let Body::Stream(s) = &mut a.body { let mut b = vec![]; if s.read_to_end(&mut b).is_ok() { let _ = fs::write(&saved, &b); let _ = fs::write(saved.with_extension("type"), head(&a.headers, "content-type").unwrap_or("image/jpeg".into())); a.body = Body::Bytes(b); return Some(a) } } else { return Some(a) } } Err(_) => { self.link.ring(); self.set_online(false) } } }
        if thumb { return Some(match fs::read(&saved) { Ok(b) => kind(fs::read_to_string(saved.with_extension("type")).unwrap_or("image/jpeg".into()), b), Err(_) => say(404, json!({"error": "The PC is off."})) }) }
        Some(e().previews.copy(&rel).and_then(|f| file(&f, h, "no-cache").ok()).unwrap_or_else(|| say(503, json!({"error": "The PC is off and there is no preview of this video yet."}))))
    }
}
/// This engine's own answer to a request, past the gateway.
fn local(method: &str, full: &str, body: &[u8]) -> (u16, Value) { let (path, q) = full.split_once('?').unwrap_or((full, "")); api::handle(method, path, api::Ask { query: &query(q), read: &mut |_| Ok(body.to_vec()) }) }
