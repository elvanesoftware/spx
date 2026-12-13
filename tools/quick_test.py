"""Read-only check of the one-click clean: which categories it would clean and how much (nothing is deleted)."""
import sys, re
sys.path.insert(0, sys.argv[1]); import spx
src = open(sys.argv[1] + r"\spx.py", encoding="utf-8").read()
print("buttons defined before quick clean:", src.index("buttons = ") < src.index("def do_quick_clean"))
admin, procs = spx.is_admin(), spx.running_processes()
total = 0
for c in spx.make_categories():
    if not c.auto: print("  NOT included:", c.name); continue
    spx.scan_category(c, admin, procs); total += c.size
    print(f"  included: {c.name:38} {spx.human(c.size):>10}  {c.skipped_reason}")
print("would free about", spx.human(total))
