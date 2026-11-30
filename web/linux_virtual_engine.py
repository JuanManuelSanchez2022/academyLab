"""Intérprete educativo restringido de terminal Linux.

Implementa un filesystem virtual puro sobre estructuras Python en memoria,
sin ejecutar shell externo y sin acceso al filesystem real
mediante rutas proporcionadas por el alumno.

Cada alumno (identificado por learner_id) tiene su propio árbol virtual
independiente y su archivo de persistencia JSON.
"""

import json
import os
import re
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
MAX_DEPTH = 10
MAX_HISTORY = 200
MAX_OUTPUT = 12000
MAX_COMMAND_LENGTH = 512
MAX_ARGUMENTS = 50
MAX_ARGUMENT_LENGTH = 512

ALLOWED_COMMANDS = {
    "pwd",
    "ls",
    "cd",
    "mkdir",
    "touch",
    "cat",
    "echo",
}

ALLOWED_OPTIONS = {
    "ls": {"-l", "-a", "-la", "-al"},
    "cd": set(),
    "mkdir": {"-p"},
    "touch": set(),
    "cat": set(),
    "echo": set(),
    "pwd": set(),
}

_FORBIDDEN_SHELL_CHARS = set(";|&()$`")


class VirtualLinuxError(Exception):
    """Error del motor virtual de terminal Linux."""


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


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def _validate_uuid(value) -> str:
    if not isinstance(value, str):
        raise VirtualLinuxError("Identificador de alumno inválido.")
    try:
        parsed = uuid.UUID(value)
    except (ValueError, AttributeError) as exc:
        raise VirtualLinuxError("Identificador de alumno inválido.") from exc
    if str(parsed) != value.lower():
        raise VirtualLinuxError("Identificador de alumno inválido.")
    return str(parsed)


def _total_size(node) -> int:
    """Calcula el tamaño total en bytes UTF-8 del subárbol."""
    total = 0
    if isinstance(node, VirtualFile):
        total += node.size
    elif isinstance(node, VirtualDirectory):
        for child in node.children.values():
            total += _total_size(child)
    return total


def _count_nodes(node) -> int:
    """Cuenta todos los nodos del subárbol (incluido el nodo raíz)."""
    count = 1
    if isinstance(node, VirtualDirectory):
        for child in node.children.values():
            count += _count_nodes(child)
    return count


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
        if path.startswith("/"):
            return path.split("/")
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
        self.learner_id = learner_id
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
        learner_id = data["learner_id"]
        fs = cls(learner_id)
        fs.root = VirtualDirectory.from_dict(data["filesystem"], None)
        # Reconstruir referencia a terminal y cwd
        fs.terminal = fs.root.children.get("terminal")
        if fs.terminal is None:
            fs.terminal = VirtualDirectory("terminal", fs.root)
            fs.root.children["terminal"] = fs.terminal
        cwd_str = data.get("cwd", "/terminal")
        resolver = VirtualPathResolver(fs.root)
        fs.cwd = resolver.resolve(cwd_str, fs.terminal)
        if fs.cwd is None:
            fs.cwd = fs.terminal
        return fs

    def _enforce_limits(self):
        if _count_nodes(self.root) > MAX_NODES:
            raise VirtualLinuxError("Límite de nodos del filesystem excedido.")
        if _total_size(self.root) > MAX_TOTAL_BYTES:
            raise VirtualLinuxError("Límite de almacenamiento excedido.")


class SessionState:
    """Estado de sesión de un alumno: CWD, historial y timestamps."""

    def __init__(self, learner_id: str):
        self.learner_id = learner_id
        self.cwd_path = "/terminal"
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
        state = cls(data["learner_id"])
        state.cwd_path = data.get("cwd", "/terminal")
        state.history = data.get("history", [])[:MAX_HISTORY]
        state.created_at = data.get("created_at", _now_iso())
        state.updated_at = data.get("updated_at", _now_iso())
        return state

    def add_history(self, command: str):
        self.history.append(command)
        if len(self.history) > MAX_HISTORY:
            self.history = self.history[-MAX_HISTORY:]
        self.updated_at = _now_iso()


