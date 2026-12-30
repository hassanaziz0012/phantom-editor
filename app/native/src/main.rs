//! Phantom Editor, the app: one program that is the engine (`serve`), the window, or a look at how the engine is (`--status`).
mod engine; mod json; mod net; mod ui;
use json::J;

/// 1.2.3 in a release (app/shell/release-app.sh), 1.2.3-4-gabc1234 when it's built here from later code, 0.0.0 before the first release.
pub const VERSION: &str = match option_env!("PHANTOM_VERSION") { Some(v) => v, None => "0.0.0" };

fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect(); let port = args.iter().position(|a| a == "--port").and_then(|i| args.get(i + 1)).cloned().or_else(|| std::env::var("PHANTOM_APP_PORT").ok());
    if args.iter().any(|a| a == "--version") { return println!("Phantom {VERSION}") }
    if args.first().is_some_and(|a| a == "serve") { std::process::exit(engine::serve(args.iter().any(|a| a == "--demo"), port.and_then(|p| p.parse().ok()))) }
    if let Some(p) = port.and_then(|p| p.parse().ok()) { net::PORT.store(p, std::sync::atomic::Ordering::Relaxed) }
    if args.iter().any(|a| a == "--status") { std::process::exit(status()) } ui::start(&args)
}
fn status() -> i32 {
    let Ok(s) = net::ask("GET", "/api/state", None) else { println!("Engine: not running (systemctl --user status phantom-app.service)"); return 1 }; let m = &s["machine"];
    println!("Engine: running on {} ({}, {}), version {}", net::address(""), json::or(m.s("role"), "?"), json::or(m.s("name"), "?"), json::or(m["app"].s("version"), "?")); let p = &m["peer"];
    if p.is_object() { println!("{}: {}, last sync {}, {} conflict(s)", p.s("name"), if p.b("online") { "online" } else { "offline" }, json::or(p.s("last_sync"), "never"), p.i("conflicts")); for (label, key) in [("Problem", "problem"), ("Conflict", "conflict_files"), ("Deleted", "deleted")] { for v in p[key].as_array().cloned().unwrap_or_else(|| vec![p[key].clone()]) { if !v.text().is_empty() { println!("  {label}: {}", v.text()) } } } }
    println!("Today: {}", s["counts"].i("today")); 0
}
