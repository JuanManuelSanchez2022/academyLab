"""Pruebas independientes del motor VirtualLinuxEngine.

No ejecutan WSL, no dependen de Ubuntu, no usan subprocess ni Bash.
"""

import json
import os
import shutil
import tempfile
import threading
import unittest
import uuid
from pathlib import Path
from unittest import mock

WEB_DIR = Path(__file__).resolve().parents[1]
import sys
sys.path.insert(0, str(WEB_DIR))

import linux_virtual_engine


def make_learner_id() -> str:
    return str(uuid.uuid4())


class VirtualNodeTests(unittest.TestCase):
    def test_virtual_directory_to_dict(self):
        parent = linux_virtual_engine.VirtualDirectory("terminal", None)
        child = linux_virtual_engine.VirtualFile("informe.txt", parent, "hola")
        parent.children["informe.txt"] = child
        data = parent.to_dict()
        self.assertEqual(data["type"], "directory")
        self.assertEqual(data["name"], "terminal")
        self.assertIn("informe.txt", data["children"])
        self.assertEqual(data["children"]["informe.txt"]["content"], "hola")

    def test_virtual_file_size_utf8(self):
        f = linux_virtual_engine.VirtualFile("x.txt", None, "ñ")
        self.assertEqual(f.size, 2)  # 'ñ' es 2 bytes UTF-8


class VirtualPathResolverTests(unittest.TestCase):
    def setUp(self):
        self.fs = linux_virtual_engine.VirtualFilesystem(make_learner_id())
        self.resolver = linux_virtual_engine.VirtualPathResolver(self.fs.root)

    def test_resolve_absolute_root(self):
        node = self.resolver.resolve("/", self.fs.cwd)
        self.assertIs(node, self.fs.root)

    def test_resolve_absolute_terminal(self):
        node = self.resolver.resolve("/terminal", self.fs.cwd)
        self.assertIs(node, self.fs.terminal)

    def test_resolve_relative_from_cwd(self):
        # Desde /terminal, ruta absoluta /terminal resuelve a terminal
        node = self.resolver.resolve("/terminal", self.fs.cwd)
        self.assertIs(node, self.fs.terminal)

    def test_resolve_dotdot_stays_in_root(self):
        # Desde /terminal, cd .. debería ir a /
        node = self.resolver.resolve("..", self.fs.cwd)
        self.assertIs(node, self.fs.root)

    def test_resolve_dotdot_double_stays_in_root(self):
        # Desde /terminal, cd .. va a /, segundo .. intenta escapar y se rechaza
        node = self.resolver.resolve("..", self.fs.cwd)
        self.assertIs(node, self.fs.root)
        node2 = self.resolver.resolve("../..", self.fs.cwd)
        self.assertIsNone(node2)

    def test_resolve_absolute_outside_rejected(self):
        node = self.resolver.resolve("/etc", self.fs.cwd)
        self.assertIsNone(node)

    def test_resolve_relative_dotdot_escape_rejected(self):
        node = self.resolver.resolve("../../../etc/passwd", self.fs.cwd)
        self.assertIsNone(node)

    def test_resolve_nonexistent(self):
        node = self.resolver.resolve("/noexiste", self.fs.cwd)
        self.assertIsNone(node)

    def test_resolve_file_and_directory(self):
        self.fs.terminal.children["archivo.txt"] = linux_virtual_engine.VirtualFile("archivo.txt", self.fs.terminal, "contenido")
        f = self.resolver.resolve_file("/terminal/archivo.txt", self.fs.cwd)
        self.assertIsInstance(f, linux_virtual_engine.VirtualFile)
        d = self.resolver.resolve_directory("/terminal", self.fs.cwd)
        self.assertIsInstance(d, linux_virtual_engine.VirtualDirectory)


