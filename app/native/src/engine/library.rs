//! The video projects: what the window shows for each folder, and the small edits it can make.
//! A folder is only read again when its names, sizes and times have changed.
use super::{e, renders, project::{self, MARKER, Project, THUMBS}, util::*};
use crate::{json::J, re};
use serde_json::{Map, Value, json};
use std::{collections::{BTreeMap, BTreeSet, HashMap}, fs, io::{Read, Seek, SeekFrom}, os::unix::fs::MetadataExt, path::{Path, PathBuf}, sync::Mutex};

/// First line of a cuts.txt he saved but hasn't approved. The pipeline ignores comments; autopilot waits.
const DRAFT: &str = "# draft: saved in the app, not approved yet";
const STEPS: [(&str, &str); 9] = [("new", "Started"), ("script", "Outline"), ("thumbnail", "Thumbnail"), ("record", "Recording"), ("edit", "Edit"), ("broll", "B-roll"), ("ready", "Ready"), ("schedule", "Date"), ("upload", "Uploaded")];
const MAX_TITLE: usize = 100;
const MAX_DESCRIPTION: usize = 5000;

pub fn media_url(id: &str, path: &str) -> String { format!("/media/{}/{}", quote(id, ""), quote(path, "/")) }
pub fn page(id: &str, tab: &str) -> String { format!("/video/{}{}{tab}", quote(id, ""), if tab.is_empty() { "" } else { "/" }) }
pub fn open(label: &str, route: impl Into<String>) -> Value { json!({"label": label, "type": "open", "route": route.into()}) }
pub fn job(label: &str, spec: Value) -> Value { json!({"label": label, "type": "job", "spec": spec}) }
pub fn process_spec(id: &str, raw: &str) -> Value { json!({"type": "command", "argv": ["projects", "process", "--raw", raw, "-y"], "project": id}) }

/// Seconds, from the header of the file, without starting ffprobe. None if there isn't one (yet).
pub fn mp4_seconds(path: &Path) -> Option<f64> {
    let mut f = fs::File::open(path).ok()?; let end = f.metadata().ok()?.len(); let mut at = 0u64; let n = |b: &[u8]| b.iter().fold(0u64, |a, x| a << 8 | *x as u64);
    while at + 8 <= end {
        let mut h = [0u8; 16]; f.seek(SeekFrom::Start(at)).ok()?; let got = f.by_ref().take(16).read(&mut h).ok()?; if got < 8 { return None }
        let (mut size, mut start) = (n(&h[..4]), at + 8); if size == 1 { size = n(&h[8..]); start = at + 16 } else if size == 0 { size = end - at } if size < 8 { return None }
        match &h[4..8] { b"moov" => at = start, b"mvhd" => { let mut b = [0u8; 32]; f.seek(SeekFrom::Start(start)).ok()?; f.read_exact(&mut b).ok()?; let (scale, long) = if b[0] == 1 { (n(&b[20..24]), n(&b[24..32])) } else { (n(&b[12..16]), n(&b[16..20])) }; return if scale > 0 { Some(round(long as f64 / scale as f64, 2)) } else { None } } _ => at = at.checked_add(size)? }
    }
    None
}

/// metadata.json as it is on disk ({} if missing). Fails if it's damaged, so it's never overwritten.
pub fn metadata(folder: &Path) -> Res<Value> {
    let p = folder.join("metadata.json"); if !p.is_file() { return Ok(json!({})) }
    match fs::read(&p).map_err(|e| e.to_string()).and_then(|b| serde_json::from_slice::<Value>(&b).map_err(|e| e.to_string())) { Err(e) => clash(format!("metadata.json can't be read: {e}")), Ok(v) if v.is_object() => Ok(v), Ok(_) => clash("metadata.json isn't in the right format.") }
}
/// Every title the video had stays in `previousTitles`, the latest last. The same as keep_title in metadata/approve_title.py.
fn keep_title(d: &mut Value, new: &str) {
    let old = text(&d["title"]).trim().to_string(); if old.is_empty() || old == new { return }
    let mut all: Vec<Value> = d.a("previousTitles").iter().filter(|t| **t != old && **t != new).cloned().collect(); all.push(old.into()); d["previousTitles"] = all.into()
}
fn mistakes(text: &str) -> Vec<Value> { lines(text).into_iter().filter_map(|l| { let m = re!(r"^\s*(.*?)\s*[:\-]?\s*(\d{1,2}(?::\d{2}){1,2}(?:\.\d+)?)\s*$").captures(l)?; let label = m[1].trim_end_matches([':', '-', ' ']); Some(json!({"label": if label.is_empty() { "Mistake" } else { label }, "time": parse_time(&m[2])?})) }).collect() }
/// The ranges of cuts.txt, sorted and merged. None if a line can't be read.
fn load_cuts(text: &str) -> Option<Vec<(f64, f64)>> {
    let mut cuts = vec![]; for l in lines(text) { let l = l.split('#').next().unwrap_or("").trim(); if l.is_empty() { continue } let m = re!(r"^(\d+(?::\d+){0,2}(?:\.\d+)?)\s*[-–]\s*(\d+(?::\d+){0,2}(?:\.\d+)?)$").captures(l)?; let (a, b) = (parse_time(&m[1])?, parse_time(&m[2])?); if b <= a { return None } cuts.push((a, b)) }
    cuts.sort_by(|a, b| a.partial_cmp(b).unwrap()); let mut out: Vec<(f64, f64)> = vec![]; for (a, b) in cuts { match out.last_mut() { Some(l) if a <= l.1 => l.1 = l.1.max(b), _ => out.push((a, b)) } } Some(out)
}
/// A hand-written file with a bad line shows none, and he can write new ones.
pub fn cuts(folder: &Path) -> Vec<Value> { load_cuts(&read_text(&folder.join("cuts.txt"))).unwrap_or_default().into_iter().map(|(a, b)| json!({"start": a, "end": b})).collect() }
pub fn is_draft(folder: &Path) -> bool { read_text(&folder.join("cuts.txt")).starts_with(DRAFT) }

