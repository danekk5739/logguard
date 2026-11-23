"""Все настройки в одном месте. Остальной код получает Settings аргументом, а не читает окружение сам."""
import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    db_host: str = "localhost"
    db_port: int = 1433
    db_name: str = "logguard"
    db_user: str = "sa"
    db_password: str = ""
    journal_key: str = ""                  # общий ключ HMAC журналов: только в .env, в базу не попадает
    timezone: str = "Europe/Kaliningrad"   # часы оборудования и отчёты - местное время
    exchange_dir: str = "exchange"
    skew_minutes: int = 5                  # допустимое расхождение часов оборудования «вперёд»

    @classmethod
    def from_env(cls, env=None):
        env = os.environ if env is None else env
        return cls(
            db_host=env.get("DB_HOST", cls.db_host),
            db_port=int(env.get("DB_PORT", cls.db_port)),
            db_name=env.get("DB_NAME", cls.db_name),
            db_user=env.get("DB_USER", cls.db_user),
            db_password=env.get("DB_PASSWORD", cls.db_password),
            journal_key=env.get("JOURNAL_KEY", cls.journal_key),
            timezone=env.get("TZ_NAME", cls.timezone),
            exchange_dir=env.get("EXCHANGE_DIR", cls.exchange_dir),
            skew_minutes=int(env.get("SKEW_MINUTES", cls.skew_minutes)),
        )

    def key(self):
        """Ключ в байтах. Пустой или короткий ключ - ошибка настройки, а не «работаем без защиты»."""
        if len(self.journal_key) < 16:
            raise RuntimeError("JOURNAL_KEY не задан или короче 16 символов: задайте его в файле .env")
        return self.journal_key.encode()
