"""
Nexus Sorter -> Unreal. runs inside the Unreal Editor (UE 5.x):

    py "C:/path/to/NexusSorter/unreal/nexus_unreal_import.py"

from the Output Log's Cmd box. it asks for a NexusExport_ folder, shows the
full plan, and only imports once you say yes. or call run() yourself.

it only ever adds. nothing outside the target folder (/Game/Nexus by
default) is created, and nothing that already exists gets touched, so
deleting that one folder puts the project back exactly how it was.
"""
from __future__ import annotations

import datetime
import importlib.util
import json
import os
import re
import sys

import unreal

DEFAULT_ROOT = "/Game/Nexus"
_HERE = os.path.dirname(os.path.abspath(__file__))


def _load_manifest_module():
    # same manifest.py the Maya side writes with, loaded by path so the
    # nexus_sorter package (and the maya imports in its __init__) never load
    for path in (os.path.join(_HERE, os.pardir, "nexus_sorter", "manifest.py"), os.path.join(_HERE, "manifest.py")):
        if os.path.isfile(path):
            spec = importlib.util.spec_from_file_location("nexus_manifest", path)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            return module
    raise RuntimeError("manifest.py not found. Keep this script inside the NexusSorter folder, "
                       "or copy nexus_sorter/manifest.py next to it.")


mf = _load_manifest_module()


def engine_version() -> tuple[int, int]:
    m = re.match(r"(\d+)\.(\d+)", unreal.SystemLibrary.get_engine_version())
    return (int(m.group(1)), int(m.group(2))) if m else (0, 0)


def uses_interchange() -> bool:
    """5.5+ routes FBX through Interchange by default, older 5.x (or a project
    with the feature flag off) still uses the classic FbxFactory. asking the
    engine beats guessing from the version number"""
    if not hasattr(unreal, "InterchangeGenericAssetsPipeline"):
        return False
    try:
        return unreal.SystemLibrary.get_console_variable_bool_value("Interchange.FeatureFlags.Import.FBX")
    except Exception:
        return engine_version() >= (5, 5)


def environment_problems(export_folder: str, root: str) -> tuple[list[str], list[str]]:
    """(blockers, warnings) before anything is planned"""
    blockers, warnings = [], []
    major, minor = engine_version()
    if major < 5:
        blockers.append(f"This is Unreal {major}.{minor}. The Nexus importer needs Unreal 5.0 or newer, "
                        "since UE4's Python API is missing pieces it relies on.")
    if not root.startswith("/Game/") or ".." in root or not mf.is_legal_asset_name(root.replace("/", "_").strip("_")):
        blockers.append(f"{root} isn't a usable content folder. Use something like /Game/Nexus.")
    project_dir = unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_dir())
    for label, path in (("export folder", export_folder), ("Unreal project", project_dir)):
        od = mf.onedrive_root(path)
        if od:
            warnings.append(f"The {label} is inside OneDrive ({od}). Cloud-only or mid-sync files can fail "
                            "to import, a local folder is safer.")
    return blockers, warnings


