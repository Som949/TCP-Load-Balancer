#!/usr/bin/env python3
"""Render docs/diagrams/src/*.mmd -> svg/*.svg + lazy figures/ chunks -> index.html."""
from __future__ import annotations

import colorsys
import concurrent.futures
import html
import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SRC = ROOT / "src"
SVG = ROOT / "svg"
SVG_DARK = SVG / "dark"
FIGS = ROOT / "figs"
CONFIG = ROOT / "mermaid-config.json"
PUPPETEER = ROOT / "puppeteer-config.json"
# Diagrams use native SVG <text> (htmlLabels:false) and an explicit font family
# installed on this machine; system-ui resolves differently in headed vs
# headless Chromium and would overflow the measured node boxes.
FONT_CSS = '"Noto Sans", "DejaVu Sans", sans-serif'

# Every colour used by mermaid-config.json and the classDefs in src/*.mmd,
# mapped from the light canvas to the dark canvas. darken_svg() rewrites a
# rendered SVG in one pass and build() warns about any colour not listed here.
DARK_COLORS = {
    # surfaces, lines, ink
    "#ffffff": "#1b2432",  # default node fill, label boxes
    "#f8fafc": "#1e293b",  # neutral slate nodes
    "#f1f5f9": "#243044",  # de-emphasised fill
    "#e2e8f0": "#2a3a50",  # sequence activation bars
    "#f4f4f4": "#1e293b",  # state composite container
    "#e0e0e0": "#263447",  # state alt container
    "#fbfaf7": "#0f141c",  # subgraph / cluster background
    "#d6d3cd": "#344153",  # cluster border
    "#cbd5e1": "#3d4c60",  # label box border, loop lines
    "#94a3b8": "#64748b",  # actor lifelines, subtle borders
    "#64748b": "#94a3b8",  # edges, neutral strokes
    "#475569": "#718096",  # node / actor borders
    "#334155": "#cbd5e1",  # labels, signal text
    "#17202a": "#e6edf5",  # primary text / titles
    "#eaeaea": "#1e293b",  # sequence actor box fill
    "#666": "#64748b",     # sequence actor / note borders
    "#999": "#475569",     # sequence lifelines
    "#0b0b0b": "#cbd5e1",  # arrowhead fill
    "#0e0a06": "#e6edf5",  # error text
    "#000000": "#cbd5e1",  # state-start circle (flood-colour restored below)
    "#000": "#cbd5e1",     # katex fallback
    "#dbdbdb": "#3a4759",  # hsl(210 0% 86%) utility border
    "#dcdcdc": "#3a4759",
    "#e1e1e1": "#263447",  # hsl(210 0% 88%) gradient stop
    # node text inks
    "#431407": "#ffedd5",
    "#1e1b4b": "#e0e7ff",
    "#065f46": "#d1fae5",
    "#7f1d1d": "#fee2e2",
    "#4c1d95": "#ede9fe",
    "#78350f": "#fde68a",
    # warm / orange
    "#fff7ed": "#2a1a11",
    "#c2410c": "#fb923c",
    # amber
    "#fef3c7": "#3a2a0c",
    "#b45309": "#fbbf24",
    # indigo
    "#eef2ff": "#232b4a",
    "#4338ca": "#818cf8",
    # green
    "#ecfdf5": "#0f2e26",
    "#059669": "#34d399",
    # red
    "#fef2f2": "#3a1616",
    "#dc2626": "#f87171",
    # violet
    "#f5f3ff": "#261d3d",
    "#7c3aed": "#a78bfa",
    # notes
    "#fffbeb": "#2e2812",
    "#fcd34d": "#b45309",
    "#edf2ae": "#2e2812",
}
RGBA_DARK = {
    (255, 255, 255, 0.5): "rgba(20, 27, 36, 0.88)",  # labelBkg behind edge labels
    (185, 185, 185, 1): "rgba(0, 0, 0, 0.45)",       # neo drop shadows
}
NAMED_DARK = {"black": "#cbd5e1", "white": "#1b2432"}
COLOR_RE = re.compile(
    r"(?<![\w-])("
    r"#[0-9a-fA-F]{3,8}\b"
    r"|rgba?\(\s*\d+\s*,\s*\d+\s*,\s*\d+(?:\s*,\s*[\d.]+)?\s*\)"
    r"|hsl\([^)]*\)"
    r"|\bblack\b"
    r"|\bwhite(?!-)\b"
    r")",
    re.I,
)

