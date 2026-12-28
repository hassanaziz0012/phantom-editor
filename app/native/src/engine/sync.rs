//! Keeps the small files of the project folders the same on the PC and the laptop.
//!
//! The laptop drives: it compares both file lists with the version both had after the last sync (three-way, by content hash),
//! then pulls or pushes over the PC's /api/peer/ routes. The rules that keep data safe:
//! * Nothing is ever deleted. A file or project deleted on one side stays on the other and is listed.
//! * A file is only replaced if it still holds what the sync saw, and its old content is kept (sync-backups) for 30 days.
//! * Changed on both sides: the newer one wins, the other is kept next to it as a conflict copy.
//! * "Newer" compares each file's age on its own machine, so a wrong clock doesn't matter.
//! * A projects folder that is missing, unmounted or swapped stops the sync (see MARKER).
use super::{peer::{Remote, is_remote}, previews::free, server::{Body, Reply, Rest, head, say}, util::*};
use crate::{json::J, re};
use serde_json::{Map, Value, json};
use sha2::{Digest, Sha256};
use std::{collections::BTreeSet, fs::{self, File}, io::{self, Read, Seek, SeekFrom, Write}, os::unix::fs::{MetadataExt, PermissionsExt}, path::{Path, PathBuf}, sync::Mutex, time::{Duration, SystemTime}};

const MAX_FILE: u64 = 20 << 20;
pub const SETTLE: f64 = 10.; // seconds a file must be unchanged before it is copied
const RAW_SETTLE: f64 = 60.; // and a raw recording before it is sent
const RAW: &str = "raw.mp4";
const RAW_CHUNK: usize = 8 << 20;
/// A random id in the projects folder. If it is gone or different, the folder is not the one that was synced before
/// (unmounted disk, new folder), so nothing is compared with it.
const MARKER: &str = ".phantom-sync";
const SKIPPED: [&str; 3] = ["node_modules", "broll", "__pycache__"];

pub enum Trouble { No(u16, String, Option<u64>), Io(io::Error) }
type Ok2<T> = Result<T, Trouble>;
impl From<io::Error> for Trouble { fn from(x: io::Error) -> Self { Trouble::Io(x) } }
impl std::fmt::Display for Trouble { fn fmt(&self, f: &mut std::fmt::Formatter) -> std::fmt::Result { match self { Trouble::No(_, t, _) => f.write_str(t), Trouble::Io(x) => x.fmt(f) } } }
fn refuse<T>(status: u16, t: &str) -> Ok2<T> { Err(Trouble::No(status, t.into(), None)) }

// ── Paths ─────────────────────────────────────────────────────────────────
/// The parts of a "project/path" the other side named. No hidden names, no "..".
fn safe(rel: &str) -> Ok2<Vec<&str>> { let p: Vec<&str> = rel.split('/').collect(); if p.len() < 2 || p.iter().any(|x| x.is_empty() || x.starts_with('.') || x.contains(['\0', '\\'])) { refuse(400, "That file name is not allowed.") } else { Ok(p) } }
fn is_conflict(n: &str) -> bool { re!(r"\.conflict-[A-Za-z0-9-]+-\d{8}-\d{6}(-\d+)?$").is_match(n) }
fn is_synced(rel: &str) -> bool { let Ok(p) = safe(rel) else { return false }; let n = p[p.len() - 1]; let end = suffix(n); !p[1..p.len() - 1].iter().any(|d| SKIPPED.contains(d)) && !VIDEOS.contains(&end.as_str()) && !SOUNDS.contains(&end.as_str()) && end != ".part" && end != ".tmp" && !is_conflict(n) }
fn there(p: &Path) -> bool { fs::symlink_metadata(p).is_ok() }
/// `root / rel`, refusing any link on the way (nothing outside the project is touched).
pub fn resolve(root: &Path, rel: &str) -> Ok2<PathBuf> { let mut p = root.to_path_buf(); for x in safe(rel)? { p.push(x); if p.is_symlink() { return refuse(400, "That path goes through a link.") } } Ok(p) }
/// A free name next to `path` for the losing version.
fn conflict_path(path: &Path, machine: &str) -> PathBuf {
    let m = re!(r"[^A-Za-z0-9-]").replace_all(machine, "-"); let tail = format!(".conflict-{}-{}", if m.is_empty() { "other" } else { &m }, chrono::Local::now().format("%Y%m%d-%H%M%S")); let mut n = name(path); while n.len() + tail.len() > 250 { n.pop(); }
    let mut p = path.with_file_name(format!("{n}{tail}")); let mut i = 2; while there(&p) { p = path.with_file_name(format!("{n}{tail}-{i}")); i += 1 } p
}

