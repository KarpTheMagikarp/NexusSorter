"""
the manifest is the only thing an engine importer trusts, so this is where
the path-escape, bad-name and clash cases get pinned down. pure python, no
maya stubs needed since manifest.py never imports either app.
"""
import json
import os

import pytest

from nexus_sorter import manifest as mf


def _export(tmp_path, assets, files=None):
    root = tmp_path / "NexusExport_demo"
    root.mkdir()
    for rel, data in (files or {}).items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
    m = mf.new_manifest("demo.mb", "2027", "cm", "y", unsaved=False)
    m["assets"] = assets
    mf.write_manifest(str(root), m)
    return root, m


def _asset(name="SM_Cart", cat="Props", rel="Props/SM_Cart.fbx", kind="static", **extra):
    extra.setdefault("source", f"|GRP_02_PROPS|{name}")
    return dict(name=name, category=cat, kind=kind, file=rel, **extra)


@pytest.mark.parametrize("group, folder", [
    ("GRP_01_CHARACTERS", "Characters"),
    ("GRP_05_LIGHTING", "Lighting"),
    ("GRP_04_VFX", "VFX"),
    ("GRP_06_UI_ICONS", "UIIcons"),
    ("Custom_Stuff", "CustomStuff"),
])
def test_category_folder(group, folder):
    assert mf.category_folder(group) == folder


@pytest.mark.parametrize("maya, unreal", [
    ("cloud:Mesh", "Mesh"),
    ("|GRP_02_PROPS|SM_Cart", "SM_Cart"),
    ("a:b:SM_Rock 01", "SM_Rock_01"),
    ("caf\u00e9_table", "caf_table"),
    (":::", "Unnamed"),
])
def test_asset_name_strips_namespace_and_illegal_chars(maya, unreal):
    assert mf.asset_name(maya) == unreal
    assert mf.is_legal_asset_name(mf.asset_name(maya))


def test_good_manifest_round_trips(tmp_path):
    root, _ = _export(tmp_path, [_asset()], {"Props/SM_Cart.fbx": b"fbx"})
    data, problems = mf.load_manifest(str(root / mf.MANIFEST_NAME))
    assert problems == []
    plan = mf.validate(data, str(root))
    assert [a["name"] for a in plan["ok"]] == ["SM_Cart"]
    assert plan["rejected"] == []


def test_write_is_atomic_no_tmp_left(tmp_path):
    root, _ = _export(tmp_path, [])
    assert sorted(os.listdir(root)) == [mf.MANIFEST_NAME]


@pytest.mark.parametrize("rel", [
    "../outside.fbx",
    "Props/../../outside.fbx",
    "/etc/passwd",
    "\\\\server\\share\\x.fbx",
    "C:/Windows/x.fbx",
    "",
    ".",
])
def test_paths_that_escape_the_export_are_rejected(tmp_path, rel):
    (tmp_path / "outside.fbx").write_bytes(b"x")
    root, m = _export(tmp_path, [_asset(rel=rel)])
    plan = mf.validate(m, str(root))
    assert plan["ok"] == []
    assert "outside the export folder" in plan["rejected"][0]["reason"]


@pytest.mark.skipif(not hasattr(os, "symlink") or os.name == "nt", reason="symlinks need admin on windows")
def test_symlink_out_of_the_export_is_rejected(tmp_path):
    (tmp_path / "secret.fbx").write_bytes(b"x")
    root, m = _export(tmp_path, [_asset(rel="Props/SM_Cart.fbx")])
    (root / "Props").mkdir()
    os.symlink(tmp_path / "secret.fbx", root / "Props" / "SM_Cart.fbx")
    assert "outside the export folder" in mf.validate(m, str(root))["rejected"][0]["reason"]


@pytest.mark.parametrize("bad", [
    dict(name="SM Cart"),
    dict(name="../SM_Cart"),
    dict(name=None),
    dict(cat="Props/Sub"),
    dict(kind="animation"),
])
def test_bad_fields_are_rejected_with_a_reason(tmp_path, bad):
    entry = _asset()
    entry.update({"category" if k == "cat" else k: v for k, v in bad.items()})
    root, m = _export(tmp_path, [entry], {"Props/SM_Cart.fbx": b"fbx"})
    plan = mf.validate(m, str(root))
    assert plan["ok"] == [] and plan["rejected"][0]["reason"]