CHAPTERS = [
    {
        "id": "bricks",
        "num": "01",
        "kicker": "Chapter 01 · Bricks",
        "title": "The tiny pieces",
        "accent": "amber",
        "intro": "Everything else is built out of these. A file descriptor, the two directions of a TCP connection, a shared counter block, a 16 KiB buffer, one session object, and the kernel readiness model.",
    },
    {
        "id": "mechanisms",
        "num": "02",
        "kicker": "Chapter 02 · Mechanisms",
        "title": "How the pieces decide and move data",
        "accent": "teal",
        "intro": "The routing algorithms, the health probe loop, the threaded relay, and the signal plumbing — each one is a small machine built from the bricks.",
    },
    {
        "id": "components",
        "num": "03",
        "kicker": "Chapter 03 · Components",
        "title": "Assembled machines",
        "accent": "blue",
        "intro": "How the bricks and mechanisms are wired into files, threads, and the startup path of the running binary.",
    },
    {
        "id": "epoll",
        "num": "04",
        "kicker": "Chapter 04 · Epoll engine",
        "title": "The event-loop engine",
        "accent": "violet",
        "intro": "How the event-loop engine turns readiness into complete TCP sessions: one epoll instance per worker, non-blocking sockets, per-direction buffers, passive failover, and clean teardown.",
    },
    {
        "id": "system",
        "num": "05",
        "kicker": "Chapter 05 · Whole system",
        "title": "All the bricks, connected",
        "accent": "rose",
        "intro": "The complete system at a glance: both engines that share one backend pool and algorithm, plus the threads, sockets, and ports the OS sees.",
    },
    {
        "id": "benchmarks",
        "num": "06",
        "kicker": "Chapter 06 · Benchmarks",
        "title": "Measured behaviour",
        "accent": "green",
        "intro": "Results from reproducible benchmark runs live here: throughput, tail latency, and failover recovery. The cards below are placeholders until measurements are added.",
        "placeholder": True,
    },
]

# Edit these placeholders with measured values and chart/diagram content.
# If a future .mmd source uses `%% chapter: benchmarks`, build() renders it as a
# regular figure in this chapter automatically; the placeholder cards remain.
BENCHMARK_METRICS = [
    {
        "label": "Throughput",
        "value": "—",
        "unit": "req/s",
        "note": "Sustained requests per second across worker counts and connection modes.",
    },
    {
        "label": "Latency",
        "value": "—",
        "unit": "p50 / p99 ms",
        "note": "Connection setup and request round-trip latency under increasing concurrency.",
    },
    {
        "label": "Failover recovery",
        "value": "—",
        "unit": "ms",
        "note": "Time to connect to the next healthy backend after an upstream failure.",
    },
]
BENCHMARK_CHART = {
    "title": "Benchmark charts",
    "note": "Reserved for plots, tables, or benchmark diagrams. Replace this placeholder with measured results when available.",
}


def parse_source(path: Path) -> dict:
    meta = {"notices": []}
    for line in path.read_text().splitlines():
        if not line.startswith("%%"):
            continue
        body = line[2:].strip()
        if ":" not in body:
            continue
        key, value = body.split(":", 1)
        key, value = key.strip().lower(), value.strip()
        if key == "notice":
            meta["notices"].append(value)
        else:
            meta[key] = value
    return meta


def render_one(path: Path) -> tuple[Path, str]:
    out = SVG / f"{path.stem.split('-', 1)[1]}.svg"
    env = os.environ.copy()
    env.setdefault("PUPPETEER_EXECUTABLE_PATH", "/usr/bin/chromium")
    cmd = [
        "npx", "--yes", "@mermaid-js/mermaid-cli",
        "-i", str(path), "-o", str(out),
        "-c", str(CONFIG), "-p", str(PUPPETEER), "-b", "transparent",
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, env=env)
    if res.returncode != 0:
        raise RuntimeError(f"mermaid failed for {path.name}:\n{res.stdout}\n{res.stderr}")
    return out, res.stderr


