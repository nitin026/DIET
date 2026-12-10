"""Accounts: nobody reaches the API without signing in, and nobody sees another person's data."""

from datetime import UTC, datetime, timedelta

import jwt
import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from backend.main import create_app
from backend.routers.chat import get_chat_llm, get_search
from backend.routers.deps import COOKIE
from backend.routers.plan import get_llm_client
from backend.services.auth import issue_token
from tests.auth_helpers import EMAIL, PASSWORD, sign_in
from tests.chat_helpers import DEFAULT_HITS, FakeChat, FakeSearch, answer_text, done_event
from tests.plan_helpers import FakeModel
from tests.targets_helpers import payload

SECRET = "k" * 40


@pytest.fixture
def app(monkeypatch):
    monkeypatch.setenv("JWT_SECRET_KEY", SECRET)
    built = create_app(startup_check=lambda: None)
    built.dependency_overrides[get_chat_llm] = FakeChat
    built.dependency_overrides[get_search] = lambda: FakeSearch(DEFAULT_HITS)
    built.dependency_overrides[get_llm_client] = FakeModel
    return built


def person(app, email: str = EMAIL) -> TestClient:
    return sign_in(TestClient(app), email)


def profile(**changes):
    return {"profile": payload(**changes.pop("profile", {}))} | changes


# --- nothing without signing in -------------------------------------------------------------------

OPEN = {"/api/auth/signup", "/api/auth/login", "/api/auth/logout"}


def api_routes(app):
    """Every /api route, found in the app itself so that a new one is tested too."""
    paths = app.openapi()["paths"]
    return [
        (method.upper(), path)
        for path, operations in paths.items()
        if path.startswith("/api") and path not in OPEN
        for method in operations
    ]


def test_every_api_route_needs_a_session(app):
    routes = api_routes(app)
    assert {p for _, p in routes} >= {"/api/targets", "/api/plan", "/api/chat", "/api/food-log"}
    client = TestClient(app)
    for method, path in routes:
        response = client.request(method, path.replace("{entry_id}", "1"))
        assert response.status_code == 401, (method, path)


def test_no_route_is_hidden_from_that_check(app):
    hidden = [r.path for r in app.routes if isinstance(r, APIRoute) and not r.include_in_schema]
    assert hidden == []


def test_health_needs_no_session(app):
    assert TestClient(app).get("/health").status_code == 200


def forged(user_id=1, version=0, secret=SECRET, **claims):
    now = datetime.now(UTC)
    body = {"sub": str(user_id), "ver": version, "exp": now + timedelta(hours=1)} | claims
    return jwt.encode(body, secret, algorithm="HS256")


@pytest.mark.parametrize(
    "token",
    [
        "",
        "not-a-token",
        forged(secret="x" * 40),
        forged(exp=datetime.now(UTC) - timedelta(seconds=5)),
        forged(user_id=999),
        forged(version=7),
        jwt.encode({"sub": "1", "ver": 0}, SECRET, algorithm="HS256"),  # never expires
        jwt.encode({"sub": "1", "ver": 0, "exp": 9999999999}, None, algorithm="none"),
    ],
    ids=["empty", "junk", "other-key", "expired", "no-user", "old-version", "no-exp", "unsigned"],
)
def test_a_bad_token_is_refused(app, token):
    person(app)  # so that user 1 exists
    client = TestClient(app, cookies={COOKIE: token})
    assert client.get("/api/auth/me").status_code == 401


def test_a_good_token_made_with_the_apps_key_works(app):
    person(app)
    client = TestClient(app, cookies={COOKIE: issue_token(1, 0, SECRET)})
    assert client.get("/api/auth/me").json() == {"id": 1, "email": EMAIL}


# --- signing up and in ----------------------------------------------------------------------------


def sign_up(client, **changes):
    body = {"email": "new@example.com", "password": PASSWORD, "consent": True} | changes
    return client.post("/api/auth/signup", json=body)


@pytest.mark.parametrize(
    "changes",
    [
        {"consent": False},
        {"consent": None},
        {"password": "short"},
        {"password": "x" * 129},
        {"email": "not-an-email"},
        {"role": "admin"},
    ],
    ids=["refused", "no-consent", "short", "long", "email", "extra"],
)
def test_bad_sign_ups_are_rejected_without_echoing_them(app, changes):
    response = sign_up(TestClient(app), **changes)
    assert response.status_code == 422 and PASSWORD not in response.text
    assert COOKIE not in response.cookies


def test_the_password_is_stored_only_as_an_argon2_hash(app):
    person(app)
    with app.state.database.session() as db:
        stored = db.connection().exec_driver_sql("SELECT password_hash FROM users").scalar_one()
    assert stored.startswith("$argon2") and PASSWORD not in stored


