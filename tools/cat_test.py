import sys
sys.path.insert(0, sys.argv[1])
import spx
procs = spx.running_processes()
print("sample procs:", sorted(procs)[:3])
for c in spx.make_categories():
    if c.key in ("roblox", "epic"):
        spx.scan_category(c, spx.is_admin(), procs)
        print(c.name, "|", len(c.files), "files", spx.human(c.size), "| skipped:", c.skipped_reason or "-", "| roots:", c.roots())
