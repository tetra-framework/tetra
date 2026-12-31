from sourcetypes import django_html

from tetra import Component


class Redirect(Component):
    """
    A component that redirects to another path when rendered.
    """

    to: str = ""

    # Replace the history entry, else the back button would lead to the redirect again.
    template: django_html = """
    <div x-init="Tetra.navigate('{{ to|escapejs }}', true)"></div>
    """

    def load(self, to: str, *args, **kwargs):
        self.to = to
