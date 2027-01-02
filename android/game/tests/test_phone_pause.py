"""Run the installed phone pause bridge and supervisor against disposable v1 map peers."""
import contextlib
import fcntl
import os
import re
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import xifoserver  # noqa: E402

KEY = "01234567-89ab-cdef-0123-456789abcdef"
PEER = r"""#!/usr/bin/env python3
import fcntl
import os
import socket
import sys
import time
from pathlib import Path

root = Path.cwd().parent
name = Path(sys.argv[0]).name
gate = os.environ.get("XIFO_PAUSE_ADMISSION_LOCK", "")
endpoint = os.environ.get("XIFO_PAUSE_CONTROL_SOCKET", "")
(root / (name + ".env")).write_text(gate + "\n" + endpoint + "\n")
if name == "xi_map" and not (root / "loading").exists():
    with Path(sys.argv[2]).open("a") as log:
        log.write("The map-server is ready to work\n")
if not endpoint or (root / "old").exists():
    while True:
        time.sleep(10)
with socket.socket(socket.AF_UNIX) as listener, open(gate, "a") as admission:
    listener.bind(endpoint)
    os.chmod(endpoint, 0o600)
    listener.listen()
    while True:
        peer, _ = listener.accept()
        with peer, peer.makefile("rb") as stream:
            for command in stream:
                with (root / "wire").open("ab") as wire:
                    wire.write(command)
                if command == b"CAPABILITIES\n":
                    reply = b"REFUSED\n" if (root / "no-lobby").exists() else b"XIFO_SOLO_LEASE_1\n"
                elif command == b"STATUS Player123\n":
                    reply = b"INELIGIBLE\n" if (root / "second-human").exists() else b"ELIGIBLE\n"
                elif command == b"PAUSE Player123\n":
                    if (root / "second-human").exists():
                        reply = b"REFUSED\n"
                    else:
                        fcntl.flock(admission, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        if (root / "checkpoint").exists():
                            # Let the bridge abandon this request before the map can acknowledge it.
                            if not peer.recv(1):
                                break
                        reply = b"PAUSED\n"
                elif command == b"RESUME\n":
                    fcntl.flock(admission, fcntl.LOCK_UN)
                    reply = b"RUNNING\n"
                else:
                    raise AssertionError(command)
                try:
                    peer.sendall(reply)
                except BrokenPipeError:
                    break
        fcntl.flock(admission, fcntl.LOCK_UN)
        with (root / "wire").open("ab") as wire:
            wire.write(b"EOF\n")
"""


def until(check, timeout=7):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if check():
            return
        time.sleep(0.025)
    raise AssertionError("Timed out waiting for " + check.__name__)


