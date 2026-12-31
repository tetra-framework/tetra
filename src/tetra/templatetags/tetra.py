import logging
import warnings
import re
import copy

from uuid import uuid4
from threading import local
from django import template
from django.http import HttpRequest
from django.template import RequestContext, TemplateSyntaxError, Context
from django.template.context_processors import i18n
from django.template.loader_tags import BlockNode, BLOCK_CONTEXT_KEY
from django.utils.html import conditional_escape
from django.utils.safestring import mark_safe, SafeString

from ..exceptions import ComponentError, ComponentNotFound
from ..component_register import resolve_component
from ..utils import remove_surrounding_quotes

logger = logging.getLogger(__name__)


class TetraTemplateTagException(Exception):
    pass


thread_local = local()
register = template.Library()


def get_nodes_by_type_deep(obj, node_type):
    thread_local.geting_nodes_by_type_deep = True
    node_list = obj.get_nodes_by_type(node_type)
    thread_local.geting_nodes_by_type_deep = False
    return node_list


@register.simple_tag(takes_context=True, name="tetra_scripts")
def scripts_placeholder_tag(context, include_alpine=False):
    placeholder = f"<!-- tetra scripts {uuid4()} -->"
    try:
        context.request.tetra_scripts_placeholder_string = placeholder.encode()
        context.request.tetra_scripts_placeholder_include_alpine = include_alpine
    except AttributeError:
        raise TetraTemplateTagException(
            '{% tetra_scripts %} tag requires "request" in the template context.'
        )
    return mark_safe(placeholder)


@register.simple_tag(takes_context=True, name="tetra_styles")
def styles_placeholder_tag(context):
    placeholder = f"<!-- tetra styles {uuid4()} -->"  #
    try:
        context.request.tetra_styles_placeholder_string = placeholder.encode()
    except AttributeError:
        raise TetraTemplateTagException(
            '{% tetra_styles %} tag requires "request" in the template context.'
        )
    return mark_safe(placeholder)


ALL_CONTEXT = object()


def token_attr(bit, parser):
    if "=" not in bit:
        return {}
    name, value = bit.split("=", 1)
    return {name: parser.compile_filter(value)}


