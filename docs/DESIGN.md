## Handoff spec: Kestrel ops briefing (front page)

### Overview
The front page is a morning shift briefing for the Head of Supply Chain Ops and five regional managers.
Its one job is to show, within five seconds, what is going wrong and how big it is. The page answers three
questions in reading order:

1. What's the story? The briefing sentence.
2. What do I act on? The ranked ledger, with impact figures.
3. Are the basics OK? Vital signs.

The detail tabs and the ask box are for the second minute. The page has no auth, runs offline, and uses no
web fonts or CDN, because it must open on a client laptop behind a proxy.

### Layout
```
bar:    mark ............................................. region switch (segmented)
hero:   scope line
        BRIEFING SENTENCE (DIN, 2-3 lines, max 34ch)
        [ ask input ........................................ ] [Ask]
        example chips (one row on desktop)
        answer panel (hidden until a question is asked)
front:  Act on these first (1.75fr)           | Vital signs (1fr, min 280px)
        sev | headline, detail, Explain | impact | label ..... value
tabs:   Service, Cold chain, Money, Price position, Data trust
```
- Content max width is 1240px, centred, with 28px side padding (16px on mobile). Everything is left-aligned;
  numbers are right-aligned with tabular figures.
- The briefing, the first two ledger items and most vital signs must fit in a 1366x768 first screen. This is
  the acceptance test for "high-impact items at first glance".

### Design tokens
| Token | Value | Usage |
|---|---|---|
| `--ink` | #17221d | Text, top bar, primary button, section rules |
| `--paper` | #f3f5f4 | Page background (cool white, deliberately not cream) |
| `--sheet` | #ffffff | Answer panel, detail blocks, input |
| `--slate` | #5e6b66 | Secondary text, labels, notes |
| `--rule` | #d9dfdc | Row dividers, block borders |
| `--turmeric` | #d9a21b | The single accent: active region, selected tab, answer edge, link underline, focus halo, medium severity |
| `--chilli` | #b83227 | High severity: severity bar, impact figure, worst row in a table |
| `--ice` | #8dbfd9 | Cold-chain and below-MRP data only (price heat map) |
| `--leaf` | #2f7d4f | Change for the better |
| `--din` | DIN Condensed, DIN Alternate, Bahnschrift, Roboto Condensed, Arial Narrow, Liberation Sans Narrow | Briefing sentence, impact figures, vital-sign values, KPI values |
| `--text` | Avenir Next, Segoe UI, system-ui | Everything else |

Type scale:
- briefing: clamp(28px, 3.6vw, 44px), weight 700, line-height 1.05
- impact figures: 34px (28px on mobile)
- vital-sign values: 24px
- KPI values: 30px
- section headings: 17px/600
- headlines: 16px/600
- body: 15px
- notes: 13px
- table headers: 12.5px/600, sentence case

DIN is chosen because it is the lettering of road and transport signage; there is no all-caps anywhere.

### Components
| Component | Variant | Content | Notes |
|---|---|---|---|
| Region switch | All, West, South, North, East, Central | `aria-pressed` on the active button | Visible choices, not a dropdown; the URL keeps `?region=` |
| Briefing | One per view | Built server-side (`Dashboard.briefing`) from the ledger | The sentence must stay true: it only states what the ledger proves |
| Ledger item | `high` (chilli bar and figure), `medium` (turmeric bar), `low` (rule bar) | area, headline, detail, impact, impact note, Explain button | The impact figure carries the number, so the headline doesn't repeat it |
| Explain this | Text button | Runs the item's `ask` question | Underlined in turmeric; no arrow glyph |
| Vital sign row | Value, change vs last year (leaf or chilli), caveat | `title` holds the metric definition | Caveats are always shown (strict OTIF 0%, near-expiry data quality) |
| Answer panel | ok (turmeric edge), unsupported or unavailable (slate edge) | "I read this as ..." line, lead, notes, chart, tables, follow-up chips, definition, query | Every answer shows how the question was read |
| Evidence chart | `line` (weekly or monthly), `bars` (by warehouse), `hist` (gap to MRP) | `spark` object on each ledger item: values, labels, fmt, caption, optional `ref`, `ymin`/`ymax`, `highlight` | 176x46px under the impact figure. Single series in ink; chilli marks only the point that matters (last week, worst warehouse, above MRP); ice for below MRP. Dashed line for a reference (100%, average). Native `<title>` tooltip on every point; `aria-label` states first and last values. **Minimum vertical span** (4 pts for %, 1 per 100, Rs 60/case) so noise never reads as a trend. Items without a chart (credit notes) stay a single number on purpose. |
| Vital-sign trend | `line`, last 12 months | Same `spark` object | 88x26px between label and value; same span rule. |
| Detail block | White sheet, 1px rule border, 6px radius | Title, table, note, Ask about this | Tables scroll inside the block on narrow screens |

### States and interactions
| Element | State | Behaviour |
|---|---|---|
| Any control | Keyboard focus | 2px ink outline plus a 5px turmeric halo (white outline in the top bar) |
| Region button | Click | Re-renders the page for that region, hides any open answer, updates the URL |
| Chip | Hover | Turmeric border and wash |
| Ask | Submit | Panel shows "Working on it.", scrolls into view (instantly when reduced motion is on), then renders |
| Ask | Network error | Says the question couldn't be answered and that the rest of the page still works |
| Ask | Unknown question | Says so, lists the metrics it can answer, and offers example chips |
| Source line | Syncing, ok, unavailable | Turmeric, leaf or chilli dot. Wording: "syncing now", "synced 3 min ago", "unavailable, showing the copy from ..." |
| Page | Sync running | Re-polls every 15 s until the syncs finish |

### Responsive behaviour
| Breakpoint | Changes |
|---|---|
| Wider than 900px | Two columns: ledger 1.75fr, vitals 1fr; detail tables in two columns |
| 900px and below | Single column. Ledger items put the impact figure first, then the headline. The region switch scrolls sideways. Tables scroll inside their block, and the page never scrolls sideways (checked at 390px on every tab). |

### Edge cases
- **No unusual moves:** the briefing says "No unusual drops last week" and the ledger starts with the systemic item.
- **No competitor coverage in a region (East, Central):** the price tab explains which cities BazaarPulse tracks.
- **Freight not synced:** the vital sign reads "awaiting sync"; the money tab shows a banner and no freight figures.
- **Long names:** headlines wrap; impact notes are capped at 22ch.

### Motion
None automatic. The only movement is the scroll to an answer, which the user triggers and which turns
instant under `prefers-reduced-motion`.

### Accessibility
- Focus order: skip link, region switch, ask input, Ask, chips, ledger Explain buttons, tabs, panel content.
- Landmarks: `header`, `nav` (region view and detail tabs), `main`, `aside` (vital signs), `role="search"` on
  the ask form, `aria-live="polite"` on the answer.
- Contrast:
  - ink on paper is about 15:1
  - slate on paper is about 5:1
  - chilli figures on paper are about 6:1
  - ink on turmeric (active region) is about 7.5:1
- Severity is never colour alone: each item's area line says "high impact".
