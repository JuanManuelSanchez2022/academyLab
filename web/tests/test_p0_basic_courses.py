"""Pruebas P0: cursos basicos Networking, Python y Production Support.

Cubre carga de los seis cursos basicos, estructura de modulos, ejercicios,
evaluaciones de cinco preguntas, envio de respuestas, registro de resultados,
progreso y prerrequisitos. Usa bases temporales; no toca datos persistentes.
"""

import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest import mock


WEB_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WEB_DIR))

import learning_service
import progress_store


BASIC_COURSE_IDS = ("linux", "networking", "sql", "aws", "python", "production-support")
NEW_COURSE_IDS = ("networking", "python", "production-support")
EXPECTED_MODULE_COUNT = {
    "networking": 9,
    "python": 8,
    "production-support": 7,
}


class P0BasicCoursesTest(unittest.TestCase):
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
        learning_service.validate_catalog()
        self.learner_id = str(uuid.uuid4())

    def tearDown(self):
        self.study_routes_test_mode.stop()
        progress_store.DATABASE = self.original_database
        self.temp_dir.cleanup()

    def course(self, course_id):
        return next(
            item for item in learning_service.content()["courses"]
            if item["id"] == course_id
        )

    def assessment_answers(self, module, incorrect=()):
        answers = {
            question["id"]: question["correct_option"]
            for question in module["assessment"]["questions"]
        }
        for question_id in incorrect:
            answers[question_id] = "__incorrect__"
        return answers

    def submit_correct_exercise(self, course, module, exercise):
        payload = {
            "learner_id": self.learner_id,
            "course_id": course["id"],
            "module_id": module["id"],
            "exercise_id": exercise["id"],
        }
        if exercise["type"] == "choice":
            payload["answer"] = exercise["correct_option"]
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
        else:
            self.fail(f"Tipo de ejercicio no soportado: {exercise['type']}")
        result = learning_service.submit_exercise(payload)
        self.assertTrue(result["passed"], result["feedback"])
        return result

    # 1-3. Carga de Networking, Python y Production Support
    def test_new_courses_load(self):
        for course_id in NEW_COURSE_IDS:
            course = learning_service.get_course(course_id)
            self.assertEqual(course["id"], course_id)
            self.assertTrue(course["modules"], course_id)
            self.assertEqual(course["minimum_score_percent"], 80)

    # 4. Acceso a los seis cursos basicos
    def test_all_six_basic_courses_load(self):
        for course_id in BASIC_COURSE_IDS:
            course = learning_service.get_course(course_id)
            self.assertEqual(course["id"], course_id)
            self.assertTrue(course["modules"], course_id)

    # 5. Validacion de modulos (estructura y campos obligatorios)
    def test_module_structure(self):
        required = (
            "id", "title", "objective", "concepts", "explanation",
            "worked_example", "guided_practice", "independent_practice",
            "verification", "common_errors", "assessment",
        )
        for course_id in NEW_COURSE_IDS:
            course = self.course(course_id)
            self.assertEqual(len(course["modules"]), EXPECTED_MODULE_COUNT[course_id])
            ids = [module["id"] for module in course["modules"]]
            self.assertEqual(len(ids), len(set(ids)), course_id)
            for module in course["modules"]:
                for field in required:
                    self.assertIn(field, module, f"{module['id']} falta {field}")
                self.assertTrue(module["concepts"], module["id"])
                self.assertTrue(module["explanation"], module["id"])
                self.assertTrue(module["common_errors"], module["id"])

    # 6. Validacion de ejercicios (tipos y campos)
    def test_exercise_structure(self):
        allowed = {"choice", "python_result", "python_code", "incident_report"}
        for course_id in NEW_COURSE_IDS:
            course = self.course(course_id)
            for module in course["modules"]:
                for key in ("guided_practice", "independent_practice"):
                    exercise = module[key]
                    self.assertIn(exercise["type"], allowed, exercise["id"])
                    if exercise["type"] == "choice":
                        option_ids = [o["id"] for o in exercise["options"]]
                        self.assertEqual(len(option_ids), len(set(option_ids)))
                        self.assertIn(exercise["correct_option"], option_ids)
                        self.assertEqual(
                            set(exercise["feedback_by_option"]), set(option_ids)
                        )
                    elif exercise["type"] == "python_result":
                        self.assertIn("processor", exercise)
                        self.assertIn("answer_field", exercise)
                        self.assertIn("accepted_answer", exercise)
                    elif exercise["type"] == "python_code":
                        self.assertIn("expected_variable", exercise)
                        self.assertIn("expected_value", exercise)
                    elif exercise["type"] == "incident_report":
                        fields = {
                            f["id"] for f in exercise["fields"] if f.get("type") != "textarea"
                        }
                        self.assertEqual(set(exercise["accepted_answer"]), fields)
                        self.assertTrue(exercise["required_terms"])

    # 7. Evaluaciones de cinco preguntas
    def test_assessments_have_five_questions(self):
        for course_id in NEW_COURSE_IDS:
            course = self.course(course_id)
            for module in course["modules"]:
                assessment = module["assessment"]
                self.assertEqual(len(assessment["questions"]), 5, module["id"])
                question_ids = {q["id"] for q in assessment["questions"]}
                self.assertEqual(len(question_ids), 5, module["id"])
                self.assertEqual(set(assessment["review_topics"]), question_ids)
                for question in assessment["questions"]:
                    option_ids = [o["id"] for o in question["options"]]
                    self.assertIn(question["correct_option"], option_ids)
                    self.assertEqual(
                        set(question["feedback_by_option"]), set(option_ids)
                    )

    # Las claves de respuesta no se exponen al cliente
    def test_answer_keys_are_hidden(self):
        for course_id in NEW_COURSE_IDS:
            serialized = str(learning_service.get_course(course_id))
            for key in (
                "correct_option", "feedback_by_option", "accepted_answer",
                "required_terms", "review_topics", "processor",
            ):
                self.assertNotIn(key, serialized, f"{course_id} expone {key}")

    # 8. Envio de respuestas (correctas e incorrectas)
    def test_submit_correct_and_incorrect_exercises(self):
        for course_id in NEW_COURSE_IDS:
            course = self.course(course_id)
            module = course["modules"][0]
            learning_service.start_course(self.learner_id, course_id)
            exercise = module["guided_practice"]
            correct = self.submit_correct_exercise(course, module, exercise)
            self.assertEqual(correct["attempt_number"], 1)
            self.assertEqual(correct["score_percent"], 100)
            # Reintento incorrecto registrado como intento 2
            wrong = self.wrong_exercise(course, module, exercise)
            self.assertFalse(wrong["passed"], course_id)
            self.assertEqual(wrong["attempt_number"], 2, course_id)

    def wrong_exercise(self, course, module, exercise):
        payload = {
            "learner_id": self.learner_id,
            "course_id": course["id"],
            "module_id": module["id"],
            "exercise_id": exercise["id"],
        }
        if exercise["type"] == "choice":
            payload["answer"] = next(
                o["id"] for o in exercise["options"] if o["id"] != exercise["correct_option"]
            )
        elif exercise["type"] == "python_result":
            payload["answer"] = "0"
        elif exercise["type"] == "python_code":
            payload["code"] = "respuesta_incorrecta = -999"
        elif exercise["type"] == "incident_report":
            answer = dict(exercise["accepted_answer"])
            field = next(iter(answer))
            spec = next(f for f in exercise["fields"] if f["id"] == field)
            answer[field] = next(
                o["id"] for o in spec["options"] if o["id"] != answer[field]
            )
            answer["summary"] = "Evidencia observada: " + " y ".join(exercise["required_terms"])
            payload["answer"] = answer
        return learning_service.submit_exercise(payload)

    # 9. Registro de resultados (intentos, evaluaciones, progreso)
    def test_assessment_scoring_and_history(self):
        for course_id in NEW_COURSE_IDS:
            course = self.course(course_id)
            module = course["modules"][0]
            learning_service.start_course(self.learner_id, course_id)
            for key in ("guided_practice", "independent_practice"):
                self.submit_correct_exercise(course, module, module[key])
            payload = {
                "learner_id": self.learner_id,
                "course_id": course_id,
                "module_id": module["id"],
                "assessment_id": module["assessment"]["id"],
            }
            failed = learning_service.submit_assessment({
                **payload,
                "answers": self.assessment_answers(module, incorrect=[
                    module["assessment"]["questions"][0]["id"],
                    module["assessment"]["questions"][1]["id"],
                ]),
            })
            self.assertEqual(failed["score_percent"], 60, course_id)
            self.assertFalse(failed["passed"], course_id)
            self.assertEqual(len(failed["review_recommendations"]), 2, course_id)
            passed = learning_service.submit_assessment({
                **payload,
                "answers": self.assessment_answers(module),
            })
            self.assertTrue(passed["passed"], course_id)
            self.assertEqual(passed["score_percent"], 100, course_id)
            self.assertEqual(passed["attempt_number"], 2, course_id)
            progress = progress_store.get_progress(self.learner_id)
            attempts = [a for a in progress["attempts"] if a["course_id"] == course_id]
            self.assertGreaterEqual(len(attempts), 3, course_id)

    # 10. Progreso y prerrequisitos (completar curso y competencia)
    def test_complete_course_awards_competency(self):
        for course_id in NEW_COURSE_IDS:
            course = self.course(course_id)
            learning_service.start_course(self.learner_id, course_id)
            for module in course["modules"]:
                for key in ("guided_practice", "independent_practice"):
                    self.submit_correct_exercise(course, module, module[key])
                result = learning_service.submit_assessment({
                    "learner_id": self.learner_id,
                    "course_id": course_id,
                    "module_id": module["id"],
                    "assessment_id": module["assessment"]["id"],
                    "answers": self.assessment_answers(module),
                })
                self.assertTrue(result["passed"], f"{course_id}/{module['id']}")
            progress = progress_store.get_progress(self.learner_id)
            course_progress = next(
                c for c in progress["courses"] if c["course_id"] == course_id
            )
            self.assertEqual(course_progress["status"], "approved", course_id)
            awarded = {c["competency_id"] for c in progress["competencies"]}
            self.assertIn(course["competency_id"], awarded, course_id)

    def test_prerequisites_gate_module_and_assessment_access(self):
        for course_id in NEW_COURSE_IDS:
            course = self.course(course_id)
            first, second = course["modules"][:2]
            learning_service.start_course(self.learner_id, course_id)
            # No se puede rendir evaluacion sin practicas
            with self.assertRaises(progress_store.LearningAccessError):
                learning_service.submit_assessment({
                    "learner_id": self.learner_id,
                    "course_id": course_id,
                    "module_id": first["id"],
                    "assessment_id": first["assessment"]["id"],
                    "answers": self.assessment_answers(first),
                })
            # No se puede practicar el modulo 2 sin completar el modulo 1
            with self.assertRaises(progress_store.LearningAccessError):
                self.submit_correct_exercise(course, second, second["guided_practice"])

    def test_catalog_module_ids_match_content(self):
        catalog = learning_service.catalog()
        for course_id in NEW_COURSE_IDS:
            meta = next(c for c in catalog["courses"] if c["id"] == course_id)
            catalog_ids = meta["contents_by_level"]["basic"]["module_ids"]
            content_ids = [m["id"] for m in self.course(course_id)["modules"]]
            self.assertEqual(catalog_ids, content_ids, course_id)


if __name__ == "__main__":
    unittest.main()