//! What stage a video is at, read from the files in its folder. The same rules as `phantom projects status`
//! (projects/current_pipeline.py): tests/test_app_native.py compares the two.
use super::util::*;
use crate::re;
use chrono::{DateTime, FixedOffset, Local, LocalResult, NaiveDate, NaiveDateTime, NaiveTime, TimeZone};
use serde_json::{Value, json};
use std::{fs, path::{Path, PathBuf}};

pub const MARKER: &str = "[LIKE / SUBSCRIBE]";
/// Where broll_kit/render.sh keeps the face-only video once final.mp4 has its B-roll.
pub const FACE: &str = "final-face.mp4";
pub const DEFAULT_TWEET: &str = "🎬 New video just dropped! {url}";
pub const REQUIRED: [&str; 7] = ["title", "titles", "description", "tweetTemplate", "recommendations", "timestamps", "resources"];
pub const THUMBS: [&str; 3] = ["thumbnail.png", "thumbnail.jpg", "thumbnail.jpeg"];
const IMAGES: [&str; 5] = [".png", ".jpg", ".jpeg", ".webp", ".svg"];
const SECTIONS: [&str; 2] = ["Hook", "Outline"];

#[derive(Clone, Default, Debug)]
pub struct Project {
    pub name: String, pub path: PathBuf, pub scripts: Vec<PathBuf>, pub outline: Option<PathBuf>, pub outline_missing: Vec<&'static str>, pub cta: bool,
    pub raws: Vec<PathBuf>, pub last: Option<PathBuf>, pub metadata: Option<PathBuf>, pub missing: Vec<&'static str>, pub blank: Vec<String>, pub broken: Option<String>,
    pub thumbs: Vec<PathBuf>, pub yt: Option<String>, pub title: Option<String>, pub reviewed: bool, pub scheduled: Option<String>, pub uploaded: Option<String>,
    pub broll_made: bool, pub broll_started: bool, pub broll_skipped: bool, pub check: Value, pub check_skipped: Option<String>, pub planned: bool, pub built: usize, pub stage: u8, pub stage_name: &'static str, pub next: String,
}
impl Project {
    pub fn has_outline(&self) -> bool { self.outline.is_some() && self.outline_missing.is_empty() && self.cta }
    pub fn has_metadata(&self) -> bool { self.metadata.is_some() && self.broken.is_none() && self.missing.is_empty() && self.blank.is_empty() }
    pub fn has_title(&self) -> bool { self.title.as_ref().is_some_and(|t| !t.trim().is_empty()) }
    pub fn recorded(&self) -> bool { !self.raws.is_empty() || self.last.is_some() }
    /// Recorded and not edited yet, whatever its stage.
    pub fn edit_due(&self) -> bool { !self.raws.is_empty() && self.last.is_none() && self.yt.is_none() }
    /// Edited, without B-roll, and not marked to go without, whatever its stage.
    pub fn broll_due(&self) -> bool { self.last.is_some() && !self.broll_made && !self.broll_skipped && self.yt.is_none() }
    /// raw.mp4, or whatever the recording is called.
    pub fn raw(&self) -> Option<&PathBuf> { self.raws.iter().find(|f| name(f) == "raw.mp4").or(self.raws.first()) }
    pub fn json(&self) -> Value {
        let names = |v: &[PathBuf]| v.iter().map(|f| name(f)).collect::<Vec<_>>();
        json!({"name": self.name, "path": self.path, "stage_num": self.stage, "stage_name": self.stage_name, "next_step": self.next, "has_script": !self.scripts.is_empty(), "script_files": names(&self.scripts),
            "has_outline": self.has_outline(), "outline_missing_sections": self.outline_missing, "outline_has_cta": self.cta, "raw_files": names(&self.raws), "final_file": self.last.as_ref().map(|f| name(f)), "broll_made": self.broll_made, "broll_started": self.broll_started, "broll_skipped": self.broll_skipped,
            "has_metadata": self.has_metadata(), "metadata_missing_keys": self.missing, "metadata_blank_resources": self.blank, "metadata_error": self.broken, "title": self.title, "title_reviewed": self.reviewed,
            "thumbnails": names(&self.thumbs), "yt_url": self.yt, "scheduled_date": self.scheduled, "uploaded_date": self.uploaded, "performance_check": self.check, "performance_check_skipped": self.check_skipped,
            "shorts_planned": self.planned, "shorts_built": self.built})
    }
}

