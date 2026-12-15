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

    def test_backup_created_on_second_write(self):
        path = self.engine._learner_path(self.learner_id)
        bak_path = path.with_suffix(path.suffix + ".bak")
        self.engine.execute(self.learner_id, "touch archivo.txt")
        self.assertFalse(bak_path.exists())
        self.engine.execute(self.learner_id, "touch otro.txt")
        self.assertTrue(bak_path.exists())

    def test_recovery_from_corrupt_main_with_valid_backup(self):
        path = self.engine._learner_path(self.learner_id)
        bak_path = path.with_suffix(path.suffix + ".bak")
        self.engine.execute(self.learner_id, "mkdir reportes")
        self.engine.execute(self.learner_id, 'echo "contenido" > informe.txt')
        # La tercera escritura deja el backup con informe.txt ya presente.
        self.engine.execute(self.learner_id, "touch extra.txt")
        self.assertTrue(bak_path.exists())
        backup_data = json.loads(bak_path.read_text(encoding="utf-8"))
        self.assertEqual(backup_data["schema_version"], linux_virtual_engine.SCHEMA_VERSION)

        path.write_text("{corrupt json", encoding="utf-8")
        engine2 = linux_virtual_engine.VirtualLinuxEngine()
        result = engine2.execute(self.learner_id, "cat informe.txt")
        self.assertTrue(result["ok"])
        self.assertEqual(result["output"], "contenido")

        restored = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(restored["schema_version"], linux_virtual_engine.SCHEMA_VERSION)
        self.assertEqual(restored["learner_id"], self.learner_id)
        self.assertEqual(restored["history"][-1], "cat informe.txt")

    def test_recovery_from_missing_main_with_valid_backup(self):
        path = self.engine._learner_path(self.learner_id)
        self.engine.execute(self.learner_id, "touch archivo.txt")
        self.engine.execute(self.learner_id, "touch otro.txt")
        path.unlink()
        engine2 = linux_virtual_engine.VirtualLinuxEngine()
        result = engine2.execute(self.learner_id, "pwd")
        self.assertTrue(result["ok"])
        self.assertTrue(path.exists())

    def test_corrupt_main_and_corrupt_backup_raises(self):
        path = self.engine._learner_path(self.learner_id)
        bak_path = path.with_suffix(path.suffix + ".bak")
        self.engine.execute(self.learner_id, "touch archivo.txt")
        self.engine.execute(self.learner_id, "touch otro.txt")
        path.write_text("{corrupt main", encoding="utf-8")
        bak_path.write_text("{corrupt backup", encoding="utf-8")
        engine2 = linux_virtual_engine.VirtualLinuxEngine()
        with self.assertRaises(linux_virtual_engine.VirtualLinuxError):
            engine2.execute(self.learner_id, "pwd")

    def test_corrupt_main_without_backup_raises(self):
        path = self.engine._learner_path(self.learner_id)
        # Primera escritura: no genera backup.
        self.engine.execute(self.learner_id, "touch archivo.txt")
        self.assertFalse(path.with_suffix(path.suffix + ".bak").exists())
        path.write_text("{corrupt json", encoding="utf-8")
        engine2 = linux_virtual_engine.VirtualLinuxEngine()
        with self.assertRaises(linux_virtual_engine.VirtualLinuxError):
            engine2.execute(self.learner_id, "pwd")

    def test_load_missing_state_does_not_create_files(self):
        learner = make_learner_id()
        self.assertIsNone(self.engine.load_state(learner))
        self.assertFalse((linux_virtual_engine.VIRTUAL_FS_DIR / f"{learner}.json").exists())
        self.assertFalse((linux_virtual_engine.VIRTUAL_FS_DIR / f"{learner}.json.bak").exists())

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


