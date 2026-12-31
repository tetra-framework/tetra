"""Updates of components: watchers, moved children, events, and WebSocket data."""

import json
from datetime import date

import pytest
from playwright.sync_api import Page, expect

from tetra import Component, Library, ReactiveComponent, public
from tetra.components.default.router import Router
from tetra.router import route

lib = Library("client_updates", "main")
lazy_lib = Library("client_updates_lazy", "main")
received = []

pytestmark = pytest.mark.playwright


@lib.register
class WatchedList(Component):
    items = public([1, 2])
    day: date = public(date(2024, 5, 6))
    other = public(0)

    @public.watch("items", "day")
    def changed(self, value, old_value, attr):
        received.append((attr, value))

    @public
    def bump(self):
        self.other += 1

    template = """
    <div>
        <button id="bump" @click="bump()">{{ other }}</button>
        <button id="push" @click="items.push(3)">x</button>
    </div>
    """


def test_watchers_only_run_if_the_value_changes(page: Page, component_locator):
    """Each response ran the watchers of lists and dates again, without end."""
    received.clear()
    component = component_locator(WatchedList)
    component.locator("#bump").click()
    expect(component.locator("#bump")).to_have_text("1")
    page.wait_for_timeout(300)
    assert received == []
    component.locator("#push").click()
    page.wait_for_timeout(500)
    assert received == [("items", [1, 2, 3])]


@lib.register
class Sortable(Component):
    count = public(0)
    text = public("")

    @public
    def increment(self):
        self.count += 1

    template = """
    <div class="child">
        <button @click="increment()" x-text="count"></button><input x-model="text">
    </div>
    """


@lib.register
class SortableList(Component):
    keys = public(["a", "b", "c"])

    @public
    def sort(self, keys):
        self.keys = keys

    template = """
    <div>
        {% for key in keys %}{% client_updates.Sortable key=key / %}{% endfor %}
    </div>
    """


@pytest.mark.parametrize("order", ["cba", "bac", "acb", "cab", "bca", "ca", "xabc"])
def test_moved_children_keep_their_data(page: Page, component_locator, order):
    component = component_locator(SortableList)
    buttons = component.locator(".child button")
    for index in range(3):
        for count in range(index + 1):
            buttons.nth(index).click()
            expect(buttons.nth(index)).to_have_text(str(count + 1))
        component.locator("input").nth(index).fill("abc"[index])

    component.evaluate("(el, keys) => Alpine.$data(el).sort(keys)", list(order))
    counts = {"a": 1, "b": 2, "c": 3, "x": 0}
    expect(buttons).to_have_text([str(counts[key]) for key in order])
    texts = component.locator("input").evaluate_all("els => els.map(el => el.value)")
    assert texts == ["" if key == "x" else key for key in order]

    # The state belongs to the data
    buttons.nth(1).click()
    expect(buttons.nth(1)).to_have_text(str(counts[order[1]] + 1))


@lazy_lib.register
class LazyThing(Component):
    number = public(5)
    template = "<span id='lazy' x-text='number'></span>"


@lib.register
class LazyHost(Component):
    show = public(False)

    @public
    def reveal(self):
        self.show = True

    template = """
    <div>
        <button id="reveal" @click="reveal()">x</button>
        {% if show %}{% client_updates_lazy.LazyThing / %}{% endif %}
    </div>
    """


def test_component_of_a_library_that_is_loaded_later(page: Page, component_locator):
    component_locator(LazyHost).locator("#reveal").click()
    expect(page.locator("#lazy")).to_have_text("5")


@lib.register
class EventChild(Component):
    @public(update=False)
    def go(self):
        self.client._dispatch("thing-done", {"id": 7})

    template = "<button id='go' @click='go()'>x</button>"


@lib.register
class EventParent(Component):
    result = public("")

    @public.listen("thing-done")
    def done(self, event_detail):
        self.result = json.dumps(event_detail)

    template = """
    <div>
        <span id="result" x-text="result"></span>{% client_updates.EventChild / %}
    </div>
    """


def test_dispatched_event_reaches_a_listening_method(page: Page, component_locator):
    component = component_locator(EventParent)
    component.locator("#go").click()
    expect(component.locator("#result")).to_have_text('{"id": 7}')


@lib.register
class RouteTarget(Component):
    template = "<div id='target'>target</div>"


@lib.register
class RouteHome(Component):
    @public(update=False)
    def leave(self):
        self.client._dispatch("tetra:navigate", {"path": "/target/"})

    template = "<div id='home'><button id='leave' @click='leave()'>x</button></div>"


@lib.register
class EventRouter(Router):
    routes = [route("target/", RouteTarget), route("home/", RouteHome)]
    template = """
    <div>
        <button id="navigate" @click="navigate('/target/')">x</button>{% router_view %}
    </div>
    """


@pytest.mark.parametrize("button", ["#leave", "#navigate"])
def test_navigation_by_event_and_method(page: Page, component_locator, button):
    component_locator(EventRouter)
    page.evaluate("Tetra.navigate('/home/')")
    page.locator(button).click()
    expect(page.locator("#target")).to_have_count(1)
    assert page.evaluate("location.pathname") == "/target/"
    assert page.evaluate("Alpine.store('route').path") == "/target/"
    page.evaluate("history.back()")
    expect(page.locator("#home")).to_have_count(1)


@lib.register
class IndicatorChild(Component):
    @public
    def save(self):
        pass

    template = """
    <div>
        <button class="save" t-indicator="#spinner-{{ key }}" @click="save()">x</button>
        <span class="spinner" id="spinner-{{ key }}" hidden>...</span>
    </div>
    """


@lib.register
class IndicatorParent(Component):
    template = """
    <div>
        {% client_updates.IndicatorChild key="a" / %}
        {% client_updates.IndicatorChild key="b" / %}
    </div>
    """


def test_request_only_affects_its_own_component(page: Page, component_locator):
    component = component_locator(IndicatorParent)
    routes = []
    page.route("**/__tetra__call/", routes.append)
    component.locator(".save").first.click()
    spinners = component.locator(".spinner")
    expect(spinners.nth(0)).to_be_visible()
    expect(spinners.nth(1)).to_be_hidden()
    # A parent needs WebSocket updates that this request triggers, see `sender_id`
    assert not component.evaluate("el => Alpine.$data(el).__activeRequests?.size")
    routes[0].continue_()
    expect(spinners.nth(0)).to_be_hidden()


@lib.register
class PushedChild(ReactiveComponent):
    subscription = "client.updates"
    title = public("")
    note = public("")
    template = """
    <div>
        <span id="title" x-text="title"></span><input x-model.debounce.10ms="note">
    </div>
    """


@lib.register
class PushedParent(Component):
    author = public("parent")
    template = """
    <div>
        <span id="author" x-text="author"></span>{% client_updates.PushedChild / %}
    </div>
    """


def test_pushed_data_only_changes_the_subscribed_component(
    page: Page, component_locator
):
    component = component_locator(PushedParent)
    component.locator("input").press_sequentially("typed")
    page.evaluate(
        """() => {
            const el = document.querySelector("#title").parentElement;
            Alpine.$data(el)._updateData({title: "new", author: "x", note: "server"});
        }"""
    )
    expect(component.locator("#title")).to_have_text("new")
    expect(component.locator("#author")).to_have_text("parent")
    expect(component.locator("input")).to_have_value("typed")
