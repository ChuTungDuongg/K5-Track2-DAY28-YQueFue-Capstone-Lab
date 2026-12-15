-- B (Nam) · schema nghiệp vụ cho DB capstone.
-- F mount thư mục này vào /docker-entrypoint-initdb.d SAU script tạo DB/role của F
-- (chỉ chạy khi volume rỗng). Chạy lại an toàn: mọi lệnh đều IF NOT EXISTS.
\connect capstone

CREATE SCHEMA IF NOT EXISTS crm;
CREATE SCHEMA IF NOT EXISTS erp;
CREATE SCHEMA IF NOT EXISTS serving;

CREATE TABLE IF NOT EXISTS crm.accounts (
    id            text PRIMARY KEY CHECK (id ~ '^C-[0-9]+$'),
    display_name  text NOT NULL CHECK (length(trim(display_name)) > 0),
    region        text NOT NULL,
    segment       text NOT NULL CHECK (segment IN ('sme', 'mid', 'enterprise')),
    status        text NOT NULL CHECK (status IN ('active', 'paused', 'pending')),
    -- Cố ý KHÔNG đặt CHECK trần theo phân khúc ở nguồn: bộ chấm sẽ tiêm dòng vượt trần
    -- và pipeline (contract) phải chặn, không phải Postgres.
    credit_vnd    bigint NOT NULL CHECK (credit_vnd >= 0),
    updated_at    timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS erp.orders (
    id          text PRIMARY KEY CHECK (id ~ '^O-[0-9]+$'),
    account_id  text NOT NULL REFERENCES crm.accounts (id) ON DELETE CASCADE,
    amount_vnd  bigint NOT NULL CHECK (amount_vnd >= 0),
    status      text NOT NULL CHECK (status IN ('draft', 'confirmed', 'paid')),
    updated_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS orders_account_idx ON erp.orders (account_id);

CREATE TABLE IF NOT EXISTS erp.credit_requests (
    id               text PRIMARY KEY CHECK (id ~ '^R-[0-9]+$'),
    account_id       text NOT NULL REFERENCES crm.accounts (id) ON DELETE CASCADE,
    requested_vnd    bigint NOT NULL CHECK (requested_vnd > 0),
    reason           text NOT NULL,
    status           text NOT NULL DEFAULT 'submitted'
                     CHECK (status IN ('submitted', 'approved', 'rejected')),
    idempotency_key  text NOT NULL UNIQUE,
    updated_at       timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS credit_requests_account_idx ON erp.credit_requests (account_id);

-- Bảng phục vụ đọc nhanh, chỉ do bước publish của pipeline ghi (role ingest).
CREATE TABLE IF NOT EXISTS serving.account_features (
    account_id           text PRIMARY KEY,
    display_name         text NOT NULL,
    region               text NOT NULL,
    segment              text NOT NULL,
    status               text NOT NULL,
    credit_vnd           bigint NOT NULL,
    confirmed_orders     bigint NOT NULL,
    confirmed_total_vnd  bigint NOT NULL,
    open_requests        bigint NOT NULL,
    gold_version         bigint NOT NULL,
    published_at         timestamptz NOT NULL
);

-- Debezium cần before-image đủ khóa khi xóa: PK là đủ (REPLICA IDENTITY DEFAULT).
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_publication WHERE pubname = 'day28_publication') THEN
        CREATE PUBLICATION day28_publication
            FOR TABLE crm.accounts, erp.orders, erp.credit_requests;
    END IF;
END
$$;
