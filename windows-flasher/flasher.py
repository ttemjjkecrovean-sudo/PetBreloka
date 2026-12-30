"""Окно прошивки Пипа для Windows: порт, кнопка «Залить», лог."""
from __future__ import annotations

import os
import queue
import sys
import threading
import traceback
from pathlib import Path

import flash_core

try:
    import tkinter as tk
    from tkinter import ttk
except ImportError as exc:  # pragma: no cover - Windows Python includes tkinter
    sys.stderr.write(
        "Не найден tkinter. Установите Python 3 с https://www.python.org/downloads/ "
        "и отметьте Tcl/Tk.\n"
    )
    raise SystemExit(1) from exc


class FlasherApp:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("Пип — прошивка")
        self.root.minsize(520, 380)
        self.root.geometry("640x460")

        self.log_queue: queue.Queue[str] = queue.Queue()
        self.busy = False
        self.ports: list[flash_core.SerialPort] = []

        pad = {"padx": 10, "pady": 6}
        frm = ttk.Frame(root, padding=10)
        frm.pack(fill=tk.BOTH, expand=True)

        ttk.Label(frm, text="COM-порт").grid(row=0, column=0, sticky="w")
        self.port_var = tk.StringVar()
        self.port_box = ttk.Combobox(frm, textvariable=self.port_var, width=42)
        self.port_box.grid(row=0, column=1, sticky="ew", **pad)
        self.refresh_btn = ttk.Button(frm, text="Обновить", command=self.refresh_ports)
        self.refresh_btn.grid(row=0, column=2, sticky="e")

        self.flash_btn = ttk.Button(frm, text="Залить", command=self.on_flash)
        self.flash_btn.grid(row=1, column=0, columnspan=3, sticky="ew", pady=(4, 8))

        self.status_var = tk.StringVar(value="Подключите брелок кабелем и нажмите «Залить».")
        ttk.Label(frm, textvariable=self.status_var, wraplength=600).grid(
            row=2, column=0, columnspan=3, sticky="w"
        )

        self.log = tk.Text(frm, height=16, wrap=tk.WORD, state=tk.DISABLED)
        self.log.grid(row=3, column=0, columnspan=3, sticky="nsew", pady=(8, 0))
        scroll = ttk.Scrollbar(frm, command=self.log.yview)
        scroll.grid(row=3, column=3, sticky="ns", pady=(8, 0))
        self.log.configure(yscrollcommand=scroll.set)

        frm.columnconfigure(1, weight=1)
        frm.rowconfigure(3, weight=1)

        self.append_log("При нажатии «Залить» программа скачает свежую прошивку и проверит её.")
        self.append_log("Пишутся четыре части по своим адресам, питомец и настройки сохраняются.")
        self.append_log("Для скачивания нужен интернет. Если сети нет, подойдёт уже сохранённая копия.")
        self.refresh_ports()
        self.root.after(80, self._drain_log)

    def append_log(self, line: str) -> None:
        self.log.configure(state=tk.NORMAL)
        self.log.insert(tk.END, line + "\n")
        self.log.see(tk.END)
        self.log.configure(state=tk.DISABLED)

    def log_from_thread(self, line: str) -> None:
        self.log_queue.put(line)

    def _drain_log(self) -> None:
        while True:
            try:
                line = self.log_queue.get_nowait()
            except queue.Empty:
                break
            self.append_log(line)
        self.root.after(80, self._drain_log)

    def refresh_ports(self) -> None:
        try:
            self.ports = flash_core.list_serial_ports()
        except Exception as exc:  # noqa: BLE001 - показать пользователю любую ошибку опроса
            self.ports = []
            self.append_log(f"Не удалось опросить порты: {exc}")
        labels = []
        for port in self.ports:
            extra = port.description if port.description and port.description != port.device else ""
            mark = "Espressif, " if port.espressif else ""
            labels.append(f"{port.device}" + (f" — {mark}{extra}" if extra or mark else ""))
        self.port_box["values"] = labels
        picked = flash_core.pick_port(self.ports)
        if picked:
            for label, port in zip(labels, self.ports):
                if port.device == picked.device:
                    self.port_var.set(label)
                    break
            else:
                self.port_var.set(picked.device)
            self.status_var.set(f"Найден порт {picked.device}. Нажмите «Залить».")
            self.append_log(f"Порт: {picked.device}" + (" (Espressif)" if picked.espressif else ""))
        elif self.ports:
            self.port_var.set(labels[0])
            self.status_var.set("Выберите COM-порт и нажмите «Залить».")
        else:
            self.port_var.set("")
            self.status_var.set(flash_core.BOOTLOADER_HINT)
            self.append_log(flash_core.BOOTLOADER_HINT)

    def _selected_device(self) -> str:
        raw = self.port_var.get().strip()
        if not raw:
            return ""
        device = raw.split(" — ", 1)[0].strip()
        return device

    def on_flash(self) -> None:
        if self.busy:
            return

        self.refresh_ports()
        device = self._selected_device()
        ports = self.ports
        picked = flash_core.pick_port(ports, preferred=device or None)
        if not picked:
            self.status_var.set(flash_core.BOOTLOADER_HINT)
            self.append_log(flash_core.BOOTLOADER_HINT)
            return

        self.busy = True
        self.flash_btn.configure(state=tk.DISABLED)
        self.refresh_btn.configure(state=tk.DISABLED)
        self.status_var.set("Скачиваю прошивку…")
        self.append_log("Скачиваю прошивку…")
        thread = threading.Thread(target=self._flash_worker, args=(picked.device,), daemon=True)
        thread.start()

    def _flash_worker(self, device: str) -> None:
        try:
            source = flash_core.prepare_firmware(log=self.log_from_thread)
            if source == "local":
                self.root.after(0, lambda: self.status_var.set("Сети нет, пишу локальную копию…"))
            else:
                self.root.after(0, lambda: self.status_var.set("Проверяю файлы…"))
            self.log_from_thread("Проверяю файлы перед записью…")
            self.root.after(0, lambda: self.status_var.set("Заливаю… не отключайте кабель."))
            self.log_from_thread("Заливаю прошивку…")
            self.log_from_thread(f"Пишу прошивку в {device}")
            code = flash_core.run_flash(device, log=self.log_from_thread, dry_run=False)
            if code == 0:
                self.log_from_thread("Готово. Если экран не ожил, нажмите верхнюю кнопку или переподключите кабель.")
                self.root.after(0, lambda: self.status_var.set("Готово. Пип перезагружается."))
            else:
                self.log_from_thread(flash_core.BOOTLOADER_HINT)
                self.root.after(
                    0,
                    lambda: self.status_var.set("Запись не удалась. " + flash_core.BOOTLOADER_HINT),
                )
        except Exception as exc:  # noqa: BLE001
            self.log_from_thread(str(exc))
            self.log_from_thread(traceback.format_exc())
            self.root.after(0, lambda: self.status_var.set(str(exc)))
        finally:
            self.root.after(0, self._flash_done)

    def _flash_done(self) -> None:
        self.busy = False
        self.flash_btn.configure(state=tk.NORMAL)
        self.refresh_btn.configure(state=tk.NORMAL)


def main() -> int:
    # Рабочая папка — каталог программы, чтобы bins находились рядом.
    here = Path(__file__).resolve().parent
    try:
        os.chdir(here)
    except OSError:
        pass
    root = tk.Tk()
    FlasherApp(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
