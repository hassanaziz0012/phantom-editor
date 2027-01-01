//! Work in progress and what already ran.
use super::*;
use crate::json::or;

const PATH: &str = "/api/jobs";
const LIVE: [&str; 3] = ["running", "queued", "waiting_pc"];
/// How much of a job's output is kept in the window; the file on disk has all of it.
const KEEP: usize = 40_000;
#[derive(Default)] struct Tail { id: String, from: i64, text: String, busy: bool, again: bool, seen: String, turn: u64, copied: u64, watched: bool }
impl Tail { /// Whether to start watching it now: once each time it runs, also when it was still waiting when it was opened.
    fn starts(&mut self, running: bool) -> bool { running && !std::mem::replace(&mut self.watched, true) } }
#[derive(Default)] struct State { asking: bool, shown: String, tail: Tail, copying: bool }
thread_local! { static S: RefCell<State> = RefCell::default(); }
pub fn word(s: &str) -> &'static str { match s { "queued" => "In line", "waiting_pc" => "Waiting for the PC", "running" => "Running", "done" => "Done", "failed" => "Failed", "needs_answer" => "Has a question", "cancelled" => "Stopped", _ => "" } }
pub fn enter() { S.with_borrow_mut(|s| { s.asking = false; s.shown.clear() }) }

pub fn fill(a: &App) {
    let v = a.global::<Jobs>(); let d = store::data(PATH); v.set_trouble(if d.is_none() { store::error(PATH).map_or(String::new(), |e| e.text) } else { String::new() }.into()); v.set_asking(S.with_borrow(|s| s.asking)); let Some(d) = d else { return v.set_ready(false) };
    let all = d.a("jobs"); let live = |j: &&Value| LIVE.contains(&j.s("status")); let mut now: Vec<&Value> = all.iter().filter(live).collect(); now.sort_by_key(|j| LIVE.iter().position(|l| *l == j.s("status")));
    let groups = [("Needs you", all.iter().filter(|j| j.s("status") == "needs_answer").collect::<Vec<_>>()), ("Now", now), ("Before", all.iter().filter(|j| !live(j) && j.s("status") != "needs_answer").take(100).collect())];
    let id = shell::part(1); let cur = if id.is_empty() { groups.iter().flat_map(|g| &g.1).next().copied() } else { all.iter().find(|j| j.s("id") == id) };
    v.set_rows(rows("jobs/rows", groups.iter().flat_map(|(t, l)| l.iter().enumerate().map(move |(i, j)| JobRow { head: if i == 0 { *t } else { "" }.into(), id: j.s("id").into(), title: j.s("title").into(), status: j.s("status").into(), note: format!("{}{}", word(j.s("status")), if j.b("finished") { format!(" {}", format::ago(j.s("finished"))) } else { String::new() }).into(), progress: j.f("progress").unwrap_or(-1.) as f32 })).collect()));
    v.set_gone(cur.is_none()); v.set_at(cur.map_or("", |j| j.s("id")).into());
    if let Some(j) = cur { detail(&v, j) } log(cur); v.set_ready(true)
}
fn detail(v: &Jobs, j: &Value) {
    if S.with_borrow_mut(|s| std::mem::replace(&mut s.shown, j.s("id").into()) != j.s("id")) { v.set_answer("".into()); v.set_show_command(false) }
    let st = j.s("status"); let took = match (format::date(j.s("started")), format::date(j.s("finished"))) { (Some(a), Some(b)) => format!(", took {}", format::clock(Some((b - a).num_seconds() as f64), false)), _ => String::new() };
    v.set_title(j.s("title").into()); v.set_status(st.into()); v.set_word(word(st).into()); v.set_note(format!("{}{took}{}", if j.b("finished") { format::ago(j.s("finished")) } else if j.b("started") { format!("started {}", format::ago(j.s("started"))) } else { String::new() }, if j.b("machine") { format!(" on {}", j.s("machine")) } else { String::new() }).into());
    v.set_has_video(j.b("project")); v.set_live(LIVE.contains(&st) || st == "needs_answer"); v.set_can_retry(matches!(st, "failed" | "cancelled")); let p = j.f("progress"); v.set_progress(p.unwrap_or(0.) as f32); v.set_progress_note(format!("{}{}", or(j.s("progress_text"), "Working on it"), p.map_or(String::new(), |p| format!(", {}%", (p * 100.).round()))).into());
    v.set_question(j.s("question").into()); v.set_error(if st == "failed" { or(j.s("error"), "It stopped with an error. The output below says why.") } else { "" }.into()); v.set_result(if st != "failed" { j.s("result") } else { "" }.into()); v.set_command(j.s("command").into())
}

