"""The i18n context variables (LANGUAGE_CODE, LANGUAGE_BIDI, ...) must be available
in component templates, even if the project does not configure the i18n context
processor."""

from django.utils import translation

from tetra import Library, BasicComponent
from tetra.helpers import render_component_tag
from utils.base_utils import extract_component_tag

i18n_lib = Library("i18n_test", "main")


@i18n_lib.register
class LanguageCodeComponent(BasicComponent):
    template = "<div id=\"component\">{{ LANGUAGE_CODE }}</div>"


def test_language_code_available_in_component_template(tetra_request):
    with translation.override("de"):
        content = render_component_tag(
            tetra_request, "{% i18n_test.LanguageCodeComponent / %}"
        )
    assert extract_component_tag(content).text == "de"
