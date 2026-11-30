"""Self-updater. Pulls the newest signalbot from its GitHub repo and swaps in the new code while
keeping everything that's yours: settings, positions, scan output and the installed packages.

    python updater.py            check and update if a newer version exists
    python updater.py --check    only say whether one exists

Standard library only, so it works before anything else is installed.
Where updates come from: the UPDATE_SOURCE file (owner/repo or owner/repo@branch).
A new version is published by raising the number in the repo's VERSION file.
"""
import io, json, os, shutil, sys, tempfile, time, urllib.request, zipfile

ROOT = os.path.dirname(os.path.abspath(__file__))
# Never touched by an update: your data, and the launchers (Windows reads start.bat while it runs).
KEEP = {"settings.json", "positions.json", "output", "backup", ".venv", ".git", "UPDATE_SOURCE",
        "start.bat", "start.command", "start.sh"}
TIMEOUT = 15


def version():
    try:
        with open(os.path.join(ROOT, "VERSION")) as f:
            return f.read().strip()
    except OSError:
        return "0"


def number(v):
    """Release number shown to you as v5, v6, ... VERSION stores it as year.month.day.N
    ("2026.11.29.5" = v5). N keeps counting up across days, so every release is newer."""
    parts = [p for p in str(v).strip().lstrip("vV").replace("-", ".").split(".") if p]
    return int(parts[-1]) if parts and parts[-1].isdigit() else 0


def label(v):
    return f"v{number(v)}" if v else "-"


def key(v):
    """'2026.11.29.3' -> (2026, 11, 29, 3) so later releases compare higher."""
    return tuple(int(p) if p.isdigit() else 0 for p in str(v).strip().lstrip("vV").replace("-", ".").split("."))


def source():
    try:
        with open(os.path.join(ROOT, "UPDATE_SOURCE")) as f:
            src = f.read().strip()
    except OSError:
        return None, None
    src = src.replace("https://github.com/", "").strip("/ ")
    if "/" not in src:
        return None, None
    repo, _, branch = src.partition("@")
    return repo, (branch or "main")


def _get(url, extra=None):
    req = urllib.request.Request(url, headers={"User-Agent": "signalbot-updater", "Cache-Control": "no-cache", **(extra or {})})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        return r.read()


def check():
    repo, branch = source()
    out = {"current": version(), "latest": None, "available": False,
           "source": f"{repo}@{branch}" if repo else "", "error": ""}
    if not repo:
        out["error"] = "No update source set."
        return out
    latest, errs = None, []
    # GitHub's API sees a new release within seconds; raw.githubusercontent.com can lag ~5 minutes
    # behind its cache, so it's only the fallback (the API allows 60 checks an hour without a login).
    for url, hdr in ((f"https://api.github.com/repos/{repo}/contents/VERSION?ref={branch}",
                      {"Accept": "application/vnd.github.raw"}),
                     (f"https://raw.githubusercontent.com/{repo}/{branch}/VERSION?t={int(time.time())}", {})):
        try:
            latest = _get(url, hdr).decode().strip()
            break
        except Exception as e:                   # offline, rate-limited, or VERSION not uploaded yet
            errs.append(str(e))
    if latest:
        out["latest"] = latest
        out["available"] = key(latest) > key(out["current"])
    else:
        out["error"] = f"Couldn't check {repo}: {errs[-1] if errs else 'no answer'}"
    return out


def apply():
    """Download and install the newest version. Returns (ok, message)."""
    info = check()
    if info["error"]:
        return False, info["error"]
    if not info["available"]:
        return True, f"Already up to date ({label(info['current'])})."
    repo, branch = source()
    try:
        z = zipfile.ZipFile(io.BytesIO(_get(f"https://codeload.github.com/{repo}/zip/refs/heads/{branch}")))
    except Exception as e:
        return False, f"Download failed: {e}"
    names = z.namelist()
    top = names[0].split("/")[0] + "/" if names else ""
    if top + "app.py" not in names or top + "VERSION" not in names:
        return False, "The download doesn't look like signalbot (app.py and VERSION must be at the top of the repo). Nothing was changed."
    with tempfile.TemporaryDirectory() as tmp:
        z.extractall(tmp)
        src = os.path.join(tmp, top.rstrip("/"))
        backup = os.path.join(ROOT, "backup", info["current"])
        for name in os.listdir(src):
            if name in KEEP:
                continue
            new, old = os.path.join(src, name), os.path.join(ROOT, name)
            if os.path.exists(old):                  # keep the previous version for rollback
                dst = os.path.join(backup, name)
                os.makedirs(backup, exist_ok=True)
                if os.path.isdir(dst):
                    shutil.rmtree(dst)
                elif os.path.exists(dst):
                    os.remove(dst)
                shutil.move(old, dst)
            if os.path.isdir(new):
                shutil.copytree(new, old)
            else:
                shutil.copy2(new, old)
    return True, f"Updated {label(info['current'])} -> {label(info['latest'])}."


if __name__ == "__main__":
    if "--check" in sys.argv:
        print(json.dumps(check()))
        sys.exit(0)
    if "--if-auto" in sys.argv:
        try:
            with open(os.path.join(ROOT, "settings.json")) as f:
                if json.load(f).get("AUTO_UPDATE") is False:
                    sys.exit(0)
        except (OSError, ValueError):
            pass
    print("  Checking for updates...")
    ok, msg = apply()
    print(f"  Updates: {msg}")
    sys.exit(0)            # never block startup because of an update problem
