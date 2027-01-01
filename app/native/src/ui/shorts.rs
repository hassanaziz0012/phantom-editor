//! The Shorts desk: pick candidates, then approve what was rendered.
use super::*;
use super::player::Film;
use crate::json::or;

#[derive(Default)] struct State { seen: Vec<String>, at: String, edit: Option<String>, undo: Vec<(Value, Value)>, plays: bool, wide: bool, broll: bool, list: Vec<String>, films: String, film: Film }
// edit: the Short whose title he is typing
thread_local! { static S: RefCell<State> = RefCell::default(); }
const PATH: &str = "/api/shorts";
fn approving() -> bool { shell::part(1) == "approve" }
fn key_of(c: &Value) -> String { format!("{}/{}", c.s("project"), c.s("id")) }
fn candidate(c: &Value) -> bool { matches!(c.s("status"), "" | "Candidate") }
fn open(c: &Value, approve: bool) -> bool { if approve { c.s("status") == "Rendered" && c.s("decision") != "Discarded" } else { !c.b("decision") && candidate(c) } }
fn said(c: &Value, approve: bool) -> &str { if open(c, approve) { "" } else { c.s(if approve { "status" } else { "decision" }) } }
fn score(v: &Value) -> String { v.as_f64().map_or("–".into(), |x| if x.fract() == 0. { format!("{x:.0}") } else { x.to_string() }) }

pub fn enter() { let at = shell::part(2); S.with_borrow_mut(|s| { let plays = s.plays; *s = State { at, plays, ..Default::default() } }) }
/// The queue: open ones and those decided since it was opened, so it doesn't jump.
fn queue(d: &Value, approve: bool) -> Vec<&Value> {
    let mut l: Vec<&Value> = S.with_borrow(|s| d.a("clips").iter().filter(|c| open(c, approve) || s.seen.contains(&key_of(c))).collect()); let mut best: HashMap<&str, f64> = HashMap::new(); for c in &l { let b = best.entry(c.s("project")).or_insert(0.); *b = b.max(c.f("score").unwrap_or(0.)) }
    l.sort_by(|a, b| best[b.s("project")].total_cmp(&best[a.s("project")]).then_with(|| a.s("project").cmp(b.s("project"))).then_with(|| a.f("rank").unwrap_or(99.).total_cmp(&b.f("rank").unwrap_or(99.)))); l
}
fn current<'a>(l: &[&'a Value], approve: bool) -> Option<&'a Value> { let at = S.with_borrow(|s| s.at.clone()); l.iter().find(|c| !at.is_empty() && (key_of(c) == at || c.s("id") == at)).or_else(|| l.iter().find(|c| open(c, approve))).copied() }
fn now() -> Option<(Rc<Value>, Value)> { let d = store::peek(PATH)?; let c = current(&queue(&d, approving()), approving())?.clone(); Some((d, c)) }

