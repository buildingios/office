#!/bin/bash
# Открывает офис агентов в браузере: office.sh [stop]
# Порт можно поменять: OFFICE_PORT=4800 office.sh
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
port=${OFFICE_PORT:-4747}
url=http://127.0.0.1:$port
if [ "${1:-}" = stop ]; then
  pkill -f "$here/server.py" && echo "Офис закрыт" || echo "Офис не запущен"
  exit
fi
if ! curl -sf -o /dev/null "$url/"; then
  nohup python3 "$here/server.py" >/dev/null 2>&1 &
  for _ in 1 2 3 4 5 6 7 8 9 10; do curl -sf -o /dev/null "$url/" && break; sleep 0.3; done
  curl -sf -o /dev/null "$url/" || { echo "Офис не запустился: python3 $here/server.py покажет ошибку" >&2; exit 1; }
fi
[ -n "${OFFICE_NO_OPEN:-}" ] || open "$url"
echo "$url"
