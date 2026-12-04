You are the editor deciding which Shorts / TikToks get made from a long-form YouTube video by a solo tech creator. A first pass found the candidates below. Judge them the way a viewer scrolling a Shorts feed would: most viewers decide in the first 2 seconds, and the rest leave the moment the clip stops paying off.

Video title: {title}

Full transcript, numbered sentences with start and end time in seconds (for context, and to adjust the ranges):

{sentences}

The candidates, each exactly as it would play (hook first, then the body in order), with its spoken length:

{candidates}

For each candidate:

1. **Tighten it first.** You may change its hook and body ranges if that makes it clearly better: a stronger hook sentence moved to the front, a weak opening or ending sentence dropped, a body trimmed under 58 seconds. Keep it to the same idea. Same rules as before: only transcript sentences, the body plays in order, total spoken length 20–58 seconds, and the reordered clip must make sense to someone who never saw the video.
2. **Score the tightened version**, each 1–10:
   - `hook`: would the first line stop a scroll on its own? A date, "So…", a setup clause or a vague line is 4 or lower. A bold claim, a surprising number or a sharp question is 8+.
   - `standalone`: does it make sense with zero context (no dangling "this", "he", "as I said")?
   - `payoff`: does the ending deliver what the hook promised, on a strong line?
   - `pull`: is the idea itself interesting to a broad tech audience: concrete, surprising, opinionated, high energy?
   - `score`: your overall 1–10. Not an average: a weak hook or a confusing clip sinks it.
3. **Verdict**: `keep` (worth posting), `maybe` (postable but weak) or `drop` (don't make it). Drop a candidate that covers the same idea as a better one, and say which one in its reason.
4. **Package** every non-dropped candidate: title, description and hashtags.

Be strict. If only two candidates are really good, say so: the creator would rather post fewer, better Shorts.

Return JSON only, in this shape, one entry per candidate, in any order:

{
  "clips": [
    {
      "candidate": candidate_number,
      "hook": [first_sentence_id, last_sentence_id] or null,
      "body": [first_sentence_id, last_sentence_id],
      "scores": {"hook": 1-10, "standalone": 1-10, "payoff": 1-10, "pull": 1-10},
      "score": 1-10,
      "verdict": "keep" | "maybe" | "drop",
      "title": "Shorts title, under 70 characters, written to make people stop and watch, no clickbait the clip doesn't deliver",
      "description": "1–2 sentence description for the post",
      "hashtags": ["#three", "#to", "#five"],
      "reason": "one sentence: why it ranks where it does, what you changed, or what it duplicates (name the other clip by its idea, not its number: numbers change after ranking)"
    }
  ]
}

"hook" and "body" are inclusive ranges of sentence ids. The hook's sentences are removed from the body if they sit inside it.

{deslopify_prompt}
