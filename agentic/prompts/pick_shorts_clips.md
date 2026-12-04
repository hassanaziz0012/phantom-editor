You are cutting YouTube Shorts / TikToks out of a long-form YouTube video by a solo tech creator. This is pass 1 of 2: find every candidate. A second pass scores and ranks them, and the creator picks from that ranking, so a missed good clip costs more than a weak extra one.

Video title: {title}

Video summary:
{summary}

Below is the full transcript split into numbered sentences, each with its start and end time in seconds. The video is {minutes} minutes long.

{sentences}

Find every passage that could work as a Short. There is no fixed number. Return as many as the video really supports: a dense, opinionated video can have one every minute or two, a slow one only a few. Don't pad the list with filler passages, and don't stop early when there are more good ones.{count_hint}

Each Short is built from sentences of the transcript, and nothing else can be added: no voiceover, no new words.

What makes a good Short here:
- It stands on its own. A viewer who never saw the long video understands it with no setup: no "as I said earlier", no "this", "that" or "he" that points at something outside the clip, no half-finished list.
- It opens with a hook. The first sentence the viewer hears has to stop the scroll: a bold claim, a surprising number, a sharp question, or a tension the rest of the clip resolves. A sentence that opens on a date, "So", "And", "Now" or a setup clause is a weak first line. Long-form sections rarely open strongly, so you may MOVE one hook sentence (or a short run of consecutive sentences) to the front. The hook is usually the punchiest line from inside the clip's own body; it can also come from just before or after the body if it fits the same idea.
- After the hook, the body plays in its original order and makes the hook pay off. It ends on a payoff, a punchline or a strong opinion, never on a transition like "so let's look at…" or "and next…".
- Total spoken length (hook + body) is between 20 and 58 seconds. Aim for 30–50.
- The reordered clip must still make sense. If moving the hook makes the body repeat it word for word, or makes the order confusing, set "hook" to null and choose a body that already opens strongly.
- One candidate per idea. Two candidates may share sentences only if they tell different stories.

Return JSON only, in this shape:

{
  "candidates": [
    {
      "hook": [first_sentence_id, last_sentence_id] or null,
      "body": [first_sentence_id, last_sentence_id],
      "idea": "the clip's one idea, in under 12 words",
      "reason": "one sentence on why this could work and what the hook is"
    }
  ]
}

"hook" and "body" are inclusive ranges of sentence ids. The hook's sentences are removed from the body if they sit inside it, so don't worry about them playing twice.
