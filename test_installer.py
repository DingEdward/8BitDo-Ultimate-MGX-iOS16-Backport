import contextlib
import importlib.util
import io
from pathlib import Path
import plistlib
import subprocess
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location(
    "mgx_install", Path(__file__).resolve().parents[1] / "mgx-install.py"
)
mgx = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mgx)


def fixture_index():
    # Synthetic shape only; no Apple database contents.
    devices = [{"Identifier": f"Fixture.{i}", "Personalities": []}
               for i in range(63)]
    devices.insert(21, {
        "Identifier": mgx.MGX,
        "IOPropertyMatch": {"VendorID": 11720, "ProductID": 8203, "VersionNumber": 1},
        "CompatibilityVersion": "10.1.36",
        "Personalities": [mgx.BACK, mgx.FRONT],
    })
    return plistlib.dumps({
        "CFBundleIdentifier": "com.apple.GameController.DB.HIDGameControllerMappings.Custom",
        "CFBundleVersion": "11.1.1",
        "Devices": devices,
    }, fmt=plistlib.FMT_BINARY)


class Tests(unittest.TestCase):
    def test_generate_and_inspect_synthetic_profiles(self):
        def personality(factory):
            elements, fields, physical = [], [], []
            def add(slot, label, directions):
                key = ("template" if factory else "mgx") + str(len(elements))
                elements.append({"Identifier": key, "Predicate":
                                 "UsageType == %d AND UsageTypeIndex == %d" % slot})
                control = {"LocalizedNameKey": label}
                for direction in directions:
                    control[direction + "ValueSource"] = len(fields)
                    fields.append({"ExtendedIndex": len(fields), "SourceExpression": {
                        "Type": "InputElementValue", "ElementIdentifier": key, "ScaleType": "Logical"}})
                physical.append(control)
            for i in (0, 1, 3, 4, 6, 7, 10, 11, 12, 13, 14):
                slot = (1-i) if factory and i < 2 else i
                add((1, slot), "button%d" % i, [""])
            for i, side in enumerate(("LEFT", "RIGHT")):
                add((2, 2*i), side+"_THUMBSTICK", ["Left", "Right"])
                add((2, 2*i+1), side+"_THUMBSTICK", ["Up", "Down"])
                add((2, i+4), side+"_TRIGGER", [""])
            add((3, 0), "DPAD", ["Left", "Right", "Up", "Down"])
            return plistlib.dumps({
                "CompatibilityVersion": "10.1.32" if factory else "10.1.36",
                "Model": {"ProductCategory": "Generic HID" if factory else "HID",
                          "ProductName": "Synthetic",
                          "Driver": {"Elements": elements, "Input": {"GamepadEventFields": fields}},
                          "PhysicalInput": {"Elements": physical}}
            }, fmt=plistlib.FMT_BINARY)
        template, default = personality(True), personality(False)
        candidate = mgx.make_profile(template, default, False)
        rules, fields, _ = mgx.layout(mgx.load(candidate))
        self.assertEqual(rules[fields[0]], (1, 0))
        self.assertEqual(rules[fields[1]], (1, 1))
        expressions = mgx.events(mgx.load(candidate)).values()
        self.assertEqual(sum(x["SourceExpression"]["Type"] == "Interpolate"
                             for x in expressions), 8)
        old = fixture_index()
        gcf = plistlib.dumps({"CFBundleVersion": "10.6.3"})
        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(mgx, "STATE", Path(tmp)), \
             patch.object(mgx, "HASH", mgx.sha(old)), \
             patch.object(mgx, "PROFILE_HASH", mgx.sha(candidate)), \
             contextlib.redirect_stdout(io.StringIO()):
            snapshot = b"\n::MGX-PERSIST-7ba82319::\n".join(
                [old, gcf, template, default, b"", b"", b""])
            state, files = mgx.inspect_snapshot(snapshot, "check")
            self.assertEqual(state, "original")
            self.assertEqual(files[2], candidate)

    def test_all_stick_codes(self):
        low = mgx.direction("axis", True)
        high = mgx.direction("axis", False)
        for raw in range(256):
            a, b = mgx.simulate(low, raw), mgx.simulate(high, raw)
            self.assertTrue(0 <= a <= 1 and 0 <= b <= 1)
            self.assertEqual(a * b, 0)
            self.assertAlmostEqual(b - a, max(0, raw - 128)/127 - max(0, 127 - raw)/127)
        self.assertEqual(mgx.simulate(low, 127), 0)
        self.assertEqual(mgx.simulate(high, 128), 0)
        self.assertEqual(mgx.simulate(low, 0), 1)
        self.assertEqual(mgx.simulate(high, 255), 1)

    def test_index_changes_only_mgx(self):
        old = fixture_index()
        with patch.object(mgx, "HASH", mgx.sha(old)):
            new = mgx.index(old)
        original, updated = mgx.load(old), mgx.load(new)
        self.assertEqual(updated["Devices"][21]["Personalities"], [mgx.LOCAL])
        self.assertEqual(updated["Devices"][21]["CompatibilityVersion"], "10.1.32")
        updated["Devices"][21] = original["Devices"][21]
        self.assertEqual(updated, original)

    def test_unknown_index_rejected(self):
        with self.assertRaisesRegex(ValueError, "Index differs"):
            mgx.index(fixture_index())

    def test_fresh_install_without_trial_files(self):
        index = fixture_index()
        gcf = plistlib.dumps({"CFBundleVersion": "10.6.3"})
        profile = plistlib.dumps({"synthetic": "test"})
        snapshot = b"\n::MGX-PERSIST-7ba82319::\n".join(
            [index, gcf, b"stock", b"default", b"", b"", b""]
        )
        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(mgx, "STATE", Path(tmp)), \
             patch.object(mgx, "HASH", mgx.sha(index)), \
             patch.object(mgx, "PROFILE_HASH", mgx.sha(profile)), \
             patch.object(mgx, "make_profile", return_value=profile), \
             contextlib.redirect_stdout(io.StringIO()):
            state, data = mgx.inspect_snapshot(snapshot, "check")
            self.assertEqual(state, "original")
            self.assertEqual(data[2], profile)
            self.assertEqual(list(Path(tmp).iterdir()), [])
            self.assertEqual(mgx.inspect_snapshot(snapshot, "install")[0], "original")
            with patch.object(mgx, "PROFILE_HASH", "0"*64):
                with self.assertRaisesRegex(ValueError, "Profile hash differs"):
                    mgx.inspect_snapshot(snapshot, "install")

    def test_shell_syntax_and_transfer_structure(self):
        for action in ("install", "uninstall"):
            transfer = mgx.remote_body(action, b"old", b"new", b"profile", force=True)
            body, packet, _, tag = transfer
            self.assertTrue(packet.endswith(tag.encode() + b"\n"))
            subprocess.run(["sh", "-n"], input=body.encode(), check=True)
            for command in mgx.commands(transfer):
                subprocess.run(["sh", "-n"], input=command.encode(), check=True)

    def test_rejected_destinations(self):
        for value in ("", "-option", "name@-option", "unexpected argument",
                      "two@@hosts", "a/b", "x;y", "x\ny"):
            self.assertFalse(mgx.valid_host(value), value)
        for value in ("tablet", "mobile@tablet.local", "mobile@2001:db8::1"):
            self.assertTrue(mgx.valid_host(value), value)

    def test_ssh_policy_for_every_step(self):
        with patch.object(mgx, "HOST", "mobile@tablet.invalid"):
            for tty in (True, False):
                args = mgx.ssh_argv("true", tty=tty)
                for arg in ("StrictHostKeyChecking=yes", "-a", "-x",
                            "ClearAllForwardings=yes", "ControlPath=none",
                            "PermitLocalCommand=no", "UpdateHostKeys=no"):
                    self.assertIn(arg, args)
                self.assertEqual(args[-3:], ["--", "mobile@tablet.invalid", "true"])

    def test_partial_states_cannot_pass_check(self):
        for state in ("partial", "missing-profile"):
            with patch("sys.argv", ["mgx-install.py", "--host", "tablet", "check"]), \
                 patch.object(mgx, "read", return_value=(state, None)), \
                 patch.object(mgx, "transfer_run") as transfer, \
                 contextlib.redirect_stdout(io.StringIO()) as out:
                with self.assertRaisesRegex(ValueError, "Incomplete installation"):
                    mgx.run()
                self.assertNotIn("CHECK PASSED", out.getvalue())
                transfer.assert_not_called()

    def test_missing_device_backup(self):
        old = fixture_index()
        candidate = plistlib.dumps({"data": "synthetic"})
        gcf = plistlib.dumps({"CFBundleVersion": "10.6.3"})
        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(mgx, "STATE", Path(tmp)), \
             patch.object(mgx, "HASH", mgx.sha(old)), \
             patch.object(mgx, "PROFILE_HASH", mgx.sha(candidate)), \
             patch.object(mgx, "make_profile", return_value=candidate), \
             contextlib.redirect_stdout(io.StringIO()):
            (Path(tmp) / "original.plist").write_bytes(old)
            data = b"\n::MGX-PERSIST-7ba82319::\n".join(
                [mgx.index(old), gcf, b"s", b"d", candidate, b"", b""])
            with self.assertRaisesRegex(ValueError, "On-device backup missing"):
                mgx.inspect_snapshot(data, "check")
            self.assertEqual(mgx.inspect_snapshot(data, "uninstall")[0], "installed")

    def test_recovery_permissions_and_conflicts(self):
        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(mgx, "STATE", Path(tmp)/"state"), \
             contextlib.redirect_stdout(io.StringIO()):
            mgx.save_recovery(b"old", b"new", b"profile")
            self.assertEqual(mgx.STATE.stat().st_mode & 0o077, 0)
            for file in mgx.STATE.iterdir():
                self.assertEqual(file.stat().st_mode & 0o077, 0)
            with self.assertRaisesRegex(ValueError, "No overwrite"):
                mgx.save_recovery(b"changed", b"new", b"profile")
            self.assertEqual((mgx.STATE/"original.plist").read_bytes(), b"old")
            mgx.STATE.chmod(0o755)
            with self.assertRaisesRegex(ValueError, "must be private"):
                mgx.save_recovery(b"old", b"new", b"profile")


