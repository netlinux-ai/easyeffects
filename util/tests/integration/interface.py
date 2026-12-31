#!/usr/bin/env python3
"""List, click or write in the controls of the running application. With "serve" it answers each line with the controls.

It is a separate program because the accessibility bus address is read from the
environment when the library is loaded."""

import json
import subprocess
import sys
import time

import gi

gi.require_version("Atspi", "2.0")
from gi.repository import Atspi  # noqa: E402


def walk(node, depth=0):
    if node is None or depth > 40:
        return
    yield node
    for i in range(node.get_child_count()):
        try:
            yield from walk(node.get_child_at_index(i), depth + 1)
        except Exception:  # the control was removed meanwhile
            pass


def controls():
    for node in walk(Atspi.get_desktop(0)):
        try:
            box = node.get_component_iface() and Atspi.Component.get_extents(node, Atspi.CoordType.SCREEN)
            if node.get_name() and box and box.width > 0:
                yield node.get_name(), box
        except Exception:
            pass


def answer(ask):
    """What ask() finds on the desktop. A slow system shows the controls to the first question only after a while, and the
    library keeps what it was told the first time. So it forgets that and asks again while there is nothing."""
    for _ in range(20):
        Atspi.get_desktop(0).clear_cache()
        found = list(ask())
        if found:
            break
        time.sleep(0.25)
    return found


KINDS = {"spin button", "combo box", "check box", "button", "push button", "toggle button", "push button menu", "slider",
         "list item", "radio button", "menu item", "text", "entry", "page tab"}


def tree(node, everything=False, path=(), named="", depth=0):
    """The controls that can be used now: what they are, their name, where they are, and the name of what is around."""
    if node is None or depth > 45:
        return
    try:
        states, role, name = node.get_state_set(), node.get_role_name(), node.get_name() or ""
        if depth > 2 and not states.contains(Atspi.StateType.SHOWING):
            return
        if role in KINDS or (everything and name):
            b = Atspi.Component.get_extents(node, Atspi.CoordType.SCREEN)
            if b.width > 0 and b.height > 0:
                yield {"path": "/".join(map(str, path)), "role": role, "name": name, "around": named,
                       "box": (b.x, b.y, b.width, b.height), "enabled": states.contains(Atspi.StateType.ENABLED),
                       "checked": states.contains(Atspi.StateType.CHECKED)}
        count = node.get_child_count()
    except Exception:  # it was removed meanwhile
        return
    for i in range(count):
        try:
            child = node.get_child_at_index(i)
        except Exception:
            continue
        yield from tree(child, everything, (*path, i), name or named, depth + 1)


if sys.argv[1] == "serve":
    for line in sys.stdin:
        print(json.dumps(answer(lambda: tree(Atspi.get_desktop(0), line.strip() == "everything"))), flush=True)
elif sys.argv[1] == "list":
    print("\n".join(n for n, _ in answer(controls)))
elif sys.argv[2:3] != [""]:
    # "<name" and ">name" are what is at the left and right of the control, for those without a name
    side = {"<": -1, ">": 1}.get(sys.argv[2][0], 0)
    name = sys.argv[2][abs(side):]
    for _ in range(20):
        found = [b for n, b in controls() if n == name]
        if found:
            break
        time.sleep(0.5)
    else:
        sys.exit(f"there is no control {sys.argv[2]!r} in {sorted({n for n, _ in controls() if '<' not in n})}")
    b = found[0 if sys.argv[3:] == ["first"] else -1]
    x = {-1: b.x - 60, 0: b.x + b.width // 2, 1: b.x + b.width + 60}[side]
    subprocess.run(["xdotool", "mousemove", str(x), str(b.y + b.height // 2), "sleep", "0.2", "click", "1"], check=True)
if sys.argv[1] == "type":  # replace the text of the control, or without a name, of the one in use
    subprocess.run(["xdotool", "sleep", "0.3", "key", "ctrl+a", "type", "--delay", "40", "--", sys.argv[3]], check=True)
