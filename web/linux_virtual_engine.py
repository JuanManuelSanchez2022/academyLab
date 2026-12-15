"""Intérprete educativo restringido de terminal Linux.

Implementa un filesystem virtual puro sobre estructuras Python en memoria,
sin ejecutar shell externo y sin acceso al filesystem real
mediante rutas proporcionadas por el alumno.

Cada alumno (identificado por learner_id) tiene su propio árbol virtual
independiente y su archivo de persistencia JSON.

La coordinación de escritura es compartida por todas las instancias del motor
dentro del mismo proceso. No se garantiza concurrencia entre procesos
distintos: si se ejecutan varios procesos, deben coordinarse externamente.
"""

import json
import os
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

WEB_DIR = Path(__file__).resolve().parent
DATA_DIR = WEB_DIR / "data"
VIRTUAL_FS_DIR = DATA_DIR / "virtual_fs"

SCHEMA_VERSION = 1
MAX_NODES = 100
MAX_TOTAL_BYTES = 10 * 1024 * 1024  # 10 MB
MAX_FILE_BYTES = 1 * 1024 * 1024  # 1 MB por archivo
MAX_DEPTH = 10
MAX_NAME_LENGTH = 255
MAX_HISTORY = 200
MAX_OUTPUT = 12000
MAX_COMMAND_LENGTH = 512
MAX_ARGUMENTS = 50
MAX_ARGUMENT_LENGTH = 512
VIRTUAL_HOME = "/terminal"

ALLOWED_COMMANDS = {
    "pwd",
    "ls",
    "cd",
    "mkdir",
    "touch",
    "cat",
    "echo",
    "grep",
    "find",
    "head",
    "tail",
    "wc",
    "date",
    "id",
    "uname",
    "stat",
    "df",
    "du",
}

ALLOWED_OPTIONS = {
    "ls": {"-l", "-a", "-la", "-al"},
    "cd": set(),
    "mkdir": {"-p"},
    "touch": set(),
    "cat": set(),
    "echo": set(),
    "pwd": set(),
    "grep": {"-n", "-i", "-v"},
    "find": {"-maxdepth", "-type"},
    "head": {"-n"},
    "tail": {"-n"},
    "wc": {"-l", "-w", "-c"},
    "date": set(),
    "id": set(),
    "uname": set(),
    "stat": set(),
    "df": set(),
    "du": set(),
}

_FORBIDDEN_SHELL_CHARS = set(";|&()$`")


class VirtualLinuxError(Exception):
    """Error del motor virtual de terminal Linux."""


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def _validate_learner_id(value) -> str:
    if not isinstance(value, str):
        raise VirtualLinuxError("Identificador de alumno inválido.")
    try:
        parsed = uuid.UUID(value)
    except (ValueError, AttributeError) as exc:
        raise VirtualLinuxError("Identificador de alumno inválido.") from exc
    if str(parsed) != value.lower():
        raise VirtualLinuxError("Identificador de alumno inválido.")
    return str(parsed)


def _validate_name(name, allow_root: bool = False) -> None:
    if not isinstance(name, str):
        raise VirtualLinuxError("Nombre de nodo inválido.")
    if allow_root and name == "":
        return
    if not name or name in (".", ".."):
        raise VirtualLinuxError("Nombre de nodo inválido.")
    if len(name) > MAX_NAME_LENGTH:
        raise VirtualLinuxError("Nombre de nodo demasiado largo.")
    if "/" in name or "\x00" in name:
        raise VirtualLinuxError("Nombre de nodo inválido.")
    if any(ord(char) < 32 for char in name):
        raise VirtualLinuxError("Nombre de nodo inválido.")


def _validate_tree(node, depth: int = 0, is_root: bool = False):
    """Valida un nodo y devuelve (nodos, bytes) del subárbol.

    Los límites se aplican durante el recorrido para no construir árboles
    excesivamente grandes a partir de JSON manipulado.
    """
    if not isinstance(node, dict):
        raise VirtualLinuxError("El árbol virtual está corrupto.")
    if depth > MAX_DEPTH:
        raise VirtualLinuxError("La profundidad del árbol virtual excede el límite.")
    _validate_name(node.get("name"), allow_root=is_root)
    node_type = node.get("type")
    if node_type == "directory":
        children = node.get("children")
        if not isinstance(children, dict):
            raise VirtualLinuxError("Directorio virtual corrupto.")
        nodes = 1
        total_bytes = 0
        for child_name, child in children.items():
            _validate_name(child_name)
            if not isinstance(child, dict):
                raise VirtualLinuxError("Nodo virtual corrupto.")
            if child.get("name") != child_name:
                raise VirtualLinuxError("Nombre de nodo inconsistente.")
            child_nodes, child_bytes = _validate_tree(child, depth + 1)
            nodes += child_nodes
            total_bytes += child_bytes
            if nodes > MAX_NODES:
                raise VirtualLinuxError("Límite de nodos del filesystem excedido.")
            if total_bytes > MAX_TOTAL_BYTES:
                raise VirtualLinuxError("Límite de almacenamiento excedido.")
        return nodes, total_bytes
    if node_type == "file":
        content = node.get("content")
        if not isinstance(content, str):
            raise VirtualLinuxError("Archivo virtual corrupto.")
        size = len(content.encode("utf-8"))
        if size > MAX_FILE_BYTES:
            raise VirtualLinuxError("El archivo virtual excede el tamaño máximo.")
        declared = node.get("size")
        if declared is not None and declared != size:
            raise VirtualLinuxError("Tamaño de archivo inconsistente.")
        if size > MAX_TOTAL_BYTES:
            raise VirtualLinuxError("Límite de almacenamiento excedido.")
        return 1, size
    raise VirtualLinuxError("Tipo de nodo virtual no permitido.")


def _count_nodes(node) -> int:
    count = 1
    if isinstance(node, VirtualDirectory):
        for child in node.children.values():
            count += _count_nodes(child)
    return count


def _total_size(node) -> int:
    total = 0
    if isinstance(node, VirtualFile):
        total += node.size
    elif isinstance(node, VirtualDirectory):
        for child in node.children.values():
            total += _total_size(child)
    return total


def _iter_files(node):
    if isinstance(node, VirtualFile):
        yield node
    elif isinstance(node, VirtualDirectory):
        for child in node.children.values():
            yield from _iter_files(child)


def _depth_of(node) -> int:
    depth = 0
    current = node
    while current.parent is not None:
        depth += 1
        current = current.parent
    return depth


class VirtualNode:
    """Nodo base del árbol virtual."""

    def __init__(self, name: str, parent=None):
        self.name = name
        self.parent = parent
        self.created_at = _now_iso()
        self.modified_at = _now_iso()

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "created_at": self.created_at,
            "modified_at": self.modified_at,
        }


