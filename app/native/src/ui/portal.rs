//! Things only the desktop can do: choosing a file.
use std::{collections::HashMap, path::PathBuf};
use zbus::{blocking::{Connection, Proxy}, zvariant::{OwnedObjectPath, OwnedValue, Value}};

/// What he chose, nothing if he changed his mind, or None when the desktop has no chooser to show.
pub fn pictures() -> Option<Vec<PathBuf>> { choose("Choose pictures", true, vec![("Pictures", vec![(1, "image/png"), (1, "image/jpeg"), (1, "image/webp")])], "") }
/// One text to read, starting in this folder.
pub fn script(folder: &str) -> Option<PathBuf> { choose("Choose an outline to read", false, vec![("Markdown", vec![(0, "*.[mM][dD]"), (0, "*.[mM][aA][rR][kK][dD][oO][wW][nN]")]), ("All files", vec![(0, "*")])], folder).map(|f| f.into_iter().next().unwrap_or_default()) }
fn choose(title: &str, many: bool, filters: Vec<(&str, Vec<(u32, &str)>)>, folder: &str) -> Option<Vec<PathBuf>> {
    let c = Connection::session().ok()?; let me = c.unique_name()?.trim_start_matches(':').replace('.', "_"); let token = format!("phantom{}", std::process::id());
    let path = format!("/org/freedesktop/portal/desktop/request/{me}/{token}"); let answer = Proxy::new(&c, "org.freedesktop.portal.Desktop", path, "org.freedesktop.portal.Request").ok()?; let mut said = answer.receive_signal("Response").ok()?;
    let mut options: HashMap<&str, Value> = HashMap::from([("handle_token", Value::from(token)), ("multiple", many.into()), ("filters", filters.into())]);
    if !folder.is_empty() { options.insert("current_folder", [folder.as_bytes(), b"\0"].concat().into()); }
    let portal = Proxy::new(&c, "org.freedesktop.portal.Desktop", "/org/freedesktop/portal/desktop", "org.freedesktop.portal.FileChooser").ok()?;
    let _: OwnedObjectPath = portal.call("OpenFile", &("", title, options)).ok()?;
    let (code, mut found): (u32, HashMap<String, OwnedValue>) = said.next()?.body().deserialize().ok()?; if code != 0 { return Some(vec![]) } // cancelled, or its window closed
    let uris: Vec<String> = found.remove("uris")?.try_into().ok()?; Some(uris.iter().filter_map(|u| Some(PathBuf::from(crate::net::dec(u.strip_prefix("file://")?)))).collect())
}
