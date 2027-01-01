//! The app's fast local copy of the 'Ideas' and 'Short Videos' tabs.
//!
//! The sheet stays the shared store. An edit shows at once: it's kept in a queue on disk, laid over the copy, and written
//! to the sheet a moment later by a short-lived worker (app/sheets_worker.py), which finds the row by its key. Approving or
//! rejecting a Short is different: `phantom shorts status` does it, since that also checks the render and cleans up Drive.
use super::{e, jobs, library, project::FACE, util::*};
use crate::{json::J, re};
use serde_json::{Value, json};
use sha1::{Digest, Sha1};
use std::{collections::{HashMap, HashSet}, fs, os::unix::fs::MetadataExt, path::{Path, PathBuf}, sync::{Condvar, Mutex}, time::{Duration, Instant}};

const RETRY: [u64; 4] = [30, 60, 300, 600];
const MAX_TRIES: i64 = 5; // for one edit the sheet accepts but that doesn't show up afterwards
const MINE: &str = "My idea"; // the source type of an idea he typed in himself
const NEW: &str = "new row"; // the field of a waiting edit that adds its row

pub fn idea_id(idea: &str, source: &str) -> String { hex(&Sha1::digest(format!("{}\n{}", idea.trim(), source.trim())))[..16].into() }
fn number(v: &Value) -> Value { match v { Value::Number(n) => n.as_f64(), Value::String(s) => s.trim().parse::<f64>().ok(), _ => None }.map_or(Value::Null, |n| if n.fract() == 0. && n.abs() < 1e15 { json!(n as i64) } else { json!(n) }) }
/// An idea's words alone, to tell whether it's there already. Same rule as normalize_idea_text (ideas/export_ideas_to_sheet.py).
fn bare(t: &str) -> String { t.to_lowercase().split(|c: char| !c.is_alphanumeric()).filter(|w| !w.is_empty()).collect::<Vec<_>>().join(" ") }
/// What he typed, without what a cell or a terminal can't take.
fn typed(v: &Value, what: &str, most: usize) -> Res<String> {
    let Some(t) = v.as_str().or(v.is_null().then_some("")) else { return no(format!("{what} must be text.")) }; let t = t.replace("\r\n", "\n").replace(|c: char| c.is_control() && c != '\n' && c != '\t', ""); let t = t.trim(); let n = t.chars().count();
    if n > most { return no(format!("{what} has {n} characters. {most} is the most.")) } Ok(t.into())
}
/// "00:05.0-00:12.5, 01:00.0-01:20.0" as [{"start","end"}] in seconds.
fn segments(t: &str) -> Vec<Value> { t.split(',').filter_map(|p| { let (a, b) = p.trim().split_once('-')?; if b.is_empty() { return None } Some(json!({"start": parse_time(a)?, "end": parse_time(b)?})) }).collect() }

#[derive(Default)] struct State { shorts: Vec<Value>, ideas: Vec<Value>, synced: Option<String>, error: Option<String>, failing: Option<String>, problems: serde_json::Map<String, Value>, queue: Vec<Value>, failures: usize, edits: u64, verdicts: u64 }
impl State { fn rows(&mut self, tab: &str) -> &mut Vec<Value> { if tab == "shorts" { &mut self.shorts } else { &mut self.ideas } } }
pub struct Sheets { cache: PathBuf, file: PathBuf, s: Mutex<State>, trip: Mutex<()>, due: Mutex<(Option<Instant>, bool)>, bell: Condvar }

