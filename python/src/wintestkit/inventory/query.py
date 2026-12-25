"""Reuse-first questions over the static inventory: ``describe`` one page, ``find`` what exists.

Both functions are pure over an :class:`~wintestkit.inventory.model.Inventory`: no project module
is imported, no application is needed and nothing is read from disk. ``wtk describe``, ``wtk find``
and the MCP server call them directly; :func:`describe_document` and :func:`find_document` wrap the
answer in the shared JSON envelope (:mod:`wintestkit.envelope`).

``describe`` answers "what does this page offer and how is it scoped": its ancestry, the window it
is searched in, the components it mounts, every accessible selector (declared and effective
locator, scope chain, where it is declared) and every method, with the code that already uses
them. ``find`` answers "does something like this already exist": it searches selectors,
components, pages, methods and flows, ranks exact identifier hits ahead of token hits ahead of
substring hits (ties by file, range and id) and says why each one matched.

The answer never claims what the inventory did not see: when a file could not be read the
result is ``partial`` and ``complete`` is false, so a missing hit never proves a selector does not
exist.
"""

from __future__ import annotations

import difflib
import json
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path, PurePosixPath
from typing import Any, Literal, cast

from wintestkit import envelope
from wintestkit.envelope import Diagnostic, Truncation
from wintestkit.errors import WtkError
from wintestkit.inventory.model import (
    Binding,
    Definition,
    FlowInfo,
    Intent,
    IntentBinding,
    Inventory,
    Mount,
    PageInfo,
    Parameter,
    Reference,
    ScopeStep,
    SourceRef,
)

__all__ = [
    "KINDS",
    "FindHit",
    "FindQuery",
    "FindResult",
    "QueryError",
    "Why",
    "describe",
    "describe_document",
    "find",
    "find_document",
    "locator_text",
    "resolve_page",
    "signature_text",
    "source_location",
]

Kind = Literal["selector", "component", "page", "intent", "flow"]
KINDS: tuple[Kind, ...] = ("selector", "component", "page", "intent", "flow")

#: How many mount sites one page may produce before the walk stops (and says so).
_MOUNT_LIMIT = 2_000
#: How many callers one result lists before it only counts the rest.
DEFAULT_MAX_CALLERS = 10
#: How many bindings one hit lists before it only counts the rest.
DEFAULT_MAX_BINDINGS = 25
DEFAULT_LIMIT = 50
_MAX_WHY = 6


# -- errors ---------------------------------------------------------------------------------------


