# Network view — design brief

| | |
|---|---|
| **Status** | v1.1, normative for design §14.3 (the block 6 builder must meet the acceptance checklist in §11) |
| **Date** | 7 December 2026 |
| **Files** | `leads/CareerSeer-network.html`, served by `careerseer view`; reads `leads/CareerSeer-leads.xlsx` from the same folder |

## 1. What the view is for

The reader comes with four questions, in this order:

1. **What's new and worth my time?** NEW, open, high-scoring leads.
2. **What does the market look like?** Families of similar jobs (clusters) and the roles between them (bridges).
3. **Why does this job score what it does?** The breakdown, the bridges, and the effect of my own ratings.
4. **The model is wrong here; let me correct it.** Rescore a job or change a link, and watch the effect spread.

## 2. Design language

**Character: a quiet instrument.**
- Calm, editorial and precise, closer to a well-made map than a dashboard.
- Colour is spent on one thing only, cluster identity.
- Everything else is ink on paper: neutral surfaces, hairlines, generous space.
- Motion explains cause and effect, never decorates.

| Element | Rule |
|---|---|
| **Surfaces** | Page plane `#f9f9f9` / dark `#0b0b0b`; canvas and drawer `#ffffff` / dark `#191919`. No gradients. No background patterns or textures. |
| **Ink** | Primary `#191919` / `#efefef` for titles, values and selection. Secondary `#666666` / `#9c9c9c` for labels and meta. Hairlines `#e7e7e7` / `#303030`. |
| **Colour** | The 8 categorical hues (§4) appear only on nodes, intra-cluster edges and cluster territories. UI chrome is always neutral. |
| **Type** | `system-ui, -apple-system, "Segoe UI", sans-serif`. Scale: 12 · 13 · 14 · 16 · 20 · 32 px. Weights 400 / 500 / 600. Tabular figures in tables only; the hero score uses proportional figures. |
| **Spacing** | 4 px base grid: 4 · 8 · 12 · 16 · 24 · 32. The drawer has 24 px padding; filter controls have 8 px gaps. |
| **Shape** | Cards, inputs and drawer use an 8 px radius; buttons and chips 6 px; tooltips 6 px. Nodes are perfect circles, and lines have round caps and joins. |
| **Elevation** | Only floating things are lifted: drawer, tooltip, toast, combobox menu. They get a 1 px `--border` plus a soft shadow (`0 4px 16px rgba(0,0,0,.08)`, dark `rgba(0,0,0,.4)`). Everything else is flat. |
| **Motion** | UI responses take 120–160 ms ease-out. Data changes (size, position, opacity) take 400 ms using `cubic-bezier(.2,.7,.2,1)`. No bounce, no springs, no looping animations. `prefers-reduced-motion` drops everything to instant. |
| **Density** | At "fit" zoom the graph fills about 85 % of the canvas, with a 32 px inset margin. Labels never overlap (§5.4). |
| **Themes** | Light and dark are both designed, not inverted. The OS setting is the default, and the header toggle (light / dark / system) wins both ways. |

## 3. Structure: slide panels

The view has **four full-screen panels**. The ← and → keys move between them, with visible previous/next buttons and a counter ("2 / 4"). Arrow keys move panels only when focus is not in a form control and no edge is selected.

| # | Panel | Purpose |
|---|---|---|
| 1 | **Network** | The graph, the detail drawer, editing |
| 2 | **Leads** | Every lead in a sortable, filterable table. Rows open the same drawer. |
| 3 | **Market map** | One row per cluster, with a colour swatch, name (top terms), count, median final score (bar), NEW count, remote share and top companies |
| 4 | **Runs** | The run log, plus "new since your last visit" (last visit kept in `localStorage`) |

**Persistent across panels:**
- the header: title, data timestamp, ● live or snapshot, theme toggle, keyboard-help button;
- the filter row.

Filters scope all four panels.

