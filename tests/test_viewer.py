"""Viewer plumbing is engine-neutral: extensions and languages come from the engine."""

import json
import re
from pathlib import Path
from urllib.parse import quote

import pytest

import maceff_agentcad
from maceff_agentcad.config import ProjectConfig
from maceff_agentcad.engines import list_engines
from maceff_agentcad.output import DesignProject
from maceff_agentcad.viewer import _scan_versioned_files, regenerate_from_project_dir, version_pattern


def test_version_pattern_is_built_from_given_extensions():
    pat = version_pattern([".py", "stl"])
    assert pat.match("part_v3_iso.py")
    assert pat.match("part_v3.STL")
    assert not pat.match("part_v3.scad")
    assert not pat.match("part_3.py")


def test_scan_only_matches_requested_extension(tmp_path):
    (tmp_path / "a_v1.py").write_text("")
    (tmp_path / "a_v2.py").write_text("")
    (tmp_path / "a_v2.scad").write_text("")
    found = _scan_versioned_files(tmp_path, ".py")
    assert sorted(found) == [1, 2]
    assert found[2]["files"][""].name == "a_v2.py"


def test_save_source_requires_an_extension(tmp_path):
    from maceff_agentcad.config import OutputConfig
    project = DesignProject("p", OutputConfig(base_dir=str(tmp_path), sub_dir="d"))
    variant = project.add_variant("v1")
    with pytest.raises(ValueError):
        project.save_source(variant, "x")
    project.source_extension = ".py"
    out = project.save_source(variant, "x")
    assert out.name == "v1.py"


@pytest.mark.skipif("voxelcad" not in list_engines(), reason="VoxelCAD engine not registered")
def test_regenerate_uses_the_project_engine_for_sources(tmp_path):
    """A .py project regenerates from .py sources and highlights as python."""
    designs = tmp_path / "designs"
    proj = designs / "regen"
    (proj / "source").mkdir(parents=True)
    (proj / "renders").mkdir()
    (proj / "exports").mkdir()
    (proj / "maceff-agentcad.toml").write_text(
        f'[project]\nname = "regen"\nengine = "voxelcad"\n'
        f'[output]\nbase_dir = "{tmp_path}"\nsub_dir = "designs"\n'
    )
    (proj / "source" / "regen_v1.py").write_text("model = None\n")
    (proj / "source" / "regen_v1.scad").write_text("cube(1);\n")  # must be ignored
    (proj / "renders" / "regen_v1_iso.png").write_bytes(b"\x89PNG")
    (proj / "exports" / "regen_v1.stl").write_bytes(b"\0" * 84)

    html_path = regenerate_from_project_dir(proj, cfg=ProjectConfig.load(proj / "maceff-agentcad.toml"))
    html = html_path.read_text()
    assert "v1 (latest)" in html
    assert "language-python" in html
    assert "cube(1)" not in html
    assert "model = None" in html


def test_no_scad_literal_outside_the_openscad_engine():
    """The only module allowed to know about `.scad` is the OpenSCAD engine."""
    root = Path(maceff_agentcad.__file__).parent
    offenders = []
    for path in root.rglob("*.py"):
        if path.name == "openscad.py" and path.parent.name == "engines":
            continue
        for lineno, line in enumerate(path.read_text().splitlines(), 1):
            if re.search(r"\.scad\b", line):
                offenders.append(f"{path.relative_to(root)}:{lineno}: {line.strip()}")
    assert not offenders, "\n".join(offenders)


# --- assembly meshes, the embed cap, the artifact fragment, camera presets ---

