---
name: release-app
description: Publish a new version of the Phantom desktop app on GitHub with one script (newest master, build, release with a change log), so the app's Update button shows on every computer. Use when the user asks to release, publish, build or ship the Phantom app, or to get merged changes onto their machines.
---

# Release the Phantom app

One script does all of it. Don't build, tag or upload by hand, and don't copy the program to other computers: each one updates itself.

Run it on the PC (`arch`), in the repo.

1. See what would be in it (changes nothing):

   ```bash
   phantom app release
   ```

   It prints the next version, what was merged since the last one, and pull requests that are still open. Those are **not** in the release. If the
   user expects one of them, ask whether to merge it first, then run this again. "Nothing is new" means there's nothing to release: say so and stop.

2. Write the change log to a file outside the repo, like `/tmp/phantom-notes.md`. The user reads it in the app before they press Update:
   - one `- ` line for each change they'd notice, the most useful first, seven at most; say what they can do now, not what the code does
   - plain words, no pull request numbers, file names or headings
   - leave out tests, docs and refactoring; if nothing else changed, one line that says small fixes

3. Publish. Add `--minor` when there are new features; without it, it counts as fixes (1.2.3 to 1.2.4):

   ```bash
   phantom app release --notes /tmp/phantom-notes.md --minor
   ```

   It builds the newest master in its own folder (so the checkout here can be on any branch, with work in progress), starts the new app on demo data
   to see that it works, and only then publishes. That takes several minutes: run it in the background and wait for `Published:`.
   `--dry-run` does everything except publishing.

4. Report the version, the link it printed, and that every computer shows **Update** within a day, or right away with
   **Settings → Check for updates** or `phantom app update`.

If it stops, its last line says why. `gh` missing or not signed in is the user's to fix once: `sudo pacman -S --needed github-cli`, then
`gh auth login`. Never make the release another way, and never delete or replace one that's out: publish a newer one.