def plan(export_folder: str, root: str = DEFAULT_ROOT, ue_naming: bool = True) -> dict:
    """everything the import would do, computed without changing a thing"""
    blockers, warnings = environment_problems(export_folder, root)
    out = {"folder": export_folder, "root": root, "blockers": blockers, "warnings": warnings,
           "import": [], "exists": [], "rejected": [], "not_exported": [], "scale": [], "source": {}}
    if blockers:
        return out
    data, problems = mf.load_manifest(os.path.join(export_folder, mf.MANIFEST_NAME))
    if problems:
        out["blockers"] += problems
        return out
    checked = mf.validate(data, export_folder)
    out["rejected"] = checked["rejected"]
    out["not_exported"] = data.get("not_exported", [])
    out["source"] = data.get("source", {})

    content_dir = unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_content_dir())
    claimed = {}
    for entry in checked["ok"]:
        name = mf.unreal_name(entry["name"], entry["kind"]) if ue_naming else entry["name"]
        dest = f"{root}/{entry['category']}"
        asset_path = f"{dest}/{name}"
        key = asset_path.lower()
        if key in claimed:
            # unique in the manifest, but UE naming folded two into one name.
            # same rule as everywhere else, flag both, pick neither
            out["rejected"].append({"name": entry["name"], "reason": f"would become {name}, same as {claimed[key]['name']}"})
            out["import"] = [e for e in out["import"] if e["asset_path"].lower() != key]
            out["rejected"].append({"name": claimed[key]["name"], "reason": f"would become {name}, same as {entry['name']}"})
            continue
        if unreal.EditorAssetLibrary.does_asset_exist(asset_path):
            out["exists"].append({"name": name, "asset_path": asset_path})
            continue
        on_disk = os.path.join(content_dir, *asset_path[len("/Game/"):].split("/")) + ".uasset"
        if mf.too_long(on_disk):
            out["rejected"].append({"name": entry["name"], "reason": (
                f"{on_disk} would be {mf.too_long(on_disk)} characters over the Windows path limit")})
            continue
        # skeletal meshes keep their authored root, moving the mesh off its
        # skeleton's origin would break every animation made for it later
        offset = None if entry["kind"] == "skeletal" else mf.pivot_offset(entry.get("bounds"), out["source"].get("up_axis", ""))
        scale = mf.scale_warning(entry.get("bounds"), entry["category"])
        if scale:
            out["scale"].append({"name": name, "reason": scale})
        item = dict(entry, unreal_name=name, dest=dest, asset_path=asset_path, offset=offset)
        claimed[key] = item
        out["import"].append(item)
    return out


def describe(p: dict) -> str:
    lines = []
    if p["blockers"]:
        lines += ["Can't import:"] + [f"  - {b}" for b in p["blockers"]]
        return "\n".join(lines)
    by_cat = {}
    for e in p["import"]:
        by_cat.setdefault(e["dest"], []).append(e)
    if p["import"]:
        lines.append(f"Import {len(p['import'])} asset(s) from {os.path.basename(p['folder'])}:")
    else:
        lines.append(f"Nothing new to import from {os.path.basename(p['folder'])}.")
    for dest in sorted(by_cat):
        kinds = sorted({e["kind"] for e in by_cat[dest]})
        lines.append(f"  {dest}  ({len(by_cat[dest])}, {' + '.join(kinds)})")
    if p["exists"]:
        lines.append(f"\nSkip {len(p['exists'])} already in the project (never overwritten):")
        lines += [f"  - {e['asset_path']}" for e in p["exists"][:8]]
        lines += [f"  ...and {len(p['exists']) - 8} more"] if len(p["exists"]) > 8 else []
    if p["rejected"]:
        lines.append(f"\nNeeds a human ({len(p['rejected'])}):")
        lines += [f"  - {r['name']}: {r['reason']}" for r in p["rejected"][:8]]
        lines += [f"  ...and {len(p['rejected']) - 8} more"] if len(p["rejected"]) > 8 else []
    if p["scale"]:
        lines.append(f"\nImports fine, but check the scale ({len(p['scale'])}):")
        lines += [f"  - {r['name']}: {r['reason']}" for r in p["scale"][:8]]
    if p["not_exported"]:
        lines.append(f"\nLeft out on the Maya side: {len(p['not_exported'])} (lights, referenced, etc, see the manifest)")
    if p["import"] and str(p["source"].get("up_axis", "")).lower() != "y":
        lines.append("\nThis scene is Z-up, so pivots stay where Maya had them.")
    if p["warnings"]:
        lines += ["\nHeads up:"] + [f"  - {w}" for w in p["warnings"]]
    return "\n".join(lines)


