//! What the engine answered last, one entry per address, shared by every screen.
use super::{api, refresh, shell};
use crate::{json::J, net::Fail};
use serde_json::Value;
use std::{cell::RefCell, collections::{BTreeMap, BTreeSet, HashSet}, rc::Rc};

#[derive(Default)]
struct Entry { data: Option<Rc<Value>>, error: Option<Fail>, busy: bool, again: bool, stale: bool, edits: u32, used: u64 }
thread_local! {
    static ALL: RefCell<BTreeMap<String, Entry>> = RefCell::default();
    static SEEN: RefCell<HashSet<String>> = RefCell::default();                       // what the screen on show reads
    static WAITING: RefCell<BTreeMap<String, BTreeSet<String>>> = RefCell::default();
}
fn with<T>(path: &str, f: impl FnOnce(&mut Entry) -> T) -> T { ALL.with_borrow_mut(|a| { if !a.contains_key(path) { a.insert(path.into(), Entry { stale: true, ..Default::default() }); } f(a.get_mut(path).unwrap()) }) }

pub fn load(path: &str) {
    let Some(edits) = with(path, |e| if e.busy { e.again = true; None } else { e.busy = true; e.stale = false; Some(e.edits) }) else { return };
    let p = path.to_string();
    api("GET", path, None, move |r| {
        let again = with(&p, |e| {
            // Something was changed here while the answer was on its way: that answer is old, ask again
            match r { Ok(d) => if edits == e.edits { e.data = Some(Rc::new(d)); e.error = None } else { e.again = true }, Err(x) => { e.error = Some(x); e.stale = true } }
            e.busy = false; std::mem::take(&mut e.again)
        });
        refresh(); if again { load(&p) }
    });
}
/// The data, and keep it fresh while this screen is on show.
pub fn data(path: &str) -> Option<Rc<Value>> {
    SEEN.with_borrow_mut(|s| s.insert(path.into()));
    let (d, stale) = with(path, |e| { e.used = super::next_id(); (e.data.clone(), e.stale && !e.busy && e.error.is_none()) });
    if stale { load(path) } d
}
pub fn error(path: &str) -> Option<Fail> { with(path, |e| e.error.clone()) }
pub fn peek(path: &str) -> Option<Rc<Value>> { ALL.with_borrow(|a| a.get(path).and_then(|e| e.data.clone())) }
/// Change cached data at once, before the engine confirms it.
pub fn patch(path: &str, f: impl FnOnce(&mut Value)) { with(path, |e| if let Some(d) = &mut e.data { f(Rc::make_mut(d)); e.edits += 1 }); refresh() }
/// Refetch what's on screen; the rest is refetched when it's next shown.
pub fn invalidate(hit: impl Fn(&str) -> bool) {
    let mut now = vec![];
    ALL.with_borrow_mut(|a| for (p, e) in a.iter_mut().filter(|(p, _)| hit(p)) { e.error = None; if SEEN.with_borrow(|s| s.contains(p)) { now.push(p.clone()) } else { e.stale = true } });
    now.iter().for_each(|p| load(p));
}
/// Another screen: it says anew what it reads, and old answers beyond the last few go.
pub fn turn() {
    SEEN.with_borrow_mut(|s| s.clear());
    ALL.with_borrow_mut(|a| { let mut old: Vec<_> = a.iter().filter(|(p, e)| p.starts_with("/api/projects/") && !e.busy).map(|(p, e)| (e.used, p.clone())).collect(); old.sort(); for (_, p) in old.iter().rev().skip(2) { a.remove(p); } });
}
pub fn forget() { SEEN.with_borrow_mut(|s| s.clear()); ALL.with_borrow_mut(|a| a.clear()) }

fn touches(what: &str, id: &str, p: &str) -> bool {
    match what {
        "projects" => p == "/api/projects" || p == "/api/recordings" || p == "/api/storage" || (p.starts_with("/api/projects/") && (id.is_empty() || p == super::project_path(id))),
        "shorts" | "ideas" | "channel" | "jobs" | "settings" | "storage" | "phone" => p.strip_prefix("/api/") == Some(what),
        _ => false,
    }
}
pub fn event(name: &str, d: Value) {
    match name {
        "change" => {
            let first = WAITING.with_borrow_mut(|w| { let first = w.is_empty(); for x in d.a("what") { w.entry(x.text().into()).or_default().insert(d.s("id").into()); } first });
            // /api/state sums everything up, so any change can move it
            if first { super::later(80, || { let w = WAITING.take(); invalidate(|p| p == "/api/state" || w.iter().any(|(what, ids)| ids.iter().any(|id| touches(what, id, p)))) }) }
        }
        "job" => {
            for p in ["/api/jobs", "/api/state"] { with(p, |e| if let Some(all) = e.data.as_mut().map(Rc::make_mut).and_then(|v| v["jobs"].as_array_mut()) { for j in all.iter_mut().filter(|j| j["id"] == d["id"]) { if let (Some(j), Some(d)) = (j.as_object_mut(), d.as_object()) { for (k, v) in d { j.insert(k.clone(), v.clone()); } } } }) }
            refresh()
        }
        "render" => {
            let id = d.s("id"); with("/api/projects", |e| if let Some(all) = e.data.as_mut().map(Rc::make_mut).and_then(|v| v["projects"].as_array_mut()) { for p in all.iter_mut().filter(|p| p.s("id") == id) { p["render"] = d["render"].clone() } });
            with(&super::project_path(id), |e| if let Some(p) = e.data.as_mut().map(Rc::make_mut) { p["render"] = d["render"].clone() }); refresh()
        }
        "toast" => shell::toast(shell::Say { title: d.s("title").into(), body: d.s("body").into(), error: d.s("level") == "error", route: d.s("route").into(), undo: None }),
        _ => {}
    }
}
