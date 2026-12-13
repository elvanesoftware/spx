"""Bump the version:  py tools\\bump.py <old> <new>   e.g.  py tools\\bump.py 2.7.0 2.7.1"""
import sys
old, new = sys.argv[1], sys.argv[2]
oc, nc = old.replace(".", ", "), new.replace(".", ", ")
for p, a, b in (("spx.py", f'APP_VERSION = "{old}"', f'APP_VERSION = "{new}"'),
                ("spx_version.txt", oc, nc), ("spx_version.txt", old, new)):
    s = open(p, encoding="utf-8").read(); assert a in s, (p, a); open(p, "w", encoding="utf-8").write(s.replace(a, b))
print("bumped", old, "->", new)
