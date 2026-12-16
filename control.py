#!/usr/bin/env python3
import json
import os
import pathlib
import plistlib
import shutil
import socket
import stat
import subprocess
import sys
import time

HOME = pathlib.Path.home()
ROOT = pathlib.Path(__file__).resolve().parent
RUN = HOME / "Library/Application Support/SkydivePhone"
PROFILE = "gui/" + str(os.getuid())
SOCK = RUN / "phone.sock"
URL = "http://127.0.0.1:8766/"


def local(d):
    with socket.socket(socket.AF_UNIX) as c:
        c.settimeout(3)
        c.connect(str(SOCK))
        c.sendall(json.dumps(d).encode() + b"\n")
        return json.loads(c.makefile("rb").readline())


def job(name, action):
    label = "local.skydivephone." + name

    def loaded():
        return (
            subprocess.run(
                ["launchctl", "print", PROFILE + "/" + label], capture_output=True, check=False
            ).returncode
            == 0
        )

    if action == "stop":
        if loaded():
            subprocess.run(["launchctl", "bootout", PROFILE + "/" + label], check=True)
        return
    if loaded():
        return
    if name == "adapter":
        if SOCK.exists():
            try:
                local({"op": "status"})
            except (ConnectionRefusedError, FileNotFoundError):
                SOCK.unlink(missing_ok=True)
            else:
                raise SystemExit("Adapter already running.")
        args = [shutil.which("bun") or "/opt/homebrew/bin/bun", "device.ts"]
    else:
        args = [str(ROOT / ".venv/bin/python"), "-B", "-u", "server.py"]
    if not os.access(args[0], os.X_OK):
        raise SystemExit("Missing " + args[0] + ". Follow the setup instructions in README.md.")
    plist = RUN / (name + ".plist")
    config = {
        "Label": label,
        "ProgramArguments": args,
        "WorkingDirectory": str(ROOT),
        "RunAtLoad": True,
        "KeepAlive": False,
        "ProcessType": "Interactive",
        "Umask": 0o077,
        "StandardOutPath": "/dev/null",
        "StandardErrorPath": "/dev/null",
        "EnvironmentVariables": {
            "HOME": str(HOME),
            "PATH": "/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin",
        },
    }
    for key in ("MANINA_ROOT", "CODEX_HOME"):
        if os.environ.get(key):
            config["EnvironmentVariables"][key] = str(
                pathlib.Path(os.environ[key]).expanduser().resolve()
            )
    plist.write_bytes(plistlib.dumps(config))
    subprocess.run(["launchctl", "bootstrap", PROFILE, str(plist)], check=True)


def main(cmd):
    os.umask(0o077)
    RUN.mkdir(parents=True, exist_ok=True, mode=0o700)
    if (
        not RUN.is_dir()
        or RUN.is_symlink()
        or RUN.stat().st_uid != os.getuid()
        or stat.S_IMODE(RUN.stat().st_mode) != 0o700
    ):
        raise SystemExit("Check run directory privacy")
    if cmd in ("start", "adapter"):
        job("adapter", "start")
        for _ in range(45):
            try:
                print(local({"op": "status"}))
                break
            except TimeoutError:
                raise SystemExit("Adapter timeout") from None
            except OSError:
                time.sleep(0.2)
        else:
            raise SystemExit("Adapter unavailable")
        if cmd == "start":
            job("panel", "start")
            import urllib.request

            for _ in range(55):
                try:
                    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(
                        URL + "health", timeout=1
                    ) as r:
                        if json.load(r).get("service") == "skydive-phone":
                            print(URL)
                            return
                except OSError:
                    pass
                time.sleep(0.2)
            raise SystemExit("Panel unavailable")
    elif cmd == "stop":
        try:
            local({"op": "stop"})
        except OSError:
            pass
        for name in ["panel", "adapter"]:
            job(name, "stop")
    elif cmd == "status":
        try:
            print(local({"op": "status"}))
        except (FileNotFoundError, ConnectionRefusedError):
            print("Stopped")
    else:
        raise SystemExit("start | stop | status")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) == 2 else "status")
