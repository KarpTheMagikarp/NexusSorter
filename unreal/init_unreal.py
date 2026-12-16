"""
Unreal runs any init_unreal.py on its Python paths at editor startup. add
this folder under Project Settings > Plugins > Python > Additional Paths and
the Tools menu gets a Nexus Sorter section.
"""
import unreal

SECTION = "NexusSorter"
ENTRIES = (
    ("NexusImportLatest", "Import Latest Nexus Export",
     "Preview and import whatever Nexus Sorter exported from Maya last.",
     "import nexus_unreal_import as nexus; nexus.import_latest()"),
    ("NexusImportFolder", "Import Nexus Export Folder...",
     "Pick a NexusExport_ folder, preview it, then import.",
     "import nexus_unreal_import as nexus; nexus.run()"),
)


def register() -> None:
    menus = unreal.ToolMenus.get()
    tools = menus.find_menu("LevelEditor.MainMenu.Tools")
    if tools is None:
        unreal.log_warning("Nexus Sorter: no Tools menu to hook into, run nexus_unreal_import.py directly instead.")
        return
    tools.add_section(SECTION, "Nexus Sorter")
    for name, label, tip, command in ENTRIES:
        # same name twice just replaces the entry, so a re-run never stacks duplicates
        entry = unreal.ToolMenuEntry(name=name, type=unreal.MultiBlockType.MENU_ENTRY)
        entry.set_label(label)
        entry.set_tool_tip(tip)
        entry.set_string_command(unreal.ToolMenuStringCommandType.PYTHON, "", command)
        tools.add_menu_entry(SECTION, entry)
    menus.refresh_all_widgets()


register()