def test_missing_file_is_rejected(tmp_path):
    root, m = _export(tmp_path, [_asset()])
    assert "missing" in mf.validate(m, str(root))["rejected"][0]["reason"]


def test_hash_mismatch_is_rejected(tmp_path):
    root, m = _export(tmp_path, [_asset(sha256="0" * 64)], {"Props/SM_Cart.fbx": b"fbx"})
    assert "hash mismatch" in mf.validate(m, str(root))["rejected"][0]["reason"]


def test_matching_hash_passes(tmp_path):
    root, m = _export(tmp_path, [], {"Props/SM_Cart.fbx": b"fbx"})
    m["assets"] = [_asset(sha256=mf.sha256(str(root / "Props/SM_Cart.fbx")))]
    assert len(mf.validate(m, str(root))["ok"]) == 1


def test_name_clash_flags_both_instead_of_picking_one(tmp_path):
    files = {"Characters/Mesh.fbx": b"a", "Characters/Mesh_1.fbx": b"b"}
    assets = [
        _asset(name="Mesh", cat="Characters", rel="Characters/Mesh.fbx", source="cloud:Mesh"),
        _asset(name="mesh", cat="Characters", rel="Characters/Mesh_1.fbx", source="knight:mesh"),
    ]
    root, m = _export(tmp_path, assets, files)
    plan = mf.validate(m, str(root))
    assert plan["ok"] == []
    assert len(plan["rejected"]) == 2
    assert all("cloud:Mesh" in r["reason"] and "knight:mesh" in r["reason"] for r in plan["rejected"])


def test_same_name_in_different_categories_is_fine(tmp_path):
    files = {"Props/Rock.fbx": b"a", "Environment/Rock.fbx": b"b"}
    assets = [_asset(name="Rock", rel="Props/Rock.fbx"),
              _asset(name="Rock", cat="Environment", rel="Environment/Rock.fbx")]
    root, m = _export(tmp_path, assets, files)
    assert len(mf.validate(m, str(root))["ok"]) == 2


def test_one_bad_entry_doesnt_hide_the_good_ones(tmp_path):
    root, m = _export(tmp_path, [_asset(), "garbage", _asset(name="SM Bad")], {"Props/SM_Cart.fbx": b"fbx"})
    plan = mf.validate(m, str(root))
    assert [a["name"] for a in plan["ok"]] == ["SM_Cart"]
    assert len(plan["rejected"]) == 2


@pytest.mark.parametrize("content, why", [
    ("{not json", "isn't valid JSON"),
    ("[]", "JSON object"),
    (json.dumps({"schema": 99, "assets": []}), "schema 99"),
    (json.dumps({"schema": 1}), "no asset list"),
])
def test_broken_manifests_explain_themselves(tmp_path, content, why):
    p = tmp_path / mf.MANIFEST_NAME
    p.write_text(content, encoding="utf-8")
    data, problems = mf.load_manifest(str(p))
    assert data is None and why in problems[0]


def test_bom_from_notepad_still_loads(tmp_path):
    p = tmp_path / mf.MANIFEST_NAME
    p.write_bytes(b"\xef\xbb\xbf" + json.dumps({"schema": 1, "assets": []}).encode())
    assert mf.load_manifest(str(p))[1] == []


def test_onedrive_detected_from_env(tmp_path, monkeypatch):
    od = tmp_path / "OneDrive - School"
    od.mkdir()
    monkeypatch.setenv("OneDrive", str(od))
    assert mf.onedrive_root(str(od / "Exports" / "x")) == str(od)


def test_onedrive_detected_from_folder_name_without_env(tmp_path, monkeypatch):
    for var in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial"):
        monkeypatch.delenv(var, raising=False)
    assert mf.onedrive_root(str(tmp_path / "OneDrive" / "Documents" / "x")) is not None
    assert mf.onedrive_root(str(tmp_path / "Exports")) is None