class HardeningLimitsTests(unittest.TestCase):
    def setUp(self):
        self.learner_id = make_learner_id()
        self.engine = linux_virtual_engine.VirtualLinuxEngine()
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_dir = linux_virtual_engine.VIRTUAL_FS_DIR
        linux_virtual_engine.VIRTUAL_FS_DIR = Path(self.temp_dir.name) / "virtual_fs"

    def tearDown(self):
        linux_virtual_engine.VIRTUAL_FS_DIR = self.original_dir
        self.temp_dir.cleanup()
        self.engine.clear()

    def test_max_depth_enforced_on_mkdir(self):
        path = ""
        for depth in range(1, 10):
            path = f"{path}/d{depth}" if path else f"d{depth}"
            result = self.engine.execute(self.learner_id, f"mkdir -p {path}")
            self.assertTrue(result["ok"], f"Fallo en profundidad {depth}: {result.get('error')}")
        result = self.engine.execute(self.learner_id, f"mkdir -p {path}/d10")
        self.assertFalse(result["ok"])
        self.assertIsNotNone(result["error"])
        self.assertIn("profundidad", result["error"])

    def test_max_depth_enforced_on_touch(self):
        path = ""
        for depth in range(1, 10):
            path = f"{path}/d{depth}" if path else f"d{depth}"
            self.engine.execute(self.learner_id, f"mkdir -p {path}")
        result = self.engine.execute(self.learner_id, f"touch {path}/d10.txt")
        self.assertFalse(result["ok"])
        self.assertIsNotNone(result["error"])

    def test_file_size_limit_enforced(self):
        filesystem = linux_virtual_engine.VirtualFilesystem(self.learner_id)
        with self.assertRaises(linux_virtual_engine.VirtualLinuxError):
            self.engine._create_file_at(
                filesystem, "grande.txt", "x" * (linux_virtual_engine.MAX_FILE_BYTES + 1)
            )
        mutated = self.engine._create_file_at(
            filesystem, "exacto.txt", "x" * linux_virtual_engine.MAX_FILE_BYTES
        )
        self.assertTrue(mutated)

    def test_load_rejects_oversized_file(self):
        data = {
            "learner_id": self.learner_id,
            "filesystem": {
                "name": "",
                "type": "directory",
                "children": {
                    "terminal": {
                        "name": "terminal",
                        "type": "directory",
                        "children": {
                            "big.txt": {
                                "name": "big.txt",
                                "type": "file",
                                "content": "x" * (linux_virtual_engine.MAX_FILE_BYTES + 1),
                            }
                        },
                    }
                },
            },
            "cwd": "/terminal",
        }
        with self.assertRaises(linux_virtual_engine.VirtualLinuxError):
            linux_virtual_engine.VirtualFilesystem.from_dict(data)

    def test_load_rejects_excessive_depth(self):
        node = {"name": "d9", "type": "directory", "children": {}}
        for depth in range(8, -1, -1):
            node = {"name": f"d{depth}", "type": "directory", "children": {f"d{depth + 1}": node}}
        data = {
            "learner_id": self.learner_id,
            "filesystem": {
                "name": "",
                "type": "directory",
                "children": {"terminal": {"name": "terminal", "type": "directory", "children": {"x": node}}},
            },
            "cwd": "/terminal",
        }
        with self.assertRaises(linux_virtual_engine.VirtualLinuxError):
            linux_virtual_engine.VirtualFilesystem.from_dict(data)

    def test_load_rejects_invalid_node_type(self):
        data = {
            "learner_id": self.learner_id,
            "filesystem": {
                "name": "",
                "type": "directory",
                "children": {"terminal": {"name": "terminal", "type": "link", "children": {}}},
            },
            "cwd": "/terminal",
        }
        with self.assertRaises(linux_virtual_engine.VirtualLinuxError):
            linux_virtual_engine.VirtualFilesystem.from_dict(data)

    def test_load_rejects_invalid_names(self):
        for bad_name in ("", ".", "..", "a/b", "a\x00b", "x" * 300):
            data = {
                "learner_id": self.learner_id,
                "filesystem": {
                    "name": "",
                    "type": "directory",
                    "children": {
                        "terminal": {
                            "name": "terminal",
                            "type": "directory",
                            "children": {bad_name: {"name": bad_name, "type": "file", "content": ""}},
                        }
                    },
                },
                "cwd": "/terminal",
            }
            with self.assertRaises(linux_virtual_engine.VirtualLinuxError):
                linux_virtual_engine.VirtualFilesystem.from_dict(data)

    def test_load_rejects_size_mismatch(self):
        data = {
            "learner_id": self.learner_id,
            "filesystem": {
                "name": "",
                "type": "directory",
                "children": {
                    "terminal": {
                        "name": "terminal",
                        "type": "directory",
                        "children": {"a.txt": {"name": "a.txt", "type": "file", "content": "hola", "size": 99}},
                    }
                },
            },
            "cwd": "/terminal",
        }
        with self.assertRaises(linux_virtual_engine.VirtualLinuxError):
            linux_virtual_engine.VirtualFilesystem.from_dict(data)

    def test_load_rejects_invalid_cwd(self):
        base = {
            "learner_id": self.learner_id,
            "filesystem": {
                "name": "",
                "type": "directory",
                "children": {"terminal": {"name": "terminal", "type": "directory", "children": {}}},
            },
        }
        for bad_cwd in ("/noexiste", "/terminal/../..", 123):
            data = dict(base)
            data["cwd"] = bad_cwd
            with self.assertRaises(linux_virtual_engine.VirtualLinuxError):
                linux_virtual_engine.VirtualFilesystem.from_dict(data)

    def test_load_rejects_missing_terminal(self):
        data = {
            "learner_id": self.learner_id,
            "filesystem": {"name": "", "type": "directory", "children": {}},
            "cwd": "/terminal",
        }
        with self.assertRaises(linux_virtual_engine.VirtualLinuxError):
            linux_virtual_engine.VirtualFilesystem.from_dict(data)


