"""
Export: sorted scene -> one FBX per asset + nexus_manifest.json.

split in two on purpose. collect() is the only part that talks to Maya and
it only ever reads. run_export() takes plain dicts plus a write_fbx callable,
so the folder/partial/cleanup logic is testable without Maya and can't
accidentally grow a scene edit.
"""
from __future__ import annotations

import datetime
import os
import re
import shutil
from typing import Any, Callable, Optional

from . import manifest as mf

MIN_FREE_BYTES = 200 * 1024 * 1024
_GROUP_RE = re.compile(r"^GRP_\d+_")

ProgressFn = Callable[[int, int, str], bool]


class ExportError(RuntimeError):
    pass


def collect() -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    """every direct child of a GRP_ root is one asset. read-only, the scene
    is never touched here"""
    import maya.cmds as cmds

    from .categorization import CategorizationEngine

    assets, skipped = [], []
    roots = [r for r in cmds.ls(assemblies=True, long=True) or [] if _GROUP_RE.match(r.lstrip("|"))]
    for root in roots:
        group = root.lstrip("|")
        for node in cmds.listRelatives(root, children=True, type="transform", fullPath=True) or []:
            why = _not_exportable(cmds, node)
            if why:
                skipped.append({"source": node, "why": why[0], "reason": why[1]})
                continue
            meshes = _live_meshes(cmds, node)
            skinned = any(cmds.ls(cmds.listHistory(m, pruneDagObjects=True) or [], type="skinCluster") for m in meshes)
            instanced = any(len(cmds.listRelatives(m, allParents=True) or []) > 1 for m in meshes)
            assets.append({
                "node": node,
                "group": group,
                "kind": "skeletal" if skinned else "static",
                "frozen": CategorizationEngine.check_frozen_transforms(node),
                "triangles": int(cmds.polyEvaluate(meshes, triangle=True) or 0),
                "bounds": [round(v, 4) for v in cmds.exactWorldBoundingBox(node)],
                "instanced": instanced,
            })
    return assets, skipped


def _live_meshes(cmds, node: str) -> list[str]:
    shapes = cmds.listRelatives(node, allDescendents=True, type="mesh", fullPath=True) or []
    return [s for s in shapes if not cmds.getAttr(s + ".intermediateObject")]


def _not_exportable(cmds, node: str) -> Optional[tuple[str, str]]:
    """(short label for the summary line, the full reason for the manifest)"""
    if cmds.referenceQuery(node, isNodeReferenced=True):
        return "referenced", "referenced, export it from its source file"
    if (cmds.lockNode(node, q=True, lock=True) or [False])[0]:
        return "locked", "locked node"
    if not _live_meshes(cmds, node):
        return "no geometry", "no geometry (lights, cameras and empty groups don't export)"
    return None


def scene_info() -> dict[str, Any]:
    import maya.cmds as cmds

    path = cmds.file(q=True, sceneName=True) or ""
    return {
        "scene": path or "untitled",
        "maya": cmds.about(version=True),
        "units": cmds.currentUnit(q=True, linear=True),
        "up_axis": cmds.upAxis(q=True, axis=True),
        "unsaved": bool(cmds.file(q=True, modified=True)),
    }


def preflight(root: str) -> tuple[list[str], list[str]]:
    """(blockers, warnings). blockers stop the export before a single byte is
    written, warnings are the user's call"""
    blockers, warnings = [], []
    if not root or not os.path.isdir(root):
        return [f"{root or 'No folder'} doesn't exist."], warnings
    probe = os.path.join(root, ".nexus_write_test")
    try:
        with open(probe, "w") as f:
            f.write("ok")
        os.remove(probe)
    except OSError as e:
        blockers.append(f"Can't write to {root} ({e.strerror or e}). Pick a folder you own.")
    try:
        free = shutil.disk_usage(root).free
        if free < MIN_FREE_BYTES:
            blockers.append(f"Only {free // (1024 * 1024)} MB free on that drive, need at least "
                            f"{MIN_FREE_BYTES // (1024 * 1024)} MB.")
    except OSError:
        warnings.append("Couldn't check free disk space on that drive.")
    od = mf.onedrive_root(root)
    if od:
        warnings.append(f"That folder syncs to OneDrive ({od}). Files can be locked mid-sync or left "
                        "cloud-only, which breaks the Unreal import. A local folder is safer.")
    return blockers, warnings


def left_out_summary(not_exported: list[dict[str, str]]) -> str:
    """"2 left out (no geometry)" instead of a generic list of every reason that could happen"""
    if not not_exported:
        return ""
    counts: dict[str, int] = {}
    for item in not_exported:
        why = item.get("why", "see manifest")
        counts[why] = counts.get(why, 0) + 1
    parts = [why if len(counts) == 1 else f"{n} {why}" for why, n in counts.items()]
    return f"{len(not_exported)} left out ({', '.join(parts)})"


def export_folder_name(scene: str, now: Optional[datetime.datetime] = None) -> str:
    stem = os.path.splitext(os.path.basename(scene))[0] if scene and scene != "untitled" else "untitled"
    return f"NexusExport_{mf.asset_name(stem)}_{(now or datetime.datetime.now()):%Y%m%d_%H%M%S}"


