import ast
import os

from django.core.management.commands.makemessages import (
    Command as MakeMessagesCommand,
    BuildFile,
)
from django.utils.functional import cached_property
from django.utils.translation.template import templatize


def mark_for_translation(s):
    """Mark a string for translation without translating it immediately."""
    from django.utils.translation import gettext_noop

    return gettext_noop(s)


class TetraBuildFile(BuildFile):
    """A Python file, which may contain components with inline templates.

    xgettext gets a copy of the file, in which the templates are replaced with Python code
    that contains their translatable strings. So the strings of the Python code around them
    are found too, and the line numbers stay the same.
    """

    @cached_property
    def inline_templates(self) -> list[ast.Constant]:
        """The strings that are assigned to `template` in the body of a class."""
        if (
            self.domain != "django"
            or not self.translatable.file.endswith(".py")
            or not (
                self.translatable.file == "components.py"
                or "components" in self.translatable.dirpath
            )
        ):
            return []
        with open(self.path, encoding="utf-8") as file:
            content = file.read()
        try:
            tree = ast.parse(content)
        except (SyntaxError, SyntaxWarning):
            return []

        templates = []
        for node in ast.walk(tree):
            if not isinstance(node, ast.ClassDef):
                continue
            for stmt in node.body:
                if isinstance(stmt, ast.Assign):
                    targets = stmt.targets
                elif isinstance(stmt, ast.AnnAssign):
                    targets = [stmt.target]
                else:
                    continue
                if (
                    any(isinstance(t, ast.Name) and t.id == "template" for t in targets)
                    and isinstance(stmt.value, ast.Constant)
                    and isinstance(stmt.value.value, str)
                ):
                    templates.append(stmt.value)
        return templates

    @cached_property
    def is_templatized(self):
        return bool(self.inline_templates) or super().is_templatized

    def preprocess(self):
        if not self.inline_templates:
            return super().preprocess()

        with open(self.path, encoding="utf-8") as file:
            # The positions of `ast` count bytes
            lines = [line.encode() for line in file.readlines()]
        # From the last to the first, so that the positions stay valid
        for node in sorted(self.inline_templates, key=lambda n: n.lineno, reverse=True):
            code = templatize(node.value, origin=self.path)
            start, end = node.lineno - 1, node.end_lineno - 1
            # Keep the number of lines, e.g. if the string contains an escaped newline
            missing = (end - start) - code.count("\n")
            lines[start : end + 1] = [
                lines[start][: node.col_offset]
                + code.encode()
                + b"\n" * max(missing, 0)
                + lines[end][node.end_col_offset :]
            ]
        with open(self.work_path, "wb") as file:
            file.write(b"".join(lines))


class Command(MakeMessagesCommand):
    """Django's makemessages command which includes .py files that contain inline
    templates within Tetra components."""

    build_file_class = TetraBuildFile