class QueryError(Exception):
    """The question cannot be answered as asked (bad target, nothing to search for).

    ``code`` is a short slug (``malformed-target``, ``ambiguous-target``, ``target-not-found``,
    ``not-a-page``, ``usage``); ``choices`` lists what the caller could have meant. The message
    is plain and says what to do next. Commands map every ``QueryError`` to exit code 2.
    """

    def __init__(
        self,
        code: str,
        message: str,
        *,
        choices: Iterable[str] = (),
        diagnostics: Iterable[Diagnostic] = (),
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.choices = tuple(choices)
        self.diagnostics = tuple(diagnostics)

    def text(self) -> str:
        """The message with the choices, one per line."""
        lines = [self.message, *(f"  {choice}" for choice in self.choices)]
        return "\n".join(lines)

    def document(self, command: str) -> dict[str, Any]:
        """The error as the JSON document of ``command``."""
        data = envelope.error_document(
            command, code=self.code, message=self.message, diagnostics=self.diagnostics
        )
        if self.choices:
            data["choices"] = list(self.choices)
        return data


# -- text helpers ---------------------------------------------------------------------------------


def source_location(source: SourceRef) -> str:
    """``file:line`` with a 1-based line, the way editors and compilers print it."""
    return f"{source.file}:{source.range.start.line + 1}"


def _qualname(identifier: str) -> str:
    """``Class.member`` of ``file::Class.member``."""
    return identifier.partition("::")[2] or identifier


def _file_of(identifier: str) -> str:
    return identifier.partition("::")[0]


def locator_text(
    locator: Mapping[str, Any], kind: str = "element", element_type: str | None = None
) -> str:
    """A locator as ``Button[AutomationId="plusButton"]`` or ``Window[Name="Orders"]``.

    ``locator`` is the dict ``wtk discover --json`` emits. Falls back to compact JSON when the
    locator cannot be described (the inventory never evaluates anything, so odd input stays odd).
    """
    from wintestkit.engine.locator import Locator, WindowLocator

    try:
        if kind == "window":
            window = locator.get("window", {})
            data: Mapping[str, Any] = (
                cast("Mapping[str, Any]", window) if isinstance(window, Mapping) else {}
            )
            return WindowLocator.from_dict(data).describe()
        return Locator.from_dict(dict(locator)).describe(element_type)
    except (ValueError, TypeError, KeyError, WtkError):
        shown = {key: value for key, value in locator.items() if key != "written"}
        return json.dumps(shown, separators=(",", ":"), ensure_ascii=False, default=str)


def signature_text(name: str, parameters: Sequence[Parameter], returns: str | None = None) -> str:
    """``add(first: int, second: int) -> None`` from the parameters as written in source."""
    parts: list[str] = []
    keyword_marker_needed = True
    previous_positional_only = False
    for parameter in parameters:
        if previous_positional_only and parameter.kind != "positional-only":
            parts.append("/")
            previous_positional_only = False
        if parameter.kind == "var-positional":
            keyword_marker_needed = False
        if parameter.kind == "keyword-only" and keyword_marker_needed:
            parts.append("*")
            keyword_marker_needed = False
        text = {"var-positional": "*", "var-keyword": "**"}.get(parameter.kind, "") + parameter.name
        if parameter.annotation is not None:
            text += f": {parameter.annotation}"
        default = parameter.display_default
        if default is not None:
            text += f" = {default}" if parameter.annotation else f"={default}"
        parts.append(text)
        previous_positional_only = parameter.kind == "positional-only"
    if previous_positional_only:
        parts.append("/")
    suffix = f" -> {returns}" if returns is not None else ""
    return f"{name}({', '.join(parts)}){suffix}"


def _scope_dict(step: ScopeStep) -> dict[str, Any]:
    data = step.to_dict()
    data["text"] = locator_text(step.locator, "window" if step.kind == "window" else "element")
    return data


def _binding_dict(binding: Binding) -> dict[str, Any]:
    data = binding.to_dict()
    data["evidence"] = "unresolved" if binding.dynamic else "candidate"
    data["locatorText"] = locator_text(binding.locator, binding.kind, binding.element_type)
    data["window"] = _scope_dict(binding.window) if binding.window is not None else None
    data["scopes"] = [_scope_dict(scope) for scope in binding.scopes]
    return data


def _definition_dict(definition: Definition) -> dict[str, Any]:
    data = definition.to_dict()
    data["display"] = _qualname(definition.id)
    data["locatorText"] = locator_text(definition.locator, definition.kind, definition.element_type)
    return data


def _intent_dict(intent: Intent) -> dict[str, Any]:
    data = intent.to_dict()
    data["display"] = _qualname(intent.id)
    data["signature"] = signature_text(intent.name, intent.parameters, intent.returns)
    return data


def _flow_dict(flow: FlowInfo) -> dict[str, Any]:
    data = flow.to_dict()
    data["display"] = flow.name
    data["signature"] = signature_text(flow.name, flow.parameters)
    return data


def _sort_key(source: SourceRef) -> tuple[str, int, int]:
    start = source.range.start
    return (source.file, start.line, start.character)


# -- target resolution ----------------------------------------------------------------------------

_IDENTIFIER = re.compile(r"^[^\W\d]\w*$")
_DOTTED = re.compile(r"^[^\W\d]\w*(\.[^\W\d]\w*)*$")


def _normalize_file(inventory: Inventory, text: str) -> str | None:
    """A project-relative posix path for ``text`` (``None``: it points outside the project)."""
    text = text.strip().replace("\\", "/")
    path = PurePosixPath(text)
    if path.is_absolute() or re.match(r"^[A-Za-z]:/", text):
        try:
            return Path(text).resolve().relative_to(inventory.root).as_posix()
        except (ValueError, OSError):
            return None
    parts = [part for part in path.parts if part != "."]
    if not parts or ".." in parts:
        return None
    return "/".join(parts)


def _page_ids_in(inventory: Inventory, file: str) -> list[str]:
    return [page.id for page in inventory.pages.values() if page.file == file]


def _incomplete_note(inventory: Inventory) -> str:
    if inventory.complete:
        return ""
    return " Some files could not be read, so it may still exist there; see the diagnostics."


def resolve_page(inventory: Inventory, target: str, *, option: str | None = None) -> PageInfo:
    """The page or component a ``describe``/``--page`` target names.

    ``target`` is ``FILE::Name`` (``FILE`` project-relative, posix or Windows separators) or a bare
    class name. A bare name that several files define raises an ``ambiguous-target``
    :class:`QueryError` that lists the ``FILE::Name`` choices. ``option`` names the command-line
    option for messages (``--page``).
    """
    prefix = f"{option}: " if option else ""
    text = target.strip()
    if not text:
        raise QueryError(
            "malformed-target",
            f"{prefix}Give a page as FILE::Page (for example pages/standard.py::StandardPage) "
            "or a class name.",
        )
    if "::" in text:
        file_part, _, name = text.partition("::")
        file = _normalize_file(inventory, file_part) if file_part.strip() else None
        if file is None or not name.strip():
            raise QueryError(
                "malformed-target",
                f"{prefix}'{text}' is not a page. Write it as FILE::Page, with a project-relative "
                "FILE, for example pages/standard.py::StandardPage.",
            )
        name = name.strip()
        if not _DOTTED.match(name):
            raise QueryError(
                "malformed-target",
                f"{prefix}'{text}' is not a page. Write it as FILE::Page, "
                "for example pages/standard.py::StandardPage.",
            )
        return _resolve_in_file(inventory, text, file, name, prefix)
    if not _IDENTIFIER.match(text):
        choices = (
            _page_ids_in(inventory, _normalize_file(inventory, text) or "")
            if text.endswith(".py")
            else []
        )
        raise QueryError(
            "malformed-target",
            f"{prefix}'{text}' is not a page. Write it as FILE::Page "
            "(for example pages/standard.py::StandardPage) or as a class name.",
            choices=choices,
        )
    matches = sorted(
        (page for page in inventory.pages.values() if page.name == text), key=lambda p: p.id
    )
    if len(matches) == 1:
        return matches[0]
    if len(matches) > 1:
        raise QueryError(
            "ambiguous-target",
            f"{prefix}{len(matches)} files define a page or component named {text}. "
            "Write FILE::Name with one of these:",
            choices=[page.id for page in matches],
        )
    raise _not_found(inventory, text, prefix)


def _resolve_in_file(
    inventory: Inventory, text: str, file: str, name: str, prefix: str
) -> PageInfo:
    found = inventory.page_by_file_and_name(file, name)
    if found is not None:
        return found
    folded = f"{file}::{name}".casefold()
    same = [page for page in inventory.pages.values() if page.id.casefold() == folded]
    if len(same) == 1:
        return same[0]
    head = name.partition(".")[0]
    owner = inventory.page_by_file_and_name(file, head)
    if owner is not None and head != name:
        raise QueryError(
            "not-a-page",
            f"{prefix}'{text}' is a member of {owner.id}, not a page. "
            f"Describe the page itself: {owner.id}",
        )
    raise _not_found(inventory, f"{file}::{name}", prefix, file=file)


def _not_found(
    inventory: Inventory, text: str, prefix: str, *, file: str | None = None
) -> QueryError:
    ids = [page.id for page in inventory.pages.values()]
    choices = _page_ids_in(inventory, file) if file is not None else []
    if not choices:
        pool = ids if "::" in text else sorted({page.name for page in inventory.pages.values()})
        choices = difflib.get_close_matches(text, pool, n=5, cutoff=0.6)
    message = f"{prefix}No page or component '{text}' was found in the project."
    if choices:
        message += " Did you mean:"
    message += _incomplete_note(inventory)
    return QueryError(
        "target-not-found", message, choices=choices, diagnostics=inventory.diagnostics
    )


# -- the mounts of a page -------------------------------------------------------------------------


@dataclass(frozen=True)
class _Site:
    """One mount reached from a page: ``right`` or ``outer.inner``."""

    path: str  # relative to the page that was walked
    mount: Mount
    parent_id: str  # the page or component class whose body mounts it
    page_id: str  # the page that was walked


class _Context:
    """Per-call caches over one inventory."""

    def __init__(self, inventory: Inventory) -> None:
        self.inventory = inventory
        self._sites: dict[str, tuple[_Site, ...]] = {}
        self._prefix: dict[str, dict[str, str]] = {}
        self.mount_limit_hit: set[str] = set()

    def sites(self, page_id: str) -> tuple[_Site, ...]:
        """Every mount below ``page_id``, outer mounts first, sorted by path."""
        cached = self._sites.get(page_id)
        if cached is not None:
            return cached
        found: list[_Site] = []

        def walk(class_id: str, prefix: str, active: tuple[str, ...]) -> None:
            page = self.inventory.pages.get(class_id)
            if page is None:
                return
            for mount in page.mounts:
                if len(found) >= _MOUNT_LIMIT:
                    self.mount_limit_hit.add(page_id)
                    return
                if mount.component_id in active or mount.component_id not in self.inventory.pages:
                    continue
                path = f"{prefix}.{mount.name}" if prefix else mount.name
                found.append(_Site(path, mount, class_id, page_id))
                walk(mount.component_id, path, (*active, mount.component_id))

        walk(page_id, "", (page_id,))
        result = tuple(sorted(found, key=lambda site: site.path))
        self._sites[page_id] = result
        return result

    def chain(self, page_id: str, path: str) -> tuple[str, ...]:
        """The components a member path goes through, outermost first (not the member itself)."""
        lookup = self._prefix.get(page_id)
        if lookup is None:
            lookup = {site.path: site.mount.component_id for site in self.sites(page_id)}
            self._prefix[page_id] = lookup
        parts = path.split(".")
        found = [
            lookup[prefix]
            for n in range(1, len(parts))
            if (prefix := ".".join(parts[:n])) in lookup
        ]
        return tuple(found)

    def callers(self, target_id: str, cap: int) -> tuple[list[dict[str, Any]], int]:
        """The known uses of a definition or intent: a capped, sorted list and the full count."""
        references = sorted(
            self.inventory.references_to(target_id),
            key=lambda ref: (*_sort_key(ref.source), ref.from_id),
        )
        return [_caller_dict(reference) for reference in references[:cap]], len(references)


def _caller_dict(reference: Reference) -> dict[str, Any]:
    return {
        "from": reference.from_id,
        "file": reference.source.file,
        "line": reference.source.range.start.line + 1,
        "certainty": reference.certainty,
        "expression": reference.expression,
        "path": reference.path,
        "source": reference.source.to_dict(),
    }


# -- describe -------------------------------------------------------------------------------------


def describe(
    inventory: Inventory, target: str, *, max_callers: int = DEFAULT_MAX_CALLERS
) -> dict[str, Any]:
    """Everything one page or component offers, as one JSON-ready dict.

    ``target`` is ``FILE::Page``, ``FILE::Component`` or a bare class name (see
    :func:`resolve_page`). The dict has ``ancestry`` (bases in method resolution order),
    ``window`` (the effective window and where it is declared or overridden), ``mounts`` (path,
    component, root/window overrides and the effective scopes), ``selectors`` (every accessible
    binding with declared and effective locator, scope chain and callers), ``intents`` (methods
    with signature, declaring class, origin and callers), ``flows`` that start on the page and, for
    a component, ``mountedBy``. A component's selectors and intents are relative to the component.
    Raises :class:`QueryError` for a malformed, unknown or ambiguous target.
    """
    page = resolve_page(inventory, target)
    context = _Context(inventory)
    return _describe_page(context, page, max_callers)


def _describe_page(context: _Context, page: PageInfo, max_callers: int) -> dict[str, Any]:
    inventory = context.inventory
    bindings = inventory.bindings_for(page.id)
    selectors = [_selector_item(context, binding, max_callers) for binding in bindings]
    intents = [
        _intent_item(context, intent_binding, max_callers)
        for intent_binding in inventory.intent_bindings_for(page.id)
    ]
    ancestry: list[dict[str, Any]] = []
    for class_id in page.mro:
        if class_id == page.id:
            continue
        known = inventory.pages.get(class_id)
        ancestry.append(
            {
                "id": class_id,
                "name": known.name if known is not None else _qualname(class_id),
                "file": _file_of(class_id),
                "isPage": known is not None,
                "summary": known.summary if known is not None else None,
                "source": known.source.to_dict() if known is not None else None,
            }
        )
    item: dict[str, Any] = {
        "kind": "component" if page.is_component else "page",
        "id": page.id,
        "file": page.file,
        "name": page.name,
        "qualname": page.qualname,
        "summary": page.summary,
        "source": page.source.to_dict(),
        "bases": list(page.bases),
        "ancestry": ancestry,
        "window": _window_item(inventory, page),
        "mounts": _mount_items(context, page),
        "selectors": selectors,
        "intents": intents,
        "flows": [_flow_dict(flow) for flow in inventory.flows if flow.start_page == page.id],
        "counts": {
            "selectors": len(selectors),
            "intents": len(intents),
            "mounts": len(context.sites(page.id)),
        },
    }
    if page.is_component:
        item["mountedBy"] = _mounted_by(context, page.id)
    return item


def _window_item(inventory: Inventory, page: PageInfo) -> dict[str, Any] | None:
    step = inventory.window_of(page.id)
    if step is None:
        for binding in inventory.bindings_for(page.id):
            if binding.kind == "window" and "." not in binding.path:
                step = ScopeStep("window", binding.locator, binding.definition_id, None, "")
                break
    if step is None:
        return None
    declared = inventory.definitions.get(step.declared_by) if step.declared_by else None
    item = _scope_dict(step)
    item["declaredOn"] = declared.owner_id if declared is not None else None
    item["inherited"] = declared is not None and declared.owner_id != page.id
    item["source"] = declared.source.to_dict() if declared is not None else None
    return item


def _mount_items(context: _Context, page: PageInfo) -> list[dict[str, Any]]:
    inventory = context.inventory
    roots: dict[str, ScopeStep] = {}
    windows: dict[str, ScopeStep] = {}
    counts: dict[str, int] = {}
    for binding in inventory.bindings_for(page.id):
        for scope in binding.scopes:
            roots.setdefault(scope.path, scope)
        parts = binding.path.split(".")
        for n in range(1, len(parts)):
            prefix = ".".join(parts[:n])
            counts[prefix] = counts.get(prefix, 0) + 1
            if binding.window is not None:
                windows.setdefault(prefix, binding.window)
    items: list[dict[str, Any]] = []
    for site in context.sites(page.id):
        mount = site.mount
        component = inventory.pages.get(mount.component_id)
        data = mount.to_dict()
        data["path"] = site.path
        data["parentId"] = site.parent_id
        data["componentName"] = component.name if component is not None else None
        root = roots.get(site.path)
        window = windows.get(site.path)
        data["effectiveRoot"] = _scope_dict(root) if root is not None else None
        data["effectiveWindow"] = _scope_dict(window) if window is not None else None
        data["selectorCount"] = counts.get(site.path, 0)
        items.append(data)
    return items


def _mounted_by(context: _Context, component_id: str) -> list[dict[str, Any]]:
    inventory = context.inventory
    found: list[dict[str, Any]] = []
    for page in inventory.pages.values():
        if page.is_component:
            continue
        for site in context.sites(page.id):
            if site.mount.component_id != component_id:
                continue
            data = site.mount.to_dict()
            data["path"] = site.path
            data["pageId"] = page.id
            data["target"] = f"{page.id}.{site.path}"
            data["parentId"] = site.parent_id
            found.append(data)
    return found


def _selector_item(context: _Context, binding: Binding, max_callers: int) -> dict[str, Any]:
    inventory = context.inventory
    item = _binding_dict(binding)
    definition = inventory.definitions.get(binding.definition_id)
    item["name"] = binding.path.rpartition(".")[2]
    if definition is not None:
        item["definition"] = _definition_dict(definition)
        item["overridden"] = dict(definition.locator) != dict(binding.locator)
    else:
        item["definition"] = None
        item["overridden"] = False
    callers, count = context.callers(binding.definition_id, max_callers)
    item["callers"] = callers
    item["callerCount"] = count
    return item


def _intent_item(context: _Context, binding: IntentBinding, max_callers: int) -> dict[str, Any]:
    inventory = context.inventory
    item = binding.to_dict()
    intent = inventory.intents.get(binding.intent_id)
    item["name"] = binding.path.rpartition(".")[2]
    if intent is not None:
        data = _intent_dict(intent)
        item.update(
            {
                "signature": data["signature"],
                "parameters": data["parameters"],
                "returns": intent.returns,
                "summary": intent.summary,
                "declaredBy": intent.owner_id,
                "isAsync": intent.is_async,
                "overrides": intent.overrides,
                "source": data["source"],
            }
        )
    callers, count = context.callers(binding.intent_id, max_callers)
    item["callers"] = callers
    item["callerCount"] = count
    return item


def describe_document(
    inventory: Inventory, target: str, *, max_callers: int = DEFAULT_MAX_CALLERS
) -> dict[str, Any]:
    """The JSON document of ``wtk describe``: one result, plus the inventory's completeness.

    Raises :class:`QueryError` for a malformed, unknown or ambiguous target.
    """
    page = resolve_page(inventory, target)
    context = _Context(inventory)
    item = _describe_page(context, page, max_callers)
    diagnostics = list(inventory.diagnostics)
    if context.mount_limit_hit:
        diagnostics.append(
            Diagnostic(
                "mount-limit",
                f"Only the first {_MOUNT_LIMIT} mounts of {page.id} are listed.",
                "warning",
            )
        )
    return envelope.document(
        "describe",
        results=[item],
        complete=inventory.complete
        and not context.mount_limit_hit
        and not any(binding.dynamic for binding in inventory.bindings_for(page.id)),
        diagnostics=diagnostics,
        truncated=inventory.truncated,
        target=page.id,
        revision=inventory.revision,
    )


# -- find: matching -------------------------------------------------------------------------------

EXACT, TOKEN, SUBSTRING, PARTIAL_WORDS = 0, 1, 2, 3
_STOP_WORDS = frozenset({"a", "an", "the", "to", "of", "and"})
_WORD = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+|[^\W\d_a-zA-Z]+")


@lru_cache(maxsize=8192)
def _tokens(value: str) -> frozenset[str]:
    """Lower-case words of an identifier, path or sentence (``plusButton`` -> plus, button)."""
    words: list[str] = []
    for chunk in re.split(r"[\W_]+", value):
        words.extend(word.casefold() for word in _WORD.findall(chunk))
    return frozenset(words)


@dataclass(frozen=True)
class _Needle:
    raw: str
    folded: str
    tokens: frozenset[str]


def _needle(text: str) -> _Needle:
    text = text.strip()
    return _Needle(text, text.casefold(), _tokens(text))


def _pattern_matches(pattern: str, text: str) -> bool:
    if len(pattern) > 200:
        return False
    try:
        return re.search(pattern, text) is not None
    except re.error:
        return False


def _match(needle: _Needle, value: str, *, regex: bool = False) -> tuple[int, str] | None:
    """How ``value`` matches the needle: exact, then all words present, then a substring."""
    folded = value.casefold()
    if folded == needle.folded:
        return EXACT, "exact"
    if regex and _pattern_matches(value, needle.raw):
        return TOKEN, "pattern"
    # A text that has a word contains it, which is quick to ask of the many values that do not.
    if (
        needle.tokens
        and all(word in folded for word in needle.tokens)
        and needle.tokens <= _tokens(value)
    ):
        return TOKEN, "token"
    if needle.folded in folded:
        return SUBSTRING, "substring"
    return None


@dataclass(frozen=True)
class _Field:
    """One searchable value of a candidate."""

    field: str
    value: str
    regex: bool = False
    target: str | None = None
    scope: str | None = None


@dataclass(frozen=True)
class Why:
    tier: int
    field: str
    match_type: str
    value: str
    filter: str | None = None
    target: str | None = None
    scope: str | None = None
    coverage: float = 0.0
    primary: int = 0

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "field": self.field,
            "matchType": self.match_type,
            "value": self.value,
        }
        if self.filter is not None:
            data["filter"] = self.filter
        if self.scope is not None:
            data["scope"] = self.scope
        if self.target is not None:
            data["target"] = self.target
        return data


