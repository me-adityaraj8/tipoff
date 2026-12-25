from tipoff.settings import Settings


def test_empty_lines_in_the_env_file_mean_not_set(tmp_path):
    env = tmp_path / ".env"
    env.write_text("ANTHROPIC_API_KEY=\nTIPOFF_TELEGRAM_TOKEN=\nTIPOFF_SMTP_PORT=\nTIPOFF_CURRENCY=INR\n")
    settings = Settings(_env_file=env)

    assert settings.anthropic_api_key is None
    assert settings.telegram_token is None
    assert settings.smtp_port == 587


def test_a_channel_is_ready_only_when_everything_it_needs_is_set():
    assert Settings(_env_file=None).channels == ["browser"]
    assert Settings(_env_file=None, telegram_token="t").channels == ["browser"]
    assert Settings(_env_file=None, telegram_token="t", telegram_chat_id="1").channels == [
        "browser",
        "telegram",
    ]
    assert Settings(_env_file=None, smtp_host="mail.example", email_to="me@example.com").channels == [
        "browser",
        "email",
    ]


def test_secrets_are_hidden_when_printed(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "super-secret-key")
    settings = Settings(
        _env_file=None, telegram_token="super-secret-token", smtp_password="super-secret-word"
    )

    assert settings.anthropic_api_key.get_secret_value() == "super-secret-key"
    assert "super-secret" not in repr(settings)
