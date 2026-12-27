# Diagram atlas

A standalone, code-generated visual atlas of the TCP load balancer, from the
kernel primitives up to the assembled process. The output is
`docs/diagrams/index.html`: a small page shell with zero dependencies that
opens directly from `file://`. Each figure lives in its own lazily loaded
chunk under `figs/` and is mounted as inline SVG on demand.

Every figure has a light and a dark variant. The page ships both in the chunk;
switching the theme swaps mounted diagrams in place.

## Visit it

Open `docs/diagrams/index.html` in a browser.

- **Lazy diagrams:** figures near the viewport are loaded and mounted as you
  scroll. The rest of the shell stays light; chunks are prefetched after idle
  so printing has every diagram available.
- **Edge highlighting:** hover any box in a diagram to highlight its outgoing
  arrows (orange) and incoming arrows (blue), thicken their strokes, and fade
  the unrelated edges and nodes. Labels on those edges take the same highlight
  colour. No glow filters are used, so text stays crisp.
- **Pinning:** hover a box and press/hold `Ctrl` or `Shift` to pin the exact
  highlight currently shown. While the modifier is held, moving over other
  boxes, scrolling the page, or panning the diagram does not replace the pinned
  arrows. Releasing the modifier clears the pin. A small badge shows the pinned
  state.
- **Lightbox:** click a diagram or its expand button to open it in a
  full-height inspection view. It fits to the window on open; zoom with the
  mouse wheel, the `−`/`+` buttons, or `+`/`-` keys; pan by dragging (touch
  drag and two-finger pinch are supported too); double-click toggles between
  fit and zoomed-in. `Fit` or `0` resets to fit, the percentage button resets
  to 100%, and `Esc`, the close button, or clicking the backdrop closes it.
  The same hover and pin interactions work at any zoom level.
- **Theme:** the moon/sun button switches between light and dark. With no saved
  choice the page follows the OS `prefers-color-scheme` and keeps following it
  if the OS switches. An explicit choice is stored in `localStorage` under
  `atlas-theme` and applied before first paint.
- **Print / PDF:** the **Print / Save PDF** button (or `Ctrl`/`Cmd`+`P`) loads
  any remaining chunks, mounts every figure in the light palette, and opens the
  browser print dialog. The page restores the current theme and previous mount
  state afterwards. Browser-menu printing is handled by `beforeprint` /
  `afterprint` as well.

## Layout

| Path | Role |
| --- | --- |
| `src/NN-<slug>.mmd` | One Mermaid source per figure. `NN` sets the global order; `<slug>` is the figure id/anchors (`#fig-<slug>`) and SVG filename (`svg/<slug>.svg`). |
| `svg/<slug>.svg` | Generated, annotated light SVGs (regenerated on every build; do not edit by hand). |
| `svg/dark/<slug>.svg` | Generated dark SVGs, derived from the polished light SVGs by `darken_svg()` (regenerated; do not edit by hand). |
| `figs/<slug>.js` | Generated per-figure payloads containing `{light, dark}` SVG strings. Classic-script JSONP (`window.__ATLAS_FIGS__[id] = ...`) so `file://` works without ES modules or `fetch`. |
| `index.html` | Generated page shell. Do not edit by hand. |
| `build.py` | Renders all sources in parallel, polishes SVGs, adds interaction annotations, derives dark SVGs, writes chunks and `index.html`. |
| `template.html` | Page shell, light/dark CSS tokens, card layout, lazy loader, highlight/pin JS, zoomable/pannable lightbox, theme toggle and print flow. |
| `mermaid-config.json` | Light Mermaid theme, fonts, spacing and `wrappingWidth` (the dark SVG palette is a remap, not a second Mermaid render). Uses native SVG `<text>` labels (`htmlLabels: false`). |
| `puppeteer-config.json` | Headless Chromium arguments (`--no-sandbox`). |

There are 32 figures in 6 chapters:

1. `bricks` — kernel and data primitives (socket fds, TCP half-close,
   `Backend`, `Buffer`, `Session`, epoll, shared atomics).
2. `mechanisms` — routing policies, active health probe/sweep, threaded relay,
   signals.
3. `components` — module map, `main()` startup, algorithm vtable, CLI/config,
   logger, `dummy_backend`.
4. `epoll` — the `EpollCore` engine: loop, dispatch order, mask rules, session
   state machine, failover, half-close, teardown, workers.
5. `system` — assembled architecture, bricks-to-system map, process/thread/fd
   views.
6. `benchmarks` — data-driven placeholder cards for throughput, latency and
   failover recovery; edit `BENCHMARK_METRICS`/`BENCHMARK_CHART` in `build.py`
   or add `.mmd` figures with `%% chapter: benchmarks`.

## How interactions are built

`build.py` annotates the rendered SVGs before writing chunks:

- **Flowchart:** nodes and clusters get `data-atlas-node`; edges and edge
  labels get `data-atlas-from` / `data-atlas-to` by resolving Mermaid's
  `L_<src>_<dst>_<n>` ids.
- **Sequence:** top and bottom participants get `data-atlas-node`; message
  lines and their text labels get `data-atlas-from` / `data-atlas-to` from
  Mermaid's `data-et="message"` attributes.
- **State:** state nodes get `data-atlas-node`; transitions get
  `data-atlas-from` / `data-atlas-to` in source transition order.

