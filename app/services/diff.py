"""Word-level diff for showing what an edit changed."""
import difflib
import re


def word_diff(original: str, revised: str) -> list[tuple[str, str]]:
    """[(op, text)] where op is 'same', 'del' or 'add'.

    Words, punctuation and spaces are separate tokens, so appending ', more' to
    'portal' shows as an insertion rather than 'portal' deleted and re-added.
    """
    a = re.findall(r"\w+|\s+|[^\w\s]", original)
    b = re.findall(r"\w+|\s+|[^\w\s]", revised)
    out: list[tuple[str, str]] = []
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if op == "equal":
            out.append(("same", "".join(a[i1:i2])))
        else:
            if i2 > i1:
                out.append(("del", "".join(a[i1:i2])))
            if j2 > j1:
                out.append(("add", "".join(b[j1:j2])))
    return out
