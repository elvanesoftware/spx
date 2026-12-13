import sys, os, json, hashlib, threading, http.server, functools, subprocess, tempfile
app, exe = sys.argv[1], sys.argv[2]
srv_dir = tempfile.mkdtemp()
data = open(exe, "rb").read()
open(os.path.join(srv_dir, "SPX.exe"), "wb").write(data)
good = hashlib.sha256(data).hexdigest()
H = functools.partial(http.server.SimpleHTTPRequestHandler, directory=srv_dir)
H.log_message = lambda *a: None
s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
threading.Thread(target=s.serve_forever, daemon=True).start()
base = f"http://127.0.0.1:{s.server_port}"
os.environ["SPX_TEST_UPDATE_URL"] = base + "/version.json"
TEST_SECRET = bytes(range(32))                     # throwaway test key - NOT the owner's signing key
sys.path.insert(0, app)
from spxlib import ed25519                         # noqa: E402  (loads spx too)
os.environ["SPX_TEST_UPDATE_KEY"] = ed25519.public_key(TEST_SECRET).hex()
import importlib, base64                           # noqa: E402
import spxlib.updater                              # noqa: E402
importlib.reload(spxlib.updater)                   # pick up the test key
import spx                                         # noqa: E402
spx.check_for_update, spx.download_update = spxlib.updater.check_for_update, spxlib.updater.download_update


def case(name, sha, signing="good"):
    v = {"version": "9.9.9", "url": base + "/SPX.exe", "size": len(data)}
    if sha is not None:
        v["sha256"] = sha
    if signing:
        sig = ed25519.sign(TEST_SECRET if signing == "good" else bytes(32), spxlib.updater.signed_message(v))
        v["sig"] = base64.b64encode(sig).decode()
    json.dump(v, open(os.path.join(srv_dir, "version.json"), "w"))
    info = spx.check_for_update()
    if not info:
        print(name, "-> update not offered"); return
    try:
        p = spx.download_update(info)
        print(name, "-> downloaded OK", os.path.getsize(p)); os.remove(p)
    except ValueError as e:
        print(name, "-> refused:", e)


case("good hash", good)
case("wrong hash", "0" * 64)
case("no hash", None)
case("not signed (expect: not offered)", good, signing=None)
case("signed by another key (expect: not offered)", good, signing="other")
leftover = [f for f in os.listdir(spx.TEMP) if f.startswith("SPX-update-9.9.9")]
print("leftover files:", leftover)

# junction root must be skipped
t = tempfile.mkdtemp(); target = os.path.join(t, "real"); os.makedirs(target)
open(os.path.join(target, "important.txt"), "w").write("x")
link = os.path.join(t, "cache_link")
subprocess.run(["cmd", "/c", "mklink", "/J", link, target], capture_output=True)
print("junction exists:", os.path.exists(link), "| files walked through junction:", list(spx.walk_files(link)))
print("normal folder walked:", len(list(spx.walk_files(target))))
s.shutdown()