```
┌──────────────────────────────────────────────────────────────────────────┐
│ CareerSeer · data from 07 Dec 2026 07:02 · ● live       [◐ theme] [?]    │
├──────────────────────────────────────────────────────────────────────────┤
│ [NEW only] [Open only] [Clusters ▾] [Min score ──●── 0.55] [Search /] [Fit]│
├───────────────────────────────────────────────────────┬──────────────────┤
│                                                       │ Detail drawer    │
│                graph canvas (SVG)                     │ 380 px, slides   │
│                                                       │ in on selection  │
├───────────────────────────────────────────────────────┴──────────────────┤
│ ● Cluster names…  · size = score · line = link strength · ◎ NEW · ⦿ rated │
│                                                               ‹ 1 / 4 ›  │
└──────────────────────────────────────────────────────────────────────────┘
```

## 4. Colour

There are 8 cluster hues, assigned in **fixed order by cluster ID** and stored in the workbook (`cluster_slot`), so a cluster keeps its colour across runs and filters. A 9th cluster or later becomes "Other" (neutral gray).

| Slot | Light | Dark |
|---|---|---|
| 1 blue | `#257de0` | `#338ced` |
| 2 orange | `#f47230` | `#e76624` |
| 3 aqua | `#00b894` | `#00a888` |
| 4 yellow | `#f2a600` | `#d28e05` |
| 5 magenta | `#ee7fac` | `#e24d8b` |
| 6 green | `#008a17` | `#0aac23` |
| 7 violet | `#6a4ce2` | `#9887ef` |
| 8 red | `#ec4647` | `#eb6263` |
| Other | `#c2c2c2` | `#474747` |

- **Text never wears a cluster colour.** Labels stay in the ink colours, next to a coloured swatch or node.
- **Implementation:** CSS custom properties on `.viz-root`; a dark override under `prefers-color-scheme`; a `[data-theme]` override from the toggle.

## 5. Nodes

### 5.1 Anatomy

| Part | Encodes | Spec |
|---|---|---|
| Fill | Cluster | Slot colour |
| Area | Final score | Radius = 4 + 10·√score px (8–28 px diameter) |
| Separator ring | — | 1.5 px ring in the surface colour, so overlapping nodes stay separate |
| NEW ring | Lead first seen in the latest run | 2 px ring in primary ink, 2 px outside the separator |
| Centre dot | Rated by you | 3 px dot in the surface colour |
| Hollow | Expired, or filtered out by a hard filter | Surface fill, 1.5 px ring in the slot colour, 45 % opacity |

### 5.2 States and behaviour

| State | Behaviour |
|---|---|
| **Rest** | As anatomy. Title labels follow the label rules (§5.4). |
| **Hover** | Grows to 1.15× over 120 ms. Its edges rise to full opacity and +0.5 px. The tooltip appears after 80 ms. Nothing else dims. |
| **Selected** | 3 px primary-ink ring. Neighbours stay full. Everything else fades to 18 % over 160 ms. The selected node's edges switch to primary ink. Labels appear for it and its neighbours. The drawer slides in from the right (160 ms). |
| **Dragged** | Pointer down plus a move of 4 px or more starts a drag. The node follows the pointer and its edges follow live. On release the position is **pinned**: appended to `ledgers/layout.jsonl` (a fourth append-only ledger, alongside those in design §14.2) and marked with a small pin glyph in the tooltip. Double-click a pinned node to release it back to its computed position, animated over 400 ms. |
| **Rescored** | See §7. |
| **NEW, first view** | On the first load after a run, NEW nodes play one 600 ms ring pulse, staggered by rank. It never loops. |

### 5.3 Layout: a spring model where link strength is stiffness

The picture *is* the similarity structure. Each link is a spring whose stiffness and rest length come from its strength:
- strongly similar jobs are pulled close and held tightly;
- weak links are long and slack;
- unlinked jobs push apart.

