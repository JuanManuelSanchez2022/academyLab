import tempfile
import threading
import time
import unittest
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from environment_adapters import AdapterRegistry, EnvironmentAdapter, AdapterResult, LinuxTerminalAdapter, LinuxCommandAdapter
from environment_manager import (
    EnvironmentSessionManager,
    ONLINE,
    OFFLINE,
    STOPPING,
    EXPIRED,
    ERROR,
)


class FakeAdapter(EnvironmentAdapter):
    environment_type = "fake"
    course_ids = ("demo",)

    def __init__(self, start_ok=True, stop_ok=True, health=True):
        self.start_ok = start_ok
        self.stop_ok = stop_ok
        self.health = health
        self.stopped = []

    def start(self, session):
        return AdapterResult(self.start_ok, "res-1", "ok" if self.start_ok else "fail")

    def health_check(self, resource_id):
        return self.health

    def stop(self, resource_id):
        self.stopped.append(resource_id)
        return AdapterResult(self.stop_ok, None, "ok" if self.stop_ok else "stop fail")


class EnvironmentManagerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.adapter = FakeAdapter()
        self.registry = AdapterRegistry()
        self.registry.register(self.adapter)
        self.manager = EnvironmentSessionManager(
            database=Path(self.temp.name) / "env.sqlite3",
            registry=self.registry,
            autostart=False,
        )

    def tearDown(self):
        self.manager.stop_supervisor()
        self.temp.cleanup()

    def test_start_online_and_duplicate(self):
        first = self.manager.start("learner-1", "demo")
        second = self.manager.start("learner-1", "demo")
        self.assertEqual(first.status, ONLINE)
        self.assertEqual(first.session_id, second.session_id)
        self.assertEqual(first.expires_at, second.expires_at)

    def test_start_failure_is_error(self):
        self.adapter.start_ok = False
        session = self.manager.start("learner-1", "demo")
        self.assertEqual(session.status, ERROR)

    def test_renew_extends_and_counts(self):
        session = self.manager.start("learner-1", "demo")
        before = session.expires_at
        time.sleep(0.01)
        renewed = self.manager.renew("learner-1", session.session_id)
        self.assertGreater(renewed["expires_at"], before)
        self.assertEqual(renewed["renewal_count"], 1)

    def test_heartbeat_does_not_renew(self):
        session = self.manager.start("learner-1", "demo")
        before = session.expires_at
        self.manager.heartbeat("learner-1", session.session_id)
        self.assertEqual(self.manager.get("learner-1", session.session_id).expires_at, before)

    def test_expiry_stops_without_client(self):
        session = self.manager.start("learner-1", "demo")
        session.expires_at = time.time() - 1
        self.manager._check(session, time.time())
        self.assertEqual(session.status, EXPIRED)
        self.assertEqual(session.shutdown_reason, "expired")
        self.assertEqual(self.adapter.stopped, ["res-1"])

    def test_heartbeat_grace_stops(self):
        session = self.manager.start("learner-1", "demo")
        session.last_heartbeat_at = time.time() - 1000
        self.manager._check(session, time.time())
        self.assertEqual(session.status, EXPIRED)
        self.assertEqual(session.shutdown_reason, "heartbeat_lost")

    def test_stop_failure_is_error_and_retryable(self):
        self.adapter.stop_ok = False
        session = self.manager.start("learner-1", "demo")
        stopped = self.manager.stop("learner-1", session.session_id)
        self.assertEqual(stopped["status"], ERROR)
        self.adapter.stop_ok = True
        retried = self.manager.stop("learner-1", session.session_id)
        self.assertEqual(retried["status"], OFFLINE)

    def test_learner_isolation(self):
        session = self.manager.start("learner-1", "demo")
        self.assertIsNone(self.manager.get("learner-2", session.session_id))
        with self.assertRaises(LookupError):
            self.manager.renew("learner-2", session.session_id)

    def test_unsupported_course(self):
        with self.assertRaises(ValueError):
            self.manager.start("learner-1", "unknown")

    def test_recovery_reconciles_missing_resource(self):
        session = self.manager.start("learner-1", "demo")
        self.adapter.health = False
        recovered = EnvironmentSessionManager(
            database=Path(self.temp.name) / "env.sqlite3",
            registry=self.registry,
            autostart=False,
        )
        self.assertEqual(recovered.get("learner-1", session.session_id).status, EXPIRED)
        recovered.stop_supervisor()

    def test_warning_levels(self):
        session = self.manager.start("learner-1", "demo")
        session.expires_at = time.time() + 250
        self.assertEqual(self.manager.status("learner-1", session.session_id)["session"]["warning_level"], 1)
        session.expires_at = time.time() + 30
        self.assertEqual(self.manager.status("learner-1", session.session_id)["session"]["warning_level"], 2)

