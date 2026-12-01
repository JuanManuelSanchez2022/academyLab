import inspect
import sys
import unittest
import uuid
from pathlib import Path
from unittest import mock


WEB_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WEB_DIR))

import learning_service
import linux_runtime


class LinuxRuntimeTests(unittest.TestCase):
    def test_linux_content_matches_the_fixed_runtime_allowlist(self):
        course = next(
            item for item in learning_service.content()["courses"]
            if item["id"] == "linux"
        )
        content_ids = {
            module[key]["id"]
            for module in course["modules"]
            for key in ("guided_practice", "independent_practice")
            if module[key]["type"] == "linux_command"
        }
        self.assertEqual(content_ids, linux_runtime.exercise_ids())

    def test_unallowlisted_exercise_is_rejected_before_starting_wsl(self):
        with mock.patch.object(linux_runtime, "_invoke_wsl") as invoke:
            with self.assertRaises(linux_runtime.LinuxRuntimeError):
                linux_runtime.run_exercise(str(uuid.uuid4()), "echo arbitrary-command")
        invoke.assert_not_called()

    def test_workspace_rejects_traversal_and_invalid_learner_ids(self):
        with self.assertRaises(linux_runtime.LinuxRuntimeError):
            linux_runtime._workspace_path(str(uuid.uuid4()), "../outside")
        with self.assertRaises(linux_runtime.LinuxRuntimeError):
            linux_runtime._workspace_path("not-a-uuid", "linux-paths-guided")

    def test_wsl_list_parser_requires_the_distro_version_field(self):
        output = (
            "  NAME            STATE           VERSION\r\n"
            "* Ubuntu          Running         2\r\n"
            "  Debian          Stopped         1\r\n"
        )
        self.assertEqual(linux_runtime._parse_wsl_list(output), {"ubuntu": 2, "debian": 1})

    def test_check_status_accepts_versioned_ubuntu_distribution_name(self):
        list_output = (
            "  NAME            STATE           VERSION\r\n"
            "* Ubuntu-24.04    Running         2\r\n"
        )
        with (
            mock.patch.object(linux_runtime.os, "name", "nt"),
            mock.patch.object(
                linux_runtime,
                "_invoke_wsl",
                side_effect=[
                    (0, list_output, ""),
                ],
            ),
            mock.patch.object(
                linux_runtime,
                "_wsl_command",
                side_effect=[
                    (0, "1000", ""),
                    (0, "/home/juan", ""),
                    (0, "", ""),
                    (0, "6.18.58.1-microsoft-standard-WSL2", ""),
                ],
            ),
        ):
            result = linux_runtime._check_status()
        self.assertTrue(result["available"])
        self.assertEqual(result["distribution"], "Ubuntu-24.04")

    def test_wsl_help_output_is_summarized_as_an_update_requirement(self):
        help_output = (
            "Copyright (c) Microsoft Corporation.\n"
            "Usage: wsl.exe [Argument]\n"
            + ("--install options and examples\n" * 100)
        )
        with (
            mock.patch.object(linux_runtime.os, "name", "nt"),
            mock.patch.object(
                linux_runtime,
                "_invoke_wsl",
                return_value=(1, help_output, ""),
            ),
        ):
            result = linux_runtime._check_status()
        self.assertFalse(result["available"])
        self.assertIn("Actualiza WSL", result["reason"])
        self.assertLess(len(result["reason"]), 200)
        self.assertNotIn("Copyright", result["reason"])

    def test_project_analysis_parses_only_ids_from_actual_command_output(self):
        output = (
            "ERROR_IDS_BEGIN\nPX-510\nPX-513\n"
            "PENDING_IDS_BEGIN\nPX-511\n__ACADEMY_CHECK_OK__\n"
        )
        with (
            mock.patch.object(
                linux_runtime,
                "status",
                return_value={
                    "available": True,
                    "distribution": "Ubuntu",
                    "wsl_version": 2,
                    "kernel": "test-kernel",
                    "home": "/home/test",
                },
            ),
            mock.patch.object(linux_runtime, "_prepare_workspace", return_value="$HOME/test"),
            mock.patch.object(
                linux_runtime,
                "_run_script",
                return_value={
                    "passed": True,
                    "returncode": 0,
                    "stdout": output,
                    "stderr": "",
                    "runtime": "test-kernel",
                },
            ),
        ):
            result = linux_runtime.run_project_analysis(str(uuid.uuid4()))
        self.assertTrue(result["passed"])
        self.assertEqual(result["error_ids"], ["PX-510", "PX-513"])
        self.assertEqual(result["pending_ids"], ["PX-511"])
        self.assertIn("grep level=ERROR", result["commands"])


