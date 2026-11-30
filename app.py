"""signalbot: the local app.  python app.py  (start.bat / start.command do this for you)

Runs on your own computer, nothing on Claude:
  * dashboard at http://localhost:8766 (opens in your browser)
  * daily scan after the 4pm close (4:40pm ET on weekdays), backtest weekly
  * live checks every 20 s, Sunday 8pm -> Friday 8pm ET (stops, targets, setups forming)
  * alerts on the page, as browser notifications, and on your phone through ntfy
  * checks GitHub for a newer version every 2 minutes; the UPDATE button appears and one click installs it
It never places trades.
"""
import asyncio, importlib, json, os, sys, time, traceback, webbrowser
from datetime import datetime, date

from aiohttp import web

import config as C
import updater

ROOT = os.path.dirname(os.path.abspath(__file__))
WEB = os.path.join(ROOT, "web")
OUT = os.path.join(ROOT, "output")
POS_FILE = os.path.join(ROOT, "positions.json")

STATE = {
    "update": {"current": updater.version(), "latest": None, "available": False, "error": "", "checked": 0},
    "scan": {"running": False, "step": "", "error": "", "last_run": None},
    "live": {"running": False, "error": "", "last": None, "in_window": False},
    "started": time.time(),
}
_scan_lock = asyncio.Lock()
_charts = {"mtime": 0, "data": {}}


def ET_now():
    from live import ET
    return datetime.now(ET)


# ------------------------------------------------------------------ data helpers
def read_json(path, default=None):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def positions():
    return (read_json(POS_FILE, {}) or {}).get("positions", [])


def save_positions(rows):
    d = read_json(POS_FILE, {}) or {}
    d.setdefault("_help", "Managed by the signalbot dashboard. Add a position when you take a signal; remove it when you close it.")
    d["positions"] = rows
    with open(POS_FILE, "w") as f:
        json.dump(d, f, indent=2)


def reload_config():
    """Re-read settings.json into the shared config module (every module sees the change)."""
    importlib.reload(C)


# ------------------------------------------------------------------ scan
def _run_scan(with_backtest):
    import backtest, scan
    if with_backtest:
        STATE["scan"]["step"] = "Backtesting 5 years, long and short (about 2 minutes)..."
        backtest.main()
    STATE["scan"]["step"] = "Scanning the watchlist (prices, news, analysts, social buzz)..."
    scan.main(use_news=True)


def backtest_stale():
    p = os.path.join(OUT, "backtest.json")
    if not os.path.exists(p) or time.time() - os.path.getmtime(p) > 6 * 86400:
        return True
    bt = read_json(p, {}) or {}
    return "profiles_short" not in bt or "intraday" not in bt   # made by an older version


async def run_scan(with_backtest=None):
    if _scan_lock.locked():
        return False
    async with _scan_lock:
        STATE["scan"].update(running=True, error="")
        try:
            await asyncio.to_thread(_run_scan, backtest_stale() if with_backtest is None else with_backtest)
            STATE["scan"]["last_run"] = ET_now().strftime("%Y-%m-%d %H:%M")
        except Exception as e:
            traceback.print_exc()
            STATE["scan"]["error"] = f"Scan failed: {e}"
        finally:
            STATE["scan"].update(running=False, step="")
    return True


def scan_outdated():
    """True when signals.json is missing or was made by an older version (no short side)."""
    sig = read_json(os.path.join(OUT, "signals.json"))
    if not sig or not sig.get("signals"):
        return True
    return "long" not in (sig["signals"][0].get("profiles") or {}).get(C.ACTIVE_PROFILE, {})


async def scan_loop():
    """First run (or first run after an update): scan right away. Then every weekday after 4:40pm ET."""
    if scan_outdated():
        await run_scan(backtest_stale())
    while True:
        try:
            now = ET_now()
            marker = os.path.join(OUT, "last_daily_scan.txt")
            try:
                last = open(marker).read().strip()
            except OSError:
                last = ""
            today = now.strftime("%Y-%m-%d")
            if now.weekday() < 5 and (now.hour, now.minute) >= (16, 40) and last != today:
                await run_scan()
                if not STATE["scan"]["error"]:
                    with open(marker, "w") as f:
                        f.write(today)
        except Exception:
            traceback.print_exc()
        await asyncio.sleep(300)


