"""The package root exports lazily (PEP 562).

``clarinet/__init__.py`` runs before every ``clarinet.*`` module, so whatever
it imports eagerly is paid by the cheapest import in the framework — with
eager exports, ``clarinet.files._template`` dragged in the whole model graph
(#827). Each test needs a fresh interpreter: the order of first imports is
the whole point, and pytest's own interpreter imported everything long ago.
"""

import subprocess
import sys

import pytest


def _run(code: str) -> None:
    subprocess.run([sys.executable, "-c", code], check=True)


@pytest.mark.timeout(120)
def test_root_import_pulls_no_heavy_graph():
    _run(
        "import clarinet, sys;"
        "heavy = [m for m in sys.modules if m == 'httpx2' or m.startswith('clarinet.models')];"
        "assert not heavy, sorted(m for m in sys.modules if m.startswith('clarinet'));"
        "assert set(clarinet.__all__) <= set(dir(clarinet))"
    )


@pytest.mark.timeout(120)
def test_lazy_exports_resolve_to_the_real_objects():
    """``client`` stays the class whatever loads ``clarinet.client`` first.

    ``clarinet.client`` is imported before the alias is ever read — the order
    that would otherwise lose it: loading that submodule makes the import
    machinery bind the module onto the package under the same name, which
    pre-empts ``__getattr__``. ``_Package`` in ``clarinet/__init__.py``
    ignores exactly that binding.

    The timeout covers the cold ``clarinet.client`` import on a slow
    filesystem, as in ``test_template_leaf_import_is_light``.
    """
    _run(
        "import clarinet.client, sys;"
        "import clarinet;"
        "from clarinet import FileDef, RecordDef, client;"
        "from clarinet.client import ClarinetClient;"
        "from clarinet.config import FileDef as F, RecordDef as R;"
        "assert type(sys.modules['clarinet.client']).__name__ == 'module';"
        "assert clarinet.client is ClarinetClient and client is ClarinetClient;"
        "assert FileDef is F and RecordDef is R;"
        "assert not hasattr(clarinet, 'nope')"
    )
