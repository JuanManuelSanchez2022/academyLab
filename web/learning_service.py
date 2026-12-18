"""Content delivery, safe practice validators, and learner evaluation rules."""

import ast
import csv
import io
import json
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import time
import uuid
from collections import Counter
from decimal import Decimal, InvalidOperation
from pathlib import Path

import progress_store
import linux_runtime
import linux_virtual_adapter


WEB_DIR = Path(__file__).resolve().parent
CATALOG_PATH = WEB_DIR / "catalog" / "learning_catalog.json"
CONFIG_PATH = WEB_DIR / "platform_config.json"
BASIC_CONTENT_PATH = WEB_DIR / "catalog" / "basic_courses.json"
INTERMEDIATE_CONTENT_PATH = WEB_DIR / "catalog" / "intermediate_courses.json"
ADVANCED_CONTENT_PATH = WEB_DIR / "catalog" / "advanced_courses.json"
LINUX_CONTENT_PATH = WEB_DIR / "catalog" / "linux_basic.json"
COURSE_DATA = WEB_DIR / "course_data"
MINIMUM_SCORE = 80
MAX_QUERY_LENGTH = 4000
MAX_TEXT_LENGTH = 2000
MAX_CODE_LENGTH = 3000
MAX_EXECUTION_STEPS = 100000
PYTHON_EXEC_TIMEOUT_SECONDS = 5


LEVEL_CONTENT_PATHS = {
    "basic": BASIC_CONTENT_PATH,
    "intermediate": INTERMEDIATE_CONTENT_PATH,
    "advanced": ADVANCED_CONTENT_PATH,
}


def _read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def catalog():
    return _read_json(CATALOG_PATH)


def _study_routes_test_mode():
    config = _read_json(CONFIG_PATH)
    return config.get("study_routes_test_mode") is True


def content(level_id: str = "basic"):
    path = LEVEL_CONTENT_PATHS.get(level_id)
    if path is None:
        raise ValueError(f"Nivel desconocido: {level_id}. Niveles válidos: {list(LEVEL_CONTENT_PATHS.keys())}")
    data = _read_json(path)
    if level_id == "basic":
        linux_course = _read_json(LINUX_CONTENT_PATH)
        if any(course["id"] == "linux" for course in data["courses"]):
            raise ValueError("Linux debe definirse únicamente en linux_basic.json.")
        data["courses"].insert(0, linux_course)
    return data


def linux_environment_status():
    status = linux_runtime.status()
    return {
        key: status[key]
        for key in ("available", "reason", "distribution", "wsl_version", "kernel")
        if key in status
    }


def public_catalog():
    data = catalog()
    status = linux_runtime.status()
    test_mode = _study_routes_test_mode()
    availability = (
        "available"
        if test_mode or status.get("available")
        else "pending_environment"
    )
    note = (
        f"Ubuntu {status.get('distribution')} está operativo en WSL 2; "
        "las prácticas ejecutan comandos permitidos en un espacio aislado."
        if status.get("available")
        else status.get("reason", "Requiere Ubuntu operativo y prácticas reales verificadas.")
    )
    for course in data["courses"]:
        if course["id"] == "linux":
            basic = course["contents_by_level"]["basic"]
            basic["availability"] = availability
            basic["availability_note"] = note
            basic["module_ids"] = [
                module["id"] for module in _find_course("linux")["modules"]
            ]
    for route in data["routes"]:
        if route["id"] != "cloud-production-support":
            continue
        basic_level = next(
            (level for level in route["levels"] if level["level_id"] == "basic"),
            None,
        )
        if basic_level and basic_level.get("capstone"):
            basic_level["capstone"]["availability"] = availability
            basic_level["capstone"]["objective"] = (
                "Investigar logs y datos sintéticos, ejecutar comandos Linux en Ubuntu, "
                "usar SQL y Python, interpretar conectividad y documentar el incidente."
                if status.get("available")
                else "Integrar análisis local y completar el criterio Linux cuando Ubuntu esté operativo."
            )
    return data


def _uuid(value):
    if not isinstance(value, str) or len(value) != 36:
        raise ValueError("Identificador de alumno inválido.")
    try:
        parsed = uuid.UUID(value)
    except ValueError as exc:
        raise ValueError("Identificador de alumno inválido.") from exc
    if str(parsed) != value.lower():
        raise ValueError("Identificador de alumno inválido.")
    return str(parsed)


def _find_course(course_id, level_id="basic"):
    if not isinstance(course_id, str):
        raise ValueError("Identificador de curso inválido.")
    course = next((item for item in content(level_id)["courses"] if item["id"] == course_id), None)
    if course is None:
        raise LookupError("El curso solicitado no está disponible.")
    return course


def _find_module(course, module_id):
    module = next((item for item in course["modules"] if item["id"] == module_id), None)
    if module is None:
        raise LookupError("El módulo solicitado no existe.")
    return module


def _course_level_metadata(course_id, level_id="basic"):
    selected = next(
        (item for item in catalog()["courses"] if item["id"] == course_id),
        None,
    )
    if selected is None:
        raise LookupError("El curso solicitado no está disponible.")
    level = selected.get("contents_by_level", {}).get(level_id)
    if not isinstance(level, dict):
        raise ValueError(f"El curso {course_id} no tiene configuración de nivel {level_id}.")
    return level


def _assert_prerequisites(learner_id, course_id, level_id="basic"):
    level = _course_level_metadata(course_id, level_id)
    if _study_routes_test_mode():
        if level.get("availability") == "blocked_prerequisites":
            return
        return
    if level.get("availability") == "blocked_prerequisites":
        raise progress_store.LearningAccessError("El curso está bloqueado por requisitos previos.")
    missing = progress_store.missing_competencies(
        learner_id,
        level.get("prerequisites", []),
    )
    if missing:
        raise progress_store.LearningAccessError(
            "Faltan competencias previas para iniciar este curso."
        )


def _assert_module_access(learner_id, course, module, activity_type, level_id="basic",
                          require_environment=True):
    _assert_prerequisites(learner_id, course["id"], level_id)
    test_mode = _study_routes_test_mode()
    if course["id"] == "linux" and require_environment and not test_mode:
        environment = linux_runtime.status()
        if not environment.get("available"):
            raise progress_store.LearningAccessError(
                environment.get("reason", "Ubuntu/WSL 2 no están disponibles.")
            )
    if not progress_store.course_is_enrolled(learner_id, course["id"]):
        raise progress_store.LearningAccessError("Inicia el curso antes de realizar esta actividad.")

    module_index = course["modules"].index(module)
    if test_mode:
        if activity_type == "assessment":
            return
        return
    completed_modules = progress_store.completed_module_ids(learner_id, course["id"])
    if any(
        item["id"] not in completed_modules
        for item in course["modules"][:module_index]
    ):
        raise progress_store.LearningAccessError(
            "Completa los módulos anteriores antes de continuar."
        )

    if activity_type == "assessment":
        required_exercises = {
            module["guided_practice"]["id"],
            module["independent_practice"]["id"],
        }
        passed_exercises = progress_store.passed_exercise_ids(
            learner_id,
            course["id"],
            module["id"],
        )
        if not required_exercises.issubset(passed_exercises):
            raise progress_store.LearningAccessError(
                "Aprueba las prácticas guiada e independiente antes de rendir la evaluación."
            )


def _project_prerequisites():
    route = next(
        (item for item in catalog()["routes"] if item["id"] == "cloud-production-support"),
        None,
    )
    if route is None:
        raise ValueError("No se encontró la ruta Cloud / Production Support.")
    level = next(
        (item for item in route["levels"] if item["level_id"] == "basic"),
        None,
    )
    if level is None:
        raise ValueError("No se encontró la ruta Básica de Production Support.")
    return level["capstone"].get("prerequisites", [])


def _assert_project_access(learner_id, course):
    _assert_prerequisites(learner_id, course["id"], "basic")
    if not progress_store.course_is_enrolled(learner_id, course["id"]):
        raise progress_store.LearningAccessError(
            "Inicia Production Support Básico antes de enviar el proyecto."
        )
    missing = progress_store.missing_competencies(
        learner_id,
        _project_prerequisites(),
    )
    if missing:
        raise progress_store.LearningAccessError(
            "Completa las competencias básicas requeridas antes de enviar el proyecto."
        )


def _public_content(value):
    hidden = {
        "correct_option",
        "feedback_by_option",
        "validator",
        "accepted_answer",
        "answer_field",
        "required_terms",
        "correct_feedback",
        "feedback_by_field",
        "incorrect_feedback",
        "processor",
        "review_topics",
        "expected_variable",
        "expected_value",
        "expected_output",
        "example_query",
        "example_code",
    }
    if isinstance(value, dict):
        return {
            key: _public_content(item)
            for key, item in value.items()
            if key not in hidden
        }
    if isinstance(value, list):
        return [_public_content(item) for item in value]
    return value