// ── Hashes and the file list ──────────────────────────────────────────────
fn hash(p: &Path) -> io::Result<String> { let mut h = Sha256::new(); io::copy(&mut File::open(p)?, &mut h)?; Ok(hex(&h.finalize())) }
/// sha256 by path, size and time.
pub struct Hashes { file: PathBuf, items: Mutex<(Value, bool)> }
impl Hashes {
    pub fn new(file: PathBuf) -> Self { let items = Mutex::new((read_cache(&file), false)); Hashes { file, items } }
    fn get(&self, p: &Path, m: &fs::Metadata) -> io::Result<String> {
        let k = p.to_string_lossy(); if let Some(h) = lock(&self.items).0.get(&*k) && h[0] == m.len() && h[1] == stamp(m) && h[2] == m.ino() && let Some(d) = h[3].as_str() { return Ok(d.into()) } let d = hash(p)?;
        if unix() - mtime(m) > 2. { let mut i = lock(&self.items); i.0[&*k] = json!([m.len(), stamp(m), m.ino(), d]); i.1 = true } Ok(d) // one changed within the last 2 s can change again without a new time: don't keep it
    }
    fn save(&self) { let mut i = lock(&self.items); if i.1 { if let Some(o) = i.0.as_object_mut() { o.retain(|k, _| Path::new(k).exists()) } i.1 = false; let _ = write_json(&self.file, &i.0, 0); } }
}
/// The folder's MARKER id. It is only written into a folder that already has something in it.
fn root_id(root: &Path) -> io::Result<Option<String>> {
    let f = root.join(MARKER); let read = || fs::read_to_string(&f).map(|t| Some(t.trim().to_string()).filter(|t| !t.is_empty())); match read() { Err(x) if x.kind() == io::ErrorKind::NotFound => {} r => return r } if !listed(root).iter().any(|d| d.is_dir()) { return Ok(None) }
    let new = random(12); match File::create_new(&f) { Ok(mut w) => { w.write_all(new.as_bytes())?; Ok(Some(new)) } Err(x) if x.kind() == io::ErrorKind::AlreadyExists => read(), Err(x) => Err(x) }
}
/// Every synced file of every project: {"ready", "id", "projects": {name: {files, raw}}, "conflicts"}.
fn manifest(root: &Path, hashes: &Hashes) -> Value {
    let mut out = json!({"ready": false, "id": null, "projects": {}, "conflicts": []}); if !root.is_dir() { return out } let (Ok(id), Ok(all)) = (root_id(root), fs::read_dir(root)) else { return out }; out["id"] = json!(id); let at = unix(); let mut conflicts = vec![];
    let mut names: Vec<String> = all.flatten().filter(|d| d.file_type().is_ok_and(|t| t.is_dir())).filter_map(|d| d.file_name().into_string().ok()).filter(|n| !n.starts_with('.')).collect(); names.sort();
    for p in names {
        let (mut files, mut raw) = (Map::new(), false); let mut dirs = vec![p.clone()];
        while let Some(d) = dirs.pop() { for x in fs::read_dir(root.join(&d)).into_iter().flatten().flatten() {
            let Ok(n) = x.file_name().into_string() else { continue }; let Ok(t) = x.file_type() else { continue }; let rel = format!("{d}/{n}"); if t.is_dir() { if !n.starts_with('.') && !SKIPPED.contains(&n.as_str()) { dirs.push(rel) } continue } if x.path().is_dir() { continue }
            if d == p && n == RAW { raw = true } if is_conflict(&n) { conflicts.push(rel.clone()) } if !is_synced(&rel) { continue } let Ok(m) = fs::symlink_metadata(x.path()) else { continue }; if !m.is_file() || m.len() > MAX_FILE { continue }
            if let Ok(h) = hashes.get(&x.path(), &m) { files.insert(rel, json!({"hash": h, "size": m.len(), "age": at - mtime(&m)})); } // gone or unreadable right now: the next round sees it
        } }
        out["projects"][p] = json!({"files": files, "raw": raw});
    }
    out["ready"] = true.into(); out["conflicts"] = json!(conflicts); hashes.save(); out
}