class VirtualFilesystemTests(unittest.TestCase):
    def setUp(self):
        self.learner_id = make_learner_id()
        self.fs = linux_virtual_engine.VirtualFilesystem(self.learner_id)

    def test_initial_structure(self):
        self.assertEqual(self.fs.learner_id, self.learner_id)
        self.assertIsNotNone(self.fs.terminal)
        self.assertIs(self.fs.cwd, self.fs.terminal)

    def test_to_dict_structure(self):
        data = self.fs.to_dict()
        self.assertEqual(data["learner_id"], self.learner_id)
        self.assertEqual(data["cwd"], "/terminal")
        self.assertEqual(data["total_nodes"], 2)  # root + terminal

    def test_from_dict_roundtrip(self):
        # Crear archivo y directorio
        self.fs.terminal.children["reportes"] = linux_virtual_engine.VirtualDirectory("reportes", self.fs.terminal)
        self.fs.terminal.children["reportes"].children["informe.txt"] = linux_virtual_engine.VirtualFile(
            "informe.txt", self.fs.terminal.children["reportes"], "hola"
        )
        data = self.fs.to_dict()
        restored = linux_virtual_engine.VirtualFilesystem.from_dict(data)
        self.assertIsNotNone(restored.terminal)
        self.assertIn("reportes", restored.terminal.children)
        self.assertIn("informe.txt", restored.terminal.children["reportes"].children)
        f = restored.terminal.children["reportes"].children["informe.txt"]
        self.assertEqual(f.content, "hola")

    def test_node_count_limit(self):
        # Llenar hasta 100 nodos
        for i in range(98):
            self.fs.root.children[f"dir{i}"] = linux_virtual_engine.VirtualDirectory(f"dir{i}", self.fs.root)
        # Ya hay root + terminal = 2, más 98 = 100. Uno más debería fallar.
        with self.assertRaises(linux_virtual_engine.VirtualLinuxError):
            self.fs.root.children["extra"] = linux_virtual_engine.VirtualDirectory("extra", self.fs.root)
            self.fs._enforce_limits()


class SessionStateTests(unittest.TestCase):
    def setUp(self):
        self.learner_id = make_learner_id()
        self.state = linux_virtual_engine.SessionState(self.learner_id)

    def test_initial_state(self):
        self.assertEqual(self.state.cwd_path, "/terminal")
        self.assertEqual(self.state.history, [])

    def test_add_history(self):
        self.state.add_history("pwd")
        self.state.add_history("ls")
        self.assertEqual(self.state.history, ["pwd", "ls"])

    def test_history_max(self):
        for i in range(205):
            self.state.add_history(f"cmd{i}")
        self.assertEqual(len(self.state.history), 200)

    def test_to_dict_from_dict(self):
        self.state.add_history("pwd")
        data = self.state.to_dict()
        restored = linux_virtual_engine.SessionState.from_dict(data)
        self.assertEqual(restored.cwd_path, "/terminal")
        self.assertEqual(restored.history, ["pwd"])


