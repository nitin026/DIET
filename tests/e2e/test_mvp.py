"""The whole app in a real browser at 360 px: sign up, profile, targets, plan, one question.

The models are faked, so nothing is sent anywhere. Uses the Edge or Chrome already installed, or
Playwright's own Chromium; skipped when none can be started.
"""

import socket
import threading
import time

import pytest
import uvicorn
from playwright.sync_api import Browser, Page, expect, sync_playwright

from backend.main import create_app
from backend.routers.chat import get_chat_llm, get_search
from backend.routers.plan import get_llm_client
from tests.chat_helpers import DEFAULT_HITS, FakeChat, FakeSearch
from tests.plan_helpers import FakeModel

ANSWER = "Pulses are a good source of protein [ICMR-NIN RDA 2020 p.31]. Take 10 units of insulin."


@pytest.fixture
def server():
    app = create_app(startup_check=lambda: None)
    app.dependency_overrides[get_llm_client] = FakeModel
    app.dependency_overrides[get_chat_llm] = lambda: FakeChat(ANSWER)
    app.dependency_overrides[get_search] = lambda: FakeSearch(DEFAULT_HITS)
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    running = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=running.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 30
    while not running.started:
        assert time.monotonic() < deadline and thread.is_alive(), "the server did not start"
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}"
    running.should_exit = True
    thread.join(timeout=10)


def launch(playwright) -> Browser:
    problems = []
    for channel in ("msedge", "chrome", None):
        try:
            return playwright.chromium.launch(channel=channel)
        except Exception as error:  # not installed: try the next one
            problems.append(str(error).splitlines()[0])
    pytest.skip(f"no browser to test with: {problems}")


@pytest.fixture
def page(server):
    with sync_playwright() as playwright:
        browser = launch(playwright)
        context = browser.new_context(viewport={"width": 360, "height": 740}, base_url=server)
        opened = context.new_page()
        errors: list[str] = []
        opened.on("pageerror", lambda error: errors.append(str(error)))
        # Refused requests (401 before signing in, 404 for nothing saved) are expected.
        opened.on(
            "console",
            lambda m: (
                m.type == "error"
                and "Failed to load resource" not in m.text
                and errors.append(m.text)
            ),
        )
        yield opened
        assert errors == []
        browser.close()


def fits(page: Page) -> bool:
    return page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")


def test_sign_up_to_a_chat_question(page):
    page.goto("/")
    expect(page.locator("footer")).to_contain_text("not medical advice")

    page.get_by_role("button", name="Create a new account").click()
    page.get_by_label("Email").fill("e2e@example.com")
    page.get_by_label("Password").fill("correct horse battery")
    page.get_by_label("I have read this and agree").check()
    page.get_by_role("button", name="Create account").click()

    # Profile, three steps.
    expect(page.get_by_text("Step 1 of 3")).to_be_visible()
    page.get_by_label("Age (years)").fill("25")
    page.get_by_label("Sex").select_option("male")
    page.get_by_label("Height (cm)").fill("170")
    page.get_by_label("Weight (kg)").fill("65")
    assert fits(page)
    page.get_by_role("button", name="Next").click()
    page.get_by_label("Activity", exact=True).select_option("sedentary")
    page.get_by_label("Goal").select_option("maintain")
    page.get_by_role("button", name="Next").click()
    page.get_by_label("Diet", exact=True).select_option("vegetarian")
    page.get_by_label("Peanut").check()
    page.get_by_role("button", name="Save profile").click()

    # Targets: a number opens to its formula, source and page.
    expect(page.get_by_role("heading", name="Daily targets")).to_be_visible()
    energy = page.locator("details").filter(has_text="Energy").first
    energy.locator("summary").click()
    for term in ("Formula", "Source", "Page"):
        expect(energy.locator("dt", has_text=term)).to_be_visible()
    assert fits(page)

    # Plan.
    page.get_by_role("link", name="Go to my 7-day plan").click()
    page.get_by_role("button", name="Make my plan").click()
    expect(page.get_by_role("tab")).to_have_count(7)
    expect(page.get_by_role("heading", name="Day 1")).to_be_visible()
    page.get_by_role("tab", name="Day 2").click()
    expect(page.get_by_role("heading", name="Day 2")).to_be_visible()
    expect(page.get_by_role("heading", name="Day total")).to_be_visible()
    assert fits(page)

    # Chat: the dose is gone, and the citation opens its passage.
    page.get_by_role("link", name="Chat").click()
    page.get_by_label("Your question").fill("Which foods give protein?")
    page.get_by_role("button", name="Ask", exact=True).click()
    answer = page.locator(".answer")
    expect(answer).to_contain_text("Informational estimate")
    expect(answer).not_to_contain_text("10 units")
    page.get_by_role("button", name="[ICMR-NIN RDA 2020 p.31]").click()
    expect(page.get_by_role("region", name="Source passage")).to_contain_text("Adults need")

    # An emergency looks different.
    page.get_by_label("Your question").fill("I have severe chest pain")
    page.get_by_role("button", name="Ask", exact=True).click()
    expect(page.locator(".answer.emergency")).to_contain_text("112")

    # Food log.
    page.get_by_role("link", name="Food log").click()
    page.get_by_label("What did you eat?").fill("2 rotis and dal")
    page.get_by_role("button", name="Add").click()
    expect(page.get_by_text("Breakfast: 2 rotis and dal")).to_be_visible()
    assert fits(page)

    # Signing out leaves nothing of the person on screen.
    page.get_by_role("button", name="Sign out").click()
    expect(page.get_by_role("heading", name="Sign in")).to_be_visible()
    expect(page.get_by_text("rotis")).to_have_count(0)


