import pytest
from playwright.sync_api import Page
from tetra import Library, Component, public
from django.http import HttpResponse

lib = Library("redirect_test", "main")


@lib.register
class RedirectComponent(Component):
    @public
    def do_redirect(self):
        self.client._redirect("/target")

    template = """
    <div>
        <button id="redirect-btn" @click="do_redirect()">Redirect Me</button>
    </div>
    """


def target_view(request):
    return HttpResponse("Target Page")


@pytest.mark.playwright
def test_redirect(page: Page, component_locator, live_server):
    """Verify that calling self.client._redirect() on the server triggers a client-side navigation."""
    # We can't easily add a new URL to live_server mid-test,
    # but we can redirect to a URL that we know exists or just
    # check if the browser tried to navigate there.

    component = component_locator(RedirectComponent)

    # Click the button and wait for navigation (it might 404, but that's okay,
    # it proves the redirect happened)
    component.locator("#redirect-btn").click()

    page.wait_for_url("**/target")

    assert "/target" in page.url


@lib.register
class UnsafeRedirectComponent(Component):
    @public
    def do_redirect(self):
        self.client._redirect("javascript:window.__pwned = true")

    template = """
    <div>
        <button id="unsafe-btn" @click="do_redirect()">Redirect Me</button>
    </div>
    """


def _assert_script_url_blocked(page, errors):
    page.wait_for_timeout(500)
    assert page.evaluate("window.__pwned === true") is False
    assert any("javascript:" in e for e in errors)


@pytest.mark.playwright
def test_redirect_response_rejects_script_url(page: Page, component_locator):
    """A javascript: URL from the server must not be executed (redirect fast lane)."""
    errors = []
    page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    component = component_locator(UnsafeRedirectComponent)
    component.locator("#unsafe-btn").click()
    _assert_script_url_blocked(page, errors)


@pytest.mark.playwright
def test_redirect_method_rejects_script_url(page: Page, component_locator):
    """The client-side _redirect() must not execute a javascript: URL."""
    errors = []
    page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    component = component_locator(UnsafeRedirectComponent)
    component.locator("#unsafe-btn").wait_for()
    component.evaluate(
        "el => Alpine.$data(el)._redirect('javascript:window.__pwned = true')"
    )
    _assert_script_url_blocked(page, errors)