pub fn fill(a: &App) {
    let v = a.global::<Shorts>(); let d = store::data(PATH); v.set_trouble(if d.is_none() { store::error(PATH).map_or(String::new(), |e| e.text) } else { String::new() }.into()); let Some(d) = d else { return v.set_ready(false) };
    let approve = approving(); let mode = if approve { "approve" } else { "pick" }; let clips = d.a("clips"); if v.get_mode() != mode { save_draft(); S.with_borrow_mut(|s| { s.seen.clear(); s.at = shell::part(2) }) } v.set_mode(mode.into());
    let n = |f: &dyn Fn(&&Value) -> bool| clips.iter().filter(f).count(); v.set_tabs(rows("shorts/tabs", vec![TabItem { key: "pick".into(), text: "Pick".into(), count: n(&|c| open(c, false)).to_string().into() }, TabItem { key: "approve".into(), text: "Approve".into(), count: n(&|c| open(c, true)).to_string().into() }]));
    let w = d.i("pending_writes"); v.set_saving(if w > 0 { format!("Saving {w} to the sheet") } else { String::new() }.into()); v.set_problem(d.s("error").into());
    let list = queue(&d, approve); let left = list.iter().filter(|c| open(c, approve)).count(); let cur = current(&list, approve); let batch = batch(&d, approve).len(); v.set_batch(match (batch, approve) { (0, _) => String::new(), (n, true) => format!("Schedule approved ({n})"), (n, false) => format!("Render selected ({n})") }.into()); v.set_batch_go(left == 0);
    let mut last = ""; v.set_queue(rows("shorts/queue", list.iter().map(|c| { let head = if c.s("project") != last { c.s("project") } else { "" }; last = c.s("project"); let s = said(c, approve); ClipRow { head: head.into(), id: key_of(c).into(), title: or(c.s("title"), c.s("hook_line")).into(), score: score(&c["score"]).into(), dur: format::clock(c.f("duration"), false).into(), said: s.into(), yes: s == if approve { "Approved" } else { "Selected" } } }).collect()));
    S.with_borrow_mut(|s| s.list = list.iter().map(|c| key_of(c)).collect()); v.set_at(cur.and_then(|c| list.iter().position(|x| std::ptr::eq(*x, c))).map_or(-1, |i| i as i32)); v.set_some_left(left > 0); v.set_left(if left > 0 { format!("{left} to go") } else { "All decided".into() }.into());
    if let Some(c) = cur {
        let s = said(c, approve); v.set_state(if s.is_empty() { "" } else if s == if approve { "Approved" } else { "Selected" } { "yes" } else { "no" }.into());
        // A pick has a small file of its own, cut out of the long video. Until that's made, the long video itself plays, from part to part
        let (own, cut) = (c.b("media"), c.b("preview")); let url = c.s(if own { "media" } else if cut { "preview" } else { "source_media" }); v.set_own(own); v.set_no_media(if url.is_empty() { "The video for this Short is on the PC." } else { "" }.into());
        let parts: Vec<(f64, f64)> = if own { vec![] } else if c.a("segments").is_empty() { vec![(0., c.f("duration").unwrap_or(0.))] } else { c.a("segments").iter().map(|s| (s.f("start").unwrap_or(0.), s.f("end").unwrap_or(0.))).collect() };
        let all: f64 = parts.iter().map(|p| p.1 - p.0).sum(); let mut t = 0.; v.set_joins(rows("shorts/joins", parts.iter().take(parts.len().saturating_sub(1)).map(|p| { t += p.1 - p.0; (t / all) as f32 }).collect()));
        let (wide, plays, edit, before) = S.with_borrow_mut(|s| { let before = (s.films == key_of(c)).then(|| s.film.clone()); if before.is_none() { s.films = key_of(c); s.wide = false } (s.wide, s.plays, s.edit == Some(key_of(c)), before) }); v.set_wide(wide);
        let p = a.global::<Play>(); let begun = p.get_open() && (p.get_playing() || p.get_at() > 0.); // one he's watching isn't swapped under him
        let (url, length, parts) = match before.filter(|b| begun && !b.url.is_empty() && !url.is_empty()) { Some(b) => (b.url, b.length, b.parts), None => (if url.is_empty() { String::new() } else { format!("{url}#{}", c.s("id")) }, if own { c.f("duration").unwrap_or(0.) } else { all }, if cut { vec![] } else { parts }) };
        let film = Film { url, length, parts, cover: !wide, play: plays, ..Default::default() }; S.with_borrow_mut(|s| s.film = film.clone()); player::show((!film.url.is_empty()).then_some(film));
        v.set_title(or(c.s("title"), "No title yet").into()); v.set_edit(edit); v.set_hook(if c.b("hook_line") && c.s("hook_line") != c.s("title") { format!("\"{}\"", c.s("hook_line")) } else { String::new() }.into()); v.set_clip_problem(if c.b("problem") { format!("Not approved. The check found: {}", c.s("problem")) } else { String::new() }.into());
        v.set_score(score(&c["score"]).into()); v.set_verdict(c.s("verdict").into()); v.set_scores(rows("shorts/scores", [("hook", "Hook"), ("alone", "Stands alone"), ("payoff", "Payoff"), ("pull", "Pull")].iter().filter_map(|(k, n)| { let x = c["scores"].f(k)?; Some(ScoreRow { name: (*n).into(), v: (x / if x > 10. { 100. } else { 10. }).min(1.) as f32, text: score(&c["scores"][*k]).into() }) }).collect()));
        v.set_reason(c.s("reason").into()); v.set_idea(if c.s("idea") != c.s("title") && c.s("idea") != c.s("reason") { c.s("idea") } else { "" }.into()); v.set_said(c.s("transcript").into()); v.set_from(c.s("project").into()); v.set_from_times(c.s("source_times").into());
    } else { player::close(); v.set_no_media("".into()) }
    v.set_ready(true)
}
/// Change a clip here at once and on the engine; gives back what it was, for undo.
fn send(c: &Value, change: Value) -> Value {
    let before: Value = change.as_object().unwrap().keys().map(|k| (k.clone(), if c[k].is_null() { "".into() } else { c[k].clone() })).collect::<serde_json::Map<_, _>>().into(); let key = key_of(c);
    let put = move |x: &Value| store::patch(PATH, |d| if let Some(l) = d["clips"].as_array_mut() { for y in l.iter_mut().filter(|y| key_of(y) == key) { for (k, v) in x.as_object().unwrap() { y[k] = v.clone() } } });
    put(&change); let b = before.clone(); api("PATCH", format!("{PATH}/{}/{}", net::enc(c.s("project")), net::enc(c.s("id"))), Some(change), move |r| match r { Ok(_) => store::load("/api/state"), Err(e) => { put(&b); shell::oops(&e) } }); before
}
fn decide(yes: bool) {
    stop_typing(); let (Some((d, c)), approve) = (now(), approving()) else { return }; let list = queue(&d, approve); let key = key_of(&c); let n = list.iter().position(|x| key_of(x) == key).unwrap_or(0);
    let next = list[n + 1..].iter().chain(&list[..n]).find(|x| open(x, approve)).map(|x| key_of(x)); S.with_borrow_mut(|s| { if !s.seen.contains(&key) { s.seen.push(key.clone()) } s.at = next.unwrap_or(key) });
    let word = match (approve, yes) { (false, true) => "Selected", (false, false) => "Discarded", (true, true) => "Approved", _ => "Rejected" }; let was = send(&c, if approve { json!({ "status": word }) } else { json!({ "decision": word }) }); S.with_borrow_mut(|s| s.undo.push((c, was)))
}
pub fn back() {
    let Some((c, was)) = S.with_borrow_mut(|s| s.undo.pop()) else { return shell::note("Nothing to undo", "") }; let key = key_of(&c);
    if !was["title"].is_null() && S.with_borrow(|s| s.edit.as_ref() == Some(&key)) { set_edit(false) } else { stop_typing() } // the old title is what he wants back, not the one he's typing
    // A rendered clip can only be put back as undecided; the engine takes that as an empty value
    let live = store::peek(PATH).and_then(|d| d.a("clips").iter().find(|x| key_of(x) == key).cloned()).unwrap_or(c); S.with_borrow_mut(|s| s.at = key); send(&live, was);
}
/// The title he was typing is saved wherever he goes next; only Escape drops it.
fn save_draft() {
    let (Some(key), Some(a)) = (S.with_borrow_mut(|s| s.edit.take()), app()) else { return }; let Some(c) = store::peek(PATH).and_then(|d| d.a("clips").iter().find(|c| key_of(c) == key).cloned()) else { return };
    if let Some(t) = new_title(&a.global::<Shorts>().get_draft(), c.s("title")) { let was = send(&c, json!({ "title": t })); S.with_borrow_mut(|s| s.undo.push((c, was))) }
}
fn new_title(draft: &str, now: &str) -> Option<String> { let t = draft.trim(); (!t.is_empty() && t != now).then(|| t.into()) }
fn stop_typing() { if S.with_borrow(|s| s.edit.is_some()) { save_draft(); set_edit(false) } }
pub fn leave() { save_draft() }
fn step(d: i32) { stop_typing(); let Some((_, c)) = now() else { return }; let key = key_of(&c); S.with_borrow_mut(|s| if let Some(i) = s.list.iter().position(|k| *k == key) && let Some(k) = s.list.get((i as i32 + d).max(0) as usize) { s.at = k.clone() }); refresh() }
fn toggle() { let on = app().is_some_and(|a| a.global::<Play>().get_playing()); S.with_borrow_mut(|s| s.plays = !on); player::toggle() }
fn set_edit(on: bool) { let mut edit = None; if on && let (Some(a), Some((_, c))) = (app(), now()) { edit = Some(key_of(&c)); let v = a.global::<Shorts>(); v.set_draft(c.s("title").into()); v.set_draft_length(c.s("title").chars().count() as i32) } S.with_borrow_mut(|s| s.edit = edit); refresh(); if !on && let Some(a) = app() { a.invoke_refocus() } }
pub fn key(k: &str) -> bool { match k { "s" | "a" => decide(true), "d" | "x" => decide(false), "j" | "ArrowDown" => step(1), "k" | "ArrowUp" => step(-1), " " => toggle(), "ArrowLeft" => player::seek_part(player::at_part() - 3.), "ArrowRight" => player::seek_part(player::at_part() + 3.), "z" => back(), "e" => set_edit(true), _ => return false } true }
fn batch(d: &Value, approve: bool) -> Vec<&Value> { d.a("clips").iter().filter(|c| if approve { c.s("status") == "Approved" } else { c.s("decision") == "Selected" && candidate(c) }).collect() }
fn by_project<'a>(l: &[&'a Value]) -> Vec<(&'a str, Vec<&'a Value>)> { let mut o: Vec<(&str, Vec<&Value>)> = vec![]; for c in l { match o.iter_mut().find(|x| x.0 == c.s("project")) { Some(x) => x.1.push(c), None => o.push((c.s("project"), vec![c])) } } o }
fn open_batch() {
    let (Some(a), Some(d), post) = (app(), store::peek(PATH), approving()) else { return }; let l = batch(&d, post); let v = a.global::<Shorts>(); let many = format::plural(l.len(), "Short"); v.set_batch_post(post); S.with_borrow_mut(|s| s.broll = true); v.set_broll(true); // without it a Short gets the long video's B-roll, which is made for a wide picture
    v.set_batch_title(if post { format!("Schedule {many} on YouTube") } else { format!("Render {many}") }.into()); v.set_batch_say(if post { "These upload now as private and go public two a day, in the next free slots." } else { "These get rendered on the PC. They come back here to approve." }.into()); v.set_batch_yes(if post { format!("Upload and schedule {}", l.len()) } else { "Start rendering".into() }.into());
    v.set_batch_parts(rows("shorts/batch", by_project(&l).iter().enumerate().map(|(i, (p, c))| BatchPart { name: (*p).into(), clips: rows(&format!("shorts/batch{i}"), c.iter().map(|c| BatchClip { title: or(c.s("title"), c.s("hook_line")).into(), dur: format::clock(c.f("duration"), false).into() }).collect()) }).collect())); shell::over("batch")
}
fn start() {
    let (Some(d), post, broll) = (store::peek(PATH), approving(), S.with_borrow(|s| s.broll)) else { return }; let l = batch(&d, post); let by = by_project(&l); shell::over("");
    if post { let mut argv = vec!["shorts", "post", "yt"]; argv.extend(by.iter().map(|b| b.0)); return start_job(json!({ "type": "command", "argv": argv, "title": format!("Schedule {} on YouTube", format::plural(l.len(), "Short")) }), false, |_| {}) }
    for (p, _) in by { start_job(if broll { json!({ "type": "claude", "task": "shorts_broll", "project": p, "title": format!("Render Shorts with B-roll: {p}") }) } else { json!({ "type": "command", "argv": ["shorts", "make", p, "--selected"], "project": p, "title": format!("Render Shorts: {p}") }) }, false, |_| {}) }
}
pub fn hook(a: &App) {
    let v = a.global::<Shorts>(); v.on_retry(|| store::load(PATH)); v.on_set_mode(|m| shell::go(&format!("/shorts/{m}"))); v.on_pick(|i| { stop_typing(); S.with_borrow_mut(|s| if let Some(k) = s.list.get(i as usize) { s.at = k.clone() }); refresh() }); v.on_decide(decide); v.on_undo(back); v.on_toggle(toggle);
    v.on_seek(|x| { let l = app().map_or(0., |a| a.global::<Play>().get_length()); player::seek_part((x * l) as f64) }); v.on_set_wide(|w| { S.with_borrow_mut(|s| s.wide = w); refresh() }); v.on_set_edit(set_edit);
    v.on_typed(|| if let Some(a) = app() { let v = a.global::<Shorts>(); let t = v.get_draft(); if t.contains('\n') { v.set_draft(t.replace('\n', "").into()) } v.set_draft_length(t.chars().count() as i32) });
    v.on_save_title(|| if S.with_borrow(|s| s.edit.is_some()) { save_draft(); later(0, || set_edit(false)) });
    v.on_open_batch(open_batch); v.on_set_broll(|b| { S.with_borrow_mut(|s| s.broll = b); if let Some(a) = app() { a.global::<Shorts>().set_broll(b) } }); v.on_start(start);
}
#[cfg(test)] mod tests { use super::new_title; #[test] fn a_typed_title_is_saved_when_it_differs() { assert_eq!(new_title(" New one ", "Old"), Some("New one".into())); assert_eq!(new_title("Old ", "Old"), None); assert_eq!(new_title("  ", "Old"), None) } }
