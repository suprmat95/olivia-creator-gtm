"""Client finto al posto di ApifyClient: registra le chiamate, restituisce item preparati."""


class FakeRun:
    def __init__(self, run_id, status, cost, settled):
        self.id, self.status, self.default_dataset_id = run_id, status, run_id
        self.charged_event_counts = {"result": 1}
        self.accounted_charged_event_counts = {"result": 1 if settled else 0}
        self.usage_total_usd = cost if settled else 0.0

    def model_dump(self, **_):
        return {"id": self.id, "status": self.status}


class FakeClient:
    """`responder(actor_id, run_input) -> items`; di default restituisce sempre `items`.

    `settle_after`: quante riletture del run servono prima che il costo sia contabilizzato.
    """

    def __init__(self, items=(), *, status="SUCCEEDED", cost=0.12, settle_after=0, responder=None):
        self.calls, self.reads = [], 0
        self.status, self.cost, self.settle_after = status, cost, settle_after
        self._responder = responder or (lambda actor_id, run_input: list(items))
        self._datasets = {}

    def actor(self, actor_id):
        self._actor_id = actor_id
        return self

    def call(self, **kwargs):
        self.calls.append((self._actor_id, kwargs))
        run_id = f"run{len(self.calls)}"
        self._datasets[run_id] = self._responder(self._actor_id, kwargs["run_input"])
        return FakeRun(run_id, self.status, self.cost, settled=self.settle_after == 0)

    def dataset(self, dataset_id):
        self._dataset_id = dataset_id
        return self

    def iterate_items(self, limit):
        return iter(self._datasets[self._dataset_id][:limit])

    def run(self, run_id):
        self._run_id = run_id
        return self

    def get(self):
        self.reads += 1
        return FakeRun(self._run_id, self.status, self.cost, self.reads >= self.settle_after)
