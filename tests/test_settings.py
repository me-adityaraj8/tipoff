from tipoff.settings import Settings


def test_empty_lines_in_the_env_file_mean_not_set(tmp_path):
    env = tmp_path / ".env"
    env.write_text("TIPOFF_AI_KEY=\nTIPOFF_TELEGRAM_TOKEN=\nTIPOFF_SMTP_PORT=\nTIPOFF_CURRENCY=INR\n")
    settings = Settings(_env_file=env)

    assert settings.ai_key is None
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
    monkeypatch.setenv("TIPOFF_AI_KEY", "super-secret-key")
    settings = Settings(
        _env_file=None, telegram_token="super-secret-token", smtp_password="super-secret-word"
    )

    assert settings.ai_key.get_secret_value() == "super-secret-key"
    assert "super-secret" not in repr(settings)


def test_backup_models_are_a_list_without_the_first_model():
    assert Settings(_env_file=None).backups == ["openai/gpt-oss-20b", "qwen/qwen3.8-27b"]
    assert Settings(_env_file=None, model="a", backup_models=" b , a,, c").backups == ["b", "c"]
    assert Settings(_env_file=None, model="a", backup_models="a").backups == []
