//! The channel's numbers: a local copy of what YouTube Studio says, read by a short-lived worker (app/channel_worker.py).
//! Every part can fail on its own; an old part is kept until a new one arrives.
use super::{e, project::video_id, util::*};
use crate::json::J;
use serde_json::{Value, json};
use std::{collections::HashMap, path::PathBuf, sync::Mutex};

pub struct Channel { cache: PathBuf, pub thumbs: PathBuf, data: Mutex<Value>, trip: Mutex<()> }
impl Channel {
    pub fn new(cache: PathBuf, thumbs: PathBuf) -> Self { let data = Mutex::new(read_cache(&cache)); Channel { cache, thumbs, data, trip: Default::default() } }
    pub fn data(&self) -> Value { lock(&self.data).clone() }
    pub fn refresh(&'static self) { go("channel", move || self.fetch()) }
    fn fetch(&self) {
        let Ok(_one) = self.trip.try_lock() else { return }; // one is already on its way
        let r = e().ask_studio(&self.thumbs).unwrap_or_else(|x| json!({"errors": {"all": if x.is_empty() { "no answer".into() } else { x }}}));
        { let mut d = lock(&self.data); let mut got = false; for k in ["totals", "previous", "daily", "videos", "next_upload", "comments"] { if !r[k].is_null() { d[k] = r[k].clone(); got = true } } if got { d["fetched_at"] = now().into() } d["error"] = if full(&r["errors"]) { plain_error(&r["errors"]).into() } else { Value::Null }; let _ = write_json(&self.cache, &d, 0); }
        e().publish("change", json!({"what": ["channel", "today"]}))
    }
    fn videos(&self, d: &Value) -> Vec<Value> {
        let mine: HashMap<String, (String, Value)> = e().library.projects().into_iter().filter_map(|p| Some((video_id(p.yt.as_deref()?)?, (p.name, p.check)))).collect();
        d.a("videos").iter().map(|v| { let mut v = v.clone(); let id = v.s("video_id").to_string(); let p = mine.get(&id); v["thumb"] = if self.thumbs.join(format!("{id}.jpg")).is_file() { format!("/thumb/_channel/{id}.jpg").into() } else { Value::Null }; v["project"] = json!(p.map(|p| &p.0)); v["check"] = p.map_or(Value::Null, |p| p.1.clone()); v }).collect()
    }
    fn head(&self, d: &Value) -> Value { let or = |k: &str, other: Value| if full(&d[k]) { d[k].clone() } else { other }; json!({"fetched_at": d["fetched_at"], "stale": minutes_since(d["fetched_at"].as_str()) > 360., "error": d["error"], "totals": or("totals", json!({"impressions": null, "ctr": null, "views": null, "avg_view_duration_ms": null, "watch_time_hours": null, "subscribers": null})), "previous": d["previous"]}) }
    pub fn get(&self) -> Value { let d = self.data(); let mut r = self.head(&d); let list = |k: &str| if d[k].is_array() { d[k].clone() } else { json!([]) }; r["daily"] = list("daily"); r["videos"] = self.videos(&d).into(); r["next_upload"] = d["next_upload"].clone(); r["comments"] = list("comments"); r }
    pub fn brief(&self) -> Value {
        let d = self.data(); let mut r = self.head(&d); let a = &d["next_upload"]; r["next_upload"] = if full(a) { json!({"verdict": a["verdict"], "ready_at": a["ready_at"], "suggested_slot": a["suggested_slot"], "checked_at": a["checked_at"], "why": a["why"]}) } else { Value::Null };
        let mut newest = Value::Null; for v in self.videos(&d) { if full(&v["published"]) && (newest.is_null() || v.s("published") > newest.s("published")) { newest = v } } r["newest_video"] = newest; r
    }
    pub fn video(&self, id: &str) -> Option<Value> { lock(&self.data).a("videos").iter().find(|v| v["video_id"] == id).cloned() }
    pub fn fetched_after(&self, t: chrono::DateTime<chrono::FixedOffset>) -> bool { when(lock(&self.data).s("fetched_at")).is_some_and(|f| f > t) }
}
fn plain_error(v: &Value) -> &'static str {
    let t = v.as_object().map_or(String::new(), |o| o.values().map(text).collect::<Vec<_>>().join(" ")).to_lowercase(); let has = |w: &[&str]| w.iter().any(|w| t.contains(w));
    if has(&["login", "session", "cookie", "signed out"]) { "YouTube Studio is signed out. Sign in again to refresh the numbers." } else if has(&["resolve", "connection", "timed out", "timeout", "unreachable"]) { "No connection to YouTube Studio." } else { "YouTube Studio didn't give all the numbers." }
}
