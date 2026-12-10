# Recording the demo video

Tools used to record `docs/media/overview.mp4`: real Webots footage of the robot running a mission, captured on a
Windows host while ROS 2 runs in WSL2.

| File | What it does |
|---|---|
| `patch_viewpoint.py` | Rewrites the world's `Viewpoint`: `track` (overhead camera that follows the robot) or `overview` (whole warehouse). |
| `rec_lib.sh` | Helpers sourced by a recording job: fetch a Windows ffmpeg build, swap/restore the viewpoint, start the ops stack, record the desktop with `gdigrab` while `scripts/record_demo.py` runs a mission. |
| `rec_lib2.sh` | Window control (minimise RViz, maximise Webots), wait for localisation, record without touching windows. |
| `focus_webots.ps1`, `window_ctl.ps1` | Bring a window to the front / minimise / maximise from WSL via PowerShell. |

The scripts expect `$BRIDGE` (a folder on the Windows drive, e.g. `/mnt/c/Users/<you>/amr_bridge`) with these files in
`$BRIDGE/scripts`, and are run from the workspace root so `scripts/record_demo.py` resolves. Keep the Webots window in
front and the laptop idle while recording: `gdigrab` captures the visible desktop.

Typical job:

```bash
source "$BRIDGE/scripts/rec_lib.sh"; source "$BRIDGE/scripts/rec_lib2.sh"
get_ffmpeg
set_viewpoint track
# start simulation, navigation, warehouse manager and ops (agent + dashboard) ...
show_only webots
record_raw shotA "I need bolts and bearings at the packing station"
set_viewpoint restore
```

Then build the edited video and thumbnail with `scripts/video/compose_overview.py` and `scripts/video/make_thumbnail.py`
(`REC_DIR=<folder with shotA.mkv, shotA.jsonl, shotC.mkv>`).
