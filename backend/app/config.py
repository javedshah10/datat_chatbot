from pydantic_settings import (
    BaseSettings,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file='.env', env_file_encoding='utf-8', extra='ignore')

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls,
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ):
        # Keep this app pinned to repository .env values first.
        return (init_settings, dotenv_settings, env_settings, file_secret_settings)

    app_name: str = 'Data Chatbot MVP'
    environment: str = 'dev'
    test_mode: bool = True

    supabase_db_url: str
    groq_api_key: str
    openai_api_key: str
    deepseek_api_key: str = ''

    groq_model: str = 'moonshotai/kimi-k2-instruct-0905'
    deepseek_model: str = 'deepseek-v4-flash'
    openai_model: str = 'gpt-4o'
    deepseek_base_url: str = 'https://api.deepseek.com'

    max_rows: int = 20
    max_cols: int = 5
    min_charts: int = 1
    max_charts: int = 4

    request_timeout_seconds: int = 40
    restricted_query_role: str | None = None
    upload_max_mb: int = 25
    app_admin_user: str = 'admin'
    app_admin_password: str = ''
    app_demo_user: str = 'demo'
    app_demo_password: str = ''

    @property
    def supabase_sqlalchemy_url(self) -> str:
        url = self.supabase_db_url.strip()
        if url.startswith("postgresql+psycopg://"):
            return url
        if url.startswith("postgresql://"):
            return url.replace("postgresql://", "postgresql+psycopg://", 1)
        return url


settings = Settings()
