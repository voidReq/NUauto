"""Voice answers from the glasses (docs/GLASSES.md, VOICE): what you say to an assistant session, written down on the
homelab.

The glasses' microphone gives the Even app 16 kHz, 16-bit mono PCM (Even's docs). The glasses app sends one clip at a
time (POST /api/glasses/voice: glasses.voice_clip) and Whisper (faster-whisper: OpenAI's speech model on this computer's
CPU; the sound never leaves it and is never saved) writes it down. You read the text on the glasses and choose Send
there: nothing is typed into a session before that (glasses.py).

Whisper runs in a process of its own (Worker: `nuauto glasses voice worker`, the model kept loaded): nuauto-web never
loads it, so its memory (about 0.5 GB) and any crash stay out of the page. It starts when the glasses show a screen you
can talk on (warm: ready by the time you have spoken) and quits after IDLE_S unused. The demo writes nothing down: it
says how long and how loud the clip was (fake), unless `nuauto glasses dev --demo --voice` (NUAUTO_DEMO_VOICE=1).

  nuauto glasses voice setup [--here]   install faster-whisper (pyproject.toml's "voice" extra) and fetch the model;
                                        on the laptop it runs on the homelab (--here: on this computer)
  nuauto glasses voice test <wav>       write a WAV file (16-bit PCM) down as the glasses' clips are: the text, the times
"""
import importlib.util
import json
import math
import os
import select
import shlex
import shutil
import subprocess
import sys
import threading
import time
import wave
from datetime import date, timedelta

from nuauto import config

PACKAGE = "faster-whisper==1.2.1"  # = pyproject.toml's "voice" extra (test_voice checks)
MODEL = "small.en"     # Whisper "small", English: ~480 MB to fetch, ~0.5 GB of memory, ~1 s for 7 s of speech
RATE = 16000           # the glasses' PCM: samples a second (16-bit, mono)
MIN_SECONDS = 0.4
MAX_SECONDS = 60
MAX_BYTES = MAX_SECONDS * RATE * 2
IDLE_S = 600           # the worker quits after this long unused (its memory back)
START_S = 120          # its start: the model read from disk (seconds; setup fetches it)
CLIP_S = 90            # one clip written down within this
THREADS = min(6, os.cpu_count() or 2)
PROMPT = "Replying to my job application assistant (NUworks, co-op, Northeastern)."
RATES = (8000, 11025, 22050, 24000, 32000, 44100, 48000)  # what a clip's timing may show instead of RATE
NEWER_DAYS = 7         # setup installs nothing published in the last week (as npm's min-release-age)
LOG = os.path.join(config.LOGS_DIR, "voice.log")
MISSING = "Voice answers aren't set up on the homelab yet (nuauto glasses voice setup)."


class Problem(Exception):
    """A clip that can't be written down, in words for the glasses."""


def log(msg):
    """logs/voice.log: starts, stops, times, sizes. Never what was said."""
    try:
        os.makedirs(config.LOGS_DIR, exist_ok=True)
        with open(LOG, "a") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}\n")
    except OSError:
        pass


def model_name():
    return str(config.LOCAL.get("voice_model") or MODEL)


def fake():
    """The demo writes nothing down (fake_text), unless asked to (`nuauto glasses dev --demo --voice`)."""
    return config.DEMO and os.environ.get("NUAUTO_DEMO_VOICE") != "1"


_missing = {"at": -1e9}


def unavailable():
    """None when voice answers work here, else why not (the glasses say it)."""
    if fake() or os.environ.get("NUAUTO_VOICE_PYTHON"):
        return None
    if config.FROZEN:
        return "Voice answers run on the homelab (nuauto glasses voice setup)."
    now = time.monotonic()
    if now - _missing["at"] < 60:  # (asked at every read of a session screen: looked for again once a minute)
        return MISSING
    if importlib.util.find_spec("faster_whisper") is None:
        importlib.invalidate_caches()  # (installed since this process started: setup)
        if importlib.util.find_spec("faster_whisper") is None:
            _missing["at"] = now
            return MISSING
    return None


# ---------------------------------------------------------------- the clip

