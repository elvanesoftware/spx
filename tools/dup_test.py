import sys, os, tempfile, time
sys.path.insert(0, sys.argv[1]); import spx
d = tempfile.mkdtemp(prefix="spx_dup_")
a = os.urandom(3 * 1024 * 1024); b = bytearray(a); b[-1] ^= 1        # b differs only in the last byte
same_start = a[:64 * 1024] + os.urandom(2 * 1024 * 1024)            # same first 64 KB, different rest
for name, data in (("video.mp4", a), ("sub/video (1).mp4", a), ("sub/deeper/video copy.mp4", a),
                   ("almost.mp4", bytes(b)), ("samestart.bin", same_start), ("small.txt", b"x" * 100), ("small2.txt", b"x" * 100)):
    p = os.path.join(d, name); os.makedirs(os.path.dirname(p), exist_ok=True); open(p, "wb").write(data); time.sleep(0.05)
g = spx.find_duplicates(d)
print("groups:", len(g))
for size, files in g:
    print(" ", spx.human(size), [os.path.relpath(p, d) for m, p in files])
print("expected: 1 group of 3 (video), 'almost', 'samestart' and small files NOT grouped")