// ── Writing ───────────────────────────────────────────────────────────────
static WRITE: Mutex<()> = Mutex::new(()); static RAWS: Mutex<()> = Mutex::new(());
fn ensure(root: &Path, parts: &[&str], new_project: bool) -> Ok2<PathBuf> {
    if !root.is_dir() { return refuse(409, "The projects folder is not there.") } let mut p = root.to_path_buf();
    for (i, x) in parts.iter().enumerate() { p.push(x); if p.is_symlink() { return refuse(400, "That path goes through a link.") } if !p.is_dir() { if i == 0 && !new_project { return refuse(409, "That project was removed.") } match fs::create_dir(&p) { Err(_) if p.is_dir() => {} Err(x) if matches!(x.kind(), io::ErrorKind::AlreadyExists | io::ErrorKind::NotADirectory) => return refuse(409, "A file is in the way."), r => r? } } } Ok(p)
}
fn current(p: &Path) -> Ok2<Option<String>> { match fs::symlink_metadata(p) { Err(x) if x.kind() == io::ErrorKind::NotFound => Ok(None), Err(x) => Err(x.into()), Ok(m) if !m.is_file() => refuse(409, "Something else is in the way."), Ok(_) => Ok(Some(hash(p)?)) } }
/// A copy with the same rights and times.
fn keep_copy(from: &Path, to: &Path) -> io::Result<()> { fs::copy(from, to)?; let m = fs::metadata(from)?; File::options().write(true).open(to).and_then(|f| f.set_times(fs::FileTimes::new().set_modified(m.modified()?).set_accessed(m.accessed()?))) }
struct Gone(PathBuf); impl Drop for Gone { fn drop(&mut self) { let _ = fs::remove_file(&self.0); } }
pub struct Put<'a> { pub digest: &'a str, /** The hash the file must still have ("" = must not exist). */ pub expected: &'a str, pub age: f64, /** Names a machine: the old version is kept next to it as a conflict copy. */ pub conflict: &'a str, pub new_project: bool }
/// Put `length` bytes of `from` at `rel`. Gives whether it was written, and the name of the conflict copy if one was made.
fn write_file(root: &Path, rel: &str, from: &mut dyn Read, length: u64, w: &Put, backups: &Path) -> Ok2<(bool, Option<String>)> {
    if !is_synced(rel) { return refuse(400, "That file is not synced.") } if length > MAX_FILE { return refuse(413, "That file is too big to sync.") } let dest = resolve(root, rel)?; let parts = safe(rel)?; let dir = ensure(root, &parts[..parts.len() - 1], w.new_project)?;
    let tmp = Gone(dir.join(format!(".sync-{}.part", random(6)))); let mut f = File::create_new(&tmp.0)?; let mut h = Sha256::new(); let mut left = length; let mut buf = vec![0u8; 64 << 10];
    while left > 0 { let n = from.read(&mut buf[..(left.min(64 << 10)) as usize])?; if n == 0 { break } f.write_all(&buf[..n])?; h.update(&buf[..n]); left -= n as u64 } if left > 0 || hex(&h.finalize()) != w.digest { return refuse(400, "The file arrived damaged.") }
    let t = SystemTime::now() - Duration::from_secs_f64(w.age.clamp(0., 4e9)); f.set_times(fs::FileTimes::new().set_modified(t).set_accessed(t))?; f.sync_all()?; drop(f);
    let _one = lock(&WRITE); let now = current(&dest)?; if now.as_deref() == Some(w.digest) { return Ok((false, None)) } let changed = || refuse(409, "The file changed in the meantime."); if now.as_deref().unwrap_or("") != w.expected { return changed() }
    if now.is_none() { fs::set_permissions(&tmp.0, fs::Permissions::from_mode(0o644))?; return match fs::hard_link(&tmp.0, &dest) { Err(x) if x.kind() == io::ErrorKind::AlreadyExists => changed(), r => { r?; Ok((true, None)) } } } // a link never replaces a file that appeared just now
    fs::set_permissions(&tmp.0, fs::Permissions::from_mode(fs::metadata(&dest)?.permissions().mode() & 0o7777))?; let c = chrono::Local::now(); let backup = backups.join(c.format("%Y-%m-%d").to_string()).join(format!("{}-{}", c.format("%H%M%S"), random(4))).join(rel); fs::create_dir_all(backup.parent().unwrap())?; keep_copy(&dest, &backup)?; if hash(&backup)? != w.expected { return changed() }
    let mut kept = None; if !w.conflict.is_empty() { let c = conflict_path(&dest, w.conflict); keep_copy(&backup, &c)?; kept = c.strip_prefix(root).ok().map(|p| p.to_string_lossy().into_owned()) } fs::rename(&tmp.0, &dest)?; Ok((true, kept))
}

