import sys
import tempfile
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import mock


WEB_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WEB_DIR))

import learning_service
import linux_runtime
import linux_virtual_adapter
import linux_virtual_engine
import progress_store


class LearningServiceTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.study_routes_test_mode = mock.patch.object(
            learning_service,
            "_study_routes_test_mode",
            return_value=False,
        )
        self.study_routes_test_mode.start()
        self.original_database = progress_store.DATABASE
        progress_store.DATABASE = Path(self.temp_dir.name) / "progress.sqlite3"
        progress_store.initialize()
        self.original_fs_dir = linux_virtual_engine.VIRTUAL_FS_DIR
        linux_virtual_engine.VIRTUAL_FS_DIR = Path(self.temp_dir.name) / "virtual_fs"
        learning_service.validate_catalog()
        self.learner_id = str(uuid.uuid4())

    def tearDown(self):
        self.study_routes_test_mode.stop()
        progress_store.DATABASE = self.original_database
        linux_virtual_engine.VIRTUAL_FS_DIR = self.original_fs_dir
        self.temp_dir.cleanup()

    def course_module(self, course_id):
        course = next(
            item for item in learning_service.content()["courses"]
            if item["id"] == course_id
        )
        return course, course["modules"][0]

    def test_intermediate_log_correlation_module_structure(self):
        course = next(
            item
            for item in learning_service.content("intermediate")["courses"]
            if item["id"] == "production-support"
        )
        module = next(
            item
            for item in course["modules"]
            if item["id"] == "support-log-correlation"
        )
        self.assertTrue(module["objective"])
        self.assertGreaterEqual(len(module["explanation"]), 4)
        self.assertIn("worked_example", module)
        self.assertEqual(module["guided_practice"]["type"], "choice")
        self.assertEqual(module["independent_practice"]["type"], "incident_report")
        self.assertEqual(len(module["assessment"]["questions"]), 5)
        self.assertEqual(
            set(module["assessment"]["review_topics"]),
            {question["id"] for question in module["assessment"]["questions"]},
        )

    @staticmethod
    def assessment_answers(module, incorrect_questions=()):
        answers = {
            question["id"]: question["correct_option"]
            for question in module["assessment"]["questions"]
        }
        for question_id in incorrect_questions:
            answers[question_id] = "__incorrect__"
        return answers

    def submit_correct_exercise(self, learner_id, course, module, exercise):
        if exercise["type"] == "linux_terminal":
            return
        payload = {
            "learner_id": learner_id,
            "course_id": course["id"],
            "module_id": module["id"],
            "exercise_id": exercise["id"],
        }
        if exercise["type"] == "choice":
            payload["answer"] = exercise["correct_option"]
        elif exercise["type"] == "sql_query":
            payload["query"] = exercise["example_query"]
        elif exercise["type"] == "python_result":
            output = learning_service._python_processor(
                exercise["processor"],
                learning_service.COURSE_DATA / "basic_operations.csv",
            )
            field = exercise["answer_field"]
            payload["answer"] = str(
                output["counts"][field] if field == "ERROR" else output[field]
            )
        elif exercise["type"] == "python_code":
            payload["code"] = exercise.get("example_code", "")
        elif exercise["type"] == "incident_report":
            payload["answer"] = {
                **exercise["accepted_answer"],
                "summary": "Evidencia observada: "
                + " y ".join(exercise["required_terms"])
                + "; causa no confirmada, solicitar revisión autorizada.",
            }
        result = learning_service.submit_exercise(payload)
        self.assertTrue(result["passed"], result["feedback"])
        return result

    def complete_course(self, learner_id, course_id):
        course = next(
            item for item in learning_service.content()["courses"]
            if item["id"] == course_id
        )
        available = {
            "available": True,
            "distribution": "Ubuntu-24.04",
            "wsl_version": 2,
            "kernel": "test-kernel",
            "home": "/home/juan",
        }
        learning_service.start_course(learner_id, course_id)
        for module in course["modules"]:
            is_terminal_module = any(
                module[key]["type"] == "linux_terminal"
                for key in ("guided_practice", "independent_practice")
            )
            if is_terminal_module:
                # La terminal educativa usa el motor virtual: se crea el estado
                # real que la validación comprueba, sin WSL ni subprocess.
                linux_virtual_adapter.execute_command(learner_id, "mkdir reportes")
                linux_virtual_adapter.execute_command(learner_id, "cd reportes")
                linux_virtual_adapter.execute_command(learner_id, "touch informe.txt")
                linux_virtual_adapter.execute_command(learner_id, "echo evidencia > informe.txt")
                for key in ("guided_practice", "independent_practice"):
                    learning_service.validate_terminal_exercise({
                        "learner_id": learner_id,
                        "course_id": course_id,
                        "module_id": module["id"],
                        "exercise_id": module[key]["id"],
                    })
                result = learning_service.submit_assessment({
                    "learner_id": learner_id,
                    "course_id": course_id,
                    "module_id": module["id"],
                    "assessment_id": module["assessment"]["id"],
                    "answers": self.assessment_answers(module),
                })
                self.assertTrue(result["passed"])
                continue
            for key in ("guided_practice", "independent_practice"):
                self.submit_correct_exercise(learner_id, course, module, module[key])
            result = learning_service.submit_assessment({
                "learner_id": learner_id,
                "course_id": course_id,
                "module_id": module["id"],
                "assessment_id": module["assessment"]["id"],
                "answers": self.assessment_answers(module),
            })
            self.assertTrue(result["passed"])
        return progress_store.get_progress(learner_id)

    def complete_project_prerequisites(self):
        for course_id in ("networking", "sql", "aws", "python", "production-support"):
            self.complete_course(self.learner_id, course_id)

    def wrong_exercise_payload(self, learner_id, course, module, exercise):
        payload = {
            "learner_id": learner_id,
            "course_id": course["id"],
            "module_id": module["id"],
            "exercise_id": exercise["id"],
        }
        if exercise["type"] == "choice":
            payload["answer"] = next(
                option["id"]
                for option in exercise["options"]
                if option["id"] != exercise["correct_option"]
            )
        elif exercise["type"] == "sql_query":
            payload["query"] = (
                "SELECT id_operacion FROM operations "
                "WHERE estado = 'OK' ORDER BY id_operacion"
            )
        elif exercise["type"] == "python_result":
            payload["answer"] = "0"
        elif exercise["type"] == "incident_report":
            answer = dict(exercise["accepted_answer"])
            field = next(iter(answer))
            field_spec = next(item for item in exercise["fields"] if item["id"] == field)
            answer[field] = next(
                option["id"]
                for option in field_spec["options"]
                if option["id"] != answer[field]
            )
            answer["summary"] = "Evidencia observada: " + " y ".join(exercise["required_terms"])
            payload["answer"] = answer
        return payload

    @staticmethod
    def valid_project_answers():
        return {
            "error_ids": ["PX-510", "PX-513"],
            "pending_ids": ["PX-511"],
            "sql_query": (
                "SELECT estado, COUNT(*) AS cantidad, ROUND(SUM(importe), 2) "
                "AS importe_total FROM operations GROUP BY estado ORDER BY estado;"
            ),
            "python_error_amount": "425.00",
            "network_answer": "dns",
            "aws_answer": "cloudwatch",
            "report": {
                "primary_id": "PX-510",
                "cause_status": "unknown",
                "next_step": "correlate-provider",
                "impact_statement": "observed-only",
                "summary": (
                    "Se observan errores asociados a PX-510; falta "
                    "correlacionar el proveedor."
                ),
            },
        }

    def test_sql_retries_and_practices_gate_competency_award(self):
        course, first_module = self.course_module("sql")
        learning_service.start_course(self.learner_id, course["id"])

        # Try assessment without practices → should fail
        module = first_module
        with self.assertRaises(progress_store.LearningAccessError):
            learning_service.submit_assessment({
                "learner_id": self.learner_id,
                "course_id": course["id"],
                "module_id": module["id"],
                "assessment_id": module["assessment"]["id"],
                "answers": self.assessment_answers(module),
            })

        # Complete ALL modules sequentially (practices + assessments)
        for module in course["modules"]:
            for key in ("guided_practice", "independent_practice"):
                exercise = module[key]
                self.submit_correct_exercise(self.learner_id, course, module, exercise)
            result = learning_service.submit_assessment({
                "learner_id": self.learner_id,
                "course_id": course["id"],
                "module_id": module["id"],
                "assessment_id": module["assessment"]["id"],
                "answers": self.assessment_answers(module),
            })
            self.assertTrue(result["passed"])

        # Now re-test the last module with different answer combinations
        module = course["modules"][-1]
        questions = module["assessment"]["questions"]

        # Submit with 2 wrong answers → score 60%, not passed
        failed = learning_service.submit_assessment({
            "learner_id": self.learner_id,
            "course_id": course["id"],
            "module_id": module["id"],
            "assessment_id": module["assessment"]["id"],
            "answers": self.assessment_answers(module, [questions[0]["id"], questions[1]["id"]]),
        })
        self.assertEqual(failed["score_percent"], 60)
        self.assertFalse(failed["passed"])
        self.assertTrue(failed["review_recommendations"])
        self.assertEqual(
            failed["review_recommendations"],
            [module["assessment"]["review_topics"][question["id"]] for question in questions[:2]],
        )

        # Submit with only last question wrong → score 80%, passed=True, competency_eligible=True
        passed_with_practice = learning_service.submit_assessment({
            "learner_id": self.learner_id,
            "course_id": course["id"],
            "module_id": module["id"],
            "assessment_id": module["assessment"]["id"],
            "answers": self.assessment_answers(module, [questions[-1]["id"]]),
        })
        self.assertEqual(passed_with_practice["score_percent"], 80)
        self.assertTrue(passed_with_practice["passed"])
        self.assertTrue(passed_with_practice["competency_eligible"])

        # Full completion
        completed = learning_service.submit_assessment({
            "learner_id": self.learner_id,
            "course_id": course["id"],
            "module_id": module["id"],
            "assessment_id": module["assessment"]["id"],
            "answers": self.assessment_answers(module),
        })
        self.assertTrue(completed["competency_eligible"])
        self.assertEqual(
            completed["progress"]["competencies"][0]["competency_id"],
            course["competency_id"],
        )

    def test_answer_keys_are_hidden_and_sql_rejects_non_select(self):
        public_course = learning_service.get_course("sql")
        self.assertEqual(public_course["minimum_score_percent"], 80)
        serialized = str(public_course)
        for key in ("correct_option", "feedback_by_option", "validator", "accepted_answer", "review_topics"):
            self.assertNotIn(key, serialized)
        aws_course = learning_service.get_course("aws")
        self.assertEqual(len(aws_course["modules"]), 9)
        aws_serialized = str(aws_course)
        for key in ("correct_option", "feedback_by_option", "validator", "accepted_answer", "required_terms", "review_topics"):
            self.assertNotIn(key, aws_serialized)
        self.assertEqual(
            len(aws_course["modules"][-1]["assessment"]["questions"]),
            5,
        )

        course, module = self.course_module("sql")
        learning_service.start_course(self.learner_id, course["id"])
        result = learning_service.submit_exercise({
            "learner_id": self.learner_id,
            "course_id": course["id"],
            "module_id": module["id"],
            "exercise_id": module["guided_practice"]["id"],
            "query": "DROP TABLE operations",
        })
        self.assertFalse(result["passed"])
        self.assertIn("SELECT", result["feedback"])

    def test_study_routes_test_mode_bypasses_intermediate_prerequisites(self):
        with mock.patch.object(
            learning_service,
            "_study_routes_test_mode",
            return_value=True,
        ):
            progress = learning_service.start_course(
                self.learner_id,
                "sql",
                level_id="intermediate",
            )
        self.assertTrue(any(
            item["course_id"] == "sql"
            for item in progress["courses"]
        ))

    def test_public_catalog_reflects_linux_runtime_and_all_basic_modules(self):
        unavailable = {
            "available": False,
            "reason": "Ubuntu no está inicializado.",
        }
        with mock.patch.object(learning_service.linux_runtime, "status", return_value=unavailable):
            pending_catalog = learning_service.public_catalog()
        linux = next(item for item in pending_catalog["courses"] if item["id"] == "linux")
        self.assertEqual(linux["contents_by_level"]["basic"]["availability"], "pending_environment")
        self.assertEqual(
            linux["contents_by_level"]["basic"]["module_ids"],
            [module["id"] for module in self.course_module("linux")[0]["modules"]],
        )
        self.assertIn("Ubuntu", linux["contents_by_level"]["basic"]["availability_note"])
        basic_route = next(
            level for level in pending_catalog["routes"][0]["levels"]
            if level["level_id"] == "basic"
        )
        self.assertEqual(basic_route["capstone"]["availability"], "pending_environment")

        available = {
            "available": True,
            "distribution": "Ubuntu",
            "wsl_version": 2,
            "kernel": "test-kernel",
            "home": "/home/test",
        }
        with mock.patch.object(learning_service.linux_runtime, "status", return_value=available):
            ready_catalog = learning_service.public_catalog()
        ready_linux = next(item for item in ready_catalog["courses"] if item["id"] == "linux")
        self.assertEqual(ready_linux["contents_by_level"]["basic"]["availability"], "available")
        self.assertEqual(
            next(level for level in ready_catalog["routes"][0]["levels"] if level["level_id"] == "basic")["capstone"]["availability"],
            "available",
        )

    def test_available_basic_courses_support_a_complete_learning_flow(self):
        course_ids = ("sql", "aws", "production-support", "networking", "python")
        for course_id in course_ids:
            progress = self.complete_course(self.learner_id, course_id)
            course = next(
                item for item in progress["courses"]
                if item["course_id"] == course_id
            )
            self.assertEqual(course["status"], "approved", course_id)
            course_content = next(
                item for item in learning_service.content()["courses"]
                if item["id"] == course_id
            )
            completed_modules = {
                item["module_id"] for item in progress["modules"]
                if item["course_id"] == course_id and item["status"] == "completed"
            }
            self.assertEqual(
                completed_modules,
                {module["id"] for module in course_content["modules"]},
                course_id,
            )
        self.assertEqual(
            {item["competency_id"] for item in progress_store.get_progress(self.learner_id)["competencies"]},
            {
                "sql-basic-queries",
                "aws-basic-concepts",
                "support-basic-triage",
                "networking-basic-concepts",
                "python-basic-programming",
            },
        )

    def test_wrong_practice_feedback_and_retries_are_recorded_for_each_available_course(self):
        for course_id in ("sql", "aws", "networking", "python", "production-support"):
            course, module = self.course_module(course_id)
            exercise = module["independent_practice"]
            if exercise["type"] != "incident_report":
                exercise = module["guided_practice"]
            learning_service.start_course(self.learner_id, course_id)

            failed = learning_service.submit_exercise(
                self.wrong_exercise_payload(self.learner_id, course, module, exercise)
            )
            self.assertFalse(failed["passed"], course_id)
            self.assertTrue(failed["feedback"], course_id)
            self.assertTrue(failed["review_recommendations"], course_id)
            self.assertEqual(failed["attempt_number"], 1, course_id)

            passed = self.submit_correct_exercise(
                self.learner_id,
                course,
                module,
                exercise,
            )
            self.assertEqual(passed["attempt_number"], 2, course_id)
            self.assertEqual(
                len([
                    attempt for attempt in passed["progress"]["attempts"]
                    if attempt["course_id"] == course_id
                    and attempt["activity_id"] == exercise["id"]
                ]),
                2,
                course_id,
            )

    def test_assessment_feedback_and_retry_history_cover_each_available_course(self):
        for course_id in ("sql", "aws", "networking", "python", "production-support"):
            course, module = self.course_module(course_id)
            learning_service.start_course(self.learner_id, course_id)
            for key in ("guided_practice", "independent_practice"):
                self.submit_correct_exercise(
                    self.learner_id,
                    course,
                    module,
                    module[key],
                )

            answers = self.assessment_answers(module)
            for question in module["assessment"]["questions"][:2]:
                answers[question["id"]] = next(
                    option["id"]
                    for option in question["options"]
                    if option["id"] != question["correct_option"]
                )
            payload = {
                "learner_id": self.learner_id,
                "course_id": course_id,
                "module_id": module["id"],
                "assessment_id": module["assessment"]["id"],
            }
            failed = learning_service.submit_assessment({
                **payload,
                "answers": answers,
            })
            self.assertEqual(failed["score_percent"], 60, course_id)
            self.assertFalse(failed["passed"], course_id)
            self.assertEqual(len(failed["review_recommendations"]), 2, course_id)
            self.assertTrue(
                all(item["feedback"] for item in failed["question_results"]),
                course_id,
            )

            passed = learning_service.submit_assessment({
                **payload,
                "answers": self.assessment_answers(module),
            })
            self.assertTrue(passed["passed"], course_id)
            self.assertEqual(passed["attempt_number"], 2, course_id)

    def test_assessment_and_module_order_require_verified_practice(self):
        course = next(
            item for item in learning_service.content()["courses"]
            if item["id"] == "aws"
        )
        first_module, second_module = course["modules"][:2]
        assessment_payload = {
            "learner_id": self.learner_id,
            "course_id": "aws",
            "module_id": first_module["id"],
            "assessment_id": first_module["assessment"]["id"],
            "answers": self.assessment_answers(first_module),
            "score_percent": 100,
            "passed": True,
            "competency_eligible": True,
        }
        with self.assertRaises(progress_store.LearningAccessError):
            learning_service.submit_assessment(assessment_payload)

        learning_service.start_course(self.learner_id, "aws")
        with self.assertRaises(progress_store.LearningAccessError):
            self.submit_correct_exercise(
                self.learner_id,
                course,
                second_module,
                second_module["guided_practice"],
            )
        with self.assertRaises(progress_store.LearningAccessError):
            learning_service.submit_assessment(assessment_payload)
        self.assertFalse(progress_store.get_progress(self.learner_id)["attempts"])

    def test_assessment_score_is_server_computed_and_unknown_questions_are_rejected(self):
        course, first_module = self.course_module("sql")
        learning_service.start_course(self.learner_id, course["id"])

        # Complete ALL modules sequentially (practices + assessments)
        for module in course["modules"]:
            for key in ("guided_practice", "independent_practice"):
                exercise = module[key]
                self.submit_correct_exercise(self.learner_id, course, module, exercise)
            result = learning_service.submit_assessment({
                "learner_id": self.learner_id,
                "course_id": course["id"],
                "module_id": module["id"],
                "assessment_id": module["assessment"]["id"],
                "answers": self.assessment_answers(module),
            })
            self.assertTrue(result["passed"])

        # Now test module[0] assessment scoring
        module = course["modules"][0]
        payload = {
            "learner_id": self.learner_id,
            "course_id": course["id"],
            "module_id": module["id"],
            "assessment_id": module["assessment"]["id"],
            "answers": self.assessment_answers(module),
        }
        with self.assertRaises(ValueError):
            learning_service.submit_assessment({
                **payload,
                "answers": {**payload["answers"], "forged-question": "correct"},
            })

        result = learning_service.submit_assessment({
            **payload,
            "score_percent": 0,
            "passed": False,
            "competency_eligible": False,
        })
        self.assertEqual(result["score_percent"], 100)
        self.assertTrue(result["passed"])
        self.assertTrue(result["competency_eligible"])

    def test_concurrent_retries_keep_unique_attempt_numbers(self):
        course, module = self.course_module("production-support")
        learning_service.start_course(self.learner_id, course["id"])
        exercise = module["guided_practice"]

        def submit():
            return learning_service.submit_exercise({
                "learner_id": self.learner_id,
                "course_id": course["id"],
                "module_id": module["id"],
                "exercise_id": exercise["id"],
                "answer": exercise["correct_option"],
            })["attempt_number"]

        with ThreadPoolExecutor(max_workers=8) as executor:
            numbers = list(executor.map(lambda _: submit(), range(8)))
        self.assertEqual(sorted(numbers), list(range(1, 9)))

    def test_python_processor_uses_the_local_fixture(self):
        course, module = self.course_module("python")
        learning_service.start_course(self.learner_id, course["id"])
        exercise = module["guided_practice"]
        result = learning_service.submit_exercise({
            "learner_id": self.learner_id,
            "course_id": course["id"],
            "module_id": module["id"],
            "exercise_id": exercise["id"],
            "answer": "2",
        })
        self.assertTrue(result["passed"])
        self.assertEqual(result["execution_result"]["counts"]["ERROR"], 2)

    def test_linux_activities_are_blocked_until_ubuntu_is_verified(self):
        course, module = self.course_module("linux")
        unavailable = {
            "available": False,
            "reason": "Ubuntu no está inicializado.",
        }
        with mock.patch.object(learning_service.linux_runtime, "status", return_value=unavailable):
            learning_service.start_course(self.learner_id, course["id"])
            progress = progress_store.get_progress(self.learner_id)
            self.assertEqual(progress["courses"][0]["blocked_reason"], "Ubuntu operativo pendiente.")
            with self.assertRaises(progress_store.LearningAccessError):
                learning_service.submit_exercise({
                    "learner_id": self.learner_id,
                    "course_id": course["id"],
                    "module_id": module["id"],
                    "exercise_id": module["guided_practice"]["id"],
                })
            with self.assertRaises(progress_store.LearningAccessError):
                learning_service.submit_assessment({
                    "learner_id": self.learner_id,
                    "course_id": course["id"],
                    "module_id": module["id"],
                    "assessment_id": module["assessment"]["id"],
                    "answers": self.assessment_answers(module),
                })
        self.assertFalse(progress_store.get_progress(self.learner_id)["attempts"])
        self.assertFalse(progress_store.get_progress(self.learner_id)["competencies"])

    def test_linux_command_api_rejects_browser_supplied_shell_text(self):
        course, module = self.course_module("linux")
        available = {
            "available": True,
            "distribution": "Ubuntu",
            "wsl_version": 2,
            "kernel": "test-kernel",
            "home": "/home/test",
        }
        with (
            mock.patch.object(learning_service.linux_runtime, "status", return_value=available),
            mock.patch.object(learning_service.linux_runtime, "run_exercise") as run_exercise,
        ):
            learning_service.start_course(self.learner_id, course["id"])
            result = learning_service.submit_exercise({
                "learner_id": self.learner_id,
                "course_id": course["id"],
                "module_id": module["id"],
                "exercise_id": module["guided_practice"]["id"],
                "command": "echo browser-command",
            })
        self.assertFalse(result["passed"])
        self.assertIn("No se aceptan comandos", result["feedback"])
        run_exercise.assert_not_called()

    def test_linux_requires_all_real_command_practices_before_competency(self):
        course = next(
            item for item in learning_service.content()["courses"]
            if item["id"] == "linux"
        )
        available = {
            "available": True,
            "distribution": "Ubuntu",
            "wsl_version": 2,
            "kernel": "test-kernel",
            "home": "/home/test",
        }

        def verified_run(_learner_id, exercise_id):
            return {
                "passed": True,
                "exercise_id": exercise_id,
                "commands": ["allowlisted practice"],
                "stdout": f"{exercise_id} real-output\n",
                "stderr": "",
                "runtime": "test-kernel",
            }

        with (
            mock.patch.object(learning_service.linux_runtime, "status", return_value=available),
            mock.patch.object(
                learning_service.linux_runtime,
                "run_exercise",
                side_effect=verified_run,
            ),
        ):
            progress = self.complete_course(self.learner_id, "linux")

        course_progress = next(item for item in progress["courses"] if item["course_id"] == "linux")
        self.assertEqual(course_progress["status"], "approved")
        self.assertIsNone(course_progress["blocked_reason"])
        self.assertEqual(
            len([item for item in progress["modules"] if item["course_id"] == "linux" and item["status"] == "completed"]),
            10,
        )
        self.assertIn(
            "linux-basic-operations",
            {item["competency_id"] for item in progress["competencies"]},
        )
        self.assertEqual(
            len([item for item in progress["attempts"] if item["course_id"] == "linux" and item["activity_type"] == "exercise"]),
            20,
        )


    def test_project_keeps_six_verified_criteria_blocked_by_linux(self):
        self.complete_project_prerequisites()
        unavailable = {
            "available": False,
            "reason": "Ubuntu no está inicializado.",
        }
        with (
            mock.patch.object(learning_service.linux_runtime, "status", return_value=unavailable),
            mock.patch.object(
                learning_service.linux_runtime,
                "run_project_analysis",
                return_value={
                    "passed": False,
                    "error": unavailable["reason"],
                    "error_ids": [],
                    "pending_ids": [],
                    "stdout": "",
                    "stderr": "",
                },
            ),
        ):
            result = learning_service.submit_project({
                "learner_id": self.learner_id,
                "answers": self.valid_project_answers(),
            })
        self.assertEqual(result["score_percent"], 85.71)
        self.assertEqual(result["status"], "blocked_environment")
        self.assertFalse(result["competency_awarded"])
        self.assertEqual(sum(item["passed"] for item in result["criteria"]), 6)
        self.assertTrue(next(item for item in result["criteria"] if item["id"] == "sql")["passed"])
        self.assertTrue(next(item for item in result["criteria"] if item["id"] == "python")["passed"])

    def test_project_requires_linux_course_and_project_log_execution_before_approval(self):
        self.complete_project_prerequisites()
        available = {
            "available": True,
            "distribution": "Ubuntu",
            "wsl_version": 2,
            "kernel": "test-kernel",
            "home": "/home/test",
        }
        project_analysis = {
            "passed": True,
            "error_ids": ["PX-510", "PX-513"],
            "pending_ids": ["PX-511"],
            "stdout": "grep verified PX-510 PX-513 PX-511\n",
            "stderr": "",
            "runtime": "test-kernel",
            "commands": ["grep level=ERROR", "grep level=PENDIENTE"],
        }

        with (
            mock.patch.object(learning_service.linux_runtime, "status", return_value=available),
            mock.patch.object(
                learning_service.linux_runtime,
                "run_project_analysis",
                return_value=project_analysis,
            ),
        ):
            missing_linux = learning_service.submit_project({
                "learner_id": self.learner_id,
                "answers": self.valid_project_answers(),
            })
        self.assertEqual(missing_linux["status"], "blocked_prerequisites")
        self.assertFalse(next(item for item in missing_linux["criteria"] if item["id"] == "linux")["passed"])

        def verified_run(_learner_id, exercise_id):
            return {
                "passed": True,
                "exercise_id": exercise_id,
                "commands": ["allowlisted practice"],
                "stdout": f"{exercise_id} output\n",
                "stderr": "",
                "runtime": "test-kernel",
            }

        course = next(
            item for item in learning_service.content()["courses"]
            if item["id"] == "linux"
        )
        with (
            mock.patch.object(learning_service.linux_runtime, "status", return_value=available),
            mock.patch.object(
                learning_service.linux_runtime,
                "run_exercise",
                side_effect=verified_run,
            ),
        ):
            self.complete_course(self.learner_id, course["id"])

        with (
            mock.patch.object(learning_service.linux_runtime, "status", return_value=available),
            mock.patch.object(
                learning_service.linux_runtime,
                "run_project_analysis",
                return_value=project_analysis,
            ),
        ):
            approved = learning_service.submit_project({
                "learner_id": self.learner_id,
                "answers": self.valid_project_answers(),
            })
        self.assertEqual(approved["status"], "approved")
        self.assertEqual(approved["score_percent"], 100)
        self.assertTrue(approved["passed"])
        self.assertTrue(next(item for item in approved["criteria"] if item["id"] == "linux")["passed"])
        self.assertEqual(approved["linux_analysis"]["commands"], project_analysis["commands"])

    def test_project_rejects_basic_example_answers_as_final_solution(self):
        self.complete_project_prerequisites()
        result = learning_service.submit_project({
            "learner_id": self.learner_id,
            "answers": {
                "error_ids": ["PX-510", "PX-513"],
                "pending_ids": ["PX-511"],
                "sql_query": (
                    "SELECT estado, COUNT(*) AS cantidad FROM operations "
                    "GROUP BY estado ORDER BY estado;"
                ),
                "python_error_amount": "2",
                "network_answer": "dns",
                "aws_answer": "cloudwatch",
                "report": {
                    "primary_id": "PX-510",
                    "cause_status": "unknown",
                    "next_step": "correlate-provider",
                    "impact_statement": "observed-only",
                    "summary": "Se observan errores asociados a PX-510; falta correlacionar el proveedor.",
                },
            },
        })
        criteria = {item["id"]: item for item in result["criteria"]}
        self.assertFalse(criteria["sql"]["passed"])
        self.assertFalse(criteria["python"]["passed"])

    def test_project_requires_course_enrollment_and_prerequisite_competencies(self):
        with self.assertRaises(progress_store.LearningAccessError):
            learning_service.submit_project({"learner_id": self.learner_id, "answers": {}})

        learning_service.start_course(self.learner_id, "production-support")
        with self.assertRaises(progress_store.LearningAccessError):
            learning_service.submit_project({"learner_id": self.learner_id, "answers": {}})

        progress = progress_store.get_progress(self.learner_id)
        self.assertFalse(progress["attempts"])