fn matches(edit: &Value, row: &Value) -> bool { edit["key"].as_object().is_some_and(|k| k.iter().all(|(k, v)| row.s(k).trim() == v.text())) }
impl Sheets {
    pub fn new(cache: PathBuf, file: PathBuf) -> Self {
        let c = read_cache(&cache); let rows = |k: &str| c.a(k).to_vec(); let q = read_cache(&file);
        let s = State { shorts: rows("shorts"), ideas: rows("ideas"), synced: c["synced_at"].as_str().map(Into::into), problems: c["problems"].as_object().cloned().unwrap_or_default(), queue: q.a("edits").to_vec(), ..Default::default() };
        Sheets { cache, file, s: Mutex::new(s), trip: Default::default(), due: Default::default(), bell: Condvar::new() }
    }
    // ── Reading ───────────────────────────────────────────────────────────
    /// The copy with the waiting edits laid over it.
    fn rows(&self, tab: &str) -> Vec<Value> { let mut s = lock(&self.s); let edits: Vec<Value> = s.queue.iter().filter(|q| q["tab"] == tab).cloned().collect(); let mut rows = s.rows(tab).clone(); drop(s); for q in &edits { if q["field"] == NEW { if !rows.iter().any(|r| matches(q, r)) { rows.push(json!({"idea": q["key"]["idea"], "source": q["key"]["source"], "source type": q["value"]})) } continue } for r in rows.iter_mut().filter(|r| matches(q, r)) { r[q.s("field")] = q["value"].clone() } } rows }
    fn envelope(&self, key: &str, list: Vec<Value>) -> Value { let s = lock(&self.s); json!({key: list, "synced_at": s.synced, "pending_writes": s.queue.len(), "error": s.error}) }
    pub fn synced(&self) -> Option<String> { lock(&self.s).synced.clone() }
    /// (error, since when, waiting edits)
    pub fn trouble(&self) -> (Option<String>, Option<String>, usize) { let s = lock(&self.s); (s.error.clone(), s.failing.clone(), s.queue.len()) }
    pub fn clips(&self) -> Vec<Value> { let problems = lock(&self.s).problems.clone(); let mut v: Vec<Value> = self.rows("shorts").iter().filter(|r| !r.s("project").is_empty() && !r.s("clip id").is_empty()).map(|r| clip(r, &problems)).collect(); v.sort_by(|a, b| { let k = |c: &Value| (c.s("project").to_lowercase(), c["rank"].is_null(), c["rank"].as_f64().unwrap_or(0.)); k(a).partial_cmp(&k(b)).unwrap() }); v }
    pub fn shorts(&self) -> Value { let c = self.clips(); self.envelope("clips", c) }
    /// The same idea can be in the sheet more than once: it's here once, and undecided for as long as one of its rows is. An answer goes to all of them.
    pub fn idea_list(&self) -> Vec<Value> {
        self.rows("ideas").iter().filter(|r| !r.s("idea").trim().is_empty()).map(|r| { let (t, src) = (r.s("idea").trim(), r.s("source").trim()); json!({"id": idea_id(t, src), "idea": t, "source": src, "source_url": re!(r"https?://[^\s)>\]]+").find(src).map(|m| m.as_str()), "source_type": r.s("source type"), "score": number(&r["score"]),
            "formats": r.s("formats").split(',').map(str::trim).filter(|f| !f.is_empty()).collect::<Vec<_>>(), "decision": r.s("decision"), "reason": r.s("reason")}) }).fold((vec![], HashMap::<String, usize>::new()), |(mut list, mut at), i: Value| {
                match at.get(i.s("id")) { Some(&n) => if i.s("decision").is_empty() { list[n] = i }, None => { at.insert(i.s("id").into(), list.len()); list.push(i) } } (list, at) }).0
    }
    pub fn ideas(&self) -> Value { let i = self.idea_list(); self.envelope("ideas", i) }