def _matches(
    needle: _Needle, fields: Iterable[_Field], filter_name: str | None, *, whole: bool = False
) -> list[Why]:
    """Every field that matches, best first (ties keep the order the fields were given).

    ``whole`` keeps only values that are the needle, or a pattern that matches it.
    """
    found: list[Why] = []
    seen: set[tuple[str, str]] = set()
    for item in fields:
        hit = _match(needle, item.value, regex=item.regex)
        if hit is None or (item.field, item.value) in seen:
            continue
        if whole and hit[1] not in ("exact", "pattern"):
            continue
        seen.add((item.field, item.value))
        found.append(
            Why(hit[0], item.field, hit[1], item.value, filter_name, item.target, item.scope)
        )
    return sorted(found, key=lambda why: why.tier)


def _partial_words(needle: _Needle, fields: Sequence[_Field]) -> list[Why]:
    words = needle.tokens - _STOP_WORDS
    if len(words) < 2 or len(needle.raw.split()) < 2:
        return []
    matched: set[str] = set()
    primary = 0
    best: _Field | None = None
    for item in fields:
        folded = item.value.casefold()
        if not any(word in folded for word in words):
            continue
        shared = words & _tokens(item.value)
        if not shared:
            continue
        matched |= shared
        best = best or item
        if item.field == "name" or item.field.startswith("locator."):
            primary += len(shared)
    if best is None:
        return []
    return [
        Why(
            PARTIAL_WORDS,
            best.field,
            "partial-words",
            best.value,
            coverage=len(matched) / len(words),
            primary=primary,
        )
    ]