if __name__ == "__main__":
    unittest.main()



class LinuxCourseDecouplingTests(unittest.TestCase):
    def test_get_course_linux_does_not_check_wsl_status(self):
        with mock.patch.object(
            learning_service.linux_runtime, "status", return_value={"available": False, "reason": "stopped"}
        ) as status_mock, mock.patch.object(
            learning_service.linux_runtime, "_check_status"
        ) as check_mock, mock.patch.object(
            learning_service.linux_runtime, "_invoke_wsl"
        ) as invoke_mock:
            course = learning_service.get_course("linux")
            self.assertTrue(course.get("modules"))
            self.assertFalse(course["environment_status"]["available"])
            self.assertEqual(course["availability"], "available")
            check_mock.assert_not_called()
            invoke_mock.assert_not_called()
            status_mock.assert_called_once()


class LinuxTerminalTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_database = progress_store.DATABASE
        progress_store.DATABASE = Path(self.temp_dir.name) / "progress.sqlite3"
        progress_store.initialize()
        self.original_fs_dir = linux_virtual_engine.VIRTUAL_FS_DIR
        linux_virtual_engine.VIRTUAL_FS_DIR = Path(self.temp_dir.name) / "virtual_fs"
        learning_service.validate_catalog()
        self.learner_id = str(uuid.uuid4())

    def tearDown(self):
        progress_store.DATABASE = self.original_database
        linux_virtual_engine.VIRTUAL_FS_DIR = self.original_fs_dir
        self.temp_dir.cleanup()

    def _start_linux_course(self):
        course = next(
            item for item in learning_service.content()["courses"]
            if item["id"] == "linux"
        )
        learning_service.start_course(self.learner_id, course["id"])
        return course

    def _terminal_module(self, course):
        return next(m for m in course["modules"] if m["id"] == "linux-terminal-pilot")

    def test_submit_terminal_command_requires_linux_course(self):
        course = next(
            item for item in learning_service.content()["courses"]
            if item["id"] == "sql"
        )
        available = {
            "available": True,
            "distribution": "Ubuntu-24.04",
            "wsl_version": 2,
            "kernel": "test-kernel",
            "home": "/home/juan",
        }
        with mock.patch.object(
            learning_service.linux_runtime, "status", return_value=available
        ):
            with self.assertRaises(ValueError):
                learning_service.submit_terminal_command({
                    "learner_id": self.learner_id,
                    "course_id": course["id"],
                    "command": "pwd",
                })

    def test_submit_terminal_command_works_without_ubuntu(self):
        course = self._start_linux_course()
        with (
            mock.patch.object(linux_runtime, "status", side_effect=AssertionError("WSL")),
            mock.patch.object(linux_runtime, "_wsl_command", side_effect=AssertionError("WSL")),
            mock.patch.object(linux_runtime.subprocess, "run", side_effect=AssertionError("subprocess")),
        ):
            result = learning_service.submit_terminal_command({
                "learner_id": self.learner_id,
                "course_id": course["id"],
                "command": "pwd",
            })
        self.assertTrue(result["ok"])
        self.assertEqual(result["output"], "/terminal")

    def test_submit_terminal_command_requires_enrollment(self):
        course = next(
            item for item in learning_service.content()["courses"]
            if item["id"] == "linux"
        )
        available = {
            "available": True,
            "distribution": "Ubuntu-24.04",
            "wsl_version": 2,
            "kernel": "test-kernel",
            "home": "/home/juan",
        }
        with mock.patch.object(
            learning_service.linux_runtime, "status", return_value=available
        ):
            with self.assertRaises(progress_store.LearningAccessError):
                learning_service.submit_terminal_command({
                    "learner_id": self.learner_id,
                    "course_id": course["id"],
                    "command": "pwd",
                })

    def test_submit_terminal_command_executes_when_enrolled(self):
        course = self._start_linux_course()
        module = self._terminal_module(course)
        self.assertEqual(module["guided_practice"]["type"], "linux_terminal")
        with (
            mock.patch.object(linux_runtime, "status", side_effect=AssertionError("WSL")),
        ):
            result = learning_service.submit_terminal_command({
                "learner_id": self.learner_id,
                "course_id": "linux",
                "command": "pwd",
            })
        self.assertTrue(result["ok"])
        self.assertIsNone(result["error"])
        self.assertEqual(result["cwd"], "/terminal")

    def test_validate_terminal_exercise_passes_when_workspace_has_files(self):
        course = self._start_linux_course()
        module = self._terminal_module(course)
        exercise = module["guided_practice"]
        linux_virtual_adapter.execute_command(self.learner_id, "mkdir reportes")
        linux_virtual_adapter.execute_command(self.learner_id, "cd reportes")
        linux_virtual_adapter.execute_command(self.learner_id, "touch informe.txt")
        previous_module_ids = [
            m["id"] for m in course["modules"] if m["id"] != "linux-terminal-pilot"
        ]
        with (
            mock.patch.object(linux_runtime, "status", side_effect=AssertionError("WSL")),
            mock.patch.object(linux_runtime, "_wsl_command", side_effect=AssertionError("WSL")),
            mock.patch.object(
                progress_store, "completed_module_ids",
                return_value=set(previous_module_ids),
            ),
        ):
            result = learning_service.validate_terminal_exercise({
                "learner_id": self.learner_id,
                "course_id": "linux",
                "module_id": module["id"],
                "exercise_id": exercise["id"],
            })
        self.assertTrue(result["passed"])
        self.assertIn("aprobado", result["feedback"])

    def test_validate_terminal_exercise_fails_when_workspace_missing_files(self):
        course = self._start_linux_course()
        module = self._terminal_module(course)
        exercise = module["guided_practice"]
        previous_module_ids = [
            m["id"] for m in course["modules"] if m["id"] != "linux-terminal-pilot"
        ]
        with (
            mock.patch.object(linux_runtime, "status", side_effect=AssertionError("WSL")),
            mock.patch.object(linux_runtime, "_wsl_command", side_effect=AssertionError("WSL")),
            mock.patch.object(
                progress_store, "completed_module_ids",
                return_value=set(previous_module_ids),
            ),
        ):
            result = learning_service.validate_terminal_exercise({
                "learner_id": self.learner_id,
                "course_id": "linux",
                "module_id": module["id"],
                "exercise_id": exercise["id"],
            })
        self.assertFalse(result["passed"])
        self.assertEqual(result["review_recommendations"][0], module["title"])


if __name__ == "__main__":
    unittest.main()