class HardeningPersistenceTests(unittest.TestCase):
    def setUp(self):
        self.learner_id = make_learner_id()
        self.engine = linux_virtual_engine.VirtualLinuxEngine()
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_dir = linux_virtual_engine.VIRTUAL_FS_DIR
        linux_virtual_engine.VIRTUAL_FS_DIR = Path(self.temp_dir.name) / "virtual_fs"

    def tearDown(self):
        linux_virtual_engine.VIRTUAL_FS_DIR = self.original_dir
        self.temp_dir.cleanup()
        self.engine.clear()

    def _write_document(self, owner_id, **overrides):
        filesystem = linux_virtual_engine.VirtualFilesystem(owner_id)
        document = {
            "schema_version": linux_virtual_engine.SCHEMA_VERSION,
            "learner_id": owner_id,
            "filesystem": filesystem.to_dict(),
            "cwd": "/terminal",
            "history": [],
            "created_at": linux_virtual_engine._now_iso(),
            "updated_at": linux_virtual_engine._now_iso(),
        }
        document.update(overrides)
        path = linux_virtual_engine.VIRTUAL_FS_DIR / f"{owner_id}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(document), encoding="utf-8")
        return path

    def test_schema_version_mismatch_rejected(self):
        learner = make_learner_id()
        self._write_document(learner, schema_version=999)
        with self.assertRaises(linux_virtual_engine.VirtualLinuxError):
            self.engine.load_state(learner)

    def test_schema_version_mismatch_blocks_execution(self):
        learner = make_learner_id()
        self._write_document(learner, schema_version=999)
        with self.assertRaises(linux_virtual_engine.VirtualLinuxError):
            self.engine.execute(learner, "pwd")

    def test_learner_id_mismatch_rejected(self):
        learner = make_learner_id()
        self._write_document(learner, learner_id=make_learner_id())
        with self.assertRaises(linux_virtual_engine.VirtualLinuxError):
            self.engine.load_state(learner)

    def test_invalid_learner_id_in_document_rejected(self):
        learner = make_learner_id()
        self._write_document(learner, learner_id="no-es-uuid")
        with self.assertRaises(linux_virtual_engine.VirtualLinuxError):
            self.engine.load_state(learner)

    def test_interrupted_write_keeps_main_valid(self):
        self.engine.execute(self.learner_id, "touch a.txt")
        path = self.engine._learner_path(self.learner_id)
        before = json.loads(path.read_text(encoding="utf-8"))

        real_replace = linux_virtual_engine.os.replace

        def failing_replace(src, dst):
            if str(src).endswith(".tmp"):
                raise OSError("interrupción simulada")
            return real_replace(src, dst)

        with mock.patch.object(linux_virtual_engine.os, "replace", side_effect=failing_replace):
            result = self.engine.execute(self.learner_id, "touch b.txt")

        self.assertFalse(result["ok"])
        self.assertIn("Error de persistencia", result["error"])
        after = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(after["filesystem"], before["filesystem"])
        self.assertEqual(list(path.parent.glob("*.tmp")), [])
        self.assertFalse((linux_virtual_engine.VIRTUAL_FS_DIR / f"{self.learner_id}.json.tmp").exists())

    def test_non_mutating_command_reuses_serialization(self):
        original = linux_virtual_engine.VirtualFilesystem.to_dict
        calls = {"count": 0}

        def counting(self):
            calls["count"] += 1
            return original(self)

        with mock.patch.object(linux_virtual_engine.VirtualFilesystem, "to_dict", counting):
            first = self.engine.execute(self.learner_id, "pwd")
            second = self.engine.execute(self.learner_id, "pwd")

        self.assertTrue(first["ok"])
        self.assertTrue(second["ok"])
        self.assertEqual(calls["count"], 1)

    def test_non_mutating_preserves_cwd_and_history(self):
        self.engine.execute(self.learner_id, "mkdir reportes")
        self.engine.execute(self.learner_id, "cd reportes")
        self.engine.execute(self.learner_id, "pwd")
        self.engine.execute(self.learner_id, "ls")

        data = json.loads(
            (linux_virtual_engine.VIRTUAL_FS_DIR / f"{self.learner_id}.json").read_text(encoding="utf-8")
        )
        self.assertEqual(
            data["history"],
            ["mkdir reportes", "cd reportes", "pwd", "ls"],
        )
        self.assertEqual(data["cwd"], "/terminal/reportes")

        engine2 = linux_virtual_engine.VirtualLinuxEngine()
        result = engine2.execute(self.learner_id, "pwd")
        self.assertTrue(result["ok"])
        self.assertEqual(result["output"], "/terminal/reportes")