def test_onedrive_env_prefix_doesnt_match_a_sibling(tmp_path, monkeypatch):
    monkeypatch.setenv("OneDrive", str(tmp_path / "Drive"))
    assert mf.onedrive_root(str(tmp_path / "DriveBackups" / "x")) is None


def test_too_long_counts_the_overflow(tmp_path):
    short = str(tmp_path / "a")
    assert mf.too_long(short) == 0
    long_path = os.path.join(str(tmp_path), "x" * 300)
    assert mf.too_long(long_path) == len(os.path.abspath(long_path)) - mf.WIN_MAX_PATH


@pytest.mark.parametrize("name, kind, expected", [
    ("Pr_medium_rock_02", "static", "SM_MediumRock_02"),
    ("Env_stylized_rock_41", "static", "SM_StylizedRock_41"),
    ("Pr_cart", "static", "SM_Cart"),
    ("Ch_mesh", "static", "SM_Mesh"),
    ("Knight_Rig", "skeletal", "SK_KnightRig"),
    ("Fx_smoke_card", "static", "SM_SmokeCard"),
    ("SM_Cart", "static", "SM_Cart"),
    ("SK_Hero_01", "skeletal", "SK_Hero_01"),
    ("Pr_box_1_2", "static", "SM_Box_1_2"),
    ("Pr_01", "static", "SM_01"),
    ("crate", "static", "SM_Crate"),
])
def test_unreal_name_follows_ue_prefix_convention(name, kind, expected):
    assert mf.unreal_name(name, kind) == expected
    assert mf.is_legal_asset_name(mf.unreal_name(name, kind))


def test_pivot_offset_matches_unreals_y_up_mapping():
    # Pr_cart from the demo scene, Unreal 5.9 put it at x 148..469, y 351..558, z 0..96
    off = mf.pivot_offset([148.6186, 0.0, 351.0847, 468.8997, 95.9517, 557.5684], "y")
    assert off == pytest.approx((-308.75915, -454.32655, 0.0))


def test_pivot_offset_lifts_a_mesh_sitting_below_ground():
    assert mf.pivot_offset([-1, -5, -1, 1, 5, 1], "y") == (0.0, 0.0, 5)


@pytest.mark.parametrize("bounds, axis", [([0, 0, 0, 1, 1, 1], "z"), ([], "y"), (None, "y"), ([1, 2, 3], "y")])
def test_pivot_offset_bails_when_it_cant_be_sure(bounds, axis):
    assert mf.pivot_offset(bounds, axis) is None


@pytest.mark.parametrize("bounds, category, flagged", [
    ([-0.52, 0.0, -0.26, 0.57, 1.76, 0.39], "Characters", True),
    ([-50, 0, -20, 50, 176, 20], "Characters", False),
    ([0, 0, 0, 0.5, 0.5, 0.5], "Props", True),
    ([0, 0, 0, 3, 3, 3], "Props", False),
    ([0, 0, 0, 200000, 10, 10], "Environment", True),
    (None, "Props", False),
])
def test_scale_warning(bounds, category, flagged):
    assert bool(mf.scale_warning(bounds, category)) is flagged


def test_handoff_round_trip(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "appdata"))
    root, _ = _export(tmp_path, [])
    mf.write_handoff(str(root))
    assert mf.read_handoff() == (os.path.abspath(str(root)), None)


def test_handoff_missing_says_export_first(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "empty"))
    folder, problem = mf.read_handoff()
    assert folder is None and "Export for Engine" in problem


def test_handoff_to_a_deleted_export_explains_itself(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "appdata"))
    mf.write_handoff(str(tmp_path / "gone"))
    folder, problem = mf.read_handoff()
    assert folder is None and "isn't there anymore" in problem


def test_handoff_garbage_file(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    os.makedirs(tmp_path / "NexusSorter")
    (tmp_path / "NexusSorter" / "last_export.json").write_text("[1, 2", encoding="utf-8")
    assert "unreadable" in mf.read_handoff()[1]