def polish_svg(svg: str) -> str:
    # Keep SVGs light: use the explicit local font stack instead of bundled webfonts.
    svg = re.sub(r"@font-face\s*\{.*?\}", "", svg, flags=re.S)
    svg = svg.replace('"trebuchet ms",verdana,arial,sans-serif', FONT_CSS)
    svg = svg.replace('"trebuchet ms", verdana, arial, sans-serif', FONT_CSS)
    # librsvg (imv) trims spaces at tspan boundaries unless whitespace is
    # preserved; Chromium already renders the same either way.
    svg = svg.replace("<text ", '<text xml:space="preserve" ')
    # Give every SVG an intrinsic pixel size so it keeps a natural width when
    # inlined in the card and can still shrink to fit narrow screens.
    vb = re.search(r'viewBox="([-\d.]+)\s+([-\d.]+)\s+([-\d.]+)\s+([-\d.]+)"', svg)
    if vb:
        w, h = float(vb.group(3)), float(vb.group(4))
        W, H = int(w + 0.999), int(h + 0.999)
        head_end = svg.find(">")
        head = svg[:head_end + 1]
        head = re.sub(r'\bwidth="[^"]*"', f'width="{W}"', head, count=1)
        head = re.sub(r'\bheight="[^"]*"', f'height="{H}"', head, count=1)
        if 'height="' not in head:
            head = head.replace(f'width="{W}"', f'width="{W}" height="{H}"', 1)
        head = re.sub(r'style="[^"]*"', f'style="max-width:100%;height:auto;background-color:transparent;"', head, count=1)
        svg = head + svg[head_end + 1:]
    return svg


# ---------------------------------------------------------------------------
# Build-time annotations for interactive edge highlighting
# ---------------------------------------------------------------------------

TAG_RE = re.compile(r"<[^>]+>")


def _attrs(tag: str) -> dict[str, str]:
    return {m.group(1): m.group(2) for m in re.finditer(r'([\w:-]+)="([^"]*)"', tag)}


def _set_attr(tag: str, name: str, value: str) -> str:
    pat = re.compile(r"\b" + re.escape(name) + r'="[^"]*"')
    if pat.search(tag):
        return pat.sub(lambda _m: f'{name}="{value}"', tag, count=1)
    end = "/>" if tag.endswith("/>") else ">"
    return tag[: -len(end)] + f' {name}="{value}"' + end


def _add_class(tag: str, cls: str) -> str:
    m = re.search(r'\bclass="([^"]*)"', tag)
    if not m:
        return _set_attr(tag, "class", cls)
    classes = m.group(1).split()
    if cls not in classes:
        classes.append(cls)
        tag = _set_attr(tag, "class", " ".join(classes))
    return tag


def _annotate_flowchart(svg: str) -> tuple[str, list[str]]:
    nodes: dict[str, str] = {}
    clusters: dict[str, str] = {}
    for tag in TAG_RE.findall(svg):
        if not tag.startswith("<g "):
            continue
        attrs = _attrs(tag)
        classes = attrs.get("class", "").split()
        gid = attrs.get("id", "")
        if "node" in classes:
            m = re.fullmatch(r"my-svg-flowchart-(.+)-(\d+)", gid)
            if m:
                nodes[m.group(1)] = gid
        elif "cluster" in classes:
            m = re.fullmatch(r"my-svg-(.+)", gid)
            if m:
                clusters[m.group(1)] = gid

    keys = set(nodes) | set(clusters)
    unresolved: set[str] = set()
    annotated = 0

    def repl(tag: str) -> str:
        nonlocal annotated
        if tag.startswith("<g "):
            attrs = _attrs(tag)
            classes = attrs.get("class", "").split()
            gid = attrs.get("id", "")
            if "node" in classes:
                m = re.fullmatch(r"my-svg-flowchart-(.+)-(\d+)", gid)
                if m:
                    tag = _set_attr(tag, "data-atlas-node", m.group(1))
            elif "cluster" in classes:
                m = re.fullmatch(r"my-svg-(.+)", gid)
                if m and m.group(1) != "my-svg":
                    tag = _set_attr(tag, "data-atlas-node", m.group(1))
                    tag = _set_attr(tag, "data-atlas-cluster", "true")
        attrs = _attrs(tag)
        did = attrs.get("data-id", "")
        m = re.fullmatch(r"L_(.+)_(\d+)", did)
        if m:
            rest = m.group(1)
            matches = set()
            for i, ch in enumerate(rest):
                if ch != "_":
                    continue
                a, b = rest[:i], rest[i + 1:]
                if a in keys and b in keys:
                    matches.add((a, b))
            if len(matches) == 1:
                a, b = next(iter(matches))
                tag = _set_attr(tag, "data-atlas-from", a)
                tag = _set_attr(tag, "data-atlas-to", b)
                tag = _add_class(tag, "atlas-edge")
                annotated += 1
            else:
                unresolved.add(did)
        return tag

    out = TAG_RE.sub(lambda m: repl(m.group(0)), svg)
    warnings = []
    if unresolved:
        warnings.append("unresolved flowchart edges: " + ", ".join(sorted(unresolved)))
    if keys and annotated == 0:
        warnings.append("flowchart has nodes but no annotated edges")
    return out, warnings