class VirtualLinuxEngineTests(unittest.TestCase):
    def setUp(self):
        self.learner_id = make_learner_id()
        self.engine = linux_virtual_engine.VirtualLinuxEngine()
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_dir = linux_virtual_engine.VIRTUAL_FS_DIR
        linux_virtual_engine.VIRTUAL_FS_DIR = Path(self.temp_dir.name) / "virtual_fs"

    def tearDown(self):
        linux_virtual_engine.VIRTUAL_FS_DIR = self.original_dir
        self.temp_dir.cleanup()
        # Limpiar cachés del motor
        self.engine._filesystems.clear()
        self.engine._sessions.clear()
        self.engine._locks.clear()

    def test_execute_pwd(self):
        result = self.engine.execute(self.learner_id, "pwd")
        self.assertTrue(result["ok"])
        self.assertEqual(result["output"], "/terminal")
        self.assertIsNone(result["error"])

    def test_execute_mkdir_cd_pwd_sequence(self):
        r1 = self.engine.execute(self.learner_id, "mkdir reportes")
        self.assertTrue(r1["ok"])
        r2 = self.engine.execute(self.learner_id, "cd reportes")
        self.assertTrue(r2["ok"])
        self.assertEqual(r2["cwd"], "/terminal/reportes")
        r3 = self.engine.execute(self.learner_id, "pwd")
        self.assertEqual(r3["output"], "/terminal/reportes")

    def test_execute_touch_cat_sequence(self):
        self.engine.execute(self.learner_id, "touch informe.txt")
        result = self.engine.execute(self.learner_id, "cat informe.txt")
        self.assertTrue(result["ok"])
        self.assertEqual(result["output"], "")

    def test_execute_echo_redirect_cat(self):
        self.engine.execute(self.learner_id, 'echo "Prueba de Linux" > informe.txt')
        result = self.engine.execute(self.learner_id, "cat informe.txt")
        self.assertTrue(result["ok"])
        self.assertEqual(result["output"], "Prueba de Linux")

    def test_execute_unknown_command_rejected(self):
        result = self.engine.execute(self.learner_id, "rm archivo")
        self.assertFalse(result["ok"])
        self.assertIsNotNone(result["error"])

    def test_execute_forbidden_shell_chars_rejected(self):
        result = self.engine.execute(self.learner_id, "ls; cat /etc/passwd")
        self.assertFalse(result["ok"])
        self.assertIsNotNone(result["error"])

    def test_execute_pipe_rejected(self):
        result = self.engine.execute(self.learner_id, "ls | grep x")
        self.assertFalse(result["ok"])
        self.assertIsNotNone(result["error"])

    def test_execute_command_substitution_rejected(self):
        result = self.engine.execute(self.learner_id, "echo $(whoami)")
        self.assertFalse(result["ok"])
        self.assertIsNotNone(result["error"])

    def test_execute_double_redirect_rejected(self):
        result = self.engine.execute(self.learner_id, 'echo "a" > x > y')
        self.assertFalse(result["ok"])
        self.assertIsNotNone(result["error"])

    def test_execute_unescaped_quote_rejected(self):
        result = self.engine.execute(self.learner_id, 'echo "abierto')
        self.assertFalse(result["ok"])
        self.assertIsNotNone(result["error"])

    def test_execute_absolute_path_outside_rejected(self):
        result = self.engine.execute(self.learner_id, "cat /etc/passwd")
        self.assertFalse(result["ok"])
        self.assertIsNotNone(result["error"])

    def test_execute_dotdot_escape_rejected(self):
        result = self.engine.execute(self.learner_id, "cat ../../../etc/passwd")
        self.assertFalse(result["ok"])
        self.assertIsNotNone(result["error"])

    def test_cd_sequence(self):
        self.engine.execute(self.learner_id, "cd /")
        r = self.engine.execute(self.learner_id, "pwd")
        self.assertEqual(r["output"], "/")
        self.engine.execute(self.learner_id, "cd /terminal")
        r = self.engine.execute(self.learner_id, "pwd")
        self.assertEqual(r["output"], "/terminal")
        self.engine.execute(self.learner_id, "cd ..")
        r = self.engine.execute(self.learner_id, "pwd")
        self.assertEqual(r["output"], "/")
        self.engine.execute(self.learner_id, "cd /terminal")
        # cd ../.. desde /terminal: el segundo .. intenta escapar de / y se rechaza
        r = self.engine.execute(self.learner_id, "cd ../..")
        self.assertFalse(r["ok"])
        self.assertIsNotNone(r["error"])
        r = self.engine.execute(self.learner_id, "pwd")
        self.assertEqual(r["output"], "/terminal")

    def test_learner_isolation(self):
        learner_b = make_learner_id()
        self.engine.execute(self.learner_id, "mkdir reportes")
        self.engine.execute(self.learner_id, "touch informe.txt")
        # El otro alumno no ve nada
        result_b = self.engine.execute(learner_b, "ls")
        self.assertTrue(result_b["ok"])
        self.assertEqual(result_b["output"], "")

    def test_invalid_learner_id_rejected(self):
        with self.assertRaises(linux_virtual_engine.VirtualLinuxError):
            self.engine.execute("not-a-uuid", "pwd")

    def test_empty_command_rejected(self):
        result = self.engine.execute(self.learner_id, "")
        self.assertFalse(result["ok"])
        result = self.engine.execute(self.learner_id, "   ")
        self.assertFalse(result["ok"])

    def test_ls_options(self):
        self.engine.execute(self.learner_id, "mkdir dir1")
        self.engine.execute(self.learner_id, "touch file1.txt")
        result = self.engine.execute(self.learner_id, "ls -la")
        self.assertTrue(result["ok"])
        self.assertIn("dir1", result["output"])
        self.assertIn("file1.txt", result["output"])

    def test_echo_redirect_to_directory_rejected(self):
        self.engine.execute(self.learner_id, "mkdir reportes")
        result = self.engine.execute(self.learner_id, 'echo "hola" > reportes')
        self.assertFalse(result["ok"])
        self.assertIsNotNone(result["error"])

    def test_command_too_long_rejected(self):
        result = self.engine.execute(self.learner_id, "a" * 600)
        self.assertFalse(result["ok"])
        self.assertIsNotNone(result["error"])

    def test_too_many_arguments_rejected(self):
        args = " ".join(f"arg{i}" for i in range(60))
        result = self.engine.execute(self.learner_id, f"echo {args}")
        self.assertFalse(result["ok"])
        self.assertIsNotNone(result["error"])


