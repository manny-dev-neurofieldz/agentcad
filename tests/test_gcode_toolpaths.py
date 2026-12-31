"""Packing toolpaths for a viewer: segments per layer and feature, and the layer stride under a budget."""
import base64

import numpy as np

from maceff_agentcad.gcode import model as gm, toolpaths as tp

TEXT = "M83\n" + "".join(f";LAYER_CHANGE\n;Z:{0.2 * (i + 1):.1f}\n;HEIGHT:0.2\n;TYPE:Perimeter\nG1 X0 Y0\nG1 X10 Y0 E1\n"
                         for i in range(10))


def test_segments_decode_to_the_moves_printed():
    out = tp.pack(gm.parse(TEXT))
    assert out["stride"] == 1 and len(out["layers"]) == 10
    seg = np.frombuffer(base64.b64decode(out["layers"][0]["features"]["Perimeter"]), dtype=np.float32)
    assert seg.tolist() == [0.0, 0.0, np.float32(0.2), 10.0, 0.0, np.float32(0.2)]


def test_over_budget_keeps_every_nth_layer_and_the_first_and_last():
    # each layer is 24 float bytes, embedded as 32 base64 bytes: the budget counts what is embedded
    out = tp.pack(gm.parse(TEXT), budget_bytes=32 * 3)      # 10 layers -> stride 4
    assert out["stride"] == 4
    assert [L["index"] for L in out["layers"]] == [0, 4, 8, 9]
    assert out["bytes"] == sum(len(b) for L in out["layers"] for b in L["features"].values())
    assert tp.pack(gm.parse(TEXT), budget_bytes=32 * 10)["stride"] == 1


def test_stride_note_uses_english_ordinals():
    from maceff_agentcad.gcode import view
    assert [view.ordinal(n) for n in (2, 3, 4, 11, 12, 13, 21, 22, 103)] == [
        "2nd", "3rd", "4th", "11th", "12th", "13th", "21st", "22nd", "103rd"]


def test_page_embeds_the_layers_and_says_when_layers_were_dropped(tmp_path):
    from maceff_agentcad.gcode import view
    p = view.write_page(gm.parse(TEXT), tmp_path / "t.html", title="ten layers")
    html = p.read_text()
    assert "<title>ten layers</title>" in html and '"stride": 1' in html and "every" not in html.split("<script>")[0]
    p = view.write_page(gm.parse(TEXT), tmp_path / "t2.html", budget_mb=96 / 1024 / 1024)
    assert "every 4th layer shown" in p.read_text()


def test_page_carries_contact_cells_when_given(tmp_path):
    from maceff_agentcad.gcode import view
    p = view.write_page(gm.parse(TEXT), tmp_path / "c.html", contacts=[(1.0, 2.0, 0.2, "cavity")])
    assert '"contacts": [[1.0, 2.0, 0.2, "cavity"]]' in p.read_text()