    // ── Editing ───────────────────────────────────────────────────────────
    pub fn edit_short(&self, project: &str, id: &str, c: &Value) -> Res<()> {
        let Some(o) = c.as_object().filter(|o| !o.is_empty()) else { return no("Nothing to change.") }; let row = self.rows("shorts").into_iter().find(|r| r["project"] == project && r["clip id"] == id).ok_or(Fail::Gone)?;
        for (k, v) in o { if !["status", "decision", "title", "notes"].contains(&k.as_str()) { return no(format!("{k} can't be changed here.")) } if !v.is_null() && !v.is_string() { return no(format!("{k} must be text.")) } }
        if !["", "Selected", "Discarded"].contains(&c.s("decision")) { return no("Pick or discard, nothing else.") }
        if o.contains_key("status") { if !["Approved", "Rejected"].contains(&c.s("status")) { return no("A Short can only be approved or rejected here.") } if !["Rendered", "Approved", "Rejected"].contains(&row.s("status")) { return no("Only a finished Short that isn't scheduled yet can be approved or rejected.") } }
        { let mut s = lock(&self.s); s.problems.shift_remove(&format!("{project}/{id}")); for (k, v) in o { add(&mut s, "shorts", json!({"project": project, "clip id": id}), k, v.text().trim(), row.s(k)) } } self.edited("shorts"); Ok(())
    }
    pub fn edit_idea(&self, id: &str, c: &Value) -> Res<()> {
        let Some(o) = c.as_object().filter(|o| !o.is_empty() && o.keys().all(|k| k == "decision" || k == "reason")) else { return no("Only the decision and the reason can be changed.") };
        if o.values().any(|v| !v.is_null() && !v.is_string()) { return no("The decision and the reason must be text.") } if !["", "Yes", "No", "Maybe"].contains(&c.s("decision")) { return no("Choose Yes, No or Maybe.") }
        let row = self.rows("ideas").into_iter().filter(|r| idea_id(r.s("idea"), r.s("source")) == id).min_by_key(|r| !r.s("decision").is_empty()).ok_or(Fail::Gone)?; // the one idea_list shows
         { let mut s = lock(&self.s); for (k, v) in o { add(&mut s, "ideas", json!({"idea": row.s("idea").trim(), "source": row.s("source").trim()}), k, v.text().trim(), row.s(k)) } } self.edited("ideas"); Ok(())
    }
    /// An idea of his own: a new row in the sheet, so it's on every machine and goes the same way as the others. The note is its source.
    pub fn add_idea(&self, c: &Value) -> Res<Value> {
        let idea = typed(&c["idea"], "The idea", 2000)?; let note = typed(&c["note"], "The note", 5000)?; if bare(&idea).is_empty() { return no("Write the idea first.") } if !["", "Yes", "No", "Maybe"].contains(&c.s("decision")) { return no("Choose Yes, No or Maybe.") }
        let words = bare(&idea); if self.idea_list().iter().any(|i| bare(i.s("idea")) == words) { return clash("That idea is already in your list.") }
        { let mut s = lock(&self.s); let key = json!({"idea": idea, "source": note}); add(&mut s, "ideas", key.clone(), NEW, MINE, ""); if !c.s("decision").is_empty() { add(&mut s, "ideas", key, "decision", c.s("decision"), "") } } self.edited("ideas");
        let id = idea_id(&idea, &note); self.idea_list().into_iter().find(|i| i["id"] == *id).ok_or(Fail::Gone)
    }
    /// Give an idea of his that isn't in the sheet yet to the other machine, with what was decided on it. `give` gets those edits (none: it's in the sheet) and says
    /// whether they were taken. Nothing is written from here meanwhile, so only one of the two writes them. None: a trip to the sheet is going on right now.
    pub fn hand_new<E>(&self, id: &str, give: impl FnOnce(&[Value]) -> Result<bool, E>) -> Option<Result<bool, E>> {
        let _trip = match self.trip.try_lock() { Ok(t) => t, Err(std::sync::TryLockError::Poisoned(p)) => p.into_inner(), Err(_) => return None }; let of = |q: &&Value| q["tab"] == "ideas" && idea_id(q["key"].s("idea"), q["key"].s("source")) == id;
        let mine: Vec<Value> = { let s = lock(&self.s); if s.queue.iter().filter(of).any(|q| q["field"] == NEW) { s.queue.iter().filter(of).cloned().collect() } else { vec![] } }; let r = give(&mine);
        if matches!(r, Ok(true)) && !mine.is_empty() { lock(&self.s).queue.retain(|q| !mine.iter().any(|m| m["id"] == q["id"])); self.save_queue() } Some(r)
    }
    fn edited(&self, tab: &str) { self.save_queue(); e().publish("change", json!({"what": [tab, "today"]})); self.flush_soon(2) }
    fn save_queue(&self) { let s = lock(&self.s); let _ = write_json(&self.file, &json!({"edits": s.queue}), 2); }
    fn save_cache(&self) { let s = lock(&self.s); let _ = write_json(&self.cache, &json!({"shorts": s.shorts, "ideas": s.ideas, "synced_at": s.synced, "problems": s.problems}), 0); }

