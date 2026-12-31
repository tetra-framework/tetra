"""A directory component can inherit the CSS file of its base class."""

import os
import sys
from pathlib import Path

import pytest

from tetra import Library


@pytest.fixture
def package(tmp_path, monkeypatch):
    for name, base_import, base in [
        ("css_base", "from tetra import BasicComponent", "BasicComponent"),
        ("css_child", "from css_base import CssBase", "CssBase"),
    ]:
        directory = tmp_path / name
        directory.mkdir()
        class_name = name.title().replace("_", "")
        (directory / "__init__.py").write_text(
            f"{base_import}\n\n\nclass {class_name}({base}):\n"
            "    _is_directory_component = True\n    template = '<div></div>'\n"
        )
    (tmp_path / "css_base" / "css_base.css").write_text(".inherited { color: red }")
    monkeypatch.syspath_prepend(tmp_path)
    yield
    for name in ("css_base", "css_child"):
        sys.modules.pop(name, None)


def test_inherited_css_file_is_built(package, current_app):
    from css_child import CssChild

    library = Library("inherited_css", current_app)
    library.register(CssChild)
    library.build(force=True)
    built = Path(library.styles_path).parent / Path(library.styles_url).name
    assert ".inherited" in built.read_text()

    # Changes of the inherited file are recognized without `force`
    base_file = Path(sys.modules["css_base"].__file__).parent / "css_base.css"
    base_file.write_text(".changed { color: blue }")
    os.utime(base_file, (1, 1))
    library.build()
    built = Path(library.styles_path).parent / Path(library.styles_url).name
    assert ".changed" in built.read_text()
