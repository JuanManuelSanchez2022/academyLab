import json
import tempfile
import threading
import unittest
import uuid
import sys
from http.cookiejar import CookieJar
from pathlib import Path
from urllib.request import HTTPCookieProcessor, Request, build_opener
from http.server import ThreadingHTTPServer

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import platform_server
import progress_store
from environment_adapters import AdapterRegistry, EnvironmentAdapter, AdapterResult
from environment_manager import EnvironmentSessionManager


class ApiAdapter(EnvironmentAdapter):
    environment_type = "fake"
    course_ids = ("linux",)

    def start(self, session):
        return AdapterResult(True, "res-api", "ok")

    def stop(self, resource_id):
        return AdapterResult(True, None, "ok")


class EnvironmentApiTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        progress_store.DATABASE = Path(self.temp.name) / "progress.sqlite3"
        progress_store.initialize()
        registry = AdapterRegistry()
        registry.register(ApiAdapter())
        platform_server._environment_manager = EnvironmentSessionManager(
            database=Path(self.temp.name) / "env.sqlite3", registry=registry, autostart=False
        )
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), platform_server.Handler)
        self.server.daemon_threads = True
        platform_server.PORT = self.server.server_address[1]
        self.origin = f"http://127.0.0.1:{platform_server.PORT}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.client_a = build_opener(HTTPCookieProcessor(CookieJar()))
        self.client_b = build_opener(HTTPCookieProcessor(CookieJar()))

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)
        platform_server._environment_manager.stop_supervisor()
        platform_server._environment_manager = None
        self.temp.cleanup()

    def _request(self, client, path, payload=None):
        data = None if payload is None else json.dumps(payload).encode()
        request = Request(self.origin + path, data=data)
        if data is not None:
            request.add_header("Content-Type", "application/json")
            request.add_header("Origin", self.origin)
        try:
            with client.open(request, timeout=5) as response:
                return response.status, json.loads(response.read().decode())
        except Exception as exc:
            return getattr(exc, "code", 0), getattr(exc, "read", lambda: b"{}")()

    def _enroll(self, client):
        self._request(client, "/api/learning/session")
        self._request(client, "/api/learning/start-course", {"course_id": "linux"})

    def test_start_status_renew_heartbeat_stop(self):
        self._enroll(self.client_a)
        status, payload = self._request(
            self.client_a, "/api/environment/start", {"course_id": "linux"}
        )
        self.assertEqual(status, 200)
        session_id = payload["result"]["session_id"]
        self.assertEqual(payload["result"]["status"], "ONLINE")
        status, payload = self._request(
            self.client_a, "/api/environment/status?course_id=linux"
        )
        self.assertEqual(payload["session"]["session_id"], session_id)
        status, payload = self._request(
            self.client_a, "/api/environment/renew", {"course_id": "linux", "session_id": session_id}
        )
        self.assertEqual(payload["result"]["renewal_count"], 1)
        status, payload = self._request(
            self.client_a,
            "/api/environment/heartbeat",
            {"course_id": "linux", "session_id": session_id},
        )
        self.assertEqual(status, 200)
        status, payload = self._request(
            self.client_a, "/api/environment/stop", {"course_id": "linux", "session_id": session_id}
        )
        self.assertEqual(payload["result"]["status"], "OFFLINE")

    def test_payload_learner_id_is_ignored(self):
        self._enroll(self.client_a)
        fake_learner_id = str(uuid.uuid4())
        status, payload = self._request(
            self.client_a,
            "/api/environment/start",
            {"course_id": "linux", "learner_id": fake_learner_id},
        )
        self.assertEqual(status, 200)
        session_id = payload["result"]["session_id"]
        # El learner_id devuelto no debe ser el falsificado del payload.
        self.assertNotEqual(payload["result"]["learner_id"], fake_learner_id)
        # La sesión debe encontrarse con la identidad autenticada, no con la del payload.
        real_learner_id = payload["result"]["learner_id"]
        session = platform_server._environment_manager.get(real_learner_id, session_id)
        self.assertIsNotNone(session)
        self.assertEqual(session.learner_id, real_learner_id)
        # Con el learner_id falsificado no se debe encontrar la sesión (aislamiento).
        self.assertIsNone(
            platform_server._environment_manager.get(fake_learner_id, session_id)
        )
        # Otro alumno no puede acceder a esta sesión.
        self._enroll(self.client_b)
        status, _ = self._request(
            self.client_b,
            "/api/environment/renew",
            {"course_id": "linux", "session_id": session_id},
        )
        self.assertEqual(status, 404)
        status, _ = self._request(
            self.client_b,
            "/api/environment/stop",
            {"course_id": "linux", "session_id": session_id},
        )
        self.assertEqual(status, 404)

    def test_other_learner_cannot_stop_session(self):
        self._enroll(self.client_a)
        _, payload = self._request(self.client_a, "/api/environment/start", {"course_id": "linux"})
        session_id = payload["result"]["session_id"]
        self._enroll(self.client_b)
        status, _ = self._request(
            self.client_b,
            "/api/environment/stop",
            {"course_id": "linux", "session_id": session_id},
        )
        self.assertEqual(status, 404)

    def test_unenrolled_course_rejected(self):
        self._enroll(self.client_a)
        status, _ = self._request(
            self.client_a,
            "/api/environment/start",
            {"course_id": "nonexistent"},
        )
        self.assertEqual(status, 403)

    def test_unregistered_environment_type_rejected(self):
        self._enroll(self.client_a)
        status, _ = self._request(
            self.client_a,
            "/api/environment/start",
            {"course_id": "linux", "environment_type": "nonexistent"},
        )
        self.assertEqual(status, 400)

    def test_other_learner_cannot_renew(self):
        self._enroll(self.client_a)
        _, payload = self._request(self.client_a, "/api/environment/start", {"course_id": "linux"})
        session_id = payload["result"]["session_id"]
        self._enroll(self.client_b)
        status, _ = self._request(
            self.client_b,
            "/api/environment/renew",
            {"course_id": "linux", "session_id": session_id},
        )
        self.assertEqual(status, 404)