def _project_with_meshes(tmp_path, sizes):
    from maceff_agentcad.config import OutputConfig
    from maceff_agentcad.output import DesignProject
    proj = DesignProject("asm", OutputConfig(base_dir=tmp_path, sub_dir="designs"))
    proj.setup()
    v = proj.add_variant("v1 (latest)")
    for i, size in enumerate(sizes):
        p = proj.exports_dir / f"part{i}_v1.stl"
        p.write_bytes(b"\x00" * 84 + b"\x00" * size)
        v.add_mesh(f"part{i}", p, quantity=i + 1)
    (proj.renders_dir / "asm_v1_iso.png").write_bytes(b"\x89PNG")
    v.renders["iso"] = proj.renders_dir / "asm_v1_iso.png"
    return proj


def test_a_variant_with_several_meshes_gets_one_block_per_part(tmp_path):
    from maceff_agentcad.viewer import generate_html
    html = generate_html(_project_with_meshes(tmp_path, [50, 50, 50]))
    assert html.count('class="mesh-data"') == 3
    assert 'data-name="part0"' in html and "Download part2 x3" in html
    assert 'data-name="part2 x3"' in html                      # the toggle is labelled with it
    assert "loadVariantMeshes(" in html and "mesh-tree" in html
    assert "cycleSpin" in html and "setView('bottom')" in html


def test_the_page_is_as_wide_as_a_phone_and_its_part_is_in_view(tmp_path):
    """In a browser: nothing sticks out sideways, a turned phone gets a canvas of its new width, and a pinch is let through."""
    from maceff_agentcad import webdebug
    from maceff_agentcad.viewer import generate_html
    if webdebug.browser_problem(webdebug._playwright_dir(), webdebug.browsers_cache_dir()):
        pytest.skip("no browser here")
    from playwright.sync_api import sync_playwright
    proj = _project_with_meshes(tmp_path, [50, 50])
    proj.variants[0].params["a_timestamp"] = "2026-12-30T19:53:29.907318" * 2
    page_file = tmp_path / "index.html"
    page_file.write_text(generate_html(proj), encoding="utf-8")
    wide = "document.documentElement.scrollWidth"
    with sync_playwright() as p:
        browser = p.chromium.launch(args=["--enable-unsafe-swiftshader"])
        page = browser.new_context(viewport={"width": 390, "height": 844}, has_touch=True, is_mobile=True).new_page()
        page.goto(page_file.as_uri())
        for tab in ("Parameters", "Print Settings", "Source", "3D View"):
            page.get_by_role("button", name=tab, exact=True).click()
            assert page.evaluate(wide) <= 390, tab
        page.get_by_role("button", name="View 3D").click()
        assert page.evaluate(wide) <= 390 and page.evaluate("canvas.clientWidth === container.clientWidth")
        page.set_viewport_size({"width": 844, "height": 390})
        page.wait_for_function("canvas.clientWidth === container.clientWidth && canvas.clientWidth > 390", timeout=5000)
        for kind, zooms in (("touch", True), ("mouse", False)):
            page.evaluate(f"canvas.dispatchEvent(new PointerEvent('pointerdown', {{pointerType: '{kind}', pointerId: 1}}))")
            assert page.evaluate("controls.enableZoom") is zooms
            # a trackpad pinch as Safari says it: ours after a mouse, the controls' own on a touch screen
            far, near = page.evaluate("""() => {
                camera.position.set(0, 0, 100); controls.target.set(0, 0, 0);
                for (const [kind, scale] of [['gesturestart', 1], ['gesturechange', 1.5], ['gesturechange', 2]])
                    canvas.dispatchEvent(Object.assign(new Event(kind, {cancelable: true}), {scale}));
                return [100, camera.position.length()]; }""")
            assert near == pytest.approx(far if zooms else far / 2)
        browser.close()


