"""ENTTY Connector for Windows."""
import ctypes
from ctypes import wintypes
from pathlib import Path
from queue import Empty, SimpleQueue
import os
import sqlite3
import sys
from threading import Event, Thread
import time
import tkinter as tk
from tkinter import ttk
import webbrowser

from connector.session import Session, pairing_code
from connector.storage import RequestJournal, SavedConnection, WindowsCredentials, WindowsProtection
from connector.transport import Gateway, HttpError, ConnectionError, LocalModels


HELP = {
    "How to start Ollama": "https://docs.ollama.com/windows",
    "How to start LM Studio": "https://lmstudio.ai/docs/developer/core/server",
}


class App:
    def __init__(self, root, gateway, local, credentials, journal, title="ENTTY Connector"):
        self.root, self.gateway, self.local, self.credentials, self.journal = root, gateway, local, credentials, journal
        self.connection = credentials.read()
        self.messages = SimpleQueue()
        self.shutdown = Event()
        self.models = ()
        self.session = None
        self.worker = None
        self.next_connection = None
        self.status = tk.StringVar(value="Looking for models...")
        self.code = tk.StringVar()
        self.error = tk.StringVar()
        self.availability = tk.StringVar()
        self.setup_window(title)
        Thread(target=self.scan, daemon=True).start()
        root.after(150, self.refresh)
        if self.connection and self.connection.enabled:
            self.begin(None, self.connection.model_id)

    def setup_window(self, title):
        self.root.title(title)
        self.root.geometry("464x375")
        self.root.minsize(385, 350)
        self.root.configure(background="#f5f7f3")
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        body = tk.Frame(self.root, bg="#f5f7f3", padx=25, pady=22)
        body.pack(fill="both", expand=True)
        self.label(body, text=title, size=20, bold=True).pack(anchor="w")
        self.label(body, textvariable=self.status, size=11, foreground="#3c633e").pack(anchor="w", pady=(4, 17))
        self.label(body, text="Pairing code", bold=True).pack(anchor="w")
        self.entry = ttk.Entry(body, textvariable=self.code)
        self.entry.pack(fill="x", pady=(3, 11), ipady=3)
        self.code.trace_add("write", lambda *_: self.update_buttons())
        self.label(body, text="Detected models", bold=True).pack(anchor="w")
        self.picker = ttk.Combobox(body, state="readonly", height=8)
        self.picker.pack(fill="x", pady=(3, 4), ipady=3)
        self.picker.bind("<<ComboboxSelected>>", lambda _: self.update_buttons())
        self.label(body, textvariable=self.availability, foreground="#545c54").pack(anchor="w")
        self.help = tk.Frame(body, bg="#f5f7f3")
        for text, url in HELP.items():
            button = tk.Button(self.help, text=text, command=lambda target=url: webbrowser.open(target),
                               relief="flat", borderwidth=0, background="#f5f7f3", fg="#34623a", padx=0, pady=3)
            button.pack(side="left", padx=(0, 15))
        actions = tk.Frame(body, bg="#f5f7f3")
        actions.pack(anchor="w", pady=(14, 5))
        self.connect_button = ttk.Button(actions, text="Connect", command=self.connect)
        self.connect_button.pack(side="left", padx=(0, 8))
        self.disconnect_button = ttk.Button(actions, text="Disconnect", command=self.disconnect)
        self.disconnect_button.pack(side="left")
        self.label(body, textvariable=self.error, wraplength=370, foreground="#8b3434").pack(anchor="w")
        if self.connection:
            self.entry.configure(state="disabled")
        self.update_buttons()

    @staticmethod
    def label(parent, size=10, bold=False, foreground="#263329", **options):
        return tk.Label(parent, background="#f5f7f3", foreground=foreground,
                        font=("Segoe UI", size, "bold" if bold else "normal"), justify="left", **options)

    def scan(self):
        while not self.shutdown.is_set():
            self.messages.put(("models", self.local.detect()))
            self.shutdown.wait(5)

    def selected(self):
        index = self.picker.current()
        return self.models[index] if 0 <= index < len(self.models) else None

    def show_models(self, models):
        previous = self.selected()
        desired = previous.id if previous else self.connection.model_id if self.connection else None
        self.models = models
        self.picker.configure(values=[model.label for model in models])
        self.picker.set("")
        if models:
            self.picker.current(next((i for i, model in enumerate(models) if model.id == desired), 0))
            self.availability.set("")
            self.help.pack_forget()
        else:
            self.availability.set("No local AI model found.")
            self.help.pack(anchor="w", before=self.connect_button.master)
        if not self.worker and not self.next_connection:
            self.status.set("Ready to connect" if models else "Start Ollama or LM Studio to continue")
        self.update_buttons()

    def update_buttons(self):
        model = self.selected()
        current = self.session
        changing = current and model and model.id != current.connection.model_id
        ready = model and (self.connection or self.code.get().strip()) and not self.next_connection
        self.connect_button.configure(state="normal" if ready and (not self.worker or changing) else "disabled")
        self.disconnect_button.configure(state="normal" if current or self.next_connection else "disabled")

    def connect(self):
        model = self.selected()
        if not model:
            return
        code = pairing_code(self.code.get()) if not self.connection else None
        if not self.connection and not code:
            self.error.set("Check the pairing code and try again.")
            return
        self.error.set("")
        if self.worker:
            self.next_connection = (code, model.id)
            if self.session:
                self.session.stop.set()
            self.update_buttons()
        else:
            self.begin(code, model.id)

    def begin(self, code, model_id):
        self.status.set("Looking for models..." if not self.models else "Ready to connect")
        self.worker = Thread(target=self.run, args=(code, model_id), daemon=True)
        self.worker.start()
        self.update_buttons()

    def run(self, code, model_id):
        try:
            key = self.gateway.pair(code) if code else self.connection.key
            if self.shutdown.is_set():
                return
            connection = SavedConnection(key, model_id, True)
            self.credentials.save(connection)
            self.connection = connection
            self.messages.put(("paired", None))
            self.session = Session(self.gateway, self.local, self.journal, connection, lambda: self.models,
                                   lambda status: self.messages.put(("status", status)), self.revoke)
            self.local.cancel = self.session.stop
            self.session.run()
        except HttpError as error:
            message = "This pairing code is invalid or expired. Get a new code in ENTTY." if error.status == 401 else "Your computer is offline"
            self.messages.put(("error", message))
        except ConnectionError:
            self.messages.put(("error", "Your computer is offline"))
        except OSError:
            self.messages.put(("error", "Windows couldn’t save this connection. Try again."))

    def revoke(self):
        try:
            self.credentials.clear()
        except OSError:
            pass
        self.connection = None
        self.messages.put(("unpaired", None))

    def disconnect(self):
        self.next_connection = None
        if self.connection:
            conn = self.connection
            try:
                self.connection = SavedConnection(conn.key, conn.model_id, False)
                self.credentials.save(self.connection)
            except OSError:
                self.error.set("Windows couldn’t save your disconnect preference.")
        if self.session:
            self.session.stop.set()
        self.status.set("Ready to connect")
        self.update_buttons()

    def refresh(self):
        try:
            while True:
                kind, value = self.messages.get_nowait()
                if kind == "models":
                    self.show_models(value)
                elif kind == "status":
                    self.status.set(value)
                elif kind == "error":
                    self.error.set(value)
                elif kind == "paired":
                    self.code.set("")
                    self.entry.configure(state="disabled")
                elif kind == "unpaired":
                    self.entry.configure(state="normal")
        except Empty:
            pass
        if self.worker and not self.worker.is_alive():
            self.worker = self.session = None
            if self.next_connection:
                pending = self.next_connection
                self.next_connection = None
                if self.connection:
                    self.begin(*pending)
        self.update_buttons()
        self.root.after(150, self.refresh)

    def close(self):
        self.shutdown.set()
        if self.session:
            self.session.stop.set()
        self.root.destroy()


