#!/usr/bin/env bash
set -euo pipefail
suite=${1:-lab}
case "$suite" in
    lab) command=${ACCEPTANCE_COMMAND:-'python3 tests/acceptance.py'} ;;
    functional) command='python3 tests/acceptance.py --functional-only' ;;
    legal) command=${LEGAL_COMMAND:?Cần assertions L01–L10 từ các chủ module} ;;
    *) echo "Bộ test không hợp lệ: $suite" >&2; exit 2 ;;
esac
mkdir -p evidence
log="evidence/test-$suite-$(date -u +%Y%m%dT%H%M%S)-$$.txt"
{
    echo "$suite acceptance | $(date -u +%FT%TZ)"
    echo "Revision $(git rev-parse --short HEAD)"
    status=0
    bash -euo pipefail -c "$command" || status=$?
    echo "Exit code: $status"
    exit "$status"
} 2>&1 | tee "$log"
