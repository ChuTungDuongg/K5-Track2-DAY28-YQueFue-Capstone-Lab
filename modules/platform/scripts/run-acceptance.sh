#!/usr/bin/env bash
set -euo pipefail
: "${ACCEPTANCE_COMMAND:?Cần lệnh assertions do chủ module bàn giao cho bộ test lab}"
mkdir -p evidence
log="evidence/test-lab-$(date -u +%Y%m%dT%H%M%S)-$$.txt"
{
    echo "Lab acceptance | $(date -u +%FT%TZ)"
    echo "Revision $(git rev-parse --short HEAD)"
    status=0
    bash -euo pipefail -c "$ACCEPTANCE_COMMAND" || status=$?
    echo "Exit code: $status"
    exit "$status"
} 2>&1 | tee "$log"
