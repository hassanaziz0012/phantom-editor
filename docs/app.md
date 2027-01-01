# Phantom app

A small, native desktop window on top of the `phantom` commands, with a tray icon. It runs on the PC
(`arch`, where the videos are) and on the laptop (`hassan-laptop`).

## Install

On each computer, in the repo (after `./install.sh` and `uv sync`):

```bash
phantom app install --role pc --peer hassan-laptop     # on the PC
phantom app install --role laptop --peer arch          # on the laptop
```

If a package is missing it prints the `sudo pacman -S --needed ...` line. The laptop must be able
to run `ssh arch` without a password prompt.

It builds the app on your computer. The first time takes several minutes; what it needs for that stays in
`~/.cache/phantom-build` (delete it whenever you like). You only do this once on each computer: from then on [the app updates itself](#updates).

To skip the build on the laptop, copy the PC's program over:

```bash
scp arch:<repo>/app/native/bin/phantom-app /tmp/ && phantom app install --binary /tmp/phantom-app
```

This sets up the engine as a user service (`phantom-app`), a launcher entry, the icon and the tray
at login. It is safe to run again. `phantom app install --uninstall` removes them and keeps your
settings and data.

| Command | Does |
|---|---|
| `phantom app` | Open the window (starts the engine if needed) |
| `phantom app open videos` | Open it on a page |
| `phantom app status` | Engine, other computer |
| `phantom app serve --demo --port 8799` | Try it with fake data |

## Updates

Once a day the app looks for a new release on GitHub. When there is one, a green **Update** button with its version shows at the left of the window.
One click installs it: the app closes for a moment and comes back as the new version. What's new is in **Settings**, where you can also check right away. After it,
**Settings → About Phantom** keeps the change log of the version you have, from its release on GitHub. It's loaded once and stays, also offline.

* If a job or a B-roll render is running, the update waits until it's done.
* The code in the repo goes to the same version (`git merge --ff-only` on `master`), because the `phantom` commands belong to it. Your own changes are
  never touched: if the repo is on another branch, or changes of yours are in the way, it says so and changes nothing.
* The download is checked (size, SHA-256, that it was made from `master`, that it runs here). If the new version doesn't start, the program and the code
  you had are put back.
* Each computer updates itself: press it on the PC and on the laptop.

From a terminal: `phantom app update`, or `phantom app update --check` to only look.

### Making a release

On the PC, by you or any agent (the `release-app` skill tells it how):

```bash
phantom app release                          # what's new since the last one, and which pull requests are still open
phantom app release --notes notes.md         # builds the newest master, tries it, publishes it with that change log
```

`--minor` for new features, `--dry-run` to try without publishing. It always builds what's merged on GitHub, in a folder of its own, whatever is
checked out here. It needs GitHub's command once: `sudo pacman -S --needed github-cli`, then `gh auth login`.

A release has two files: the program (`phantom-app-<version>-x86_64.gz`) and `phantom-app.json`, which says its version, commit, size and SHA-256.

## Window and tray

* Closing the window frees its memory. The tray stays.
* Tray menu: **Open**, today's count, **Quit** (closes the window and tray; the engine keeps working).
* Opening it again raises the window you already have.
* A finger works on the title bar like the left mouse button: drag to move, tap its buttons, double tap to maximize, drag an edge to resize.
* Web links open in your browser.
* No tray? Your panel needs to show StatusNotifier (AppIndicator) icons. GNOME needs an extension for that.

## Light and dark

The app looks the way the computer is set, light or dark, and changes with it while it's open. To pick one yourself, use
**Settings → Appearance**, or `Ctrl K` and type "theme". The pick counts for that computer only.

It asks the desktop through `xdg-desktop-portal`, which GNOME and KDE bring along. Without it the app can't know: it's light on GNOME and dark elsewhere until you pick.

![Today in the light theme](app-light.png)

## Zoom and full screen

| | Touch | Mouse | Keys |
|---|---|---|---|
| Zoom any page (up to 800%) | Pinch | `Ctrl` + wheel | `Ctrl +`, `Ctrl -`, `Ctrl 0` |
| Move around while zoomed | Drag with one or two fingers | Wheel (`Shift` for sideways), or drag with the middle button | |
| Full screen | | | `F11` |

Text stays sharp, and the bar at the bottom shows how far you are and brings you back.
Without `Ctrl`, one click of the wheel scrolls a page as far as in Chrome, and a touchpad as far as in GNOME's own apps (`CLICK` and `PAD` in `app/native/src/ui/zoom.rs`).
Pinching on a touchpad does nothing: the window toolkit doesn't pass it on yet on Linux. Use `Ctrl` and two-finger scrolling.

## Reading while you record

**Read full screen** on a video's Outline tab (or `Ctrl R` there) shows `outline.md` as big words, the line you're
on lit up and always at the same height near the top of the screen. It splits paragraphs into sentences and hides the Markdown marks.

![The reading view at 150%](app-reading.png)

| | |
|---|---|
| Next line | `Space`, `↓`, `Page Down` (also a presenter remote), or tap a line |
| Line before | `↑`, `Page Up` |
| Bigger or smaller words (50% to 2000%) | Pinch, `Ctrl` + wheel, or `+` `-` `0` |
| Scroll freely | Drag, or the wheel |
| Light up one line or all | `F` |
| Close | `Esc` |

Bigger words wrap to the screen, so there's never anything to the side. The size is remembered on each computer.

**Custom outline** next to New video on the Videos page (also in `Ctrl K`) opens any Markdown file on your computer in the same view, for videos
that aren't projects here: Looms, client updates, case studies. Pick **All files** in the chooser for a `.txt`. The file is only read, never
changed or copied, and it isn't added to your videos. Properties at the top, comments, and the marks around quotes and code are left out.

## B-roll renders

While the excalidraw B-roll renders, the video's card (list and board) and its page show a bar with the percent and the minutes left, and the page
says which step it's at. It moves by itself, also on the laptop while the PC renders. Nothing to start or turn on: the render writes
`broll/research/progress.json` every 3 seconds and the app reads it. A render that stops says at which step. When the PC is off, the laptop can't
know how far it is, so it shows no bar.

## Videos without a thumbnail

A video with no thumbnail is at **Needs Thumbnail**, also when it's recorded, edited or finished. Its card says what else is left. The edit and the
B-roll don't wait for it: Today still offers them, and so does the video's page. With the thumbnail in, it moves to where it really is.

## Videos without B-roll

After the edit a video waits at **B-roll** until the render delivers it. **Make B-roll** has Claude do it; if you do it in your own Claude session,
the app sees that it's started and offers nothing. For a video that gets none, press **Skip** on its card or in Today, **Skip B-roll** on its page,
or tick **None for this video** in its Details, which also works before it's recorded. **Undo** in the message takes it back. The upload page
warns when a video has no B-roll yet, but it doesn't stop you.

## Next upload

The card on Today says whether to wait. Put the mouse on its **ⓘ** to see how that's decided: the checks in order, the answer to each, and the
numbers behind it. A click or a tap keeps it open until you click outside it or press `Esc`. The rule itself is in
[Studio](studio.md#when-to-upload-the-next-video).

## Your own ideas

**Add idea** on the Ideas page (or `A`, or "Add your own idea" in `Ctrl K`) takes an idea that isn't in the sheet yet: what the video is about,
and a note or a link if it helps. `Enter` adds it, `Shift Enter` starts a new line. If you close the box halfway, your words are still there the
next time.

* **Add idea** puts it in front of the others, for a Yes, Maybe or No like any idea.
* **Make it a video** saves it as a Yes and goes straight on to naming the video. Idea and note end up in the outline as notes.

It becomes a row at the end of the sheet's Ideas tab with the source type "My idea", so it's on both computers and in whatever else reads the sheet, and
`phantom ideas archive` treats it like the rest. Without internet it waits on this computer and is written later. An idea that's already in the
tab isn't added twice.

If you change an idea or a clip without internet and its row is changed somewhere else meanwhile, the sheet keeps its value and a notification
tells you.

An idea that's in the tab more than once (same words, same source) shows once. Your answer goes to every copy, so it doesn't come back.

## Titles

One click on a title uses it. **Undo** in the message puts the one before back. Every title a video had stays in its
`metadata.json` (`previousTitles`, the latest last), also after a restart: the list marks the previous one, and your own
that aren't among the ideas are under "Titles it had before". Click one to use it again.

## Clips to pick

Every clip on the **Pick** side of Shorts gets a small video file of its own, so it plays without stops, also on the laptop.
Phantom cuts it from `final-face.mp4`, or from `final.mp4` when there is no face-only video, as soon as the clip is in the
sheet: a few seconds of work each, one at a time. Until it's there, the clip plays straight from the long video.

The files are in `~/.cache/phantom-app/picks/`, not in the video's folder. They are about 10 MB each and there are 40 at
most. One goes a day after you select or discard its clip. Your videos, `plan.json` and the finished Shorts are never touched.

## Storage

A video keeps its whole folder until it's on YouTube and its Shorts are too. Seven days after Phantom sees that, **the folder is deleted for good**,
recording included. Nothing is kept and there is no trash. This happens on the PC.

Until then the day shows on the video, on **Today** and in **Settings → Storage**. **Keep** saves the folder for as long as you like. **Don't keep**
starts the seven days over.

A video stays, with no end date, while it has no Shorts on YouTube, while a Short you picked isn't out yet, while a post or email
about it is neither sent nor dismissed, or while it needs a new title and thumbnail.
Clips you never decided on don't hold it, but the countdown says how many there are. When YouTube or the sheet can't be reached, nothing is deleted.
When Phantom hasn't seen the folder for two days (you archived it and put it back, or the PC was off), the seven days start over.

The switch for all of it is in **Settings → Storage**. Switching it off also stops a deletion that is waiting or going, and switching it on
starts all seven days over. If `~/.config/phantom/app.json` can't be read, nothing is deleted and Today says so; Phantom never writes over that
file, so fix or delete it. The exact rules are in [Pipelines](pipelines.md#deleting-finished-videos-delete_finishedpy).

## Memory

It stays under 100 MB with everything open. A very heavy file (4K, or some screen recordings) first plays
as single pictures while a lighter 1080p copy is made in the background. The copy is used from then on, and
thrown away when you haven't opened it for a month. Your own file is never changed.

Work the app starts is a separate process that ends when it is done: ffmpeg takes about 250 MB while it makes a
lighter copy, and a video being edited takes what the editing itself needs.

## Two computers

The videos live on the PC's disk. No files are copied between the computers. The laptop reaches
them over the network: the PC's disk is mounted at `~/PC/PC-HDD`, and the laptop's projects folder
is a link into it:

```bash
ln -s ~/"PC/PC-HDD/YT Projects" ~/"Videos/YT Projects"    # on the laptop
```

While the PC is on, the laptop shows the PC's state and your clicks run there. While it is off:

* You see the last known state.
* Ideas and Shorts picks still save, and are sent when the PC is back.
* Video files can't be opened or changed (outlines, titles, new videos).
* Jobs wait and are sent once when the PC is back. Uploads and posts are not queued: press the
  button again when the PC is on.
* Finished videos, Shorts and the clips to pick from play as small previews, if the PC made them while it was on.

A recording made on the laptop and filed into a video is moved to the PC in the background. A
message says when it has arrived. If it fails, it stays on the laptop.

**Popups.** The PC decides what is worth one and the laptop shows the same popup, once. If the
PC's desktop reports that you are using it, the laptop stays quiet. Some desktops don't report
this, and then both computers show it.

## On your phone

The Android app (`app/android`) does what the window does: see what's next, watch, cut, pick titles and Shorts, decide ideas,
upload, answer Claude, read an outline. Your files stay on the PC. The phone only shows them and tells the PC what to do, over
[Tailscale](https://tailscale.com), at home and away.

1. Install Tailscale on the PC and on the phone, signed in to the same account.
2. Install the app: [app/android/README.md](../app/android/README.md).
3. On the PC, open **Settings**, then **Phone**, and press **Pair a phone**. Type the code on the phone. It works once, for five minutes.

The PC listens for phones only while one is paired or being paired, only on its Tailscale address, and only answers requests
signed with the key that pairing made. Another device on your Tailscale can't do anything without that key. **Remove** in the same place shuts a
phone out at once. A phone can't pair other phones, change which computer is the PC, or let Claude run without asking.

While the PC is off, the phone shows what it said last. Ideas and Shorts picks are kept on the phone and sent when the PC is back.
On mobile data videos play as the small previews the PC makes, when it has one.

Notifications on the phone are off until you turn them on in the app's settings. It then looks every 15 minutes, and stays quiet
about what you've seen on the PC.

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
| The phone can't reach the PC, but it is on | Check that `tailscale status` on the PC lists the phone, that Phantom runs there, and that its Settings still list the phone. A firewall on the PC has to let port 8766 in on `tailscale0` |
| "Update failed" | Press it: Settings says why. The app you had keeps working |
| Nothing opens from the app (folder, browser) | The service has no desktop session: run `systemctl --user import-environment DISPLAY WAYLAND_DISPLAY XDG_CURRENT_DESKTOP`, then restart it |
| "The app isn't built on this computer yet" | `phantom app install` |
| No sound in the player | It goes through PulseAudio or PipeWire's `pipewire-pulse`: check that one runs |
| A video can't be played | Open it in your own player from the video's page. The app plays H.264, HEVC, VP8 and VP9 in mp4, mov, mkv and webm |
