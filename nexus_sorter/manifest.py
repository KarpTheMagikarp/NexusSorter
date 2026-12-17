"""
the contract between Export and any engine-side importer. zero maya, zero
qt, zero unreal imports on purpose: the Unreal importer loads this exact
file by path (unreal/nexus_unreal_import.py), so both sides agree on what
a valid manifest is instead of each growing its own idea of it.

everything that reads a manifest treats it as untrusted. it sits on disk
between two apps, anyone can hand-edit it, and an importer that trusts a
path in it is an importer that can be pointed outside the export folder.
"""
from __future__ import annotations

import datetime
import hashlib
import json
import os
import re
from typing import Any, Optional

SCHEMA_VERSION = 1
MANIFEST_NAME = "nexus_manifest.json"
KINDS = ("static", "skeletal")

# MAX_PATH is 260 with the terminating null, so 259 is the real ceiling for
# anything that hasn't opted into long paths. Unreal's own asset paths trip
# over the same wall, so the importer checks against this too
WIN_MAX_PATH = 259

_GROUP_RE = re.compile(r"^GRP_\d+_(.+)$")
_LEGAL_NAME_RE = re.compile(r"^[A-Za-z0-9_]+$")
# checked by hand because os.path only knows the drive syntax of the OS it's
# running on, and a manifest written on Windows can get validated anywhere
_DRIVE_RE = re.compile(r"^[A-Za-z]:")


def category_folder(group: str) -> str:
    """GRP_01_CHARACTERS -> Characters. anything not shaped like a Nexus
    group passes through title-cased instead of being dropped"""
    m = _GROUP_RE.match(group)
    words = (m.group(1) if m else group).split("_")
    # short all-caps words are acronyms, VFX shouldn't come out as Vfx
    return "".join(w if w.isupper() and len(w) <= 3 else w.title() for w in words if w)


def asset_name(maya_name: str) -> str:
    """the name an engine should give this asset. namespaces and DAG
    parents go, and anything Unreal won't take in an object name becomes _"""
    short = maya_name.rsplit("|", 1)[-1].rsplit(":", 1)[-1]
    return re.sub(r"_+", "_", re.sub(r"[^A-Za-z0-9_]", "_", short)).strip("_") or "Unnamed"


_CATEGORY_PREFIX_RE = re.compile(r"^(?:ch|pr|env|fx|lt|sm|sk)_", re.IGNORECASE)


def unreal_name(name: str, kind: str) -> str:
    """Pr_medium_rock_02 -> SM_MediumRock_02. the folder already says Props,
    so the Nexus category prefix gives way to Unreal's asset type prefix,
    and trailing numbers stay split off the way UE style guides keep them"""
    body = _CATEGORY_PREFIX_RE.sub("", name) or name
    parts = [p for p in body.split("_") if p]
    tail = []
    while parts and parts[-1].isdigit():
        tail.insert(0, parts.pop())
    stem = "".join(p[:1].upper() + p[1:] for p in parts) or "_".join(tail) or "Asset"
    prefix = "SK" if kind == "skeletal" else "SM"
    return "_".join([f"{prefix}_{stem}"] + (tail if parts else []))


def pivot_offset(bounds: list, up_axis: str) -> Optional[tuple[float, float, float]]:
    """the Unreal-space translation that puts a frozen mesh's pivot at its
    bottom center instead of back at the Maya world origin. Unreal reads a
    Y-up FBX as (x, z, y), checked against a real 5.9 import. Z-up scenes
    return None and keep Maya's pivot, since that mapping isn't verified yet"""
    if not bounds or len(bounds) != 6 or up_axis.lower() != "y":
        return None
    x0, y0, z0, x1, _, z1 = bounds
    return (-(x0 + x1) / 2.0, -(z0 + z1) / 2.0, -y0)


def scale_warning(bounds: list, category: str) -> Optional[str]:
    """catches the classic units mix-up (a character modeled in meters in a cm
    scene comes into Unreal 1.8 cm tall) before someone drags it into a level"""
    if not bounds or len(bounds) != 6:
        return None
    biggest = max(bounds[3] - bounds[0], bounds[4] - bounds[1], bounds[5] - bounds[2])
    if category.lower() == "characters" and biggest < 30:
        return f"only {biggest:.2f} cm tall for a character, check the Maya scene units"
    if biggest < 1:
        return f"only {biggest:.2f} cm across, check the Maya scene units"
    if biggest > 100000:
        return f"{biggest / 100:.0f} m across, check the Maya scene units"
    return None


def is_legal_asset_name(name: str) -> bool:
    return bool(_LEGAL_NAME_RE.match(name or ""))


def onedrive_root(path: str) -> Optional[str]:
    """the OneDrive folder this path lives under, or None. checks the env
    vars OneDrive sets first, then falls back to a path component named
    OneDrive* since a business account can live outside the env vars"""
    norm = os.path.normcase(os.path.abspath(path))
    for var in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial"):
        root = os.environ.get(var)
        if root and (norm + os.sep).startswith(os.path.normcase(os.path.abspath(root)) + os.sep):
            return root
    parts = os.path.abspath(path).split(os.sep)
    for i, part in enumerate(parts):
        if part.lower().startswith("onedrive"):
            return os.sep.join(parts[: i + 1])
    return None


def too_long(path: str) -> int:
    """how many characters over the Windows limit, 0 if it fits"""
    return max(0, len(os.path.abspath(path)) - WIN_MAX_PATH)


