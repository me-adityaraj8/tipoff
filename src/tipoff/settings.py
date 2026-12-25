"""Settings, read from the .env file. Everything has a default, so Tipoff runs without one."""

import os
import re
from typing import Self

from pydantic import Field, SecretStr, ValidationError, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from tipoff.models import Channel, Problem, in_plain_words


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="TIPOFF_", env_file=".env", env_ignore_empty=True, extra="ignore"
    )

    anthropic_api_key: SecretStr | None = Field(default=None, validation_alias="ANTHROPIC_API_KEY")
    model: str = "claude-opus-5-6"
    ai_limit_per_day: float = Field(default=0.50, ge=0)

    telegram_token: SecretStr | None = None
    telegram_chat_id: str | None = None
    smtp_host: str | None = None
    smtp_port: int = 587
    smtp_user: str | None = None
    smtp_password: SecretStr | None = None
    email_to: str | None = None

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

    @model_validator(mode="after")
    def _is_safe_online(self) -> Self:
        if self.address and not re.fullmatch(r"https://[\w.-]+(:\d+)?", self.address):
            raise ValueError(
                "TIPOFF_ADDRESS has to look like https://tipoff.example.com, with nothing after it"
            )
        if self.address and not self.password:
            raise ValueError(
                "TIPOFF_ADDRESS puts your page on the internet, so it needs a TIPOFF_PASSWORD too"
            )
        if self.password and len(self.password.get_secret_value()) < 12:
            raise ValueError("TIPOFF_PASSWORD needs at least 12 characters")
        return self

    @property
    def channels(self) -> list[Channel]:
        """The ways an alert can be sent right now."""
        ready: list[Channel] = ["browser"]
        if self.telegram_token and self.telegram_chat_id:
            ready.append("telegram")
        if self.smtp_host and self.email_to:
            ready.append("email")
        return ready

    def check_channels(self, wanted: list[Channel]) -> None:
        for channel in wanted:
            if channel not in self.channels:
                raise Problem(f"{channel} isn't set up yet. It needs a few lines in the .env file.")


def read_settings() -> Settings:
    try:
        return Settings()
    except ValidationError as mistake:
        raise Problem(f"There's a mistake in your .env file. {in_plain_words(mistake.errors())}") from None
