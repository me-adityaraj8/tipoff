"""Settings, read from the .env file. Everything has a default, so Tipoff runs without one."""

import os
import re
from typing import Literal, Self

from pydantic import Field, SecretStr, ValidationError, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from tipoff.models import Channel, Problem, in_plain_words


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="TIPOFF_", env_file=".env", env_ignore_empty=True, extra="ignore"
    )

    ai_key: SecretStr | None = None
    ai_address: str = "https://api.groq.com/openai/v1"  # or any provider with the same form of API
    model: str = "openai/gpt-oss-120b"
    backup_models: str = "openai/gpt-oss-20b, qwen/qwen3.8-27b"  # asked when the first is used up, in order
    judge: Literal["single", "team"] = "single"  # one agent, or several that check each other. See team.py
    ai_tokens_per_day: int = Field(default=200_000, ge=0)  # for each model

    langfuse_public_key: str | None = None  # records what the AI does, step by step. See tracing.py
    langfuse_secret_key: SecretStr | None = None
    langfuse_address: str = "https://cloud.langfuse.com"  # in the EU. Each region has its own accounts

    telegram_token: SecretStr | None = None
    telegram_chat_id: str | None = None
    smtp_host: str | None = None
    smtp_port: int = 587
    smtp_user: str | None = None
    smtp_password: SecretStr | None = None
    email_to: str | None = None
    brevo_key: SecretStr | None = None  # sends email over the web, for hosts that block mail servers
    email_from: str | None = None  # the address emails come from. Brevo has to know that it's yours

    serpapi_key: SecretStr | None = None  # for flights, hotels and event searches

    big_shops: bool = True  # whether to read big shops too. Their product lists take a minute to load

    country: str = "IN"
    currency: str = "INR"
    check_every_hours: int = Field(default=6, ge=1, le=168)

    database_url: str = "postgresql://tipoff:tipoff@127.0.0.1:5434/tipoff"
    port: int = 8321
    host: str = "127.0.0.1"  # only this computer can reach it. compose.yaml sets another one, see there
    page_host: str = "127.0.0.1"  # where the checks find the practice shop. In compose.yaml it's "page"

    # Where the page is on the internet, such as https://tipoff.example.com. Render says so by itself.
    address: str | None = Field(default_factory=lambda: os.environ.get("RENDER_EXTERNAL_URL"))
    password: SecretStr | None = None

    accounts: bool = False  # whether people can sign up, each with watches of their own
    owner_email: str | None = None  # who gets the watches from before there were accounts
    most_people: int = Field(default=100, ge=1)

    @model_validator(mode="after")
    def _is_safe_online(self) -> Self:
        if self.address and not re.fullmatch(r"https://[\w.-]+(:\d+)?", self.address):
            raise ValueError(
                "TIPOFF_ADDRESS has to look like https://tipoff.example.com, with nothing after it"
            )
        if self.accounts and not self.can_mail:
            raise ValueError(
                "TIPOFF_ACCOUNTS lets people sign up by email, so it needs TIPOFF_BREVO_KEY and "
                "TIPOFF_EMAIL_FROM, or a mail server"
            )
        if self.address and not self.password and not self.accounts:
            raise ValueError(
                "TIPOFF_ADDRESS puts your page on the internet, so it needs a TIPOFF_PASSWORD too"
            )
        if self.password and len(self.password.get_secret_value()) < 12:
            raise ValueError("TIPOFF_PASSWORD needs at least 12 characters")
        return self

    @property
    def backups(self) -> list[str]:
        names = [name.strip() for name in self.backup_models.split(",")]
        return [name for name in names if name and name != self.model]

    @property
    def channels(self) -> list[Channel]:
        """The ways an alert can be sent right now."""
        if self.accounts:  # to the address of each account. Telegram is one person's own chat
            return ["browser", "email"]
        ready: list[Channel] = ["browser"]
        if self.telegram_token and self.telegram_chat_id:
            ready.append("telegram")
        if self.can_mail and self.email_to:
            ready.append("email")
        return ready

    @property
    def can_mail(self) -> bool:
        return bool((self.brevo_key and self.email_from) or (self.smtp_host and self.sender))

    @property
    def sender(self) -> str | None:
        """The address that emails come from."""
        user = self.smtp_user if self.smtp_user and "@" in self.smtp_user else None
        return self.email_from or user or self.email_to

    def check_channels(self, wanted: list[Channel]) -> None:
        for channel in wanted:
            if channel not in self.channels:
                raise Problem(f"{channel} isn't set up yet. It needs a few lines in the .env file.")


def read_settings() -> Settings:
    try:
        return Settings()
    except ValidationError as mistake:
        raise Problem(f"There's a mistake in your .env file. {in_plain_words(mistake.errors())}") from None
