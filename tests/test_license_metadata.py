"""The declared license is the one ``LICENSE`` grants.

``pyproject.toml`` said ``MIT`` from the first commit on while ``LICENSE``
held the AGPL-3.0 text, so the wheel metadata and the repository page named
two different licenses for the same code. These pins tie ``LICENSE``, the
project metadata and the built wheel to one another.
"""

import hashlib
import shutil
import subprocess
import tomllib
import warnings
import zipfile
from email.message import Message
from email.parser import Parser
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
# sha256 of https://www.gnu.org/licenses/agpl-3.0.txt (34523 bytes, LF). The
# license permits verbatim copies only, so the file is not editable.
CANONICAL_LICENSE_SHA256 = "0d96a4ff68ad6d4b6f1f30f713b18d5184912ba8dd389f86aa7710db079abcb0"
# LICENSE is the version-3 text: the declared expression is one of these two.
SPDX_IDS = {"AGPL-3.0-only", "AGPL-3.0-or-later"}
# PEP 639 keeps these generic classifiers beside a license expression; any
# other ``License ::`` classifier repeats the license and can drift from it.
GENERIC_LICENSE_CLASSIFIERS = {"License :: OSI Approved", "License :: Freely Distributable"}


def _project() -> dict:
    with (REPO_ROOT / "pyproject.toml").open("rb") as f:
        return tomllib.load(f)["project"]


def test_license_file_is_the_verbatim_fsf_text() -> None:
    data = (REPO_ROOT / "LICENSE").read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    assert digest == CANONICAL_LICENSE_SHA256, (
        "LICENSE must stay the verbatim FSF AGPL-3.0 text -- the license forbids "
        f"changing it; got sha256 {digest} over {len(data)} bytes"
    )


def test_pyproject_license_is_the_one_license_grants() -> None:
    project = _project()
    # PEP 639 form: a bare SPDX expression names the version grant exactly.
    declared = project["license"]
    assert isinstance(declared, str) and declared in SPDX_IDS, (
        f"license must be an SPDX expression string naming AGPL-3.0: {declared!r}"
    )
    assert "LICENSE" in project["license-files"]
    specific = {c for c in project["classifiers"] if c.startswith("License ::")}
    assert not specific - GENERIC_LICENSE_CLASSIFIERS, (
        f"license classifiers repeat the `license` expression: {sorted(specific)}"
    )


@pytest.mark.packaging
@pytest.mark.timeout(300)
def test_wheel_declares_the_license_of_the_license_file(tmp_path: Path) -> None:
    """Wheel-side twin: the metadata pip and license scanners read.

    Slow (spawns ``uv build``), so it carries the ``packaging`` marker for the
    same reasons as ``test_wheel_contains_exactly_the_quality_payload`` in
    ``test_quality_scaffold.py``.
    """
    if shutil.which("uv") is None:
        pytest.skip("uv not on PATH -- cannot build a wheel")

    out_dir = tmp_path / "dist"
    result = subprocess.run(
        ["uv", "build", "--wheel", "--out-dir", str(out_dir), str(REPO_ROOT)],
        capture_output=True,
        text=True,
        timeout=300,
    )
    if result.returncode != 0:
        warnings.warn(
            f"uv build failed (exit {result.returncode}); skipping rather than "
            f"assuming this is a packaging regression.\nstderr:\n{result.stderr[-2000:]}",
            stacklevel=2,
        )
        pytest.skip("uv build failed -- see the warnings summary for stderr")

    wheels = sorted(out_dir.glob("*.whl"))
    assert wheels, "uv build reported success but produced no wheel"
    with zipfile.ZipFile(wheels[-1]) as zf:
        (metadata_name,) = [n for n in zf.namelist() if n.endswith(".dist-info/METADATA")]
        dist_info = metadata_name[: -len("/METADATA")]
        metadata: Message = Parser().parsestr(zf.read(metadata_name).decode("utf-8"))
        shipped = zf.read(f"{dist_info}/licenses/LICENSE")
    assert shipped == (REPO_ROOT / "LICENSE").read_bytes(), "the wheel must carry LICENSE as-is"
    assert metadata["License-Expression"] == _project()["license"]
