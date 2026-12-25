---
name: generate-thumbnail
description: Use when the user asks to generate a YouTube thumbnail or any image with Gemini or ChatGPT, optionally with reference images or their face.
---

# Generate a thumbnail (or image) with Gemini and ChatGPT

Follow the steps in order. What the user asks for always beats a default in this file.

The user usually talks to you from the Claude mobile app, so the image MUST be sent with `SendUserFile` (Step 5). Printing the path or using Read is not enough.

## Fixed facts

- Command: `browserllm` (already installed). It works with both `-P gemini` and `-P chatgpt`.
- **Every `browserllm` run is a NEW chat.** The model sees only the prompt and images you give it in that run. It never remembers an earlier image or request.
- Output folder: `/tmp/thumbnails` (create it with `mkdir -p`). Look at what is there first and pick unused names. Never overwrite a file.
- The user's face photo: `/home/hassan/Pictures/Me/professional-photo-square.jpg` (called PHOTO below)
- Projects folder: `~/Videos/YT Projects` (one sub-folder per project).

## Which model does what

| Job | Model |
|---|---|
| Layout, background, text, logos, objects, any image without the user's face | `-P gemini` |
| The user's face: adding it, fixing it, changing the expression | `-P chatgpt` |

Gemini draws better visuals and ChatGPT draws better faces. So a thumbnail with the user's face takes two runs: Gemini makes the layout, then ChatGPT puts the face in. If the user names a model, use that one. If one model is unavailable (see Tool problems), use the other for both jobs and tell the user.

## Step 1: Collect the reference images

1. EVERY image or screenshot the user attached in the chat is a reference image, even if they do not mention it. Use its file path. If you cannot find a file path for an attached image, tell the user and stop.
2. If the user wants their face in it ("me", "my face", "my photo"), PHOTO is a reference too.

The order of `-i` flags is the order the model sees them. In the prompt, say what each one is for ("Image 1 is the layout to follow. Image 2 is a photo of me").

## Step 2: Write the prompt

Keep everything the user asked for, in their words. Then add what is missing from this list:

- `16:9 landscape YouTube thumbnail. It must be readable at 168x94 pixels.`
- **One main subject, at most 3 elements, at most 5 words**, all large. Fewer is better. An element is a logo, object, card or person. If your prompt lists more, cut it down before you run it. Go over only if the user asked for those things.
- A plain or softly blurred background. No scenery or small decoration.
- The exact text in quotes, then: `No other text. No tick marks, emphasis lines, sparkles or borders.`

Use a file for each prompt (`/tmp/thumbnails/prompt-N.txt`). It avoids quoting problems.

## Step 3: Generate

Run with `run_in_background: true` and a `timeout` of 1200000. It takes a few minutes. Several variations can run at once on the same profile, at most 3.

### Without the user's face

```bash
browserllm -P gemini -p /tmp/thumbnails/prompt-N.txt -i "REF1" --image-out /tmp/thumbnails/layout-N.png
```

Add one `-i` per reference image, or none.

### With the user's face

**Run 1, Gemini, the layout.** Attach the references and PHOTO. Have it draw the user where they belong. The face only holds the place, so do not judge or fix it here. Check the rest of the image (Step 4) before going on.

**Run 2, ChatGPT, the face.**

```bash
browserllm -P chatgpt -p /tmp/thumbnails/face-prompt-N.txt -i /tmp/thumbnails/layout-N.png -i "$HOME/Pictures/Me/professional-photo-square.jpg" --image-out /tmp/thumbnails/face-N.png
```

```
Edit image 1, a YouTube thumbnail. Keep EVERYTHING else exactly the same: [list the text, objects, background], and the person's size and position.
The only change: replace the person's head and face with the real person in image 2. Copy his exact face shape, eyes, eyebrows, nose, lips, skin tone and curly black hair. Do not beautify, slim or reshape the face. Natural skin texture, lighting that matches the scene.
Expression: [one of the expressions below]. Subtle, like a candid photo. No raised eyebrows, no wide eyes, no open mouth, no exaggerated YouTube face.
Output the full thumbnail at 16:9. No other text.
```

**Expressions.** Unless the user asked for one, make 3 face versions of the same layout in the first round:
- calm focus, head turned slightly, eyes on the main text, lips closed
- quiet satisfaction, eyes on the main text, a trace of a smile, lips closed
- relaxed confidence, looking at the viewer, a faint smile, lips closed

If the user said where to look, keep that in all 3. The versions must look different at a glance, so also vary the head angle or pose between them (for example: head straight, head tilted, hand on chin) and write that into each prompt.