def _annotate_state(svg: str, source: str) -> tuple[str, list[str]]:
    transitions: list[tuple[str, str]] = []
    for line in source.splitlines():
        stripped = line.strip()
        if stripped.startswith("%%") or stripped.startswith("stateDiagram") or stripped.startswith("note ") or stripped == "end note":
            continue
        m = re.match(r"^(\[\*\]|[A-Za-z_]\w*)\s*-->\s*(\[\*\]|[A-Za-z_]\w*)\s*(?::.*)?$", stripped)
        if m:
            src, dst = m.groups()
            transitions.append(("root_start" if src == "[*]" else src,
                                "root_end" if dst == "[*]" else dst))

    unresolved: set[str] = set()
    annotated = 0

    def repl(tag: str) -> str:
        nonlocal annotated
        attrs = _attrs(tag)
        classes = attrs.get("class", "").split()
        gid = attrs.get("id", "")
        if "node" in classes and "statediagram-note" not in classes:
            m = re.fullmatch(r"my-svg-state-(.+)-(\d+)", gid)
            if m and "----note" not in m.group(1):
                tag = _set_attr(tag, "data-atlas-node", m.group(1))
        did = attrs.get("data-id", "")
        m = re.fullmatch(r"edge(\d+)", did)
        if m and "transition" in classes:
            idx = int(m.group(1))
            if idx < len(transitions):
                a, b = transitions[idx]
                tag = _set_attr(tag, "data-atlas-from", a)
                tag = _set_attr(tag, "data-atlas-to", b)
                tag = _add_class(tag, "atlas-edge")
                annotated += 1
            else:
                unresolved.add(did)
        return tag

    out = TAG_RE.sub(lambda m: repl(m.group(0)), svg)
    warnings = []
    if annotated != len(transitions):
        warnings.append(f"state transitions annotated {annotated}/{len(transitions)}")
    if unresolved:
        warnings.append("unresolved state edges: " + ", ".join(sorted(unresolved)))
    return out, warnings


