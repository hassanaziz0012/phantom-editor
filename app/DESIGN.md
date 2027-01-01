# Phantom app design

The target look for the Phantom window: **Material 3 Expressive, blue, in dark and light**. Picked over
Linear and macOS styles on 28 December 2026. The first version was warm yellow; blue replaced it the same day.
The light theme came on 30 December 2026.

Before designing, load the `m3-desktop` skill (it loads `m3-expressive`). They hold the general rules.
This file holds Phantom's own choices, and wins where they differ.

## Feel

A video studio that tells you the next thing to do. One loud blue hero, big numbers, quiet everything
else. Thumbnails are the most colorful thing on every screen except the Today hero.

Blue means "do this next". It is never decoration.

## Colors

Two themes from the same roles. `app/native/ui/theme.slint` holds them as the only place raw colors live: `C` has every
role as light and dark, `Look` says which one is on. Nothing else asks which theme it is, so a new color is a new role there.

The app follows the desktop's light or dark setting, also while it's open, until Light or Dark is picked in Settings
or with `Ctrl+K`. The pick is kept per computer. When the desktop names neither, it's light on GNOME (its Light style says
"no preference") and dark everywhere else.

The names are `C`'s in `theme.slint`. Change a color in both places: `tests/test_design_colours.py` compares them.

| Role | Dark | Light | For |
|---|---|---|---|
| `surface` | `#121317` | `#f9f9ff` | window |
| `container` | `#1d2024` | `#eff0f7` | rail, cards, rows |
| `high` | `#282a2f` | `#e4e5ed` | search, inputs, menus, dialogs |
| `highest` | `#33353a` | `#d8dae2` | selected or raised on top of `high` |
| `text` | `#e2e2e7` | `#1a1b1e` | text |
| `dim` | `#c4c6cf` | `#43474e` | secondary text, idle icons |
| `field` | `#282a2f` | `#ffffff` | what he types in (white in light, or it looks switched off) |
| `field-up` | `#33353a` | `#ffffff` | a field on a raised card |
| `outline` | `#8e9099` | `#74777f` | input borders, focusable edges |
| `line` | `#43474e` | `#c4c6cf` | dividers only |
| `primary` | `#96bdff` | `#005db5` | main button, progress, links |
| `on-primary` | `#002c5b` | `#ffffff` |  |
| `hero` | `#9fc2ff` | `#1e66cc` | Today hero, new-video button (light's is deep where dark's is bright: still the loudest) |
| `on-hero` | `#001939` | `#ffffff` |  |
| `second` | `#3e495e` | `#d1ddfa` | normal buttons, selected nav |
| `on-second` | `#dbe2f5` | `#303b52` |  |
| `attention` | `#004b93` | `#bfd5ff` | a question from Claude |
| `on-attention` | `#cdddff` | `#003062` |  |
| `tertiary` | `#a9d0b3` | `#3e6845` | counts, "went up", done |
| `on-tertiary` | `#12371f` | `#ffffff` |  |
| `tertiary-box` | `#2b4d36` | `#c5ecce` | new recordings, success |
| `on-tertiary-box` | `#c5ecce` | `#1f4a2b` |  |
| `stat` | `#c5ecce` | `#a5dcb3` | the one big number tile |
| `on-stat` | `#0b2a16` | `#0b2a16` |  |
| `mark-sound` | `#ffaf74` | `#a65500` | player timeline only |
| `mark-repeat` | `#c9aeff` | `#7754c9` | player timeline only |
| `mark-mistake` | `#ffa5dc` | `#ac438b` | player timeline only |
| `error` | `#ffb4ab` | `#ba1a1a` | error text, delete button |
| `on-error` | `#690005` | `#ffffff` |  |
| `error-box` | `#7d2b22` | `#ffdad6` | failed job, number that fell |
| `on-error-box` | `#ffdad6` | `#7d2b22` |  |
| `scrim` | `#00000099` | `#00000066` | behind a dialog |
| `shadow` | `#00000088` | `#00000038` | under what floats |
| `screen` | `#000000` | `#000000` | behind a video |

- `hero` and `stat` are louder than M3's own containers, on purpose. Use each **at most once
  per screen**, and only on Today and Channel.
- Every text and background pair above is at least 4.5:1. Check any new pair.
- Hover adds 8% of the text color over the background, focus and press 10%, drag 16%.
- Up and down always carry a + or − sign, never color alone.

## Type

**Roboto Flex** for everything, built into the program (`app/native/fonts/`).
Tabular figures everywhere. Logs, paths and commands use the system monospace at 12.5.

