# -*- coding: utf-8 -*-
"""
Матриця прав. Чистий Python, без бази.

Ці перевірки виглядають тривіально, але кожна відповідає реальній діри,
знайденій під час аудиту, і саме такі помилки найлегше повернути назад
однією «нешкідливою» правкою словника.
"""
import pytest

from core.security import MANAGEMENT_ROLES, Permission, ROLE_PERMISSIONS


def test_director_and_hr_have_permissions():
    """
    Ролі director і hr жили в даних і у фільтрах запитів, але запису в
    ROLE_PERMISSIONS не мали. `.get(role, [])` тихо повертав порожній список,
    тому такий користувач отримував 403 на кожному захищеному маршруті —
    включно з панеллю, заради якої роль і заводили.
    """
    for role in ("director", "hr"):
        assert ROLE_PERMISSIONS.get(role), f"роль {role} лишилася без прав"
        assert Permission.VIEW_ALL_LOGS in ROLE_PERMISSIONS[role]


def test_worker_cannot_see_other_peoples_data():
    perms = ROLE_PERMISSIONS["worker"]
    assert Permission.VIEW_ALL_LOGS not in perms
    assert Permission.DOWNLOAD_EXCEL not in perms
    assert Permission.MANAGE_WAREHOUSE not in perms
    assert Permission.MANAGE_SYSTEM not in perms


@pytest.mark.parametrize("role", ["worker", "shift_supervisor", "hr"])
def test_warehouse_writes_are_not_granted_by_a_read_permission(role):
    """
    Записи складу колись були захищені правом на ЧИТАННЯ (VIEW_ALL_LOGS),
    яким володіє керівник зміни. Тобто будь-хто з доступом до звітів міг
    списати залишки в нуль. Право на запис тепер окреме.
    """
    perms = ROLE_PERMISSIONS[role]
    assert Permission.MANAGE_WAREHOUSE not in perms
    if role == "shift_supervisor":
        # Читання при цьому лишається — інакше зламали б звіти.
        assert Permission.VIEW_ALL_LOGS in perms


def test_only_top_roles_manage_the_system():
    holders = {r for r, p in ROLE_PERMISSIONS.items() if Permission.MANAGE_SYSTEM in p}
    assert holders == {"super_admin", "director"}


def test_management_roles_are_all_known():
    """MANAGEMENT_ROLES вимикає вхід без Telegram — там не має бути описки."""
    for role in MANAGEMENT_ROLES:
        assert role in ROLE_PERMISSIONS, f"{role} згаданий як керівний, але прав не має"


def test_admin_code_header_is_gone_from_the_codebase():
    """
    `curl -H 'admin-code: 001'` давав повні права super_admin: номери
    видаються послідовно, тож підібрати їх було справою одного запиту.

    Тест дивиться на дерево розбору, а не на текст: згадка в коментарі чи
    docstring — це пояснення історії й нікому не шкодить, а от рядок
    "admin-code" у виразі (наприклад, у Header(alias=...)) означає, що
    заголовок знову хтось читає.
    """
    import ast
    import pathlib

    root = pathlib.Path(__file__).resolve().parent.parent
    offenders = []

    # observability.py згадує заголовок у списку того, що ВИРІЗАЄТЬСЯ з подій
    # Sentry. Це протилежність вразливості, і прибирати згадку звідти не треба:
    # якщо колись хтось знову надішле такий заголовок, він хоча б не поїде
    # у зовнішній сервіс.
    ALLOWED = {root / "core" / "observability.py"}

    sources = [
        p for p in list((root / "api").rglob("*.py")) + list((root / "core").rglob("*.py"))
        if p not in ALLOWED
    ]

    for path in sources:
        tree = ast.parse(path.read_text(encoding="utf-8"))

        # Docstring-и — це задокументована історія, а не діючий код.
        docstrings = {
            id(node.body[0].value)
            for node in ast.walk(tree)
            if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
            and node.body
            and isinstance(node.body[0], ast.Expr)
            and isinstance(node.body[0].value, ast.Constant)
            and isinstance(node.body[0].value.value, str)
        }

        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Constant)
                and isinstance(node.value, str)
                and "admin-code" in node.value.lower()
                and id(node) not in docstrings
            ):
                offenders.append(f"{path.relative_to(root)}:{node.lineno}")

        # Окремо: параметр із такою назвою в сигнатурі маршруту.
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                names = [a.arg for a in node.args.args + node.args.kwonlyargs]
                if "admin_code" in names:
                    offenders.append(f"{path.relative_to(root)}:{node.lineno} ({node.name})")

    assert not offenders, f"admin-code повернувся в код: {offenders}"