/// summary.md, as projects/pipeline/summary.py writes it, or null if there is none.
fn summary(text: &str) -> Value {
    if text.trim().is_empty() { return Value::Null }
    let mut parts: HashMap<&str, Vec<&str>> = HashMap::new(); let mut at = ""; for l in lines(text) { if let Some(h) = l.strip_prefix("## ") { at = h.trim(); parts.entry(at).or_default(); } else { parts.entry(at).or_default().push(l.trim()) } }
    let part = |k: &str| parts.get(k).cloned().unwrap_or_default(); let secs = |m: Option<regex_lite::Match>| m.and_then(|m| parse_time(m.as_str()));
    let notes = |k: &str| { let t = part(k).into_iter().filter(|l| !l.is_empty() && *l != "none" && !l.starts_with("- ")).collect::<Vec<_>>().join(" "); t.strip_prefix("Note: ").map_or(t.clone(), Into::into) };
    let review: Vec<Value> = part("Review flags").into_iter().filter_map(|l| { let m = re!(r"^- (Audio|Video): (.+?) @ ([\d:]+(?:\.\d+)?)-([\d:]+(?:\.\d+)?) \((.*)\)(?: \((.*)\))?$").captures(l)?;
        let mut text = format!("{} ({})", &m[2], &m[5]); if let Some(x) = m.get(6).filter(|x| !x.is_empty()) { text += &format!(" ({})", x.as_str()) } Some(json!({"start": secs(m.get(3)), "end": secs(m.get(4)), "kind": m[1].to_lowercase(), "text": text, "original_start": null, "original_end": null})) }).collect();
    let repeats: Vec<Value> = part("Repetition flags").into_iter().filter_map(|l| { let m = re!(r"^- ([\d:]+(?:\.\d+)?)-([\d:]+(?:\.\d+)?)(?: repeats ([\d:]+(?:\.\d+)?)-([\d:]+(?:\.\d+)?))? \[(\w+)\](?:: (.*))?$").captures(l)?;
        Some(json!({"start": secs(m.get(1)), "end": secs(m.get(2)), "kind": &m[5], "text": m.get(6).map_or("", |x| x.as_str()), "original_start": secs(m.get(3)), "original_end": secs(m.get(4))})) }).collect();
    let timing = part("Timing").join("\n");
    json!({"review": review, "repetition": repeats, "review_note": notes("Review flags"), "repetition_note": notes("Repetition flags"), "runtime": re!(r"total ([\dhms.]+)").captures(&timing).map(|m| m[1].to_string()),
        "final_length": re!(r"-> final\.mp4 \(([\d:]+(?:\.\d+)?)\)").captures(text).and_then(|m| parse_time(&m[1]))})
}
fn kind(n: &str) -> &'static str { let s = suffix(n); let s = s.as_str(); if VIDEOS.contains(&s) { "video" } else if project::is_thumb(n) { "thumbnail" } else if [".png", ".jpg", ".jpeg", ".webp", ".svg", ".gif"].contains(&s) { "image" } else if [".wav", ".mp3", ".m4a", ".aac", ".flac"].contains(&s) { "audio" } else if [".md", ".txt", ".json", ".srt", ".vtt"].contains(&s) { "text" } else { "other" } }

// ── Upload rules (youtube_api/upload_video.py) ─────────────────────────────
fn chapters_text(v: &Value) -> String { v.as_array().map_or(vec![], |a| a.iter().filter_map(|i| if i.is_object() { let (t, n) = (first(i, &["timestamp", "time"]), first(i, &["topic", "title"])); if !t.is_empty() && !n.is_empty() { Some(format!("{t} {n}")) } else if !t.is_empty() || !n.is_empty() { Some(t + &n) } else { None } } else { i.as_str().map(|s| s.trim().to_string()).filter(|s| !s.is_empty()) }).collect::<Vec<_>>()).join("\n").trim().into() }
fn watch_text(v: &Value) -> String {
    let mut a: Vec<Value> = v.as_array().cloned().unwrap_or_default(); let rank = |i: &Value| match i.get("rank") { None => Some(999), Some(Value::String(s)) => s.trim().parse().ok(), Some(r) => r.as_f64().map(|x| x as i64) };
    if a.iter().all(|i| i.is_object() && rank(i).is_some()) { a.sort_by_key(|i| rank(i).unwrap_or(999)) }
    a.iter().filter_map(|i| if i.is_object() { let mut u = first(i, &["url", "link"]); if u.is_empty() && full(&i["video_id"]) { u = format!("https://www.youtube.com/watch?v={}", text(&i["video_id"])) } if u.is_empty() { u = first(i, &["title", "topic", "name"]) } Some(u).filter(|u| !u.is_empty()) } else { i.as_str().map(|s| s.trim().to_string()).filter(|s| !s.is_empty()) }).collect::<Vec<_>>().join("\n").trim().into()
}
fn links_text(v: &Value) -> String { let l: Vec<String> = v.as_array().map_or(vec![], |a| a.iter().filter(|i| i.is_object()).filter_map(|i| { let (k, u) = (first(i, &["key"]), first(i, &["url"])); if u.is_empty() { None } else if k.is_empty() { Some(u) } else { Some(format!("{k}: {u}")) } }).collect()); if l.is_empty() { String::new() } else { format!("RESOURCES\n{}\n\n", l.join("\n")) } }
/// The description template from config.py, filled in.
fn description(body: &str, chapters: &str, watch: &str, links: &str) -> String {
    let config = read_text(&super::repo().join("config.py")); let t = config.split_once("DESCRIPTION_TEMPLATE = \"\"\"").and_then(|x| x.1.split_once("\"\"\"")).map_or("{video_description}\n\n{resources}TIMESTAMPS\n{timestamps}\n\nWATCH THESE NEXT\n{recommended}\n", |x| x.0);
    fill(t, &[("video_description", body), ("timestamps", chapters), ("recommended", watch), ("resources", links)]).unwrap_or_else(|| t.into())
}
/// Python's str.format for plain names. None where it would fail.
fn fill(t: &str, with: &[(&str, &str)]) -> Option<String> {
    let mut o = String::with_capacity(t.len() * 2); let mut r = t;
    while let Some(i) = r.find(['{', '}']) { o += &r[..i]; let (c, after) = (&r[i..i + 1], &r[i + 1..]); if after.starts_with(c) { o += c; r = &after[1..]; continue } if c == "}" { return None } let (k, rest) = after.split_once('}')?; o += with.iter().find(|w| w.0 == k)?.1; r = rest }
    Some(o + r)
}
pub fn tweet(t: &str, url: &str, title: &str) -> String { fill(t, &[("url", url), ("title", title)]).unwrap_or_else(|| t.replace("{url}", url).replace("{title}", title)) }

/// How long X finds a post: a link is 23 whatever its length, an emoji 2. The same rule as x_length in twitter/length.py.
pub fn x_length(t: &str) -> usize {
    let t = icu_normalizer::ComposingNormalizerBorrowed::new_nfc().normalize(t); let (mut n, mut rest, mut plain) = (0, &*t, String::new());
    while let Some(m) = re!(r"(?i)https?://").find(rest) {
        plain += &rest[..m.start()]; let more = &rest[m.end()..]; let more = &more[..more.find(char::is_whitespace).unwrap_or(more.len())]; let link = more.trim_end_matches(|c: char| !(c.is_alphanumeric() || "_/#=&%-".contains(c)));
        if link.is_empty() { plain += m.as_str() } else { n += 23 } rest = &rest[m.end() + link.len()..]
    }
    plain += rest;
    // Flags, keycaps, letters drawn as emoji, and one picture or several joined into one
    let emoji = re!(&{ let one = r"(?:[\u{2190}-\u{21ff}\u{2300}-\u{23ff}\u{2600}-\u{27bf}\u{2900}-\u{297f}\u{2b00}-\u{2bff}\u{1f000}-\u{1faff}][\u{fe0f}\u{1f3fb}-\u{1f3ff}]*)"; format!(r"[\u{{1f1e6}}-\u{{1f1ff}}]{{2}}|[0-9#*]\u{{fe0f}}?\u{{20e3}}|[\u{{a9}}\u{{ae}}\u{{203c}}\u{{2049}}\u{{2122}}\u{{2139}}]\u{{fe0f}}|{one}[\u{{e0020}}-\u{{e007f}}]*(?:\u{{200d}}{one})*") });
    n + 2 * emoji.find_iter(&plain).count() + emoji.replace_all(&plain, "").chars().map(|c| if matches!(c as u32, 0..=4351 | 8192..=8205 | 8208..=8223 | 8242..=8247) { 1 } else { 2 }).sum::<usize>()
}

