"""The glasses app's own checks (glasses/: its TypeScript type check and its vitest tests: gestures, the page layout
against the Even SDK's own checks, the screens and the hold against a stub homelab). Run: python tests/test_glasses_js.py

Skipped when its packages are not installed (cd glasses && npm ci; CI installs them).
"""
import os
import shutil
import subprocess
import sys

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
print("All glasses app checks passed.")
