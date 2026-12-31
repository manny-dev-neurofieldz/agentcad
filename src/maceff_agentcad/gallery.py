"""The gallery: a static catalogue of project viewers.

``build`` scans project folders (each with an ``maceff-agentcad.toml``), writes an
``index.html`` of cards, one per project, with the latest iso render as a
thumbnail, the engine, the description, the iteration count and the
headline numbers of the last session iteration, and links each card to the
project's own viewer. With ``copy`` the viewer page, its renders and the
meshes it offers for download are copied under the gallery folder so the result is self-contained and can be
served as a static site; a project whose files exceed the size budget is
listed but not copied, and the build says so.

``check`` verifies a built gallery: every link, thumbnail and mesh of its page
and of each copied viewer resolves, no reference is an absolute path, and no page
shows a path in the home folder of whoever built it.

The gallery never modifies a project; it reads what sessions produced.
"""

import html
import json
import re
import shutil
import sys
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Union, Optional
from urllib.parse import quote, unquote

from maceff_agentcad.config import CONFIG_FILENAME
from maceff_agentcad.textfile import cut_page


@dataclass
class Card:
    name: str
    engine: str
    description: str
    folder: Path
    viewer: Optional[Path]
    thumbnail: Optional[Path]
    iterations: int = 0
    finalized: Optional[str] = None
    headline: Dict[str, Any] = field(default_factory=dict)
    tags: List[str] = field(default_factory=list)
    part_of: Optional[str] = None
    copied: bool = False
    skipped_reason: str = ""


def _references(page: str) -> List[str]:
    """The files beside a page that it links, shows or loads, each once, named as a browser reads the link: what a
    script or an embedded mesh holds is not looked at, and neither is anything on the web."""
    tags = re.sub(r"(<script\b[^>]*>).*?</script>", r"\1", page, flags=re.DOTALL)
    refs = [html.unescape(r) for r in re.findall(r'\s(?:href|src|data-src)="([^"]+)"', tags)]
    refs = [r for r in refs if not re.match(r"[a-zA-Z][a-zA-Z0-9+.-]+:|[#?]|//", r)]
    return list(dict.fromkeys(unquote(re.split(r"[#?]", r)[0]) for r in refs))


#: The folders of a project, or of a part in it, whose files a gallery may show: never its record, source or settings.
SHOWN = {"renders", "exports"}


def _is_file(path: Path) -> bool:
    try:
        return path.is_file()
    except (OSError, ValueError):                               # a name no file can have
        return False


def _files_of(card: Card) -> List[Path]:
    """What a copy of the card's viewer needs beside the page, relative to the project: all its renders, and the renders
    and exports the page refers to (its meshes, for the download buttons). A symlink out of the project is not
    followed: what it leads to was never meant for the gallery."""
    home = card.folder.resolve()
    asked = [p.relative_to(card.folder) for p in (card.folder / "renders").rglob("*")]
    asked += [Path(ref) for ref in _references(card.viewer.read_text(encoding="utf-8", errors="replace"))]
    files = []
    for path in dict.fromkeys(asked):
        if (path.is_absolute() or ".." in path.parts or not SHOWN & set(path.parts[:-1])
                or not _is_file(card.folder / path)):
            continue
        if home in (card.folder / path).resolve().parents:
            files.append(path)
        else:
            print(f"maceff_agentcad gallery: {card.name}: {path} is a link out of the project; not copied", file=sys.stderr)
    return sorted(files)


def _read_session(folder: Path) -> Dict[str, Any]:
    state = folder / "_work" / "session.json"
    if not state.exists():
        return {}
    try:
        record = json.loads(state.read_text(encoding="utf-8"))
        if not isinstance(record, dict) or not isinstance(record.get("iterations", []), list):
            raise ValueError("it holds no session")
        return record
    except (OSError, ValueError) as e:
        print(f"maceff_agentcad warning: {state}: unreadable session record ({e}); card built without it", file=sys.stderr)
        return {}


