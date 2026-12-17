"""
run_export is the half of Export that decides what lands on disk. it gets a
fake write_fbx here, so these pin down the partial-folder, cancel and
clash behavior without needing Maya.
"""
import datetime
import os

import pytest

from nexus_sorter import export as ex
from nexus_sorter import manifest as mf

NOW = datetime.datetime(2026, 12, 15, 22, 30, 0)
INFO = {"scene": "C:/proj/nexus_take2.mb", "maya": "2027", "units": "cm", "up_axis": "y", "unsaved": False}


def _asset(node, group="GRP_02_PROPS", kind="static"):
    return {"node": node, "group": group, "kind": kind, "frozen": True, "triangles": 12,
            "bounds": [0, 0, 0, 1, 1, 1], "instanced": False}


def _fake_fbx(node, path, kind):
    with open(path, "wb") as f:
        f.write(f"{node}|{kind}".encode())


def _visible(root):
    return sorted(n for n in os.listdir(root) if not n.startswith("."))


def test_export_writes_folder_files_and_valid_manifest(tmp_path):
    assets = [_asset("|GRP_02_PROPS|SM_Cart"), _asset("|GRP_01_CHARACTERS|cloud:Mesh", "GRP_01_CHARACTERS")]
    skipped = [{"source": "|GRP_05_LIGHTING|pointLight1", "reason": "no geometry"}]
    out = ex.run_export(str(tmp_path), assets, skipped, INFO, _fake_fbx, now=NOW)

    assert os.path.basename(out["folder"]) == "NexusExport_nexus_take2_20261215_223000"
    assert os.listdir(tmp_path) == ["NexusExport_nexus_take2_20261215_223000"]
    data, problems = mf.load_manifest(os.path.join(out["folder"], mf.MANIFEST_NAME))
    assert problems == []
    plan = mf.validate(data, out["folder"])
    assert {(a["category"], a["name"]) for a in plan["ok"]} == {("Props", "SM_Cart"), ("Characters", "Mesh")}
    assert data["not_exported"] == skipped
    assert out["clashes"] == []


def test_a_second_export_in_the_same_second_never_overwrites(tmp_path):
    first = ex.run_export(str(tmp_path), [_asset("|GRP_02_PROPS|A")], [], INFO, _fake_fbx, now=NOW)
    second = ex.run_export(str(tmp_path), [_asset("|GRP_02_PROPS|A")], [], INFO, _fake_fbx, now=NOW)
    assert first["folder"] != second["folder"]
    assert second["folder"].endswith("_2")


def test_failure_mid_export_leaves_nothing_behind(tmp_path):
    def flaky(node, path, kind):
        if node.endswith("B"):
            raise RuntimeError("FBX plugin died")
        _fake_fbx(node, path, kind)

    with pytest.raises(RuntimeError):
        ex.run_export(str(tmp_path), [_asset("|GRP_02_PROPS|A"), _asset("|GRP_02_PROPS|B")], [], INFO, flaky, now=NOW)
    assert os.listdir(tmp_path) == []


def test_exporter_that_silently_writes_nothing_is_caught(tmp_path):
    with pytest.raises(ex.ExportError, match="didn't write"):
        ex.run_export(str(tmp_path), [_asset("|GRP_02_PROPS|A")], [], INFO, lambda *a: None, now=NOW)
    assert os.listdir(tmp_path) == []


def test_cancel_cleans_up(tmp_path):
    calls = []

    def progress(i, total, name):
        calls.append(name)
        return i < 1

    with pytest.raises(ex.ExportError, match="cancelled"):
        ex.run_export(str(tmp_path), [_asset("|GRP_02_PROPS|A"), _asset("|GRP_02_PROPS|B")], [], INFO,
                      _fake_fbx, progress=progress, now=NOW)
    assert os.listdir(tmp_path) == []
    assert calls == ["A", "B"]


def test_leftover_partial_folder_blocks_instead_of_being_reused(tmp_path):
    (tmp_path / ".NexusExport_nexus_take2_20261215_223000.partial").mkdir()
    with pytest.raises(ex.ExportError, match="leftover"):
        ex.run_export(str(tmp_path), [_asset("|GRP_02_PROPS|A")], [], INFO, _fake_fbx, now=NOW)


def test_same_name_gets_unique_files_but_the_clash_is_reported(tmp_path):
    assets = [_asset("|GRP_01_CHARACTERS|cloud:Mesh", "GRP_01_CHARACTERS"),
              _asset("|GRP_01_CHARACTERS|knight:Mesh", "GRP_01_CHARACTERS")]
    out = ex.run_export(str(tmp_path), assets, [], INFO, _fake_fbx, now=NOW)
    files = sorted(os.listdir(os.path.join(out["folder"], "Characters")))
    assert files == ["Mesh.fbx", "Mesh_2.fbx"]
    assert len(out["clashes"]) == 2


def test_too_long_paths_are_listed_not_written(tmp_path):
    deep = tmp_path / ("d" * 200)
    deep.mkdir()
    out = ex.run_export(str(deep), [_asset("|GRP_02_PROPS|" + "x" * 80)], [], INFO, _fake_fbx, now=NOW)
    assert out["manifest"]["assets"] == []
    assert "Windows limit" in out["manifest"]["not_exported"][0]["reason"]


def test_untitled_scene_gets_a_sane_folder_name():
    assert ex.export_folder_name("untitled", NOW) == "NexusExport_untitled_20261215_223000"
    assert ex.export_folder_name("", NOW) == "NexusExport_untitled_20261215_223000"


def test_preflight_blocks_missing_folder(tmp_path):
    blockers, _ = ex.preflight(str(tmp_path / "nope"))
    assert blockers and "doesn't exist" in blockers[0]


def test_preflight_warns_on_onedrive(tmp_path, monkeypatch):
    od = tmp_path / "OneDrive"
    od.mkdir()
    monkeypatch.setenv("OneDrive", str(od))
    blockers, warnings = ex.preflight(str(od))
    assert blockers == []
    assert any("OneDrive" in w for w in warnings)


def test_preflight_is_quiet_on_a_normal_folder(tmp_path, monkeypatch):
    for var in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial"):
        monkeypatch.delenv(var, raising=False)
    assert ex.preflight(str(tmp_path)) == ([], [])


def test_preflight_blocks_low_disk(tmp_path, monkeypatch):
    monkeypatch.setattr(ex.shutil, "disk_usage", lambda p: type("U", (), {"free": 10 * 1024 * 1024})())
    blockers, _ = ex.preflight(str(tmp_path))
    assert any("MB free" in b for b in blockers)


@pytest.mark.parametrize("items, text", [
    ([], ""),
    ([{"why": "no geometry"}, {"why": "no geometry"}], "2 left out (no geometry)"),
    ([{"why": "referenced"}, {"why": "locked"}, {"why": "referenced"}], "3 left out (2 referenced, 1 locked)"),
    ([{"reason": "old export without a label"}], "1 left out (see manifest)"),
])
def test_left_out_summary_names_the_actual_reasons(items, text):
    assert ex.left_out_summary(items) == text


def test_long_path_skips_are_labelled(tmp_path):
    deep = tmp_path / ("d" * 200)
    deep.mkdir()
    out = ex.run_export(str(deep), [_asset("|GRP_02_PROPS|" + "x" * 80)], [], INFO, _fake_fbx, now=NOW)
    assert out["manifest"]["not_exported"][0]["why"] == "path too long"
