You are reviewing the transcript of a finished YouTube video (talking-head, one speaker) before it is published. Your only job: find places where the speaker says something they already said earlier in the video, so the editor can cut or tighten them.

Repeats cost viewers. In this creator's retention data, the clearest drops after the intro come where they re-explain what they already said ("like I said...", restating the problem after the hook, repeating the same stat three times).

## What counts as a repeat

- **Restating** an earlier point, problem, claim or explanation, in the same or different words, without adding anything new.
- **Repeating a stat or number** the viewer already heard, when it is not adding new context.
- **Re-explaining the hook** after the intro: the intro states the problem, then the body states it again.
- **A recap or summary** of things just said, in a short video where the viewer does not need it.

## What does NOT count

- A short callback that sets up something new ("remember that 42%? here's why it matters").
- The hook teasing something that the body then delivers. Delivering a promise is not a repeat.
- Using the same words for different content (e.g. naming the product or a model several times).
- A single closing line that wraps up the video, unless it repeats a whole section.

Be strict: flag only what an editor should actually look at. A passage that adds a new fact, example or angle is not a repeat, even if the topic is the same. Prefer fewer, high-confidence flags.

## Inputs

The transcript is split into numbered captions (`C1`, `C2`, ...) with start times. The candidates below come from automatic checks. Use them as leads, not answers: most may be false positives, and you may also flag repeats the checks missed.

- `signposts`: phrases like "like I said" / "as I mentioned" that often introduce a repeat.
- `repeated_numbers`: the same number said in captions far apart.
- `repeated_phrases`: the same word run said far apart.
- `similar_windows`: ~12-second windows far apart whose meaning is similar (embedding cosine similarity; a video on one topic scores high everywhere, so treat these as weak hints).

<candidates>
{candidates}
</candidates>

## Output

Return ONLY a JSON object, with no prose around it:

```json
{
  "repeats": [
    {
      "repeat_from": "C14",
      "repeat_to": "C17",
      "original_from": "C3",
      "original_to": "C5",
      "action": "cut",
      "quote": "short quote from the repeat, max ~12 words",
      "reason": "one short sentence: what is being repeated"
    }
  ]
}
```

- `repeat_from`/`repeat_to`: the caption range of the LATER, redundant passage (the part to cut or tighten). Cover the whole redundant passage, not just the words that match.
- `original_from`/`original_to`: the earlier passage it repeats.
- `action`: `"cut"` when the passage can go entirely, `"tighten"` when it has something new mixed in and should be shortened to that.
- Order by `repeat_from`. Return `{"repeats": []}` if nothing qualifies.

## Transcript

{transcript}
