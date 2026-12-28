//! Things only the desktop can do: choosing a file.
use std::{collections::HashMap, path::PathBuf};
use zbus::{blocking::{Connection, Proxy}, zvariant::{OwnedObjectPath, OwnedValue, Value}};

pub fn pictures() -> Option<Vec<PathBuf>> {
    let c = Connection::session().ok()?; let me = c.unique_name()?.trim_start_matches(':').replace('.', "_"); let token = format!("phantom{}", std::process::id());
    let path = format!("/org/freedesktop/portal/desktop/request/{me}/{token}"); let answer = Proxy::new(&c, "org.freedesktop.portal.Desktop", path, "org.freedesktop.portal.Request").ok()?; let mut said = answer.receive_signal("Response").ok()?;
    let types: Vec<(u32, &str)> = vec![(1, "image/png"), (1, "image/jpeg"), (1, "image/webp")]; let options: HashMap<&str, Value> = HashMap::from([("handle_token", Value::from(token)), ("multiple", true.into()), ("filters", vec![("Pictures", types)].into())]);
    let portal = Proxy::new(&c, "org.freedesktop.portal.Desktop", "/org/freedesktop/portal/desktop", "org.freedesktop.portal.FileChooser").ok()?;
    let _: OwnedObjectPath = portal.call("OpenFile", &("", "Choose pictures", options)).ok()?;
    let (code, mut found): (u32, HashMap<String, OwnedValue>) = said.next()?.body().deserialize().ok()?; if code != 0 { return None }
    let uris: Vec<String> = found.remove("uris")?.try_into().ok()?; Some(uris.iter().filter_map(|u| Some(PathBuf::from(crate::net::dec(u.strip_prefix("file://")?)))).collect())
}