def _annotate_sequence(svg: str) -> tuple[str, list[str]]:
    # Bottom actor labels live in a plain <g> wrapper next to a rect with
    # class="actor actor-bottom" name="ID"; annotate the wrapper so hovering
    # either the box or its label targets the participant.
    def wrap_bottom(m: re.Match) -> str:
        rect = m.group(2)
        name = _attrs(rect).get("name")
        if not name:
            return m.group(0)
        return f'<g data-atlas-node="{name}">' + m.group(1) + rect

    svg = re.sub(
        r"(<g>)(\s*<rect\b[^>]*class=\"actor actor-bottom\"[^>]*>)",
        wrap_bottom,
        svg,
    )

    pending_texts: list[tuple[int, int]] = []
    replacements: list[tuple[int, int, str]] = []
    edges = 0

    for tm in TAG_RE.finditer(svg):
        tag = tm.group(0)
        attrs = _attrs(tag)
        classes = attrs.get("class", "").split()
        if tag.startswith("<text") and "messageText" in classes:
            pending_texts.append(tm.span())
            continue
        if tag.startswith("<g") and attrs.get("data-et") == "participant" and "data-id" in attrs:
            new = _set_attr(tag, "data-atlas-node", attrs["data-id"])
            replacements.append((tm.start(), tm.end(), new))
            continue
        if attrs.get("data-et") == "message" and "data-from" in attrs and "data-to" in attrs:
            src, dst = attrs["data-from"], attrs["data-to"]
            new = _set_attr(tag, "data-atlas-from", src)
            new = _set_attr(new, "data-atlas-to", dst)
            new = _add_class(new, "atlas-edge")
            replacements.append((tm.start(), tm.end(), new))
            for s, e in pending_texts:
                old = svg[s:e]
                nt = _set_attr(old, "data-atlas-from", src)
                nt = _set_attr(nt, "data-atlas-to", dst)
                nt = _add_class(nt, "atlas-edge")
                replacements.append((s, e, nt))
            pending_texts = []
            edges += 1

    out = svg
    for start, end, new in sorted(replacements, key=lambda x: x[0], reverse=True):
        out = out[:start] + new + out[end:]
    warnings = []
    if edges == 0:
        warnings.append("sequence diagram has no annotated messages")
    return out, warnings


def annotate_svg(svg: str, source: str, fid: str) -> tuple[str, list[str]]:
    m = re.search(r'aria-roledescription="([^"]+)"', svg)
    kind = m.group(1) if m else ""
    if kind.startswith("flowchart"):
        out, warnings = _annotate_flowchart(svg)
    elif kind.startswith("stateDiagram"):
        out, warnings = _annotate_state(svg, source)
    elif kind == "sequence":
        out, warnings = _annotate_sequence(svg)
    else:
        out, warnings = svg, [f"unknown diagram kind {kind!r}; interaction disabled"]
    # Namespace every my-svg id, CSS selector, and url(#...) reference per
    # figure so arbitrary inline SVGs do not collide in one HTML document.
    prefix = f"svg-{fid}"
    out = out.replace("my-svg", prefix)
    # A few Mermaid ids (sequence actor boxes / root groups) do not use the
    # my-svg prefix; namespace those too so lightbox clones stay unique.
    plain_ids = set(re.findall(r'(?<![-\w])id="([^"]+)"', out))
    for old in sorted(plain_ids, key=len, reverse=True):
        if old == prefix or old.startswith(prefix + "-"):
            continue
        new_id = f"{prefix}-{old}"
        out = re.sub(r'(?<![-\w])id="' + re.escape(old) + r'"',
                     f'id="{new_id}"', out)
        out = re.sub(r"#" + re.escape(old) + r"(?![-\w])", "#" + new_id, out)
    return out, [f"{fid}: {w}" for w in warnings]


def _canon_hex(color: str) -> str:
    color = color.lower()
    if len(color) == 4:
        color = "#" + "".join(ch * 2 for ch in color[1:])
    return color


DARK_LOOKUP = {_canon_hex(k): v for k, v in DARK_COLORS.items()}


def _hsl_to_hex(text: str) -> str | None:
    m = re.match(r"hsl\(\s*([\d.]+)\s*,\s*([\d.]+)%\s*,\s*([\d.]+)%\s*\)", text, re.I)
    if not m:
        return None
    h, s, l = (float(x) for x in m.groups())
    r, g, b = colorsys.hls_to_rgb(h / 360.0, l / 100.0, s / 100.0)
    return "#{:02x}{:02x}{:02x}".format(round(r * 255), round(g * 255), round(b * 255))