/// Why another edit would ruin this video: its new final.mp4 has no B-roll. The same as check_not_finished in projects/pipeline/cli.py.
pub fn finished(dir: &Path) -> Option<&'static str> {
    if dir.join(project::FACE).exists() { return Some("already has its B-roll") } let m = read_cache(&dir.join("metadata.json")); if ["url", "videoId"].iter().any(|k| project::video_id(m.s(k)).is_some()) { Some("is already on YouTube") } else { None }
}

/// The thumbnail the upload would use, or what's wrong. The same choice as youtube_api.upload_video.find_thumbnail.
fn upload_thumb(folder: &Path) -> Result<PathBuf, &'static str> {
    let found: Vec<PathBuf> = listed(folder).into_iter().filter(|f| { let n = name(f); f.is_file() && project::is_thumb(&n) && [".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"].contains(&suffix(&n).as_str()) }).collect();
    if found.is_empty() { return Err("Add a thumbnail.") } if found.len() == 1 { return Ok(found[0].clone()) }
    THUMBS.iter().find_map(|t| found.iter().find(|f| name(f).to_lowercase() == *t)).cloned().ok_or("There are several thumbnails. Rename the one to use to thumbnail.png.")
}
/// What the review screen shows, and every reason the upload would stop. The upload runs with no terminal, so
/// anything it would ask about has to be settled here first.
pub fn upload_info(p: &Project) -> Value {
    let mut wrong: Vec<String> = vec![]; let mut warn: Vec<String> = vec![]; let mut out = json!({"ready": false, "problems": [], "warnings": [], "publish_at": null, "thumbnail": null, "description_preview": "", "post_text": "", "post_length": 0});
    if p.yt.is_some() { wrong.push("This video is already on YouTube.".into()) } if p.last.is_none() { wrong.push("There is no finished video yet.".into()) }
    match upload_thumb(&p.path) { Err(e) => wrong.push(e.into()), Ok(t) => out["thumbnail"] = media_url(&p.name, &name(&t)).into() }
    let d = match (&p.metadata, &p.broken) { (None, _) => Err("The title and description haven't been written yet.".into()), (_, Some(e)) => Err(format!("metadata.json can't be read: {e}")), _ => metadata(&p.path).map_err(|e| e.to_string()) };
    let d = match d { Ok(d) => d, Err(e) => { wrong.push(e); out["problems"] = json!(wrong); return out } };
    let m = project::meta(&d); let (body, chapters, watch, links) = (m.description.trim(), chapters_text(&m.chapters), watch_text(&m.watch), links_text(&d["resources"])); let all = description(body, &chapters, &watch, &links); let title = m.title.trim();
    if title.is_empty() { wrong.push("Pick a title.".into()) } if body.is_empty() { wrong.push("Write a description.".into()) } if chapters.is_empty() { wrong.push("The chapters are missing.".into()) } if watch.is_empty() { wrong.push("The videos to watch next are missing.".into()) }
    let blank = project::blank_links(&d["resources"]); if !blank.is_empty() { wrong.push(format!("Add the link for: {}.", blank.join(", "))) }
    let n = title.chars().count(); if n > MAX_TITLE { wrong.push(format!("The title has {n} characters. YouTube allows {MAX_TITLE}.")) } if all.len() > MAX_DESCRIPTION { wrong.push(format!("The full description is {} characters too long for YouTube.", all.len() - MAX_DESCRIPTION)) }
    for (what, t) in [("title", title), ("description", all.as_str())] { if t.contains(['<', '>']) { wrong.push(format!("Remove < and > from the {what}. YouTube doesn't allow them.")) } }
    if let Some(s) = &m.publish { match project::publish_date(s) { Some(t) => { out["publish_at"] = project::minute(t).into(); if t <= chrono::Local::now() { warn.push("The publish date has passed. Pick a new one, or publish now.".into()) } } None => warn.push("The publish date can't be read. Pick a new one.".into()) } }
    if p.broll_due() { warn.push(if renders::of(p)["state"] == "running" { "The B-roll is still rendering. This would upload the video without it." } else { "This video has no B-roll yet." }.into()) }
    let long = tweet(&m.tweet, "https://youtu.be/xxxxxxxxxxx", title); let long = x_length(&long); if long > 280 { warn.push(format!("The post has {long} characters. X allows 280.")) }
    out["description_preview"] = all.into(); out["post_text"] = m.tweet.into(); out["post_length"] = long.into(); out["ready"] = wrong.is_empty().into(); out["problems"] = json!(wrong); out["warnings"] = json!(warn); out
}

// ── The library ───────────────────────────────────────────────────────────
type Looks = Vec<(PathBuf, i64, u64)>;
#[derive(Default)] struct State { looks: HashMap<String, Looks>, entries: HashMap<String, (Project, Value)>, long: HashMap<PathBuf, (i64, u64, Option<f64>)> }
#[derive(Default)] pub struct Library { s: Mutex<State>, edit: Mutex<()> }

/// The project's folder, if it's a plain name of a folder that exists.
pub fn folder(id: &str) -> Res<PathBuf> { if id.is_empty() || id.starts_with('.') || id.contains(['/', '\0']) { return Err(Fail::Gone) } let p = e().projects.join(id); if p.is_dir() { Ok(p) } else { Err(Fail::Gone) } }
/// An existing file inside the project. Links that lead outside the folder count as missing.
pub fn file(id: &str, rel: &str) -> Res<PathBuf> { let base = folder(id)?.canonicalize()?; if rel.contains('\0') { return Err(Fail::Gone) } let p = base.join(rel).canonicalize().map_err(|_| Fail::Gone)?; if p.starts_with(&base) && p.is_file() { Ok(p) } else { Err(Fail::Gone) } }
/// A link to something that isn't there counts as itself, and a file that's gone again not at all: neither hides the video.
fn looks(dir: &Path) -> std::io::Result<Looks> {
    let mut out = vec![]; for x in fs::read_dir(dir)? { let x = x?; let n = x.file_name(); if n.as_encoded_bytes().starts_with(b".") { continue } let p = x.path(); let Ok(m) = fs::metadata(&p).or_else(|_| fs::symlink_metadata(&p)) else { continue }; out.push((p.clone(), stamp(&m), m.len())); if n == "shorts" && m.is_dir() { out.extend(looks(&p)?) } } out.sort(); Ok(out)
}

