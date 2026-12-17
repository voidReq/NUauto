"""The glasses app's own checks (glasses/: its TypeScript type check and its vitest tests: gestures, the page layout
against the Even SDK's own checks, the screens and the hold against a stub homelab), and its Dashboard widget as a build
carries it (glasses.write_widget: Vite puts it in widget/; Even's packer, when installed, checks it as Even Hub would).
Run: python tests/test_glasses_js.py

Skipped when its packages are not installed (cd glasses && npm ci; CI installs them).
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(ROOT, "glasses")

if not os.path.isdir(os.path.join(APP, "node_modules")) or not shutil.which("npm"):
    print("Glasses app checks skipped: its packages are not installed (cd glasses && npm ci).")
    sys.exit(0)
for cmd in (["npm", "run", "--silent", "typecheck"], ["npm", "test", "--silent"]):
    r = subprocess.run(cmd, cwd=APP, capture_output=True, text=True, timeout=600)
    if r.returncode:
        print(r.stdout[-6000:], r.stderr[-3000:], sep="\n")
        sys.exit(f"FAILED: {' '.join(cmd)} (in glasses/)")

# ---- the widget in a build (its own folder: glasses/dist is left alone), for an HTTPS address and for a preview's http
sys.path.insert(0, os.path.join(ROOT, "src"))
from nuauto import glasses  # noqa: E402

work = tempfile.mkdtemp(prefix="nuauto-test-widget-")
# (--bypass-lock: test_glasses_ui builds at the same time, each into its own folder; Vite allows one build otherwise)
BUILD = ["npx", "vite", "build", "--emptyOutDir", "--logLevel", "error", "--bypass-lock", "--outDir"]
try:
    public, dist = os.path.join(work, "public"), os.path.join(work, "dist")
    glasses.write_widget(public, "https://homelab.example")
    subprocess.run(BUILD + [dist], cwd=APP,
                   check=True, timeout=300, env={**os.environ, "NUAUTO_PUBLIC_DIR": public})
    m = json.load(open(os.path.join(dist, "widget", "manifest.json")))
    assert m["data"]["endpoint"] == m["data"]["request"]["url"] == "https://homelab.example/api/glasses/widget", m["data"]
    assert m["notify"]["endpoint"] == "https://homelab.example/api/glasses/notify", m["notify"]
    assert sorted(os.listdir(os.path.join(dist, "widget"))) == ["fixture.json", "layout.json", "manifest.json"]
    if shutil.which("evenhub"):  # (Even's own checks of a widget: the same rules as its backend's)
        app = json.load(open(os.path.join(APP, "app.template.json")))
        app["version"] = json.load(open(os.path.join(APP, "package.json")))["version"]
        for perm in app.get("permissions") or []:
            if perm.get("name") == "network":
                perm["whitelist"] = ["https://homelab.example"]
        with open(os.path.join(work, "app.json"), "w") as f:
            json.dump(app, f)
        r = subprocess.run(["evenhub", "pack", os.path.join(work, "app.json"), dist, "-o", os.path.join(work, "t.ehpk"),
                            "--sdk-ver", "0.0.16"], capture_output=True, text=True, timeout=120)
        assert r.returncode == 0, r.stdout + r.stderr
        glasses.write_widget(public, "http://100.64.0.1:8766")  # (an installed build must not carry an http widget)
        shutil.copy(os.path.join(public, "widget", "manifest.json"), os.path.join(dist, "widget", "manifest.json"))
        r = subprocess.run(["evenhub", "pack", os.path.join(work, "app.json"), dist, "-o", os.path.join(work, "u.ehpk"),
                            "--sdk-ver", "0.0.16"], capture_output=True, text=True, timeout=120)
        assert r.returncode != 0 and "HTTPS" in r.stdout + r.stderr, r.stdout + r.stderr
    else:
        print("(Even's packer is not installed here: the widget's own checks skipped)")
    subprocess.run(BUILD + [dist], cwd=APP,
                   check=True, timeout=300, env={k: v for k, v in os.environ.items() if k != "NUAUTO_PUBLIC_DIR"})
    assert not os.path.exists(os.path.join(dist, "widget")), "a build without a widget carries none"
finally:
    shutil.rmtree(work, ignore_errors=True)
print("All glasses app checks passed.")