class HardeningConcurrencyTests(unittest.TestCase):
    def setUp(self):
        self.learner_id = make_learner_id()
        self.engine = linux_virtual_engine.VirtualLinuxEngine()
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_dir = linux_virtual_engine.VIRTUAL_FS_DIR
        linux_virtual_engine.VIRTUAL_FS_DIR = Path(self.temp_dir.name) / "virtual_fs"

    def tearDown(self):
        linux_virtual_engine.VIRTUAL_FS_DIR = self.original_dir
        self.temp_dir.cleanup()
        self.engine.clear()

    def test_lock_released_after_execution(self):
        self.engine.execute(self.learner_id, "pwd")
        self.assertEqual(self.engine._locks, {})

    def test_concurrent_lock_creation_and_release(self):
        errors = []

        def worker(index):
            try:
                result = self.engine.execute(self.learner_id, f"touch f{index}.txt")
                if not result["ok"]:
                    errors.append(result.get("error"))
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)

        threads = [threading.Thread(target=worker, args=(index,)) for index in range(40)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        self.assertFalse(errors, errors)
        self.assertEqual(self.engine._locks, {})


class HardeningParserTests(unittest.TestCase):
    def setUp(self):
        self.learner_id = make_learner_id()
        self.engine = linux_virtual_engine.VirtualLinuxEngine()
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_dir = linux_virtual_engine.VIRTUAL_FS_DIR
        linux_virtual_engine.VIRTUAL_FS_DIR = Path(self.temp_dir.name) / "virtual_fs"

    def tearDown(self):
        linux_virtual_engine.VIRTUAL_FS_DIR = self.original_dir
        self.temp_dir.cleanup()
        self.engine.clear()

    def test_cd_without_arguments_uses_virtual_home(self):
        self.engine.execute(self.learner_id, "mkdir reportes")
        self.engine.execute(self.learner_id, "cd reportes")
        result = self.engine.execute(self.learner_id, "cd")
        self.assertTrue(result["ok"])
        self.assertEqual(result["cwd"], linux_virtual_engine.VIRTUAL_HOME)
        pwd = self.engine.execute(self.learner_id, "pwd")
        self.assertEqual(pwd["output"], linux_virtual_engine.VIRTUAL_HOME)

    def test_touch_does_not_create_parent_directories(self):
        result = self.engine.execute(self.learner_id, "touch reportes/informe.txt")
        self.assertFalse(result["ok"])
        self.assertIsNotNone(result["error"])
        listing = self.engine.execute(self.learner_id, "ls")
        self.assertEqual(listing["output"], "")

    def test_echo_quoted_redirect_is_literal(self):
        result = self.engine.execute(self.learner_id, 'echo "a > b"')
        self.assertTrue(result["ok"])
        self.assertEqual(result["output"], "a > b")
        result = self.engine.execute(self.learner_id, 'echo ">"')
        self.assertTrue(result["ok"])
        self.assertEqual(result["output"], ">")
        listing = self.engine.execute(self.learner_id, "ls")
        self.assertEqual(listing["output"], "")

    def test_redirect_rejected_outside_echo(self):
        result = self.engine.execute(self.learner_id, "touch a>b")
        self.assertFalse(result["ok"])
        self.assertIsNotNone(result["error"])
        result = self.engine.execute(self.learner_id, "cat > x")
        self.assertFalse(result["ok"])
        self.assertIsNotNone(result["error"])

    def test_double_redirect_rejected(self):
        # Two simultaneous redirections are rejected; a single append (>>)
        # is a supported redirection used by course exercises.
        result = self.engine.execute(self.learner_id, 'echo "a" > x > y')
        self.assertFalse(result["ok"])
        self.assertIsNotNone(result["error"])
        result = self.engine.execute(self.learner_id, 'echo "a" > x')
        self.assertTrue(result["ok"])
        result = self.engine.execute(self.learner_id, 'echo "b" >> x')
        self.assertTrue(result["ok"])
        result = self.engine.execute(self.learner_id, "cat x")
        self.assertTrue(result["ok"])
        self.assertIn("a", result["output"])
        self.assertIn("b", result["output"])

    def test_isolation_between_learners(self):
        other = make_learner_id()
        self.engine.execute(self.learner_id, "mkdir reportes")
        result = self.engine.execute(other, "ls")
        self.assertTrue(result["ok"])
        self.assertEqual(result["output"], "")


class HardeningSharedConcurrencyTests(unittest.TestCase):
    def setUp(self):
        self.learner_id = make_learner_id()
        self.engine_a = linux_virtual_engine.VirtualLinuxEngine()
        self.engine_b = linux_virtual_engine.VirtualLinuxEngine()
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_dir = linux_virtual_engine.VIRTUAL_FS_DIR
        linux_virtual_engine.VIRTUAL_FS_DIR = Path(self.temp_dir.name) / "virtual_fs"

    def tearDown(self):
        linux_virtual_engine.VIRTUAL_FS_DIR = self.original_dir
        self.temp_dir.cleanup()
        self.engine_a.clear()
        self.engine_b.clear()

    def test_two_engines_same_learner_do_not_lose_updates(self):
        errors = []

        def worker(engine, index):
            try:
                result = engine.execute(self.learner_id, f"touch f{index}.txt")
                if not result["ok"]:
                    errors.append(result.get("error"))
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)

        threads = []
        for index in range(10):
            threads.append(threading.Thread(target=worker, args=(self.engine_a, index)))
            threads.append(threading.Thread(target=worker, args=(self.engine_b, index + 10)))
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        self.assertFalse(errors, errors)
        listing = self.engine_a.execute(self.learner_id, "ls")
        names = set(listing["output"].split())
        self.assertEqual(len(names), 20)
        self.assertEqual(linux_virtual_engine._SHARED_LOCKS, {})

    def test_two_learners_are_independent(self):
        other = make_learner_id()
        errors = []

        def worker(engine, learner, prefix):
            try:
                for index in range(5):
                    result = engine.execute(learner, f"touch {prefix}{index}.txt")
                    if not result["ok"]:
                        errors.append(result.get("error"))
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)

        threads = [
            threading.Thread(target=worker, args=(self.engine_a, self.learner_id, "a")),
            threading.Thread(target=worker, args=(self.engine_b, other, "b")),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        self.assertFalse(errors, errors)
        first = set(self.engine_a.execute(self.learner_id, "ls")["output"].split())
        second = set(self.engine_b.execute(other, "ls")["output"].split())
        self.assertEqual(len(first), 5)
        self.assertEqual(len(second), 5)
        self.assertTrue(all(name.startswith("a") for name in first))
        self.assertTrue(all(name.startswith("b") for name in second))

    def test_clear_keeps_in_use_lock(self):
        entry = linux_virtual_engine._acquire_shared_lock(self.learner_id)
        entry.lock.acquire()
        try:
            self.engine_a.clear()
            self.assertIs(linux_virtual_engine._SHARED_LOCKS.get(self.learner_id), entry)
        finally:
            entry.lock.release()
            linux_virtual_engine._release_shared_lock(self.learner_id, entry)
        self.assertEqual(linux_virtual_engine._SHARED_LOCKS, {})

    def test_clear_concurrent_with_execute_keeps_state_consistent(self):
        errors = []
        stop = threading.Event()

        def worker(engine, index):
            try:
                for iteration in range(10):
                    result = engine.execute(self.learner_id, f"touch c{index}_{iteration}.txt")
                    if not result["ok"]:
                        errors.append(result.get("error"))
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)

        def clearer():
            while not stop.is_set():
                self.engine_a.clear()

        threads = [threading.Thread(target=worker, args=(self.engine_a, 0)),
                   threading.Thread(target=worker, args=(self.engine_b, 1))]
        clear_thread = threading.Thread(target=clearer)
        clear_thread.start()
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        stop.set()
        clear_thread.join()

        self.assertFalse(errors, errors)
        listing = self.engine_a.execute(self.learner_id, "ls")
        self.assertEqual(len(set(listing["output"].split())), 20)
        self.assertEqual(linux_virtual_engine._SHARED_LOCKS, {})


class HardeningRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.learner_id = make_learner_id()
        self.engine = linux_virtual_engine.VirtualLinuxEngine()
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_dir = linux_virtual_engine.VIRTUAL_FS_DIR
        linux_virtual_engine.VIRTUAL_FS_DIR = Path(self.temp_dir.name) / "virtual_fs"
        self.path = linux_virtual_engine.VIRTUAL_FS_DIR / f"{self.learner_id}.json"
        self.bak = self.path.with_suffix(self.path.suffix + ".bak")

    def tearDown(self):
        linux_virtual_engine.VIRTUAL_FS_DIR = self.original_dir
        self.temp_dir.cleanup()
        self.engine.clear()

    def _seed(self):
        self.engine.execute(self.learner_id, "touch a.txt")
        self.engine.execute(self.learner_id, "touch b.txt")
        self.assertTrue(self.bak.exists())

    def test_recovery_preserves_backup_for_second_recovery(self):
        self._seed()
        self.path.write_text("{corrupt 1", encoding="utf-8")
        first = linux_virtual_engine.VirtualLinuxEngine()
        result = first.execute(self.learner_id, "cat a.txt")
        self.assertTrue(result["ok"])
        self.assertEqual(result["output"], "")
        # El backup sigue siendo válido y recuperable.
        self.assertEqual(json.loads(self.bak.read_text(encoding="utf-8"))["schema_version"],
                         linux_virtual_engine.SCHEMA_VERSION)
        self.path.write_text("{corrupt 2", encoding="utf-8")
        second = linux_virtual_engine.VirtualLinuxEngine()
        result = second.execute(self.learner_id, "cat a.txt")
        self.assertTrue(result["ok"])
        self.assertEqual(json.loads(self.bak.read_text(encoding="utf-8"))["schema_version"],
                         linux_virtual_engine.SCHEMA_VERSION)

    def test_backup_write_failure_keeps_main_and_previous_backup(self):
        self._seed()
        before_main = json.loads(self.path.read_text(encoding="utf-8"))
        before_bak = json.loads(self.bak.read_text(encoding="utf-8"))
        real_replace = linux_virtual_engine.os.replace

        def failing_replace(src, dst):
            if str(dst).endswith(".bak"):
                raise OSError("fallo al actualizar backup")
            return real_replace(src, dst)

        with mock.patch.object(linux_virtual_engine.os, "replace", side_effect=failing_replace):
            result = self.engine.execute(self.learner_id, "touch c.txt")

        self.assertFalse(result["ok"])
        self.assertIn("Error de persistencia", result["error"])
        self.assertEqual(json.loads(self.path.read_text(encoding="utf-8")), before_main)
        self.assertEqual(json.loads(self.bak.read_text(encoding="utf-8")), before_bak)
        self.assertEqual(list(self.path.parent.glob("*.tmp")), [])

    def test_restore_failure_keeps_backup_valid(self):
        self._seed()
        self.path.write_text("{corrupt main", encoding="utf-8")
        real_write = linux_virtual_engine.VirtualLinuxEngine._atomic_write

        def failing_write(self, path, content, update_backup=True):
            if not update_backup:
                raise OSError("fallo al restaurar")
            return real_write(self, path, content, update_backup)

        with mock.patch.object(linux_virtual_engine.VirtualLinuxEngine, "_atomic_write", failing_write):
            with self.assertRaises(linux_virtual_engine.VirtualLinuxError):
                linux_virtual_engine.VirtualLinuxEngine().load_state(self.learner_id)

        self.assertEqual(json.loads(self.bak.read_text(encoding="utf-8"))["schema_version"],
                         linux_virtual_engine.SCHEMA_VERSION)
        self.assertTrue(self.path.read_text(encoding="utf-8").startswith("{corrupt"))

    def test_second_load_after_recovery_is_stable(self):
        self._seed()
        self.path.write_text("{corrupt", encoding="utf-8")
        engine = linux_virtual_engine.VirtualLinuxEngine()
        first = engine.load_state(self.learner_id)
        second = engine.load_state(self.learner_id)
        self.assertIsNotNone(first)
        self.assertIsNotNone(second)
        self.assertEqual(first[1].to_dict(), second[1].to_dict())

    def test_permission_error_propagates_without_replacing_data(self):
        self._seed()
        before = self.path.read_bytes()
        target = self.path
        real_read = Path.read_text

        def failing_read(path, *args, **kwargs):
            if path == target:
                raise PermissionError("acceso denegado")
            return real_read(path, *args, **kwargs)

        with mock.patch.object(Path, "read_text", failing_read):
            with self.assertRaises(PermissionError):
                linux_virtual_engine.VirtualLinuxEngine().load_state(self.learner_id)

        self.assertEqual(self.path.read_bytes(), before)

    def test_unicode_decode_error_triggers_recovery(self):
        self._seed()
        self.path.write_bytes(b"\xff\xfe\x00")
        result = linux_virtual_engine.VirtualLinuxEngine().execute(self.learner_id, "pwd")
        self.assertTrue(result["ok"])
        json.loads(self.path.read_text(encoding="utf-8"))

    def test_orphan_tmp_is_not_used_as_state(self):
        self._seed()
        before = json.loads(self.path.read_text(encoding="utf-8"))
        orphan = self.path.with_name(self.path.name + ".orphan.tmp")
        orphan.write_text('{"schema_version": 1, "learner_id": "%s"}' % self.learner_id,
                          encoding="utf-8")
        loaded = linux_virtual_engine.VirtualLinuxEngine().load_state(self.learner_id)
        self.assertEqual(loaded[0].to_dict()["filesystem"], before["filesystem"]["filesystem"])
        self.assertTrue(orphan.exists())