def test_the_part_is_framed_in_the_space_under_the_buttons(tmp_path):
    """In a browser: from every side, on a wide and a narrow page, and after the phone is turned, no corner is under the bar or cut."""
    from maceff_agentcad import webdebug
    from maceff_agentcad.viewer import generate_html
    if webdebug.browser_problem(webdebug._playwright_dir(), webdebug.browsers_cache_dir()):
        pytest.skip("no browser here")
    from playwright.sync_api import sync_playwright
    page_file = tmp_path / "index.html"
    page_file.write_text(generate_html(_project_with_meshes(tmp_path, [50])), encoding="utf-8")
    # how far the corners are inside the free space (px, the worst of each side), and how much of it they fill
    room = """() => {
        controls.update(); camera.updateMatrixWorld();
        const box = new THREE.Box3().setFromObject(holder), xs = [], ys = [];
        for (const x of [box.min.x, box.max.x]) for (const y of [box.min.y, box.max.y]) for (const z of [box.min.z, box.max.z]) {
            const c = new THREE.Vector3(x, y, z).project(camera);
            xs.push((c.x + 1) / 2 * container.clientWidth); ys.push((1 - c.y) / 2 * container.clientHeight);
        }
        const bar = document.getElementById('viewer-bar'), top = bar.offsetTop + bar.offsetHeight;
        const [l, r, t, b] = [Math.min(...xs), Math.max(...xs), Math.min(...ys), Math.max(...ys)];
        return [Math.min(l, container.clientWidth - r, t - top, container.clientHeight - b),
                Math.max((r - l) / container.clientWidth, (b - t) / (container.clientHeight - top))]; }"""
    with sync_playwright() as p:
        browser = p.chromium.launch(args=["--enable-unsafe-swiftshader"])
        for width, height, shape in ((1200, 900, "20, 20, 120"), (390, 844, "20, 20, 120"), (390, 844, "120, 20, 20")):
            page = browser.new_page(viewport={"width": width, "height": height})
            page.goto(page_file.as_uri())
            page.evaluate(f"resetScene(); addMesh(new THREE.BoxGeometry({shape}), 'part', 0); frameAll()")
            for view in page.evaluate("Object.keys(PRESETS)"):
                page.evaluate(f"setView('{view}')")
                inside, _ = page.evaluate(room)
                assert inside >= -0.5, (width, shape, view)
            if width > 700:                                               # a narrow page has the list of parts at the bottom
                assert page.evaluate("getComputedStyle(tree).top === (document.getElementById('viewer-bar').offsetTop"
                                     " + document.getElementById('viewer-bar').offsetHeight + 8) + 'px'")
            page.evaluate("setView('front')")
            assert page.evaluate(room)[1] > 0.8, (width, shape)           # and it is not made small to get there
            page.set_viewport_size({"width": height, "height": width})
            page.wait_for_function(f"canvas.clientWidth === container.clientWidth && window.innerWidth === {height}", timeout=5000)
            page.evaluate("new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done)))")
            assert page.evaluate(room)[0] >= -0.5, ("turned", width, shape)
            page.close()
        browser.close()


def test_meshes_over_the_embed_cap_are_linked_with_a_badge(tmp_path):
    from maceff_agentcad.viewer import generate_html
    proj = _project_with_meshes(tmp_path, [4000, 4000])
    small = generate_html(proj, embed_mb=1.0)
    assert 'class="mesh-badge"' not in small and small.count("data-src=") == 0
    capped = generate_html(proj, embed_mb=0.005)          # 5 kB cap, 8 kB of meshes
    assert "over the 0 MB embed cap" in capped or "embed cap" in capped
    # each mesh is either a decimated inline preview or a link; never dropped
    assert capped.count('class="mesh-data"') == 2


def test_artifact_fragment_has_no_document_shell_and_inlines_every_mesh(tmp_path):
    from maceff_agentcad.viewer import write_artifact
    proj = _project_with_meshes(tmp_path, [50])
    older = proj.add_variant("v0")
    older.add_mesh("old", proj.exports_dir / "part0_v1.stl")
    out = write_artifact(proj, tmp_path / "art", title="Asm rev z")
    html = out.read_text()
    for tag in ("<!DOCTYPE", "<html", "<head>", "<body>"):
        assert tag not in html
    assert "<title>Asm rev z</title>" in html and "<style>" in html
    assert "data-src=" not in html                       # no mesh is served as a file
    assert "not included in the artifact" in html         # the older variant says so
    assert 'href="https://cdnjs.cloudflare.com/ajax/libs/highlight.js' not in html
    files = json.loads((tmp_path / "art" / "files.json").read_text())
    assert files and all(k.endswith(".png") for k in files)
    assert (tmp_path / "art" / "renders" / "asm_v1_iso.png").exists()