def get_course(course_id, level_id="basic"):
    selected = _find_course(course_id, level_id)
    public_course = _public_content(selected)
    public_course["minimum_score_percent"] = MINIMUM_SCORE
    if course_id == "linux":
        environment = linux_environment_status()
        public_course["environment_status"] = environment
        test_mode = _study_routes_test_mode()
        public_course["environment_required"] = (
            not test_mode and not environment["available"]
        )
        public_course["availability"] = (
            "available"
            if test_mode or environment["available"]
            else "pending_environment"
        )
    return public_course


def get_project():
    project = _public_content(content()["project"])
    environment = linux_runtime.status()
    project["availability"] = (
        "available" if environment.get("available") else "pending_environment"
    )
    project["linux_notice"] = (
        "Ubuntu/WSL 2 está verificado. El envío ejecuta grep sobre una copia aislada del log del proyecto; requiere la competencia Linux Básica."
        if environment.get("available")
        else environment.get(
            "reason",
            "Ubuntu/WSL 2 no está disponible; el criterio Linux no puede aprobarse.",
        )
    )
    project["environment_requirement"] = (
        f"Ubuntu en WSL 2 con usuario no root y herramientas del curso; "
        "el servidor ejecuta comandos predefinidos y acotados."
    )
    project["linux_environment_status"] = linux_environment_status()
    competency_titles = {
        item["id"]: item["title"]
        for item in catalog()["competencies"]
    }
    project["prerequisites"] = [
        {"id": competency_id, "title": competency_titles.get(competency_id, competency_id)}
        for competency_id in _project_prerequisites()
    ]
    return project


def start_course(learner_id, course_id, level_id="basic"):
    learner_id = _uuid(learner_id)
    selected = _find_course(course_id, level_id)
    _assert_prerequisites(learner_id, course_id, level_id)
    progress_store.start_course(
        learner_id,
        course_id,
        pending_environment=(
            not linux_runtime.status().get("available")
            if course_id == "linux"
            else selected.get("environment_required", False)
        ) if not _study_routes_test_mode() else False,
    )
    return progress_store.get_progress(learner_id)


def get_progress(learner_id):
    return progress_store.get_progress(_uuid(learner_id))


def get_terminal_cwd(learner_id):
    learner_id = _uuid(learner_id)
    return linux_virtual_adapter.current_cwd(learner_id)


def submit_terminal_command(payload):
    learner_id = _uuid(payload.get("learner_id"))
    course_id = payload.get("course_id")
    if course_id != "linux":
        raise ValueError("La terminal interactiva solo está disponible para el curso Linux.")
    if not progress_store.course_is_enrolled(learner_id, course_id):
        raise progress_store.LearningAccessError("Inicia el curso antes de usar la terminal.")
    command = payload.get("command")
    if not isinstance(command, str) or not command.strip():
        raise ValueError("El comando no puede estar vacío.")
    # La terminal educativa usa el motor virtual: no ejecuta Bash, subprocess ni WSL.
    return linux_virtual_adapter.execute_command(learner_id, command)


def validate_terminal_exercise(payload):
    learner_id = _uuid(payload.get("learner_id"))
    course_id = payload.get("course_id")
    module_id = payload.get("module_id")
    exercise_id = payload.get("exercise_id")
    if course_id != "linux":
        raise ValueError("El ejercicio de terminal solo está disponible para el curso Linux.")
    course = _find_course(course_id)
    module = _find_module(course, module_id)
    _assert_module_access(learner_id, course, module, "exercise", require_environment=False)
    exercise = _exercise(module, exercise_id)
    if exercise["type"] != "linux_terminal":
        raise ValueError("El ejercicio solicitado no es de terminal.")
    correct, feedback, execution_result = linux_virtual_adapter.evaluate_exercise(
        learner_id, exercise
    )
    result = {
        "exercise_id": exercise["id"],
        "feedback": feedback,
        "execution_result": execution_result,
        "review_recommendations": [] if correct else [module["title"]],
    }
    return _record_result(
        learner_id,
        course,
        module,
        exercise["id"],
        "exercise",
        100 if correct else 0,
        correct,
        "passed" if correct else "needs_review",
        {"exercise_id": exercise["id"]},
        result,
        exercise_id=exercise["id"],
        evidence_kind="terminal_exercise_result",
        evidence_summary=f"Ejercicio terminal {exercise['id']}: {'aprobado' if correct else 'requiere repaso'}",
    )


def _safe_text(value, field, limit=MAX_TEXT_LENGTH):
    if not isinstance(value, str) or len(value) > limit:
        raise ValueError(f"El campo {field} debe ser texto de hasta {limit} caracteres.")
    return value.strip()


def _option_result(exercise, answer):
    valid_ids = {option["id"] for option in exercise.get("options", [])}
    if not isinstance(answer, str) or answer not in valid_ids:
        return False, "Selecciona una de las opciones disponibles."
    correct = answer == exercise["correct_option"]
    feedback = exercise["feedback_by_option"].get(
        answer,
        "Respuesta incorrecta. Revisa los conceptos de este módulo antes de volver a intentarlo.",
    )
    return correct, feedback


def _validate_incident_report(exercise, answer):
    if not isinstance(answer, dict):
        return False, "Completa el informe estructurado con evidencia, impacto y siguiente paso.", {}

    field_specs = {
        field["id"]: field
        for field in exercise.get("fields", [])
        if field.get("type") != "textarea"
    }
    accepted = exercise["accepted_answer"]
    field_results = {}
    for field_id, field in field_specs.items():
        value = answer.get(field_id)
        allowed = {option["id"] for option in field.get("options", [])}
        field_results[field_id] = (
            isinstance(value, str)
            and value in allowed
            and value == accepted[field_id]
        )

    summary_key = "executive_summary" if "executive_summary" in answer else "summary"
    try:
        summary = _safe_text(answer.get(summary_key), "resumen", 500)
        summary_ok = len(summary) >= 30 and all(
            term.casefold() in summary.casefold()
            for term in exercise.get("required_terms", [])
        )
    except ValueError:
        summary_ok = False
    field_results[summary_key] = summary_ok

    textarea_fields = ["evidence_matrix", "secondary_hypothesis", "evidence_gaps", "action_plan"]
    textarea_field_ids = {f["id"] for f in exercise.get("fields", []) if f.get("type") == "textarea"}
    for tf in textarea_fields:
        if tf in textarea_field_ids:
            text = _safe_text(answer.get(tf), tf, 1000) if answer.get(tf) else ""
            if tf == "secondary_hypothesis" and not text.strip():
                field_results[tf] = True
            elif not text.strip():
                field_results[tf] = False
            elif tf == "evidence_matrix":
                field_results[tf] = _validate_evidence_matrix(text, exercise)
            elif tf == "secondary_hypothesis":
                field_results[tf] = _validate_secondary_hypothesis(text, exercise)
            elif tf == "evidence_gaps":
                field_results[tf] = _validate_evidence_gaps(text, exercise)
            elif tf == "action_plan":
                field_results[tf] = _validate_action_plan(text, exercise)
            else:
                field_results[tf] = True

    correct = bool(field_results) and all(field_results.values())
    if correct:
        feedback = exercise.get(
            "correct_feedback",
            "Informe aceptado: cita señales observadas, limita el impacto y separa una hipótesis de una causa confirmada.",
        )
    else:
        field_feedback = exercise.get("feedback_by_field", {})
        issues = [
            field_feedback.get(field_id, f"Revisa el campo {field_id}.")
            for field_id, passed in field_results.items()
            if not passed
        ]
        feedback = exercise.get(
            "incorrect_feedback",
            "Revisa el informe: " + " ".join(issues),
        )
    return correct, feedback, {"criteria": field_results}


def _validate_evidence_matrix(text, exercise):
    required_concepts = ["request_id", "correlacion", "matriz", "patron", "dominio"]
    text_lower = text.casefold()
    return any(c in text_lower for c in required_concepts)


def _validate_secondary_hypothesis(text, exercise):
    if not text.strip():
        return True
    text_lower = text.casefold()
    return len(text) >= 20 and ("hipotesis" in text_lower or "alternativa" in text_lower or "posible" in text_lower)


def _validate_evidence_gaps(text, exercise):
    text_lower = text.casefold()
    return len(text) >= 20 and ("falta" in text_lower or "missing" in text_lower or "gap" in text_lower or "no tiene" in text_lower or "pendiente" in text_lower)


