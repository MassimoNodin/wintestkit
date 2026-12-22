"""The data model of the static inventory (see :mod:`wintestkit.inventory`).

Everything here is a frozen dataclass with a ``to_dict()`` that returns plain camelCase JSON
data. Files are project-relative posix paths and ranges use the same 0-based line/character
coordinates as ``wtk discover --json``.

Two ideas are kept apart on purpose:

* a :class:`Definition` is one declaration in source (``StandardOperators.plus``): it has one
  source location and one declared locator, however many pages reach it;
* a :class:`Binding` is one way a concrete page reaches a definition: the accessible path
  (``operators.plus``), the window and roots it is searched in, and where a mount overrides
  them. One definition has one binding per page and path that reach it.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from wintestkit.discovery import Range
from wintestkit.envelope import Diagnostic, Truncation
from wintestkit.sensitive import REDACTED, is_sensitive_name

__all__ = [
    "Binding",
    "Definition",
    "FlowInfo",
    "InlineSelector",
    "Intent",
    "IntentBinding",
    "Interaction",
    "Inventory",
    "Mount",
    "PageInfo",
    "Parameter",
    "PytestItem",
    "Reference",
    "ScopeStep",
    "SourceRef",
    "Unknown",
]

DefinitionKind = Literal["element", "elements", "window"]
BindingOrigin = Literal["declared", "inherited", "mounted", "override"]
IntentOrigin = Literal["declared", "inherited", "mounted", "overridden"]
Certainty = Literal["definite", "uncertain"]
ReferenceBasis = Literal["resolved", "name"]
PytestKind = Literal["test", "fixture"]
UnknownKind = Literal[
    "dynamic-access", "dynamic-import", "unresolved-import", "star-import", "ambiguous-receiver"
]
ParameterKind = Literal[
    "positional-only", "positional-or-keyword", "var-positional", "keyword-only", "var-keyword"
]


@dataclass(frozen=True)
class SourceRef:
    """Where something is written: a project-relative file and a range in it."""

    file: str
    range: Range
    name_range: Range | None = None

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {"file": self.file, "range": self.range.to_dict()}
        if self.name_range is not None:
            data["nameRange"] = self.name_range.to_dict()
        return data


@dataclass(frozen=True)
class Mount:
    """One component mounted by a page or component class: ``box = Box(root=Element(...))``."""

    name: str
    component_id: str  # page id of the mounted class
    declared_by: str  # id of the class whose body declares the mount (a base, for inherited)
    source: SourceRef
    root_override: SourceRef | None = None  # the root= keyword, when the mount writes one
    window_override: SourceRef | None = None  # the window= keyword, when the mount writes one
    dynamic: bool = False

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "name": self.name,
            "componentId": self.component_id,
            "declaredBy": self.declared_by,
            "source": self.source.to_dict(),
            "dynamic": self.dynamic,
        }
        if self.root_override is not None:
            data["rootOverride"] = self.root_override.to_dict()
        if self.window_override is not None:
            data["windowOverride"] = self.window_override.to_dict()
        return data


@dataclass(frozen=True)
class PageInfo:
    """A page or component class (anything deriving from ``Page``).

    ``id`` is ``<file>::<Qualname>``, the id ``wtk discover`` gives the page. ``is_component``
    is true when some page mounts the class: such a class is reached through the pages that
    mount it, so only the other classes are pages in the runtime catalogue. ``mro`` lists the
    ids of the project classes in the order the runtime looks members up (the class first).
    """

    id: str
    file: str
    name: str
    qualname: str
    bases: tuple[str, ...]
    is_component: bool
    summary: str | None
    source: SourceRef
    mro: tuple[str, ...] = ()
    mounts: tuple[Mount, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "file": self.file,
            "name": self.name,
            "qualname": self.qualname,
            "bases": list(self.bases),
            "isComponent": self.is_component,
            "summary": self.summary,
            "source": self.source.to_dict(),
            "mro": list(self.mro),
            "mounts": [mount.to_dict() for mount in self.mounts],
        }


@dataclass(frozen=True)
class Definition:
    """One declaration: ``<file>::<Owner>.<name>``, the id ``wtk discover`` gives an element.

    ``locator`` is the declared literal locator in the shape ``discover --json`` emits. ``dynamic``
    is true when some part could not be read statically (it was never evaluated). The root a
    mount supplies where its component declares none has the id
    ``<file>::<Owner>.<mount>.root`` and the mount's ``root=`` keyword as its source.
    """

    id: str
    owner_id: str
    name: str
    kind: DefinitionKind
    element_type: str | None
    locator: Mapping[str, Any]
    dynamic: bool
    source: SourceRef
    dynamic_properties: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "ownerId": self.owner_id,
            "name": self.name,
            "kind": self.kind,
            "elementType": self.element_type,
            "locator": dict(self.locator),
            "dynamic": self.dynamic,
            "source": self.source.to_dict(),
        }


@dataclass(frozen=True)
class ScopeStep:
    """One scope an element is searched in: the window, or a component root.

    ``locator`` is the effective locator of the scope (a root's locator, or ``{"window": {...}}``
    for a window). ``declared_by`` is the definition id of the class-level root or window, if
    there is one; ``override`` is the mount keyword (``root=`` / ``window=``) that replaces it,
    if the mount writes one. ``path`` is the accessible path the scope belongs to (``""`` for
    the page itself, ``"right"`` for a component mounted as ``right``).
    """

    kind: Literal["window", "root"]
    locator: Mapping[str, Any]
    declared_by: str | None
    override: SourceRef | None
    path: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "locator": dict(self.locator),
            "declaredBy": self.declared_by,
            "override": self.override.to_dict() if self.override is not None else None,
            "path": self.path,
        }


@dataclass(frozen=True)
class Binding:
    """One page reaching one definition under one accessible path.

    ``target`` is the ``wtk`` target syntax (``pages/standard.py::StandardPage.operators.plus``).
    ``window`` is the window the element is searched in (``None``: the application's main
    window); ``scopes`` are the roots, outermost first, that the runtime searches within
    (a component's effective root, mount override included; none for a window and for an element
    that writes its own ``window=``). ``locator`` is the effective locator of the final link: the
    declaration's, or the override's for a root a mount replaces. ``origin`` says how the page
    reaches it: ``declared`` on the page itself, ``inherited`` from a base class, ``mounted``
    through a component, ``override`` for a component root that the mount replaces. ``via`` lists
    the class ids walked, from the page through every mounted component to the declaring base.
    ``dynamic`` is true when any part of the locator or its scopes could not be read.
    """

    page_id: str
    path: str
    target: str
    definition_id: str
    kind: DefinitionKind
    element_type: str | None
    window: ScopeStep | None
    scopes: tuple[ScopeStep, ...]
    locator: Mapping[str, Any]
    origin: BindingOrigin
    via: tuple[str, ...]
    dynamic: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "pageId": self.page_id,
            "path": self.path,
            "target": self.target,
            "definitionId": self.definition_id,
            "kind": self.kind,
            "elementType": self.element_type,
            "window": self.window.to_dict() if self.window is not None else None,
            "scopes": [scope.to_dict() for scope in self.scopes],
            "locator": dict(self.locator),
            "origin": self.origin,
            "via": list(self.via),
            "dynamic": self.dynamic,
        }


@dataclass(frozen=True)
class Parameter:
    """One parameter of an intent or flow; annotations and defaults are source text."""

    name: str
    kind: ParameterKind
    annotation: str | None
    default: str | None
    required: bool

    @property
    def display_default(self) -> str | None:
        """The default as shown: hidden for a password-like name (``default`` stays raw)."""
        if self.default is None:
            return None
        return REDACTED if is_sensitive_name(self.name) else self.default

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "kind": self.kind,
            "annotation": self.annotation,
            "default": self.display_default,
            "required": self.required,
        }


@dataclass(frozen=True)
class Intent:
    """A public method of a page or component class (its name does not start with ``_``).

    ``overrides`` is the id of the intent this one replaces in a base class, if any.
    """

    id: str
    owner_id: str
    name: str
    parameters: tuple[Parameter, ...]
    returns: str | None
    summary: str | None
    source: SourceRef
    is_async: bool = False
    decorators: tuple[str, ...] = ()
    overrides: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "ownerId": self.owner_id,
            "name": self.name,
            "parameters": [parameter.to_dict() for parameter in self.parameters],
            "returns": self.returns,
            "summary": self.summary,
            "source": self.source.to_dict(),
            "isAsync": self.is_async,
            "decorators": list(self.decorators),
            "overrides": self.overrides,
        }


@dataclass(frozen=True)
class IntentBinding:
    """One page reaching one intent: ``add`` on the page, ``number_pad.enter`` through a mount.

    ``origin``: ``declared`` on the page's own class, ``inherited`` from a base class,
    ``mounted`` through a component, ``overridden`` when the page's own class replaces a base
    class's method.
    """

    page_id: str
    path: str
    target: str
    intent_id: str
    origin: IntentOrigin

    def to_dict(self) -> dict[str, Any]:
        return {
            "pageId": self.page_id,
            "path": self.path,
            "target": self.target,
            "intentId": self.intent_id,
            "origin": self.origin,
        }


@dataclass(frozen=True)
class FlowInfo:
    """A public function of a ``flows/`` module."""

    id: str
    name: str
    file: str
    parameters: tuple[Parameter, ...]
    start_page: str | None
    summary: str | None
    runnable: bool
    source: SourceRef

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "file": self.file,
            "parameters": [parameter.to_dict() for parameter in self.parameters],
            "startPage": self.start_page,
            "summary": self.summary,
            "runnable": self.runnable,
            "source": self.source.to_dict(),
        }


@dataclass(frozen=True)
class Reference:
    """A use of a definition or intent inside a method or flow.

    ``from_id`` is the method or flow that contains the use (``<file>::<Class>.<method>`` or
    ``<file>::<function>``), ``target_id`` the definition or intent it reaches, ``expression``
    the source text of the access. ``path`` is the accessible path the access spells starting
    from the receiver (``operators.plus``). ``certainty`` is ``definite`` only when every step
    resolves to one member that no subclass rebinds; anything else is ``uncertain``.
    ``receiver_id`` is the page or component class the receiver object has (the class the path
    starts from), empty when the receiver is not known. ``basis`` is ``resolved`` when the
    receiver and every step were followed, ``name`` when only the spelling matched (an
    ``uncertain`` guess, never ``definite``). The target of a call may also be a project function
    (``<file>::<function>``): a flow, a helper or a fixture.
    """

    source: SourceRef
    from_id: str
    target_id: str
    certainty: Certainty
    expression: str
    path: str = ""
    receiver_id: str = ""
    basis: ReferenceBasis = "resolved"

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": self.source.to_dict(),
            "fromId": self.from_id,
            "targetId": self.target_id,
            "certainty": self.certainty,
            "expression": self.expression,
            "path": self.path,
            "receiverId": self.receiver_id,
            "basis": self.basis,
        }


@dataclass(frozen=True)
class PytestItem:
    """A test or a fixture function of a test module or ``conftest.py``.

    ``id`` follows ``wtk discover`` for tests (``<file>::<name>``, ``<file>::<Class>::<name>``)
    and is ``<file>::<name>`` for a fixture. Every parameter is listed in ``parameters``; which
    of them are fixtures is not decided here.
    """

    id: str
    name: str
    file: str
    kind: PytestKind
    parent: str | None
    parameters: tuple[Parameter, ...]
    source: SourceRef

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "file": self.file,
            "kind": self.kind,
            "parent": self.parent,
            "parameters": [parameter.to_dict() for parameter in self.parameters],
            "source": self.source.to_dict(),
        }


@dataclass(frozen=True)
class Interaction:
    """One statement that calls a method on a definition: ``self.operators.plus.click()``.

    ``block`` identifies the statement list inside ``from_id`` that holds the statement and
    ``position`` its index there, so consecutive statements can be told from separated ones.
    ``path`` is the accessible path from the receiver object (a page or component of class
    ``receiver_id``) to the definition, ``args`` the source text of the call arguments.
    """

    source: SourceRef
    from_id: str
    block: str
    position: int
    target_id: str
    path: str
    receiver_id: str
    action: str
    args: str
    certainty: Certainty

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": self.source.to_dict(),
            "fromId": self.from_id,
            "block": self.block,
            "position": self.position,
            "targetId": self.target_id,
            "path": self.path,
            "receiverId": self.receiver_id,
            "action": self.action,
            "args": self.args,
            "certainty": self.certainty,
        }


@dataclass(frozen=True)
class InlineSelector:
    """A locator a test or flow builds in place with ``find_child(page, props, values)``.

    ``locator`` has the shape ``wtk discover`` emits for an element declaration; ``receiver_id``
    and ``receiver_path`` say which page (or component, below ``receiver_path``) is searched.
    """

    source: SourceRef
    from_id: str
    receiver_id: str
    receiver_path: str
    function: str
    locator: Mapping[str, Any]
    dynamic: bool
    expression: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": self.source.to_dict(),
            "fromId": self.from_id,
            "receiverId": self.receiver_id,
            "receiverPath": self.receiver_path,
            "function": self.function,
            "locator": dict(self.locator),
            "dynamic": self.dynamic,
            "expression": self.expression,
        }


@dataclass(frozen=True)
class Unknown:
    """Something the analysis could not follow, which can hide uses of a member.

    ``kind``: ``dynamic-access`` (``getattr``/``vars`` on a page object with a name that is not
    a literal), ``dynamic-import``, ``unresolved-import`` (a project module or name that is not
    there), ``star-import`` (``from project_module import *``) or ``ambiguous-receiver``.
    ``receiver_id`` names the page class involved, when known.
    """

    kind: UnknownKind
    message: str
    source: SourceRef | None = None
    from_id: str | None = None
    receiver_id: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "message": self.message,
            "source": self.source.to_dict() if self.source is not None else None,
            "fromId": self.from_id,
            "receiverId": self.receiver_id,
        }


@dataclass(frozen=True)
class Inventory:
    """What the project's page objects offer, read from source without importing anything.

    ``bindings`` and ``intent_bindings`` hold one entry per page (a class no page mounts) and
    accessible path, as the runtime catalogue does. ``component_bindings`` and
    ``component_intent_bindings`` describe each component on its own, with ``page_id`` naming the
    component and paths relative to it. ``complete`` is false when something could not be read
    (a file that does not parse, an unresolvable base class, a path budget): the inventory
    never proves that a member does not exist then. Every collection is sorted by file,
    qualified name and path, so output is identical from run to run.
    """

    root: Path
    pages: Mapping[str, PageInfo]
    definitions: Mapping[str, Definition]
    bindings: tuple[Binding, ...]
    intents: Mapping[str, Intent]
    intent_bindings: tuple[IntentBinding, ...]
    flows: tuple[FlowInfo, ...]
    references: tuple[Reference, ...]
    diagnostics: tuple[Diagnostic, ...]
    complete: bool
    component_bindings: tuple[Binding, ...] = ()
    component_intent_bindings: tuple[IntentBinding, ...] = ()
    truncated: Truncation | None = None
    revision: str = ""
    tests: tuple[PytestItem, ...] = ()
    interactions: tuple[Interaction, ...] = ()
    inline_selectors: tuple[InlineSelector, ...] = ()
    unknowns: tuple[Unknown, ...] = ()
    _indexes: dict[str, Any] = field(
        default_factory=lambda: {}, init=False, repr=False, compare=False
    )

    # -- lookups --------------------------------------------------------------------------------

    def _index(self, name: str, build: Any) -> Any:
        found = self._indexes.get(name)
        if found is None:
            found = build()
            self._indexes[name] = found
        return found

    def bindings_of(self, definition_id: str, *, components: bool = False) -> tuple[Binding, ...]:
        """Every binding that reaches ``definition_id`` (pages only; components on request)."""

        def build() -> dict[str, list[Binding]]:
            grouped: dict[str, list[Binding]] = {}
            for binding in (*self.bindings, *self.component_bindings):
                grouped.setdefault(binding.definition_id, []).append(binding)
            return grouped

        found: dict[str, list[Binding]] = self._index("bindings_of", build)
        known = self.pages
        return tuple(
            binding
            for binding in found.get(definition_id, ())
            if components or not known[binding.page_id].is_component
        )

    def bindings_for(self, page_id: str) -> tuple[Binding, ...]:
        """The bindings of one page or, for a component, of the component on its own."""

        def build() -> dict[str, list[Binding]]:
            grouped: dict[str, list[Binding]] = {}
            for binding in (*self.bindings, *self.component_bindings):
                grouped.setdefault(binding.page_id, []).append(binding)
            return grouped

        found: dict[str, list[Binding]] = self._index("bindings_for", build)
        return tuple(found.get(page_id, ()))

    def intent_bindings_for(self, page_id: str) -> tuple[IntentBinding, ...]:
        """The intents one page (or one component on its own) can reach, with their paths."""

        def build() -> dict[str, list[IntentBinding]]:
            grouped: dict[str, list[IntentBinding]] = {}
            for binding in (*self.intent_bindings, *self.component_intent_bindings):
                grouped.setdefault(binding.page_id, []).append(binding)
            return grouped

        found: dict[str, list[IntentBinding]] = self._index("intent_bindings_for", build)
        return tuple(found.get(page_id, ()))

    def intent_bindings_of(
        self, intent_id: str, *, components: bool = False
    ) -> tuple[IntentBinding, ...]:
        """Every page path that reaches ``intent_id``."""

        def build() -> dict[str, list[IntentBinding]]:
            pool: Iterable[IntentBinding] = (
                (*self.intent_bindings, *self.component_intent_bindings)
                if components
                else self.intent_bindings
            )
            grouped: dict[str, list[IntentBinding]] = {}
            for binding in pool:
                grouped.setdefault(binding.intent_id, []).append(binding)
            return grouped

        name = "all_intent_bindings_of" if components else "intent_bindings_of"
        found: dict[str, list[IntentBinding]] = self._index(name, build)
        return tuple(found.get(intent_id, ()))

    def references_to(self, target_id: str) -> tuple[Reference, ...]:
        """The uses of a definition or intent."""

        def build() -> dict[str, list[Reference]]:
            grouped: dict[str, list[Reference]] = {}
            for reference in self.references:
                grouped.setdefault(reference.target_id, []).append(reference)
            return grouped

        found: dict[str, list[Reference]] = self._index("references_to", build)
        return tuple(found.get(target_id, ()))

    def references_from(self, from_id: str) -> tuple[Reference, ...]:
        """What one method or flow uses."""

        def build() -> dict[str, list[Reference]]:
            grouped: dict[str, list[Reference]] = {}
            for reference in self.references:
                grouped.setdefault(reference.from_id, []).append(reference)
            return grouped

        found: dict[str, list[Reference]] = self._index("references_from", build)
        return tuple(found.get(from_id, ()))

    def page_by_file_and_name(self, file: str, name: str) -> PageInfo | None:
        """The page or component ``name`` (a qualified name) defined in ``file``.

        ``file`` is project-relative and posix (``pages/standard.py``). Two classes of the same
        name in different files stay distinct; the file picks one.
        """
        return self.pages.get(f"{file}::{name}")

    def window_of(self, page_id: str) -> ScopeStep | None:
        """The window a page's elements are searched in, taken from its bindings."""
        for binding in self.bindings_for(page_id):
            if binding.kind != "window" and binding.path.count(".") == 0:
                return binding.window
        for binding in self.bindings_for(page_id):
            if binding.kind != "window":
                return binding.window
        return None

    def to_dict(self) -> dict[str, Any]:
        """Everything as JSON data, in the stable order the collections are held in."""
        data: dict[str, Any] = {
            "complete": self.complete,
            "revision": self.revision,
            "pages": [page.to_dict() for page in self.pages.values()],
            "definitions": [definition.to_dict() for definition in self.definitions.values()],
            "bindings": [binding.to_dict() for binding in self.bindings],
            "componentBindings": [binding.to_dict() for binding in self.component_bindings],
            "intents": [intent.to_dict() for intent in self.intents.values()],
            "intentBindings": [binding.to_dict() for binding in self.intent_bindings],
            "componentIntentBindings": [
                binding.to_dict() for binding in self.component_intent_bindings
            ],
            "flows": [flow.to_dict() for flow in self.flows],
            "references": [reference.to_dict() for reference in self.references],
            "tests": [item.to_dict() for item in self.tests],
            "interactions": [item.to_dict() for item in self.interactions],
            "inlineSelectors": [item.to_dict() for item in self.inline_selectors],
            "unknowns": [item.to_dict() for item in self.unknowns],
            "diagnostics": [diagnostic.to_dict() for diagnostic in self.diagnostics],
        }
        if self.truncated is not None:
            data["truncated"] = self.truncated.to_dict()
        return data