# ------------------------------------------------------------------ live
async def live_loop():
    import live
    feed = live.Feed()
    while True:
        now = ET_now()
        inside = live.in_window(now)
        STATE["live"]["in_window"] = inside
        last = STATE["live"]["last"]
        # inside the window: every LIVE_POLL_SECONDS; outside: refresh the picture once an hour
        due = inside or last is None or time.time() - STATE["live"].get("ts", 0) > 3600
        if due and not STATE["scan"]["running"]:
            STATE["live"]["running"] = True
            try:
                res = await asyncio.to_thread(live.run_once, feed, C.ACTIVE_PROFILE, now, C.DIRECTION)
                live.write_html(res)
                if inside:
                    live.report(res)                  # alerts (deduped) + phone push
                STATE["live"].update(last=res, error="", ts=time.time())
            except Exception as e:
                STATE["live"]["error"] = f"Live check failed: {e}"
            finally:
                STATE["live"]["running"] = False
        await asyncio.sleep(max(10, int(getattr(C, "LIVE_POLL_SECONDS", 20))))


# ------------------------------------------------------------------ updates
UPDATE_EVERY = 120          # seconds between checks for a new version on GitHub


async def update_check(_=None):
    # a button press always checks; the page's "tab came back" check is skipped if one ran < 60 s ago
    if _ is not None and _.query.get("soft") and time.time() - STATE["update"].get("checked", 0) < 60:
        return web.json_response(STATE["update"])
    info = await asyncio.to_thread(updater.check)
    STATE["update"].update(info, checked=time.time())
    return web.json_response(STATE["update"]) if _ is not None else None


async def update_loop():
    while True:
        try:
            await update_check()
        except Exception:
            pass
        await asyncio.sleep(UPDATE_EVERY)


async def update_apply(_):
    if STATE["scan"]["running"]:
        return web.json_response({"ok": False, "error": "A scan is running. Try again in a minute."})
    ok, msg = await asyncio.to_thread(updater.apply)
    if not ok:
        return web.json_response({"ok": False, "error": msg})
    changed = "->" in msg
    if changed:
        print(f"\n  {msg} Restarting with the new version...\n")
        asyncio.get_event_loop().call_later(1.0, os._exit, 3)      # start.bat restarts on exit code 3
    return web.json_response({"ok": True, "message": msg, "restarting": changed})


# ------------------------------------------------------------------ API
async def index(_):
    return web.FileResponse(os.path.join(WEB, "index.html"), headers={"Cache-Control": "no-store"})


async def api_state(_):
    import export, live
    sig = read_json(os.path.join(OUT, "signals.json"))
    tables = None
    if sig:
        try:
            tables = export.build(sig)
        except Exception as e:
            tables = {"error": str(e)}
    return web.json_response({
        "version": updater.version(), "version_label": updater.label(updater.version()),
        "update": dict(STATE["update"], current_label=updater.label(STATE["update"].get("current")),
                       latest_label=updater.label(STATE["update"].get("latest"))),
        "scan": STATE["scan"], "live": {k: v for k, v in STATE["live"].items()},
        "alerts": live.ALERTS[-30:][::-1],
        "settings": {k: getattr(C, k) for k in C.SETTINGS_KEYS},
        "profiles": {k: {"label": v["label"], "risk": v["risk_per_trade"], "max_open": v["max_open"],
                         "max_week": v["max_per_week"], "vix_max": v["vix_max"]} for k, v in C.PROFILES.items()},
        "groups": list(C.GROUPS),
        "positions_raw": positions(),
        "as_of": sig.get("as_of") if sig else None, "generated": sig.get("generated") if sig else None,
        "tables": tables,
        "now_et": ET_now().strftime("%a %Y-%m-%d %H:%M:%S"),
    }, dumps=lambda o: json.dumps(o, default=str))


