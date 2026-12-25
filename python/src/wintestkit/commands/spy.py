"""Terminal locator picker."""

from __future__ import annotations

import argparse
import threading
from typing import Any

from wintestkit.commands import common


def add_parser(subparsers: Any) -> None:
    parser = subparsers.add_parser(
        "spy",
        help="pick locators with Ctrl+Click; Esc exits",
        description=(
            "Point at a control of the running application and press Ctrl+Click to print its "
            "properties and a locator for it. Esc or Ctrl+C exits."
        ),
    )
    parser.add_argument(
        "--all-processes", action="store_true", help="pick from any application, not only yours"
    )
    parser.set_defaults(handler=run)


def run(args: argparse.Namespace) -> int:
    from wintestkit.engine.overlay import parse_color
    from wintestkit.engine.properties import inspection_values
    from wintestkit.engine.spy import SpySession
    from wintestkit.engine.suggest import suggest_locator
    from wintestkit.uia.element import UIAElement

    cfg = common.load(args)
    app = None if args.all_processes else common.attach_app(cfg)
    pids = frozenset([*app.pids, *app.companion_pids]) if app is not None else None
    finished = threading.Event()

    def hover(element: UIAElement) -> None:
        if common.is_tty():
            print("\r" + element.info().short() + "\x1b[K", end="", flush=True)

    def pick(element: UIAElement) -> None:
        suggestion = suggest_locator(element, app)
        print("\nPicked: " + element.info().short())
        for key, value in inspection_values(element, cfg.property_aliases).items():
            if value != "":
                print(f"  {key}: {value}")
        if suggestion.window is not None:
            print("  window = " + suggestion.window[0])
        for name, code, _ in suggestion.helpers:
            print(f"  {name} = {code}")
        print(f"  {suggestion.attribute_name} = {suggestion.code}", flush=True)

    def reject(pid: int) -> None:
        from wintestkit.inspector.messages import friendly_app
        from wintestkit.uia import win32

        name = dict(win32.list_processes()).get(pid)
        other = friendly_app(executable=name) if name else "another app"
        print(
            f"\nNot picked: {other} is not {friendly_app(app.process_name if app else None)}. "
            "Run wtk spy --all-processes to pick from any app.",
            flush=True,
        )

    session = SpySession(
        hover,
        pick,
        finished.set,
        None if pids is None else pids.__contains__,
        color=parse_color(cfg.highlight_color),
        thickness=cfg.highlight_thickness,
        on_reject=reject,
    )
    try:
        session.start()
        print("Spy: Ctrl+Click to pick; Esc or Ctrl+C to exit.", flush=True)
        while not finished.wait(0.1):
            if not session.running:
                raise common.CommandError(
                    "Spy stopped unexpectedly. Try again or save diagnostics and report it.",
                    common.EXIT_ENVIRONMENT,
                )
    except KeyboardInterrupt:
        pass
    finally:
        session.stop()
        print()
    return common.EXIT_OK