// ── Raw recordings (they can go on where they stopped) ─────────────────────
fn raw_paths(root: &Path, rel: &str, digest: &str) -> Ok2<(PathBuf, PathBuf)> { let p = safe(rel)?; if p.len() != 2 || p[1] != RAW || digest.len() != 64 || !digest.bytes().all(|b| matches!(b, b'0'..=b'9' | b'a'..=b'f')) { return refuse(400, "Only raw.mp4 can be sent this way.") } let d = resolve(root, rel)?; let part = d.with_file_name(format!(".raw-{}.part", &digest[..16])); Ok((d, part)) }
fn raw_status(root: &Path, rel: &str, digest: &str, hashes: &Hashes) -> Ok2<Value> { let (d, part) = raw_paths(root, rel, digest)?; if d.is_file() { let same = hashes.get(&d, &fs::metadata(&d)?)? == digest; return Ok(json!({"offset": 0, "done": same, "conflict": !same})) } Ok(json!({"offset": if part.is_file() && !part.is_symlink() { fs::metadata(&part)?.len() } else { 0 }, "done": false, "conflict": false})) }
/// Append one piece. The finished file is checked before it gets its name.
fn raw_append(root: &Path, rel: &str, from: &mut dyn Read, length: u64, digest: &str, size: u64, offset: u64, new_project: bool) -> Ok2<(u64, bool)> {
    let (dest, part) = raw_paths(root, rel, digest)?; let _one = lock(&RAWS); ensure(root, &safe(rel)?[..1], new_project)?; if there(&dest) { return refuse(409, "There is already a raw.mp4.") } if part.is_symlink() { return refuse(400, "That path goes through a link.") } let have = fs::metadata(&part).map_or(0, |m| m.len());
    if offset != have || offset + length > size { return Err(Trouble::No(409, "Wrong offset.".into(), Some(have))) } if free(part.parent().unwrap()) < size - have + (1 << 30) { return refuse(507, "Not enough disk space on the PC.") }
    let mut f = File::options().create(true).append(true).open(&part)?; io::copy(&mut from.take(length), &mut f)?; f.sync_all()?; let have = f.metadata()?.len(); drop(f); if have < size { return Ok((have, false)) }
    if hash(&part)? != digest { fs::remove_file(&part)?; return Err(Trouble::No(409, "The recording arrived damaged, sending it again.".into(), Some(0))) }
    match fs::hard_link(&part, &dest) { Err(x) if x.kind() == io::ErrorKind::AlreadyExists => return refuse(409, "There is already a raw.mp4."), Err(_) => { if there(&dest) { return refuse(409, "There is already a raw.mp4.") } fs::rename(&part, &dest)? } Ok(()) => fs::remove_file(&part)? } Ok((size, true)) // a filesystem without hard links renames
}
fn prune(backups: &Path) { let cut = (chrono::Local::now() - chrono::TimeDelta::days(30)).format("%Y-%m-%d").to_string(); for d in listed(backups) { let n = name(&d); if re!(r"^\d{4}-\d\d-\d\d$").is_match(&n) && n < cut { let _ = fs::remove_dir_all(d); } } }

