"""Adaptadores de ciclo de vida para entornos de ejecución de academyLab.

El administrador central solo conoce la interfaz EnvironmentAdapter. Cada
adaptador declara su tipo, los cursos que lo usan y operaciones validadas.
"""

from dataclasses import dataclass
from typing import Callable, Optional


@dataclass
class AdapterResult:
    ok: bool
    resource_id: Optional[str] = None
    message: str = ""


class EnvironmentAdapter:
    environment_type = "generic"
    course_ids = ()
    shared = False
    requires_external_start = False
    policy = {}

    def start(self, session):
        return AdapterResult(True, None, "Entorno en proceso; no requiere inicio externo.")

    def health_check(self, resource_id):
        return True

    def stop(self, resource_id):
        return AdapterResult(True, None, "Entorno en proceso; no requiere apagado externo.")

    def cleanup(self, resource_id):
        return AdapterResult(True, None, "")


class InProcessEnvironmentAdapter(EnvironmentAdapter):
    """Entornos que viven dentro del backend compartido (terminal virtual, Python)."""


class LinuxTerminalAdapter(InProcessEnvironmentAdapter):
    environment_type = "linux_terminal"
    course_ids = ("linux",)
    requires_external_start = False


class PythonRuntimeAdapter(InProcessEnvironmentAdapter):
    environment_type = "python_runtime"
    course_ids = ("production-support", "aws-production-support")
    requires_external_start = False


class LinuxCommandAdapter(EnvironmentAdapter):
    """WSL es un recurso compartido: no se detiene por sesión individual."""

    environment_type = "linux_command"
    course_ids = ("linux",)
    shared = True
    requires_external_start = False

    def start(self, session):
        return AdapterResult(True, "wsl", "WSL es compartido; no se inicia por sesión.")

    def stop(self, resource_id):
        return AdapterResult(True, None, "WSL es compartido; no se detiene por sesión.")


class Lab01EnvironmentAdapter(EnvironmentAdapter):
    environment_type = "lab01"
    course_ids = ("aws-production-support",)
    shared = True
    requires_external_start = True

    def __init__(self, start_fn: Callable[[], tuple], stop_fn: Callable[[], tuple], health_fn: Callable[[], bool]):
        self._start = start_fn
        self._stop = stop_fn
        self._health = health_fn

    def start(self, session):
        started, message = self._start()
        return AdapterResult(started, "lab01", message)

    def health_check(self, resource_id):
        return bool(self._health())

    def stop(self, resource_id):
        stopped, message = self._stop()
        return AdapterResult(stopped, None, message)


class AdapterRegistry:
    def __init__(self):
        self._adapters = {}
        self._courses = {}

    def register(self, adapter, course_ids=None):
        for course_id in course_ids or adapter.course_ids:
            key = (course_id, adapter.environment_type)
            if key in self._adapters:
                raise ValueError(f"Adaptador duplicado para {course_id}/{adapter.environment_type}.")
            self._adapters[key] = adapter
            self._courses.setdefault(course_id, set()).add(adapter.environment_type)

    def get(self, course_id, environment_type):
        return self._adapters.get((course_id, environment_type))

    def for_course(self, course_id, environment_type=None):
        if environment_type:
            return self.get(course_id, environment_type)
        types = self._courses.get(course_id, set())
        if len(types) == 1:
            return self._adapters[(course_id, next(iter(types)))]
        return None

    def supported_course(self, course_id):
        return course_id in self._courses

    def environments_for_course(self, course_id):
        return sorted(self._courses.get(course_id, set()))


def default_registry():
    registry = AdapterRegistry()
    registry.register(LinuxTerminalAdapter())
    registry.register(PythonRuntimeAdapter())
    registry.register(LinuxCommandAdapter())
    return registry