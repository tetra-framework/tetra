"""The render mode is kept in a thread local, which outlives a single request."""

import pytest

from tetra import Library, public
from tetra.components.base import Component, RenderDataMode, thread_local

render_mode_lib = Library("render_mode", "main")


@render_mode_lib.register
class FailingRenderComponent(Component):
    name = public("")
    fail = False

    def get_context_data(self, **kwargs):
        if self.fail:
            raise ValueError("rendering failed")
        return super().get_context_data(**kwargs)

    template = "<div></div>"


@pytest.mark.django_db
def test_render_mode_is_reset_if_rendering_fails(tetra_request):
    failing = FailingRenderComponent(tetra_request)
    failing.fail = True
    try:
        with pytest.raises(ValueError, match="rendering failed"):
            failing.render(mode=RenderDataMode.MAINTAIN)

        # the next request in the same thread must render its data as usual
        html = FailingRenderComponent(tetra_request).render()
        assert "x-data-maintain" not in html
        assert "render_mode__failing_render_component(" in html
    finally:
        # don't leak the mode into other tests if this one fails
        vars(thread_local).pop("_tetra_render_mode", None)