def test_page_embeds_a_placed_mesh(tmp_path):
    from maceff_agentcad.gcode import view
    tri = ([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [(0, 1, 2)])
    html = view.write_page(gm.parse(TEXT), tmp_path / "m.html", meshes=[tri]).read_text()
    assert '"meshes": [{"p": "' in html


def test_page_script_runs_in_node_with_contacts_and_a_mesh(tmp_path):
    import json, re, shutil, subprocess
    from pathlib import Path
    node = shutil.which("node")
    assert node, "node is needed to run the page's script"
    pts = np.array([[0, 0, 0], [10, 0, 0], [0, 10, 0]], float)
    page = tp_page(tmp_path, contacts=[(1, 1, 0.2, "outside"), (2, 2, 0.4, "cavity")], meshes=[(pts, [[0, 1, 2]])])
    for i, s in enumerate(re.findall(r"<script>(.*?)</script>", page.read_text(), re.S)):
        (tmp_path / f"page_script_{i}.js").write_text(s)
    harness = Path(__file__).parent / "js" / "run_page.js"
    def run(hi, *extra):
        r = subprocess.run([node, str(harness), str(tmp_path), str(hi), *extra], capture_output=True, text=True,
                           timeout=60)
        assert r.returncode == 0, r.stderr
        return json.loads(r.stdout.strip().splitlines()[-1])
    out = run(9)
    # 10 layers of one feature, one mesh, one point cloud per contact kind; a checkbox for the feature, the parts
    # and each contact kind
    assert out["renders"] >= 1 and out["objects"] == 10 + 1 + 2 and out["shown"] == 13
    assert out["legend"] == 4 and out["zr"] == "z 0.2-2 mm"
    # every checkbox off: nothing is drawn (contacts once lingered with no checkbox of their own)
    assert run(9, "off")["shown"] == 0
    # layer range up to z 0.2: one layer, the parts, and only the contact at z 0.2 (the outside one)
    assert run(0)["shown"] == 1 + 1 + 1


def tp_page(tmp_path, **kw):
    from maceff_agentcad.gcode import view
    return view.write_page(gm.parse(TEXT), tmp_path / "p.html", **kw)


def test_artifact_fragment_has_no_document_shell(tmp_path):
    import json
    from maceff_agentcad.gcode import view
    page = view.write_page(gm.parse(TEXT), tmp_path / "art" / "index.html", title="ten layers", fragment=True)
    html = page.read_text()
    for tag in ("<!doctype", "<html", "<head>", "</head>", "<body>", "</body>", "</html>"):
        assert tag not in html.lower()
    assert "<title>ten layers</title>" in html and "<style>" in html and html.count("<script>") == 3
    assert json.loads((tmp_path / "art" / "files.json").read_text()) == {}


def test_a_page_is_not_written_under_a_pictures_name(tmp_path, capsys):
    """``-o x.png`` wrote x.png.html, which nobody looks for."""
    from tests.gcode_fixtures import run_cli
    sliced = tmp_path / "part.gcode"
    sliced.write_text("G1 Z0.2 F600\nG1 X0 Y0\nG1 X10 Y0 E1\nG1 X10 Y10 E2\n")
    rc, out, err = run_cli(capsys, "gcode", "view", sliced, "-o", tmp_path / "x.png")
    assert rc == 2 and "writes a page (.html), not a picture" in err and not list(tmp_path.glob("x.*"))
    rc, out, err = run_cli(capsys, "gcode", "view", sliced, "-o", tmp_path / "part.v2")
    assert rc == 0 and (tmp_path / "part.v2.html").is_file()


def test_a_file_that_prints_nothing_gets_no_page(tmp_path, capsys):
    """It wrote a page whose script died."""
    from tests.gcode_fixtures import run_cli
    (tmp_path / "part.gcode").write_text("M83\nG1 Z0.2\n")
    rc, out, err = run_cli(capsys, "gcode", "view", tmp_path / "part.gcode")
    assert rc == 1 and "nothing is printed" in err and not list(tmp_path.glob("*.html"))


def test_the_page_in_a_browser_on_a_phone_and_with_names_that_are_markup(tmp_path):
    """The file names its features and gives the title: no script or tag of theirs is run. The canvas follows a turned phone."""
    import pytest
    from maceff_agentcad import webdebug
    from maceff_agentcad.gcode import view
    if webdebug.browser_problem(webdebug._playwright_dir(), webdebug.browsers_cache_dir()):
        pytest.skip("no browser here")
    from playwright.sync_api import sync_playwright
    named = "<img src=x onerror=boom()></script>"
    page_file = view.write_page(gm.parse(TEXT.replace("Perimeter", named)), tmp_path / "p.html", title="a <b>bold</b> & </title>")
    far = "cam.position.distanceTo(ctl.target)"
    with sync_playwright() as p:
        browser = p.chromium.launch(args=["--enable-unsafe-swiftshader"])
        page = browser.new_context(viewport={"width": 390, "height": 844}, has_touch=True, is_mobile=True).new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(page_file.as_uri())
        assert page.title() == "a <b>bold</b> & </title>" and page.locator("#ui img").count() == 0
        assert named in page.locator("#legend").inner_text()
        page.locator("#legend input").click()                       # its toggle still finds it
        assert page.evaluate("layerObjs.some(m => m.visible)") is False
        assert page.evaluate("document.documentElement.scrollWidth") == 390
        upright = page.evaluate(far)
        page.set_viewport_size({"width": 844, "height": 390})
        page.wait_for_function("r.domElement.clientWidth === 844 && r.domElement.clientHeight === 390", timeout=5000)
        assert page.evaluate(far) == pytest.approx(upright * 390 / 844)
        for kind, nearer in (("touch", 1), ("mouse", 2)):           # a trackpad pinch as Safari says it
            before, after = page.evaluate("""kind => {
                r.domElement.setPointerCapture = () => {};
                r.domElement.dispatchEvent(new PointerEvent('pointerdown', {pointerType: kind, pointerId: 1}));
                const before = cam.position.distanceTo(ctl.target);
                for (const [name, scale] of [['gesturestart', 1], ['gesturechange', 1.5], ['gesturechange', 2]])
                    r.domElement.dispatchEvent(Object.assign(new Event(name, {cancelable: true}), {scale}));
                return [before, cam.position.distanceTo(ctl.target)]; }""", kind)
            assert after == pytest.approx(before / nearer)
        assert errors == []
        browser.close()
