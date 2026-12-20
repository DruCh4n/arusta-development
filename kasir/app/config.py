"""All settings come from the environment. Secrets never live in code."""
import os
from dataclasses import dataclass


def _bool(name: str, default: bool = False) -> bool:
    v = os.environ.get(name)
    return default if v is None else v.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    env: str
    database_url: str          # runtime login: kasir_app (no BYPASSRLS, not an owner)
    owner_database_url: str    # kasir_owner: migrations only
    admin_database_url: str    # superuser / postgres: bootstrap only (creates roles)
    secret_key: str
    serverless: bool
    session_days: int
    tunnel_metrics_url: str    # cloudflared metrics (compose profile "phone"); /connect reads the quick-tunnel URL

    @property
    def production(self) -> bool:
        return self.env == "production"


def load() -> Settings:
    env = os.environ.get("APP_ENV", "development")
    secret = os.environ.get("SECRET_KEY", "")
    if not secret:
        if env == "production":
            raise RuntimeError("SECRET_KEY must be set in production")
        secret = "dev-only-not-secret"
    return Settings(
        env=env,
        database_url=os.environ.get("DATABASE_URL", "postgresql+psycopg://kasir_app:kasir_app@127.0.0.1:5433/kasir"),
        owner_database_url=os.environ.get("DATABASE_OWNER_URL", "postgresql+psycopg://kasir_owner:kasir_owner@127.0.0.1:5433/kasir"),
        admin_database_url=os.environ.get("DATABASE_ADMIN_URL", "postgresql+psycopg://postgres@127.0.0.1:5433/postgres"),
        secret_key=secret,
        serverless=_bool("SERVERLESS", bool(os.environ.get("VERCEL"))),
        session_days=int(os.environ.get("SESSION_DAYS", "14")),
        tunnel_metrics_url=os.environ.get("TUNNEL_METRICS_URL", ""),
    )


settings = load()