/// metadata.json as the upload reads it: missing or empty values take their default.
pub struct Meta { pub title: String, pub description: String, pub tweet: String, pub chapters: Value, pub watch: Value, pub url: String, pub publish: Option<String>, pub uploaded: Option<String> }
pub fn meta(d: &Value) -> Meta {
    let v = |a: &str, b: &str| { let x = d.get(a).unwrap_or(&d[b]); if x.is_null() || x == "" { Value::Null } else { x.clone() } };
    let list = |x: Value| if x.is_array() || !full(&x) { if x.is_array() { x } else { json!([]) } } else { json!([x]) }; let some = |x: Value| Some(text(&x).trim().to_string()).filter(|s| !s.is_empty()); let tweet = text(&v("tweetTemplate", "tweet_template"));
    Meta { title: text(&d["title"]), description: text(&d["description"]), tweet: if tweet.is_empty() { DEFAULT_TWEET.into() } else { tweet }, chapters: list(d["timestamps"].clone()), watch: list(d["recommendations"].clone()), url: text(&d["url"]).trim().into(), publish: some(v("publishDate", "publish_date")), uploaded: some(v("uploadedDate", "uploaded_date")) }
}

pub fn video_id(url: &str) -> Option<String> { let u = url.trim(); if u.len() == 11 && u.bytes().all(|b| b.is_ascii_alphanumeric() || b"_-".contains(&b)) { return Some(u.into()) }
    for m in re!(r"(?:[?&]v=|/v/|/video/|embed/|shorts/|live/|youtu\.be/|/e/)([a-zA-Z0-9_-]{11})").captures_iter(u) { let m = m.get(1)?; if !u[m.end()..].starts_with(|c: char| c.is_ascii_alphanumeric() || c == '_' || c == '-') { return Some(m.as_str().into()) } } None }
fn is_youtube(url: &str) -> bool { let u = url.trim(); let Some((scheme, rest)) = u.split_once("://") else { return false }; let host = rest.split(['/', '?', '#']).next().unwrap_or("").rsplit('@').next().unwrap_or("").split(':').next().unwrap_or("").to_lowercase();
    ["http", "https"].contains(&scheme.to_lowercase().as_str()) && ["youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be", "www.youtu.be"].contains(&host.as_str()) && video_id(url).is_some() }

pub fn local(t: NaiveDateTime) -> DateTime<FixedOffset> { match Local.from_local_datetime(&t) { LocalResult::Single(x) | LocalResult::Ambiguous(x, _) => x, LocalResult::None => Local.from_local_datetime(&(t - chrono::TimeDelta::hours(1))).earliest().unwrap_or_else(|| Local.from_utc_datetime(&t)) + chrono::TimeDelta::hours(1) }.fixed_offset() }
/// A date with or without a time and an offset. A date alone is its start; without an offset it's local time.
pub fn moment(s: &str) -> Option<DateTime<FixedOffset>> {
    let m = re!(r"^(\d{4})-?(\d{2})-?(\d{2})(?:.(\d{2})(?::?(\d{2})(?::?(\d{2})(?:[.,](\d+))?)?)?(Z|[+-]\d{2}(?::?\d{2})?)?)?$").captures(s)?; let n = |i: usize| m.get(i).map_or(0, |x| x.as_str().parse::<u32>().unwrap_or(99));
    let frac = m.get(7).map_or(0, |f| format!("{:0<6}", cut(f.as_str(), 6)).parse::<u32>().unwrap_or(0)); let t = NaiveDateTime::new(NaiveDate::from_ymd_opt(n(1) as i32, n(2), n(3))?, NaiveTime::from_hms_micro_opt(n(4), n(5), n(6), frac)?);
    match m.get(8).map(|z| z.as_str()) { None => Some(local(t)), Some("Z") => FixedOffset::east_opt(0)?.from_local_datetime(&t).single(), Some(z) => { let d: String = z[1..].replace(':', ""); let mins = d[..2].parse::<i32>().ok()? * 60 + d.get(2..4).map_or(0, |x| x.parse().unwrap_or(0)); FixedOffset::east_opt(mins * if z.starts_with('-') { -60 } else { 60 })?.from_local_datetime(&t).single() } }
}
/// When a publishDate goes public: 22:30 on a date without a time.
pub fn publish_date(s: &str) -> Option<DateTime<FixedOffset>> { let s = s.trim(); let t = moment(s)?; if s.chars().count() <= 10 { Some(local(t.date_naive().and_hms_opt(22, 30, 0)?)) } else { Some(t) } }
/// The later of the date it was set to and the day it was uploaded.
pub fn goes_public(p: &Project) -> Option<DateTime<FixedOffset>> { let day = |s: &str| NaiveDate::parse_from_str(&cut(s.trim(), 10), "%Y-%m-%d").ok()?.and_hms_opt(0, 0, 0).map(local); [p.scheduled.as_deref().and_then(publish_date), p.uploaded.as_deref().and_then(day)].into_iter().flatten().max() }
pub fn minute(t: DateTime<FixedOffset>) -> String { t.format("%Y-%m-%dT%H:%M%:z").to_string() }

