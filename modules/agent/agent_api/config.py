from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=None, extra="ignore")

    jwt_secret: str = "dev-only-change-me-24chars"
    jwt_iss: str = "vin-day28"
    analyst_password: str = "analyst"
    viewer_password: str = "viewer"
    agent_database_url: str = "postgresql://agent_state:agent@postgres:5432/agent"
    agent_allow_verification_writes: bool = False
    litellm_base_url: str = "http://litellm:4000"
    litellm_api_key: str = ""
    sandbox_url: str = "http://sandbox-runner:8000"
    sandbox_token: str = "sandbox"
    a2a_url: str = "http://research-agent:8000"
    a2a_token: str = "a2a"
    llm_timeout_seconds: float = 60.0
    langfuse_host: str = ""
    day28_tracing_enabled: bool = False
    langfuse_public_key: str = ""
    langfuse_secret_key: str = ""


settings = Settings()
