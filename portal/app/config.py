"""Portal configuration (12-factor, read from environment / deploy/.env)."""
from __future__ import annotations

import os
from functools import lru_cache
from typing import Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=os.environ.get("PORTAL_ENV_FILE"), extra="ignore")

    # mode
    # Fail closed: an unset PORTAL_MODE means prod (strict). Local runs must opt in explicitly.
    portal_mode: Literal["local", "prod"] = "prod"
    # Local only: expose /dev/outbox (shows OTP codes sent by console providers). Never honoured in prod.
    dev_outbox: bool = False

    # domains
    base_domain: str = "local.test"
    portal_host: str = "beta.local.test"
    admin_host: str = "admin.local.test"
    cookie_domain: str = ""           # e.g. ".example.com"; empty = host-only cookie
    cookie_secure: bool = True
    public_scheme: str = "https"

    # secrets
    secret_key: str = "dev-only-insecure-secret-key-change-me"

    # admins
    admin_identifiers: str = ""       # comma separated emails / E.164 numbers
    admin_notify_email: str = ""
    admin_notify_whatsapp: str = ""
    cf_access_team: str = ""
    cf_access_aud: str = ""

    # phone
    default_phone_region: str = "IN"

    # email
    email_provider: Literal["smtp", "console"] = "console"
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_starttls: bool = True
    mail_from: str = "Beta Portal <beta@local.test>"

    # whatsapp
    whatsapp_provider: Literal["meta", "console"] = "console"
    wa_graph_version: str = "v22.0"
    wa_phone_number_id: str = ""
    wa_access_token: str = ""
    wa_app_secret: str = ""
    wa_webhook_verify_token: str = ""
    wa_otp_template: str = "beta_otp"
    wa_otp_template_lang: str = "en"
    wa_notify_template: str = "beta_notify"
    wa_notify_template_lang: str = "en"

    # turnstile
    turnstile_site_key: str = ""
    turnstile_secret_key: str = ""

    # sessions / otp
    session_days: int = 7
    max_sessions_per_user: int = 5
    otp_ttl_seconds: int = 600
    otp_max_attempts: int = 5
    otp_resend_cooldown_seconds: int = 60
    otp_daily_code_cap: int = 15      # codes per contact+purpose per 24h (limits spam and message cost)
    otp_daily_attempt_cap: int = 20   # wrong guesses per contact+purpose per 24h, across codes

    # stats
    digest_schedule: str = "1 08"     # "<isoweekday> <hour>" local time; empty disables
    usage_event_retention_days: int = 90

    # paths
    db_path: str = Field(default="./data/portal.db")
    apps_file: str = Field(default="../deploy/apps.yml")
    tz: str = "UTC"

    @field_validator("cookie_domain", "portal_host", "admin_host", "base_domain", mode="before")
    @classmethod
    def _strip(cls, v: str) -> str:
        return (v or "").strip()

    @property
    def is_local(self) -> bool:
        return self.portal_mode == "local"

    @property
    def admin_list(self) -> list[str]:
        return [a.strip() for a in self.admin_identifiers.split(",") if a.strip()]

    @property
    def portal_url(self) -> str:
        return f"{self.public_scheme}://{self.portal_host}"

    @property
    def admin_url(self) -> str:
        return f"{self.public_scheme}://{self.admin_host}"

    def app_url(self, slug: str) -> str:
        return f"{self.public_scheme}://{slug}.{self.base_domain}"

    @model_validator(mode="after")
    def _prod_guard(self) -> "Settings":
        """Refuse to start an insecure production configuration."""
        if self.portal_mode != "prod":
            return self
        problems: list[str] = []
        if len(self.secret_key) < 32 or self.secret_key.startswith("dev-only") or "change-me" in self.secret_key:
            problems.append("SECRET_KEY must be a random value of at least 32 characters (openssl rand -hex 32)")
        if self.email_provider == "console":
            problems.append("EMAIL_PROVIDER=console is not allowed in prod")
        if self.whatsapp_provider == "console":
            problems.append("WHATSAPP_PROVIDER=console is not allowed in prod")
        if not self.turnstile_secret_key or not self.turnstile_site_key:
            problems.append("TURNSTILE_SITE_KEY / TURNSTILE_SECRET_KEY are required in prod")
        if not self.cookie_secure:
            problems.append("COOKIE_SECURE must be true in prod")
        if not self.cookie_domain.startswith("."):
            problems.append("COOKIE_DOMAIN must start with '.' (e.g. .example.com) so apps share the login")
        if not self.admin_list:
            problems.append("ADMIN_IDENTIFIERS must list at least one admin")
        if not self.admin_notify_email:
            problems.append("ADMIN_NOTIFY_EMAIL is required")
        if self.public_scheme != "https":
            problems.append("PUBLIC_SCHEME must be https in prod")
        if self.whatsapp_provider == "meta":
            missing = [n for n, v in (("WA_PHONE_NUMBER_ID", self.wa_phone_number_id), ("WA_ACCESS_TOKEN", self.wa_access_token),
                                      ("WA_APP_SECRET", self.wa_app_secret)) if not v]
            if missing:
                problems.append("WhatsApp is the primary sign-in channel; set " + ", ".join(missing))
        if self.email_provider == "smtp" and not self.smtp_host:
            problems.append("SMTP_HOST is required when EMAIL_PROVIDER=smtp")
        if bool(self.cf_access_team) != bool(self.cf_access_aud):
            problems.append("CF_ACCESS_TEAM and CF_ACCESS_AUD must be set together (or both left empty)")
        if not (60 <= self.otp_ttl_seconds <= 900):
            problems.append("OTP_TTL_SECONDS must be between 60 and 900")
        if not (3 <= self.otp_max_attempts <= 10):
            problems.append("OTP_MAX_ATTEMPTS must be between 3 and 10")
        if not (1 <= self.session_days <= 30):
            problems.append("SESSION_DAYS must be between 1 and 30")
        for label, host in (("PORTAL_HOST", self.portal_host), ("ADMIN_HOST", self.admin_host)):
            if not host.endswith("." + self.base_domain):
                problems.append(f"{label} must be a subdomain of BASE_DOMAIN")
        if self.portal_host == self.admin_host:
            problems.append("PORTAL_HOST and ADMIN_HOST must differ")
        if self.cookie_domain.lstrip(".") != self.base_domain:
            problems.append("COOKIE_DOMAIN must be '.' + BASE_DOMAIN")
        if problems:
            raise ValueError("Refusing to start in prod mode:\n  - " + "\n  - ".join(problems))
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
