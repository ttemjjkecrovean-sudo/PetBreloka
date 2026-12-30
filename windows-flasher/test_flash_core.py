"""Проверки сборки команды и поиска порта. Устройство не открывается и не шьётся."""
from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path

import flash_core


HERE = Path(__file__).resolve().parent


class FlashCommandTests(unittest.TestCase):
    def test_command_writes_four_parts_at_fixed_addresses(self) -> None:
        cmd = flash_core.build_flash_command(["py", "-3"], "COM5", HERE)
        text = flash_core.format_command(cmd)
        self.assertIn("--chip esp32s3", text)
        self.assertIn("-p COM5", text)
        self.assertIn("-b 460800", text)
        self.assertIn("--before default_reset", text)
        self.assertIn("--after hard_reset", text)
        self.assertIn("write_flash", cmd)
        self.assertIn("--flash_mode", cmd)
        self.assertIn("dio", cmd)
        self.assertIn("80m", cmd)
        self.assertIn("32MB", cmd)
        pairs = list(zip(cmd, cmd[1:]))
        self.assertIn(("0x0", str(HERE / "bootloader.bin")), pairs)
        self.assertIn(("0x8000", str(HERE / "partition-table.bin")), pairs)
        self.assertIn(("0xf000", str(HERE / "ota_data_initial.bin")), pairs)
        self.assertIn(("0x20000", str(HERE / "keypet.bin")), pairs)

    def test_command_never_erases_or_writes_merged_image(self) -> None:
        cmd = flash_core.build_flash_command(["python"], "COM7", HERE)
        joined = " ".join(cmd).lower()
        self.assertNotIn("erase_flash", joined)
        self.assertNotIn("erase-flash", joined)
        self.assertNotIn("keypet-merged", joined)
        self.assertNotIn("merged.bin", joined)
        flash_core.assert_safe_flash_command(cmd)

    def test_unsafe_command_is_rejected(self) -> None:
        with self.assertRaises(RuntimeError):
            flash_core.assert_safe_flash_command(
                ["python", "-m", "esptool", "erase_flash"]
            )
        with self.assertRaises(RuntimeError):
            flash_core.assert_safe_flash_command(
                ["python", "-m", "esptool", "write_flash", "0x0", "keypet-merged.bin"]
            )

    def test_firmware_files_match_manifest(self) -> None:
        self.assertEqual(flash_core.check_firmware(HERE), [])
        manifest = flash_core.load_manifest(HERE)
        names = [item.name for item in manifest.files]
        self.assertEqual(names, [name for _addr, name in flash_core.FLASH_PARTS])
        for item in manifest.files:
            path = HERE / item.name
            self.assertEqual(path.stat().st_size, item.size)
            self.assertEqual(flash_core.sha256_file(path), item.sha256)
        self.assertEqual((HERE / "keypet.bin").stat().st_size, 2320432)
        self.assertEqual(
            flash_core.sha256_file(HERE / "keypet.bin"),
            "3322dfee65ac399417fca2a39386ce67043a053e75b3715e98a1f6e2900f38bd",
        )
        self.assertFalse(hasattr(flash_core, "EXPECTED_SHA256"))

    def test_missing_firmware_is_reported(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            errors = flash_core.check_firmware(Path(tmp))
        self.assertTrue(errors)
        self.assertTrue(any("firmware.json" in err for err in errors))

    def test_dry_run_does_not_need_a_port_open(self) -> None:
        lines: list[str] = []
        code = flash_core.run_flash(
            "COM9",
            directory=HERE,
            python_cmd=["python"],
            log=lines.append,
            dry_run=True,
        )
        self.assertEqual(code, 0)
        self.assertTrue(any("write_flash" in line for line in lines))
        self.assertTrue(any("0x20000" in line and "keypet.bin" in line for line in lines))
        self.assertFalse(any("erase_flash" in line for line in lines))


class PortDetectionTests(unittest.TestCase):
    def test_parse_windows_pnp_prefers_espressif(self) -> None:
        rows = [
            {
                "Name": "Standard Serial over Bluetooth link (COM3)",
                "PNPDeviceID": "BTHENUM\\SOMETHING",
                "Manufacturer": "Microsoft",
            },
            {
                "Name": "USB JTAG/serial debug unit (COM5)",
                "PNPDeviceID": "USB\\VID_303A&PID_1001\\1234",
                "Manufacturer": "Espressif",
            },
            {
                "Name": "Communications Port (COM1)",
                "PNPDeviceID": "ACPI\\PNP0501\\1",
                "Manufacturer": "Microsoft",
            },
        ]
        ports = flash_core.parse_windows_pnp_rows(rows)
        self.assertEqual([p.device for p in ports], ["COM5", "COM1", "COM3"])
        self.assertTrue(ports[0].espressif)
        self.assertEqual(ports[0].vid, 0x303A)
        picked = flash_core.pick_port(ports)
        self.assertIsNotNone(picked)
        assert picked is not None
        self.assertEqual(picked.device, "COM5")

    def test_parse_vid_pid_from_hwid_and_lsusb_style(self) -> None:
        vid, pid = flash_core.parse_vid_pid("USB\\VID_303A&PID_1001\\abcd")
        self.assertEqual((vid, pid), (0x303A, 0x1001))
        vid, pid = flash_core.parse_vid_pid("303a:1001")
        self.assertEqual((vid, pid), (0x303A, 0x1001))

    def test_mode_output_lists_com_ports(self) -> None:
        text = "Status for device COM1:\nStatus for device COM12:\n"
        self.assertEqual(flash_core.parse_mode_output(text), ["COM1", "COM12"])

    def test_pick_port_without_espressif_skips_com1_if_others_exist(self) -> None:
        ports = [
            flash_core.SerialPort(device="COM1", description="Communications Port"),
            flash_core.SerialPort(device="COM8", description="USB Serial Device"),
        ]
        picked = flash_core.pick_port(ports)
        self.assertIsNotNone(picked)
        assert picked is not None
        self.assertEqual(picked.device, "COM8")

    def test_missing_port_hint_asks_for_button_sequence(self) -> None:
        hint = flash_core.missing_port_message()
        self.assertIn("нижнюю", hint)
        self.assertIn("верхнюю", hint)
        self.assertIn("Залить", hint)
        self.assertIsNone(flash_core.pick_port([]))

    def test_linux_listing_does_not_crash_without_devices(self) -> None:
        ports = flash_core.list_ports_linux()
        self.assertIsInstance(ports, list)
        live = flash_core.list_serial_ports()
        self.assertIsInstance(live, list)

    def test_linux_sysfs_espressif_is_detected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dev = Path(tmp)
            (dev / "ttyACM0").write_text("")
            ports = flash_core.list_ports_linux(dev)
        self.assertEqual(len(ports), 1)
        self.assertTrue(ports[0].device.endswith("ttyACM0"))


class CliTests(unittest.TestCase):
    def test_print_command_cli(self) -> None:
        from io import StringIO
        from unittest.mock import patch

        buf = StringIO()
        with patch("sys.stdout", buf):
            code = flash_core.main(["--print-command", "--port", "COM5"])
        self.assertEqual(code, 0)
        out = buf.getvalue()
        self.assertIn("write_flash", out)
        self.assertIn("0x0", out)
        self.assertIn("bootloader.bin", out)
        self.assertIn("0x8000", out)
        self.assertIn("partition-table.bin", out)
        self.assertIn("0xf000", out)
        self.assertIn("ota_data_initial.bin", out)
        self.assertIn("0x20000", out)
        self.assertIn("keypet.bin", out)
        self.assertNotIn("erase_flash", out)
        self.assertNotIn("keypet-merged.bin", out)


def _copy_firmware(dest: Path) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    for name in (*flash_core.FIRMWARE_NAMES, flash_core.MANIFEST_NAME):
        shutil.copy2(HERE / name, dest / name)


class ManifestAndDownloadTests(unittest.TestCase):
    def test_manifest_lists_four_parts_with_size_and_hash(self) -> None:
        raw = json.loads((HERE / "firmware.json").read_text(encoding="utf-8"))
        manifest = flash_core.parse_manifest(raw)
        self.assertEqual(len(manifest.files), 4)
        self.assertEqual(
            flash_core.FIRMWARE_BASE_URL,
            "https://raw.githubusercontent.com/ttemjjkecrovean-sudo/PetBreloka/"
            "cursor/windows-flasher-latest-9b31/windows-flasher/",
        )

    def test_broken_manifest_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            flash_core.parse_manifest("{")
        with self.assertRaises(ValueError):
            flash_core.parse_manifest({"files": [{"name": "keypet.bin", "size": 1, "sha256": "ab"}]})

    def test_hash_mismatch_is_reported(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _copy_firmware(root)
            keypet = root / "keypet.bin"
            data = bytearray(keypet.read_bytes())
            data[0] ^= 0xFF
            keypet.write_bytes(data)
            errors = flash_core.check_firmware(root)
        self.assertTrue(any("keypet.bin" in err for err in errors))
        self.assertTrue(any("повреждён" in err for err in errors))

    def test_size_mismatch_is_reported(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _copy_firmware(root)
            boot = root / "bootloader.bin"
            boot.write_bytes(boot.read_bytes() + b"\x00")
            errors = flash_core.check_firmware(root)
        self.assertTrue(any("bootloader.bin" in err and "размер" in err for err in errors))

    def test_download_saves_and_checks_files(self) -> None:
        payload = {
            flash_core.firmware_url(name): (HERE / name).read_bytes()
            for name in (*flash_core.FIRMWARE_NAMES, flash_core.MANIFEST_NAME)
        }

        def fetch(url: str) -> bytes:
            if url not in payload:
                raise RuntimeError("нет файла " + url)
            return payload[url]

        lines: list[str] = []
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = flash_core.prepare_firmware(root, log=lines.append, fetch=fetch)
            self.assertEqual(source, "downloaded")
            self.assertEqual(flash_core.check_firmware(root), [])
            self.assertTrue((root / "firmware.json").is_file())
            self.assertTrue((root / "keypet.bin").is_file())
        joined = "\n".join(lines)
        self.assertIn("Скачиваю", joined)
        self.assertIn("Проверяю", joined)

    def test_download_hash_mismatch_does_not_replace_good_local_copy(self) -> None:
        good = {
            flash_core.firmware_url(name): (HERE / name).read_bytes()
            for name in (*flash_core.FIRMWARE_NAMES, flash_core.MANIFEST_NAME)
        }
        bad_keypet = bytearray(good[flash_core.firmware_url("keypet.bin")])
        bad_keypet[10] ^= 0xFF

        def fetch(url: str) -> bytes:
            if url.endswith("keypet.bin"):
                return bytes(bad_keypet)
            return good[url]

        lines: list[str] = []
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _copy_firmware(root)
            before = (root / "keypet.bin").read_bytes()
            source = flash_core.prepare_firmware(root, log=lines.append, fetch=fetch)
            after = (root / "keypet.bin").read_bytes()
        self.assertEqual(source, "local")
        self.assertEqual(before, after)
        self.assertTrue(any("локальная копия" in line for line in lines))

    def test_offline_fallback_uses_matching_local_copy(self) -> None:
        def fetch(_url: str) -> bytes:
            raise RuntimeError("нет сети")

        lines: list[str] = []
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _copy_firmware(root)
            source = flash_core.prepare_firmware(root, log=lines.append, fetch=fetch)
        self.assertEqual(source, "local")
        joined = "\n".join(lines)
        self.assertIn("Скачиваю", joined)
        self.assertIn("Используется локальная копия прошивки.", joined)

    def test_offline_without_local_copy_stops(self) -> None:
        def fetch(_url: str) -> bytes:
            raise RuntimeError("нет сети")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with self.assertRaises(RuntimeError) as ctx:
                flash_core.prepare_firmware(root, fetch=fetch)
        text = str(ctx.exception)
        self.assertIn("локальной копии нет", text)
        self.assertIn("Залить", text)

    def test_offline_with_broken_local_copy_stops(self) -> None:
        def fetch(_url: str) -> bytes:
            raise RuntimeError("нет сети")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _copy_firmware(root)
            (root / "keypet.bin").write_bytes(b"not-firmware")
            with self.assertRaises(RuntimeError) as ctx:
                flash_core.prepare_firmware(root, fetch=fetch)
        self.assertIn("локальной копии нет", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
