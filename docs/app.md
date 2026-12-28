# Phantom app

A small desktop window on top of the `phantom` commands, with a tray icon. It runs on the PC
(`arch`, where the videos are) and on the laptop (`hassan-laptop`).

## Install

On each computer, in the repo (after `./install.sh` and `uv sync`):

```bash
phantom app install --role pc --peer hassan-laptop     # on the PC
phantom app install --role laptop --peer arch          # on the laptop
```

If a package is missing it prints the `sudo pacman -S --needed ...` line. The laptop must be able
to run `ssh arch` without a password prompt.

This sets up the engine as a user service (`phantom-app`), a launcher entry, the icon and the tray
at login. It is safe to run again. `phantom app install --uninstall` removes them and keeps your
settings and data.

| Command | Does |
|---|---|
| `phantom app` | Open the window (starts the engine if needed) |
| `phantom app open videos` | Open it on a page |
| `phantom app status` | Engine, other computer, last sync, conflicts |
| `phantom app serve --demo --port 8799` | Try it with fake data |

## Window and tray

* Closing the window frees its memory. The tray stays.
* Tray menu: **Open**, today's count, **Quit** (closes the window and tray; the engine keeps working).
* Opening it again raises the window you already have.
* Web links open in your browser. `phantom app open --dev` allows the web inspector.
* No tray? Your panel needs to show AppIndicator / StatusNotifier icons, and
  `libayatana-appindicator` must be installed.

## Two computers

While the PC is on, the laptop shows the PC's state and your clicks run there. While it is off:

* You see the last known state.
* Edits are made on the laptop and copied over later.
* Jobs wait and are sent once when the PC is back. Uploads and posts are not queued: press the
  button again when the PC is on.
* Finished videos and Shorts play as small previews, if the PC made them while it was on.

**Popups.** The PC decides what is worth one and the laptop shows the same popup, once. If the
PC's desktop reports that you are using it, the laptop stays quiet. Some desktops don't report
this, and then both computers show it.

## Sync rules

The laptop copies the small files of each video both ways: every minute, shortly after an edit,
and when something changes on the PC. Videos, audio, hidden files, `node_modules`, `broll/`
folders and files over 20 MB are not copied.

* **Changed on one side:** copied to the other.
* **Changed on both:** the newer one wins. The other is kept next to it as
  `<name>.conflict-<computer>-<time>`. Delete it when you no longer need it.
* **Deleted on one side:** it is not deleted on the other, and never comes back on the side where
  you deleted it. This includes whole videos removed by `phantom projects cleanup`.
* **A file written in the last 10 seconds** waits for the next round.
* **Replaced files** are kept for 30 days in `~/.local/share/phantom-app/sync-backups/`.
* A `raw.mp4` that is only on the laptop is sent to the PC once it has stopped changing (and after
  its `mistakes.txt`). An interrupted transfer carries on where it stopped. The laptop keeps its copy.

**Before the first sync**, delete old project folders on the laptop that you don't want on the PC:
the first round merges both folders.

## Troubleshooting

```bash
phantom app status
systemctl --user status phantom-app
journalctl --user -u phantom-app -n 50
systemctl --user restart phantom-app     # running jobs keep going
```

| Problem | What to do |
|---|---|
| "Phantom is not running" | Restart the service and read the log above |
| Laptop says the PC is off, but it is on | Run `ssh -o BatchMode=yes arch true`; if it asks or fails, fix ssh first. Then press refresh |
| "The projects folder ... is not the one synced before" | Mount the disk. If you really moved or replaced the folder, delete `~/.local/share/phantom-app/sync-state.json` on the laptop. Differing files then become conflict copies |
| Deleted videos came back | The sync record was removed or the folder was new. Delete them again on both computers |
| Nothing opens from the app (folder, browser) | The service has no desktop session: run `systemctl --user import-environment DISPLAY WAYLAND_DISPLAY XDG_CURRENT_DESKTOP`, then restart it |
| No sound or video in the player | Install `gst-libav`, `gst-plugins-good`, `gst-plugin-va` |
| Window shows nothing | Try `WEBKIT_DISABLE_DMABUF_RENDERER=1 phantom app` (some graphics drivers need it) |