// ── What a job printed ─────────────────────────────────────────────────────
/// Follow this job's output. It's fetched when the job moves, and now and then while it runs, as a quiet command sends no events.
pub fn log(job: Option<&Value>) {
    let Some(j) = job else { S.with_borrow_mut(|s| s.tail = Tail::default()); if let Some(a) = app() { let v = a.global::<Jobs>(); v.set_log("".into()); v.set_printed(false) } return };
    let seen = format!("{}{}{}{}", j.s("id"), j.s("status"), j["progress"], j.s("progress_text")); let (pull_now, fresh) = S.with_borrow_mut(|s| { let fresh = s.tail.id != j.s("id"); if fresh { s.tail = Tail { id: j.s("id").into(), turn: next_id(), ..Default::default() } } let moved = s.tail.seen != seen; s.tail.seen = seen; (moved, fresh) });
    if fresh { if let Some(a) = app() { a.global::<Jobs>().set_copied(false) } show(j) } if pull_now { pull(j.s("id").into()) }
    let (start, turn) = S.with_borrow_mut(|s| (s.tail.starts(j.s("status") == "running"), s.tail.turn)); if start { watch(turn) }
}
fn watch(turn: u64) { later(2000, move || { let id = S.with_borrow(|s| (s.tail.turn == turn).then(|| s.tail.id.clone())); if let Some(id) = id { let on = store::peek(PATH).is_some_and(|d| d.a("jobs").iter().any(|j| j.s("id") == id && j.s("status") == "running")); if on { pull(id); watch(turn) } else { S.with_borrow_mut(|s| s.tail.watched = false) } } }) }
fn show(j: &Value) { let live = LIVE.contains(&j.s("status")); let t = S.with_borrow(|s| s.tail.text.clone()); if let Some(a) = app() { let v = a.global::<Jobs>(); v.set_printed(!t.is_empty()); v.set_log(if t.is_empty() { if live { "No output yet." } else { "No output." }.into() } else { t.into() }) } }
fn plain(t: &str) -> String { // without colours and cursor moves
    let mut o = String::with_capacity(t.len()); let mut c = t.chars().peekable();
    while let Some(x) = c.next() { if x == '\u{1b}' && c.peek() == Some(&'[') { c.next(); while let Some(y) = c.next() { if y.is_ascii_alphabetic() { break } } } else if x == '\r' && c.peek() != Some(&'\n') { let at = o.rfind('\n').map_or(0, |i| i + 1); o.truncate(at) } else if x != '\r' { o.push(x) } }
    o
}
fn pull(id: String) {
    let Some(from) = S.with_borrow_mut(|s| { let t = &mut s.tail; if t.id != id { return None } if t.busy { t.again = true; return None } t.busy = true; Some(t.from) }) else { return };
    api("GET", format!("{PATH}/{id}/log?from={from}"), None, move |r| {
        let more = S.with_borrow_mut(|s| { let t = &mut s.tail; if t.id != id { return None } t.busy = false; let mut more = std::mem::take(&mut t.again);
            if let Ok(d) = &r { let n = d.f("next").map_or(t.from, |n| n as i64); let new = d.s("text"); more |= !new.is_empty() && n > t.from && new.len() > 60_000; t.from = n; t.text += &plain(new); if t.text.len() > KEEP { let cut = t.text.len() - KEEP; let at = t.text[..].char_indices().map(|c| c.0).find(|i| *i >= cut && t.text[..*i].ends_with('\n')).unwrap_or(0); t.text = format!("…\n{}", &t.text[at..]) } } Some(more) });
        let Some(more) = more else { return }; if let Some(d) = store::peek(PATH) && let Some(j) = d.a("jobs").iter().find(|j| j.s("id") == id) { show(j) } if more { pull(id) }
    })
}
/// Everything the job printed so far, from the file: the window holds only the end of it.
fn whole(id: &str, ask: impl Fn(&str) -> Result<Value, net::Fail>) -> Result<String, net::Fail> {
    let (mut all, mut from, mut short) = (String::new(), 0i64, 0);
    loop {
        let d = ask(&format!("{PATH}/{id}/log?from={from}"))?; let next = d.f("next").map_or(from, |n| n as i64); all += &plain(d.s("text"));
        // A part ends at a line end, so one short part can stand before a very long line. Two in a row are the end, also of a job that keeps printing.
        short = if next - from < 100_000 { short + 1 } else { 0 }; if d.b("done") || next <= from || short == 2 { return Ok(all) } from = next
    }
}
fn copy_all() {
    let id = S.with_borrow(|s| s.tail.id.clone()); if id.is_empty() || S.with_borrow_mut(|s| std::mem::replace(&mut s.copying, true)) { return }
    aside(move || (whole(&id, |p| net::ask("GET", p, None)), id), |(r, id)| {
        S.with_borrow_mut(|s| s.copying = false); let Some(a) = app() else { return };
        match r { Err(e) => shell::oops(&e), Ok(t) => {
            a.invoke_copy(slint::StyledText::from_plain_text(&t)); let now = next_id(); if !S.with_borrow_mut(|s| { let on = s.tail.id == id; if on { s.tail.copied = now } on }) { return }
            a.global::<Jobs>().set_copied(true); later(2000, move || if S.with_borrow(|s| s.tail.copied == now) && let Some(a) = app() { a.global::<Jobs>().set_copied(false) })
        } }
    })
}

