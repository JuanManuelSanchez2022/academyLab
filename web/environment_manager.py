"""Administrador central de sesiones y recursos compartidos.

No conoce WSL, Python ni laboratorios: delega en adaptadores. El vencimiento se
calcula y aplica en el servidor. Los recursos compartidos se apagan solo cuando
no quedan leases ni consumidores legacy.
"""

import json
import sqlite3
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from environment_adapters import AdapterRegistry, default_registry

OFFLINE = "OFFLINE"
STARTING = "STARTING"
ONLINE = "ONLINE"
STOPPING = "STOPPING"
EXPIRED = "EXPIRED"
ERROR = "ERROR"

DEFAULT_POLICY = {
    "max_seconds": 60 * 60,
    "warning_first_seconds": 5 * 60,
    "warning_second_seconds": 60,
    "heartbeat_seconds": 45,
    "heartbeat_grace_seconds": 120,
    "starting_timeout_seconds": 60,
    "stop_attempts": 5,
    "stop_backoff_seconds": 5,
}


@dataclass
class EnvironmentSession:
    session_id: str
    learner_id: str
    course_id: str
    environment_type: str
    resource_id: str = None
    lease_id: str = None
    status: str = STARTING
    started_at: float = field(default_factory=time.time)
    expires_at: float = 0.0
    last_activity_at: float = field(default_factory=time.time)
    last_heartbeat_at: float = 0.0
    disconnected_at: float = None
    renewal_count: int = 0
    shutdown_reason: str = ""
    stop_attempts: int = 0
    next_retry_at: float = 0.0
    last_error: str = ""
    policy: dict = field(default_factory=dict)

    def to_dict(self):
        return {
            "session_id": self.session_id,
            "learner_id": self.learner_id,
            "course_id": self.course_id,
            "environment_type": self.environment_type,
            "resource_id": self.resource_id,
            "lease_id": self.lease_id,
            "status": self.status,
            "started_at": self.started_at,
            "expires_at": self.expires_at,
            "last_activity_at": self.last_activity_at,
            "last_heartbeat_at": self.last_heartbeat_at,
            "disconnected_at": self.disconnected_at,
            "renewal_count": self.renewal_count,
            "shutdown_reason": self.shutdown_reason,
            "stop_attempts": self.stop_attempts,
            "next_retry_at": self.next_retry_at,
            "last_error": self.last_error,
        }


class SharedResource:
    def __init__(self, resource_id, adapter, course_id, environment_type):
        self.resource_id = resource_id
        self.adapter = adapter
        self.course_id = course_id
        self.environment_type = environment_type
        self.state = OFFLINE
        self.leases = {}
        self.legacy = set()
        self.stop_attempts = 0
        self.next_retry_at = 0.0
        self.last_error = ""
        self.stop_in_progress = False
        self.lock = threading.RLock()

    def consumer_count(self):
        return len(self.leases) + len(self.legacy)

    def can_acquire(self):
        """Un recurso no acepta nuevos leases mientras un apagado está en curso
        (stop_in_progress) o si está en ERROR. OFFLINE y STOPPING son adquiribles
        para iniciar el recurso o cancelar un apagado pendiente."""
        return not self.stop_in_progress and self.state != ERROR


