from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=None, extra="ignore")

    jwt_secret: str = "dev-only-change-me-24chars"
    jwt_iss: str = "vin-day28"
    analyst_password: str = "analyst"
    viewer_password: str = "viewer"
    agent_database_url: str = "postgresql://agent_state:agent@postgres:5432/agent"
    litellm_base_url: str = "http://litellm:4000"
    litellm_api_key: str = "sk-agent"
    mcp_data_url: str = "http://mcp-data:8000/mcp"
    mcp_knowledge_url: str = "http://mcp-knowledge:8000/mcp"
    mcp_actions_url: str = "http://mcp-actions:8000/mcp"
    sandbox_url: str = "http://sandbox-runner:8000"
    sandbox_token: str = "sandbox"
    a2a_url: str = "http://research-agent:8000"
    a2a_token: str = "a2a"
    llm_timeout_seconds: float = 60.0
    langfuse_host: str = ""
    langfuse_public_key: str = ""
    langfuse_secret_key: str = ""


settings = Settings()
