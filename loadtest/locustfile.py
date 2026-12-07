"""PaperPilot load test (Locust). 25 users is the acceptance target on the CPU reference server.

    python loadtest/seed.py 25                       # once, creates loadtest+N accounts
    locust -f loadtest/locustfile.py --host http://localhost:8080 \\
           --users 25 --spawn-rate 5 --run-time 10m --headless --csv loadtest/results/run

Each simulated user signs in with its own account and mixes realistic actions: browsing
(dashboard, document list, pages, results), search, small uploads, chat questions (SSE),
comparisons and extractions. AI-backed requests are tagged "[AI]" so their latency (bound by
the CPU LLM) is reported separately from the API's own latency.
"""

import itertools
import os
import random
import time
import uuid

from locust import HttpUser, between, events, task

PASSWORD = os.environ.get("LOADTEST_PASSWORD", "loadtest-password-123")
_ids = itertools.count()
QUESTIONS = ["What is the total?", "Who is the vendor?", "When is payment due?",
             "What is the notice period?", "Summarise the payment terms."]
INVOICE = """TAX INVOICE
Vendor: Load Test Supplies LLC
Invoice No: LT-{n}
Invoice date: 03/04/2025
Currency: AED

Description | Qty | Unit price | Amount
Paper A4 | 10 | 25.00 | 250.00
Toner | 2 | 300.00 | 600.00

Subtotal: 850.00
VAT 5%: 42.50
Total due: AED 892.50
"""


class Reader(HttpUser):
    wait_time = between(2, 6)

    def on_start(self) -> None:
        self.n = next(_ids)
        r = self.client.post("/api/v1/auth/login", name="auth/login",
                             json={"email": f"loadtest+{self.n}@example.com", "password": PASSWORD})
        r.raise_for_status()
        self.client.headers["Authorization"] = f"Bearer {r.json()['access_token']}"
        self.docs: list[str] = []
        self.conv: str | None = None
        self._upload()  # every user owns at least two documents
        self._upload()

    # ------------------------------------------------------------------ helpers
    def _upload(self) -> None:
        body = INVOICE.format(n=uuid.uuid4().hex[:8]).encode()
        r = self.client.post("/api/v1/documents/upload", name="documents/upload",
                             files={"files": (f"inv-{uuid.uuid4().hex[:6]}.txt", body,
                                              "text/plain")})
        if r.status_code == 201:
            self.docs += [d["id"] for d in r.json()["documents"]]

    def _ready(self) -> list[str]:
        r = self.client.get("/api/v1/documents?status=READY&limit=50", name="documents?status")
        return [d["id"] for d in r.json().get("items", [])] if r.ok else []

    # ------------------------------------------------------------------ tasks
    @task(6)
    def browse(self) -> None:
        self.client.get("/api/v1/workspace/dashboard", name="workspace/dashboard")
        self.client.get("/api/v1/documents?limit=20", name="documents")
        if self.docs:
            d = random.choice(self.docs)
            self.client.get(f"/api/v1/documents/{d}", name="documents/{id}")
            self.client.get(f"/api/v1/documents/{d}/pages", name="documents/{id}/pages")

    @task(3)
    def lists(self) -> None:
        for path in ("comparisons", "extractions", "reports", "conversations"):
            self.client.get(f"/api/v1/{path}", name=path)

    @task(3)
    def search(self) -> None:
        self.client.post("/api/v1/search", name="search",
                         json={"query": random.choice(["total", "vendor", "payment", "toner"])})

    @task(1)
    def upload(self) -> None:
        self._upload()

    @task(2)
    def chat(self) -> None:
        ready = self._ready()
        if not ready:
            return
        if self.conv is None:
            r = self.client.post("/api/v1/conversations", name="conversations (create)",
                                 json={"document_ids": ready[:2]})
            if not r.ok:
                return
            self.conv = r.json()["id"]
        start = time.perf_counter()
        first = None
        with self.client.post(f"/api/v1/conversations/{self.conv}/messages", stream=True,
                              name="[AI] chat answer (full stream)", catch_response=True,
                              json={"content": random.choice(QUESTIONS)}) as r:
            for line in r.iter_lines():
                if first is None and line.startswith(b"event: token"):
                    first = time.perf_counter() - start
            if r.status_code == 409:  # one answer at a time per user — expected under load
                r.success()
        if first is not None:
            events.request.fire(request_type="SSE", name="[AI] chat time to first token",
                                response_time=first * 1000, response_length=0, exception=None,
                                context={})

    @task(1)
    def extract(self) -> None:
        ready = self._ready()
        if ready:
            r = self.client.post("/api/v1/extractions", name="[AI] extraction (queue)",
                                 json={"document_id": random.choice(ready),
                                       "schema_name": "invoice"})
            if r.ok:
                self.client.get(f"/api/v1/extractions/{r.json()['id']}", name="extractions/{id}")

    @task(1)
    def compare(self) -> None:
        ready = self._ready()
        if len(ready) >= 2:
            a, b = random.sample(ready, 2)
            self.client.post("/api/v1/comparisons", name="[AI] comparison (queue)",
                             json={"document_a_id": a, "document_b_id": b})
