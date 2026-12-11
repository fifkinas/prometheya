"""
Hashing and verification of management passwords (PIN codes).

This module deliberately depends on neither FastAPI, nor JWT, nor the models:
it is imported by both the application and the Telegram bot (auth_bot.py), which
runs as a separate process. That way password verification exists in exactly one
place instead of being duplicated across two, as it used to be.

Why bcrypt directly rather than passlib: passlib 1.7.4 (last released in 2020)
is incompatible with bcrypt 5.x. On the very first .hash() call it dies with a
ValueError inside its own bug-detection routine (handlers/bcrypt.py:380).
Verified on this image: bcrypt 5.0.0 + passlib 1.7.4 -> exception.
"""

import hashlib
import hmac
import logging
from typing import Any

import bcrypt

from core.timeutils import now_kyiv

# A child of "prometheya": a bare name propagates to the handler-less root
# and every INFO line silently vanishes from app.log.
logger = logging.getLogger("prometheya.passwords")

# 12 rounds is a sensible balance for the plant's server (~0.25 s per check).
# That is enough to make brute-forcing a 4-digit PIN impractical even after a
# database leak: 10,000 candidates x 0.25 s is roughly 40 minutes per account.
BCRYPT_ROUNDS = 12

# bcrypt handles at most 72 bytes. Anything beyond that used to be silently
# discarded; in 5.x it raises. We truncate ourselves, predictably.
MAX_SECRET_BYTES = 72

# Length of a hex-encoded SHA-256. It is how legacy values are recognised.
_SHA256_HEX_LEN = 64

# The floor of a password somebody chooses («M2-20k», 03.10.2026). Every
# account that has a password at all is a password + Telegram bundle, so this
# is the management floor: a lost phone (which answers the second factor)
# plus four characters was one guess away from the account. Eight at the next
# set or change — first password, own change, a manager's change — and no
# forced reset: a shorter password already set keeps signing in, because the
# login path never reads this number. The station PIN (4-6 digits, typed at a
# table and forgotten in a minute) and the kiosk password are not passwords of
# a person and keep their own rules.
MIN_PASSWORD_LENGTH = 8
PASSWORD_TOO_SHORT = f"Пароль має містити щонайменше {MIN_PASSWORD_LENGTH} символів."


def password_too_short(plain: str) -> str | None:
    """The sentence a new password is refused with, or None when it is long enough."""
    return PASSWORD_TOO_SHORT if len(plain) < MIN_PASSWORD_LENGTH else None


def hash_secret(plain: str) -> str:
    """Returns the bcrypt hash of a password as a string ($2b$12$...)."""
    raw = plain.encode("utf-8")[:MAX_SECRET_BYTES]
    return bcrypt.hashpw(raw, bcrypt.gensalt(rounds=BCRYPT_ROUNDS)).decode("ascii")


def store_password(worker: Any, plain: str) -> None:
    """Give an account a password somebody chose, and stamp when («СК-52», P-187.2).

    The one writer of `workers.password_hash`: it takes the plain secret, so no
    caller can store an unhashed string, and it stamps `password_set_at`, which
    the card reads as «Пароль: задано {date}». The legacy pin goes with it, so
    no second credential stays usable beside the new one. Nothing else is
    touched: `password_reset_required`, the chat and the forced-change flag are
    the caller's own lines. Writes and does not commit.
    """
    worker.password_hash = hash_secret(plain)
    worker.pin_code = None
    worker.password_set_at = now_kyiv()


def drop_password(worker: Any) -> None:
    """Take the password off an account: the hash, the legacy pin and the stamp.

    The reset and «Це не я» call this. The stamp goes with the hash because
    `ck_workers_password_stamp_needs_password` refuses a date without a
    password. Writes and does not commit.
    """
    worker.password_hash = None
    worker.pin_code = None
    worker.password_set_at = None