def collect(folders: List[Path]) -> List[Card]:
    """One card per project folder, in the order given."""
    from maceff_agentcad.config import _find_or_warn
    from maceff_agentcad.viewer import of_this_session

    cards: List[Card] = []
    for folder in folders:
        cfg = _find_or_warn(folder)
        if cfg is None:
            continue
        renders = folder / "renders"
        # the version is the last _vN of the name: a project may itself be called arm_v2
        version = lambda p: int((re.search(r"_v(\d+)_iso\.png$", p.name) or [0, 0])[1])      # noqa: E731
        thumbs = sorted(renders.glob("*_iso.png"), key=version)
        live = of_this_session(folder)
        record = _read_session(folder)
        iterations = record.get("iterations") or []
        last = iterations[-1] if iterations else {}
        if live:                                    # none of an earlier session, and none for an iteration that made none
            bare = {int(it["number"]) for it in iterations if not it.get("image_paths", True)}
            thumbs = [p for p in thumbs if version(p) in live - bare]
        md = last.get("metadata") or {}
        headline = {}
        if "volume" in md:
            headline["volume"] = md["volume"]
        if (md.get("counts") or {}).get("solids") is not None:
            headline["solids"] = md["counts"]["solids"]
        tags = sorted((folder / "tags").glob("*/TAG.json")) if (folder / "tags").exists() else []
        cards.append(Card(
            name=cfg.name or folder.name, engine=cfg.engine, description=cfg.description, folder=folder,
            viewer=(folder / "index.html") if (folder / "index.html").exists() else None,
            thumbnail=thumbs[-1] if thumbs else None,
            iterations=len(iterations),
            finalized=(record.get("project_metadata") or {}).get("finalized"),
            headline=headline, tags=[t.parent.name for t in tags],
            part_of=cfg.parent_name,
        ))
    return cards