def darken_svg(svg: str) -> tuple[str, set[str]]:
    """Rewrite a polished light SVG onto the dark canvas palette."""
    unknown: set[str] = set()

    def repl(m: re.Match) -> str:
        tok = m.group(1)
        low = tok.lower()
        if low.startswith("#"):
            if len(low) not in (4, 7):
                unknown.add(tok)
                return tok
            mapped = DARK_LOOKUP.get(_canon_hex(low))
            if mapped:
                return mapped
            unknown.add(tok)
            return tok
        if low.startswith("rgb"):
            nums = [float(x) for x in re.findall(r"[\d.]+", low)]
            r, g, b = (int(round(x)) for x in nums[:3])
            a = nums[3] if len(nums) > 3 else 1.0
            if low.startswith("rgba") and (r, g, b, a) in RGBA_DARK:
                return RGBA_DARK[(r, g, b, a)]
            if low.startswith("rgba"):
                return tok  # translucent shadows are already dark-friendly
            mapped = DARK_LOOKUP.get(f"#{r:02x}{g:02x}{b:02x}")
            if mapped:
                return mapped
            unknown.add(tok)
            return tok
        if low.startswith("hsl"):
            hex_color = _hsl_to_hex(tok)
            mapped = DARK_LOOKUP.get(hex_color) if hex_color else None
            if mapped:
                return mapped
            unknown.add(tok)
            return tok
        if low in NAMED_DARK:
            return NAMED_DARK[low]
        return tok

    out = COLOR_RE.sub(repl, svg)
    # Flood colour stays black so filters don't glow in dark mode.
    out = out.replace('flood-color="#cbd5e1"', 'flood-color="#000000"')
    return out, unknown


def _render_benchmarks() -> str:
    cards = []
    for metric in BENCHMARK_METRICS:
        cards.append(f'''
    <article class="bench-card" data-placeholder="true">
      <div class="bench-label">{html.escape(metric["label"])}</div>
      <div class="bench-value">{html.escape(metric["value"])}<span>{html.escape(metric["unit"])}</span></div>
      <p>{html.escape(metric["note"])}</p>
    </article>''')
    return f'''
  <div class="bench-grid" id="benchmarks">{''.join(cards)}
  </div>
  <article class="bench-chart" data-placeholder="true">
    <header class="bench-chart-head">
      <span class="fig-kind">Placeholder</span>
      <h3>{html.escape(BENCHMARK_CHART["title"])}</h3>
      <p>{html.escape(BENCHMARK_CHART["note"])}</p>
    </header>
    <div class="bench-plot" aria-hidden="true"><span></span><span></span><span></span><span></span><span></span><span></span></div>
  </article>'''


def _js_chunk(fid: str, light: str, dark: str) -> str:
    payload = json.dumps({"light": light, "dark": dark}, ensure_ascii=False)
    payload = payload.replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
    return (
        "window.__ATLAS_FIGS__=window.__ATLAS_FIGS__||{};\n"
        f"window.__ATLAS_FIGS__[{json.dumps(fid)}]={payload};\n"
    )