def _validate_action_plan(text, exercise):
    text_lower = text.casefold()
    action_keywords = ["contactar", "escalar", "verificar", "revisar", "monitorear", "solicitar", "obtener", "analizar", "investigar"]
    return len(text) >= 30 and any(k in text_lower for k in action_keywords)


def _read_operations(path):
    rows = []
    with path.open("r", encoding="utf-8", newline="") as stream:
        reader = csv.DictReader(stream)
        required = {"id_operacion", "cliente", "importe", "estado"}
        if not reader.fieldnames or not required.issubset(reader.fieldnames):
            raise ValueError("El conjunto de práctica no contiene las columnas requeridas.")
        for line_number, row in enumerate(reader, start=2):
            if not row or not required.issubset(row) or row["estado"] not in {"OK", "ERROR", "PENDIENTE"}:
                raise ValueError(f"Fila {line_number} inválida en el conjunto local.")
            amount = Decimal(row["importe"])
            rows.append((row["id_operacion"], row["cliente"], float(amount), row["estado"]))
    return rows


def _operations_as_dicts(path):
    """Convierte las operaciones CSV a lista de dicts para ejercicios de código Python."""
    return [
        {"id_operacion": r[0], "cliente": r[1], "importe": r[2], "estado": r[3]}
        for r in _read_operations(path)
    ]


def _read_events(path):
    from pathlib import Path
    path = Path(path)
    rows = []
    with path.open("r", encoding="utf-8", newline="") as stream:
        reader = csv.DictReader(stream)
        required = {"id_operacion", "timestamp", "level", "message"}
        if not reader.fieldnames or not required.issubset(reader.fieldnames):
            raise ValueError("El conjunto de eventos no contiene las columnas requeridas.")
        for line_number, row in enumerate(reader, start=2):
            if not row or not required.issubset(row):
                raise ValueError(f"Fila {line_number} inválida en el conjunto de eventos.")
            rows.append((row["id_operacion"], row["timestamp"], row["level"], row["message"]))
    return rows


def _read_csv_nullable(path, required_columns):
    """Lee un CSV y convierte campos vacíos en None (SQL NULL)."""
    from pathlib import Path
    path = Path(path)
    rows = []
    with path.open("r", encoding="utf-8", newline="") as stream:
        reader = csv.DictReader(stream)
        if not reader.fieldnames:
            raise ValueError(f"El archivo {path.name} no contiene columnas.")
        missing = set(required_columns) - set(reader.fieldnames)
        if missing:
            raise ValueError(f"El archivo {path.name} no contiene las columnas: {', '.join(sorted(missing))}.")
        for line_number, row in enumerate(reader, start=2):
            if not row:
                continue
            values = []
            for col in required_columns:
                val = row.get(col)
                if val is None or val == "":
                    values.append(None)
                else:
                    values.append(val)
            rows.append(tuple(values))
    return rows


def _read_customers(path):
    return _read_csv_nullable(path, ["id_cliente", "nombre", "segmento", "fecha_alta", "ciudad"])


def _read_products(path):
    return _read_csv_nullable(path, ["id_producto", "nombre", "categoria", "precio", "id_proveedor", "stock_actual", "stock_minimo"])


def _read_suppliers(path):
    return _read_csv_nullable(path, ["id_proveedor", "nombre", "ciudad", "activo"])


def _read_orders(path):
    return _read_csv_nullable(path, ["id_pedido", "id_cliente", "fecha", "estado", "total"])


def _read_order_items(path):
    return _read_csv_nullable(path, ["id_item", "id_pedido", "id_producto", "cantidad"])


def _read_inventory(path):
    return _read_csv_nullable(path, ["id_inventario", "id_producto", "fecha_movimiento", "tipo", "cantidad", "observaciones"])


def _execute_select(query, data_path, expected_validator):
    query = _safe_text(query, "consulta SQL", MAX_QUERY_LENGTH)
    if not query or not re.match(r"(?is)^(with|select)\b", query):
        raise ValueError("Solo se permite una consulta SELECT de solo lectura.")
    if ";" in query.rstrip().rstrip(";"):
        raise ValueError("Envía una sola sentencia SQL.")

    connection = sqlite3.connect(":memory:")
    try:
        connection.execute(
            "CREATE TABLE operations (id_operacion TEXT, cliente TEXT, importe REAL, estado TEXT, timestamp TEXT)"
        )
        connection.executemany(
            "INSERT INTO operations VALUES (?, ?, ?, ?, ?)",
            _read_operations_with_timestamp(data_path),
        )

        intermediate_validators = {"sql_join_error_count", "sql_temporal_error_trend"}
        if expected_validator in intermediate_validators:
            events_path = COURSE_DATA / "basic_events.csv"
            connection.execute(
                "CREATE TABLE events (id_operacion TEXT, timestamp TEXT, level TEXT, message TEXT)"
            )
            connection.executemany(
                "INSERT INTO events VALUES (?, ?, ?, ?)",
                _read_events(events_path),
            )

        business_validators = {
            "sql_null_handling",
            "sql_null_coalesce",
            "sql_inner_join",
            "sql_left_join",
            "sql_subquery",
            "sql_case_expression",
            "sql_data_quality",
            "sql_relational_pk_unique",
            "sql_integration_orphan_orders",
            "sql_integration_products_no_movement",
        }
        if expected_validator in business_validators:
            connection.execute(
                "CREATE TABLE customers (id_cliente TEXT, nombre TEXT, segmento TEXT, fecha_alta TEXT, ciudad TEXT)"
            )
            connection.executemany(
                "INSERT INTO customers VALUES (?, ?, ?, ?, ?)",
                _read_customers(COURSE_DATA / "basic_customers.csv"),
            )
            connection.execute(
                "CREATE TABLE products (id_producto TEXT, nombre TEXT, categoria TEXT, precio REAL, id_proveedor TEXT, stock_actual REAL, stock_minimo REAL)"
            )
            connection.executemany(
                "INSERT INTO products VALUES (?, ?, ?, ?, ?, ?, ?)",
                _read_products(COURSE_DATA / "basic_products.csv"),
            )
            connection.execute(
                "CREATE TABLE suppliers (id_proveedor TEXT, nombre TEXT, ciudad TEXT, activo INTEGER)"
            )
            connection.executemany(
                "INSERT INTO suppliers VALUES (?, ?, ?, ?)",
                _read_suppliers(COURSE_DATA / "basic_suppliers.csv"),
            )
            connection.execute(
                "CREATE TABLE orders (id_pedido TEXT, id_cliente TEXT, fecha TEXT, estado TEXT, total REAL)"
            )
            connection.executemany(
                "INSERT INTO orders VALUES (?, ?, ?, ?, ?)",
                _read_orders(COURSE_DATA / "basic_orders.csv"),
            )
            connection.execute(
                "CREATE TABLE order_items (id_item TEXT, id_pedido TEXT, id_producto TEXT, cantidad REAL)"
            )
            connection.executemany(
                "INSERT INTO order_items VALUES (?, ?, ?, ?)",
                _read_order_items(COURSE_DATA / "basic_order_items.csv"),
            )
            connection.execute(
                "CREATE TABLE inventory (id_inventario TEXT, id_producto TEXT, fecha_movimiento TEXT, tipo TEXT, cantidad REAL, observaciones TEXT)"
            )
            connection.executemany(
                "INSERT INTO inventory VALUES (?, ?, ?, ?, ?, ?)",
                _read_inventory(COURSE_DATA / "basic_inventory.csv"),
            )

        allowed_functions = {"avg", "count", "max", "min", "round", "sum", "strftime", "datetime", "date", "time", "julianday", "coalesce"}

        def authorize(action, arg1, arg2, database_name, source):
            if action == sqlite3.SQLITE_SELECT:
                return sqlite3.SQLITE_OK
            if action == sqlite3.SQLITE_READ:
                allowed_tables = {"operations", "customers", "products", "suppliers", "orders", "order_items", "inventory", "events"}
                return sqlite3.SQLITE_OK if arg1 in allowed_tables and database_name == "main" else sqlite3.SQLITE_DENY
            if action == sqlite3.SQLITE_FUNCTION:
                function_name = (arg2 or arg1 or "").lower()
                return sqlite3.SQLITE_OK if function_name in allowed_functions else sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_DENY

        connection.set_authorizer(authorize)
        deadline = time.monotonic() + 0.25
        connection.set_progress_handler(lambda: int(time.monotonic() > deadline), 1000)
        cursor = connection.execute(query)
        columns = [column[0] for column in (cursor.description or [])]
        rows = [list(row) for row in cursor.fetchmany(101)]
        if len(rows) > 100:
            raise ValueError("La consulta supera el límite de 100 filas.")
        if not columns:
            raise ValueError("La consulta no devolvió columnas.")
        correct = _validate_sql_result(expected_validator, columns, rows)
        return {"columns": columns, "rows": rows, "row_count": len(rows)}, correct
    except sqlite3.Error as exc:
        raise ValueError(f"Consulta no permitida o inválida: {exc}") from exc
    finally:
        connection.close()


