# Extra helpers: window control and a recording that leaves window layout to the caller.
wctl() { powershell.exe -NoProfile -ExecutionPolicy Bypass -File "$WSCRIPTS\\window_ctl.ps1" "$1" "$2" 2>&1 | tr -d '\r'; }
show_only() {  # $1 = webots | rviz
  if [ "$1" = webots ]; then wctl RViz min; wctl Webots max; else wctl Webots min; wctl RViz max; fi; sleep 2
}
wait_localized() {
  for i in $(seq 1 30); do
    st=$(timeout 10 ros2 service call /warehouse/get_status amr_interfaces/srv/GetRobotStatus 2>/dev/null | grep -oE "nearest_station='[a-z_]+'")
    [ -n "$st" ] && { echo "localized: $st"; return 0; }; sleep 3
  done; echo "not localized"; return 1
}
record_raw() {  # like record_mission, without touching windows. $1 shot, $2 request
  wait_localized; sleep 3
  echo "capture_start $(date +%s.%N)" > "$REC/$1.sync"
  nohup "$FF" -hide_banner -loglevel error -y -f gdigrab -framerate 25 -draw_mouse 0 -i desktop -t 150 \
    -c:v libx264 -preset ultrafast -crf 18 -pix_fmt yuv420p "$WREC\\$1.mkv" < /dev/null > "$REC/$1.fflog" 2>&1 &
  sleep 2; echo "mission_start $(date +%s.%N)" >> "$REC/$1.sync"
  python3 scripts/record_demo.py "$2" "$REC/$1.jsonl"
  echo "mission_end $(date +%s.%N)" >> "$REC/$1.sync"
  sleep 3; taskkill.exe /IM ffmpeg.exe /F > /dev/null 2>&1; sleep 2
  ls -la "$REC/$1.mkv"; grep -c . "$REC/$1.jsonl"; tail -1 "$REC/$1.jsonl" | cut -c1-200
}
