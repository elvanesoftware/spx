"""Check every lang/<code>.json against lang/en.json:  py tools\\check_translations.py

For each language: same texts (no missing, no extra), the same {fields} as the English (the format after ':' may
differ, e.g. a date as {made:%d.%m.%Y}), the same leading/trailing spaces and line breaks, and nothing empty.
Exit code 1 if anything is wrong.
"""
import json, os, string, sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LANG = os.path.join(HERE, "lang")
sys.path.insert(0, HERE)


def fields(text):
    try:
        return sorted(f for _lit, f, _spec, _conv in string.Formatter().parse(text) if f is not None)
    except ValueError as e:
        return [f"<broken: {e}>"]


def edges(text):
    stripped = text.strip(" \n‏")
    i = text.find(stripped) if stripped else len(text)
    return (text[:i].replace("‏", ""), text[i + len(stripped):].replace("‏", ""), text.count("\n"))


def main():
    import spx
    from i18n_extract import extract
    en = json.load(open(os.path.join(LANG, "en.json"), encoding="utf-8"))
    problems = 0
    current = extract()
    if list(en) != current:
        print("lang/en.json is out of date - run py tools\\i18n_extract.py")
        problems += 1
    codes = [c for c, _n in spx.LANGUAGES if c != "en"]
    for code in codes:
        path = os.path.join(LANG, code + ".json")
        if not os.path.exists(path):
            print(f"{code}: file missing")
            problems += 1
            continue
        cat = json.load(open(path, encoding="utf-8"))
        bad = []
        for k in en:
            if k not in cat:
                bad.append(f"missing: {k[:70]!r}")
                continue
            v = cat[k]
            if not isinstance(v, str) or not v.strip():
                bad.append(f"empty: {k[:70]!r}")
                continue
            if fields(v) != fields(k):
                bad.append(f"fields {fields(v)} != {fields(k)}: {k[:60]!r}")
            try:
                v.format(**{f.split('.')[0].split('[')[0]: _Any() for f in fields(k)})
            except Exception as e:      # noqa
                bad.append(f"can't fill in ({e}): {k[:60]!r}")
            if edges(v)[:2] != edges(k)[:2]:
                bad.append(f"spaces at start/end differ: {k[:60]!r}")
        bad += [f"extra: {k[:70]!r}" for k in cat if k not in en]
        problems += len(bad)
        print(f"{code:6} {len(cat):4} texts  " + ("OK" if not bad else f"{len(bad)} problem(s)"))
        for b in bad[:15]:
            print("        " + b)
    print(f"\n{len(codes)} languages, {len(en)} texts each: " + ("all OK" if not problems else f"{problems} problem(s)"))
    return 1 if problems else 0


class _Any:
    """Stands in for any value when test-filling a text (numbers, dates, names)."""
    def __format__(self, spec):
        return "x"


if __name__ == "__main__":
    sys.exit(main())
