"""Children that come and go, bindings, dates, messages, and the offline queue."""

from datetime import date, datetime, time, timedelta

import pytest
from django.contrib import messages
from playwright.sync_api import Page, expect

from tetra import Component, Library, public

lib = Library("client_lifecycle", "main")
received = []
CALL_URL = "**/__tetra__call/"

pytestmark = pytest.mark.playwright


@lib.register
class Dates(Component):
    day = public(date(2024, 5, 6))
    at: time = public(time(12, 30))
    when = public(datetime(2024, 5, 6, 7, 8))

    @public
    def next(self):
        self.day += timedelta(days=1)
        self.at = self.at.replace(hour=self.at.hour + 1)
        self.when += timedelta(days=1)

    template = """
    <div>
        <input id="day" type="date" x-model="day">
        <input id="at" type="time" x-model="at">
        <span id="when" x-text="when.getDate()"></span>
        <button id="next" @click="next()">x</button>
        <button id="set" @click="when = new Date(2025, 0, 10, 12)">x</button>
    </div>
    """


def test_server_changes_of_dates_reach_the_browser(page: Page, component_locator):
    component = component_locator(Dates)
    component.locator("#next").click()
    expect(component.locator("#day")).to_have_value("2024-05-07")
    expect(component.locator("#at")).to_have_value("13:30:00")
    expect(component.locator("#when")).to_have_text("7")

    component.locator("#day").fill("2024-07-01")
    component.locator("#at").fill("20:15")
    component.locator("#set").click()
    component.locator("#next").click()
    expect(component.locator("#day")).to_have_value("2024-07-02")
    expect(component.locator("#at")).to_have_value("21:15:00")
    expect(component.locator("#when")).to_have_text("11")


@lib.register
class ToggledChild(Component):
    value = public("")
    count = public(0)

    @public
    def increment(self):
        self.count += 1

    template = """
    <div class="child">
        <input class="value" x-model="value"><span class="count" x-text="count"></span>
        <button class="increment" @click="increment()">+</button>
    </div>
    """


@lib.register
class ToggleParent(Component):
    show = public(True)
    text = public("")

    @public
    def toggle(self):
        self.show = not self.show

    template = """
    <div>
        <input id="text" x-model="text"><button id="toggle" @click="toggle()">x</button>
        {% if show %}
            {% client_lifecycle.ToggledChild :value=text key="a" / %}
            {% client_lifecycle.ToggledChild :value=text key="b" / %}
        {% endif %}
    </div>
    """


def test_child_works_after_it_was_removed(page: Page, component_locator):
    component = component_locator(ToggleParent)
    children = component.locator(".child")
    values = component.locator(".value")
    counts = component.locator(".count")

    # Both children are bound to the same attribute
    component.locator("#text").fill("a")
    expect(values.nth(0)).to_have_value("a")
    expect(values.nth(1)).to_have_value("a")

    component.locator(".increment").first.click()
    expect(counts).to_have_text(["1", "0"])
    component.locator("#toggle").click()
    expect(children).to_have_count(0)
    component.locator("#toggle").click()
    expect(counts).to_have_text(["0", "0"])
    component.locator(".increment").first.click()
    expect(counts).to_have_text(["1", "0"])

    # The new children get the value of the parent, and follow it again
    expect(component.locator("#text")).to_have_value("a")
    expect(values.nth(0)).to_have_value("a")
    component.locator("#text").fill("b")
    expect(values.nth(0)).to_have_value("b")
    expect(values.nth(1)).to_have_value("b")
    values.nth(1).fill("c")
    expect(component.locator("#text")).to_have_value("c")
    expect(values.nth(0)).to_have_value("c")


@lib.register
class MessageListener(Component):
    got = public("")

    def load(self, *args, **kwargs):
        if not self.request.headers.get("T-Request"):
            messages.info(self.request, "hello")

    template = """
    <div @tetra:new-message.document="got = $event.detail.message">
        <span id="got" x-text="got"></span>
    </div>
    """


def test_messages_of_the_page_reach_components(page: Page, component_locator):
    component = component_locator(MessageListener)
    expect(component.locator("#got")).to_have_text("hello")


@lib.register
class QueueCounter(Component):
    count = public(0)
    text = public("")

    @public
    def add(self, value):
        received.append((value, self.text))
        self.count += 1

    template = """
    <div>
        <span id="count" x-text="count"></span><input id="text" x-model="text">
        <button id="one" @click="add(1)">x</button>
        <button id="two" @click="add(2)">x</button>
    </div>
    """


def queue_two_calls(page, component):
    received.clear()
    page.route(CALL_URL, lambda route: route.abort())
    # Only the test starts the retries
    page.evaluate("() => { Tetra.scheduleQueueRetry = () => {} }")
    component.locator("#text").fill("first")
    component.locator("#one").click()
    page.wait_for_function("Tetra.offlineCallQueue.length === 1")
    component.locator("#two").click()
    page.wait_for_function("Tetra.offlineCallQueue.length === 2")


def process_queue(page):
    page.evaluate("Tetra.processOfflineCallQueue()")


def test_queue_survives_failed_retries(page: Page, component_locator):
    component = component_locator(QueueCounter)
    queue_two_calls(page, component)

    process_queue(page)
    assert page.evaluate("Tetra.offlineCallQueue.map(c => c.args[0])") == [1, 2]

    page.unroute(CALL_URL)
    page.route(CALL_URL, lambda route: route.fulfill(status=503, body="x"))
    component.locator("#text").fill("later")
    process_queue(page)
    assert page.evaluate("Tetra.offlineCallQueue.map(c => c.args[0])") == [1, 2]
    expect(component.locator("#text")).to_have_value("later")

    page.unroute(CALL_URL)
    process_queue(page)
    assert received == [(1, "later"), (2, "later")]
    expect(component.locator("#count")).to_have_text("2")


def test_rejected_call_is_rolled_back(page: Page, component_locator):
    component = component_locator(QueueCounter)
    queue_two_calls(page, component)
    page.evaluate(
        """() => {
            window.events = [];
            document.addEventListener(
                "tetra:call-rolled-back", (e) => events.push(e.detail.status)
            );
        }"""
    )
    page.unroute(CALL_URL)
    page.route(CALL_URL, lambda route: route.fulfill(status=403, body="x"))
    component.locator("#text").fill("later")
    process_queue(page)
    assert page.evaluate("events") == [403, 403]
    assert page.evaluate("Tetra.offlineCallQueue.length") == 0
    expect(component.locator("#text")).to_have_value("first")


def test_queued_call_of_a_removed_component(page: Page, component_locator):
    component = component_locator(QueueCounter)
    queue_two_calls(page, component)
    component.evaluate("el => el.remove()")
    process_queue(page)
    assert page.evaluate("Tetra.offlineCallQueue.map(c => c.args[0])") == [1, 2]
    page.unroute(CALL_URL)
    process_queue(page)
    assert received == [(1, "first"), (2, "first")]


def test_page_without_websockets_stays_online(page: Page, component_locator):
    component_locator(QueueCounter)
    page.evaluate("() => { window.__tetra_useWebsockets = false; Tetra.ws = null }")
    page.evaluate("Tetra.checkOnlineStatus()")
    assert page.evaluate("Alpine.store('tetraStatus').online") is True
