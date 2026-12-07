# Network view — design brief

| | |
|---|---|
| **Status** | v1.0, normative for design §14.3 (the builder of the view must meet the acceptance checklist in §12) |
| **Date** | 7 December 2026 |
| **Files** | `leads/CareerSeer-network.html`, served by `careerseer view`; reads `leads/CareerSeer-leads.xlsx` from the same folder |

## 1. What the view is for

The reader comes with four questions, in this order:

1. **What's new and worth my time?** NEW, open, high-scoring leads.
2. **What does the market look like?** Families of similar jobs (clusters) and the roles between them (bridges).
3. **Why does this job score what it does?** The breakdown, the bridge explanation, and the effect of my own ratings.
4. **The model is wrong here; let me correct it.** Rescore a job, or change how strongly two jobs are linked, then see the effect.

Every design choice below serves one of these. Anything that serves none of them is left out.

## 2. Structure: slide panels

The view is one HTML file with **four full-screen panels**. The ← and → keys move between them, with visible previous/next buttons and a counter ("2 / 4"). Arrow keys move panels only when focus is not in an input, slider or select.

| # | Panel | Purpose |
|---|---|---|
| 1 | **Network** | The job graph, the detail drawer, editing (§3–§8) |
| 2 | **Leads** | The table-view twin of the network: every lead in a sortable table. This is required for accessibility. Rows open the same detail drawer. |
| 3 | **Market map** | One row per cluster: name (top terms), count, median final score, NEW count, remote share, top companies. Horizontal bars for count and median score, one hue (slot 1). |
| 4 | **Runs** | The run log from the Runs sheet, plus "new since your last visit" (last visit kept in `localStorage`). |

**Persistent across panels:**
- the header: title, data timestamp, theme toggle, live/snapshot status;
- the filter row (§6).

Filters scope all four panels, so the numbers always agree.

## 3. Network panel layout

```
┌──────────────────────────────────────────────────────────────────────────┐
│ CareerSeer · data from 07 Dec 2026 07:02 · ● live        [theme] [? keys] │
├──────────────────────────────────────────────────────────────────────────┤
│ [NEW only] [Open only] [Cluster ▾] [Min score ──●──] [Search /]  [Fit]   │  ← one filter row
├───────────────────────────────────────────────────────┬──────────────────┤
│                                                       │ Detail drawer    │
│                 graph canvas (SVG)                    │ (360 px, opens   │
│                                                       │  on selection)   │
│                                                       │                  │
├───────────────────────────────────────────────────────┴──────────────────┤
│ Legend: ● Cluster A  ● Cluster B  ● Cluster C  ○ Other · size = score ·   │
│ line weight = link strength · ◎ NEW · ⦿ rated by you         ‹ 1 / 4 ›   │
└──────────────────────────────────────────────────────────────────────────┘
```

## 4. Visual encoding

| Data | Channel | Rule |
|---|---|---|
| Cluster (identity) | Node fill hue | **At most 3 coloured clusters** (slots 1–3). All others are "Other", neutral gray. See §5 for why. |
| Final score (magnitude) | Node **area** | Radius = 4 px + 10 px × √score, so diameter runs from 8 px to 28 px. Area, not radius, is proportional to score. |
| NEW lead | 2 px outer ring in primary ink, plus a "NEW" entry in tooltip and drawer | Never colour alone |
| Closed or hard-filtered | Hollow node (surface fill, 1.5 px ring in secondary ink) at 40 % opacity | Kept visible for context, never removed silently |
| Rated by you (my score set) | Small 3 px dot in primary ink at the node centre | Shows where your corrections sit |
| Link strength | Edge **stroke width** 0.75–3.5 px (linear in strength), secondary ink at 35–70 % opacity | Gray, never a hue: colour is reserved for clusters |
| Link edited by you | Primary ink at full opacity, plus a 4 px handle dot at the midpoint | Distinguishable without colour and without dashes |
| Cluster name | **Direct text label** at each cluster's centroid, in secondary ink, 12 px, medium weight | Every cluster, coloured or "Other", is labelled. Identity is never colour-alone. |
| Selected node | 3 px focus ring in primary ink; non-neighbours dim to 25 % | |
| Propagation, on selection | Neighbours that received an adjustment from this node's rating show "+0.05" / "−0.03" labels in primary ink | Labels only for the selected node's neighbourhood. Never a number on every node. |

