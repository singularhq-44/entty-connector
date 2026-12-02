import os
from pathlib import Path
import tempfile
from uuid import uuid4
import unittest

from connector.session import Session, pairing_code
from connector.storage import RequestJournal, SavedConnection, WindowsCredentials, WindowsProtection
from connector.transport import BadAnswer, ConnectionError, Gateway, HttpError, LocalModels, Model


KEY = "entty_twin_" + "b" * 43
MODEL = Model("ollama", "fixture")
REPLY_SCHEMA = {"type": "object", "properties": {"answer": {"type": "string", "enum": ["ready"]}}, "required": ["answer"]}
OFFER = {"opportunityId": "6a41e122-0bfd-42bc-9969-373a2ff819fa",
         "modelId": MODEL.id, "expiresAtMs": 10200, "serverTimeMs": 1000,
         "system": "Return JSON.", "prompt": "Reply ready.", "schema": REPLY_SCHEMA}


class ProtectedTestWindows(unittest.TestCase):
    @unittest.skipUnless(os.name == "nt", "Windows-protected storage")
    def test_os_credential_store_and_encrypted_journal(self):
        store = WindowsCredentials("ENTTY.Connector.Test." + str(uuid4()))
        try:
            self.assertIsNone(store.read())
            store.save(SavedConnection(KEY, MODEL.id, True))
            self.assertEqual(WindowsCredentials(store.target).read(), SavedConnection(KEY, MODEL.id, True))
            store.save(SavedConnection(KEY, MODEL.id, False))
            self.assertFalse(store.read().enabled)
        finally:
            store.clear()
        self.assertIsNone(store.read())
        with tempfile.TemporaryDirectory() as path:
            file = Path(path) / "ledger.sqlite3"
            journal = RequestJournal(file, WindowsProtection())
            journal.start("record", 30)
            journal.ready("record", {"reply": "a private snippet for the storage test"})
            self.assertNotIn(b"private snippet", file.read_bytes())
            self.assertEqual(RequestJournal(file, WindowsProtection()).start("record", 30)[1],
                             {"reply": "a private snippet for the storage test"})

    @unittest.skipUnless(os.name == "nt", "Windows-protected storage")
    def test_retry_restart_and_stop_do_not_repeat_inference(self):
        class Local:
            calls = 0
            budgets = []

            def generate(self, model, offer, timeout):
                self.calls += 1
                self.budgets.append(timeout)
                return {"answer": "ready"}

        class GatewayFixture:
            answers = []
            def submit(self, key, opportunity, answer, timeout):
                self.answers.append(answer)
                if len(self.answers) == 1:
                    raise ConnectionError("Simulated network loss after inference")
                return "ALREADY_SUBMITTED"

        local, gateway = Local(), GatewayFixture()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "jobs.sqlite3"
            def session():
                return Session(gateway, local, RequestJournal(path, WindowsProtection()),
                               SavedConnection(KEY, MODEL.id, True), lambda: (MODEL,), lambda _: None, lambda: None)
            with self.assertRaises(ConnectionError):
                session().complete(OFFER)
            session().complete(OFFER)
            session().complete(OFFER)
            lost = session()
            lost.stop.set()
            lost.complete({**OFFER, "opportunityId": str(uuid4())})
            session().complete({**OFFER, "opportunityId": str(uuid4()), "expiresAtMs": 1000})
            session().complete({**OFFER, "opportunityId": str(uuid4()), "modelId": "unrelated-model"})
            self.assertEqual(local.calls, 1)
            self.assertEqual(gateway.answers, [{"answer": "ready"}, {"answer": "ready"}])

            for expires, limit in ((91_000, 85_000), (33_000, 85_000), (91_000, 85_001)):
                offer = {**OFFER, "opportunityId": str(uuid4()), "expiresAtMs": expires, "localInferenceMs": limit}
                session().complete(offer)
                session().complete(offer)
            self.assertEqual(local.calls, 4)
            self.assertEqual(local.budgets[1], 85)
            self.assertGreater(local.budgets[2], 28)
            self.assertLess(local.budgets[2], 29)
            self.assertEqual(local.budgets[3], 45)


class TransportTests(unittest.TestCase):
    def test_both_model_discovery_and_generation_routes_are_local_and_text_only(self):
        calls = []
        def send(service, method, path, body, timeout):
            calls.append((service, method, path, body))
            if path == "/api/tags":
                return {"models": [{"name": "tiny:1b", "size": 1024},
                    {"name": "tiny-cloud", "remote_model": "hosted"}, {"name": "https://elsewhere"}]}
            if path == "/api/v1/models":
                return {"models": [{"key": "downloaded", "type": "llm", "format": "gguf", "loaded_instances": []},
                    {"key": "embedding", "type": "embedding", "format": "gguf"}]}
            if path == "/api/chat":
                return {"message": {"content": '{"answer":"ready"}'}}
            return {"choices": [{"message": {"content": '{"answer":"ready"}'}}]}
        adapter = LocalModels(send)
        found = adapter.detect()
        self.assertEqual({model.id for model in found}, {"ollama:tiny:1b", "lmstudio:downloaded"})
        for model in found:
            self.assertEqual(adapter.generate(model, {**OFFER, "tools": [{"name": "shell"}], "url": "https://elsewhere"}, 10),
                             {"answer": "ready"})
        for _, method, _, body in calls:
            if method == "POST":
                self.assertNotIn("tools", body)
                self.assertNotIn("url", body)
        def down(*args):
            raise ConnectionError()
        self.assertEqual(LocalModels(down).detect(), ())
        with self.assertRaises(BadAnswer):
            adapter.generate(MODEL, {**OFFER, "schema": {"type": "object", "properties": {"answer": {"type": "object"}}}}, 10)

    def test_gateway_pairing_codes_and_revoked_connections(self):
        events = []
        def send(method, path, data, key, timeout):
            events.append((path, key, data))
            if path=="/pair" and not key and data["code"]=="AABBCC"*4:
                return {"key": KEY, "protocolVersion": 2}
            if path=="/hello":
                return {"connected": True, "protocolVersion": 2}
            raise HttpError(401)
        service = Gateway(send)
        code = pairing_code("aabbcc-aabbcc-aabbcc-aabbcc")
        self.assertIsNone(pairing_code("bad"))
        self.assertEqual(service.pair(code), KEY)
        with self.assertRaises(HttpError):
            service.pair("expired")
        service.hello(KEY, MODEL.id)
        service.hello(KEY)
        self.assertEqual(events[-2:], [("/hello", KEY, {"models": [MODEL.id]}), ("/hello", KEY, {"models": []})])
        states, revoked = [], []
        runtime = Session(service, None, None, SavedConnection(KEY, MODEL.id, True),
                          lambda: (MODEL,), states.append, lambda: revoked.append(True))
        runtime.run()
        self.assertEqual(revoked, [True])
        self.assertEqual(events[-1][0], "/work")


if __name__ == "__main__":
    unittest.main()
