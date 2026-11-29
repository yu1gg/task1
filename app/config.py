from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "AI 职业发展平台"
    app_env: str = "local"
    database_url: str = "sqlite:///./data/app.db"
    session_secret: str | None = Field(default=None, repr=False)
    local_ai_health_token: str | None = Field(default=None, repr=False)
    session_cookie_secure: bool = False
    teacher_invite_code: str = ""
    data_dir: Path = Path("data")
    deepseek_api_key: str = ""
    deepseek_base_url: str = "https://api.deepseek.com"
    llm_model: str = "deepseek-chat"
    llm_timeout_seconds: float = 60.0
    llm_max_retries: int = 2
    llm_structured_output: bool = False
    siliconflow_api_key: str = ""
    speech_base_url: str = "https://api.siliconflow.cn/v1"
    asr_model: str = "FunAudioLLM/SenseVoiceSmall"
    tts_model: str = "FunAudioLLM/CosyVoice2-0.5B"
    tts_voice: str = "FunAudioLLM/CosyVoice2-0.5B:alex"
    speech_timeout_seconds: float = Field(default=60, gt=0, le=180)
    speech_max_retries: int = Field(default=2, ge=0, le=2)
    ffmpeg_path: str = "ffmpeg"
    ffprobe_path: str = "ffprobe"
    interview_question_count: int = Field(default=5, ge=5, le=8)
    interview_worker_enabled: bool = True
    interview_retention_days: int = Field(default=30, ge=1, le=3650)
    interview_media_min_free_mib: int = Field(default=512, ge=1)
    resume_export_worker_enabled: bool = True
    quota_resume_daily: int = Field(default=10, ge=1)
    quota_interview_daily: int = Field(default=5, ge=1)
    quota_explanation_daily: int = Field(default=30, ge=1)
    quota_export_items_daily: int = Field(default=30, ge=1)
    quota_job_skills_daily: int = Field(default=10, ge=1)
    quota_export_active: int = Field(default=3, ge=1)
    quota_export_burst: int = Field(default=10, ge=1)
    quota_interview_retry_burst: int = Field(default=10, ge=1)
    quota_interview_retry_daily: int = Field(default=20, ge=1)


settings = Settings()