**Which clusters get colour.**
- **Default:** the 3 clusters with the highest median final score at generation time.
- **The user can pin** different ones from the Cluster filter, up to 3.
- The pinned set is stored in the workbook (Edges sheet → `cluster_slot` column) and in `localStorage`.
- **Colour follows the cluster, never its rank.** A filter that hides clusters never repaints the ones that remain.

## 5. Colour tokens

Taken from the reference palette. They are validated for this form (every node can be next to every other: the `--pairs all` case).

**Why only 3 hues.** In a scatter-like graph every pair of colours can meet, and no set of 4 of the 8 reference hues passes the colour-vision floors in both modes. The validator was run on 7 Dec 2026:

| Mode | Set | CVD worst all-pairs ΔE | Normal-vision worst ΔE | Contrast |
|---|---|---|---|---|
| Light | `#257de0` `#f47230` `#00b894` | 12.6 (pass, target ≥ 8) | 23.0 (pass, floor 15) | **WARN:** orange 2.88:1, aqua 2.54:1. Relief: cluster names as direct labels plus the Leads table |
| Dark | `#338ced` `#e76624` `#00a888` | 12.8 (pass) | 19.4 (pass) | Pass (all ≥ 3:1) |

Define tokens as CSS custom properties on `.viz-root`, with a light default, a dark override under `prefers-color-scheme`, and a `[data-theme]` override from the toggle. The toggle wins both ways (reference pattern in the dataviz palette).

| Role | Light | Dark |
|---|---|---|
| `--surface-1` (canvas, drawer) | `#ffffff` | `#191919` |
| `--surface-0` (page plane) | `#f9f9f9` | `#0b0b0b` |
| `--text-primary` | `#191919` | `#efefef` |
| `--text-secondary` | `#666666` | `#9c9c9c` |
| `--series-1` cluster slot 1 (blue) | `#257de0` | `#338ced` |
| `--series-2` cluster slot 2 (orange) | `#f47230` | `#e76624` |
| `--series-3` cluster slot 3 (aqua) | `#00b894` | `#00a888` |
| `--other` (unpinned clusters) | `#c2c2c2` | `#474747` |
| `--edge` | `#666666` | `#9c9c9c` |
| `--hairline` | `#e7e7e7` | `#303030` |
| `--border` | `rgba(11,11,11,0.10)` | `rgba(255,255,255,0.10)` |
| `--diverge-pos` / `--diverge-neg` / midpoint | `#2370cd` / `#dc3c3d` / `#efefef` | `#338ced` / `#eb6263` / `#383838` |
| `--status-warning` (banners only) | `#fbb315`, always with icon and label | same |

**Rules:**
- Text never wears a series colour. Values, labels and legend text use the text inks; a coloured mark beside them carries the identity.
- Status colours appear only in banners (locked workbook, snapshot mode, degraded run), always with an icon and words.

**Typeface:** `system-ui, -apple-system, "Segoe UI", sans-serif` everywhere. Tabular figures only in table columns. Proportional figures for the hero score.

## 6. Filter row

There is one filter row, left-aligned above the content, scoping every panel. It holds:
- **NEW only** and **Open only** toggles (Open only is on by default);
- the **Cluster** multi-select combobox, which also pins up to 3 coloured clusters;
- a **Min final score** slider with its numeric value shown;
- **Search**, matching title and company, with `/` to focus;
- **Fit**, which resets zoom.

Applying a filter keeps the frame: the previous render holds at reduced opacity, with no layout jump. Positions never change because of a filter. Hidden nodes simply disappear.

## 7. Interaction

| Action | Result |
|---|---|
| Hover or keyboard-focus a node | Tooltip. **Value first:** final score in bold, then title · company, cluster, location, NEW/closed. The hit target is a transparent circle of at least 24 px. Insert text with `textContent`, never `innerHTML`, because titles are untrusted data. |
| Click a node, or Enter on a focused node | Selects it: focus ring, dimming of non-neighbours, propagation labels on neighbours, detail drawer opens |
| Hover an edge | Tooltip: "link strength 0.72 (computed 0.64, set by you)". The hit target is a 12 px-wide invisible stroke. |
| Click an edge | Drawer switches to edge mode with a strength slider (0–1, step 0.01), numeric input, "reset to computed" and "remove link". Removing sets strength to 0 after a confirm step. |
| Shift-click node A, then node B | Proposes a new link and opens edge mode with strength 0.5 preset, plus Save and Cancel |
| Wheel / pinch, or drag on background | Zoom and pan. "Fit" resets. |
| Esc | Closes the drawer, clears the selection |
| ← / → | Previous or next panel (outside form controls) |
| Tab | Moves through nodes in rank order (final score descending) |

