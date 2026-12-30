#!/usr/bin/env python3
"""Find everything in the interface that answers to the user, and mark it to know what the tests operated.

  interface_handlers.py list FOLDER            a line of JSON for each handler
  interface_handlers.py mark FOLDER            change the files of FOLDER, a copy, so that each handler tells when it runs
"""

import json
import re
import sys
from pathlib import Path

ACTIONS = ("onTriggered", "onClicked", "onToggled", "onActivated", "onValueModified", "onAccepted", "onCheckedChanged",
           "onTextEdited", "onEditingFinished", "onSearchTextChanged", "onMoved", "onPressed", "onTapped", "onDropped")
# They only pass the action to the control that uses them
WRAPPERS = ("EeSpinBox", "EeSwitch")
MARK = "INTERFACE-HANDLER"


def scan(text):
    """The same text with comments and the content of strings replaced by spaces. So braces can be counted."""
    out, i, n = list(text), 0, len(text)
    stack = []  # template strings that are open

    def blank(a, b):
        for k in range(a, b):
            if out[k] != "\n":
                out[k] = " "

    while i < n:
        c, two = text[i], text[i:i + 2]
        if two == "//":
            end = text.find("\n", i)
            end = n if end < 0 else end
            blank(i, end)
            i = end
        elif two == "/*":
            end = text.index("*/", i) + 2
            blank(i, end)
            i = end
        elif c in "\"'":
            k = i + 1
            while text[k] != c:
                k += 2 if text[k] == "\\" else 1
            blank(i + 1, k)
            i = k + 1
        elif c == "/" and re.search(r"[(=,:]\s*$", text[max(0, i - 20):i]):  # a regular expression
            k = i + 1
            while text[k] != "/":
                k += 2 if text[k] == "\\" else 1
            blank(i, k + 1)
            i = k + 1
        elif c == "`" or (c == "}" and stack and stack[-1] == 0):
            if c == "}":
                stack.pop()
                out[i] = " "
            k = i + 1
            while text[k] != "`" and text[k:k + 2] != "${":
                k += 2 if text[k] == "\\" else 1
            blank(i, k)
            if text[k] == "`":
                blank(k, k + 1)
                i = k + 1
            else:
                blank(k, k + 2)
                stack.append(0)
                i = k + 2
        else:
            if stack and c in "{}":
                stack[-1] += 1 if c == "{" else -1
            i += 1
    return "".join(out)


def closing(code, i):
    """Position of the brace that closes the one in i."""
    depth = 0
    for k in range(i, len(code)):
        depth += {"{": 1, "}": -1}.get(code[k], 0)
        if depth == 0:
            return k
    raise ValueError("a brace is not closed")


def handlers(path):
    text = path.read_text()
    code = scan(text)
    found = []
    # Objects: a type name and a brace. "Component {" and "X on y {" too.
    objects = [(m.start(1), m.end() - 1, closing(code, m.end() - 1), m[1])
               for m in re.finditer(r"(?<![\w.])((?:[A-Z]\w*\.)?[A-Z]\w*)(?:\s+on\s+\w+)?\s*\{", code)]
    for m in re.finditer(r"(?<![\w.])(%s)\s*:\s*" % "|".join(ACTIONS), code):
        around = [o for o in objects if o[1] < m.start() < o[2]]
        if not around:
            continue
        start, opened, end, kind = max(around)
        if kind in ("Timer", "Connections", "FrameAnimation"):
            continue
        rest = code[m.end():]
        block = re.match(r"(?:function\s*\w*\s*\([^)]*\)\s*|(?:\([^)]*\)|\w+)\s*=>\s*)?\{", rest)
        if block:
            first = m.end() + block.end()
            last = closing(code, first - 1)
        else:
            arrow = re.match(r"(?:\([^)]*\)|\w+)\s*=>\s*", rest)
            first = m.end() + (arrow.end() if arrow else 0)
            last = code.index("\n", first)
            while code[first:last].count("(") > code[first:last].count(")") or re.match(r"\s*[?:&|+.]", code[last:]):
                last = code.index("\n", last + 1)
        body = code[first:last]
        # The object without the objects inside of it
        own = text[opened + 1:end]
        for a, b, c, _ in sorted((o for o in objects if opened < o[0] and o[2] < end), reverse=True):
            own = own[:a - opened - 1] + " " * (c + 1 - a) + own[c - opened:]
        value = lambda name: (re.search(r"(?m)^\s*%s\s*:\s*(.*)" % re.escape(name), own) or [None, ""])[1].strip()
        # i18nc has an explanation for the translators before the text
        texts = lambda name: re.search(r'i18n(c?)\w*\("((?:[^"\\]|\\.)*)"(?:,\s*"((?:[^"\\]|\\.)*)")?', value(name))
        label = next((s[3] if s[1] else s[2] for x in ("label", "text", "title", "Controls.ToolTip.text", "tooltip",
                                                       "placeholderText", "Accessible.name") if (s := texts(x))), "")
        if kind == "Shortcut":
            label = re.search(r'"(.*?)"', own + '""')[1]
        ids = [re.match(r"\s*id:\s*(\w+)", text[o[1] + 1:]) for o in sorted(around, reverse=True)[:2]]
        writes = sorted(set(re.findall(r"\b(\w*(?:DB|Db\w*))\.(\w+)\s*=[^=]", body)))
        found.append({"id": f"{path.name}:{code.count(chr(10), 0, m.start()) + 1}", "file": path.stem, "kind": kind,
                      "handler": m[1], "object": value("id") or next((i[1] for i in ids if i), ""), "label": label,
                      "writes": [w[1] for w in writes], "indirect": bool(re.search(r"(DB|Db\w*)\[", body)),
                      "shows": value("value") or value("isChecked") or value("checked") or value("currentIndex"),
                      "_first": first, "_last": last, "_block": bool(block)})
    return text, found


def files(folder):
    return [p for p in sorted(Path(folder).rglob("*.qml")) if p.stem not in WRAPPERS]


def inventory(folder):
    return [{k: v for k, v in h.items() if k[0] != "_"} for p in files(folder) for h in handlers(p)[1]]


def mark(folder):
    for p in files(folder):
        text, found = handlers(p)
        for h in reversed(found):
            say = f'console.info("{MARK} {h["id"]}");'
            a, b = h["_first"], h["_last"]
            text = text[:a] + (f" {say}" if h["_block"] else f"{{ {say} {text[a:b]} }}") + text[a if h["_block"] else b:]
        p.write_text(text)


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] not in ("list", "mark"):
        sys.exit(__doc__)
    if sys.argv[1] == "mark":
        mark(sys.argv[2])
    else:
        print("\n".join(json.dumps(h) for h in inventory(sys.argv[2])))