/// Read one video's folder, if it changed. True: it did.
fn read(s: &mut State, dir: &Path, n: &str) -> bool { let Ok(l) = looks(dir) else { return false }; if s.looks.get(n) == Some(&l) { return false } let p = project::analyze(dir); let Ok(d) = describe(s, &p) else { return false }; s.entries.insert(n.into(), (p, d)); s.looks.insert(n.into(), l); true }

impl Library {
    /// Read the folders that changed.
    pub fn scan(&self) {
        if e().role_laptop() { return } // the folder is the PC's, over the network: the PC reads it all and tells
        let mut changed = vec![]; let root = &e().projects;
        { let mut s = lock(&self.s); let names: BTreeSet<String> = fs::read_dir(root).into_iter().flatten().flatten().filter(|x| x.path().is_dir()).filter_map(|x| x.file_name().into_string().ok()).filter(|n| !n.starts_with('.')).collect();
          for n in &names { if read(&mut s, &root.join(n), n) { changed.push(n.clone()) } }
          let gone: Vec<String> = s.entries.keys().filter(|k| !names.contains(*k)).cloned().collect(); for n in gone { s.entries.remove(&n); s.looks.remove(&n); changed.push(n) }
          s.long.retain(|p, _| p.exists()) }
        if !changed.is_empty() { let mut d = json!({"what": ["projects", "today", "shorts"]}); if changed.len() == 1 { d["id"] = changed.remove(0).into() } e().publish("change", d) }
    }
    /// Files were written: read the folder again (or all of them) and tell the window.
    pub fn invalidate(&self, id: Option<&str>) { { let mut s = lock(&self.s); match id { Some(i) => { s.looks.remove(i); } None => s.looks.clear() } } self.scan() }
    pub fn projects(&self) -> Vec<Project> { self.scan(); let mut v: Vec<Project> = lock(&self.s).entries.values().map(|x| x.0.clone()).collect(); v.sort_by_cached_key(project::order); v }
    pub fn list(&self) -> Vec<Value> { self.projects().iter().filter_map(|p| self.entry(&p.name)).collect() }
    fn entry(&self, id: &str) -> Option<Value> { let (p, mut d) = lock(&self.s).entries.get(id)?.clone(); d["job"] = e().running_job(id).into(); d["render"] = renders::of(&p); super::finished::lay_over(&p.path, id, &mut d); Some(d) }
    /// Every video with the B-roll render it has going, if any.
    pub fn renders(&self) -> Vec<(String, Value)> { let all: Vec<Project> = lock(&self.s).entries.values().map(|x| x.0.clone()).collect(); all.into_iter().map(|p| { let r = renders::of(&p); (p.name, r) }).collect() }
    pub fn project(&self, id: &str) -> Res<Project> { let dir = folder(id)?; if e().role_laptop() { read(&mut lock(&self.s), &dir, id); } else { self.scan() } lock(&self.s).entries.get(id).map(|x| x.0.clone()).ok_or(Fail::Gone) }
    pub fn seconds(&self, p: Option<&PathBuf>) -> Option<f64> { long(&mut lock(&self.s), p) }

    pub fn detail(&self, id: &str) -> Res<Value> {
        let p = self.project(id)?; let dir = &p.path; let meta = metadata(dir).unwrap_or_else(|_| json!({})); let outline = dir.join("outline.md"); let raw = p.raw();
        let titles: Vec<Value> = meta["titles"].as_array().map_or(vec![], |a| a.iter().filter(|t| t.is_object()).map(|t| json!({"rank": t["rank"], "title": t["title"], "total": t["total"]})).collect());
        let mut files: Vec<(String, Value)> = listed(dir).into_iter().filter_map(|f| { let m = fs::metadata(&f).ok()?; let n = name(&f); if !m.is_file() { return None } Some((n.to_lowercase(), json!({"name": n, "size": m.len(), "mtime": iso(mtime(&m)), "kind": kind(&n)}))) }).collect(); files.sort_by(|a, b| a.0.cmp(&b.0));
        let versioned = |f: Option<&PathBuf>| f.and_then(|f| Some(format!("{}?v={}", media_url(id, &name(f)), fs::metadata(f).ok()?.mtime())));
        let mut d = self.entry(id).ok_or(Fail::Gone)?;
        for (k, v) in [("outline", json!(read_text(&outline))), ("outline_mtime", json!(fs::metadata(&outline).ok().filter(|m| m.is_file()).map(|m| iso(mtime(&m))))), ("metadata", meta), ("titles", json!(titles)), ("mistakes", json!(mistakes(&read_text(&dir.join("mistakes.txt"))))),
            ("cuts", json!(cuts(dir))), ("cuts_draft", is_draft(dir).into()), ("raw_duration", json!(self.seconds(raw))), ("summary", summary(&read_text(&dir.join("summary.md")))), ("files", files.into_iter().map(|f| f.1).collect()),
            ("media", json!({"raw": versioned(raw), "final": versioned(p.last.as_ref())})), ("upload", upload_info(&p))] { d[k] = v }
        Ok(d)
    }

