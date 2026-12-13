import sys, os
sys.path.insert(0, sys.argv[1]); import spx
dl = os.path.join(spx.HOME, "Downloads")
r = spx.find_old_installers(dl)
print("found", len(r), "total MB", round(sum(x[0] for x in r) / 2**20))
blocked = [p for s, m, p, i in r if spx.is_protected(p) or spx.classify(p, False)[0] in ("system", "program", "game", "oldwin")]
print("would be blocked:", len(blocked))
print("kinds:", sorted({spx.classify(p, False)[0] for s, m, p, i in r}))
print("ext counts:", sorted({os.path.splitext(p)[1].lower() for s, m, p, i in r}))