fn current() -> Option<Value> { let id = S.with_borrow(|s| s.tail.id.clone()); store::peek(PATH)?.a("jobs").iter().find(|j| j.s("id") == id).cloned() }
fn reload() { store::load(PATH); store::load("/api/state") }
fn act(j: &Value, what: &'static str) { let id = j.s("id").to_string(); tell("POST", format!("{PATH}/{id}/{what}"), json!({}), move |r| { reload(); let new = or(r.s("id"), r["job"].s("id")); if what == "retry" && !new.is_empty() && new != id { shell::go(&format!("/jobs/{new}")) } }) }
pub fn hook(a: &App) {
    let v = a.global::<Jobs>(); v.on_retry(|| store::load(PATH)); v.on_copy_all(copy_all); v.on_set_asking(|x| { S.with_borrow_mut(|s| s.asking = x); refresh(); if !x && let Some(a) = app() { a.invoke_refocus() } });
    v.on_start_ask(|| { let Some(a) = app() else { return }; let t = a.global::<Jobs>().get_ask().trim().to_string(); if t.is_empty() { return } start_job(json!({ "type": "claude", "task": "custom", "prompt": t }), true, |j| { store::load(PATH); S.with_borrow_mut(|s| s.asking = false); if let Some(a) = app() { a.global::<Jobs>().set_ask("".into()); a.invoke_refocus() } refresh(); if !j.s("id").is_empty() { shell::go(&format!("/jobs/{}", j.s("id"))) } }) });
    v.on_send_answer(|| { let (Some(a), Some(j)) = (app(), current()) else { return }; let t = a.global::<Jobs>().get_answer().trim().to_string(); if !t.is_empty() { tell("POST", format!("{PATH}/{}/answer", j.s("id")), json!({ "text": t }), |_| { if let Some(a) = app() { a.global::<Jobs>().set_answer("".into()); a.invoke_refocus() } reload() }) } });
    v.on_see_video(|| if let Some(j) = current() { shell::go(&video_route(j.s("project"), "")) }); v.on_again(|| if let Some(j) = current() { act(&j, "retry") });
    v.on_stop(|| if let Some(j) = current() { shell::confirm(shell::Ask { title: "Stop this job?".into(), body: format!("{} stops right away. What it already made stays.", j.s("title")), yes: "Stop it".into(), no: "Keep going".into(), danger: true, ..Default::default() }, move |y| if y { act(&j, "cancel") }) });
    v.on_remove(|| if let Some(j) = current() { tell("DELETE", format!("{PATH}/{}", j.s("id")), Value::Null, |_| { store::load(PATH); shell::go("/jobs") }) });
}
#[cfg(test)] mod tests {
    use super::{Tail, plain, whole}; use serde_json::json;
    #[test] fn output() { assert_eq!(plain("\u{1b}[32mok\u{1b}[0m\r\n10%\r20%\r30%\ndone"), "ok\n30%\ndone") }
    #[test] fn watches_a_job_from_when_it_runs() { let mut t = Tail::default(); assert!(!t.starts(false)); assert!(t.starts(true)); assert!(!t.starts(true)); t.watched = false; assert!(!t.starts(false) && t.starts(true)) }
    /// Hands the log out as the engine does: up to 256 KB, cut at a line end unless the job is over and this is the last part.
    fn part(log: &str, path: &str, ended: bool) -> serde_json::Value {
        let from: usize = path.rsplit('=').next().unwrap().parse().unwrap(); let mut to = log.len().min(from + (256 << 10)); let last = to == log.len();
        if !(ended && last) && let Some(i) = log[from..to].rfind('\n') { to = from + i + 1 } json!({ "text": &log[from..to], "next": to, "done": ended && last })
    }
    #[test] fn copies_all_of_it() {
        let long = (0..90_000).map(|i| format!("line {i}\n")).collect::<String>(); let odd = format!("short\n{}\nshort\n{}\nno line end", "x".repeat(300_000), "y".repeat(262_140));
        for log in [&long, &odd, "", "one"] { assert!(whole("a", |p| Ok(part(log, p, true))).unwrap() == log) }
        assert!(whole("a", |p| Ok(part(&long, p, false))).unwrap() == long); assert!(whole("a", |_| Err(Default::default())).is_err());
    }
    #[test] fn a_job_that_keeps_printing_ends() { let n = std::cell::Cell::new(0); let t = whole("a", |_| { n.set(n.get() + 10); Ok(json!({ "text": "more\n", "next": n.get(), "done": false })) }).unwrap(); assert_eq!(t, "more\nmore\n") }
}