class Phone:
    def __init__(self, folder):
        self.root = Path(folder)
        self.state = self.root / "xifo-state"
        self.run = self.state / "run"
        self.lib = self.root / "lib"
        self.ctl = self.root / "xifo-ctl"
        self.ip = self.root / "ip"
        self.ip.write_text("127.0.0.1\n")
        for directory in (self.state, self.lib, self.root / "srv/log", self.root / "logs", self.root / "bin"):
            directory.mkdir(parents=True)
        script = xifoserver.phone_setup()
        # Relocate the shell scripts. Keep the packaged Python payload intact for the installation check.
        start = script.index("    cat > \"$LIB_DIR/xifo_pause.py.new\"")
        end = script.index("\n    cat > /usr/local/bin/xifo-ctl-inner", start)
        self.install = script[start:end]
        shell = script.replace("/root/", f"{self.root}/").replace("/usr/local/lib/xifo", str(self.lib))
        for name in ("xifo-ctl-inner", "xifo-halt"):
            body = re.search(r"cat > /usr/local/bin/" + name + r" <<'EOF'\n(.*?)\nEOF\n", shell, re.S)[1]
            self.executable(self.root / name, body)
        encode = shell.split("\ninner() {\n", 1)[1].split("\n    proot-distro login", 1)[0]
        self.executable(self.ctl, f'#!/bin/bash\ninner() {{\n{encode}\n'
                                  f'    exec {self.root}/xifo-ctl-inner "${{enc[@]}}"\n}}\ninner "$@"\n')
        watch = xifoserver.WATCH.replace("/root/", f"{self.root}/")
        (self.lib / "common.sh").write_text(f"""
XIFO_SRV={self.root}/srv XIFO_LOGS={self.root}/logs XIFO_LIB={self.lib}
XIFO_IP_FILE={self.ip} XIFO_VENV=/usr
export PHONE_RUN={self.run}
export PATH={self.root}/bin:$PATH
db_running() {{ :; }}; db_stop() {{ :; }}
xi_mysql() {{ cat {self.root}/ports; }}
address_mode() {{ echo fixed; }}
bridge6_stop() {{ :; }}; ah_stop() {{ :; }}; ah_sync() {{ :; }}
sleep() {{ if [ "$1" = 15 ]; then command sleep 0.2; else command sleep "$@"; fi; }}
pkill() {{
    if [ "$1" = -TERM ]; then
        for pid in $(pgrep -x "$3"); do kill -TERM "$pid"; done
    fi
}}
""" + watch)
        self.executable(self.root / "bin/pgrep", """#!/usr/bin/env python3
import os
import re
import sys
from pathlib import Path
found = False
for record in Path(os.environ["PHONE_RUN"]).glob("xi_*.pid"):
    try:
        pid = record.read_text().strip()
        if (re.fullmatch(sys.argv[2], record.stem.split("-")[0])
                and Path(f"/proc/{pid}/stat").read_text().split(") ", 1)[1][0] != "Z"):
            print(pid)
            found = True
    except OSError:
        pass
if sys.argv[2] == "xi_map" and Path(os.environ["PHONE_RUN"]).parents[1].joinpath("extra-map").exists():
    print(99999)
    found = True
sys.exit(not found)
""")
        for name in ("xi_connect", "xi_world", "xi_search", "xi_profile", "xi_map"):
            self.executable(self.root / "srv" / name, PEER)
        (self.lib / "xifo_coop.py").write_text('print(\'{"ok":true}\')\n')
        (self.lib / "xifo_autosave.py").touch()
        startup = shell.split("mkdir -p log/alliance-record\n", 1)[1].split("\n# still running", 1)[0]
        supervisor = shell.split("\nsupervise() {", 1)[1].split('\nif [ "$bg"', 1)[0]
        self.executable(self.root / "supervisor", f"""#!/bin/bash
set -uo pipefail
. {self.lib}/common.sh
cd "$XIFO_SRV"
zone_addr="$1"
{startup}
supervise() {{{supervisor}
supervise
""")
        self.process = None

    @staticmethod
    def executable(path, body):
        path.write_text(body)
        path.chmod(0o755)

    def install_bridge(self, script=None):
        return subprocess.run(["bash", "-ec", 'LIB_DIR=$1; die() { echo "$*" >&2; exit 1; };\n'
                               + (script or self.install), "test", self.lib], capture_output=True, timeout=5)

    def start(self, address="127.0.0.1", ports="54230", helper=True):
        if helper:
            result = self.install_bridge()
            if result.returncode:
                raise AssertionError(result.stderr)
            bridge = self.lib / "xifo_pause.py"
            bridge.write_text(bridge.read_text().replace("/root/xifo-state", str(self.state)))
        (self.root / "ports").write_text(ports + "\n")
        with (self.root / "supervisor.log").open("w") as log:
            self.process = subprocess.Popen([self.root / "supervisor", address], stdout=log, stderr=log)
        until(lambda: (self.root / "xi_map.env").exists())

    def command(self, *args):
        return subprocess.run([self.ctl, *args], capture_output=True, timeout=8)

    def stop(self):
        return subprocess.run([self.root / "xifo-halt"], capture_output=True, timeout=10)

    def ready(self):
        return subprocess.run(["bash", "-c", '. "$1"; maps_ready', "test", self.lib / "common.sh"],
                              capture_output=True, timeout=5).returncode == 0

    def close(self):
        if self.process is not None:
            (self.run / "stop").touch()
            try:
                self.process.wait(timeout=4)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
        for record in self.run.glob("xi_*.pid"):
            with contextlib.suppress(ProcessLookupError):
                os.kill(int(record.read_text()), signal.SIGTERM)

    @contextlib.contextmanager
    def connect(self):
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen()
            listener.settimeout(7)
            result = self.command("pause-bridge", str(listener.getsockname()[1]), KEY, KEY, "Player123")
            if result.returncode:
                raise AssertionError(result.stderr)
            peer, _ = listener.accept()
            with peer, peer.makefile("rb") as wire:
                peer.settimeout(7)
                if wire.readline() != (KEY + "\n").encode():
                    raise AssertionError("Wrong bridge key")
                peer.sendall((KEY + "\n").encode())
                yield peer, wire

    def wait_dispatch(self):
        until(lambda: (self.state / "pause-dispatch.ctl").is_socket())

    def dispatcher_pid(self):
        with socket.socket(socket.AF_UNIX) as control:
            try:
                control.connect(str(self.state / "pause-dispatch.ctl"))
            except (ConnectionRefusedError, FileNotFoundError):
                return None
            return struct.unpack("3i", control.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))[0]

    def seen(self, command):
        wire = self.root / "wire"
        return wire.exists() and command in wire.read_bytes().splitlines()