def _interchange_pipeline(entry: dict):
    pipe = unreal.InterchangeGenericAssetsPipeline()
    skeletal = entry["kind"] == "skeletal"
    # every asset gets its own folder by category already, Interchange's
    # StaticMeshes/ and SkeletalMeshes/ sub-folders would just nest it again
    pipe.set_editor_property("asset_type_sub_folders", False)
    common = pipe.get_editor_property("common_meshes_properties")
    common.set_editor_property("force_all_mesh_as_type", unreal.InterchangeForceMeshType.IFMT_SKELETAL_MESH
                               if skeletal else unreal.InterchangeForceMeshType.IFMT_STATIC_MESH)
    # Maya's lambert1 and friends would land as one junk material per asset,
    # the project's real materials are the artist's call
    materials = pipe.get_editor_property("material_pipeline")
    materials.set_editor_property("import_materials", False)
    materials.get_editor_property("texture_pipeline").set_editor_property("import_textures", False)
    pipe.get_editor_property("animation_pipeline").set_editor_property("import_animations", False)
    if entry.get("offset"):
        pipe.set_editor_property("import_offset_translation", unreal.Vector(*entry["offset"]))
    return pipe


def _classic_options(entry: dict):
    """pre-Interchange 5.x path, same settings through the old FbxImportUI"""
    ui = unreal.FbxImportUI()
    skeletal = entry["kind"] == "skeletal"
    ui.set_editor_property("import_mesh", True)
    ui.set_editor_property("import_as_skeletal", skeletal)
    ui.set_editor_property("mesh_type_to_import",
                           unreal.FBXImportType.FBXIT_SKELETAL_MESH if skeletal else unreal.FBXImportType.FBXIT_STATIC_MESH)
    ui.set_editor_property("automated_import_should_detect_type", False)
    ui.set_editor_property("import_animations", False)
    ui.set_editor_property("import_materials", False)
    ui.set_editor_property("import_textures", False)
    if not skeletal:
        data = ui.get_editor_property("static_mesh_import_data")
        data.set_editor_property("combine_meshes", True)
        if entry.get("offset"):
            data.set_editor_property("import_translation", unreal.Vector(*entry["offset"]))
    return ui


def _import_one(entry: dict, interchange: bool) -> list:
    if interchange:
        pipe = _interchange_pipeline(entry)
        params = unreal.ImportAssetParameters()
        params.set_editor_property("is_automated", True)
        params.set_editor_property("replace_existing", False)
        params.set_editor_property("destination_name", entry["unreal_name"])
        # held by path, so pipe has to stay alive until import_asset returns,
        # which it does since the scripted import is synchronous
        params.set_editor_property("override_pipelines", [unreal.SoftObjectPath(pipe.get_path_name())])
        source = unreal.InterchangeManager.create_source_data(entry["path"])
        return list(unreal.InterchangeManager.get_interchange_manager_scripted().import_asset(entry["dest"], source, params) or [])
    task = unreal.AssetImportTask()
    for key, value in (("filename", entry["path"]), ("destination_path", entry["dest"]),
                       ("destination_name", entry["unreal_name"]), ("automated", True),
                       ("replace_existing", False), ("save", False), ("options", _classic_options(entry))):
        task.set_editor_property(key, value)
    unreal.AssetToolsHelpers.get_asset_tools().import_asset_tasks([task])
    return list(task.get_editor_property("imported_object_paths") or [])


def import_plan(p: dict) -> dict:
    interchange = uses_interchange()
    done, failed = [], []
    with unreal.ScopedSlowTask(len(p["import"]), "Importing Nexus assets") as slow:
        slow.make_dialog(True)
        for entry in p["import"]:
            if slow.should_cancel():
                break
            slow.enter_progress_frame(1, f"Importing {entry['unreal_name']}")
            try:
                _import_one(entry, interchange)
            except Exception as err:
                failed.append({"name": entry["unreal_name"], "reason": str(err)})
                continue
            asset = unreal.EditorAssetLibrary.load_asset(entry["asset_path"])
            if asset is None:
                failed.append({"name": entry["unreal_name"], "reason": "Unreal didn't create it, see the Output Log"})
                continue
            # where it came from rides along on the asset itself, so anyone can
            # trace an Unreal mesh back to its Maya node later
            for key, value in (("NexusSource", entry.get("source", "")), ("NexusExport", os.path.basename(p["folder"])),
                               ("NexusManifestName", entry["name"])):
                unreal.EditorAssetLibrary.set_metadata_tag(asset, key, str(value))
            unreal.EditorAssetLibrary.save_loaded_asset(asset, only_if_is_dirty=False)
            done.append(entry["asset_path"])
    report = {"when": datetime.datetime.now().isoformat(timespec="seconds"), "engine": unreal.SystemLibrary.get_engine_version(),
              "pipeline": "interchange" if interchange else "fbx", "folder": p["folder"], "imported": done, "failed": failed,
              "skipped_existing": p["exists"], "rejected": p["rejected"], "cancelled": len(done) + len(failed) < len(p["import"])}
    _write_report(report)
    return report