    // ── Syncing ───────────────────────────────────────────────────────────
    /// Edits left over from last time go out; one that was with a job is asked for again (it's safe to repeat).
    pub fn start(&'static self) {
        let left = { let mut s = lock(&self.s); for q in s.queue.iter_mut().filter(|q| q["field"] != "status") { q.as_object_mut().map(|o| o.shift_remove("sent")); } !s.queue.is_empty() }; if left { self.flush_soon(2) }
        go("sheets", move || loop { { let mut d = lock(&self.due); loop { if d.1 { return } match d.0 { None => d = self.bell.wait(d).unwrap(), Some(t) if t <= Instant::now() => { d.0 = None; break } Some(t) => d = self.bell.wait_timeout(d, t - Instant::now()).unwrap().0 } } } self.sync() })
    }
    pub fn stop(&self) { lock(&self.due).1 = true; self.bell.notify_all() }
    fn flush_soon(&self, secs: u64) { lock(&self.due).0 = Some(Instant::now() + Duration::from_secs(secs)); self.bell.notify_all() }
    pub fn refresh(&'static self) { go("sheets", move || self.sync()) }
    /// Write the waiting edits and read both tabs again, in one trip.
    fn sync(&self) {
        let trip = lock(&self.trip); self.send_statuses();
        let (edits, seen, verdicts) = { let mut s = lock(&self.s); squash(&mut s.queue); for q in s.queue.iter_mut().filter(|q| q["field"] != "status") { q["sent"] = true.into(); q["asked"] = true.into() } (s.queue.iter().filter(|q| q["field"] != "status").cloned().collect::<Vec<_>>(), s.edits, s.verdicts) };
        let ask = json!({"edits": edits.iter().map(|q| json!({"id": q["id"], "tab": q["tab"], "key": q["key"], "field": q["field"], "value": q["value"], "old": olds(q)})).collect::<Vec<_>>()});
        let reply = match e().ask_sheet(&ask) { Ok(r) if r.s("error").is_empty() && r["shorts"].is_array() && r["ideas"].is_array() => r, Ok(r) => return self.failed(crate::json::or(r.s("error"), "The sheet worker gave no answer.")), Err(x) => return self.failed(if x.is_empty() { "The sheet worker gave no answer." } else { &x }) };
        let ids = |k: &str| reply.a(k).iter().map(|v| v.text().to_string()).collect::<HashSet<_>>(); let (written, missing) = (ids("written"), ids("missing")); let kept: HashMap<&str, &str> = reply.a("kept").iter().map(|k| (k.s("id"), k.s("value"))).collect(); let mine: HashSet<&str> = edits.iter().map(|q| q.s("id")).collect(); let mut lost: Vec<Value> = edits.iter().filter(|q| missing.contains(q.s("id"))).cloned().collect();
        let (changed, waiting) = { let mut s = lock(&self.s);
            for q in s.queue.iter_mut().filter(|q| mine.contains(q.s("id"))) { q.as_object_mut().unwrap().shift_remove("sent"); q["tries"] = (q.i("tries") + 1).into(); if !written.contains(q.s("id")) && !missing.contains(q.s("id")) && !kept.contains_key(q.s("id")) && q.i("tries") >= MAX_TRIES { lost.push(q.clone()) } }
            s.queue.retain(|q| !written.contains(q.s("id")) && !kept.contains_key(q.s("id")) && !lost.iter().any(|l| l["id"] == q["id"])); let mut differs = !edits.is_empty() || s.error.is_some();
            if verdicts == s.verdicts { differs |= s.shorts != reply.a("shorts"); s.shorts = reply.a("shorts").to_vec() } // an approval that landed during this trip may be missing from what it read
            differs |= s.ideas != reply.a("ideas"); s.ideas = reply.a("ideas").to_vec(); s.synced = Some(now()); s.error = None; s.failing = None; s.failures = 0; (differs, s.queue.iter().any(|q| q["field"] != "status") || s.edits != seen) };
        self.save_queue(); self.save_cache(); drop(trip);
        for q in lost { let idea = q["tab"] == "ideas"; if q["field"] == NEW { e().notify.toast("Idea not saved", &format!("The sheet didn't take it: {}", cut(q["key"].s("idea"), 200)), Some("/ideas"), "error"); continue } let what = q["key"].as_object().and_then(|k| k.values().next()).map_or(String::new(), |v| cut(v.text(), 80)); e().notify.toast("Change not saved", &format!("That {} is no longer in the sheet: {what}", if idea { "idea" } else { "Short" }), Some(if idea { "/ideas" } else { "/shorts/pick" }), "warning") }
        for q in edits.iter().filter(|q| kept.contains_key(q.s("id"))) { let idea = q["tab"] == "ideas"; let what = if idea { q["key"].s("idea").to_string() } else { reply.a("shorts").iter().find(|r| matches(q, r)).map_or(String::new(), |r| r.s("title").into()) }; let said = |t: &str| if t.is_empty() { "empty".to_string() } else { format!("\"{}\"", cut(t, 80)) };
            e().notify.send(&format!("kept:{}", q.s("id")), "Changed somewhere else too", &format!("The {} of \"{}\" stays {}, as it's in the sheet now. Yours was {}.", q.s("field"), cut(&what, 80), said(kept[q.s("id")]), said(q.s("value"))), Some(if idea { "/ideas" } else { "/shorts/pick" }), "warning") }
        if changed { e().publish("change", json!({"what": ["shorts", "ideas", "today"]})) } if waiting { self.flush_soon(2) }
    }
    fn failed(&self, error: &str) {
        let (first, wait) = { let mut s = lock(&self.s); for q in s.queue.iter_mut().filter(|q| q["field"] != "status") { q.as_object_mut().map(|o| o.shift_remove("sent")); } let first = s.error.is_none(); s.error = Some(plain_error(error)); if s.failing.is_none() { s.failing = Some(now()) } let d = RETRY[s.failures.min(RETRY.len() - 1)]; s.failures += 1; (first, if s.queue.is_empty() { None } else { Some(d) }) };
        self.save_queue(); if first { e().publish("change", json!({"what": ["shorts", "ideas", "today"]})) } if let Some(d) = wait { self.flush_soon(d) }
    }

    // ── Approve and reject ────────────────────────────────────────────────
    /// One job per project for the approvals waiting. A project whose job still runs waits its turn.
    fn send_statuses(&self) {
        let mut groups: Vec<(String, Vec<String>, Vec<String>)> = vec![];
        { let mut s = lock(&self.s); let busy: HashSet<String> = s.queue.iter().filter(|q| q["field"] == "status" && q.b("sent")).map(|q| q["key"].s("project").into()).collect();
          for q in s.queue.iter_mut().filter(|q| q["field"] == "status" && !q.b("sent")) { let p = q["key"].s("project").to_string(); if busy.contains(&p) { continue } q["sent"] = true.into(); let i = groups.iter().position(|g| g.0 == p).unwrap_or_else(|| { groups.push((p, vec![], vec![])); groups.len() - 1 }); if q["value"] == "Approved" { &mut groups[i].1 } else { &mut groups[i].2 }.push(q["key"].s("clip id").into()) } }
        self.save_queue(); for (p, yes, not) in groups { e().set_short_status(&p, yes, not) }
    }
    /// The job ended: keep what it changed, put back what it refused, and say why.
    pub fn status_done(&self, project: &str, clips: &[Value], ok: bool, output: &str, error: &str) {
        let refused = refusals(output); let mut told = vec![];
        { let mut s = lock(&self.s); let mine: Vec<Value> = s.queue.iter().filter(|q| q["field"] == "status" && q.b("sent") && q["key"]["project"] == project && clips.contains(&q["key"]["clip id"])).cloned().collect();
          for q in mine { let c = q["key"].s("clip id"); s.queue.retain(|x| x["id"] != q["id"]); let newer = s.queue.iter().any(|x| x["key"] == q["key"] && x["field"] == "status");
            if ok && !refused.contains_key(c) { for r in s.shorts.iter_mut().filter(|r| matches(&q, r)) { r["status"] = q["value"].clone() } } else if !newer { let why = [refused.get(c).map_or("", |x| x), error, "It could not be saved."].into_iter().find(|t| !t.is_empty()).unwrap().to_string(); s.problems.insert(format!("{project}/{c}"), why.clone().into()); told.push((c.to_string(), q.s("value").to_string(), why)) } }
          s.edits += 1; s.verdicts += 1 }
        self.save_queue(); self.save_cache(); e().publish("change", json!({"what": ["shorts", "today"]}));
        if !told.is_empty() { let all = self.clips(); for (c, v, why) in told { let t = all.iter().find(|x| x["project"] == project && x["id"] == *c).map_or(c.clone(), |x| x.s("title").into()); e().notify.toast(&format!("Not {}: {t}", v.to_lowercase()), &why, Some(&format!("/shorts/approve/{}", quote(&c, "/"))), "error") } }
        self.flush_soon(2)
    }
    /// After a restart: approvals whose job no longer exists are sent again.
    pub fn status_jobs_lost(&self, alive: &HashSet<String>) { for q in lock(&self.s).queue.iter_mut().filter(|q| q["field"] == "status" && q.b("sent")) { if !alive.contains(q["key"].s("project")) { q.as_object_mut().unwrap().shift_remove("sent"); } } }
}
/// Queue one cell. A newer edit of the same cell replaces one that hasn't left yet.
fn add(s: &mut State, tab: &str, key: Value, field: &str, value: &str, old: &str) { s.queue.push(json!({"id": random(16), "tab": tab, "key": key, "field": field, "value": value, "old": [old], "tries": 0})); squash(&mut s.queue); s.edits += 1 }
/// What the sheet may hold for an edit to still go in: what he saw when he made it, and what an earlier edit may have written there already.
fn olds(q: &Value) -> Vec<Value> { match &q["old"] { Value::Array(a) => a.clone(), Value::Null => vec![], v => vec![v.clone()] } }
/// Of several edits of one cell only the last goes out. It takes over what the sheet held before the first.
fn squash(queue: &mut Vec<Value>) {
    let mut out: Vec<Value> = vec![]; for mut q in std::mem::take(queue) { if let Some(i) = out.iter().position(|o| !o.b("sent") && ["tab", "key", "field"].iter().all(|k| o[*k] == q[*k])) { let was = out.remove(i); let mut old = olds(&was); if was.b("asked") { old.push(was["value"].clone()) } q["old"] = old.into() } out.push(q) } *queue = out
}
fn media(project: &str, p: &Path) -> Value { let Some(m) = fs::metadata(p).ok().filter(|m| m.is_file()) else { return Value::Null }; let Ok(rel) = p.strip_prefix(e().projects.join(project)) else { return Value::Null }; format!("{}?v={}", library::media_url(project, &rel.to_string_lossy()), m.mtime()).into() }
/// The video picks are cut from. final.mp4's B-roll is made for a wide picture, so the face-only video comes first: the same cut, on the same clock. Without one, final.mp4 is all face.
pub fn pick_from(dir: &Path) -> Option<PathBuf> { [FACE, "final.mp4"].iter().map(|f| dir.join(f)).find(|f| f.is_file()) }
fn clip(r: &Value, problems: &serde_json::Map<String, Value>) -> Value {
    let (p, id) = (r.s("project"), r.s("clip id")); let safe = !p.contains('/') && !p.starts_with('.') && id.chars().all(|c| c.is_alphanumeric() || c == '_' || c == '-'); let dir = e().projects.join(p);
    let short = if safe { listed(&dir.join("shorts")).into_iter().find(|f| name(f).starts_with(&format!("{id}-"))).map_or(Value::Null, |f| media(p, &f.join("short.mp4"))) } else { Value::Null };
    let from = pick_from(&dir); let source = from.as_ref().map_or(Value::Null, |f| media(p, f)); let parts = segments(r.s("source times")); let cut = from.and_then(|f| e().previews.pick(p, id, &f, &parts.iter().map(|s| (s.f("start").unwrap_or(0.), s.f("end").unwrap_or(0.))).collect::<Vec<_>>()));
    json!({"id": id, "project": p, "rank": number(&r["rank"]), "score": number(&r["score"]), "verdict": r.s("verdict"), "duration": number(&r["duration (s)"]), "decision": r.s("decision"), "status": r.s("status"), "title": r.s("title"), "hook_line": r.s("hook line"),
        "scores": {"hook": number(&r["hook"]), "alone": number(&r["alone"]), "payoff": number(&r["payoff"]), "pull": number(&r["pull"])}, "idea": r.s("idea"), "reason": r.s("reason"), "transcript": r.s("transcript"), "source_times": r.s("source times"), "broll": r.s("b-roll"), "long_url": r.s("long video url"),
        "posted_urls": re!(r"https?://[^\s,]+").find_iter(r.s("posted urls")).map(|m| m.as_str()).collect::<Vec<_>>(), "publish_date": r.s("publish date"), "notes": r.s("notes"), "media": short, "preview": cut, "source_media": source, "segments": parts, "problem": problems.get(&format!("{p}/{id}"))})
}
/// {clip: why} from the "❌ <clip> not approved: ..." and "not rejected: ..." blocks of `phantom shorts status`.
fn refusals(output: &str) -> HashMap<String, String> {
    let mut out: HashMap<String, String> = HashMap::new(); let mut at: Option<String> = None; let text = jobs::plain(output);
    for l in lines(&text) { if let Some(m) = re!(r"^❌ (\S+)\s+not (?:approved|rejected)").captures(l) { out.insert(m[1].into(), String::new()); at = Some(m[1].into()) } else if let Some(c) = at.as_ref().filter(|_| l.starts_with("     ") && !l.trim().is_empty()) { let why = re!(r"\s*\[[^\]]*\]$").replace(l.trim(), "").into_owned(); let o = out.get_mut(c).unwrap(); *o = if o.is_empty() { why } else { format!("{o}; {why}") } } else { at = None } }
    for v in out.values_mut() { if v.is_empty() { *v = "The video check found a problem.".into() } } out
}
fn plain_error(t: &str) -> String {
    if re!(r"(?i)timed? ?out").is_match(t) { "Google Sheets took too long to answer.".into() } else if re!(r"(?i)resolve|connection|unreachable|network|getaddrinfo").is_match(t) { "No connection to Google Sheets.".into() }
    else if t.contains("missing") && (t.contains("Spreadsheet") || t.contains("Google Service Account")) { "Google Sheets isn't set up on this computer.".into() } else if re!(r"(?i)\b(403|401)\b|permission|invalid_grant").is_match(t) { "Google Sheets refused access.".into() } else { format!("Google Sheets gave an error: {}", cut(t, 160)) }
}
#[cfg(test)] mod tests { use super::*;
    #[test] fn small() { assert_eq!(number(&json!("9")), json!(9)); assert_eq!(number(&json!("41.5")), json!(41.5)); assert_eq!(number(&json!("")), Value::Null); assert_eq!(segments("00:05.0-00:12.5, x"), vec![json!({"start": 5., "end": 12.5})]);
        assert_eq!(refusals("❌ b1   not approved: x\n     black: 1.2 s [B3]\n     loud\nb2 ok")["b1"], "black: 1.2 s; loud"); assert_eq!(refusals("❌ b3   not rejected: it's already on YouTube:\n     Unschedule it first\n")["b3"], "Unschedule it first"); assert_eq!(plain_error("HttpError 403"), "Google Sheets refused access."); assert_eq!(idea_id(" a ", "b"), idea_id("a", "b "));
        let mut q = vec![json!({"tab": "ideas", "key": 1, "field": "f", "value": "b", "old": ["a"]}), json!({"tab": "ideas", "key": 1, "field": "f", "value": "c", "old": ["b"]})]; squash(&mut q); assert_eq!((q.len(), &q[0]["value"], &q[0]["old"]), (1, &json!("c"), &json!(["a"])));
        q[0]["asked"] = true.into(); q.push(json!({"tab": "ideas", "key": 1, "field": "f", "value": "d", "old": ["c"]})); squash(&mut q); assert_eq!((q.len(), &q[0]["old"]), (1, &json!(["a", "c"])));
        assert_eq!(bare(" What's  THIS? "), bare("what s this")); assert_eq!(bare("?! …"), ""); assert_eq!(typed(&json!(" a\r\nb\u{7} "), "It", 3).unwrap(), "a\nb"); assert!(typed(&json!("abcd"), "It", 3).is_err() && typed(&json!(5), "It", 3).is_err()) }
}