class SharedResourceManager:
    """Coordinación de un recurso compartido y sus leases.

    Orden de adquisición de locks (para evitar deadlocks):
    1. SharedResourceManager._lock (protege el diccionario de recursos)
    2. SharedResource.lock (protege leases, legacy, estado y bandera de apagado)
    Nunca se adquieren en orden inverso.
    """

    def __init__(self):
        self._resources = {}
        self._lock = threading.RLock()

    def resource(self, resource_id, adapter, course_id, environment_type):
        with self._lock:
            resource = self._resources.get(resource_id)
            if not resource:
                resource = SharedResource(resource_id, adapter, course_id, environment_type)
                self._resources[resource_id] = resource
            return resource

    def acquire(self, resource, session):
        """Adquiere un lease de forma atómica.

        Rechaza la adquisición si el recurso está siendo apagado (stop_in_progress)
        o si ya está en STOPPING/ERROR. Esto garantiza que un apagado obsoleto
        nunca pueda ejecutarse sobre un recurso recién adquirido.
        """
        lease_id = str(uuid.uuid4())
        with resource.lock:
            if not resource.can_acquire():
                return None
            resource.leases[lease_id] = session.session_id
            if resource.state == OFFLINE and resource.consumer_count() == 1:
                resource.state = STARTING
            elif resource.state == STOPPING and resource.consumer_count() == 1:
                # Cancelar apagado pendiente: el recurso sigue en ejecución.
                resource.state = ONLINE
                resource.stop_attempts = 0
                resource.next_retry_at = 0.0
                resource.last_error = ""
            return lease_id

    def release(self, resource, lease_id):
        with resource.lock:
            resource.leases.pop(lease_id, None)
            if resource.consumer_count() == 0 and resource.state in (ONLINE, STARTING):
                resource.state = STOPPING
                resource.stop_attempts = 0
                resource.next_retry_at = 0.0
                resource.last_error = ""
                return True
            return False

    def add_legacy(self, resource, consumer):
        with resource.lock:
            if resource.stop_in_progress:
                return
            resource.legacy.add(consumer)
            if resource.state in (OFFLINE, ERROR, STOPPING):
                resource.state = STARTING

    def remove_legacy(self, resource, consumer):
        with resource.lock:
            resource.legacy.discard(consumer)
            if resource.consumer_count() == 0 and resource.state in (ONLINE, STARTING):
                resource.state = STOPPING
                resource.stop_attempts = 0
                resource.next_retry_at = 0.0
                resource.last_error = ""
                return True
            return False

    def begin_stop(self, resource):
        """Marca el recurso como en proceso de apagado.

        Devuelve True solo si el recurso puede apagarse de forma segura:
        no hay leases activos, no hay consumidores legacy, y no hay otro
        apagado en curso. La marca se mantiene hasta que tick() finaliza.
        """
        with resource.lock:
            if resource.stop_in_progress:
                return False
            if resource.consumer_count() > 0:
                return False
            if resource.state not in (ONLINE, STARTING, STOPPING):
                return False
            resource.stop_in_progress = True
            return True

    def end_stop(self, resource, success, message=""):
        """Limpia la marca de apagado y actualiza el estado del recurso."""
        with resource.lock:
            resource.stop_in_progress = False
            if success:
                resource.state = OFFLINE
                resource.last_error = ""
                resource.stop_attempts = 0
                resource.next_retry_at = 0.0
            else:
                resource.stop_attempts += 1
                resource.last_error = message
                resource.next_retry_at = time.time() + 5
                if resource.stop_attempts >= 5:
                    resource.state = ERROR
                else:
                    resource.state = STOPPING

    def tick(self, now):
        for resource in list(self._resources.values()):
            with resource.lock:
                if resource.stop_in_progress:
                    continue
                if resource.state != STOPPING or resource.consumer_count() > 0 or now < resource.next_retry_at:
                    continue
                resource_id = resource.resource_id
                adapter = resource.adapter
                if not self.begin_stop(resource):
                    continue
            try:
                # Volver a validar bajo lock antes de apagar: otro hilo pudo
                # haber adquirido un lease tras la comprobación inicial.
                with resource.lock:
                    if resource.consumer_count() > 0:
                        resource.stop_in_progress = False
                        continue
                    if resource.state not in (STOPPING, STARTING):
                        resource.stop_in_progress = False
                        continue
                result = adapter.stop(resource_id)
                if result and result.ok:
                    self.end_stop(resource, True)
                else:
                    self.end_stop(resource, False, result.message if result else "stop_failed")
            except Exception as exc:
                self.end_stop(resource, False, str(exc))

    def state(self, resource_id):
        resource = self._resources.get(resource_id)
        return resource.state if resource else OFFLINE

    def acquire_stop_guarded(self, resource, session):
        """Intenta adquirir un lease bloqueando si hay un apagado en curso.

        Reintenta hasta un tiempo razonable para evitar que un apagado obsoleto
        apague un recurso recién adquirido.
        """
        deadline = time.time() + 2.0
        while time.time() < deadline:
            lease_id = self.acquire(resource, session)
            if lease_id is not None:
                return lease_id
            time.sleep(0.05)
        return None


