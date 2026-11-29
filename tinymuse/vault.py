"""A tiny secrets vault. The model only ever sees a handle like
"vault:smtp". Tools resolve the handle at call time, inside Python, so the
secret never enters a prompt, a transcript or a log.

Storage here is a 0600 JSON file to keep the demo small. Use your OS
keychain or a real secrets manager in anything you deploy.
"""
import json
import os
from pathlib import Path


class Vault:
    def __init__(self, path: Path):
        self.path = path
        if not path.exists():
            path.write_text("{}")
            os.chmod(path, 0o600)

    def put(self, name, value):
        data = json.loads(self.path.read_text())
        data[name] = value
        self.path.write_text(json.dumps(data))
        os.chmod(self.path, 0o600)
        return f"vault:{name}"

    def handles(self):
        return [f"vault:{k}" for k in json.loads(self.path.read_text())]

    def resolve(self, handle):
        if not handle.startswith("vault:"):
            raise ValueError("not a vault handle")
        return json.loads(self.path.read_text())[handle[6:]]


def redact(text, vault: Vault):
    for h in vault.handles():
        secret = vault.resolve(h)
        if secret and secret in text:
            text = text.replace(secret, "[redacted]")
    return text