class VirtualDirectory(VirtualNode):
    """Directorio virtual con diccionario de hijos."""

    def __init__(self, name: str, parent=None):
        super().__init__(name, parent)
        self.children: dict[str, VirtualNode] = {}

    def to_dict(self) -> dict:
        data = super().to_dict()
        data["type"] = "directory"
        data["children"] = {
            name: child.to_dict() for name, child in self.children.items()
        }
        return data

    @classmethod
    def from_dict(cls, data: dict, parent=None):
        node = cls(data["name"], parent)
        node.created_at = data.get("created_at", _now_iso())
        node.modified_at = data.get("modified_at", _now_iso())
        for name, child_data in data.get("children", {}).items():
            if child_data.get("type") == "directory":
                node.children[name] = VirtualDirectory.from_dict(child_data, node)
            else:
                node.children[name] = VirtualFile.from_dict(child_data, node)
        return node


class VirtualFile(VirtualNode):
    """Archivo virtual con contenido."""

    def __init__(self, name: str, parent=None, content: str = ""):
        super().__init__(name, parent)
        self.content = content

    @property
    def size(self) -> int:
        return len(self.content.encode("utf-8"))

    def to_dict(self) -> dict:
        data = super().to_dict()
        data["type"] = "file"
        data["content"] = self.content
        data["size"] = self.size
        return data

    @classmethod
    def from_dict(cls, data: dict, parent=None):
        node = cls(data["name"], parent, data.get("content", ""))
        node.created_at = data.get("created_at", _now_iso())
        node.modified_at = data.get("modified_at", _now_iso())
        return node


class _Token:
    """Token del parser: conserva si el texto estaba entre comillas."""

    __slots__ = ("value", "quoted")

    def __init__(self, value: str, quoted: bool):
        self.value = value
        self.quoted = quoted


class VirtualPathResolver:
    """Resuelve rutas exclusivamente sobre el árbol virtual del alumno."""

    def __init__(self, root: VirtualDirectory):
        self.root = root

    def resolve(self, path: str, cwd: VirtualDirectory) -> VirtualNode | None:
        """Resuelve una ruta absoluta o relativa a un nodo virtual.

        Rechaza rutas que intenten escapar de la raíz virtual.
        """
        if not isinstance(path, str) or not path:
            return None

        parts = self._split_path(path)

        if path.startswith("/"):
            current = self.root
        else:
            current = cwd

        for part in parts:
            if part == "" or part == ".":
                continue
            if part == "..":
                if current.parent is None:
                    return None  # Intento de escapar de la raíz virtual
                current = current.parent
                continue
            if not isinstance(current, VirtualDirectory):
                return None
            if part not in current.children:
                return None
            current = current.children[part]

        return current

    def resolve_directory(self, path: str, cwd: VirtualDirectory) -> VirtualDirectory | None:
        node = self.resolve(path, cwd)
        if isinstance(node, VirtualDirectory):
            return node
        return None

    def resolve_file(self, path: str, cwd: VirtualDirectory) -> VirtualFile | None:
        node = self.resolve(path, cwd)
        if isinstance(node, VirtualFile):
            return node
        return None

    def _split_path(self, path: str) -> list[str]:
        """Divide una ruta en componentes, preservando rutas absolutas."""
        return path.split("/")

    def normalize_cwd_for_display(self, cwd: VirtualDirectory) -> str:
        """Construye la ruta virtual absoluta para mostrar."""
        parts = []
        current = cwd
        while current is not None:
            if current.name == "":
                break
            parts.append(current.name)
            current = current.parent
        parts.reverse()
        return "/" + "/".join(parts)


class VirtualFilesystem:
    """Árbol virtual de un alumno con límites de almacenamiento."""

    def __init__(self, learner_id: str):
        self.learner_id = _validate_learner_id(learner_id)
        self.root = VirtualDirectory("")
        self.root.name = ""
        self.terminal = VirtualDirectory("terminal", self.root)
        self.root.children["terminal"] = self.terminal
        self.cwd = self.terminal

    def to_dict(self) -> dict:
        return {
            "learner_id": self.learner_id,
            "filesystem": self.root.to_dict(),
            "cwd": VirtualPathResolver(self.root).normalize_cwd_for_display(self.cwd),
            "total_nodes": _count_nodes(self.root),
            "total_bytes": _total_size(self.root),
        }

    @classmethod
    def from_dict(cls, data: dict):
        if not isinstance(data, dict):
            raise VirtualLinuxError("Estado del filesystem inválido.")
        learner_id = _validate_learner_id(data.get("learner_id"))
        fs_data = data.get("filesystem")
        _validate_tree(fs_data, depth=0, is_root=True)
        fs = cls(learner_id)
        fs.root = VirtualDirectory.from_dict(fs_data, None)
        fs.root.name = ""
        terminal = fs.root.children.get("terminal")
        if not isinstance(terminal, VirtualDirectory):
            raise VirtualLinuxError("El filesystem virtual no contiene el directorio terminal.")
        fs.terminal = terminal
        cwd_value = data.get("cwd", VIRTUAL_HOME)
        if not isinstance(cwd_value, str):
            raise VirtualLinuxError("Directorio de trabajo inválido.")
        resolver = VirtualPathResolver(fs.root)
        cwd = resolver.resolve(cwd_value, fs.terminal)
        if not isinstance(cwd, VirtualDirectory):
            raise VirtualLinuxError("El directorio de trabajo guardado no es válido.")
        fs.cwd = cwd
        declared_nodes = data.get("total_nodes")
        declared_bytes = data.get("total_bytes")
        nodes = _count_nodes(fs.root)
        total_bytes = _total_size(fs.root)
        if declared_nodes is not None and declared_nodes != nodes:
            raise VirtualLinuxError("Total de nodos inconsistente.")
        if declared_bytes is not None and declared_bytes != total_bytes:
            raise VirtualLinuxError("Total de bytes inconsistente.")
        fs._enforce_limits()
        return fs

    def _enforce_limits(self):
        nodes = _count_nodes(self.root)
        if nodes > MAX_NODES:
            raise VirtualLinuxError("Límite de nodos del filesystem excedido.")
        if _total_size(self.root) > MAX_TOTAL_BYTES:
            raise VirtualLinuxError("Límite de almacenamiento excedido.")
        for node in _iter_files(self.root):
            if node.size > MAX_FILE_BYTES:
                raise VirtualLinuxError("Límite de tamaño de archivo excedido.")