def _read_operations_with_timestamp(path):
    from pathlib import Path
    path = Path(path)
    rows = []
    with path.open("r", encoding="utf-8", newline="") as stream:
        reader = csv.DictReader(stream)
        required = {"id_operacion", "cliente", "importe", "estado"}
        if not reader.fieldnames or not required.issubset(reader.fieldnames):
            raise ValueError("El conjunto de práctica no contiene las columnas requeridas.")
        for line_number, row in enumerate(reader, start=2):
            if not row or not required.issubset(row) or row["estado"] not in {"OK", "ERROR", "PENDIENTE"}:
                raise ValueError(f"Fila {line_number} inválida en el conjunto local.")
            amount = Decimal(row["importe"])
            timestamp = f"2026-01-15T{10 + (line_number - 2) // 2}:{(line_number - 2) % 2 * 30:02d}:00Z"
            rows.append((row["id_operacion"], row["cliente"], float(amount), row["estado"], timestamp))
    return rows


def _validate_sql_result(validator, columns, rows):
    expected = {
        "sql_errors": (
            ["id_operacion", "estado"],
            [["OP-4002", "ERROR"], ["OP-4004", "ERROR"]],
        ),
        "sql_state_counts": (
            ["estado", "cantidad"],
            [["ERROR", 2], ["OK", 2], ["PENDIENTE", 2]],
        ),
        "project_state_counts": (
            ["estado", "cantidad", "importe_total"],
            [["ERROR", 2, 425.0], ["OK", 2, 120.0], ["PENDIENTE", 1, 90.0]],
        ),
        "sql_join_error_count": (
            ["id_operacion", "estado", "error_count"],
            [
                ["OP-4001", "OK", 0],
                ["OP-4002", "ERROR", 1],
                ["OP-4003", "PENDIENTE", 1],
                ["OP-4004", "ERROR", 1],
                ["OP-4005", "OK", 0],
                ["OP-4006", "PENDIENTE", 1],
            ],
        ),
        "sql_temporal_error_trend": (
            ["hour", "total", "errors", "error_ratio"],
            [
                ["2026-01-15 10:00", 2, 1, 0.5],
                ["2026-01-15 11:00", 2, 1, 0.5],
                ["2026-01-15 12:00", 2, 0, 0.0],
                ["2026-01-15 13:00", 0, 0, 0],
                ["2026-01-15 14:00", 0, 0, 0],
                ["2026-01-15 15:00", 0, 0, 0],
                ["2026-01-15 16:00", 0, 0, 0],
                ["2026-01-15 17:00", 0, 0, 0],
                ["2026-01-15 18:00", 0, 0, 0],
                ["2026-01-15 19:00", 0, 0, 0],
                ["2026-01-15 20:00", 0, 0, 0],
                ["2026-01-15 21:00", 0, 0, 0],
                ["2026-01-15 22:00", 0, 0, 0],
                ["2026-01-15 23:00", 0, 0, 0],
                ["2026-01-16 00:00", 0, 0, 0],
                ["2026-01-16 01:00", 0, 0, 0],
                ["2026-01-16 02:00", 0, 0, 0],
                ["2026-01-16 03:00", 0, 0, 0],
                ["2026-01-16 04:00", 0, 0, 0],
                ["2026-01-16 05:00", 0, 0, 0],
                ["2026-01-16 06:00", 0, 0, 0],
                ["2026-01-16 07:00", 0, 0, 0],
                ["2026-01-16 08:00", 0, 0, 0],
                ["2026-01-16 09:00", 0, 0, 0],
            ],
        ),
        "sql_null_handling": (
            ["id_cliente", "nombre", "ciudad"],
            [["C-1004", "DELTA SA", "Sevilla"], ["C-1005", "ZENIT", "Bilbao"]],
        ),
        "sql_null_coalesce": (
            ["id_cliente", "fecha", "ciudad"],
            [
                ["C-1001", "2026-01-10", "Madrid"],
                ["C-1002", "2026-01-11", "Barcelona"],
                ["C-1003", "2026-01-12", "Valencia"],
                ["C-1004", "Sin fecha", "Sevilla"],
                ["C-1005", "Sin fecha", "Bilbao"],
            ],
        ),
        "sql_inner_join": (
            ["id_pedido", "nombre", "segmento", "estado", "total"],
            [
                ["O-5001", "ACME Corp", "Empresa", "Completado", 1500.0],
                ["O-5002", "NOVA Ltd", "Empresa", "Pendiente", 600.0],
                ["O-5003", "ORION SL", "Pyme", "Completado", 45.0],
                ["O-5004", "DELTA SA", "Pyme", "Cancelado", None],
                ["O-5005", "ZENIT", "Freelance", "Pendiente", 205.0],
            ],
        ),
        "sql_left_join": (
            ["id_producto", "nombre", "precio", "proveedor"],
            [
                ["P-2001", "Laptop Pro", 1200.0, "TechDist"],
                ["P-2002", "Monitor 24", 300.0, "DistriPC"],
                ["P-2003", "Teclado", 45.0, "TechDist"],
                ["P-2004", "Ratón", 25.0, "Periféricos"],
                ["P-2005", "Impresora", 180.0, "Sin proveedor"],
            ],
        ),
        "sql_subquery": (
            ["id_pedido", "id_cliente", "total"],
            [["O-5001", "C-1001", 1500.0], ["O-5002", "C-1002", 600.0]],
        ),
        "sql_case_expression": (
            ["id_producto", "nombre", "estado_stock"],
            [
                ["P-2001", "Laptop Pro", "Stock OK"],
                ["P-2002", "Monitor 24", "Bajo stock"],
                ["P-2003", "Teclado", "Sin registro"],
                ["P-2004", "Ratón", "Stock OK"],
                ["P-2005", "Impresora", "Bajo stock"],
            ],
        ),
        "sql_data_quality": (
            ["id_item", "id_pedido", "id_producto"],
            [["I-6005", "O-5004", "P-2005"]],
        ),
        "sql_relational_pk_unique": (
            ["id_cliente", "cantidad"],
            [["C-1001", 1], ["C-1002", 1], ["C-1003", 1], ["C-1004", 1], ["C-1005", 1]],
        ),
        "sql_integration_orphan_orders": (
            ["id_pedido", "id_cliente", "estado"],
            [["O-5005", "C-1005", "Pendiente"]],
        ),
        "sql_integration_products_no_movement": (
            ["id_producto", "nombre"],
            [["P-2005", "Impresora"]],
        ),
    }
    expected_columns, expected_rows = expected[validator]
    normalized_rows = [
        [round(value, 3) if isinstance(value, float) else value for value in row]
        for row in rows
    ]
    return columns == expected_columns and normalized_rows == expected_rows


def _python_processor(processor_id, data_path):
    rows = _read_operations(data_path)
    counts = Counter(row[3] for row in rows)
    if processor_id == "basic_status_counts":
        return {"counts": dict(sorted(counts.items())), "total_rows": len(rows)}
    if processor_id == "pending_amount_sum":
        total = sum((Decimal(str(row[2])) for row in rows if row[3] == "PENDIENTE"), Decimal("0"))
        return {"total": f"{total:.2f}", "matching_rows": counts["PENDIENTE"]}
    if processor_id == "capstone_summary":
        error_total = sum((Decimal(str(row[2])) for row in rows if row[3] == "ERROR"), Decimal("0"))
        return {
            "counts": dict(sorted(counts.items())),
            "error_amount_total": f"{error_total:.2f}",
            "total_rows": len(rows),
        }
    raise ValueError("Procesador de práctica no permitido.")


# ---------------------------------------------------------------------------
# Ejecución restringida de código Python del alumno (ETAPA 3)
# ---------------------------------------------------------------------------

_DISALLOWED_NODES = (
    ast.Import, ast.ImportFrom, ast.Global, ast.Nonlocal,
    ast.AsyncFunctionDef, ast.AsyncFor, ast.Await, ast.ClassDef,
)

_DISALLOWED_CALLS = {
    "__import__", "eval", "exec", "compile", "open", "input",
    "globals", "locals", "vars", "dir", "getattr", "setattr",
    "delattr", "breakpoint",
}

