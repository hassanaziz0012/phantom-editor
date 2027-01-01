//! Every video: a list grouped by stage, or a board.
use super::*;
use crate::json::or;
use std::collections::HashSet;

// Most actionable first; the words say what the group is waiting for
const STAGES: [(i64, &str, &str); 11] = [(10, "Needs Repackaging", "a new title or thumbnail"), (7, "Ready to Schedule", "pick a date and upload"), (8, "Scheduled", "has a date, not on YouTube yet"), (6, "Needs Details", "a title, links and the rest"), (5, "B-roll", "needs B-roll, or skip it"), (4, "Recorded", "needs processing"), (3, "Needs Recording", "has its outline and thumbnail"), (2, "Needs Thumbnail", "recorded or not"), (1, "New", "needs an outline"), (11, "Repurpose", "make Shorts from it"), (9, "Uploaded", "done")];
#[derive(Default)] struct State { board: bool, sort: bool, open: HashSet<i64>, deep: HashMap<i64, usize>, pick: HashMap<String, String> } // deep: how many more rounds of cards a column of the board shows. sort: he came to put new recordings in their videos
thread_local! { static S: RefCell<State> = RefCell::default(); }
/// A column of the board shows this many videos, and this many more each time he asks.
const CARDS: usize = 40;
fn cards(all: usize, more: usize) -> (usize, String) { let show = all.min(CARDS * (more + 1)); (show, if show < all { format!("Show {} more", (all - show).min(CARDS)) } else { String::new() }) }
pub fn enter() { let board = super::settings("videosView") == "board"; S.set(State { board, ..Default::default() }); if let Some(a) = app() { a.global::<Videos>().set_query("".into()) } }

/// A B-roll render that's going: (how far, how far in words). It runs outside the app, so there's no job to look at.
pub fn rendering(p: &Value) -> Option<(f32, String)> {
    let r = &p["render"]; if r["state"] != "running" { return None } let share = r.f("share").unwrap_or(0.);
    Some((share as f32, [format!("{}%", (share * 100.).floor()), format::left(r.f("left"))].into_iter().filter(|t| !t.is_empty()).collect::<Vec<_>>().join(", ")))
}
pub fn render_name(p: &Value) -> &'static str { if p["render"].b("test") { "Rendering a short test" } else { "Rendering B-roll" } }
/// The last render ended without a finished video.
pub fn stopped(p: &Value) -> Option<String> { let r = &p["render"]; (r["state"] == "failed").then(|| if r.s("text").is_empty() { "The B-roll render stopped.".into() } else { format!("The B-roll render stopped at: {}.", r.s("text")) }) }

/// This video gets no B-roll, or it does after all. The message that says so takes it back.
pub fn skip_broll(id: &str, skip: bool) {
    let id = id.to_string(); tell("POST", format!("{}/skip-broll", project_path(&id)), json!({ "undo": !skip }), move |p| {
        store::load("/api/state"); let name = or(p.s("title"), p.s("name")).to_string(); shell::toast(shell::Say { title: if skip { "B-roll skipped" } else { "B-roll is back on" }.into(), body: name, undo: Some(Box::new(move || skip_broll(&id, !skip))), ..Default::default() })
    })
}

/// His finished videos are deleted after a week, except the ones he keeps. The message takes it back.
pub fn keep(id: &str, on: bool) {
    let id = id.to_string(); tell("POST", format!("{}/keep", project_path(&id)), json!({ "keep": on }), move |p| {
        for p in ["/api/state", "/api/projects", "/api/storage"] { store::load(p) } store::load(&project_path(&id)); let name = or(p.s("title"), p.s("name")).to_string();
        shell::toast(shell::Say { title: if on { "Kept. Its folder stays" } else { "Not kept. Its seven days start over" }.into(), body: name, undo: Some(Box::new(move || keep(&id, !on))), ..Default::default() })
    })
}

