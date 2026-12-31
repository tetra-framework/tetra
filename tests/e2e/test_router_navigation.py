"""Routing in the browser: redirects and methods of nested routers."""

import pytest
from playwright.sync_api import Page, expect

from tetra import Component, Library, public
from tetra.components.default.router import Router
from tetra.router import route

lib = Library("router_nav", "main")


@lib.register
class Target(Component):
    template = "<div id='target'>target</div>"


@lib.register
class OldPage(Component):
    template = "<div>{% Redirect to='/target/' / %}</div>"


@lib.register
class SubRouter(Router):
    routes = [route("a/", Target)]
    count = public(0)

    @public
    def bump(self):
        self.count += 1

    template = """
    <div>
        <button id="bump" @click="bump()">{{ count }}</button>{% router_view %}
    </div>
    """


@lib.register
class NavRouter(Router):
    routes = [
        route("target/", Target),
        route("old/", OldPage),
        route("sub/", SubRouter, delegate=True),
    ]
    template = "<div>{% router_view %}</div>"


@pytest.mark.playwright
def test_redirect_component(page: Page, component_locator):
    component_locator(NavRouter)
    start = page.evaluate("location.pathname")
    page.evaluate("Tetra.navigate('/old/')")
    expect(page.locator("#target")).to_have_count(1)
    page.wait_for_url("**/target/")
    # The redirecting page is not part of the history
    page.evaluate("history.back()")
    page.wait_for_function("path => location.pathname === path", arg=start)


@pytest.mark.playwright
def test_method_of_nested_router_keeps_the_route(page: Page, component_locator):
    component_locator(NavRouter)
    page.evaluate("Tetra.navigate('/sub/a/')")
    expect(page.locator("#target")).to_have_count(1)
    page.locator("#bump").click()
    expect(page.locator("#bump")).to_have_text("1")
    expect(page.locator("#target")).to_have_count(1)
