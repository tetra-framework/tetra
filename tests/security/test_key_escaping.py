"""The component's ``key`` is printed as attribute of the root element."""

import pytest
from django.template import RequestContext, Template

from tetra import Library, public
from tetra.components.base import Component

key_lib = Library("key_escaping", "main")


@key_lib.register
class KeyComponent(Component):
    name = public('a"b')
    template = "<div></div>"


def _render(request, key):
    template = Template(
        "{% load tetra %}{% key_escaping.KeyComponent key=item_name / %}"
    )
    request.tetra_components_used = set()
    return template.render(RequestContext(request, {"item_name": key}))


@pytest.mark.django_db
def test_key_is_escaped(tetra_request):
    html = _render(tetra_request, '"><script>alert(1)</script>')
    assert "<script>" not in html
    assert 'key="&quot;&gt;&lt;script&gt;alert(1)&lt;/script&gt;"' in html


@pytest.mark.django_db
def test_harmless_key_is_unchanged(tetra_request):
    assert 'key="item-1"' in _render(tetra_request, "item-1")
