"""The desktop app has two fixed loopback adapters and one first-party HTTPS gateway."""
from dataclasses import dataclass
import http.client
import json
import math
import re
import ssl


GATEWAY_HOST = "asia-south1-entty-44.cloudfunctions.net"
GATEWAY_PATH = "/enttyTwinConnectorGateway"
KEY_PATTERN = re.compile(r"entty_twin_[A-Za-z0-9_-]{43}")
MODEL_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_./:+@-]{0,94}")
MAX_RESPONSE = 512 * 1024


class ConnectionError(Exception):
    pass


class HttpError(ConnectionError):
    def __init__(self, status):
        super().__init__("The service declined the request.")
        self.status = status


class BadAnswer(Exception):
    pass


def request_json(connection, method, path, payload=None, key=None):
    headers = {"Accept": "application/json"}
    if key:
        headers["Authorization"] = "Bearer " + key
    body = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        body = json.dumps(payload, ensure_ascii=True, allow_nan=False).encode("utf-8")
    try:
        connection.request(method, path, body, headers)
        response = connection.getresponse()
        if response.status != 200:
            raise HttpError(response.status)
        raw = response.read(MAX_RESPONSE + 1)
        if len(raw) > MAX_RESPONSE:
            raise ConnectionError("The service response was too large.")
        result = json.loads(raw)
        if not isinstance(result, dict):
            raise ConnectionError("The service response was unreadable.")
        return result
    except (OSError, http.client.HTTPException, ValueError) as error:
        raise ConnectionError("The service did not respond.") from error
    finally:
        connection.close()


class Gateway:
    def __init__(self, send=None):
        self._send = send or self._https

    @staticmethod
    def _https(method, path, payload, key, timeout):
        connection = http.client.HTTPSConnection(GATEWAY_HOST, port=443, timeout=timeout,
                                                 context=ssl.create_default_context())
        return request_json(connection, method, GATEWAY_PATH + path, payload, key)

    def pair(self, code):
        result = self._send("POST", "/pair", {"code": code}, None, 12)
        key = result.get("key")
        if result.get("protocolVersion") != 2 or not isinstance(key, str) or not KEY_PATTERN.fullmatch(key):
            raise ConnectionError("The pairing response was unreadable.")
        return key

    def hello(self, key, model_id=None, timeout=8):
        result = self._send("POST", "/hello", {"models": [model_id] if model_id else []}, key, timeout)
        if result.get("connected") is not True or result.get("protocolVersion") != 2:
            raise ConnectionError("The connection check did not finish.")
        return result

    def work(self, key):
        return self._send("GET", "/work", None, key, 30)

    def submit(self, key, opportunity_id, decision, timeout):
        result = self._send("POST", "/decision", {"opportunityId": opportunity_id, "decision": decision},
                            key, max(0.2, min(timeout, 8)))
        state = result.get("status")
        if state not in {"ACCEPTED_FOR_VALIDATION", "ALREADY_SUBMITTED", "EXPIRED", "SUBMISSION_CONFLICT"}:
            raise ConnectionError("The answer acknowledgement was unreadable.")
        return state


@dataclass(frozen=True)
class Model:
    service: str
    name: str

    @property
    def id(self):
        return self.service + ":" + self.name

    @property
    def label(self):
        return self.name + (" · Ollama" if self.service == "ollama" else " · LM Studio")


def clean_rule(rule, depth=0):
    if not isinstance(rule, dict) or depth > 4 or rule.get("type") not in {"object", "string", "number", "array"}:
        raise BadAnswer()
    kind = rule["type"]
    clean = {"type": kind}
    if kind == "object":
        fields, required = rule.get("properties"), rule.get("required", [])
        if not isinstance(fields, dict) or len(fields) > 100 or not isinstance(required, list):
            raise BadAnswer()
        if any(not isinstance(name, str) or name not in fields for name in required):
            raise BadAnswer()
        if any(not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,63}", name) for name in fields):
            raise BadAnswer()
        clean.update(properties={name: clean_rule(field, depth + 1) for name, field in fields.items()},
                     required=required, additionalProperties=False)
    elif kind == "array":
        clean.update(items=clean_rule(rule.get("items", {"type": "string"}), depth + 1), maxItems=40)
    if "enum" in rule:
        values = rule["enum"]
        if not isinstance(values, list) or len(values) > 100 or any(not isinstance(v, str) for v in values):
            raise BadAnswer()
        clean["enum"] = values
    return clean


