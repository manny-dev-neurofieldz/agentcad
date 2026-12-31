"""Support contact from the toolpaths: a part printed over a support block, three thin layers up."""
import subprocess
import sys

import pytest
from maceff_agentcad.gcode import model as gm, supports as sp


def _layer(z, body):
    return f";LAYER_CHANGE\n;Z:{z}\n;HEIGHT:0.15\nG1 Z{z}\n{body}"


SUPPORT = ";TYPE:Support material\n;WIDTH:0.45\nG1 X0 Y0\nG1 X10 Y0 E1\nG1 X10 Y2 E.2\nG1 X0 Y2 E1\n"
PART = ";TYPE:Bridge infill\n;WIDTH:0.45\nG1 X0 Y1\nG1 X10 Y1 E1\n"
ELSEWHERE = ";TYPE:Perimeter\n;WIDTH:0.45\nG1 X30 Y30\nG1 X40 Y30 E1\n"

TEXT = ("M83\nM486 S0\nM486 Aledge.stl\n"
        + _layer(0.15, SUPPORT + ELSEWHERE) + _layer(0.30, SUPPORT + ELSEWHERE)
        + _layer(0.45, ELSEWHERE) + _layer(0.60, ELSEWHERE)
        + _layer(0.75, PART + ELSEWHERE))        # the ledge: 0.45 mm over the top support layer


def test_a_part_three_thin_layers_above_its_support_is_a_contact():
    bands = sp.find_contacts(gm.parse(TEXT), contact_distance=0.25)
    assert len(bands) == 1
    b = bands[0]
    assert b.object == "ledge.stl" and b.layers == (1, 1) and b.z == (0.30, 0.30)
    assert 0 <= b.xy_min[0] and b.xy_max[0] <= 10.5 and b.area_mm2 > 0
    assert "supports touch ledge.stl at z 0.30-0.30 mm" in b.sentence()


def test_a_window_too_short_for_the_gap_finds_nothing():
    assert sp.find_contacts(gm.parse(TEXT), contact_distance=0.0) == []      # 0.30 window < 0.45 gap


def test_support_beside_the_part_is_not_a_contact():
    text = TEXT.replace(PART, ";TYPE:Bridge infill\n;WIDTH:0.45\nG1 X20 Y1\nG1 X30 Y1 E1\n")
    assert sp.find_contacts(gm.parse(text), contact_distance=0.25) == []