If the user asks for a stronger emotion, go one notch milder than the words suggest. Never write "shocked", "big grin" or "jaw dropped" unless they used those words.

**Face rules**
- Attach PHOTO on every ChatGPT face run. Never use an AI-made face in its place.
- Never paste or cut out PHOTO onto the image. It is only a reference.
- For two layouts with the same person, get one face approved first. Then run ChatGPT with the second layout as image 1, the approved thumbnail as image 2 and PHOTO as image 3, and ask for the identical face from image 2.

## Step 4: Check every image BEFORE sending it

This step is required for every image, on every round.

1. Open the image itself with Read.
2. Build the check sheet and open that with Read too. The last two arguments are PHOTO and where the face is (`left`, `center` or `right`). Leave both out if the user's face is not in the image. Run the script from this skill's folder:
   ```bash
   scripts/check-sheet.sh /tmp/thumbnails/face-N.png /tmp/thumbnails/check-face-N.png "$HOME/Pictures/Me/professional-photo-square.jpg" right
   ```
3. Go through this list:
   - **Size:** the script printed `OK`.
   - **Words:** read every word, including small text inside windows, phones and cards. The main text is spelled exactly right. No names, handles or channel branding left over from a reference image.
   - **Phone size:** in the 168x94 copy you can read the main text and tell what the subject is within a second.
   - **Clutter:** no more than what Step 2 allows, and the text is noticed as early as the subject.
   - **Face:** next to PHOTO it is clearly the same person. Eyes, teeth, hair, glasses and hands look natural. The expression is calm.
   - **Requests:** every request the user has made so far, not only the latest, is in the image. Nothing they liked has changed.
   - **Edges:** no strips, borders or objects cut off by accident in the enlarged edges. A person's shoulders leaving the frame is fine.
   - **Variations:** if you are sending several, they are clearly different from each other.

If anything fails, fix it before sending: regenerate, or edit following Step 6. Do not send an image with a note about its flaw. After 2 failed fixes for the same problem, send the best one and say plainly what is still wrong. Never say something is unchanged or fixed unless you compared the two images.

## Step 5: Show the images to the user

Call `SendUserFile` with:
- `files`: the absolute path(s) of the image(s), not the check sheets
- `display`: `render`
- `status`: `normal`

Then ask: **"Approve this thumbnail, or reject it (tell me what to change)?"** and wait. Do NOT attach it to any project yet.

## Step 6: Handle the answer

### Change requests

A new run knows nothing about the last one, so attach the image you are changing and repeat every request that still applies.

| The user wants to change | Do this |
|---|---|
| The face or expression | Go back to the clean `layout-N.png` and redo Run 2, with ALL face requests so far in one prompt. Do not edit the last face image: each edit of an edit drifts further from the real face. |
| The pose or hands, or "another version" with a face they like | Run 2 from the clean `layout-N.png` as image 1, the image with the face they like as image 2, PHOTO as image 3. Ask for the identical face from image 2 and describe the new pose. |
| Text, objects or background, no face in it | `-P gemini`, with the last good image as image 1. |
| Text, objects or background, and the face is already good | Edit `layout-N.png` with Gemini. Then use ChatGPT to put the good face in: new layout as image 1, the image with the good face as image 2, PHOTO as image 3. |
| The whole idea | Start again from Step 2. |

Write edit prompts like this, and change only what the user asked for:

```
Edit image 1. KEEP exactly the same: [everything the user liked, by name].
CHANGE only: 1. ... 2. ...
Output the full thumbnail at 16:9. No other text.
```

Then do Step 4 again. In the check, compare the new image with the one before it.

### Approved

1. If the user did not say which project it is for, ask which project.
2. Find the folder under `~/Videos/YT Projects` whose name matches. If it is not clearly one folder, list the close matches and ask.
3. Convert and place it (this works for any image format). For more than one approved thumbnail, use `thumbnail-1.png`, `thumbnail-2.png`:
   ```bash
   ffmpeg -y -i /tmp/thumbnails/face-N.png "$HOME/Videos/YT Projects/PROJECT NAME/thumbnail.png"
   ```
4. Tell the user which file name it is saved as in that project.

If the user only wanted an image and no project (not a thumbnail), skip the project steps and the 16:9, word and element limits. Still do the check in Step 4. Then say where the file is.

## Tool problems

- **Exit 75** (rate limit) or **77** (logged out), or the warning `Not logged in to Gemini`: retry once with another profile (`--profile p9223`). If that fails, use the other model.
- **`No image was generated`:** read the reply in the error. If it refused, reword the prompt. Do not name copyrighted characters; describe an original one.
- **Anything else:** retry once, then use the other model. If both fail, show the user the error text and ask what to do.
