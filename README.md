# 8BitDo Ultimate MGX on iPadOS 16.5

An unofficial compatibility fix for an 8BitDo Ultimate MGX that connects over Bluetooth but does not appear in controller-aware apps. It also corrects the analog sticks resting at the top left.

**AI-generated code.** I used ChatGPT to write the installer and its offline tests.

**Experimental.** The original fix worked on a jailbroken iPad mini 6 running iPadOS 16.5. Buttons and both analog sticks responded, and the profile was installed persistently. The public installer adds a configurable SSH destination, independent profile generation and additional checks. It has passed offline tests. It still needs an end-to-end test on hardware.

## Compatibility

| Component | Original test |
| --- | --- |
| Controller | 8BitDo Ultimate MGX, firmware 1.3.20 |
| Bluetooth HID VID / PID | `2DC8:200B` |
| GameControllerFoundation | 10.6.3 |
| Controller database | 11.1.1 |
| Database asset | `7ba82319c20b7eaae476f952f2b0fbb78232ca76` |

Other OS versions, devices, firmware versions and controller modes are untested. The script checks the specific framework and database files. It cannot verify your OS release, controller firmware, live input, or which profile an app has cached.

## Before you start

Installing or uninstalling uses **sudo on the device** to change a system-managed controller database. A failed or interrupted change could affect controller support. Keep an independent backup and a way to recover access. If your controller already works, there is no need to reinstall.

- Use your own already-jailbroken device with a trusted SSH server. A stock device cannot use this installer. Keep SSH off the public internet.
- Run the script as a regular user on a trusted Linux computer with Python 3 and OpenSSH. The original workflow used Linux. No Python packages are required.
- Use an SSH destination you control. Confirm the device's host-key fingerprint independently and establish a trusted SSH connection before using this tool. The script requires a known host key and disables agent, X11 and port forwarding. It still uses your local SSH configuration, including any configured proxies.
- The SSH user needs access to the controller files and interactive `sudo` for changes. The device needs standard shell tools, including `ps`, `base64`, and one of `sha256sum`, `shasum` or `openssl` to verify the transfer before writing. The read-only check does not test sudo or tool availability.
- Keep the device awake on a stable connection. Avoid running two copies at once or making changes during a system update.

## Check compatibility

In a terminal, open the extracted project directory. Replace `mobile@your-ipad.local` with your verified SSH destination or a trusted SSH config alias. Leave the source files unchanged.

```sh
python3 -I mgx-install.py --host mobile@your-ipad.local status
python3 -I mgx-install.py --host mobile@your-ipad.local check
```

Both commands read the controller files over SSH. Neither changes the controller database. `status` reports the on-disk state. `check` also verifies the profile mapping and the selected profile's SHA-256 against the original test.

For a new install, continue only if you see **ORIGINAL** and **CHECK PASSED**. If you see **INSTALLED**, test the controller before considering any change. For any mismatch or incomplete state, keep the backups and read the recovery section. Never disable a check to make an installation pass.

## Install and verify

Turn off the MGX and close apps that use it. Run the following from the computer.

```sh
python3 -I mgx-install.py --host mobile@your-ipad.local install
python3 -I mgx-install.py --host mobile@your-ipad.local status
```

SSH and sudo handle authentication. When the status reads **INSTALLED**, reconnect the controller. Check both sticks at rest and at full travel, then test the D-pad, buttons and triggers in a game or controller tester. Support for back buttons and rumble is unverified, and game behavior may vary.

## Remove or recover

Turn the MGX off and close controller-aware apps before removal.

```sh
python3 -I mgx-install.py --host mobile@your-ipad.local uninstall
python3 -I mgx-install.py --host mobile@your-ipad.local status
```

Removal restores the original index, verifies it and removes the added profile. The expected final state is **ORIGINAL**. Local recovery files stay under `~/.local/state/mgx-install/`. The original index backup on the device is kept during installation and removed after successful restoration.

- **Connection lost or partial installation.** Run `status` first. When the script can verify the original index and identifies an incomplete installation, use `uninstall` to restore the original state. Preserve backups if verification fails.
- **Controller helper still active.** The installer normally requests a graceful exit of `GameControllerConfigService`. If an install rolls back for this reason, verify the state and check compatibility again. An optional `--force-helper` flag on install or uninstall permits a forced stop of the rechecked helper process if it does not exit within five seconds. The original hardware trial used this option. Use it only if you understand the consequences. An uninstall can restore the files even when the helper still has cached settings.
- **Unexpected database or profile.** Stop. An Apple database update can replace the asset. A different plist serializer can also change the bytes. Do not replace a newer index with an older backup.

## How the mapping works

The downloaded database lists the MGX with a `10.1.36` controller personality. The installer reads the factory SN30 Pro template in the older `10.1.32` format and the MGX default profile from the device. It maps 18 HID input slots to 25 gamepad fields. Eight fields describe stick directions. The four axes use logical values from 0 to 255, with 127 and 128 neutral. Each direction scales independently from zero at the center to one at its endpoint.

The script adds `MGX16Local.plist` and changes the MGX record in the downloaded MobileAsset index. It leaves the installed framework and existing profile files in place. The on-disk change needs no launch daemon. There are no Apple database files, firmware or framework binaries in this repository.

## Offline tests and feedback

Use Python 3 on Linux with the standard shell utilities and one of the checksum tools above.

```sh
python3 -I -B -m unittest discover -s tests -v
```

Tests use synthetic data and temporary directories. They do not connect to a device or use sudo. The simulated transactions replace process handling with test stubs.

For issue reports, share the OS version, controller firmware, database version, which controls worked and a redacted error message. Keep device names, addresses, account details, keys, backups, plist files and complete logs private.

This project is independent of Apple and 8BitDo. See [LICENSE](LICENSE) for the MIT license.
