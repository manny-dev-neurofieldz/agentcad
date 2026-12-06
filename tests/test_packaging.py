"""The wheel carries the package's data, not only its modules.

Editable installs (CI's and the README's) read the templates straight from the
source tree, so a wheel missing them goes unnoticed until a viewer or a
toolpath page is built from a regular install. This builds a wheel from a copy
of the source (the checkout stays clean) and looks inside it.
"""

import shutil
import subprocess
import sys
import zipfile

import pytest


@pytest.fixture(scope="module")
def wheel_files(tmp_path_factory, pytestconfig):
    root = pytestconfig.rootpath
    src = tmp_path_factory.mktemp("source")
    for name in ("pyproject.toml", "README.md", "LICENSE"):
        if (root / name).exists():
            shutil.copy2(root / name, src / name)
    shutil.copytree(root / "src", src / "src",
                    ignore=shutil.ignore_patterns("__pycache__", "*.egg-info", "*.so", "build"))
    out = tmp_path_factory.mktemp("wheel")
    proc = subprocess.run([sys.executable, "-m", "pip", "wheel", "--no-deps", "--no-build-isolation",
                           "-q", "-w", str(out), str(src)], capture_output=True, text=True)
    if proc.returncode:
        pytest.fail(f"pip wheel failed:\n{proc.stderr[-2000:]}")
    wheels = sorted(out.glob("maceff_agentcad-*.whl"))
    assert len(wheels) == 1, wheels
    with zipfile.ZipFile(wheels[0]) as z:
        return set(z.namelist())


@pytest.mark.parametrize("name", [
    "maceff_agentcad/templates/viewer.html",
    "maceff_agentcad/templates/variant.html",
    "maceff_agentcad/templates/vendor/three.min.js",
    "maceff_agentcad/templates/vendor/OrbitControls.js",
    "maceff_agentcad/templates/vendor/STLLoader.js",
    "maceff_agentcad/templates/vendor/hljs-openscad.min.js",
    "maceff_agentcad/policies/maceff-agentcad-policies.md",
    "maceff_agentcad/policies/maceff-agentcad-session.md",
    "maceff_agentcad/policies/maceff-agentcad-gcode.md",
])
def test_the_wheel_carries_the_viewer_templates(wheel_files, name):
    assert name in wheel_files, f"{name} is missing from the wheel"


def test_the_wheel_carries_the_command_modules_package(wheel_files):
    assert "maceff_agentcad/commands/__init__.py" in wheel_files


def test_the_wheel_carries_every_subpackage_policy_skill_and_agent(wheel_files, pytestconfig):
    """Everything the package reads at run time, found in the source tree rather than listed by hand,
    so a new policy, skill, agent or subpackage that the packaging misses fails here."""
    pkg = pytestconfig.rootpath / "src" / "maceff_agentcad"
    wanted = [f"maceff_agentcad/{p.relative_to(pkg).as_posix()}" for p in sorted(pkg.rglob("*"))
              if p.is_file() and "__pycache__" not in p.parts
              and (p.name == "__init__.py" or p.parent.name in ("policies", "agents") and p.suffix == ".md"
                   or p.name == "SKILL.md")]
    assert any("/skills/" in w for w in wanted) and any("/agents/" in w for w in wanted)
    missing = [w for w in wanted if w not in wheel_files]
    assert not missing, "missing from the wheel: " + ", ".join(missing)


def test_the_entry_points_name_both_commands(pytestconfig):
    """maceff_agentcad runs the CLI; agentcad, the name before the rename, is kept as a second entry point."""
    text = (pytestconfig.rootpath / "pyproject.toml").read_text()
    assert 'maceff_agentcad = "maceff_agentcad.cli:main"' in text
    assert 'agentcad = "maceff_agentcad.cli:old_name_main"' in text
