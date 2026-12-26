"""A deterministic embedding provider on localhost, so that tests cover the real HTTP code."""

from __future__ import annotations

import json
import re
import threading
from functools import cache
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import numpy as np

DIMENSIONS = 4096


@cache
def _word(word: str, model: str) -> np.ndarray:
    seed = int.from_bytes(f"{model}:{word}".encode(), "little") % (2**63)
    return np.random.default_rng(seed).standard_normal(DIMENSIONS)


def embed(text: str, model: str = "qwen", jitter: float = 0.0) -> np.ndarray:
    """Texts that share words are similar. Another model gives unrelated vectors."""
    words = re.findall(r"\w+", text.partition("Query:")[2].lower() or text.lower()) or ["?"]
    vector = np.sum([_word(w, model) for w in words], axis=0)
    vector = vector / np.linalg.norm(vector)
    if jitter:
        noise = _word(text, "noise")
        vector = vector + jitter * noise / np.linalg.norm(noise)
    return vector


class FakeProvider:
    def __init__(self) -> None:
        self.requests: list[dict] = []  # provider, model, texts, authorization
        self.failures: list[tuple[int, dict]] = []  # answers to give before the real ones
        self.behaviour = {"tensorx": {}, "nanogpt": {"jitter": 0.08}}
        self.reject: str | None = None  # refuse any batch with this in a text
        self.dimensions = DIMENSIONS
        self.fail_after: int | None = None  # number of successful requests before a 500
        self._lock = threading.Lock()
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                name = self.path.split("/")[1]
                with outer._lock:
                    status, headers, answer = outer._answer(name, body, self.headers.get("Authorization"))
                data = json.dumps(answer).encode()
                self.send_response(status)
                for key, value in headers.items():
                    self.send_header(key, value)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args) -> None:
                pass

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self._server.serve_forever, daemon=True).start()

    def url(self, name: str) -> str:
        return f"http://127.0.0.1:{self._server.server_port}/{name}/embeddings"

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()

    def _answer(self, name: str, body: dict, authorization: str | None):
        texts = body["input"]
        self.requests.append({"provider": name, "model": body["model"], "texts": texts, "auth": authorization})
        if self.failures:
            status, headers = self.failures.pop(0)
            return status, headers, {"error": {"message": f"failure {status}, key was {authorization}"}}
        if self.fail_after is not None:
            if self.fail_after == 0:
                return 500, {}, {"error": {"message": "out of order"}}
            self.fail_after -= 1
        if self.reject and any(self.reject in t for t in texts):
            return 400, {}, {"error": {"message": "input too long"}}
        vectors = [embed(t, **self.behaviour[name])[: self.dimensions] for t in texts]
        data = [{"index": i, "embedding": [round(x, 6) for x in v.tolist()]} for i, v in enumerate(vectors)]
        return 200, {}, {"data": data[::-1], "model": body["model"]}

    @property
    def texts(self) -> list[str]:
        """Every text that was sent, without the probes."""
        from shiori.space import PROBES

        return [t for r in self.requests for t in r["texts"] if t not in PROBES]

    def forget(self) -> None:
        self.requests.clear()