class HardeningCacheTests(unittest.TestCase):
    def setUp(self):
        self.learner_id = make_learner_id()
        self.engine_a = linux_virtual_engine.VirtualLinuxEngine()
        self.engine_b = linux_virtual_engine.VirtualLinuxEngine()
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_dir = linux_virtual_engine.VIRTUAL_FS_DIR
        linux_virtual_engine.VIRTUAL_FS_DIR = Path(self.temp_dir.name) / "virtual_fs"

    def tearDown(self):
        linux_virtual_engine.VIRTUAL_FS_DIR = self.original_dir
        self.temp_dir.cleanup()
        self.engine_a.clear()
        self.engine_b.clear()

    def test_external_change_survives_non_mutating_command(self):
        self.engine_a.execute(self.learner_id, "touch base.txt")
        self.engine_b.execute(self.learner_id, "touch externo.txt")
        result = self.engine_a.execute(self.learner_id, "pwd")
        self.assertTrue(result["ok"])
        listing = self.engine_a.execute(self.learner_id, "ls")
        self.assertEqual(set(listing["output"].split()), {"base.txt", "externo.txt"})

    def test_cache_updated_after_recovery(self):
        self.engine_a.execute(self.learner_id, "touch a.txt")
        self.engine_a.execute(self.learner_id, "touch b.txt")
        path = linux_virtual_engine.VIRTUAL_FS_DIR / f"{self.learner_id}.json"
        path.write_text("{corrupt", encoding="utf-8")
        recovered = linux_virtual_engine.VirtualLinuxEngine()
        self.assertTrue(recovered.execute(self.learner_id, "pwd")["ok"])
        # Una operación no mutante no debe revertir la recuperación.
        self.assertTrue(self.engine_a.execute(self.learner_id, "pwd")["ok"])
        listing = self.engine_a.execute(self.learner_id, "ls")
        self.assertIn("a.txt", listing["output"].split())

    def test_failed_save_does_not_update_cache(self):
        self.engine_a.execute(self.learner_id, "touch a.txt")
        real_replace = linux_virtual_engine.os.replace

        def failing_replace(src, dst):
            if str(src).endswith(".tmp") and not str(dst).endswith(".bak"):
                raise OSError("fallo de escritura")
            return real_replace(src, dst)

        with mock.patch.object(linux_virtual_engine.os, "replace", side_effect=failing_replace):
            result = self.engine_a.execute(self.learner_id, "touch b.txt")
        self.assertFalse(result["ok"])

        listing = self.engine_a.execute(self.learner_id, "ls")
        self.assertEqual(set(listing["output"].split()), {"a.txt"})

    def test_cache_is_bounded(self):
        for index in range(linux_virtual_engine.MAX_CACHE_ENTRIES + 5):
            learner = make_learner_id()
            self.engine_a.execute(learner, "touch a.txt")
        self.assertLessEqual(len(self.engine_a._fs_json), linux_virtual_engine.MAX_CACHE_ENTRIES)


