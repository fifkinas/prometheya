"""The workers' sign-in words, as plan P-187.6 fixed them («СК-55», 11.12.2026).

On 09.12.2026 the sign-in cost two people about two hours, partly because
screens named no next step or promised what nobody would do. Every sentence
below is the design's, word for word; this file holds each one where it
lives. Backend sentences are read by import; frontend ones by reading the
source as text, as `test_codemap.py` reads the map.

What it also refuses: «відскануйте новий код з екрана» back on a path that
says the screen shows no code (E1), a long dash in any of these sentences
(owner, 10.12.2026), and the words P-187.5 says never to use on the screens
this row touched.
"""

import json
import re
from pathlib import Path

import pytest

from services import auth_service, table_login, worker_badges, worker_devices

E1 = "Екран столу не показує код? Увійдіть паролем для столу чи бейджем або покличте бригадира."
E3 = "Бейдж не діє. Зверніться до бригадира."
E4 = (
    "Сайт не знайшов цей номер. Перевірте цифри. Якщо все правильно - зверніться до "
    "бригадира або у відділ кадрів."
)
E5 = "Немає старого телефону? Підтвердити може бригадир зі свого екрана."
E9 = "Не входить - що робити?"
E10 = "Пароль для столу задають у «Мій профіль» на телефоні або у відділі кадрів."

RESCAN = "відскануйте новий код з екрана"
LONG_DASHES = ("—", "–", "--")

# The frontend files E1 changed: none may tell a dark screen to scan again.
E1_FILES = (
    "Frontend/src/features/auth/signInWords.ts",
    "Frontend/src/features/auth/hooks/useWorkerAuth.ts",
    "Frontend/src/features/workplace/TableSeatScreen.tsx",
)
# The screens this row touched, for P-187.5's «never» column.
TOUCHED_SCREENS = (
    "Frontend/src/features/auth/signInWords.ts",
    "Frontend/src/features/auth/UnifiedLogin.tsx",
    "Frontend/src/features/auth/NewPhoneScreen.tsx",
    "Frontend/src/features/auth/hooks/useWorkerAuth.ts",
    "Frontend/src/features/workplace/StationLoginModal.tsx",
    "Frontend/src/features/workplace/TableSeatScreen.tsx",
)
NEVER = ("PIN-код", "пін-код", "прив'язка", "прив'язати", "Успішно!")


def _repo_root() -> Path | None:
    """The checkout, or None inside the backend image (no `Frontend/` there)."""
    for candidate in Path(__file__).resolve().parents:
        if (candidate / "docker-compose.yml").is_file():
            return candidate
    return None


@pytest.fixture(scope="module")
def root() -> Path:
    found = _repo_root()
    if found is None:
        pytest.skip("Frontend/ is not in the backend image -- run pytest from a checkout")
    return found


def _source(root: Path, path: str) -> str:
    return (root / path).read_text(encoding="utf-8")


def _ts_constant(text: str, name: str) -> str:
    """The value of `export const NAME = '…';` in a TypeScript file."""
    match = re.search(rf"export const {name} =\s*'([^']*)';", text)
    assert match, f"{name} is not a single-quoted export any more"
    return match.group(1)


# --------------------------------------------------------------------------
# The backend's sentences
# --------------------------------------------------------------------------


def test_a_dark_screen_names_the_ways_in_that_need_no_screen():
    assert auth_service.SCREEN_GONE == E1
    # One sentence for every door a table code goes through.
    assert table_login.SCREEN_GONE is auth_service.SCREEN_GONE
    assert RESCAN not in auth_service.SCREEN_GONE.lower()


def test_a_used_code_still_says_to_scan_again():
    # That screen has already drawn the next code, so the old advice is right.
    assert RESCAN in table_login.CODE_USED


def test_a_dead_badge_promises_no_new_one():
    assert worker_badges.BADGE_REFUSED == E3
    assert "Новий" not in worker_badges.BADGE_REFUSED