def test_bottom_and_left_presets_look_where_they_say():
    from maceff_agentcad.camera import MULTI_VIEW_DEFAULT, STANDARD_PRESETS
    from maceff_agentcad.config import OutputConfig
    assert STANDARD_PRESETS["bottom"].eye[2] < -0.99 and STANDARD_PRESETS["bottom"].orthographic
    assert STANDARD_PRESETS["left"].eye[0] < -0.99
    assert STANDARD_PRESETS["top"].eye[2] > 0.99
    assert OutputConfig().default_views == MULTI_VIEW_DEFAULT


# --- the gallery ---

def _example_project(root: Path, name: str, engine: str = "openscad", with_render: bool = True) -> Path:
    d = root / name
    (d / "renders").mkdir(parents=True)
    (d / "_work").mkdir()
    (d / "maceff-agentcad.toml").write_text(f'[project]\nname = "{name}"\nengine = "{engine}"\ndescription = "a {name}"\n')
    (d / "index.html").write_text(f'<html><body><img src="renders/{name}_v1_iso.png"></body></html>')
    if with_render:
        (d / "renders" / f"{name}_v1_iso.png").write_bytes(b"\x89PNG")
    (d / "_work" / "session.json").write_text(json.dumps({
        "schema": 2, "iterations": [{"number": 1, "timestamp": "t", "metadata": {"volume": 12.5, "counts": {"solids": 1}}}],
        "project_metadata": {"finalized": "2026-09-18T16:00:00"}}))
    return d


def test_gallery_build_copies_viewers_and_check_passes(tmp_path):
    from maceff_agentcad.gallery import build, check
    a = _example_project(tmp_path / "ex", "alpha")
    b = _example_project(tmp_path / "ex", "beta", engine="build123d")
    page = build([a, b], tmp_path / "site", title="test gallery")
    html = page.read_text()
    assert html.count('<div class="card">') == 2
    assert 'href="alpha/index.html"' in html and "volume 12.5" in html and "solids 1" in html
    assert (tmp_path / "site" / "beta" / "renders" / "beta_v1_iso.png").exists()
    assert check(tmp_path / "site") == []


def test_gallery_check_names_a_missing_thumbnail_and_an_absolute_link(tmp_path):
    from maceff_agentcad.gallery import build, check
    a = _example_project(tmp_path / "ex", "alpha")
    build([a], tmp_path / "site")
    (tmp_path / "site" / "alpha" / "renders" / "alpha_v1_iso.png").unlink()
    problems = check(tmp_path / "site")
    assert any("missing" in p for p in problems), problems
    page = tmp_path / "site" / "index.html"
    page.write_text(page.read_text().replace('href="alpha/index.html"', 'href="/abs/alpha/index.html"', 1))
    assert any("absolute" in p for p in check(tmp_path / "site"))


def test_gallery_budget_skips_a_project_that_does_not_fit(tmp_path):
    from maceff_agentcad.gallery import build
    big = _example_project(tmp_path / "ex", "big")
    (big / "renders" / "big_v1_iso.png").write_bytes(b"\x00" * 3_000_000)
    small = _example_project(tmp_path / "ex", "small")
    page = build([big, small], tmp_path / "site", max_mb=1.0)
    html = page.read_text()
    assert "not copied" in html and 'href="small/index.html"' in html
    assert not (tmp_path / "site" / "big").exists()


