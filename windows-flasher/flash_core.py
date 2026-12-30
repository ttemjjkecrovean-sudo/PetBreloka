"""Логика прошивки Пипа: порты, манифест, скачивание, команда esptool.

Окно (flasher.py) только показывает порт, кнопку и лог. Сборка команды, поиск
порта и загрузка прошивки живут здесь, чтобы их можно было проверить без Windows
и без устройства.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable, Sequence

# Espressif USB VID: панель ищет тот же номер (0x303A).
ESPRESSIF_VID = 0x303A

# Четыре части по своим адресам. Слитый образ и erase_flash сюда не входят:
# так сохраняются NVS (питомец, настройки, сопряжение) и раздел storage.
FLASH_PARTS: tuple[tuple[str, str], ...] = (
    ("0x0", "bootloader.bin"),
    ("0x8000", "partition-table.bin"),
    ("0xf000", "ota_data_initial.bin"),
    ("0x20000", "keypet.bin"),
)

FIRMWARE_NAMES: tuple[str, ...] = tuple(name for _addr, name in FLASH_PARTS)

# Стабильная ветка: программа качает отсюда манифест и четыре .bin.
# Сами суммы в код не зашиты — их задаёт firmware.json рядом с файлами.
FIRMWARE_BASE_URL = (
    "https://raw.githubusercontent.com/ttemjjkecrovean-sudo/PetBreloka/"
    "cursor/windows-flasher-latest-9b31/windows-flasher/"
)
MANIFEST_NAME = "firmware.json"
DOWNLOAD_TIMEOUT = 120
USER_AGENT = "PipFlasher/1.0"

FORBIDDEN_FLASH_TOKENS = (
    "erase_flash",
    "erase-flash",
    "keypet-merged.bin",
    "merged.bin",
)

BOOTLOADER_HINT = (
    "Порт не найден. Зажмите нижнюю кнопку брелока, коротко нажмите верхнюю "
    "и отпустите нижнюю. Затем снова нажмите «Залить»."
)

CHIP = "esp32s3"
BAUD = "460800"
FLASH_MODE = "dio"
FLASH_FREQ = "80m"
FLASH_SIZE = "32MB"

LogFn = Callable[[str], None]
FetchFn = Callable[[str], bytes]


@dataclass(frozen=True)
class FirmwareFile:
    name: str
    size: int
    sha256: str


@dataclass(frozen=True)
class FirmwareManifest:
    files: tuple[FirmwareFile, ...]

    def by_name(self) -> dict[str, FirmwareFile]:
        return {item.name: item for item in self.files}


@dataclass(frozen=True)
class SerialPort:
    device: str
    description: str = ""
    vid: int | None = None
    pid: int | None = None
    manufacturer: str = ""
    hwid: str = ""

    @property
    def espressif(self) -> bool:
        if self.vid == ESPRESSIF_VID:
            return True
        blob = " ".join(
            part for part in (self.description, self.manufacturer, self.hwid, self.device) if part
        ).lower()
        return "espressif" in blob or "vid_303a" in blob or "303a:" in blob


def app_dir() -> Path:
    return Path(__file__).resolve().parent


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def firmware_paths(directory: Path | None = None) -> list[tuple[str, Path]]:
    root = directory or app_dir()
    return [(addr, root / name) for addr, name in FLASH_PARTS]


def manifest_path(directory: Path | None = None) -> Path:
    return (directory or app_dir()) / MANIFEST_NAME


def parse_manifest(data: bytes | str | dict) -> FirmwareManifest:
    """Разобрать firmware.json. Нужны ровно четыре известных файла с размером и SHA-256."""
    if isinstance(data, dict):
        raw = data
    else:
        text = data.decode("utf-8") if isinstance(data, (bytes, bytearray)) else str(data)
        try:
            raw = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ValueError("Манифест прошивки повреждён.") from exc
    if not isinstance(raw, dict):
        raise ValueError("Манифест прошивки повреждён.")
    items = raw.get("files")
    if not isinstance(items, list):
        raise ValueError("В манифесте нет списка файлов.")
    parsed: dict[str, FirmwareFile] = {}
    for item in items:
        if not isinstance(item, dict):
            raise ValueError("Манифест прошивки повреждён.")
        name = str(item.get("name") or "")
        sha = str(item.get("sha256") or "").strip().lower()
        try:
            size = int(item.get("size"))
        except (TypeError, ValueError) as exc:
            raise ValueError(f"В манифесте неверный размер для {name or 'файла'}.") from exc
        if name not in FIRMWARE_NAMES:
            raise ValueError(f"В манифесте лишний файл {name}.")
        if name in parsed:
            raise ValueError(f"В манифесте файл {name} указан дважды.")
        if size <= 0:
            raise ValueError(f"В манифесте неверный размер для {name}.")
        if not re.fullmatch(r"[0-9a-f]{64}", sha):
            raise ValueError(f"В манифесте неверная сумма SHA-256 для {name}.")
        parsed[name] = FirmwareFile(name=name, size=size, sha256=sha)
    missing = [name for name in FIRMWARE_NAMES if name not in parsed]
    if missing:
        raise ValueError("В манифесте нет файлов: " + ", ".join(missing) + ".")
    return FirmwareManifest(files=tuple(parsed[name] for name in FIRMWARE_NAMES))


def load_manifest(directory: Path | None = None) -> FirmwareManifest:
    path = manifest_path(directory)
    if not path.is_file():
        raise ValueError(f"Нет файла {MANIFEST_NAME} рядом с программой.")
    return parse_manifest(path.read_bytes())


def check_firmware(
    directory: Path | None = None,
    manifest: FirmwareManifest | None = None,
) -> list[str]:
    """Вернуть список ошибок. Пустой список — манифест и четыре файла совпадают."""
    root = directory or app_dir()
    errors: list[str] = []
    if manifest is None:
        try:
            manifest = load_manifest(root)
        except ValueError as exc:
            return [str(exc)]
    expected = manifest.by_name()
    for _addr, path in firmware_paths(root):
        if not path.is_file():
            errors.append(f"Нет файла {path.name} рядом с программой.")
            continue
        item = expected[path.name]
        actual_size = path.stat().st_size
        if actual_size != item.size:
            errors.append(
                f"Файл {path.name} повреждён: размер {actual_size}, в манифесте {item.size}."
            )
            continue
        if sha256_file(path) != item.sha256:
            errors.append(f"Файл {path.name} повреждён или это не та сборка.")
    return errors


def firmware_url(name: str, base_url: str | None = None) -> str:
    base = (base_url or FIRMWARE_BASE_URL).rstrip("/") + "/"
    return base + name


def download_url(url: str, timeout: float = DOWNLOAD_TIMEOUT) -> bytes:
    """Скачать файл по HTTPS. Кэш GitHub обходится меткой времени в запросе."""
    stamp = str(int(time.time()))
    sep = "&" if "?" in url else "?"
    req = urllib.request.Request(
        url + sep + "t=" + stamp,
        headers={
            "User-Agent": USER_AGENT,
            "Cache-Control": "no-cache",
            "Pragma": "no-cache",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read()
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"Сервер ответил {exc.code} при скачивании {url}.") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Нет связи при скачивании {url}: {exc.reason}.") from exc
    except TimeoutError as exc:
        raise RuntimeError(f"Истекло время скачивания {url}.") from exc


def _write_bytes(path: Path, data: bytes) -> None:
    path.write_bytes(data)


def _install_downloaded(src_dir: Path, dest_dir: Path) -> None:
    dest_dir.mkdir(parents=True, exist_ok=True)
    for name in (*FIRMWARE_NAMES, MANIFEST_NAME):
        os.replace(src_dir / name, dest_dir / name)


def local_firmware_ready(directory: Path | None = None) -> bool:
    return not check_firmware(directory)


def prepare_firmware(
    directory: Path | None = None,
    log: LogFn | None = None,
    fetch: FetchFn | None = None,
    base_url: str | None = None,
) -> str:
    """Скачать манифест и четыре части, проверить и положить рядом с программой.

    Если скачать не удалось, а локальные файлы совпадают с последним сохранённым
    манифестом, оставляем их. Иначе поднимаем ошибку и ничего не пишем на брелок.
    Возвращает «downloaded» или «local».
    """
    root = directory or app_dir()
    getter = fetch or download_url
    url_base = base_url or FIRMWARE_BASE_URL

    def say(line: str) -> None:
        if log:
            log(line)

    say("Скачиваю прошивку…")
    tmp: tempfile.TemporaryDirectory | None = None
    try:
        say(f"Скачиваю {MANIFEST_NAME}…")
        manifest_bytes = getter(firmware_url(MANIFEST_NAME, url_base))
        manifest = parse_manifest(manifest_bytes)
        tmp = tempfile.TemporaryDirectory(prefix="pip-fw-", dir=str(root))
        tmp_dir = Path(tmp.name)
        _write_bytes(tmp_dir / MANIFEST_NAME, manifest_bytes if isinstance(manifest_bytes, (bytes, bytearray)) else str(manifest_bytes).encode("utf-8"))
        for name in FIRMWARE_NAMES:
            say(f"Скачиваю {name}…")
            data = getter(firmware_url(name, url_base))
            _write_bytes(tmp_dir / name, data)
        say("Проверяю скачанные файлы…")
        errors = check_firmware(tmp_dir, manifest)
        if errors:
            raise RuntimeError("\n".join(errors))
        _install_downloaded(tmp_dir, root)
        say("Прошивка скачана и проверена.")
        return "downloaded"
    except Exception as exc:  # noqa: BLE001 - любая ошибка сети или проверки ведёт к запасному пути
        say(f"Не удалось скачать прошивку: {exc}")
        say("Проверяю локальную копию…")
        if local_firmware_ready(root):
            say("Используется локальная копия прошивки.")
            return "local"
        raise RuntimeError(
            "Не удалось скачать прошивку, и локальной копии нет. "
            "Проверьте интернет и снова нажмите «Залить»."
        ) from exc
    finally:
        if tmp is not None:
            tmp.cleanup()


def parse_vid_pid(text: str) -> tuple[int | None, int | None]:
    if not text:
        return None, None
    vid = pid = None
    m = re.search(r"VID[_:]?([0-9A-Fa-f]{4})", text, re.I)
    if m:
        vid = int(m.group(1), 16)
    m = re.search(r"PID[_:]?([0-9A-Fa-f]{4})", text, re.I)
    if m:
        pid = int(m.group(1), 16)
    if vid is None:
        m = re.search(r"\b([0-9A-Fa-f]{4}):([0-9A-Fa-f]{4})\b", text)
        if m:
            vid = int(m.group(1), 16)
            pid = int(m.group(2), 16)
    return vid, pid


def parse_windows_pnp_rows(rows: Iterable[dict]) -> list[SerialPort]:
    ports: list[SerialPort] = []
    seen: set[str] = set()
    for row in rows:
        name = str(row.get("Name") or row.get("name") or "")
        hwid = str(row.get("PNPDeviceID") or row.get("pnpdeviceid") or row.get("DeviceID") or "")
        manufacturer = str(row.get("Manufacturer") or row.get("manufacturer") or "")
        match = re.search(r"\((COM\d+)\)", name, re.I)
        if not match:
            continue
        device = match.group(1).upper()
        if device in seen:
            continue
        seen.add(device)
        vid, pid = parse_vid_pid(hwid)
        ports.append(
            SerialPort(
                device=device,
                description=name,
                vid=vid,
                pid=pid,
                manufacturer=manufacturer,
                hwid=hwid,
            )
        )
    ports.sort(key=lambda p: (not p.espressif, _com_sort_key(p.device)))
    return ports


def _com_sort_key(device: str) -> tuple[int, str]:
    m = re.fullmatch(r"COM(\d+)", device, re.I)
    if m:
        return (int(m.group(1)), device)
    return (10**9, device)


def parse_mode_output(text: str) -> list[str]:
    found = re.findall(r"\bCOM\d+\b", text, re.I)
    unique: list[str] = []
    for item in found:
        name = item.upper()
        if name not in unique:
            unique.append(name)
    unique.sort(key=_com_sort_key)
    return unique


def _read_sysfs_id(tty_name: str) -> tuple[int | None, int | None, str, str]:
    base = Path("/sys/class/tty") / tty_name / "device"
    manufacturer = ""
    product = ""
    vid = pid = None
    for candidate in (base, base / "..", base / "../..", base / "../../.."):
        try:
            resolved = candidate.resolve()
        except OSError:
            continue
        vendor_file = resolved / "idVendor"
        product_file = resolved / "idProduct"
        if vendor_file.is_file():
            try:
                vid = int(vendor_file.read_text().strip(), 16)
            except ValueError:
                vid = None
            if product_file.is_file():
                try:
                    pid = int(product_file.read_text().strip(), 16)
                except ValueError:
                    pid = None
            manuf_file = resolved / "manufacturer"
            prod_file = resolved / "product"
            if manuf_file.is_file():
                manufacturer = manuf_file.read_text(errors="replace").strip()
            if prod_file.is_file():
                product = prod_file.read_text(errors="replace").strip()
            break
    return vid, pid, manufacturer, product


def list_ports_linux(dev_root: Path | None = None) -> list[SerialPort]:
    root = dev_root or Path("/dev")
    ports: list[SerialPort] = []
    names = sorted(
        [p.name for p in root.glob("ttyACM*")] + [p.name for p in root.glob("ttyUSB*")]
    )
    for name in names:
        device = str(root / name)
        vid, pid, manufacturer, product = _read_sysfs_id(name)
        description = product or name
        hwid = ""
        if vid is not None and pid is not None:
            hwid = f"{vid:04x}:{pid:04x}"
        ports.append(
            SerialPort(
                device=device,
                description=description,
                vid=vid,
                pid=pid,
                manufacturer=manufacturer,
                hwid=hwid,
            )
        )
    ports.sort(key=lambda p: (not p.espressif, p.device))
    return ports


def list_ports_pyserial() -> list[SerialPort] | None:
    try:
        from serial.tools import list_ports  # type: ignore
    except ImportError:
        return None
    ports: list[SerialPort] = []
    for info in list_ports.comports():
        vid = getattr(info, "vid", None)
        pid = getattr(info, "pid", None)
        hwid = getattr(info, "hwid", "") or ""
        if vid is None:
            vid, parsed_pid = parse_vid_pid(hwid)
            if pid is None:
                pid = parsed_pid
        ports.append(
            SerialPort(
                device=info.device,
                description=info.description or "",
                vid=vid,
                pid=pid,
                manufacturer=getattr(info, "manufacturer", "") or "",
                hwid=hwid,
            )
        )
    ports.sort(key=lambda p: (not p.espressif, p.device))
    return ports


def _run_capture(cmd: Sequence[str], timeout: float = 20) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        list(cmd),
        capture_output=True,
        text=True,
        timeout=timeout,
        encoding="utf-8",
        errors="replace",
    )


def list_ports_windows() -> list[SerialPort]:
    ps = shutil.which("powershell") or shutil.which("powershell.exe") or shutil.which("pwsh")
    if ps:
        script = (
            "Get-CimInstance Win32_PnPEntity | "
            "Where-Object { $_.Name -match '\\(COM\\d+\\)' } | "
            "Select-Object Name, PNPDeviceID, Manufacturer | "
            "ConvertTo-Json -Compress"
        )
        try:
            proc = _run_capture(
                [ps, "-NoProfile", "-NonInteractive", "-Command", script],
                timeout=25,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                data = json.loads(proc.stdout)
                if isinstance(data, dict):
                    data = [data]
                if isinstance(data, list):
                    ports = parse_windows_pnp_rows(data)
                    if ports:
                        return ports
        except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError):
            pass

    mode = shutil.which("mode") or shutil.which("mode.com")
    if mode:
        try:
            proc = _run_capture([mode], timeout=10)
            names = parse_mode_output(proc.stdout + "\n" + proc.stderr)
            return [SerialPort(device=name, description=name) for name in names]
        except (OSError, subprocess.TimeoutExpired):
            pass
    return []


def list_serial_ports() -> list[SerialPort]:
    pyserial_ports = list_ports_pyserial()
    if pyserial_ports:
        return pyserial_ports
    if sys.platform.startswith("win"):
        return list_ports_windows()
    return list_ports_linux()


def pick_port(ports: Sequence[SerialPort], preferred: str | None = None) -> SerialPort | None:
    if preferred:
        for port in ports:
            if port.device.upper() == preferred.upper() or port.device == preferred:
                return port
        # Порт могли вписать руками: всё равно пробуем его.
        return SerialPort(device=preferred, description=preferred)
    espressif = [p for p in ports if p.espressif]
    if len(espressif) == 1:
        return espressif[0]
    if len(espressif) > 1:
        return espressif[0]
    usb_like = [
        p
        for p in ports
        if re.search(r"ttyACM|ttyUSB|USB|JTAG|serial|UART|COM\d+", p.device + " " + p.description, re.I)
        and not re.fullmatch(r"COM1", p.device, re.I)
    ]
    if len(usb_like) == 1:
        return usb_like[0]
    if len(ports) == 1 and not re.fullmatch(r"COM1", ports[0].device, re.I):
        return ports[0]
    return None


def python_candidates() -> list[list[str]]:
    found: list[list[str]] = []
    seen: set[tuple[str, ...]] = set()

    def add(cmd: Sequence[str]) -> None:
        key = tuple(cmd)
        if key not in seen:
            seen.add(key)
            found.append(list(cmd))

    if sys.executable:
        add([sys.executable])
    if sys.platform.startswith("win"):
        for name in ("py", "python", "python3"):
            path = shutil.which(name)
            if path:
                if name == "py":
                    add([path, "-3"])
                else:
                    add([path])
    else:
        for name in ("python3", "python"):
            path = shutil.which(name)
            if path:
                add([path])
    return found


def find_python() -> list[str] | None:
    for cmd in python_candidates():
        try:
            proc = _run_capture(cmd + ["-c", "import sys; print(sys.version_info[0])"], timeout=15)
        except (OSError, subprocess.TimeoutExpired):
            continue
        if proc.returncode == 0 and proc.stdout.strip().startswith("3"):
            return cmd
    return None


def esptool_available(python_cmd: Sequence[str]) -> bool:
    try:
        proc = _run_capture(list(python_cmd) + ["-m", "esptool", "version"], timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        return False
    if proc.returncode == 0:
        return True
    try:
        proc = _run_capture(list(python_cmd) + ["-c", "import esptool"], timeout=15)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return proc.returncode == 0


def install_esptool(python_cmd: Sequence[str], log: LogFn | None = None) -> None:
    cmd = list(python_cmd) + ["-m", "pip", "install", "--upgrade", "esptool"]
    if log:
        log("Ставлю esptool: " + " ".join(cmd))
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if log:
        if proc.stdout.strip():
            log(proc.stdout.strip())
        if proc.stderr.strip():
            log(proc.stderr.strip())
    if proc.returncode != 0:
        raise RuntimeError("Не удалось установить esptool. Нужен интернет и Python 3.")


def ensure_esptool(python_cmd: Sequence[str] | None = None, log: LogFn | None = None) -> list[str]:
    py = list(python_cmd) if python_cmd else find_python()
    if not py:
        raise RuntimeError(
            "Python 3 не найден. Установите его с https://www.python.org/downloads/ "
            "и отметьте галочку «Add python.exe to PATH»."
        )
    if not esptool_available(py):
        install_esptool(py, log=log)
        if not esptool_available(py):
            raise RuntimeError("esptool установился, но не запускается.")
    elif log:
        log("esptool уже установлен.")
    return py


def build_flash_command(
    python_cmd: Sequence[str],
    port: str,
    directory: Path | None = None,
) -> list[str]:
    root = directory or app_dir()
    cmd = list(python_cmd) + [
        "-m",
        "esptool",
        "--chip",
        CHIP,
        "-p",
        port,
        "-b",
        BAUD,
        "--before",
        "default_reset",
        "--after",
        "hard_reset",
        "write_flash",
        "--flash_mode",
        FLASH_MODE,
        "--flash_freq",
        FLASH_FREQ,
        "--flash_size",
        FLASH_SIZE,
    ]
    for addr, name in FLASH_PARTS:
        cmd.extend([addr, str(root / name)])
    assert_safe_flash_command(cmd)
    return cmd


def assert_safe_flash_command(cmd: Sequence[str]) -> None:
    joined = " ".join(cmd).lower()
    for token in FORBIDDEN_FLASH_TOKENS:
        if token in joined:
            raise RuntimeError(f"В команде прошивки запрещённый фрагмент: {token}")
    if "write_flash" not in cmd:
        raise RuntimeError("Команда должна вызывать write_flash.")
    if "erase_flash" in cmd:
        raise RuntimeError("Полное стирание чипа запрещено.")
    files = [Path(part).name for part in cmd if str(part).endswith(".bin")]
    expected = [name for _addr, name in FLASH_PARTS]
    if files != expected:
        raise RuntimeError(f"Ожидались файлы {expected}, в команде {files}.")
    addrs = [part for part in cmd if re.fullmatch(r"0x[0-9a-fA-F]+", str(part))]
    expected_addrs = [addr for addr, _name in FLASH_PARTS]
    if [a.lower() for a in addrs] != [a.lower() for a in expected_addrs]:
        raise RuntimeError(f"Ожидались адреса {expected_addrs}, в команде {addrs}.")


def format_command(cmd: Sequence[str]) -> str:
    parts = []
    for item in cmd:
        text = str(item)
        if " " in text:
            parts.append(f'"{text}"')
        else:
            parts.append(text)
    return " ".join(parts)


def missing_port_message() -> str:
    return BOOTLOADER_HINT


def run_flash(
    port: str,
    directory: Path | None = None,
    python_cmd: Sequence[str] | None = None,
    log: LogFn | None = None,
    dry_run: bool = False,
) -> int:
    """Записать четыре части. dry_run только печатает команду и ничего не пишет в порт."""
    errors = check_firmware(directory)
    if errors:
        raise RuntimeError("\n".join(errors))
    py = ensure_esptool(python_cmd, log=log) if not dry_run else list(python_cmd or find_python() or ["python"])
    cmd = build_flash_command(py, port, directory)
    if log:
        log(format_command(cmd))
    if dry_run:
        return 0
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        cwd=str(directory or app_dir()),
    )
    assert proc.stdout is not None
    for line in proc.stdout:
        if log:
            log(line.rstrip("\n"))
    return proc.wait()


def main(argv: Sequence[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if "--help" in args or "-h" in args:
        print(
            "flash_core.py --print-command --port COM5\n"
            "flash_core.py --list-ports\n"
            "flash_core.py --check-firmware\n"
            "flash_core.py --prepare-firmware\n"
            "Запись на устройство из этой машины не выполняется: для окна запустите flasher.py."
        )
        return 0
    if "--check-firmware" in args:
        errors = check_firmware()
        if errors:
            print("\n".join(errors))
            return 1
        print("ok: четыре файла на месте")
        return 0
    if "--prepare-firmware" in args:
        try:
            source = prepare_firmware(log=print)
        except RuntimeError as exc:
            print(str(exc))
            return 1
        print("ok: " + ("скачано" if source == "downloaded" else "локальная копия"))
        return 0
    if "--list-ports" in args:
        ports = list_serial_ports()
        if not ports:
            print("портов нет")
            return 0
        for port in ports:
            mark = "espressif" if port.espressif else "serial"
            print(f"{port.device}\t{mark}\t{port.description}")
        picked = pick_port(ports)
        if picked:
            print(f"picked\t{picked.device}")
        return 0
    if "--print-command" in args:
        port = "COM5"
        if "--port" in args:
            idx = args.index("--port")
            if idx + 1 < len(args):
                port = args[idx + 1]
        py = find_python() or [sys.executable or "python"]
        cmd = build_flash_command(py, port)
        print(format_command(cmd))
        return 0
    print("Это служебный модуль. На Windows запустите Залить.bat или flasher.py.")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