    // ── Editing ───────────────────────────────────────────────────────────
    fn written(&self, id: &str) { self.invalidate(Some(id)) }
    pub fn create(&self, wanted: &str, notes: &str) -> Res<String> {
        let n = wanted.trim(); if n.is_empty() { return no("Project name cannot be empty.") } if n.contains(['/', '\\']) || n.contains("..") { return no("Project name cannot contain '/', '\\' or '..'.") } if n.starts_with('.') || n.len() > 200 || n.contains(|c: char| c < ' ') { return no("That name can't be used for a folder.") }
        let root = &e().projects; if fs::read_dir(root).into_iter().flatten().flatten().any(|x| x.file_name().to_string_lossy().to_lowercase() == n.to_lowercase()) { return clash("There is already a video with that name.") }
        fs::create_dir_all(root)?; fs::create_dir(root.join(n))?; let base = format!("# Hook\n\n\n\n# Outline\n\n-\n\n{MARKER}\n"); let notes = notes.trim();
        // Notes sit above "# Hook", so they don't count as a written outline
        write_atomic(&root.join(n).join("outline.md"), if notes.is_empty() { base } else { format!("Notes:\n{notes}\n\n{base}") }.as_bytes(), Some(0o644))?; self.written(n); Ok(n.into())
    }
    pub fn edit_metadata(&self, id: &str, changes: &Value) -> Res<()> {
        let dir = folder(id)?; let Some(c) = changes.as_object().filter(|c| !c.is_empty()) else { return no("Nothing to change.") };
        for (k, v) in c { let ok = match k.as_str() { "title" | "description" | "tweetTemplate" | "publishDate" => v.is_string(), "resources" | "timestamps" => v.is_array(), "titleReviewed" => v.is_boolean() && c.contains_key("title"), _ => return no(format!("{k} can't be changed here.")) }; if !ok && !v.is_null() { return no(format!("{k} has the wrong kind of value.")) } }
        let title = c.get("title").map(|t| t.as_str().unwrap_or("").trim().to_string()); if let Some(t) = &title { if t.is_empty() { return no("The title can't be empty.") } let n = t.chars().count(); if n > MAX_TITLE { return no(format!("That title has {n} characters. YouTube allows {MAX_TITLE}.")) } }
        if !changes.s("publishDate").is_empty() && project::publish_date(changes.s("publishDate")).is_none() { return no("That date can't be read.") }
        for k in ["resources", "timestamps"] { if !changes.a(k).iter().all(|i| i.is_object() || (k == "timestamps" && i.is_string())) { return no(format!("{k} has the wrong kind of value.")) } }
        { let _one = lock(&self.edit); let mut d = metadata(&dir)?; if let Some(t) = &title { keep_title(&mut d, t) } let m = d.as_object_mut().unwrap(); for (k, v) in c { if v.is_null() || (k == "publishDate" && v == "") { m.shift_remove(k); } else { m.insert(k.clone(), v.clone()); } } if let Some(t) = title { d["title"] = t.into(); d["titleReviewed"] = (c.get("titleReviewed") != Some(&Value::Bool(false))).into() } write_metadata(&dir.join("metadata.json"), &d)? }
        self.written(id); Ok(())
    }
    pub fn set_publish_date(&self, id: &str, at: Option<&str>) -> Res<()> { let dir = folder(id)?; { let _one = lock(&self.edit); let mut d = metadata(&dir)?; let m: &mut Map<_, _> = d.as_object_mut().unwrap(); match at { Some(a) => { m.insert("publishDate".into(), a.into()); } None => { m.shift_remove("publishDate"); m.shift_remove("publish_date"); } } write_metadata(&dir.join("metadata.json"), &d)? } self.written(id); Ok(()) }
    /// The video is on YouTube but the upload couldn't note it: without this it would be uploaded again.
    pub fn save_uploaded(&self, id: &str, url: &str) -> Res<()> { let dir = folder(id)?; { let _one = lock(&self.edit); let mut d = metadata(&dir)?; d["url"] = url.into(); d["uploadedDate"] = chrono::Local::now().format("%Y-%m-%d").to_string().into(); write_metadata(&dir.join("metadata.json"), &d)? } self.written(id); Ok(()) }
    pub fn save_outline(&self, id: &str, body: &Value) -> Res<String> {
        let Some(t) = body["text"].as_str() else { return no("The outline must be text.") }; let p = folder(id)?.join("outline.md"); let at = || fs::metadata(&p).ok().filter(|m| m.is_file()).map(|m| iso(mtime(&m)));
        let saved = { let _one = lock(&self.edit); if at().as_deref() != body["base_mtime"].as_str() { return clash("The outline was changed somewhere else since you opened it.") } write_atomic(&p, t.as_bytes(), Some(0o644))?; at().unwrap_or_default() }; self.written(id); Ok(saved)
    }
    pub fn save_cuts(&self, id: &str, cuts: &Value, approved: bool) -> Res<()> {
        let dir = folder(id)?; let raw = listed(&dir).into_iter().find(|f| name(f).starts_with("raw.")); let long = self.seconds(raw.as_ref()).unwrap_or(0.); let Some(cuts) = cuts.as_array() else { return no("The cuts must be a list.") }; let mut out = vec![];
        let n = |v: &Value| v.as_f64().or_else(|| v.as_str().and_then(|s| s.trim().parse().ok())); let t = |s: f64| { let t = time_text(s, 2); t.strip_suffix(".00").map_or(t.clone(), Into::into) };
        for c in cuts { let (Some(a), Some(b)) = (n(&c["start"]), n(&c["end"])) else { return no("Each cut needs a start and an end.") }; if !(0. <= a && a < b && b < 360000.) { return no("Each cut must end after it starts.") } if long > 0. && a >= long { return no(format!("A cut starts after the recording ends ({}).", time_text(long, 0))) } if parse_time(&t(b)) <= parse_time(&t(a)) { return no("A cut is too short.") } out.push(format!("{}-{}", t(a), t(b))) }
        write_atomic(&dir.join("cuts.txt"), format!("{}{}\n", if approved { String::new() } else { format!("{DRAFT}\n") }, if out.is_empty() { "# nothing to cut".into() } else { out.join("\n") }).as_bytes(), Some(0o644))?; self.written(id); Ok(())
    }
    /// Starting the edit by hand approves the cuts that are there.
    pub fn approve_cuts(&self, id: &str) -> Res<()> { let dir = folder(id)?; if is_draft(&dir) { let p = dir.join("cuts.txt"); let t = read_text(&p); write_atomic(&p, t.split_once('\n').map_or("", |x| x.1).as_bytes(), Some(0o644))?; self.written(id) } Ok(()) }
    pub fn add_thumbnail(&self, id: &str, data: &[u8]) -> Res<String> {
        let dir = folder(id)?; let end = if data.starts_with(b"\x89PNG\r\n\x1a\n") { ".png" } else if data.starts_with(b"\xff\xd8\xff") { ".jpg" } else if data.len() > 12 && &data[..4] == b"RIFF" && &data[8..12] == b"WEBP" { ".webp" } else { return no("Use a PNG, JPG or WebP image.") }; let n = format!("thumbnail{end}");
        // Any other thumbnail.<ext> would compete with the new one, so all of them step aside, under a name that isn't a thumbnail's
        { let _one = lock(&self.edit); for old in listed(&dir) { let o = name(&old); if (o.starts_with("thumbnail.") || o.starts_with("thumbnail-old")) && old.is_file() { let mut i = 1; let to = loop { let p = dir.join(format!("old-thumbnail{}{}", if i == 1 { String::new() } else { format!("-{i}") }, split(&o).1)); if !p.exists() { break p } i += 1 }; fs::rename(&old, to)? } }
          let part = dir.join(format!(".{n}.part")); fs::write(&part, data)?; fs::rename(part, dir.join(&n))? }
        self.written(id); Ok(n)
    }
    /// The same as `phantom projects skip-broll`: this video gets no B-roll, or with undo it does after all.
    pub fn skip_broll(&self, id: &str, undo: bool) -> Res<()> {
        let p = self.project(id)?; if p.yt.is_some() { return clash("This video is already on YouTube.") } if p.broll_made { return clash("The B-roll is already in this video.") }
        { let _one = lock(&self.edit); let mut d = metadata(&p.path)?; if full(&d["brollSkipped"]) != undo { return Ok(()) } if undo { d.as_object_mut().unwrap().remove("brollSkipped"); } else { d["brollSkipped"] = json!({"skipped_at": chrono::Local::now().format("%Y-%m-%dT%H:%M:%S%:z").to_string()}) } write_metadata(&p.path.join("metadata.json"), &d)? }
        self.written(id); Ok(())
    }
    /// The same as `phantom meta skip-repackage`.
    pub fn skip_repackage(&self, id: &str) -> Res<()> {
        let dir = folder(id)?; { let _one = lock(&self.edit); if !dir.join("metadata.json").is_file() { return clash(format!("No metadata.json in {}.", dir.display())) } let mut d = metadata(&dir)?; let c = &mut d["performanceCheck"]; if !c.is_object() { return clash(format!("{id} has no performance check yet (it runs 48h after publish).")) }
            if !full(&c["needs_repackaging"]) { return clash(format!("{id} passed its performance check, so it doesn't need repackaging.")) } if full(&c["repackaged"]) { return clash(format!("{id} has already been repackaged.")) }
            if c.get("repackagingSkipped").is_none() { c["repackagingSkipped"] = json!({"skipped_at": chrono::Local::now().format("%Y-%m-%dT%H:%M:%S%.6f%:z").to_string()}); write_metadata(&dir.join("metadata.json"), &d)? } }
        self.written(id); Ok(())
    }
}
fn long(s: &mut State, p: Option<&PathBuf>) -> Option<f64> { let p = p?; let m = fs::metadata(p).ok()?; let at = (stamp(&m), m.len()); if let Some(x) = s.long.get(p) && (x.0, x.1) == at { return x.2 } let t = mp4_seconds(p); s.long.insert(p.clone(), (at.0, at.1, t)); t }
fn describe(s: &mut State, p: &Project) -> Res<Value> {
    let id = &p.name; let mut thumbs = p.thumbs.clone(); thumbs.sort(); let thumb = THUMBS.iter().find_map(|t| thumbs.iter().find(|f| name(f).to_lowercase() == *t)).or(thumbs.first());
    let titles = if p.metadata.is_some() && p.broken.is_none() { metadata(&p.path)?["titles"].as_array().map_or(0, Vec::len) } else { 0 };
    let mut updated = mtime(&fs::metadata(&p.path)?); for f in listed(&p.path) { if let Ok(m) = fs::metadata(f) { updated = updated.max(mtime(&m)) } }
    let (action, step) = next(p); let meanwhile = if p.stage == 2 { work(p).map_or(Value::Null, |w| w.0) } else { Value::Null }; let public = if p.scheduled.is_some() || p.uploaded.is_some() { project::goes_public(p) } else { None }; let thumb = thumb.and_then(|t| Some(format!("/thumb/{}/{}?w=480&v={}", quote(id, ""), quote(&name(t), "/"), fs::metadata(t).ok()?.mtime())));
    let mut d = p.json();
    for (k, v) in [("id", json!(id)), ("next", step.into()), ("action", action), ("meanwhile", meanwhile), ("edit_due", p.edit_due().into()), ("broll_due", p.broll_due().into()), ("thumb", json!(thumb)), ("duration", json!(long(s, p.last.as_ref().or(p.raws.first())))), ("has_mistakes", p.path.join("mistakes.txt").is_file().into()), ("has_cuts", p.path.join("cuts.txt").is_file().into()),
        ("titles_count", titles.into()), ("updated", iso(updated).into()), ("job", Value::Null), ("steps", steps(p)), ("todo", if p.yt.is_none() && p.last.is_some() && !(p.has_metadata() && !p.thumbs.is_empty()) { let (a, t) = details(p); json!({"action": a, "text": t}) } else { Value::Null }), ("public_at", json!(public.map(project::minute)))] { d[k] = v }
    Ok(d)
}
/// The 9 stages, each checked by its own files, like the bar of `phantom projects status`.
fn steps(p: &Project) -> Value {
    let (n, last, raw) = (p.stage, p.last.is_some(), !p.raws.is_empty()); let done = [n > 1 || !p.scripts.is_empty() || p.outline.is_some() || raw || last, p.has_outline() || raw || last || n > 2, !p.thumbs.is_empty(), n > 4 || raw || last, n > 4 || last, n > 5 || p.broll_made || p.broll_skipped, n > 7 || (last && p.has_metadata() && !p.thumbs.is_empty()), n > 8 || p.yt.is_some() || p.uploaded.is_some(), p.yt.is_some()];
    STEPS.iter().enumerate().map(|(i, (k, l))| json!({"key": k, "label": if *k == "broll" && p.broll_skipped && !p.broll_made { "No B-roll" } else { l }, "done": done[i], "current": n < 9 && i == n as usize})).collect()
}
/// What's still missing before it can be uploaded, apart from B-roll.
fn details(p: &Project) -> (Value, String) {
    let go = |l: &str, tab: &str, s: &str| (open(l, page(&p.name, tab)), s.to_string()); if p.has_metadata() { return go("Add a thumbnail", "package", "Add a thumbnail.") } if p.broken.is_some() { return go("Open details", "details", "The video details can't be read. Fix them.") }
    let mut m: Vec<String> = p.missing.iter().map(|k| match *k { "titles" => "title ideas", "tweetTemplate" => "post text", "recommendations" => "videos to watch next", "timestamps" => "chapters", "resources" => "links", k => k }.into()).collect(); m.extend(p.blank.iter().map(|k| format!("link for {k}"))); let what = m[..m.len().min(3)].join(", ") + if m.len() > 3 { " and more" } else { "" }; go("Fill in details", "details", &if what.is_empty() { "Fill in the video details.".into() } else { format!("Fill in: {what}.") })
}
/// The edit or the B-roll, if it's due: it can be done whether there's a thumbnail or not.
fn work(p: &Project) -> Option<(Value, String)> {
    let n = &p.name; let go = |l: &str, s: &str| (open(l, page(n, "cuts")), s.to_string());
    Some(if p.edit_due() {
        if p.path.join("mistakes.txt").is_file() && !p.path.join("cuts.txt").is_file() { go("Mark cuts", "Mark what to cut out of the recording.") } else if is_draft(&p.path) { go("Check cuts", "Check the cuts, then start the edit.") }
        else { (job("Start the edit", process_spec(n, &p.raw().map_or("raw.mp4".into(), |r| name(r)))), "Edit the recording.".into()) }
    } else if p.broll_due() {
        if p.broll_started { (Value::Null, "The B-roll is started, not rendered yet.".into()) } else { (job("Make B-roll", json!({"type": "claude", "task": "long_broll", "project": n})), "Make the B-roll, or skip it for this video.".into()) }
    } else { return None })
}
/// The button, and the next step in plain words.
fn next(p: &Project) -> (Value, String) {
    let n = &p.name; let go = |l: &str, tab: &str, s: &str| (open(l, page(n, tab)), s.to_string());
    match p.stage {
        10 => go("Change title and thumbnail", "package", "Fewer people click it than usual. Try a new title or thumbnail."),
        11 if p.planned => (open("Pick clips", "/shorts/pick"), "Pick which clips become Shorts.".into()),
        11 => (job("Find Shorts", json!({"type": "claude", "task": "shorts_plan", "project": n})), "Turn it into Shorts.".into()),
        9 => (Value::Null, "Done.".into()),
        7 | 8 => go("Review and upload", "upload", if p.reviewed { "Review it and upload." } else { "Pick a title, then upload it." }),
        6 => details(p),
        4 | 5 => work(p).unwrap_or_else(|| details(p)),
        3 => go("Open outline", "outline", "Record the video."),
        2 if !p.recorded() => go("Add a thumbnail", "package", "Design the thumbnail before you record."),
        2 => go("Add a thumbnail", "package", &format!("Add a thumbnail. {}", if p.edit_due() { "The recording still needs its edit." } else if p.broll_due() && p.broll_started { "The B-roll is started, not rendered yet." } else if p.broll_due() { "The B-roll isn't made yet." } else if !p.has_title() { "It needs a title and details too." } else if !p.has_metadata() { "Some details are missing too." } else { "The rest is done." })),
        _ if p.outline.is_some() && p.outline_missing.is_empty() => go("Open outline", "outline", &format!("Add {MARKER} to the outline.")),
        _ => go("Write outline", "outline", "Write the outline."),
    }
}