class LocalTransactionTests(unittest.TestCase):
    """Exercise file operations in a temporary directory, with no SSH or sudo."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.bundle = self.root / "fixture"
        self.target = self.bundle / mgx.LOCAL
        self.target.parent.mkdir(parents=True)
        self.index = self.bundle / "Info.plist"
        self.backup = self.root / "original"
        self.index.write_bytes(b"original")

    def transaction(self, action, *, corrupt=False, fail_refresh=False):
        with patch.object(mgx, "ROOT", str(self.root)), \
             patch.object(mgx, "BUNDLE", str(self.bundle)), \
             patch.object(mgx, "BACKUP", str(self.backup)):
            body, packet, _, _ = mgx.remote_body(
                action, b"original", b"updated", b"profile")
        # Replace all device-specific process operations with stubs.
        body = body.replace(mgx.PID_LOOKUP, 'gc_pid() { echo idle; }\n')
        body = body.replace('[ "$(id -u)" = 0 ]', 'true')
        body = body[:body.index("gone() {")] + body[body.index("# A previous timed trial"):]
        start = body.index("refresh_helper() {")
        stop = body.index("rollback_install() {")
        body = body[:start] + "refresh_helper() { return %s; }\n" % int(fail_refresh) + body[stop:]
        for forbidden in ("/private/var", "kill -", "sudo sh", "ps -A"):
            self.assertNotIn(forbidden, body)
        if corrupt:
            lines = packet.splitlines(keepends=True)
            lines[2] = b"A" + lines[2][1:]
            packet = b"".join(lines)
        return subprocess.run(["sh", "-c", body], cwd=self.root,
                              input=packet, capture_output=True, timeout=10)

    def assert_original(self):
        self.assertEqual(self.index.read_bytes(), b"original")
        self.assertFalse(self.backup.exists())
        self.assertFalse(self.target.exists())

    def test_round_trip(self):
        result = self.transaction("install")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.index.read_bytes(), b"updated")
        self.assertEqual(self.target.read_bytes(), b"profile")
        self.assertEqual(self.backup.read_bytes(), b"original")
        result = self.transaction("uninstall")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assert_original()

    def test_same_size_transfer_change_stops_before_writes(self):
        result = self.transaction("install", corrupt=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"Transfer digest mismatch", result.stderr)
        self.assert_original()

    def test_failed_refresh_rolls_back(self):
        result = self.transaction("install", fail_refresh=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"Rolling back", result.stderr)
        self.assert_original()

    def test_changed_index_is_preserved(self):
        self.index.write_bytes(b"external change")
        result = self.transaction("install")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"Index changed", result.stderr)
        self.assertEqual(self.index.read_bytes(), b"external change")
        self.assertFalse(self.target.exists())

    def test_existing_symlink_is_preserved(self):
        self.target.symlink_to(self.index)
        result = self.transaction("install")
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue(self.target.is_symlink())
        self.assertEqual(self.index.read_bytes(), b"original")


if __name__ == "__main__":
    unittest.main()
