# Chạy trong container MinIO. Alias chỉ tồn tại trong phiên này.
export MC_HOST_day28="http://${MINIO_ROOT_USER}:${MINIO_ROOT_PASSWORD}@127.0.0.1:9000"
mc mb --ignore-existing day28/lake day28/artifacts day28/langfuse
mc admin policy create day28 day28-pipeline /dev/stdin <<'JSON'
{"Version":"2012-10-17","Statement":[
  {"Effect":"Allow","Action":["s3:GetBucketLocation","s3:ListBucket","s3:ListBucketMultipartUploads"],"Resource":["arn:aws:s3:::lake"]},
  {"Effect":"Allow","Action":["s3:GetObject","s3:PutObject","s3:DeleteObject","s3:AbortMultipartUpload","s3:ListMultipartUploadParts"],"Resource":["arn:aws:s3:::lake/*"]}
]}
JSON
if ! mc admin user info day28 "$PIPELINE_S3_ACCESS_KEY" >/dev/null 2>&1; then
    mc admin user add day28 "$PIPELINE_S3_ACCESS_KEY" "$PIPELINE_S3_SECRET_KEY"
fi
mc admin policy attach day28 day28-pipeline --user "$PIPELINE_S3_ACCESS_KEY"