if __name__ == "__main__":
    unittest.main()


class LinuxExerciseToolRequirementsTests(unittest.TestCase):
    def _available_runtime(self):
        return {
            "available": True,
            "distribution": "Ubuntu-24.04",
            "wsl_version": 2,
            "kernel": "test-kernel",
            "home": "/home/juan",
        }

    def test_status_does_not_require_additional_tools(self):
        list_output = "  NAME            STATE           VERSION\r\n* Ubuntu-24.04    Running         2\r\n"
        captured = {}

        def fake_command(arguments, input_bytes=None, timeout=30):
            script = arguments[-1]
            if "command -v" in script:
                captured["script"] = script
                return 0, "", ""
            if arguments[-2:] == ["/usr/bin/id", "-u"]:
                return 0, "1000", ""
            if arguments[-2:] == ["/usr/bin/printenv", "HOME"]:
                return 0, "/home/juan", ""
            if arguments[-2:] == ["/usr/bin/uname", "-r"]:
                return 0, "6.8.0-test", ""
            return 0, "", ""

        with (
            mock.patch.object(linux_runtime.os, "name", "nt"),
            mock.patch.object(linux_runtime, "_invoke_wsl", return_value=(0, list_output, "")),
            mock.patch.object(linux_runtime, "_wsl_command", side_effect=fake_command),
        ):
            result = linux_runtime.status(force_refresh=True)
        self.assertTrue(result["available"])
        for tool in ("curl", "du", "free", "ip", "ping", "ss"):
            self.assertNotIn(tool, captured.get("script", "").split())

    def test_global_tool_check_excludes_exercise_specific_tools(self):
        list_output = "  NAME            STATE           VERSION\r\n* Ubuntu-24.04    Running         2\r\n"
        captured = {}

        def fake_command(arguments, input_bytes=None, timeout=30):
            script = arguments[-1]
            if "command -v" in script:
                captured["script"] = script
                return 0, "", ""
            if arguments[-2:] == ["/usr/bin/id", "-u"]:
                return 0, "1000", ""
            if arguments[-2:] == ["/usr/bin/printenv", "HOME"]:
                return 0, "/home/juan", ""
            if arguments[-2:] == ["/usr/bin/uname", "-r"]:
                return 0, "6.8.0-test", ""
            return 0, "", ""

        with (
            mock.patch.object(linux_runtime.os, "name", "nt"),
            mock.patch.object(linux_runtime, "_invoke_wsl", return_value=(0, list_output, "")),
            mock.patch.object(linux_runtime, "_wsl_command", side_effect=fake_command),
        ):
            result = linux_runtime._check_status()
        self.assertTrue(result["available"])
        for tool in ("curl", "du", "free", "ip", "ping", "ss"):
            self.assertNotIn(tool, captured["script"].split())

    def test_existing_exercises_run_without_additional_tools(self):
        existing = [
            exercise_id
            for exercise_id in linux_runtime.exercise_ids()
            if not exercise_id.startswith(("linux-system-", "linux-network-"))
        ]
        for exercise_id in existing:
            with self.subTest(exercise_id=exercise_id):
                with (
                    mock.patch.object(
                        linux_runtime, "status", return_value=self._available_runtime()
                    ),
                    mock.patch.object(
                        linux_runtime, "_wsl_command", return_value=(0, "", "")
                    ),
                    mock.patch.object(
                        linux_runtime, "_prepare_workspace", return_value="/tmp/workspace"
                    ),
                    mock.patch.object(
                        linux_runtime,
                        "_run_script",
                        return_value={"passed": True, "stdout": "", "stderr": ""},
                    ),
                ):
                    result = linux_runtime.run_exercise(str(uuid.uuid4()), exercise_id)
                self.assertTrue(result["passed"])

    def test_system_requires_each_additional_tool(self):
        for tool in ("du", "free", "awk"):
            with self.subTest(tool=tool):
                with (
                    mock.patch.object(
                        linux_runtime, "status", return_value=self._available_runtime()
                    ),
                    mock.patch.object(
                        linux_runtime, "_wsl_command", return_value=(0, tool, "")
                    ),
                    mock.patch.object(linux_runtime, "_prepare_workspace") as prepare,
                ):
                    with self.assertRaises(linux_runtime.LinuxRuntimeError) as ctx:
                        linux_runtime.run_exercise(str(uuid.uuid4()), "linux-system-guided")
                self.assertIn(tool, str(ctx.exception))
                self.assertIn("linux-system-guided", str(ctx.exception))
                prepare.assert_not_called()

    def test_network_requires_each_additional_tool(self):
        for tool in ("curl", "ip", "ss", "ping"):
            with self.subTest(tool=tool):
                with (
                    mock.patch.object(
                        linux_runtime, "status", return_value=self._available_runtime()
                    ),
                    mock.patch.object(
                        linux_runtime, "_wsl_command", return_value=(0, tool, "")
                    ),
                    mock.patch.object(linux_runtime, "_prepare_workspace") as prepare,
                ):
                    with self.assertRaises(linux_runtime.LinuxRuntimeError) as ctx:
                        linux_runtime.run_exercise(str(uuid.uuid4()), "linux-network-independent")
                self.assertIn(tool, str(ctx.exception))
                self.assertIn("linux-network-independent", str(ctx.exception))
                prepare.assert_not_called()

    def test_system_and_network_run_when_dependencies_are_available(self):
        for exercise_id in (
            "linux-system-guided",
            "linux-system-independent",
            "linux-network-guided",
            "linux-network-independent",
        ):
            with self.subTest(exercise_id=exercise_id):
                with (
                    mock.patch.object(
                        linux_runtime, "status", return_value=self._available_runtime()
                    ),
                    mock.patch.object(
                        linux_runtime, "_wsl_command", return_value=(0, "", "")
                    ),
                    mock.patch.object(
                        linux_runtime, "_prepare_workspace", return_value="/tmp/workspace"
                    ),
                    mock.patch.object(
                        linux_runtime,
                        "_run_script",
                        return_value={"passed": True, "stdout": "", "stderr": ""},
                    ),
                ):
                    result = linux_runtime.run_exercise(str(uuid.uuid4()), exercise_id)
                self.assertTrue(result["passed"])

    def test_tool_validation_runs_before_workspace_preparation(self):
        order = []
        with (
            mock.patch.object(
                linux_runtime,
                "status",
                side_effect=lambda: order.append("status") or self._available_runtime(),
            ),
            mock.patch.object(
                linux_runtime,
                "_missing_exercise_tools",
                side_effect=lambda exercise_id: order.append("tools") or [],
            ),
            mock.patch.object(
                linux_runtime,
                "_prepare_workspace",
                side_effect=lambda *args, **kwargs: order.append("workspace") or "/tmp/ws",
            ),
            mock.patch.object(
                linux_runtime,
                "_run_script",
                return_value={"passed": True, "stdout": "", "stderr": ""},
            ),
        ):
            linux_runtime.run_exercise(str(uuid.uuid4()), "linux-paths-guided")
        self.assertEqual(order, ["status", "tools", "workspace"])

    def test_diagnostic_errors_are_not_reported_as_missing_tools(self):
        with (
            mock.patch.object(
                linux_runtime, "status", return_value=self._available_runtime()
            ),
            mock.patch.object(
                linux_runtime,
                "_wsl_command",
                side_effect=linux_runtime.LinuxRuntimeError("fallo de diagnóstico"),
            ),
        ):
            with self.assertRaises(linux_runtime.LinuxRuntimeError) as ctx:
                linux_runtime.run_exercise(str(uuid.uuid4()), "linux-network-guided")
        message = str(ctx.exception)
        self.assertIn("No se pudo verificar", message)
        self.assertNotIn("Faltan herramientas", message)

        with (
            mock.patch.object(
                linux_runtime, "status", return_value=self._available_runtime()
            ),
            mock.patch.object(
                linux_runtime, "_wsl_command", return_value=(2, "", "bash roto")
            ),
        ):
            with self.assertRaises(linux_runtime.LinuxRuntimeError) as ctx:
                linux_runtime.run_exercise(str(uuid.uuid4()), "linux-system-guided")
        message = str(ctx.exception)
        self.assertIn("No se pudo verificar", message)
        self.assertNotIn("Faltan herramientas", message)

    def test_allowlist_matches_catalog_linux_command_ids(self):
        course = next(
            item for item in learning_service.content()["courses"] if item["id"] == "linux"
        )
        content_ids = {
            module[key]["id"]
            for module in course["modules"]
            for key in ("guided_practice", "independent_practice")
            if module[key]["type"] == "linux_command"
        }
        self.assertEqual(content_ids, linux_runtime.exercise_ids())

    def test_run_exercise_has_no_terminal_dependency(self):
        source = inspect.getsource(linux_runtime.run_exercise)
        self.assertNotIn("terminal_command", source)
        self.assertNotIn("linux_terminal", source)
