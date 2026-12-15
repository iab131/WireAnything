"""A tiny reader for KiCad's s-expression files (netlists, footprints): nested lists of strings."""
import re

TOKEN = re.compile(r'\(|\)|"(?:[^"\\]|\\.)*"|[^\s()]+')


def parse(text):
    stack, cur = [], []
    for t in TOKEN.findall(text):
        if t == "(":
            stack.append(cur)
            cur = []
        elif t == ")":
            if not stack:
                raise ValueError("unbalanced ')'")
            done, cur = cur, stack.pop()
            cur.append(done)
        else:
            cur.append(t[1:-1].replace('\\"', '"') if t.startswith('"') else t)
    if stack:
        raise ValueError("unbalanced '('")
    return cur[0] if len(cur) == 1 else cur


def find(node, head):
    """Every direct child list of node that starts with head."""
    return [c for c in node if isinstance(c, list) and c and c[0] == head]


def first(node, head, default=None):
    found = find(node, head)
    return found[0] if found else default


def value(node, head, default=None):
    """The first value of the child (head value ...), like (ref "U1") -> "U1"."""
    c = first(node, head)
    return c[1] if c and len(c) > 1 else default
