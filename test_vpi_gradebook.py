import unittest
import uuid
from datetime import date

from app import app
from models import AcademicYear, Class, ClassSubjectTeacher, Grade, Student, Teacher, User, db


class VpiGradebookTestCase(unittest.TestCase):
    def setUp(self):
        self.app = app
        self.app.config.update(TESTING=True, WTF_CSRF_ENABLED=False)
        self.client = self.app.test_client()
        self.unique = uuid.uuid4().hex[:8]
        self.created = []
        self.extra_class_ids = []

        with self.app.app_context():
            vpi = User(
                email=f'vpi-gradebook-{self.unique}@test.com',
                full_name='VPI Gradebook Test',
                role='VPI',
            )
            vpi.set_password('password')
            db.session.add(vpi)
            db.session.flush()
            self.vpi_id = vpi.id

            teacher_user = User(
                email=f'teacher-gradebook-{self.unique}@test.com',
                full_name='Assigned Teacher',
                role='teacher',
            )
            teacher_user.set_password('password')
            db.session.add(teacher_user)
            db.session.flush()
            teacher = Teacher(
                user_id=teacher_user.id,
                first_name='Assigned',
                last_name='Teacher',
                status='ACTIVE',
            )
            db.session.add(teacher)

            klass = Class(name=f'Grade 7 {self.unique}', grade_level='7')
            year = AcademicYear(
                name=f'2097-2098-{self.unique}',
                start_date=date(2097, 9, 1),
                end_date=date(2098, 6, 30),
                is_active=True,
                created_by=vpi.id,
            )
            db.session.add_all([klass, year])
            db.session.flush()
            db.session.add(ClassSubjectTeacher(
                class_id=klass.id,
                teacher_id=teacher.id,
                subject_name='Mathematics',
            ))

            student = Student(
                student_id=f'VPI-{self.unique}',
                first_name='VPI',
                last_name='Student',
                dob=date(2012, 1, 1),
                gender='Female',
                klass_id=klass.id,
                academic_year_id=year.id,
                status='ACTIVE',
                registration_type='New',
                is_registered=True,
            )
            db.session.add(student)
            db.session.flush()

            self.year_id = year.id
            self.class_id = klass.id
            self.student_id = student.id
            self.teacher_id = teacher.id
            self.teacher_user_id = teacher_user.id
            self.created = [vpi.id, teacher_user.id, teacher.id, klass.id, year.id, student.id]
            db.session.commit()

    def tearDown(self):
        with self.app.app_context():
            Grade.query.filter_by(student_id=self.student_id).delete(synchronize_session=False)
            Student.query.filter_by(id=self.student_id).delete(synchronize_session=False)
            ClassSubjectTeacher.query.filter_by(class_id=self.class_id).delete(synchronize_session=False)
            for class_id in self.extra_class_ids:
                ClassSubjectTeacher.query.filter_by(class_id=class_id).delete(synchronize_session=False)
                Class.query.filter_by(id=class_id).delete(synchronize_session=False)
            Class.query.filter_by(id=self.class_id).delete(synchronize_session=False)
            AcademicYear.query.filter_by(id=self.year_id).delete(synchronize_session=False)
            Teacher.query.filter_by(id=self.teacher_id).delete(synchronize_session=False)
            for user_id in (self.vpi_id, self.teacher_user_id):
                User.query.filter_by(id=user_id).delete(synchronize_session=False)
            db.session.commit()

    def _login(self):
        with self.client.session_transaction() as sess:
            sess['_user_id'] = str(self.vpi_id)
            sess['_fresh'] = True

    def test_vpi_gradebook_rbac_and_proxy_save(self):
        self._login()
        dashboard = self.client.get(
            f'/vpi/dashboard?academic_year_id={self.year_id}'
        )
        self.assertEqual(dashboard.status_code, 200)
        self.assertIn(
            f'/vpi/gradebook?academic_year_id={self.year_id}',
            dashboard.get_data(as_text=True),
        )

        response = self.client.get(
            f'/vpi/gradebook?academic_year_id={self.year_id}&class_id={self.class_id}&subject=Mathematics&period=1'
        )
        self.assertEqual(response.status_code, 200)
        html = response.get_data(as_text=True)
        self.assertIn('VPI Gradebook', html)
        self.assertIn('Teacher Proxy Entry', html)
        self.assertIn('Assigned Teacher', html)

        saved = self.client.post('/vpi/gradebook/save', data={
            'mode': 'proxy',
            'academic_year_id': str(self.year_id),
            'class_id': str(self.class_id),
            'subject': 'Mathematics',
            'period': '1',
            'proxy_reason': 'Teacher Unavailable',
            'participation_{}'.format(self.student_id): '5',
            'quiz_{}'.format(self.student_id): '30',
            'assignment_{}'.format(self.student_id): '5',
            'classwork_{}'.format(self.student_id): '15',
            'attendance_{}'.format(self.student_id): '5',
            'test_{}'.format(self.student_id): '40',
            'publish_action': 'draft',
        })
        self.assertEqual(saved.status_code, 302)

        with self.app.app_context():
            grade = Grade.query.filter_by(
                student_id=self.student_id,
                subject_name='Mathematics',
                marking_period=1,
            ).first()
            self.assertIsNotNone(grade)
            self.assertEqual(grade.score, 100)
            self.assertEqual(grade.entry_mode, 'vpi_proxy')
            self.assertEqual(grade.proxy_reason, 'Teacher Unavailable')
            self.assertFalse(grade.is_summer_school)
            self.assertEqual(grade.entered_by_id, self.vpi_id)

    def test_summer_grade_uses_separate_row(self):
        self._login()
        saved = self.client.post('/vpi/gradebook/save', data={
            'mode': 'summer',
            'academic_year_id': str(self.year_id),
            'class_id': str(self.class_id),
            'subject': 'Mathematics',
            'period': '8',
            'remediation_only': '1',
            'exam_{}'.format(self.student_id): '75',
            'summer_status_{}'.format(self.student_id): 'completed',
        })
        self.assertEqual(saved.status_code, 302)
        self.assertIn('remediation_only=1', saved.location)

        with self.app.app_context():
            summer = Grade.query.filter_by(
                student_id=self.student_id,
                is_summer_school=True,
            ).first()
            regular = Grade.query.filter_by(
                student_id=self.student_id,
                is_summer_school=False,
            ).first()
            self.assertIsNotNone(summer)
            self.assertEqual(summer.score, 75)
            self.assertEqual(summer.entry_mode, 'summer_school')
            self.assertEqual(summer.summer_completion_status, 'completed')
            self.assertIsNone(regular)

    def test_empty_class_renders_accessible_search_and_preserves_year(self):
        with self.app.app_context():
            empty_class = Class(name=f'Empty Grade 7 {self.unique}', grade_level='7')
            db.session.add(empty_class)
            db.session.flush()
            db.session.add(ClassSubjectTeacher(
                class_id=empty_class.id,
                teacher_id=self.teacher_id,
                subject_name='Mathematics',
            ))
            db.session.commit()
            self.extra_class_ids.append(empty_class.id)
            empty_class_id = empty_class.id

        self._login()
        response = self.client.get(
            '/vpi/gradebook',
            query_string={
                'academic_year_id': self.year_id,
                'class_id': empty_class_id,
                'subject': 'Mathematics',
                'period': 1,
            },
        )
        self.assertEqual(response.status_code, 200)
        html = response.get_data(as_text=True)
        self.assertIn('No students match this class/filter.', html)
        self.assertIn('id="gradebookYear" name="academic_year_id"', html)
        self.assertIn(
            f'<input type="hidden" name="academic_year_id" value="{self.year_id}">',
            html,
        )
        self.assertIn('aria-label="Grade entries" tabindex="0"', html)
        self.assertIn('(search.value || \'\').trim().toLowerCase()', html)

    def test_teacher_cannot_open_vpi_gradebook(self):
        with self.client.session_transaction() as sess:
            sess['_user_id'] = str(self.teacher_user_id)
            sess['_fresh'] = True
        response = self.client.get('/vpi/gradebook')
        self.assertEqual(response.status_code, 302)
        self.assertIn('/teacher/dashboard', response.location)

    def test_proprietor_does_not_see_or_open_gradebook_link(self):
        with self.app.app_context():
            User.query.filter_by(id=self.vpi_id).update({'role': 'proprietor'})
            db.session.commit()
        self._login()

        dashboard = self.client.get('/vpi/dashboard')
        self.assertEqual(dashboard.status_code, 200)
        self.assertNotIn('/vpi/gradebook', dashboard.get_data(as_text=True))

        gradebook = self.client.get('/vpi/gradebook')
        self.assertEqual(gradebook.status_code, 302)
        self.assertIn('/proprietor/dashboard', gradebook.location)

    def test_proxy_reason_is_required(self):
        self._login()
        saved = self.client.post('/vpi/gradebook/save', data={
            'mode': 'proxy',
            'academic_year_id': str(self.year_id),
            'class_id': str(self.class_id),
            'subject': 'Mathematics',
            'period': '1',
            'participation_{}'.format(self.student_id): '5',
            'publish_action': 'draft',
        })
        self.assertEqual(saved.status_code, 302)
        with self.app.app_context():
            self.assertIsNone(Grade.query.filter_by(student_id=self.student_id).first())


if __name__ == '__main__':
    unittest.main()