def _write_report(report: dict) -> None:
    folder = os.path.join(unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_saved_dir()), "NexusImport")
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, f"import_{datetime.datetime.now():%Y%m%d_%H%M%S}.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)
    unreal.log(f"Nexus import report: {path}")


def _ask_folder() -> str:
    """the native Windows folder picker through ctypes. Unreal's Python ships
    without Qt or a folder dialog, and tkinter isn't guaranteed either"""
    if os.name != "nt":
        return ""
    import ctypes
    from ctypes import wintypes

    class BROWSEINFO(ctypes.Structure):
        _fields_ = [("hwndOwner", wintypes.HWND), ("pidlRoot", ctypes.c_void_p), ("pszDisplayName", wintypes.LPWSTR),
                    ("lpszTitle", wintypes.LPCWSTR), ("ulFlags", wintypes.UINT), ("lpfn", ctypes.c_void_p),
                    ("lParam", wintypes.LPARAM), ("iImage", ctypes.c_int)]

    shell32, ole32 = ctypes.windll.shell32, ctypes.windll.ole32
    shell32.SHBrowseForFolderW.restype = ctypes.c_void_p
    shell32.SHGetPathFromIDListW.argtypes = [ctypes.c_void_p, wintypes.LPWSTR]
    ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]
    name = ctypes.create_unicode_buffer(260)
    # 0x41 = only real folders + the resizable new-style dialog
    info = BROWSEINFO(None, None, name, "Pick a NexusExport_ folder", 0x41, None, 0, 0)
    pidl = shell32.SHBrowseForFolderW(ctypes.byref(info))
    if not pidl:
        return ""
    path = ctypes.create_unicode_buffer(32768)
    ok = shell32.SHGetPathFromIDListW(pidl, path)
    ole32.CoTaskMemFree(pidl)
    return path.value if ok else ""


def run(export_folder: str = "", root: str = DEFAULT_ROOT, dry_run: bool = False, confirm: bool = True) -> dict:
    export_folder = export_folder or _ask_folder()
    if not export_folder:
        unreal.log_warning("Nexus import: no folder picked, nothing done.")
        return {}
    p = plan(os.path.abspath(export_folder), root)
    text = describe(p)
    unreal.log(text)
    if p["blockers"] or not p["import"] or dry_run:
        if confirm:
            unreal.EditorDialog.show_message("Nexus import", text, unreal.AppMsgType.OK)
        return p
    if confirm:
        answer = unreal.EditorDialog.show_message("Nexus import", text + "\n\nImport now?", unreal.AppMsgType.YES_NO)
        if answer != unreal.AppReturnType.YES:
            unreal.log("Nexus import cancelled, nothing changed.")
            return p
    report = import_plan(p)
    unreal.log(f"Nexus import: {len(report['imported'])} imported, {len(report['failed'])} failed.")
    return report


def import_latest() -> dict:
    """the menu's main entry: whatever Maya exported last, preview first as always"""
    folder, problem = mf.read_handoff()
    if problem:
        unreal.EditorDialog.show_message("Nexus import", problem, unreal.AppMsgType.OK)
        return {}
    return run(folder)


if __name__ == "__main__":
    # py "nexus_unreal_import.py" "C:/exports/NexusExport_..." skips the folder picker
    run(sys.argv[1] if len(sys.argv) > 1 else "")