@register.tag(name="component")
def do_component(parser, token):
    split_contents = token.split_contents()
    if len(split_contents) < 2:
        raise TemplateSyntaxError("Component tag requires a component name")
    component_name = split_contents[1]
    bits = split_contents[2:]

    component_name = component_name.strip("'\"")

    # If the tag ends with a / than it has no content, otherwise it does.
    has_content = True
    if (len(bits) > 0) and (bits[-1] == "/"):
        has_content = False
        bits = bits[:-1]

    # bits can be split into sections stating with one of:
    # 'args:', 'attrs:', 'context:', 'bind:' or ':'
    # The fist section defaults to 'args:' if it  is unprefixed.
    bits_grouped = {
        "args:": [],
        "attrs:": [],
        "context:": [],
        "bind:": [],
        ":": [],
    }
    binding_prefixes = ("bind:", ":")
    current_prefix = "args:"
    for bit in bits:
        if bit in bits_grouped:
            current_prefix = bit
        elif (
            bit.startswith("attrs:")
            or bit.startswith("context:")
            or bit.startswith("args:")
        ):
            # Handle full prefix matches first (attrs:, context:, args:)
            current_prefix = bit[: bit.index(":") + 1]
            bits_grouped[current_prefix].append(bit)
        elif bit.startswith(binding_prefixes):
            current_prefix = bit[: bit.index(":") + 1]
            bits_grouped[current_prefix].append(bit)
            current_prefix = "args:"
        else:
            bits_grouped[current_prefix].append(bit)

    # Args bits:
    args = []
    kwargs = {}
    for bit in bits_grouped["args:"]:
        # First we try to extract a potential kwarg from the bit
        kwarg = template.base.token_kwargs([bit], parser)
        if kwarg:
            # The kwarg was successfully extracted
            param, value = kwarg.popitem()
            if param in kwargs:
                # The keyword argument has already been supplied once
                raise TemplateSyntaxError(
                    f"Component '{component_name}' received multiple values for "
                    f"keyword argument '{param}'"
                )
            else:
                # All good, record the keyword argument
                kwargs[str(param)] = value
        else:
            if kwargs:
                raise TemplateSyntaxError(
                    f"Component '{component_name}' received some positional "
                    "argument(s) after some keyword argument(s)"
                )
            else:
                # Record the positional argument
                args.append(parser.compile_filter(bit))

    # Attrs bits:
    attrs = {}
    for bit in bits_grouped["attrs:"]:
        kwarg = token_attr(bit, parser)
        if kwarg:
            attr, value = kwarg.popitem()
            attrs[str(attr)] = value
        else:
            raise TemplateSyntaxError(
                f"Component '{component_name}' attrs must be prefixed by a attr name."
            )

    # Binding bits (bind: and : prefixes):
    bindings = {}
    for prefix_key in ["bind:", ":"]:
        prefix_bits = bits_grouped.get(prefix_key, [])
        for bit in prefix_bits:
            bit = bit.strip()
            if "=" in bit:
                # Remove the prefix and split on =
                for p in ["bind:", ":"]:
                    if bit.startswith(p):
                        bit = bit[len(p) :]
                        break
                child_attr, parent_attr = bit.split("=", 1)
                bindings[child_attr.strip()] = parent_attr.strip()
            else:
                # Shorthand: :name means bind name to same name
                for p in ["bind:", ":"]:
                    if bit.startswith(p):
                        bit = bit[len(p) :]
                        break
                bindings[bit.strip()] = bit.strip()

    # Context bits:
    if "__all__" in bits_grouped["context:"]:
        if len(bits_grouped["context:"]) > 1:
            raise TemplateSyntaxError(
                f"__all__ and multiple context arguments are mutually exclusive in "
                f"Component '{component_name}'."
            )
        context_args = ALL_CONTEXT
    elif "**context" in bits_grouped["context:"]:
        # TODO: remove in 1.0
        if len(bits_grouped["context:"]) > 1:
            raise TemplateSyntaxError(
                f"Component '{component_name}' has multiple context arguments as well a "
                "**context for all context."
            )
        context_args = ALL_CONTEXT
        warnings.warn(
            f"Component '{component_name}': 'context: **context' is deprecated and "
            f"will be removed in future versions of Tetra. Please use 'context: __all__' instead.",
            DeprecationWarning,
        )
    else:
        context_args = {}
        for bit in bits_grouped["context:"]:
            # First we try to extract a potential kwarg from the bit
            kwarg = template.base.token_kwargs([bit], parser)
            if kwarg:
                # The kwarg was successfully extracted
                param, value = kwarg.popitem()
                if param in context_args:
                    # The context argument has already been supplied once
                    raise TemplateSyntaxError(
                        f"Component '{component_name}' received multiple values for "
                        f"context argument '{param}'"
                    )
                else:
                    # All good, record the keyword argument
                    context_args[str(param)] = value
            else:
                # Record the unprefixed argument using the var name as the context arg.
                # so my_context_var is interpreted as my_context_var=my_context_var
                context_args[bit] = parser.compile_filter(bit)

    nodelist = None
    if has_content:
        # Parse the contents of the use tag, we reset the parser.__loaded_slots
        # so that we can reuse slot names inside each individual use tag
        current_loaded_slots = getattr(parser, "__loaded_slots", None)
        parser.__loaded_slots = []
        nodelist = parser.parse((f"/{component_name}",))
        if current_loaded_slots is not None:
            parser.__loaded_slots = (
                current_loaded_slots  # Return original __loaded_slots
            )
        parser.delete_first_token()

    return ComponentNode(
        component_name,
        args,
        kwargs,
        attrs=attrs,
        context_args=context_args,
        bindings=bindings,
        nodelist=nodelist,
        origin=parser.origin,
    )


