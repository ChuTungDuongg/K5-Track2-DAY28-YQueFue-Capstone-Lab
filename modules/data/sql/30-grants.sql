-- B (Nam) · quyền trên schema nghiệp vụ. Role do F tạo; khối dưới bỏ qua role chưa có.
\connect capstone

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'cdc') THEN
        ALTER ROLE cdc WITH REPLICATION;
        GRANT USAGE ON SCHEMA crm, erp TO cdc;
        GRANT SELECT ON crm.accounts, erp.orders, erp.credit_requests TO cdc;
    END IF;

    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'ingest') THEN
        GRANT USAGE ON SCHEMA serving TO ingest;
        GRANT SELECT, INSERT, UPDATE, DELETE ON serving.account_features TO ingest;
    END IF;

    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'agent_app') THEN
        GRANT USAGE ON SCHEMA crm, erp, serving TO agent_app;
        GRANT SELECT ON crm.accounts, erp.orders, erp.credit_requests,
                        serving.account_features TO agent_app;
        -- Chỉ INSERT vào credit_requests (mcp-actions); không UPDATE/DELETE.
        GRANT INSERT ON erp.credit_requests TO agent_app;
    END IF;
END
$$;
