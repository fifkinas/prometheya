# -*- coding: utf-8 -*-
"""
Негативні перевірки автентифікації — по одній на кожну діру з Фази 1.

Позитивний шлях («керівник заходить і бачить панель») ламається помітно.
Ламається непомітно якраз протилежне: коли захист тихо перестає працювати
і сторонній починає отримувати 200 там, де має бути 401.
"""
import pytest

from core.security import create_access_token

pytestmark = pytest.mark.db

# Маршрути, які колись були відкриті взагалі без перевірки. Кожен із них
# дозволяв або переписати табель (тобто зарплату), або дізнатися поіменно,
# хто на лікарняному.
PROTECTED_GET_ROUTES = [
    "/api/v1/foreman/shift/1/readonly",
    "/api/v1/foreman/workers",
    "/api/v1/foreman/shift/current",
    "/api/v1/director/action-logs",
    "/api/v1/admin/leaderboard",
]


@pytest.mark.parametrize("route", PROTECTED_GET_ROUTES)
async def test_route_rejects_anonymous(client, route):
    resp = await client.get(route)
    assert resp.status_code == 401, f"{route} віддав {resp.status_code} без cookie"


@pytest.mark.parametrize("route", PROTECTED_GET_ROUTES)
async def test_route_rejects_admin_code_header(client, route):
    """
    Найдешевша атака з усіх: табельні номери послідовні, тож заголовок
    `admin-code: 001` колись давав права super_admin без пароля.
    """
    resp = await client.get(route, headers={"admin-code": "001"})
    assert resp.status_code == 401, f"{route} усе ще довіряє заголовку admin-code"


async def test_forged_cookie_is_rejected(client):
    resp = await client.get(
        "/api/v1/foreman/workers",
        headers={"Cookie": "worker_code=not-a-real-token"},
    )
    assert resp.status_code == 401


async def test_token_signed_with_another_key_is_rejected(client, make_worker):
    """Токен із правильною структурою, але чужим підписом, не має проходити."""
    import jwt

    worker = await make_worker(role="super_admin")
    forged = jwt.encode({"sub": worker.unique_code}, "wrong-secret-key-" + "x" * 32, algorithm="HS256")

    resp = await client.get("/api/v1/foreman/workers", headers={"Cookie": f"worker_code={forged}"})
    assert resp.status_code == 401


async def test_expired_token_is_rejected(client, make_worker):
    from datetime import timedelta

    worker = await make_worker(role="super_admin")
    expired = create_access_token({"sub": worker.unique_code}, expires_delta=timedelta(minutes=-5))

    resp = await client.get("/api/v1/foreman/workers", headers={"Cookie": f"worker_code={expired}"})
    assert resp.status_code == 401


async def test_ordinary_worker_cannot_read_management_data(client, make_worker, auth_cookie):
    worker = await make_worker(role="worker")
    resp = await client.get("/api/v1/director/action-logs", headers=auth_cookie(worker))
    assert resp.status_code == 403


async def test_public_leaderboard_leaks_nothing_but_a_name_and_a_count(client, make_worker):
    """
    `/admin/leaderboard` колись віддавав анонімно табельні номери, всі
    ставки зарплат і прапорець is_hidden по всьому штату. Саме звідти й
    брався номер для заголовка admin-code. Публічним лишився тільки
    рейтинг для екрана в цеху.
    """
    await make_worker(role="worker", full_name="Публічний Тест", hourly_rate=999)

    resp = await client.get("/api/v1/public/leaderboard")
    assert resp.status_code == 200

    rows = resp.json().get("data", [])
    for row in rows:
        assert set(row) <= {"full_name", "today_total"}, f"публічний рейтинг віддав зайве: {row}"


async def test_management_without_telegram_is_locked_out(client, make_worker, auth_cookie):
    """
    Другий фактор для керівництва — прив'язка до Telegram. Керівник без
    tg_chat_id не має проходити навіть із валідним токеном.
    """
    boss = await make_worker(role="super_admin", tg_chat_id=None)
    resp = await client.get("/api/v1/foreman/workers", headers=auth_cookie(boss))
    assert resp.status_code == 403