_SAFE_BUILTINS = {
    "abs": abs, "min": min, "max": max, "len": len, "range": range,
    "enumerate": enumerate, "zip": zip, "sorted": sorted,
    "sum": sum, "round": round, "int": int, "float": float,
    "str": str, "bool": bool, "list": list, "dict": dict,
    "set": set, "tuple": tuple, "print": print, "True": True, "False": False,
    "None": None,
}


def _validate_python_ast(tree):
    """Valida que el AST no contenga constructos peligrosos."""
    for node in ast.walk(tree):
        if isinstance(node, _DISALLOWED_NODES):
            raise ValueError("Importaciones y constructos asíncronos no están permitidos en este ejercicio.")
        if isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Name) and func.id in _DISALLOWED_CALLS:
                raise ValueError(f"La función '{func.id}' no está permitida.")
            if isinstance(func, ast.Attribute):
                # Bloquear acceso a atributos peligrosos (__class__, __globals__, etc.)
                if func.attr.startswith("_"):
                    raise ValueError("Acceso a atributos privados no permitido.")
        if isinstance(node, ast.Attribute):
            if node.attr.startswith("_"):
                raise ValueError(f"Acceso al atributo '{node.attr}' no permitido.")
            if node.attr in ("format", "format_map"):
                # str.format resuelve atributos (incluidos dunder) desde el
                # texto, incluso si la cadena se construye dinamicamente y
                # evade el chequeo de literales anterior.
                raise ValueError("El método de formato de texto no está permitido en este ejercicio.")
        if isinstance(node, ast.Name) and node.id.startswith("__"):
            raise ValueError("Identificadores con doble guión bajo no permitidos.")
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            # str.format resuelve atributos dentro de llaves sin producir
            # nodos Attribute en el AST: "{0.__class__}".format(x) evadiria el
            # chequeo anterior. Se bloquea ese patron en literales de texto.
            if ".__" in node.value and "{" in node.value:
                raise ValueError("Los accesos por formato de texto a atributos privados no están permitidos.")


# Worker descartable: se ejecuta en un proceso hijo separado (``python -I -c``).
# El proceso servidor nunca ejecuta el código del alumno en su propio espacio:
# si el código se cuelga, agota memoria o crashea, solo muere el hijo y el
# padre impone el timeout y lo termina. Esto protege la disponibilidad e
# integridad del servidor, pero NO es un sandbox de sistema operativo: el hijo
# corre con el mismo usuario del sistema. Por eso el entorno se documenta como
# experimental/educativo y no como frontera de seguridad para producción.
_PYTHON_WORKER_SOURCE = r"""
import ast
import builtins
import io
import json
import sys

MAX_STEPS = 100000

_DISALLOWED_NODES = (
    ast.Import, ast.ImportFrom, ast.Global, ast.Nonlocal,
    ast.AsyncFunctionDef, ast.AsyncFor, ast.Await, ast.ClassDef,
)
_DISALLOWED_CALLS = {
    "__import__", "eval", "exec", "compile", "open", "input",
    "globals", "locals", "vars", "dir", "getattr", "setattr",
    "delattr", "breakpoint",
}
_SAFE_NAMES = (
    "abs", "min", "max", "len", "range", "enumerate", "zip", "sorted",
    "sum", "round", "int", "float", "str", "bool", "list", "dict",
    "set", "tuple", "print",
)
SAFE_BUILTINS = {name: getattr(builtins, name) for name in _SAFE_NAMES}
SAFE_BUILTINS.update({"True": True, "False": False, "None": None})


def _validate(tree):
    for node in ast.walk(tree):
        if isinstance(node, _DISALLOWED_NODES):
            raise ValueError("Importaciones y constructos asincronos no estan permitidos en este ejercicio.")
        if isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Name) and func.id in _DISALLOWED_CALLS:
                raise ValueError("La funcion '" + func.id + "' no esta permitida.")
            if isinstance(func, ast.Attribute) and func.attr.startswith("_"):
                raise ValueError("Acceso a atributos privados no permitido.")
        if isinstance(node, ast.Attribute) and node.attr.startswith("_"):
            raise ValueError("Acceso al atributo '" + node.attr + "' no permitido.")
        if isinstance(node, ast.Attribute) and node.attr in ("format", "format_map"):
            raise ValueError("El metodo de formato de texto no esta permitido en este ejercicio.")
        if isinstance(node, ast.Name) and node.id.startswith("__"):
            raise ValueError("Identificadores con doble guion bajo no permitidos.")
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            if ".__" in node.value and "{" in node.value:
                raise ValueError("Los accesos por formato de texto a atributos privados no estan permitidos.")


def _sanitize(value, depth=0):
    if depth > 6:
        return "<profundidad maxima>"
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return value[:1000] + "<truncado>" if len(value) > 1000 else value
    if isinstance(value, (list, tuple)):
        items = [_sanitize(item, depth + 1) for item in list(value)[:1000]]
        return items + ["<truncado>"] if len(value) > 1000 else items
    if isinstance(value, dict):
        entries = list(value.items())[:200]
        result = {str(k): _sanitize(v, depth + 1) for k, v in entries}
        if len(value) > 200:
            result["<truncado>"] = True
        return result
    if isinstance(value, (set, frozenset)):
        return [_sanitize(item, depth + 1) for item in list(value)[:1000]]
    return "<no serializable>"


def _emit(payload):
    sys.stdout.write("\n__ACADEMY_RESULT__" + json.dumps(payload) + "\n")
    sys.stdout.flush()


def _main():
    payload = json.load(sys.stdin)
    code = payload.get("code", "")
    datos = payload.get("datos") or []
    try:
        tree = ast.parse(code, mode="exec")
    except SyntaxError as exc:
        _emit({"ok": False, "kind": "syntax",
               "message": "Error de sintaxis: " + str(exc.msg) + " (linea " + str(exc.lineno) + ")."})
        return
    try:
        _validate(tree)
    except ValueError as exc:
        _emit({"ok": False, "kind": "validation", "message": str(exc)})
        return

    buffer = io.StringIO()
    counter = [0]

    def _tracer(frame, event, arg):
        if event == "line":
            counter[0] += 1
            if counter[0] > MAX_STEPS:
                raise RuntimeError("Se excedio el limite de pasos de ejecucion. Revisa bucles infinitos.")
        return _tracer

    exec_globals = {"__builtins__": SAFE_BUILTINS, "__name__": "__main__"}
    exec_locals = {"datos": datos}
    real_stdout = sys.stdout
    error_payload = None
    try:
        sys.stdout = buffer
        sys.settrace(_tracer)
        exec(compile(tree, "<exercise>", "exec"), exec_globals, exec_locals)
    except RuntimeError as exc:
        error_payload = {"ok": False, "kind": "runtime", "message": str(exc)}
    except Exception as exc:
        error_payload = {"ok": False, "kind": "runtime",
                         "message": "Error durante la ejecucion: " + type(exc).__name__ + ": " + str(exc)}
    finally:
        sys.settrace(None)
        sys.stdout = real_stdout
    if error_payload is not None:
        _emit(error_payload)
        return

    captured = buffer.getvalue()
    if len(captured) > 5000:
        captured = captured[:5000] + "\n[Salida truncada]"
    user_vars = {}
    for key, value in exec_locals.items():
        if key.startswith("_") or key == "datos" or callable(value):
            continue
        user_vars[key] = _sanitize(value)
    _emit({"ok": True, "output": captured, "variables": user_vars})


_main()
"""