Every genuine SVG id and CSS selector is namespaced per figure by replacing
`my-svg` with `svg-<figid>`, so multiple inline diagrams can share one HTML
document without collisions. The lightbox adds a further `svg-lb-<figid>`
prefix to its clone.

## Rebuild

```bash
python3 docs/diagrams/build.py
```

The script runs `npx --yes @mermaid-js/mermaid-cli` (mmdc) with Chromium in
headless mode, 4 renders at a time. Requirements:

- Node/npx (the first run downloads mermaid-cli into the npx cache).
- Chromium. `build.py` defaults `PUPPETEER_EXECUTABLE_PATH` to
  `/usr/bin/chromium`; override it if Chromium lives elsewhere:

```bash
PUPPETEER_EXECUTABLE_PATH=/path/to/chromium python3 docs/diagrams/build.py
```

- The `"Noto Sans"`, `"DejaVu Sans"` font stack used by both Mermaid and
  `build.py` (`FONT_CSS`). The SVGs are measured and rendered with these local
  fonts, so anyone viewing them elsewhere (including `imv`/`rsvg-convert`)
  must have at least one installed; `fc-match "Noto Sans"` checks.
- Diagrams use native SVG `<text>` (`htmlLabels: false`) and every `<text>`
  gets `xml:space="preserve"` in `polish_svg()`. This avoids `foreignObject`
  HTML labels, which `imv`/librsvg cannot draw and which clipped in headed
  Chromium when `system-ui` resolved to a wider font than headless used.
  Do not switch `htmlLabels` back to `true`.

A full build takes roughly 20–30 s and renders each figure only once (the dark
SVG is a colour remap of the light one). It deletes stale light/dark SVGs and
figure chunks first, then regenerates `svg/*.svg`, `svg/dark/*.svg`,
`figs/*.js` and `index.html`. If any diagram fails to parse or render, the
build prints every failure and exits non-zero without writing a partial page.
If a figure uses a colour not in `DARK_COLORS`, the build still succeeds but
warns: `Unmapped colours left unchanged in dark mode: ...` — add the mapping to
`darken_svg`'s palette before relying on it. Annotation warnings flag any
diagram whose edges could not be resolved; the page still renders, but hover
highlighting may be incomplete for that figure.

## Adding or editing a figure

Each `.mmd` file starts with metadata carried in Mermaid comments (`%%`), which
`build.py` parses:

```mermaid
%% chapter: epoll
%% label: Engine · Half-close
%% title: Deferred FIN — shutdown only after queued bytes leave
%% subtitle: One sentence for the card.
%% notice: A bullet for the "What to notice" panel.
%% notice: More bullets as needed.
flowchart TB
  ...
```

- `chapter` must be one of `bricks`, `mechanisms`, `components`, `epoll`,
  `system`, `benchmarks`. Chapter metadata (title, intro, accent) lives in
  `CHAPTERS` in `build.py`.
- Filename pattern `NN-<slug>.mmd`; two digits keep source order, and the
  figure number in cards comes from that sorted order. To split or insert a
  figure, renumber the files.
- `notice` lines are inserted into the card as HTML, so HTML entities
  (`&lt; &gt; &amp; &quot;`) are required for code-like text. In Mermaid
  labels, escape `<`, `>`, `&` and avoid unescaped `"` inside quoted labels.
- Dark mode re-colours every hex / `rgb()` / `rgba()` / `hsl()` value and named
  `black`/`white` through `DARK_COLORS`, `RGBA_DARK` and `NAMED_DARK` at the
  top of `build.py`. Stick to the existing `classDef` palette when adding
  figures (orange `#FFF7ED/#C2410C/#431407`, amber `#FEF3C7/#B45309/#431407`,
  indigo `#EEF2FF/#4338CA/#1E1B4B`, green `#ECFDF5/#059669/#065F46`, red
  `#FEF2F2/#DC2626/#7F1D1D`, violet `#F5F3FF/#7C3AED/#4C1D95`, slate
  `#F8FAFC/#64748B/#334155`) or add entries for anything new.

### Interaction annotations

Hover highlighting relies on the build-time annotations above. To keep it
working when adding diagrams:

- Flowcharts need normal Mermaid edge ids (`A --> B`), and node/cluster ids
  should be unique and not use `_` in confusing ways; `build.py` warns on
  unresolved edges.
- Sequence diagrams should use standard participants and messages; labels
  are attached to the message that follows them.
- State diagrams should use simple `State --> State : label` transitions in
  source order; notes and `direction` lines are ignored for transitions.

### Layout tips

- Cards display SVGs at natural width up to 100% of the card column (about
  1000 px on desktop). A very wide one-row chart gets scaled down and its text
  shrinks; a very tall narrow chart uses only a thin strip. Aim for a width
  around 800–1400 px and height under ~1700 px.
- Mermaid ignores `direction` inside a subgraph if that subgraph (or a node in
  it) is linked to something outside. Use unlinked subgraphs for horizontal
  rows, then order rows with invisible links (`A ~~~ B`).
- Don't reuse a node id with two different labels in one chart: Mermaid keeps
  one node and can silently merge paths. Use unique ids.
- A subgraph-to-subgraph edge (`CLIENT <-->|"label"| LB`) draws a clean
  boundary link between stacked groups.
- `wrappingWidth` in `mermaid-config.json` wraps long labels; explicit `<br/>`
  gives the most control.