def supported_schema(schema):
    if not isinstance(schema, dict) or schema.get("type") != "object":
        raise BadAnswer()
    return clean_rule(schema)


def matches_rule(value, rule):
    if "enum" in rule and value not in rule["enum"]:
        return False
    kind = rule["type"]
    if kind == "string":
        return isinstance(value, str)
    if kind == "number":
        return type(value) in (float, int) and abs(value) <= 1e100 and math.isfinite(value)
    if kind == "array":
        return isinstance(value, list) and len(value) <= 40 and all(matches_rule(item, rule["items"]) for item in value)
    fields = rule["properties"]
    return isinstance(value, dict) and set(rule["required"]).issubset(value) and all(
        name in fields and matches_rule(item, fields[name]) for name, item in value.items())


def validated_reply(text, schema):
    if not isinstance(text, str) or len(text) > 24_000:
        raise BadAnswer()
    text = text.strip()
    if text.startswith("```") and text.endswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text[:-3], flags=re.IGNORECASE)
    try:
        value = json.loads(text)
    except ValueError as error:
        raise BadAnswer() from error
    if not matches_rule(value, schema):
        raise BadAnswer()
    if len(json.dumps(value, ensure_ascii=False, allow_nan=False)) > 24_000:
        raise BadAnswer()
    return value


class LocalModels:
    def __init__(self, send=None):
        self._send = send or self._loopback

    @staticmethod
    def _loopback(service, method, path, payload, timeout):
        # Neither ENTTY jobs nor the user's pairing code can change these destinations.
        port = {"ollama": 11434, "lmstudio": 1234}[service]
        return request_json(http.client.HTTPConnection("127.0.0.1", port, timeout=timeout),
                            method, path, payload)

    def detect(self):
        models = {}
        for service, path in (("ollama", "/api/tags"), ("lmstudio", "/api/v1/models")):
            try:
                rows = self._send(service, "GET", path, None, 1).get("models")
            except ConnectionError:
                continue
            if not isinstance(rows, list):
                continue
            for row in rows[:256]:
                if not isinstance(row, dict):
                    continue
                if service == "ollama":
                    name = row.get("name") or row.get("model")
                    if (row.get("remote_host") or row.get("remote_model") or row.get("size")==0 or
                            not isinstance(name, str) or name.lower().endswith((":cloud", "-cloud", ":latest-cloud"))):
                        continue
                    details = row.get("details")
                    if isinstance(details, dict) and details.get("format") == "cloud":
                        continue
                    candidates = [name]
                else:
                    if row.get("type") != "llm" or row.get("format") not in {"gguf", "mlx"}:
                        continue
                    instances = row.get("loaded_instances")
                    candidates = ([item.get("id") for item in instances if isinstance(item, dict)]
                                  if isinstance(instances, list) and instances else [row.get("key")])
                for name in candidates:
                    if isinstance(name, str):
                        model = Model(service, name)
                        if MODEL_PATTERN.fullmatch(model.id) and "://" not in name and not name.startswith("/"):
                            models[model.id] = model
        return tuple(sorted(models.values(), key=lambda model: model.label.casefold()))

    def generate(self, model, offer, timeout):
        system, prompt = offer.get("system"), offer.get("prompt")
        if not isinstance(system, str) or not isinstance(prompt, str) or len(system) > 12000 or len(prompt) > 48000:
            raise BadAnswer()
        schema = supported_schema(offer.get("schema"))
        messages = [{"role": "system", "content": system}, {"role": "user", "content": prompt}]
        cap = 96 if schema["required"] == ["answer"] and schema["properties"].get("answer", {}).get("enum") == ["ready"] else 1024
        if model.service == "ollama":
            result = self._send("ollama", "POST", "/api/chat", {"model": model.name, "messages": messages,
                                "format": schema, "stream": False, "options": {"num_predict": cap}}, timeout)
            message = result.get("message")
        else:
            result = self._send("lmstudio", "POST", "/v1/chat/completions",
                                {"model": model.name, "messages": messages, "stream": False, "max_tokens": cap,
                                 "response_format": {"type": "json_schema", "json_schema": {"name": "entty_reply",
                                                     "strict": True, "schema": schema}}}, timeout)
            choices = result.get("choices")
            message = choices[0].get("message") if isinstance(choices, list) and choices and isinstance(choices[0], dict) else None
        if not isinstance(message, dict) or message.get("tool_calls"):
            raise BadAnswer()
        return validated_reply(message.get("content"), schema)
