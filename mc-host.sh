#!/bin/bash
# MC Host launcher
#   ./mc-host.sh          bật app (nếu chưa chạy) rồi mở trình duyệt
#   ./mc-host.sh stop     tắt app (server game KHÔNG bị tắt)
#   ./mc-host.sh status   xem app và các server đang chạy
#   ./mc-host.sh clean    dọn file thừa, hỏi y/n từng mục
set -u
DIR="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
PORT="${MCHOST_PORT:-8765}"
URL="http://localhost:$PORT"
DATA="$DIR/data"
PIDFILE="$DATA/app.pid"
LOG="$DATA/app.log"
mkdir -p "$DATA"

TOKEN_FILE="$DATA/local.token"
api() { curl -s --max-time 30 -H "X-MCHost: 1" -H "X-MCHost-Token: $(cat "$TOKEN_FILE" 2>/dev/null)" "$@"; }
app_up() { curl -s -o /dev/null --max-time 2 "$URL/api/auth"; }

app_pid() {
  local pid
  pid="$(cat "$PIDFILE" 2>/dev/null)" || return 1
  [ -n "$pid" ] && tr '\0' ' ' < "/proc/$pid/cmdline" 2>/dev/null | grep -q "app.py" && echo "$pid"
}

open_browser() {
  if command -v xdg-open >/dev/null; then
    xdg-open "$URL" >/dev/null 2>&1 &
  else
    echo "Mở trình duyệt vào: $URL"
  fi
}

check_env() {
  command -v python3 >/dev/null || { echo "Thiếu python3."; exit 1; }
  command -v curl >/dev/null || { echo "Thiếu curl."; exit 1; }
  [ -f "$DIR/app.py" ] && [ -f "$DIR/static/index.html" ] || { echo "Thiếu file app trong $DIR"; exit 1; }
  local prism="$HOME/.var/app/org.prismlauncher.PrismLauncher/data/PrismLauncher/java"
  if [ ! -d "$prism" ] && ! command -v java >/dev/null; then
    echo "Cảnh báo: không thấy Java nào (Prism hoặc hệ thống). Server sẽ không bật được."
  fi
}

firewall_note() {
  if systemctl is-active --quiet ufw 2>/dev/null; then
    echo "Lưu ý: ufw đang bật. Nếu bạn bè không vào được, mở cổng server và cổng resource pack cho LAN,"
    echo "  ví dụ: sudo ufw allow from 192.168.1.0/24 to any port 25565 proto tcp"
  fi
}

launch_app() {
  check_env
  if app_up; then
    echo "MC Host đã chạy sẵn: $URL"
    return
  fi
  echo "Đang bật MC Host..."
  setsid nohup python3 "$DIR/app.py" >>"$LOG" 2>&1 < /dev/null &
  echo $! > "$PIDFILE"
  for _ in $(seq 1 30); do
    app_up && break
    sleep 0.3
  done
  if ! app_up; then
    echo "Không bật được app. Xem log: $LOG"
    tail -n 15 "$LOG"
    exit 1
  fi
  echo "MC Host đang chạy: $URL  (log: $LOG)"
}

start() {
  launch_app
  firewall_note
  open_browser
}

clean() {
  launch_app >/dev/null
  local list
  list="$(api "$URL/api/cleanup" | python3 -c '
import json, sys
def size(n):
    return "%.1f GB" % (n / 1e9) if n > 1e9 else "%.0f MB" % (n / 1e6) if n > 1e6 else "%.0f KB" % (n / 1e3)
for i in json.load(sys.stdin):
    print("%s\t%s\t%s" % (i["id"], i["label"], size(i.get("size", 0))))
')" || { echo "Không lấy được danh sách dọn dẹp."; exit 1; }
  if [ -z "$list" ]; then
    echo "Không có gì cần dọn."
    return
  fi
  local chosen=() id label size ans
  while IFS=$'\t' read -r id label size <&3; do
    read -r -p "Xoá: $label ($size)? [y/N] " ans
    case "$ans" in y|Y|yes|có|co|c) chosen+=("$id") ;; esac
  done 3<<< "$list"
  if [ ${#chosen[@]} -eq 0 ]; then
    echo "Không chọn mục nào, không xoá gì."
    return
  fi
  printf '%s\n' "${chosen[@]}" | python3 -c 'import json,sys; print(json.dumps({"items":[l.strip() for l in sys.stdin if l.strip()]}))' \
    | api -X POST "$URL/api/cleanup" -H "Content-Type: application/json" --data-binary @- \
    | python3 -c 'import json,sys; d=json.load(sys.stdin); print("Đã dọn %d mục." % len(d.get("done", [])) if "done" in d else "Lỗi: %s" % d.get("error"))'
}

stop() {
  local pid
  if pid="$(app_pid)"; then
    kill "$pid" && echo "Đã tắt app MC Host (PID $pid). Server game vẫn chạy bình thường."
    rm -f "$PIDFILE"
  elif app_up; then
    echo "App đang chạy nhưng không do script này bật (không có PID). Tắt cửa sổ/terminal đang chạy app.py."
  else
    echo "App không chạy."
  fi
}

status() {
  if app_up; then echo "App: đang chạy ở $URL"; else echo "App: không chạy"; fi
  if app_up; then
    api "$URL/api/state" | python3 -c '
import json, sys
d = json.load(sys.stdin)
for m in d["servers"]:
    port = m["port"]
    pl = m.get("players") or {}
    name = m["name"]
    ver = "%s %s" % (m["type_label"], m["version"] or "?")
    st = m["status"]
    extra = " %s/%s người" % (pl.get("online", 0), pl.get("max", 0)) if st == "running" else ""
    print("  - %s [%s] cổng %s: %s%s" % (name, ver, port, st, extra))
'
  fi
}

case "${1:-start}" in
  start|"") start ;;
  stop) stop ;;
  status) status ;;
  clean) clean ;;
  *) echo "Dùng: $0 [start|stop|status|clean]"; exit 1 ;;
esac
