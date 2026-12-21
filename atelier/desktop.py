"""Linux desktop integration, so task bars show AI Atelier's own icon.

The app window is a Chromium-based browser in app mode. Task bars pick the
icon of the .desktop file that matches the window:

* X11: the WM_CLASS. With its own --user-data-dir, Chromium honours
  ``--class=ai-atelier``, so ``StartupWMClass=ai-atelier`` matches.
* Wayland: Chromium ignores --class and derives the app id from the URL:
  ``<browser>-<host>__-<profile>``, e.g. ``chrome-ai-atelier.localhost__-Default``.
  KDE/GNOME match an app id to a .desktop file with the same name, so we add
  small hidden alias entries for the common browsers.

Files are only rewritten when their content changes.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys

APP_HOST = "ai-atelier.localhost"
WM_CLASS = "ai-atelier"
WAYLAND_PREFIXES = ("chrome", "chromium", "msedge", "brave", "brave-browser", "vivaldi")
STATIC = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "static")


def _data_home():
    return os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")


def _quote(arg: str) -> str:
    """Quote an argument for a .desktop Exec line."""
    if not any(c in arg for c in ' \t\n"\'\\><~|&;$*?#()`'):
        return arg
    return '"' + arg.replace("\\", "\\\\").replace('"', '\\"').replace("`", "\\`").replace("$", "\\$") + '"'


def launch_command():
    for var in ("APPIMAGE", "ATELIER_LAUNCHER"):     # set by the AppImage runtime / our AppRun
        launcher = os.environ.get(var)
        if launcher and os.path.exists(launcher):
            return _quote(launcher)
    script = os.path.join(os.path.dirname(STATIC), "run_atelier.py")
    return f"{_quote(sys.executable)} {_quote(script)}"


def _write_if_changed(path, data: bytes):
    try:
        with open(path, "rb") as f:
            if f.read() == data:
                return False
    except OSError:
        pass
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, path)
    return True


def _browser_prefixes(browser_exe):
    """App-id prefixes Chromium-based browsers use (chrome, brave, msedge …), plus
    names derived from the browser that will actually be launched."""
    names = list(WAYLAND_PREFIXES)
    if browser_exe:
        for p in (browser_exe, os.path.realpath(browser_exe)):
            base = os.path.basename(p)
            for cand in (base, base.split(".")[0], base.replace("-stable", ""), base.replace("-bin", "")):
                if cand and cand not in names:
                    names.append(cand)
    return names


def install(browser_exe=None, electron=False):
    """Install/refresh the .desktop entries and icon. Returns True if anything changed.
    electron: the desktop app (its own window class ai-atelier) — no browser app-id aliases needed."""
    if not sys.platform.startswith("linux"):
        return False
    share = _data_home()
    changed = False
    icon_png = os.path.join(share, "icons", "hicolor", "256x256", "apps", "ai-atelier.png")
    icon_svg = os.path.join(share, "icons", "hicolor", "scalable", "apps", "ai-atelier.svg")
    for src, dst in ((os.path.join(STATIC, "icon-256.png"), icon_png),
                     (os.path.join(STATIC, "icon.svg"), icon_svg)):
        try:
            with open(src, "rb") as f:
                changed |= _write_if_changed(dst, f.read())
        except OSError:
            pass
    exec_line = launch_command()
    base = (
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Name=AI Atelier\n"
        "GenericName=AI Image Library\n"
        "Comment=Browse, search, sort and organize AI-generated images\n"
        f"Exec={exec_line}\n"
        f"Icon={icon_png}\n"
        "Terminal=false\n"
        "Categories=Graphics;Viewer;\n"
        "StartupNotify=true\n"
    )
    apps = os.path.join(share, "applications")
    main = base + "Keywords=NovelAI;Stable Diffusion;images;gallery;prompts;\n" + f"StartupWMClass={WM_CLASS}\n"
    changed |= _write_if_changed(os.path.join(apps, "ai-atelier.desktop"), main.encode())
    for prefix in ([] if electron else _browser_prefixes(browser_exe)):
        app_id = f"{prefix}-{APP_HOST}__-Default"
        alias = base + "NoDisplay=true\n" + f"StartupWMClass={app_id}\n"
        changed |= _write_if_changed(os.path.join(apps, f"{app_id}.desktop"), alias.encode())
    if changed:
        _refresh_caches(share)
    try:
        changed |= install_kwin_rule()
    except Exception:
        pass
    return changed


# ---------------------------------------------------------------- KDE window rule
RULE_GROUP = "ai-atelier-taskbar-icon"
RULE_KEYS = {
    "Description": "AI Atelier: use its own icon in the task bar",
    "wmclass": "ai-atelier",
    "wmclassmatch": "2",          # substring
    "wmclasscomplete": "true",    # match "resource-name resource-class"
    "desktopfile": "ai-atelier",
    "desktopfilerule": "2",       # force
}


def _kde_tool(name):
    for v in ("6", "5", ""):
        p = shutil.which(name + v)
        if p:
            return p
    return None


def install_kwin_rule():
    """KDE Plasma: add a KWin window rule that assigns every AI Atelier window to
    ai-atelier.desktop. This is KDE's own mechanism for the task bar icon and works
    whatever browser draws the window. Existing rules are left untouched."""
    if "KDE" not in os.environ.get("XDG_CURRENT_DESKTOP", "").upper():
        return False
    read, write = _kde_tool("kreadconfig"), _kde_tool("kwriteconfig")
    if not (read and write):
        return False
    env = dict(os.environ)
    for k in ("LD_LIBRARY_PATH", "PYTHONHOME", "PYTHONPATH"):
        env.pop(k, None)

    def get(group, key):
        r = subprocess.run([read, "--file", "kwinrulesrc", "--group", group, "--key", key],
                           capture_output=True, env=env, timeout=5)
        return r.stdout.decode(errors="replace").strip()

    def put(group, key, value, typ=None):
        cmd = [write, "--file", "kwinrulesrc", "--group", group, "--key", key]
        if typ:
            cmd += ["--type", typ]
        subprocess.run(cmd + [value], env=env, timeout=5, check=True)

    changed = False
    for key, value in RULE_KEYS.items():
        if get(RULE_GROUP, key) != value:
            put(RULE_GROUP, key, value, "bool" if value in ("true", "false") else None)
            changed = True
    rules = [r for r in get("General", "rules").split(",") if r.strip()]
    if RULE_GROUP not in rules:
        rules.append(RULE_GROUP)
        put("General", "rules", ",".join(rules))
        put("General", "count", str(len(rules)))
        changed = True
    if changed:
        for cmd in (["gdbus", "call", "--session", "--dest", "org.kde.KWin", "--object-path", "/KWin",
                     "--method", "org.kde.KWin.reconfigure"],
                    ["dbus-send", "--session", "--type=method_call", "--dest=org.kde.KWin", "/KWin",
                     "org.kde.KWin.reconfigure"]):
            if shutil.which(cmd[0]):
                try:
                    subprocess.run(cmd, env=env, timeout=5, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    break
                except Exception:
                    pass
    return changed


def remove_kwin_rule():
    """Undo install_kwin_rule (used by --remove-desktop-entry)."""
    read, write = _kde_tool("kreadconfig"), _kde_tool("kwriteconfig")
    if not (read and write):
        return
    r = subprocess.run([read, "--file", "kwinrulesrc", "--group", "General", "--key", "rules"],
                       capture_output=True, timeout=5)
    rules = [x for x in r.stdout.decode().strip().split(",") if x and x != RULE_GROUP]
    subprocess.run([write, "--file", "kwinrulesrc", "--group", "General", "--key", "rules", ",".join(rules)], timeout=5)
    subprocess.run([write, "--file", "kwinrulesrc", "--group", "General", "--key", "count", str(len(rules))], timeout=5)
    for key in RULE_KEYS:
        subprocess.run([write, "--file", "kwinrulesrc", "--group", RULE_GROUP, "--key", key, "--delete"], timeout=5)


def _refresh_caches(share):
    env = dict(os.environ)
    for k in ("LD_LIBRARY_PATH", "PYTHONHOME", "PYTHONPATH"):
        env.pop(k, None)
    cmds = []
    if shutil.which("update-desktop-database"):
        cmds.append(["update-desktop-database", os.path.join(share, "applications")])
    if shutil.which("gtk-update-icon-cache"):
        cmds.append(["gtk-update-icon-cache", "-q", "-t", os.path.join(share, "icons", "hicolor")])
    for tool in ("kbuildsycoca6", "kbuildsycoca5"):
        if shutil.which(tool):
            cmds.append([tool])
            break
    for cmd in cmds:
        try:
            subprocess.Popen(cmd, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             start_new_session=True)
        except Exception:
            pass


def uninstall():
    """Remove everything install() created."""
    share = _data_home()
    apps = os.path.join(share, "applications")
    removed = []
    for name in os.listdir(apps) if os.path.isdir(apps) else []:
        if name == "ai-atelier.desktop" or (name.endswith(f"-{APP_HOST}__-Default.desktop")):
            os.remove(os.path.join(apps, name))
            removed.append(name)
    for p in (os.path.join(share, "icons", "hicolor", "256x256", "apps", "ai-atelier.png"),
              os.path.join(share, "icons", "hicolor", "scalable", "apps", "ai-atelier.svg")):
        if os.path.exists(p):
            os.remove(p)
            removed.append(p)
    try:
        remove_kwin_rule()
    except Exception:
        pass
    _refresh_caches(share)
    return removed
