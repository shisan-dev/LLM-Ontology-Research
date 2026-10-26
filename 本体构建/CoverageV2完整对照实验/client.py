"""File queue client; credential-free, deterministic replay, no hidden network retry."""

import hashlib
from pathlib import Path
import time
from harness import read, save


class QueueClient:
    def __init__(self, model, prefix, output, timeout=900):
        self.model = model
        self.prefix = prefix
        self.output = Path(output)
        self.counter = 0
        self.ids = []
        self.timeout = timeout

    def complete(self, prompt, max_tokens=12288, temperature=0.1):
        self.counter += 1
        rid = f"{self.prefix}-{self.counter:03d}"
        self.ids.append(rid)
        directory = self.output / "transport/requests" / rid
        request = {
            "job_id": self.prefix,
            "model": self.model,
            "prompt": prompt,
            "max_tokens": max_tokens,
            "temperature": 0.1,
        }
        path = directory / "request.json"
        if path.exists():
            if read(path) != request:
                raise RuntimeError(
                    "Resume prompt changed; refuse duplicate state dispatch"
                )
        else:
            save(path, request)
        deadline = time.monotonic() + self.timeout
        while not (directory / "response.json").exists():
            if (self.output / "transport/halt.json").exists():
                raise RuntimeError(
                    "Transport halted: "
                    + read(self.output / "transport/halt.json")["reason"]
                )
            if time.monotonic() > deadline:
                raise TimeoutError(
                    "Unknown dispatch outcome; preserve request, never blindly resend"
                )
            time.sleep(0.1)
        response = read(directory / "response.json")
        if response.get("error"):
            raise RuntimeError(response["error"])
        return response["raw"], response["meta"]
