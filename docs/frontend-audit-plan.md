# Frontend audit and plan (2026-12-18)

Scope: the whole Sh'elah frontend (the `templates/index.html` shell, `static/style.css`,
`static/css/*.css`, `static/js/*`), its animations, and the legal pages.

## How it was checked

- 94 screenshots with `npm run probe -- shot`: home, a text page (`/text/Genesis.1`),
  the commentary sheet, the calendar and its "Add to my calendar" feed panel, the
  siddur, quick settings, the language menu, the AI panel, privacy, about, and the
  404 page. Phone (375), tablet (820x1180) and desktop (1440x900); light, dark and
  Hebrew. The AI panel was only opened empty: a docked or mini-bar panel needs a
  real answer, and calling `/ask` is off limits for this work.
- A contrast walker (every visible text node, its real background, AA 4.5:1 or 3:1
  for large text) on the home page in light and dark: no failures before the work.
- A read of every `transition`, `@keyframes`, `animation` and Motion / WAAPI call.

## Verdict

This isn't a vibecoded site. The type pairing (Newsreader / Hanken Grotesk / Frank
Ruhl Libre), the warm paper and charcoal surfaces, the hairline rules and the motion
layer (one `appleSpring` helper, token durations, reduced motion handled in one
place) all look chosen. The slop that's left is the kind that piles up over many
passes, so this is **polish mode**: fix what the audit found and keep the palette,
type, layout and the custom AI mark.

What most needs work, in order:

1. **Filled buttons.** Solid navy or blue slabs ("Save this page", "Subscribe",
   the AI send button, consent "Accept", history buttons, feedback "Send",
   sign-in prompts in the chat) are the heaviest marks on an otherwise ink-on-paper
   page. In dark mode they turn into pale blue blocks with dark text.
2. **Uppercase tracked labels everywhere.** About 30 places: "PARASHA OF THE WEEK",
   "LIBRARY", "TABLE OF CONTENTS", "ZMANIM", "PRAYER SERVICES", "WEEKDAYS",
   "QUICK SETTINGS", "LANGUAGE", "COMMENTARY", "LOCATION", "WHAT TO INCLUDE",
   "NEXT UP", the phone tab bar ("HOME / SEARCH / LIBRARY / ZMANIM"). Used this
   often, the device stops marking anything. In Hebrew it does nothing, so the two
   languages get different hierarchies.
3. **Idle loops.** The search bar's AI star pulses forever (3.4 s) and has a gold
   glow (`drop-shadow`). The commentary button's hint dot pulses forever. Neither is
   live, so they pull the eye for nothing. The dot also sits outside its button on
   desktop.
4. **Leftover decorative gradients.** A diagonal stripe texture and a radial wash
   in the panes, a radial glow at the top of the dark page, a diagonal wash on the
   legal hero, and two dead rules (`.ai-synthesis`, `.source-card.featured`) in cool
   slate-blue tints that don't belong to the warm palette.
5. **Smaller UX issues.** The next-zman countdown is drawn as a bordered box that
   reads like an input field, right above a highlighted row with the same zman (the
   same fact twice). The 404 page puts an ordinary message in a gold warning box. The
   selected community card is navy in light mode and gold in dark.

## Findings

### "AI slop" list

| Sign | Where | Action |
|---|---|---|
| Solid filled buttons | `#bookmarkCurrentBtn`, `#analyticsConsentAccept`, `.answer-feedback-submit`, `.history-btn--primary/--danger`, `.cal-feed__btn--primary`, calendar `.cal-feed-btn`, `.conv-send`, `.conv-signin-follow__btn`, `.conv-capdialog__btn--primary`, `.conv-sharepop__btn`, `.mobile-search-tray__ask`, `.ai-tip__try`, `.conv-citepop__action` | Tinted outline (below) |
| Uppercase tracked labels | ~16 CSS rules + 15 Tailwind `uppercase tracking-widest` in the shell | Sentence case, 600 weight, secondary ink |
| Looping pulse on a non-live element | `.search-ai-sparkle` (idle), `.reader-topbar-commentary-hint-dot` | Static; the star keeps its pulse only while a question loads |
| Coloured glow | `.search-ai-sparkle` `drop-shadow(0 0 10px gold)` | Remove |
| Decorative textures and washes | `.navigator-pane` stripes, `.pulse-pane` radial, dark `body` radial glow, `.legal-hero` 135deg wash | Flat surface tokens |
| Dead cool-tint gradients | `.ai-synthesis`, `.source-card.featured` (no markup uses them) | Delete |
| Warning colour for a plain message | 404 notice box | Neutral surface with a hairline |
| Filler copy | Home intro "Start from today's anchor text, then branch into side commentaries..." ; privacy "Your Privacy Matters:" callout | Reported only (see "Left undone") |

Kept on purpose: the AI star, the Ask button and the gold/blue loading halo (custom
AI mark, owner rule); the per-corpus heading colours (Tanakh teal, Talmud gold...), a
real category code with dark-mode variants; the footer app-icon tile (it is the
brand icon); the top-lit neutral faces of the calendar buttons (a tone shift inside
one neutral, not a hue gradient); skeleton shimmers (they mark real loading).

### Buttons

The owner wants to avoid fully filled buttons. The look that fits a printed page is
ink on paper: a hairline in the accent ink with a faint wash of the same ink.

- **Primary (one per screen):** 1px border in `--accent-primary`, background
  `--accent-primary` at 8% over the surface, label in `--ink-link` (the accent's
  text-safe shade), weight 600. Hover: wash to 14%. Press: the site's 0.97 scale.
  Light: label #1f3f63 on the washed cream is about 10:1, the border about 10:1.
  Dark: label #8ba8c4 on the washed charcoal is about 7:1, the border #6888a8 about
  5:1 on #0c0c0b. Both clear 4.5:1 text and 3:1 outline.
