//! Ideas: one at a time, or as a list.
use super::*;

const PATH: &str = "/api/ideas"; const MINE: &str = "My idea"; // what the engine calls the source of one he typed in
#[derive(Default)] struct State { list: bool, source: String, filter: String, want: String, last: Option<(Value, String)>, undo: Vec<(Value, Value)>, show: usize, before: Option<String> }
thread_local! { static S: RefCell<State> = RefCell::default(); }
pub fn enter() { S.set(State { list: super::settings("ideasView") == "list", filter: "open".into(), show: 60, ..Default::default() }); if let Some(a) = app() { let v = a.global::<Ideas>(); v.set_query("".into()); v.set_reason("".into()) } }

fn kind(t: &str) -> String { match t.to_lowercase().as_str() { "youtube" => "YouTube".into(), "x" => "X".into(), "reddit" => "Reddit".into(), "comments" | "comment" => "Comments".into(), "outlier" => "Outliers".into(), "" => "Other".into(), _ => { let mut c = t.chars(); c.next().map_or(String::new(), |f| f.to_uppercase().collect::<String>() + &c.as_str().replace(['_', '-'], " ")) } } }
fn said(i: &Value) -> String { i.s("source").split_whitespace().filter(|w| !w.starts_with("http://") && !w.starts_with("https://")).collect::<Vec<_>>().join(" ") }
fn mine<'a>(d: &'a Value) -> Vec<&'a Value> { let t = S.with_borrow(|s| s.source.clone()); let mut l: Vec<&Value> = d.a("ideas").iter().filter(|i| t.is_empty() || i.s("source_type") == if t == "-" { "" } else { &t }).collect(); l.sort_by(|a, b| b.f("score").unwrap_or(0.).total_cmp(&a.f("score").unwrap_or(0.))); let (mut own, others): (Vec<&Value>, Vec<&Value>) = l.into_iter().partition(|i| i.s("source_type") == MINE); own.reverse(); own.extend(others); own } // his own have no score: they come first, the newest on top
fn open<'a>(m: &[&'a Value]) -> Vec<&'a Value> { m.iter().filter(|i| !i.b("decision")).copied().collect() }
fn at(o: &[&Value]) -> usize { S.with_borrow(|s| o.iter().position(|i| i.s("id") == s.want).unwrap_or(0)) }

