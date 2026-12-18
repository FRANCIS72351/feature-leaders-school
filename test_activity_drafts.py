"""Regression coverage for review-only activity scan drafts."""
import io
import os
import unittest
import uuid
from datetime import date
from unittest.mock import patch

from PIL import Image

from activity_draft_service import suggest_draft
from app import app
from models import (
    AcademicYear,
    Assessment,
    AssessmentDraft,
    Class,
    ClassSubjectTeacher,
    Grade,
    Student,
    StudentActivityAlert,
    Submission,
    Teacher,
    User,
    db,
)


class ActivityDraftWorkflowTestCase(unittest.TestCase):
    def setUp(self):
        self.app = app
        self.app.config.update(TESTING=True, WTF_CSRF_ENABLED=False)
        self.client = self.app.test_client()
        self.token = uuid.uuid4().hex[:10]
        self.prior_active_year_ids = []

        with self.app.app_context():
            self.prior_active_year_ids = [
                row.id for row in AcademicYear.query.filter_by(is_active=True).all()
            ]
            AcademicYear.query.filter_by(is_active=True).update(
                {AcademicYear.is_active: False}, synchronize_session=False,
            )
            teacher_user = User(
                email=f'draft-teacher-{self.token}@test.invalid',
                full_name='Draft Teacher',
                role='teacher',
            )
            teacher_user.set_password('test-password')
            student_user = User(
                email=f'draft-student-{self.token}@test.invalid',
                full_name='Draft Student',
                role='student',
            )
            student_user.set_password('test-password')
            db.session.add_all([teacher_user, student_user])
            db.session.flush()
            teacher = Teacher(
                user_id=teacher_user.id,
                first_name='Draft',
                last_name='Teacher',
                status='ACTIVE',
            )
            year = AcademicYear(
                name=f'DRAFT-{self.token}',
                start_date=date(2026, 9, 1),
                end_date=date(2027, 6, 30),
                is_active=True,
                created_by=teacher_user.id,
            )
            klass = Class(name=f'Draft Class {self.token}', grade_level='7')
            db.session.add_all([teacher, year, klass])
            db.session.flush()
            student = Student(
                user_id=student_user.id,
                student_id=f'DRAFT-{self.token}',
                first_name='Draft',
                last_name='Student',
                dob=date(2012, 1, 1),
                gender='Female',
                klass_id=klass.id,
                academic_year_id=year.id,
                status='ACTIVE',
                registration_type='New',
            )
            db.session.add(student)
            db.session.flush()
            allocation = ClassSubjectTeacher(
                class_id=klass.id,
                teacher_id=teacher.id,
                subject_name='Mathematics',
            )
            assessment = Assessment(
                title='Draft workflow test',
                description='Answer the questions.',
                klass_id=klass.id,
                subject_name='Mathematics',
                activity_type='Assignment',
                submission_mode='text_entry',
                marking_period=1,
                academic_year_id=year.id,
                teacher_id=teacher.id,
                max_score=10,
                scan_keywords='1: Monrovia, 2: 1847',
            )
            db.session.add_all([allocation, assessment])
            db.session.flush()
            self.teacher_user_id = teacher_user.id
            self.teacher_id = teacher.id
            self.student_user_id = student_user.id
            self.student_id = student.id
            self.year_id = year.id
            self.class_id = klass.id
            self.assessment_id = assessment.id
            db.session.commit()

    def tearDown(self):
        with self.app.app_context():
            draft_paper_paths = [
                draft.paper_path for draft in AssessmentDraft.query.filter_by(
                    assessment_id=self.assessment_id,
                ).all() if draft.paper_path and draft.paper_path.startswith('private:')
            ]
            for paper_path in draft_paper_paths:
                try:
                    os.remove(os.path.join(
                        self.app.instance_path, 'activity_work', paper_path[len('private:'):]
                    ))
                except FileNotFoundError:
                    pass
            AssessmentDraft.query.filter_by(assessment_id=self.assessment_id).delete(
                synchronize_session=False,
            )
            StudentActivityAlert.query.filter_by(assessment_id=self.assessment_id).delete(
                synchronize_session=False,
            )
            Submission.query.filter_by(assessment_id=self.assessment_id).delete(
                synchronize_session=False,
            )
            Grade.query.filter_by(student_id=self.student_id).delete(synchronize_session=False)
            Assessment.query.filter_by(id=self.assessment_id).delete(synchronize_session=False)
            ClassSubjectTeacher.query.filter_by(class_id=self.class_id).delete(
                synchronize_session=False,
            )
            Student.query.filter_by(id=self.student_id).delete(synchronize_session=False)
            Class.query.filter_by(id=self.class_id).delete(synchronize_session=False)
            Teacher.query.filter_by(id=self.teacher_id).delete(synchronize_session=False)
            AcademicYear.query.filter_by(id=self.year_id).delete(synchronize_session=False)
            User.query.filter(User.id.in_([self.teacher_user_id, self.student_user_id])).delete(
                synchronize_session=False,
            )
            if self.prior_active_year_ids:
                AcademicYear.query.filter(
                    AcademicYear.id.in_(self.prior_active_year_ids)
                ).update({AcademicYear.is_active: True}, synchronize_session=False)
            db.session.commit()

    def _login(self, user_id):
        with self.client.session_transaction() as session:
            session['_user_id'] = str(user_id)
            session['_fresh'] = True

    def test_scan_creates_review_only_draft_then_teacher_approval_records_grade(self):
        self._login(self.student_user_id)
        submitted = self.client.post(
            f'/student/submit-activity/{self.assessment_id}',
            data={'quiz_answers': '1: Monrovia; 2: 1847'},
        )
        self.assertEqual(submitted.status_code, 302)

        with self.app.app_context():
            submission = Submission.query.filter_by(
                assessment_id=self.assessment_id, student_id=self.student_id,
            ).one()
            self.assertFalse(submission.is_graded)
            self.assertIsNone(submission.score)
            self.assertEqual(
                StudentActivityAlert.query.filter_by(
                    assessment_id=self.assessment_id, student_id=self.student_id,
                ).count(),
                1,
            )

        self._login(self.teacher_user_id)
        scanned = self.client.post(
            f'/teacher/activity/{self.assessment_id}/scan/{self.student_id}',
            data={},
        )
        self.assertEqual(scanned.status_code, 200, scanned.get_data(as_text=True))
        payload = scanned.get_json()
        self.assertEqual(payload['status'], 'Success')
        self.assertEqual(payload['suggested_score'], 10.0)

        with self.app.app_context():
            draft = db.session.get(AssessmentDraft, payload['draft_id'])
            submission = Submission.query.filter_by(
                assessment_id=self.assessment_id, student_id=self.student_id,
            ).one()
            self.assertEqual(draft.status, 'draft')
            self.assertIsNone(draft.ai_confidence)
            self.assertFalse(submission.is_graded)
            self.assertIsNone(submission.score)

        self._login(self.student_user_id)
        forbidden = self.client.post(
            f"/teacher/activity-draft/{payload['draft_id']}/approve",
            data={'score': '10'},
        )
        self.assertEqual(forbidden.status_code, 403)
        student_dashboard = self.client.get('/student/dashboard?tab=tasks')
        self.assertEqual(student_dashboard.status_code, 200)
        dashboard_html = student_dashboard.get_data(as_text=True)
        self.assertIn('being reviewed by your teacher', dashboard_html)
        self.assertNotIn('Draft suggestion', dashboard_html)
        self.assertNotIn('1: Monrovia; 2: 1847', dashboard_html)

        resubmitted = self.client.post(
            f'/student/submit-activity/{self.assessment_id}',
            data={'quiz_answers': 'Updated answers before grading.'},
        )
        self.assertEqual(resubmitted.status_code, 302)

        self._login(self.teacher_user_id)
        stale_approval = self.client.post(
            f"/teacher/activity-draft/{payload['draft_id']}/approve",
            data={'score': '10'},
        )
        self.assertEqual(stale_approval.status_code, 302)
        with self.app.app_context():
            stale_draft = db.session.get(AssessmentDraft, payload['draft_id'])
            current_submission = Submission.query.filter_by(
                assessment_id=self.assessment_id, student_id=self.student_id,
            ).one()
            self.assertEqual(stale_draft.status, 'superseded')
            self.assertFalse(current_submission.is_graded)

        rescanned = self.client.post(
            f'/teacher/activity/{self.assessment_id}/scan/{self.student_id}',
            data={},
        )
        self.assertEqual(rescanned.status_code, 200, rescanned.get_data(as_text=True))
        current_draft_id = rescanned.get_json()['draft_id']
        approved = self.client.post(
            f"/teacher/activity-draft/{current_draft_id}/approve",
            data={'score': '9', 'feedback': 'Teacher verified'},
        )
        self.assertEqual(approved.status_code, 302)
        with self.app.app_context():
            draft = db.session.get(AssessmentDraft, current_draft_id)
            submission = Submission.query.filter_by(
                assessment_id=self.assessment_id, student_id=self.student_id,
            ).one()
            self.assertEqual(draft.status, 'approved')
            self.assertEqual(draft.draft_score, 9)
            self.assertEqual(draft.reviewed_by_id, self.teacher_user_id)
            self.assertIsNotNone(draft.approved_at)
            self.assertTrue(submission.is_graded)
            self.assertEqual(submission.score, 9)

    def test_suggestion_without_answer_key_never_invents_a_score(self):
        result = suggest_draft(
            text_response='A complete student response.',
            answer_key=None,
            max_score=10,
        )
        self.assertIsNone(result['suggested_score'])
        self.assertIsNone(result['ai_confidence'])
        self.assertTrue(result['integrity_flags'])

    def test_teacher_dashboard_shows_activity_create_and_review_controls(self):
        self._login(self.teacher_user_id)
        response = self.client.get(
            f'/teacher/dashboard?tab=activities&activity_class_id={self.class_id}'
        )
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
        page = response.get_data(as_text=True)
        self.assertIn('Create an activity', page)
        self.assertIn('Assign activity', page)
        self.assertIn('Review &amp; scan', page)
        self.assertIn('Draft workflow test', page)
        created = self.client.post(
            '/teacher/assign-activity',
            data={
                'klass_id': str(self.class_id),
                'title': 'Dashboard-created activity',
                'description': 'Complete the worksheet.',
                'submission_mode': 'text_entry',
                'subject_name': 'Mathematics',
                'marking_period': '1',
                'evaluation_type': 'Assignment',
                'scan_keywords': 'numbers, fractions',
            },
            follow_redirects=True,
        )
        self.assertEqual(created.status_code, 200)
        self.assertIn('Dashboard-created activity', created.get_data(as_text=True))

    def test_uploaded_scan_is_read_instead_of_existing_text_submission(self):
        self._login(self.student_user_id)
        self.client.post(
            f'/student/submit-activity/{self.assessment_id}',
            data={'quiz_answers': 'Existing text that should not be scanned.'},
        )

        png_buffer = io.BytesIO()
        Image.new('RGB', (1, 1), color='white').save(png_buffer, format='PNG')
        png_data = png_buffer.getvalue()
        self._login(self.teacher_user_id)
        with patch('activity_draft_service.ocr_engine_ready', return_value=True), patch(
            'activity_draft_service.extract_text_from_stream',
            return_value='1: Monrovia; 2: 1847',
        ):
            response = self.client.post(
                f'/teacher/activity/{self.assessment_id}/scan/{self.student_id}',
                data={'assignment': (io.BytesIO(png_data), 'paper.png')},
                content_type='multipart/form-data',
            )
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
        payload = response.get_json()
        self.assertEqual(payload['suggested_score'], 10.0)
        self.assertEqual(payload['detected_text'], '1: Monrovia; 2: 1847')


if __name__ == '__main__':
    unittest.main()
