"""Data that only the browser has: nested scopes, selected files, and child components."""

import json

import pytest
from django import forms
from playwright.sync_api import Page, expect

from tetra import Component, Library, ReactiveComponent, public
from tetra.components import FormComponent
from tetra.components.default.router import Router
from tetra.router import route

lib = Library("client_state", "main")
submitted = []

pytestmark = pytest.mark.playwright


def file(name="a.txt", content=b"content"):
    return {"name": name, "mimeType": "text/plain", "buffer": content}


@lib.register
class NestedScope(Component):
    count = public(0)

    @public
    def bump(self):
        self.count += 1

    @public
    def push(self):
        self.count = 10
        self.update_data()

    template = """
    <div>
        <b id="count">{{ count }}</b><i x-text="count"></i>
        <div x-data="{ open: true }" id="inner">
            <button id="bump" x-show="open" @click="bump()">bump</button>
            <button id="push" @click="push()">push</button>
            <button id="remove" @click="_removeComponent()">remove</button>
        </div>
    </div>
    """


def test_methods_work_in_nested_scopes(page: Page, component_locator):
    """The response replaced the element with the nearest x-data."""
    component = component_locator(NestedScope)
    component.locator("#bump").click()
    expect(component.locator("#count")).to_have_text("1")
    expect(component.locator("i")).to_have_text("1")
    expect(component.locator("#inner #count")).to_have_count(0)
    component.locator("#push").click()
    expect(component.locator("i")).to_have_text("10")
    component.locator("#remove").click()
    expect(page.locator("#inner")).to_have_count(0)
    expect(page.locator("#count")).to_have_count(0)


class UploadForm(forms.Form):
    title = forms.CharField(required=False)
    attachment = forms.FileField(required=False)


@lib.register
class Upload(FormComponent):
    form_class = UploadForm

    def form_valid(self, form):
        upload = form.cleaned_data["attachment"]
        submitted.append(upload and upload.read())
        self._reset()

    template = """
    <div>
        {{ form.attachment }}
        <u x-text="attachment?.name || 'none'"></u>
        <button class="submit" @click="submit()">submit</button>
        <button class="reset" @click="reset()">reset</button>
    </div>
    """


@lib.register
class UploadParent(Component):
    count = public(0)

    @public
    def bump(self):
        self.count += 1

    template = """
    <div>
        <button id="bump" @click="bump()">{{ count }}</button>
        <input id="other" name="attachment" value="keep">
        {% client_state.Upload / %}
    </div>
    """


def test_parent_keeps_the_selected_file_of_a_child(page: Page, component_locator):
    submitted.clear()
    component = component_locator(UploadParent)
    component.locator("#id_attachment").set_input_files(file())
    component.locator("#bump").click()
    expect(component.locator("#bump")).to_have_text("1")
    expect(component.locator("u")).to_have_text("a.txt")
    component.locator(".submit").click()
    expect(component.locator("u")).to_have_text("none")
    assert submitted == [b"content"]
    expect(component.locator("#other")).to_have_value("keep")
    assert component.locator("#id_attachment").input_value() == ""
    # The file is not submitted again
    component.locator(".submit").click()
    page.wait_for_timeout(300)
    assert submitted == [b"content", None]


def test_reset_removes_the_selected_file(page: Page, component_locator):
    component = component_locator(Upload)
    component.locator("#id_attachment").set_input_files(file())
    expect(component.locator("u")).to_have_text("a.txt")
    component.locator(".reset").click()
    expect(component.locator("u")).to_have_text("none")


def test_file_of_a_queued_call_is_uploaded(page: Page, component_locator):
    submitted.clear()
    component = component_locator(Upload)
    component.locator("#id_attachment").set_input_files(file())
    page.context.set_offline(True)
    component.locator(".submit").click()
    page.wait_for_function("Tetra.offlineCallQueue.length === 1")
    page.context.set_offline(False)
    expect(component.locator("u")).to_have_text("none")
    assert submitted == [b"content"]


