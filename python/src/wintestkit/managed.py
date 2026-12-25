# pyright: reportPrivateUsage=false
import math
import struct
import weakref
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from wintestkit.backends.element import WpfElement
    from wintestkit.inspector.models import ObjectRef
    from wintestkit.model import BoundControl
from dataclasses import dataclass
from decimal import Decimal as PythonDecimal
from decimal import InvalidOperation
from enum import Enum as PythonEnum


@dataclass(frozen=True)
class ManagedArgument:
    type: str
    value: object = None
    kind: str = "value"


def Int32(value: int) -> ManagedArgument:
    if type(value) is not int or not -(2**31) <= value < 2**31:
        raise ValueError("Int32 requires a signed 32-bit integer")
    return ManagedArgument("System.Int32", value)


def Int64(value: int) -> ManagedArgument:
    if type(value) is not int or not -(2**63) <= value < 2**63:
        raise ValueError("Int64 requires a signed 64-bit integer")
    return ManagedArgument("System.Int64", value)


def Single(value: float) -> ManagedArgument:
    if type(value) not in (int, float):
        raise ValueError("Single requires a finite 32-bit float")
    try:
        number = float(value)
        struct.pack("f", number)
    except (OverflowError, struct.error):
        raise ValueError("Single requires a finite 32-bit float") from None
    if not math.isfinite(number) or abs(number) > 3.4028234663852886e38:
        raise ValueError("Single requires a finite 32-bit float")
    return ManagedArgument("System.Single", number)


def Double(value: float) -> ManagedArgument:
    if type(value) not in (int, float):
        raise ValueError("Double requires a finite number")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("Double requires a finite number")
    return ManagedArgument("System.Double", number)


def Decimal(value: object) -> ManagedArgument:
    if not isinstance(value, (PythonDecimal, str)):
        raise ValueError("Decimal requires decimal.Decimal or str")
    try:
        number = PythonDecimal(value)
    except InvalidOperation:
        raise ValueError(f'Decimal needs a number, such as "12.50", not {value!r}') from None
    if not number.is_finite():
        raise ValueError("Decimal requires a finite number")
    return ManagedArgument("System.Decimal", str(number))


def Enum(type_name: object, value: object) -> ManagedArgument:
    if not isinstance(type_name, str) or not type_name or type(value) not in (str, int):
        raise ValueError("Enum requires a type name and a name or integer")
    if type(value) is int and not -(2**63) <= value < 2**63:
        raise ValueError("Enum integer must fit in signed 64 bits")
    return ManagedArgument(type_name, value, "enum")


def Null(type_name: object) -> ManagedArgument:
    if not isinstance(type_name, str) or not type_name:
        raise ValueError("Null requires a CLR type name")
    return ManagedArgument(type_name, True, "null")


def argument(value: object) -> ManagedArgument:
    if isinstance(value, ManagedObject):
        value._check()
        return ManagedArgument(value.full_type_name, value, "handle")
    if isinstance(value, ManagedArgument):
        return value
    if value is None:
        raise ValueError("Use Null(type) for null arguments")
    if isinstance(value, PythonEnum):
        raise ValueError("Use Enum(type, name or integer) for enum arguments")
    if type(value) is str:
        return ManagedArgument("System.String", value)
    if type(value) is bool:
        return ManagedArgument("System.Boolean", value)
    if type(value) is int:
        return Int64(value)
    if type(value) is float:
        return Double(value)
    if isinstance(value, PythonDecimal):
        return Decimal(value)
    raise ValueError("Invalid write argument type")


def rejected_arguments(method: str, values: tuple[object, ...]) -> str:
    """Why the application refused the arguments of a call, as far as they tell."""
    enums = [arg for value in values if (arg := argument(value)).kind == "enum"]
    if len(enums) == 1:
        enum = enums[0]
        return f"{enum.type.rpartition('.')[2]} has no value {enum.value!r}."
    return f"{method} doesn't accept these arguments."


def encode_argument(value: object) -> dict[str, object]:
    arg = argument(value)
    if arg.kind == "handle":
        assert isinstance(arg.value, ManagedObject)
        arg.value._check()
        return {"type": arg.type, "handle": arg.value._element.ref.to_json()}
    return {"type": arg.type, arg.kind: arg.value}


_objects: weakref.WeakSet["ManagedObject"] = weakref.WeakSet()


class ManagedObject:
    """A leased managed object in the current inspector session."""

    def __init__(self, element: "WpfElement", owner: "BoundControl") -> None:
        self._element = element
        self._owner = owner
        self._released = False
        _objects.add(self)

    def _check(self) -> None:
        __tracebackhide__ = True
        from wintestkit.errors import InspectorError

        if self._released or self._element.client._closed:
            raise InspectorError(
                "This object is no longer available. Read it again from the element.",
                code="objectStale",
            )

    @property
    def type_name(self) -> str:
        return self._element.ref.type.name

    @property
    def full_type_name(self) -> str:
        return self._element.ref.type.full_name

    def as_type(self, type_name: str) -> ManagedArgument:
        if not type_name:
            raise ValueError("Provide a declared CLR type name")
        self._check()
        return ManagedArgument(type_name, self, "handle")

    def _read(self, path: str) -> Any:
        __tracebackhide__ = True
        from wintestkit import runtime
        from wintestkit.engine.managed import operation_deadline
        from wintestkit.inspector.paths import is_managed_key, parse_managed_key

        self._check()
        path = runtime.get_config().property_aliases.get(path, path)
        key = path if is_managed_key(path) else "clr:" + path
        parsed = parse_managed_key(key)
        ref = self._element.ref
        values, _ = self._element.client.read(
            ref.object_id,
            ref.generation,
            [parsed.segments],
            deadline=operation_deadline(runtime.get_config().inspector.request_timeout),
        )
        return values[0].value

    def get(self, path: str) -> Any:
        from wintestkit.engine.property_read import to_python

        return to_python(self._read(path))

    def get_ref(self, path: str) -> "ManagedObject":
        return _from_value(self._read(path), self._element, self._owner)

    def call(self, name: str, *args: Any) -> Any:
        self._check()
        from wintestkit.model import _split_write_path

        path, member = _split_write_path(name)
        if path is not None:
            return self.get_ref(path).call(member, *args)
        return self._owner._managed_write(self._element, member, args, property_write=False)

    def set_property(self, name: str, value: Any) -> None:
        self._check()
        from wintestkit.model import _split_write_path

        path, member = _split_write_path(name)
        if path is not None:
            self.get_ref(path).set_property(member, value)
            return
        self._owner._managed_write(self._element, member, (value,), property_write=True)

    def __repr__(self) -> str:
        return f"<object {self.full_type_name}>"


def _from_value(value: Any, element: "WpfElement", owner: "BoundControl") -> ManagedObject:
    __tracebackhide__ = True
    from wintestkit.backends.element import WpfElement
    from wintestkit.engine.property_read import to_python
    from wintestkit.errors import ActionError

    if value.status != "ok":
        to_python(value)
    ref: ObjectRef | None = value.object_ref
    if ref is None:
        raise ActionError("This value is not an object. Choose an object property.")
    return ManagedObject(WpfElement(element.client, ref, element._process_id), owner)


def release_test_objects() -> None:
    for obj in list(_objects):
        if not obj._released:
            obj._released = True
            obj._element.release()
            obj._element.client.flush_releases()
