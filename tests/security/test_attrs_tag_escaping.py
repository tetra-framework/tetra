"""The ``{% ... %}`` attribute tag must autoescape values and validate names."""

import pytest
from django.template import Context, Origin, Template

EVIL = '"><script>alert(1)</script>'


def render(source, **context):
    # the attribute tag expects to be rendered from a component template
    origin = Origin("attrs-test")
    origin.component = object()
    template = Template("{% load tetra %}" + source, origin=origin)
    return template.render(Context(context))


def test_values_from_dict_are_escaped():
    html = render("<div {% ... attrs %}>", attrs={"title": EVIL})
    assert "<script>" not in html
    assert 'title="&quot;&gt;&lt;script&gt;' in html


def test_values_passed_directly_are_escaped():
    html = render("<div {% ... title=value %}>", value=EVIL)
    assert "<script>" not in html
    assert 'title="&quot;&gt;&lt;script&gt;' in html


def test_class_and_style_are_escaped():
    html = render(
        "<div {% ... attrs %}>",
        attrs={"class": 'a"onmouseover="x', "style": 'color: red" onclick="x'},
    )
    assert html.count('"') == 4
    assert "&quot;" in html


def test_safe_literals_with_alpine_expressions_stay_unchanged():
    html = render("""<div {% ... @click="open = !open; x = 'a' && b" %}>""")
    assert """@click="open = !open; x = 'a' && b\"""" in html


def test_marked_safe_value_is_unchanged():
    from django.utils.safestring import mark_safe

    html = render("<div {% ... title=value %}>", value=mark_safe("a &amp; b"))
    assert 'title="a &amp; b"' in html


def test_boolean_values():
    html = render("<input {% ... checked=yes disabled=no %}>", yes=True, no=False)
    assert "<input checked>" in html


@pytest.mark.parametrize(
    "name", ["@click.prevent", "x-on:foo.window", ":class", "x-bind:class", "data-x"]
)
def test_valid_attribute_names_work(name):
    html = render("<div {% ... attrs %}>", attrs={name: "v"})
    assert f'{name}="v"' in html


@pytest.mark.parametrize(
    "name", ["a b", 'a"b', "a'b", "a<b", "a>b", "a/b", "a=b", "x onclick=alert(1) y"]
)
def test_invalid_attribute_names_are_rejected(name):
    with pytest.raises(ValueError, match=r"attribute name"):
        render("<div {% ... attrs %}>", attrs={name: "v"})