@pytest.mark.parametrize("setting,expect_warning", [("", True), ("[engine.build123d]\nexpected_solids = 3\n", False)])
def test_a_regenerated_viewer_judges_the_stored_measurements_by_the_project_rules(tmp_path, setting, expect_warning):
    """maceff_agentcad viewer re-judges what session.json measured against the project's settings now."""
    proj = tmp_path / "designs" / "regen"
    for sub in ("source", "renders", "_work"):
        (proj / sub).mkdir(parents=True)
    (proj / "maceff-agentcad.toml").write_text(
        f'[project]\nname = "regen"\nengine = "build123d"\n'
        f'[output]\nbase_dir = "{tmp_path}"\nsub_dir = "designs"\n{setting}')
    (proj / "source" / "regen_v1.py").write_text("part = None\n")
    (proj / "renders" / "regen_v1_iso.png").write_bytes(b"\x89PNG")
    (proj / "_work" / "session.json").write_text(json.dumps({"schema": 2, "iterations": [
        {"number": 1, "timestamp": "t", "metadata": {"volume": 1.0, "counts": {"solids": 3}}, "source_hash": "h",
         "report": {"lines": [], "warnings": ["stale words from an older rule"], "deltas": {}, "changed": None}}]}))
    html = regenerate_from_project_dir(proj, cfg=ProjectConfig.load(proj / "maceff-agentcad.toml")).read_text()
    assert "stale words from an older rule" not in html
    assert ("solids 3 != expected 1" in html) is expect_warning
    assert ("Tray: no warnings" in html) is not expect_warning


# --- the gallery's folders ---

def test_gallery_never_replaces_a_project_folder(tmp_path):
    from maceff_agentcad.gallery import build

    p = _gallery_project(tmp_path, "alpha")
    with pytest.raises(ValueError, match="folder of its own"):
        build([p], tmp_path)                      # the copy of "alpha" would land on the project itself
    assert (p / "maceff-agentcad.toml").exists() and (p / "index.html").exists()


def test_gallery_gives_two_names_with_one_slug_a_folder_each(tmp_path):
    from maceff_agentcad.gallery import build

    a, b = _gallery_project(tmp_path, "a", name="a b"), _gallery_project(tmp_path, "b", name="a_b")
    build([a, b], tmp_path / "site")
    assert sorted(p.read_text() for p in (tmp_path / "site").glob("*/index.html")) == ["a", "b"]


def test_gallery_cards_of_one_name_say_their_folders(tmp_path):
    from maceff_agentcad.gallery import build

    build([_gallery_project(tmp_path, "a", name="twin"), _gallery_project(tmp_path, "b", name="twin"),
           _gallery_project(tmp_path, "c", name="other")], tmp_path / "site")
    page = (tmp_path / "site" / "index.html").read_text()
    assert "twin (a)</a>" in page and "twin (b)</a>" in page and "other</a>" in page


def test_gallery_thumbnail_is_the_latest_of_a_project_named_like_a_version(tmp_path):
    from maceff_agentcad.gallery import collect

    p = _gallery_project(tmp_path, "arm_v2", versions=(9, 10, 11, 1, 2))
    assert collect([p])[0].thumbnail.name == "arm_v2_v11_iso.png"


def _gallery_project(root, folder, name=None, versions=(1,)):
    d = root / folder
    (d / "renders").mkdir(parents=True)
    (d / "maceff-agentcad.toml").write_text(f'[project]\nname = "{name or folder}"\n')
    (d / "index.html").write_text(folder)
    for v in versions:
        (d / "renders" / f"{folder}_v{v}_iso.png").write_bytes(b"png")
    return d


def test_a_note_with_angle_brackets_keeps_its_text(tmp_path):
    from maceff_agentcad.templating import Page

    page = Page("p")
    page.variant("v1").notes("hole <d> under </div> 3")
    assert "hole &lt;d&gt; under &lt;/div&gt; 3" in page.build()


