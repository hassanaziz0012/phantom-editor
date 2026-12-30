//! How far the B-roll render of each video is. broll_kit/render.sh runs from a Claude session or a terminal, never as one of the
//! app's jobs, so this reads the file that broll_kit/progress.py keeps up to date beside it (broll/research/progress.json).
use super::{e, project::Project, util::*};
use crate::json::J;
use serde_json::{Value, json};
use std::{collections::HashMap, path::Path, time::Duration};

/// It writes every 3 s. Quiet for longer than this, the render was cut off (power, kill) without a last word.
const QUIET: f64 = 90.;
/// A stopped render is worth a word for this long.
const RECENT: f64 = 48. * 3600.;

/// null, {"state": "running", "share", "left", "text", "test"} or {"state": "failed", "text"}: `text` is the step it is or was at.
pub fn of(p: &Project) -> Value { read(&p.path, p.yt.is_none(), p.last.as_ref().and_then(|f| std::fs::metadata(f).ok()).map_or(0., |m| mtime(&m)), unix()) }
fn read(dir: &Path, unpublished: bool, finished: f64, now: f64) -> Value {
    let f = dir.join("broll/research/progress.json"); let Ok(m) = std::fs::metadata(&f) else { return Value::Null }; if now - mtime(&m) > RECENT { return Value::Null }
    let v = read_cache(&f); let at = v.f("at").unwrap_or(0.); let text = v.s("text");
    if v["state"] == "running" && (now - at).abs() < QUIET { return json!({"state": "running", "share": v.f("share").unwrap_or(0.).clamp(0., 1.), "left": v.f("left"), "text": text, "test": v.b("test")}) }
    // Done says itself through final.mp4. A test never delivers, and a newer final.mp4 means it was settled another way
    if matches!(v.s("state"), "running" | "failed") && !v.b("test") && unpublished && finished < at { json!({"state": "failed", "text": text}) } else { Value::Null }
}

/// While a window is open (here or on the laptop), tell it what moved.
pub fn start() {
    go("renders", || { let mut told: HashMap<String, Value> = HashMap::new(); loop {
        std::thread::sleep(Duration::from_secs(2)); if e().jobs.stopping.load(std::sync::atomic::Ordering::Relaxed) { return } if !e().hub.listening() { told.clear(); continue }
        for (id, v) in e().library.renders() { let was = told.get(&id).unwrap_or(&Value::Null); if *was == v { continue } e().publish("render", json!({"id": id, "render": v})); if v.is_null() { told.remove(&id); } else { told.insert(id, v); } }
    } })
}

#[cfg(test)] mod tests {
    use super::*;
    #[test] fn states() {
        let d = std::env::temp_dir().join(format!("phantom-render-{}", random(6))); let r = d.join("broll/research"); std::fs::create_dir_all(&r).unwrap(); let now = unix();
        let put = |v: Value| std::fs::write(r.join("progress.json"), v.to_string()).unwrap(); assert_eq!(read(&d, true, 0., now), Value::Null);
        put(json!({"state": "running", "stage": "chrome", "text": "Drawing", "share": 0.4, "left": 12.5, "test": false, "at": now - 3.})); assert_eq!(read(&d, true, 0., now), json!({"state": "running", "share": 0.4, "left": 12.5, "text": "Drawing", "test": false}));
        assert_eq!(read(&d, true, 0., now + 200.)["state"], "failed"); assert_eq!(read(&d, false, 0., now + 200.), Value::Null); // cut off; on YouTube it doesn't matter
        put(json!({"state": "failed", "text": "Checking", "at": now})); assert_eq!(read(&d, true, 0., now), json!({"state": "failed", "text": "Checking"})); assert_eq!(read(&d, true, now + 5., now + 9.), Value::Null); assert_eq!(read(&d, true, 0., now + RECENT + 60.), Value::Null);
        put(json!({"state": "failed", "test": true, "at": now})); assert_eq!(read(&d, true, 0., now), Value::Null); put(json!({"state": "done", "at": now})); assert_eq!(read(&d, true, 0., now), Value::Null); std::fs::write(r.join("progress.json"), "{half").unwrap(); assert_eq!(read(&d, true, 0., now), Value::Null); let _ = std::fs::remove_dir_all(d);
    }
}
