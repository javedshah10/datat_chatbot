from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file='.env', env_file_encoding='utf-8', extra='ignore')

    app_name: str = 'Data Chatbot MVP'
    environment: str = 'dev'
    test_mode: bool = True

    supabase_db_url: str
    groq_api_key: str
    openai_api_key: str

    groq_model: str = 'moonshotai/kimi-k2-instruct-0905'
    openai_model: str = 'gpt-4o'

    max_rows: int = 20
    max_cols: int = 5
    min_charts: int = 1
    max_charts: int = 4

    request_timeout_seconds: int = 40


settings = Settings()
