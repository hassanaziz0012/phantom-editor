//! Every video: a list grouped by stage, or a board.
use super::*;
use crate::json::or;
use std::collections::HashSet;

// Most actionable first; the words say what the group is waiting for
const STAGES: [(i64, &str, &str); 11] = [(10, "Needs Repackaging", "a new title or thumbnail"), (7, "Ready to Schedule", "pick a date and upload"), (8, "Scheduled", "has a date, not on YouTube yet"), (6, "Reviewed", "needs the rest of its details"), (5, "B-roll", "needs B-roll or a title"), (4, "Recorded", "needs processing"), (3, "Needs Recording", "has its outline and thumbnail"), (2, "Needs Thumbnail", "recorded or not"), (1, "New", "needs an outline"), (11, "Repurpose", "make Shorts from it"), (9, "Uploaded", "done")];
#[derive(Default)] struct State { board: bool, open: HashSet<i64>, pick: HashMap<String, String> }
thread_local! { static S: RefCell<State> = RefCell::default(); }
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

pub fn fill(a: &App, st: &Value) {
    let v = a.global::<Videos>(); let (data, recs) = (store::data("/api/projects"), store::data("/api/recordings")); let board = S.with_borrow(|s| s.board); v.set_view(if board { "board" } else { "list" }.into());
    v.set_trouble(if data.is_none() { store::error("/api/projects").map_or(String::new(), |e| e.text) } else { String::new() }.into());
    // both at once, so the list doesn't jump
    let Some(all) = data.as_ref().filter(|_| recs.is_some() || store::error("/api/recordings").is_some()).map(|d| d.a("projects")) else { return v.set_ready(false) };
    let q = v.get_query().to_lowercase(); let words: Vec<&str> = q.split_whitespace().collect(); let hits: Vec<&Value> = all.iter().filter(|p| { let t = format!("{} {} {}", p.s("title"), p.s("name"), p.s("stage_name")).to_lowercase(); words.iter().all(|w| t.contains(w)) }).collect();
    v.set_none(all.is_empty()); v.set_no_match(!all.is_empty() && hits.is_empty());
    let job = |p: &Value| st.a("jobs").iter().find(|j| j["id"] == p["job"] && matches!(j.s("status"), "running" | "queued"));
    if let Some(r) = &recs {
        let list = r.a("recordings"); v.set_recordings_title(format!("{} to file", format::plural(list.len(), "recording")).into());
        let name = |c: &Value| if c.is_string() { (c.text().to_string(), c.text().to_string()) } else { (or(c.s("id"), c.text()).to_string(), or(c.s("name"), c.s("id")).to_string()) };
        v.set_candidates(options("videos/candidates", r.a("candidates").iter().map(name)));
        v.set_recordings(rows("videos/recordings", S.with_borrow(|s| list.iter().map(|r| Recording { file: r.s("file").into(), when: format::when(r.s("recorded_at")).into(), note: format!("{}{}", format::size(r.f("size")), if r.b("has_mistakes") { ", mistakes marked" } else { "" }).into(), writing: r.b("writing"), pick: s.pick.get(r.s("file")).map_or("", |x| x).into() }).collect())));
    }
    if board {
        let cols = (1..=11).map(|n| { let list: Vec<&&Value> = hits.iter().filter(|p| p.i("stage_num") == n).collect(); BoardColumn { stage: n as i32, name: STAGES.iter().find(|s| s.0 == n).unwrap().1.into(), count: list.len() as i32, cards: rows(&format!("videos/board{n}"), list.iter().take(40).map(|p| { let j = job(p); let r = rendering(p); BoardCard { id: p.s("id").into(), title: or(p.s("title"), p.s("name")).into(), note: stopped(p).unwrap_or_else(|| if n == 9 { "" } else { p.s("next") }.into()).into(), thumb: p.s("thumb").into(), dur: p.f("duration").map_or(String::new(), |d| format::clock(Some(d), false)).into(), working: j.is_some() || r.is_some(), doing: r.as_ref().map_or(String::new(), |r| format!("{}: {}", render_name(p), r.1)).into(), progress: r.map_or_else(|| j.and_then(|j| j.f("progress")).unwrap_or(-1.) as f32, |r| r.0) } }).collect()) } }).collect();
        v.set_board(rows("videos/board", cols));
    } else {
        let (mut out, mut y) = (vec![], 0f32);
        for (n, name, hint) in STAGES {
            let list: Vec<&&Value> = hits.iter().filter(|p| p.i("stage_num") == n).collect(); if list.is_empty() { continue }
            let show = if n != 9 || !q.is_empty() || S.with_borrow(|s| s.open.contains(&n)) { list.len() } else { list.len().min(5) };
            out.push(VideoLine { kind: 0, y, h: 32., title: name.into(), note: hint.into(), count: list.len().to_string().into(), ..Default::default() }); y += 32.;
            for (i, p) in list.iter().take(show).enumerate() {
                let j = job(p); let r = rendering(p); let when = if format::future(p.s("public_at")) { format::when(p.s("public_at")) } else if p.b("uploaded_date") { format::day(p.s("uploaded_date")) } else { format::ago(p.s("updated")) };
                out.push(VideoLine { kind: 1, y, h: 60., first: i == 0, last: i + 1 == show, id: p.s("id").into(), title: or(p.s("title"), p.s("name")).into(), note: r.as_ref().map(|r| format!("{}: {}", render_name(p), r.1)).or_else(|| j.map(|j| or(j.s("progress_text"), if j.s("status") == "running" { "Working on it" } else { "In line" }).into())).or_else(|| stopped(p)).unwrap_or_else(|| p.s("next").into()).into(), thumb: p.s("thumb").into(), dur: p.f("duration").map_or(String::new(), |d| format::clock(Some(d), false)).into(), when: when.into(), steps: steps(p.a("steps")), act: if j.is_none() && r.is_none() { p["action"].s("label") } else { "" }.into(), skip: p.i("stage_num") == 5 && p["broll_due"] != false && j.is_none() && r.is_none(), working: j.is_some() || r.is_some(), progress: r.map_or_else(|| j.and_then(|j| j.f("progress")).unwrap_or(-1.) as f32, |r| r.0), ..Default::default() }); y += 63.;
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
    v.on_skip_broll(|id| skip_broll(&id, true)); v.on_act(|id| { let d = store::peek("/api/projects"); if let Some(p) = d.as_ref().and_then(|d| d.a("projects").iter().find(|p| id == p.s("id"))) { run(&p["action"], p) } });
    let file = |i: i32| store::peek("/api/recordings").and_then(|d| d.a("recordings").get(i as usize).map(|r| r.s("file").to_string()));
    v.on_choose(move |i, k| if let Some(f) = file(i) { S.with_borrow_mut(|s| s.pick.insert(f, k.into())); refresh() });
    v.on_file(move |i| { let Some(f) = file(i) else { return }; let Some(p) = S.with_borrow(|s| s.pick.get(&f).cloned()) else { return }; tell("POST", "/api/recordings/assign", json!({ "file": f, "project": p }), move |_| { shell::note("Recording filed", &p); store::load("/api/recordings"); store::load("/api/projects") }) });
}
