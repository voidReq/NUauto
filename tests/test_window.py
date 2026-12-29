"""Offline checks for the packaged-app plumbing: how NUauto runs itself (source vs packaged), the assistant's
command in a packaged app, which window a system gets, and the environment outside programs get.
Run: python test_window.py
"""
import os
import subprocess
import sys
import tempfile

from nuauto import assist
from nuauto import cli
from nuauto import config
from nuauto import window

# ---- running itself: `python -m nuauto ...` from source; the app's own binary when packaged
assert config.FROZEN is False
assert config.self_cmd("apply", "--ui", "json") == [sys.executable, "-m", "nuauto", "apply", "--ui", "json"]
assert config.self_exe() == os.path.join(os.path.dirname(sys.executable), "nuauto")
real_exe = sys.executable
config.FROZEN, sys.executable = True, "/opt/NUauto/NUauto"
try:
    assert config.self_cmd("apply", "--ui", "json") == ["/opt/NUauto/NUauto", "apply", "--ui", "json"]
    os.environ.pop("APPIMAGE", None)
    assert config.self_exe() == "/opt/NUauto/NUauto"            # macOS app / unpacked
    os.environ["APPIMAGE"] = "/home/u/Apps/NUauto.AppImage"
    assert config.self_exe() == "/home/u/Apps/NUauto.AppImage"  # an AppImage: the file, not its temporary mount

    # the assistant's answer-bank / hook command: still exactly two words, and the guard still checks them
    prefix = assist.answer_prefix()
    assert prefix == ["/opt/NUauto/NUauto", "_assist"], prefix
    state = {"answer_cmd": prefix}
    assert assist.check_bash(state, "/opt/NUauto/NUauto _assist answer 'Phone'") is None
    assert assist.check_bash(state, "/opt/NUauto/NUauto _assist rm x") is not None       # not an answer-bank command
    assert assist.check_bash(state, "/opt/NUauto/NUauto apply") is not None              # not the assistant's
    assert assist.check_bash(state, "/opt/NUauto/NUauto _assist answer x; rm -rf ~") is not None  # no shell operators
finally:
    config.FROZEN, sys.executable = False, real_exe
    os.environ.pop("APPIMAGE", None)
assert assist.answer_prefix() == [sys.executable, os.path.abspath(assist.__file__)]

# ---- which window: NUauto's own (mac / gtk), else an app-mode browser, else a tab; --browser = a tab
real = (window.mac_ok, window.gtk_ok, window.chrome, sys.platform)
try:
    window.mac_ok, window.gtk_ok, window.chrome = (lambda: True), (lambda: True), (lambda: "/usr/bin/chromium")
    assert window.kind() == "mac" and window.kind(browser_tab=True) == "tab"
    window.mac_ok = lambda: False
    if sys.platform.startswith("linux"):
        assert window.kind() == "gtk"
    window.gtk_ok = lambda: False
    assert window.kind() == "app"
    window.chrome = lambda: None
    assert window.kind() == "tab"
finally:
    window.mac_ok, window.gtk_ok, window.chrome, _ = real

# ---- programs outside NUauto (system python3, browsers, a terminal) get none of the app's own settings
os.environ.update({"_PYI_ARCHIVE_FILE": "/tmp/x", "APPDIR": "/tmp/.mount_x", "PYTHONHOME": "/tmp/py", "NUAUTO_KEEP": "1"})
try:
    env = window.system_env()
    assert "_PYI_ARCHIVE_FILE" not in env and "APPDIR" not in env and "PYTHONHOME" not in env and env["NUAUTO_KEEP"] == "1"
    assert os.environ["APPDIR"] == "/tmp/.mount_x"  # this process keeps its own
finally:
    for k in ("_PYI_ARCHIVE_FILE", "APPDIR", "PYTHONHOME", "NUAUTO_KEEP"):
        os.environ.pop(k, None)

# ---- a run in the GUI ends when its process does, though a program it opened (a browser) still holds its output
import time  # noqa: E402
from nuauto import gui  # noqa: E402
CHILD = ("import subprocess, sys; p = subprocess.Popen(['sleep', '60'], start_new_session=True); "
         "print('pid', p.pid); print('login done'); sys.exit(int(sys.argv[1]))")
for code, state in ((0, "done"), (3, "failed")):
    ended = []
    task = gui.Task("t", "T", [sys.executable, "-c", CHILD, str(code)], False, on_done=ended.append)
    until = time.time() + 20
    while time.time() < until and (task.state == "running" or task.settling):
        time.sleep(0.05)
    left = int(task.log[0].split()[1])
    try:
        os.kill(left, 0)  # it is still open: the run neither waited for it nor closed it
        assert (task.state, task.code, ended) == (state, code, [task]), (task.state, task.code)
        assert task.log[1:] == ["login done"], task.log
    finally:
        os.kill(left, 9)

