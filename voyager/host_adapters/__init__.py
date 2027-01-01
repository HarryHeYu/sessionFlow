"""R47.2 — native host entry adapters and capability matrix.

sessionFlow is the shared session infrastructure behind each Agent's own
native project and chat entry points.  This package contains:

* :mod:`base` — the canonical 10-host × 10-capability native-entry matrix
  with explicit evidence classes and the shared adapter contract;
* :mod:`opencode` — the first concrete minimal native adapter built on
  documented public contracts (OpenCode GUI plugin slots + server RPC +
  official ``session import``).

No module here launches a model, touches a host private database, or writes
a second authoritative session store.
"""

from .base import (  # noqa: F401
    CAPABILITIES,
    EVIDENCE_CLASSES,
    HOST_MATRIX,
    HOSTS,
    NativeHostAdapter,
    capability,
    host_matrix_json,
)

__all__ = [
    "CAPABILITIES", "EVIDENCE_CLASSES", "HOST_MATRIX", "HOSTS",
    "NativeHostAdapter", "capability", "host_matrix_json",
]