def build():
    paths = sorted(SRC.glob("*.mmd"))
    if not paths:
        sys.exit("No .mmd sources found.")
    SVG.mkdir(exist_ok=True)
    SVG_DARK.mkdir(parents=True, exist_ok=True)
    FIGS.mkdir(exist_ok=True)
    for stale in (list(SVG.glob("*.svg")) + list(SVG_DARK.glob("*.svg"))
                  + list(FIGS.glob("*.js"))):
        stale.unlink()
    print(f"Rendering {len(paths)} diagrams ...")

    def safe_render(path: Path):
        try:
            return render_one(path), None
        except Exception as exc:  # keep rendering the rest
            return path, str(exc)

    failures = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        for result, error in pool.map(safe_render, paths):
            if error:
                failures.append((result, error))
    if failures:
        for path, error in failures:
            print(f"\n=== FAILED {path.name} ===\n{error}")
        sys.exit(f"{len(failures)} diagram(s) failed to render.")

    figures = []
    unmapped: set[str] = set()
    annotation_warnings: list[str] = []
    fig_num = 0
    for path in paths:
        meta = parse_source(path)
        fid = path.stem.split("-", 1)[1]
        svg_path = SVG / f"{fid}.svg"
        source = path.read_text()
        svg = polish_svg(svg_path.read_text())
        svg, warnings = annotate_svg(svg, source, fid)
        annotation_warnings.extend(warnings)
        svg_path.write_text(svg)
        dark_svg, unknown = darken_svg(svg)
        unmapped |= unknown
        (SVG_DARK / f"{fid}.svg").write_text(dark_svg)
        (FIGS / f"{fid}.js").write_text(_js_chunk(fid, svg, dark_svg))
        fig_num += 1
        figures.append({
            "num": fig_num, "id": fid, "chapter": meta["chapter"],
            "label": meta.get("label", "Diagram"), "title": meta["title"],
            "subtitle": meta.get("subtitle", ""), "notices": meta["notices"],
        })
    if unmapped:
        print("Unmapped colours left unchanged in dark mode: " + ", ".join(sorted(unmapped)))
    for warning in annotation_warnings:
        print("Annotation warning: " + warning)

    by_chapter = {c["id"]: [] for c in CHAPTERS}
    for f in figures:
        by_chapter.setdefault(f["chapter"], []).append(f)

    nav_html, sections_html = [], []
    rendered_chapters = 0
    for ch in CHAPTERS:
        figs = by_chapter.get(ch["id"], [])
        is_placeholder = bool(ch.get("placeholder"))
        if not figs and not is_placeholder:
            continue
        rendered_chapters += 1
        links = "".join(
            f'<a class="nav-fig" href="#fig-{f["id"]}"><span>{f["num"]:02d}</span>{html.escape(f["title"])}</a>'
            for f in figs
        )
        if is_placeholder:
            links += '<a class="nav-fig" href="#benchmarks"><span>—</span>Benchmark results</a>'
        nav_html.append(
            f'<div class="nav-group" data-accent="{ch["accent"]}">'
            f'<a class="nav-chapter" href="#ch-{ch["id"]}"><span>{ch["num"]}</span>{html.escape(ch["title"])}</a>'
            f'{links}</div>'
        )
        cards = []
        for f in figs:
            notices = "".join(f"<li>{n}</li>" for n in f["notices"])
            cards.append(f'''
<figure class="card" id="fig-{f['id']}" data-fig-id="{f['id']}">
  <header class="card-head">
    <div class="card-meta">
      <span class="fig-kind">Fig. {f['num']:02d} · {html.escape(f['label'])}</span>
    </div>
    <h3>{html.escape(f['title'])}</h3>
    <p class="card-sub">{html.escape(f['subtitle'])}</p>
  </header>
  <div class="figure-stage">
    <div class="canvas atlas-host" data-fig="{f['id']}" data-script="figs/{f['id']}.js" aria-label="{html.escape(f['title'])}">
      <div class="fig-skeleton" aria-hidden="true"><span></span><span></span><span></span></div>
    </div>
    <span class="pin-badge" hidden>Pinned · release Ctrl/Shift</span>
    <button class="zoom-btn" type="button" aria-label="Expand diagram" title="Expand diagram">
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M8 3H3v5M16 3h5v5M8 21H3v-5M16 21h5v-5"/></svg>
    </button>
  </div>
  <figcaption class="card-notes">
    <span class="notes-label">What to notice</span>
    <ul>{notices}</ul>
  </figcaption>
</figure>''')
        parts = list(cards)
        if ch["id"] == "benchmarks":
            parts.append(_render_benchmarks())
        body_html = "".join(parts)
        sections_html.append(f'''
<section class="chapter" id="ch-{ch['id']}" data-accent="{ch['accent']}">
  <header class="chapter-head">
    <div class="chapter-kicker">{html.escape(ch['kicker'])}</div>
    <h2>{html.escape(ch['title'])}</h2>
    <p class="chapter-intro">{html.escape(ch['intro'])}</p>
  </header>
{body_html}
</section>''')

    template = (ROOT / "template.html").read_text()
    page = (template
            .replace("{{NAV}}", "\n".join(nav_html))
            .replace("{{SECTIONS}}", "\n".join(sections_html))
            .replace("{{COUNT}}", str(len(figures)))
            .replace("{{CHAPTERS}}", str(rendered_chapters))
            .replace("{{CHAPTER_WORD}}", "chapter" if rendered_chapters == 1 else "chapters")
            .replace("{{CHAPTERS_LABEL}}", f"{rendered_chapters} chapter" + ("" if rendered_chapters == 1 else "s")))
    (ROOT / "index.html").write_text(page)
    print(f"Wrote index.html with {len(figures)} diagrams and {len(figures)} figure chunks.")


if __name__ == "__main__":
    build()
