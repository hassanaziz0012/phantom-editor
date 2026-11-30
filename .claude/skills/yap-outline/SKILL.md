---
name: yap-outline
description: Use when the user wants to start a new video project and script it by talking ("new video, let me yap", "script this video", "turn my yapping into an outline"). Creates the project with `phantom projects newvideo`, then turns the user's rambling messages into a structured outline.md.
---

# Yap into an outline

1. **Create the project.** Run `phantom projects newvideo "<project name>"` with the name the user gave (ask for one if they didn't). It lands in `~/Videos/YT Projects/<name>`.
2. **Create `outline.md`** in that folder with empty `# Hook` and `# Outline` headings, then tell the user you're ready to listen. Keep it to one line.
3. **Listen.** The user will send one or more long, messy messages (often voice transcripts). While they're still going, reply with a one-line acknowledgement only. Don't summarize back, don't ask questions, don't critique.
4. **Write the outline** once they say they're done (or ask for it). Overwrite `outline.md`:
   - `# Hook`: 2 or 3 short paragraphs in the user's own voice, built from what they said the video is about and why it matters.
   - `# Outline`: a numbered list. Each item is a **bold one-line point**, then sub-bullets for the details, examples and anecdotes behind it.
   - **Group by topic, not by when it was said.** If they make a point, go off on a tangent and come back to it 5 minutes later, merge both parts under one item. Order the items so the argument builds logically (context, then main points, then hot takes, then the takeaway).
   - Keep every real idea, example, number and opinion. Drop filler, repetition and false starts. Use their words and phrasing where you can; don't add ideas they didn't say.
   - Put a `[LIKE / SUBSCRIBE]` marker on its own line between two items around two thirds of the way through, with a one-line italic CTA under it tied to the video's payoff. The pipeline requires this marker.
5. **Report back** in a few lines: the section titles in order, and anything you merged or cut that they might want back. Apply any changes they ask for to `outline.md`.

See `~/Videos/YT Projects/The T3 code drama is missing the real point/outline.md` for an example of the finished format.