class ComponentNode(template.Node):
    def __init__(
        self,
        component_name,
        args,
        kwargs,
        attrs=None,
        context_args=None,
        bindings=None,
        nodelist=None,
        origin=None,
    ):
        self.component_name = component_name
        self.args = args
        self.kwargs = kwargs
        self.attrs = attrs
        self.context_args = context_args
        self.bindings = bindings
        self.nodelist = nodelist
        self.slots = None
        self.prepare_slots(origin=origin)

    def __repr__(self):
        return f"<ComponentNode: {self.component_name}>"

    def get_nodes_by_type(self, nodetype):
        # This stops slots leeking out of scope.
        if nodetype == BlockNode and not getattr(
            thread_local, "geting_nodes_by_type_deep", False
        ):
            return []
        else:
            return super().get_nodes_by_type(nodetype)

    def prepare_slots(self, origin=None):
        if not self.nodelist:
            return
        default_slot = False

        for node in self.nodelist:
            if isinstance(node, template.base.TextNode) and re.match(r"^\s*$", node.s):
                continue
            if not isinstance(node, BlockNode):
                default_slot = True
                break

        if default_slot:
            slot = BlockNode("default", self.nodelist)
            slot.origin = origin
            self.slots = {"default": slot}
            self.nodelist = template.base.NodeList([slot])
            self.nodelist.contains_nontext = True
        else:
            self.slots = dict(
                (n.name, n) for n in self.nodelist.get_nodes_by_type(BlockNode)
            )

    def render(self, context: RequestContext) -> SafeString:
        """
        :param context: The template context in which the component is being rendered.
            It must include the "request" attribute.
        :return: The rendered component as a tag string or directly rendered component
            as per the resolved state.
        """
        # when component starts with "=", assume it is a dynamic variable name
        is_dynamic = self.component_name.startswith("=")
        if is_dynamic:
            # Handle dotted paths for dynamic component names
            path = self.component_name.split(".")
            path[0] = path[0][1:]
            # traverse the context for the component name
            c = context
            for part in path:
                try:
                    c = c[part]
                except TypeError:
                    c = getattr(c, part, None)
                except KeyError:
                    c = None

                if c is None:
                    raise ComponentNotFound(
                        f"Unable to resolve dynamic component: '{self.component_name}'"
                    )
            component_class = c
            if isinstance(component_class, str):
                component_class = resolve_component(context, component_class)
        else:
            component_class = resolve_component(context, self.component_name)

        try:
            request: HttpRequest = context.request
        except AttributeError:
            raise ComponentError(
                'Tetra Components require "request" in the template context.'
            )

        resolved_args = [var.resolve(context) for var in self.args]
        resolved_kwargs = {k: v.resolve(context) for k, v in self.kwargs.items()}
        resolved_attrs = {k: v.resolve(context) for k, v in self.attrs.items()}

        # check extra context arguments
        extra_context = getattr(component_class, "_extra_context", [])
        if type(extra_context) is str:
            extra_context = [extra_context]

        if self.context_args == ALL_CONTEXT or "__all__" in extra_context:
            # Use a copy, as the component adds its own attributes to the context
            resolved_context = copy.copy(context)
            resolved_context.push()
        else:
            resolved_context = RequestContext(request, {}, [i18n])

            # Handle _extra_context - add only explicitly requested context vars
            ctx = {}
            for k in extra_context:
                if k in context:
                    ctx[k] = context[k]
                else:
                    # this variable is not in context!
                    logger.warning(
                        f"Component {self} uses '{k}' in _extra_context, "
                        f"but it is not available in current context."
                    )
            if ctx:
                resolved_context.update(ctx)

        # add "tetra" helper object to the context
        resolved_context["tetra"] = {
            "current_url": (
                request.tetra.current_url
                if request.tetra
                else request.build_absolute_uri()
            ),
            "current_url_path": (
                request.tetra.current_url_path if request.tetra else request.path
            ),
            "current_url_full_path": (
                request.tetra.current_url_full_path
                if request.tetra
                else request.get_full_path()
            ),
        }

        if self.context_args != ALL_CONTEXT:
            # update context with the explicitly given params. This may not
            # happen if __all__ context is requested directly on the template tag.
            resolved_context.update(
                {k: v.resolve(context) for k, v in self.context_args.items()}
            )

        # add "slots" dict to context, to easily filter out if each slot is available
        if self.slots:
            resolved_context["slots"] = {}
            for slot in self.slots:
                resolved_context["slots"][slot] = True

        # Resolve bindings
        resolved_bindings = {
            k: v.resolve(context) if isinstance(v, template.Variable) else v
            for k, v in self.bindings.items()
        }

        # Note: Binding validation is done client-side.
        # If a binding references a non-existent attribute, it will simply
        # not sync (the watcher will find undefined values).

        slots = copy.copy(self.slots)
        if slots and BLOCK_CONTEXT_KEY in context.render_context:
            old_slot_context = context.render_context[BLOCK_CONTEXT_KEY]
            for slot_name, slot in slots.items():
                expose_as = getattr(slot, "expose_as", None)
                if expose_as:
                    new_slot = old_slot_context.get_block(expose_as)
                    if new_slot:
                        slots[slot_name] = new_slot

        children_state = context.get("_loaded_children_state", None)
        if "key" not in resolved_kwargs and "key" not in resolved_attrs:
            # Siblings of the same class need different keys, or they share one state.
            # Outside of components, count for the whole page.
            name = component_class.full_component_name()
            if "_child_key_counts" in context:
                counts = context["_child_key_counts"]
            else:
                if not hasattr(request, "_tetra_child_key_counts"):
                    request._tetra_child_key_counts = {}
                counts = request._tetra_child_key_counts
            counts[name] = counts.get(name, 0) + 1
            resolved_kwargs["key"] = (
                name if counts[name] == 1 else f"{name}-{counts[name]}"
            )
        key = resolved_kwargs.get("key", resolved_attrs.get("key"))
        if children_state and key in children_state and not is_dynamic:
            component_state = children_state[key]
            component = component_class.from_state(
                component_state,
                request,
                *resolved_args,
                **resolved_kwargs,
                _attrs=resolved_attrs,
                _bindings=resolved_bindings,
                _context=resolved_context,
                _slots=slots,
            )
            if "children" in component_state:
                component._loaded_children_state = component_state["children"]
            return component.render()
        else:
            return component_class.as_tag(
                request,
                *resolved_args,
                **resolved_kwargs,
                _attrs=resolved_attrs,
                _bindings=resolved_bindings,
                _context=resolved_context,
                _slots=slots,
            )