- **Secondary:** the existing neutral outline (`--ctrl-border`, transparent fill).
- **Text / tertiary:** underline-on-hover link style, already used for "Change" and
  "Sign in".
- **Danger:** the same outline-plus-wash pattern in `--accent-red`.
- Toggles that show a selected state (answer mode, web search, the mic while
  recording, citation numbers) are states rather than actions and keep a fill, so
  "on" still differs from "off" by more than colour alone.

New tokens in `tokens.css`: `--btn-primary-ink`, `--btn-primary-border`,
`--btn-primary-bg`, `--btn-primary-bg-hover`, and the `--btn-danger-*` set.

### Animation audit

The motion layer is in good shape. Durations sit on tokens (150 / 220 / 260 ms,
sheets 380 / 260 ms), easing is one strong ease-out plus the sheet curve, presses use
0.97, springs come from `appleSpring()` with no bounce, reduced motion is honoured in
`motion.js` and per rule. No `transition: all` anywhere.

| Item | Verdict |
|---|---|
| `.search-ai-sparkle` 3.4 s infinite pulse + glow | Doesn't fit: ambient motion on a static control. Remove the idle loop, keep the faster loop while loading (live) |
| Commentary hint dot 2.2 s infinite | Doesn't fit: a hint that never stops becomes noise. Static dot |
| `.conv-live-dot` pulse while sending, `.conv-status__now` blink, mic ping while recording | Fit: each tracks a live process and stops with it |
| `shelah-attention-ping` x3 on the AI tip | Fits: bounded, three runs |
| Height reveals (`grid-template-rows`, `block-size`) in the reader accordion, commentary preview and calendar feed "Next up" | Kept: the owner's interpolate-size rule; content is small and they run 220-240 ms |
| `shelah-cite-highlight` 2.4 s | Kept: a fading background mark on the cited verse, not UI motion |
| `--motion-ease-spring` (overshoot cubic) | Defined but unused; left in tokens |
| Throttled phone (4x CPU) | Earlier work (memory: scrollIntoView, Motion lazy-load) covers the heavy paths; nothing in this pass adds per-frame work. The changes here remove two infinite animations, which only helps |

### UX

- **Hierarchy:** with sentence-case labels, the serif headings carry the hierarchy
  and the labels go back to being quiet. One primary action per surface: quick
  settings "Save this page", feed "Subscribe", chat send.
- **Wayfinding:** the desktop home shows the library twice (sidebar tree and the
  main list). They serve different jobs (deep tree vs. overview), so this stays as it
  is and goes in the report as a question for the owner.
- **Empty, loading, error states:** skeletons exist for commentary, reader, chat
  and calendar feed; the 404 page gets a neutral treatment.
- **Tap targets:** controls already use `--hit-min` (44 px); the changed buttons
  keep their size.
- **Keyboard and focus:** unchanged focus rings; the new button styles keep
  `:focus-visible` outlines.
- **RTL:** the label change makes English and Hebrew share one hierarchy. The
  hint dot is placed with logical properties.

## Plan (in order)

1. Button tokens and the tinted-outline primary/danger treatment on every filled
   button in the list above.
2. Sentence-case labels: drop `text-transform: uppercase` and wide tracking from
   the label rules and the shell's Tailwind classes (calendar weekday column
   headers keep caps: a table convention).
3. Remove the idle loops and the glow; anchor the hint dot inside its button.
4. Flatten the decorative washes; delete the dead gradient rules.
5. Zman countdown as plain text, not a box; neutral 404 notice; the selected
   community card uses the accent ink in both themes.
6. Re-screenshot, rerun the contrast walker in light and dark, `npm run finish`.

## Done in this pass

- Buttons: `--btn-primary-*` / `--btn-danger-*` tokens in `tokens.css`; every
  filled action button in the list above now uses the tinted outline in both
  themes. The hard-coded dark-mode fills (#3d5470, #3d70ab, #4a6584, #4a7db8)
  are gone.
- Labels: 21 CSS rules, 15 template classes and 7 `shell.js` templates
  lost `uppercase` and wide tracking (the calendar's weekday header row keeps
  its caps). English strings that were Title Case went to sentence case
  ("Quick settings", "Table of contents", "Prayer services", "Parasha of the
  week").
- Motion: the search star is still at rest and has no glow; the commentary hint
  dot is still and sits on its icon's corner (logical insets for RTL).
- Surfaces: the side panes, dark page and legal hero are flat surface tokens; the
  dead `.ai-synthesis` and `.source-card.featured` rules are deleted.
- The next-zman countdown is a line of text; the 404 body text sits on the page.
- Contrast walker after the changes, light and dark: home (phone), quick settings,
  the calendar feed, the text page, privacy and 404 have no AA failures (the only
  flag is the footer's app-icon tile, white on a navy gradient the walker can't
  read).

## Left undone, and why

- **Home intro and privacy callout copy.** The copy is translated into seven
  catalogs, and the legal pages stay English by decision. Rewriting it needs the
  owner's wording and a translation pass, so it isn't changed here. Suggested
  intro: "Today's parasha, with its commentaries and sources beside it."
- **The selected community card is gold in dark mode and navy in light.** That
  comes from `--control-accent`, a theme token used by every control, so changing
  it is a separate decision.
- **The AI panel docked and mini-bar states** weren't screenshotted: they need a
  real answer and `/ask` is off limits. They use the same send and sign-in
  buttons changed here.
- **The library shows twice on the desktop home** (sidebar tree and main list).
  It's an information-architecture question for the owner, not a styling fix.
- **4x-throttled phone timing** wasn't re-profiled: this pass adds no per-frame
  work and removes two infinite animations.
