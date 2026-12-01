"""Adaptador entre learning_service y el motor virtual Linux.

Traduce la API del motor (que lanza VirtualLinuxError y devuelve dicts) a
respuestas controladas, sin exponer rutas del servidor ni trazas internas.
El motor es la única implementación de comandos y filesystem virtual.
"""

import linux_virtual_engine


class VirtualTerminalError(ValueError):
    """Error controlado de la terminal virtual (se traduce a respuesta 400)."""


def _engine():
    # Una instancia por operación: los locks y la persistencia son compartidos
    # por todas las instancias del proceso.
    return linux_virtual_engine.VirtualLinuxEngine()


def _criteria(exercise):
    """Requisitos declarados por el propio ejercicio (sin reglas fijas)."""
    criteria = exercise.get("validation") if isinstance(exercise, dict) else None
    return criteria if isinstance(criteria, list) else []


def _failure(message):
    return {
        "ok": False,
        "output": "",
        "error": message,
        "exit_code": 1,
        "cwd": linux_virtual_engine.VIRTUAL_HOME,
    }


def execute_command(learner_id, command):
    """Ejecuta un comando y devuelve el contrato {ok, output, error, exit_code, cwd}."""
    try:
        result = _engine().execute(learner_id, command)
    except linux_virtual_engine.VirtualLinuxError as exc:
        raise VirtualTerminalError(
            "La terminal virtual no pudo procesar el comando."
        ) from exc
    except OSError:
        return _failure("No se pudo guardar el estado de la terminal virtual.")
    if not result.get("ok") and str(result.get("error", "")).startswith("Error de persistencia"):
        # No se exponen detalles internos de E/S al alumno.
        return _failure("No se pudo guardar el estado de la terminal virtual.")
    return result


def current_cwd(learner_id):
    """Directorio de trabajo virtual actual del alumno."""
    try:
        loaded = _engine().load_state(learner_id)
    except linux_virtual_engine.VirtualLinuxError as exc:
        raise VirtualTerminalError(
            "No se pudo recuperar el estado de la terminal virtual."
        ) from exc
    except OSError:
        return linux_virtual_engine.VIRTUAL_HOME
    if loaded is None:
        return linux_virtual_engine.VIRTUAL_HOME
    return loaded[1].cwd_path


def _matches(item, node):
    if item.get("type") == "directory":
        if not isinstance(node, linux_virtual_engine.VirtualDirectory):
            return False
        if item.get("not_empty"):
            return bool(node.children)
        return True
    if item.get("type") == "file":
        if not isinstance(node, linux_virtual_engine.VirtualFile):
            return False
        if item.get("not_empty"):
            return node.size > 0
        if "content" in item:
            return node.content == item["content"]
        return True
    return False


def evaluate_exercise(learner_id, exercise):
    """Verifica el estado del filesystem virtual según los criterios del ejercicio.

    Devuelve (correct, feedback, execution_result). No ejecuta comandos.
    """
    try:
        loaded = _engine().load_state(learner_id)
    except linux_virtual_engine.VirtualLinuxError as exc:
        raise VirtualTerminalError(
            "No se pudo recuperar el estado de la terminal virtual."
        ) from exc
    except OSError:
        return (
            False,
            "No se pudo verificar el estado de la terminal virtual.",
            {"error": "state_unavailable", "persistence": "virtual"},
        )

    if loaded is None:
        filesystem = linux_virtual_engine.VirtualFilesystem(learner_id)
    else:
        filesystem = loaded[0]

    resolver = linux_virtual_engine.VirtualPathResolver(filesystem.root)
    missing = []
    for item in _criteria(exercise):
        path = item.get("path")
        # Los criterios se resuelven desde la raíz virtual del alumno (HOME),
        # no desde el directorio actual, igual que la validación anterior.
        node = resolver.resolve(path, filesystem.terminal) if isinstance(path, str) else None
        if not _matches(item, node):
            missing.append(path)

    correct = not missing
    feedback = (
        "Ejercicio aprobado: se verificó el estado del filesystem virtual."
        if correct
        else "Aún no se cumple el objetivo: faltan rutas requeridas en la terminal virtual."
    )
    execution_result = {
        "missing": missing,
        "cwd": resolver.normalize_cwd_for_display(filesystem.cwd),
        "persistence": "virtual",
    }
    return correct, feedback, execution_result