def _execute_python_code(code_text, provided_data=None):
    """Ejecuta código Python del alumno en un proceso hijo aislado y desechable.

    El código nunca se ejecuta en el proceso servidor: se valida con AST,
    se envía a un worker (``sys.executable -I -c``) con builtins restringidos
    y límite de pasos, y el padre impone un timeout tras el cual termina el
    hijo. Un cuelgue, un consumo excesivo de memoria o un crash del código
    del alumno solo afecta al hijo.

    Limitación honesta: el hijo corre con el mismo usuario del sistema
    operativo, sin jaula de sistema (sin permisos reducidos ni namespapes).
    Es aislamiento de proceso para proteger al servidor, no un sandbox
    completo frente a evasiones AST en un entorno público/hostil.

    Args:
        code_text: Código fuente proporcionado por el alumno.
        provided_data: Datos sintéticos disponibles como variable `datos`
                       (lista de diccionarios serializables).

    Returns:
        dict con claves: output (str), variables (dict)
    """
    if not isinstance(code_text, str) or not code_text.strip():
        raise ValueError("El código no puede estar vacío.")
    if len(code_text) > MAX_CODE_LENGTH:
        raise ValueError(f"El código excede la longitud máxima de {MAX_CODE_LENGTH} caracteres.")

    try:
        tree = ast.parse(code_text, mode="exec")
    except SyntaxError as exc:
        raise ValueError(f"Error de sintaxis: {exc.msg} (línea {exc.lineno}).") from exc

    _validate_python_ast(tree)

    payload = json.dumps({"code": code_text, "datos": provided_data or []})
    env_whitelist = ("PATH", "PATHEXT", "SystemRoot", "windir", "TEMP", "TMP", "COMSPEC")
    child_env = {key: os.environ[key] for key in env_whitelist if key in os.environ}
    child_env.update({"PYTHONIOENCODING": "utf-8", "PYTHONDONTWRITEBYTECODE": "1"})
    try:
        completed = subprocess.run(
            [sys.executable, "-I", "-c", _PYTHON_WORKER_SOURCE],
            input=payload,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=PYTHON_EXEC_TIMEOUT_SECONDS,
            cwd=tempfile.gettempdir(),
            env=child_env,
        )
    except subprocess.TimeoutExpired as exc:
        raise ValueError(
            "Se excedió el tiempo máximo de ejecución "
            f"({PYTHON_EXEC_TIMEOUT_SECONDS} s). Revisa bucles infinitos o cálculos muy pesados."
        ) from exc
    except OSError as exc:
        raise ValueError(f"No se pudo iniciar el entorno de práctica: {exc}") from exc

    marker = "\n__ACADEMY_RESULT__"
    stdout_text = completed.stdout or ""
    if len(stdout_text) > 1_000_000:
        raise ValueError("La salida del entorno de práctica excedió el tamaño máximo permitido.")
    if marker not in stdout_text:
        detail = (completed.stderr or "").strip()[-300:]
        raise ValueError(
            "El entorno de práctica terminó inesperadamente."
            + (f" Detalle: {detail}" if detail else "")
        )
    result_json = stdout_text.rsplit(marker, 1)[1].strip()
    try:
        worker_result = json.loads(result_json)
    except json.JSONDecodeError as exc:
        raise ValueError("El entorno de práctica devolvió un resultado inválido.") from exc

    if not worker_result.get("ok"):
        raise ValueError(str(worker_result.get("message") or "Error durante la ejecución."))
    return {"output": worker_result.get("output", ""), "variables": worker_result.get("variables", {})}


def _exercise(module, exercise_id):
    for key in ("guided_practice", "independent_practice"):
        exercise = module[key]
        if exercise["id"] == exercise_id:
            return exercise
    raise LookupError("El ejercicio solicitado no existe.")


def _module_metadata(course, module):
    exercises = [
        module["guided_practice"]["id"],
        module["independent_practice"]["id"],
    ]
    terminal_module = course["id"] == "linux" and all(
        module[key]["type"] == "linux_terminal"
        for key in ("guided_practice", "independent_practice")
    )
    if terminal_module:
        # La terminal educativa usa el motor virtual: no requiere Ubuntu/WSL.
        environment_required = False
    elif course["id"] == "linux":
        environment_required = not linux_runtime.status().get("available")
    else:
        environment_required = course.get("environment_required", False)
    return {
        "required_exercise_ids": exercises,
        "assessment_id": module["assessment"]["id"],
        "module_ids": [item["id"] for item in course["modules"]],
        "environment_required": environment_required,
        "competency_id": course["competency_id"],
    }


def _record_result(
    learner_id,
    course,
    module,
    activity_id,
    activity_type,
    score,
    passed,
    status,
    answers,
    result,
    exercise_id=None,
    evidence_kind=None,
    evidence_summary="",
):
    metadata = _module_metadata(course, module)
    saved = progress_store.record_attempt(
        learner_id=learner_id,
        course_id=course["id"],
        module_id=module["id"],
        activity_id=activity_id,
        activity_type=activity_type,
        score_percent=score,
        passed=passed,
        status=status,
        answers=answers,
        result=result,
        exercise_id=exercise_id,
        required_exercise_ids=metadata["required_exercise_ids"],
        assessment_id=metadata["assessment_id"],
        module_ids=metadata["module_ids"],
        environment_required=metadata["environment_required"],
        competency_id=metadata["competency_id"],
        evidence_kind=evidence_kind,
        evidence_summary=evidence_summary,
    )
    result["attempt_id"] = saved["attempt_id"]
    result["attempt_number"] = saved["attempt_number"]
    result["passed"] = bool(passed)
    result["score_percent"] = float(score)
    result["progress"] = progress_store.get_progress(learner_id)
    return result


def submit_exercise(payload):
    learner_id = _uuid(payload.get("learner_id"))
    level_id = payload.get("level_id", "basic")
    course = _find_course(payload.get("course_id"), level_id)
    module = _find_module(course, payload.get("module_id"))
    exercise = _exercise(module, payload.get("exercise_id"))
    _assert_module_access(
        learner_id,
        course,
        module,
        "exercise",
        level_id,
        require_environment=exercise["type"] != "linux_terminal",
    )
    answer_payload = {}
    execution_result = None

    try:
        if exercise["type"] == "choice":
            answer = payload.get("answer")
            correct, feedback = _option_result(exercise, answer)
            answer_payload = {"answer": answer}
        elif exercise["type"] == "sql_query":
            query = _safe_text(payload.get("query"), "consulta SQL", MAX_QUERY_LENGTH)
            execution_result, correct = _execute_select(
                query,
                COURSE_DATA / "basic_operations.csv",
                exercise["validator"],
            )
            feedback = (
                "Correcto: la consulta devolvió las columnas y filas verificadas."
                if correct
                else "La consulta se ejecutó en el conjunto local, pero el resultado no cumple el criterio. Revisa filtros, columnas y orden."
            )
            answer_payload = {"query": query}
        elif exercise["type"] == "python_result":
            answer = _safe_text(payload.get("answer"), "respuesta", 100)
            execution_result = _python_processor(
                exercise["processor"],
                COURSE_DATA / "basic_operations.csv",
            )
            if exercise["answer_field"] == "ERROR":
                actual_value = str(execution_result["counts"].get("ERROR", 0))
            else:
                actual_value = str(execution_result[exercise["answer_field"]])
            try:
                correct = Decimal(answer) == Decimal(actual_value)
            except InvalidOperation:
                correct = False
            feedback = (
                f"Correcto: el procesador Python devolvió {actual_value}."
                if correct
                else f"El procesador Python devolvió {actual_value}; compara tu respuesta y revisa cómo se filtran las filas."
            )
            answer_payload = {"answer": answer}
        elif exercise["type"] == "python_code":
            code_text = _safe_text(payload.get("code"), "código Python", MAX_CODE_LENGTH)
            provided = _operations_as_dicts(COURSE_DATA / "basic_operations.csv")
            exec_result = _execute_python_code(code_text, provided)
            execution_result = exec_result
            expected_var = exercise.get("expected_variable")
            expected_value = exercise.get("expected_value")
            if expected_var is not None:
                actual = exec_result["variables"].get(expected_var)
                correct = actual == expected_value
                feedback = (
                    f"Correcto: la variable '{expected_var}' vale {actual!r}."
                    if correct
                    else f"La variable '{expected_var}' vale {actual!r}; se esperaba {expected_value!r}. Revisa tu lógica."
                )
            else:
                expected_output = exercise.get("expected_output", "")
                correct = expected_output in exec_result["output"]
                feedback = (
                    "Correcto: la salida contiene el resultado esperado."
                    if correct
                    else "La salida no contiene el resultado esperado. Revisa los valores impresos."
                )
            answer_payload = {"code": code_text}
        elif exercise["type"] == "incident_report":
            answer = payload.get("answer")
            correct, feedback, execution_result = _validate_incident_report(exercise, answer)
            answer_payload = {"answer": answer}
        elif exercise["type"] == "linux_command":
            if any(
                key in payload
                for key in ("command", "commands", "shell", "script", "cmd", "command_line")
            ):
                raise ValueError("No se aceptan comandos de consola desde el navegador.")
            execution_result = linux_runtime.run_exercise(learner_id, exercise["id"])
            correct = execution_result["passed"]
            feedback = (
                "Verificación aprobada: los comandos se ejecutaron realmente en Ubuntu."
                if correct
                else execution_result.get(
                    "feedback",
                    "La verificación real en Ubuntu falló; revisa la salida y vuelve a intentar.",
                )
            )
            answer_payload = {
                "exercise_id": exercise["id"],
                "commands": execution_result.get("commands", []),
            }
        elif exercise["type"] == "linux_terminal":
            if any(
                key in payload
                for key in ("command", "commands", "shell", "script", "cmd", "command_line")
            ):
                raise ValueError("No se aceptan comandos de consola desde el navegador.")
            correct, feedback, execution_result = linux_virtual_adapter.evaluate_exercise(
                learner_id, exercise
            )
            answer_payload = {"exercise_id": exercise["id"]}
        else:
            raise ValueError("Tipo de ejercicio no permitido.")
    except ValueError as exc:
        correct = False
        feedback = str(exc)
        execution_result = {"error": feedback}
        if exercise["type"] == "sql_query":
            answer_payload = {"query": str(payload.get("query", ""))[:MAX_QUERY_LENGTH]}
        elif exercise["type"] == "linux_command":
            answer_payload = {"exercise_id": exercise["id"]}
        else:
            answer_payload = {"answer": str(payload.get("answer", ""))[:100]}

    result = {
        "exercise_id": exercise["id"],
        "feedback": feedback,
        "execution_result": execution_result,
        "review_recommendations": [] if correct else [module["title"]],
    }
    return _record_result(
        learner_id,
        course,
        module,
        exercise["id"],
        "exercise",
        100 if correct else 0,
        correct,
        "passed" if correct else "needs_review",
        answer_payload,
        result,
        exercise_id=exercise["id"],
        evidence_kind="exercise_result",
        evidence_summary=f"Ejercicio {exercise['id']}: {'aprobado' if correct else 'requiere repaso'}",
    )


