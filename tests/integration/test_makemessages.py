import shutil
from types import SimpleNamespace

import pytest
from django.core.management import call_command

from tetra.management.commands.makemessages import TetraBuildFile


@pytest.mark.parametrize(
    "source, expected",
    [
        ('class A(Component):\n    template = "<div></div>"\n', True),
        ('class A(Component):\n    template: str = "<div></div>"\n', True),
        ('class A(tetra.Component):\n    template = "<div></div>"\n', True),
        ("class A(Component):\n    template = load_it()\n", False),
        ("class A(Component):\n    template: str\n", False),
        ("class A(Component:\n", False),
    ],
)
def test_inline_templates_are_found(tmp_path, source, expected):
    directory = tmp_path / "components"
    directory.mkdir()
    file = directory / "default.py"
    file.write_text(source)
    build_file = TetraBuildFile(
        None,
        "django",
        SimpleNamespace(file=file.name, dirpath=str(directory), path=str(file)),
    )
    assert build_file.is_templatized is expected


SOURCE = '''\
from django.utils.translation import gettext_lazy as _


class First(Component):
    title = public(_("Python title"))
    template = """{% load i18n %}
    <div>ä {% translate "It's a template" %}
    {{ _("Variable text") }}</div>"""

    def greet(self):
        return _("Python message")


class Second(Component):
    template = '<b>{% load i18n %}{% translate "Short" %}</b>'
    label = _("After")
'''


@pytest.mark.skipif(not shutil.which("xgettext"), reason="needs GNU gettext")
def test_strings_of_python_code_and_templates_are_collected(tmp_path, monkeypatch):
    """The Python strings of files with an inline template were dropped."""
    app = tmp_path / "app"
    (app / "components").mkdir(parents=True)
    (app / "locale").mkdir()
    (app / "components" / "default.py").write_text(SOURCE, encoding="utf-8")
    monkeypatch.chdir(app)
    call_command("makemessages", locale=["de"], verbosity=0)

    messages = (app / "locale/de/LC_MESSAGES/django.po").read_text(encoding="utf-8")
    for line, text in [
        (5, "Python title"),
        (7, "It's a template"),
        (8, "Variable text"),
        (11, "Python message"),
        (15, "Short"),
        (16, "After"),
    ]:
        assert f'#: components/default.py:{line}\nmsgid "{text}"' in messages
    assert [f.name for f in (app / "components").iterdir()] == ["default.py"]