Clusters therefore form on their own, and bridge roles settle where competing springs balance them, between territories.

| Force | Formula | Default | Effect |
|---|---|---|---|
| **Edge spring** (Hooke) | $F = k_{ij}\ (d_{ij} - L_{ij})$ with stiffness $k_{ij} = k_0\ w_{ij}^{\gamma}$ and rest length $L_{ij} = L_\text{min} + (L_\text{max} - L_\text{min})(1 - w_{ij})$ | $k_0 = 0.08$, $\gamma = 1.5$, $L_\text{min} = 30$ px, $L_\text{max} = 160$ px | Strong links are short and stiff. $\gamma > 1$ makes strong links dominate, which sharpens clusters. |
| **Repulsion** (all pairs, Barnes–Hut θ = 0.9) | $F = q_i q_j / d^2$, with charge $q \propto$ node radius | $q_0 = 900$ | Spreads unrelated jobs; big (high-score) nodes claim more room |
| **Collision** | Hard minimum distance $r_i + r_j + 4$ px | — | No overlapping nodes |
| **Cluster cohesion** | Pull towards the cluster centroid, $F = k_c\ d$ | $k_c = 0.01$ (weak) | Only tidies territory edges. Springs do the real clustering, so this never forces a bridge into one family. |
| **Centre gravity** | $F = k_g\ d$ to the canvas centre | $k_g = 0.005$ | Keeps disconnected components on screen |

- **Integration:** velocity Verlet with damping 0.85 and a linear cooling schedule over a **fixed 600 iterations**, seeded. It is computed **server-side in Python** (numpy), so positions are deterministic and identical on every machine.
- **Stable across runs.** Existing nodes are anchors with 20× mass and move at most 8 px per run. New nodes start at their strongest neighbour, or at their cluster centroid if they have none. Only new nodes and their one-hop neighbours relax. Daily runs never reshuffle the map.
- **User pins** are fixed points: infinite mass, never moved by any force.
- All constants live in `careerseer.yaml` (`view.layout`).
- **Territories:** each cluster gets a soft hull (convex hull of its nodes, padded 18 px, corners rounded with a 12 px radius). It is filled with the slot hue at 6 % opacity (dark: 10 %), with no stroke. The cluster name sits above the hull's top edge in 13 px / 600 secondary ink.

### 5.4 Labels

- Job titles appear (truncated at 30 characters with an ellipsis) for:
  - the top 12 nodes by final score;
  - the selected node and its neighbours;
  - the hovered node.
- A label sits to the right of its node, or to the left if that is the free side. Labels have a 2 px halo in the surface colour.
- **Collisions:** labels are placed greedily in priority order (selected > hovered > score). A label that would overlap one already placed is skipped.
- **Semantic zoom:**

  | Zoom | What shows |
  |---|---|
  | Below 0.6× | Hulls, cluster names and nodes only |
  | 0.6–1.5× | Rules above |
  | Above 1.5× | All titles that fit |

## 6. Edges

### 6.1 Anatomy

| Part | Encodes | Spec |
|---|---|---|
| Width | Link strength | 0.75–3.5 px, linear in strength |
| Colour, inside a cluster | Belongs to a family | Slot hue at 30 % opacity |
| Colour, across clusters | **Bridge link** | Primary ink at 45 % opacity. Bridges are deliberately the darkest lines on the map. |
| Edited by you | Your judgement | Full-opacity primary ink, plus a 5 px midpoint handle (surface fill, 1.5 px ink ring) |
| Drawing | — | Straight lines with round caps, drawn beneath nodes. Ends stop at the node edge. |
| Level of detail | — | Above 1,200 visible edges, links weaker than 0.3 are hidden until zoom passes 1.5×; the legend shows "n weak links hidden" |

### 6.2 Behaviour