def create_mutex(name):
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.argtypes = (ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR)
    kernel.CreateMutexW.restype = wintypes.HANDLE
    handle = kernel.CreateMutexW(None, False, name)
    return handle, ctypes.get_last_error() == 183


class WindowsLocalModels(LocalModels):
    """Separate Twin/Sentient links share one slot for running local models."""
    def __init__(self):
        super().__init__()
        self.cancel = None
        self.mutex, _ = create_mutex(r"Local\ENTTY.Connector.Inference")
        if not self.mutex:
            raise OSError("Could not reserve local model access")
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        self.wait = kernel.WaitForSingleObject
        self.wait.argtypes = (wintypes.HANDLE, wintypes.DWORD)
        self.wait.restype = wintypes.DWORD
        self.release = kernel.ReleaseMutex
        self.release.argtypes = (wintypes.HANDLE,)

    def generate(self, model, offer, timeout):
        deadline = time.monotonic() + timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0.25 or self.cancel and self.cancel.is_set():
                raise ConnectionError("The model request expired.")
            result = self.wait(self.mutex, int(min(0.25, remaining - 0.25) * 1000))
            if result in (0, 128):
                break
            if result != 258:
                raise ConnectionError("The computer could not open the model.")
        try:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or self.cancel and self.cancel.is_set():
                raise ConnectionError("The model request expired.")
            return super().generate(model, offer, remaining)
        finally:
            self.release(self.mutex)


def main():
    sentient="--sentient" in sys.argv[1:]
    slot="Sentient.v2" if sentient else "v2"
    title="ENTTY Connector for Sentients" if sentient else "ENTTY Connector"
    mutex, running = create_mutex(r"Local\ENTTY.Connector."+slot)
    if not mutex or running:
        return
    root = tk.Tk()
    try:
        path = Path(os.environ["LOCALAPPDATA"]) / "ENTTY" / "Connector" / "requests.sqlite3"
        App(root, Gateway(), WindowsLocalModels(), WindowsCredentials("ENTTY.Connector."+slot),
            RequestJournal(path, WindowsProtection()),title)
    except (OSError, sqlite3.Error):
        from tkinter import messagebox
        root.withdraw()
        messagebox.showerror("ENTTY Connector", "The Connector couldn’t open its Windows storage.")
        return
    root.mainloop()


if __name__ == "__main__":
    main()
