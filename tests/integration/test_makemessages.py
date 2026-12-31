from types import SimpleNamespace

import pytest

from tetra.management.commands.makemessages import TetraBuildFile


@pytest.mark.parametrize(
    "source, expected",
    [
        ('class A(Component):\n    template = "<div></div>"\n', True),
        ('class A(Component):\n    template: str = "<div></div>"\n', True),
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