| Use | Size / line | Weight |
|---|---|---|
| Biggest number (one per screen) | 76 / 80 | 800 |
| Page title | 45 / 52 | 650 |
| Tile number | 38 / 46 | 750 |
| Hero title | 36 / 40 | 750 |
| Section title | 22 / 28 | 650 |
| Row or card title | 16 / 24 | 650 |
| Body, row detail | 14 / 20 | 400 |
| Button | 14 / 20 | 650 |
| Small label, badge, table head | 12 / 16 | 500 |

Working screens (Shorts, Ideas, Jobs, one video) use a 28 / 36 page title to save height.
Nothing goes below 12.

## Corners, sizes, spacing

| Thing | Corner | Size |
|---|---|---|
| Hero | 48, picture inside 28 | padding 20 |
| Side cards and tiles | 32 | padding 24 |
| Panels, player, dialogs | 28 | padding 24 |
| Row group | 28 on the outer corners, 6 between rows, 3 gap | |
| Row with thumbnail | | 84 high on Today, 60 elsewhere |
| Row without thumbnail | | 44 high |
| Thumbnail in a row | 16 at 104x60, 8 at 72x40 | always 16:9, one size per list |
| Input, search | full for search, 12 for fields | 48 search, 40 fields |
| Buttons | full, 12 while pressed | hero 56, normal 40, in rows 32 or 40 |
| Icon button | full | 40 |
| Menu | 16, items 12 | item 40 high |

Spacing steps: 4, 8, 12, 16, 20, 24, 28. Window margin 28 left and 24 right, panes 24 apart,
cards 12 apart.

Icons: Material Symbols Rounded, 20 in buttons and rows, 24 in the rail, filled when selected.
Bundle only the ones in use, as SVG in the existing `Icon` component.

## Motion

Movement may bounce; color and fades never do. In Slint, as `animate` blocks:

| What | Duration and easing |
|---|---|
| Corners on press, switches | 350ms `cubic-bezier(0.42, 1.67, 0.21, 0.90)` |
| A progress line that moves often | 350ms `cubic-bezier(0.27, 1.06, 0.18, 1)` |
| Hover and color | 150ms |
| Content appearing or hiding | 200ms |

Deciding on Shorts and Ideas is rapid-fire: the next item shows at once and never waits for motion.

## Components

- **Rail:** 96 wide, on `container`. New video button on top (`hero`, 64x64, corner 20), then Today,
  Videos, Shorts, Ideas, Channel, Jobs. All commands and Settings sit at the bottom, above the running
  job and the computer status. "Go to anything" opens the bottom group,
  except on Today, where it is the search field in the header. Counts are `tertiary` badges; a waiting Claude question turns the Jobs
  badge `hero`. From 1600 wide it opens to 240 with labels beside the icons.
- **Hero** (Today only): the first item. Picture left, title, one sentence, one button in `on-hero`.
  Add the split arrow only when there is a second action.
- **Row:** picture or icon tile, title, one line of detail (up to two on Today), actions at the right. The main action is a
  `second` button, the second a text button in `primary`. At most two.
- **Icon tile** (rows with no thumbnail): `tertiary-box` for recordings, `attention`
  for questions, `error-box` for failures, `highest` for the rest.
- **Number tile:** label, number, change. One `stat` tile, the others `second`, and
  `error-box` only for a number that got clearly worse.
- **Job progress:** wavy line in `primary` on Today and the open job, a plain 4px bar everywhere else.
- **Status chip** (video stage, job state): 28 high, full corners, always with words.
- **Tabs and view switches:** connected button group, 40 high, selected one in `second`.
- **Player timeline marks:** `mark-sound` for sound and picture flags, `mark-repeat` for repeats,
  `mark-mistake` for mistakes he marked while recording. Never green or red: those mean good and failed.
- **Job output:** monospace on `surface`, with a copy icon button in its top right corner that the text never runs under. It
  copies all of the output, not just the end the window holds, and shows a check mark for 2 seconds.
- **Explainer** (the ⓘ on Next upload): 440 wide on `high`, corner 28, beside its card and never over it when there's room. Hover opens
  it after 300ms, a click or tap holds it open. Each check: a 24px circle (a check mark on `tertiary-box` when passed, its number on
  `second` when it holds things back, else on `highest`), the question, the answer at the right, then the rule in one or two lines.
- **Dialogs, palette, menus:** `high`. **Toasts:** bottom right, with Undo where possible.
- **Zoom bar** (only while zoomed): bottom center on `high`, 48 high, the same size on the screen at any zoom. Toasts shrink
  to one line at the top then, so they don't cover the window.
