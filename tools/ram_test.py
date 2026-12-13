import sys, time
sys.path.insert(0, sys.argv[1])
import spx
s = spx.ram_status()
print("total", spx.human(s["total"]), "used", spx.human(s["used"]), "avail", spx.human(s["avail"]), "cached", spx.human(s["cached"]))
t = time.time(); p = spx.ram_processes(); print("programs", len(p), "in", round(time.time() - t, 2), "s")
for g in p[:14]:
    print(f"{g['name'][:28]:28} {g['count']:3} {spx.human(g['ram']):>9}  {g['kind']}")
if "--free" in sys.argv:
    print("free_ram ->", spx.free_ram(spx.is_admin()))
