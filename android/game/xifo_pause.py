"""Bridge one game activity's loopback connection to a private xi_map lease."""

import fcntl
import json
import os
import re
import select
import signal
import socket
import stat
import struct
import subprocess
import sys
import threading
import time
from pathlib import Path

STATE = Path("/root/xifo-state")
CAPABILITY = b"XIFO_SOLO_LEASE_1\n"
ADDRESS = "127.0.0.1"
DISPATCH = "pause-dispatch.ctl"


def solo(ip_file, state=STATE):
    try:
        if Path(ip_file).read_text().strip() != ADDRESS:
            return False
        settings = state / "coop.json"
        try:
            settings_text = settings.read_text()
        except FileNotFoundError:
            return True
        return json.loads(settings_text).get("hosting", False) is False
    except (OSError, ValueError, AttributeError):
        return False


def owns_run(state, owner):
    run = state / "run"
    try:
        return not (run / "stop").exists() and (run / "owner").read_text().strip() == owner
    except OSError:
        return False


def map_socket(state, owner):
    # One map in the supervisor's manifest, with no other map process (even an older one).
    try:
        if not owns_run(state, owner):
            return None
        run = state / "run"
        keys = [key for key in (run / "programs").read_text().splitlines() if key.startswith("xi_map-")]
        if len(keys) != 1 or not re.fullmatch(r"xi_map-[0-9]+", keys[0]):
            return None
        pid = (run / (keys[0] + ".pid")).read_text().strip()
        if not re.fullmatch(r"[1-9][0-9]*", pid):
            return None
        maps = subprocess.run(["pgrep", "-x", "xi_map"], capture_output=True, check=False)
        if maps.returncode == 0 and maps.stdout.split() == [pid.encode("ascii")]:
            path = state / ("pause-" + pid + ".ctl")
            mode = path.lstat().st_mode
            if stat.S_ISSOCK(mode) and stat.S_IMODE(mode) == 0o600:
                return int(pid), path
    except (OSError, ValueError):
        pass
    return None


def line(stream):
    value = stream.readline(129)
    if not value.endswith(b"\n"):
        raise EOFError("Pause control connection closed or invalid")
    return value


def result(app, world, replies):
    ready, _, _ = select.select([app, world], [], [], 15)
    if app in ready or world not in ready:
        # The protocol permits only one in-flight command. Any app data here
        # ends this lease, including EOF during the map's checkpoint.
        raise EOFError("Pause request abandoned")
    return line(replies)


