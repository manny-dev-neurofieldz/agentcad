"""Lightweight HTML templating engine for maceff-agentcad.

Provides a Pythonic API for building HTML pages from components.
Uses stdlib string.Template for page-level layout and a component
builder pattern for structured content assembly.

Usage:
    page = Page("My Design", template="viewer.html")
    page.metadata("engine", "OpenSCAD")

    with page.variant("Bracket v1") as v:
        v.param("width", 40, "mm")
        v.render("iso", "renders/bracket_iso.png")
        v.render("front", "renders/bracket_front.png")
        v.stl("exports/bracket.stl")
        v.source("bracket source", code, language="openscad")

    html = page.build()
"""

import html as _html
from pathlib import Path
from string import Template
from typing import Any, List, Optional, Tuple

_TEMPLATES_DIR = Path(__file__).parent / "templates"


def _esc(text: Any) -> str:
    """HTML-escape any value."""
    return _html.escape(str(text))


class Table:
    """HTML table builder."""

    def __init__(self, headers: Optional[List[str]] = None, css_class: str = "params"):
        self.headers = headers
        self.rows: List[Tuple[str, ...]] = []
        self.css_class = css_class

    def row(self, *cells: Any) -> "Table":
        self.rows.append(tuple(str(c) for c in cells))
        return self

    def build(self) -> str:
        if not self.rows:
            return ""
        parts = [f'<table class="{_esc(self.css_class)}">']
        if self.headers:
            parts.append("<thead><tr>")
            parts.extend(f"<th>{_esc(h)}</th>" for h in self.headers)
            parts.append("</tr></thead>")
        parts.append("<tbody>")
        for row in self.rows:
            parts.append("<tr>")
            parts.extend(f"<td>{_esc(c)}</td>" for c in row)
            parts.append("</tr>")
        parts.append("</tbody></table>")
        return "".join(parts)


class Details:
    """Collapsible details/summary block."""

    def __init__(self, summary: str, open_: bool = False):
        self.summary = summary
        self.open = open_
        self.content = ""

    def body(self, html_content: str) -> "Details":
        self.content = html_content
        return self

    def build(self) -> str:
        if not self.content:
            return ""
        attr = " open" if self.open else ""
        return (
            f"<details{attr}><summary>{_esc(self.summary)}</summary>"
            f"{self.content}</details>"
        )


class Gallery:
    """Image gallery with labeled views."""

    def __init__(self):
        self.items: List[Tuple[str, str]] = []  # (label, src_path)

    def image(self, label: str, src: str) -> "Gallery":
        self.items.append((label, src))
        return self

    def build(self) -> str:
        if not self.items:
            return "<p>No renders available</p>"
        parts = []
        for label, src in self.items:
            parts.append(
                f'<div class="render-item">'
                f'<img src="{_esc(src)}" alt="{_esc(label)}" loading="lazy">'
                f'<span class="view-label">{_esc(label)}</span></div>'
            )
        return "\n".join(parts)


class CodeBlock:
    """Syntax-highlighted source code in a details block."""

    def __init__(self, title: str, code: str, language: str = "plaintext"):
        self.title = title
        self.code = code
        self.language = language

    def build(self) -> str:
        if not self.code:
            return ""
        return Details(f"Source Code — {self.title}").body(
            f'<pre><code class="language-{_esc(self.language)}">'
            f'{_esc(self.code)}</code></pre>'
        ).build()


class Button:
    """Action button or download link."""

    @staticmethod
    def download(label: str, href: str) -> str:
        return f'<a href="{_esc(href)}" download class="stl-download">{_esc(label)}</a>'

    @staticmethod
    def action(label: str, onclick: str, css_class: str = "stl-view") -> str:
        # onclick is trusted internal JS — don't HTML-escape it
        return f'<button onclick="{onclick}" class="{css_class}">{_esc(label)}</button>'


def _short(value) -> str:
    """A measured number as fit prints it (0.05, not 0.04999999999999982); anything else as it is."""
    return f"{value:.4g}" if isinstance(value, (int, float)) and not isinstance(value, bool) else str(value)