# -- find: locator values -------------------------------------------------------------------------


@dataclass(frozen=True)
class _LocatorValue:
    field: str  # locator.automationId
    prop: str  # automationId, name, className, controlType, where.<key> or a context property
    text: str
    regex: bool


def _matcher_text(value: Any) -> tuple[str, bool] | None:
    if isinstance(value, str):
        return value, False
    if isinstance(value, Mapping):
        mapping: Mapping[str, Any] = value  # pyright: ignore[reportUnknownVariableType]
        pattern = mapping.get("regex")
        if isinstance(pattern, str):
            return pattern, True
        text = mapping.get("asText")
        if isinstance(text, str):
            return text, False
    return None


_ELEMENT_KEYS = ("automationId", "name", "className", "controlType")
_WINDOW_KEYS = {"title": "name", "automationId": "automationId", "className": "className"}


def _locator_values(
    locator: Mapping[str, Any], *, window_kind: bool, prefix: str = "locator", own: bool = True
) -> list[_LocatorValue]:
    """The literal strings of a locator, with the property each was written for.

    ``own`` is true for the locator's own properties (top-level and ``any_of`` alternatives) and
    false for context around it (``within``, ``has``, an element's own ``window=``), which the
    ``--automation-id``/``--name`` filters ignore.
    """
    found: list[_LocatorValue] = []

    def add(field: str, prop: str, value: Any) -> None:
        text = _matcher_text(value)
        if text is not None and text[0]:
            found.append(_LocatorValue(field, prop if own else f"{prefix}.{prop}", *text))

    if window_kind:
        window = locator.get("window")
        source: Mapping[str, Any] = window if isinstance(window, Mapping) else {}  # pyright: ignore[reportUnknownVariableType]
        for key, prop in _WINDOW_KEYS.items():
            add(f"{prefix}.{key}", prop, source.get(key))
        where = source.get("where")
        if isinstance(where, Mapping):
            for key, value in sorted(where.items()):  # pyright: ignore[reportUnknownVariableType, reportUnknownArgumentType]
                add(f"{prefix}.where.{key}", f"where.{key}", value)
        return found
    for key in _ELEMENT_KEYS:
        add(f"{prefix}.{key}", key, locator.get(key))
    where = locator.get("where")
    if isinstance(where, Mapping):
        for key, value in sorted(where.items()):  # pyright: ignore[reportUnknownVariableType, reportUnknownArgumentType]
            add(f"{prefix}.where.{key}", f"where.{key}", value)
    alternatives = locator.get("anyOf")
    if isinstance(alternatives, list):
        for alternative in alternatives:  # pyright: ignore[reportUnknownVariableType]
            if isinstance(alternative, Mapping):
                found.extend(
                    _locator_values(alternative, window_kind=False, prefix=prefix, own=own)  # pyright: ignore[reportUnknownArgumentType]
                )
    for key in ("within", "has", "window"):
        nested = locator.get(key)
        if isinstance(nested, Mapping):
            found.extend(
                _locator_values(
                    {"window": nested} if key == "window" else nested,  # pyright: ignore[reportUnknownArgumentType]
                    window_kind=key == "window",
                    prefix=f"{prefix}.{key}",
                    own=False,
                )
            )
    return found