def bridge(app, state, ip_file, owner, login, app_secret):
    with app.makefile("rb", buffering=0) as requests:
        if line(requests) != app_secret + b"\n":
            return
        target = map_socket(state, owner)
        if target is None or not solo(ip_file, state):
            app.sendall(b"UNSUPPORTED\n")
            return
        pid, path = target
        with (state / "pause.lock").open("a") as lock, socket.socket(socket.AF_UNIX) as world:
            world.settimeout(15)
            world.connect(str(path))
            peer, _, _ = struct.unpack("3i", world.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
            if peer != pid:
                app.sendall(b"UNSUPPORTED\n")
                return
            with world.makefile("rb", buffering=0) as replies:
                world.sendall(b"CAPABILITIES\n")
                if result(app, world, replies) != CAPABILITY:
                    app.sendall(b"UNSUPPORTED\n")
                    return
                app.sendall(CAPABILITY)
                app.settimeout(None)
                paused = False
                status = None
                next_check = time.monotonic()
                while True:
                    wait = None if paused else max(0, next_check - time.monotonic())
                    ready, _, _ = select.select([app, world], [], [], wait)
                    if not ready:
                        if solo(ip_file, state) and map_socket(state, owner) == target:
                            world.sendall(b"STATUS " + login + b"\n")
                            hint = line(replies)
                            if hint not in (b"ELIGIBLE\n", b"INELIGIBLE\n"):
                                return
                        else:
                            hint = b"INELIGIBLE\n"
                        if hint != status:
                            app.sendall(hint)
                            status = hint
                        next_check = time.monotonic() + 3
                        continue
                    # With no command in flight any map data or EOF retires the lease.
                    if world in ready:
                        return
                    command = line(requests)
                    if command == b"PAUSE\n" and not paused:
                        try:
                            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        except BlockingIOError:
                            app.sendall(b"REFUSED\n")
                            continue
                        if not solo(ip_file, state) or map_socket(state, owner) != target:
                            status = b"INELIGIBLE\n"
                            fcntl.flock(lock, fcntl.LOCK_UN)
                            app.sendall(b"INELIGIBLE\nREFUSED\n")
                            continue
                        world.sendall(b"PAUSE " + login + b"\n")
                        reply = result(app, world, replies)
                        paused = reply == b"PAUSED\n"
                        if not paused:
                            if reply != b"REFUSED\n":
                                return
                            status = None
                            next_check = time.monotonic()
                            fcntl.flock(lock, fcntl.LOCK_UN)
                        app.sendall(reply)
                    elif command == b"RESUME\n" and paused:
                        world.sendall(command)
                        reply = result(app, world, replies)
                        if reply != b"RUNNING\n":
                            return
                        paused = False
                        next_check = time.monotonic() + 3
                        fcntl.flock(lock, fcntl.LOCK_UN)
                        app.sendall(reply)
                    else:
                        return


def ticket(args):
    if len(args) != 4:
        return None
    port, bridge_secret, app_secret, login = args
    if (re.fullmatch(r"[0-9]{1,5}", port) and 1 <= int(port) <= 65535
            and all(re.fullmatch(r"[0-9a-f-]{36}", key) for key in (bridge_secret, app_secret))
            and re.fullmatch(r"[A-Za-z0-9]{3,16}", login)):
        return args
    return None


def submit(state, args):
    with socket.socket(socket.AF_UNIX) as dispatcher:
        dispatcher.settimeout(5)
        dispatcher.connect(str(state / DISPATCH))
        dispatcher.sendall((" ".join(args) + "\n").encode("ascii"))
        with dispatcher.makefile("rb", buffering=0) as reply:
            return line(reply) == b"OK\n"


def dispatch(control, state, ip_file, owner, slots):
    try:
        with control, control.makefile("rb", buffering=0) as request:
            control.settimeout(5)
            args = ticket(line(request).decode("ascii").split())
            if not args or not owns_run(state, owner):
                return
            control.sendall(b"OK\n")
        port, bridge_secret, app_secret, login = args
        with socket.create_connection((ADDRESS, int(port)), timeout=5) as app:
            app.sendall(bridge_secret.encode("ascii") + b"\n")
            bridge(app, state, ip_file, owner, login.encode("ascii"), app_secret.encode("ascii"))
    except (OSError, EOFError, UnicodeError) as error:
        print(f"{time.strftime('%Y-%m-%d %H:%M:%S')} pause bridge ended: {type(error).__name__}", flush=True)
    finally:
        slots.release()


def serve(state, ip_file, owner, parent):
    # One dispatcher per world. The short Termux command hands over a
    # ticket and never owns the game or map connection.
    path = state / DISPATCH
    slots = threading.BoundedSemaphore(4)
    with (state / "pause-dispatch.lock").open("a") as lock, socket.socket(socket.AF_UNIX) as listener:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if os.getppid() != parent or not owns_run(state, owner):
            return
        signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
        path.unlink(missing_ok=True)
        try:
            previous_mask = os.umask(0o177)
            try:
                listener.bind(str(path))
            finally:
                os.umask(previous_mask)
            listener.listen(4)
            listener.settimeout(0.5)
            print(f"{time.strftime('%Y-%m-%d %H:%M:%S')} pause dispatcher ready", flush=True)
            while os.getppid() == parent and owns_run(state, owner):
                try:
                    control, _ = listener.accept()
                except TimeoutError:
                    continue
                if not slots.acquire(blocking=False):
                    control.close()
                    continue
                try:
                    threading.Thread(target=dispatch, args=(control, state, ip_file, owner, slots), daemon=True).start()
                except RuntimeError:
                    control.close()
                    slots.release()
                    print(f"{time.strftime('%Y-%m-%d %H:%M:%S')} could not start pause worker", flush=True)
        finally:
            path.unlink(missing_ok=True)


def main(args):
    if len(args) == 2 and args[0] == "solo":
        return 0 if solo(args[1]) else 1
    try:
        if len(args) == 4 and args[0] == "serve" and args[3].isdigit():
            serve(STATE, args[1], args[2], int(args[3]))
            return 0
        if ticket(args) and submit(STATE, args):
            return 0
    except (OSError, EOFError):
        return 1
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
