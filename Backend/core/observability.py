"""
Підключення Sentry на бекенді.

Вмикається лише за наявності SENTRY_DSN. Без змінної модуль нічого не робить
і нічого не тягне по мережі — так на заводі можна працювати взагалі без
зовнішнього сервісу, а ввімкнути його потім однією змінною в GitHub Variables.

Навіщо: нічні задачі (експорт о 17:40, бекап о 04:00, очищення о 03:00)
виконуються без жодного глядача. Досі єдиним слідом аварії був рядок
у файлі логів усередині контейнера — тобто про поламану ніч дізнавалися
через дні, коли не сходився звіт.
"""

import os

from core.logger import logger

SENTRY_DSN = os.getenv("SENTRY_DSN", "").strip()

# Частка трасувань продуктивності. За замовчуванням 0: заводу потрібні помилки,
# а не профілювання, і зайвий трафік тут ні до чого.
SENTRY_TRACES_SAMPLE_RATE = float(os.getenv("SENTRY_TRACES_SAMPLE_RATE", "0"))
SENTRY_ENVIRONMENT = os.getenv("SENTRY_ENVIRONMENT", "production")


def _scrub(event, _hint):
    """
    Прибирає з події все, що не має залишати завод.

    Sentry за замовчуванням прикладає заголовки й cookie — а там наша
    сесійна cookie worker_code, тобто дійсний токен доступу.
    """
    request = event.get("request") or {}

    headers = request.get("headers")
    if isinstance(headers, dict):
        for name in list(headers):
            if name.lower() in ("cookie", "authorization", "admin-code", "x-real-ip"):
                headers[name] = "[відрізано]"

    request.pop("cookies", None)
    if request:
        event["request"] = request

    return event


def init_sentry() -> bool:
    if not SENTRY_DSN:
        logger.info("[SENTRY] SENTRY_DSN не задано — моніторинг помилок вимкнено.")
        return False

    try:
        import sentry_sdk
        from sentry_sdk.integrations.fastapi import FastApiIntegration
        from sentry_sdk.integrations.starlette import StarletteIntegration
    except ImportError:
        logger.warning("[SENTRY] Пакет sentry-sdk не встановлено — моніторинг вимкнено.")
        return False

    sentry_sdk.init(
        dsn=SENTRY_DSN,
        environment=SENTRY_ENVIRONMENT,
        traces_sample_rate=SENTRY_TRACES_SAMPLE_RATE,
        # PII не надсилаємо: у запитах ПІБ, телефони й табельні номери людей.
        send_default_pii=False,
        before_send=_scrub,
        integrations=[StarletteIntegration(), FastApiIntegration()],
    )
    logger.info("[SENTRY] Моніторинг помилок увімкнено (%s).", SENTRY_ENVIRONMENT)
    return True


def report(exc: BaseException, **context) -> None:
    """
    Надіслати аварію фонової задачі.

    Викликається з планувальника: там немає ні запиту, ні користувача,
    тому контекст додаємо руками. Якщо Sentry вимкнено — просто нічого
    не робимо, лог уже написаний на місці виклику.
    """
    if not SENTRY_DSN:
        return
    try:
        import sentry_sdk
        with sentry_sdk.push_scope() as scope:
            for key, value in context.items():
                scope.set_tag(key, str(value))
            sentry_sdk.capture_exception(exc)
    except Exception as e:
        logger.debug("[SENTRY] Не вдалося надіслати подію: %s", e)