async def api_chart(request):
    """Live chart for one ticker, pulled from Yahoo Finance when asked (cached 15 s).
    Falls back to the last scan's daily chart if Yahoo can't be reached."""
    import charts
    t = request.query.get("t", "").upper()
    rng = request.query.get("r", "3m")
    if not t or len(t) > 8 or not all(ch.isalnum() or ch in "^-." for ch in t):
        return web.json_response({"ok": False, "error": "Bad ticker"}, status=400)
    try:
        return web.json_response(await asyncio.to_thread(charts.fetch, t, rng))
    except Exception as e:
        live_err = str(e)
    p = os.path.join(OUT, "charts.json")
    try:
        mt = os.path.getmtime(p)
        if mt != _charts["mtime"]:
            _charts.update(mtime=mt, data=read_json(p, {}) or {})
    except OSError:
        pass
    if t in _charts["data"]:
        return web.json_response({"ok": True, "ticker": t, "range": "3m", "intraday": False, "stale": True,
                                  "source": f"last scan (live prices unavailable: {live_err})", **_charts["data"][t]})
    return web.json_response({"ok": False, "error": f"Couldn't load {t}: {live_err}"}, status=502)


async def api_scan(request):
    body = await request.json() if request.can_read_body else {}
    if _scan_lock.locked():
        return web.json_response({"ok": False, "error": "A scan is already running."})
    asyncio.create_task(run_scan(bool(body.get("backtest"))))
    return web.json_response({"ok": True})


async def api_settings(request):
    body = await request.json()
    cur = read_json(C.SETTINGS_FILE, {}) or {}
    for k in C.SETTINGS_KEYS:
        if k in body:
            v = body[k]
            if k == "ACTIVE_PROFILE" and v not in C.PROFILES:
                return web.json_response({"ok": False, "error": "Unknown style"}, status=400)
            if k == "DIRECTION" and v not in C.DIRECTIONS:
                return web.json_response({"ok": False, "error": "Direction must be long, short or both"}, status=400)
            if k in ("ACCOUNT_SIZE", "LIVE_POLL_SECONDS"):
                try:
                    v = float(v) if k == "ACCOUNT_SIZE" else int(v)
                except (TypeError, ValueError):
                    return web.json_response({"ok": False, "error": f"{k} must be a number"}, status=400)
                if k == "LIVE_POLL_SECONDS":
                    v = max(10, v)
                if k == "ACCOUNT_SIZE" and v < 100:
                    return web.json_response({"ok": False, "error": "Account size looks too small"}, status=400)
            if k in ("AUTO_UPDATE", "INTRADAY_ALERTS"):
                v = bool(v)
            if k == "NTFY_TOPIC":
                v = "".join(ch for ch in str(v).strip() if ch.isalnum() or ch in "-_")[:64]
            cur[k] = v
    with open(C.SETTINGS_FILE, "w") as f:
        json.dump(cur, f, indent=2)
    reload_config()
    resc = "ACCOUNT_SIZE" in body                  # share counts depend on account size
    if resc:
        asyncio.create_task(run_scan(False))           # redo trade plans for the new size
    return web.json_response({"ok": True, "rescanning": resc})


def _num(body, k, required=True):
    v = body.get(k)
    if v in (None, ""):
        if required:
            raise ValueError(f"{k} is required")
        return None
    return float(v)


async def api_add_position(request):
    b = await request.json()
    try:
        t = str(b.get("ticker", "")).strip().upper()
        if not t.isalnum() or len(t) > 6:
            raise ValueError("Enter a ticker like AAPL")
        side = b.get("side") or "long"
        if side not in ("long", "short"):
            raise ValueError("Side must be long or short")
        kind = "intraday" if b.get("kind") == "intraday" else "swing"
        target = _num(b, "target", required=False)
        entry, stop, shares = _num(b, "entry"), _num(b, "stop"), _num(b, "shares")
        if side == "long" and stop >= entry:
            raise ValueError("For a buy, the stop has to be below the entry price")
        if side == "short" and stop <= entry:
            raise ValueError("For a short, the stop has to be above the entry price")
        d = str(b.get("entry_date") or date.today().isoformat())
        date.fromisoformat(d)
        prof = b.get("profile") or C.ACTIVE_PROFILE
        if prof not in C.PROFILES:
            raise ValueError("Unknown style")
    except ValueError as e:
        return web.json_response({"ok": False, "error": str(e)}, status=400)
    rows = [p for p in positions() if p["ticker"] != t]
    row = {"ticker": t, "side": side, "entry": round(entry, 2), "shares": int(shares), "stop": round(stop, 2),
           "initial_stop": round(stop, 2), "entry_date": d, "profile": prof,
           "setup": (b.get("setup") or "-")[:20], "kind": kind}
    if target:
        row["target"] = round(target, 2)
    rows.append(row)
    save_positions(rows)
    if kind == "intraday":                      # count it toward the 3-in-5-days day-trade limit
        dd = read_json(POS_FILE, {}) or {}
        dd["day_trade_log"] = (dd.get("day_trade_log") or [])[-30:] + [d]
        with open(POS_FILE, "w") as f:
            json.dump(dd, f, indent=2)
    asyncio.create_task(run_scan(False))
    return web.json_response({"ok": True})


