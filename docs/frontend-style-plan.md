# Central control style: plan (on hold)

Status: **planned, not applied.** The owner reviewed option F ("Sefer") on 2026-12-18
and said it is better than A to E but not right yet. This file records what F is,
what has to change, and how it will be rolled out once the owner signs off on a
revised picture. Nothing in this file has been applied to the site.

Pictures: `side-session-notes/.../frontend-overhaul-shots/style-F-sefer.png` (F as
reviewed) and `style-A` to `style-E2` (earlier rounds).

## What the site should feel like

The owner's words: a mix of a printed sefer, a quiet beit midrash, a scholarly
reference and a warm modern site, "a tiny bit less serious", with more of a
professional, warm feel. Made for newcomers and regular learners equally.

Rejected along the way, so not to be repeated:

- A software-app look (D): glass menus, check marks, app-kit controls.
- Yellow/amber dark mode (E): dark mode must be neutral charcoal.
- Circles, pills and radio dots (E): no round selection marks, no pill buttons.
- Anything that does not line up on one grid (E).
- Brown/gold as the main colour: navy stays the lead accent, with warm ink and
  bronze as support.

## What F gets right (keep)

- Actions set in the book face (Newsreader 500): one solid navy primary per screen,
  the rest as words with a hairline underline, danger as red text with an icon.
- Menus that read like a table of contents: book names in Newsreader, the Hebrew
  name in Frank Ruhl at the end.
- The theme switch as three words with a rule under the chosen one.
- The community choice as a ruled list instead of boxes.
- Neutral charcoal dark mode (`#141414` page, `#1c1c1b` card).

## What must change before it is applied (owner feedback)

1. **No light blue in dark mode.** F used `#c9d6ea` for the dark primary button,
   links and rules, which reads as baby blue. Replace with a warm off-white ink for
   text and rules (`#e6e1d8`-ish) and keep navy as a *surface* in dark mode: the
   primary button becomes a deep navy fill (`#22385e`-ish) with off-white text,
   not a pale blue block with dark text.
2. **Remove the bookmark ribbons.** They sat off the baseline and looked pinned on.
   Ribbons are kept only where something really is bookmarked (the saved-page
   indicator), never as a selection mark.
3. **Softer colours taken from the live site.** Pull every value from the existing
   tokens (paper `#faf7f0`/`#f7f2e7`, warm ink `#3d362d`, secondary `#6b6152`,
   navy `#14284a`, bronze `#7a5a1e`) instead of new near-matches, and lower the
   contrast of chrome: hairlines at 12 to 14 % ink, hover tint at 5 %.
4. **A new selected / highlighted row in menus.** F used a grey hover band and navy
   text. Proposed instead: the chosen row gets a soft paper-tinted band
   (`color-mix(in srgb, var(--accent-primary) 7%, var(--surface-1))`) with a 2 px
   navy rule on its inline-start edge, inset from the menu edge by the row padding
   so it lines up with the text; hover is a lighter version of the same band
   without the rule. Keyboard focus adds the site's focus ring. Two or three
   variants of this will be drawn for the owner to pick from.
5. **Dotted leaders.** Keep only in the library menu (where they read as a table of
   contents); nowhere else.

## Rollout once approved

1. Draw a revised picture (F2) with the five changes above, light and dark, plus the
   selected-row variants. Owner picks.
2. Put the values in one block in `static/css/tokens.css` (light, dark, and the
   `prefers-color-scheme` fallback): `--btn-primary-*`, `--ctrl-*`, `--menu-*`
   (new: row height 40, padding 18, radius 10, selected band, rule colour).
3. Point the components at the tokens: buttons (`.btn-primary`, the `history-btn`,
   `cal-feed`, `conv-*` buttons), quick settings (`#settingsPanel`, theme switch,
   community list), the language menu, the library and siddur menus and submenus,
   the calendar popovers, the AI answer-mode toggle.
4. Motion with it: menus open from their trigger (opacity + 4 px + scale .97,
   180 ms `--motion-ease-out`), close in 120 ms, the theme-switch rule slides
   (240 ms `--motion-ease-sheet`), press scale .97, reduced motion = opacity only.
5. Check: screenshots of every menu in light, dark, Hebrew and Arabic; contrast
   walker; `npm run finish`.