@register.tag(name="...")
def do_attr_tag(parser, token):
    split_contents = token.split_contents()
    if len(split_contents) < 2:
        raise TemplateSyntaxError("Attr tag requires at least one argument")
    bits = split_contents[1:]

    # Args bits:
    args = []
    for bit in bits:
        # First we try to extract a potential kwarg from the bit
        kwarg = token_attr(bit, parser)
        if kwarg:
            # The kwarg was successfully extracted
            param, value = kwarg.popitem()
            args.append({str(param): value})
        else:
            args.append(parser.compile_filter(bit))

    return AttrsNode(args)


INVALID_ATTR_NAME_RE = re.compile(r"""[\s"'<>/=]""")


class AttrsNode(template.Node):
    def __init__(self, args):
        self.args = args

    def arg_gen(self, context):
        for arg in self.args:
            if isinstance(arg, template.base.FilterExpression):
                resolved_arg = arg.resolve(context)
                for key, value in resolved_arg.items():
                    yield key, value
            else:
                for key, value in arg.items():
                    resolved_value = value.resolve(context)
                    yield key, resolved_value
        # add subscribed events as Alpine x-on attr

        c = self.origin.component
        if hasattr(c, "_event_subscriptions"):
            for event_name, method_name in c._event_subscriptions.items():
                yield f"x-on:{event_name}", f"{method_name}($event.detail)"

    def render(self, context):
        attrs = {}
        for key, value in self.arg_gen(context):
            if key == "class":
                # TODO: class from boolean var
                attrs.setdefault("class", set())
                attrs["class"].update(value.split())
            elif key == "style":
                # TODO: advanced style via dict or dotted path from vars
                attrs.setdefault("style", {})
                for rule in value.split(";"):
                    if not rule.strip():
                        continue
                    prop_key, prop_val = rule.split(":", 1)
                    attrs["style"][prop_key.strip()] = prop_val.strip()
            else:
                attrs[key] = value
        if "class" in attrs:
            attrs["class"] = " ".join(attrs["class"])
        if "style" in attrs:
            attrs["style"] = "; ".join(f"{k}: {v}" for k, v in attrs["style"].items())
        for key, value in list(attrs.items()):
            if value is False:
                del attrs[key]
        for key in attrs:
            if INVALID_ATTR_NAME_RE.search(key):
                raise ValueError(
                    f'Invalid attribute name "{key}" in the {{% ... %}} tag: '
                    "names must not contain whitespace, quotes, <, >, / or =."
                )
        return " ".join(
            k if v is True else f'{k}="{conditional_escape(v)}"'
            for k, v in attrs.items()
        )