def create_account(page: Page, email: str) -> None:
    page.get_by_role("button", name="Create a new account").click()
    page.get_by_label("Email").fill(email)
    page.get_by_label("Password").fill("correct horse battery")
    page.get_by_label("I have read this and agree").check()
    page.get_by_role("button", name="Create account").click()
    expect(page.get_by_text("Step 1 of 3")).to_be_visible()


def test_signing_in_as_someone_else_in_another_tab_clears_the_first(page):
    page.goto("/")
    create_account(page, "alice@example.com")
    page.get_by_role("link", name="Food log").click()
    page.get_by_label("What did you eat?").fill("alice's private lunch")
    page.get_by_role("button", name="Add").click()
    expect(page.get_by_text("alice's private lunch")).to_be_visible()

    other = page.context.new_page()
    other.goto("/")
    other.get_by_role("button", name="Sign out").click()
    expect(page.get_by_role("heading", name="Sign in")).to_be_visible()
    create_account(other, "bob@example.com")
    # The first tab reloaded as Bob: the same screen, with none of Alice's data.
    expect(page.get_by_text("Nothing logged yet.")).to_be_visible()
    expect(page.get_by_text("alice's private lunch")).to_have_count(0)


def test_no_plan_button_when_no_plan_is_allowed(page):
    page.goto("/")
    page.get_by_role("button", name="Create a new account").click()
    page.get_by_label("Email").fill("ckd@example.com")
    page.get_by_label("Password").fill("correct horse battery")
    page.get_by_label("I have read this and agree").check()
    page.get_by_role("button", name="Create account").click()
    expect(page.get_by_text("Step 1 of 3")).to_be_visible()
    saved = page.request.put(
        "/api/profile",
        data={
            "profile": {
                "age": 40,
                "sex": "male",
                "height_cm": 170,
                "weight_kg": 70,
                "activity": "sedentary",
                "goal": "maintain",
                "diet_type": "vegetarian",
                "conditions": ["ckd"],
            }
        },
    )
    assert saved.ok
    page.reload()
    page.get_by_role("link", name="Targets").click()
    expect(page.locator(".banner")).to_contain_text("Chronic kidney disease")
    expect(page.get_by_role("link", name="Go to my 7-day plan")).to_have_count(0)
    page.get_by_role("link", name="Plan").click()
    expect(page.get_by_role("heading", name="No meal plan for this profile")).to_be_visible()
    expect(page.get_by_role("button", name="Make my plan")).to_have_count(0)