def inside(root: str, rel: str) -> Optional[str]:
    """resolves rel under root and returns the full path, or None if rel is
    absolute, has a drive, or climbs out with .. (symlinks included, since
    realpath follows them)"""
    if not rel or os.path.isabs(rel) or _DRIVE_RE.match(rel) or rel.startswith(("/", "\\")):
        return None
    root_real = os.path.realpath(root)
    full = os.path.realpath(os.path.join(root_real, rel))
    if os.path.commonpath([root_real, full]) != root_real or full == root_real:
        return None
    return full


def sha256(path: str, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(chunk), b""):
            h.update(block)
    return h.hexdigest()


def handoff_path() -> str:
    """where Export leaves a pointer to its latest folder, so an engine-side
    importer can offer "import latest" without anyone hunting for a path.
    LOCALAPPDATA on Windows since it never roams through OneDrive"""
    base = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), ".local", "share")
    return os.path.join(base, "NexusSorter", "last_export.json")


def write_handoff(folder: str) -> None:
    path = handoff_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"folder": os.path.abspath(folder),
                   "written": datetime.datetime.now().isoformat(timespec="seconds")}, f)
    os.replace(tmp, path)


def read_handoff() -> tuple[Optional[str], Optional[str]]:
    """(folder, problem). the pointer is just a hint, so a folder that's been
    moved or deleted since gets a plain explanation instead of a crash"""
    try:
        with open(handoff_path(), "r", encoding="utf-8-sig") as f:
            folder = json.load(f).get("folder")
    except OSError:
        return None, "No Nexus export yet on this PC. Hit Export for Engine in Maya first."
    except (ValueError, AttributeError):
        return None, "The last-export pointer is unreadable. Export again from Maya."
    if not isinstance(folder, str) or not os.path.isfile(os.path.join(folder, MANIFEST_NAME)):
        return None, f"The last export ({folder}) isn't there anymore. Export again or pick a folder."
    return folder, None


def new_manifest(scene: str, maya_version: str, units: str, up_axis: str, unsaved: bool) -> dict[str, Any]:
    return {
        "schema": SCHEMA_VERSION,
        "tool": "Nexus Sorter",
        "created": datetime.datetime.now().isoformat(timespec="seconds"),
        "source": {"scene": scene, "maya": maya_version, "units": units, "up_axis": up_axis,
                   "unsaved_changes": unsaved},
        "assets": [],
        "not_exported": [],
    }


def write_manifest(export_root: str, manifest: dict[str, Any]) -> str:
    """temp file then os.replace, so an importer can never catch half a json"""
    path = os.path.join(export_root, MANIFEST_NAME)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2, ensure_ascii=False)
    os.replace(tmp, path)
    return path


def load_manifest(path: str) -> tuple[Optional[dict[str, Any]], list[str]]:
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            data = json.load(f)
    except OSError as e:
        return None, [f"couldn't read {path}: {e.strerror or e}"]
    except ValueError as e:
        return None, [f"{os.path.basename(path)} isn't valid JSON ({e})"]
    if not isinstance(data, dict):
        return None, ["the manifest has to be a JSON object at the top level"]
    schema = data.get("schema")
    if schema != SCHEMA_VERSION:
        return None, [f"manifest schema {schema!r}, this importer reads schema {SCHEMA_VERSION}. "
                      "export again from the same Nexus version as the importer"]
    if not isinstance(data.get("assets"), list):
        return None, ["the manifest has no asset list"]
    return data, []


def validate(manifest: dict[str, Any], export_root: str, check_hashes: bool = True) -> dict[str, list]:
    """splits the manifest into what's safe to import and what isn't, with a
    reason a human can act on for every rejection. never raises on bad
    entries, one broken line shouldn't hide the 120 good ones"""
    ok, rejected = [], []
    seen: dict[tuple[str, str], list[dict]] = {}

    for i, raw in enumerate(manifest.get("assets", [])):
        label = raw.get("name") if isinstance(raw, dict) else None
        label = label if isinstance(label, str) else f"entry #{i}"

        def reject(why: str) -> None:
            rejected.append({"name": label, "reason": why})

        if not isinstance(raw, dict):
            reject("not an object")
            continue
        name, cat, kind, rel = raw.get("name"), raw.get("category"), raw.get("kind"), raw.get("file")
        if not is_legal_asset_name(name):
            reject(f"{name!r} isn't a legal Unreal asset name")
            continue
        if not is_legal_asset_name(cat):
            reject(f"category {cat!r} isn't a legal folder name")
            continue
        if kind not in KINDS:
            reject(f"unknown kind {kind!r}")
            continue
        full = inside(export_root, rel) if isinstance(rel, str) else None
        if full is None:
            reject(f"file path {rel!r} points outside the export folder")
            continue
        if not os.path.isfile(full):
            reject(f"{rel} is missing from the export folder")
            continue
        if too_long(full):
            reject(f"{full} is {too_long(full)} characters over the Windows path limit")
            continue
        if check_hashes and raw.get("sha256") and sha256(full) != raw["sha256"]:
            reject(f"{rel} changed after it was exported (hash mismatch)")
            continue
        entry = dict(raw, path=full)
        seen.setdefault((cat.lower(), name.lower()), []).append(entry)

    # two Maya nodes that boil down to the same Unreal name. picking one would
    # be a guess, so both go to a human
    for group in seen.values():
        if len(group) == 1:
            ok.append(group[0])
            continue
        sources = ", ".join(e.get("source", e["name"]) for e in group)
        for e in group:
            rejected.append({"name": e["name"], "reason": f"name clash in {e['category']} between {sources}"})

    return {"ok": ok, "rejected": rejected}
