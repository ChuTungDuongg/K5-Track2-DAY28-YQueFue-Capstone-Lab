# Chạy trong container MinIO. Alias chỉ tồn tại trong phiên này.
export MC_HOST_day28="http://${MINIO_ROOT_USER}:${MINIO_ROOT_PASSWORD}@127.0.0.1:9000"
mc mb --ignore-existing day28/lake day28/artifacts day28/langfuse