def test_cli_reads_the_contact_distance_from_the_file(tmp_path):
    import json
    import subprocess
    import sys
    f = tmp_path / "ledge.gcode"
    f.write_text(TEXT + "; prusaslicer_config = begin\n; support_material_contact_distance = 0.25\n"
                        "; prusaslicer_config = end\n")
    run = [sys.executable, "-c", "import sys; from maceff_agentcad.cli import main; sys.exit(main())"]
    r = subprocess.run(run + ["gcode", "supports", str(f), "--min-area", "0", "--json"], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert [b["object"] for b in json.loads(r.stdout)] == ["ledge.stl"]
    r = subprocess.run(run + ["gcode", "supports", str(f), "--contact-distance", "0", "--min-area", "0"],
                       capture_output=True, text=True)
    assert "no support touches a part" in r.stdout


def test_bands_map_into_the_object_frame_only_with_a_placement(tmp_path):
    import json
    p = tmp_path / "plate.placement.json"
    p.write_text(json.dumps({"schema": "maceff_agentcad.placement/1", "objects": [
        {"name": "ledge.stl", "stl": "ledge.stl", "instances": [{"label": "ledge.stl", "bed_offset": [100, 50, 0]}]}]}))
    placement = sp.load_placement(p)
    band = sp.Band("ledge.stl", (1, 1), (0.3, 0.3), (101.0, 52.0), (105.0, 53.0), 2.0, 4)
    o = sp.in_object_frame(band, placement)
    assert o["x"] == (1.0, 5.0) and o["y"] == (2.0, 3.0) and o["z"] == (0.3, 0.3)
    assert sp.in_object_frame(sp.Band("other.stl", (1, 1), (0, 0), (0, 0), (1, 1), 1.0, 1), placement) is None


def test_cli_placement_prints_the_stl_frame_or_says_unknown(tmp_path):
    import json
    import subprocess
    import sys
    f = tmp_path / "ledge.gcode"
    f.write_text(TEXT)
    p = tmp_path / "plate.placement.json"
    p.write_text(json.dumps({"schema": "maceff_agentcad.placement/1", "objects": [
        {"name": "ledge.stl", "stl": "ledge.stl", "instances": [{"label": "ledge.stl", "bed_offset": [0, 0, 0]}]}]}))
    run = [sys.executable, "-c", "import sys; from maceff_agentcad.cli import main; sys.exit(main())"]
    r = subprocess.run(run + ["gcode", "supports", str(f), "--contact-distance", "0.25", "--min-area", "0",
                              "--placement", str(p)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert "in its STL frame: x 10.0..10.2, y 0.8..1.5" in r.stdout          # zero offset: STL frame = bed frame
    p.write_text(json.dumps({"schema": "maceff_agentcad.placement/1", "objects": []}))
    r = subprocess.run(run + ["gcode", "supports", str(f), "--contact-distance", "0.25", "--min-area", "0",
                              "--placement", str(p)], capture_output=True, text=True)
    assert "placement unknown" in r.stdout


def test_enclosure_tells_a_bore_from_an_outer_surface():
    import pytest
    pv = pytest.importorskip("pyvista")
    tube = pv.Cylinder(radius=6.0, height=20, direction=(0, 0, 1), capping=False, resolution=64) \
        + pv.Cylinder(radius=4.0, height=20, direction=(0, 0, 1), capping=False, resolution=64)
    assert sp.enclosure((0.31, 0.17, 0.0), tube) == "cavity"        # in the bore (off the mesh's symmetry lines)
    assert sp.enclosure((8.31, 0.17, 0.0), tube) == "outside"       # beside the tube
    assert sp.enclosure((0.31, 0.17, 15.0), tube) == "outside"      # above the open end


def _roof(x=10.0, y=1.0, dx=8.0, dy=5.0):
    """The part above a contact: supports hold something up."""
    import pyvista as pv
    return pv.Cube(center=(x, y, 0.8), x_length=dx, y_length=dy, z_length=0.4).triangulate()


def test_cli_reports_a_cavity_contact_as_an_error(tmp_path):
    import json
    import subprocess
    import sys
    import pytest
    pv = pytest.importorskip("pyvista")
    tube = pv.Cylinder(center=(10.0, 1.0, 0.0), radius=6.0, height=4, direction=(0, 0, 1), capping=False,
                       resolution=48) + pv.Cylinder(center=(10.0, 1.0, 0.0), radius=4.0, height=4,
                                                    direction=(0, 0, 1), capping=False, resolution=48)
    (tube + _roof()).extract_surface().triangulate().save(str(tmp_path / "ledge.stl"))
    f = tmp_path / "ledge.gcode"
    f.write_text(TEXT)
    p = tmp_path / "plate.placement.json"
    p.write_text(json.dumps({"schema": "maceff_agentcad.placement/1", "objects": [
        {"name": "ledge.stl", "stl": "ledge.stl", "instances": [{"label": "ledge.stl", "bed_offset": [0, 0, 0]}]}]}))
    run = [sys.executable, "-c", "import sys; from maceff_agentcad.cli import main; sys.exit(main())"]
    r = subprocess.run(run + ["gcode", "supports", str(f), "--contact-distance", "0.25", "--min-area", "0",
                              "--placement", str(p)], capture_output=True, text=True)
    assert r.returncode == 1, r.stdout + r.stderr
    assert "ERROR: walled in on every side" in r.stdout


def _ledge_plate(tmp_path, tube_center):
    """The ledge file, its placement, and a tube STL centred at ``tube_center``: at (10, 1) the contact sits in
    the tube's bore, far away nothing walls it in. Over the contact lies what the support holds up."""
    import json
    import pytest
    pv = pytest.importorskip("pyvista")
    cx, cy = tube_center
    tube = pv.Cylinder(center=(cx, cy, 0.0), radius=6.0, height=4, direction=(0, 0, 1), capping=False,
                       resolution=48) + pv.Cylinder(center=(cx, cy, 0.0), radius=4.0, height=4,
                                                    direction=(0, 0, 1), capping=False, resolution=48)
    (tube + _roof()).extract_surface().triangulate().save(str(tmp_path / "ledge.stl"))
    f = tmp_path / "ledge.gcode"
    f.write_text(TEXT)
    p = tmp_path / "plate.placement.json"
    p.write_text(json.dumps({"schema": "maceff_agentcad.placement/1", "objects": [
        {"name": "ledge.stl", "stl": "ledge.stl", "instances": [{"label": "ledge.stl", "bed_offset": [0, 0, 0]}]}]}))
    return f, p


def _supports(*words, without=()):
    """``maceff_agentcad gcode supports`` in a fresh process; ``without`` names modules it cannot import."""
    import subprocess
    import sys
    run = [sys.executable, "-c", "import sys; sys.modules.update(dict.fromkeys(sys.argv[1].split(',') if sys.argv[1] "
                                 "else [])); from maceff_agentcad.cli import main; sys.argv[1:2] = []; sys.exit(main())",
           ",".join(without)]
    return subprocess.run(run + ["gcode", "supports", *map(str, words), "--contact-distance", "0.25",
                                 "--min-area", "0"], capture_output=True, text=True)


def test_json_names_each_contacts_region_and_fails_on_a_cavity_as_the_text_does(tmp_path):
    import json
    f, p = _ledge_plate(tmp_path, (10.0, 1.0))
    r = _supports(f, "--placement", p, "--json")
    assert r.returncode == 1, r.stdout + r.stderr
    bands = json.loads(r.stdout)                       # stdout is the JSON and nothing else
    assert bands and {b["region"] for b in bands} == {"cavity"}, bands
    assert all(b["region_votes"]["cavity"] > 0 for b in bands), bands


def test_json_says_outside_or_not_checked_and_then_exits_0(tmp_path):
    import json
    f, p = _ledge_plate(tmp_path, (100.0, 100.0))
    r = _supports(f, "--placement", p, "--json")
    assert r.returncode == 0, r.stdout + r.stderr
    assert {b["region"] for b in json.loads(r.stdout)} == {"outside"}
    r = _supports(f, "--json")                         # no placement: no region check, and it says so by null
    assert r.returncode == 0, r.stdout + r.stderr
    assert {(b["region"], b["region_votes"], b["region_note"]) for b in json.loads(r.stdout)} == {(None, None, None)}


NO_PYVISTA = "pyvista is not installed: no region check (the build123d extra installs it)"


def test_without_pyvista_json_lists_the_bands_and_says_why_no_region_was_checked(tmp_path):
    import json
    f, p = _ledge_plate(tmp_path, (10.0, 1.0))         # a cavity, had it been checked
    r = _supports(f, "--placement", p, "--json", without=["pyvista"])
    assert r.returncode == 0, r.stdout + r.stderr
    bands = json.loads(r.stdout)
    assert bands and {(b["region"], b["region_votes"], b["region_note"]) for b in bands} == {(None, None, NO_PYVISTA)}


def test_without_pyvista_the_text_says_why_no_region_was_checked(tmp_path):
    f, p = _ledge_plate(tmp_path, (10.0, 1.0))
    r = _supports(f, "--placement", p, without=["pyvista"])
    assert r.returncode == 0 and "Traceback" not in r.stderr, r.stdout + r.stderr
    assert f"      ({NO_PYVISTA})\n" in r.stdout, r.stdout


def test_without_pyvista_png_is_refused_before_any_output_as_a_usage_error(tmp_path):
    """The machine this matters on has no pyvista, so the test needs none either: plain G-code, no placement and no
    STL to build (the refusal comes before anything is read)."""
    f = tmp_path / "ledge.gcode"
    f.write_text(TEXT)
    png = tmp_path / "contacts.png"
    for mode in ((), ("--json",)):
        r = _supports(f, *mode, "--png", png, without=["pyvista"])
        assert r.returncode == 2, (mode, r.stdout + r.stderr)
        assert r.stdout == "" and "Traceback" not in r.stderr, (mode, r.stdout + r.stderr)
        assert "Error: --png needs pyvista (the build123d extra installs it)" in r.stderr, (mode, r.stderr)
        assert not png.exists()


def _cli(*argv):
    import subprocess
    import sys
    return subprocess.run([sys.executable, "-c", "import sys; from maceff_agentcad.cli import main; sys.exit(main())",
                           *map(str, argv)], capture_output=True, text=True)


# nan, inf and a negative gap all parse as floats and find no contact at all: a silent all-clear on a file that
# cannot be read correctly. They are refused like a value that is not a number.
@pytest.mark.parametrize("raw,why", [("abc", "is not a number"), ("nan", "is not a distance"),
                                     ("inf", "is not a distance"), ("-1", "is not a distance")])
def test_a_contact_distance_that_is_not_a_distance_is_one_error_line_naming_the_setting(tmp_path, raw, why):
    from tests import targetfixtures as tf
    f = tf.write_gcode(tmp_path / "cd.gcode", tf.synthetic_config(support_material_contact_distance=raw))
    r = _cli("gcode", "supports", f)
    assert r.returncode == 1 and r.stdout == "" and "Traceback" not in r.stderr, r.stdout + r.stderr
    assert f"Error: {f}: support_material_contact_distance {raw!r} {why}" in r.stderr, r.stderr


@pytest.mark.parametrize("raw", ["abc", "nan", "inf", "-1"])
def test_a_contact_distance_flag_that_is_not_a_distance_is_a_usage_error(tmp_path, raw):
    from tests import targetfixtures as tf
    f = tf.write_gcode(tmp_path / "cd.gcode", tf.synthetic_config(support_material_contact_distance="0.25"))
    r = _cli("gcode", "supports", f, f"--contact-distance={raw}")
    assert r.returncode == 2 and r.stdout == "" and "Traceback" not in r.stderr, r.stdout + r.stderr
    assert "--contact-distance" in r.stderr and repr(raw) in r.stderr, r.stderr


def test_a_contact_distance_of_zero_is_a_distance_from_the_file_and_the_flag(tmp_path):
    """0 is soluble supports printed touching the part: allowed."""
    from tests import targetfixtures as tf
    f = tf.write_gcode(tmp_path / "cd.gcode", tf.synthetic_config(support_material_contact_distance="0"))
    for extra in ((), ("--contact-distance", "0")):
        r = _cli("gcode", "supports", f, *extra)
        assert r.returncode == 0 and "Traceback" not in r.stderr, r.stdout + r.stderr
        assert "contact distance 0.0 mm" in r.stdout, r.stdout


def test_the_toolpath_page_refuses_a_file_contact_distance_that_is_not_a_distance(tmp_path):
    pytest.importorskip("pyvista")
    f, p = _ledge_plate(tmp_path, (10.0, 1.0))
    f.write_text(f.read_text() + "; support_material_contact_distance = nan\n")
    r = _cli("gcode", "view", f, "--placement", p, "-o", tmp_path / "page.html")
    assert r.returncode == 1 and "Traceback" not in r.stderr, r.stdout + r.stderr
    assert f"Error: {f}: support_material_contact_distance 'nan' is not a distance" in r.stderr, r.stderr
    assert not (tmp_path / "page.html").exists()


def test_a_placed_stl_that_cannot_be_read_is_a_reason_no_region_was_checked_not_a_traceback(tmp_path):
    """pyvista reads a corrupt STL as an empty mesh (it prints an error and raises nothing), and the rays then failed
    deep in the analysis. The band is listed as before, and says why its region was not checked."""
    import pytest
    pytest.importorskip("pyvista")
    f, p = _ledge_plate(tmp_path, (10.0, 1.0))
    (tmp_path / "ledge.stl").write_bytes(b"\x00\x01 not an STL " * 8)
    r = _supports(f, "--placement", p)
    assert r.returncode == 0 and "Traceback" not in r.stderr, r.stdout + r.stderr
    assert "contact band(s)" in r.stdout and "could not be read" in r.stdout and "no region check" in r.stdout, r.stdout


def test_the_picture_draws_the_bands_of_a_part_whose_stl_could_not_be_read_and_skips_the_part(tmp_path, monkeypatch):
    import pytest
    pv = pytest.importorskip("pyvista")
    from maceff_agentcad import cli
    f, p = _ledge_plate(tmp_path, (10.0, 1.0))
    bands = sp.find_contacts(gm.parse(TEXT), contact_distance=0.25)
    drawn = []

    class Plotter:
        def __init__(self, *args, **kwargs):
            pass

        def add_mesh(self, *args, **kwargs):
            drawn.append("part")

        def add_points(self, *args, **kwargs):
            drawn.append("band")

        def __getattr__(self, name):
            return lambda *args, **kwargs: None
    monkeypatch.setattr(pv, "Plotter", Plotter)
    meshes = {str(tmp_path / "ledge.stl"): "no triangles in it"}           # as the judging leaves an unreadable STL
    cli._supports_png(tmp_path / "s.png", bands, sp.load_placement(p), meshes, tmp_path,
                      {id(b): (None, None, None, None, "could not be read") for b in bands})
    assert drawn == ["band"] * 2 * len(bands), drawn


def test_the_picture_reads_no_stl_the_judging_already_read(tmp_path, monkeypatch):
    import pytest
    pv = pytest.importorskip("pyvista")
    from maceff_agentcad import cli
    f, p = _ledge_plate(tmp_path, (10.0, 1.0))
    bands = sp.find_contacts(gm.parse(TEXT), contact_distance=0.25)
    stl = str(tmp_path / "ledge.stl")
    cache = {stl: pv.read(stl)}                        # as the judging leaves it

    class Plotter:                                     # no window and no picture: only the reading is under test
        def __init__(self, *args, **kwargs):
            pass

        def __getattr__(self, name):
            return lambda *args, **kwargs: None

    reads = []
    monkeypatch.setattr(pv, "read", lambda path: reads.append(path))
    monkeypatch.setattr(pv, "Plotter", Plotter)
    cli._supports_png(tmp_path / "s.png", bands, sp.load_placement(p), cache, tmp_path,
                      {id(b): (None, None, None, None, None) for b in bands})
    assert bands and reads == [], reads


def test_the_picture_colours_each_band_by_the_region_already_judged_and_judges_nothing_again(tmp_path, monkeypatch):
    """One judgment, three outputs: the text, the JSON and the picture cannot disagree on a band's region, and the
    picture casts no second set of rays. A band judged a cavity is drawn red even where a judgment now would say
    otherwise (here, nothing is walled in: the tube is far from the contact)."""
    import pytest
    pv = pytest.importorskip("pyvista")
    from maceff_agentcad import cli
    f, p = _ledge_plate(tmp_path, (60.0, 60.0))         # the contact sits on nothing the rays can wall in
    bands = sp.find_contacts(gm.parse(TEXT), contact_distance=0.25)
    colours, said = [], []

    class Plotter:
        def __init__(self, *args, **kwargs):
            pass

        def add_points(self, cells, color=None, **kwargs):
            colours.append(color)

        def add_text(self, text, color=None, **kwargs):
            said.append((color, text))

        def __getattr__(self, name):
            return lambda *args, **kwargs: None

    def judged_again(*args, **kwargs):
        raise AssertionError("the picture judged a band again")
    monkeypatch.setattr(pv, "Plotter", Plotter)
    monkeypatch.setattr(sp, "band_enclosure", judged_again)
    regions = {id(b): (None, None, "cavity", {"cavity": 9}, None) for b in bands}
    cli._supports_png(tmp_path / "s.png", bands, sp.load_placement(p), {}, tmp_path, regions)
    assert bands and colours == ["red"] * 2 * len(bands), colours          # from each of two corners
    assert said == [("red", "supports here: walled in, hard to remove")]                    # only the colours used
    regions = {id(b): (None, None, "outside", {"outside": 9}, None) for b in bands}
    colours.clear()
    cli._supports_png(tmp_path / "s.png", bands, sp.load_placement(p), {}, tmp_path, regions)
    assert colours == ["seagreen"] * 2 * len(bands), colours


def test_each_band_is_coloured_by_its_own_region_and_one_not_checked_is_grey(tmp_path, monkeypatch):
    """Three bands judged three ways in one picture: colouring every band from one band's region would fail, and a
    band whose region was not checked is drawn grey, not green: the picture says no more than the text does."""
    import dataclasses
    pv = pytest.importorskip("pyvista")
    from maceff_agentcad import cli
    f, p = _ledge_plate(tmp_path, (60.0, 60.0))
    band = sp.find_contacts(gm.parse(TEXT), contact_distance=0.25)[0]
    bands = [band, dataclasses.replace(band), dataclasses.replace(band)]
    colours = []

    class Plotter:
        def __init__(self, *args, **kwargs):
            pass

        def add_points(self, cells, color=None, **kwargs):
            colours.append(color)

        def __getattr__(self, name):
            return lambda *args, **kwargs: None
    monkeypatch.setattr(pv, "Plotter", Plotter)
    bands.append(dataclasses.replace(band))
    regions = {id(bands[3]): (None, None, "below", {"cavity": 9}, None),
               id(bands[0]): (None, None, "outside", {"outside": 9}, None),
               id(bands[1]): (None, None, "cavity", {"cavity": 9}, None),
               id(bands[2]): (None, None, None, None, "its STL could not be read: no region check")}
    cli._supports_png(tmp_path / "s.png", bands, sp.load_placement(p), {}, tmp_path, regions)
    assert colours[::2] == colours[1::2] == ["seagreen", "red", "darkgray", "orange"], colours


# --- places, copies and the STL that was placed -------------------------------------------------------------

def _strip(x, y, z, object="part", length=2.0, width=0.45):
    """A strip of contact ``length`` long along x, as one support line leaves it."""
    cells = [(x + 0.25 * k, y, z) for k in range(int(length / 0.25))]
    return sp.Band(object, (int(z / 0.2), int(z / 0.2)), (z, z), (x, y), (x + length, y + 0.25), round(length * width, 1),
                   len(cells), cells)


def test_the_strips_of_one_place_are_one_band_whatever_their_size():
    ledge = [_strip(0, 2.4 * k, 10.0) for k in range(5)]                     # 5 support lines under a flat ledge
    slope = [_strip(20 + 2.4 * k, 0, 10 + 2.4 * k, length=0.5) for k in range(5)]   # and under a 45 degree slope
    bands = sp.join(ledge + slope + [_strip(0, 30, 10.0)] + [_strip(0, 2.4, 10.0, object="other")])
    assert [(b.object, b.points) for b in bands] == [("other", 8), ("part", 40), ("part", 10), ("part", 8)]
    whole = bands[1]
    assert whole.xy_min == (0, 0) and whole.xy_max == (2.0, pytest.approx(9.85)) and whole.z == (10.0, 10.0)
    assert whole.area_mm2 == 4.5 and len(whole.cells) == 40                  # 5 x 2 mm x 0.45 mm
    assert bands[2].z == (10.0, pytest.approx(19.6))
    assert sp.join([]) == []


def test_places_apart_or_told_apart_by_the_key_stay_apart():
    near, far = [_strip(0, 0, 5.0), _strip(0, 3.4, 5.0)], [_strip(0, 0, 5.0), _strip(0, 3.7, 5.0)]
    assert len(sp.join(near)) == 1 and len(sp.join(far)) == 2                # the reach is 3.5 mm
    assert len(sp.join(near, key=lambda b: b.xy_min[1])) == 2


def _sidecar(folder, stl, copies=1, name="ledge", at=0.0):
    import hashlib
    import json
    T = [[1, 0, 0, at], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]]
    far = [[1, 0, 0, 500], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]]
    p = folder / "plate.placement.json"
    p.write_text(json.dumps({"schema": "maceff_agentcad.placement/2", "instances": [
        {"part": name, "copy": k + 1, "stl": stl.name, "transform": T if k == copies - 1 else far,
         "sha256": hashlib.sha256(stl.read_bytes()).hexdigest()} for k in range(copies)]}))
    return p


def test_a_copy_is_found_by_the_number_the_slicer_gives_it(tmp_path):
    f, _ = _ledge_plate(tmp_path, (10.0, 1.0))
    placement = sp.load_placement(_sidecar(tmp_path, tmp_path / "ledge.stl", copies=2))
    assert sp.entry(placement, "ledge (Instance 1)") is placement["ledge"]
    assert sp.entry(placement, "ledge (Instance 2)") is placement["ledge (2)"]
    assert sp.entry(placement, "ledge (2)") is placement["ledge (2)"]
    assert sp.entry(placement, "ledge (Instance 3)") is None and sp.entry(placement, None) is None
    # the second copy stands where the supports are, in its bore; the first is far away
    f.write_text(TEXT.replace("ledge.stl", "ledge (Instance 2)"))
    r = _supports(f, "--placement", tmp_path / "plate.placement.json")
    assert r.returncode == 1 and "ERROR: walled in on every side" in r.stdout, r.stdout + r.stderr


def test_the_stl_is_the_one_that_was_placed_or_none(tmp_path):
    exports, staged = tmp_path / "exports", tmp_path / "exports" / "stage_x"
    staged.mkdir(parents=True)
    f, _ = _ledge_plate(exports, (10.0, 1.0))
    f.write_text(TEXT.replace("ledge.stl", "ledge"))
    p = _sidecar(staged, exports / "ledge.stl")
    r = _supports(f, "--placement", p)                       # the project's export lies above the staged folder
    assert r.returncode == 1 and "walled in on every side" in r.stdout, r.stdout + r.stderr
    r = _supports(f, "--placement", p, "--stl-root", staged)              # told where to look, it looks nowhere else
    assert r.returncode == 0 and f"STL not found under {staged}: no region check" in r.stdout, r.stdout + r.stderr
    (exports / "ledge.stl").write_bytes((exports / "ledge.stl").read_bytes() + b" ")        # exported again since
    r = _supports(f, "--placement", p)
    assert r.returncode == 0 and "is not the STL that was placed" in r.stdout, r.stdout + r.stderr


def test_small_strips_in_a_bore_add_up_and_stay_apart_from_those_outside_its_wall(tmp_path):
    """Supports in lines of 0.2 mm2 each: none was listed, so none failed the check."""
    pv = pytest.importorskip("pyvista")
    ring = [pv.Cylinder(center=(10.0, 10.0, 0.0), radius=r, height=4, direction=(0, 0, 1), capping=False, resolution=64)
            for r in (5.0, 6.0)]                                             # a wall 1 mm thick
    (ring[0] + ring[1] + _roof(12, 10, 14, 6)).extract_surface().triangulate().save(str(tmp_path / "ledge.stl"))
    dots = [(x, y) for x in (7.0, 9.0, 11.0, 13.0) for y in (8.2, 10.2, 12.2)] + [(17.5, y) for y in (8.2, 10.2, 12.2)]
    line = "G1 X{0} Y{1}\nG1 X{2} Y{1} E.1\n"
    held = ";TYPE:Support material\n;WIDTH:0.45\n" + "".join(line.format(x, y, x + 0.4) for x, y in dots)
    over = ";TYPE:Bridge infill\n;WIDTH:0.45\n" + "".join(line.format(x, y, x + 0.4) for x, y in dots)
    f = tmp_path / "ledge.gcode"
    f.write_text("M83\nM486 S0\nM486 Aledge\n" + _layer(0.15, held) + _layer(0.30, ELSEWHERE) + _layer(0.45, over))
    strips = sp.find_contacts(gm.parse(f.read_text()), contact_distance=0.25)
    assert len(strips) == 15 and max(b.area_mm2 for b in strips) < 1
    import json
    run = [sys.executable, "-c", "import sys; from maceff_agentcad.cli import main; sys.exit(main())"]
    p = _sidecar(tmp_path, tmp_path / "ledge.stl")
    r = subprocess.run(run + ["gcode", "supports", str(f), "--placement", str(p), "--json", "--min-area", "0.5"],
                       capture_output=True, text=True)
    assert r.returncode == 1, r.stdout + r.stderr
    assert sorted((b["region"], b["region_votes"][b["region"]] >= n) for b, n in zip(json.loads(r.stdout), (12, 3))) \
        == [("cavity", True), ("outside", True)]


def test_stage_reads_a_slice_against_the_very_stls_it_placed(tmp_path, monkeypatch, capsys):
    """The export of a part lies in another folder than the staged project, and copies are named by the slicer."""
    from maceff_agentcad import cli
    from maceff_agentcad.commands import stage
    parts, out = tmp_path / "somewhere" / "exports", tmp_path / "staged"
    parts.mkdir(parents=True)
    out.mkdir()
    _ledge_plate(parts, (10.0, 1.0))
    project = out / "plate.3mf"
    project.write_bytes(b"a project")

    class Target:
        name = "fake"

        def slice(self, project_file, folder):
            made = folder / "plate.gcode"
            text = TEXT.replace("ledge.stl", "ledge (Instance 2)").replace("G1 X0 Y1\nG1 X10 Y1", "G1 X7 Y0\nG1 X10 Y0")
            made.write_text(text + "; prusaslicer_config = begin\n"
                            "; support_material_contact_distance = 0.25\n; prusaslicer_config = end\n")
            return made

    monkeypatch.setattr(cli, "cmd_gcode_check", lambda a: 0)
    written = [project, _sidecar(out, parts / "ledge.stl", copies=2)]
    assert stage._slice_and_read(Target(), written, out, tmp_path, (), [parts / "ledge.stl"]) == 0
    said = capsys.readouterr().out
    assert "walled in on every side" in said and "no region check" not in said and "placement unknown" not in said, said


# --- which way supports can come out (found by Bez) ---------------------------------------------------------

def _solid(program, folder=None):
    """A build123d shape as a mesh, and as ``ledge.stl`` in ``folder``."""
    pv = pytest.importorskip("pyvista")
    b3d = pytest.importorskip("build123d")
    import numpy as np
    points, faces = eval(program, dict(vars(b3d))).tessellate(0.02, 0.1)
    mesh = pv.PolyData(np.array([[p.X, p.Y, p.Z] for p in points]), np.array([[3, *f] for f in faces]).ravel()).clean()
    if folder is not None:
        mesh.save(str(folder / "ledge.stl"))
    return mesh


def _turned(degrees):
    """The bed's axes as rows, in the frame of a part turned on the bed."""
    import math
    c, s = math.cos(math.radians(degrees)), math.sin(math.radians(degrees))
    return [[c, s, 0], [-s, c, 0], [0, 0, 1]]


@pytest.mark.parametrize("degrees", [0, 12, 30, 45, 63])
def test_a_bore_open_at_both_ends_is_open_however_the_part_is_turned(degrees):
    bored = _solid("Box(90, 24, 24) - Rotation(0, 90, 0) * Cylinder(5, 100)")
    room = _solid("Box(60, 30, 20) - Box(50, 20, 10)")
    assert {sp.enclosure((x, 0.3, 4.7), bored, axes=_turned(degrees)) for x in (-30, 0.2, 30)} == {"outside"}
    assert {sp.enclosure((x, 0.3, 4.7), room, axes=_turned(degrees)) for x in (-20, 0.2, 20)} == {"cavity"}


@pytest.mark.parametrize("program,point,width", [
    ("Pos(0,0,10)*Cylinder(35,20) - Pos(0,0,7)*Cylinder(32,14)", (28, 3, 13.8), 64),                      # a cup, near its wall
    ("Pos(0,0,10)*Box(106,21,20) - Pos(0,0,8)*Box(100,15,16)", (45, 6, 15.8), 15),                        # a trough
    ("Pos(0,0,10)*Box(30,30,20) - Cylinder(3,60) - Pos(0,0,2.5)*Cylinder(7,5)", (5, 0, 4.8), 14),         # a counterbore
    ("Pos(0,0,10)*Box(70,60,20) - Pos(0,0,3.5)*Box(64,54,7) - Pos(5,4,11)*Cylinder(3,8)", (6.5, 4, 14.8), 6),   # a screw hole in a lid
    ("Pos(0,0,15)*Box(50,50,30) - Pos(0,0,20)*Box(40,40,12) - Pos(0,0,5)*Cylinder(4,20)", (0, 1, 25.8), 8),     # a room over a neck,
    ("Pos(0,0,15)*Box(50,50,30) - Pos(0,0,20)*Box(40,40,12) - Pos(0,0,5)*Cylinder(4,20)", (12, 0, 25.8), 0),    # and beside the neck
    ("Pos(0,0,30)*Box(80,60,10) - Pos(0,0,26)*Box(60,10,4)", (20, 3, 27.8), 10),                          # a groove well over the bed
])
def test_the_way_down_is_as_wide_as_its_narrowest_place(program, point, width):
    mesh = _solid(program)
    for degrees in (0, 40):
        assert sp.width_below(point, mesh, axes=_turned(degrees)) == pytest.approx(width, abs=0.3)


def test_a_domed_ceiling_is_not_a_narrow_place():
    bowl = _solid("Pos(0,0,18)*Cylinder(36,36) - Sphere(32)")
    assert 50 < sp.width_below((0, 0, 31.8), bowl) <= 64


OVER = ";TYPE:Bridge infill\n;WIDTH:0.45\n"
UNDER = ";TYPE:Support material\n;WIDTH:0.45\n"


def _plate(folder, program, lines, z=13.65, at=0.0):
    """A sliced file whose supports touch along ``lines`` (x0, x1, y) at ``z``, and the placement of ``program``."""
    _solid(program, folder)
    drawn = "".join(f"G1 X{a} Y{y}\nG1 X{b} Y{y} E1\n" for a, b, y in lines)
    f = folder / "ledge.gcode"
    f.write_text("M83\nM486 S0\nM486 Aledge\n" + _layer(z, UNDER + drawn) + _layer(z + 0.45, OVER + drawn))
    return f, _sidecar(folder, folder / "ledge.stl", at=at)


CUP_AND_ROOM = "Pos(0,0,10)*Box(70,46,20) - Pos(-12,0,7)*Box(40,40,14) - Pos(21,0,9)*Box(20,30,10)"


def test_a_wide_cup_on_its_rim_is_open_below_and_the_room_beside_it_stays_an_error(tmp_path):
    """3 mm of wall between them, less than the reach of a band: neither verdict may leak to the other."""
    import json
    f, p = _plate(tmp_path, CUP_AND_ROOM, [(-25, 7.5, y) for y in (0, 2.4)] + [(11.5, 28, y) for y in (0, 2.4)])
    r = _supports(f, "--placement", p)
    assert r.returncode == 1 and r.stdout.count("ERROR") == 1, r.stdout + r.stderr
    assert "open towards the bed, 40 mm wide: supports here come out from below" in r.stdout
    assert "ERROR: a closed room with no opening at all: supports here can never come out" in r.stdout
    bands = json.loads(_supports(f, "--placement", p, "--json").stdout)
    assert sorted((b["region"], b["open_below_mm"]) for b in bands) == [("below", 40.0), ("cavity", None)]
    f, p = _plate(tmp_path, CUP_AND_ROOM, [(-25, 7.5, 0)])
    assert _supports(f, "--placement", p).returncode == 0


def test_a_counterbore_is_an_error_that_says_how_wide_it_is(tmp_path):
    f, p = _plate(tmp_path, "Pos(0,0,10)*Box(30,30,20) - Cylinder(3,60) - Pos(0,0,2.5)*Cylinder(7,5)", [(3.5, 6.2, 0)], z=4.65)
    r = _supports(f, "--placement", p)
    assert r.returncode == 1 and "ERROR: walled in on every side (open only towards the bed, 14 mm wide)" in r.stdout, r.stdout


ROOM = "Pos(0,0,10)*Box(30,30,20) - Pos(0,0,10)*Box(16,16,12)"


@pytest.mark.parametrize("program, sealed", [
    (ROOM, True),
    (ROOM + " - Pos(12,0,8)*Box(20,1,1)", False),                               # a slot through its wall
    (ROOM + " + Pos(4,4,8)*Box(3,3,3)", True),                                  # with a loose block inside
    ("Pos(0,0,10)*Box(30,30,20) - Pos(0,0,13)*Box(16,16,6) - Pos(20,0,11)*Box(30,16,2)", None),    # open to a side
    ("Pos(0,0,10)*Box(30,30,20) - Pos(0,0,8)*Box(16,16,16)", False)])           # a pocket open to the bed
@pytest.mark.parametrize("inside_out", [False, True])
def test_a_room_with_no_opening_is_told_from_one_that_has_any(tmp_path, program, sealed, inside_out):
    """Hard to remove and never to be removed are two things. An STL whose triangles all face the wrong way has the same rooms."""
    import json
    pv = pytest.importorskip("pyvista")
    f, p = _plate(tmp_path, program, [(-6, 6, y) for y in (0, 2.4)], z=15.8 - 0.35)
    if inside_out:
        stl = tmp_path / "ledge.stl"
        mesh = pv.read(stl)
        mesh.faces = mesh.faces.reshape(-1, 4)[:, [0, 1, 3, 2]].ravel()
        mesh.save(stl)
        _sidecar(tmp_path, stl, at=0.0)                                          # it holds the STL's checksum
    r = _supports(f, "--placement", p)
    band, = json.loads(_supports(f, "--placement", p, "--json").stdout)
    assert ("can never come out" in r.stdout) is bool(sealed) is band["sealed"], r.stdout + r.stderr
    if sealed is not None:
        assert band["region"] == "cavity" and r.returncode == 1, r.stdout


def test_a_shell_that_faces_inward_is_a_room_only_inside_the_part(tmp_path):
    """A hole left as a shell of its own that crosses the wall, and a body turned inside out beside a larger one."""
    pv = pytest.importorskip("pyvista")

    def flipped(mesh):
        mesh = mesh.triangulate()
        return pv.PolyData(mesh.points, mesh.faces.reshape(-1, 4)[:, [0, 1, 3, 2]].ravel())

    def sealed(*shells, at):
        shells[0].triangulate().append_polydata(shells[1].triangulate()).save(tmp_path / "s.stl")
        return sp.Rays(pv.read(tmp_path / "s.stl")).sealed(at, (0, 0, 1))
    block = pv.Box((0, 30, 0, 30, 0, 20))
    assert sealed(block, flipped(pv.Box((10, 20, 10, 20, 5, 15))), at=(15, 15, 14.8))
    assert not sealed(block, flipped(pv.Box((10, 40, 10, 20, 5, 15))), at=(15, 15, 14.8))
    _solid(ROOM + " - Pos(12,0,8)*Box(20,1,1)", tmp_path)
    slotted = pv.read(tmp_path / "ledge.stl")
    assert not sealed(flipped(slotted), pv.Box((40, 100, -30, 30, 0, 60)), at=(0, 5, 15.8))


@pytest.mark.parametrize("json_too", [False, True])
def test_a_part_moved_in_the_slicer_is_not_judged_where_it_was_placed(tmp_path, json_too):
    """The rays would start beside the part and find it open to a side: an all-clear for a room."""
    import json
    f, p = _plate(tmp_path, CUP_AND_ROOM, [(11.5, 28, 0)], at=50.0)
    r = _supports(f, "--placement", p, *["--json"] * json_too)
    assert r.returncode == 0 and "don't lie under the part where the placement puts it" in r.stdout, r.stdout + r.stderr
    if json_too:
        assert [b["region"] for b in json.loads(r.stdout)] == [None]
    else:
        assert "open to a side" not in r.stdout


def test_the_toolpath_page_tells_the_same_regions(tmp_path):
    import json
    import re
    f, p = _plate(tmp_path, CUP_AND_ROOM, [(-25, 7.5, 0), (11.5, 28, 0)])
    f.write_text(f.read_text() + "; support_material_contact_distance = 0.25\n")
    r = _cli("gcode", "view", f, "--placement", p, "-o", tmp_path / "page.html")
    assert r.returncode == 0 and r.stderr == "", r.stdout + r.stderr
    kinds = lambda: {c[3] for c in json.loads(re.search(r'"contacts": (\[\[.*?\]\])', (tmp_path / "page.html").read_text())[1])}
    assert kinds() == {"below", "cavity"}
    _sidecar(tmp_path, tmp_path / "ledge.stl", at=50.0)
    r = _cli("gcode", "view", f, "--placement", p, "-o", tmp_path / "page.html")
    assert r.returncode == 0 and "ledge: its supports don't lie under the part" in r.stderr, r.stdout + r.stderr
    assert kinds() == {"unchecked"}


@pytest.mark.parametrize("wide,deep,errors", [(4, 2, 1), (8, 3, 1), (16, 3, 0)])
def test_a_shallow_screw_hole_is_not_lost_in_the_ceiling_round_it(tmp_path, wide, deep, errors):
    """Its supports lie within a band's reach of the ceiling's. A recess shallower than a quarter of its width hides nothing."""
    f, p = _plate(tmp_path, f"Pos(0,0,10)*Box(76,76,20) - Pos(0,0,3.5)*Box(70,70,7) - Pos(0,0,7)*Cylinder({wide / 2},{2 * deep})",
                  [(-30, -wide / 2 - 0.5, 0), (wide / 2 + 0.5, 30, 0)], z=6.65)
    body = f"G1 X{-wide / 2 + 0.5} Y0\nG1 X{wide / 2 - 0.5} Y0 E1\n"
    f.write_text(f.read_text() + _layer(6.65 + deep, UNDER + body) + _layer(7.1 + deep, OVER + body))
    r = _supports(f, "--placement", p)
    assert r.returncode == errors and r.stdout.count(f"open only towards the bed, {wide} mm wide") == errors, r.stdout + r.stderr
    assert "open towards the bed, 70 mm wide" in r.stdout


def test_contacts_share_a_width_only_where_nothing_lies_between_them(monkeypatch):
    """A cup of 40 mm and a pocket of 8, half a millimetre of wall between them."""
    mesh = _solid("Pos(0,0,10)*Box(70,46,20) - Pos(-12,0,7)*Box(40,40,14) - Pos(12.5,0,7)*Box(8,30,14)")
    asked = []
    real = sp.width_below
    monkeypatch.setattr(sp, "width_below", lambda *a, **k: asked.append(a) or real(*a, **k))
    down = sp.WaysDown(mesh)
    assert [round(down.width((x, 0.1, 13.8))) for x in (7.0, 7.8, 8.7, 8.9, 7.5)] == [40, 40, 8, 8, 40]
    assert len(asked) == 2


@pytest.mark.parametrize("program,point", [("Pos(0,0,10)*Box(40,0.6,2) + Pos(0,5,5)*Box(40,9.4,12)", (0, -0.45, 8.8)),
                                           ("Pos(0,0,20)*Box(60,60,3) + Pos(0,0,10)*Box(8,8,20)", (30.2, 0, 18.3))])
def test_a_support_line_along_the_edge_of_a_part_lies_under_it(program, point):
    mesh = _solid(program)
    assert sp.under_part([point], mesh, axes=_turned(20))
    assert not sp.under_part([(point[0] + 8, point[1] - 8, point[2])], mesh)