class SessionState:
    """Estado de sesión de un alumno: CWD, historial y timestamps."""

    def __init__(self, learner_id: str):
        self.learner_id = _validate_learner_id(learner_id)
        self.cwd_path = VIRTUAL_HOME
        self.history: list[str] = []
        self.created_at = _now_iso()
        self.updated_at = _now_iso()

    def to_dict(self) -> dict:
        return {
            "learner_id": self.learner_id,
            "cwd": self.cwd_path,
            "history": self.history,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }

    @classmethod
    def from_dict(cls, data: dict):
        if not isinstance(data, dict):
            raise VirtualLinuxError("Estado de sesión inválido.")
        learner_id = _validate_learner_id(data.get("learner_id"))
        state = cls(learner_id)
        cwd = data.get("cwd", VIRTUAL_HOME)
        if not isinstance(cwd, str):
            raise VirtualLinuxError("Directorio de trabajo inválido.")
        state.cwd_path = cwd
        history = data.get("history", [])
        if not isinstance(history, list) or any(not isinstance(item, str) for item in history):
            raise VirtualLinuxError("Historial de sesión inválido.")
        state.history = history[:MAX_HISTORY]
        created_at = data.get("created_at", _now_iso())
        updated_at = data.get("updated_at", _now_iso())
        if not isinstance(created_at, str) or not isinstance(updated_at, str):
            raise VirtualLinuxError("Fechas de sesión inválidas.")
        state.created_at = created_at
        state.updated_at = updated_at
        return state

    def add_history(self, command: str):
        self.history.append(command)
        if len(self.history) > MAX_HISTORY:
            self.history = self.history[-MAX_HISTORY:]
        self.updated_at = _now_iso()


class _LockEntry:
    """Lock por alumno con conteo de referencias para liberación segura."""

    __slots__ = ("lock", "refs")

    def __init__(self):
        self.lock = threading.Lock()
        self.refs = 0


# Coordinación compartida por todas las instancias del motor que operen sobre
# el mismo archivo de persistencia. El alcance es el proceso actual: no se
# garantiza concurrencia entre procesos distintos.
_REGISTRY_LOCK = threading.Lock()
_SHARED_LOCKS: dict[str, _LockEntry] = {}
MAX_CACHE_ENTRIES = 128
MAX_LOCK_ENTRIES = 512
MAX_TMP_AGE_SECONDS = 24 * 60 * 60


def _acquire_shared_lock(learner_id: str) -> _LockEntry:
    """Registra una referencia y devuelve el lock compartido del alumno.

    El llamador debe tomar entry.lock (no reentrante) y liberar la referencia
    con _release_shared_lock al terminar.

    El registro tiene un límite acotado (MAX_LOCK_ENTRIES). Cuando se supera,
    se evictan solo entradas inactivas (sin referencias y sin lock tomado).
    Nunca se elimina un lock en uso.
    """
    with _REGISTRY_LOCK:
        entry = _SHARED_LOCKS.get(learner_id)
        if entry is None:
            if len(_SHARED_LOCKS) >= MAX_LOCK_ENTRIES:
                victim = None
                for candidate_id, candidate_entry in _SHARED_LOCKS.items():
                    if candidate_entry.refs <= 0 and not candidate_entry.lock.locked():
                        victim = candidate_id
                        break
                if victim is not None:
                    _SHARED_LOCKS.pop(victim, None)
                else:
                    raise VirtualLinuxError("Registro de locks temporalmente saturado.")
            entry = _LockEntry()
            _SHARED_LOCKS[learner_id] = entry
        entry.refs += 1
    return entry


def _release_shared_lock(learner_id: str, entry: _LockEntry):
    """Libera la referencia; elimina la entrada solo si no queda nadie."""
    with _REGISTRY_LOCK:
        current = _SHARED_LOCKS.get(learner_id)
        if current is entry:
            entry.refs -= 1
            if entry.refs <= 0:
                _SHARED_LOCKS.pop(learner_id, None)


