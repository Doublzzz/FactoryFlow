"""Private local receipts for explicitly configured synthetic model demonstrations."""

import json
from uuid import UUID


class CheckEvidence:
    def __init__(self, root):
        self.root = root

    def __call__(self, record):
        run_id = str(UUID(record["run_id"]))
        self.root.mkdir(parents=True, exist_ok=True)
        with (self.root / f"{run_id}.json").open("x", encoding="utf-8") as output:
            json.dump(record, output, ensure_ascii=False, indent=2)
