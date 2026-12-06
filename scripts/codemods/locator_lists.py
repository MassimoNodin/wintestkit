"""Convert legacy locator keywords to parallel property-name and value arguments."""

from __future__ import annotations

import argparse
import ast
import os
import re
import stat
import tempfile
from collections import Counter
from pathlib import Path

from wintestkit.engine.legacy_names import LEGACY_NAMES, legacy_property
from wintestkit.engine.names import written_name as bare_name
from wintestkit.engine.properties import AsText

CONTROLS = set(
    [
        "Element",
        "Elements",
        "Window",
        "Button",
        "CheckBox",
        "ComboBox",
        "ContextMenu",
        "DataGrid",
        "DatePicker",
        "Expander",
        "Hyperlink",
        "ListBox",
        "ListItem",
        "Menu",
        "ProgressBar",
        "RadioButton",
        "ScrollBar",
        "Slider",
        "StatusBar",
        "TabControl",
        "Text",
        "TextBox",
        "ToggleButton",
        "ToolBar",
        "TreeView",
    ]
)
KEYWORDS = {
    "automation_id": "AutomationId",
    "name": "Name",
    "class_name": "ClassName",
    "control_type": "ControlType",
}


FINDERS = {"find_child", "find_all_children", "find", "to_locator"}


def convert(source: str, path: str = "<source>") -> tuple[str, list[str], int]:
    """Return rewritten source, reports, and rewritten call count."""
    tree = ast.parse(source, filename=path)
    data = source.encode("utf-8")
    lines = data.splitlines(keepends=True)
    offsets = [0]
    for line in lines:
        offsets.append(offsets[-1] + len(line))
    reports: list[str] = []
    count = 0
    imports_needed: set[str] = set()

    def span(node: ast.AST) -> tuple[int, int]:
        start = offsets[node.lineno - 1] + node.col_offset
        if (
            isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef)
            and node.decorator_list
        ):
            start = min(
                start,
                offsets[node.decorator_list[0].lineno - 1] + node.decorator_list[0].col_offset - 1,
            )
        return start, offsets[node.end_lineno - 1] + node.end_col_offset

    def original(node: ast.AST) -> str:
        a, b = span(node)
        return data[a:b].decode("utf-8")

    def render(node: ast.AST) -> str:
        nonlocal count
        start, end = span(node)
        children = [
            child
            for child in ast.iter_child_nodes(node)
            if hasattr(child, "lineno") and start <= span(child)[0] <= span(child)[1] <= end
        ]
        children.sort(key=lambda child: span(child)[0])
        rendered = {id(child): render(child) for child in children}

        def text(part: ast.AST) -> str:
            return rendered.get(id(part), original(part))

        def generic() -> str:
            result = bytearray(data[start:end])
            for child in reversed(children):
                a, b = span(child)
                result[a - start : b - start] = text(child).encode("utf-8")
            return result.decode("utf-8")

        if not isinstance(node, ast.Call):
            return generic()
        name = (
            node.func.id
            if isinstance(node.func, ast.Name)
            else node.func.attr
            if isinstance(node.func, ast.Attribute)
            else ""
        )
        if name in FINDERS:
            offset = 0 if name == "to_locator" else 1
            if len(node.args) <= offset + 1:
                reports.append(
                    f"{path}:{node.lineno}: finder properties or values are not positional literals"
                )
                return generic()
            props_node, vals_node = node.args[offset : offset + 2]
            prop_nodes = (
                list(props_node.elts)
                if isinstance(props_node, ast.List | ast.Tuple)
                else [props_node]
            )
            val_nodes = (
                list(vals_node.elts) if isinstance(vals_node, ast.List | ast.Tuple) else [vals_node]
            )
            if (
                not all(
                    isinstance(p, ast.Constant) and isinstance(p.value, str) for p in prop_nodes
                )
                or len(prop_nodes) != len(val_nodes)
                or isinstance(props_node, ast.List | ast.Tuple)
                != isinstance(vals_node, ast.List | ast.Tuple)
            ):
                reports.append(
                    f"{path}:{node.lineno}: finder properties or values are not matching literals"
                )
                return generic()
            pairs_out: list[tuple[str, str]] = []
            changed_pair = False
            needs: set[str] = set()
            try:
                for prop_node, value_node in zip(prop_nodes, val_nodes, strict=True):
                    old = prop_node.value
                    key = old.casefold()
                    if isinstance(value_node, ast.Constant):
                        value = value_node.value
                        # A plain Name is already in the new vocabulary.
                        if (
                            key == "name"
                            and isinstance(value, str)
                            and not value.startswith("WPFObject(")
                        ):
                            converted = [("Name", value)]
                        else:
                            converted = legacy_property(old, value)
                        if len(converted) != 1 or converted[0] != (old, value):
                            changed_pair = True
                        for canonical, item in converted:
                            if isinstance(item, re.Pattern):
                                pattern = item.pattern
                                if (
                                    '"' not in pattern
                                    and "\n" not in pattern
                                    and "\r" not in pattern
                                ):
                                    literal = f'r"{pattern}"'
                                elif (
                                    "'" not in pattern
                                    and "\n" not in pattern
                                    and "\r" not in pattern
                                ):
                                    literal = f"r'{pattern}'"
                                else:
                                    literal = repr(pattern)
                                rendered_value = f"re.compile({literal}, re.DOTALL)"
                                needs.add("re")
                            elif isinstance(item, AsText):
                                rendered_value = f"AsText({item.text!r})"
                                needs.add("AsText")
                            elif canonical == old and item == value:
                                rendered_value = original(value_node)
                            else:
                                rendered_value = repr(item)
                            pairs_out.append((canonical, rendered_value))
                    else:
                        canonical = LEGACY_NAMES.get(key, old)
                        changed_pair |= canonical != old
                        if key == "exists":
                            raise ValueError("Exists is not literal True")
                        if key == "name":
                            raise ValueError("Name label is not a literal string")
                        if key.endswith(".olevalue"):
                            canonical = old[:-9]
                        rendered_value = cache.get(id(value_node), original(value_node))
                        if not (
                            isinstance(value_node, ast.Call)
                            and isinstance(value_node.func, (ast.Name, ast.Attribute))
                            and (
                                getattr(value_node.func, "id", None) == "AsText"
                                or getattr(value_node.func, "attr", None) == "compile"
                            )
                        ):
                            reports.append(
                                f"{path}:{node.lineno}: non-literal value for {old} "
                                "may contain wildcards"
                            )
                        pairs_out.append((canonical, rendered_value))
                if not pairs_out:
                    raise ValueError("no properties remain after removing Exists")
                if len({key for key, _ in pairs_out}) != len(pairs_out):
                    raise ValueError("duplicate property after conversion")
                if not changed_pair:
                    return generic()
                args = [cache.get(id(arg), original(arg)) for arg in node.args]
                if len(pairs_out) == 1:
                    args[offset : offset + 2] = [repr(pairs_out[0][0]), pairs_out[0][1]]
                else:
                    args[offset : offset + 2] = [
                        "[" + ", ".join(repr(k) for k, _ in pairs_out) + "]",
                        "[" + ", ".join(v for _, v in pairs_out) + "]",
                    ]
                args.extend(
                    (k.arg + "=" if k.arg else "**") + cache.get(id(k.value), original(k.value))
                    for k in node.keywords
                )
                result = f"{text(node.func)}({', '.join(args)})"
                if result != generic():
                    imports_needed.update(needs)
                    count += 1
                    return result
                return generic()
            except ValueError as exc:
                reports.append(f"{path}:{node.lineno}: {exc}")
                return generic()
        if name not in CONTROLS and not (
            name == "filter"
            and isinstance(node.func, ast.Attribute)
            and all(k.arg in {"name", "class_name", "automation_id"} for k in node.keywords)
        ):
            return generic()

        def pairs(entries: list[tuple[str, ast.AST]]) -> list[tuple[str, str]]:
            out: list[tuple[str, str]] = []
            for key, value in entries:
                if key == "where":
                    if not isinstance(value, ast.Dict):
                        raise ValueError("where is not a dict literal")
                    for k, v in zip(value.keys, value.values, strict=True):
                        if not isinstance(k, ast.Constant) or not isinstance(k.value, str):
                            raise ValueError("where has non-literal keys")
                        out.append((bare_name(k.value), text_deep(v)))
                else:
                    out.append(
                        (
                            KEYWORDS.get(key, "Name" if key == "title" else bare_name(key)),
                            text_deep(value),
                        )
                    )
            if len({p[0] for p in out}) != len(out):
                raise ValueError("duplicate property")
            return out

        def text_deep(part: ast.AST) -> str:
            # Rendered descendants are already available through each direct child.
            for child in children:
                a, b = span(child)
                x, y = span(part)
                if a <= x and y <= b:
                    # Re-rendering has side effects; use the cached subtree's byte-relative slice
                    # only for direct parts. Nested values are rendered independently below.
                    break
            return render_cached(part)

        def render_cached(part: ast.AST) -> str:
            # Locate the part inside its direct keyword; reconstruct from precomputed descendants.
            if id(part) in rendered:
                return rendered[id(part)]
            # Values are direct children of keyword/dict nodes; cache populated by render().
            return cache.get(id(part), original(part))

        def shape(items: list[tuple[str, str]]) -> str:
            if len(items) == 1:
                return f"{items[0][0]!r}, {items[0][1]}"
            return f"[{', '.join(repr(k) for k, _ in items)}], [{', '.join(v for _, v in items)}]"

        try:
            if node.args or any(k.arg is None for k in node.keywords):
                property_keywords = any(
                    k.arg in KEYWORDS or k.arg == "where" or (name == "Window" and k.arg == "title")
                    for k in node.keywords
                )
                if (
                    len(node.args) == 2
                    and not property_keywords
                    and not any(k.arg is None for k in node.keywords)
                ):
                    return generic()
                raise ValueError("positional arguments or **kwargs present")
            entries = [
                (k.arg, k.value)
                for k in node.keywords
                if k.arg in KEYWORDS or k.arg == "where" or (name == "Window" and k.arg == "title")
            ]
            props = pairs(entries)
            extras = []
            changed_alt = False
            for k in node.keywords:
                if (k.arg, k.value) in entries:
                    continue
                value = text_deep(k.value)
                if k.arg == "any_of" and isinstance(k.value, ast.List):
                    alternatives = []
                    for item in k.value.elts:
                        if isinstance(item, ast.Dict):
                            entries_alt = []
                            for key, val in zip(item.keys, item.values, strict=True):
                                if not isinstance(key, ast.Constant) or not isinstance(
                                    key.value, str
                                ):
                                    raise ValueError("any_of has non-literal keys")
                                entries_alt.append((key.value, val))
                            alt = pairs(entries_alt)
                            if not alt:
                                raise ValueError("any_of alternative has no properties")
                            alternatives.append(f"({shape(alt)})")
                            changed_alt = True
                        else:
                            alternatives.append(text_deep(item))
                    value = f"[{', '.join(alternatives)}]"
                extras.append(f"{k.arg}={value}")
            if not props and not changed_alt:
                raise ValueError("no property keywords")
            args = ([shape(props)] if props else []) + extras
            count += 1
            return f"{text(node.func)}({', '.join(args)})"
        except ValueError as exc:
            reports.append(f"{path}:{node.lineno}: {exc}")
            return generic()

    # Populate a cache with all rewritten subtrees, even those nested in keyword nodes.
    cache: dict[int, str] = {}
    old_render = render

    def cached(node: ast.AST) -> str:
        result = old_render(node)
        cache[id(node)] = result
        return result

    render = cached
    result = source
    for child in reversed(tree.body):
        a, b = span(child)
        result_bytes = result.encode("utf-8")
        result = (result_bytes[:a] + render(child).encode("utf-8") + result_bytes[b:]).decode(
            "utf-8"
        )
    missing = []
    if "re" in imports_needed and not any(
        isinstance(n, ast.Import) and any(a.name == "re" and a.asname is None for a in n.names)
        for n in tree.body
    ):
        missing.append("import re")
    if "AsText" in imports_needed and not any(
        isinstance(n, ast.ImportFrom)
        and n.module == "wintestkit"
        and any(a.name == "AsText" and a.asname is None for a in n.names)
        for n in tree.body
    ):
        missing.append("from wintestkit import AsText")
    if missing:
        body = tree.body
        i = 0
        if (
            body
            and isinstance(body[0], ast.Expr)
            and isinstance(body[0].value, ast.Constant)
            and isinstance(body[0].value.value, str)
        ):
            i = 1
        while (
            i < len(body) and isinstance(body[i], ast.ImportFrom) and body[i].module == "__future__"
        ):
            i += 1
        line = body[i - 1].end_lineno if i else 0
        lines_out = result.splitlines(keepends=True)
        newline = "\r\n" if "\r\n" in source else "\n"
        lines_out.insert(line, newline.join(missing) + newline)
        result = "".join(lines_out)
    return result, reports, count