def clean(pcm):
    """Whole 16-bit samples only."""
    return bytes(pcm[: len(pcm) // 2 * 2])


def seconds(pcm, rate=RATE):
    return len(pcm) / 2 / rate


def loudest(pcm):
    """The clip's peak, in dB below full scale (-inf: silence)."""
    import numpy as np  # (scikit-learn's: always installed)
    x = np.frombuffer(clean(pcm), "<i2").astype(np.int32)
    peak = int(np.abs(x).max()) if len(x) else 0
    return 20 * math.log10(peak / 32768) if peak else float("-inf")


def rate_of(seen):
    """The clip's sample rate: RATE (Even's docs), unless its timing on the glasses (seen: samples a second, measured
    over 1.5 s or more) is far from it and close to another usual rate."""
    try:
        seen = float(seen)
    except (TypeError, ValueError):
        return RATE
    if not seen > 0 or abs(seen - RATE) <= RATE * 0.35:
        return RATE
    near = min(RATES, key=lambda r: abs(r - seen))
    return near if abs(near - seen) <= near * 0.12 else RATE


def fake_text(pcm, rate=RATE):
    """The demo's: nothing written down, only what it heard (silence: nothing, as Whisper's voice detection finds)."""
    db = loudest(pcm)
    if db < -45:
        return ""
    return (f"(The demo writes nothing down.) You talked for {seconds(pcm, rate):.1f} s; the loudest part was "
            f"{db:.0f} dB.")


def transcribe(pcm, seen=None, worker=None):
    """A clip from the glasses (16-bit mono PCM; seen: its rate as the glasses timed it) -> its text ("": nothing
    said). Problem: too short, too long, or Whisper failed."""
    pcm = clean(pcm)
    rate = rate_of(seen)
    if rate != RATE:
        log(f"a clip timed at {seen} samples/s: taken as {rate}")
    n = seconds(pcm, rate)
    if n < MIN_SECONDS:
        raise Problem("Too short: hold the ring, then talk.")
    if n > MAX_SECONDS + 1:
        raise Problem(f"Too long: {MAX_SECONDS} s at most.")
    if fake():
        return fake_text(pcm, rate)
    r = (worker or WORKER).transcribe(pcm, rate)
    log(f"clip: {r.get('audio_s')} s written down in {r.get('took_s')} s ({len(r.get('text') or '')} characters)")
    return str(r.get("text") or "").strip()


# ---------------------------------------------------------------- the Whisper process

class Worker:
    """The Whisper process (the module's doc): one at a time, one clip at a time. To it: a JSON line {"n", "rate"} and
    n bytes of PCM; from it: {"ready"} once its model is loaded, then a JSON line a clip ({"text"} or {"error"})."""

    def __init__(self, cmd=None, idle=IDLE_S, start_s=START_S, clip_s=CLIP_S):
        self.cmd, self.idle, self.start_s, self.clip_s = cmd, idle, start_s, clip_s
        self.proc = None
        self.buf = b""
        self.lock = threading.Lock()
        self.used = time.monotonic()
        self.reaper = None
        self.started = 0  # processes started (tests)

    def command(self):
        if self.cmd:
            return self.cmd, None
        py = os.environ.get("NUAUTO_VOICE_PYTHON")  # (testing: a Python with faster-whisper, when NUauto's has none)
        if py:
            src = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            return [py, "-m", "nuauto.voice", "worker"], {"PYTHONPATH": src}
        return config.self_cmd("glasses", "voice", "worker"), None

    def running(self):
        return self.proc is not None and self.proc.poll() is None

    def start(self):
        """(under the lock) The process running, its model loaded. Problem if it can't be."""
        if self.running():
            return
        self.stop()
        cmd, env = self.command()
        os.makedirs(config.LOGS_DIR, exist_ok=True)
        t = time.monotonic()
        with open(LOG, "ab") as err:
            self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=err,
                                         env={**os.environ, **(env or {})}, start_new_session=True)
        self.started += 1
        self.buf = b""
        try:
            hello = self.read(self.start_s)
        except (TimeoutError, EOFError, ValueError):
            self.stop(force=True)
            raise Problem("Whisper did not start on the homelab (its logs/voice.log says why).") from None
        if not hello.get("ready"):
            self.stop(force=True)
            raise Problem(f"Whisper did not start: {hello.get('error') or hello}")
        log(f"Whisper started ({hello.get('model')}): ready in {time.monotonic() - t:.1f} s")
        if not self.reaper:
            self.reaper = threading.Thread(target=self._reap, daemon=True)
            self.reaper.start()

    def read(self, timeout):
        """One line from the process, as JSON (TimeoutError; EOFError: it ended)."""
        deadline = time.monotonic() + timeout
        while b"\n" not in self.buf:
            left = deadline - time.monotonic()
            if left <= 0:
                raise TimeoutError()
            ready, _, _ = select.select([self.proc.stdout], [], [], left)
            if not ready:
                raise TimeoutError()
            chunk = os.read(self.proc.stdout.fileno(), 65536)
            if not chunk:
                raise EOFError()
            self.buf += chunk
        line, _, self.buf = self.buf.partition(b"\n")
        return json.loads(line)

    def transcribe(self, pcm, rate=RATE):
        with self.lock:
            self.used = time.monotonic()
            try:
                self.start()
                try:
                    self.proc.stdin.write(json.dumps({"n": len(pcm), "rate": rate}).encode() + b"\n" + pcm)
                    self.proc.stdin.flush()
                    r = self.read(self.clip_s)
                except (OSError, TimeoutError, EOFError, ValueError):
                    self.stop(force=True)  # (stuck or gone: the next clip starts a new one)
                    raise Problem("Whisper failed on the homelab: try again (logs/voice.log).") from None
            finally:
                self.used = time.monotonic()
            if r.get("error"):
                raise Problem(f"Whisper failed: {r['error']}")
            return r

    def warm(self):
        """Start it behind (a screen you can talk on is shown): ready by the time you have spoken. Keeps it running
        while such a screen is read."""
        self.used = time.monotonic()
        if not self.running() and not self.lock.locked():
            threading.Thread(target=self._warm, daemon=True).start()

    def _warm(self):
        if not self.lock.acquire(blocking=False):
            return
        try:
            self.start()
        except Problem as e:
            log(f"warm-up: {e}")
        finally:
            self.lock.release()

    def stop(self, force=False):
        """The process ended: at the end of its input (force: at once, as when it is stuck)."""
        p, self.proc = self.proc, None
        if not p:
            return
        if p.poll() is None:
            try:
                if force:
                    raise OSError()
                p.stdin.close()
                p.wait(5)
            except (OSError, subprocess.TimeoutExpired):
                p.kill()
                p.wait(5)
        for f in (p.stdin, p.stdout):
            try:
                f.close()
            except OSError:
                pass

    def _reap(self):
        while True:
            time.sleep(min(30.0, self.idle / 4))
            if self.proc and time.monotonic() - self.used > self.idle and self.lock.acquire(blocking=False):
                try:
                    if self.proc and time.monotonic() - self.used > self.idle:
                        self.stop()
                        log("Whisper stopped (unused)")
                finally:
                    self.lock.release()


WORKER = Worker()


def resample(x, rate):
    """float samples at rate -> at RATE (scipy: scikit-learn's)."""
    from scipy.signal import resample_poly
    g = math.gcd(RATE, int(rate))
    return resample_poly(x, RATE // g, int(rate) // g).astype("float32")


def worker():
    """`nuauto glasses voice worker`: the Whisper process (Worker's doc). Its model must be fetched (setup)."""
    out = os.fdopen(os.dup(1), "wb")
    os.dup2(2, 1)  # (anything a library prints goes to the log, never into the answers)

    def say(d):
        out.write(json.dumps(d).encode() + b"\n")
        out.flush()
    t = time.monotonic()
    try:
        import numpy as np
        from faster_whisper import WhisperModel
        model = WhisperModel(model_name(), device="cpu", compute_type="int8", cpu_threads=THREADS,
                             local_files_only=True)
    except Exception as e:  # (not installed, or the model not fetched: setup)
        say({"error": f"{type(e).__name__}: {str(e)[:200]} (nuauto glasses voice setup)"})
        return 1
    say({"ready": True, "model": model_name(), "load_s": round(time.monotonic() - t, 2)})
    inp = sys.stdin.buffer
    while True:
        head = inp.readline()
        if not head:
            return 0
        try:
            h = json.loads(head)
            n, rate = int(h["n"]), int(h.get("rate") or RATE)
            pcm = inp.read(n)
            if len(pcm) != n:
                return 1
            t = time.monotonic()
            audio = np.frombuffer(clean(pcm), "<i2").astype(np.float32) / 32768.0
            if rate != RATE:
                audio = resample(audio, rate)
            segments, _ = model.transcribe(audio, language="en", beam_size=5, vad_filter=True, without_timestamps=True,
                                           condition_on_previous_text=False, initial_prompt=PROMPT)
            text = " ".join(s.text.strip() for s in segments).strip()
            say({"text": text, "audio_s": round(len(audio) / RATE, 2), "took_s": round(time.monotonic() - t, 2)})
        except Exception as e:
            say({"error": f"{type(e).__name__}: {str(e)[:200]}"})


# ---------------------------------------------------------------- setup (once, on the homelab)

def installer():
    """The command that installs PACKAGE into this Python (uv as deploy.py uses it, else pip)."""
    uv = shutil.which("uv") or os.path.expanduser("~/.local/bin/uv")
    if os.path.exists(uv):
        before = (date.today() - timedelta(days=NEWER_DAYS)).isoformat()
        return [uv, "pip", "install", "--python", sys.executable, "--exclude-newer", before, PACKAGE]
    return [sys.executable, "-m", "pip", "install", PACKAGE]


def setup(here=False):
    """Install faster-whisper, fetch the model, and write a second of silence down (the times)."""
    if config.FROZEN:
        sys.exit("Voice answers run on the homelab, from NUauto's source install (docs/GLASSES.md, VOICE).")
    if not config.IS_SERVER and not here:  # the laptop: it runs where the glasses' clips go
        if not config.HAS_SERVER:
            sys.exit("Voice answers run on your homelab: set that up first (docs/REMOTE.md). On this computer: --here")
        from nuauto import sync
        sys.exit(sync.ssh(f"cd {shlex.quote(config.SERVER_DIR)} && .venv/bin/nuauto glasses voice setup"))
    if importlib.util.find_spec("faster_whisper") is None:
        cmd = installer()
        print(f"Installing {PACKAGE} (about 100 MB with what it needs):\n  {' '.join(shlex.quote(c) for c in cmd)}")
        if subprocess.run(cmd).returncode:
            sys.exit("Installing it failed (above).")
    print(f"Fetching Whisper's model ({model_name()}; about 480 MB the first time)...", flush=True)
    r = subprocess.run(config.self_cmd("glasses", "voice", "fetch"))
    if r.returncode:
        sys.exit("Fetching the model failed (above).")
    w = Worker()
    t = time.monotonic()
    try:
        w.transcribe(b"\0\0" * RATE)
        took = time.monotonic() - t
    except Problem as e:
        sys.exit(f"{e}")
    finally:
        w.stop()
    print(f"Voice answers are ready: Whisper started and wrote a second of silence down in {took:.1f} s.\n"
          "On the glasses (the app built since this, nuauto glasses build): on an assistant's screen, hold the ring and "
          "talk, let go, read what it heard, then Send.")


def fetch():
    """`nuauto glasses voice fetch`: the model into Hugging Face's cache (~/.cache/huggingface), once."""
    from faster_whisper import download_model
    download_model(model_name())
    print("The model is here.")


def test_file(path):
    """Write a WAV file down as a clip from the glasses would be (any rate; 16-bit; stereo is mixed to mono)."""
    import numpy as np
    with wave.open(path) as w:
        if w.getsampwidth() != 2:
            sys.exit("A 16-bit PCM WAV file, please.")
        rate, ch = w.getframerate(), w.getnchannels()
        x = np.frombuffer(w.readframes(w.getnframes()), "<i2")
    if ch > 1:
        x = x.reshape(-1, ch).mean(axis=1).astype("<i2")
    w = Worker()
    t = time.monotonic()
    try:
        w.transcribe(b"\0\0" * (RATE // 10))
        started = time.monotonic() - t
        r = w.transcribe(x.tobytes(), rate)
    except Problem as e:
        sys.exit(str(e))
    finally:
        w.stop()
    print(f"Started in {started:.1f} s. {r.get('audio_s')} s of sound written down in {r.get('took_s')} s:\n"
          f"{r.get('text') or '(nothing said)'}")


def main(argv):
    cmd = argv[0] if argv else ""
    if cmd == "worker":
        sys.exit(worker())
    if cmd == "fetch":
        return fetch()
    if cmd == "setup":
        return setup(here="--here" in argv)
    if cmd == "test" and len(argv) == 2:
        return test_file(argv[1])
    sys.exit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