| Action | Behaviour |
|---|---|
| **Hover** | 12 px invisible hit stroke. The edge thickens +1 px and its two end nodes lift (1.1×). Tooltip: "link 0.72 · computed 0.64 · set by you". |
| **Click** | Selects the edge: primary ink, endpoints ringed, everything else faded to 18 %. The drawer switches to **edge mode**. |
| **Adjust** | Three ways: the drawer slider (0–1, step 0.01); the mouse wheel over the selected edge (±0.02 per notch); the keys `[` and `]` (±0.05). The line thickness previews live. Changes commit 400 ms after the last input. Then (a) the scores propagate (§7) and (b) **the spring changes, so the layout relaxes locally** (§6.3). |
| **Reset** | "Reset to computed" in the drawer. The edge animates back to the computed width, and the handle disappears. |
| **Remove** | "Remove link" in the drawer, or Delete with the edge selected. The edge fades out over 200 ms, with **Undo** in a toast for 30 s. Removed links are kept in the ledger. A "show removed links" toggle draws them as 1 px dotted secondary-ink lines (the only dotted lines in the view). |
| **Create** | Shift-drag from node A: a rubber-band line follows the pointer, and valid targets lift as it passes them. Release on node B to create the link at strength 0.5 and open edge mode for fine-tuning. Release on empty canvas to cancel. |

### 6.3 Edge edits move the picture

Because link strength is spring stiffness (§5.3), changing a link physically changes the map. The user sees their judgement take shape:
- **Strengthen a link:** the two jobs draw together.
- **Weaken or remove it:** they drift apart.
- **Create one:** the jobs are pulled towards each other, possibly carrying a job across into another territory.

**Local relaxation:**
1. **Which nodes move:**
   - the two endpoints;
   - their one-hop neighbours;
   - nothing else, and never pinned nodes. All other nodes are fixed anchors.
2. **How:** the server reruns the force model on that neighbourhood for a fixed 200 iterations, seeded by the edit's ledger sequence number. The result is deterministic and stored in `ledgers/layout.jsonl` as derived positions, distinct from user pins.
3. **Animation:** the moved nodes glide from old to new positions over 600 ms with the data easing. Their edges follow, and territories re-hull at the end.
4. **Undo** restores both the strength and the previous positions.

## 7. Rescoring and propagation: behaviour

This makes §11.7 of the design visible. Correcting the model should feel like dropping a stone in water.

1. **Edit.** You set *my score* in the drawer (number input plus slider) or in the Leads table.
2. **Commit.** 400 ms after the last change, the drawer shows "Saved · recomputing…". The graph holds at 70 % opacity without moving.
3. **Ripple.** When the derived run returns:
   - **The rated node:** a 1 px ring expands from it over 500 ms and fades. Its size animates to the new score.
   - **Neighbours one link away:** they animate their size changes 150 ms later.
   - **Neighbours two links away:** 150 ms after that.
   - **Floating delta labels** ("+0.09", in primary ink with a surface halo) rise 8 px above each adjusted node and fade after 3 s.
   - **Carrying edges:** the edges that carried influence pulse once to full opacity along the path.
4. **Toast.** It lists what moved ("6 jobs adjusted · largest +0.09 Job X"), with **Undo** for 30 s.
5. **Inspect.** Selecting any adjusted node shows its contributions in the drawer as diverging bars, each with a sentence such as "+0.089 from your rating of Job A · link 0.80". Positive bars are blue `#2370cd` / `#338ced`, negative red `#dc3c3d` / `#eb6263`, and the zero line is gray.

**A rescore never moves nodes:** score is node size, not a spring. Only sizes, labels and opacities change. Edge edits do move nodes (§6.3), because they change the springs.

## 8. Detail drawer

**Node mode, top to bottom:**
1. **Title**, linking to the posting in a new tab (`rel="noopener noreferrer"`). Below it: company · location, and NEW / EXPIRED chips.
2. **Final score**, the hero number at 32 px / 600, with "base 0.71 + network +0.04" beneath in secondary ink.
3. **Your input:**
   - *my score*: number input plus slider;
   - *status*: interested · applied · interviewing · rejected · not for me;
   - *notes*.

   Each saves on change.
