//! Every phantom command, for the rare things without a screen.
use super::*;

const PATH: &str = "/api/commands";
#[derive(Default)] struct State { at: String, job: String, keys: Vec<String> }
thread_local! { static S: RefCell<State> = RefCell::default(); }
/// Split like a shell would: quotes keep words together. None when a quote isn't closed.
pub fn words(s: &str) -> Option<Vec<String>> {
    let (mut out, mut cur, mut q, mut any) = (vec![], String::new(), None, false); let mut c = s.chars().peekable();
    while let Some(x) = c.next() { match q { Some(e) if x == e => q = None, Some('"') if x == '\\' && matches!(c.peek(), Some('"' | '\\')) => cur.push(c.next().unwrap()), Some(_) => cur.push(x), None => match x { '"' | '\'' => { q = Some(x); any = true } '\\' if c.peek().is_some() => cur.push(c.next().unwrap()), x if x.is_whitespace() => { if !cur.is_empty() || any { out.push(std::mem::take(&mut cur)) } any = false } x => cur.push(x) } } }
    if !cur.is_empty() || any { out.push(cur) } if q.is_some() { None } else { Some(out) }
}
fn full(c: &Value) -> String { [c.s("group"), c.s("name")].iter().filter(|x| !x.is_empty()).copied().collect::<Vec<_>>().join(" ") }
pub fn enter() { S.set(State::default()); if let Some(a) = app() { let v = a.global::<Commands>(); v.set_query("".into()); v.set_args("".into()) } }

pub fn fill(a: &App) {
    let v = a.global::<Commands>(); let d = store::data(PATH); v.set_trouble(if d.is_none() { store::error(PATH).map_or(String::new(), |e| e.text) } else { String::new() }.into()); let Some(d) = d else { return v.set_ready(false) };
    let q = v.get_query().to_lowercase(); let w: Vec<&str> = q.split_whitespace().collect(); let hits: Vec<&Value> = d.a("commands").iter().filter(|c| { let t = format!("{} {}", full(c), c.s("usage")).to_lowercase(); w.iter().all(|x| t.contains(x)) }).collect(); let mut g = None;
    v.set_rows(rows("commands/rows", hits.iter().map(|c| { let head = if g != Some(c.s("group")) { if c.s("group").is_empty() { "general" } else { c.s("group") } } else { "" }; g = Some(c.s("group")); CommandRow { head: head.into(), key: full(c).into(), name: c.s("name").into(), note: if c.b("publishes") { "publishes" } else if c.b("interactive") { "terminal" } else { "" }.into() } }).collect()));
    let at = S.with_borrow_mut(|s| { s.keys = hits.iter().map(|c| full(c)).collect(); s.at.clone() }); let Some(c) = hits.iter().find(|c| full(c) == at).or(hits.first()) else { return v.set_ready(true) }; let name = full(c);
    if v.get_at() != name.as_str() { v.set_args("".into()); S.with_borrow_mut(|s| s.job.clear()) } v.set_at(name.as_str().into()); v.set_name(name.into()); v.set_usage(crate::json::or(c.s("usage"), "Takes no options.").into()); v.set_terminal(c.b("interactive")); v.set_publishes(c.b("publishes")); v.set_needs(c.b("needs_args"));
    let argv = words(&v.get_args()); v.set_open_quote(argv.is_none()); v.set_can(argv.is_some_and(|a| !c.b("needs_args") || !a.is_empty()));
    let id = S.with_borrow(|s| s.job.clone()); if id.is_empty() { v.set_job("".into()); jobs::log(None) } else if let Some(j) = store::data("/api/jobs").as_ref().and_then(|d| d.a("jobs").iter().find(|j| j.s("id") == id)) { v.set_job(if j.s("status") == "done" { "Finished" } else { jobs::word(j.s("status")) }.into()); v.set_asks(j.s("status") == "needs_answer"); a.global::<Jobs>().set_question(j.s("question").into()); jobs::log(Some(j)) }
    v.set_ready(true)
}
fn go() {
    let (Some(a), Some(d)) = (app(), store::peek(PATH)) else { return }; let v = a.global::<Commands>(); let name = v.get_name().to_string(); let Some(c) = d.a("commands").iter().find(|c| full(c) == name) else { return }; let Some(argv) = words(&v.get_args()).filter(|a| !c.b("needs_args") || !a.is_empty()) else { return };
    let line = format!("phantom {name} {}", v.get_args()).trim().to_string(); let title = line.trim_start_matches("phantom ").to_string(); let public = c.b("publishes") && !argv.iter().any(|a| a == "--dry-run" || a == "--help"); let argv: Vec<String> = name.split(' ').map(String::from).chain(argv).collect();
    let run = move || start_job(json!({ "type": "command", "argv": argv, "title": title }), true, |j| { store::load("/api/jobs"); S.with_borrow_mut(|s| s.job = j.s("id").into()); refresh() });
    if public { shell::confirm(shell::Ask { title: "This goes public".into(), body: "Other people will see the result of this command.".into(), list: vec![line], yes: "Run and publish".into(), ..Default::default() }, move |y| if y { run() }) } else { run() }
}
pub fn hook(a: &App) {
    let v = a.global::<Commands>(); v.on_retry(|| store::load(PATH)); v.on_searched(|| { S.with_borrow_mut(|s| s.at.clear()); refresh() }); v.on_pick(|k| { S.with_borrow_mut(|s| s.at = k.into()); refresh() }); v.on_typed(refresh); v.on_run(go);
    v.on_step(|d| { let at = app().map_or(String::new(), |a| a.global::<Commands>().get_at().into()); S.with_borrow_mut(|s| if let Some(i) = s.keys.iter().position(|k| *k == at) { s.at = s.keys[(i as i32 + d).clamp(0, s.keys.len() as i32 - 1) as usize].clone() }); refresh() });
}
#[cfg(test)] mod tests { use super::words; #[test] fn split() { let v = |a: &[&str]| Some(a.iter().map(|x| x.to_string()).collect::<Vec<_>>()); assert_eq!(words("a \"b c\" 'd e' f\\ g"), v(&["a", "b c", "d e", "f g"])); assert_eq!(words("--x \"\""), v(&["--x", ""])); assert_eq!(words("\"a"), None); assert_eq!(words("\"a\\\"b\""), v(&["a\"b"])); assert_eq!(words("  "), v(&[])) } }
