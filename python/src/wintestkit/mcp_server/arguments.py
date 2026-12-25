"""Says which argument of a tool call is wrong and how to give it.

The schema of a tool knows the rules and describes each argument, so a message is built from both:
``"target" is missing. Give the page or component as FILE::Page, …``.
"""

from __future__ import annotations

import difflib
from collections.abc import Mapping
from typing import Any, cast

import jsonschema

from wintestkit.mcp_server.failures import ToolFailure

_MAX_PROBLEMS = 5
_TYPES = {
    "string": "text",
    "integer": "a whole number",
    "number": "a number",
    "boolean": "true or false",
    "array": "a list",
    "object": "an object",
}


def check_arguments(schema: dict[str, Any], args: dict[str, Any], tool: str) -> None:
    """Raise a :class:`ToolFailure` that names each argument that doesn't fit ``schema``."""
    problems: list[dict[str, str]] = []
    errors: list[Any] = sorted(
        jsonschema.Draft202012Validator(schema).iter_errors(args),  # pyright: ignore[reportUnknownMemberType, reportUnknownArgumentType]
        key=lambda error: [str(part) for part in error.absolute_path],
    )
    for error in errors:
        problems += [item for item in _problems(schema, args, tool, error) if item not in problems]
    if problems:
        raise ToolFailure(
            "invalid-arguments",
            " ".join(item["message"] for item in problems[:_MAX_PROBLEMS]),
            details=problems,
        )


def _problems(
    schema: dict[str, Any], args: dict[str, Any], tool: str, error: Any
) -> list[dict[str, str]]:
    path = [part for part in error.absolute_path]
    known: dict[str, Any] = schema["properties"]
    if path:
        name = str(path[0]) + "".join(
            f"[{part}]" if isinstance(part, int) else f".{part}" for part in path[1:]
        )
        return [_problem(name, f'"{name}" {_expected(error.schema)}.')]
    if error.validator == "required":
        return [
            _problem(name, f'"{name}" is missing. {_give(known[name])}')
            for name in error.validator_value
            if name not in args
        ]
    if error.validator == "additionalProperties":
        return [_unknown(name, known, args, tool) for name in args if name not in known]
    if error.validator == "oneOf":
        ways = [cast("list[str]", way["required"]) for way in error.validator_value]
        return [_problem("", f"Give {', or '.join(_names(way) for way in ways)}, not both.")]
    return [_problem("", f"The arguments of {tool} {_expected(error.schema)}.")]


def _problem(name: str, message: str) -> dict[str, str]:
    return {"argument": name, "message": message}


def _give(field: Mapping[str, Any]) -> str:
    """The description of ``field`` as an instruction."""
    text = str(field["description"])
    first = text.split(" ", 1)[0]
    # "The page …" becomes "Give the page …"; a name such as FILE keeps its capitals.
    return f"Give {text[0].lower() + text[1:] if first[1:].islower() or first == 'A' else text}"


def _unknown(name: str, known: dict[str, Any], args: dict[str, Any], tool: str) -> dict[str, str]:
    if not known:
        return _problem(name, f'{tool} takes no arguments; leave "{name}" out.')
    close = difflib.get_close_matches(name.lower(), [key.lower() for key in known], n=1)
    meant = next((key for key in known if close and key.lower() == close[0]), None)
    hint = (
        f'Did you mean "{meant}"?'
        if meant is not None and meant not in args
        else f"It takes {_names(list(known))}."
    )
    return _problem(name, f'{tool} has no argument "{name}". {hint}')


def _names(names: list[str]) -> str:
    quoted = [f'"{name}"' for name in names]
    return quoted[0] if len(quoted) == 1 else f"{', '.join(quoted[:-1])} and {quoted[-1]}"


def _expected(rule: dict[str, Any]) -> str:
    """What a value has to be, as the end of a sentence."""
    if "enum" in rule:
        choices = [str(choice) for choice in rule["enum"]]
        return f"has to be {', '.join(choices[:-1])} or {choices[-1]}"
    kind = rule.get("type")
    if isinstance(kind, list):
        return "has to be text, a number, true or false"
    text = _TYPES.get(str(kind), "different")
    low, high = rule.get("minimum"), rule.get("maximum")
    if low is not None and high is not None:
        return f"has to be {text} from {low} to {high}"
    if "maxLength" in rule:
        return f"has to be text of at most {rule['maxLength']} characters"
    if "maxItems" in rule:
        return f"has to be a list of at most {rule['maxItems']}"
    if "minProperties" in rule:
        return f"has to be an object with {rule['minProperties']} to {rule['maxProperties']} fields"
    return f"has to be {text}"