# -- find: query and result -----------------------------------------------------------------------


@dataclass(frozen=True)
class FindQuery:
    """What ``find`` is asked.

    ``text`` searches names, paths, qualified targets, automation ids, names and labels in literal
    locators and summaries; the other filters narrow the result and all of them must hold.
    ``automation_id`` matches the whole literal ``AutomationId`` of selectors and ``name`` words
    or parts of their ``Name``;
    ``type`` is the element type (``Button``, case-insensitive, exact). ``page`` and ``component``
    take the same targets as ``describe`` and constrain the bindings (accessible paths) returned
    to that page or to what is reached through that component. ``kinds`` limits the kind of hit
    (empty: all).
    """

    text: str = ""
    automation_id: str | None = None
    name: str | None = None
    type: str | None = None
    page: str | None = None
    component: str | None = None
    kinds: tuple[Kind, ...] = ()
    limit: int = DEFAULT_LIMIT
    max_bindings: int = DEFAULT_MAX_BINDINGS
    max_callers: int = DEFAULT_MAX_CALLERS

    def to_dict(self) -> dict[str, Any]:
        return {
            "text": self.text,
            "automationId": self.automation_id,
            "name": self.name,
            "type": self.type,
            "page": self.page,
            "component": self.component,
            "kinds": list(self.kinds),
            "limit": self.limit,
        }


@dataclass(frozen=True)
class FindHit:
    """One thing that matched: a selector definition, component, page, method or flow."""

    kind: Kind
    id: str
    name: str
    display: str
    match: str  # the weakest match type that still satisfied every constraint
    why: tuple[Why, ...]
    definition: dict[str, Any]
    bindings: tuple[dict[str, Any], ...]
    binding_count: int
    callers: tuple[dict[str, Any], ...]
    caller_count: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "id": self.id,
            "name": self.name,
            "display": self.display,
            "match": self.match,
            "why": [why.to_dict() for why in self.why],
            "definition": self.definition,
            "bindings": list(self.bindings),
            "bindingCount": self.binding_count,
            "bindingsTruncated": self.binding_count > len(self.bindings),
            "callers": list(self.callers),
            "callerCount": self.caller_count,
            "callersTruncated": self.caller_count > len(self.callers),
        }


@dataclass(frozen=True)
class FindResult:
    """The hits (best first, at most ``query.limit``), how many there were and why it stopped."""

    query: FindQuery
    hits: tuple[FindHit, ...]
    total: int
    truncated: Truncation | None
    scope: dict[str, str | None]