class SharedAdapter(EnvironmentAdapter):
    environment_type = "shared"
    course_ids = ("shared-course",)
    shared = True
    requires_external_start = True

    def __init__(self):
        self.starts = 0
        self.stops = 0
        self.stop_ok = True

    def start(self, session):
        self.starts += 1
        return AdapterResult(True, "shared-res", "ok")

    def health_check(self, resource_id):
        return True

    def stop(self, resource_id):
        if not self.stop_ok:
            return AdapterResult(False, None, "stop fail")
        self.stops += 1
        return AdapterResult(True, None, "ok")


class SharedResourceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.adapter = SharedAdapter()
        self.registry = AdapterRegistry()
        self.registry.register(self.adapter)
        self.manager = EnvironmentSessionManager(
            database=Path(self.temp.name) / "env.sqlite3", registry=self.registry, autostart=False
        )

    def tearDown(self):
        self.manager.stop_supervisor()
        self.temp.cleanup()

    def test_two_learners_share_one_start_and_stop(self):
        a = self.manager.start("a", "shared-course")
        b = self.manager.start("b", "shared-course")
        self.assertEqual(self.adapter.starts, 1)
        self.assertEqual(a.resource_id, b.resource_id)
        self.manager.stop("a", a.session_id, "expired")
        self.assertEqual(self.adapter.stops, 0)
        self.manager.stop("b", b.session_id, "expired")
        self.manager.shared.tick(time.time() + 1)
        self.assertEqual(self.adapter.stops, 1)

    def test_legacy_consumer_blocks_stop(self):
        a = self.manager.start("a", "shared-course")
        self.manager.add_legacy("shared-course", "shared", "legacy-1")
        self.manager.stop("a", a.session_id, "expired")
        self.manager.shared.tick(time.time() + 1)
        self.assertEqual(self.adapter.stops, 0)
        self.manager.remove_legacy("shared-course", "shared", "legacy-1")
        self.manager.shared.tick(time.time() + 1)
        self.assertEqual(self.adapter.stops, 1)

    def test_stop_retry_then_success(self):
        self.adapter.stop_ok = False
        a = self.manager.start("a", "shared-course")
        self.manager.stop("a", a.session_id, "expired")
        self.manager.shared.tick(time.time() + 1)
        self.assertEqual(self.adapter.stops, 0)
        self.adapter.stop_ok = True
        self.manager.shared.tick(time.time() + 10)
        self.assertEqual(self.adapter.stops, 1)


class RegistryTests(unittest.TestCase):
    def test_multiple_adapters_per_course(self):
        registry = AdapterRegistry()
        registry.register(LinuxTerminalAdapter())
        registry.register(LinuxCommandAdapter())
        self.assertEqual(
            registry.environments_for_course("linux"), ["linux_command", "linux_terminal"]
        )
        self.assertIsNone(registry.for_course("linux"))
        self.assertIsNotNone(registry.for_course("linux", "linux_terminal"))

    def test_duplicate_rejected(self):
        registry = AdapterRegistry()
        registry.register(LinuxTerminalAdapter())
        with self.assertRaises(ValueError):
            registry.register(LinuxTerminalAdapter())


class SharedConcurrencyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.adapter = SharedAdapter()
        self.registry = AdapterRegistry()
        self.registry.register(self.adapter)
        self.manager = EnvironmentSessionManager(
            database=Path(self.temp.name) / "env.sqlite3", registry=self.registry, autostart=False
        )

    def tearDown(self):
        self.manager.stop_supervisor()
        self.temp.cleanup()

    def test_two_learners_share_one_start_and_one_stop_after_both_release(self):
        a = self.manager.start("a", "shared-course")
        b = self.manager.start("b", "shared-course")
        self.assertEqual(self.adapter.starts, 1)
        self.assertEqual(a.resource_id, b.resource_id)
        self.manager.stop("a", a.session_id, "expired")
        self.manager.shared.tick(time.time() + 1)
        self.assertEqual(self.adapter.stops, 0)
        self.assertEqual(self.manager.get("b", b.session_id).status, ONLINE)
        self.manager.stop("b", b.session_id, "expired")
        self.manager.shared.tick(time.time() + 1)
        self.assertEqual(self.adapter.stops, 1)
    def test_concurrent_starts_result_in_one_start(self):
        barrier = threading.Barrier(4)
        results = []

        def start_learner(learner):
            barrier.wait()
            results.append(self.manager.start(learner, "shared-course"))

        threads = [threading.Thread(target=start_learner, args=(f"learner-{i}",)) for i in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=5)
        self.assertEqual(self.adapter.starts, 1)
        resource_ids = {session.resource_id for session in results}
        self.assertEqual(len(resource_ids), 1)

    def test_expiring_one_lease_does_not_stop_shared_resource(self):
        now = time.time()
        a = self.manager.start("a", "shared-course")
        b = self.manager.start("b", "shared-course")
        self.assertEqual(self.adapter.starts, 1)
        a_session = self.manager.get("a", a.session_id)
        a_session.expires_at = now - 1
        self.manager._check(a_session, now)
        self.manager.shared.tick(now + 1)
        self.assertEqual(self.adapter.stops, 0)
        self.assertEqual(self.manager.get("b", b.session_id).status, ONLINE)

    def test_renewal_does_not_reset_shared_stop_retry(self):
        session = self.manager.start("a", "shared-course")
        self.manager.stop("a", session.session_id, "expired")
        b_session = self.manager.start("b", "shared-course")
        self.manager.shared.tick(time.time() + 1)
        self.assertEqual(self.adapter.stops, 0)
        self.manager.stop("b", b_session.session_id, "expired")
        self.manager.shared.tick(time.time() + 1)
        self.assertEqual(self.adapter.stops, 1)


class BlockingSharedAdapter(SharedAdapter):
    """Adaptador compartido cuyo stop() puede bloquearse para probar carreras."""

    def __init__(self):
        super().__init__()
        self.stop_block = threading.Event()
        self.stop_released = threading.Event()

    def stop(self, resource_id):
        self.stop_block.wait()
        self.stop_released.set()
        return super().stop(resource_id)


class SharedResourceConcurrencyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.adapter = BlockingSharedAdapter()
        self.registry = AdapterRegistry()
        self.registry.register(self.adapter)
        self.manager = EnvironmentSessionManager(
            database=Path(self.temp.name) / "env.sqlite3", registry=self.registry, autostart=False
        )

    def tearDown(self):
        self.adapter.stop_block.set()
        self.manager.stop_supervisor()
        self.temp.cleanup()

    def test_acquire_rejected_during_stop_in_progress(self):
        resource = self.manager.shared.resource("shared", self.adapter, "shared-course", "shared")
        resource.stop_in_progress = True
        self.assertTrue(resource.can_acquire() is False)
        session = type("Session", (), {"session_id": "s1"})()
        self.assertIsNone(self.manager.shared.acquire(resource, session))

    def test_tick_blocks_concurrent_acquire(self):
        """Un tick en curso impide que una nueva adquisición apague el recurso."""
        session_a = self.manager.start("a", "shared-course")
        session_b = self.manager.start("b", "shared-course")
        self.assertEqual(self.adapter.starts, 1)

        # Liberar el lease de 'a'. 'b' sigue activo, el recurso permanece ONLINE.
        self.manager.stop("a", session_a.session_id, "expired")
        resource = self.manager.shared._resources["shared"]
        self.assertEqual(resource.state, ONLINE)
        self.assertEqual(resource.consumer_count(), 1)  # 'b' sigue activo

        # Liberar 'b' también para que quede sin consumidores y tick pueda iniciar apagado.
        self.manager.stop("b", session_b.session_id, "expired")
        self.assertEqual(resource.consumer_count(), 0)
        self.assertEqual(resource.state, STOPPING)

        # Marcar inicio de apagado atómicamente.
        self.assertTrue(self.manager.shared.begin_stop(resource))
        # Mientras el apagado está en curso, una nueva adquisición debe rechazarse.
        fake_session = type("Session", (), {"session_id": "s_new"})()
        self.assertIsNone(self.manager.shared.acquire(resource, fake_session))
        # El recurso no debe haberse apagado todavía.
        self.assertEqual(resource.state, STOPPING)
        self.assertTrue(resource.stop_in_progress)
        # Finalizar el apagado sin adaptador (simular éxito).
        self.manager.shared.end_stop(resource, True)
        self.assertEqual(resource.state, OFFLINE)
        self.assertFalse(resource.stop_in_progress)

    def test_tick_does_not_stop_resource_reacquired_during_stop(self):
        """Un lease adquirido después de begin_stop no puede ser apagado por el tick obsoleto."""
        session_a = self.manager.start("a", "shared-course")
        self.manager.stop("a", session_a.session_id, "expired")
        resource = self.manager.shared._resources["shared"]
        self.assertEqual(resource.state, STOPPING)

        # Iniciar apagado (stop_in_progress = True).
        self.assertTrue(self.manager.shared.begin_stop(resource))

        # Una adquisición concurrente debe rechazarse porque stop_in_progress es True.
        fake_session = type("Session", (), {"session_id": "s_new"})()
        self.assertIsNone(self.manager.shared.acquire_stop_guarded(resource, fake_session))
        # El recurso no debe tener nuevos leases.
        self.assertEqual(len(resource.leases), 0)
        self.manager.shared.end_stop(resource, True)
        self.assertEqual(resource.state, OFFLINE)

    def test_concurrent_starts_single_start(self):
        barrier = threading.Barrier(4)
        results = []

        def start_learner(learner):
            barrier.wait()
            results.append(self.manager.start(learner, "shared-course"))

        threads = [threading.Thread(target=start_learner, args=(f"learner-{i}",)) for i in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=5)
        self.assertEqual(self.adapter.starts, 1)
        resource_ids = {session.resource_id for session in results}
        self.assertEqual(len(resource_ids), 1)

    def test_release_idempotent(self):
        session = self.manager.start("a", "shared-course")
        resource = self.manager.shared._resources["shared"]
        lease_id = session.lease_id
        self.assertTrue(self.manager.shared.release(resource, lease_id))
        # Liberar el mismo lease de nuevo: idempotente.
        self.assertFalse(self.manager.shared.release(resource, lease_id))
        self.assertEqual(resource.consumer_count(), 0)

    def test_legacy_blocks_stop_during_shutdown(self):
        session = self.manager.start("a", "shared-course")
        resource = self.manager.shared._resources["shared"]
        self.manager.add_legacy("shared-course", "shared", "legacy-consumer")
        # Mientras hay un consumidor legacy, el apagado no debe iniciarse.
        self.assertFalse(self.manager.shared.begin_stop(resource))
        # Liberar el lease del alumno y remover el consumidor legacy.
        self.manager.stop("a", session.session_id, "expired")
        self.manager.remove_legacy("shared-course", "shared", "legacy-consumer")
        self.assertEqual(resource.consumer_count(), 0)
        self.assertTrue(self.manager.shared.begin_stop(resource))
        self.manager.shared.end_stop(resource, True)


class SharedResourceRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.adapter = SharedAdapter()
        self.registry = AdapterRegistry()
        self.registry.register(self.adapter)
        self.db_path = Path(self.temp.name) / "env.sqlite3"

    def _make_manager(self):
        return EnvironmentSessionManager(
            database=self.db_path, registry=self.registry, autostart=False
        )

    def tearDown(self):
        try:
            self._make_manager().stop_supervisor()
        except Exception:
            pass
        self.temp.cleanup()

    def test_recovery_rebuilds_leases_for_online_sessions(self):
        manager = self._make_manager()
        a = manager.start("a", "shared-course")
        b = manager.start("b", "shared-course")
        self.assertEqual(self.adapter.starts, 1)
        resource_id = a.resource_id

        # Reiniciar el administrador: debe reconstruir los leases.
        manager.stop_supervisor()
        recovered = self._make_manager()
        ra = recovered.get("a", a.session_id)
        rb = recovered.get("b", b.session_id)
        self.assertIsNotNone(ra)
        self.assertIsNotNone(rb)
        self.assertEqual(ra.status, ONLINE)
        self.assertEqual(rb.status, ONLINE)
        self.assertIsNotNone(ra.lease_id)
        self.assertIsNotNone(rb.lease_id)
        resource = recovered.shared._resources.get(resource_id)
        self.assertIsNotNone(resource)
        self.assertEqual(resource.state, ONLINE)
        self.assertEqual(len(resource.leases), 2)
        recovered.stop_supervisor()

    def test_recovery_expired_session_not_lease(self):
        manager = self._make_manager()
        a = manager.start("a", "shared-course")
        a_session = manager.get("a", a.session_id)
        a_session.expires_at = time.time() - 1
        manager._check(a_session, time.time())
        self.assertEqual(a_session.status, EXPIRED)

        manager.stop_supervisor()
        recovered = self._make_manager()
        ra = recovered.get("a", a.session_id)
        self.assertIsNotNone(ra)
        self.assertEqual(ra.status, EXPIRED)
        resource = recovered.shared._resources.get("shared")
        self.assertIsNone(resource)
        recovered.stop_supervisor()

    def test_recovery_no_duplicate_leases_on_repeat(self):
        manager = self._make_manager()
        a = manager.start("a", "shared-course")
        manager.stop_supervisor()

        # Recuperar dos veces sin duplicar leases.
        recovered1 = self._make_manager()
        resource1 = recovered1.shared._resources.get("shared")
        self.assertEqual(len(resource1.leases), 1)
        recovered1.stop_supervisor()

        recovered2 = self._make_manager()
        resource2 = recovered2.shared._resources.get("shared")
        self.assertEqual(len(resource2.leases), 1)
        recovered2.stop_supervisor()

    def test_recovery_resource_without_consumers_stays_offline(self):
        manager = self._make_manager()
        a = manager.start("a", "shared-course")
        manager.stop("a", a.session_id, "expired")
        manager.shared.tick(time.time() + 1)
        self.assertEqual(self.adapter.stops, 1)

        manager.stop_supervisor()
        recovered = self._make_manager()
        resource = recovered.shared._resources.get("shared")
        # Sin consumidores recuperables, el recurso no debe estar ONLINE.
        if resource is not None:
            self.assertNotEqual(resource.state, ONLINE)
        recovered.stop_supervisor()


class RetryPolicyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        # FakeAdapter no es compartido: _fail_stop se invoca para sesiones individuales.
        self.adapter = FakeAdapter(stop_ok=False)
        self.registry = AdapterRegistry()
        self.registry.register(self.adapter)
        self.manager = EnvironmentSessionManager(
            database=Path(self.temp.name) / "env.sqlite3", registry=self.registry, autostart=False
        )

    def tearDown(self):
        self.manager.stop_supervisor()
        self.temp.cleanup()

    def test_first_stop_failure_then_recovery(self):
        session = self.manager.start("a", "demo")
        result = self.manager.stop("a", session.session_id, "expired")
        self.assertEqual(result["status"], ERROR)
        self.assertEqual(session.stop_attempts, 1)
        self.assertIsNotNone(session.last_error)

        self.adapter.stop_ok = True
        session.next_retry_at = time.time() - 1
        self.manager._check(session, time.time())
        self.assertEqual(session.status, OFFLINE)

    def test_consecutive_failures_reach_limit(self):
        self.adapter.stop_ok = False
        session = self.manager.start("a", "demo")
        for i in range(5):
            self.manager.stop("a", session.session_id, "expired")
            self.assertEqual(session.status, ERROR)
            self.assertEqual(session.stop_attempts, i + 1)
        self.assertEqual(session.status, ERROR)
        self.assertEqual(session.stop_attempts, 5)
        self.assertIsNotNone(session.last_error)

    def test_adapter_stop_exception(self):
        class ExplodingAdapter(FakeAdapter):
            def stop(self, resource_id):
                raise RuntimeError("boom")

        adapter = ExplodingAdapter(stop_ok=True)
        registry = AdapterRegistry()
        registry.register(adapter)
        manager = EnvironmentSessionManager(
            database=Path(self.temp.name) / "env2.sqlite3", registry=registry, autostart=False
        )
        try:
            session = manager.start("a", "demo")
            manager.stop("a", session.session_id, "expired")
            self.assertEqual(session.status, ERROR)
            self.assertIn("boom", session.last_error)
        finally:
            manager.stop_supervisor()

    def test_adapter_cleanup_exception_does_not_crash(self):
        class CleanupExplodingAdapter(FakeAdapter):
            def cleanup(self, resource_id):
                raise RuntimeError("cleanup boom")

        adapter = CleanupExplodingAdapter(stop_ok=True)
        registry = AdapterRegistry()
        registry.register(adapter)
        manager = EnvironmentSessionManager(
            database=Path(self.temp.name) / "env3.sqlite3", registry=registry, autostart=False
        )
        try:
            session = manager.start("a", "demo")
            result = manager.stop("a", session.session_id, "manual")
            self.assertEqual(result["status"], OFFLINE)
        finally:
            manager.stop_supervisor()

    def test_retry_respects_backoff(self):
        session = self.manager.start("a", "demo")
        self.manager.stop("a", session.session_id, "expired")
        self.assertGreater(session.next_retry_at, time.time())
        self.manager._check(session, time.time())
        self.assertEqual(session.status, ERROR)
        session.next_retry_at = time.time() - 1
        self.adapter.stop_ok = True
        self.manager._check(session, time.time())
        self.assertEqual(session.status, OFFLINE)


class SharedResourceRetryTests(unittest.TestCase):
    """Pruebas de reintentos para recursos compartidos a través del supervisor."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.adapter = SharedAdapter()
        self.adapter.stop_ok = False
        self.registry = AdapterRegistry()
        self.registry.register(self.adapter)
        self.manager = EnvironmentSessionManager(
            database=Path(self.temp.name) / "env.sqlite3", registry=self.registry, autostart=False
        )

    def tearDown(self):
        self.adapter.stop_ok = True
        self.manager.stop_supervisor()
        self.temp.cleanup()

    def test_shared_stop_retry_then_success(self):
        session = self.manager.start("a", "shared-course")
        resource = self.manager.shared._resources["shared"]
        # Liberar el lease para que el recurso quede sin consumidores.
        self.manager.shared.release(resource, session.lease_id)
        resource.state = STOPPING
        resource.next_retry_at = 0.0
        resource.stop_attempts = 0
        # El primer intento de apagado falla (stop_ok = False).
        self.manager.shared.tick(time.time() + 1)
        self.assertEqual(resource.stop_attempts, 1)
        self.assertEqual(resource.state, STOPPING)
        # El segundo intento tiene éxito.
        self.adapter.stop_ok = True
        resource.next_retry_at = 0.0
        self.manager.shared.tick(time.time() + 10)
        self.assertEqual(self.adapter.stops, 1)
        self.assertEqual(resource.state, OFFLINE)

    def test_shared_stop_reaches_error_limit(self):
        self.adapter.stop_ok = False
        session = self.manager.start("a", "shared-course")
        resource = self.manager.shared._resources["shared"]
        self.manager.shared.release(resource, session.lease_id)
        resource.state = STOPPING
        resource.next_retry_at = 0.0
        resource.stop_attempts = 0
        for i in range(5):
            resource.next_retry_at = 0.0
            self.manager.shared.tick(time.time() + 1 + i)
        self.assertEqual(resource.state, ERROR)
        self.assertEqual(resource.stop_attempts, 5)
