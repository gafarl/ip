"""Application settings, read from GBO_* environment variables.

Safety defaults: if GBO_ENV is not set the app assumes **production**, and the
development authentication mode is refused in staging and production.
"""

from __future__ import annotations

from enum import StrEnum
from pathlib import Path
from typing import Literal

from pydantic import SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[3]


class Environment(StrEnum):
    development = "development"
    test = "test"
    staging = "staging"
    production = "production"


class AuthMode(StrEnum):
    oidc = "oidc"
    dev = "dev"


class InsecureConfigurationError(RuntimeError):
    """Raised when a configuration would weaken security in a protected environment."""


def _csv(value: str) -> tuple[str, ...]:
    return tuple(item.strip() for item in value.split(",") if item.strip())


# Development/test only: lets links and upload URLs work locally without a configured key.
# Refused in staging and production (a real GBO_SIGNING_KEY is required there).
_DEV_SIGNING_KEY = "gbo-ip-development-signing-key-not-for-production"


class DeliverySettings(BaseSettings):
    """Settings shared by the API and the worker for links, files and WhatsApp (phase 4b).

    The worker reads only these, so it needs no identity-provider configuration.
    """

    model_config = SettingsConfigDict(env_prefix="GBO_", env_file=".env", extra="ignore")

    env: Environment = Environment.production
    # HMAC key for confirmation-link tokens and signed upload URLs (>= 32 characters).
    signing_key: SecretStr | None = None
    # Address of the web app; customer links point at {public_web_url}/confirm/{token}.
    public_web_url: str = "http://localhost:3000"
    confirmation_link_hours: int = 72
    # WhatsApp provider: "log" is a development fake that sends nothing; "none" disables
    # sending. A real BSP adapter is added once D11 (the provider) is decided.
    whatsapp_provider: Literal["log", "none"] | None = None
    # File storage: "local" keeps files on this machine (development/test only).
    file_storage_backend: Literal["local", "none"] | None = None
    file_storage_dir: Path = REPO_ROOT / ".data" / "files"
    max_upload_bytes: int = 10 * 1024 * 1024
    upload_url_minutes: int = 15
    # Public confirmation endpoints: requests per client address per 10 minutes.
    public_rate_limit: int = 30

    @property
    def is_protected_env(self) -> bool:
        return self.env in (Environment.staging, Environment.production)

    @property
    def signing_secret(self) -> bytes:
        if self.signing_key is not None:
            return self.signing_key.get_secret_value().encode()
        return _DEV_SIGNING_KEY.encode()

    @property
    def whatsapp(self) -> str:
        return self.whatsapp_provider or ("none" if self.is_protected_env else "log")

    @property
    def file_storage(self) -> str:
        return self.file_storage_backend or ("none" if self.is_protected_env else "local")

    @model_validator(mode="after")
    def _validate_delivery(self) -> DeliverySettings:
        if self.signing_key is not None and len(self.signing_key.get_secret_value()) < 32:
            raise InsecureConfigurationError("GBO_SIGNING_KEY must be at least 32 characters.")
        if self.is_protected_env:
            if self.signing_key is None:
                raise InsecureConfigurationError(
                    f"GBO_SIGNING_KEY is required when GBO_ENV={self.env.value}."
                )
            if self.whatsapp_provider == "log":
                raise InsecureConfigurationError(
                    "The log-only WhatsApp provider is for development and test only."
                )
            if self.file_storage_backend == "local":
                raise InsecureConfigurationError(
                    "Local file storage is for development and test only."
                )
            if not self.public_web_url.startswith("https://"):
                raise InsecureConfigurationError("GBO_PUBLIC_WEB_URL must use https.")
        if not 1 <= self.confirmation_link_hours <= 336:
            raise ValueError("GBO_CONFIRMATION_LINK_HOURS must be between 1 and 336.")
        return self


class Settings(DeliverySettings):
    model_config = SettingsConfigDict(env_prefix="GBO_", env_file=".env", extra="ignore")

    app_version: str = "0.1.0"
    database_url: str = "postgresql+psycopg://gbo:gbo@localhost:5432/gbo_ip"
    migrations_path: Path = REPO_ROOT / "database" / "migrations"

    auth_mode: AuthMode = AuthMode.oidc
    oidc_issuer: str | None = None
    oidc_audience: str | None = None
    oidc_jwks_url: str | None = None
    oidc_algorithms: str = "RS256"
    # Roles that require an MFA-authenticated token (OIDC `amr` claim).
    mfa_required_roles: str = "super_admin,finance"
    mfa_amr_values: str = "mfa,otp,hwk"

    idempotency_ttl_hours: int = 24
    log_level: str = "INFO"
    log_json: bool = True

    @property
    def oidc_algorithm_list(self) -> tuple[str, ...]:
        return _csv(self.oidc_algorithms)

    @property
    def mfa_required_role_set(self) -> frozenset[str]:
        return frozenset(_csv(self.mfa_required_roles))

    @property
    def mfa_amr_value_set(self) -> frozenset[str]:
        return frozenset(_csv(self.mfa_amr_values))

    @model_validator(mode="after")
    def _validate_security(self) -> Settings:
        if self.auth_mode is AuthMode.dev and self.is_protected_env:
            raise InsecureConfigurationError(
                f"GBO_AUTH_MODE=dev is not allowed when GBO_ENV={self.env.value}. "
                "Development authentication may only run in development or test."
            )
        if self.auth_mode is AuthMode.oidc and not (self.oidc_issuer and self.oidc_audience):
            raise ValueError("GBO_AUTH_MODE=oidc requires GBO_OIDC_ISSUER and GBO_OIDC_AUDIENCE.")
        if self.auth_mode is AuthMode.oidc and "none" in {
            a.lower() for a in self.oidc_algorithm_list
        }:
            raise InsecureConfigurationError("The 'none' JWT algorithm is not permitted.")
        return self