def test_check_takes_a_project_for_its_page(tmp_path, monkeypatch, capsys):
    """Given the folder itself, the browser opened its own listing of the files and reported an error of that page."""
    from maceff_agentcad import cli, webdebug
    monkeypatch.setenv("MACEFF_AGENTCAD_DESIGNS_DIR", str(tmp_path))
    monkeypatch.setattr(webdebug, "browser_problem", lambda *a: None)
    opened = []
    monkeypatch.setattr(webdebug, "check_html", lambda path, **kw: opened.append(path) or webdebug.CheckResult(path=path))
    page = tmp_path / "hook" / "index.html"
    page.parent.mkdir()
    with pytest.raises(SystemExit) as stop:
        cli.main(["check", "hook"])
    assert stop.value.code == 1 and "`maceff_agentcad viewer hook` writes it" in capsys.readouterr().err
    page.write_text("<p>")
    for given in ("hook", str(page.parent), str(page)):
        with pytest.raises(SystemExit) as stop:
            cli.main(["check", given])
        assert stop.value.code == 0
    assert opened == [page] * 3
    with pytest.raises(SystemExit):
        cli.main(["check", "nosuch"])
    assert "no project of that name" in capsys.readouterr().err


def test_a_copied_viewer_brings_the_meshes_its_buttons_download(tmp_path):
    """Every download button of a gallery's viewer led nowhere, and the check of the gallery said clean."""
    from maceff_agentcad.gallery import build, check
    d = _example_project(tmp_path / "ex", "alpha")
    (d / "exports").mkdir()
    for name in ("a&b_v1.stl", "large_v1.stl", "unused.stl"):
        (d / "exports" / name).write_bytes(b"\0" * 84)
    (d / "index.html").write_text(
        '<a href="exports/a&amp;b_v1.stl" download>x</a> <a href="#top">y</a> <a href="https://example.com/z">z</a>'
        '<script class="mesh-data" data-src="exports/large_v1.stl"></script>'
        """<script>el.innerHTML = '<img src="made/later.png">';</script></html>""")
    build([d], tmp_path / "site")
    copied = {f.name for f in (tmp_path / "site" / "alpha" / "exports").iterdir()}
    assert copied == {"a&b_v1.stl", "large_v1.stl"} and check(tmp_path / "site") == []

    (tmp_path / "site" / "alpha" / "exports" / "large_v1.stl").unlink()
    assert check(tmp_path / "site") == ["alpha: missing: exports/large_v1.stl"]


def test_a_browser_that_does_not_start_is_one_line(tmp_path, monkeypatch):
    playwright = pytest.importorskip("playwright.async_api")
    from maceff_agentcad.webdebug import check_html

    class Broken:
        async def __aenter__(self):
            return self
        async def __aexit__(self, *exc):
            return False
        chromium = property(lambda self: self)
        async def launch(self, **kw):
            raise RuntimeError("Target closed\nBrowser logs:\n" + "x\n" * 40)
    monkeypatch.setattr(playwright, "async_playwright", Broken)
    result = check_html(tmp_path / "index.html")
    assert not result.success and result.page_error == "the browser did not start: Target closed"


def test_a_version_row_leaves_out_what_no_session_wrote():
    from maceff_agentcad.viewer import version_rows
    good = {"number": 2, "defines": {"arm": 60}, "metadata": {"bbox_size": [60, 20, 30], "volume": 8307.63}}
    assert version_rows(good) == {"iteration": 2, "-D arm": 60, "size, mm": "60 x 20 x 30", "volume, mm^3": "8307.63"}
    for odd in ({"defines": ["arm=60"]}, {"metadata": [1]}, {"metadata": {"bbox_size": [60, None, 30], "volume": "big"}},
                {"metadata": {"bbox_size": 60, "volume": [1]}}, {"metadata": {"bbox_size": "60 x 20"}}):
        assert version_rows({"number": 2, **odd}) == {"iteration": 2}


