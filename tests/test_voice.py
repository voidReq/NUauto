"""Voice answers' speech-to-text side (voice.py). Run: python tests/test_voice.py

Checks, with no Whisper installed (a stand-in process speaks the worker's protocol): the clip's checks (too short, too
long, the rate a clip's timing shows), the demo's fake (silence = nothing said), when voice answers are unavailable
(and say why), the Whisper process kept between clips, started behind (warm), restarted after a crash or when stuck,
stopped when unused, and the real worker's answer when faster-whisper is missing. The routes and screens:
test_glasses.py; the glasses app: glasses/tests.
"""
import json
import math
import os
import re
import struct
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATE = tempfile.mkdtemp(prefix="nuauto-test-voice-")
os.environ["NUAUTO_STATE_DIR"] = STATE
os.environ.pop("NUAUTO_VOICE_PYTHON", None)
os.environ.pop("NUAUTO_DEMO_VOICE", None)
sys.path.insert(0, os.path.join(ROOT, "src"))
os.environ["PYTHONPATH"] = os.path.join(ROOT, "src") + os.pathsep + os.environ.get("PYTHONPATH", "")

import importlib.util  # noqa: E402

from nuauto import config  # noqa: E402
from nuauto import voice  # noqa: E402

voice.LOG = os.path.join(STATE, "voice.log")
config.LOGS_DIR = STATE

# ---- the one version, in pyproject.toml's "voice" extra and in setup's install
with open(os.path.join(ROOT, "pyproject.toml")) as f:
    extra = re.search(r'^voice = \["([^"]+)"\]', f.read(), re.M)
assert extra and extra.group(1) == voice.PACKAGE, (extra and extra.group(1), voice.PACKAGE)
assert voice.installer()[-1] == voice.PACKAGE

# ---- the clip
tone = struct.pack("<32000h", *[int(12000 * math.sin(i / 8)) for i in range(32000)])  # 2 s at 16 kHz
assert voice.clean(b"\1\2\3") == b"\1\2" and voice.seconds(tone) == 2.0
assert voice.loudest(b"\0\0" * 100) == float("-inf") and -9 < voice.loudest(tone) < -8
assert [voice.rate_of(x) for x in (None, "", "x", 0, -5, 16100, 12000, 22000, 25000)] == [16000] * 6 + [16000, 22050, 24000]
assert [voice.rate_of(x) for x in (47000, 43000, 30500, 8500, 9500)] == [48000, 44100, 32000, 8000, 16000]
assert voice.fake_text(b"\0\0" * 16000) == ""                                   # silence: nothing said
assert voice.fake_text(tone).startswith("(The demo writes nothing down.) You talked for 2.0 s; the loudest part was -")
config.DEMO = True
assert voice.fake() and voice.unavailable() is None
for pcm, why in ((tone[:6000], "Too short"), (tone * 31, "Too long")):
    try:
        voice.transcribe(pcm)
        raise AssertionError(why)
    except voice.Problem as e:
        assert why in str(e), e
assert voice.transcribe(tone + b"\1").startswith("(The demo")                    # (an odd byte: whole samples only)
assert voice.transcribe(b"\0\0" * 16000) == ""
os.environ["NUAUTO_DEMO_VOICE"] = "1"                                           # `glasses dev --demo --voice`: real
assert not voice.fake()
del os.environ["NUAUTO_DEMO_VOICE"]
config.DEMO = False

# ---- unavailable: why not, in words for the glasses
if importlib.util.find_spec("faster_whisper") is None:
    assert voice.unavailable() == voice.MISSING
    voice._missing["at"] = -1e9
os.environ["NUAUTO_VOICE_PYTHON"] = sys.executable                              # (testing with another Python)
assert voice.unavailable() is None
del os.environ["NUAUTO_VOICE_PYTHON"]
config.FROZEN, frozen = True, config.FROZEN
assert "homelab" in voice.unavailable()
config.FROZEN = frozen

