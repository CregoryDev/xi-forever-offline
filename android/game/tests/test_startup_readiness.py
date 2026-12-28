"""Exercise the packaged readiness checks without running any real services."""
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import xifoserver  # noqa: E402

NAMES = "xi_connect xi_search xi_profile xi_world xi_map".split()


class Readiness(unittest.TestCase):
    def test_start(self):
        script = xifoserver.phone_setup()
        upstream = xifoserver.phone_setup(edited=False)
        self.assertIn("XIFO_STARTED still loading", upstream)
        self.assertNotIn("XIFO_STARTED still loading", script)
        self.assertGreaterEqual(xifoserver.TOOLS, 2503)
        for var in ("missing", "procs"):
            self.assertEqual(re.search(var + r'=""\s+for s in (.+?); do', script)[1].split(), NAMES)
        begin = script.index("missing_services() {")
        check = script[begin:script.index("\ndb_lock ", begin)]
        self.assertIn('dead=$(missing_services)\nif [ -n "$dead" ]; then', script)
        # Return as soon as the pre-existing-world branch is finished.
        shell = r"""
set -uo pipefail
bg=1
addr=fixture
pgrep() { [[ " $alive " == *" $2 "* ]]; }
db_running() { [[ "$db" == 1 ]]; }
existing() {
""" + check + r"""
    echo fresh
}
while IFS=: read -r db alive; do
    out=$(existing)
    status=$?
    printf '%s:%s:%s\n' "$status" "$out" "$(missing_services)"
done
"""
        # Declare the probe in the parent shell too. existing runs in a subshell.
        shell = check.split("\nif pgrep -x xi_map")[0] + "\n" + shell
        states = [([n for j, n in enumerate(NAMES) if i & (1 << j)], i >> 5) for i in range(64)]
        lines = "".join(f"{db}:{' '.join(up)}\n" for up, db in states)
        result = subprocess.run(["bash", "-c", shell], input=lines.encode(), capture_output=True, check=True)
        output = result.stdout.decode().splitlines()
        self.assertEqual(len(output), 64)
        for line, (up, db) in zip(output, states):
            status, rest = line.split(":", 1)
            message, dead = rest.rsplit(":", 1)
            missing = [n for n in NAMES if n not in up] + ([] if db else ["database"])
            self.assertEqual(dead.split(), missing)
            if "xi_map" not in up:
                self.assertEqual(message, "fresh")
            elif missing:
                self.assertTrue(message.startswith("XIFO_FAILED") and status == "1")
            else:
                self.assertTrue(message.startswith("XIFO_STARTED") and status == "0")

    def test_status(self):
        try:
            from lupa.luajit21 import LuaRuntime
        except ImportError:
            self.skipTest("Install lupa for the embedded LuaJIT status matrix")
        ctl = xifoserver.phone_setup().split("<<'XIFOCTL_LUA_EOF'\n")[1].split("\nXIFOCTL_LUA_EOF")[0]
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            defaults = root / "settings/default"
            defaults.mkdir(parents=True)
            for name in ["main", "login"]:
                (defaults / (name + ".lua")).write_text("xi = { settings = { " + name + " = {} } }\n")
            (root / "xi_map").touch()
            for i in range(64):
                procs = {n: bool(i & (1 << j)) for j, n in enumerate(NAMES)}
                lua = LuaRuntime()
                lua.globals().arg = lua.table_from([root.as_posix(), "status"])
                lua.globals().env = lua.table_from({
                    "XIFO_PROCS": " ".join(f"{k}={int(v)}" for k, v in procs.items()), "XIFO_DB": str(i >> 5)})
                lua.execute("os.getenv=function(k) return env[k] end; io.write=function(s) seen=s end; "
                            "os.exit=function() error(seen) end")
                lua.execute(ctl)
                data = json.loads(lua.globals().seen)
                expected = "running" if i == 63 else "partial" if any(procs.values()) else "stopped"
                self.assertEqual((data["state"], data["procs"], data["db"]), (expected, procs, bool(i >> 5)))


if __name__ == "__main__":
    unittest.main()
