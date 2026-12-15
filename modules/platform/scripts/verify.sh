#!/usr/bin/env bash
set -euo pipefail
dc=("$@")
count=0
job_done=false
while read -r service; do
    id=$("${dc[@]}" ps -aq "$service")
    if [[ -z $id ]]; then
        echo "$service chưa được tạo" >&2
        exit 1
    fi
    if [[ $service == register-cdc ]]; then
        state=$(docker inspect -f '{{.State.Status}}:{{.State.ExitCode}}' "$id")
        test "$state" = exited:0
        job_done=true
    else
        health=$(docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}missing{{end}}' "$id")
        if [[ $health != healthy ]]; then
            echo "$service health=$health" >&2
            exit 1
        fi
        count=$((count+1))
    fi
done < <("${dc[@]}" config --services)
test "$count" = 22
test "$job_done" = true
echo '22 services healthy, register-cdc exited 0'