pub fn fill(a: &App) {
    let v = a.global::<Ideas>(); let d = store::data(PATH); v.set_trouble(if d.is_none() { store::error(PATH).map_or(String::new(), |e| e.text) } else { String::new() }.into()); let Some(d) = d else { return v.set_ready(false) };
    let (list, source, filter, last, show) = S.with_borrow(|s| (s.list, s.source.clone(), s.filter.clone(), s.last.clone(), s.show)); v.set_one(!list); v.set_problem(d.s("error").into()); let w = d.i("pending_writes"); v.set_saving(if w > 0 { format!("Saving {w} to the sheet") } else { String::new() }.into());
    let mut kinds: Vec<&str> = d.a("ideas").iter().map(|i| i.s("source_type")).collect(); kinds.sort(); kinds.dedup(); v.set_sources(options("ideas/sources", [("".to_string(), "All sources".to_string())].into_iter().chain(kinds.iter().map(|k| (if k.is_empty() { "-".into() } else { k.to_string() }, kind(k)))))); v.set_source(source.as_str().into()); v.set_source_name(if source.is_empty() { "All sources".into() } else { kind(if source == "-" { "" } else { &source }) }.into());
    let mine = mine(&d); let open = open(&mine); let n = at(&open); let num = |i: &Value| i.f("score").map_or(String::new(), |s| s.to_string());
    if !list {
        v.set_has(!open.is_empty()); if let Some(i) = open.get(n) { v.set_count(format!("{} of {}", n + 1, open.len()).into()); v.set_text(i.s("idea").into()); v.set_kind(kind(i.s("source_type")).into()); v.set_url(i.s("source_url").into()); v.set_score(num(i).into()); v.set_formats(i.a("formats").iter().map(|f| f.text()).collect::<Vec<_>>().join(", ").into()); v.set_said(said(i).into()) }
        v.set_after(options("ideas/after", open.iter().skip(n + 1).take(6).map(|i| (i.s("id"), i.s("idea"))))); v.set_last(last.as_ref().map_or("", |l| &l.1).into()); v.set_last_text(last.as_ref().map_or("", |l| l.0.s("idea")).into())
    } else {
        let count = |k: &str| mine.iter().filter(|i| i.s("decision") == k).count().to_string(); let tab = |k: &str, t: &str, n: String| TabItem { key: k.into(), text: t.into(), count: n.into() };
        v.set_filters(rows("ideas/filters", vec![tab("open", "Undecided", open.len().to_string()), tab("Yes", "Yes", count("Yes")), tab("Maybe", "Maybe", count("Maybe")), tab("No", "No", count("No")), tab("all", "All", mine.len().to_string())])); v.set_filter(filter.as_str().into());
        let q = v.get_query().to_lowercase(); let words: Vec<&str> = q.split_whitespace().collect(); let hits: Vec<&&Value> = mine.iter().filter(|i| match filter.as_str() { "open" => !i.b("decision"), "all" => true, f => i.s("decision") == f } && { let t = format!("{} {}", i.s("idea"), i.s("source")).to_lowercase(); words.iter().all(|w| t.contains(w)) }).collect();
        v.set_more(hits.len() > show); v.set_rows(rows("ideas/rows", hits.iter().take(show).map(|i| IdeaRow { id: i.s("id").into(), score: num(i).into(), text: i.s("idea").into(), kind: kind(i.s("source_type")).into(), url: i.s("source_url").into(), said: said(i).into(), reason: if i.b("reason") { format!("Your reason: {}", i.s("reason")) } else { String::new() }.into(), decision: i.s("decision").into() }).collect()))
    }
    v.set_ready(true)
}
fn send(i: &Value, change: Value) -> Value {
    let before = json!({ "decision": i.s("decision"), "reason": i.s("reason") }); let id = i.s("id").to_string(); let put = move |x: &Value| store::patch(PATH, |d| if let Some(l) = d["ideas"].as_array_mut() { for y in l.iter_mut().filter(|y| y.s("id") == id) { for (k, v) in x.as_object().unwrap() { y[k] = v.clone() } } });
    put(&change); let b = before.clone(); api("PATCH", format!("{PATH}/{}", net::enc(i.s("id"))), Some(change), move |r| match r { Ok(_) => store::load("/api/state"), Err(e) => { put(&b); shell::oops(&e) } }); before
}
fn decide(what: &str) {
    let (Some(a), Some(d)) = (app(), store::peek(PATH)) else { return }; let m = mine(&d); let o = open(&m); let n = at(&o); let Some(i) = o.get(n).map(|i| (*i).clone()) else { return }; let v = a.global::<Ideas>(); let reason = v.get_reason().trim().to_string();
    let next = S.with_borrow_mut(|s| s.before.take()).filter(|b| *b != i.s("id") && o.iter().any(|i| i.s("id") == b)).unwrap_or_else(|| o.get(n + 1).or(o.first()).map_or(String::new(), |i| i.s("id").into())); let mut c = json!({ "decision": what }); if !reason.is_empty() { c["reason"] = reason.into() } v.set_reason("".into()); let was = send(&i, c); S.with_borrow_mut(|s| { s.undo.push((i.clone(), was)); s.last = Some((i, what.into())); s.want = next }); a.invoke_refocus()
}
pub fn back() { let Some((i, was)) = S.with_borrow_mut(|s| s.undo.pop()) else { return shell::note("Nothing to undo", "") }; send(&i, was); S.with_borrow_mut(|s| { s.last = None; s.want = i.s("id").into() }); refresh() }
fn step(d: i32) -> bool { if S.with_borrow(|s| s.list) { return false } let Some(all) = store::peek(PATH) else { return false }; let m = mine(&all); let o = open(&m); if o.len() < 2 { return false } let n = (at(&o) as i32 + d).rem_euclid(o.len() as i32) as usize; S.with_borrow_mut(|s| s.want = o[n].s("id").into()); if let Some(a) = app() { a.global::<Ideas>().set_reason("".into()) } refresh(); true }
/// The box for an idea of his own, from any screen. What he typed and didn't add is still in it.
pub fn add() { if shell::part(0) != "ideas" { shell::go("/ideas") } let Some(a) = app() else { return }; let v = a.global::<Ideas>(); v.set_new_error("".into()); shell::over("idea") }
fn save(video: bool) {
    let Some(a) = app() else { return }; let v = a.global::<Ideas>(); if v.get_new_busy() { return } let idea = v.get_new_idea().trim().to_string(); if idea.is_empty() { return v.set_new_error("Write the idea first.".into()) }
    let mut body = json!({ "idea": idea, "note": v.get_new_note().trim() }); if video { body["decision"] = "Yes".into() } v.set_new_busy(true); v.set_new_error("".into());
    api("POST", PATH, Some(body), move |r| {
        let Some(a) = app() else { return }; let v = a.global::<Ideas>(); v.set_new_busy(false); let here = a.global::<Shell>().get_over() == "idea";
        let i = match r { Ok(i) => i, Err(e) => { let t = if e.status == 405 { "The other computer has an older Phantom that can't do this yet. Update it there first.".to_string() } else { e.text }; return if here { v.set_new_error(t.into()) } else { shell::bad(&t) } } };
        v.set_new_idea("".into()); v.set_new_note("".into()); let id = i.s("id").to_string(); let put = i.clone(); store::patch(PATH, move |d| if let Some(l) = d["ideas"].as_array_mut() && !l.iter().any(|x| x["id"] == put["id"]) { l.push(put) }); store::load("/api/state");
        if video { let none = json!({ "decision": "", "reason": "" }); S.with_borrow_mut(|s| { s.undo.push((i.clone(), none)); s.last = Some((i.clone(), "Yes".into())) }); if here { shell::new_video(Some(i)) } return refresh() }
        // Show it, whatever was picked before, and go back to where he was once it's decided
        let was = store::peek(PATH).and_then(|d| { let m = mine(&d); let o = open(&m); o.get(at(&o)).filter(|i| i.s("source_type") != MINE).map(|i| i.s("id").to_string()) });
        S.with_borrow_mut(|s| { if s.before.is_none() { s.before = was } s.want = id; if s.source != MINE { s.source.clear() } if s.filter != "all" { s.filter = "open".into() } s.show = 60 }); v.set_query("".into()); v.set_reason("".into()); if here { shell::over("") } refresh()
    })
}
pub fn key(k: &str) -> bool {
    if k == "a" { add(); return true }
    let one = !S.with_borrow(|s| s.list);
    match k { "y" if one => decide("Yes"), "n" if one => decide("No"), "m" if one => decide("Maybe"), "r" if one => if let Some(a) = app() { let v = a.global::<Ideas>(); v.set_why_tick(v.get_why_tick().wrapping_add(1)) }, "j" | "ArrowRight" => return step(1), "k" | "ArrowLeft" => return step(-1), "z" => back(), _ => return false } true
}
fn find(id: &str) -> Option<Value> { store::peek(PATH)?.a("ideas").iter().find(|i| i.s("id") == id).cloned() }
pub fn hook(a: &App) {
    let v = a.global::<Ideas>(); v.on_add(add); v.on_save(save); v.on_retry(|| store::load(PATH)); v.on_set_one(|one| { S.with_borrow_mut(|s| { s.list = !one; s.show = 60 }); super::set_setting("ideasView", if one { "one" } else { "list" }); if one { drop_rows("ideas/rows") } refresh() });
    v.on_set_source(|k| { S.with_borrow_mut(|s| { s.source = k.into(); s.want.clear(); s.show = 60 }); refresh() }); v.on_go(|id| { S.with_borrow_mut(|s| s.want = id.into()); refresh() }); v.on_decide(|d| decide(&d)); v.on_undo(back); v.on_see_yes(|| { S.with_borrow_mut(|s| { s.filter = "Yes".into(); s.list = true }); refresh() });
    v.on_make_last(|| if let Some((i, _)) = S.with_borrow(|s| s.last.clone()) { shell::new_video(Some(i)) }); v.on_make(|id| if let Some(i) = find(&id) { shell::new_video(Some(i)) });
    v.on_set_filter(|k| { S.with_borrow_mut(|s| { s.filter = k.into(); s.show = 60 }); refresh() }); v.on_searched(|| { S.with_borrow_mut(|s| s.show = 60); refresh() }); v.on_show_more(|| { S.with_borrow_mut(|s| s.show += 60); refresh() });
    v.on_mark(|id, d| if let Some(i) = find(&id) { let was = send(&i, json!({ "decision": if i.s("decision") == d.as_str() { "" } else { d.as_str() } })); S.with_borrow_mut(|s| s.undo.push((i, was))) });
}
