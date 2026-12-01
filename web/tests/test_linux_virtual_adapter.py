import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest import mock

WEB_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WEB_DIR))

import learning_service
import linux_runtime
import linux_virtual_adapter
import linux_virtual_engine
import progress_store


class LinuxVirtualAdapterTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_fs_dir = linux_virtual_engine.VIRTUAL_FS_DIR
        linux_virtual_engine.VIRTUAL_FS_DIR = Path(self.temp_dir.name) / "virtual_fs"
        self.original_database = progress_store.DATABASE
        progress_store.DATABASE = Path(self.temp_dir.name) / "progress.sqlite3"
        progress_store.initialize()
        learning_service.validate_catalog()
        self.learner_id = str(uuid.uuid4())
        self.other_learner_id = str(uuid.uuid4())

    def tearDown(self):
        linux_virtual_engine.VIRTUAL_FS_DIR = self.original_fs_dir
        progress_store.DATABASE = self.original_database
        self.temp_dir.cleanup()

    def linux_course(self):
        return next(
            item for item in learning_service.content()["courses"]
            if item["id"] == "linux"
        )

    def test_execute_returns_existing_contract(self):
        result = linux_virtual_adapter.execute_command(self.learner_id, "pwd")
        self.assertEqual(set(result), {"ok", "output", "error", "exit_code", "cwd"})
        self.assertTrue(result["ok"])
        self.assertEqual(result["output"], "/terminal")

    def test_cwd_persists_between_commands(self):
        linux_virtual_adapter.execute_command(self.learner_id, "mkdir reportes")
        linux_virtual_adapter.execute_command(self.learner_id, "cd reportes")
        result = linux_virtual_adapter.execute_command(self.learner_id, "pwd")
        self.assertEqual(result["output"], "/terminal/reportes")
        self.assertEqual(linux_virtual_adapter.current_cwd(self.learner_id), "/terminal/reportes")

    def test_learners_do_not_share_state(self):
        linux_virtual_adapter.execute_command(self.learner_id, "touch a.txt")
        linux_virtual_adapter.execute_command(self.other_learner_id, "touch b.txt")
        first = linux_virtual_adapter.execute_command(self.learner_id, "ls")
        second = linux_virtual_adapter.execute_command(self.other_learner_id, "ls")
        self.assertEqual(first["output"], "a.txt")
        self.assertEqual(second["output"], "b.txt")

    def test_invalid_learner_id_is_controlled(self):
        with self.assertRaises(linux_virtual_adapter.VirtualTerminalError):
            linux_virtual_adapter.execute_command("no-es-uuid", "pwd")

    def test_persistence_failure_is_not_success(self):
        with mock.patch.object(
            linux_virtual_engine.VirtualLinuxEngine, "_atomic_write",
            side_effect=OSError("disco lleno"),
        ):
            result = linux_virtual_adapter.execute_command(self.learner_id, "touch a.txt")
        self.assertFalse(result["ok"])
        self.assertIn("guardar", result["error"])
        self.assertNotIn("disco", result["error"])

    def test_load_io_error_is_controlled(self):
        with mock.patch.object(
            linux_virtual_engine.VirtualLinuxEngine, "load_state",
            side_effect=PermissionError("denegado"),
        ):
            result = linux_virtual_adapter.execute_command(self.learner_id, "pwd")
        self.assertFalse(result["ok"])
        self.assertNotIn("denegado", result["error"])

    def test_terminal_path_does_not_use_wsl_or_subprocess(self):
        learning_service.start_course(self.learner_id, "linux")
        with mock.patch.object(linux_runtime, "status", side_effect=AssertionError("WSL")), \
             mock.patch.object(linux_runtime, "_wsl_command", side_effect=AssertionError("WSL")), \
             mock.patch.object(linux_runtime.subprocess, "run", side_effect=AssertionError("subprocess")):
            result = learning_service.submit_terminal_command({
                "learner_id": self.learner_id,
                "course_id": "linux",
                "command": "pwd",
            })
        self.assertTrue(result["ok"])
        self.assertEqual(result["output"], "/terminal")

    def test_service_uses_adapter_and_session_learner(self):
        learning_service.start_course(self.learner_id, "linux")
        sentinel = {"ok": True, "output": "ok", "error": None, "exit_code": 0, "cwd": "/terminal"}
        with mock.patch.object(linux_virtual_adapter, "execute_command", return_value=sentinel) as execute:
            result = learning_service.submit_terminal_command({
                "learner_id": self.learner_id,
                "filesystem_learner_id": self.other_learner_id,
                "course_id": "linux",
                "command": "pwd",
            })
        self.assertIs(result, sentinel)
        execute.assert_called_once_with(self.learner_id, "pwd")

    def test_service_translates_adapter_error_to_value_error(self):
        learning_service.start_course(self.learner_id, "linux")
        with mock.patch.object(
            linux_virtual_adapter, "execute_command",
            side_effect=linux_virtual_adapter.VirtualTerminalError("controlado"),
        ):
            with self.assertRaises(ValueError):
                learning_service.submit_terminal_command({
                    "learner_id": self.learner_id,
                    "course_id": "linux",
                    "command": "pwd",
                })

    def test_linux_command_still_uses_wsl_runtime(self):
        learning_service.start_course(self.learner_id, "linux")
        course = self.linux_course()
        module = course["modules"][0]
        exercise = module["guided_practice"]
        self.assertEqual(exercise["type"], "linux_command")
        runtime_result = {"passed": True, "commands": exercise["commands"], "stdout": "ok"}
        with mock.patch.object(linux_runtime, "status", return_value={"available": True}), \
             mock.patch.object(linux_runtime, "run_exercise", return_value=runtime_result) as run, \
             mock.patch.object(linux_virtual_adapter, "execute_command", side_effect=AssertionError("motor")):
            result = learning_service.submit_exercise({
                "learner_id": self.learner_id,
                "course_id": "linux",
                "module_id": module["id"],
                "exercise_id": exercise["id"],
            })
        run.assert_called_once_with(self.learner_id, exercise["id"])
        self.assertTrue(result["passed"])

    def test_other_exercise_types_are_unchanged(self):
        learning_service.start_course(self.learner_id, "aws")
        course = next(
            item for item in learning_service.content()["courses"]
            if item["id"] == "aws"
        )
        module = course["modules"][0]
        exercise = module["guided_practice"]
        with mock.patch.object(linux_virtual_adapter, "execute_command", side_effect=AssertionError("motor")), \
             mock.patch.object(linux_runtime, "run_exercise", side_effect=AssertionError("WSL")):
            result = learning_service.submit_exercise({
                "learner_id": self.learner_id,
                "course_id": "aws",
                "module_id": module["id"],
                "exercise_id": exercise["id"],
                "answer": exercise["correct_option"],
            })
        self.assertTrue(result["passed"])

    def test_validate_terminal_exercise_uses_virtual_state(self):
        learning_service.start_course(self.learner_id, "linux")
        course = self.linux_course()
        module = next(item for item in course["modules"] if item["id"] == "linux-terminal-pilot")
        exercise = module["guided_practice"]
        all_modules = {item["id"] for item in course["modules"]}
        with mock.patch.object(progress_store, "completed_module_ids", return_value=all_modules), \
             mock.patch.object(linux_runtime, "status", side_effect=AssertionError("WSL")), \
             mock.patch.object(linux_runtime, "_wsl_command", side_effect=AssertionError("WSL")):
            failed = learning_service.validate_terminal_exercise({
                "learner_id": self.learner_id,
                "course_id": "linux",
                "module_id": module["id"],
                "exercise_id": exercise["id"],
            })
            self.assertFalse(failed["passed"])

            linux_virtual_adapter.execute_command(self.learner_id, "mkdir reportes")
            linux_virtual_adapter.execute_command(self.learner_id, "cd reportes")
            linux_virtual_adapter.execute_command(self.learner_id, "touch informe.txt")

            passed = learning_service.validate_terminal_exercise({
                "learner_id": self.learner_id,
                "course_id": "linux",
                "module_id": module["id"],
                "exercise_id": exercise["id"],
            })
        self.assertTrue(passed["passed"])
        self.assertEqual(passed["execution_result"]["persistence"], "virtual")

    def test_terminal_cwd_uses_adapter(self):
        linux_virtual_adapter.execute_command(self.learner_id, "mkdir reportes")
        linux_virtual_adapter.execute_command(self.learner_id, "cd reportes")
        self.assertEqual(
            learning_service.get_terminal_cwd(self.learner_id), "/terminal/reportes"
        )

    def test_criteria_come_from_the_exercise(self):
        exercise = {
            "type": "linux_terminal",
            "validation": [{"type": "file", "path": "notas.txt", "content": "ok"}],
        }
        linux_virtual_adapter.execute_command(self.learner_id, "echo ok > notas.txt")
        correct, _, _ = linux_virtual_adapter.evaluate_exercise(self.learner_id, exercise)
        self.assertTrue(correct)

        linux_virtual_adapter.execute_command(self.learner_id, "echo otro > notas.txt")
        correct, _, result = linux_virtual_adapter.evaluate_exercise(self.learner_id, exercise)
        self.assertFalse(correct)
        self.assertEqual(result["missing"], ["notas.txt"])

    def test_exercise_without_validation_has_no_fixed_requirements(self):
        correct, _, _ = linux_virtual_adapter.evaluate_exercise(
            self.learner_id, {"type": "linux_terminal"}
        )
        self.assertTrue(correct)

    def test_not_empty_file_requirement(self):
        exercise = {
            "type": "linux_terminal",
            "validation": [{"type": "file", "path": "vacio.txt", "not_empty": True}],
        }
        linux_virtual_adapter.execute_command(self.learner_id, "touch vacio.txt")
        correct, _, _ = linux_virtual_adapter.evaluate_exercise(self.learner_id, exercise)
        self.assertFalse(correct)

        linux_virtual_adapter.execute_command(self.learner_id, "echo dato > vacio.txt")
        correct, _, _ = linux_virtual_adapter.evaluate_exercise(self.learner_id, exercise)
        self.assertTrue(correct)

    def test_catalog_declares_validation_for_each_terminal_practice(self):
        course = self.linux_course()
        module = next(item for item in course["modules"] if item["id"] == "linux-terminal-pilot")
        for key in ("guided_practice", "independent_practice"):
            exercise = module[key]
            self.assertEqual(exercise["type"], "linux_terminal")
            self.assertIsInstance(exercise["validation"], list)
            self.assertTrue(exercise["validation"])

    def test_terminal_module_is_registered_in_catalog_modules(self):
        catalog = learning_service.catalog()
        module_ids = [item["id"] for item in catalog["modules"]]
        self.assertIn("linux-terminal-pilot", module_ids)


if __name__ == "__main__":
    unittest.main()