_PAGE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>{title}</title>
<style>
  :root {{ --bg: #1a1a2e; --card: #16213e; --accent: #0f3460; --text: #e0e0e0; --highlight: #e94560; }}
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  body {{ font-family: system-ui, -apple-system, sans-serif; background: var(--bg); color: var(--text); padding: 2rem; }}
  h1 {{ color: #fff; margin-bottom: 0.25rem; }}
  .subtitle {{ color: #888; margin-bottom: 1.5rem; }}
  .grid {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(280px, 1fr)); gap: 1.25rem; }}
  .card {{ background: var(--card); border-radius: 12px; overflow: hidden; display: flex; flex-direction: column; }}
  .card img {{ width: 100%; aspect-ratio: 1; object-fit: cover; background: #fff; }}
  .card .none {{ width: 100%; aspect-ratio: 1; display: flex; align-items: center; justify-content: center; color: #666; }}
  .card .body {{ padding: 0.9rem 1rem 1rem; display: flex; flex-direction: column; gap: 0.35rem; flex: 1; }}
  .card h2 {{ font-size: 1.05rem; color: #fff; }}
  .card h2 a {{ color: inherit; text-decoration: none; }}
  .card h2 a:hover {{ color: var(--highlight); }}
  .engine {{ display: inline-block; align-self: flex-start; background: var(--accent); color: #fff; border-radius: 4px; padding: 1px 8px;
    font-size: 0.75rem; letter-spacing: 0.04em; text-transform: uppercase; }}
  .desc {{ color: #aaa; font-size: 0.9rem; line-height: 1.4; flex: 1; }}
  .facts {{ color: #888; font-size: 0.8rem; font-variant-numeric: tabular-nums; }}
  .facts span {{ margin-right: 0.8rem; }}
  .note {{ color: #f0c674; font-size: 0.8rem; }}
  footer {{ color: #666; font-size: 0.8rem; margin-top: 2rem; }}
</style>
</head>
<body>
<h1>{title}</h1>
<p class="subtitle">{count} project(s) &middot; built {built}</p>
<div class="grid">
{cards}
</div>
<footer>Generated by maceff_agentcad gallery build</footer>
</body>
</html>
"""

_CARD = """<div class="card">
{image}
<div class="body">
<h2>{link}</h2>
<span class="engine">{engine}</span>
<p class="desc">{description}</p>
<p class="facts">{facts}</p>
{note}
</div>
</div>"""


def _fmt_headline(card: Card) -> str:
    parts = []
    if card.iterations:
        parts.append(f"<span>{card.iterations} iteration{'s' if card.iterations != 1 else ''}</span>")
    if "volume" in card.headline:
        parts.append(f"<span>volume {float(card.headline['volume']):.4g}</span>")
    if "solids" in card.headline:
        parts.append(f"<span>solids {card.headline['solids']}</span>")
    if card.tags:
        parts.append(f"<span>tags: {', '.join(html.escape(t) for t in card.tags)}</span>")
    if card.part_of:
        parts.append(f"<span>part of {html.escape(card.part_of)}</span>")
    return " ".join(parts) or "<span>no session record</span>"


def build(folders: List[Union[Path, Card]], out_dir: Path, *, title: str = "maceff_agentcad gallery",
          copy: bool = True, max_mb: float = 200.0) -> Path:
    """Write the gallery to ``out_dir/index.html``; returns that path. ``folders``: projects, or cards already collected."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    cards = [card for f in folders for card in ([f] if isinstance(f, Card) else collect([Path(f)]))]
    budget = int(max_mb * 1024 * 1024)
    used = 0
    rendered = []
    taken: set = set()
    for card in cards:
        # one folder per card: two names can reduce to the same slug, and "." names no folder
        base = slug = re.sub(r"[^A-Za-z0-9_.-]+", "_", card.name).strip(".") or "project"
        n = 1
        while slug.lower() in taken:
            n += 1
            slug = f"{base}_{n}"
        taken.add(slug.lower())
        target = out_dir / slug
        link_href = None
        thumb_href = None
        cut = card.viewer and cut_page(card.viewer.read_text(encoding="utf-8", errors="replace"), ends=True)
        if cut:
            print(f"maceff_agentcad gallery: {card.name}: {card.viewer}: {cut}; `maceff_agentcad viewer` writes it again",
                  file=sys.stderr)
        if copy and card.viewer is not None:
            files = _files_of(card)
            size = card.viewer.stat().st_size + sum((card.folder / f).stat().st_size for f in files)
            if used + size > budget:
                card.skipped_reason = f"{size / 1048576:.1f} MB would exceed the {max_mb:g} MB budget; not copied"
                print(f"maceff_agentcad gallery: {card.name}: {card.skipped_reason}", file=sys.stderr)
            else:
                if target.exists() and ((target / CONFIG_FILENAME).exists() or not (target / "index.html").exists()):
                    raise ValueError(f"{target} is not a copy an earlier gallery build made, so it is not replaced: "
                                     "build the gallery in a folder of its own")
                if target.exists():
                    shutil.rmtree(target)
                target.mkdir(parents=True)
                shutil.copy2(card.viewer, target / "index.html")
                for f in files:
                    (target / f).parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(card.folder / f, target / f)
                used += size
                card.copied = True
                link_href = f"{slug}/index.html"
                if card.thumbnail is not None:
                    thumb_href = f"{slug}/renders/{quote(card.thumbnail.name)}"
        elif card.viewer is not None:
            link_href = _relative_href(out_dir, card.viewer)
            if card.thumbnail is not None:
                thumb_href = _relative_href(out_dir, card.thumbnail)
        name = html.escape(card.name)
        if sum(c.name == card.name for c in cards) > 1:              # a copied project keeps its original's name
            name += f" ({html.escape(card.folder.name)})"
        link = f'<a href="{html.escape(link_href)}">{name}</a>' if link_href else name
        image = (f'<a href="{html.escape(link_href)}"><img src="{html.escape(thumb_href)}" alt="{name} iso render"></a>'
                 if thumb_href and link_href else
                 (f'<img src="{html.escape(thumb_href)}" alt="{name} iso render">' if thumb_href else '<div class="none">no render</div>'))
        note = f'<p class="note">{html.escape(card.skipped_reason)}</p>' if card.skipped_reason else ""
        rendered.append(_CARD.format(image=image, link=link, engine=html.escape(card.engine),
                                     description=html.escape(card.description or ""), facts=_fmt_headline(card), note=note))
    page = out_dir / "index.html"
    page.write_text(_PAGE.format(title=html.escape(title), count=len(cards),
                                 built=datetime.now().strftime("%Y-%m-%d %H:%M"), cards="\n".join(rendered)),
                    encoding="utf-8")
    return page


def _relative_href(out_dir: Path, target: Path) -> str:
    import os
    return quote(os.path.relpath(target.resolve(), out_dir.resolve()).replace(os.sep, "/"))


def check(out_dir: Path) -> List[str]:
    """Problems with a built gallery: a page that is empty or cut short, files a page refers to that are not there or
    hold nothing, absolute references, and a path in the home folder of whoever runs this, which names them to every reader."""
    out_dir = Path(out_dir)
    page = out_dir / "index.html"
    problems: List[str] = []
    if not page.exists():
        return [f"no index.html in {out_dir}"]
    if not _references(page.read_text(encoding="utf-8", errors="replace")):
        problems.append("the page references nothing")
    for viewer in [page, *sorted(out_dir.glob("*/index.html"))]:
        where = "" if viewer == page else f"{viewer.parent.name}: "
        text = viewer.read_text(encoding="utf-8", errors="replace")     # a cut can fall inside a letter
        cut = cut_page(text, ends=True)
        if cut:
            problems.append(f"{where}{cut}")
        local = re.search(re.escape(html.escape(str(Path.home()))) + r"/[^\s\"'<>&]*", text) if Path.home().name else None
        if local:
            problems.append(f"{where}shows a path on this computer: {local[0]}")
        for ref in _references(text):
            if Path(ref).is_absolute():
                problems.append(f"{where}absolute reference: {ref}")
            elif not _is_file(viewer.parent / ref):
                problems.append(f"{where}missing: {ref}")
            elif not ref.endswith(".html") and not (viewer.parent / ref).stat().st_size:   # a page is read below
                problems.append(f"{where}empty: {ref}")
    return problems