def test_an_unknown_number_reads_the_same_whoever_it_was():
    assert auth_service.NUMBER_NOT_FOUND == E4
    # The unknown and the archived number share the constant; no literal is left.
    source = Path(auth_service.__file__).read_text(encoding="utf-8")
    assert "Користувача не знайдено" not in source
    assert source.count("detail=NUMBER_NOT_FOUND") == 2


def test_the_old_phone_line_names_the_foreman():
    line = worker_devices.VIA_LINES[worker_devices.VIA_DEVICE]
    assert line.endswith(E5)
    assert "«Мій профіль» → «Пристрої»" in line


def test_no_sentence_here_carries_a_long_dash():
    sentences = [
        auth_service.SCREEN_GONE,
        auth_service.NUMBER_NOT_FOUND,
        worker_badges.BADGE_REFUSED,
        *worker_devices.VIA_LINES.values(),
        E9,
        E10,
    ]
    for sentence in sentences:
        assert not any(dash in sentence for dash in LONG_DASHES), sentence


# --------------------------------------------------------------------------
# The frontend's sentences
# --------------------------------------------------------------------------


def test_the_phone_falls_back_on_the_servers_own_words(root):
    words = _source(root, "Frontend/src/features/auth/signInWords.ts")
    assert _ts_constant(words, "SCREEN_SHOWS_NO_CODE") == auth_service.SCREEN_GONE
    assert _ts_constant(words, "NUMBER_NOT_FOUND") == auth_service.NUMBER_NOT_FOUND
    assert _ts_constant(words, "HELP_LINK") == E9
    assert _ts_constant(words, "WHERE_THE_TABLE_PASSWORD_IS_SET") == E10


def test_each_sentence_is_drawn_where_the_design_put_it(root):
    def uses(path: str, *names: str) -> None:
        text = _source(root, path)
        for name in names:
            assert re.search(rf"\b{name}\b", text), f"{path} no longer draws {name}"

    uses("Frontend/src/features/auth/hooks/useWorkerAuth.ts", "SCREEN_SHOWS_NO_CODE")
    uses("Frontend/src/features/auth/hooks/useWorkerAuth.ts", "NUMBER_NOT_FOUND")
    uses("Frontend/src/features/workplace/TableSeatScreen.tsx", "SCREEN_SHOWS_NO_CODE")
    # E9: the worker's «Потрібен код з екрана столу» and the new phone's wait.
    uses("Frontend/src/features/auth/UnifiedLogin.tsx", "HELP_LINK", "HelpLink")
    uses("Frontend/src/features/auth/NewPhoneScreen.tsx", "HelpLink")
    # E10: the password form, and the «QR входу» window above its button.
    uses("Frontend/src/features/workplace/StationLoginModal.tsx", "WHERE_THE_TABLE_PASSWORD_IS_SET")
    uses("Frontend/src/features/stations/StationChromeLayer.tsx", "WHERE_THE_TABLE_PASSWORD_IS_SET")
    login = _source(root, "Frontend/src/features/auth/UnifiedLogin.tsx")
    assert 'href="/help"' in login


def test_a_dark_screen_is_never_told_to_scan_again_on_the_phone(root):
    for path in E1_FILES:
        assert RESCAN not in _source(root, path).lower(), path


def test_the_guide_says_what_the_screens_say(root):
    guide = json.loads(_source(root, "Frontend/src/features/guide/guide.uk.json"))
    cards = {card["id"]: card for card in guide["cards"]}

    def sees(card_id: str) -> list[str]:
        return [entry["text"] for entry in cards[card_id].get("sees", [])]

    assert E1 in sees("login-code-failed")
    assert E3 in sees("login-badge")
    assert E4 in sees("login-unknown")
    text = _source(root, "Frontend/src/features/guide/guide.uk.json")
    # E12: the guide promised a new badge too.
    assert "Новий видає" not in text
    assert "Новий бейдж" not in text
    assert "Вашого номера немає в системі" not in text


def test_the_touched_screens_keep_one_name_for_each_thing(root):
    for path in TOUCHED_SCREENS:
        text = _source(root, path)
        for word in NEVER:
            assert word not in text, f"{path} says «{word}» (P-187.5)"
