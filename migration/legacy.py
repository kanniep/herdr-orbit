"""Historical installation names and migration target paths."""
import os
from pathlib import Path

LEGACY = ("claudex", "director")
TARGET = "orbit"


def existing(data_parent):
    found = [name for name in LEGACY if os.path.lexists(data_parent / name)]
    if len(found) > 1:
        raise ValueError(f"Both legacy installation directories exist in {data_parent}")
    return found[0] if found else None


def installation(data_parent, default=None):
    """Return (path, family) for the one installation directory under data."""
    found = existing(data_parent)
    has_target = os.path.lexists(data_parent / TARGET)
    if found and has_target:
        raise ValueError(f"Both installation directories exist in {data_parent}")
    if found:
        return data_parent / found, found
    if has_target:
        return data_parent / TARGET, TARGET
    if default is None:
        raise ValueError(f"Missing installation directory in {data_parent}")
    return data_parent / default, default


def manifest_family(info):
    labels = {entry.get("label") for entry in info.get("files", []) if isinstance(entry, dict)}
    for family in (*LEGACY, TARGET):
        if f"mods/{family}" in labels or f"data/{family}/lead" in labels:
            return family
    for family in (*LEGACY, TARGET):
        if any(isinstance(label, str) and label.startswith(f"data/{family}/") for label in labels):
            return family
    raise ValueError("Missing installation family in manifest")


def metadata(root):
    names = tuple("." + name for name in LEGACY) + (".orbit",)
    found = [root / name for name in names if os.path.lexists(root / name)]
    if len(found) > 1:
        raise ValueError(f"both metadata paths exist: {found[0]}, {found[1]}")
    return found[0] if found else None
