"""Phone-sized touch controls and private PDF exports against a fictional workspace."""

import os
import re

import pytest
from playwright.sync_api import expect

from app.api import UI_DIR
from tests.e2e.test_angular_screen import import_job, main_nav, open_workspace, save_profile

pytestmark = [
    pytest.mark.e2e,
    pytest.mark.skipif(not (UI_DIR / "index.html").exists(), reason="Angular screen not built: cd frontend && npm run build"),
]


@pytest.fixture
def phone(browser, server, playwright):
    device = os.environ.get("E2E_DEVICE", "Pixel 7")
    options = {key: value for key, value in playwright.devices[device].items() if key != "default_browser_type"}
    with browser.new_context(base_url=server, **options) as context:
        page = context.new_page()
        yield page


def test_both_pdfs_have_working_save_options_when_native_sharing_fails(phone, tmp_path):
    phone.add_init_script("""
        Object.defineProperties(navigator, {
            standalone: {value: true},
            canShare: {value: ({files}) => files[0].type === 'application/pdf'},
            share: {value: async ({files}) => {
                window.sharedPdf = {name: files[0].name, type: files[0].type, size: files[0].size};
                throw new DOMException('Share unavailable in test', 'NotAllowedError');
            }},
        });
    """)
    phone.goto("/ui/")
    save_profile(phone)
    import_job(phone)
    open_workspace(phone)
    phone.get_by_test_id("generate-both").tap()
    expect(phone.get_by_test_id("status-resume")).to_contain_text("Ready", timeout=30_000)
    expect(phone.get_by_test_id("status-cover_letter")).to_contain_text("Ready", timeout=30_000)

    for kind, filename, title in (
        ("resume", "resume-", "Save resume PDF"),
        ("cover_letter", "cover-letter-", "Save cover letter PDF"),
    ):
        phone.get_by_test_id(f"view-{kind}").tap()
        download = phone.get_by_test_id("download-pdf")
        expect(download).to_have_text("Download PDF")
        download.tap()
        expect(download).to_have_text("Save or share PDF", timeout=30_000)
        download.tap()
        expect(phone.get_by_text("Could not open the save menu.", exact=False)).to_be_visible()
        shared = phone.evaluate("window.sharedPdf")
        assert shared["name"].startswith(filename) and shared["name"].endswith(".pdf")
        assert shared["type"] == "application/pdf" and shared["size"] > 1000

        with phone.expect_popup() as popup:
            phone.get_by_role("link", name="Open PDF in browser").tap()
        export = popup.value
        expect(export.get_by_role("heading", name=title)).to_be_visible()
        preview = export.get_by_role("link", name="Open PDF preview")
        expect(preview).to_have_attribute("href", re.compile(r"^/documents/\d+/pdf\?inline=1$"))

        with export.expect_download(timeout=30_000) as event:
            export.get_by_role("link", name="Download file").tap()
        pdf = event.value
        assert pdf.suggested_filename == shared["name"]
        target = tmp_path / pdf.suggested_filename
        pdf.save_as(target)
        assert target.read_bytes().startswith(b"%PDF")
        export.close()


    with phone.expect_popup() as printed:
        phone.get_by_test_id("letter-actions").get_by_role("link", name="Print", exact=True).tap()
    letter_page = printed.value
    expect(letter_page.get_by_role("button", name="Print", exact=True)).to_be_visible()
    letter_page.get_by_role("link", name="Save cover letter PDF").tap()
    expect(letter_page.get_by_role("heading", name="Save cover letter PDF")).to_be_visible()

def test_job_and_application_actions_fit_a_phone_without_horizontal_scrolling(phone):
    phone.goto("/ui/")
    save_profile(phone)
    import_job(phone)
    main_nav(phone, "Saved jobs")
    match = phone.get_by_role("button", name="Skill match", exact=True)
    expect(match).to_be_visible()
    assert match.evaluate("(el) => el.getBoundingClientRect().right <= document.documentElement.clientWidth")
    match.tap()
    expect(phone.get_by_test_id("match")).to_be_visible()
    phone.get_by_role("button", name="Prepare application", exact=True).tap()
    expect(phone.get_by_test_id("workspace-title")).to_have_text("Senior QA Engineer")

    for label in ("Activity & notes", "Interview prep", "Job & skill match", "Documents"):
        tab = phone.get_by_role("tab", name=label)
        assert tab.evaluate("(el) => el.getBoundingClientRect().right <= document.documentElement.clientWidth")
        tab.tap()
        expect(tab).to_have_attribute("aria-selected", "true")

    main_nav(phone, "Applications")
    open_app = phone.get_by_role("button", name=re.compile(r"^Open Senior QA Engineer at "))
    expect(open_app).to_be_visible()
    assert open_app.evaluate("(el) => el.getBoundingClientRect().right <= document.documentElement.clientWidth")
    open_app.tap()
    expect(phone.get_by_test_id("workspace-title")).to_have_text("Senior QA Engineer")


