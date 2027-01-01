//! Smaller copies of videos.
//! - Previews of finished videos and Shorts, so the laptop can play them while the PC is off. The PC makes them in its cache
//!   folder, one at a time at idle priority, not while a heavy job runs, and only while a laptop has asked for anything in
//!   the last few days. The laptop downloads them into its own cache, and a paired phone plays them when it's on mobile data.
//! - Picks: each clip he can still pick as a Short, cut out of the long video. Played from the long video itself, a clip stops
//!   for a moment where it jumps from one part to the next, and it's far more to read and decode. Made as soon as a clip is
//!   there, kept for a day after he decided. The laptop downloads these too.
//! - Light copies of files that are too heavy to play here (4K, or many reference pictures), made when he opens one.
use super::{attention, e, library, peer::Remote, server::{self, Reply, say}, sheets, util::*};
use crate::json::J;
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use std::{collections::HashMap, fs, io, os::unix::fs::MetadataExt, path::{Path, PathBuf}, process::{Child, Command, Stdio}, sync::{Mutex, OnceLock, atomic::{AtomicBool, Ordering::Relaxed}}, time::Duration};

pub fn key(rel: &str) -> String { hex(&Sha256::digest(rel))[..24].into() }
pub fn free(dir: &Path) -> u64 { let Ok(c) = std::ffi::CString::new(dir.as_os_str().as_encoded_bytes()) else { return 0 }; unsafe { let mut s: libc::statvfs = std::mem::zeroed(); if libc::statvfs(c.as_ptr(), &mut s) == 0 { s.f_bavail as u64 * s.f_frsize as u64 } else { 0 } } }
/// The Intel graphics chip that can encode, if there is one: twice as fast, and the processor stays free.
fn chip() -> Option<&'static str> {
    static C: OnceLock<Option<String>> = OnceLock::new(); C.get_or_init(|| {
        if std::env::var("PHANTOM_X264").is_ok_and(|v| v == "1") { return None } let node = std::env::var("PHANTOM_VAAPI_DEVICE").ok().filter(|v| !v.is_empty()).or_else(|| listed(Path::new("/sys/class/drm")).into_iter().filter(|d| name(d).starts_with("renderD")).find(|d| read_text(&d.join("device/vendor")).trim() == "0x8086").map(|d| format!("/dev/dri/{}", name(&d))))?; if !Path::new(&node).exists() { return None }
        super::jobs::output(Command::new("ffmpeg").args(["-v", "error", "-vaapi_device", &node, "-f", "lavfi", "-i", "testsrc=size=320x240:rate=30", "-frames:v", "5", "-vf", "format=nv12,hwupload", "-c:v", "h264_vaapi", "-f", "null", "-"]), 30).map(|_| node)
    }).as_deref()
}
/// `size` is the short side of the copy, `q` how much is left out. Few threads and no looking ahead: with ffmpeg's usual
/// settings a 4K file takes over 500 MB while this runs, this way about 250. `parts`: only these seconds, one after the other.
fn encode(from: &Path, to: &Path, parts: &[(f64, f64)], size: u32, q: &str, chip: Option<&str>) -> io::Result<Child> {
    let mut a: Vec<String> = vec![]; for (p, w) in [("setpriv", vec!["--pdeathsig", "TERM"]), ("nice", vec!["-n", "19"]), ("ionice", vec!["-c", "3"])] { if std::env::var("PATH").unwrap_or_default().split(':').any(|d| Path::new(d).join(p).is_file()) { a.push(p.into()); a.extend(w.into_iter().map(Into::into)) } }
    let scale = format!("scale=w='if(gt(iw,ih),-2,min({size},iw))':h='if(gt(iw,ih),min({size},ih),-2)'"); let mut add = |w: &[&str]| a.extend(w.iter().map(|x| x.to_string())); add(&["ffmpeg", "-v", "error", "-nostdin", "-y"]); if let Some(c) = chip { add(&["-vaapi_device", c]) }
    let from = from.to_string_lossy(); let last = if chip.is_some() { ",format=nv12,hwupload" } else { "" }; add(&["-filter_threads", "1"]);
    if parts.is_empty() { add(&["-threads", "2", "-i", &from, "-map", "0:v:0", "-map", "0:a:0?", "-vf", &format!("{scale}{last}")]) } else {
        for (start, end) in parts { add(&["-threads", "2", "-ss", &format!("{start:.3}"), "-t", &format!("{:.3}", end - start), "-i", &from]) } let n = parts.len(); let all = |f: &dyn Fn(usize) -> String| (0..n).map(f).collect::<String>();
        add(&["-filter_complex", &format!("{}{}concat=n={n}:v=1:a=1[j][a];[j]null{last}[v]", all(&|i| format!("[{i}:v:0]{scale},setsar=1[v{i}];")), all(&|i| format!("[v{i}][{i}:a:0]"))), "-map", "[v]", "-map", "[a]"])
    }
    if chip.is_some() { add(&["-c:v", "h264_vaapi", "-qp", q, "-g", "60", "-keyint_min", "60", "-bf", "0", "-color_range", "tv", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709"]) } else { add(&["-c:v", "libx264", "-preset", "veryfast", "-crf", q, "-g", "60", "-refs", "1", "-pix_fmt", "yuv420p", "-threads", "4", "-x264-params", "rc-lookahead=0:sync-lookahead=0:bframes=0:sliced-threads=1"]) }
    add(&["-c:a", "aac", "-aac_tns", "0", "-b:a", "128k", "-movflags", "+faststart", "-f", "mp4", &to.to_string_lossy()]); Command::new(&a[0]).args(&a[1..]).stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null()).spawn()
}

const MOST_PICKS: usize = 40; // some 10 MB each
pub struct Previews { dir: PathBuf, light: PathBuf, picks: PathBuf, data: PathBuf, stopping: AtomicBool, making: Mutex<Option<String>>, cut: Mutex<HashMap<String, Value>> } // cut: what each pick in the folder was made from
fn local(dir: &Path, rel: &str) -> Option<PathBuf> { let p = dir.join(format!("{}.mp4", key(rel))); if p.is_file() { Some(p) } else { None } }
fn note(dir: &Path, rel: &str) -> Value { read_cache(&dir.join(format!("{}.json", key(rel)))) }
fn source(m: &fs::Metadata, parts: &[(f64, f64)]) -> Value { if parts.is_empty() { json!([m.len(), stamp(m)]) } else { json!([m.len(), stamp(m), parts.iter().map(|p| format!("{:.3}-{:.3}", p.0, p.1)).collect::<Vec<_>>()]) } }
fn pick_name(project: &str, id: &str) -> String { format!("pick/{project}/{id}") }
impl Previews {
    pub fn new(cache: &Path, data: &Path) -> Self { let mut p = Previews { dir: cache.join("previews"), light: cache.join("light"), picks: cache.join("picks"), data: data.into(), stopping: false.into(), making: Default::default(), cut: Default::default() }; for d in [&p.dir, &p.light, &p.picks] { let _ = fs::create_dir_all(d); }
        for f in listed(&p.picks) { if name(&f).ends_with(".part") { let _ = fs::remove_file(f); } else if name(&f).ends_with(".json") { let n = read_cache(&f); if local(&p.picks, n.s("rel")).is_some() { p.cut.get_mut().unwrap().insert(n.s("rel").into(), n["source"].clone()); } } } p }
    pub fn stop(&self) { self.stopping.store(true, Relaxed) }
    pub fn wanted(&self) -> bool { unix() - read_cache(&self.data.join("peer-laptop.json")).f("at").unwrap_or(0.) < 3. * 86400. || e().phones.lately() }
    pub fn copy(&self, rel: &str) -> Option<PathBuf> { local(&self.dir, rel).or_else(|| local(&self.picks, rel)) }
    /// (name, path) of every finished video, newest first.
    fn sources(&self) -> Vec<(String, PathBuf)> {
        let root = &e().projects; let mut v = vec![]; for p in listed(root) { if p.is_symlink() || !p.is_dir() { continue } let mut f = vec![p.join("final.mp4")]; f.extend(listed(&p.join("shorts")).into_iter().map(|d| d.join("short.mp4"))); for f in f { if !f.is_symlink() && let Ok(m) = fs::metadata(&f) && m.is_file() && let Ok(rel) = f.strip_prefix(root) { v.push((mtime(&m), rel.to_string_lossy().into_owned(), f.clone())) } } }
        v.sort_by(|a, b| b.0.total_cmp(&a.0)); v.into_iter().map(|x| (x.1, x.2)).collect()
    }
    fn prune(&self, keep: &[String]) { for f in listed(&self.dir) { if !keep.iter().any(|k| name(&f).split('.').next() == Some(k)) { let _ = fs::remove_file(f); } } }

    // ── On the PC ─────────────────────────────────────────────────────────
    /// Make one missing preview.
    pub fn build_next(&self) {
        if e().jobs.heavy_running() || !e().projects.is_dir() { return } let all = self.sources(); if !all.is_empty() { self.prune(&all.iter().map(|s| key(&s.0)).collect::<Vec<_>>()) } // an empty or unmounted folder is no reason to throw them away
        for (rel, f) in all { let Ok(m) = fs::metadata(&f) else { continue }; let n = note(&self.dir, &rel); if n["source"] == source(&m, &[]) && (n.b("failed") || self.copy(&rel).is_some()) || unix() - mtime(&m) < 60. { continue } self.build(&self.dir, &rel, &f, &[], 540, "28", true); return }
    }
    /// The address of a pick's own file, if it's there and still what the clip is.
    pub fn pick(&self, project: &str, id: &str, from: &Path, parts: &[(f64, f64)]) -> Option<String> { let s = source(&fs::metadata(from).ok()?, parts); if lock(&self.cut).get(&pick_name(project, id)) != Some(&s) { return None } Some(format!("/pick/{}/{}?v={}", quote(project, ""), quote(id, ""), &key(&s.to_string())[..8])) }
    pub fn cut_picks(&'static self) { go("picks", || while !self.stopping.load(Relaxed) { if e().role_laptop() || !self.cut_next() { std::thread::sleep(Duration::from_secs(3)) } }) }
    /// Cut one clip that has no file yet, in the order he sees them. Says whether there may be more.
    fn cut_next(&self) -> bool {
        let clips = e().sheets.clips(); if clips.is_empty() || listed(&e().projects).is_empty() { return false } // an unread sheet or an unmounted folder is no reason to throw them away
        let mut open: Vec<(&Value, PathBuf, Vec<(f64, f64)>)> = clips.iter().filter(|c| attention::pickable(c)).filter_map(|c| Some((c, sheets::pick_from(&e().projects.join(c.s("project")))?, c.a("segments").iter().map(|s| (s.f("start").unwrap_or(0.), s.f("end").unwrap_or(0.))).collect()))).collect();
        let mut best: HashMap<&str, f64> = HashMap::new(); for (c, ..) in &open { let b = best.entry(c.s("project")).or_insert(0.); *b = b.max(c.f("score").unwrap_or(0.)) } open.sort_by(|a, b| best[b.0.s("project")].total_cmp(&best[a.0.s("project")])); // clips() has each video's by rank
        self.drop_picks(&open.iter().map(|o| pick_name(o.0.s("project"), o.0.s("id"))).collect::<Vec<_>>());
        for (c, from, parts) in open.iter().take(MOST_PICKS) {
            let rel = pick_name(c.s("project"), c.s("id")); let Ok(m) = fs::metadata(from) else { continue }; let s = source(&m, parts); if parts.is_empty() || parts.iter().any(|p| p.1 <= p.0) || unix() - mtime(&m) < 60. || lock(&self.cut).get(&rel) == Some(&s) { continue }
            let n = note(&self.picks, &rel); if n.b("failed") && n["source"] == s { continue } if free(&self.picks) < 2 << 30 { return false }
            if self.build(&self.picks, &rel, from, parts, 720, "23", false) { lock(&self.cut).insert(rel, s); e().publish("change", json!({"what": ["shorts"]})) } return true
        } false
    }
    /// Once he decided, a clip's file stays for a day (he may undo it), then it goes. Only files in this folder, which Phantom made.
    fn drop_picks(&self, open: &[String]) {
        for f in listed(&self.picks) {
            if !name(&f).ends_with(".json") { continue } let mut n = read_cache(&f); let rel = n.s("rel").to_string(); let (wanted, since) = (open.contains(&rel), n.f("decided"));
            match (wanted, since) { (true, Some(_)) => { n.as_object_mut().unwrap().shift_remove("decided"); let _ = write_json(&f, &n, 2); } (false, None) => { n["decided"] = unix().into(); let _ = write_json(&f, &n, 2); } (false, Some(t)) if unix() - t > 86400. => { lock(&self.cut).remove(&rel); let _ = fs::remove_file(f.with_extension("mp4")); let _ = fs::remove_file(f); e().publish("change", json!({"what": ["shorts"]})) } _ => {} }
        }
    }
    fn build(&self, dir: &Path, rel: &str, f: &Path, parts: &[(f64, f64)], size: u32, q: &str, idle: bool) -> bool {
        let k = key(rel); let part = dir.join(format!("{k}.part")); let Ok(m) = fs::metadata(f) else { return false }; let mut ok = false;
        for chip in if chip().is_some() { vec![chip(), None] } else { vec![None] } { // what the graphics chip can't do, the processor can
            let Ok(mut p) = encode(f, &part, parts, size, q, chip) else { return false };
            ok = loop { match p.try_wait() { Ok(Some(s)) => break s.success(), Ok(None) => {} Err(_) => break false } std::thread::sleep(Duration::from_millis(500)); if self.stopping.load(Relaxed) || idle && e().jobs.heavy_running() { let _ = p.kill(); let _ = p.wait(); let _ = fs::remove_file(&part); return false } };
            if ok { break }
        }
        let same = fs::metadata(f).is_ok_and(|n| source(&n, parts) == source(&m, parts)); let mut done = false; if same { let mut n = json!({"rel": rel, "source": source(&m, parts)}); if ok && fs::rename(&part, dir.join(format!("{k}.mp4"))).is_ok() { n["size"] = fs::metadata(dir.join(format!("{k}.mp4"))).map_or(0, |m| m.len()).into(); done = true } else { n["failed"] = true.into(); println!("could not make a smaller copy of {rel}") } let _ = write_json(&dir.join(format!("{k}.json")), &n, 2); } let _ = fs::remove_file(part); done
    }
    pub fn serve(&self, path: &str, q: &[(String, String)]) -> Reply {
        if path == "/api/peer/previews" { let rows: Vec<Value> = [listed(&self.dir), listed(&self.picks)].concat().iter().filter(|f| name(f).ends_with(".json")).map(|f| read_cache(f)).filter(|n| !n.b("failed") && self.copy(n.s("rel")).is_some()).map(|n| json!({"path": n["rel"], "size": n["size"], "source": n["source"]})).collect(); return say(200, json!({"previews": rows, "ready": e().projects.is_dir()})) }
        self.copy(get(q, "path").unwrap_or("")).and_then(|p| server::file(&p, &[], "no-store").ok()).unwrap_or_else(|| say(404, json!({"error": "No preview."}))) // by hash of the name, so no path from the other side is opened
    }

    // ── On the laptop ─────────────────────────────────────────────────────
    /// Download the PC's previews that are missing or out of date.
    pub fn fetch(&self, r: &Remote) -> io::Result<()> {
        let mut a = r.call("GET", "/api/peer/previews", None, &[], 60)?; let d: Value = serde_json::from_slice(&a.whole()?).unwrap_or_default(); if a.status != 200 || !d.b("ready") { return Ok(()) } self.prune(&d.a("previews").iter().map(|p| key(p.s("path"))).collect::<Vec<_>>());
        for row in d.a("previews") {
            let rel = row.s("path"); let size = row["size"].as_u64().unwrap_or(0); if self.stopping.load(Relaxed) { break } if self.copy(rel).is_some() && note(&self.dir, rel)["source"] == row["source"] { continue } if free(&self.dir) < size + (2 << 30) { println!("not enough disk space for more previews"); break }
            let mut a = r.call("GET", &format!("/api/peer/preview?path={}", quote(rel, "/")), None, &[], 60)?; if a.status != 200 { continue } let k = key(rel); let part = self.dir.join(format!("{k}.part")); let got = fs::File::create(&part).and_then(|mut f| io::copy(&mut a, &mut f)); if got.as_ref().is_ok_and(|n| *n == size) { let _ = fs::rename(&part, self.dir.join(format!("{k}.mp4"))); let _ = write_json(&self.dir.join(format!("{k}.json")), &json!({"rel": rel, "source": row["source"], "size": size}), 2); } let _ = fs::remove_file(part); got?;
        }
        Ok(())
    }
}

// ── Light copies, for the player ──────────────────────────────────────────
fn light_copy(rel: &str, f: &Path) -> Option<PathBuf> { let d = &e().previews.light; if note(d, rel)["source"] == source(&fs::metadata(f).ok()?, &[]) { local(d, rel) } else { None } }
/// He opened a file that's too heavy: is there a lighter copy, or is one being made now?
pub fn want(url: &str) -> Res<Value> {
    let p: Vec<String> = url.split(['?', '#']).next().unwrap_or("").strip_prefix("/media/").and_then(|p| p.split_once('/')).map_or(vec![], |(a, b)| vec![unquote(a), unquote(b)]); if p.len() < 2 { return Err(Fail::Gone) } let f = library::file(&p[0], &p[1])?; let rel = format!("{}/{}", p[0], p[1]); let v = &e().previews;
    if light_copy(&rel, &f).is_some() { return Ok(json!({"ready": true})) } let m = fs::metadata(&f)?; let n = note(&v.light, &rel); if n.b("failed") && n["source"] == source(&m, &[]) { return clash("A lighter copy of this video couldn't be made.") } if free(&v.light) < m.len() / 2 + (2 << 30) { return clash("There isn't enough disk space for a lighter copy.") }
    let mut now = lock(&v.making); if now.is_none() { *now = Some(rel.clone()); go("light", move || { tidy(&v.light); v.build(&v.light, &rel, &f, &[], 1080, "23", false); *lock(&v.making) = None; e().publish("light", json!({"rel": rel})) }) } Ok(json!({"making": true}))
}
/// Copies not opened for a month, or whose video is gone, make room.
fn tidy(dir: &Path) { for f in listed(dir) { if name(&f).ends_with(".json") { let n = read_cache(&f); let copy = f.with_extension("mp4"); let old = fs::metadata(&copy).is_ok_and(|m| unix() - m.atime().max(m.mtime()) as f64 > 30. * 86400.); if old || !e().projects.join(n.s("rel")).is_file() { let _ = fs::remove_file(copy); let _ = fs::remove_file(f); } } else if name(&f).ends_with(".part") { let _ = fs::remove_file(f); } } }
/// The preview of a finished video or a Short, for a phone on a slow line.
pub fn small(id: &str, rel: &str) -> Res<PathBuf> { let f = library::file(id, rel)?; let (v, rel) = (&e().previews, format!("{id}/{rel}")); if note(&v.dir, &rel)["source"] == source(&fs::metadata(f)?, &[]) { local(&v.dir, &rel) } else { None }.ok_or(Fail::Gone) }
pub fn light(id: &str, rel: &str) -> Res<PathBuf> { let f = library::file(id, rel)?; light_copy(&format!("{id}/{rel}"), &f).ok_or(Fail::Gone) }
/// The file of a pick, by hash of its name, so nothing from the address is opened.
pub fn pick_file(project: &str, id: &str) -> Res<PathBuf> { local(&e().previews.picks, &pick_name(project, id)).ok_or(Fail::Gone) }