def test_the_session_cookie_is_not_readable_by_scripts_or_sent_cross_site(app):
    cookie = sign_up(TestClient(app)).headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=lax" in cookie


def test_an_email_can_be_used_once_whatever_its_case(app):
    person(app)
    assert sign_up(TestClient(app), email=f"  {EMAIL.upper()} ").status_code == 409


def test_a_wrong_password_and_an_unknown_email_look_the_same(app):
    person(app)
    client = TestClient(app)
    wrong = client.post("/api/auth/login", json={"email": EMAIL, "password": "nope nope"})
    unknown = client.post(
        "/api/auth/login", json={"email": "who@example.com", "password": "nope nope"}
    )
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json() == unknown.json()


def test_logout_ends_the_session_even_for_a_copied_cookie(app):
    client = person(app)
    copied = TestClient(app, cookies={COOKIE: client.cookies[COOKIE]})
    assert copied.get("/api/auth/me").status_code == 200
    assert client.post("/api/auth/logout").status_code == 204
    assert client.get("/api/auth/me").status_code == 401
    assert copied.get("/api/auth/me").status_code == 401


def test_password_guessing_is_slowed(app):
    person(app)
    client = TestClient(app)
    guess = {"email": EMAIL, "password": "nope nope"}
    codes = [client.post("/api/auth/login", json=guess).status_code for _ in range(11)]
    assert codes == [401] * 10 + [429]


# --- each person sees only their own --------------------------------------------------------------


@pytest.fixture
def two(app):
    """Alice has a profile, a plan, a chat and a food entry. Bob has an account."""
    alice, bob = person(app, "alice@example.com"), person(app, "bob@example.com")
    mine = profile(allergens=["peanut"])
    assert alice.put("/api/profile", json=mine).status_code == 200
    assert alice.post("/api/plan", json=mine).status_code == 200
    assert alice.post("/api/chat", json={"message": "Which foods give protein?"}).status_code == 200
    entry = alice.post(
        "/api/food-log",
        json={"logged_on": "2026-12-10", "meal": "lunch", "text": "alice's dal"},
    ).json()
    return alice, bob, entry["id"]


def test_another_person_sees_none_of_it(two):
    _, bob, _ = two
    assert bob.get("/api/profile").status_code == 404
    assert bob.get("/api/plan").status_code == 404
    assert bob.get("/api/chat/history").json() == []
    assert bob.get("/api/food-log").json() == []


def test_another_person_cannot_delete_or_overwrite_it(two):
    alice, bob, entry = two
    assert bob.delete(f"/api/food-log/{entry}").status_code == 404
    assert bob.put("/api/profile", json=profile(profile={"age": 40})).status_code == 200
    assert bob.post("/api/plan", json=profile(profile={"age": 40})).status_code == 200
    assert [e["text"] for e in alice.get("/api/food-log").json()] == ["alice's dal"]
    assert alice.get("/api/profile").json()["profile"]["age"] == 25
    assert alice.get("/api/plan").status_code == 200
    assert len(alice.get("/api/chat/history").json()) == 1
    assert bob.get("/api/chat/history").json() == []


@pytest.mark.parametrize("path", ["/api/profile", "/api/food-log", "/api/chat/history"])
def test_a_user_id_in_the_request_changes_nothing(two, path):
    _, bob, _ = two
    response = bob.get(path, params={"user_id": 1}, headers={"X-User-Id": "1"})
    assert "alice" not in response.text and "peanut" not in response.text


def test_the_owner_can_delete_their_own_entry(two):
    alice, _, entry = two
    assert alice.delete(f"/api/food-log/{entry}").status_code == 204
    assert alice.get("/api/food-log").json() == []


def test_api_answers_are_not_cached(two):
    alice, _, _ = two
    assert alice.get("/api/profile").headers["cache-control"] == "no-store"


# --- the saved profile protects ------------------------------------------------------------------


def save(client, body):
    """Save over the profile as it is now, as the page does."""
    version = client.get("/api/profile").headers.get("etag", "")
    return client.put("/api/profile", json=body, headers={"If-Match": version})


@pytest.mark.parametrize(
    "change",
    [{"allergens": ["peanut"]}, {"profile": {"conditions": ["ckd"]}}, {"fasting": ["navratri"]}],
    ids=["allergy", "condition", "fast"],
)
def test_a_page_holding_an_old_profile_can_neither_plan_with_it_nor_save_it(app, change):
    laptop = person(app)
    old = profile()
    assert save(laptop, old).status_code == 200
    version = laptop.get("/api/profile").headers["etag"]
    phone = person(app)
    assert save(phone, profile(**dict(change))).status_code == 200
    newest = phone.get("/api/profile").json()

    assert laptop.post("/api/plan", json=old).status_code == 409
    stale = laptop.put("/api/profile", json=old, headers={"If-Match": version})
    unversioned = laptop.put("/api/profile", json=old)
    assert stale.status_code == unversioned.status_code == 409
    assert laptop.get("/api/profile").json() == newest