class HardeningValidationTests(unittest.TestCase):
    def setUp(self):
        self.learner_id = make_learner_id()
        self.engine = linux_virtual_engine.VirtualLinuxEngine()
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_dir = linux_virtual_engine.VIRTUAL_FS_DIR
        linux_virtual_engine.VIRTUAL_FS_DIR = Path(self.temp_dir.name) / "virtual_fs"

    def tearDown(self):
        linux_virtual_engine.VIRTUAL_FS_DIR = self.original_dir
        self.temp_dir.cleanup()
        self.engine.clear()

    def test_extra_args_after_redirect_rejected(self):
        result = self.engine.execute(self.learner_id, "echo hola > archivo extra")
        self.assertFalse(result["ok"])
        self.assertIn("redirección", result["error"])
        self.assertEqual(self.engine.execute(self.learner_id, "ls")["output"], "")

    def test_total_nodes_mismatch_rejected(self):
        filesystem = linux_virtual_engine.VirtualFilesystem(self.learner_id)
        document = {
            "schema_version": linux_virtual_engine.SCHEMA_VERSION,
            "learner_id": self.learner_id,
            "filesystem": filesystem.to_dict(),
            "cwd": "/terminal",
            "history": [],
            "created_at": linux_virtual_engine._now_iso(),
            "updated_at": linux_virtual_engine._now_iso(),
        }
        document["filesystem"]["total_nodes"] = 999
        path = linux_virtual_engine.VIRTUAL_FS_DIR / f"{self.learner_id}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(document), encoding="utf-8")
        with self.assertRaises(linux_virtual_engine.VirtualLinuxError):
            self.engine.load_state(self.learner_id)

    def test_total_bytes_mismatch_rejected(self):
        filesystem = linux_virtual_engine.VirtualFilesystem(self.learner_id)
        document = {
            "schema_version": linux_virtual_engine.SCHEMA_VERSION,
            "learner_id": self.learner_id,
            "filesystem": filesystem.to_dict(),
            "cwd": "/terminal",
            "history": [],
            "created_at": linux_virtual_engine._now_iso(),
            "updated_at": linux_virtual_engine._now_iso(),
        }
        document["filesystem"]["total_bytes"] = 12345
        path = linux_virtual_engine.VIRTUAL_FS_DIR / f"{self.learner_id}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(document), encoding="utf-8")
        with self.assertRaises(linux_virtual_engine.VirtualLinuxError):
            self.engine.load_state(self.learner_id)

    def test_touch_preserves_existing_content(self):
        self.engine.execute(self.learner_id, 'echo "contenido" > f.txt')
        result = self.engine.execute(self.learner_id, "touch f.txt")
        self.assertTrue(result["ok"])
        self.assertEqual(self.engine.execute(self.learner_id, "cat f.txt")["output"], "contenido")
        self.engine.execute(self.learner_id, "touch vacio.txt")
        self.engine.execute(self.learner_id, "touch vacio.txt")
        self.assertEqual(self.engine.execute(self.learner_id, "cat vacio.txt")["output"], "")

    def test_load_rejects_excessive_node_count(self):
        children = {}
        for index in range(linux_virtual_engine.MAX_NODES + 1):
            name = f"f{index}"
            children[name] = {"name": name, "type": "file", "content": ""}
        document = {
            "learner_id": self.learner_id,
            "filesystem": {
                "name": "",
                "type": "directory",
                "children": {"terminal": {"name": "terminal", "type": "directory", "children": children}},
            },
            "cwd": "/terminal",
        }
        with self.assertRaises(linux_virtual_engine.VirtualLinuxError):
            linux_virtual_engine.VirtualFilesystem.from_dict(document)


