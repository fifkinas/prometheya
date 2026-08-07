"""
Хешування та перевірка паролів (PIN-кодів) керівництва.

Модуль свідомо не залежить ані від FastAPI, ані від JWT, ані від моделей:
його імпортує і застосунок, і Telegram-бот (auth_bot.py), який працює
окремим процесом. Так логіка перевірки пароля існує в одному екземплярі,
а не дублюється у двох місцях, як було раніше.

Чому bcrypt напряму, а не passlib: passlib 1.7.4 (останній реліз — 2020 рік)
несумісний з bcrypt 5.x. На першому ж виклику .hash() він падає з
ValueError усередині власної процедури детекції багів (handlers/bcrypt.py:380).
Перевірено на цьому образі: bcrypt 5.0.0 + passlib 1.7.4 → виняток.
"""

import hashlib
import hmac
import logging

import bcrypt

logger = logging.getLogger("passwords")

# 12 раундів — розумний баланс для сервера заводу (~0.25 с на перевірку).
# Цього достатньо, щоб перебір 4-значного PIN був непрактичним навіть після
# витоку бази: 10 000 варіантів × 0.25 с ≈ 40 хвилин на один обліковий запис.
BCRYPT_ROUNDS = 12

# bcrypt працює максимум із 72 байтами. Раніше зайве мовчки відкидалося,
# у 5.x — виняток. Обрізаємо самі й передбачувано.
MAX_SECRET_BYTES = 72

# Довжина hex-представлення SHA-256. За нею впізнаємо застарілі значення.
_SHA256_HEX_LEN = 64


def hash_secret(plain: str) -> str:
    """Повертає bcrypt-хеш пароля у вигляді рядка ($2b$12$...)."""
    raw = plain.encode("utf-8")[:MAX_SECRET_BYTES]
    return bcrypt.hashpw(raw, bcrypt.gensalt(rounds=BCRYPT_ROUNDS)).decode("ascii")


def verify_secret(plain: str, hashed: str | None) -> bool:
    """Перевіряє пароль проти bcrypt-хеша. Будь-яка помилка формату → False."""
    if not plain or not hashed:
        return False
    try:
        return bcrypt.checkpw(plain.encode("utf-8")[:MAX_SECRET_BYTES], hashed.encode("ascii"))
    except (ValueError, TypeError, UnicodeEncodeError):
        # Пошкоджений або чужий формат хеша — це не привід пускати користувача.
        return False


def looks_like_bcrypt(stored: str | None) -> bool:
    return bool(stored) and stored.startswith(("$2a$", "$2b$", "$2y$"))


def legacy_secret_matches(plain: str, stored: str | None) -> bool:
    """
    Звіряє пароль зі старим форматом колонки `pin_code`.

    Історично там лежало одне з двох: несолений SHA-256 або взагалі відкритий
    текст (стара перевірка приймала обидва варіанти). Несолений SHA-256 від
    4 цифр розкривається райдужною таблицею миттєво, тому обидва формати
    вважаються скомпрометованими й приймаються рівно один раз — щоб під час
    переходу нікого не замкнути ззовні системи. Одразу після цього значення
    переїжджає в bcrypt (див. verify_and_upgrade_secret).
    """
    if not plain or not stored:
        return False

    stored = stored.strip()
    if len(stored) == _SHA256_HEX_LEN:
        digest = hashlib.sha256(plain.encode("utf-8")).hexdigest()
        return hmac.compare_digest(digest, stored.lower())

    # Порівняння сталого часу навіть для відкритого тексту: різниця в часі
    # відповіді інакше підказує, скільки перших символів вгадано.
    return hmac.compare_digest(plain, stored)


async def verify_and_upgrade_secret(db, worker, plain: str) -> bool:
    """
    Єдина точка перевірки пароля керівництва.

    Порядок:
      1. Є bcrypt-хеш → перевіряємо лише його. Старі формати вже не приймаються.
      2. Хеша немає → приймаємо застаріле значення `pin_code` РІВНО ОДИН РАЗ,
         одразу пересолюємо в bcrypt і стираємо `pin_code`.

    Такий «ледачий» перехід не вимагає розсилати паролі наново: перший вхід
    кожного бригадира сам переводить його запис на bcrypt, а до того моменту
    вхід продовжує працювати. Після переходу всіх у базі не лишається жодного
    відновлюваного пароля.

    `db` — AsyncSession, `worker` — рядок таблиці workers. Типи навмисне
    не імпортуються, щоб модуль лишався без залежностей.
    """
    if not plain:
        return False

    if looks_like_bcrypt(worker.password_hash):
        return verify_secret(plain, worker.password_hash)

    if not legacy_secret_matches(plain, worker.pin_code):
        return False

    try:
        worker.password_hash = hash_secret(plain)
        worker.pin_code = None
        await db.commit()
        logger.info("[PASSWORD] Обліковий запис %s переведено на bcrypt.", worker.unique_code)
    except Exception as e:
        # Пароль вірний — вхід дозволяємо в будь-якому разі. Невдале
        # перехешування лише відкладає перехід до наступного входу.
        await db.rollback()
        logger.error("[PASSWORD] Не вдалося перехешувати пароль %s: %s", worker.unique_code, e)

    return True