4. **Why this score:** contribution bars sorted by size, in the node's cluster hue at 80 %, with values at the bar ends. Then rule adjustments as signed text rows.
5. **Network adjustment:** the diverging bars described in §7.
6. **Bridges:** chips for the skill-area pairs this role bridges, with β.
7. **Evidence:** liveness ("open · checked 07 Dec 07:02 via ATS") and source links.

**Edge mode:**
- the two job titles, each with its cluster swatch;
- strength (hero number) with "computed 0.64" beneath;
- the slider;
- Reset and Remove;
- "jobs affected by this link": the rated jobs whose influence travels through it.

## 9. Tooltips, filters and keyboard

**Tooltips:**
- **Value first:** final score in bold, then title, company, cluster swatch and name, NEW or EXPIRED.
- Text is inserted with `textContent` only, because titles are untrusted data.
- They follow the pointer with a 12 px offset and flip at the viewport edges.

**Filters** sit in one row: NEW only, Open only (on by default), Clusters (multi-select with swatches), Min score (slider with value), Search (`/` to focus), and Fit.
- A filter never moves a node. Filtered-out nodes and their edges fade out over 160 ms.

**Keyboard:**

| Key | Action |
|---|---|
| Tab | Moves through nodes by rank |
| Enter | Selects |
| Esc | Clears the selection |
| `[` `]` | Adjust the selected edge |
| Delete | Removes the selected edge |
| ← → | Panels |
| `/` | Search |
| `?` | Shows the shortcuts |

## 10. States

| State | What you see |
|---|---|
| Live | "● live" in the header; the page polls the workbook every 5 s and redraws in place when it changes |
| Snapshot (HTML opened directly) | A neutral banner: "Snapshot from 07 Dec 2026 07:02 · open with 'Open CareerSeer' for live data and editing". Edit controls are disabled, and their tooltips say why. |
| Workbook open in Excel | A banner: "Your edits are saved · close the workbook in Excel to refresh it". Editing continues. |
| Degraded last run | A banner naming the sources that were missing |
| Empty | A centred message with a "Clear filters" button |
| Load error | A plain message with the file path checked; no stack trace |

## 11. Acceptance checklist (block 6)

- [ ] Opening via the launcher shows the graph from `./CareerSeer-leads.xlsx` with no user action. Opening the HTML directly shows the snapshot banner.
- [ ] Cluster colours: 8 hues in fixed slot order plus Other, stable across runs and filters; territories and cluster names drawn.
- [ ] Nodes: area ∝ score; NEW ring with a one-time pulse; rated centre dot; expired hollow; hover lift; selection fade; drag-to-pin persisted, and double-click to unpin.
- [ ] Edges: width ∝ strength; intra-cluster tinted; bridges in ink; edited edges have a handle; wheel, `[` `]` and slider adjust with live preview; Shift-drag creates; Delete removes with Undo.
- [ ] Rescore ripple runs in the order of §7. Rescores never move nodes, and the toast and Undo work.
- [ ] The spring model of §5.3: stiffness and rest length derive from link strength. A test shows that raising one link's strength shortens that pair's distance after layout, and that the same inputs give identical positions.
- [ ] Edge edits trigger the local relaxation of §6.3: only endpoints and their one-hop neighbours move; pins never move; Undo restores positions.
- [ ] The layout is stable across runs: existing nodes move at most 8 px; new nodes enter next to their strongest neighbour.
- [ ] Labels never overlap; semantic zoom thresholds apply.
- [ ] Light and dark themes both follow §2 and §4; the toggle overrides the OS setting both ways.
- [ ] The four panels navigate with ← and →, but not while typing or with an edge selected.
- [ ] All states in §10 render. No request leaves `127.0.0.1` (CSP tested), and every write needs the session token.