@unittest.skipUnless(sys.platform.startswith("linux"), "Linux phone tools fixture")
class PauseTools(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="xifo-p-")
        self.addCleanup(temporary.cleanup)
        self.phone = Phone(temporary.name)
        self.addCleanup(self.phone.close)

    def test_install_and_hash(self):
        phone = self.phone
        self.assertEqual(xifoserver.TOOLS, 3502)
        self.assertNotIn("xifo_pause.py", xifoserver.phone_setup(edited=False))
        self.assertEqual(phone.install_bridge().returncode, 0)
        path = phone.lib / "xifo_pause.py"
        expected = (HERE.parent / path.name).read_text()
        self.assertEqual(path.read_text(), expected)
        self.assertNotEqual(phone.install_bridge(phone.install.replace("Bridge one game", "Damaged bridge")).returncode, 0)
        self.assertEqual(path.read_text(), expected)

    def test_old_server_starts_and_readiness_is_separate(self):
        phone = self.phone
        (phone.root / "old").touch()
        phone.start()
        phone.wait_dispatch()
        self.assertTrue(phone.ready())
        with phone.connect() as (_, wire):
            self.assertEqual(wire.readline(), b"UNSUPPORTED\n")

    def test_missing_helper(self):
        phone = self.phone
        phone.start(helper=False)
        self.assertEqual((phone.root / "xi_map.env").read_text(), "\n\n")
        self.assertNotEqual(phone.command("pause-bridge", "1", KEY, KEY, "Player123").returncode, 0)

    def test_admission_topology_guards(self):
        phone = self.phone
        (phone.root / "loading").touch()
        phone.start()
        phone.wait_dispatch()
        gate = str(phone.state / "pause-admission.lock")
        for name in ("xi_connect", "xi_world", "xi_map"):
            self.assertEqual((phone.root / (name + ".env")).read_text().splitlines()[0], gate)
        self.assertEqual((phone.root / "xi_profile.env").read_text(), "\n\n")
        pid = (phone.run / "xi_map-54230.pid").read_text().strip()
        path = phone.state / f"pause-{pid}.ctl"
        self.assertEqual((phone.root / "xi_map.env").read_text().splitlines()[1], str(path))
        until(path.is_socket)
        self.assertFalse(phone.ready(), "a control socket does not make a loading map ready")
        path.chmod(0o660)
        with phone.connect() as (_, wire):
            self.assertEqual(wire.readline(), b"UNSUPPORTED\n")
        path.chmod(0o600)
        original = path.with_suffix(".saved")
        path.rename(original)
        with socket.socket(socket.AF_UNIX) as foreign:
            foreign.bind(str(path))
            path.chmod(0o600)
            foreign.listen()
            with phone.connect() as (_, wire):
                self.assertEqual(wire.readline(), b"UNSUPPORTED\n")
        original.replace(path)
        for flag in ("no-lobby", "extra-map"):
            setting = phone.root / flag
            setting.touch()
            with phone.connect() as (_, wire):
                self.assertEqual(wire.readline(), b"UNSUPPORTED\n")
            setting.unlink()
        for state in ('{"hosting":true}', '{broken'):
            (phone.state / "coop.json").write_text(state)
            with phone.connect() as (_, wire):
                self.assertEqual(wire.readline(), b"UNSUPPORTED\n")
        (phone.state / "coop.json").unlink()
        phone.ip.write_text("192.0.2.1\n")
        with phone.connect() as (_, wire):
            self.assertEqual(wire.readline(), b"UNSUPPORTED\n")

    def test_dispatcher_crash_recovers_under_the_same_supervisor(self):
        phone = self.phone
        phone.start()
        phone.wait_dispatch()
        pid = phone.dispatcher_pid()
        with phone.connect() as (peer, wire):
            self.assertEqual(wire.readline(), b"XIFO_SOLO_LEASE_1\n")
            self.assertEqual(wire.readline(), b"ELIGIBLE\n")
            peer.sendall(b"PAUSE\n")
            self.assertEqual(wire.readline(), b"PAUSED\n")
            os.kill(pid, signal.SIGKILL)
            self.assertEqual(wire.readline(), b"")
        until(lambda: phone.seen(b"EOF"))
        until(lambda: phone.dispatcher_pid() not in (None, pid))
        self.assertIsNone(phone.process.poll())
        with phone.connect() as (_, wire):
            self.assertEqual(wire.readline(), b"XIFO_SOLO_LEASE_1\n")
            self.assertEqual(wire.readline(), b"ELIGIBLE\n")
        (phone.run / "owner").write_text("different-owner\n")
        until(lambda: not (phone.state / "pause-dispatch.ctl").exists())
        self.assertNotEqual(phone.command("pause-bridge", "1", KEY, KEY, "Player123").returncode, 0)

    def test_nonloopback_start(self):
        self.assert_start_without_pause(address="192.0.2.1")

    def test_hosting_start(self):
        (self.phone.state / "coop.json").write_text('{"hosting":true}')
        self.assert_start_without_pause()

    def test_multimap_start(self):
        self.assert_start_without_pause(ports="54230\n54231")

    def assert_start_without_pause(self, **options):
        phone = self.phone
        phone.start(**options)
        self.assertEqual((phone.root / "xi_map.env").read_text(), "\n\n")
        self.assertEqual((phone.root / "xi_connect.env").read_text(), "\n\n")
        self.assertNotEqual(phone.command("pause-bridge", "1", KEY, KEY, "Player123").returncode, 0)

    def test_refusal_disconnect_resume_and_stop(self):
        phone = self.phone
        phone.start()
        phone.wait_dispatch()
        with phone.connect() as (peer, wire):
            self.assertEqual(wire.readline(), b"XIFO_SOLO_LEASE_1\n")
            self.assertEqual(wire.readline(), b"ELIGIBLE\n")
            (phone.root / "second-human").touch()
            peer.sendall(b"PAUSE\n")
            self.assertEqual(wire.readline(), b"REFUSED\n")
            self.assertEqual(wire.readline(), b"INELIGIBLE\n")
            (phone.root / "second-human").unlink()
            self.assertEqual(wire.readline(), b"ELIGIBLE\n")
            (phone.root / "checkpoint").touch()
            peer.sendall(b"PAUSE\n")
            until(lambda: (phone.root / "wire").read_bytes().count(b"PAUSE Player123\n") == 2)
        until(lambda: phone.seen(b"EOF"))
        (phone.root / "checkpoint").unlink()
        with (phone.state / "pause-admission.lock").open("a") as gate:
            fcntl.flock(gate, fcntl.LOCK_EX)
            self.assertIn(b"Resume the game", phone.command("ip", "192.0.2.1").stdout)
        with phone.connect() as (peer, wire):
            self.assertEqual(wire.readline(), b"XIFO_SOLO_LEASE_1\n")
            self.assertEqual(wire.readline(), b"ELIGIBLE\n")
            peer.sendall(b"PAUSE\n")
            self.assertEqual(wire.readline(), b"PAUSED\n")
            for cmd in (("ip", "192.0.2.1"), ("coop", "set", "hosting=on")):
                self.assertIn(b"Resume the game", phone.command(*cmd).stdout)
            peer.sendall(b"RESUME\n")
            self.assertEqual(wire.readline(), b"RUNNING\n")
            self.assertEqual(phone.command("ip", "127.0.0.1").returncode, 0)
            self.assertEqual(phone.command("coop", "set", "hosting=off").returncode, 0)
            peer.sendall(b"PAUSE\n")
            self.assertEqual(wire.readline(), b"PAUSED\n")
            self.assertEqual(phone.stop().returncode, 0)
            self.assertEqual(wire.readline(), b"")
            self.assertFalse((phone.state / "pause-dispatch.ctl").exists())
            self.assertEqual(phone.command("ip", "127.0.0.1").returncode, 0)


if __name__ == "__main__":
    unittest.main()
