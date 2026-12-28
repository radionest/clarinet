"""Clarinet — an imaging-centric framework for structured research workflows."""

from __future__ import annotations

import sys
from types import ModuleType
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from clarinet.client import ClarinetClient as client
    from clarinet.config.primitives import FileDef, RecordDef
    from clarinet.services import dicom as dicom

__all__ = [
    "FileDef",
    "RecordDef",
    "client",
    "dicom",
]


def __getattr__(name: str) -> Any:
    # Lazy on purpose (PEP 562): this file runs before every ``clarinet.*``
    # module, so anything imported here is paid by the cheapest leaf import —
    # ``clarinet.files._template`` pulled the whole model graph, pydicom and
    # taskiq in through ``client`` and ``config.primitives`` (#827).
    if name in ("FileDef", "RecordDef"):
        from clarinet import config

        return getattr(config, name)
    if name == "client":
        from clarinet.client import ClarinetClient

        globals()["client"] = ClarinetClient
        return ClarinetClient
    if name == "dicom":
        from clarinet.services import dicom

        return dicom
    raise AttributeError(f"module 'clarinet' has no attribute {name}")


def __dir__() -> list[str]:
    return list(__all__)


class _Package(ModuleType):
    """Module type that keeps the ``client`` alias bound to ``ClarinetClient``.

    The alias shares its name with the ``clarinet.client`` submodule. Loading
    that submodule makes the import machinery run ``setattr(clarinet, "client",
    <module>)``, which would replace the alias — or pre-empt ``__getattr__``
    altogether whenever the submodule is imported before the alias is first
    read. Ignoring that one binding keeps ``clarinet.client`` the class in
    every import order, as it was when the import was eager — the guard
    ``lazy_loader`` (Scientific Python SPEC 1) uses for colliding names.
    """

    def __setattr__(self, name: str, value: Any) -> None:
        if name == "client" and value is sys.modules.get("clarinet.client"):
            return
        super().__setattr__(name, value)


sys.modules[__name__].__class__ = _Package