class VirtualLinuxEngine:
    """Motor educativo de terminal Linux sobre filesystem virtual.

    Opera exclusivamente sobre estructuras Python en memoria y persistencia
    JSON controlada por el servidor. No utiliza ejecución de shell externo ni
    acceso al filesystem real.
    """

    def __init__(self):
        self._filesystems: dict[str, VirtualFilesystem] = {}
        self._sessions: dict[str, SessionState] = {}
        self._locks: dict[str, threading.Lock] = {}
        self._global_lock = threading.Lock()

    # ------------------------------------------------------------------
    # Persistencia
    # ------------------------------------------------------------------
    def _learner_path(self, learner_id: str) -> Path:
        _validate_uuid(learner_id)
        return VIRTUAL_FS_DIR / f"{learner_id}.json"

    def _ensure_dir(self):
        VIRTUAL_FS_DIR.mkdir(parents=True, exist_ok=True)

    def _atomic_write(self, path: Path, content: str):
        self._ensure_dir()
        tmp_path = path.with_suffix(path.suffix + ".tmp")
        bak_path = path.with_suffix(path.suffix + ".bak")
        try:
            if path.exists():
                # Conservar última versión válida como backup antes de sobrescribir
                os.replace(path, bak_path)
            tmp_path.write_text(content, encoding="utf-8")
            os.replace(tmp_path, path)
            # El backup sigue siendo la versión anterior válida; no lo sobrescribimos
            # en cada escritura para conservar la última versión buena conocida.
            # Se actualiza el backup solo cuando queremos conservar un punto de
            # recuperación conocido.
        finally:
            if tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass

    def save_state(self, learner_id: str, filesystem: VirtualFilesystem, session: SessionState):
        document = {
            "schema_version": SCHEMA_VERSION,
            "learner_id": learner_id,
            "filesystem": filesystem.to_dict(),
            "cwd": session.cwd_path,
            "history": session.history,
            "created_at": session.created_at,
            "updated_at": session.updated_at,
        }
        content = json.dumps(document, ensure_ascii=False, indent=2)
        self._atomic_write(self._learner_path(learner_id), content)

    def load_state(self, learner_id: str) -> tuple[VirtualFilesystem, SessionState] | None:
        path = self._learner_path(learner_id)
        if not path.exists():
            return None
        corrupt_path = None
        try:
            raw = path.read_text(encoding="utf-8")
            data = json.loads(raw)
            filesystem = VirtualFilesystem.from_dict(data["filesystem"])
            session = SessionState.from_dict({
                "learner_id": learner_id,
                "cwd": data.get("cwd", "/terminal"),
                "history": data.get("history", []),
                "created_at": data.get("created_at", _now_iso()),
                "updated_at": data.get("updated_at", _now_iso()),
            })
            return filesystem, session
        except (json.JSONDecodeError, KeyError, TypeError, ValueError, AttributeError) as exc:
            corrupt_path = path
            # Intentar restaurar desde backup
            bak_path = path.with_suffix(path.suffix + ".bak")
            if bak_path.exists():
                try:
                    raw = bak_path.read_text(encoding="utf-8")
                    data = json.loads(raw)
                    filesystem = VirtualFilesystem.from_dict(data["filesystem"])
                    session = SessionState.from_dict({
                        "learner_id": learner_id,
                        "cwd": data.get("cwd", "/terminal"),
                        "history": data.get("history", []),
                        "created_at": data.get("created_at", _now_iso()),
                        "updated_at": data.get("updated_at", _now_iso()),
                    })
                    # Sobreescribir el principal corrupto con el backup válido
                    self._atomic_write(path, json.dumps(data, ensure_ascii=False, indent=2))
                    return filesystem, session
                except (json.JSONDecodeError, KeyError, TypeError, ValueError, AttributeError):
                    pass
            # No hay copia válida: no crear filesystem vacío silenciosamente
            raise VirtualLinuxError(
                f"Estado de sesión corrupto y sin copia válida para recuperar: {exc}"
            ) from exc

    def _get_lock(self, learner_id: str) -> threading.Lock:
        with self._global_lock:
            if learner_id not in self._locks:
                self._locks[learner_id] = threading.Lock()
            return self._locks[learner_id]

    # ------------------------------------------------------------------
    # API pública
    # ------------------------------------------------------------------
    def execute(self, learner_id: str, command: str) -> dict:
        _validate_uuid(learner_id)
        lock = self._get_lock(learner_id)
        with lock:
            return self._execute_locked(learner_id, command)

    def _execute_locked(self, learner_id: str, command: str) -> dict:
        if not isinstance(command, str) or not command.strip():
            return self._result(False, "", "El comando no puede estar vacío.", None)

        if len(command) > MAX_COMMAND_LENGTH:
            return self._result(False, "", "El comando excede la longitud máxima.", None)

        try:
            parts = self._tokenize(command)
        except VirtualLinuxError as exc:
            return self._result(False, "", str(exc), None)

        if not parts:
            return self._result(False, "", "El comando no puede estar vacío.", None)

        base = parts[0]
        if base not in ALLOWED_COMMANDS:
            return self._result(False, "", f"El comando '{base}' no está permitido.", None)

        # Cargar o crear estado del alumno
        state = self._load_or_create(learner_id)
        filesystem = state[0]
        session = state[1]

        resolver = VirtualPathResolver(filesystem.root)

        try:
            output, error, new_cwd = self._dispatch(base, parts[1:], filesystem, session, resolver)
        except VirtualLinuxError as exc:
            return self._result(False, "", str(exc), session.cwd_path)

        # Aplicar cambio de CWD si corresponde
        if new_cwd is not None:
            session.cwd_path = new_cwd

        session.add_history(command)
        filesystem._enforce_limits()

        # Persistir estado
        try:
            self.save_state(learner_id, filesystem, session)
        except OSError as exc:
            return self._result(False, output, f"Error de persistencia: {exc}", session.cwd_path)

        return self._result(output == "" or error is None, output, error, session.cwd_path)

    def _load_or_create(self, learner_id: str) -> tuple[VirtualFilesystem, SessionState]:
        loaded = self.load_state(learner_id)
        if loaded is not None:
            return loaded
        # Crear estado nuevo
        filesystem = VirtualFilesystem(learner_id)
        session = SessionState(learner_id)
        self._filesystems[learner_id] = filesystem
        self._sessions[learner_id] = session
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
    def _tokenize(self, command: str) -> list[str]:
        """Tokeniza un comando respetando comillas simples y dobles.

        No invoca ejecución de shell externa.
        """
        if "\x00" in command:
            raise VirtualLinuxError("Carácter NUL no permitido.")

        if any(ord(c) < 32 for c in command if c not in "\t"):
            raise VirtualLinuxError("Caracteres de control no permitidos.")

        tokens: list[str] = []
        current: list[str] = []
        quote_char: str | None = None
        i = 0
        while i < len(command):
            c = command[i]
            if quote_char is not None:
                if c == quote_char:
                    quote_char = None
                else:
                    current.append(c)
                i += 1
                continue
            if c in ("'", '"'):
                quote_char = c
                i += 1
                continue
            if c in " \t":
                if current:
                    tokens.append("".join(current))
                    current = []
                i += 1
                continue
            if c in _FORBIDDEN_SHELL_CHARS:
                raise VirtualLinuxError(f"Carácter '{c}' no permitido.")
            current.append(c)
            i += 1

        if quote_char is not None:
            raise VirtualLinuxError("Comilla sin cerrar.")

        if current:
            tokens.append("".join(current))

        if len(tokens) > MAX_ARGUMENTS + 1:
            raise VirtualLinuxError("Demasiados argumentos.")

        for token in tokens:
            if len(token) > MAX_ARGUMENT_LENGTH:
                raise VirtualLinuxError("Argumento demasiado largo.")

        return tokens

    def _parse_redirect(self, parts: list[str]) -> tuple[list[str], str | None, str | None]:
        """Detecta una redirección '>' limitada al comando echo.

        Retorna (partes_sin_redirect, destino, contenido_para_escribir).
        """
        if len(parts) < 3 or parts[0] != "echo":
            return parts, None, None
        if ">" not in parts:
            return parts, None, None
        redirect_count = sum(1 for p in parts if p == ">")
        if redirect_count != 1:
            raise VirtualLinuxError("Redirección múltiple no permitida.")
        gt_index = parts.index(">")
        if gt_index + 1 >= len(parts):
            raise VirtualLinuxError("Redirección sin destino.")
        destino = parts[gt_index + 1]
        contenido_partes = parts[1:gt_index]
        contenido = " ".join(contenido_partes)
        return parts[:1] + contenido_partes, destino, contenido

    # ------------------------------------------------------------------
    # Comandos
    # ------------------------------------------------------------------
    def _dispatch(self, base: str, args: list[str], filesystem: VirtualFilesystem,
                  session: SessionState, resolver: VirtualPathResolver):
        if base == "pwd":
            return self._cmd_pwd(session)
        if base == "ls":
            return self._cmd_ls(args, filesystem, resolver)
        if base == "cd":
            return self._cmd_cd(args, filesystem, session, resolver)
        if base == "mkdir":
            return self._cmd_mkdir(args, filesystem, resolver)
        if base == "touch":
            return self._cmd_touch(args, filesystem, resolver)
        if base == "cat":
            return self._cmd_cat(args, filesystem, resolver)
        if base == "echo":
            return self._cmd_echo(args, filesystem, resolver)
        raise VirtualLinuxError(f"Comando '{base}' no implementado.")

    def _cmd_pwd(self, session: SessionState):
        return session.cwd_path, None, None

    def _cmd_ls(self, args: list[str], filesystem: VirtualFilesystem, resolver: VirtualPathResolver):
        options = set()
        target = None
        i = 0
        while i < len(args):
            arg = args[i]
            if arg.startswith("-") and arg != "-":
                for opt in self._split_options(arg):
                    if opt not in ALLOWED_OPTIONS["ls"]:
                        raise VirtualLinuxError(f"Opción '{opt}' no permitida para ls.")
                    options.add(opt)
            else:
                if target is not None:
                    raise VirtualLinuxError("Demasiados operandos para ls.")
                target = arg
            i += 1

        cwd = filesystem.cwd
        if target is not None:
            node = resolver.resolve(target, cwd)
            if node is None:
                raise VirtualLinuxError(f"No se puede acceder a '{target}': No existe el archivo o directorio.")
            if isinstance(node, VirtualDirectory):
                entries = list(node.children.values())
            else:
                entries = [node]
        else:
            if not isinstance(cwd, VirtualDirectory):
                raise VirtualLinuxError("Directorio de trabajo inválido.")
            entries = list(cwd.children.values())

        show_all = "-a" in options or "-la" in options or "-al" in options
        long_format = "-l" in options or "-la" in options or "-al" in options

        names = [e.name for e in entries]
        if not show_all:
            names = [n for n in names if not n.startswith(".")]
        names.sort()

        if long_format:
            lines = []
            for name in names:
                entry = next(e for e in entries if e.name == name)
                kind = "d" if isinstance(entry, VirtualDirectory) else "-"
                size = entry.size if isinstance(entry, VirtualFile) else 4096
                lines.append(f"{kind}rw-r--r-- 1 alumno alumno {size:>8} {entry.modified_at} {name}")
            output = "\n".join(lines)
        else:
            output = "  ".join(names)
        return output, None, None

    @staticmethod
    def _split_options(arg: str) -> list[str]:
        """Divide opciones combinadas como -la en ['-l', '-a']."""
        if arg == "--":
            return []
        body = arg[1:]
        return ["-" + ch for ch in body]

    def _cmd_cd(self, args: list[str], filesystem: VirtualFilesystem, session: SessionState, resolver: VirtualPathResolver):
        if len(args) == 0:
            target = "/"
        else:
            target = args[0]

        node = resolver.resolve(target, filesystem.cwd)
        if node is None:
            raise VirtualLinuxError(f"cd: '{target}': No existe el archivo o directorio.")
        if not isinstance(node, VirtualDirectory):
            raise VirtualLinuxError(f"cd: '{target}': No es un directorio.")

        new_cwd = resolver.normalize_cwd_for_display(node)
        filesystem.cwd = node
        return "", None, new_cwd

    def _cmd_mkdir(self, args: list[str], filesystem: VirtualFilesystem, resolver: VirtualPathResolver):
        options = set()
        targets = []
        i = 0
        while i < len(args):
            arg = args[i]
            if arg.startswith("-") and arg != "-":
                for opt in self._split_options(arg):
                    if opt not in ALLOWED_OPTIONS["mkdir"]:
                        raise VirtualLinuxError(f"Opción '{opt}' no permitida para mkdir.")
                    options.add(opt)
            else:
                targets.append(arg)
            i += 1

        parents = "-p" in options

        for target in targets:
            self._mkdir_path(filesystem, target, parents)

        return "", None, None

    def _mkdir_path(self, filesystem: VirtualFilesystem, target: str, parents: bool):
        resolver = VirtualPathResolver(filesystem.root)
        parts = self._split_path_for_mkdir(target)
        current = filesystem.cwd
        if target.startswith("/"):
            current = filesystem.root

        for idx, part in enumerate(parts):
            if part == "" or part == ".":
                continue
            if part == "..":
                if current.parent is None:
                    raise VirtualLinuxError(f"mkdir: no se puede crear '{target}': Ruta fuera del espacio permitido.")
                current = current.parent
                continue
            if not isinstance(current, VirtualDirectory):
                raise VirtualLinuxError(f"mkdir: no se puede crear '{target}': No es un directorio.")
            if part in current.children:
                existing = current.children[part]
                if isinstance(existing, VirtualDirectory):
                    current = existing
                    continue
                raise VirtualLinuxError(f"mkdir: no se puede crear '{part}': El archivo ya existe.")
            # Crear nuevo directorio
            new_dir = VirtualDirectory(part, current)
            current.children[part] = new_dir
            current = new_dir

        filesystem._enforce_limits()

    def _split_path_for_mkdir(self, target: str) -> list[str]:
        return target.split("/")

    def _cmd_touch(self, args: list[str], filesystem: VirtualFilesystem, resolver: VirtualPathResolver):
        if len(args) != 1:
            raise VirtualLinuxError("touch: se requiere un nombre de archivo.")
        target = args[0]
        self._create_file_at(filesystem, target, "")
        return "", None, None

    def _create_file_at(self, filesystem: VirtualFilesystem, target: str, content: str):
        resolver = VirtualPathResolver(filesystem.root)
        parts = target.split("/")
        current = filesystem.cwd
        if target.startswith("/"):
            current = filesystem.root

        filename = None
        for idx, part in enumerate(parts):
            if part == "" or part == ".":
                continue
            if part == "..":
                if current.parent is None:
                    raise VirtualLinuxError(f"touch: no se puede crear '{target}': Ruta fuera del espacio permitido.")
                current = current.parent
                continue
            if idx == len(parts) - 1:
                filename = part
                break
            if not isinstance(current, VirtualDirectory):
                raise VirtualLinuxError(f"touch: no se puede crear '{target}': No es un directorio.")
            if part not in current.children:
                current.children[part] = VirtualDirectory(part, current)
            child = current.children[part]
            if not isinstance(child, VirtualDirectory):
                raise VirtualLinuxError(f"touch: no se puede crear '{target}': No es un directorio.")
            current = child

        if filename is None:
            raise VirtualLinuxError(f"touch: no se puede crear '{target}': Ruta inválida.")

        if not isinstance(current, VirtualDirectory):
            raise VirtualLinuxError(f"touch: no se puede crear '{target}': No es un directorio.")

        if filename in current.children:
            existing = current.children[filename]
            if isinstance(existing, VirtualFile):
                existing.content = content
                existing.modified_at = _now_iso()
                return
            raise VirtualLinuxError(f"touch: no se puede crear '{filename}': El archivo ya existe.")

        new_file = VirtualFile(filename, current, content)
        current.children[filename] = new_file
        filesystem._enforce_limits()

    def _cmd_cat(self, args: list[str], filesystem: VirtualFilesystem, resolver: VirtualPathResolver):
        if len(args) != 1:
            raise VirtualLinuxError("cat: se requiere un archivo.")
        target = args[0]
        file_node = resolver.resolve_file(target, filesystem.cwd)
        if file_node is None:
            raise VirtualLinuxError(f"cat: '{target}': No existe el archivo o directorio.")
        return file_node.content, None, None

    def _cmd_echo(self, args: list[str], filesystem: VirtualFilesystem, resolver: VirtualPathResolver):
        # Detectar redirección '>' solo para echo
        parts = ["echo"] + args
        parts_no_redirect, destino, contenido = self._parse_redirect(parts)

        if destino is not None:
            # Redirección: escribir contenido al archivo destino
            if contenido is None:
                contenido = ""
            self._create_file_at(filesystem, destino, contenido)
            return "", None, None
        else:
            output = " ".join(args)
            return output, None, None
