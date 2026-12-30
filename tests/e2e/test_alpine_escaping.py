"""The bundled Alpine.js must not run attribute values as script.

Regression tests for Alpine.js 3.15.4, which had both flaws.
"""

import pytest
from playwright.sync_api import Page

from tetra import Component, Library, public

ui = Library("ui", "main")

BIND_PAYLOAD = 'x"+(window.__pwned=true)+"'
MORPH_PAYLOAD = 'x"><img src=x onerror="window.__pwned=true">'


@ui.register
class ObjectBinding(Component):
    title = public(BIND_PAYLOAD)
    template = """<div><span id="bound" x-bind="{ title: title }"></span></div>"""


@ui.register
class ChangingHandler(Component):
    payload = public("")

    @public
    def change(self):
        self.payload = MORPH_PAYLOAD

    template = """
    <div>
        <button id="change" @click="change()">Change</button>
        <span id="handler" @custom="'{{ payload }}'">Text</span>
    </div>
    """


@pytest.mark.playwright
def test_x_bind_object_does_not_evaluate_values(page: Page, component_locator):
    component = component_locator(ObjectBinding)
    page.wait_for_function("document.querySelector('#bound').title !== ''")
    assert component.locator("#bound").get_attribute("title") == BIND_PAYLOAD
    assert not page.evaluate("window.__pwned === true")


@pytest.mark.playwright
def test_morph_does_not_parse_handler_values_as_html(page: Page, component_locator):
    component = component_locator(ChangingHandler)
    component.locator("#change").click()
    page.wait_for_function(
        "document.querySelector('#handler').getAttribute('@custom').includes('img')"
    )
    page.wait_for_timeout(300)
    assert component.locator("#handler").get_attribute("@custom") == (
        f"'{MORPH_PAYLOAD}'"
    )
    assert not page.evaluate("window.__pwned === true")