fn outline_gaps(t: &str) -> Vec<&'static str> {
    let mut has = [false; 2]; let mut at = None;
    for l in lines(t) { if let Some(i) = l.strip_prefix("# ").and_then(|h| SECTIONS.iter().position(|s| s.eq_ignore_ascii_case(h.trim()))) { at = Some(i) } else if let Some(i) = at && !l.chars().all(|c| "-*_".contains(c) || c.is_whitespace()) { has[i] = true } }
    (0..2).filter(|i| !has[*i]).map(|i| SECTIONS[i]).collect()
}
pub fn blank_links(v: &Value) -> Vec<String> { v.as_array().map_or(vec![], |a| a.iter().filter(|r| r.is_object() && !(full(&r["url"]) && !text(&r["url"]).trim().is_empty())).map(|r| if full(&r["key"]) { text(&r["key"]).trim().to_string() } else { "(unnamed)".into() }).collect()) }
fn filled(k: &str, v: &Value) -> bool { match v { _ if k == "resources" => v.is_array(), Value::String(s) => { let s = s.trim(); !s.is_empty() && !(k == "tweetTemplate" && s == DEFAULT_TWEET) } v => full(v) } }
pub fn is_thumb(n: &str) -> bool { let (stem, end) = split(n); IMAGES.contains(&end.to_lowercase().as_str()) && stem.to_lowercase().starts_with("thumbnail") }
fn describe_check(c: &Value) -> String {
    let pct = |v: &Value| v.as_f64().map_or("?".into(), |x| format!("{x:.2}%")); let long = |v: &Value| v.as_f64().map_or("?".into(), |x| { let s = (x / 1000.).round_ties_even() as i64; format!("{}:{:02}", s / 60, s % 60) }); let (v, u) = (&c["video"], &c["channel_28d"]);
    format!("CTR {} in its first {} days {} channel's 28-day {} (avg view {} since publish vs channel's {})", pct(&v["ctr"]), c.get("window_days").map_or("?".into(), |d| if d.is_null() { "None".into() } else { text(d) }), if full(&c["needs_repackaging"]) { "<" } else { "≥" }, pct(&u["ctr"]), long(&v["avg_view_duration_since_publish_ms"]), long(&u["avg_view_duration_ms"]))
}
fn repackaged(r: &Value) -> String { let c: Vec<&str> = [("title", "title_changed"), ("thumbnail", "thumbnail_changed")].iter().filter(|x| full(&r[x.1])).map(|x| x.0).collect(); if c.is_empty() { "changed".into() } else { format!("new {}", c.join(" & ")) } }

