# LinkedIn Integration

This directory contains scripts for authenticating and posting content to LinkedIn via their API.

## Configuration
Requires `LINKEDIN_CLIENT_ID` and `LINKEDIN_CLIENT_SECRET` environment variables.

## Scripts

### [authenticate.py](../linkedin/authenticate.py)
Handles the 3-legged OAuth 2.0 flow to acquire a 60-day access token and retrieve the user's member URN.

* **Usage**: `uv run python -m shared.launch linkedin.authenticate`
* **Setup**: fails at once, naming the variable, if `LINKEDIN_CLIENT_ID` or `LINKEDIN_CLIENT_SECRET` is missing. The member URN is cached in the token file, so posting makes no extra profile lookup. Running the module with an existing token file reports how many days the token has left.
* **Flow**: Prints the authorization URL (with a random `state`). After you authorize, paste the full redirected URL back into the prompt. The script checks that its `state` matches and refuses the code if it doesn't. A bare `code` is still accepted, but can't be checked.
* **Output**: Saves credentials to `linkedin/linkedin_tokens.json`, readable by you only (mode 600).

### [new_post.py](../linkedin/new_post.py)
Publishes text commentary to LinkedIn. Supports attaching multiple images or a rich link card (with custom thumbnail).

* **CLI Command**: `phantom publish linkedin [<text>] [-f <file>] [-i <images>...] [--url <url>] [--title <title>] [--description <text>] [--thumbnail <image>]`
* **Link card options**: `--title`, `--description` and `--thumbnail` fill in the rich link card that `--url` creates.
* **Checks**: image and thumbnail files are verified before anything is uploaded. The text is the `<text>` argument, `-f`, or stdin.
* **Unclear outcome**: if the request times out or LinkedIn answers 5xx, it looks at your recent posts through the API. Found means success with the link, not found means failure (safe to retry). If LinkedIn won't let the app read posts it exits 2 saying the post may have posted, so check your profile before retrying.

### [yap_to_post.py](../content/yap_to_post.py)
Turns your rambling ("yapping") into a finished LinkedIn post or Substack Note with Claude via BrowserLLM. It prints the post and any image ideas, copies the post to the clipboard, and saves it as a Draft on the `Written` tab of the Content Calendar sheet. It doesn't publish anything; post it with `phantom publish linkedin` or `phantom publish substack`.

* **CLI Command**: `phantom publish yap --platform <linkedin|substack> [-f <file> | -t <text>] [--no-sheet] [--sheet-id <id>]`
* **Input**: the text from `-t`, else the contents of `-f`, else your editor opens for you to yap into. The platform can also be given as a positional word (`phantom publish yap linkedin`).
* **Options**: `--no-sheet` skips saving to Google Sheets. `--sheet-id` overrides `CONTENT_CALENDAR_SHEET_ID`.
