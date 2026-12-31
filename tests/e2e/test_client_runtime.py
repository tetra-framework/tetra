"""Data types, callbacks, and network errors in the browser runtime."""

from datetime import date, datetime

import pytest
from playwright.sync_api import Page, expect

from tetra import Component, Library, public

lib = Library("client_runtime", "main")
received = []
CALL_URL = "**/__tetra__call/"


@lib.register
class TypedData(Component):
    when = public(datetime(2024, 5, 6, 7, 8, 9))
    day = public(date(2024, 5, 6))
    tags = public(set())

    def load(self, *args, **kwargs):
        self.tags = {"a"}

    @public
    def send(self, value=None):
        received.append((self.when, self.day, self.tags, value))

    template = """
    <div>
        <input id="day" type="date" x-model="day">
        <span id="tags" x-text="tags.size"></span>
        <span id="year" x-text="when.getFullYear()"></span>
        <button id="unchanged" @click="send(new Date(0))">x</button>
        <button id="changed" @click="when.setFullYear(2025); tags.add('b'); send()">
        </button>
    </div>
    """


@pytest.mark.playwright
def test_dates_and_sets_keep_their_type_and_value(page: Page, component_locator):
    received.clear()
    component = component_locator(TypedData)
    expect(component.locator("#year")).to_have_text("2024")
    expect(component.locator("#tags")).to_have_text("1")
    expect(component.locator("#day")).to_have_value("2024-05-06")

    with page.expect_response(CALL_URL):
        component.locator("#unchanged").click()
    when, day, tags, value = received[0]
    assert when == datetime(2024, 5, 6, 7, 8, 9)
    assert day == date(2024, 5, 6)
    assert tags == {"a"}
    assert value.timestamp() == 0

    with page.expect_response(CALL_URL):
        component.locator("#changed").dispatch_event("click")
    when, _, tags, _ = received[1]
    assert when.year == 2025
    assert tags == {"a", "b"}


@lib.register
class BrokenResponse(Component):
    @public(update=False)
    def go(self):
        received.append("go")
        self.client._updateData({"x": 1})

    @public(update=False)
    def other(self):
        received.append("other")

    template = """
    <div>
        <button id="go" @click="go()">x</button>
        <button id="other" @click="other()">x</button>
    </div>
    """


@pytest.mark.playwright
def test_client_error_does_not_repeat_the_call(page: Page, component_locator):
    """Only calls that did not reach the server may be sent again."""
    received.clear()
    component = component_locator(BrokenResponse)
    page.evaluate(
        """() => {
            Tetra._handle = Tetra.handleServerMethodResponse;
            Tetra.handleServerMethodResponse = () => { throw new TypeError("fetch") };
        }"""
    )
    with page.expect_response(CALL_URL):
        component.locator("#go").click()
    page.evaluate("() => { Tetra.handleServerMethodResponse = Tetra._handle }")
    assert page.evaluate("Tetra.offlineCallQueue.length") == 0
    with page.expect_response(CALL_URL):
        component.locator("#other").click()
    page.wait_for_timeout(300)
    assert received == ["go", "other"]


@lib.register
class CallbackChild(Component):
    @public(update=False)
    def go(self):
        self.client.show("own")
        self.client._parent.show("parent")
        self.client._parent._privateMethod()
        self.client.constructor.constructor("window.__pwned = true")
        self.client.shared.show("nested")

    template = """<div><button id="go" @click="go()">x</button></div>"""
    script = """
    export default {
        shared: { show() { window.__pwned = true } },
        show(text) { window.__own = text },
    }
    """


@lib.register
class CallbackParent(Component):
    template = "<div>{% client_runtime.CallbackChild / %}</div>"
    script = """
    export default {
        show(text) { window.__parent = text },
        _privateMethod() { window.__pwned = true },
    }
    """


@pytest.mark.playwright
def test_server_can_only_call_public_client_methods(page: Page, component_locator):
    component_locator(CallbackParent)
    with page.expect_response(CALL_URL):
        page.locator("#go").click()
    page.wait_for_function("window.__parent === 'parent'")
    assert page.evaluate("window.__own") == "own"
    assert not page.evaluate("window.__pwned === true")


@lib.register
class SiblingCounter(Component):
    count = public(0)

    @public
    def increment(self):
        self.count += 1

    template = """<b class="n" @click="increment()">{{ count }}</b>"""


@lib.register
class Siblings(Component):
    @public
    def rerender(self):
        pass

    template = """
    <div>
        <button id="rerender" @click="rerender()">x</button>
        {% client_runtime.SiblingCounter / %}{% client_runtime.SiblingCounter / %}
    </div>
    """


@pytest.mark.playwright
def test_siblings_without_key_keep_their_own_state(page: Page, component_locator):
    component = component_locator(Siblings)
    counters = component.locator(".n")
    counters.nth(0).click()
    expect(counters).to_have_text(["1", "0"])
    counters.nth(1).click()
    expect(counters).to_have_text(["1", "1"])
    counters.nth(1).click()
    expect(counters).to_have_text(["1", "2"])
    with page.expect_response(CALL_URL):
        component.locator("#rerender").click()
    page.wait_for_timeout(200)
    expect(counters).to_have_text(["1", "2"])


@lib.register
class DeepLeaf(Component):
    @public(update=False)
    def go(self):
        self.client._parent._parent.show("from leaf")

    template = "<button id='leaf' @click='go()'>x</button>"


@lib.register
class DeepMiddle(Component):
    template = "<div id='middle'>{% client_runtime.DeepLeaf / %}</div>"


@lib.register
class DeepRoot(Component):
    template = "<div>{% client_runtime.DeepMiddle / %}</div>"
    script = "export default { show(text) { window.__root = text } }"


@pytest.mark.playwright
def test_nested_components_have_their_own_parent(page: Page, component_locator):
    """Alpine wrote `_parent` and `component_id` of children to the root component."""
    root = component_locator(DeepRoot)
    page.locator("#leaf").click()
    page.wait_for_function("window.__root === 'from leaf'")
    ids = page.evaluate(
        "['#leaf', '#middle'].map(s => [Alpine.$data(document.querySelector(s)), s])"
        ".map(([data, s]) => data.component_id ==="
        " document.querySelector(s).getAttribute('tetra-component-id'))"
    )
    assert ids == [True, True]
    assert root.evaluate("el => Alpine.$data(el)._parent") is None
