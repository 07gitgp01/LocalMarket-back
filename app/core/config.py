"""Configuration centralisée, chargée depuis l'environnement (.env en dev)."""

import json
from functools import lru_cache
from typing import Annotated, Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

_DEV_SECRET = "dev-insecure-secret-change-me"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # --- Application ---------------------------------------------------------
    APP_NAME: str = "LocalMarket API"
    VERSION: str = "1.0.0"
    ENVIRONMENT: Literal["development", "test", "staging", "production"] = "development"
    API_V1_PREFIX: str = "/api/v1"

    # --- Base de données -----------------------------------------------------
    DATABASE_URL: str = "postgresql+asyncpg://localmarket:localmarket@localhost:5432/localmarket"
    DB_POOL_SIZE: int = 10
    DB_MAX_OVERFLOW: int = 20
    DB_ECHO: bool = False

    # --- Sécurité ------------------------------------------------------------
    JWT_SECRET: str = _DEV_SECRET
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60
    REFRESH_TOKEN_EXPIRE_DAYS: int = 14
    PASSWORD_RESET_EXPIRE_MINUTES: int = 30
    # URL publique du front (liens dans les e-mails)
    FRONTEND_URL: str = "http://localhost:8080"
    # URL publique de l'API (pages servies par l'API, ex. caisse Wave simulée)
    API_PUBLIC_URL: str = "http://localhost:8000"
    # Liste séparée par des virgules (NoDecode : pas d'interprétation JSON implicite).
    CORS_ORIGINS: Annotated[list[str], NoDecode] = Field(default_factory=lambda: ["http://localhost:4200"])

    # --- Cache ---------------------------------------------------------------
    # Vide => cache mémoire local (dev / tests). En prod : redis://redis:6379/0
    REDIS_URL: str = ""
    CACHE_DEFAULT_TTL: int = 300

    # --- Limitation de débit (anti brute-force) ------------------------------
    RATE_LIMIT_ENABLED: bool = True

    # --- Logs ----------------------------------------------------------------
    LOG_LEVEL: str = "INFO"
    LOG_JSON: bool = True

    # --- Paiements -----------------------------------------------------------
    # "sandbox" simule les opérateurs ; "live" appelle les vraies API.
    PAYMENT_MODE: Literal["sandbox", "live"] = "sandbox"
    PAYMENT_WEBHOOK_SECRET: str = "dev-webhook-secret"
    PAYMENT_SANDBOX_OTP: str = "123456"
    ORANGE_MONEY_API_URL: str = ""
    ORANGE_MONEY_MERCHANT_ID: str = ""
    ORANGE_MONEY_API_KEY: str = ""  # mot de passe API marchand
    ORANGE_MONEY_API_USERNAME: str = ""
    MOOV_MONEY_API_URL: str = ""
    MOOV_MONEY_MERCHANT_ID: str = ""
    MOOV_MONEY_API_KEY: str = ""
    WAVE_API_URL: str = ""
    WAVE_API_KEY: str = ""
    WAVE_WEBHOOK_SECRET: str = ""
    # Réconciliation des paiements en attente (0 = désactivée ; cf. scripts.reconcile_payments)
    PAYMENT_RECONCILE_INTERVAL_SECONDS: int = 0
    PAYMENT_PENDING_TIMEOUT_MINUTES: int = 30

    # --- Médias -------------------------------------------------------------------
    # "local" : fichiers servis par l'API sous MEDIA_URL ; "s3" : bucket S3/MinIO/R2
    MEDIA_STORAGE: Literal["local", "s3"] = "local"
    MEDIA_ROOT: str = "media"
    MEDIA_URL: str = "/media"
    MEDIA_MAX_UPLOAD_MB: int = 8
    MEDIA_MAX_DIMENSION: int = 1600
    S3_BUCKET: str = ""
    S3_REGION: str = "auto"
    S3_ENDPOINT_URL: str = ""  # vide = AWS ; sinon MinIO / Cloudflare R2 / Backblaze
    S3_ACCESS_KEY_ID: str = ""
    S3_SECRET_ACCESS_KEY: str = ""
    S3_PUBLIC_BASE_URL: str = ""  # CDN ou URL publique du bucket

    # --- Marketplace ---------------------------------------------------------------
    MARKETPLACE_COMMISSION_RATE: float = 0.08  # commission plateforme sur le sous-total vendeur

    # --- Métier --------------------------------------------------------------
    DEFAULT_SHIPPING_FEE: int = 1000
    EXPRESS_SHIPPING_SURCHARGE: int = 1500
    FREE_SHIPPING_THRESHOLD: int = 50000

    @field_validator("DATABASE_URL", mode="before")
    @classmethod
    def _async_driver(cls, value: object) -> object:
        """Les hébergeurs (Render, Heroku…) fournissent `postgres://` ou `postgresql://` :
        on force le pilote asynchrone asyncpg utilisé par l'application."""
        if isinstance(value, str):
            for prefix in ("postgres://", "postgresql://"):
                if value.startswith(prefix):
                    return "postgresql+asyncpg://" + value[len(prefix) :]
        return value

    @field_validator("CORS_ORIGINS", mode="before")
    @classmethod
    def _split_origins(cls, value: object) -> object:
        if isinstance(value, str):
            if value.strip().startswith("["):
                return json.loads(value)
            return [o.strip() for o in value.split(",") if o.strip()]
        return value

    @property
    def is_production(self) -> bool:
        return self.ENVIRONMENT == "production"

    def unsafe_production_defaults(self) -> list[str]:
        """Liste les secrets restés à leur valeur de dev alors qu'on est en prod."""
        if not self.is_production:
            return []
        unsafe = []
        if self.JWT_SECRET == _DEV_SECRET:
            unsafe.append("JWT_SECRET")
        if self.PAYMENT_WEBHOOK_SECRET == "dev-webhook-secret":
            unsafe.append("PAYMENT_WEBHOOK_SECRET")
        return unsafe


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