// ── Recordings (OBS files in ~/Videos) ─────────────────────────────────────
fn recorded(n: &str) -> Option<String> { let m = re!(r"^(\d{4}-\d{2}-\d{2}) (\d{2})-(\d{2})-(\d{2})\.mp4$").captures(n)?; Some(format!("{}T{}:{}:{}", &m[1], &m[2], &m[3], &m[4])) }
/// Files this user's programs have open to write, like `fuser`. OBS holds its recording open.
pub fn open_for_writing() -> BTreeSet<PathBuf> { fs::read_dir("/proc").into_iter().flatten().flatten().filter(|d| d.file_name().as_encoded_bytes()[0].is_ascii_digit()).flat_map(|d| fs::read_dir(d.path().join("fd")).into_iter().flatten().flatten()).filter_map(|f| { let t = fs::read_link(f.path()).ok()?; if t.is_absolute() && fs::symlink_metadata(f.path()).ok()?.mode() & 0o200 != 0 { Some(t) } else { None } }).collect() }
pub fn recordings() -> Vec<Value> {
    let dir = &e().videos; let mut names: Vec<String> = fs::read_dir(dir).into_iter().flatten().flatten().filter_map(|x| x.file_name().into_string().ok()).filter(|n| recorded(n).is_some()).collect(); if names.is_empty() { return vec![] } names.sort(); names.reverse(); let busy = open_for_writing(); let moving = lock(&MOVING).clone();
    names.iter().filter_map(|n| { let p = dir.join(n); let m = fs::metadata(&p).ok()?; let at = project::moment(&recorded(n)?)?; Some(json!({"file": n, "recorded_at": at.format("%Y-%m-%dT%H:%M:%S%:z").to_string(), "size": m.len(), "has_mistakes": p.with_extension("txt").is_file(), "duration": mp4_seconds(&p), "writing": p.canonicalize().is_ok_and(|r| busy.contains(&r)) || unix() - mtime(&m) < 10., "moving": moving.get(&p).map(|t| name(&t.0))})) }).collect()
}
/// The recordings he can sort now: whole, and not on their way into a video.
pub fn waiting(r: &Value) -> bool { !r.b("writing") && r["moving"].is_null() }
/// A recording is being copied into this video from another disk.
pub fn moving_into(dir: &Path) -> bool { lock(&MOVING).values().any(|t| t.0 == dir) }
/// Move a recording (and its mistakes file) into the project. Same rules as the organize-recordings skill.
pub fn assign(file: &Value, dir: &Path) -> Res<()> {
    let videos = &e().videos; let Some(f) = file.as_str().filter(|f| recorded(f).is_some() && videos.join(f).is_file()) else { return Err(Fail::Say(404, "That recording isn't there any more.".into())) }; if recordings().iter().any(|r| r["file"] == *f && r.b("writing")) { return clash("That recording is still being written.") }
    let (from, notes) = (videos.join(f), videos.join(f).with_extension("txt").is_file()); if listed(dir).iter().any(|x| name(x).starts_with("raw.")) { return clash("This video already has a recording.") } if notes && dir.join("mistakes.txt").exists() { return clash("This video already has a list of mistakes.") }
    { let mut m = lock(&MOVING); if m.contains_key(&from) { return clash("That recording is already being moved.") } if m.values().any(|t| t.0 == dir) { return clash("Another recording is being moved into this video.") } m.insert(from.clone(), (dir.into(), notes)); note_moving(&m) }
    match place(&from, dir, notes) { Ok(false) => { let dir = dir.to_path_buf(); go("move recording", move || carry(&from, &dir, notes)); Ok(()) } r => { moved(&from); r.map(|_| ()) } }
}
/// The mistakes file first: with raw.mp4 alone, the edit could start without the cuts. False: the video is on another disk, so the recording is still to be copied.
fn place(from: &Path, dir: &Path, notes: bool) -> Res<bool> {
    let (txt, into) = (from.with_extension("txt"), dir.join("mistakes.txt")); if notes && txt.is_file() && !rename(&txt, &into).map_err(failed)? { copy_over(&txt, &into).map_err(failed)? }
    rename(from, &dir.join("raw.mp4")).map_err(|x| { undo(from, dir, notes); failed(x) })
}
/// Copy it to the other disk in the background (the laptop filing into the PC's folder, or videos on a drive of their own): it can take minutes.
fn carry(from: &Path, dir: &Path, notes: bool) {
    let (title, far) = (name(dir), e().role_laptop()); let done = copy_over(from, &dir.join("raw.mp4")); if done.is_err() { undo(from, dir, notes) } moved(from); e().library.invalidate(Some(&title));
    let (t, text, kind) = match done { Ok(()) => (if far { "The recording is on the PC" } else { "The recording is in its video" }, title, "success"), Err(x) => ("The recording was not moved", format!("{title}: {}. It's still where it was.", why(&x)), "error") };
    tell(from, t, &text, kind)
}
/// In the window and on the desktop, since it can take minutes. Each try has its say.
fn tell(from: &Path, title: &str, text: &str, kind: &str) { e().notify.send(&format!("move:{}:{:.0}", name(from), unix()), title, text, None, kind); e().publish("change", json!({"what": ["today", "projects"]})) }
/// The mistakes file goes back to its recording when that can't be moved.
fn undo(from: &Path, dir: &Path, notes: bool) { let (txt, into) = (from.with_extension("txt"), dir.join("mistakes.txt")); if notes && !txt.exists() && into.exists() && matches!(rename(&into, &txt), Ok(false)) { let _ = copy_over(&into, &txt); } }
fn why(x: &std::io::Error) -> String { use std::io::ErrorKind::*; match x.kind() { StorageFull | QuotaExceeded => "there isn't enough room on that drive".into(), ReadOnlyFilesystem | PermissionDenied => "Phantom isn't allowed to write there".into(), NotFound => "the file or its folder is gone".into(), _ => x.to_string() } }
fn failed(x: std::io::Error) -> Fail { if x.kind() == std::io::ErrorKind::AlreadyExists { return Fail::Say(409, x.to_string()) } Fail::Say(500, format!("The recording could not be moved: {}.", why(&x))) }
/// Recordings on their way into a video: (its folder, whether a mistakes file goes along). Also on disk, so a move that's cut off goes on at the next start.
static MOVING: Mutex<BTreeMap<PathBuf, (PathBuf, bool)>> = Mutex::new(BTreeMap::new());
fn moving_file() -> PathBuf { e().config.data.join("moving.json") }
fn note_moving(m: &BTreeMap<PathBuf, (PathBuf, bool)>) { let f = moving_file(); if m.is_empty() { let _ = fs::remove_file(f); return } let all: Map<String, Value> = m.iter().map(|(k, (d, n))| (k.to_string_lossy().into(), json!({"into": d.to_string_lossy(), "mistakes": n}))).collect(); let _ = write_json(&f, &all.into(), 2); }
fn moved(from: &Path) { let mut m = lock(&MOVING); m.remove(from); note_moving(&m) }
/// Finish the moves that were cut off, by a power cut or a restart.
pub fn finish_moves() {
    let left = read_cache(&moving_file()); { let mut m = lock(&MOVING); for (k, v) in left.as_object().into_iter().flatten() { m.insert(k.into(), (v.s("into").into(), v.b("mistakes"))); } }
    for (from, (dir, notes)) in lock(&MOVING).clone() { go("move recording", move || {
        for _ in 0..120 { if dir.is_dir() { break } std::thread::sleep(std::time::Duration::from_secs(5)) } // a drive or the PC's disk can come up later than the app
        let (raw, size) = (dir.join("raw.mp4"), |p: &Path| fs::metadata(p).ok().map(|m| m.len()));
        // It was whole there before it was to go here, so only that last step is missing
        if from.is_file() && size(&raw) == size(&from) { let _ = fs::remove_file(&from); } if !from.is_file() { moved(&from); return }
        match place(&from, &dir, notes) { Ok(false) => carry(&from, &dir, notes), r => { moved(&from); e().library.invalidate(Some(&name(&dir))); match r { Err(x) => tell(&from, "The recording was not moved", &format!("{}: {x}", name(&dir)), "error"), Ok(_) => tell(&from, "The recording is in its video", &name(&dir), "success") } } } }) }
}
/// Copy `from` to `to` on another disk, then remove it. `to` only appears once it is whole, and nothing is overwritten.
fn copy_over(from: &Path, to: &Path) -> std::io::Result<()> {
    use std::io::Error; let part = to.with_file_name(format!(".{}.{}.part", name(to), name(from))); let same = |n: u64| Ok::<bool, Error>(fs::metadata(from)?.len() == n); // named after both, so two copies never share one
    let done = (|| { let n = fs::copy(from, &part)?; fs::File::open(&part)?.sync_all()?; if !same(n)? || fs::metadata(&part)?.len() != n { return Err(Error::other("the copy is not complete")) } put(&part, to)?; if let Some(d) = to.parent().and_then(|d| fs::File::open(d).ok()) { let _ = d.sync_all(); } fs::remove_file(from) })(); // its name is on the disk too before the only other copy goes
    if done.is_err() { let _ = fs::remove_file(&part); } done
}
/// A rename that fails instead of overwriting.
fn put(from: &Path, to: &Path) -> std::io::Result<()> {
    use std::{ffi::CString, io::{Error, ErrorKind}, os::unix::ffi::OsStrExt}; let taken = || Error::new(ErrorKind::AlreadyExists, format!("{} is already there.", name(to))); let c = |p: &Path| CString::new(p.as_os_str().as_bytes()).map_err(Error::from); let (a, b) = (c(from)?, c(to)?);
    if unsafe { libc::syscall(libc::SYS_renameat2, libc::AT_FDCWD, a.as_ptr(), libc::AT_FDCWD, b.as_ptr(), libc::RENAME_NOREPLACE) } == 0 { return Ok(()) } let x = Error::last_os_error(); if x.kind() == ErrorKind::AlreadyExists { return Err(taken()) } if !matches!(x.raw_os_error(), Some(libc::EINVAL | libc::ENOSYS | libc::EOPNOTSUPP)) { return Err(x) }
    // Not on every kind of disk (one over the network): a hard link refuses a name that's taken too, and where there are none either, look first
    match fs::hard_link(from, to) { Ok(()) => fs::remove_file(from), Err(x) if x.kind() == ErrorKind::AlreadyExists => Err(taken()), Err(x) if x.kind() == ErrorKind::CrossesDevices => Err(x), Err(_) if to.exists() => Err(taken()), Err(_) => fs::rename(from, to) }
}
/// False: `to` is on another disk.
fn rename(from: &Path, to: &Path) -> std::io::Result<bool> { match put(from, to) { Ok(()) => Ok(true), Err(x) if x.kind() == std::io::ErrorKind::CrossesDevices => Ok(false), Err(x) => Err(x) } }

