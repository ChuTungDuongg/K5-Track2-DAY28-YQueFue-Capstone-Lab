-- Chạy sau migration của Data, không tạo hoặc thay đổi bảng nghiệp vụ.
BEGIN;
GRANT USAGE ON SCHEMA crm, erp TO cdc, agent_app;
GRANT SELECT ON crm.accounts, erp.orders, erp.credit_requests TO cdc, agent_app;
GRANT INSERT ON erp.credit_requests TO agent_app;
GRANT USAGE ON SCHEMA serving TO ingest, agent_app;
GRANT SELECT ON ALL TABLES IN SCHEMA serving TO agent_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA serving TO ingest;
COMMIT;