class VariantBuilder:
    """Builder for a single design variant section."""

    def __init__(self, name: str, variant_id: int = 1):
        self._id = variant_id                 # unique within its page, which numbers its variants from 1
        self.name = name
        self._params = Table(["Parameter", "Value"])
        self._gallery = Gallery()
        self._stl_path: Optional[str] = None
        self._stl_data: Optional[bytes] = None
        #: (name, relative path, bytes or None, quantity) per mesh of the variant
        self._meshes: List[tuple] = []
        self._mesh_note: str = ""
        self._source_title = ""
        self._source_code = ""
        self._source_language = "plaintext"
        self._notes: List[str] = []
        self._print_manifest: Optional[dict] = None
        self._findings: Optional[List[dict]] = None

    def param(self, key: str, value: Any, unit: str = "") -> "VariantBuilder":
        display = f"{value} {unit}".strip() if unit else str(value)
        self._params.row(key, display)
        return self

    def render(self, view: str, path: str) -> "VariantBuilder":
        self._gallery.image(view, path)
        return self

    def stl(self, path: str, data: Optional[bytes] = None) -> "VariantBuilder":
        """Single-mesh compatibility: one mesh named after the variant."""
        self._stl_path = path
        self._stl_data = data
        return self.mesh(self.name, path, data)

    def mesh(self, name: str, path: str, data: Optional[bytes] = None, quantity: int = 1) -> "VariantBuilder":
        """Add one mesh; ``data`` inline when given, else loaded from ``path`` beside the page."""
        self._meshes.append((name, path, data, quantity))
        return self

    def mesh_note(self, text: str) -> "VariantBuilder":
        """A badge shown on the 3D tab (why a mesh is linked rather than embedded)."""
        self._mesh_note = text
        return self

    def notes(self, text: str) -> "VariantBuilder":
        self._notes.append(text)
        return self

    def findings(self, findings: List[dict]) -> "VariantBuilder":
        """The variant's findings (Finding.to_dict()), shown above its tabs; an empty list says the
        variant was judged and nothing was found."""
        self._findings = list(findings)
        return self

    def _findings_html(self) -> str:
        if self._findings is None:
            return ""
        if not self._findings:
            return '<div class="findings"><p class="findings-none">Tray: no warnings</p></div>'
        items = []
        for f in self._findings:
            severity = f.get("severity", "warning")
            limit = f' <span class="finding-layer">(limit: {_esc(f["layer"])})</span>' if f.get("layer") else ""
            # the remedy on a line of its own: inline, the message and the fix read as one run-on sentence
            text, sep, fix = f.get("sentence", "").rpartition(" Fix: ")
            text = text if sep else fix
            fix_line = f'<div class="finding-fix">Fix: {_esc(fix)}</div>' if sep else ""
            items.append(f'<li class="finding finding-{_esc(severity)}"><b>{_esc(severity)}</b> '
                         f'<span class="finding-rule">{_esc(f.get("rule", ""))}</span> '
                         f'<span class="finding-text">{_esc(text)}</span>{limit}{fix_line}</li>')
        return (f'<div class="findings"><h3>Findings ({len(self._findings)})</h3>'
                f'<ul>{"".join(items)}</ul></div>')

    def print_settings(self, manifest_dict: dict) -> "VariantBuilder":
        self._print_manifest = manifest_dict
        return self

    def source(self, title: str, code: str, language: str = "plaintext") -> "VariantBuilder":
        self._source_title = title
        self._source_code = code
        self._source_language = language
        return self

    def build(self, variant_template: Template) -> str:
        import base64

        stl_buttons = ""
        stl_embed = ""
        if self._meshes:
            blocks = []
            for name, path, data, quantity in self._meshes:
                label = _esc(name) + (f" x{quantity}" if quantity and quantity > 1 else "")
                stl_buttons += Button.download(f"Download {label}", path) + " "
                if data is not None:
                    b64 = base64.b64encode(data).decode("ascii")
                    blocks.append(f'<script class="mesh-data" type="application/octet-stream" '
                                  f'data-variant="{self._id}" data-name="{label}">{b64}</script>')
                else:
                    blocks.append(f'<script class="mesh-data" type="application/octet-stream" '
                                  f'data-variant="{self._id}" data-name="{label}" data-src="{_esc(path)}"></script>')
            stl_buttons += Button.action("View 3D", f"loadVariantMeshes('{self._id}')")
            stl_embed = "\n".join(blocks)
        if self._mesh_note:
            stl_buttons += f' <span class="mesh-badge">{_esc(self._mesh_note)}</span>'

        params_html = ""
        if self._params.rows:
            params_html = Details("Parameters", open_=True).body(
                self._params.build()
            ).build()

        notes_html = ""
        if self._notes:
            notes_content = "\n".join(self._notes)
            notes_html = f'<div class="notes-raw">{_esc(notes_content)}</div>'

        # Print manifest table
        print_html = "<p>No print settings available</p>"
        if self._print_manifest:
            pt = Table(["Setting", "Value"], css_class="print-table")
            skip = {"custom", "agent_notes", "stl_filename", "created", "parts", "fit"}
            for k, v in self._print_manifest.items():
                if k in skip or not v:
                    continue
                label = k.replace("_", " ").title()
                val = ", ".join(f"{name}: {x}" for name, x in v.items()) if isinstance(v, dict) else str(v)
                pt.row(label, val)
            print_html = pt.build()
            parts = self._print_manifest.get("parts") or []
            if parts:
                ptable = Table(["Part", "Quantity", "Mesh"], css_class="print-table")
                for p in parts:
                    ptable.row(p.get("name", ""), p.get("quantity", 1), p.get("stl_filename", ""))
                print_html += "<h3>Parts</h3>" + ptable.build()
            fits = self._print_manifest.get("fit") or []
            if fits:
                from maceff_agentcad.screws import judged
                screwed = any(f.get("screws") for f in fits)
                ft = Table(["Mate", "Pair", "Verdict", "Interference mm^3", "Clearance mm", "Windows", *(["Screws"] if screwed else []), "Recorded"],
                           css_class="print-table")
                for f in fits:
                    wins = ", ".join(f"{k} {_short(v.get('min_mm', 'n/a'))}" for k, v in (f.get("windows") or {}).items() if isinstance(v, dict))
                    ft.row(f.get("mate") or "", f"{f.get('a', '?')} / {f.get('b', '?')}", f.get("verdict") or "n/a",
                           _short(f.get("interference_mm3", "n/a")), _short(f.get("clearance_mm", "n/a")), wins,
                           *([", ".join(judged(v) for v in (f.get("screws") or {}).values())] if screwed else []),
                           f.get("recorded") or "")
                print_html += "<h3>Fit</h3>" + ft.build()

        return variant_template.substitute(
            variant_id=self._id,
            variant_name=_esc(self.name),
            stl_buttons=stl_buttons + stl_embed,
            params_table=params_html,
            print_manifest=print_html,
            notes_block=notes_html,
            findings_block=self._findings_html(),
            gallery_items=self._gallery.build(),
            source_block=CodeBlock(self._source_title, self._source_code, self._source_language).build(),
        )


