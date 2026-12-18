"""Allowlisted, local WSL execution for the Basic Linux course."""

import os
import re
import shlex
import shutil
import subprocess
import threading
import time
import uuid
from pathlib import Path, PurePosixPath


PROJECT_ROOT = Path(__file__).resolve().parents[1]
COURSE_FIXTURE = PROJECT_ROOT / "labs" / "linux-course" / "fixtures" / "production-support.log"
CAPSTONE_LOG = PROJECT_ROOT / "web" / "course_data" / "basic_capstone_events.log"
DISTRO = "Ubuntu-24.04"
_active_distro = None
MAX_OUTPUT = 12000
COMMAND_TIMEOUT = 20
_status_lock = threading.RLock()
_execution_lock = threading.Lock()
_distro_lock = threading.Lock()
_status_cache = None
_status_checked_at = 0.0
_STATUS_TTL = 15
_SUCCESS_MARKER = "__ACADEMY_CHECK_OK__"


class LinuxRuntimeError(ValueError):
    """Raised when a fixed Linux exercise cannot run safely."""


_EXERCISES = {
    "linux-paths-guided": {
        "commands": ["pwd", "ls -la", "cd"],
        "script": (
            'printf "USER=%s\\n" "$(id -un)"\n'
            'printf "WORKDIR=%s\\n" "$PWD"\n'
            "ls -la\n"
            'cd "$HOME"\n'
            'test "$PWD" = "$HOME"\n'
            'printf "HOME=%s\\n" "$PWD"\n'
        ),
    },
    "linux-paths-independent": {
        "commands": ["mkdir -p", "cd", "pwd", "find"],
        "script": (
            'mkdir -p paths/absolute paths/relative\n'
            'cd "$HOME/academyLab/linux-course/{learner_id}/linux-paths-independent/paths/absolute"\n'
            'test "$PWD" = "$HOME/academyLab/linux-course/{learner_id}/linux-paths-independent/paths/absolute"\n'
            'printf "ABSOLUTE=%s\\n" "$PWD"\n'
            "cd ../relative\n"
            'test "$PWD" = "$HOME/academyLab/linux-course/{learner_id}/linux-paths-independent/paths/relative"\n'
            'printf "RELATIVE=%s\\n" "$PWD"\n'
            'find "$HOME/academyLab/linux-course/{learner_id}/linux-paths-independent/paths" -maxdepth 2 -type d -print | sort\n'
        ),
    },
    "linux-files-guided": {
        "commands": ["mkdir", "touch", "cp", "mv", "cat"],
        "script": (
            "mkdir -p files\n"
            "rm -f -- files/draft.txt files/copy.txt files/renamed.txt\n"
            'touch files/draft.txt\n'
            'printf "operation=OP-4002\\n" > files/draft.txt\n'
            "cp -- files/draft.txt files/copy.txt\n"
            "mv -- files/copy.txt files/renamed.txt\n"
            'test "$(cat files/renamed.txt)" = "operation=OP-4002"\n'
            "printf 'FILE=%s\\n' files/renamed.txt\n"
            "cat files/renamed.txt\n"
        ),
    },
    "linux-files-independent": {
        "commands": ["mkdir", "touch", "cp", "rm"],
        "script": (
            "mkdir -p files\n"
            "rm -f -- files/incident.txt files/incident-copy.txt\n"
            "touch files/incident.txt\n"
            'printf "case=LAB-01\\n" > files/incident.txt\n'
            "cp -- files/incident.txt files/incident-copy.txt\n"
            'test "$(cat files/incident-copy.txt)" = "case=LAB-01"\n'
            "rm -- files/incident-copy.txt\n"
            "test ! -e files/incident-copy.txt\n"
            "printf 'SOURCE=%s\\n' files/incident.txt\n"
            "cat files/incident.txt\n"
            "printf 'COPY_REMOVED=yes\\n'\n"
        ),
    },
    "linux-logs-guided": {
        "commands": ["head", "tail", "less", "grep -n"],
        "script": (
            'printf "HEAD\\n"\n'
            "head -n 2 fixtures/production-support.log\n"
            'printf "TAIL\\n"\n'
            "tail -n 2 fixtures/production-support.log\n"
            'printf "LESS\\n"\n'
            "LESS=FRX TERM=dumb less -F -X fixtures/production-support.log\n"
            'printf "ERROR_MATCHES\\n"\n'
            'grep -n "ERROR" fixtures/production-support.log\n'
            'grep -q "ERROR" fixtures/production-support.log\n'
        ),
    },
    "linux-logs-independent": {
        "commands": ["find", "grep -n"],
        "script": (
            'find "$HOME/academyLab/linux-course/{learner_id}/linux-logs-independent/fixtures" -type f -name "*.log" -print\n'
            'grep -n "PENDIENTE" fixtures/production-support.log\n'
            'test "$(grep -c "PENDIENTE" fixtures/production-support.log)" -ge 1\n'
            'printf "LOG_FILES=%s\\n" "$(find fixtures -type f -name "*.log" | wc -l)"\n'
        ),
    },
    "linux-streams-guided": {
        "commands": [">", ">>", "cat"],
        "script": (
            "mkdir -p streams\n"
            "rm -f -- streams/selected.log\n"
            'grep "ERROR" fixtures/production-support.log > streams/selected.log\n'
            'grep "PENDIENTE" fixtures/production-support.log >> streams/selected.log\n'
            'test "$(grep -c "ERROR" streams/selected.log)" -ge 1\n'
            'test "$(grep -c "PENDIENTE" streams/selected.log)" -ge 1\n'
            'printf "SELECTED_LINES=%s\\n" "$(wc -l < streams/selected.log)"\n'
            "cat streams/selected.log\n"
        ),
    },
    "linux-streams-independent": {
        "commands": ["grep", "|", "wc -l"],
        "script": (
            'error_count=$(grep -c "ERROR" fixtures/production-support.log)\n'
            'pending_count=$(grep -c "PENDIENTE" fixtures/production-support.log)\n'
            'total_count=$(grep -E "ERROR|PENDIENTE" fixtures/production-support.log | wc -l)\n'
            'test "$total_count" -eq "$((error_count + pending_count))"\n'
            'printf "ERROR=%s PENDIENTE=%s TOTAL=%s\\n" "$error_count" "$pending_count" "$total_count"\n'
        ),
    },
    "linux-permissions-guided": {
        "commands": ["ls -l", "chmod 600", "stat"],
        "script": (
            "mkdir -p permissions\n"
            "rm -f -- permissions/notes.txt\n"
            'printf "ticket=LAB-01\\n" > permissions/notes.txt\n'
            "ls -l permissions/notes.txt\n"
            "chmod 600 permissions/notes.txt\n"
            'test "$(stat -c "%a" permissions/notes.txt)" = "600"\n'
            'printf "MODE=%s\\n" "$(stat -c "%A %a" permissions/notes.txt)"\n'
        ),
    },
    "linux-permissions-independent": {
        "commands": ["id -gn", "chown :group", "stat"],
        "script": (
            "mkdir -p permissions\n"
            "rm -f -- permissions/owned-by-learner.txt\n"
            'printf "owner=learner\\n" > permissions/owned-by-learner.txt\n'
            'group=$(id -gn)\n'
            'chown ":$group" permissions/owned-by-learner.txt\n'
            'test "$(stat -c "%G" permissions/owned-by-learner.txt)" = "$group"\n'
            'printf "OWNER_GROUP=%s:%s\\n" "$(stat -c "%U" permissions/owned-by-learner.txt)" "$group"\n'
        ),
    },
    "linux-processes-guided": {
        "commands": ["ps", "top -b -n1"],
        "script": (
            'printf "CURRENT_PROCESS\\n"\n'
            "ps -p $$ -o pid=,comm=\n"
            'printf "PROCESS_SNAPSHOT\\n"\n'
            "top -b -n1 -w 80\n"
        ),
    },
    "linux-processes-independent": {
        "commands": ["sleep", "ps", "kill"],
        "script": (
            "sleep 30 &\n"
            "pid=$!\n"
            'ps -p "$pid" -o pid=,comm=\n'
            'kill "$pid"\n'
            'if wait "$pid" 2>/dev/null; then printf "ERROR: process unexpectedly succeeded\\n"; exit 1; fi\n'
            'printf "PROCESS_TERMINATED=yes\\n"\n'
        ),
    },
    "linux-system-guided": {
        "commands": ["df -h", "du -sh", "free -h", "uname -r"],
        "requires": ["du", "free", "awk"],
        "script": (
            'printf "KERNEL=%s\\n" "$(uname -r)"\n'
            'printf "DISK_HOME\\n"\n'
            'df -h "$HOME"\n'
            'printf "WORKSPACE_SIZE\\n"\n'
            'du -sh "$HOME/academyLab/linux-course/{learner_id}/linux-system-guided"\n'
            'printf "MEMORY\\n"\n'
            "free -h\n"
            'test -n "$(uname -r)"\n'
        ),
    },
    "linux-system-independent": {
        "commands": ["df", "du", "free", "uname"],
        "requires": ["du", "free", "awk"],
        "script": (
            'mkdir -p system-check\n'
            'printf "ubuntu-26-production-support\\n" > system-check/report.txt\n'
            'test -s system-check/report.txt\n'
            "printf 'DISK=%s\\n' \"$(df -h \\\"$HOME\\\" | tail -n 1 | awk '{{print $4}}')\"\n"
            "printf 'WORKSPACE_BYTES=%s\\n' \"$(du -sb system-check | awk '{{print $1}}')\"\n"
            "printf 'MEMORY_AVAILABLE=%s\\n' \"$(free -h | awk '/^Mem:/ {{print $7}}')\"\n"
            'printf "ARCH=%s\\n" "$(uname -m)"\n'
        ),
    },
    "linux-network-guided": {
        "commands": ["ping -c1", "curl", "ss", "ip"],
        "requires": ["curl", "ip", "ss", "ping"],
        "script": (
            'printf "LOOPBACK_PING\\n"\n'
            'ping -c 1 -W 2 127.0.0.1\n'
            'printf "IP_ADDRESS\\n"\n'
            'ip -brief address show | head -n 10\n'
            'printf "LISTENING_SOCKETS\\n"\n'
            'ss -tunl | head -n 10\n'
            'printf "HTTP_LOCALHOST\\n"\n'
            'curl -fsS --max-time 3 http://127.0.0.1:8765/api/health || printf "LOCAL_SERVER_NOT_RUNNING\\n"\n'
        ),
    },
    "linux-network-independent": {
        "commands": ["ping", "curl", "ss", "ip"],
        "requires": ["curl", "ip", "ss", "ping"],
        "script": (
            'ping -c 1 -W 2 127.0.0.1 >/dev/null\n'
            'test -n "$(ip -brief address show | head -n 1)"\n'
            'ss -tunl >/dev/null\n'
            'curl -fsS --max-time 3 http://127.0.0.1:8765/api/health >/dev/null 2>&1 || true\n'
            'printf "PING_OK=yes\\n"\n'
            'printf "INTERFACES=%s\\n" "$(ip -brief address show | wc -l)"\n'
            'printf "SOCKET_ROWS=%s\\n" "$(ss -tunl | wc -l)"\n'
        ),
    },
    "linux-env-guided": {
        "commands": ["printenv HOME", "export", "printenv"],
        "script": (
            'printf "HOME=%s\\n" "$(printenv HOME)"\n'
            'export ACADEMY_CASE_ID="LAB-01-READONLY"\n'
            'test "$(printenv ACADEMY_CASE_ID)" = "LAB-01-READONLY"\n'
            'printf "CASE=%s\\n" "$(printenv ACADEMY_CASE_ID)"\n'
            'printf "USER=%s PATH_ENTRIES=%s\\n" "$(id -un)" "$(printf "%s" "$PATH" | tr ":" "\\n" | wc -l)"\n'
        ),
    },
    "linux-env-independent": {
        "commands": ["date -u", "df -h", "id", "grep"],
        "script": (
            'printf "UTC=%s\\n" "$(date -u +%Y-%m-%dT%H:%M:%SZ)"\n'
            "id\n"
            'df -h "$HOME"\n'
            'grep -n "ERROR" fixtures/production-support.log\n'
            'printf "EVIDENCE_SOURCE=%s\\n" "fixtures/production-support.log"\n'
        ),
    },
}


