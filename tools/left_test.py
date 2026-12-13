import sys, os, shutil
sys.path.insert(0, sys.argv[1]); import spx
t = os.path.join(spx.LOCAL, "SPX Leftover Test"); os.makedirs(os.path.join(t, "cache"), exist_ok=True)
open(os.path.join(t, "cache", "a.bin"), "wb").write(b"x" * 5000)
pt = os.path.join(spx.ROAMING, "FakePub", "SPX Leftover Test"); os.makedirs(pt, exist_ok=True)
try:
    fake = {"name": "SPX Leftover Test 1.2.3 (x64)", "location": "", "publisher": "FakePub"}
    print("fake program ->", [(os.path.relpath(p, spx.HOME), s) for p, s in spx.find_leftovers(fake)])
    for name, pub in (("Microsoft Edge", "Microsoft Corporation"), ("Google Chrome", "Google LLC"), ("Steam", "Valve"),
                      ("Windows SDK", "Microsoft"), ("Intel Graphics", "Intel"), ("7-Zip 24.08 (x64)", "Igor Pavlov")):
        r = spx.find_leftovers({"name": name, "location": "", "publisher": pub})
        print(f"{name:22} -> {[os.path.relpath(p, spx.SYSDRIVE + chr(92)) for p, s in r]}")
finally:
    shutil.rmtree(t); shutil.rmtree(os.path.join(spx.ROAMING, "FakePub"))