def run_export(
    root: str,
    assets: list[dict[str, Any]],
    skipped: list[dict[str, str]],
    info: dict[str, Any],
    write_fbx: Callable[[str, str, str], None],
    progress: Optional[ProgressFn] = None,
    now: Optional[datetime.datetime] = None,
) -> dict[str, Any]:
    """writes into a hidden .partial folder and only renames it into place
    once every file and the manifest are done. any failure or cancel deletes
    the partial folder, so a NexusExport_ folder on disk is always complete"""
    name = export_folder_name(info.get("scene", ""), now)
    final = os.path.join(root, name)
    n = 2
    while os.path.exists(final):
        final = os.path.join(root, f"{name}_{n}")
        n += 1
    tmp = os.path.join(root, f".{os.path.basename(final)}.partial")
    if os.path.exists(tmp):
        raise ExportError(f"A leftover {tmp} is in the way. Delete it and export again.")

    m = mf.new_manifest(info.get("scene", "untitled"), info.get("maya", ""), info.get("units", ""),
                        info.get("up_axis", ""), bool(info.get("unsaved")))
    m["not_exported"] = list(skipped)
    os.makedirs(tmp)
    try:
        used: set[str] = set()
        for i, a in enumerate(assets):
            asset = mf.asset_name(a["node"])
            category = mf.category_folder(a["group"])
            rel = _unique_rel(category, asset, used)
            path = os.path.join(tmp, *rel.split("/"))
            if progress and progress(i, len(assets), asset) is False:
                raise ExportError("Export cancelled, nothing was written.")
            if mf.too_long(path):
                m["not_exported"].append({"source": a["node"], "why": "path too long", "reason": (
                    f"path would be {mf.too_long(path)} characters over the Windows limit, "
                    "export to a shorter folder")})
                continue
            os.makedirs(os.path.dirname(path), exist_ok=True)
            write_fbx(a["node"], path, a["kind"])
            if not os.path.isfile(path):
                raise ExportError(f"Maya's FBX exporter didn't write {asset}. Check the script editor.")
            m["assets"].append({
                "name": asset, "category": category, "kind": a["kind"], "file": rel,
                "source": a["node"], "sha256": mf.sha256(path), "frozen": a.get("frozen"),
                "triangles": a.get("triangles"), "bounds": a.get("bounds"),
                "instanced": a.get("instanced", False),
            })
        if progress:
            progress(len(assets), len(assets), "manifest")
        mf.write_manifest(tmp, m)
        os.replace(tmp, final)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise

    final = os.path.normpath(final)
    plan = mf.validate(m, final)
    return {"folder": final, "manifest": m, "clashes": plan["rejected"]}


def _unique_rel(category: str, asset: str, used: set[str]) -> str:
    """file names stay unique even when two nodes share an asset name. the
    manifest still carries the shared name, so the importer flags the clash
    instead of the exporter quietly picking a winner"""
    rel, n = f"{category}/{asset}.fbx", 2
    while rel.lower() in used:
        rel = f"{category}/{asset}_{n}.fbx"
        n += 1
    used.add(rel.lower())
    return rel


def write_fbx(node: str, path: str, kind: str) -> None:
    """FBX settings are global in Maya, so every export resets them first
    instead of inheriting whatever the artist's last manual export left"""
    import maya.cmds as cmds
    import maya.mel as mel

    if not cmds.pluginInfo("fbxmaya", q=True, loaded=True):
        cmds.loadPlugin("fbxmaya", quiet=True)
    skeletal = "true" if kind == "skeletal" else "false"
    for cmd in (
        "FBXResetExport",
        # one log file line per asset buries the script editor on a 100+ asset export
        "FBXExportGenerateLog -v false",
        "FBXExportInAscii -v false",
        "FBXExportConvertUnitString cm",
        "FBXExportSmoothingGroups -v true",
        "FBXExportSmoothMesh -v false",
        "FBXExportTriangulate -v false",
        f"FBXExportSkins -v {skeletal}",
        "FBXExportShapes -v true",
        "FBXExportBakeComplexAnimation -v false",
        "FBXExportAnimationOnly -v false",
        "FBXExportCameras -v false",
        "FBXExportLights -v false",
        "FBXExportConstraints -v false",
        # off, or a mesh drags in every node wired into it and the FBX
        # quietly fills up with stuff that isn't the asset
        "FBXExportInputConnections -v false",
        "FBXExportEmbeddedTextures -v false",
        "FBXExportIncludeChildren -v true",
    ):
        mel.eval(cmd)
    cmds.select(node, replace=True)
    mel.eval('FBXExport -f "{}" -s'.format(path.replace("\\", "/")))


def export_scene(root: str, progress: Optional[ProgressFn] = None) -> dict[str, Any]:
    """the Maya entry point. selection is the only state touched and it goes
    back exactly how it was, even when the export blows up"""
    import maya.cmds as cmds

    selection = cmds.ls(selection=True, long=True) or []
    try:
        assets, skipped = collect()
        if not assets:
            raise ExportError("Nothing sorted to export yet. Run Analyze and Commit first.")
        result = run_export(root, assets, skipped, scene_info(), write_fbx, progress)
        try:
            mf.write_handoff(result["folder"])
        except OSError:
            # the export itself is done and fine, the pointer is only a shortcut
            pass
        return result
    finally:
        live = [s for s in selection if cmds.objExists(s)]
        if live:
            cmds.select(live, replace=True)
        else:
            cmds.select(clear=True)