class EnvironmentSessionManager:
    def __init__(self, database=None, registry: AdapterRegistry = None, autostart=True):
        self.database = Path(database) if database else Path(__file__).resolve().parent / "data" / "environment_sessions.sqlite3"
        self.registry = registry or default_registry()
        self.shared = SharedResourceManager()
        self._lock = threading.RLock()
        self._sessions = {}
        self._wakeup = threading.Event()
        self._stopped = False
        self._thread = None
        self._initialize_storage()
        self._recover()
        if autostart:
            self.start_supervisor()

    def _initialize_storage(self):
        self.database.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(str(self.database), timeout=5) as connection:
            connection.execute(
                "CREATE TABLE IF NOT EXISTS environment_session ("
                "session_id TEXT PRIMARY KEY, learner_id TEXT NOT NULL, course_id TEXT NOT NULL, "
                "environment_type TEXT NOT NULL, resource_id TEXT, lease_id TEXT, status TEXT NOT NULL, "
                "started_at REAL NOT NULL, expires_at REAL NOT NULL, last_activity_at REAL NOT NULL, "
                "last_heartbeat_at REAL, disconnected_at REAL, renewal_count INTEGER NOT NULL, "
                "shutdown_reason TEXT, stop_attempts INTEGER NOT NULL, next_retry_at REAL NOT NULL, "
                "last_error TEXT, policy TEXT NOT NULL)"
            )
            columns = {row[1] for row in connection.execute("PRAGMA table_info(environment_session)")}
            for column, definition in (
                ("lease_id", "TEXT"),
                ("stop_attempts", "INTEGER NOT NULL DEFAULT 0"),
                ("next_retry_at", "REAL NOT NULL DEFAULT 0.0"),
                ("last_error", "TEXT"),
            ):
                if column not in columns:
                    connection.execute(f"ALTER TABLE environment_session ADD COLUMN {column} {definition}")

    def _persist(self, session):
        with sqlite3.connect(str(self.database), timeout=5) as connection:
            connection.execute(
                "INSERT OR REPLACE INTO environment_session VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    session.session_id, session.learner_id, session.course_id, session.environment_type,
                    session.resource_id, session.lease_id, session.status, session.started_at,
                    session.expires_at, session.last_activity_at, session.last_heartbeat_at,
                    session.disconnected_at, session.renewal_count, session.shutdown_reason,
                    session.stop_attempts, session.next_retry_at, session.last_error,
                    json.dumps(session.policy),
                ),
            )

    def _recover(self):
        with sqlite3.connect(str(self.database), timeout=5) as connection:
            rows = connection.execute(
                "SELECT session_id, learner_id, course_id, environment_type, resource_id, lease_id, status, "
                "started_at, expires_at, last_activity_at, last_heartbeat_at, disconnected_at, renewal_count, "
                "shutdown_reason, stop_attempts, next_retry_at, last_error, policy FROM environment_session"
            ).fetchall()
        # Agrupar sesiones recuperables por recurso compartido para reconstruir leases.
        recoverable_by_resource = {}
        for row in rows:
            session = EnvironmentSession(
                session_id=row[0], learner_id=row[1], course_id=row[2], environment_type=row[3],
                resource_id=row[4], lease_id=row[5], status=row[6], started_at=row[7], expires_at=row[8],
                last_activity_at=row[9], last_heartbeat_at=row[10], disconnected_at=row[11],
                renewal_count=row[12], shutdown_reason=row[13] or "", stop_attempts=row[14],
                next_retry_at=row[15], last_error=row[16] or "", policy=json.loads(row[17] or "{}"),
            )
            if session.status in (ONLINE, STARTING):
                adapter = self.registry.get(session.course_id, session.environment_type)
                healthy = bool(adapter and adapter.health_check(session.resource_id))
                if not healthy:
                    session.status = EXPIRED
                    session.shutdown_reason = "reconciled_resource_missing"
                elif adapter and getattr(adapter, "shared", False) and session.resource_id:
                    # Solo reconstruir leases de sesiones que sigan siendo válidas.
                    recoverable_by_resource.setdefault(session.resource_id, []).append(session)
            with self._lock:
                self._sessions[session.session_id] = session
            self._persist(session)

        # Reconstruir leases en SharedResourceManager para recursos compartidos.
        for resource_id, sessions in recoverable_by_resource.items():
            # Encontrar el adaptador del recurso a partir de la primera sesión.
            adapter = None
            course_id = None
            environment_type = None
            for session in sessions:
                adapter = self.registry.get(session.course_id, session.environment_type)
                course_id = session.course_id
                environment_type = session.environment_type
                break
            if not adapter:
                continue
            resource = self.shared.resource(resource_id, adapter, course_id, environment_type)
            with resource.lock:
                resource.state = ONLINE
                resource.stop_attempts = 0
                resource.next_retry_at = 0.0
                resource.last_error = ""
                for session in sessions:
                    if session.status in (ONLINE, STARTING):
                        lease_id = str(uuid.uuid4())
                        resource.leases[lease_id] = session.session_id
                        session.lease_id = lease_id
                        self._persist(session)

    def start_supervisor(self):
        with self._lock:
            if self._thread and self._thread.is_alive():
                return
            self._stopped = False
            self._thread = threading.Thread(target=self._supervise, name="environment-supervisor", daemon=True)
            self._thread.start()

    def stop_supervisor(self):
        with self._lock:
            self._stopped = True
        self._wakeup.set()

    def _supervise(self):
        while True:
            with self._lock:
                if self._stopped:
                    return
                sessions = list(self._sessions.values())
            now = time.time()
            next_deadline = None
            try:
                self.shared.tick(now)
                for session in sessions:
                    deadline = self._deadline(session)
                    if deadline is not None and (next_deadline is None or deadline < next_deadline):
                        next_deadline = deadline
                    self._check(session, now)
            except Exception as exc:
                print(f"[environment] supervisor error: {exc}", flush=True)
            wait = 30.0
            if next_deadline is not None:
                wait = max(1.0, min(30.0, next_deadline - time.time()))
            self._wakeup.wait(wait)
            self._wakeup.clear()

    def _deadline(self, session):
        if session.status == ERROR:
            return session.next_retry_at or None
        if session.status not in (ONLINE, STARTING):
            return None
        if session.status == STARTING:
            return session.started_at + session.policy.get("starting_timeout_seconds", 60)
        deadlines = [session.expires_at]
        if session.last_heartbeat_at:
            deadlines.append(session.last_heartbeat_at + session.policy.get("heartbeat_grace_seconds", 120))
        return min(deadlines)

    def _check(self, session, now):
        with self._lock:
            if session.status == ERROR:
                # No reintentar si se agotaron los intentos configurados.
                if session.stop_attempts >= session.policy.get("stop_attempts", 5):
                    return
                if now >= session.next_retry_at:
                    self._stop_locked(session, "retry")
                return
            if session.status not in (ONLINE, STARTING):
                return
            if session.status == STARTING and now - session.started_at > session.policy.get("starting_timeout_seconds", 60):
                self._stop_locked(session, "starting_timeout")
                return
            if session.status == ONLINE and now >= session.expires_at:
                self._stop_locked(session, "expired")
                return
            if session.status == ONLINE and session.last_heartbeat_at and now - session.last_heartbeat_at > session.policy.get("heartbeat_grace_seconds", 120):
                session.disconnected_at = session.disconnected_at or session.last_heartbeat_at
                self._stop_locked(session, "heartbeat_lost")

    def _policy(self, environment_type, course_id):
        policy = dict(DEFAULT_POLICY)
        adapter = self.registry.get(course_id, environment_type)
        policy.update(getattr(adapter, "policy", {}) or {})
        return policy

    def _active_for(self, learner_id, course_id, environment_type):
        for session in self._sessions.values():
            if (session.learner_id == learner_id and session.course_id == course_id
                    and session.environment_type == environment_type
                    and session.status in (STARTING, ONLINE, STOPPING)):
                return session
        return None

    def start(self, learner_id, course_id, environment_type=None):
        adapter = self.registry.for_course(course_id, environment_type)
        if adapter is None:
            types = self.registry.environments_for_course(course_id)
            if not types:
                raise ValueError("El curso no requiere un entorno administrado.")
            raise ValueError("Debe indicar environment_type. Opciones: " + ", ".join(types))
        environment_type = adapter.environment_type
        with self._lock:
            existing = self._active_for(learner_id, course_id, environment_type)
            if existing:
                return existing
            session = EnvironmentSession(
                session_id=str(uuid.uuid4()), learner_id=learner_id, course_id=course_id,
                environment_type=environment_type, policy=self._policy(environment_type, course_id),
            )
            session.expires_at = session.started_at + session.policy["max_seconds"]
            self._sessions[session.session_id] = session
            self._persist(session)
        if adapter.shared:
            resource = self.shared.resource(adapter.environment_type, adapter, course_id, environment_type)
            with resource.lock:
                if resource.state in (OFFLINE, ERROR):
                    try:
                        result = adapter.start(session)
                        if not result.ok:
                            raise ValueError(result.message or "start_failed")
                        resource.state = ONLINE
                        resource.last_error = ""
                    except Exception as exc:
                        resource.state = ERROR
                        resource.last_error = str(exc)
                        with self._lock:
                            session.status = ERROR
                            session.last_error = str(exc)
                            session.shutdown_reason = "start_failed"
                            self._persist(session)
                        return session
                session.resource_id = resource.resource_id
                # Usar adquisición protegida contra apagados concurrentes.
                lease_id = self.shared.acquire_stop_guarded(resource, session)
                if lease_id is None:
                    with self._lock:
                        session.status = ERROR
                        session.last_error = "El recurso está siendo apagado; reintente iniciar la sesión."
                        session.shutdown_reason = "resource_stopping"
                        self._persist(session)
                    return session
            with self._lock:
                session.lease_id = lease_id
                session.status = ONLINE
                session.last_heartbeat_at = time.time()
                self._persist(session)
            self._wakeup.set()
            return session
        try:
            result = adapter.start(session)
            with self._lock:
                if not result.ok:
                    session.status = ERROR
                    session.shutdown_reason = result.message or "start_failed"
                else:
                    session.resource_id = result.resource_id
                    session.status = ONLINE
                    session.last_heartbeat_at = time.time()
                self._persist(session)
        except Exception as exc:
            with self._lock:
                session.status = ERROR
                session.last_error = str(exc)
                session.shutdown_reason = "start_failed"
                self._persist(session)
        self._wakeup.set()
        return session

    def get(self, learner_id, session_id):
        with self._lock:
            session = self._sessions.get(session_id)
            return session if session and session.learner_id == learner_id else None

    def status(self, learner_id, session_id=None, course_id=None, environment_type=None):
        with self._lock:
            session = None
            if session_id:
                session = self.get(learner_id, session_id)
            elif course_id:
                for item in self._sessions.values():
                    if (item.learner_id == learner_id and item.course_id == course_id
                            and (environment_type is None or item.environment_type == environment_type)
                            and item.status in (STARTING, ONLINE, STOPPING)):
                        session = item
                        break
            if not session:
                return {"supported": self.registry.supported_course(course_id) if course_id else False, "session": None}
            return {"supported": True, "session": self._serialize(session)}

    def _serialize(self, session):
        now = time.time()
        remaining = max(0, int(session.expires_at - now)) if session.status in (ONLINE, STARTING) else 0
        warning = 0
        if session.status == ONLINE:
            if remaining <= session.policy.get("warning_second_seconds", 60):
                warning = 2
            elif remaining <= session.policy.get("warning_first_seconds", 300):
                warning = 1
        adapter = self.registry.get(session.course_id, session.environment_type)
        data = session.to_dict()
        data.update({
            "seconds_remaining": remaining,
            "warning_level": warning,
            "heartbeat_seconds": session.policy.get("heartbeat_seconds", 45),
            "requires_external_start": bool(getattr(adapter, "requires_external_start", False)),
            "shared": bool(getattr(adapter, "shared", False)),
            "server_time": now,
        })
        return data

    def renew(self, learner_id, session_id):
        with self._lock:
            session = self.get(learner_id, session_id)
            if not session:
                raise LookupError("Sesión no encontrada.")
            if session.status != ONLINE:
                raise ValueError("La sesión no está activa.")
            session.expires_at = time.time() + session.policy["max_seconds"]
            session.renewal_count += 1
            session.last_activity_at = time.time()
            self._persist(session)
            self._wakeup.set()
            return self._serialize(session)

    def heartbeat(self, learner_id, session_id):
        with self._lock:
            session = self.get(learner_id, session_id)
            if not session:
                raise LookupError("Sesión no encontrada.")
            if session.status == ONLINE:
                session.last_heartbeat_at = time.time()
                session.disconnected_at = None
                self._persist(session)
            return self._serialize(session)

    def activity(self, learner_id, session_id):
        with self._lock:
            session = self.get(learner_id, session_id)
            if not session:
                raise LookupError("Sesión no encontrada.")
            session.last_activity_at = time.time()
            self._persist(session)
            return self._serialize(session)

    def stop(self, learner_id, session_id, reason="manual"):
        with self._lock:
            session = self.get(learner_id, session_id)
            if not session:
                raise LookupError("Sesión no encontrada.")
            if session.status in (OFFLINE, EXPIRED):
                return self._serialize(session)
            self._stop_locked(session, reason)
            return self._serialize(session)

    def _stop_locked(self, session, reason):
        if session.status in (OFFLINE, EXPIRED):
            return
        if session.status == STOPPING and time.time() < session.next_retry_at:
            return
        adapter = self.registry.get(session.course_id, session.environment_type)
        session.status = STOPPING
        session.shutdown_reason = reason
        if adapter and adapter.shared and session.lease_id:
            resource = self.shared._resources.get(session.resource_id)
            if resource:
                self.shared.release(resource, session.lease_id)
            session.lease_id = None
            session.status = EXPIRED if reason in ("expired", "heartbeat_lost", "starting_timeout", "reconciled_resource_missing") else OFFLINE
            self._persist(session)
            self._wakeup.set()
            return
        self._persist(session)
        try:
            result = adapter.stop(session.resource_id) if adapter else None
            if result and result.ok:
                session.status = EXPIRED if reason in ("expired", "heartbeat_lost", "starting_timeout", "reconciled_resource_missing") else OFFLINE
                session.stop_attempts = 0
            else:
                self._fail_stop(session, result.message if result and result.message else "stop_failed")
        except Exception as exc:
            self._fail_stop(session, str(exc))
        if adapter:
            try:
                adapter.cleanup(session.resource_id)
            except Exception as exc:
                session.last_error = str(exc)
        self._persist(session)
        self._wakeup.set()

    def _fail_stop(self, session, message):
        session.stop_attempts += 1
        session.last_error = message
        session.next_retry_at = time.time() + session.policy.get("stop_backoff_seconds", 5)
        max_attempts = session.policy.get("stop_attempts", 5)
        if session.stop_attempts >= max_attempts:
            session.status = ERROR
            session.shutdown_reason = session.shutdown_reason or "stop_exhausted"
        else:
            session.status = ERROR

    def add_legacy(self, course_id, environment_type, consumer):
        adapter = self.registry.get(course_id, environment_type)
        if not adapter or not adapter.shared:
            return
        resource = self.shared.resource(environment_type, adapter, course_id, environment_type)
        self.shared.add_legacy(resource, consumer)
        self._wakeup.set()

    def remove_legacy(self, course_id, environment_type, consumer):
        adapter = self.registry.get(course_id, environment_type)
        if not adapter or not adapter.shared:
            return
        resource = self.shared._resources.get(environment_type)
        if resource:
            self.shared.remove_legacy(resource, consumer)
            self._wakeup.set()