@lib.register
class Draft(Component):
    text = public("")
    template = "<div><input class='draft' x-model='text'></div>"


@lib.register
class Rows(ReactiveComponent):
    subscription = "client.rows"
    rows = ["a", "b"]

    def load(self):
        self.rows = list(type(self).rows)

    template = """
    <div>
        {% for row in rows %}<p>{{ row }}</p>{% endfor %}
        {% client_state.Draft / %}
    </div>
    """


def test_removed_item_updates_the_collection(page: Page, component_locator, monkeypatch):
    """Lists without a component for each row still showed the removed item."""
    component = component_locator(Rows)
    component.locator(".draft").fill("typed")
    monkeypatch.setattr(Rows, "rows", ["b"])
    message = {
        "protocol": "tetra-1.0",
        "type": "component.removed",
        "payload": {"group": "client.rows", "target_group": "client.rows.1"},
    }
    # The test server has no WebSockets, and reactive components queue calls without one
    page.evaluate("Tetra.ws = {readyState: WebSocket.OPEN, send() {}}")
    page.evaluate(f"Tetra.handleWebsocketMessage({json.dumps(message)})")
    expect(component.locator("p")).to_have_text(["b"])
    expect(component.locator(".draft")).to_have_value("typed")


@lib.register
class Search(Component):
    query: str = ""
    template = "<div id='query'>{{ query }}</div>"

    def load(self, mode="", *args, **kwargs):
        self.query = f"{mode}:{self.request.tetra.current_url.partition('?')[2]}"


@lib.register
class SearchRouter(Router):
    routes = [route("search/", Search, mode="fast")]
    template = """
    <div>
        {% Link to="/search/" %}all{% /Link %}
        {% Link to="/search/?q=1" %}one{% /Link %}
        {% router_view %}
    </div>
    """


@lib.register
class QueryPusher(Component):
    @public(update=False)
    def push(self):
        self.push_url("/search/?q=pushed")

    template = "<button id='outside' @click='push()'>push</button>"


@lib.register
class TwoRouters(Component):
    template = '''
    <div>
        {% client_state.SearchRouter key="a" / %}{% client_state.SearchRouter key="b" / %}
        {% client_state.QueryPusher / %}
    </div>
    '''


def test_all_routers_follow_the_query(page: Page, component_locator):
    component = component_locator(TwoRouters)
    queries = component.locator("#query")
    page.evaluate("Tetra.navigate('/search/')")
    expect(queries).to_have_text(["fast:", "fast:"])
    page.evaluate("Tetra.navigate('/search/?q=1')")
    expect(queries).to_have_text(["fast:q=1", "fast:q=1"])
    component.locator("#outside").click()
    expect(queries).to_have_text(["fast:q=pushed", "fast:q=pushed"])


def test_navigation_with_another_query(page: Page, component_locator):
    component = component_locator(SearchRouter)
    links = component.locator("a")
    links.nth(0).click()
    expect(component.locator("#query")).to_have_text("fast:")
    expect(links.nth(1)).not_to_have_class("active")
    links.nth(1).click()
    expect(component.locator("#query")).to_have_text("fast:q=1")
    expect(links.nth(1)).to_have_class("active")
    page.evaluate("history.back()")
    expect(component.locator("#query")).to_have_text("fast:")


@lib.register
class Pager(Component):
    page = public(1)
    visits = 0

    @public
    def next(self):
        self.page += 1
        self.visits += 1
        self.push_url(f"/pager/?page={self.page}")

    @public
    def filter(self):
        self.visits += 1
        self.update_search_param("q", "x")

    template = """
    <div>
        <b id="page">{{ page }}/{{ visits }}</b>
        <button id="next" @click="next()">next</button>
        <button id="filter" @click="filter()">filter</button>
    </div>
    """


@lib.register
class PagerRouter(Router):
    routes = [route("pager/", Pager)]
    template = """
    <div>{% Link to="/pager/?page=2&q=x" %}link{% /Link %}{% router_view %}</div>
    """