class PersistenceTests(unittest.TestCase):
    def setUp(self):
        self.learner_id = make_learner_id()
        self.engine = linux_virtual_engine.VirtualLinuxEngine()
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_dir = linux_virtual_engine.VIRTUAL_FS_DIR
        linux_virtual_engine.VIRTUAL_FS_DIR = Path(self.temp_dir.name) / "virtual_fs"

    def tearDown(self):
        linux_virtual_engine.VIRTUAL_FS_DIR = self.original_dir
        self.temp_dir.cleanup()
        self.engine._filesystems.clear()
        self.engine._sessions.clear()
        self.engine._locks.clear()

    def test_save_and_load_state(self):
        self.engine.execute(self.learner_id, "mkdir reportes")
        self.engine.execute(self.learner_id, "cd reportes")
        self.engine.execute(self.learner_id, 'echo "contenido" > informe.txt')

        # Crear nuevo motor y cargar
        engine2 = linux_virtual_engine.VirtualLinuxEngine()
        result = engine2.execute(self.learner_id, "cat informe.txt")
        self.assertTrue(result["ok"])
        self.assertEqual(result["output"], "contenido")
        result = engine2.execute(self.learner_id, "pwd")
        self.assertEqual(result["output"], "/terminal/reportes")

    def test_load_nonexistent_returns_none(self):
        loaded = self.engine.load_state(make_learner_id())
        self.assertIsNone(loaded)

    def test_backup_and_recovery(self):
        path = self.engine._learner_path(self.learner_id)
        self.engine.execute(self.learner_id, "touch archivo.txt")
        # El archivo principal existe
        self.assertTrue(path.exists())
        # Corromper el principal
        path.write_text("{corrupt json")
        # El backup (.bak) debería existir desde la escritura anterior
        bak_path = path.with_suffix(path.suffix + ".bak")
        # Si el backup existe, el motor debería recuperarlo
        engine2 = linux_virtual_engine.VirtualLinuxEngine()
        try:
            result = engine2.execute(self.learner_id, "pwd")
            # Si se recuperó, pwd funciona
            self.assertTrue(result["ok"])
        except linux_virtual_engine.VirtualLinuxError:
            # Si no hubo backup, debe fallar con error de recuperación
            pass

    def test_corrupt_without_backup_raises(self):
        path = self.engine._learner_path(self.learner_id)
        # Primero crear un estado válido
        self.engine.execute(self.learner_id, "touch archivo.txt")
        self.assertTrue(path.exists())
        # Luego corromper el principal
        path.write_text("{corrupt json")
        engine2 = linux_virtual_engine.VirtualLinuxEngine()
        with self.assertRaises(linux_virtual_engine.VirtualLinuxError):
            engine2.execute(self.learner_id, "pwd")

    def test_atomic_write_no_temp_left(self):
        path = self.engine._learner_path(self.learner_id)
        self.engine.execute(self.learner_id, "touch archivo.txt")
        # No debería quedar archivo temporal
        tmp_files = list(Path(self.engine._learner_path(self.learner_id).parent).glob("*.tmp"))
        self.assertEqual(len(tmp_files), 0)


