#!/bin/bash
# Короткий запуск для macOS и Linux: office.sh [stop|demo|connect ПАПКА|…]. Всё делает office.py
exec python3 "$(cd "$(dirname "$0")" && pwd)/office.py" "$@"