**Edit feedback.** After any edit:
1. the drawer shows "Saved · recomputing…";
2. the graph holds at 60 % opacity;
3. the server appends to the ledger, computes the derived run and rewrites the workbook;
4. the page reloads the workbook and redraws;
5. sizes and labels change in place, and positions stay fixed;
6. a short toast lists what moved, for example "Job X +0.09 from your rating".

Undo stays available for the last edit for 30 seconds by posting the previous value.

## 8. Detail drawer (node mode), top to bottom

1. **Title** (links to the posting, opens in a new tab with `rel="noopener noreferrer"`), company, location, NEW / closed badge with words.
2. **Final score**, the hero number (proportional figures, 32 px), with "base 0.71 + network +0.04" beneath it in secondary ink.
3. **My score:** numeric input (0–1) and slider. **My status:** select (interested · applied · interviewing · rejected · not for me). **Notes:** textarea. Each saves on change.
4. **Why this score.** Horizontal bars, one per feature contribution, sorted by size, in one hue (slot 1), with value labels at the bar end. Then the rule adjustments as signed rows.
5. **Network adjustment.** One diverging bar per rated job that contributed (positive in `--diverge-pos`, negative in `--diverge-neg`, zero line at the midpoint): "+0.089 from your rating of Job A (link 0.80)".
6. **Bridges.** The skill-area pairs this role bridges (§13 of the design), as text chips with β values.
7. **Evidence.** Liveness ("open, checked 07 Dec 07:02 via ATS"), and source links.

## 9. States

| State | What the reader sees |
|---|---|
| Live (served by launcher) | "● live" in the header; polling every 5 s |
| Snapshot (HTML opened directly) | Warning banner with icon: "Snapshot from 07 Dec 2026 07:02. Open with 'Open CareerSeer' for live data and editing." Editing controls are disabled, with the reason as tooltip text. |
| Workbook locked by Excel | Warning banner: "Your edits are saved. Close the workbook in Excel to refresh it." Editing stays enabled. |
| Degraded last run | Banner naming the sources that were missing |
| Empty (no leads match filters) | Centred message with a "Clear filters" button |
| Load error | Plain message with the error and the file path checked, no stack trace |

## 10. Accessibility

- Identity is never colour-alone: cluster names are direct labels, the legend is always shown, and NEW, closed and rated have shape or ring encodings.
- The Leads panel is the full table-view equivalent of the graph.
- Every interactive element is reachable by keyboard, with visible focus rings in primary ink.
- Under `forced-colors`, node fills fall back to system colours, and clusters remain identifiable by label.
- `prefers-reduced-motion` disables transitions.

## 11. Performance and determinism

- **Size:** SVG up to about 2,500 nodes and 25,000 edges. Above 1,000 edges visible, edges below strength 0.3 are hidden until zoomed in; the legend says so, with a count.
- **Positions:** computed server-side with a seeded force layout and stored in the workbook, so the picture is identical every time. The page never runs a random layout.
- **No external resources:** the strict Content-Security-Policy is `default-src 'self'`. There are no fonts, CDNs or analytics.

## 12. Acceptance checklist (for the block 6 builder and reviewers)

- [ ] Opening via the launcher shows the graph from `./CareerSeer-leads.xlsx` with no user action. Opening the HTML directly shows the snapshot banner.
- [ ] At most 3 coloured clusters; all others gray; every cluster has a direct label; colours survive filtering unchanged.
- [ ] Node area ∝ score; NEW ring; closed hollow; rated dot; edited edges distinguishable without colour.
- [ ] Tooltips are value-first, use `textContent` only, have ≥ 24 px node hit targets, and also work on keyboard focus.
- [ ] Rescore and edge edits round-trip: ledger → derived run → workbook → redraw with positions unchanged. A toast reports the change. Undo works for 30 s.
- [ ] Locked-workbook, snapshot, degraded, empty and error states render as in §9.
- [ ] Light and dark themes: OS setting respected; toggle overrides both ways; tokens exactly as in §5.
- [ ] The four panels navigate with ← / →, not while typing; the Leads panel is a complete table view.
- [ ] No request leaves `127.0.0.1` (CSP verified in a test); all writes require the session token.
