"""Isolate route functions to test without starting MongoDB, Redis or ML models."""

import ast
from datetime import datetime, timedelta
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock
import uuid


ROUTES = {
    "station",
    "add_environment",
    "get_environment",
    "add_movement",
    "add_movement_image",
    "handle_movement",
    "search_Movements",
    "addValidation",
    "add_feed",
    "get_feed",
}


class StationExistenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        source = Path(__file__).resolve().parents[1] / "api.py"
        tree = ast.parse(source.read_text(encoding="utf-8"), filename=str(source))
        functions = []
        for node in tree.body:
            if isinstance(node, ast.FunctionDef) and node.name in ROUTES:
                node.decorator_list = []
                functions.append(node)
        cls.route_code = compile(
            ast.Module(body=functions, type_ignores=[]), str(source), "exec"
        )

    def setUp(self):
        self.stations = MagicMock()
        self.stations.find_one.return_value = None
        self.db = MagicMock()
        self.request = SimpleNamespace(
            method="POST",
            args=SimpleNamespace(get=lambda key, default=None: default),
            headers={},
            form={},
            files={},
            get_json=MagicMock(return_value=None),
        )
        self.dependencies = {
            name: MagicMock()
            for name in (
                "audios", "videos", "imagesSet", "q", "q_priority",
                "videoAnalysis", "videoAnalysisImage", "deleteMovement",
                "saveEnvironment", "saveFeed", "saveValidation",
                "get_authenticated_user", "moderation_visibility_filter",
                "ensure_station_key",
            )
        }
        self.namespace = {
            "stations": self.stations,
            "db": self.db,
            "request": self.request,
            "json": json,
            "jsonify": lambda value=None, **kwargs: kwargs if kwargs else value,
            "datetime": datetime,
            "timedelta": timedelta,
            "uuid": uuid,
            "host": "https://example.org",
            **self.dependencies,
        }
        exec(self.route_code, self.namespace)

    def test_unknown_stations_have_no_side_effects(self):
        cases = [
            ("station", method, ("missing",)) for method in ("GET", "PUT", "DELETE")
        ] + [
            ("add_environment", "POST", ("missing",)),
            ("get_environment", "GET", ("missing",)),
            ("add_movement", "POST", ("missing",)),
            ("add_movement_image", "POST", ("missing",)),
            ("handle_movement", "GET", ("missing", "movement")),
            ("handle_movement", "DELETE", ("missing", "movement")),
            ("search_Movements", "GET", ("missing",)),
            ("addValidation", "PUT", ("missing", "movement")),
            ("add_feed", "POST", ("missing",)),
            ("get_feed", "GET", ("missing",)),
        ]
        for name, method, args in cases:
            with self.subTest(route=name, method=method):
                self.request.method = method
                body, status = self.namespace[name](*args)
                self.assertEqual(status, 404)
                self.assertEqual(
                    body, "not found" if name == "station" else "Station not found"
                )
                self.stations.find_one.assert_called_with(
                    {"station_id": "missing"}, {"_id": False}
                )
                self.assertEqual(self.db.mock_calls, [])
                for dependency in self.dependencies.values():
                    self.assertEqual(dependency.mock_calls, [])
                self.assertEqual(self.stations.update_one.mock_calls, [])
                self.assertEqual(self.stations.delete_one.mock_calls, [])
                self.request.get_json.assert_not_called()

    def test_existing_station_movement_uploads(self):
        for route in ("add_movement", "add_movement_image"):
            for station_type in ("observer", "test", "exhibit"):
                with self.subTest(route=route, station_type=station_type):
                    self.setUp()
                    self.stations.find_one.return_value = {
                        "type": station_type,
                        "advancedSettings": {"deleteMinutes": 5},
                    }
                    payload = {
                        "start_date": "2026-10-11 11:36:24",
                        "end_date": "2026-10-11 11:36:50",
                        "weight": 10,
                        "audio": "audio",
                        "video": "video",
                        "images": ["image"],
                        "environment": {"date": "2026-10-11 11:36:24"},
                    }
                    self.request.form = {"json": json.dumps(payload)}
                    self.request.files = {
                        key: object() for key in ("audio", "video", "image")
                    }
                    self.dependencies["audios"].save.return_value = "audio.wav"
                    self.dependencies["videos"].save.return_value = "video.mp4"
                    self.dependencies["imagesSet"].save.return_value = "image.jpg"
                    response, status = self.namespace[route]("existing")
                    self.assertEqual(status, 200)
                    collection = self.db.__getitem__.return_value
                    collection.insert_one.assert_called_once()
                    movement = collection.insert_one.call_args.args[0]
                    self.assertEqual(movement["station_id"], "existing")
                    self.assertEqual(movement["mov_id"], response["id"])
                    self.assertEqual(movement["video"], "pending")
                    self.assertEqual(movement["start_date"], payload["start_date"])
                    self.assertEqual(
                        movement["environment"]["date"], payload["environment"]["date"]
                    )
                    self.dependencies["q_priority"].enqueue.assert_called_once()
                    expected_job = (
                        "videoAnalysis" if route == "add_movement"
                        else "videoAnalysisImage"
                    )
                    expected_args = (
                            self.dependencies[expected_job],
                            "video.mp4" if route == "add_movement" else ["image.jpg"],
                            response["id"], "existing", movement,
                    )
                    if route == "add_movement":
                        expected_args += (None,)
                    self.assertEqual(
                        self.dependencies["q_priority"].enqueue.call_args.args,
                        expected_args,
                    )
                    self.stations.find_one.assert_called_once()
                    scheduled_queue = (
                        self.dependencies["q"] if route == "add_movement"
                        else self.dependencies["q_priority"]
                    )
                    self.assertEqual(
                        scheduled_queue.enqueue_in.call_count,
                        0 if station_type == "observer" else 1,
                    )

    def test_existing_station_measurement_uploads(self):
        for route, worker in (
            ("add_environment", "saveEnvironment"), ("add_feed", "saveFeed")
        ):
            with self.subTest(route=route):
                self.setUp()
                self.stations.find_one.return_value = {"type": "observer"}
                payload = {"date": "2026-10-11 11:36:24"}
                self.request.get_json.return_value = payload
                response, status = self.namespace[route]("existing")
                self.assertEqual(status, 200)
                self.dependencies["q"].enqueue.assert_called_once_with(
                    self.dependencies[worker], payload, response["id"], "existing"
                )

    def test_existing_empty_station_reads_return_empty_lists(self):
        for route in ("get_environment", "get_feed", "search_Movements"):
            with self.subTest(route=route):
                self.setUp()
                self.stations.find_one.return_value = {"type": "observer"}
                self.dependencies["moderation_visibility_filter"].return_value = {}
                self.db.__getitem__.return_value.find.return_value.sort.return_value = []
                self.assertEqual(self.namespace[route]("existing"), ([], 200))

    def test_missing_movement_in_existing_station_returns_404(self):
        for route in ("handle_movement", "addValidation"):
            with self.subTest(route=route):
                self.setUp()
                self.stations.find_one.return_value = {"type": "observer"}
                self.request.method = "GET" if route == "handle_movement" else "PUT"
                self.request.get_json.return_value = {"validation": {}}
                self.db.__getitem__.return_value.find.return_value = []
                body, status = self.namespace[route]("existing", "missing")
                self.assertEqual(status, 404)
                self.assertIn(body.lower(), ("not found",))
                self.dependencies["q_priority"].enqueue.assert_not_called()

    def test_existing_station_payload_errors_remain_400(self):
        for route in (
            "add_movement", "add_movement_image", "add_environment", "add_feed"
        ):
            with self.subTest(route=route):
                self.setUp()
                self.stations.find_one.return_value = {"type": "observer"}
                self.request.form = {"json": "{}"}
                self.request.get_json.return_value = {}
                _, status = self.namespace[route]("existing")
                self.assertEqual(status, 400)
                self.assertEqual(self.db.mock_calls, [])
                for name in ("audios", "videos", "imagesSet", "q", "q_priority"):
                    self.assertEqual(self.dependencies[name].mock_calls, [])


if __name__ == "__main__":
    unittest.main()
