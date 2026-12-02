"""One selected model, one request at a time, with a durable retry receipt."""
from hashlib import sha256
import random
import re
import sqlite3
from threading import Event, Thread
import time

from connector.transport import BadAnswer, ConnectionError, HttpError


CODE_PATTERN = re.compile(r"[A-F0-9]{24}")
OFFER_PATTERN = re.compile(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}")
CONNECTED = "Connected to ENTTY"
OFFLINE = "Your computer is offline"
UNAVAILABLE = "Your model is unavailable"
REVOKED = "This connection ended. Get a new pairing code in ENTTY."


def pairing_code(value):
    if len(value) > 40:
        return None
    compact = value.strip().replace("-", "").replace(" ", "").upper()
    return compact if CODE_PATTERN.fullmatch(compact) else None


def offer_remaining(offer):
    expires, server_time = offer.get("expiresAtMs"), offer.get("serverTimeMs")
    if type(expires) is not int or type(server_time) is not int:
        return 0
    return min(120, (expires - server_time) / 1000) - 0.4


class Session:
    def __init__(self, gateway, local, journal, connection, models, report, on_revoke):
        self.gateway, self.local, self.journal = gateway, local, journal
        self.connection, self.models, self.report, self.on_revoke = connection, models, report, on_revoke
        self.stop, self.online, self.revoked = Event(), Event(), Event()

    def report_models(self):
        return next((model for model in self.models() if model.id == self.connection.model_id), None)

    def lose_key(self):
        self.revoked.set()
        self.stop.set()

    def heartbeat(self):
        reported = None
        next_check = 0
        delay = 1
        while not self.stop.is_set():
            model = self.report_models()
            model_id = model.id if model else None
            if time.monotonic() >= next_check or reported != model_id:
                try:
                    self.gateway.hello(self.connection.key, model_id)
                    reported = model_id
                    delay = 1
                    next_check = time.monotonic() + 25
                    if model:
                        self.online.set()
                    else:
                        self.online.clear()
                    self.report(CONNECTED if model else UNAVAILABLE)
                except ConnectionError as error:
                    if isinstance(error, HttpError) and error.status == 401:
                        self.lose_key()
                        return
                    self.online.clear()
                    self.report(OFFLINE)
                    if self.stop.wait(delay + random.uniform(0, 0.25)):
                        return
                    delay = min(20, delay * 2)
                    next_check = 0
            self.stop.wait(1)

    def complete(self, offer):
        opportunity_id = offer.get("opportunityId")
        model = self.report_models()
        if (self.stop.is_set() or not model or offer.get("modelId") != model.id or
                not isinstance(opportunity_id, str) or not OFFER_PATTERN.fullmatch(opportunity_id)):
            return
        remaining = offer_remaining(offer)
        if remaining <= 0:
            return
        deadline = time.monotonic() + remaining
        journal_id = sha256((self.connection.key + ":" + opportunity_id).encode()).hexdigest()
        state, decision = self.journal.start(journal_id, remaining)
        if state == "new":
            try:
                if self.stop.is_set() or deadline <= time.monotonic():
                    return
                budget = deadline - time.monotonic()
                wake_limit = offer.get("localInferenceMs")
                if type(wake_limit) is int and 0 < wake_limit <= 85_000:
                    # Keep time for the HTTPS submission before the server expires the job.
                    budget = min(wake_limit / 1000, budget - 3)
                    if budget < 0.2:
                        self.journal.finish(journal_id)
                        return
                else:
                    budget = min(45, budget)
                decision = self.local.generate(model, offer, max(0.2, budget))
                self.journal.ready(journal_id, decision)
            except (BadAnswer, ConnectionError):
                self.journal.finish(journal_id)
                self.report(UNAVAILABLE)
                return
        if decision is None or self.stop.is_set() or deadline <= time.monotonic():
            return
        try:
            self.gateway.submit(self.connection.key, opportunity_id, decision, deadline - time.monotonic())
        except HttpError as error:
            if error.status != 400:
                raise
            self.report(UNAVAILABLE)
        self.journal.finish(journal_id)

    def run(self):
        heartbeat = Thread(target=self.heartbeat, daemon=True)
        heartbeat.start()
        retry = 1
        try:
            while not self.stop.is_set():
                if not self.online.wait(0.3) or self.stop.is_set():
                    continue
                try:
                    offer = self.gateway.work(self.connection.key)
                    if self.stop.is_set():
                        break
                    if offer.get("status") == "OFFER":
                        self.complete(offer)
                    self.stop.wait(0.4)
                    retry = 1
                except ConnectionError as error:
                    if isinstance(error, HttpError) and error.status == 401:
                        self.lose_key()
                        break
                    self.report(OFFLINE)
                    self.stop.wait(retry + random.uniform(0, 0.25))
                    retry = min(20, retry * 2)
                except (OSError, ValueError, sqlite3.Error):
                    self.report("Connector storage is unavailable.")
                    self.stop.set()
        finally:
            self.stop.set()
            heartbeat.join(timeout=8.2)
            if self.revoked.is_set():
                self.on_revoke()
                self.report(REVOKED)
            else:
                try:
                    self.gateway.hello(self.connection.key, None, timeout=2)
                except ConnectionError:
                    pass