class VirtualLinuxEngine:
    """Motor educativo de terminal Linux sobre filesystem virtual.

    Opera exclusivamente sobre estructuras Python en memoria y persistencia
    JSON controlada por el servidor. No utiliza ejecución de shell externo ni
    acceso al filesystem real.
    """

    def __init__(self):
        self._filesystems: dict[str, VirtualFilesystem] = {}
        self._sessions: dict[str, SessionState] = {}
        # Alias compartido: todas las instancias del proceso usan el mismo
        # registro de locks por alumno.
        self._locks: dict[str, _LockEntry] = _SHARED_LOCKS
        self._global_lock = _REGISTRY_LOCK
        self._fs_json: dict[str, dict] = {}

    # ------------------------------------------------------------------
    # Persistencia
    # ------------------------------------------------------------------
    def _learner_path(self, learner_id: str) -> Path:
        _validate_learner_id(learner_id)
        return VIRTUAL_FS_DIR / f"{learner_id}.json"

    def _backup_path(self, learner_id: str) -> Path:
        return self._learner_path(learner_id).with_suffix(".json.bak")

    def _ensure_dir(self):
        VIRTUAL_FS_DIR.mkdir(parents=True, exist_ok=True)

    def _tmp_path(self, path: Path) -> Path:
        """Temporal único por operación para evitar colisiones."""
        token = f"{os.getpid()}-{threading.get_ident()}-{uuid.uuid4().hex}"
        return path.with_name(f"{path.name}.{token}.tmp")

    def _cleanup_stale_tmp(self, path: Path):
        """Elimina temporales huérfanos antiguos sin usarlos como estado."""
        try:
            now = datetime.now(timezone.utc).timestamp()
            for candidate in path.parent.glob(f"{path.name}.*.tmp"):
                try:
                    if now - candidate.stat().st_mtime > MAX_TMP_AGE_SECONDS:
                        candidate.unlink()
                except OSError:
                    continue
        except OSError:
            pass

    def _atomic_write(self, path: Path, content: str, update_backup: bool = True):
        """Escritura atómica: el principal nunca queda ausente.

        El backup se actualiza con un temporal propio y reemplazo atómico.
        Con update_backup=False se restaura el principal sin tocar el backup.
        """
        self._ensure_dir()
        self._cleanup_stale_tmp(path)
        tmp_path = self._tmp_path(path)
        bak_path = path.with_suffix(path.suffix + ".bak")
        bak_tmp = self._tmp_path(bak_path)
        try:
            with tmp_path.open("w", encoding="utf-8", newline="\n") as handle:
                handle.write(content)
                handle.flush()
                os.fsync(handle.fileno())
            if update_backup and path.exists():
                previous = path.read_bytes()
                with bak_tmp.open("wb") as backup:
                    backup.write(previous)
                    backup.flush()
                    os.fsync(backup.fileno())
                os.replace(bak_tmp, bak_path)
            os.replace(tmp_path, path)
            try:
                dir_fd = os.open(path.parent, os.O_RDONLY)
                try:
                    os.fsync(dir_fd)
                finally:
                    os.close(dir_fd)
            except OSError:
                pass
        finally:
            for leftover in (tmp_path, bak_tmp):
                if leftover.exists():
                    try:
                        leftover.unlink()
                    except OSError:
                        pass

    def _cache_fs(self, learner_id: str, fs_json: dict):
        """Actualiza la caché acotada de filesystem serializado."""
        self._fs_json[learner_id] = fs_json
        while len(self._fs_json) > MAX_CACHE_ENTRIES:
            oldest = next(iter(self._fs_json))
            self._fs_json.pop(oldest, None)

    def _document(self, learner_id: str, filesystem: VirtualFilesystem,
                  session: SessionState, filesystem_changed: bool):
        if filesystem_changed or learner_id not in self._fs_json:
            fs_json = filesystem.to_dict()
        else:
            fs_json = self._fs_json[learner_id]
        document = {
            "schema_version": SCHEMA_VERSION,
            "learner_id": learner_id,
            "filesystem": fs_json,
            "cwd": session.cwd_path,
            "history": session.history,
            "created_at": session.created_at,
            "updated_at": session.updated_at,
        }
        return document, fs_json

    def save_state(self, learner_id: str, filesystem: VirtualFilesystem, session: SessionState,
                   filesystem_changed: bool = True):
        _validate_learner_id(learner_id)
        document, fs_json = self._document(learner_id, filesystem, session, filesystem_changed)
        content = json.dumps(document, ensure_ascii=False, indent=2)
        self._atomic_write(self._learner_path(learner_id), content)
        # La caché se actualiza solo tras una escritura exitosa.
        self._cache_fs(learner_id, fs_json)

    def _read_validated(self, path: Path, learner_id: str):
        """Lee y valida un documento; devuelve (data, filesystem, session)."""
        raw = path.read_text(encoding="utf-8")
        data = json.loads(raw)
        self._validate_document(data, learner_id)
        filesystem = VirtualFilesystem.from_dict(data["filesystem"])
        session = SessionState.from_dict({
            "learner_id": learner_id,
            "cwd": data.get("cwd", VIRTUAL_HOME),
            "history": data.get("history", []),
            "created_at": data.get("created_at", _now_iso()),
            "updated_at": data.get("updated_at", _now_iso()),
        })
        return data, filesystem, session

    def _read_state(self, path: Path, learner_id: str):
        data, filesystem, session = self._read_validated(path, learner_id)
        # La caché refleja exactamente la representación leída del disco.
        self._cache_fs(learner_id, data["filesystem"])
        return filesystem, session

    @staticmethod
    def _validate_document(data, learner_id: str):
        if not isinstance(data, dict):
            raise VirtualLinuxError("Estado de sesión corrupto.")
        if data.get("schema_version") != SCHEMA_VERSION:
            raise VirtualLinuxError("Versión de esquema no compatible.")
        document_learner = data.get("learner_id")
        _validate_learner_id(document_learner)
        if document_learner != learner_id:
            raise VirtualLinuxError("El estado pertenece a otro alumno.")
        if "filesystem" not in data:
            raise VirtualLinuxError("Estado de sesión corrupto.")

    def _recover_from_backup(self, path: Path, learner_id: str):
        """Restaura el principal desde un backup validado.

        No actualiza el backup: la copia válida se conserva aunque la
        restauración falle o el proceso se interrumpa.
        """
        bak_path = path.with_suffix(path.suffix + ".bak")
        try:
            data, filesystem, session = self._read_validated(bak_path, learner_id)
        except (json.JSONDecodeError, UnicodeDecodeError, KeyError, TypeError, ValueError,
                AttributeError, VirtualLinuxError, OSError) as exc:
            raise VirtualLinuxError("La copia de respaldo no es válida.") from exc
        try:
            self._atomic_write(path, json.dumps(data, ensure_ascii=False, indent=2),
                               update_backup=False)
        except OSError as exc:
            raise VirtualLinuxError("No se pudo restaurar el estado desde el respaldo.") from exc
        self._cache_fs(learner_id, data["filesystem"])
        return filesystem, session

    def load_state(self, learner_id: str):
        learner_id = _validate_learner_id(learner_id)
        path = self._learner_path(learner_id)
        bak_path = path.with_suffix(path.suffix + ".bak")
        try:
            return self._read_state(path, learner_id)
        except FileNotFoundError:
            if bak_path.exists():
                return self._recover_from_backup(path, learner_id)
            return None
        except (json.JSONDecodeError, UnicodeDecodeError, VirtualLinuxError) as exc:
            # Evidencia de corrupción o documento inválido: solo entonces se
            # intenta recuperar desde el backup.
            if bak_path.exists():
                return self._recover_from_backup(path, learner_id)
            raise VirtualLinuxError(
                "Estado de sesión corrupto y sin copia válida para recuperar."
            ) from exc
        # Los errores de acceso (permisos, E/S) se propagan sin reemplazar
        # datos válidos por versiones anteriores.

    def _get_lock(self, learner_id: str) -> _LockEntry:
        return _acquire_shared_lock(learner_id)

    def _release_lock(self, learner_id: str, entry: _LockEntry):
        _release_shared_lock(learner_id, entry)

    def clear(self):
        """Libera cachés y locks no referenciados (uso en pruebas y cierre)."""
        with _REGISTRY_LOCK:
            for learner_id in list(_SHARED_LOCKS):
                entry = _SHARED_LOCKS[learner_id]
                if entry.refs <= 0 and not entry.lock.locked():
                    _SHARED_LOCKS.pop(learner_id, None)
        self._fs_json.clear()
        self._filesystems.clear()
        self._sessions.clear()

    # ------------------------------------------------------------------
    # API pública
    # ------------------------------------------------------------------
    def execute(self, learner_id: str, command: str) -> dict:
        learner_id = _validate_learner_id(learner_id)
        entry = self._get_lock(learner_id)
        try:
            with entry.lock:
                return self._execute_locked(learner_id, command)
        finally:
            self._release_lock(learner_id, entry)

    def _execute_locked(self, learner_id: str, command: str) -> dict:
        if not isinstance(command, str) or not command.strip():
            session = self._current_session_cwd(learner_id)
            return self._result(False, "", "El comando no puede estar vacío.", session)

        if len(command) > MAX_COMMAND_LENGTH:
            session = self._current_session_cwd(learner_id)
            return self._result(False, "", "El comando excede la longitud máxima.", session)

        try:
            tokens = self._tokenize(command)
        except VirtualLinuxError as exc:
            session = self._current_session_cwd(learner_id)
            return self._result(False, "", str(exc), session)

        if not tokens:
            session = self._current_session_cwd(learner_id)
            return self._result(False, "", "El comando no puede estar vacío.", session)

        base = tokens[0].value
        if base not in ALLOWED_COMMANDS:
            session = self._current_session_cwd(learner_id)
            return self._result(False, "", f"El comando '{base}' no está permitido.", session)

        state = self._load_or_create(learner_id)
        filesystem, session = state
        resolver = VirtualPathResolver(filesystem.root)
        previous_cwd = session.cwd_path

        try:
            output, error, new_cwd, mutated = self._dispatch(
                base, tokens[1:], filesystem, session, resolver
            )
        except VirtualLinuxError as exc:
            return self._result(False, "", str(exc), session.cwd_path)

        cwd_changed = new_cwd is not None and new_cwd != previous_cwd
        if new_cwd is not None:
            session.cwd_path = new_cwd

        session.add_history(command)
        filesystem._enforce_limits()

        try:
            self.save_state(
                learner_id,
                filesystem,
                session,
                filesystem_changed=mutated or cwd_changed,
            )
        except OSError as exc:
            return self._result(False, output, f"Error de persistencia: {exc}", session.cwd_path)

        return self._result(output == "" or error is None, output, error, session.cwd_path)

    def _current_session_cwd(self, learner_id: str) -> str:
        """Devuelve el CWD real de la sesión si existe, o el home virtual."""
        try:
            loaded = self.load_state(learner_id)
        except (VirtualLinuxError, OSError):
            return VIRTUAL_HOME
        if loaded is None:
            return VIRTUAL_HOME
        return loaded[1].cwd_path

    def _load_or_create(self, learner_id: str):
        loaded = self.load_state(learner_id)
        if loaded is not None:
            filesystem, session = loaded
            self._filesystems[learner_id] = filesystem
            self._sessions[learner_id] = session
            return filesystem, session
        filesystem = VirtualFilesystem(learner_id)
        session = SessionState(learner_id)
        self._filesystems[learner_id] = filesystem
        self._sessions[learner_id] = session
        self._cache_fs(learner_id, filesystem.to_dict())
        return filesystem, session

    def _result(self, ok: bool, output: str, error, cwd) -> dict:
        if len(output) > MAX_OUTPUT:
            output = output[:MAX_OUTPUT - 64] + "\n[output truncado]\n" + output[-32:]
        return {
            "ok": ok,
            "output": output,
            "error": error,
            "exit_code": 0 if ok and not error else (1 if error else 0),
            "cwd": cwd,
        }

    # ------------------------------------------------------------------
    # Parser/tokenizer
    # ------------------------------------------------------------------
    def _tokenize(self, command: str) -> list[_Token]:
        """Tokeniza respetando comillas simples y dobles.

        No invoca ejecución de shell externa. Cada token conserva si
        incluyó texto entre comillas para que '>' sea literal.
        """
        if "\x00" in command:
            raise VirtualLinuxError("Carácter NUL no permitido.")

        if any(ord(char) < 32 for char in command if char != "\t"):
            raise VirtualLinuxError("Caracteres de control no permitidos.")

        tokens: list[_Token] = []
        current: list[str] = []
        quoted = False
        quote_char: str | None = None
        i = 0
        while i < len(command):
            char = command[i]
            if quote_char is not None:
                if char == quote_char:
                    quote_char = None
                else:
                    current.append(char)
                    quoted = True
                i += 1
                continue
            if char in ("'", '"'):
                quote_char = char
                i += 1
                continue
            if char in " \t":
                if current:
                    tokens.append(_Token("".join(current), quoted))
                    current = []
                    quoted = False
                i += 1
                continue
            if char in _FORBIDDEN_SHELL_CHARS:
                raise VirtualLinuxError(f"Carácter '{char}' no permitido.")
            current.append(char)
            i += 1

        if quote_char is not None:
            raise VirtualLinuxError("Comilla sin cerrar.")

        if current:
            tokens.append(_Token("".join(current), quoted))

        if len(tokens) > MAX_ARGUMENTS + 1:
            raise VirtualLinuxError("Demasiados argumentos.")

        for token in tokens:
            if len(token.value) > MAX_ARGUMENT_LENGTH:
                raise VirtualLinuxError("Argumento demasiado largo.")

        return tokens

    def _parse_redirect(self, tokens: list[_Token]):
        """Detecta una redirección '>' limitada al comando echo.

        Un '>' entre comillas es texto literal. Cualquier redirección
        fuera de echo se rechaza.
        """
        if not tokens or tokens[0].value != "echo":
            for token in tokens:
                if not token.quoted and ("<" in token.value or ">" in token.value):
                    raise VirtualLinuxError(
                        "La redirección solo está permitida con el comando echo."
                    )
            return tokens, None, None

        redirects = [
            index
            for index, token in enumerate(tokens)
            if not token.quoted and token.value in (">", ">>")
        ]
        if not redirects:
            for token in tokens:
                if not token.quoted and "<" in token.value:
                    raise VirtualLinuxError("La redirección '<' no está permitida.")
            return tokens, None, None, None

        if len(redirects) > 1:
            raise VirtualLinuxError("Redirección múltiple no permitida.")

        index = redirects[0]
        operador = tokens[index].value
        if operador not in (">", ">>"):
            raise VirtualLinuxError("Redirección no permitida.")
        if index + 1 >= len(tokens):
            raise VirtualLinuxError("Redirección sin destino.")
        if index + 2 < len(tokens):
            raise VirtualLinuxError("Argumentos no permitidos después de la redirección.")

        modo = "append" if operador == ">>" else "overwrite"
        destino = tokens[index + 1].value
        contenido = " ".join(token.value for token in tokens[1:index])
        return tokens[:index], destino, contenido, modo

    # ------------------------------------------------------------------
    # Comandos
    # ------------------------------------------------------------------
    def _dispatch(self, base: str, args: list[_Token], filesystem: VirtualFilesystem,
                  session: SessionState, resolver: VirtualPathResolver):
        if base != "echo":
            for token in args:
                if not token.quoted and ("<" in token.value or ">" in token.value):
                    raise VirtualLinuxError(
                        "La redirección solo está permitida con el comando echo."
                    )
        if base == "pwd":
            return self._cmd_pwd(session)
        if base == "ls":
            return self._cmd_ls(args, filesystem, resolver)
        if base == "cd":
            return self._cmd_cd(args, filesystem, session, resolver)
        if base == "mkdir":
            return self._cmd_mkdir(args, filesystem)
        if base == "touch":
            return self._cmd_touch(args, filesystem)
        if base == "cat":
            return self._cmd_cat(args, filesystem, resolver)
        if base == "echo":
            return self._cmd_echo(args, filesystem)
        if base == "grep":
            return self._cmd_grep(args, filesystem, resolver)
        if base == "find":
            return self._cmd_find(args, filesystem, resolver)
        if base == "head":
            return self._cmd_head(args, filesystem, resolver)
        if base == "tail":
            return self._cmd_tail(args, filesystem, resolver)
        if base == "wc":
            return self._cmd_wc(args, filesystem, resolver)
        if base == "date":
            return self._cmd_date(args, filesystem)
        if base == "id":
            return self._cmd_id(args, filesystem)
        if base == "uname":
            return self._cmd_uname(args, filesystem)
        if base == "stat":
            return self._cmd_stat(args, filesystem, resolver)
        if base == "df":
            return self._cmd_df(args, filesystem)
        if base == "du":
            return self._cmd_du(args, filesystem, resolver)
        raise VirtualLinuxError(f"Comando '{base}' no implementado.")

    def _cmd_pwd(self, session: SessionState):
        return session.cwd_path, None, None, False

    def _cmd_ls(self, args: list[_Token], filesystem: VirtualFilesystem, resolver: VirtualPathResolver):
        options = set()
        target = None
        for token in args:
            arg = token.value
            if arg.startswith("-") and arg != "-":
                for opt in self._split_options(arg):
                    if opt not in ALLOWED_OPTIONS["ls"]:
                        raise VirtualLinuxError(f"Opción '{opt}' no permitida para ls.")
                    options.add(opt)
            else:
                if target is not None:
                    raise VirtualLinuxError("Demasiados operandos para ls.")
                target = arg

        cwd = filesystem.cwd
        if target is not None:
            node = resolver.resolve(target, cwd)
            if node is None:
                raise VirtualLinuxError(
                    f"No se puede acceder a '{target}': No existe el archivo o directorio."
                )
            entries = list(node.children.values()) if isinstance(node, VirtualDirectory) else [node]
        else:
            if not isinstance(cwd, VirtualDirectory):
                raise VirtualLinuxError("Directorio de trabajo inválido.")
            entries = list(cwd.children.values())

        show_all = bool(options & {"-a", "-la", "-al"})
        long_format = bool(options & {"-l", "-la", "-al"})

        names = [entry.name for entry in entries]
        if not show_all:
            names = [name for name in names if not name.startswith(".")]
        names.sort()

        if long_format:
            lines = []
            for name in names:
                entry = next(item for item in entries if item.name == name)
                kind = "d" if isinstance(entry, VirtualDirectory) else "-"
                size = entry.size if isinstance(entry, VirtualFile) else 4096
                lines.append(
                    f"{kind}rw-r--r-- 1 alumno alumno {size:>8} {entry.modified_at} {name}"
                )
            output = "\n".join(lines)
        else:
            output = "  ".join(names)
        return output, None, None, False

    @staticmethod
    def _split_options(arg: str) -> list[str]:
        """Divide opciones combinadas como -la en ['-l', '-a']."""
        if arg == "--":
            return []
        return ["-" + char for char in arg[1:]]

    def _cmd_cd(self, args: list[_Token], filesystem: VirtualFilesystem,
                session: SessionState, resolver: VirtualPathResolver):
        if len(args) == 0:
            target = VIRTUAL_HOME
        elif len(args) == 1:
            target = args[0].value
        else:
            raise VirtualLinuxError("Demasiados operandos para cd.")

        node = resolver.resolve(target, filesystem.cwd)
        if node is None:
            raise VirtualLinuxError(f"cd: '{target}': No existe el archivo o directorio.")
        if not isinstance(node, VirtualDirectory):
            raise VirtualLinuxError(f"cd: '{target}': No es un directorio.")

        new_cwd = resolver.normalize_cwd_for_display(node)
        filesystem.cwd = node
        return "", None, new_cwd, False

    def _cmd_mkdir(self, args: list[_Token], filesystem: VirtualFilesystem):
        options = set()
        targets = []
        for token in args:
            arg = token.value
            if arg.startswith("-") and arg != "-":
                for opt in self._split_options(arg):
                    if opt not in ALLOWED_OPTIONS["mkdir"]:
                        raise VirtualLinuxError(f"Opción '{opt}' no permitida para mkdir.")
                    options.add(opt)
            else:
                targets.append(arg)

        parents = "-p" in options
        created = 0
        for target in targets:
            created += self._mkdir_path(filesystem, target, parents)

        filesystem._enforce_limits()
        return "", None, None, created > 0

    def _mkdir_path(self, filesystem: VirtualFilesystem, target: str, parents: bool) -> int:
        if target.startswith("/"):
            current = filesystem.root
        else:
            current = filesystem.cwd
        if not isinstance(current, VirtualDirectory):
            raise VirtualLinuxError("Directorio de trabajo inválido.")

        parts = [part for part in target.split("/") if part not in ("", ".")]
        if not parts:
            raise VirtualLinuxError(f"mkdir: no se puede crear '{target}': Ruta inválida.")

        created = 0
        for index, part in enumerate(parts):
            if part == "..":
                if current.parent is None:
                    raise VirtualLinuxError(
                        f"mkdir: no se puede crear '{target}': Ruta fuera del espacio permitido."
                    )
                current = current.parent
                continue
            _validate_name(part)
            is_last = index == len(parts) - 1
            existing = current.children.get(part)
            if existing is not None:
                if isinstance(existing, VirtualDirectory):
                    if is_last and not parents:
                        raise VirtualLinuxError(
                            f"mkdir: no se puede crear '{part}': El archivo ya existe."
                        )
                    current = existing
                    continue
                raise VirtualLinuxError(f"mkdir: no se puede crear '{part}': El archivo ya existe.")
            if not parents and not is_last:
                raise VirtualLinuxError(
                    f"mkdir: no se puede crear '{target}': No existe el directorio padre."
                )
            if _depth_of(current) + 1 > MAX_DEPTH:
                raise VirtualLinuxError("mkdir: profundidad máxima excedida.")
            new_dir = VirtualDirectory(part, current)
            current.children[part] = new_dir
            current = new_dir
            created += 1
        return created

    def _cmd_touch(self, args: list[_Token], filesystem: VirtualFilesystem):
        if len(args) != 1:
            raise VirtualLinuxError("touch: se requiere un nombre de archivo.")
        mutated = self._create_file_at(filesystem, args[0].value, "", overwrite=False)
        return "", None, None, mutated

    def _read_file_at(self, filesystem: VirtualFilesystem, target: str) -> str | None:
        """Lee el contenido de un archivo dado su ruta relativa o absoluta."""
        if target.startswith("/"):
            current = filesystem.root
        else:
            current = filesystem.cwd
        if not isinstance(current, VirtualDirectory):
            return None

        parts = [part for part in target.split("/") if part not in ("", ".")]
        if not parts:
            return None

        for part in parts[:-1]:
            if part == "..":
                if current.parent is None:
                    return None
                current = current.parent
                continue
            child = current.children.get(part)
            if child is None or not isinstance(child, VirtualDirectory):
                return None
            current = child

        filename = parts[-1]
        if filename == "..":
            return None
        existing = current.children.get(filename)
        if existing is None or not isinstance(existing, VirtualFile):
            return None
        return existing.content

    def _create_file_at(self, filesystem: VirtualFilesystem, target: str, content: str,
                        overwrite: bool = True) -> bool:
        if target.startswith("/"):
            current = filesystem.root
        else:
            current = filesystem.cwd
        if not isinstance(current, VirtualDirectory):
            raise VirtualLinuxError("Directorio de trabajo inválido.")

        parts = [part for part in target.split("/") if part not in ("", ".")]
        if not parts:
            raise VirtualLinuxError(f"touch: no se puede crear '{target}': Ruta inválida.")

        for part in parts[:-1]:
            if part == "..":
                if current.parent is None:
                    raise VirtualLinuxError(
                        f"touch: no se puede crear '{target}': Ruta fuera del espacio permitido."
                    )
                current = current.parent
                continue
            _validate_name(part)
            child = current.children.get(part)
            if child is None:
                raise VirtualLinuxError(
                    f"touch: no se puede crear '{target}': No existe el directorio padre."
                )
            if not isinstance(child, VirtualDirectory):
                raise VirtualLinuxError(
                    f"touch: no se puede crear '{target}': No es un directorio."
                )
            current = child

        filename = parts[-1]
        if filename == "..":
            raise VirtualLinuxError(f"touch: no se puede crear '{target}': Ruta inválida.")
        _validate_name(filename)
        if _depth_of(current) + 1 > MAX_DEPTH:
            raise VirtualLinuxError("touch: profundidad máxima excedida.")
        if len(content.encode("utf-8")) > MAX_FILE_BYTES:
            raise VirtualLinuxError("touch: el archivo excede el tamaño máximo.")

        existing = current.children.get(filename)
        if existing is not None:
            if not isinstance(existing, VirtualFile):
                raise VirtualLinuxError(
                    f"touch: no se puede crear '{filename}': El archivo ya existe."
                )
            if not overwrite:
                # touch conserva el contenido de archivos existentes.
                return False
            if existing.content == content:
                return False
            existing.content = content
            existing.modified_at = _now_iso()
            return True

        current.children[filename] = VirtualFile(filename, current, content)
        filesystem._enforce_limits()
        return True

    def _cmd_cat(self, args: list[_Token], filesystem: VirtualFilesystem, resolver: VirtualPathResolver):
        if len(args) != 1:
            raise VirtualLinuxError("cat: se requiere un archivo.")
        target = args[0].value
        file_node = resolver.resolve_file(target, filesystem.cwd)
        if file_node is None:
            raise VirtualLinuxError(f"cat: '{target}': No existe el archivo o directorio.")
        return file_node.content, None, None, False

    def _cmd_echo(self, args: list[_Token], filesystem: VirtualFilesystem):
        tokens = [_Token("echo", False)] + list(args)
        parts, destino, contenido, modo = self._parse_redirect(tokens)

        if destino is not None:
            if modo == "append":
                existing = self._read_file_at(filesystem, destino)
                if existing:
                    contenido = existing + "\n" + contenido
            mutated = self._create_file_at(filesystem, destino, contenido)
            return "", None, None, mutated

        output = " ".join(token.value for token in parts[1:])
        return output, None, None, False

    def _cmd_grep(self, args: list[_Token], filesystem: VirtualFilesystem, resolver: VirtualPathResolver):
        if len(args) < 2:
            raise VirtualLinuxError("grep: se requiere un patrón y al menos un archivo.")
        options = set()
        target = None
        pattern = None
        i = 0
        while i < len(args):
            arg = args[i].value
            if arg.startswith("-") and arg != "-":
                for opt in self._split_options(arg):
                    if opt not in ALLOWED_OPTIONS["grep"]:
                        raise VirtualLinuxError(f"grep: opción '{opt}' no permitida.")
                    options.add(opt)
            elif pattern is None:
                pattern = arg
            elif target is None:
                target = arg
            else:
                raise VirtualLinuxError("grep: demasiados operandos.")
            i += 1
        if pattern is None or target is None:
            raise VirtualLinuxError("grep: se requiere un patrón y al menos un archivo.")

        case_insensitive = "-i" in options
        invert = "-v" in options
        show_line_numbers = "-n" in options

        search_pattern = pattern.lower() if case_insensitive else pattern
        node = resolver.resolve(target, filesystem.cwd)
        if node is None:
            raise VirtualLinuxError(f"grep: '{target}': No existe el archivo o directorio.")

        lines: list[str] = []
        if isinstance(node, VirtualFile):
            content_lines = node.content.splitlines()
            for idx, line in enumerate(content_lines, 1):
                haystack = line.lower() if case_insensitive else line
                match = search_pattern in haystack
                if match != invert:
                    prefix = f"{idx}:" if show_line_numbers else ""
                    lines.append(f"{prefix}{line}")
        elif isinstance(node, VirtualDirectory):
            count = 0
            for child in sorted(node.children.values(), key=lambda n: n.name):
                if count >= 50:
                    break
                if isinstance(child, VirtualFile):
                    content_lines = child.content.splitlines()
                    for idx, line in enumerate(content_lines, 1):
                        haystack = line.lower() if case_insensitive else line
                        match = search_pattern in haystack
                        if match != invert:
                            prefix = f"{child.name}:{idx}:" if show_line_numbers else f"{child.name}:"
                            lines.append(f"{prefix}{line}")
                            count += 1
                            if count >= 50:
                                break
        if not lines:
            return "", None, None, False
        output = "\n".join(lines)
        return output, None, None, False

    def _cmd_find(self, args: list[_Token], filesystem: VirtualFilesystem, resolver: VirtualPathResolver):
        options = {}
        target = None
        i = 0
        while i < len(args):
            arg = args[i].value
            if arg.startswith("-") and arg != "-":
                opt_name = arg
                if i + 1 < len(args):
                    opt_value = args[i + 1].value
                    options[opt_name] = opt_value
                    i += 2
                else:
                    raise VirtualLinuxError(f"find: opción '{arg}' requiere un valor.")
            else:
                if target is not None:
                    raise VirtualLinuxError("find: demasiados operandos.")
                target = arg
                i += 1

        start_path = target if target else "."
        start_node = resolver.resolve(start_path, filesystem.cwd)
        if start_node is None:
            raise VirtualLinuxError(f"find: '{start_path}': No existe el archivo o directorio.")
        if not isinstance(start_node, VirtualDirectory):
            raise VirtualLinuxError(f"find: '{start_path}': No es un directorio.")

        max_depth = None
        if "-maxdepth" in options:
            try:
                max_depth = int(options["-maxdepth"])
                if max_depth < 0:
                    raise ValueError()
            except ValueError:
                raise VirtualLinuxError("find: valor de -maxdepth inválido.")
        type_filter = options.get("-type")

        results: list[str] = []
        visited = 0

        def walk(node: VirtualDirectory, current_path: str, depth: int):
            nonlocal visited
            visited += 1
            if visited > 1000:
                return
            for child in sorted(node.children.values(), key=lambda n: n.name):
                child_path = current_path + "/" + child.name
                if type_filter is None or (
                    type_filter == "d" and isinstance(child, VirtualDirectory)
                ) or (type_filter == "f" and isinstance(child, VirtualFile)):
                    results.append(child_path)
                if isinstance(child, VirtualDirectory):
                    if max_depth is None or depth + 1 <= max_depth:
                        walk(child, child_path, depth + 1)

        walk(start_node, start_path, 0)
        output = "\n".join(results) if results else ""
        return output, None, None, False

    def _cmd_head(self, args: list[_Token], filesystem: VirtualFilesystem, resolver: VirtualPathResolver):
        n = 10
        target = None
        i = 0
        while i < len(args):
            arg = args[i].value
            if arg == "-n":
                if i + 1 >= len(args):
                    raise VirtualLinuxError("head: -n requiere un valor.")
                try:
                    n = int(args[i + 1].value)
                    if n < 0:
                        raise ValueError()
                except ValueError:
                    raise VirtualLinuxError("head: valor de -n inválido.")
                i += 2
            elif arg.startswith("-") and arg != "-":
                raise VirtualLinuxError(f"head: opción '{arg}' no permitida.")
            else:
                if target is not None:
                    raise VirtualLinuxError("head: demasiados operandos.")
                target = arg
                i += 1

        if target is None:
            raise VirtualLinuxError("head: se requiere un archivo.")
        file_node = resolver.resolve_file(target, filesystem.cwd)
        if file_node is None:
            raise VirtualLinuxError(f"head: '{target}': No existe el archivo o directorio.")
        lines = file_node.content.splitlines()
        output = "\n".join(lines[:n])
        return output, None, None, False

    def _cmd_tail(self, args: list[_Token], filesystem: VirtualFilesystem, resolver: VirtualPathResolver):
        n = 10
        target = None
        i = 0
        while i < len(args):
            arg = args[i].value
            if arg == "-n":
                if i + 1 >= len(args):
                    raise VirtualLinuxError("tail: -n requiere un valor.")
                try:
                    n = int(args[i + 1].value)
                    if n < 0:
                        raise ValueError()
                except ValueError:
                    raise VirtualLinuxError("tail: valor de -n inválido.")
                i += 2
            elif arg.startswith("-") and arg != "-":
                raise VirtualLinuxError(f"tail: opción '{arg}' no permitida.")
            else:
                if target is not None:
                    raise VirtualLinuxError("tail: demasiados operandos.")
                target = arg
                i += 1

        if target is None:
            raise VirtualLinuxError("tail: se requiere un archivo.")
        file_node = resolver.resolve_file(target, filesystem.cwd)
        if file_node is None:
            raise VirtualLinuxError(f"tail: '{target}': No existe el archivo o directorio.")
        lines = file_node.content.splitlines()
        output = "\n".join(lines[-n:]) if n > 0 else ""
        return output, None, None, False

    def _cmd_wc(self, args: list[_Token], filesystem: VirtualFilesystem, resolver: VirtualPathResolver):
        options = set()
        target = None
        i = 0
        while i < len(args):
            arg = args[i].value
            if arg.startswith("-") and arg != "-":
                for opt in self._split_options(arg):
                    if opt not in ALLOWED_OPTIONS["wc"]:
                        raise VirtualLinuxError(f"wc: opción '{opt}' no permitida.")
                    options.add(opt)
            else:
                if target is not None:
                    raise VirtualLinuxError("wc: demasiados operandos.")
                target = arg
            i += 1

        if target is None:
            raise VirtualLinuxError("wc: se requiere un archivo.")
        file_node = resolver.resolve_file(target, filesystem.cwd)
        if file_node is None:
            raise VirtualLinuxError(f"wc: '{target}': No existe el archivo o directorio.")
        content = file_node.content
        lines = content.splitlines()
        words = len(content.split())
        chars = len(content)
        parts: list[str] = []
        if "-l" in options or not options:
            parts.append(str(len(lines)))
        if "-w" in options or not options:
            parts.append(str(words))
        if "-c" in options or not options:
            parts.append(str(chars))
        if not options:
            parts.append(target)
        output = " ".join(parts)
        return output, None, None, False

    def _cmd_date(self, args: list[_Token], filesystem: VirtualFilesystem):
        return _now_iso(), None, None, False

    def _cmd_id(self, args: list[_Token], filesystem: VirtualFilesystem):
        return "uid=1000(alumno) gid=1000(alumno) grupos=1000(alumno)", None, None, False

    def _cmd_uname(self, args: list[_Token], filesystem: VirtualFilesystem):
        return "Linux academyLab-virtual 5.15.0 #1 SMP Academia x86_64 GNU/Linux", None, None, False

    def _cmd_stat(self, args: list[_Token], filesystem: VirtualFilesystem, resolver: VirtualPathResolver):
        if len(args) != 1:
            raise VirtualLinuxError("stat: se requiere un archivo o directorio.")
        target = args[0].value
        node = resolver.resolve(target, filesystem.cwd)
        if node is None:
            raise VirtualLinuxError(f"stat: no se puede acceder a '{target}': No existe el archivo o directorio.")
        kind = "directorio" if isinstance(node, VirtualDirectory) else "archivo regular"
        size = 4096 if isinstance(node, VirtualDirectory) else node.size
        lines = [
            f"  Archivo: {target}",
            f"  Tamaño: {size}\tBloques: 0\tBloque de E/S: 4096\tarchivo {kind}",
            f"Dispositivo: virtual\tNodo-i: 1\tEnlaces: 1",
            f"Acceso: {(0o755 if isinstance(node, VirtualDirectory) else 0o644):o} ({'rwxr-xr-x' if isinstance(node, VirtualDirectory) else 'rw-r--r--'})  Uid: ( 1000/  alumno)   Gid: ( 1000/  alumno)",
            f"Acceso: {node.created_at}",
            f"Modificación: {node.modified_at}",
            f"Cambio: {node.modified_at}",
            f"  Creación: {node.created_at}",
        ]
        output = "\n".join(lines)
        return output, None, None, False

    def _cmd_df(self, args: list[_Token], filesystem: VirtualFilesystem):
        total = MAX_TOTAL_BYTES
        used = _total_size(filesystem.root)
        available = total - used
        percent = int((used / total) * 100) if total > 0 else 0
        lines = [
            "Sistema de archivos  Tamaño  Usado  Disponible Uso% Montado en",
            f"virtual             {total:>7}  {used:>5}  {available:>10}  {percent}%  /",
        ]
        output = "\n".join(lines)
        return output, None, None, False

    def _cmd_du(self, args: list[_Token], filesystem: VirtualFilesystem, resolver: VirtualPathResolver):
        target = args[0].value if args else "."
        node = resolver.resolve(target, filesystem.cwd)
        if node is None:
            raise VirtualLinuxError(f"du: no se puede acceder a '{target}': No existe el archivo o directorio.")
        total = _total_size(node)
        output = f"{total}\t{target}"
        return output, None, None, False