@dataclass(frozen=True)
class _Candidate:
    kind: Kind
    id: str
    name: str
    display: str
    source: SourceRef
    tier: int
    why: tuple[Why, ...]
    subject: Definition | Intent | FlowInfo | PageInfo
    bindings: tuple[Any, ...] = ()

    def sort_key(self) -> tuple[int, float, int, str, int, int, int, str]:
        file, line, character = _sort_key(self.source)
        summary_only = all(why.field == "summary" for why in self.why if why.match_type != "filter")
        return (
            self.tier + (1 if summary_only and self.tier < PARTIAL_WORDS else 0),
            -max((why.coverage for why in self.why), default=0),
            -max((why.primary for why in self.why), default=0),
            file,
            line,
            character,
            KINDS.index(self.kind),
            self.id,
        )


_MATCH_NAMES = {
    EXACT: "exact",
    TOKEN: "token",
    SUBSTRING: "substring",
    PARTIAL_WORDS: "partial-words",
}


class _Finder:
    def __init__(self, inventory: Inventory, query: FindQuery) -> None:
        self.inventory = inventory
        self.query = query
        self.context = _Context(inventory)
        self.text = _needle(query.text) if query.text.strip() else None
        self.automation_id = _needle(query.automation_id) if query.automation_id else None
        self.name = _needle(query.name) if query.name else None
        self.type = query.type.strip().casefold() if query.type and query.type.strip() else None
        self.page: PageInfo | None = None
        self.component: PageInfo | None = None
        self.scoped = False

    # -- setup ----------------------------------------------------------------------------------

    def validate(self) -> set[Kind]:
        query = self.query
        if query.limit < 1:
            raise QueryError("usage", "--limit must be 1 or more.")
        if query.max_bindings < 0 or query.max_callers < 0:
            raise QueryError("usage", "--max-bindings must be 0 or more.")
        has_filter = bool(
            self.automation_id
            or self.name
            or self.type
            or query.page
            or query.component
            or query.kinds
        )
        if self.text is None and not has_filter:
            raise QueryError(
                "usage",
                "Nothing to search for. Give some TEXT or a filter such as --automation-id, "
                "--name, --type, --page, --component, --kind or --intent.",
            )
        if query.page is not None:
            page = resolve_page(self.inventory, query.page, option="--page")
            if page.is_component:
                raise QueryError(
                    "not-a-page",
                    f"--page: {page.id} is a component that pages mount. "
                    f"Use --component {page.id} to search what is reached through it.",
                )
            self.page = page
        if query.component is not None:
            component = resolve_page(self.inventory, query.component, option="--component")
            if not component.is_component:
                raise QueryError(
                    "not-a-component",
                    f"--component: {component.id} is a page, not a mounted component. "
                    f"Use --page {component.id}.",
                )
            self.component = component
        self.scoped = self.page is not None or self.component is not None
        kinds: set[Kind] = set(query.kinds) or set(KINDS)
        if self.automation_id or self.name or self.type:
            if query.kinds and "selector" not in kinds:
                raise QueryError(
                    "usage",
                    "--automation-id, --name and --type only match selectors. "
                    "Drop --kind or add --kind selector.",
                )
            kinds &= {"selector"}
        return kinds

    # -- scope ----------------------------------------------------------------------------------

    def in_scope(self, page_id: str, path: str) -> bool:
        if self.page is not None and page_id != self.page.id:
            return False
        return self.component is None or self.component.id in self.context.chain(page_id, path)

    def _scope_why(self) -> list[Why]:
        found: list[Why] = []
        if self.page is not None:
            found.append(Why(EXACT, "page", "filter", self.page.id, "page"))
        if self.component is not None:
            found.append(Why(EXACT, "component", "filter", self.component.id, "component"))
        return found

    # -- constraints ----------------------------------------------------------------------------

    def _constraints(
        self,
        text_fields: Iterable[_Field],
        definition: Definition | None,
        bindings: Sequence[Binding],
    ) -> tuple[list[Why], int] | None:
        """The reasons a candidate matches and how exact it is (that of its weakest constraint),
        or ``None`` when a constraint does not hold."""
        why: list[Why] = []
        tier = EXACT
        if self.text is not None:
            fields = list(text_fields)
            found = _matches(self.text, fields, None) or _partial_words(self.text, fields)
            if not found:
                return None
            why.extend(found[:_MAX_WHY])
            tier = max(tier, found[0].tier)
        if definition is not None:
            for needle, prop, name in (
                (self.automation_id, "automationId", "automation-id"),
                (self.name, "name", "name"),
            ):
                if needle is None:
                    continue
                fields = self.property_fields(definition, bindings, prop)
                found = _matches(needle, fields, name, whole=prop == "automationId")
                if not found:
                    return None
                why.append(found[0])
                tier = max(tier, found[0].tier)
            if self.type is not None:
                shown = (
                    definition.element_type
                    or {
                        "window": "Window",
                        "elements": "Elements",
                        "element": "Element",
                    }[definition.kind]
                )
                if shown.casefold() != self.type:
                    return None
                why.append(Why(EXACT, "elementType", "exact", shown, "type"))
        elif self.automation_id or self.name or self.type:
            return None
        if not why:
            why = self._scope_why() or [Why(EXACT, "kind", "filter", "all", None)]
        return why, tier

    def property_fields(
        self, definition: Definition, bindings: Sequence[Binding], prop: str
    ) -> list[_Field]:
        window_kind = definition.kind == "window"
        found = [
            _Field(value.field, value.text, value.regex, scope="declared")
            for value in _locator_values(definition.locator, window_kind=window_kind)
            if value.prop == prop
        ]
        for binding in bindings:
            if dict(binding.locator) == dict(definition.locator):
                continue
            found.extend(
                _Field(value.field, value.text, value.regex, binding.target, "effective")
                for value in _locator_values(binding.locator, window_kind=window_kind)
                if value.prop == prop
            )
        return found

    # -- candidates -----------------------------------------------------------------------------

    def selectors(self) -> list[_Candidate]:
        inventory = self.inventory
        found: list[_Candidate] = []
        for definition in inventory.definitions.values():
            bindings = tuple(
                binding
                for binding in inventory.bindings_of(definition.id)
                if self.in_scope(binding.page_id, binding.path)
            )
            if self.scoped and not bindings:
                continue
            matched = self._constraints(
                self._selector_fields(definition, bindings), definition, bindings
            )
            if matched is None:
                continue
            why, tier = matched
            found.append(
                _Candidate(
                    "selector",
                    definition.id,
                    definition.name,
                    _qualname(definition.id),
                    definition.source,
                    tier,
                    tuple(why),
                    definition,
                    bindings,
                )
            )
        return found

    def _selector_fields(self, definition: Definition, bindings: Sequence[Binding]) -> list[_Field]:
        if self.text is None:
            return []
        fields = [
            _Field("name", definition.name),
            _Field("qualifiedName", _qualname(definition.id)),
            _Field("id", definition.id),
        ]
        paths: set[str] = set()
        for binding in bindings:
            if binding.path not in paths:
                paths.add(binding.path)
                fields.append(_Field("path", binding.path, target=binding.target))
            fields.append(_Field("target", binding.target, target=binding.target))
        fields.extend(
            _Field(value.field, value.text, value.regex)
            for value in _locator_values(
                definition.locator, window_kind=definition.kind == "window"
            )
        )
        fields.extend(
            _Field(value.field, value.text, value.regex, binding.target, "effective")
            for binding in bindings
            if dict(binding.locator) != dict(definition.locator)
            for value in _locator_values(binding.locator, window_kind=definition.kind == "window")
        )
        return fields

    def intents(self) -> list[_Candidate]:
        inventory = self.inventory
        found: list[_Candidate] = []
        for intent in inventory.intents.values():
            bindings = tuple(
                binding
                for binding in inventory.intent_bindings_of(intent.id)
                if self.in_scope(binding.page_id, binding.path)
            )
            if self.scoped and not bindings:
                continue
            fields: list[_Field] = []
            if self.text is not None:
                fields = [
                    _Field("name", intent.name),
                    _Field("qualifiedName", _qualname(intent.id)),
                    _Field("id", intent.id),
                ]
                paths: set[str] = set()
                for binding in bindings:
                    if binding.path not in paths:
                        paths.add(binding.path)
                        fields.append(_Field("path", binding.path, target=binding.target))
                    fields.append(_Field("target", binding.target, target=binding.target))
                if intent.summary:
                    fields.append(_Field("summary", intent.summary))
            matched = self._constraints(fields, None, ())
            if matched is None:
                continue
            why, tier = matched
            found.append(
                _Candidate(
                    "intent",
                    intent.id,
                    intent.name,
                    _qualname(intent.id),
                    intent.source,
                    tier,
                    tuple(why),
                    intent,
                    bindings,
                )
            )
        return found

    def flows(self) -> list[_Candidate]:
        if self.component is not None:
            return []
        found: list[_Candidate] = []
        for flow in self.inventory.flows:
            if self.page is not None and flow.start_page != self.page.id:
                continue
            fields: list[_Field] = []
            if self.text is not None:
                fields = [_Field("name", flow.name), _Field("id", flow.id)]
                if flow.summary:
                    fields.append(_Field("summary", flow.summary))
            matched = self._constraints(fields, None, ())
            if matched is None:
                continue
            why, tier = matched
            found.append(
                _Candidate(
                    "flow",
                    flow.id,
                    flow.name,
                    flow.name,
                    flow.source,
                    tier,
                    tuple(why),
                    flow,
                )
            )
        return found

    def pages(self, kind: Kind) -> list[_Candidate]:
        """Pages (``kind == "page"``) or components (``"component"``) that match."""
        inventory = self.inventory
        found: list[_Candidate] = []
        for page in inventory.pages.values():
            if page.is_component != (kind == "component"):
                continue
            sites: tuple[_Site, ...] = ()
            if kind == "component":
                if self.component is not None and page.id != self.component.id:
                    continue
                sites = self._mount_sites(page.id)
                if self.page is not None and not sites:
                    continue
            elif self.component is not None or (self.page is not None and page.id != self.page.id):
                continue
            fields: list[_Field] = []
            if self.text is not None:
                fields = [
                    _Field("name", page.name),
                    _Field("id", page.id),
                    _Field("file", page.file),
                ]
                if page.summary:
                    fields.append(_Field("summary", page.summary))
                if kind == "component":
                    fields.extend(
                        _Field("mount", site.path, target=f"{site.page_id}.{site.path}")
                        for site in sites
                    )
                else:
                    window = inventory.window_of(page.id)
                    if window is not None:
                        fields.extend(
                            _Field(
                                value.field.replace("locator", "window", 1), value.text, value.regex
                            )
                            for value in _locator_values(window.locator, window_kind=True)
                        )
            matched = self._constraints(fields, None, ())
            if matched is None:
                continue
            why, tier = matched
            found.append(
                _Candidate(
                    kind,
                    page.id,
                    page.name,
                    page.qualname,
                    page.source,
                    tier,
                    tuple(why),
                    page,
                    sites,
                )
            )
        return found

    def _mount_sites(self, component_id: str) -> tuple[_Site, ...]:
        """Where pages mount a component, as (page-rooted path, site), limited to ``--page``."""
        found: list[_Site] = []
        for page in self.inventory.pages.values():
            if page.is_component or (self.page is not None and page.id != self.page.id):
                continue
            for site in self.context.sites(page.id):
                if site.mount.component_id == component_id:
                    found.append(site)
        return tuple(found)

    # -- hits -----------------------------------------------------------------------------------

    def hit(self, candidate: _Candidate) -> FindHit:
        query = self.query
        subject = candidate.subject
        bindings: list[dict[str, Any]] = []
        if isinstance(subject, Definition):
            definition = _definition_dict(subject)
            ordered = sorted(candidate.bindings, key=lambda b: (b.page_id, b.path))
            bindings = [_binding_dict(binding) for binding in ordered[: query.max_bindings]]
        elif isinstance(subject, Intent):
            definition = _intent_dict(subject)
            ordered = sorted(candidate.bindings, key=lambda b: (b.page_id, b.path))
            bindings = [item.to_dict() for item in ordered[: query.max_bindings]]
        elif isinstance(subject, FlowInfo):
            definition = _flow_dict(subject)
        else:
            definition = self._page_dict(subject, candidate.bindings)
            bindings = [self._site_dict(site) for site in candidate.bindings[: query.max_bindings]]
        callers: list[dict[str, Any]] = []
        caller_count = 0
        if not isinstance(subject, PageInfo):
            callers, caller_count = self.context.callers(candidate.id, query.max_callers)
        return FindHit(
            kind=candidate.kind,
            id=candidate.id,
            name=candidate.name,
            display=candidate.display,
            match=(
                "filter"
                if all(why.match_type == "filter" for why in candidate.why)
                else _MATCH_NAMES[candidate.tier]
            ),
            why=candidate.why,
            definition=definition,
            bindings=tuple(bindings),
            binding_count=len(candidate.bindings),
            callers=tuple(callers),
            caller_count=caller_count,
        )

    def _page_dict(self, page: PageInfo, sites: Sequence[_Site]) -> dict[str, Any]:
        inventory = self.inventory
        window = inventory.window_of(page.id)
        return {
            "id": page.id,
            "name": page.name,
            "qualname": page.qualname,
            "file": page.file,
            "kind": "component" if page.is_component else "page",
            "summary": page.summary,
            "source": page.source.to_dict(),
            "mro": list(page.mro),
            "window": _scope_dict(window) if window is not None else None,
            "selectorCount": len(inventory.bindings_for(page.id)),
            "intentCount": len(inventory.intent_bindings_for(page.id)),
            "mounts": [site.path for site in self.context.sites(page.id)],
            "mountedAt": len(sites) if page.is_component else None,
        }

    @staticmethod
    def _site_dict(site: _Site) -> dict[str, Any]:
        return {
            "pageId": site.page_id,
            "path": site.path,
            "target": f"{site.page_id}.{site.path}",
            "componentId": site.mount.component_id,
            "origin": "mounted",
            "source": site.mount.source.to_dict(),
            "rootOverride": site.mount.root_override.to_dict()
            if site.mount.root_override
            else None,
            "windowOverride": (
                site.mount.window_override.to_dict() if site.mount.window_override else None
            ),
        }

    # -- run ------------------------------------------------------------------------------------

    def run(self) -> FindResult:
        kinds = self.validate()
        candidates: list[_Candidate] = []
        if "selector" in kinds:
            candidates += self.selectors()
        if "component" in kinds:
            candidates += self.pages("component")
        if "page" in kinds:
            candidates += self.pages("page")
        if "intent" in kinds:
            candidates += self.intents()
        if "flow" in kinds:
            candidates += self.flows()
        candidates.sort(key=_Candidate.sort_key)
        total = len(candidates)
        limit = self.query.limit
        truncated = Truncation("limit", limit, total) if total > limit else None
        hits = tuple(self.hit(candidate) for candidate in candidates[:limit])
        return FindResult(
            query=self.query,
            hits=hits,
            total=total,
            truncated=truncated,
            scope={
                "page": self.page.id if self.page else None,
                "component": self.component.id if self.component else None,
            },
        )