- **Adding an idea** (Ideas): a quiet button with a plus, left of the source list. The dialog is 560 wide: the idea at 16 on 102 high, notes on 62, then a text
  button at the left and at most two at the right, the usual one in `primary`. What he typed survives closing it. Over 400 letters an idea shows at 22 on the card.
- **New recordings** (top of the Videos list; Sort on Today opens it, also when Videos is set to the board): one 60-high row each with when it was recorded, its length and size,
  the video to pick and File it. One that's still recording or being copied says so instead. What keeps him from sorting is a line under the title, never an empty screen.
- **Change log** (Settings, for the new version and for the one he has): points in `text` with a `dim` bullet, 6 apart, wrapped lines
  under the words and not under the bullet. No badges or logos of what the app is made with.
- **Storage** (Settings): the switch, and under it, lined up with its words, one line with the totals, then the videos that go, soonest first, and the kept
  ones. Each has its name, its day and a 32 high **Keep** or **Don't keep**. Six show, the rest on a click.
- **A video that goes** says so where its next step is (list, board, video page), with **Keep** as its button. Today gets one item for all of them together.
- **Empty stage** (Videos board): a 40 wide, 188 high strip on `container`, corner 20, with its 0 and its name on its side in `dim`.
  It keeps its place, and is a full 248 column again as soon as a video is in it. The names are pictures (`ui/icons/stages.py`): the renderer can't turn text.
- **Empty states:** one icon tile, one sentence, one button.

## Screens

| Screen | Layout | Loudest thing |
|---|---|---|
| Today | Rows, plus a 348 side pane: numbers, running jobs, last video, next upload | Hero |
| Videos | Dense 60-high rows grouped by stage, or board | Thumbnails |
| One video | Player or fields, plus a 412 pane; next step pinned on top | The next step |
| Review and upload | Form, plus a 412 YouTube preview | Upload button |
| Shorts | Queue, phone preview, details | The clip, then Yes and No |
| Ideas | One card, plus the recent list | The idea, then Yes, No, Maybe |
| Channel | Number tiles, chart, tables | One `stat` number |
| Jobs | List, plus the log | The question or error, if any |
| All commands | List, plus the form | Run button |
| Reading an outline | The words alone, full screen | The line he's on |
| Settings | Sections in one 900-wide column | Nothing |

Under 1100 wide, side panes narrow first, then drop below the main content. Smallest window to
support: 960x600.

## Reading an outline

He reads it from where he records, without glasses, so it breaks the type table on purpose: words are 40 at 100%, weight 650
(points of the list and headings 800), lines at most 21 times the size wide, buttons 72 high with 22 text.

- The line he's on is `text` with a `hero` bar beside it, 30% down the screen, close to the camera. Every other line is at 36%.
- Section names in `primary` at 62% of the size. The like and subscribe marker is a card in `attention`.
- A 6px `primary` line at the top shows how far he is. Everything else hides 3 seconds after the last movement.
- Lines glide and light up as they arrive. Nothing bounces.

## On the phone

`app/android` has the same colors, type and words, in Material 3 Expressive's own phone parts. Raw colors are only in `ui/Theme.kt`, and in the black and white laid over a playing video.

- **Getting around:** a bar at the bottom with Today, Videos, Shorts, Ideas and Channel. Jobs sit in the top bar with their badge, commands and settings behind the dots.
- **Lists** are groups of cards: 24 round outside, 6 between, 3 apart. A row opens with a tap anywhere. What else it can do is behind a long press or on its page.
- **Today** has one hero with the picture on top, then five rows and **Show more**.
- **One video:** the player stays on top, tabs under the name. The next step is the first card on every tab, `--attention-container` while there's something to press.
- **Shorts and Ideas** are decks: swipe right for yes, left for no, or the big buttons. The next one is there at once.
- **Cutting** has steps of 5, 1 and 0.1 seconds as buttons, as a finger can't hit a frame on the line.
- **Forms** open as sheets from the bottom, with one wide button at the end.
- **A line under the top bar** says it when the PC is off or Tailscale isn't connected, and what still works.
- Not there, as they only make sense at a desk: the board, zoom, shortcuts, the tray, dropping files, and opening files in other programs on the PC.

## Keyboard

Keep every shortcut the app has: `Ctrl+K`, `/`, `?`, `G` then a letter, and each screen's own keys
(player, Shorts, Ideas, Videos). They win over the defaults in `m3-desktop`. Show them in tooltips and
the palette. Focus ring: 2px `text`, 2px away from the control. Inside the hero it is `on-hero`,
because the usual ring can't be seen there.

## Trying it

Same features, routes, words and shortcuts on every change of look. Start `phantom app serve --demo --port 8799`,
then open the window on it with `PHANTOM_APP_PORT=8799 phantom app`.