def exercise_ids():
    return set(_EXERCISES)


def _wsl_executable():
    executable = shutil.which("wsl.exe")
    if executable:
        return executable
    system_root = os.environ.get("SystemRoot", r"C:\Windows")
    candidate = Path(system_root) / "System32" / "wsl.exe"
    return str(candidate) if candidate.is_file() else None


def _decode_output(value):
    """Normaliza la salida de WSL a `str`.

    Acepta `str` (contrato actual de `_invoke_wsl`) y `bytes` (por ejemplo, en el
    camino de timeout o si un llamador interno entrega bytes). No decodifica
    dos veces y no lanza TypeError por tipo de entrada.
    """
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, (bytes, bytearray)):
        data = bytes(value)
        if not data:
            return ""
        if data[:2] in (b"\xff\xfe", b"\xfe\xff") or b"\x00" in data[:32]:
            return data.decode("utf-16", errors="replace")
        return data.decode("utf-8", errors="replace")
    return str(value)


def _invoke_wsl(arguments, input_bytes=None, timeout=30):
    executable = _wsl_executable()
    if not executable:
        raise LinuxRuntimeError("No se encontró wsl.exe en este equipo.")
    try:
        completed = subprocess.run(
            [executable, *arguments],
            input=input_bytes,
            capture_output=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        stdout = _decode_output(exc.stdout or b"")
        stderr = _decode_output(exc.stderr or b"")
        raise LinuxRuntimeError(
            "La operación WSL excedió el tiempo máximo permitido."
        ) from exc
    except OSError as exc:
        raise LinuxRuntimeError(f"No se pudo iniciar WSL: {exc}") from exc
    return completed.returncode, _decode_output(completed.stdout), _decode_output(completed.stderr)


def _get_active_distro():
    with _distro_lock:
        return _active_distro


def _set_active_distro(value):
    global _active_distro
    with _distro_lock:
        _active_distro = value


def _wsl_command(arguments, input_bytes=None, timeout=30):
    return _invoke_wsl(
        ["--distribution", _get_active_distro() or DISTRO, "--exec", *arguments],
        input_bytes=input_bytes,
        timeout=timeout,
    )


def _parse_wsl_list(output):
    distros = {}
    for line in output.splitlines():
        columns = line.strip().lstrip("* ").split()
        if len(columns) >= 3 and columns[-1].isdigit():
            distros[columns[0].casefold()] = int(columns[-1])
    return distros


def _parse_wsl_list_with_state(output):
    """Devuelve `{nombre_normalizado: {state, version}}` de `wsl --list --verbose`.

    Unifica la interpretación de nombre, estado y versión para `_check_distro_installed`
    y `_check_status`. Ignora encabezados y filas inesperadas; conserva el estado
    tal como lo informa WSL.
    """
    distros = {}
    for raw_line in output.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        line = line.lstrip("*").strip()
        columns = line.split()
        if len(columns) < 3:
            continue
        name = columns[0].casefold()
        version_token = columns[-1]
        if not version_token.isdigit():
            continue
        distros[name] = {"state": columns[-2], "version": int(version_token)}
    return distros


def _check_distro_installed():
    """Chequeo ligero: solo lista distribuciones WSL, no inicia ninguna."""
    if os.name != "nt":
        return {
            "available": False,
            "distribution": None,
            "state": None,
            "version": None,
            "reason": "El entorno Ubuntu/WSL solo se habilita en Windows.",
        }
    try:
        code, stdout, stderr = _invoke_wsl(["--list", "--verbose"], timeout=10)
    except LinuxRuntimeError as exc:
        return {
            "available": False,
            "distribution": None,
            "state": None,
            "version": None,
            "reason": str(exc),
        }
    if code != 0:
        return {
            "available": False,
            "distribution": None,
            "state": None,
            "version": None,
            "reason": f"No se pudieron consultar las distribuciones WSL (código {code}).",
        }

    distros = {}
    for line in stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        line = line.lstrip("*").strip()
        columns = line.split()
        if len(columns) < 3:
            continue
        name = columns[0].casefold()
        version_token = columns[-1]
        state_token = columns[-2]
        if not version_token.isdigit():
            continue
        distros[name] = {"state": state_token, "version": int(version_token)}

    distro_name = next(
        (name for name in (DISTRO.casefold(), *[n for n in sorted(distros) if n.startswith(DISTRO.casefold() + "-")]) if name in distros),
        None,
    )
    if distro_name is None:
        return {
            "available": False,
            "distribution": None,
            "state": None,
            "version": None,
            "reason": f"No se encontró la distribución {DISTRO}; instálala e inicializa su usuario.",
        }

    info = distros[distro_name]
    state = info["state"].casefold()
    is_running = state == "running"
    return {
        "available": is_running,
        "distribution": DISTRO,
        "state": state,
        "version": info["version"],
        "reason": None if is_running else f"La distribución {DISTRO} está {state}.",
    }


def _check_status():
    global _active_distro
    if os.name != "nt":
        return {"available": False, "reason": "El entorno Ubuntu/WSL solo se habilita en Windows."}
    try:
        code, stdout, stderr = _invoke_wsl(["--list", "--verbose"])
    except LinuxRuntimeError as exc:
        return {"available": False, "reason": str(exc)}
    if code != 0:
        detail = stderr.strip() or stdout.strip()
        if re.search(r"(?im)^\s*usage:\s*wsl\.exe\b", detail):
            return {
                "available": False,
                "reason": (
                    f"wsl.exe no admite '--list --verbose' (código {code}). "
                    "Actualiza WSL y vuelve a comprobar el entorno."
                ),
            }
        diagnostic = next((line.strip() for line in detail.splitlines() if line.strip()), "")
        if len(diagnostic) > 180:
            diagnostic = diagnostic[:177] + "..."
        return {
            "available": False,
            "reason": (
                f"No se pudieron consultar las distribuciones WSL (código {code}). "
                f"Detalle: {diagnostic or 'sin información adicional.'}"
            ),
        }

    distros = _parse_wsl_list_with_state(stdout)
    preferred_names = (
        DISTRO.casefold(),
        *(
            name
            for name in sorted(distros)
            if name.startswith(DISTRO.casefold() + "-")
        ),
    )
    distro_name = next(
        (name for name in preferred_names if name in distros),
        None,
    )
    if distro_name is None:
        _set_active_distro(None)
        return {
            "available": False,
            "state": None,
            "distribution": None,
            "version": None,
            "reason": f"No se encontró la distribución {DISTRO}; instálala e inicializa su usuario.",
        }
    info = distros[distro_name]
    state = info["state"]
    version = info["version"]
    if state.casefold() == "stopped":
        _set_active_distro(None)
        return {
            "available": False,
            "state": "stopped",
            "distribution": DISTRO,
            "version": version,
            "reason": f"La distribución {DISTRO} está stopped.",
        }
    if version != 2:
        _set_active_distro(None)
        return {
            "available": False,
            "state": state.casefold(),
            "distribution": DISTRO,
            "version": version,
            "reason": f"{DISTRO} usa WSL {version}; el curso requiere WSL 2.",
        }
    _set_active_distro(
        next(
            (
                line.strip().lstrip("*").strip().split(None, 1)[0]
                for line in stdout.splitlines()
                if line.strip()
                and line.strip().lstrip("*").strip().split(None, 1)[0].casefold() == distro_name
            ),
            DISTRO,
        )
    )

    _deadline = time.monotonic() + 60

    def _remaining():
        return max(1, int(_deadline - time.monotonic()))

    try:
        code, uid, stderr = _wsl_command(["/usr/bin/id", "-u"], timeout=_remaining())
        if code != 0:
            return {"available": False, "reason": stderr.strip() or "No se pudo consultar el usuario Linux."}
        if uid.strip() == "0":
            return {"available": False, "reason": "Inicializa un usuario Ubuntu normal; no se ejecutan prácticas como root."}
        code, home, stderr = _wsl_command(["/usr/bin/printenv", "HOME"], timeout=_remaining())
        if code != 0:
            return {"available": False, "reason": stderr.strip() or "No se pudo validar el directorio HOME."}
        home_path = PurePosixPath(home.strip())
        if (
            not home_path.is_absolute()
            or len(home_path.parts) < 3
            or home_path.parts[:2] != ("/", "home")
            or ".." in home_path.parts
        ):
            return {"available": False, "reason": "El HOME de Ubuntu no está dentro de /home."}
        required = "bash cat chmod chown cp date df find grep head id less mkdir mv printenv ps rm sed sleep sort stat tail top touch tr uname wc"
        check_script = (
            f"missing=''; for tool in {required}; do "
            'command -v "$tool" >/dev/null 2>&1 || missing="$missing $tool"; '
            'done; printf "%s" "$missing"'
        )
        code, missing, stderr = _wsl_command(
            ["/usr/bin/bash", "--noprofile", "--norc", "-c", check_script],
            timeout=_remaining(),
        )
        if code != 0:
            return {"available": False, "reason": stderr.strip() or "No se pudieron verificar las herramientas Ubuntu."}
        if missing.strip():
            return {
                "available": False,
                "reason": f"Faltan herramientas requeridas en Ubuntu:{missing.strip()}.",
            }
        code, kernel, stderr = _wsl_command(["/usr/bin/uname", "-r"], timeout=_remaining())
        if code != 0:
            return {"available": False, "reason": stderr.strip() or "No se pudo consultar el kernel WSL 2."}
    except LinuxRuntimeError as exc:
        return {"available": False, "reason": str(exc)}
    return {
        "available": True,
        "distribution": _get_active_distro(),
        "state": "running",
        "wsl_version": 2,
        "version": 2,
        "kernel": kernel.strip(),
        "home": str(home_path),
    }


def status(force_refresh=False):
    global _status_cache, _status_checked_at
    with _status_lock:
        now = time.monotonic()
        if not force_refresh and _status_cache is not None and now - _status_checked_at < _STATUS_TTL:
            return dict(_status_cache)
        _status_cache = _check_distro_installed()
        _status_checked_at = now
        return dict(_status_cache)


def clear_status_cache():
    global _status_cache, _status_checked_at
    with _status_lock:
        _status_cache = None
        _status_checked_at = 0.0


_TERMINAL_SESSIONS: dict[str, str] = {}
_terminal_lock = threading.Lock()
TERMINAL_TIMEOUT = 10
TERMINAL_WORKSPACE_DIR = "terminal"

_ALLOWED_TERMINAL_COMMANDS = {
    "pwd", "ls", "cd", "mkdir", "touch", "cat", "echo", "grep",
    "find", "head", "tail", "wc", "date", "id", "df", "du",
    "uname", "stat", "chmod", "cp", "mv", "rm", "ps", "kill",
    "ping", "curl", "ip", "ss",
}

_FORBIDDEN_TERMINAL_COMMANDS = {
    "sudo", "su", "apt", "apt-get", "yum", "dnf", "systemctl",
    "service", "reboot", "shutdown", "halt", "init", "mkfs",
    "fdisk", "dd",
}

_FORBIDDEN_TERMINAL_PATTERNS = [
    r";", r"&", r"\|", r">", r">>", r"<", r"\$", r"`",
    r"\(|\)", r"\{|\}", r"!", r"~", r"\\",
]


def _terminal_workspace_path(learner_id):
    try:
        normalized_id = str(uuid.UUID(learner_id))
    except (ValueError, TypeError, AttributeError) as exc:
        raise LinuxRuntimeError("Identificador de alumno inválido.") from exc
    return f"$HOME/academyLab/linux-course/{normalized_id}/{TERMINAL_WORKSPACE_DIR}"


def _terminal_cwd(learner_id):
    with _terminal_lock:
        return _TERMINAL_SESSIONS.get(learner_id, _terminal_workspace_path(learner_id))


def _set_terminal_cwd(learner_id, path):
    with _terminal_lock:
        _TERMINAL_SESSIONS[learner_id] = path


def _reset_terminal_session(learner_id):
    with _terminal_lock:
        _TERMINAL_SESSIONS.pop(learner_id, None)


def _validate_terminal_command(command):
    if not isinstance(command, str) or not command.strip():
        return None, "El comando no puede estar vacío."
    for pattern in _FORBIDDEN_TERMINAL_PATTERNS:
        if re.search(pattern, command):
            return None, "El comando contiene caracteres de shell no permitidos."
    try:
        parts = shlex.split(command)
    except ValueError as exc:
        return None, f"No se pudo interpretar el comando: {exc}"
    if not parts:
        return None, "El comando no puede estar vacío."
    base = parts[0]
    if base in _FORBIDDEN_TERMINAL_COMMANDS:
        return None, f"El comando '{base}' no está permitido."
    if base not in _ALLOWED_TERMINAL_COMMANDS:
        return None, f"El comando '{base}' no está permitido en la terminal."
    return parts, None


def _is_path_within_workspace(resolved_path, workspace_path):
    resolved = resolved_path.rstrip("/")
    workspace = workspace_path.rstrip("/")
    return resolved == workspace or resolved.startswith(workspace + "/")


def terminal_command(learner_id, command):
    parts, error = _validate_terminal_command(command)
    if error:
        return {
            "ok": False,
            "output": "",
            "error": error,
            "exit_code": None,
            "cwd": _terminal_cwd(learner_id),
        }
    base = parts[0]
    cwd = _terminal_cwd(learner_id)

    if base == "less":
        transformed = (
            f'TERM=dumb LESS=FRX {shlex.join(parts)}'
        )
        script = f'cd "{cwd}" && {transformed}'
    elif base == "cd":
        if len(parts) < 2:
            target = cwd
        else:
            target = parts[1]
        script = f'cd "{cwd}" && cd "{target}" && pwd'
    else:
        script = f'cd "{cwd}" && {shlex.join(parts)}'

    try:
        code, stdout, stderr = _wsl_command(
            ["/usr/bin/bash", "--noprofile", "--norc", "-c", script],
            timeout=TERMINAL_TIMEOUT,
        )
    except LinuxRuntimeError as exc:
        return {
            "ok": False,
            "output": "",
            "error": str(exc),
            "exit_code": None,
            "cwd": cwd,
        }

    output = stdout if len(stdout) <= MAX_OUTPUT else stdout[:MAX_OUTPUT - 64] + "\n[output truncado]\n" + stdout[-32:]
    error_out = stderr if len(stderr) <= MAX_OUTPUT else stderr[:MAX_OUTPUT - 64] + "\n[output truncado]\n" + stderr[-32:]

    new_cwd = cwd
    if base == "cd" and code == 0 and stdout.strip():
        candidate = stdout.strip().splitlines()[-1]
        workspace = _terminal_workspace_path(learner_id)
        if _is_path_within_workspace(candidate, workspace):
            new_cwd = candidate
            _set_terminal_cwd(learner_id, new_cwd)
        else:
            return {
                "ok": False,
                "output": "",
                "error": "No se puede salir del directorio de trabajo asignado.",
                "exit_code": code,
                "cwd": cwd,
            }

    return {
        "ok": code == 0 and not error_out,
        "output": output,
        "error": error_out if error_out else None,
        "exit_code": code,
        "cwd": new_cwd,
    }


def _workspace_path(learner_id, exercise_id):
    try:
        normalized_id = str(uuid.UUID(learner_id))
    except (ValueError, TypeError, AttributeError) as exc:
        raise LinuxRuntimeError("Identificador de alumno inválido.") from exc
    if not isinstance(exercise_id, str) or not re.fullmatch(r"[a-z0-9-]{1,60}", exercise_id):
        raise LinuxRuntimeError("El ejercicio Linux solicitado no está permitido.")
    return f"$HOME/academyLab/linux-course/{normalized_id}/{exercise_id}"


def _windows_path_in_wsl(path):
    resolved = path.resolve()
    drive = resolved.drive.rstrip(":").lower()
    if not drive or not resolved.is_absolute():
        raise LinuxRuntimeError("No se pudo resolver el fixture local del curso.")
    suffix = resolved.as_posix()[len(resolved.drive.replace("\\", "/")):].lstrip("/")
    return f"/mnt/{drive}/{suffix}"


def _prepare_workspace(learner_id, exercise_id, status_result, fixture):
    workspace = _workspace_path(learner_id, exercise_id)
    home = status_result["home"]
    normalized_id = str(uuid.UUID(learner_id))
    absolute_workspace = f"{home}/academyLab/linux-course/{normalized_id}/{exercise_id}"
    code, _, stderr = _wsl_command(
        ["/usr/bin/mkdir", "-p", absolute_workspace, f"{absolute_workspace}/fixtures"]
    )
    if code != 0:
        raise LinuxRuntimeError(stderr.strip() or "No se pudo preparar el espacio aislado de práctica.")
    fixture_source = _windows_path_in_wsl(fixture)
    code, _, stderr = _wsl_command(
        ["/usr/bin/cp", "--", fixture_source, f"{absolute_workspace}/fixtures/{fixture.name}"]
    )
    if code != 0:
        raise LinuxRuntimeError(stderr.strip() or "No se pudo copiar el fixture al espacio de práctica Ubuntu.")
    return workspace


def _run_script(script, status_result, timeout=COMMAND_TIMEOUT):
    try:
        code, stdout, stderr = _wsl_command(
            [
                "/usr/bin/bash",
                "--noprofile",
                "--norc",
                "-c",
                script,
            ],
            timeout=timeout,
        )
    except LinuxRuntimeError as exc:
        return {
            "returncode": None,
            "stdout": "",
            "stderr": str(exc),
            "passed": False,
            "runtime": status_result.get("kernel"),
        }
    output = (
        stdout
        if len(stdout) <= MAX_OUTPUT
        else stdout[: MAX_OUTPUT - 64] + "\n[output truncated]\n" + stdout[-32:]
    )
    error = (
        stderr
        if len(stderr) <= MAX_OUTPUT
        else stderr[: MAX_OUTPUT - 64] + "\n[output truncated]\n" + stderr[-32:]
    )
    passed = code == 0 and _SUCCESS_MARKER in stdout
    return {
        "returncode": code,
        "stdout": output,
        "stderr": error,
        "passed": passed,
        "runtime": status_result.get("kernel"),
    }


def _missing_exercise_tools(exercise_id):
    """Herramientas adicionales declaradas por el ejercicio que no están instaladas."""
    requires = _EXERCISES[exercise_id].get("requires", ())
    if not requires:
        return []
    check_script = (
        "missing=''; for tool in " + " ".join(requires) + "; do "
        'command -v "$tool" >/dev/null 2>&1 || missing="$missing $tool"; '
        'done; printf "%s" "$missing"'
    )
    try:
        code, missing, stderr = _wsl_command(
            ["/usr/bin/bash", "--noprofile", "--norc", "-c", check_script]
        )
    except LinuxRuntimeError as exc:
        raise LinuxRuntimeError(
            f"No se pudo verificar las herramientas del ejercicio {exercise_id}: {exc}"
        ) from exc
    if code != 0:
        detail = stderr.strip() or f"código {code}"
        raise LinuxRuntimeError(
            f"No se pudo verificar las herramientas del ejercicio {exercise_id} ({detail})."
        )
    return missing.split()


def run_exercise(learner_id, exercise_id):
    if exercise_id not in _EXERCISES:
        raise LinuxRuntimeError("El ejercicio Linux solicitado no está permitido.")
    with _execution_lock:
        runtime = _check_status()
        if not runtime.get("available"):
            raise LinuxRuntimeError(runtime.get("reason", "Ubuntu no está disponible."))
        missing = _missing_exercise_tools(exercise_id)
        if missing:
            raise LinuxRuntimeError(
                "Faltan herramientas requeridas por el ejercicio "
                f"{exercise_id} en Ubuntu: {' '.join(missing)}."
            )
        workspace = _prepare_workspace(
            learner_id,
            exercise_id,
            runtime,
            COURSE_FIXTURE,
        )
        command = _EXERCISES[exercise_id]
        script = (
            "set -euo pipefail\n"
            "export LC_ALL=C\n"
            f"workspace={workspace}\n"
            'cd "$workspace"\n'
            f'{command["script"].format(learner_id=str(uuid.UUID(learner_id)))}'
            f'printf "\\n{_SUCCESS_MARKER}\\n"\n'
        )
        result = _run_script(script, runtime)
    result["commands"] = command["commands"]
    result["exercise_id"] = exercise_id
    if not result["passed"]:
        result["feedback"] = (
            "La verificación real en Ubuntu no terminó correctamente. "
            "Revisa el error y vuelve a intentar; no se guardó una aprobación."
        )
    return result


def run_project_analysis(learner_id):
    with _execution_lock:
        runtime = _check_status()
        if not runtime.get("available"):
            return {
                "passed": False,
                "error": runtime.get("reason", "Ubuntu no está disponible."),
                "stdout": "",
                "stderr": "",
                "runtime": None,
                "error_ids": [],
                "pending_ids": [],
            }
        try:
            workspace = _prepare_workspace(
                learner_id,
                "project-support-basic",
                runtime,
                CAPSTONE_LOG,
            )
        except LinuxRuntimeError as exc:
            return {
                "passed": False,
                "error": str(exc),
                "stdout": "",
                "stderr": "",
                "runtime": runtime.get("kernel"),
                "error_ids": [],
                "pending_ids": [],
            }
        script = (
            "set -euo pipefail\n"
            "export LC_ALL=C\n"
            f"workspace={workspace}\n"
            'cd "$workspace"\n'
            'printf "ERROR_IDS_BEGIN\\n"\n'
            'grep "level=ERROR" fixtures/basic_capstone_events.log '
            '| sed -n "s/.*id_operacion=\\([^ ]*\\).*/\\1/p" | sort -u\n'
            'printf "PENDING_IDS_BEGIN\\n"\n'
            'grep "level=PENDIENTE" fixtures/basic_capstone_events.log '
            '| sed -n "s/.*id_operacion=\\([^ ]*\\).*/\\1/p" | sort -u\n'
            f'printf "\\n{_SUCCESS_MARKER}\\n"\n'
        )
        result = _run_script(script, runtime)
    error_ids = []
    pending_ids = []
    current = None
    for line in result["stdout"].splitlines():
        if line == "ERROR_IDS_BEGIN":
            current = error_ids
        elif line == "PENDING_IDS_BEGIN":
            current = pending_ids
        elif line == _SUCCESS_MARKER:
            current = None
        elif current is not None and re.fullmatch(r"[A-Za-z0-9_-]{1,40}", line):
            current.append(line)
    result["error_ids"] = sorted(set(error_ids))
    result["pending_ids"] = sorted(set(pending_ids))
    result["commands"] = [
        "grep level=ERROR",
        "grep level=PENDIENTE",
        "sed",
        "sort -u",
    ]
    if not result["passed"]:
        result["error"] = "La investigación del log del proyecto no pasó la verificación en Ubuntu."
    return result