def find(inventory: Inventory, query: FindQuery) -> FindResult:
    """Search the inventory; see :class:`FindQuery` for the filters.

    Hits are ranked exact identifier/path/property matches first, then token matches (every
    word of the query is a word of the value: ``plus`` in ``plusButton``), then substring matches;
    ties keep file, range and id order, so the same project always answers the same way. A scope
    filter (``page``, ``component``) constrains each hit's bindings as well as the hits. Raises
    :class:`QueryError` for a query with nothing to search for or a malformed ``page`` or
    ``component``.
    """
    return _Finder(inventory, query).run()


def find_document(inventory: Inventory, query: FindQuery) -> dict[str, Any]:
    """The JSON document of ``wtk find``.

    ``status`` is ``empty`` for a completed search without hits, ``partial`` when the inventory
    is incomplete (a file could not be read: no hit never proves absence) or the list was cut at
    ``limit``. ``complete`` follows the inventory. Extras: ``query``, ``scope``, ``totalHits`` and
    ``revision``.
    """
    finder = _Finder(inventory, query)
    result = finder.run()
    diagnostics = [d for d in inventory.diagnostics if d.code != "dynamic-locator"]
    unknowns: list[Diagnostic] = []
    seen_unknowns: set[tuple[str, int, int, str]] = set()
    if not query.kinds or "selector" in query.kinds:
        for definition in inventory.definitions.values():
            bindings = [
                b
                for b in inventory.bindings_of(definition.id)
                if finder.in_scope(b.page_id, b.path)
            ]
            if finder.scoped and not bindings:
                continue
            dynamic = definition.dynamic or any(b.dynamic for b in bindings)
            if not dynamic:
                continue
            if (
                finder.type
                and (
                    definition.element_type
                    or {"window": "Window", "elements": "Elements", "element": "Element"}[
                        definition.kind
                    ]
                ).casefold()
                != finder.type
            ):
                continue
            source = definition.source
            display = definition.id.partition("::")[2]
            props = definition.dynamic_properties if definition.dynamic else ("*",)
            if not definition.dynamic:
                for binding in bindings:
                    if not binding.dynamic:
                        continue
                    steps = (*binding.scopes, *((binding.window,) if binding.window else ()))
                    for step in steps:
                        declared = inventory.definitions.get(step.declared_by or "")
                        if step.override is not None:
                            source = step.override
                            display = (
                                f"{binding.page_id.partition('::')[2]}.{step.path or step.kind}"
                            )
                            break
                        if declared is not None and declared.dynamic:
                            source = declared.source
                            display = declared.id.partition("::")[2]
                            props = declared.dynamic_properties
                            break
                    else:
                        continue
                    break
            if (
                finder.automation_id
                and "*" not in props
                and "automationId" not in props
                and not _matches(
                    finder.automation_id,
                    finder.property_fields(definition, bindings, "automationId"),
                    "automation-id",
                    whole=True,
                )
            ):
                continue
            if (
                finder.name
                and "*" not in props
                and "name" not in props
                and not _matches(
                    finder.name, finder.property_fields(definition, bindings, "name"), "name"
                )
            ):
                continue
            if not (finder.text or finder.automation_id or finder.name):
                continue
            labels = {
                "automationId": "AutomationId",
                "name": "Name",
                "className": "ClassName",
                "controlType": "ControlType",
                "*": "a property",
            }
            relevant = [
                p
                for p in props
                if finder.text
                or (finder.automation_id and p in ("*", "automationId"))
                or (finder.name and p in ("*", "name"))
            ]
            for prop in relevant:
                label = labels.get(prop, prop)
                key = (source.file, source.range.start.line, source.range.start.character, prop)
                if key in seen_unknowns:
                    continue
                seen_unknowns.add(key)
                unknowns.append(
                    Diagnostic(
                        "dynamic-locator",
                        f"{display}: {label} is computed when the test runs, so it might match.",
                        "warning",
                        source.file,
                        source.range.to_dict(),
                    )
                )
    diagnostics.extend(unknowns)
    if result.truncated is not None:
        diagnostics.append(
            Diagnostic(
                "results-truncated",
                f"Showing {len(result.hits)} of {result.total} matches. "
                "Raise --limit or narrow the search with --page, --component or --kind.",
                "info",
            )
        )
    return envelope.document(
        "find",
        results=[hit.to_dict() for hit in result.hits],
        complete=inventory.complete and not unknowns,
        diagnostics=diagnostics,
        truncated=result.truncated or inventory.truncated,
        query=query.to_dict(),
        scope=result.scope,
        totalHits=result.total,
        revision=inventory.revision,
    )
