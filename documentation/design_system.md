# Design system (Stage 1 redesign)

All visual values live in `frontend/css/variables.css`. Change them there, never inside a page.

## Identity
- Logo: a C-shaped aperture ring in Ember with a Sky dot in the opening (the dot is a record light and a connection point), on an Ink tile. Source: `favicon.svg` and the inline SVG in every page header.
- Wordmark: "Creator" with "OS" in Ember, set in Fraunces.
- Colors: Cream #FBF6EF (page), White (cards), Ink #16191F (text), Ember #F26A2E (actions), Sky #8FD0F5 and Peach #FFD6BD (soft gradients and art). Dark sections use `.theme-dark`.
- Type: Fraunces (headlines, editorial serif) and Instrument Sans (interface), both hosted in `assets/fonts`.
- Art: original vector scenes in `assets/images/scenes.svg` (sunrise, studio, city). Platform glyphs come from the CC0 Simple Icons set; the logos remain trademarks of their owners.
- Photos: none are bundled. Add only photos you have a license for (for example Pexels or Unsplash, or your own) and compress them.

## Rules that still apply
- No purple or violet hues (the test suite checks this). Gradients use Sky, Peach and Ember only.
- Buttons and inputs use an 8px radius. No pill shapes. Cards use 16px.
- No emoji icons, no em dashes, no fake reviews, counters or metrics. Sample content is labelled "Sample" or "Demo".
- Motion: hover lifts, short tab transitions, one gentle float on the hero cards, scroll fade-ins. All of it stops when the visitor prefers reduced motion.