pub fn analyze(dir: &Path) -> Project {
    let mut p = Project { name: name(dir), path: dir.into(), reviewed: true, stage: 1, stage_name: "New", ..Default::default() };
    let mut broll = None; let at = |f: &PathBuf| fs::metadata(f).and_then(|m| m.modified()).ok();
    for f in fs::read_dir(dir).into_iter().flatten().flatten() {
        let (f, n) = (f.path(), f.file_name().to_string_lossy().into_owned()); let low = n.to_lowercase(); let (stem, end) = split(&low);
        if f.is_dir() { if n == "shorts" { p.planned = f.join("plan.json").is_file(); p.built = listed(&f).iter().filter(|d| d.is_dir()).count() } if n == "broll" { broll = Some(f) } continue }
        if stem == "final" && VIDEOS.contains(&end) { p.last = Some(f) }
        else if stem == "final-face" && VIDEOS.contains(&end) { p.broll_made = true } // broll_kit/render.sh keeps the face-only video there when it delivers
        else if low == "metadata.json" {
            let read = fs::read(&f).map_err(|e| e.to_string()).and_then(|b| serde_json::from_slice::<Value>(&b).map_err(|e| e.to_string())); let d = match read { Ok(d) => d, Err(e) => { p.broken = Some(format!("not valid JSON: {e}")); Value::Null } };
            if d.is_object() { p.broll_skipped = full(&d["brollSkipped"]);
                p.missing = REQUIRED.into_iter().filter(|k| !filled(k, &d[*k])).collect(); p.blank = blank_links(&d["resources"]); let m = meta(&d);
                p.title = Some(m.title).filter(|t| !t.is_empty()); p.reviewed = d["titleReviewed"] != false; p.yt = Some(m.url).filter(|u| is_youtube(u)); p.scheduled = m.publish; p.uploaded = m.uploaded;
                if d["performanceCheck"].is_object() { p.check = d["performanceCheck"].clone() } if d["performanceCheckSkipped"].is_object() { let r = &d["performanceCheckSkipped"]["reason"]; p.check_skipped = Some(if full(r) { text(r) } else { "can't be checked".into() }) }
            } else { p.missing = REQUIRED.to_vec(); if p.broken.is_none() && !d.is_null() { p.broken = Some("not a JSON object".into()) } }
            p.metadata = Some(f)
        } else if low == "outline.md" { let t = read_text(&f); p.outline_missing = outline_gaps(&t); p.cta = re!(r"(?i)\[\s*LIKE\s*/\s*SUBSCRIBE\s*\]").is_match(&t); p.outline = Some(f) }
        else if [".excalidraw", ".excalidraw.json", ".excalidraw.svg"].iter().any(|e| low.ends_with(e)) { p.scripts.push(f) }
        else if is_thumb(&n) { p.thumbs.push(f) }
        else if VIDEOS.contains(&end) && stem == "raw" { p.raws.push(f) }
    }
    p.broll_started = broll.is_some_and(|b| p.last.as_ref().is_none_or(|l| at(&b) >= at(l))); // older than final.mp4, it belongs to a cut that was replaced
    decide(&mut p); p
}
/// A stage never claims something that isn't there: nothing is past Needs Thumbnail without a thumbnail, or Reviewed without a title.
/// What can be done meanwhile goes by the files: edit_due and broll_due.
fn decide(p: &mut Project) {
    let ready = p.last.is_some() && p.has_metadata() && !p.thumbs.is_empty(); let c = &p.check;
    let title = |s: String| if p.reviewed { s } else { s + " AND approve a title (`phantom meta approve-title`)" };
    let (stage, words, mut next) = if p.yt.is_some() && full(&c["needs_repackaging"]) && !full(&c["repackaged"]) && !full(&c["repackagingSkipped"]) { (10, "Needs Repackaging", format!("Rework the title & thumbnail (or `phantom meta skip-repackage`): {}", describe_check(c))) }
    else if p.yt.is_some() && p.built == 0 { (11, "Repurpose", if p.planned { "Clips are ranked: set Decision = Selected in the Short Videos sheet, then run /repurpose-shorts again to render them" } else { "Turn it into Shorts: run /repurpose-shorts on this project" }.into()) }
    else if p.yt.is_some() {
        let date = p.scheduled.as_deref().or(p.uploaded.as_deref()).map_or(String::new(), |d| if cut(d.trim(), 10) > Local::now().format("%Y-%m-%d").to_string() { format!(" (Scheduled to go public: {d})") } else { format!(" (Published: {d})") });
        let check = if full(&c["repackaged"]) { format!(" Repackaged ({}) after a below-average performance check: {}", repackaged(&c["repackaged"]), describe_check(c)) } else if full(&c["repackagingSkipped"]) { format!(" Repackaging skipped after a below-average performance check: {}", describe_check(c)) } else if full(c) { format!(" Performance check passed: {}", describe_check(c)) } else if let Some(s) = &p.check_skipped { format!(" Performance check skipped: {s}") } else { " Performance check runs 48h after publish.".into() };
        (9, "Uploaded", format!("Video uploaded to YouTube{date}! All pipeline stages complete! 🚀 {} Short(s) built.{check}", p.built))
    }
    else if p.thumbs.is_empty() && (p.has_outline() || p.recorded()) {
        let mut t = vec![format!("Design the thumbnail (e.g. thumbnail.png){}", if p.recorded() { "" } else { " before recording" })];
        if p.edit_due() { t.push(PROCESS.into()) } else if p.recorded() { if p.broll_due() { t.push(broll(p)) } if !p.has_metadata() { t.push(todo(p)) } }
        (2, "Needs Thumbnail", title(t.join(" AND ")))
    }
    else if p.broll_due() { (5, "B-roll", broll(p)) }
    else if p.last.is_some() && !p.has_title() { (5, "B-roll", todo(p)) }
    else if ready && let Some(d) = &p.scheduled { (8, "Scheduled", title(format!("Upload video to YouTube (`phantom publish yt`); it goes public on {d} 🚀"))) }
    else if ready { (7, "Ready to Schedule", title("Upload video to YouTube (`phantom publish yt`) or set publishDate in metadata.json".into())) }
    else if p.last.is_some() { (6, "Reviewed", todo(p)) }
    else if !p.raws.is_empty() { (4, "Recorded", PROCESS.into()) }
    else if p.has_outline() { (3, "Needs Recording", "Record the video so it delivers on the thumbnail, and save it here as raw.mp4".into()) }
    else {
        let mut t = vec![]; if p.outline.is_none() { t.push(format!("write outline.md with # Hook & # Outline sections and a {MARKER} marker")) } else {
            if !p.outline_missing.is_empty() { t.push(format!("fill in the {} section(s) of outline.md", p.outline_missing.iter().map(|s| format!("# {s}")).collect::<Vec<_>>().join(" & "))) }
            if !p.cta { t.push(format!("add a {MARKER} marker to outline.md where the viewer should be asked to engage")) } }
        (1, "New", format!("Script the video ({})", t.join("; ")))
    };
    if stage <= 6 && let Some(d) = &p.scheduled { next += &format!(" (scheduled to go public on {d})") }
    (p.stage, p.stage_name, p.next) = (stage, words, next)
}
const PROCESS: &str = "Process video using Phantom (`phantom projects process`)";
fn broll(p: &Project) -> String { format!("{} (or `phantom projects skip-broll`)", if p.broll_started { "Finish the B-roll (broll/ is there, not rendered yet)" } else { "Make the B-roll: run /excalidraw-broll on this project" }) }
fn todo(p: &Project) -> String {
    if p.metadata.is_none() { return format!("Create metadata.json file ({})", REQUIRED.join(", ")) } if let Some(e) = &p.broken { return format!("Fix metadata.json ({e})") }
    let mut t = vec![]; if !p.missing.is_empty() { t.push(format!("Fill in metadata.json ({})", p.missing.join(", "))) } if !p.blank.is_empty() { t.push(format!("Fill in the resource URLs in metadata.json ({})", p.blank.join(", "))) } t.join(" AND ")
}
/// What needs him first comes first.
pub fn order(p: &Project) -> (usize, String) { ([1, 2, 3, 4, 5, 6, 10, 7, 8, 11, 9].iter().position(|s| *s == p.stage).unwrap_or(99), p.name.to_lowercase()) }
