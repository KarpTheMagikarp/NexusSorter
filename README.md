# Nexus Sorter

**A free Maya tool that sorts messy scenes into organized category folders!
(Characters, Props, Environment, VFX, Lighting)**

<img src="docs/nexus_demo.gif" alt="Nexus Sorter collapsing a messy Outliner into category folders" width="100%">

Check out the full demo on YouTube here!

<a href="https://www.youtube.com/watch?v=UKnFajqR9Po"><img src="docs/video-thumb.jpg" alt="Play the Nexus Sorter demo video on YouTube" width="100%"></a>

If you've ever opened a scene and the Outliner is just an overwhelming wall of
random names, you know how much time goes into cleaning it up before you can
actually work on the cool things! I wanted to make that part painless. Rigs stay
exactly how they are, and if it has trouble placing something it'll flag it so
you can decide where it goes yourself. You can undo the sorting too, so nothing
should ever get wiped or deleted unless you confirm it. Sorting is still the
main thing it does, but getting a scene into Unreal can also be a headache, so I
made it so you can send it straight there from the tool. I hope this could be of
use to anyone who needs it. Enjoy!

Under the hood it pretty much looks at what an asset actually is, like its
joints, skinClusters, lights, sim shapes, shared materials and naming prefixes,
and then renames it so everything's consistent. You'll see all of it in the
preview tree before you commit anything.

## Install

1. Download the latest release zip (or **Code > Download ZIP**) and unzip it. Keep `drag_to_install_nexus.py`, the `nexus_sorter` folder and `nexus_config.json` together.
2. Drag `drag_to_install_nexus.py` into the Maya viewport.
3. Click the **NexusSorter** button on the **Custom** shelf.

If there's ever a new version, just drag it in again and it'll update. You shouldn't have to restart Maya.

**Requirements:** Maya 2022 or newer. You don't need to install anything else.

## Using it

1. Click **Analyze** and it'll show you where everything would go. Nothing in your scene changes yet.
2. Look through the tree. If something's in the wrong place, right-click it (or click the arrow in Destination) to change it.
3. Click **Commit Changes** when you're happy with it.

## DCC-to-engine workflow: Maya to Unreal

Once your scene is sorted you can send it straight into Unreal Engine 5. It brings your meshes and rigs over, but materials, textures and animation are still up to you.

1. In Maya, click **Export for Engine...** and it'll make a `NexusExport_` folder with your FBXs and a manifest file that Unreal reads.
2. In Unreal, turn on the **Python Editor Script Plugin**. Then add this repo's `unreal` folder under **Project Settings > Plugins > Python > Additional Paths** and restart the editor.
3. Go to **Tools > Nexus Sorter > Import Latest Nexus Export**. It'll show you everything it's about to bring in first, and it'll point out anything with a weird scale. Nothing gets imported until you say yes.

Everything goes into `/Game/Nexus` and it won't touch any assets you already have, so if you change your mind you can just delete that folder.

## Safety

I know letting a tool touch your scene can be scary, so here's what it will and won't do:

- Analyze doesn't change anything, it's only a preview.
- Referenced and locked nodes are left alone.
- Rigs and sims get moved as one piece. Nothing inside them gets renamed or frozen.
- If a mesh's skeleton is sitting outside of its group (this can happen with Blender armatures), it won't move any of it, so your rig doesn't get split up. You'll see it under Skipped with the reason why.
- Leftover folders go into `GRP_DEPRECATED_FOLDERS` instead of getting deleted.
- The only place you can permanently delete something is the Advanced purge drawer. You have to check a box to confirm it, and it saves a list of what it's removing first.

## Studio config

If your studio has its own naming prefixes, you can match them to folders in `nexus_config.json`. It's also where you set how long leftover folders stick around before you're able to purge them. If you delete the file it'll just go back to the defaults.

You can also teach it your own words under `category_keywords`. These get added on top of the ones it already knows:

```json
"category_keywords": {
  "GRP_03_ENVIRONMENT": ["door", "gate"],
  "GRP_02_PROPS": ["lantern"]
}
```

## How it decides where things go

1. **It checks what the asset is first.** It looks for lights, sims and skeletons before anything else. If something has a skeleton or a skinCluster it gets treated as a rig, so it only ever moves as one piece.
2. **Then it checks the name.** Prefixes like `CH_` always win. If there isn't one, it goes with whichever folder matches the most words. Rigs go into Characters unless the name clearly says it's something else, like a rigged tapestry going to Environment.
3. **If it's not sure, it asks you.** Anything it can't figure out goes to Manual Assignment instead of it guessing.
4. **It remembers what you picked.** If you move something to a different category yourself, it'll stay there the next time you run it.

## Troubleshooting

**"Access is denied" / WinError 5 when installing.** This is usually OneDrive syncing your Documents folder, or the *Controlled folder access* setting in Windows Security. The installer will try `%LOCALAPPDATA%\NexusSorter` instead and let you know if it did. If that's blocked too, pause OneDrive or allow `maya.exe` under *Controlled folder access*, then drag the installer in again.

**Still getting the same error after updating.** Maya 2022 and newer can hold onto the old installer until you close it. Restart Maya once and drag the new one in again. This should only happen if you're coming from an older version.

**The shelf button is missing.** Just drag the installer in again and it'll put it back. You won't end up with two of them.

## Performance

Big scenes used to be a lot slower because it was checking the same materials over and over for every object. Now it only looks them up once each time you click Analyze. On a simulated scene with 1,000 pieces sharing one material, that check went from about 1,000,000 Maya calls to about 2,000, and the results were the same. It also starts fresh every time you click Analyze, so it won't be going off an old version of your scene.

## Running the tests

```
pip install pytest
pytest
```

You don't need Maya installed to run these, since the tests use stand-ins for Maya and Qt.
