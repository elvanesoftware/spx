"""Collect every text SPX shows (the "..." in _("...") and N_("...") in spx.py and spxlib/*.py) into lang/en.json.

    py tools\\i18n_extract.py            writes lang/en.json and tools/i18n_strings.txt (numbered list for translators)
    py tools\\i18n_extract.py --check    only reports texts that are missing from any lang/<code>.json

Translations live in lang/<code>.json as {"English text": "translation"}. Run tools\\check_translations.py after editing.
"""
import ast, json, os, sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LANG = os.path.join(HERE, "lang")


def sources():
    """spx.py first, then the spxlib modules in the order spx.py imports them (= the old order in one file)."""
    order = [m for m in __import__("re").findall(r"^from spxlib\.(\w+) import", open(os.path.join(HERE, "spx.py"), encoding="utf-8").read(), flags=8)]
    return [os.path.join(HERE, "spx.py")] + [os.path.join(HERE, "spxlib", m + ".py") for m in order]


def extract(paths=None):
    found = []
    for i, path in enumerate(paths or sources()):
        tree = ast.parse(open(path, encoding="utf-8").read())
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in ("_", "N_") \
                    and node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
                found.append((i, node.lineno, node.col_offset, node.args[0].value))
    out = []
    for _f, _l, _c, text in sorted(found):
        if text not in out:
            out.append(text)
    return out


if __name__ == "__main__":
    texts = extract()
    if "--check" in sys.argv:
        for name in sorted(os.listdir(LANG)):
            if name.endswith(".json") and name != "en.json":
                cat = json.load(open(os.path.join(LANG, name), encoding="utf-8"))
                missing = [t for t in texts if t not in cat]
                print(f"{name}: {len(missing)} missing" + "".join(f"\n   {t[:90]!r}" for t in missing[:10]))
        sys.exit(0)
    os.makedirs(LANG, exist_ok=True)
    with open(os.path.join(LANG, "en.json"), "w", encoding="utf-8") as f:
        json.dump({t: t for t in texts}, f, ensure_ascii=False, indent=1)
    with open(os.path.join(HERE, "tools", "i18n_strings.txt"), "w", encoding="utf-8") as f:
        for i, t in enumerate(texts, 1):
            f.write(f"{i}\t{json.dumps(t, ensure_ascii=False)[1:-1]}\n")
    print(f"{len(texts)} texts, {sum(len(t.split()) for t in texts)} words -> lang/en.json")
