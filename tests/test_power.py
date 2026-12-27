"""All process launches are mocked. Never send power requests to the test host."""

import subprocess
import unittest
from contextlib import nullcontext
from unittest.mock import patch

from oryon import core, power


class PowerTests(unittest.TestCase):
    def setUp(self):
        self.run = self.enterContext(patch.object(power.subprocess, "run"))
        self.login = self.enterContext(patch.object(power, "login", return_value=[]))
        self.names = self.enterContext(
            patch.object(core, "names", return_value=["game"])
        )
        self.lock = self.enterContext(
            patch.object(core, "server_lock", return_value=nullcontext())
        )
        self.state = self.enterContext(
            patch.object(core, "state", return_value="Running")
        )
        self.stop = self.enterContext(patch.object(core, "stop_wait"))

    def test_action_allowlist(self):
        with self.assertRaises(ValueError):
            power.request("halt", [])
        self.run.assert_not_called()

    def test_authorization_and_order(self):
        events = []
        self.run.side_effect = lambda args, **kw: events.append(tuple(args))
        self.stop.side_effect = lambda n: events.append(n)
        self.state.side_effect = ["Running", "Stopped"]
        power._execute("reboot", ["game"], True)
        cmd = (*power.BUS, "RebootWithFlags", "t", "1")
        self.assertEqual(
            events,
            [
                ("/usr/bin/sudo", "--", "/usr/bin/true"),
                ("/usr/bin/sudo", "-n", "-l", "--", *cmd),
                "game",
                ("/usr/bin/sudo", "-n", "--", *cmd),
            ],
        )
        self.assertEqual(self.login.call_count, 4)

    def test_another_account(self):
        with patch.object(power.os, "getuid", create=True, return_value=1000):
            self.login.side_effect = [[], [["1", 1000, "owner"], ["3", 1002, "guest"]]]
            with self.assertRaisesRegex(RuntimeError, "guest"):
                power._execute("reboot", ["game"], True)
        self.stop.assert_not_called()

    def test_denied_or_cancelled(self):
        for before in ([], [None]):
            self.run.side_effect = [*before, subprocess.CalledProcessError(1, "sudo")]
            with self.assertRaises(subprocess.CalledProcessError):
                power._execute("poweroff", ["game"], True)
        self.stop.assert_not_called()
        self.lock.assert_not_called()

    def test_busy_or_changed(self):
        for state in ("Starting", "Stopping", "Unavailable", "Stopped"):
            self.state.return_value = state
            with self.assertRaises((RuntimeError, ValueError)):
                power._execute("poweroff", ["game"], True)
        self.stop.assert_not_called()

    def test_inhibitor(self):
        self.login.return_value = [
            ["sleep:shutdown", "Editor", "Save changes", "block", 1000, 10]
        ]
        with self.assertRaisesRegex(RuntimeError, "Editor"):
            power._execute("reboot", ["game"], True)
        self.stop.assert_not_called()
        self.assertEqual(self.run.call_count, 2)

    def test_failed_save_cancels_power(self):
        self.stop.side_effect = RuntimeError("timeout")
        with self.assertRaisesRegex(RuntimeError, "timeout"):
            power._execute("poweroff", ["game"], True)
        self.assertEqual(self.run.call_count, 2)

    def test_normal_session(self):
        self.state.return_value = "Stopped"
        self.login.side_effect = ["yes", [], []]
        power.request("poweroff", [])
        self.run.assert_called_once_with(
            power.command("poweroff"), check=True, timeout=30
        )

    def test_missing_agent(self):
        self.login.side_effect = subprocess.CalledProcessError(1, "busctl")
        self.run.return_value.returncode = 1
        with self.assertRaises(RuntimeError):
            power.request("reboot", [])
        args = self.run.call_args.args[0]
        self.assertEqual(args[0], "/usr/bin/foot")
        self.assertEqual(
            args[-4:], ["/usr/local/bin/oryon", "power-session", "reboot", "--"]
        )
        self.stop.assert_not_called()