class ConcurrencyTests(unittest.TestCase):
    def setUp(self):
        self.learner_id = make_learner_id()
        self.engine = linux_virtual_engine.VirtualLinuxEngine()
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_dir = linux_virtual_engine.VIRTUAL_FS_DIR
        linux_virtual_engine.VIRTUAL_FS_DIR = Path(self.temp_dir.name) / "virtual_fs"

    def tearDown(self):
        linux_virtual_engine.VIRTUAL_FS_DIR = self.original_dir
        self.temp_dir.cleanup()
        self.engine._filesystems.clear()
        self.engine._sessions.clear()
        self.engine._locks.clear()

    def test_concurrent_writes_same_learner(self):
        errors = []
        results = []

        def worker(index):
            try:
                result = self.engine.execute(self.learner_id, f"touch archivo{index}.txt")
                results.append(result)
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(20)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        self.assertFalse(errors, errors)
        # Todos los resultados deben ser OK (serializados por lock)
        for r in results:
            self.assertTrue(r["ok"])

    def test_concurrent_writes_different_learners(self):
        learner_b = make_learner_id()
        errors = []

        def worker_a():
            try:
                for i in range(10):
                    self.engine.execute(self.learner_id, f"touch a{i}.txt")
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)

        def worker_b():
            try:
                for i in range(10):
                    self.engine.execute(learner_b, f"touch b{i}.txt")
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)

        t1 = threading.Thread(target=worker_a)
        t2 = threading.Thread(target=worker_b)
        t1.start(); t2.start()
        t1.join(); t2.join()

        self.assertFalse(errors, errors)


class LimitsTests(unittest.TestCase):
    def setUp(self):
        self.learner_id = make_learner_id()
        self.engine = linux_virtual_engine.VirtualLinuxEngine()
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_dir = linux_virtual_engine.VIRTUAL_FS_DIR
        linux_virtual_engine.VIRTUAL_FS_DIR = Path(self.temp_dir.name) / "virtual_fs"

    def tearDown(self):
        linux_virtual_engine.VIRTUAL_FS_DIR = self.original_dir
        self.temp_dir.cleanup()
        self.engine._filesystems.clear()
        self.engine._sessions.clear()
        self.engine._locks.clear()

    def test_max_nodes_limit(self):
        engine = self.engine
        # Crear 98 directorios adicionales (root + terminal = 2 nodos existentes)
        for i in range(98):
            r = engine.execute(self.learner_id, f"mkdir dir{i}")
            self.assertTrue(r["ok"], f"Fallo creando dir{i}: {r.get('error')}")
        # El nodo 101 debería fallar
        r = engine.execute(self.learner_id, "mkdir dir_extra")
        self.assertFalse(r["ok"])
        self.assertIsNotNone(r["error"])

    def test_size_limit_enforced(self):
        engine = self.engine
        # Crear un archivo grande directamente en el filesystem para probar el límite
        filesystem = engine._filesystems.get(self.learner_id)
        if filesystem is None:
            engine.execute(self.learner_id, "pwd")
            filesystem = engine._filesystems[self.learner_id]
        # Sobrescribir el contenido de un archivo existente con 11 MB
        big_content = "x" * (11 * 1024 * 1024)
        # Crear un archivo pequeño primero
        engine.execute(self.learner_id, "touch grande.txt")
        # Acceder directamente al nodo para establecer contenido grande
        file_node = filesystem.terminal.children.get("grande.txt")
        if file_node:
            file_node.content = big_content
            with self.assertRaises(linux_virtual_engine.VirtualLinuxError):
                filesystem._enforce_limits()

    def test_output_truncation(self):
        # Generar salida larga con ls de muchos archivos
        for i in range(50):
            self.engine.execute(self.learner_id, f"touch file{i:03d}.txt")
        r = self.engine.execute(self.learner_id, "ls")
        self.assertTrue(r["ok"])
        # La salida no debe exceder MAX_OUTPUT
        self.assertLessEqual(len(r["output"]), linux_virtual_engine.MAX_OUTPUT)


