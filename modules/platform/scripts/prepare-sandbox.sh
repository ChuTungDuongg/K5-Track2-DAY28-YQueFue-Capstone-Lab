#!/usr/bin/env bash
set -euo pipefail
# Đọc cùng image cố định với runner để tránh hai cấu hình khác nhau.
image=$(sed -n 's/^PYTHON_IMAGE = "\(.*\)"/\1/p' modules/platform/sandbox/app.py)
docker image inspect "$image" >/dev/null 2>&1 || docker pull "$image"
