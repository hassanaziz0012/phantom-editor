//! Phantom Editor, the app: one program that is the engine (`serve`) or the window.
mod json; mod net; mod ui;

fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    if let Some(p) = args.iter().position(|a| a == "--port").and_then(|i| args.get(i + 1)).and_then(|p| p.parse().ok()) { net::PORT.store(p, std::sync::atomic::Ordering::Relaxed) }
    ui::start(args.iter().find(|a| a.starts_with('/')).cloned())
}