/// What the list of new recordings says about itself: its title, and why they can't be sorted now.
fn about_recordings(list: &[Value], candidates: usize, videos: usize, pc_off: Option<&str>) -> (String, String) {
    let n = list.iter().filter(|r| !r.b("writing") && r["moving"].is_null()).count(); let title = if n > 0 { format!("{} to sort", format::plural(n, "recording")) } else if list.is_empty() { pc_off.map_or("No recordings to sort".into(), |pc| format!("New recordings are on {pc}")) } else { "New recordings".to_string() };
    let note = match pc_off { Some(pc) if list.is_empty() => format!("{pc} is off. You can sort them when it's back."), Some(pc) if n > 0 => format!("{pc} is off, and your videos are on it. You can sort these when it's back."),
        _ if n == 0 || candidates > 0 => String::new(), _ if videos == 0 => "There are no videos yet. Make a new one for each of these first. If you do have videos, check that the drive they're on is connected.".into(), _ => "Every video already has a recording. Make a new video for each of these first.".into() }; (title, note)
}
pub fn fill(a: &App, st: &Value) {
    // Sort on Today comes here. The board has no place for recordings, so it's the list then, without changing what he picked
    let sort = shell::part(1) == "sort"; S.with_borrow_mut(|s| if s.sort != sort { s.sort = sort; if sort { s.board = false } });
    let v = a.global::<Videos>(); let (data, recs) = (store::data("/api/projects"), store::data("/api/recordings")); let board = S.with_borrow(|s| s.board); v.set_view(if board { "board" } else { "list" }.into());
    v.set_trouble(if data.is_none() { store::error("/api/projects").map_or(String::new(), |e| e.text) } else { String::new() }.into());
    // both at once, so the list doesn't jump
    let Some(all) = data.as_ref().filter(|_| recs.is_some() || store::error("/api/recordings").is_some()).map(|d| d.a("projects")) else { return v.set_ready(false) };
    let q = v.get_query().to_lowercase(); let words: Vec<&str> = q.split_whitespace().collect(); let hits: Vec<&Value> = all.iter().filter(|p| { let t = format!("{} {} {}", p.s("title"), p.s("name"), p.s("stage_name")).to_lowercase(); words.iter().all(|w| t.contains(w)) }).collect();
    v.set_none(all.is_empty()); v.set_no_match(!all.is_empty() && hits.is_empty());
    let job = |p: &Value| st.a("jobs").iter().find(|j| j["id"] == p["job"] && matches!(j.s("status"), "running" | "queued"));
    if let Some(r) = &recs {
        let list = r.a("recordings"); let peer = &st["machine"]["peer"]; let off = st["machine"].s("role") == "laptop" && peer.is_object() && !peer.b("online");
        let (title, note) = about_recordings(list, r.a("candidates").len(), all.len(), off.then(|| or(peer.s("name"), "The PC"))); v.set_recordings_title(title.into()); v.set_recordings_note(note.into());
        let name = |c: &Value| if c.is_string() { (c.text().to_string(), c.text().to_string()) } else { (or(c.s("id"), c.text()).to_string(), or(c.s("name"), c.s("id")).to_string()) };
        v.set_candidates(options("videos/candidates", r.a("candidates").iter().map(name)));
        v.set_recordings(rows("videos/recordings", S.with_borrow(|s| list.iter().map(|r| Recording { file: r.s("file").into(), when: format::when(r.s("recorded_at")).into(), note: format!("{}{}{}", r.f("duration").map_or(String::new(), |d| format!("{} long, ", format::clock(Some(d), false))), format::size(r.f("size")), if r.b("has_mistakes") { ", mistakes marked" } else { "" }).into(), busy: if r.b("writing") { "Still recording".into() } else if !r["moving"].is_null() { format!("Moving to {}", r.s("moving")).into() } else { "".into() }, pick: s.pick.get(r.s("file")).map_or("", |x| x).into() }).collect())));
    }
    v.set_recordings_error(store::error("/api/recordings").filter(|_| sort && recs.is_none()).map_or(String::new(), |e| e.text).into()); v.set_recordings_on(sort || recs.as_ref().is_some_and(|r| !r.a("recordings").is_empty()));
    if board {
        let cols = (1..=11).map(|n| { let list: Vec<&&Value> = hits.iter().filter(|p| p.i("stage_num") == n).collect(); let (show, more) = cards(list.len(), S.with_borrow(|s| s.deep.get(&n).copied().unwrap_or(0))); BoardColumn { stage: n as i32, name: STAGES.iter().find(|s| s.0 == n).unwrap().1.into(), count: list.len() as i32, more: more.into(), cards: rows(&format!("videos/board{n}"), list.iter().take(show).map(|p| { let j = job(p); let r = rendering(p); BoardCard { id: p.s("id").into(), title: or(p.s("title"), p.s("name")).into(), note: stopped(p).unwrap_or_else(|| if n == 9 && p["leaves_at"].is_null() && !p.b("kept") { "" } else { p.s("next") }.into()).into(), thumb: p.s("thumb").into(), dur: p.f("duration").map_or(String::new(), |d| format::clock(Some(d), false)).into(), working: j.is_some() || r.is_some(), doing: r.as_ref().map_or(String::new(), |r| format!("{}: {}", render_name(p), r.1)).into(), progress: r.map_or_else(|| j.and_then(|j| j.f("progress")).unwrap_or(-1.) as f32, |r| r.0) } }).collect()) } }).collect();
        v.set_board(rows("videos/board", cols));
    } else {
        let (mut out, mut y) = (vec![], 0f32);
        for (n, name, hint) in STAGES {
            let list: Vec<&&Value> = hits.iter().filter(|p| p.i("stage_num") == n).collect(); if list.is_empty() { continue }
            let show = if n != 9 || !q.is_empty() || S.with_borrow(|s| s.open.contains(&n)) { list.len() } else { list.len().min(5) };
            out.push(VideoLine { kind: 0, y, h: 32., title: name.into(), note: hint.into(), count: list.len().to_string().into(), ..Default::default() }); y += 32.;
            for (i, p) in list.iter().take(show).enumerate() {
                let j = job(p); let r = rendering(p); let when = if format::future(p.s("public_at")) { format::when(p.s("public_at")) } else if p.b("uploaded_date") { format::day(p.s("uploaded_date")) } else { format::ago(p.s("updated")) };
                out.push(VideoLine { kind: 1, y, h: 60., first: i == 0, last: i + 1 == show, id: p.s("id").into(), title: or(p.s("title"), p.s("name")).into(), note: r.as_ref().map(|r| format!("{}: {}", render_name(p), r.1)).or_else(|| j.map(|j| or(j.s("progress_text"), if j.s("status") == "running" { "Working on it" } else { "In line" }).into())).or_else(|| stopped(p)).unwrap_or_else(|| p.s("next").into()).into(), thumb: p.s("thumb").into(), dur: p.f("duration").map_or(String::new(), |d| format::clock(Some(d), false)).into(), when: when.into(), steps: steps(p.a("steps")), act: if j.is_none() && r.is_none() { p["action"].s("label") } else { "" }.into(), skip: p.i("stage_num") == 5 && j.is_none() && r.is_none(), working: j.is_some() || r.is_some(), progress: r.map_or_else(|| j.and_then(|j| j.f("progress")).unwrap_or(-1.) as f32, |r| r.0), ..Default::default() }); y += 63.;
            }
            y -= 3.; if show < list.len() { out.push(VideoLine { kind: 2, y, h: 48., id: n.to_string().into(), title: format!("Show {} more", list.len() - show).into(), ..Default::default() }); y += 48. }
            y += 28.;
        }
        v.set_total(y); v.set_lines(rows("videos/lines", out));
    }
    v.set_ready(true);
}
fn set_view(board: bool) { S.with_borrow_mut(|s| s.board = board); super::set_setting("videosView", if board { "board" } else { "list" }); drop_rows(if board { "videos/lines" } else { "videos/board" }); refresh() }
pub fn key(k: &str) -> bool { if k == "b" { set_view(!S.with_borrow(|s| s.board)); return true } false }
pub fn hook(a: &App) {
    let v = a.global::<Videos>(); v.on_searched(|_| refresh()); v.on_set_view(|k| set_view(k == "board")); v.on_retry(|| store::load("/api/projects")); v.on_more(|n| { S.with_borrow_mut(|s| s.open.insert(n.parse().unwrap_or(9))); refresh() });
    v.on_more_cards(|n| { S.with_borrow_mut(|s| *s.deep.entry(n.into()).or_default() += 1); refresh() }); v.on_skip_broll(|id| skip_broll(&id, true)); v.on_act(|id| { let d = store::peek("/api/projects"); if let Some(p) = d.as_ref().and_then(|d| d.a("projects").iter().find(|p| id == p.s("id"))) { run(&p["action"], p) } });
    let file = |i: i32| store::peek("/api/recordings").and_then(|d| d.a("recordings").get(i as usize).map(|r| r.s("file").to_string()));
    v.on_choose(move |i, k| if let Some(f) = file(i) { S.with_borrow_mut(|s| s.pick.insert(f, k.into())); refresh() });
    v.on_recordings_retry(|| store::load("/api/recordings"));
    v.on_file(move |i| {
        let Some(f) = file(i) else { return }; let Some(p) = S.with_borrow_mut(|s| s.pick.remove(&f)) else { return }; refresh(); // not pressed twice
        api("POST", "/api/recordings/assign", Some(json!({ "file": f, "project": p })), move |r| {
            match r { Ok(r) => { shell::note(if r.b("moving") { "Moving the recording" } else { "Recording filed" }, &p); S.with_borrow_mut(|s| s.pick.retain(|_, v| *v != p)) } Err(e) => { shell::toast(shell::Say { title: "The recording was not moved".into(), body: e.text.clone(), error: true, ..Default::default() }); S.with_borrow_mut(|s| s.pick.insert(f, p)); } }
            for p in ["/api/recordings", "/api/projects", "/api/state"] { store::load(p) }
        })
    });
}
#[cfg(test)] mod tests {
    use super::*;
    #[test] fn a_long_column_opens_in_rounds() { let c = |all, more| { let (n, t) = cards(all, more); format!("{n} {t}") }; assert_eq!([c(40, 0), c(95, 0), c(95, 1), c(95, 2), c(3, 2)], ["40 ", "40 Show 40 more", "80 Show 15 more", "95 ", "3 "]) }
    #[test] fn recordings() {
        let of = |writing: bool, moving: Value| json!({"file": "x", "writing": writing, "moving": moving}); let list = [of(false, Value::Null), of(false, Value::Null), of(true, Value::Null), of(false, json!("A"))]; let say = |l: &[Value], c, v, off| { let (a, b) = about_recordings(l, c, v, off); format!("{a}|{b}") };
        assert_eq!(say(&list, 3, 9, None), "2 recordings to sort|"); assert_eq!(say(&list[2..], 3, 9, None), "New recordings|"); assert_eq!(say(&[], 3, 9, None), "No recordings to sort|");
        assert!(say(&list, 0, 9, None).contains("Every video already has a recording")); assert!(say(&list, 0, 0, None).contains("There are no videos yet")); assert_eq!(say(&[], 0, 9, Some("arch")), "New recordings are on arch|arch is off. You can sort them when it's back."); assert!(say(&list, 0, 9, Some("arch")).contains("your videos are on it"));
    }
}