@register.tag("slot")
def do_slot(parser, token):
    """
    Define a slot that can be overridden by child templates.
    Based on the native Django "block" tag but adds an extra attribute (expose_as) to the
    BlockNode indicating if it is possible to override in an extending template and
    under what name.
    Syntax to expose a slot under its own name as block
    {% slot slot_name expose %}
    Syntax to expose a slot under a different (block) name:
    {% slot slot_name expose as exposed_block_name %}
    """
    # token.split_contents() isn't useful here because this tag doesn't accept
    # variable as arguments.
    bits = token.contents.split()
    if len(bits) not in (2, 3, 5):
        raise TemplateSyntaxError("'%s' tag takes one, two or four arguments" % bits[0])
    if len(bits) > 2 and bits[2] != "expose":
        raise TemplateSyntaxError(
            "'%s' tag second argument can only be 'expose' if given" % bits[0]
        )
    if len(bits) == 5 and bits[3] != "as":
        raise TemplateSyntaxError(
            "'%s' tag third argument can only be 'as' if given" % bits[0]
        )

    slot_name = bits[1]

    if len(bits) == 5:
        expose_as = bits[4]
    elif len(bits) == 3:
        expose_as = slot_name
    else:
        expose_as = None

    # Keep track of the names of BlockNodes found in this template, so we can
    # check for duplication.
    try:
        if slot_name in parser.__loaded_slots:
            raise TemplateSyntaxError(
                "'%s' tag with name '%s' appears more than once" % (bits[0], slot_name)
            )
        parser.__loaded_slots.append(slot_name)
    except AttributeError:  # parser.__loaded_slots isn't a list yet
        parser.__loaded_slots = [slot_name]
    nodelist = parser.parse(("endslot",))

    # This check is kept for backwards-compatibility. See #3100.
    endslot = parser.next_token()
    acceptable_endblocks = ("endslot", "endslot %s" % slot_name)
    if endslot.contents not in acceptable_endblocks:
        parser.invalid_block_tag(endslot, "endslot", acceptable_endblocks)

    node = BlockNode(slot_name, nodelist)
    node.expose_as = expose_as
    node.origin = parser.origin  # Needed for persistent_id when pickeling
    return node


@register.tag(name="livevar")
def live_variable(parser, token) -> template.Node:
    """Renders a tag with dynamically filled/reactive HTML content from a
    Tetra/Alpine.js variable."""
    split_contents = token.split_contents()
    if len(split_contents) > 3:
        raise TemplateSyntaxError(
            "livevar tag requires maximum two arguments: the variable name, "
            "and optionally the HTML tag."
        )
    if len(split_contents) == 3:
        tag = split_contents[2]
        if "=" not in tag:
            raise TemplateSyntaxError(
                f"livevar 'tag' argument expects a variable assignment "
                f"(tag=<variable_name>), got '{tag}'"
            )
        _, tag = tag.split("=")
        tag = remove_surrounding_quotes(tag)
    else:
        tag = "span"

    var_name = split_contents[1]

    var_name = remove_surrounding_quotes(var_name)

    return LiveVariableNode(var_name, tag)


class LiveVariableNode(template.Node):
    def __init__(self, var_name: str, tag: str):
        self.var_name = var_name
        self.tag = tag

    def __repr__(self):
        return f"<LiveVariableNode: {self.var_name}>"

    def render(self, context):
        return mark_safe(
            f"<{self.tag} x-text='{self.var_name}' "
            f"x-show='{self.var_name}'></{self.tag}>"
        )


@register.filter(name="if")
def if_filter(value, condition):
    if condition:
        return value
    else:
        return ""


@register.filter(name="else")
def else_filter(value, else_value):
    if value:
        return value
    else:
        return else_value


@register.tag(name="router_view")
def do_router_view(parser, token):
    """
    Parse {% router_view %} tag for rendering matched route components.

    This tag is used within Router component templates to mark where the
    matched child component should be rendered.
    """
    return RouterViewNode()


class RouterViewNode(template.Node):
    def __repr__(self):
        return "<RouterViewNode>"

    def render(self, context: RequestContext) -> SafeString:
        """
        Render the matched component from router context.

        Looks for '_router_matched_component' in context, which should be
        set by the Router component during routing.
        """
        matched_component = context.get("_router_matched_component", "")

        if not matched_component:
            return mark_safe("")

        try:
            component_class = resolve_component(context, matched_component)
            request: HttpRequest = context.request

            # Create a new context based on the current context
            # This ensures library registration and other context is preserved

            if isinstance(context, RequestContext):
                resolved_context = RequestContext(
                    request, dict(context.flatten()), [i18n]
                )
            else:
                resolved_context = Context(dict(context.flatten()))

            # Update with routing-related context (ensure they're in the new context)
            for key in ["url_params", "_remaining_path", "_consumed_path"]:
                if key in context:
                    resolved_context[key] = context[key]

            logger.debug(f"Rendering router_view for component '{matched_component}'")

            # Render the matched component
            return component_class.as_tag(
                request,
                _context=resolved_context,
            )
        except Exception as e:
            logger.error(
                f"Error rendering router_view for component '{matched_component}': {e}"
            )
            return mark_safe("")