# ---- the Whisper process: a stand-in that speaks its protocol
STUB = os.path.join(STATE, "stub_worker.py")
with open(STUB, "w") as f:
    f.write('''import hashlib, json, os, sys, time
mode = sys.argv[1] if len(sys.argv) > 1 else ""
out = sys.stdout.buffer
if mode == "nohello":
    time.sleep(30)
if mode == "badstart":
    out.write(b'{"error": "no model here"}\\n'); out.flush(); sys.exit(1)
out.write(json.dumps({"ready": True, "model": "stub"}).encode() + b"\\n"); out.flush()
inp = sys.stdin.buffer
while True:
    head = inp.readline()
    if not head:
        sys.exit(0)
    h = json.loads(head)
    pcm = inp.read(h["n"])
    if h["n"] == 2:
        sys.exit(3)          # a crash
    if h["n"] == 4:
        time.sleep(30)       # stuck
    if h["n"] == 6:
        out.write(b'{"error": "bad clip"}\\n'); out.flush(); continue
    out.write(json.dumps({"text": f"{len(pcm)} bytes at {h['rate']}", "sha": hashlib.sha256(pcm).hexdigest()[:8],
                          "pid": os.getpid(), "audio_s": 1, "took_s": 0}).encode() + b"\\n"); out.flush()
''')
import hashlib  # noqa: E402

w = voice.Worker(cmd=[sys.executable, STUB], clip_s=2)
r = w.transcribe(tone, 16000)
assert r["text"] == "64000 bytes at 16000" and r["sha"] == hashlib.sha256(tone).hexdigest()[:8], r   # (the bytes intact)
pid = r["pid"]
assert w.transcribe(tone[:3200], 48000)["pid"] == pid and w.started == 1        # kept between clips
try:
    w.transcribe(b"\0" * 6)
    raise AssertionError("an error from it")
except voice.Problem as e:
    assert "bad clip" in str(e)
assert w.transcribe(tone)["pid"] == pid                                         # (an error is no crash: still the same)
for bad in (b"\0" * 2, b"\0" * 4):                                              # a crash, then stuck (clip_s): a new one
    t = time.monotonic()
    try:
        w.transcribe(bad)
        raise AssertionError("failed")
    except voice.Problem as e:
        assert "try again" in str(e), e
    assert time.monotonic() - t < 5 and not w.running()
    r = w.transcribe(tone)
    assert r["pid"] != pid and r["text"] == "64000 bytes at 16000"
    pid = r["pid"]
assert w.started == 3
w.stop()
assert not w.running()
# through the module, as the route calls it (and the log says sizes and times, never the words)
assert voice.transcribe(tone, "16050", worker=w) == "64000 bytes at 16000"
assert voice.transcribe(tone * 3, "47900", worker=w) == "192000 bytes at 48000"  # (timed near 48 kHz: 2 s, sent as that)
with open(voice.LOG) as f:
    log = f.read()
assert "Whisper started" in log and "bytes at" not in log, log
w.stop()

# a start that fails: its words, or that it never answered
for mode, why in (("badstart", "no model here"), ("nohello", "did not start")):
    b = voice.Worker(cmd=[sys.executable, STUB, mode], start_s=1)
    try:
        b.transcribe(tone)
        raise AssertionError(mode)
    except voice.Problem as e:
        assert why in str(e), e
    assert not b.running()

# warm: started behind, then used; unused: stopped by itself
w = voice.Worker(cmd=[sys.executable, STUB], idle=0.4)
w.warm()
t = time.monotonic()
while not w.running() and time.monotonic() - t < 10:
    time.sleep(0.05)
assert w.running()
w.warm()                                                                         # (already there: nothing new)
assert w.transcribe(tone)["text"] and w.started == 1
time.sleep(1.5)
assert not w.running() and w.proc is None                                       # (its memory back)
assert w.transcribe(tone)["text"] and w.started == 2
w.stop()

# the real worker, with faster-whisper missing: says so (and how to set it up), on its own line
if importlib.util.find_spec("faster_whisper") is None:
    real = voice.Worker(cmd=[sys.executable, "-m", "nuauto.voice", "worker"], start_s=60)
    try:
        real.transcribe(tone)
        raise AssertionError("no faster-whisper here")
    except voice.Problem as e:
        assert "ModuleNotFoundError" in str(e) and "nuauto glasses voice setup" in str(e), e
    assert not real.running()

print("All voice checks passed.")
