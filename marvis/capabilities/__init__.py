"""能力清单：加载并校验 ``capabilities/tools/*.json``。"""

from marvis.capabilities.manifest import (
    ActionSpec,
    GroupSpec,
    ManifestError,
    load_manifest,
    validate_manifest,
)

__all__ = ["ActionSpec", "GroupSpec", "ManifestError", "load_manifest", "validate_manifest"]