async def api_update_position(request):
    b = await request.json()
    t = str(b.get("ticker", "")).upper()
    rows = positions()
    for p in rows:
        if p["ticker"] == t:
            try:
                ns = _num(b, "stop")
            except ValueError as e:
                return web.json_response({"ok": False, "error": str(e)}, status=400)
            p["stop"] = round(ns, 2)
    save_positions(rows)
    asyncio.create_task(run_scan(False))
    return web.json_response({"ok": True})


async def api_remove_position(request):
    b = await request.json()
    t = str(b.get("ticker", "")).upper()
    save_positions([p for p in positions() if p["ticker"] != t])
    asyncio.create_task(run_scan(False))
    return web.json_response({"ok": True})


async def api_test_alert(_):
    import live
    if not getattr(C, "NTFY_TOPIC", ""):
        live.notify("TEST", "Test alert from signalbot (no phone topic set, so this only shows here)", force=True)
        return web.json_response({"ok": True, "phone": False})
    live.notify("TEST", "Test alert from signalbot: phone alerts are working", force=True)
    return web.json_response({"ok": True, "phone": True})


async def api_open_folder(_):
    import subprocess
    try:
        if sys.platform.startswith("win"):
            os.startfile(ROOT)
        elif sys.platform == "darwin":
            subprocess.Popen(["open", ROOT])
        else:
            subprocess.Popen(["xdg-open", ROOT])
        return web.json_response({"ok": True})
    except Exception as e:
        return web.json_response({"ok": False, "error": str(e)})


# ------------------------------------------------------------------ app
async def on_startup(app):
    os.makedirs(OUT, exist_ok=True)
    app["tasks"] = [asyncio.create_task(scan_loop()), asyncio.create_task(live_loop()),
                    asyncio.create_task(update_loop())]
    url = f"http://localhost:{C.PORT}"
    print(f"\n  signalbot {updater.label(updater.version())} dashboard: {url}\n  Close this window to shut it down.\n")
    if "--no-browser" not in sys.argv:
        asyncio.get_event_loop().call_later(1.0, webbrowser.open, url)


async def on_cleanup(app):
    for t in app["tasks"]:
        t.cancel()


def port_busy(port):
    import socket
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind(("127.0.0.1", port))
            return False
        except OSError:
            return True


def main():
    if port_busy(C.PORT):
        print(f"\n  signalbot is already running (http://localhost:{C.PORT}).\n"
              f"  Close its black window, or end python.exe in Task Manager, then start this one again.\n")
        sys.exit(1)
    app = web.Application()
    app.add_routes([
        web.get("/", index), web.get("/api/state", api_state), web.get("/api/chart", api_chart),
        web.post("/api/scan", api_scan), web.post("/api/settings", api_settings),
        web.post("/api/positions/add", api_add_position), web.post("/api/positions/update", api_update_position),
        web.post("/api/positions/remove", api_remove_position),
        web.post("/api/test-alert", api_test_alert), web.post("/api/open-folder", api_open_folder),
        web.post("/api/update/check", update_check), web.post("/api/update/apply", update_apply),
        web.static("/static", WEB),
    ])
    app.on_startup.append(on_startup)
    app.on_cleanup.append(on_cleanup)
    web.run_app(app, host="127.0.0.1", port=C.PORT, print=None)


if __name__ == "__main__":
    main()
