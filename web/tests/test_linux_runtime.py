import inspect
import subprocess
import sys
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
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

    def test_check_distro_installed_detects_running_ubuntu(self):
        list_output = (
            "  NAME            STATE           VERSION\r\n"
            "* Ubuntu-24.04    Running         2\r\n"
        )
        with (
            mock.patch.object(linux_runtime.os, "name", "nt"),
            mock.patch.object(
                linux_runtime,
                "_invoke_wsl",
                return_value=(0, list_output, ""),
            ),
        ):
            result = linux_runtime._check_distro_installed()
        self.assertTrue(result["available"])
        self.assertEqual(result["distribution"], "Ubuntu-24.04")
        self.assertEqual(result["state"], "running")
        self.assertEqual(result["version"], 2)
        self.assertIsNone(result["reason"])

    def test_check_distro_installed_detects_stopped_ubuntu(self):
        list_output = (
            "  NAME            STATE           VERSION\r\n"
            "* Ubuntu-24.04    Stopped         2\r\n"
        )
        with (
            mock.patch.object(linux_runtime.os, "name", "nt"),
            mock.patch.object(
                linux_runtime,
                "_invoke_wsl",
                return_value=(0, list_output, ""),
            ),
        ):
            result = linux_runtime._check_distro_installed()
        self.assertFalse(result["available"])
        self.assertEqual(result["distribution"], "Ubuntu-24.04")
        self.assertEqual(result["state"], "stopped")
        self.assertEqual(result["version"], 2)
        self.assertIn("stopped", result["reason"].casefold())

    def test_check_distro_installed_handles_default_asterisk_and_spaces(self):
        list_output = (
            "NAME            STATE           VERSION\n"
            "Ubuntu-24.04    Running         2\n"
            "* Ubuntu        Stopped         2\n"
        )
        with (
            mock.patch.object(linux_runtime.os, "name", "nt"),
            mock.patch.object(
                linux_runtime,
                "_invoke_wsl",
                return_value=(0, list_output, ""),
            ),
        ):
            result = linux_runtime._check_distro_installed()
        self.assertTrue(result["available"])
        self.assertEqual(result["distribution"], "Ubuntu-24.04")
        self.assertEqual(result["state"], "running")
        self.assertEqual(result["version"], 2)

    def test_check_distro_installed_missing_distribution(self):
        list_output = (
            "  NAME            STATE           VERSION\r\n"
            "  Debian          Stopped         1\r\n"
        )
        with (
            mock.patch.object(linux_runtime.os, "name", "nt"),
            mock.patch.object(
                linux_runtime,
                "_invoke_wsl",
                return_value=(0, list_output, ""),
            ),
        ):
            result = linux_runtime._check_distro_installed()
        self.assertFalse(result["available"])
        self.assertIsNone(result["distribution"])
        self.assertIsNone(result["state"])
        self.assertIsNone(result["version"])
        self.assertIn("No se encontró", result["reason"])

    def test_check_distro_installed_query_error(self):
        with (
            mock.patch.object(linux_runtime.os, "name", "nt"),
            mock.patch.object(
                linux_runtime,
                "_invoke_wsl",
                return_value=(1, "", "Error simulado de WSL"),
            ),
        ):
            result = linux_runtime._check_distro_installed()
        self.assertFalse(result["available"])
        self.assertIsNone(result["distribution"])
        self.assertIsNone(result["state"])
        self.assertIsNone(result["version"])
        self.assertIn("código 1", result["reason"])

    def test_check_distro_installed_empty_or_unexpected_output(self):
        for output in ("", "   \n", "esto no es una salida de wsl\n"):
            with (
                mock.patch.object(linux_runtime.os, "name", "nt"),
                mock.patch.object(
                    linux_runtime,
                    "_invoke_wsl",
                    return_value=(0, output, ""),
                ),
            ):
                result = linux_runtime._check_distro_installed()
            self.assertFalse(result["available"])
            self.assertIsNone(result["distribution"])
            self.assertIn("No se encontró", result["reason"])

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

    def test_decode_output_accepts_str_and_bytes(self):
        self.assertEqual(linux_runtime._decode_output("hola"), "hola")
        self.assertEqual(linux_runtime._decode_output(""), "")
        self.assertEqual(linux_runtime._decode_output(None), "")
        self.assertEqual(linux_runtime._decode_output("hola".encode("utf-8")), "hola")
        self.assertEqual(linux_runtime._decode_output("hola".encode("utf-16-le")), "hola")
        self.assertEqual(linux_runtime._decode_output("distribución ✓".encode("utf-8")), "distribución ✓")

    def test_invoke_wsl_contract_returns_str(self):
        completed = subprocess.CompletedProcess(
            args=["wsl.exe"],
            returncode=0,
            stdout="ok ✓".encode("utf-8"),
            stderr=b"",
        )
        with (
            mock.patch.object(linux_runtime, "_wsl_executable", return_value="wsl.exe"),
            mock.patch.object(linux_runtime.subprocess, "run", return_value=completed),
        ):
            code, stdout, stderr = linux_runtime._invoke_wsl(["--version"])
        self.assertEqual(code, 0)
        self.assertIsInstance(stdout, str)
        self.assertIsInstance(stderr, str)
        self.assertEqual(stdout, "ok ✓")

    def test_check_status_stopped_is_consistent_with_status(self):
        list_output = (
            "  NAME            STATE           VERSION\r\n"
            "* Ubuntu-24.04    Stopped         2\r\n"
        )
        with (
            mock.patch.object(linux_runtime.os, "name", "nt"),
            mock.patch.object(linux_runtime, "_invoke_wsl", return_value=(0, list_output, "")),
        ):
            linux_runtime.clear_status_cache()
            light = linux_runtime.status(force_refresh=True)
            detailed = linux_runtime._check_status()
        self.assertFalse(light["available"])
        self.assertFalse(detailed["available"])
        self.assertEqual(light["state"], detailed["state"])
        self.assertEqual(light["distribution"], detailed["distribution"])
        self.assertEqual(light["version"], detailed["version"])
        self.assertEqual(light["reason"], detailed["reason"])

    def test_check_status_running_is_consistent_with_status(self):
        list_output = (
            "  NAME            STATE           VERSION\r\n"
            "* Ubuntu-24.04    Running         2\r\n"
        )

        def fake_command(arguments, input_bytes=None, timeout=30):
            if arguments[-2:] == ["/usr/bin/id", "-u"]:
                return 0, "1000", ""
            if arguments[-2:] == ["/usr/bin/printenv", "HOME"]:
                return 0, "/home/juan", ""
            if arguments[-2:] == ["/usr/bin/uname", "-r"]:
                return 0, "6.18.58.1-microsoft-standard-WSL2", ""
            if "command -v" in arguments[-1]:
                return 0, "", ""
            return 0, "", ""

        with (
            mock.patch.object(linux_runtime.os, "name", "nt"),
            mock.patch.object(linux_runtime, "_invoke_wsl", return_value=(0, list_output, "")),
            mock.patch.object(linux_runtime, "_wsl_command", side_effect=fake_command),
        ):
            linux_runtime.clear_status_cache()
            detailed = linux_runtime._check_status()
            light = linux_runtime.status(force_refresh=True)
        self.assertTrue(detailed["available"])
        self.assertTrue(light["available"])
        self.assertEqual(detailed["state"], "running")
        self.assertEqual(light["state"], "running")
        self.assertEqual(detailed["distribution"], light["distribution"])

    def test_check_status_stopped_does_not_execute_commands(self):
        list_output = (
            "  NAME            STATE           VERSION\r\n"
            "* Ubuntu-24.04    Stopped         2\r\n"
        )
        with (
            mock.patch.object(linux_runtime.os, "name", "nt"),
            mock.patch.object(linux_runtime, "_invoke_wsl", return_value=(0, list_output, "")),
            mock.patch.object(linux_runtime, "_wsl_command") as wsl_command,
        ):
            result = linux_runtime._check_status()
        wsl_command.assert_not_called()
        self.assertFalse(result["available"])
        self.assertEqual(result["state"], "stopped")

    def test_run_exercise_stopped_does_not_execute(self):
        with (
            mock.patch.object(linux_runtime, "_check_status", return_value={
                "available": False,
                "state": "stopped",
                "distribution": "Ubuntu-24.04",
                "version": 2,
                "reason": "La distribución Ubuntu-24.04 está stopped.",
            }),
            mock.patch.object(linux_runtime, "_wsl_command") as wsl_command,
        ):
            with self.assertRaises(linux_runtime.LinuxRuntimeError) as ctx:
                linux_runtime.run_exercise(str(uuid.uuid4()), "linux-paths-guided")
        wsl_command.assert_not_called()
        self.assertIn("stopped", str(ctx.exception).casefold())
        output = (
            "ERROR_IDS_BEGIN\nPX-510\nPX-513\n"
            "PENDING_IDS_BEGIN\nPX-511\n__ACADEMY_CHECK_OK__\n"
        )
        with (
            mock.patch.object(
                linux_runtime,
                "_check_status",
                return_value={
                    "available": True,
                    "distribution": "Ubuntu",
                    "state": "running",
                    "wsl_version": 2,
                    "version": 2,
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



class LinuxRuntimeConcurrencyTests(unittest.TestCase):
    def test_active_distro_concurrent_reads_and_writes(self):
        values = ["Ubuntu-24.04", None, "Ubuntu-24.04", None, "Ubuntu-24.04"]
        results = []
        errors = []

        def worker(index):
            try:
                linux_runtime._set_active_distro(values[index % len(values)])
                results.append(linux_runtime._get_active_distro())
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)

        with ThreadPoolExecutor(max_workers=8) as executor:
            list(executor.map(worker, range(200)))

        self.assertFalse(errors, errors)
        self.assertTrue(all(value in (None, "Ubuntu-24.04") for value in results))


class LinuxTerminalTests(unittest.TestCase):
    def setUp(self):
        linux_runtime._reset_terminal_session(str(uuid.uuid4()))

    def test_validate_terminal_command_rejects_forbidden_command(self):
        parts, error = linux_runtime._validate_terminal_command("sudo rm -rf /")
        self.assertIsNone(parts)
        self.assertIn("no está permitido", error)

    def test_validate_terminal_command_rejects_metacharacters(self):
        parts, error = linux_runtime._validate_terminal_command("ls; cat /etc/passwd")
        self.assertIsNone(parts)
        self.assertIsNotNone(error)

    def test_validate_terminal_command_rejects_pipe(self):
        parts, error = linux_runtime._validate_terminal_command("ls | grep foo")
        self.assertIsNone(parts)
        self.assertIsNotNone(error)

    def test_validate_terminal_command_rejects_redirection(self):
        parts, error = linux_runtime._validate_terminal_command("echo foo > /tmp/evil")
        self.assertIsNone(parts)
        self.assertIsNotNone(error)

    def test_validate_terminal_command_rejects_command_substitution(self):
        parts, error = linux_runtime._validate_terminal_command("echo $(whoami)")
        self.assertIsNone(parts)
        self.assertIsNotNone(error)

    def test_validate_terminal_command_accepts_allowed_command(self):
        parts, error = linux_runtime._validate_terminal_command("pwd")
        self.assertIsNotNone(parts)
        self.assertIsNone(error)
        self.assertEqual(parts[0], "pwd")

    def test_validate_terminal_command_accepts_allowed_command_with_args(self):
        parts, error = linux_runtime._validate_terminal_command("ls -la")
        self.assertIsNotNone(parts)
        self.assertIsNone(error)
        self.assertEqual(parts[0], "ls")

    def test_terminal_command_executes_allowed_command(self):
        learner_id = str(uuid.uuid4())
        with mock.patch.object(
            linux_runtime,
            "_wsl_command",
            return_value=(0, "/home/juan/academyLab/linux-course/" + learner_id + "/terminal\n", ""),
        ):
            result = linux_runtime.terminal_command(learner_id, "pwd")
        self.assertTrue(result["ok"])
        self.assertIsNone(result["error"])
        self.assertEqual(result["exit_code"], 0)

    def test_terminal_command_rejects_forbidden_command(self):
        learner_id = str(uuid.uuid4())
        result = linux_runtime.terminal_command(learner_id, "sudo rm -rf /")
        self.assertFalse(result["ok"])
        self.assertIsNotNone(result["error"])

    def test_terminal_cwd_persists_between_commands(self):
        learner_id = str(uuid.uuid4())
        workspace = linux_runtime._terminal_workspace_path(learner_id)
        with mock.patch.object(
            linux_runtime,
            "_wsl_command",
            side_effect=[
                (0, workspace + "/reportes\n", ""),
                (0, "file1.txt\nfile2.txt\n", ""),
            ],
        ):
            r1 = linux_runtime.terminal_command(learner_id, "cd reportes")
            self.assertTrue(r1["ok"])
            self.assertEqual(r1["cwd"], workspace + "/reportes")
            r2 = linux_runtime.terminal_command(learner_id, "ls")
            self.assertTrue(r2["ok"])

    def test_terminal_command_cannot_escape_workspace(self):
        learner_id = str(uuid.uuid4())
        workspace = linux_runtime._terminal_workspace_path(learner_id)
        with mock.patch.object(
            linux_runtime,
            "_wsl_command",
            return_value=(0, "/etc\n", ""),
        ):
            result = linux_runtime.terminal_command(learner_id, "cd /etc")
        self.assertFalse(result["ok"])
        self.assertIn("salir del directorio", result["error"])

    def test_reset_terminal_session_clears_cwd(self):
        learner_id = str(uuid.uuid4())
        linux_runtime._set_terminal_cwd(learner_id, "/some/path")
        self.assertEqual(linux_runtime._terminal_cwd(learner_id), "/some/path")
        linux_runtime._reset_terminal_session(learner_id)
        self.assertEqual(
            linux_runtime._terminal_cwd(learner_id),
            linux_runtime._terminal_workspace_path(learner_id),
        )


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
        with mock.patch.object(
            linux_runtime, "_check_distro_installed", return_value=self._available_runtime()
        ), mock.patch.object(linux_runtime, "_check_status") as full_check:
            result = linux_runtime.status(force_refresh=True)
        self.assertTrue(result["available"])
        full_check.assert_not_called()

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
                        linux_runtime, "_check_status", return_value=self._available_runtime()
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
                    result = linux_runtime.run_exercise(
                        str(uuid.uuid4()), exercise_id
                    )
            self.assertTrue(result["passed"])

    def test_system_requires_each_additional_tool(self):
        for tool in ("du", "free", "awk"):
            with self.subTest(tool=tool):
                with (
                    mock.patch.object(
                        linux_runtime, "_check_status", return_value=self._available_runtime()
                    ),
                    mock.patch.object(
                        linux_runtime, "_wsl_command", return_value=(0, tool, "")
                    ),
                    mock.patch.object(linux_runtime, "_prepare_workspace") as prepare,
                ):
                    with self.assertRaises(linux_runtime.LinuxRuntimeError) as ctx:
                        linux_runtime.run_exercise(
                            str(uuid.uuid4()), "linux-system-guided"
                        )
                self.assertIn(tool, str(ctx.exception))
                self.assertIn("linux-system-guided", str(ctx.exception))
                prepare.assert_not_called()

    def test_network_requires_each_additional_tool(self):
        for tool in ("curl", "ip", "ss", "ping"):
            with self.subTest(tool=tool):
                with (
                    mock.patch.object(
                        linux_runtime, "_check_status", return_value=self._available_runtime()
                    ),
                    mock.patch.object(
                        linux_runtime, "_wsl_command", return_value=(0, tool, "")
                    ),
                    mock.patch.object(linux_runtime, "_prepare_workspace") as prepare,
                ):
                    with self.assertRaises(linux_runtime.LinuxRuntimeError) as ctx:
                        linux_runtime.run_exercise(
                            str(uuid.uuid4()), "linux-network-independent"
                        )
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
                    linux_runtime, "_check_status", return_value=self._available_runtime()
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
                "_check_status",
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
                linux_runtime, "_check_status", return_value=self._available_runtime()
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
                linux_runtime, "_check_status", return_value=self._available_runtime()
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
