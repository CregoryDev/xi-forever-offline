"""Synthetic Winsock results only. No process queries or actual sockets."""
from pathlib import Path
import socket
import sys
import unittest
from unittest.mock import MagicMock, Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import launcher_ports as ports


class MapBind(unittest.TestCase):
    def setUp(self):
        self.find = Mock(return_value=[])
        self.excluded = Mock(return_value=[])
        self.socket = Mock()
        self.socket.return_value = self.probe = MagicMock()
        self.bind = self.probe.__enter__.return_value.bind
        for target in (patch.object(socket, "socket", self.socket),
                       patch.object(ports, "snapshot_finder", return_value=self.find),
                       patch.object(ports, "snapshot_excluded", return_value=self.excluded),
                       patch.object(ports, "IS_WINDOWS", True),
                       patch.object(ports, "server_ports", return_value=ports.DEFAULT_PORTS)):
            target.start()
            self.addCleanup(target.stop)

    def test_denial_retry_releases_socket_and_rechecks(self):
        self.bind.side_effect = [OSError(10013, "denied"), None]
        ask, log = Mock(return_value="retry"), Mock()
        self.assertTrue(ports.wait_until_free(ask=ask, log=log))
        self.assertIn("10013", ask.call_args.args[0])
        self.assertIn("UDP 54230", log.call_args.args[0])
        self.bind.assert_called_with(("0.0.0.0", 54230))
        self.assertEqual(self.probe.__exit__.call_count, 2)
        self.assertEqual(self.socket.call_count, 2)

    def test_occupied_custom_map_port_stop(self):
        self.bind.side_effect = OSError(10048, "in use")
        with patch.object(ports, "server_ports", return_value={"xi_map": [("UDP", 54321, "map")]}):
            ask = Mock(return_value="stop")
            self.assertFalse(ports.wait_until_free(ask=ask, log=Mock()))
            self.assertIn("10048", ask.call_args.args[0])
            self.bind.assert_called_once_with(("0.0.0.0", 54321))

    def test_no_probe_for_standins_exclusions_or_other_servers(self):
        ports.check_ports(find=self.find)
        ports.check_ports(servers=["xi_connect"])
        self.excluded.return_value = [(54230, 54231)]
        self.assertTrue(ports.check_ports(servers=["xi_map"])[0]["reserved"])
        self.socket.assert_not_called()

    def test_unknown_error_does_not_block_play(self):
        self.bind.side_effect = OSError(1234, "other")
        self.assertEqual(ports.check_ports(), [])
        self.probe.__exit__.assert_called_once()

    def test_failure_after_check_still_names_port(self):
        hint = ports.box_hint("xi_map stopped unexpectedly. bind: forbidden by its access permissions", find=self.find)
        self.assertIn("UDP 54230", hint)
        self.assertIn("forwarding", hint)


if __name__ == "__main__":
    unittest.main()