def submit_assessment(payload):
    learner_id = _uuid(payload.get("learner_id"))
    level_id = payload.get("level_id", "basic")
    course = _find_course(payload.get("course_id"), level_id)
    module = _find_module(course, payload.get("module_id"))
    _assert_module_access(learner_id, course, module, "assessment", level_id)
    assessment = module["assessment"]
    if payload.get("assessment_id") != assessment["id"]:
        raise LookupError("La evaluación solicitada no existe.")
    answers = payload.get("answers")
    if not isinstance(answers, dict) or len(answers) > 30:
        raise ValueError("Las respuestas de la evaluación no tienen un formato válido.")

    question_ids = {question["id"] for question in assessment["questions"]}
    if set(answers) - question_ids:
        raise ValueError("La evaluación incluye preguntas desconocidas.")
    question_results = []
    correct_count = 0
    review_topics = assessment["review_topics"]
    for question in assessment["questions"]:
        selected = answers.get(question["id"])
        valid_options = {option["id"] for option in question["options"]}
        correct = (
            isinstance(selected, str)
            and selected in valid_options
            and selected == question["correct_option"]
        )
        correct_count += int(correct)
        if not isinstance(selected, str) or selected not in valid_options:
            feedback = "Selecciona una respuesta válida para esta pregunta."
        else:
            feedback = question["feedback_by_option"].get(
                selected,
                "Respuesta incorrecta. Revisa el tema recomendado antes del siguiente intento.",
            )
        question_results.append({
            "question_id": question["id"],
            "correct": correct,
            "feedback": feedback,
            "review_topic": None if correct else review_topics[question["id"]],
        })

    score = round(correct_count * 100 / len(assessment["questions"]), 2)
    passed = score >= MINIMUM_SCORE
    result = {
        "assessment_id": assessment["id"],
        "type": assessment["type"],
        "correct_count": correct_count,
        "question_count": len(assessment["questions"]),
        "question_results": question_results,
        "review_recommendations": list(dict.fromkeys(
            item["review_topic"] for item in question_results if item["review_topic"]
        )),
        "minimum_score_percent": MINIMUM_SCORE,
        "competency_eligible": False,
    }
    metadata = _module_metadata(course, module)
    completed_modules = progress_store.completed_module_ids(learner_id, course["id"])
    result["competency_eligible"] = bool(
        passed
        and not (
            not linux_runtime.status().get("available")
            if course["id"] == "linux"
            else course.get("environment_required", False)
        )
        and set(metadata["module_ids"]).issubset(completed_modules | {module["id"]})
    )
    return _record_result(
        learner_id,
        course,
        module,
        assessment["id"],
        "assessment",
        score,
        passed,
        "approved" if passed else "needs_review",
        answers,
        result,
        evidence_kind="assessment_result",
        evidence_summary=f"Evaluación {assessment['id']}: {score:.0f}%",
    )


def submit_project(payload):
    learner_id = _uuid(payload.get("learner_id"))
    course = _find_course("production-support")
    _assert_project_access(learner_id, course)
    project = content()["project"]
    answers = payload.get("answers")
    if not isinstance(answers, dict) or len(answers) > 30:
        raise ValueError("Las respuestas del proyecto no tienen un formato válido.")

    event_path = COURSE_DATA / "basic_capstone_events.log"
    events = event_path.read_text(encoding="utf-8").splitlines()
    error_ids = sorted({
        re.search(r"id_operacion=(\S+)", line).group(1)
        for line in events
        if "level=ERROR" in line and re.search(r"id_operacion=(\S+)", line)
    })
    pending_ids = sorted({
        re.search(r"id_operacion=(\S+)", line).group(1)
        for line in events
        if "level=PENDIENTE" in line and re.search(r"id_operacion=(\S+)", line)
    })
    submitted_errors = answers.get("error_ids", [])
    submitted_pending = answers.get("pending_ids", [])
    if (
        not isinstance(submitted_errors, list)
        or not isinstance(submitted_pending, list)
        or len(submitted_errors) > 100
        or len(submitted_pending) > 100
        or any(
            not isinstance(item, str)
            or not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", item)
            for item in submitted_errors + submitted_pending
        )
    ):
        raise ValueError("Las selecciones de estados del proyecto no son válidas.")
    log_ok = sorted(set(submitted_errors)) == error_ids and sorted(set(submitted_pending)) == pending_ids

    query_result = None
    query_ok = False
    query_error = None
    query = answers.get("sql_query", "")
    try:
        query_result, query_ok = _execute_select(
            query,
            COURSE_DATA / "basic_capstone_operations.csv",
            "project_state_counts",
        )
    except ValueError as exc:
        query_error = str(exc)

    python_result = _python_processor(
        "capstone_summary",
        COURSE_DATA / "basic_capstone_operations.csv",
    )
    python_answer = answers.get("python_error_amount")
    try:
        python_ok = Decimal(_safe_text(python_answer, "importe ERROR", 20)) == Decimal(
            python_result["error_amount_total"]
        )
    except (InvalidOperation, ValueError):
        python_ok = False
    network_ok = answers.get("network_answer") == "dns"
    aws_ok = answers.get("aws_answer") == "cloudwatch"

    linux_runtime_status = linux_runtime.status()
    linux_analysis = linux_runtime.run_project_analysis(learner_id)
    linux_competency_awarded = not progress_store.missing_competencies(
        learner_id,
        ["linux-basic-operations"],
    )
    linux_ok = (
        linux_competency_awarded
        and linux_analysis.get("passed", False)
        and sorted(set(submitted_errors)) == linux_analysis.get("error_ids", [])
        and sorted(set(submitted_pending)) == linux_analysis.get("pending_ids", [])
    )
    if not linux_runtime_status.get("available"):
        linux_feedback = (
            "Bloqueado por entorno: "
            + linux_runtime_status.get("reason", "Ubuntu/WSL 2 no están disponibles.")
        )
    elif not linux_competency_awarded:
        linux_feedback = "Completa y aprueba el curso Linux con sus prácticas reales en Ubuntu antes de aprobar el proyecto."
    elif not linux_analysis.get("passed", False):
        linux_feedback = linux_analysis.get(
            "error",
            "No se pudo verificar el análisis del log del proyecto en Ubuntu.",
        )
    elif not linux_ok:
        linux_feedback = "Los identificadores informados no coinciden con la salida real de grep en Ubuntu."
    else:
        linux_feedback = "Ubuntu ejecutó grep sobre el log del proyecto y los identificadores coinciden con la evidencia."

    report = answers.get("report", {})
    if not isinstance(report, dict):
        raise ValueError("El informe del proyecto debe ser un objeto JSON.")
    primary_id = _safe_text(report.get("primary_id", ""), "ID principal", 40)
    cause_status = report.get("cause_status")
    next_step = report.get("next_step")
    impact_statement = report.get("impact_statement")
    summary = _safe_text(report.get("summary", ""), "resumen", 500)
    report_ok = (
        primary_id == "PX-510"
        and cause_status == "unknown"
        and next_step == "correlate-provider"
        and impact_statement == "observed-only"
        and len(summary) >= 30
        and any(identifier in summary for identifier in error_ids)
    )

    checks = [
        {"id": "logs", "passed": log_ok, "feedback": "IDs de error y pendiente cotejados con el log sintético." if log_ok else "Revisa las líneas level=ERROR y level=PENDIENTE del log."},
        {"id": "sql", "passed": query_ok, "feedback": "Consulta SELECT verificada." if query_ok else query_error or "El resumen SQL no coincide con los estados del fixture."},
        {"id": "python", "passed": python_ok, "feedback": f"El procesador Python calculó {python_result['error_amount_total']} como importe total ERROR." if python_ok else "Compara tu respuesta con el importe total ERROR que devuelve Python."},
        {"id": "network", "passed": network_ok, "feedback": "La pista indica una falla de resolución DNS." if network_ok else "No hubo IP ni respuesta HTTP; revisa la etapa anterior a HTTP."},
        {"id": "aws", "passed": aws_ok, "feedback": "CloudWatch es una referencia de observabilidad; no se consultó AWS." if aws_ok else "Selecciona la fuente conceptual de logs/métricas, sin operar la cuenta."},
        {"id": "report", "passed": report_ok, "feedback": "El informe distingue evidencia, alcance observado y causa no confirmada." if report_ok else "Revisa el ID, la incertidumbre de la causa, el alcance observado, el siguiente paso y el resumen con evidencia."},
        {"id": "linux", "passed": linux_ok, "feedback": linux_feedback},
    ]
    passed_count = sum(int(check["passed"]) for check in checks)
    score = round(passed_count * 100 / len(checks), 2)
    overall_status = (
        "approved"
        if all(check["passed"] for check in checks) and score >= MINIMUM_SCORE
        else "blocked_environment"
        if (
            all(check["passed"] for check in checks[:-1])
            and score >= MINIMUM_SCORE
            and (
                not linux_runtime_status.get("available")
                or not linux_analysis.get("passed", False)
            )
        )
        else "blocked_prerequisites"
        if all(check["passed"] for check in checks[:-1]) and score >= MINIMUM_SCORE
        else "in_progress"
    )
    result = {
        "project_id": project["id"],
        "status": overall_status,
        "criteria": checks,
        "score_percent": score,
        "passed": overall_status == "approved",
        "python_result": python_result,
        "sql_result": query_result,
        "sql_error": query_error,
        "log_event_count": len(events),
        "linux_runtime_available": linux_runtime_status.get("available", False),
        "linux_analysis": linux_analysis,
        "competency_awarded": False,
        "minimum_score_percent": MINIMUM_SCORE,
    }

    saved = progress_store.record_attempt(
        learner_id=learner_id,
        course_id=course["id"],
        module_id=project["id"],
        activity_id=project["id"],
        activity_type="project",
        score_percent=score,
        passed=overall_status == "approved",
        status=overall_status,
        answers=answers,
        result=result,
        evidence_kind="project_attempt",
        evidence_summary=f"Proyecto integrador: {overall_status}",
    )
    result["attempt_id"] = saved["attempt_id"]
    result["attempt_number"] = saved["attempt_number"]
    result["progress"] = progress_store.get_progress(learner_id)
    return result


