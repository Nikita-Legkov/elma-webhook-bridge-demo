import tempfile
import unittest
from pathlib import Path

from app import init_db, list_requests, normalize_event, process_event


VALID = {
    "external_id": "ELMA-1",
    "title": "Проверить заявку",
    "status": "in_progress",
    "assignee": "Никита",
    "updated_at": "2026-08-09T10:00:00+05:00",
}


class BridgeTest(unittest.TestCase):
    def test_normalizes_and_upserts(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "test.db"
            init_db(database)
            process_event(VALID, database)
            process_event({**VALID, "status": "done"}, database)
            items = list_requests(database)
            self.assertEqual(1, len(items))
            self.assertEqual("Выполнена", items[0]["status"])

    def test_rejects_unknown_status(self):
        with self.assertRaises(ValueError):
            normalize_event({**VALID, "status": "lost"})


if __name__ == "__main__":
    unittest.main()