// ── The PC's routes: /api/peer/manifest, file and mkdir ───────────────────
pub fn serve(method: &str, full: &str, h: &[(String, String)], body: &mut Rest, root: &Path, hashes: &Hashes, backups: &Path, changed: &dyn Fn(&str)) -> Reply {
    let (path, q) = full.split_once('?').unwrap_or((full, "")); let q = query(q); let g = |k: &str| get(&q, k).unwrap_or("");
    let r = (|| -> Ok2<Reply> {
        if path == "/api/peer/manifest" && method == "GET" { return Ok(say(200, manifest(root, hashes))) }
        if path == "/api/peer/mkdir" && method == "PUT" { let n = g("name"); if n.contains('/') { return refuse(400, "That file name is not allowed.") } resolve(root, &format!("{n}/x"))?; ensure(root, &[n], true)?; changed(n); return Ok(say(200, json!({"ok": true}))) }
        if path != "/api/peer/file" { return refuse(404, "Not found.") } let rel = g("path"); let project = rel.split('/').next().unwrap_or(""); let length = head(h, "content-length").and_then(|n| n.parse().ok()).unwrap_or(0u64); let new_project = g("new_project") == "1"; let n = |k: &str| g(k).parse::<u64>().or_else(|_| refuse(400, "Bad request."));
        if g("raw") == "1" { if method == "GET" { return Ok(say(200, raw_status(root, rel, g("hash"), hashes)?)) } let (at, done) = raw_append(root, rel, body, length, g("hash"), n("size")?, n("offset")?, new_project)?; if done { changed(project) } return Ok(say(200, json!({"offset": at, "done": done}))) }
        match method {
            "GET" => { if !is_synced(rel) { return refuse(400, "That file is not synced.") } let p = resolve(root, rel)?; if !p.is_file() { return refuse(404, "No such file.") } let f = File::open(p)?; let size = f.metadata()?.len(); if size > MAX_FILE { return refuse(413, "That file is too big to sync.") } Ok(Reply { status: 200, headers: vec![("Content-Type".into(), "application/octet-stream".into()), ("Content-Length".into(), size.to_string())], body: Body::File(f, 0, size) }) }
            "PUT" => { let age = if g("age").is_empty() { 0. } else { g("age").parse().or_else(|_| refuse(400, "Bad request."))? }; let (written, kept) = write_file(root, rel, body, length, &Put { digest: g("hash"), expected: g("expected"), age, conflict: g("conflict"), new_project }, backups)?; if written { changed(project) } Ok(say(200, if written { json!({"written": true, "conflict": kept}) } else { json!({"written": false}) })) }
            _ => refuse(405, "Not allowed."),
        }
    })();
    r.unwrap_or_else(|x| match x { Trouble::No(s, t, at) => { let mut v = json!({"error": t}); if let Some(a) = at { v["offset"] = a.into() } say(s, v) } Trouble::Io(x) => say(500, json!({"error": format!("Could not use the file: {x}")})) })
}