def validate_catalog():
    source = catalog()
    learning = content()
    course_ids = {course["id"] for course in learning["courses"]}
    if course_ids != {course["id"] for course in source["courses"]}:
        raise ValueError("El catálogo y los contenidos de cursos no coinciden.")
    competency_ids = {item["id"] for item in source["competencies"]}
    course_assessment_ids = set()
    for course in learning["courses"]:
        if not course["modules"]:
            raise ValueError(f"El curso {course['id']} no tiene módulos.")
        course_metadata = next(
            (item for item in source["courses"] if item["id"] == course["id"]),
            None,
        )
        basic_level = course_metadata.get("contents_by_level", {}).get("basic", {})
        catalog_module_ids = basic_level.get("module_ids", [])
        content_module_ids = [module["id"] for module in course["modules"]]
        if catalog_module_ids != content_module_ids:
            raise ValueError(f"Los módulos Básicos de {course['id']} no coinciden entre catálogo y contenido.")
        if course["competency_id"] not in basic_level.get("competency_ids", []):
            raise ValueError(f"La competencia de {course['id']} no coincide con el catálogo.")
        if not set(basic_level.get("prerequisites", [])).issubset(competency_ids):
            raise ValueError(f"El curso {course['id']} contiene competencias previas desconocidas.")
        for module in course["modules"]:
            if len(module["assessment"]["questions"]) != 5:
                raise ValueError(f"La evaluación de {module['id']} debe tener cinco preguntas.")
            question_ids = {question["id"] for question in module["assessment"]["questions"]}
            if len(question_ids) != len(module["assessment"]["questions"]):
                raise ValueError(f"La evaluación de {module['id']} repite identificadores de pregunta.")
            course_assessment_ids.add(module["assessment"]["id"])
            if set(module["assessment"].get("review_topics", {})) != question_ids:
                raise ValueError(f"La evaluación de {module['id']} debe definir un tema de repaso por pregunta.")
            for question in module["assessment"]["questions"]:
                option_ids = [option["id"] for option in question["options"]]
                if (
                    len(option_ids) != len(set(option_ids))
                    or question["correct_option"] not in option_ids
                    or set(question["feedback_by_option"]) != set(option_ids)
                ):
                    raise ValueError(f"Las opciones y la corrección de {question['id']} son inconsistentes.")
            for key in ("guided_practice", "independent_practice"):
                exercise = module[key]
                if exercise["type"] == "choice":
                    option_ids = [option["id"] for option in exercise["options"]]
                    if (
                        len(option_ids) != len(set(option_ids))
                        or exercise["correct_option"] not in option_ids
                        or set(exercise["feedback_by_option"]) != set(option_ids)
                    ):
                        raise ValueError(f"Las opciones y la corrección de {exercise['id']} son inconsistentes.")
                elif exercise["type"] == "incident_report":
                    fields = {
                        field["id"]: field
                        for field in exercise.get("fields", [])
                        if field.get("type") != "textarea"
                    }
                    accepted = exercise.get("accepted_answer", {})
                    if set(accepted) != set(fields):
                        raise ValueError(f"El informe {exercise['id']} no define todos los campos verificables.")
                    if not exercise.get("required_terms"):
                        raise ValueError(f"El informe {exercise['id']} debe exigir evidencia textual.")
                    feedback_by_field = exercise.get("feedback_by_field")
                    if feedback_by_field is not None and set(feedback_by_field) != set(fields) | {"summary"}:
                        raise ValueError(f"El informe {exercise['id']} debe definir retroalimentación para cada campo.")
                    for field_id, field in fields.items():
                        if accepted[field_id] not in {option["id"] for option in field["options"]}:
                            raise ValueError(f"El informe {exercise['id']} tiene un criterio no disponible para {field_id}.")
                elif exercise["type"] == "linux_command":
                    if (
                        course["id"] != "linux"
                        or exercise["id"] not in linux_runtime.exercise_ids()
                        or not exercise.get("commands")
                        or any(not isinstance(command, str) or not command for command in exercise["commands"])
                    ):
                        raise ValueError(f"El ejercicio Linux {exercise['id']} no está permitido o no tiene comandos documentados.")
                elif exercise["type"] == "linux_terminal":
                    if (
                        course["id"] != "linux"
                        or not exercise.get("commands")
                        or not isinstance(exercise["commands"], list)
                        or any(not isinstance(command, str) or not command for command in exercise["commands"])
                    ):
                        raise ValueError(f"El ejercicio de terminal {exercise['id']} no es válido.")
                elif exercise["type"] == "python_code":
                    if (
                        not exercise.get("expected_variable")
                        or "expected_value" not in exercise
                    ) and not exercise.get("expected_output"):
                        raise ValueError(f"El ejercicio de código Python {exercise['id']} no tiene criterio de verificación.")
                elif exercise["type"] not in {"sql_query", "python_result"}:
                    raise ValueError(f"El ejercicio {exercise['id']} tiene un tipo no permitido.")
    basic_module_ids = {
        module["id"] for course in learning["courses"] for module in course["modules"]
    }
    catalog_assessment_ids = {
        item["id"]
        for item in source["evaluations"]
        if item.get("type") != "project" and item.get("module_id") in basic_module_ids
    }
    if course_assessment_ids != catalog_assessment_ids:
        raise ValueError("Las evaluaciones del contenido y del catálogo no coinciden.")
    route = next(item for item in source["routes"] if item["id"] == "cloud-production-support")
    basic_route = next(item for item in route["levels"] if item["level_id"] == "basic")
    if not set(basic_route["capstone"].get("prerequisites", [])).issubset(competency_ids):
        raise ValueError("El proyecto integrador contiene competencias previas desconocidas.")
    if not 0 < MINIMUM_SCORE <= 100:
        raise ValueError("El puntaje mínimo configurado no es válido.")