# ---- the Google logins open the browser with its output thrown away (Linux; your own $BROWSER wins)
if sys.platform.startswith("linux"):
    with tempfile.TemporaryDirectory() as d:
        fake = os.path.join(d, "xdg-open")
        with open(fake, "w") as f:
            f.write(f'#!/bin/sh\necho noise; echo noise >&2; echo "$1" > {d}/url.tmp; mv {d}/url.tmp {d}/url\n')
        os.chmod(fake, 0o755)
        code = ("import webbrowser; from nuauto import window; window.quiet_webbrowser(); "
                "print(type(webbrowser.get()).__name__, webbrowser.get().open('https://x.test/', new=1, autoraise=True))")
        env = {k: v for k, v in os.environ.items() if k != "BROWSER"} | {"PATH": d + os.pathsep + os.environ["PATH"]}
        r = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=60)
        until = time.time() + 10
        while time.time() < until and not os.path.exists(os.path.join(d, "url")):
            time.sleep(0.05)
        assert (r.stdout, r.stderr) == ("_Quiet True\n", ""), (r.stdout, r.stderr)
        assert open(os.path.join(d, "url")).read().strip() == "https://x.test/"
        r = subprocess.run([sys.executable, "-c", code.replace(".open('https://x.test/', new=1, autoraise=True)", "")],
                           env=env | {"BROWSER": "true"}, capture_output=True, text=True, timeout=60)
        assert "_Quiet" not in r.stdout, r.stdout

# ---- open_file: the system's opener gets the path; one that fails or isn't there says so (your files' Open)
with tempfile.TemporaryDirectory() as d:
    opener = os.path.join(d, "open" if sys.platform == "darwin" else "xdg-open")
    old_path = os.environ["PATH"]
    try:
        os.environ["PATH"] = d
        assert window.open_file("/x/my resume.pdf") is False  # no opener
        for code, ok in ((0, True), (3, False)):
            with open(opener, "w") as f:
                f.write(f'#!/bin/sh\necho "$1" > "{d}/got"\nexit {code}\n')
            os.chmod(opener, 0o755)
            assert window.open_file("/x/my resume.pdf") is ok
            assert open(os.path.join(d, "got")).read() == "/x/my resume.pdf\n"
    finally:
        os.environ["PATH"] = old_path

# ---- the GTK helper runs with the system's python3 and only says yes or no (no window in a check)
py = window.system_python()
if py:
    r = subprocess.run([py, window.GTK_HELPER, "--check"], env=window.system_env(), capture_output=True, timeout=60)
    assert r.returncode in (0, 1), r.stderr[-300:]
    r = subprocess.run([py, window.GTK_HELPER], env=window.system_env(), capture_output=True, text=True, timeout=60)
    assert r.returncode != 0 and "window_gtk.py" in (r.stderr + r.stdout)  # no URL: usage, no window

# ---- Playwright's own command line through the driver in the package (what a packaged app uses to install Firefox)
assert cli.playwright_cli(["--version"]) == 0

# terminal windows and bw get the tools' folders on PATH (config.tools_path): nvm's bin is found even when PATH lacks it
# (a bash window doesn't load nvm), and bw, a node script, finds node there
import shlex  # noqa: E402
import subprocess  # noqa: E402
home = tempfile.mkdtemp()
nvm = os.path.join(home, ".nvm", "versions", "node", "v24.0.0", "bin")
os.makedirs(nvm)
for name, body in (("node", "#!/bin/sh\necho node-ran\n"), ("bw", "#!/usr/bin/env node\n")):
    with open(os.path.join(nvm, name), "w") as f:
        f.write(body)
    os.chmod(os.path.join(nvm, name), 0o755)
real_env, real_tools = dict(os.environ), config.LOCAL.get("tools")
try:
    os.environ.update(HOME=home, PATH="/usr/bin:/bin")
    config.LOCAL["tools"] = {}
    path = config.tools_path()
    assert path.split(os.pathsep)[0] == nvm and path.endswith("/usr/bin" + os.pathsep + "/bin"), path
    assert path.count(nvm) == 1  # once, though node and bw both live there
    r = subprocess.run(["bash", "-c", f"export PATH={shlex.quote(path)}; command -v bw && bw"], capture_output=True,
                       text=True, env={"HOME": home, "PATH": "/usr/bin:/bin"})
    assert r.stdout.split() == [os.path.join(nvm, "bw"), "node-ran"], (r.stdout, r.stderr)
finally:
    os.environ.clear()
    os.environ.update(real_env)
    config.LOCAL["tools"] = real_tools

print("All window and packaging checks passed.")