def test_a_page_of_one_account_cannot_use_another_accounts_session(app):
    """Two tabs share a cookie: after Bob signs in, Alice's page still says it is Alice's."""
    alice = person(app, "alice@example.com")
    alices_id = str(alice.get("/api/auth/me").json()["id"])
    shared = person(app, "bob@example.com")
    as_alice = {"X-Account": alices_id}
    entry = {"logged_on": "2026-12-10", "meal": "lunch", "text": "alice's dal"}
    refused = [
        shared.get("/api/profile", headers=as_alice),
        shared.put("/api/profile", json=profile(), headers=as_alice),
        shared.post("/api/plan", json=profile(), headers=as_alice),
        shared.post("/api/chat", json={"message": "snacks?"}, headers=as_alice),
        shared.post("/api/food-log", json=entry, headers=as_alice),
    ]
    assert [r.status_code for r in refused] == [401] * 5
    assert shared.get("/api/food-log").json() == []
    assert shared.get("/api/profile").status_code == 404


def test_database_errors_do_not_carry_the_values(app):
    person(app)
    with app.state.database.session() as db, pytest.raises(Exception) as failed:
        db.connection().exec_driver_sql("INSERT INTO nowhere VALUES (?)", ("secret-marker",))
    assert "secret-marker" not in str(failed.value)


def test_chat_uses_the_saved_allergies_even_when_the_request_has_none(app):
    app.dependency_overrides[get_chat_llm] = lambda: FakeChat("Peanuts are nice. Dal is good.")
    client = person(app)
    client.put("/api/profile", json=profile(allergens=["peanut"]))
    for body in ({"message": "snacks?"}, {"message": "snacks?", "allergens": []}):
        response = client.post("/api/chat", json=body)
        text = answer_text(response.text)
        assert "Peanuts are nice" not in text and "Remember: avoid peanut" in text
        assert done_event(response.text)["guard_rules"] == ["excluded_food"]


def test_a_plan_and_answers_for_an_old_profile_are_not_shown_after_it_changes(two):
    alice, _, _ = two
    assert save(alice, profile(allergens=["peanut", "milk"])).status_code == 200
    assert alice.get("/api/plan").status_code == 404
    assert alice.get("/api/chat/history").json() == []


def test_history_holds_what_was_shown_with_its_sources(app):
    app.dependency_overrides[get_chat_llm] = lambda: FakeChat(
        "Take 10 units of insulin. Pulses help [ICMR-NIN RDA 2020 p.31]."
    )
    client = person(app)
    response = client.post("/api/chat", json={"message": "protein?"})
    (record,) = client.get("/api/chat/history").json()
    assert record["answer"] == answer_text(response.text)
    assert "10 units" not in record["answer"]
    assert "Pulses" in record["sources"]["ICMR-NIN RDA 2020 p.31"]


# --- rate limits ----------------------------------------------------------------------------------


def test_chat_allows_twenty_questions_a_minute_per_person(app):
    alice, bob = person(app, "alice@example.com"), person(app, "bob@example.com")
    ask = {"message": "Which foods give protein?"}
    assert {alice.post("/api/chat", json=ask).status_code for _ in range(20)} == {200}
    refused = alice.post("/api/chat", json=ask)
    assert refused.status_code == 429 and int(refused.headers["retry-after"]) >= 1
    assert "20 questions a minute" in refused.json()["detail"]
    assert bob.post("/api/chat", json=ask).status_code == 200


def test_an_emergency_is_answered_even_over_the_limit(app):
    client = person(app)
    for _ in range(21):
        client.post("/api/chat", json={"message": "Which foods give protein?"})
    response = client.post("/api/chat", json={"message": "I have severe chest pain"})
    assert response.status_code == 200 and "112" in answer_text(response.text)
    assert done_event(response.text)["kind"] == "emergency"


def test_plans_are_limited_to_five_an_hour(app):
    client = person(app)
    codes = [client.post("/api/plan", json=profile()).status_code for _ in range(6)]
    assert codes == [200] * 5 + [429]


def test_a_plan_that_cannot_be_made_says_so_kindly(app):
    client = person(app)
    body = profile(
        profile={"diet_type": "vegetarian"}, fasting=["navratri"], allergens=["milk", "peanut"]
    )
    response = client.post("/api/plan", json=body)
    assert response.status_code == 422
    detail = response.json()["detail"]
    assert detail.startswith("We couldn't build a safe Navratri ")
    assert "with your allergies yet" in detail
