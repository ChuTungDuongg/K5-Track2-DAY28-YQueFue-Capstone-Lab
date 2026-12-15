-- Chạy một lần trên volume mới, trong DB capstone.
\getenv cdc_password CDC_PASSWORD
\getenv ingest_password INGEST_DB_PASSWORD
\getenv app_password APP_DB_PASSWORD
\getenv airflow_password AIRFLOW_DB_PASSWORD
\getenv litellm_password LITELLM_DB_PASSWORD
\getenv langfuse_password LANGFUSE_DB_PASSWORD
\getenv agent_password AGENT_DB_PASSWORD

CREATE EXTENSION vector;
CREATE ROLE cdc LOGIN REPLICATION PASSWORD :'cdc_password';
CREATE ROLE ingest LOGIN PASSWORD :'ingest_password';
CREATE ROLE agent_app LOGIN PASSWORD :'app_password';
CREATE ROLE airflow LOGIN PASSWORD :'airflow_password';
CREATE ROLE litellm LOGIN PASSWORD :'litellm_password';
CREATE ROLE langfuse LOGIN PASSWORD :'langfuse_password';
CREATE ROLE agent_state LOGIN PASSWORD :'agent_password';

CREATE DATABASE airflow OWNER airflow;
CREATE DATABASE litellm OWNER litellm;
CREATE DATABASE langfuse OWNER langfuse;
CREATE DATABASE agent OWNER agent_state;

REVOKE ALL ON DATABASE postgres, template1, capstone, airflow, litellm, langfuse, agent FROM PUBLIC;
GRANT CONNECT ON DATABASE capstone TO cdc, ingest, agent_app;