def verify_secret(plain: str, hashed: str | None) -> bool:
    """Verifies a password against a bcrypt hash. Any format error -> False."""
    if not plain or not hashed:
        return False
    try:
        return bcrypt.checkpw(plain.encode("utf-8")[:MAX_SECRET_BYTES], hashed.encode("ascii"))
    except (ValueError, TypeError, UnicodeEncodeError):
        # A corrupt or foreign hash format is no reason to let someone in.
        return False


# Bcrypt of a value generated once and thrown away, at the same cost factor a
# real password is stored under. Nobody holds the plaintext and nothing is meant
# to match it -- its only job is to be something to check against when there is
# nothing to check against. Written down as a literal rather than hashed at
# import so that the very first call costs what every later one costs.
_DUMMY_HASH = "$2b$12$uExbryOmPoq8r.mYSx44seLoIGw3JUZwyLV/A3Ab3ogRErQgdYkdy"


def burn_verification_time(plain: str) -> bool:
    """Spend what a real check spends, and answer False.

    An answer that arrives in two milliseconds where a real account takes a
    quarter of a second has said «no such account» out loud, in exactly the
    words that were chosen not to say it. A caller with no hash to check
    against calls this instead, so both paths cost the same stopwatch reading.
    """
    verify_secret(plain, _DUMMY_HASH)
    return False


def looks_like_bcrypt(stored: str | None) -> bool:
    return stored is not None and stored.startswith(("$2a$", "$2b$", "$2y$"))


def legacy_secret_matches(plain: str, stored: str | None) -> bool:
    """
    Checks a password against the old format of the `pin_code` column.

    Historically it held one of two things: an unsalted SHA-256 or outright
    plaintext (the old check accepted both). An unsalted SHA-256 of 4 digits
    falls to a rainbow table instantly, so both formats are treated as
    compromised and accepted exactly once -- so that nobody is locked out of the
    system during the transition. Immediately afterwards the value moves to
    bcrypt (see verify_and_upgrade_secret).
    """
    if not plain or not stored:
        return False

    stored = stored.strip()
    if len(stored) == _SHA256_HEX_LEN:
        digest = hashlib.sha256(plain.encode("utf-8")).hexdigest()
        return hmac.compare_digest(digest, stored.lower())

    # Constant-time comparison even for plaintext: otherwise the difference in
    # response time reveals how many leading characters were guessed correctly.
    # Compared as UTF-8 bytes: compare_digest on `str` accepts ASCII only and
    # raises TypeError otherwise, so a Cyrillic password attempt against a
    # legacy plaintext pin answered 500 instead of False.
    return hmac.compare_digest(plain.encode("utf-8"), stored.encode("utf-8"))


async def verify_and_upgrade_secret(db: Any, worker: Any, plain: str) -> bool:
    """
    The single point where a management password is verified.

    Order:
      1. A bcrypt hash exists -> only that is checked. Old formats are no longer accepted.
      2. No hash -> accept the legacy `pin_code` value EXACTLY ONCE, immediately
         rehash it with bcrypt and erase `pin_code`.

    This lazy migration requires no password reissue: each foreman's first login
    moves their own row onto bcrypt, and until then login keeps working. Once
    everyone has been through, not one recoverable password is left in the
    database.

    `db` is an AsyncSession and `worker` a row of the workers table. The types are
    deliberately not imported, to keep this module dependency-free.
    """
    if not plain:
        return False

    if looks_like_bcrypt(worker.password_hash):
        return verify_secret(plain, worker.password_hash)

    if not legacy_secret_matches(plain, worker.pin_code):
        return False

    try:
        # Assigned directly and not through `store_password`: the password is
        # the same one, so its date is not today, and the stamp stays as it was.
        worker.password_hash = hash_secret(plain)
        worker.pin_code = None
        await db.commit()
        logger.info("[PASSWORD] Обліковий запис %s переведено на bcrypt.", worker.unique_code)
    except Exception as e:
        # The password is correct -- allow the login regardless. A failed rehash only
        # postpones the migration until the next login.
        await db.rollback()
        logger.error("[PASSWORD] Не вдалося перехешувати пароль %s: %s", worker.unique_code, e)

    return True