class NewCommandsTests(unittest.TestCase):
    def setUp(self):
        self.learner_id = make_learner_id()
        self.engine = linux_virtual_engine.VirtualLinuxEngine()
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_dir = linux_virtual_engine.VIRTUAL_FS_DIR
        linux_virtual_engine.VIRTUAL_FS_DIR = Path(self.temp_dir.name) / "virtual_fs"

    def tearDown(self):
        linux_virtual_engine.VIRTUAL_FS_DIR = self.original_dir
        self.temp_dir.cleanup()
        self.engine.clear()

    def test_grep_basic(self):
        self.engine.execute(self.learner_id, 'echo "ERROR: fallo" > log.txt')
        self.engine.execute(self.learner_id, 'echo "todo bien" >> log.txt')
        r = self.engine.execute(self.learner_id, "grep ERROR log.txt")
        self.assertTrue(r["ok"])
        self.assertIn("ERROR: fallo", r["output"])

    def test_grep_with_line_number(self):
        self.engine.execute(self.learner_id, 'echo "primera" > log.txt')
        self.engine.execute(self.learner_id, 'echo "segunda ERROR" >> log.txt')
        r = self.engine.execute(self.learner_id, "grep -n ERROR log.txt")
        self.assertTrue(r["ok"])
        self.assertIn("2:", r["output"])

    def test_grep_case_insensitive(self):
        self.engine.execute(self.learner_id, 'echo "Error" > log.txt')
        r = self.engine.execute(self.learner_id, 'grep -i error log.txt')
        self.assertTrue(r["ok"])
        self.assertIn("Error", r["output"])

    def test_grep_invert(self):
        self.engine.execute(self.learner_id, 'echo "a" > log.txt')
        self.engine.execute(self.learner_id, 'echo "b" >> log.txt')
        r = self.engine.execute(self.learner_id, 'grep -v a log.txt')
        self.assertTrue(r["ok"])
        self.assertIn("b", r["output"])
        self.assertNotIn("a", r["output"])

    def test_grep_file_not_found(self):
        r = self.engine.execute(self.learner_id, "grep x noexiste.txt")
        self.assertFalse(r["ok"])
        self.assertIsNotNone(r["error"])

    def test_find_basic(self):
        self.engine.execute(self.learner_id, "mkdir reportes")
        self.engine.execute(self.learner_id, "touch informe.txt")
        self.engine.execute(self.learner_id, "cd reportes")
        self.engine.execute(self.learner_id, "touch interno.txt")
        self.engine.execute(self.learner_id, "cd ..")
        r = self.engine.execute(self.learner_id, "find /terminal")
        self.assertTrue(r["ok"])
        self.assertIn("reportes", r["output"])
        self.assertIn("informe.txt", r["output"])

    def test_find_maxdepth(self):
        self.engine.execute(self.learner_id, "mkdir -p a/b/c")
        r = self.engine.execute(self.learner_id, "find -maxdepth 1 /terminal")
        self.assertTrue(r["ok"])
        self.assertNotIn("c", r["output"])

    def test_find_type_file(self):
        self.engine.execute(self.learner_id, "mkdir dir1")
        self.engine.execute(self.learner_id, "touch f1.txt")
        r = self.engine.execute(self.learner_id, 'find -type f /terminal')
        self.assertTrue(r["ok"])
        self.assertIn("f1.txt", r["output"])
        self.assertNotIn("dir1", r["output"])

    def test_find_type_dir(self):
        self.engine.execute(self.learner_id, "mkdir dir1")
        self.engine.execute(self.learner_id, "touch f1.txt")
        r = self.engine.execute(self.learner_id, 'find -type d /terminal')
        self.assertTrue(r["ok"])
        self.assertIn("dir1", r["output"])

    def test_head_basic(self):
        self.engine.execute(self.learner_id, 'echo "linea1" > f.txt')
        self.engine.execute(self.learner_id, 'echo "linea2" >> f.txt')
        self.engine.execute(self.learner_id, 'echo "linea3" >> f.txt')
        r = self.engine.execute(self.learner_id, "head -n 2 f.txt")
        self.assertTrue(r["ok"])
        lines = r["output"].splitlines()
        self.assertEqual(len(lines), 2)

    def test_tail_basic(self):
        self.engine.execute(self.learner_id, 'echo "linea1" > f.txt')
        self.engine.execute(self.learner_id, 'echo "linea2" >> f.txt')
        self.engine.execute(self.learner_id, 'echo "linea3" >> f.txt')
        r = self.engine.execute(self.learner_id, "tail -n 2 f.txt")
        self.assertTrue(r["ok"])
        lines = r["output"].splitlines()
        self.assertEqual(len(lines), 2)
        self.assertIn("linea3", lines[-1])

    def test_wc_basic(self):
        self.engine.execute(self.learner_id, 'echo "hola mundo" > f.txt')
        r = self.engine.execute(self.learner_id, "wc -l f.txt")
        self.assertTrue(r["ok"])
        self.assertIn("1", r["output"])

    def test_wc_default(self):
        self.engine.execute(self.learner_id, 'echo "hola mundo" > f.txt')
        r = self.engine.execute(self.learner_id, "wc f.txt")
        self.assertTrue(r["ok"])
        self.assertIn("f.txt", r["output"])

    def test_wc_combined_options(self):
        # Regression: option parsing must advance to the file operand
        # instead of looping forever on the first option.
        self.engine.execute(self.learner_id, 'echo "hola mundo" > f.txt')
        r = self.engine.execute(self.learner_id, "wc -l -w f.txt")
        self.assertTrue(r["ok"])
        self.assertIn("1", r["output"])
        self.assertIn("2", r["output"])

    def test_date_returns_iso(self):
        r = self.engine.execute(self.learner_id, "date")
        self.assertTrue(r["ok"])
        self.assertIn("T", r["output"])

    def test_id_returns_uid(self):
        r = self.engine.execute(self.learner_id, "id")
        self.assertTrue(r["ok"])
        self.assertIn("uid=1000", r["output"])

    def test_uname_returns_linux(self):
        r = self.engine.execute(self.learner_id, "uname")
        self.assertTrue(r["ok"])
        self.assertIn("Linux", r["output"])

    def test_stat_basic(self):
        self.engine.execute(self.learner_id, "touch f.txt")
        r = self.engine.execute(self.learner_id, "stat f.txt")
        self.assertTrue(r["ok"])
        self.assertIn("Archivo:", r["output"])
        self.assertIn("Tamaño:", r["output"])

    def test_stat_directory(self):
        self.engine.execute(self.learner_id, "mkdir dir1")
        r = self.engine.execute(self.learner_id, "stat dir1")
        self.assertTrue(r["ok"])
        self.assertIn("directorio", r["output"])

    def test_df_returns_table(self):
        r = self.engine.execute(self.learner_id, "df")
        self.assertTrue(r["ok"])
        self.assertIn("Sistema de archivos", r["output"])
        self.assertIn("virtual", r["output"])

    def test_du_returns_size(self):
        self.engine.execute(self.learner_id, "touch f.txt")
        r = self.engine.execute(self.learner_id, "du f.txt")
        self.assertTrue(r["ok"])
        self.assertIn("f.txt", r["output"])

    def test_du_directory(self):
        self.engine.execute(self.learner_id, "mkdir dir1")
        self.engine.execute(self.learner_id, "touch dir1/f.txt")
        r = self.engine.execute(self.learner_id, "du dir1")
        self.assertTrue(r["ok"])
        self.assertIn("dir1", r["output"])

    def test_new_command_unknown_option_rejected(self):
        r = self.engine.execute(self.learner_id, "grep --bad log.txt")
        self.assertFalse(r["ok"])
        self.assertIsNotNone(r["error"])

    def test_grep_no_pattern_rejected(self):
        r = self.engine.execute(self.learner_id, "grep")
        self.assertFalse(r["ok"])
        self.assertIsNotNone(r["error"])

    def test_find_nonexistent_rejected(self):
        r = self.engine.execute(self.learner_id, "find /noexiste")
        self.assertFalse(r["ok"])
        self.assertIsNotNone(r["error"])


if __name__ == "__main__":
    unittest.main()