def test_phone_recovers_when_a_deployed_page_bundle_is_missing(phone):
    phone.goto("/ui/#/jobs")
    expect(phone.get_by_role("heading", name="Saved jobs")).to_be_visible()
    assert phone.request.get("/ui/").headers["cache-control"] == "no-cache"

    def hide_old_chunk(route):
        if route.request.url.endswith(".js") and "/chunk-" in route.request.url:
            route.fulfill(status=404, content_type="text/plain")
        else:
            route.continue_()

    phone.route("**/chunk-*.js", hide_old_chunk, times=1)
    main_nav(phone, "Profile")
    expect(phone.get_by_role("heading", name="Get started: upload your resume")).to_be_visible(timeout=15_000)
    # The hash router may remove the refresh query parameter after it opens the route.
    assert phone.evaluate("performance.getEntriesByType('navigation')[0].name").split("?")[1].startswith("app-refresh=")


def test_screening_actions_report_empty_input_copy_and_save_next_to_the_controls(phone):
    phone.add_init_script("""
        Object.defineProperty(navigator, 'clipboard', {value: {
            writeText: async text => { window.copiedAnswer = text; },
        }});
    """)
    phone.goto("/ui/")
    save_profile(phone)
    import_job(phone)
    open_workspace(phone)
    tools = phone.get_by_test_id("application-tools")
    tools.locator("summary").first.tap()
    draft = tools.get_by_role("button", name="Draft answer")
    draft.tap()
    expect(tools.get_by_text("Type the screening question first.")).to_be_visible()

    question = "What is your experience testing APIs?"
    tools.get_by_label("Screening question").fill(question)
    draft.tap()
    answer = tools.get_by_label(f"Answer to {question}")
    expect(answer).to_have_count(1)
    panel = answer.locator("..")
    save = panel.get_by_role("button", name="Save edits as new version")
    expect(save).to_be_disabled()
    text = "I wrote fictional API checks and investigated their failures."
    answer.fill(text)
    panel.get_by_role("button", name="Copy", exact=True).tap()
    assert phone.evaluate("window.copiedAnswer") == text
    expect(panel.get_by_text("Screening answer copied.")).to_be_visible()
    save.tap()
    expect(tools.get_by_text("Saved as version 2.")).to_be_visible()
    expect(tools.get_by_label(f"Answer to {question}").first).to_have_value(text)


def test_phone_profile_options_with_fictional_gmail_and_ai_connections(phone):
    gmail = phone.get_by_test_id("gmail-panel")
    ai = phone.get_by_test_id("ai-provider")
    mail_account = "mobile-test@example.com"
    mail_state = {"configured": True, "email": mail_account, "last_check": None}

    def gmail_response(route):
        path = route.request.url.rsplit("/", 1)[-1]
        if path == "disconnect":
            mail_state["email"] = None
            route.fulfill(json={"connected": False})
        elif path == "check":
            route.fulfill(json={"at": "2026-11-29T16:00:00Z", "checked": 1, "confirmed": 1, "ambiguous": 0, "error": None})
        elif path == "connect":
            route.fulfill(json={"authorization_url": "/ui/#/profile?fictional-gmail-consent"})
        else:
            route.fulfill(json=mail_state)

    def ai_settings(route):
        if route.request.method == "PUT":
            data = route.request.post_data_json
            assert data["provider"] == "claude"
            route.fulfill(json={"provider": "claude", "model": "fictional-model", "has_key": True, "key_hint": "…1234"})
        else:
            route.fulfill(json={"provider": "ollama", "model": None, "has_key": False, "key_hint": None})

    phone.route("**/integrations/gmail**", gmail_response)
    phone.route("**/ai/settings", ai_settings)
    phone.goto("/ui/#/profile")
    expect(gmail.get_by_text(mail_account)).to_be_visible()
    gmail.get_by_role("button", name="Check Gmail now").tap()
    expect(gmail.get_by_text("Confirmed 1 application(s).", exact=False)).to_be_visible()
    gmail.get_by_role("button", name="Disconnect Gmail").tap()
    expect(gmail.get_by_text("Gmail disconnected from this workspace.")).to_be_visible()
    gmail.get_by_role("button", name="Connect Gmail").tap()
    expect(phone).to_have_url(re.compile(r"fictional-gmail-consent"))

    ai.get_by_text("Claude", exact=True).tap()
    ai.get_by_test_id("ai-key").fill("sk-ant-fictional-mobile-key-00001234")
    ai.get_by_role("button", name="Save", exact=True).tap()
    expect(ai.get_by_test_id("ai-provider-current")).to_contain_text("fictional-model")