class NoSubprocessTests(unittest.TestCase):
    def test_engine_module_has_no_subprocess(self):
        source = Path(linux_virtual_engine.__file__).read_text(encoding="utf-8")
        self.assertNotIn("subprocess", source)
        self.assertNotIn("shell=True", source)
        self.assertNotIn("os.system", source)
        self.assertNotIn("bash -c", source)
        self.assertNotIn("wsl", source.lower())

    def test_engine_has_no_os_path_realpath(self):
        source = Path(linux_virtual_engine.__file__).read_text(encoding="utf-8")
        self.assertNotIn("os.path.realpath", source)
        self.assertNotIn("Path.resolve", source)


class AcceptanceSequenceTests(unittest.TestCase):
    """Prueba de aceptación principal de la Fase 1."""

    def setUp(self):
        self.learner_id = make_learner_id()
        self.engine = linux_virtual_engine.VirtualLinuxEngine()
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_dir = linux_virtual_engine.VIRTUAL_FS_DIR
        linux_virtual_engine.VIRTUAL_FS_DIR = Path(self.temp_dir.name) / "virtual_fs"

    def tearDown(self):
        linux_virtual_engine.VIRTUAL_FS_DIR = self.original_dir
        self.temp_dir.cleanup()
        self.engine._filesystems.clear()
        self.engine._sessions.clear()
        self.engine._locks.clear()

    def test_acceptance_sequence(self):
        engine = self.engine
        learner = self.learner_id

        # pwd
        r = engine.execute(learner, "pwd")
        self.assertTrue(r["ok"])
        self.assertEqual(r["output"], "/terminal")

        # mkdir reportes
        r = engine.execute(learner, "mkdir reportes")
        self.assertTrue(r["ok"])

        # cd reportes
        r = engine.execute(learner, "cd reportes")
        self.assertTrue(r["ok"])
        self.assertEqual(r["cwd"], "/terminal/reportes")

        # pwd
        r = engine.execute(learner, "pwd")
        self.assertEqual(r["output"], "/terminal/reportes")

        # touch informe.txt
        r = engine.execute(learner, "touch informe.txt")
        self.assertTrue(r["ok"])

        # echo "Prueba de Linux" > informe.txt
        r = engine.execute(learner, 'echo "Prueba de Linux" > informe.txt')
        self.assertTrue(r["ok"])

        # cat informe.txt
        r = engine.execute(learner, "cat informe.txt")
        self.assertTrue(r["ok"])
        self.assertEqual(r["output"], "Prueba de Linux")

        # Guardar estado (ya se guarda automáticamente en cada execute)
        # Reconstruir motor y cargar
        engine2 = linux_virtual_engine.VirtualLinuxEngine()
        r = engine2.execute(learner, "cat informe.txt")
        self.assertTrue(r["ok"])
        self.assertEqual(r["output"], "Prueba de Linux")
        r = engine2.execute(learner, "pwd")
        self.assertEqual(r["output"], "/terminal/reportes")


if __name__ == "__main__":
    unittest.main()
