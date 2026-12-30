//! Light or dark: his pick, or the desktop's setting, which the toolkit reads from the desktop portal and follows. The colours are in ../../ui/theme.slint.
use super::*;

pub const PICKS: [(&str, &str, &str); 3] = [("light", "Light theme", "light"), ("dark", "Dark theme", "dark"), ("system", "Same theme as this computer", "settings")];
pub fn now() -> String { let t = settings("theme"); if PICKS.iter().any(|p| p.0 == t) { t } else { "system".into() } }
pub fn set(t: &str) { set_setting("theme", t); if let Some(a) = app() { a.global::<Look>().set_want(t.into()) } }
/// GNOME's Light style says "no preference", not "light". Elsewhere that means nobody chose, and the app stays dark.
fn silent_is_light(desktop: &str) -> bool { desktop.split(':').any(|d| d.to_ascii_uppercase().starts_with("GNOME")) }
/// What the desktop says now, and from now on. One listener for as long as the program runs, also while only the tray is there.
fn listen(a: &App) {
    thread_local! { static D: RefCell<Option<Desktop>> = const { RefCell::new(None) }; }
    D.with_borrow_mut(|d| {
        if d.is_none() && let Ok(n) = Desktop::new() { let w = n.as_weak(); n.on_said(move || if let (Some(a), Some(d)) = (app(), w.upgrade()) { a.global::<Look>().set_desktop(d.get_says()) }); *d = Some(n) }
        if let Some(d) = d { a.global::<Look>().set_desktop(d.get_says()) }
    })
}
/// Where the app draws its own title bar, that follows too.
pub fn frame(a: &App) { use slint::winit_030::{WinitWindowAccessor, winit::window::Theme}; let t = if a.global::<Look>().get_light() { Theme::Light } else { Theme::Dark }; a.window().with_winit_window(|w| w.set_theme(Some(t))); }
pub fn hook(a: &App) {
    let l = a.global::<Look>(); l.set_silent_is_light(silent_is_light(&std::env::var("XDG_CURRENT_DESKTOP").unwrap_or_default())); l.set_want(now().into()); listen(a);
    let w = a.as_weak(); l.on_turned(move || if let Some(a) = w.upgrade() { frame(&a) });
}

#[cfg(test)]
mod tests {
    #[test] fn only_gnome_is_light_when_it_says_nothing() { for (d, light) in [("GNOME", true), ("ubuntu:GNOME", true), ("GNOME-Classic:GNOME", true), ("KDE", false), ("Hyprland", false), ("", false)] { assert_eq!(super::silent_is_light(d), light, "{d}") } }
}