#[cfg(test)] mod tests {
    use super::*;
    #[test] fn texts() {
        assert_eq!(fill("{a} {{x}} {b}", &[("a", "1"), ("b", "2")]), Some("1 {x} 2".into())); assert_eq!(tweet("{title} { {url}", "u", "t"), "t { u"); assert_eq!(chapters_text(&json!([{"timestamp": "00:00", "topic": "Intro"}, " x "])), "00:00 Intro\nx");
        assert_eq!(load_cuts("# c\n01:00-01:10 # x\n5-6.5\n01:05-01:20\n"), Some(vec![(5., 6.5), (60., 80.)])); assert_eq!(load_cuts("a-b"), None); assert_eq!(mistakes("Mistake #1: 02:17\nfoo\n03:04.5"), vec![json!({"label": "Mistake #1", "time": 137.}), json!({"label": "Mistake", "time": 184.5})]);
        assert_eq!(recorded("2026-12-28 12-32-11.mp4").unwrap(), "2026-12-28T12:32:11");
    }
    #[test] fn dates() { for (t, ok) in [("2026-11-12", true), ("2026-11-12T17:00", true), ("2026-11-12 17:00+05:00", true), ("2026-13-12", false), ("soon", false)] { assert_eq!(project::publish_date(t).is_some(), ok, "{t}") } assert_eq!(project::minute(project::publish_date("2026-11-12T17:00Z").unwrap()), "2026-11-12T17:00+00:00") }
}

#[cfg(test)] mod tests {
    /// The samples of tests/test_x_length.py, so the app and the commands agree.
    #[test] fn counts_like_x() {
        let link = "https://youtu.be/abcdefghijk"; let see = format!("see {link}.");
        for (t, n) in [("hello", 5), (link, 23), (&see, 28), ("🎬", 2), ("👨‍👩‍👧‍👦", 2), ("👍🏽", 2), ("❤️", 2), ("🇵🇰", 2), ("1️⃣", 2), ("🎬🎬", 4), ("it’s — ok", 9), ("…", 2), ("日本", 4), ("e\u{301}", 1)] { assert_eq!(super::x_length(t), n, "{t}") }
    }
}