def test_component_that_changes_the_query_keeps_its_state(page: Page, component_locator):
    component = component_locator(PagerRouter)
    page.evaluate("Tetra.navigate('/pager/')")
    component.locator("#next").click()
    expect(component.locator("#page")).to_have_text("2/1")
    component.locator("#filter").click()
    expect(component.locator("#page")).to_have_text("2/2")
    expect(component.locator("a")).to_have_class("active")
    page.wait_for_timeout(300)
    expect(component.locator("#page")).to_have_text("2/2")


@lib.register
class SlotBox(Component):
    template = "<div class='box'>{% slot default %}{% endslot %}</div>"


@lib.register
class SlotParent(Component):
    count = public(0)

    @public
    def bump(self, amount):
        self.count += amount

    template = """
    <div>
        <b id="count">{{ count }}</b>
        {% client_state.SlotBox %}
            <button id="bump" @click="bump(2)">bump</button>
        {% /client_state.SlotBox %}
    </div>
    """


def test_slot_content_calls_methods_of_its_component(page: Page, component_locator):
    """The state of the component with the slot was sent, which the server refused."""
    component = component_locator(SlotParent)
    component.locator("#bump").click()
    expect(component.locator("#count")).to_have_text("2")
    component.locator("#bump").click()
    expect(component.locator("#count")).to_have_text("4")
    expect(component.locator(".box #bump")).to_have_count(1)


@lib.register
class LoopEvents(Component):
    items = public([1])
    count = public(0)

    @public
    def bump(self):
        self.count += 1

    template = """
    <div>
        <b id="count">{{ count }}</b>
        <template x-for="i in items">
            <button id="bump" @click="bump()" @tetra:before-request="log.push('before')"
                    @tetra:after-request="log.push('after')">x</button>
        </template>
    </div>
    """
    script = """
    export default { log: [] }
    """


def test_request_events_reach_the_trigger_element(page: Page, component_locator):
    component = component_locator(LoopEvents)
    component.locator("#bump").click()
    expect(component.locator("#count")).to_have_text("1")
    data = "Alpine.$data(document.querySelector('#count')).log.join()"
    assert page.evaluate(data) == "before,after"


@lib.register
class Caller(Component):
    n = public(0)

    @public
    def up(self):
        self.n += 1
        self.client._parent.bump(3)

    template = "<div><b id='n'>{{ n }}</b><button id='up' @click='up()'>up</button></div>"


@lib.register
class CallerParent(Component):
    total = public(0)

    @public
    def bump(self, amount):
        self.total += amount

    template = "<div><b id='total'>{{ total }}</b>{% client_state.Caller / %}</div>"


def test_child_keeps_its_state_after_calling_the_parent(page: Page, component_locator):
    component = component_locator(CallerParent)
    component.locator("#up").click()
    expect(component.locator("#total")).to_have_text("3")
    expect(component.locator("#n")).to_have_text("1")


@lib.register
class RemovableRows(Component):
    rows = public([1, 2])

    @public
    def remove(self, row):
        self.rows = [r for r in self.rows if r != row]

    template = """
    <div id="rows" @tetra:component-updated="updates++">
        {% for row in rows %}
        <p x-data="{ open: false }"><button @click="remove({{ row }})">x</button></p>
        {% endfor %}
        {% if rows %}<button id="plain" @click="remove(1)">plain</button>{% endif %}
    </div>
    """
    script = """
    export default { updates: 0 }
    """


def test_update_event_arrives_if_the_trigger_is_removed(page: Page, component_locator):
    component = component_locator(RemovableRows)
    updates = "Alpine.$data(document.querySelector('#rows')).updates"
    component.locator("p button").nth(1).click()
    expect(component.locator("p")).to_have_count(1)
    assert page.evaluate(updates) == 1
    component.locator("#plain").click()
    expect(component.locator("#plain")).to_have_count(0)
    assert page.evaluate(updates) == 2
