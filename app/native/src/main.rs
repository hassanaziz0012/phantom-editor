//! Phantom Editor, the app: one program that is the engine (`serve`) or the window.
mod json; mod net; mod ui;

fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let port = args.iter().position(|a| a == "--port").and_then(|i| args.get(i + 1)).cloned().or_else(|| std::env::var("PHANTOM_APP_PORT").ok());
    if let Some(p) = port.and_then(|p| p.parse().ok()) { net::PORT.store(p, std::sync::atomic::Ordering::Relaxed) }
    ui::start(&args)
}