// ── The laptop's side ─────────────────────────────────────────────────────
/// One round of sync at a time, run by the laptop.
pub struct Syncer { root: PathBuf, file: PathBuf, backups: PathBuf, hashes: Hashes, pub state: Value, me: String, pub pc: String, pub problem: Option<String>, /** Something was left for the next round because it was just written. */ pub busy: bool }
impl Syncer {
    pub fn new(root: &Path, data: &Path, cache: &Path, me: &str, pc: &str) -> Self {
        let file = data.join("sync-state.json"); let mut state = match read_json(&file) { Ok(Some(v)) if v.is_object() => v, Ok(None) => json!({}), _ => { println!("the sync state is damaged, starting over"); let _ = fs::rename(&file, file.with_extension("damaged")); json!({}) } }; // without a base, differing files become conflict copies: nothing gets overwritten blindly
        for (k, v) in [("ids", json!({})), ("files", json!({})), ("projects", json!({})), ("sent_raw", json!({})), ("conflicts", json!([])), ("deleted", json!([])), ("problems", json!([])), ("last_sync", Value::Null)] { if state.get(k).is_none() { state[k] = v } }
        Syncer { root: root.into(), file, backups: data.join("sync-backups"), hashes: Hashes::new(cache.join("sync-hashes.json")), state, me: me.into(), pc: pc.into(), problem: None, busy: false }
    }
    fn save(&self) -> io::Result<()> { write_json(&self.file, &self.state, 0) }
    fn ask(r: &Remote, method: &str, path: &str, body: Option<&[u8]>, secs: u64) -> Ok2<Value> { let mut a = r.call(method, path, body, &[], secs)?; let v: Value = serde_json::from_slice(&a.whole()?).unwrap_or_default(); if a.status == 200 { Ok(v) } else { Err(Trouble::No(a.status, crate::json::or(v.s("error"), &format!("HTTP {}", a.status)).into(), v["offset"].as_u64())) } }
    fn check(&self, local: &Value, remote: &Value) -> Option<String> { for (side, l, at) in [("local", local, "this laptop"), ("remote", remote, "the PC")] { if !l.b("ready") { return Some(format!("The projects folder is missing on {at}.")) } let known = self.state["ids"].s(side); if !known.is_empty() && l.s("id") != known { return Some(format!("The projects folder on {at} is not the one synced before. Is the disk mounted?")) } } None }
    /// One round. True if it ran to the end. Trouble reaching the PC is an error.
    pub fn sync(&mut self, r: &Remote, changed: &dyn Fn(&str)) -> Ok2<bool> {
        prune(&self.backups); if !self.root.exists() && self.state["ids"].s("local").is_empty() { fs::create_dir_all(&self.root)? } let local = manifest(&self.root, &self.hashes); let remote = Self::ask(r, "GET", "/api/peer/manifest", None, 300)?; self.problem = self.check(&local, &remote); if self.problem.is_some() { return Ok(false) }
        self.busy = false; let out = self.round(r, &local, &remote, changed); self.save()?; self.hashes.save(); out.map(|_| true)
    }
    fn round(&mut self, r: &Remote, local: &Value, remote: &Value, changed: &dyn Fn(&str)) -> Ok2<()> {
        let root = self.root.clone(); if let Some(c) = self.state["conflicts"].as_array_mut() { c.retain(|c| if c["side"] == "pc" { remote.a("conflicts").contains(&c["path"]) } else { root.join(c.s("path")).exists() }) } // before new ones are added: the PC's list is from before this round
        let (mut deleted, mut problems) = (vec![], vec![]); let names = |v: &Value| v["projects"].as_object().map_or(vec![], |o| o.keys().cloned().collect::<Vec<_>>()); let all: BTreeSet<String> = [names(local), names(remote), names(&self.state)].concat().into_iter().collect();
        for n in &all { self.project(r, n, local["projects"].get(n), remote["projects"].get(n), &mut deleted, &mut problems, changed)? }
        let mut mine = names(local); mine.sort(); for n in mine { let theirs = remote["projects"].get(&n); if theirs.is_some() || !self.state["projects"][&n].b("gone") { self.raw(r, &n, &local["projects"][&n], theirs, &mut problems)? } }
        self.state["ids"]["local"] = if local["id"].is_null() { json!(root_id(&self.root)?) } else { local["id"].clone() }; self.state["ids"]["remote"] = if remote["id"].is_null() { Self::ask(r, "GET", "/api/peer/manifest", None, 120)?["id"].clone() } else { remote["id"].clone() };
        self.state["deleted"] = json!(deleted); self.state["problems"] = json!(problems); self.state["last_sync"] = chrono::Local::now().format("%Y-%m-%dT%H:%M:%S%z").to_string().into(); Ok(())
    }
    #[allow(clippy::too_many_arguments)]
    fn project(&mut self, r: &Remote, n: &str, local: Option<&Value>, remote: Option<&Value>, deleted: &mut Vec<Value>, problems: &mut Vec<String>, changed: &dyn Fn(&str)) -> Ok2<()> {
        let known = self.state["projects"].get(n).cloned();
        if let Some(k) = &known && k.b("both") && (local.is_none() || remote.is_none()) { // removed (cleanup or by hand): never bring it back, never remove it on the other side
            if local.is_none() && remote.is_none() { self.drop_project(n); for key in ["files", "sent_raw"] { if let Some(o) = self.state[key].as_object_mut() { o.retain(|r, _| r.split('/').next() != Some(n)) } } return Ok(()) }
            let on = if local.is_none() { "laptop" } else { "pc" }; self.state["projects"][n]["gone"] = on.into(); deleted.push(json!({"path": n, "on": on, "project": true})); return Ok(()) }
        if local.is_none() && remote.is_none() { self.drop_project(n); return Ok(()) } if known.is_none() { self.state["projects"][n] = json!({}) }
        if local.is_none() { match resolve(&self.root, &format!("{n}/x")).and_then(|_| ensure(&self.root, &[n], true)) { Ok(_) => { self.state["projects"][n]["both"] = true.into(); changed(n) } Err(x) => { problems.push(format!("{n}: {x}")); return Ok(()) } } } else if remote.is_some() { self.state["projects"][n]["both"] = true.into() }
        let k = self.state["projects"][n].as_object_mut().unwrap(); if k.shift_remove("gone").is_some_and(|g| full(&g)) { k.insert("untrusted".into(), true.into()); } // it came back, maybe as a new project with an old name: trust no earlier version
        let untrusted = k.get("untrusted").is_some_and(full); let mut failed = false; let none = json!({}); let (mine, theirs) = (local.map_or(&none, |l| &l["files"]), remote.map_or(&none, |l| &l["files"])); let keys = |v: &Value| v.as_object().map_or(vec![], |o| o.keys().cloned().collect::<Vec<_>>());
        let rels: BTreeSet<String> = keys(mine).into_iter().chain(keys(theirs)).chain(keys(&self.state["files"]).into_iter().filter(|r| r.split('/').next() == Some(n))).collect();
        for rel in &rels {
            let (here, over, was) = (mine.get(rel), theirs.get(rel), self.state["files"].get(rel).cloned()); let young = |f: &Value| f.f("age").unwrap_or(0.) < SETTLE;
            let done = match (here, over) {
                (Some(h), Some(t)) => if h["hash"] == t["hash"] { self.state["files"][rel] = h["hash"].clone(); Ok(()) } else if young(h) || young(t) { failed = true; self.busy = true; Ok(()) }
                    else if was.as_ref() == Some(&h["hash"]) && !untrusted { self.pull(r, rel, t, h.s("hash"), false, changed) } else if was.as_ref() == Some(&t["hash"]) && !untrusted { self.push(r, rel, h, t.s("hash"), remote.is_none(), false) } else if h.f("age") < t.f("age") { self.push(r, rel, h, t.s("hash"), false, true) } else { self.pull(r, rel, t, h.s("hash"), true, changed) },
                (None, None) => { if let Some(o) = self.state["files"].as_object_mut() { o.shift_remove(rel); } Ok(()) }
                (h, t) => { let one = h.or(t).unwrap(); if was.is_some() { deleted.push(json!({"path": rel, "on": if h.is_some() { "pc" } else { "laptop" }, "project": false})); Ok(()) } else if young(one) { failed = true; self.busy = true; Ok(()) } else if h.is_some() { self.push(r, rel, one, "", remote.is_none(), false) } else { self.pull(r, rel, one, "", false, changed) } }
            };
            if let Err(x) = done { if let Trouble::Io(i) = &x && is_remote(i) { return Err(x) } failed = true; problems.push(format!("{rel}: {x}")) }
        }
        if untrusted && !failed && let Some(o) = self.state["projects"][n].as_object_mut() { o.shift_remove("untrusted"); }
        if remote.is_none() && local.is_some_and(|l| !full(&l["files"]) && !l.b("raw")) { match Self::ask(r, "PUT", &format!("/api/peer/mkdir?name={}", quote(n, "")), Some(b""), 120) { Ok(_) => self.state["projects"][n]["both"] = true.into(), Err(Trouble::Io(x)) => return Err(x.into()), Err(x) => problems.push(format!("{n}: {x}")) } } // an empty new project on the laptop still has to appear on the PC
        Ok(())
    }
    fn drop_project(&mut self, n: &str) { if let Some(o) = self.state["projects"].as_object_mut() { o.shift_remove(n); } }
    fn conflict(&mut self, side: &str, path: Option<&str>) { if let Some(p) = path && let Some(c) = self.state["conflicts"].as_array_mut() { c.push(json!({"side": side, "path": p})) } }
    fn pull(&mut self, r: &Remote, rel: &str, over: &Value, expected: &str, conflict: bool, changed: &dyn Fn(&str)) -> Ok2<()> {
        let mut a = r.call("GET", &format!("/api/peer/file?path={}", quote(rel, "/")), None, &[], 120)?; if a.status != 200 { return refuse(a.status, "Could not get the file from the PC.") } let Some(n) = a.length() else { return refuse(400, "Could not get the file from the PC.") }; let me = self.me.clone();
        let (_, kept) = write_file(&self.root, rel, &mut a, n, &Put { digest: over.s("hash"), expected, age: over.f("age").unwrap_or(0.), conflict: if conflict { &me } else { "" }, new_project: true }, &self.backups)?; self.conflict("laptop", kept.as_deref()); self.state["files"][rel] = over["hash"].clone(); self.save()?; changed(rel.split('/').next().unwrap_or("")); Ok(())
    }
    fn push(&mut self, r: &Remote, rel: &str, here: &Value, expected: &str, new_project: bool, conflict: bool) -> Ok2<()> {
        let data = fs::read(resolve(&self.root, rel)?)?; if hex(&Sha256::digest(&data)) != here.s("hash") { return refuse(409, "The file is being changed.") } let mut q = format!("path={}&hash={}&expected={expected}&age={:.0}", quote(rel, "/"), here.s("hash"), here.f("age").unwrap_or(0.)); if conflict { q += &format!("&conflict={}", quote(&self.pc, "/")) } if new_project { q += "&new_project=1" }
        let v = Self::ask(r, "PUT", &format!("/api/peer/file?{q}"), Some(&data), 120)?; self.conflict("pc", v["conflict"].as_str()); self.state["files"][rel] = here["hash"].clone(); self.on_pc(rel); Ok(self.save()?)
    }
    fn on_pc(&mut self, rel: &str) { let n = rel.split('/').next().unwrap_or(""); if !self.state["projects"][n].is_object() { self.state["projects"][n] = json!({}) } self.state["projects"][n]["both"] = true.into() }
    /// Send a raw recording that only the laptop has, once it has stopped changing.
    fn raw(&mut self, r: &Remote, n: &str, local: &Value, remote: Option<&Value>, problems: &mut Vec<String>) -> Ok2<()> {
        if !local.b("raw") || remote.is_some_and(|r| r.b("raw")) { return Ok(()) } for f in ["mistakes.txt", "cuts.txt"] { let f = format!("{n}/{f}"); if let Some(x) = local["files"].get(&f) && self.state["files"].get(&f) != Some(&x["hash"]) { return Ok(()) } } // the PC would edit the recording without them
        let rel = format!("{n}/{RAW}"); match self.send_raw(r, &rel, remote.is_none()) { Ok(None) => Ok(()), Ok(Some(p)) => { problems.push(format!("{rel}: {p}")); Ok(()) } Err(x) => { if let Trouble::Io(i) = &x && is_remote(i) { return Err(x) } problems.push(format!("{rel}: {x}")); Ok(()) } }
    }
    fn send_raw(&mut self, r: &Remote, rel: &str, new_project: bool) -> Ok2<Option<String>> {
        let p = resolve(&self.root, rel)?; let m = fs::metadata(&p)?; let look = json!([m.len(), stamp(&m)]); if !m.is_file() || m.len() == 0 || unix() - mtime(&m) < RAW_SETTLE || self.state["sent_raw"].get(rel) == Some(&look) { return Ok(None) } // sent before and since removed on the PC: don't bring it back
        let digest = self.hashes.get(&p, &m)?; let mut q = format!("path={}&raw=1&hash={digest}", quote(rel, "/")); let v = Self::ask(r, "GET", &format!("/api/peer/file?{q}"), None, 600)?; if v.b("conflict") { return Ok(Some("the PC has a different raw.mp4, so this one was not sent.".into())) }
        let (mut at, mut done) = (v["offset"].as_u64().unwrap_or(0), v.b("done")); q += &format!("&size={}", m.len()); if new_project { q += "&new_project=1" } let mut f = File::open(&p)?; let mut buf = vec![0u8; if done { 0 } else { RAW_CHUNK }];
        while !done { let m = f.metadata()?; if json!([m.len(), stamp(&m)]) != look { return Ok(None) } f.seek(SeekFrom::Start(at))?; let mut n = 0; while n < buf.len() { let k = f.read(&mut buf[n..])?; if k == 0 { break } n += k } let v = Self::ask(r, "PUT", &format!("/api/peer/file?{q}&offset={at}"), Some(&buf[..n]), 600)?; at = v["offset"].as_u64().unwrap_or(0); done = v.b("done"); self.on_pc(rel) }
        self.state["sent_raw"][rel] = look; self.save()?; Ok(None)
    }
}
