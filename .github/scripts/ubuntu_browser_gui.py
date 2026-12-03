"""Session-local display service; the host RCA owns Chrome and its Profile."""
import fcntl
import http.client
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

NAME = "session-ubuntu-browser-gui"
DISPLAY = ":71"
HOST_SOCKET = Path("/tmp/.X11-unix/X71")
CHROME_SCRIPT = Path(__file__).with_name("start-chrome.sh")


def run(*args, timeout=15):
    return subprocess.run(args, check=True, text=True, capture_output=True,
                          timeout=timeout).stdout.strip()


def image():
    return run("bash", str(CHROME_SCRIPT), "image")


class Display:
    def __init__(self):
        self.root = Path(os.environ["RUNNER_TEMP"]) / "session-rca" / "browser-gui"
        self.socket = self.root / "x11" / "X71"

    def container(self):
        # An unsuccessful Docker query is Unknown, not proof of absence.
        ids = run("docker", "ps", "-aq", "--no-trunc", "--filter", f"name=^/{NAME}$").splitlines()
        if not ids:
            return None
        if len(ids) != 1:
            raise ValueError("ambiguous display container")
        info, = json.loads(run("docker", "inspect", ids[0]))
        mounts = {m["Destination"]: m["Source"] for m in info["Mounts"]}
        if (info["Name"] != "/" + NAME or info["Config"]["Image"] != image()
                or mounts != {"/config": str(self.root / "config"),
                              "/tmp/.X11-unix": str(self.root / "x11")}):
            raise ValueError("display container ownership not confirmed")
        return info

    def owned_link(self):
        return HOST_SOCKET.is_symlink() and HOST_SOCKET.readlink() == self.socket

    def port(self, info):
        ports = info["NetworkSettings"]["Ports"].get("3000/tcp")
        if not ports or len(ports) != 1 or ports[0]["HostIp"] != "127.0.0.1":
            raise ValueError("display loopback port not confirmed")
        port = int(ports[0]["HostPort"])
        if not 0 < port < 65536:
            raise ValueError("invalid display port")
        return port

    @staticmethod
    def response(port, path):
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
        try:
            connection.request("GET", path)
            return connection.getresponse().status
        finally:
            connection.close()

    def ready(self, info):
        if not info["State"]["Running"] or not self.socket.is_socket():
            return False
        port = self.port(info)
        try:
            # A successful HTTP page alone can precede the Selkies WS backend.
            if self.response(port, "/") != 200 or self.response(port, "/websocket") != 426:
                return False
        except (OSError, http.client.HTTPException):
            return False
        processes = run("docker", "top", info["Id"], "-eo", "pid,comm").splitlines()
        if any(line.split()[-1] in ("chrome", "chromium", "chromium-browser")
               for line in processes[1:]):
            raise ValueError("unexpected browser in display container")
        return True

    def status(self):
        info = self.container()
        if info is None:
            if self.owned_link():
                raise ValueError("display socket remains after container exit")
            return {"state": "absent"}
        if not self.ready(info) or not self.owned_link():
            raise ValueError("display not ready or ownership unknown")
        return {"state": "ready", "display": DISPLAY, "port": self.port(info), "container": info["Id"]}

    def start(self):
        if self.container() is not None:
            return self.status()
        if os.path.lexists(HOST_SOCKET) or self.root.exists():
            raise ValueError("display path already occupied; reconcile before start")
        print("Preparing pinned browser GUI image", file=sys.stderr, flush=True)
        subprocess.run(["bash", str(CHROME_SCRIPT), "prepare"],
                       timeout=180, check=True, stdout=sys.stderr)
        self.root.mkdir(mode=0o700)
        try:
            config = self.root / "config"
            wm = config / ".config" / "openbox"
            wm.mkdir(parents=True)
            (wm / "autostart").write_text("#!/bin/sh\nexit 0\n")
            (wm / "menu.xml").write_text(
                '<?xml version="1.0" encoding="UTF-8"?>\n'
                '<openbox_menu xmlns="http://openbox.org/3.4/menu">'
                '<menu id="root-menu" label="Browser"/></openbox_menu>\n')
            (self.root / "x11").mkdir()
            print("Starting isolated display and Selkies", file=sys.stderr, flush=True)
            run("docker", "run", "--detach", "--rm", "--name", NAME,
                "--publish", "127.0.0.1::3000", "--shm-size", "1g",
                "--env", "START_DOCKER=false", "--env", "PIXELFLUX_WAYLAND=false",
                "--env", f"DISPLAY={DISPLAY}", "--env", "RESTART_APP=false",
                "--env", "HARDEN_DESKTOP=true", "--env", "HARDEN_OPENBOX=true",
                "--env", "SELKIES_FILE_TRANSFERS=", "--env", "NO_GAMEPAD=1",
                "--env", f"PUID={os.getuid()}", "--env", f"PGID={os.getgid()}",
                "--mount", f"type=bind,source={config},target=/config",
                "--mount", f"type=bind,source={self.root / 'x11'},target=/tmp/.X11-unix",
                image(), timeout=30)
            deadline = time.monotonic() + 60
            while time.monotonic() < deadline:
                info = self.container()
                if info is None:
                    raise ValueError("display container exited during preparation")
                if self.ready(info):
                    HOST_SOCKET.symlink_to(self.socket)
                    return self.status()
                time.sleep(.25)
            raise ValueError("display or WebSocket backend not ready")
        except BaseException:
            # Never remove an unrelated or unverified container or socket.
            self.stop()
            raise

    def stop(self):
        info = self.container()
        if info is not None:
            run("docker", "stop", "--time", "5", info["Id"], timeout=20)
            deadline = time.monotonic() + 5
            while self.container() is not None:
                if time.monotonic() >= deadline:
                    raise ValueError("display container stop not confirmed")
                time.sleep(.1)
        if self.owned_link():
            HOST_SOCKET.unlink()
        if self.root.exists():
            shutil.rmtree(self.root)
        return self.status()


def main():
    if len(sys.argv) != 2 or sys.argv[1] not in ("start", "status", "stop"):
        raise ValueError("expected start, status or stop")
    display = Display()
    display.root.parent.mkdir(mode=0o700, exist_ok=True)
    lock = display.root.parent / "browser-gui.lock"
    with lock.open("a") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        result = getattr(display, sys.argv[1])()
    print(json.dumps(result, separators=(",", ":")))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        print(f"Ubuntu browser GUI: {error}", file=sys.stderr)
        sys.exit(1)