class Page:
    """Top-level HTML page builder."""

    #: Pinned CDN builds used when a page must not carry vendored scripts
    #: (an artifact fragment loads scripts only from the allowed hosts).
    CDN_SCRIPTS = (
        "https://cdnjs.cloudflare.com/ajax/libs/three.js/r128/three.min.js",
        "https://cdn.jsdelivr.net/npm/three@0.128.0/examples/js/controls/OrbitControls.js",
        "https://cdn.jsdelivr.net/npm/three@0.128.0/examples/js/loaders/STLLoader.js",
    )

    def __init__(self, title: str, template: str = "viewer.html", cdn: bool = False):
        self.title = title
        self._template_name = template
        self._metadata = Table(css_class="meta")
        self._variants: List[VariantBuilder] = []
        self._cdn = cdn
        self._banner: Optional[str] = None

    def banner(self, text: str) -> "Page":
        """A line at the top of the page, above every variant (a QC gate that held a manifest back)."""
        self._banner = text
        return self

    def metadata(self, key: str, value: Any) -> "Page":
        self._metadata.row(key, value)
        return self

    def variant(self, name: str) -> VariantBuilder:
        v = VariantBuilder(name, variant_id=len(self._variants) + 1)
        self._variants.append(v)
        return v

    def _load_vendor_scripts(self) -> str:
        """Inline vendor JS (offline page), or pinned CDN tags in cdn mode."""
        vendor_dir = _TEMPLATES_DIR / "vendor"
        if self._cdn:
            tags = [f'<script src="{url}"></script>' for url in self.CDN_SCRIPTS]
            hl = vendor_dir / "hljs-openscad.min.js"
            if hl.exists():
                tags.append(f"<script>/* hljs-openscad.min.js */\n{hl.read_text(encoding='utf-8')}</script>")
            return "\n".join(tags)
        scripts = []
        for name in ["three.min.js", "OrbitControls.js", "STLLoader.js", "hljs-openscad.min.js"]:
            path = vendor_dir / name
            if path.exists():
                scripts.append(f"<script>/* {name} */\n{path.read_text(encoding='utf-8')}</script>")
        return "\n".join(scripts)

    @staticmethod
    def _camera_presets_json() -> str:
        import json
        from maceff_agentcad.camera import STANDARD_PRESETS
        return json.dumps({name: {"eye": list(p.eye), "up": list(p.up)} for name, p in STANDARD_PRESETS.items()})

    @staticmethod
    def _view_buttons() -> str:
        from maceff_agentcad.camera import STANDARD_PRESETS
        return " ".join(f'<button onclick="setView(\'{name}\')">{name}</button>' for name in STANDARD_PRESETS)

    def build(self) -> str:
        page_tmpl = Template((_TEMPLATES_DIR / self._template_name).read_text(encoding="utf-8"))
        variant_tmpl = Template((_TEMPLATES_DIR / "variant.html").read_text(encoding="utf-8"))

        variants_html = "\n".join(
            v.build(variant_tmpl) for v in self._variants
        )

        return page_tmpl.substitute(
            project_name=_esc(self.title),
            banner_html=(f'<div class="banner">{_esc(self._banner)}</div>' if self._banner else ""),
            metadata_rows=self._metadata.build(),
            variants_html=variants_html,
            threejs_scripts=self._load_vendor_scripts(),
            camera_presets_json=self._camera_presets_json(),
            view_buttons=self._view_buttons(),
        )
