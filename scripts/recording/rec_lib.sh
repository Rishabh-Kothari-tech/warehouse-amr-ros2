# Recording helpers for the LinkedIn overview video (sourced by bridge jobs).
FF="$BRIDGE/tools/ffmpeg.exe"; REC="$BRIDGE/rec"; mkdir -p "$BRIDGE/tools" "$REC"
WREC="$(wslpath -w "$REC")"; WSCRIPTS="$(wslpath -w "$BRIDGE/scripts")"
get_ffmpeg() {
  [ -f "$FF" ] && { echo "ffmpeg present"; return; }
  curl -sSL --retry 3 -o /tmp/ff.zip https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-win64-gpl.zip || { echo "download failed"; return 1; }
  python3 -c "
import zipfile,os
z=zipfile.ZipFile('/tmp/ff.zip'); n=[x for x in z.namelist() if x.endswith('bin/ffmpeg.exe')][0]
open(os.environ['BRIDGE']+'/tools/ffmpeg.exe','wb').write(z.read(n))"
  chmod +x "$FF"; rm -f /tmp/ff.zip; ls -la "$FF"
}
world_file() { echo "$(ros2 pkg prefix amr_simulation)/share/amr_simulation/worlds/warehouse.wbt"; }
set_viewpoint() {  # $1 = track | overview | restore
  local W; W="$(world_file)"
  [ -f "$REC/world.orig" ] || { cp -L "$W" "$REC/world.orig"; readlink "$W" > "$REC/world.link" || true; }
  if [ "$1" = restore ]; then
    rm -f "$W"; if [ -s "$REC/world.link" ]; then ln -s "$(cat "$REC/world.link")" "$W"; else cp "$REC/world.orig" "$W"; fi
    rm -f "$REC/world.orig" "$REC/world.link"; echo "world restored"; return
  fi
  cp "$REC/world.orig" /tmp/w.wbt && python3 "$BRIDGE/scripts/patch_viewpoint.py" /tmp/w.wbt "$1" && rm -f "$W" && cp /tmp/w.wbt "$W"
}
start_ops() {
  setsid nohup ros2 launch amr_dashboard ops.launch.py backend:=local > "$BRIDGE/results/ops.log" 2>&1 < /dev/null & echo $! > "$BRIDGE/ops.pgid"
  sleep 25; grep -iE "backend|ready|warm|error" "$BRIDGE/results/ops.log" | head -5
}
focus_webots() { powershell.exe -NoProfile -ExecutionPolicy Bypass -File "$WSCRIPTS\\focus_webots.ps1" 2>&1 | tr -d '\r'; }
snap() { "$FF" -hide_banner -loglevel error -y -f gdigrab -draw_mouse 0 -i desktop -frames:v 1 "$WREC\\$1.png" < /dev/null && echo "snap $1 ok"; }
record_mission() {  # $1 = shot name, $2 = request
  focus_webots; sleep 1
  echo "capture_start $(date +%s.%N)" > "$REC/$1.sync"
  nohup "$FF" -hide_banner -loglevel error -y -f gdigrab -framerate 25 -draw_mouse 0 -i desktop -t 150 \
    -c:v libx264 -preset ultrafast -crf 18 -pix_fmt yuv420p "$WREC\\$1.mkv" < /dev/null > "$REC/$1.fflog" 2>&1 &
  sleep 2
  echo "mission_start $(date +%s.%N)" >> "$REC/$1.sync"
  python3 scripts/record_demo.py "$2" "$REC/$1.jsonl"
  echo "mission_end $(date +%s.%N)" >> "$REC/$1.sync"
  sleep 3; taskkill.exe /IM ffmpeg.exe /F > /dev/null 2>&1; sleep 2
  ls -la "$REC/$1.mkv"; tail -1 "$REC/$1.jsonl" | cut -c1-300
}
