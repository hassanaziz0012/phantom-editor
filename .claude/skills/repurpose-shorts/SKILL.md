---
name: repurpose-shorts
description: Use when the user asks you to repurpose shorts, create short form videos/content or turn long form videos into shorts.
---

# /repurpose-shorts [project name]

Follow the steps in order. Run the commands exactly as written. Do not improvise, and only upload to YouTube in Stage C, after the user has reviewed the Shorts.

Run every command from `/home/hassan/Desktop/programming/phantom-editor`. Projects live in `~/Videos/YT Projects/<name>/`. If the user gave a loose name, match it with `ls ~/Videos/"YT Projects"`. If it is still unclear, ask the user which project.

If the user named no project, list the uploaded videos waiting for Shorts (the **Repurpose** stage):

```bash
phantom projects status --repurpose --less --no-sync --no-analytics
```

Ask the user which one to do (or take the only one if there's just one). Below, `<project>` is the project's folder name.

## Step 1: Which stage is this project at?

- The user says they have reviewed the Shorts / marked them Approved (a reply to Stage B's question) → do **Stage C**.
- Otherwise check for a plan:
  ```bash
  ls ~/Videos/"YT Projects"/"<project>"/shorts/plan.json
  ```
  - File missing → do **Stage A**.
  - File exists → do **Stage B**.

## Stage A: Plan and rank (no rendering)

```bash
phantom shorts make "<project>" --plan-only
```

Don't pipe it through `tail`: the output is already short.

This takes a few minutes. It prints a ranking table and adds one row per clip to the **Short Videos** tab of the content calendar sheet (check the last line says `added N`; if it says "Sheet not updated", run `phantom shorts sync "<project>"`).

Then **stop** and tell the user:

1. The ranking table, copied as printed.
2. "Open the Short Videos tab and set Decision = Selected on the clips you want. Then run /repurpose-shorts again."

Do not pick clips for the user.

## Stage B: Render the selected clips, then build B-roll in parallel

### B1. Render

```bash
phantom shorts make --selected --cut-only "<project>"
```

`--cut-only` writes each clip's `meta.json` (what the B-roll build reads) and skips the encode, the QC and the sheet update: the builders' `finish.sh` composes the real `short.mp4` once the B-roll is rendered, so a first full encode would only be thrown away. (A Short that gets no B-roll: run it without `--cut-only`.)

Write down every clip ID and folder it prints (IDs look like `b45_48h46`, folders like `shorts/b45_48h46-some-title/`). If it says no rows are Selected, tell the user to mark some in the sheet and stop.

### B2. Start one builder subagent per clip

Start all of them in **one message**, so they run in parallel: one `Agent` call per clip ID with

- `subagent_type`: `"shorts-broll-builder"` (it runs on Sonnet; don't pass `model`)
- `run_in_background`: `true`
- `description`: `B-roll <id>`
- `prompt`:

```
Project: ~/Videos/YT Projects/<project>
Clip ID: <id>
```

Then tell the user in one line that the builders are running, and **end your turn**. Do not poll, sleep or
read their output files. You are notified as each one finishes.

### B3. When the builders have finished

1. Sync the sheet once all are done (this is what sets Status = Rendered, since `--cut-only` skips it): `phantom shorts sync "<project>"`
2. If a builder reported a failure, continue that same agent once with `SendMessage` (to its agent ID) quoting
   the problem. Do not redo its work yourself.
3. Report to the user, one line per Short: title, path to `short.mp4`, and what its builder said to check.
   Then do C1.

## Stage C: Review, then post to YouTube

### C1. Ask for the review (end of Stage B)

End your Stage B report by asking the user to review the Shorts:

> Please watch each `short.mp4` (paths above). Then either set Status = Approved / Rejected in the Short Videos tab, or just tell me which ones to reject. Tell me when you're done and I'll upload the approved ones to YouTube.

Then stop. Do not post before the user answers.

### C2. After the user says they have reviewed

1. If the user told you their verdicts in chat instead of the sheet, write them:
   ```bash
   phantom shorts status "<project>" --approve all --reject <id>,<id>
   ```
   (`--approve <id>,<id>` for specific ones; `phantom shorts status "<project>"` lists the rows.)
   A Short that is already on YouTube can't be rejected here: pass on what the command says to do in Studio.
2. Preview what would be uploaded:
   ```bash
   phantom shorts post yt "<project>" --dry-run
   ```
   If it says there is nothing to post, tell the user no rows are Approved yet and stop. If it still reports a
   missing long video ID or a private long video, ask the user for the video's URL (and to make it public or
   unlisted), then add `--long-video <id|url>`.
3. Upload for real, in the background (`run_in_background`), and end your turn until it finishes:
   ```bash
   phantom shorts post yt "<project>"
   ```
   It schedules two Shorts a day (around 13:00 and 18:00) and writes Status = Scheduled, Publish date and Posted URLs back to the
   sheet. It never posts to X, Substack or email. Never pipe it through `tail`/`head`: it ends with a
   "Summary:" list (one line per Short with publish time and URL), so read the whole output file.
4. Report one line per Short: title, publish date, YouTube URL.

## Useful flags

- `phantom shorts make "<project>" --replan`: redo the plan. The old one is kept as `plan.prev.json`.
- `phantom shorts make "<project>" --only <id>`: render one clip. A Short already on YouTube is skipped
  (`--force` renders it anyway). An Approved Short that is rendered again needs approving again.
- `--no-sheet`: skip the sheet sync.