def test_a_gallery_publishes_no_file_or_path_that_was_not_meant_for_it(tmp_path, monkeypatch, capsys):
    from maceff_agentcad.gallery import build, check
    monkeypatch.setenv("HOME", str(tmp_path))
    d = _example_project(tmp_path / "ex", "alpha")
    for name in ("exports/k_v1.stl", "parts/p/exports/p_v1.stl", "_work/session.json", ".env"):
        (d / name).parent.mkdir(parents=True, exist_ok=True)
        (d / name).write_text("{}")
    (tmp_path / "secret.txt").write_text("secret")
    (d / "exports" / "latest.stl").symlink_to("k_v1.stl")
    (d / "exports" / "out.stl").symlink_to(tmp_path / "secret.txt")
    (d / "renders" / "out.png").symlink_to(tmp_path / "secret.txt")
    asked = ["exports/latest.stl", "parts/p/exports/p_v1.stl", "exports/out.stl", "_work/session.json", ".env", "x" * 300]
    (d / "index.html").write_text("".join(f'<a href="{ref}">x</a>' for ref in asked) + f"<p>{d}</p></html>")

    build([d], tmp_path / "site")
    site = tmp_path / "site" / "alpha"
    copied = {str(f.relative_to(site)) for f in site.rglob("*") if f.is_file()}
    assert {"exports/latest.stl", "parts/p/exports/p_v1.stl"} <= copied
    assert not copied & {"exports/out.stl", "renders/out.png", "_work/session.json", ".env"}
    assert capsys.readouterr().err.count("is a link out of the project; not copied") == 2
    problems = check(tmp_path / "site")
    assert problems[0] == f"alpha: shows a path on this computer: {d}"
    assert [p for p in problems if "missing" in p] == [f"alpha: missing: {ref}" for ref in asked[2:]]


def test_a_rebuilt_page_names_its_folder_without_the_path(tmp_path):
    from maceff_agentcad.viewer import regenerate_from_project_dir
    d = _example_project(tmp_path / "ex", "alpha")
    page = Path(regenerate_from_project_dir(d)).read_text()
    assert "regenerated_from" in page and str(tmp_path) not in page


@pytest.mark.parametrize("name", ["a#1", "50%41", "q?x", "two words", "B\u00fcchse"])
def test_a_name_a_link_would_misread_still_shows_its_files(tmp_path, name):
    """A browser cuts an unquoted link at # or ?, and reads %41 as A: the picture was missing and the check said clean."""
    from maceff_agentcad.gallery import build, check
    from maceff_agentcad.viewer import regenerate_from_project_dir
    d = _example_project(tmp_path / "ex", name)
    (d / "exports").mkdir()
    (d / "exports" / f"{name}_v1.stl").write_bytes(b"\0" * 84)
    page = regenerate_from_project_dir(d).read_text(encoding="utf-8")
    assert f'src="renders/{quote(name)}_v1_iso.png"' in page and f'href="exports/{quote(name)}_v1.stl"' in page

    build([d], tmp_path / "site")
    assert check(tmp_path / "site") == []
    assert [f.name for f in (tmp_path / "site").glob("*/exports/*")] == [f"{name}_v1.stl"]
    build([d], tmp_path / "linked", copy=False)
    assert check(tmp_path / "linked") == []

    regenerate_from_project_dir(d, artifact_dir=tmp_path / "art")
    assert f": exports/{name}_v1.stl</span>" in (tmp_path / "art" / "index.html").read_text(encoding="utf-8")


def test_the_gallery_check_reads_a_link_as_a_browser_does(tmp_path):
    from maceff_agentcad.gallery import build, check
    d = _example_project(tmp_path / "ex", "a#1")                                # its page links the raw name, as pages did
    build([d], tmp_path / "site")
    assert check(tmp_path / "site") == ["a_1: missing: renders/a"]
