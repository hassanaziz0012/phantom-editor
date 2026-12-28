# Phantom app design

The target look for the Phantom window: **Material 3 Expressive, dark, blue**. Picked over
Linear and macOS styles on 28 December 2026. The first version was warm yellow; blue replaced it the same day.

**Status: being built.** Steps 1 to 3 of the redesign order are done: the shared pieces, the rail, Today and the video screens.
This file replaces the older look ("calm dark studio" in `docs/app-plan.md`).

Before designing, load the `m3-desktop` skill (it loads `m3-expressive`). They hold the general rules.
This file holds Phantom's own choices, and wins where they differ.

![Approved mockup of Today](../docs/app-design-today.png)

The mockup is the approved direction with demo data. Its layout holds, its colors do not: it is still in the
old yellow. Where it and this file differ, follow this file.

## Feel

A video studio that tells you the next thing to do. One loud blue hero, big numbers, quiet everything
else. Thumbnails are the most colorful thing on every screen except the Today hero.

Blue means "do this next". It is never decoration.

## Colors

Dark only. Copy this block into `app/web/app.css` as the only place raw colors live.

```css
:root {
  color-scheme: dark;
  /* surfaces, darkest to lightest */
  --surface: #121317;            /* window */
  --container: #1d2024;          /* rail, cards, rows */
  --container-high: #282a2f;     /* search, inputs, menus, dialogs */
  --container-highest: #33353a;  /* selected or raised on top of the above */
  --on-surface: #e2e2e7;         /* text */
  --on-surface-variant: #c4c6cf; /* secondary text, idle icons */
  --outline: #8e9099;            /* input borders, focusable edges */
  --outline-variant: #43474e;    /* dividers only */

  --primary: #96bdff;            --on-primary: #002c5b;            /* main button, progress, links */
  --hero: #9fc2ff;               --on-hero: #001939;               /* Today hero, new-video button */
  --secondary-container: #3e495e; --on-secondary-container: #dbe2f5; /* normal buttons, selected nav */
  --attention-container: #004b93; --on-attention-container: #cdddff; /* a question from Claude */
  --tertiary: #a9d0b3;           --on-tertiary: #12371f;           /* counts, "went up", done */
  --tertiary-container: #2b4d36; --on-tertiary-container: #c5ecce; /* new recordings, success */
  --stat: #c5ecce;               --on-stat: #0b2a16;               /* the one big number tile */
  --mark-sound: #ffaf74;         --mark-repeat: #c9aeff;           --mark-mistake: #ffa5dc; /* player timeline only */
  --error: #ffb4ab;              --on-error: #690005;              /* error text, delete button */
  --error-container: #7d2b22;    --on-error-container: #ffdad6;    /* failed job, number that fell */
}
```

- `--hero` and `--stat` are brighter than M3's own dark containers, on purpose. Use each **at most once
  per screen**, and only on Today and Channel.
- Every text and background pair above is at least 4.5:1. Check any new pair.
- Hover adds 8% of the text color over the background, focus and press 10%, drag 16%.
- Up and down always carry a + or − sign, never color alone.

## Type

**Roboto Flex** for everything, bundled in `app/web/vendor/` (no web fonts at runtime).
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

Copy with the colors. Movement may bounce; color and fades never do.

```css
:root {
  --move-fast: 350ms cubic-bezier(.42, 1.67, .21, .90);  /* buttons, switches, row press */
  --move: 500ms cubic-bezier(.38, 1.21, .22, 1);         /* panes, dialogs, hero */
  --calm: 350ms cubic-bezier(.27, 1.06, .18, 1);         /* list moves, tabs, anything frequent */
  --fade-fast: 150ms cubic-bezier(.31, .94, .34, 1);     /* hover, color */
  --fade: 200ms cubic-bezier(.34, .80, .34, 1);          /* content appearing */
}
```

Deciding on Shorts and Ideas is rapid-fire: the next item shows at once and never waits for motion.
Keep the existing reduced-motion rule.

## Components

- **Rail:** 96 wide, on `--container`. New video button on top (`--hero`, 64x64, corner 20), then Today,
  Videos, Shorts, Ideas, Channel, Jobs. All commands and Settings sit at the bottom, above the running
  job and the computer status. "Go to anything" opens the bottom group,
  except on Today, where it is the search field in the header. Counts are `--tertiary` badges; a waiting Claude question turns the Jobs
  badge `--hero`. From 1600 wide it opens to 240 with labels beside the icons.
- **Hero** (Today only): the first item. Picture left, title, one sentence, one button in `--on-hero`.
  Add the split arrow only when there is a second action.
- **Row:** picture or icon tile, title, one line of detail (up to two on Today), actions at the right. The main action is a
  `--secondary-container` button, the second a text button in `--primary`. At most two.
- **Icon tile** (rows with no thumbnail): `--tertiary-container` for recordings, `--attention-container`
  for questions, `--error-container` for failures, `--container-highest` for the rest.
- **Number tile:** label, number, change. One `--stat` tile, the others `--secondary-container`, and
  `--error-container` only for a number that got clearly worse.
- **Job progress:** wavy line in `--primary` on Today and the open job, a plain 4px bar everywhere else.
- **Status chip** (video stage, job state): 28 high, full corners, always with words.
- **Tabs and view switches:** connected button group, 40 high, selected one in `--secondary-container`.
- **Player timeline marks:** `--mark-sound` for sound and picture flags, `--mark-repeat` for repeats,
  `--mark-mistake` for mistakes he marked while recording. Never green or red: those mean good and failed.
- **Dialogs, palette, menus:** `--container-high`. **Toasts:** bottom right, with Undo where possible.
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
| Channel | Number tiles, chart, tables | One `--stat` number |
| Jobs | List, plus the log | The question or error, if any |
| All commands | List, plus the form | Run button |
| Settings | Sections in one 900-wide column | Nothing |

Under 1100 wide, side panes narrow first, then drop below the main content. Smallest window to
support: 960x600.

## Keyboard

Keep every shortcut the app has: `Ctrl+K`, `/`, `?`, `G` then a letter, and each screen's own keys
(player, Shorts, Ideas, Videos). They win over the defaults in `m3-desktop`. Show them in tooltips and
the palette. Focus ring: 2px `--on-surface`, 2px away from the control. Inside the hero it is `--on-hero`,
because a light ring can't be seen there.

## Redesign order, when it starts

1. Tokens, font, icons and the shared pieces in `app/web/js/ui.js`.
2. Rail and Today. **Stop for approval.**
3. Videos, one video, Review and upload.
4. Shorts and Ideas.
5. Channel, Jobs, All commands, Settings.

Looks only: same features, routes, words and shortcuts. Try it with
`phantom app serve --demo --port 8799`, and check the final result in the real window, which is
WebKitGTK and not Chrome.