def protected_parent(path: Path) -> str | None:
    """Identify protected ancestors, including through symlinks."""
    for parent in path.resolve().parents:
        if (parent / "pyvenv.cfg").is_file():
            return "virtual environment"
        if parent.name == "site-packages":
            return "site-packages"
    return None


def directory_reason(path: Path) -> str | None:
    if (path / "pyvenv.cfg").is_file():
        return "virtual environment"
    if path.name == "site-packages":
        return "site-packages"
    if path.name.startswith("."):
        return "hidden directory"
    if path.name in {"node_modules", "__pycache__", "build", "dist"} or path.name.endswith(
        ".egg-info"
    ):
        return "excluded directory"
    return None


def replace_file(path: Path, result: str) -> None:
    """Replace the directory entry without writing through an existing hardlink."""
    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="", dir=path.parent, delete=False
        ) as stream:
            temp_path = Path(stream.name)
            stream.write(result)
        os.chmod(temp_path, stat.S_IMODE(path.stat().st_mode))
        os.replace(temp_path, path)
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    parser.add_argument("paths", nargs="+", type=Path)
    args = parser.parse_args()
    skipped: Counter[tuple[str, str]] = Counter()

    def skip(path: Path, reason: str, kind: str = "file") -> None:
        print(f"{path}: skipped ({reason})")
        skipped[reason, kind] += 1

    files: set[Path] = set()
    for path in args.paths:
        reason = protected_parent(path)
        if reason:
            skip(path, reason, "directory tree" if path.is_dir() else "file")
        elif path.is_dir():
            reason = directory_reason(path)
            if reason:
                skip(path, reason, "directory tree")
                continue
            for root, dirnames, filenames in os.walk(path):
                root_path = Path(root)
                for name in dirnames[:]:
                    child = root_path / name
                    reason = directory_reason(child)
                    if reason:
                        skip(child, reason, "directory tree")
                        dirnames.remove(name)
                files.update(root_path / name for name in filenames if name.endswith(".py"))
        else:
            files.add(path)

    changed = failed = calls = 0
    for path in sorted(files):
        reason = protected_parent(path)
        if reason:
            skip(path, reason)
            continue
        if path.stat().st_nlink > 1:
            skip(path, "hardlinked file, probably an installed package")
            continue
        try:
            with path.open("r", encoding="utf-8", newline="") as stream:
                source = stream.read()
            result, reports, count = convert(source, str(path))
        except (SyntaxError, UnicodeError) as exc:
            print(f"{path}: {exc}")
            failed += 1
            continue
        for report in reports:
            print(report)
        if result != source:
            if path.stat().st_nlink > 1:
                skip(path, "hardlinked file, probably an installed package")
                continue
            changed += 1
            calls += count
            if args.check:
                print(f"{path}: would rewrite {count} call(s)")
            else:
                replace_file(path, result)
    print(
        f"{changed} files would change, {calls} calls"
        if args.check
        else f"{changed} files changed, {calls} calls rewritten"
    )
    for (reason, kind), count in sorted(skipped.items()):
        print(f"Skipped {count}: {reason} ({kind})")
    return int(bool(failed or (args.check and changed)))


if __name__ == "__main__":
    raise SystemExit(main())
