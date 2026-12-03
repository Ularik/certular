import io
import shutil
import tempfile
import zipfile
from datetime import datetime
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from openpyxl import load_workbook

from accounts_app.models import Organization
from .models import Reports

User = get_user_model()


class ReportsAdminExportTests(TestCase):
    def setUp(self):
        self.media = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.media, ignore_errors=True)
        media_override = override_settings(MEDIA_ROOT=self.media)
        media_override.enable()
        self.addCleanup(media_override.disable)

        patcher = patch('accounts_app.signals.requests.get')
        patcher.start()
        self.addCleanup(patcher.stop)

        self.admin = User.objects.create_user(
            email='admin@example.com', first_name='Admin', password='Adm1n-pass!', is_admin=True,
        )
        self.client.force_login(self.admin)
        self.org_a = Organization.objects.create(name='Орг А', org_code='AAA')
        self.org_b = Organization.objects.create(name='Орг Б', org_code='BBB')
        self.url = reverse('admin:reports_app_reports_export')

    def _report(self, org, name, day):
        report = Reports.objects.create(
            organization=org, name=name, file=SimpleUploadedFile(f'{name}.txt', name.encode()),
        )
        created = timezone.make_aware(datetime(2026, 11, day, 12, 0))
        Reports.objects.filter(pk=report.pk).update(created_date=created)
        return report

    @staticmethod
    def _registry(archive):
        sheet = load_workbook(io.BytesIO(archive.read('reports.xlsx'))).active
        return [row for row in sheet.iter_rows(values_only=True)]

    def _post(self, **data):
        response = self.client.post(self.url, data)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'], 'application/zip')
        return zipfile.ZipFile(io.BytesIO(b''.join(response.streaming_content)))

    def test_changelist_has_export_button(self):
        response = self.client.get(reverse('admin:reports_app_reports_changelist'))
        self.assertContains(response, self.url)

    def test_form_renders(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'type="date"')

    def test_exports_only_reports_in_range(self):
        self._report(self.org_a, 'before', 1)
        self._report(self.org_a, 'inside', 10)
        self._report(self.org_b, 'last_day', 20)
        self._report(self.org_b, 'after', 21)

        archive = self._post(date_from='2026-11-05', date_to='2026-11-20', include_files='on')
        names = archive.namelist()
        self.assertIn('Орг А/inside.txt', names)
        self.assertIn('Орг Б/last_day.txt', names)
        self.assertNotIn('Орг А/before.txt', names)
        self.assertNotIn('Орг Б/after.txt', names)
        rows = self._registry(archive)
        self.assertEqual(rows[0][0], 'ID')
        self.assertEqual([row[3] for row in rows[1:]], ['inside', 'last_day'])
        self.assertEqual(rows[1][1], datetime(2026, 11, 10, 12, 0))
        self.assertEqual(rows[1][2], 'Орг А')
        self.assertEqual(rows[1][5], 'Отправлен')

    def test_filters_by_organization_and_skips_files(self):
        self._report(self.org_a, 'a_report', 10)
        self._report(self.org_b, 'b_report', 10)

        archive = self._post(date_from='2026-11-01', date_to='2026-11-30', organization=self.org_b.pk)
        self.assertEqual(archive.namelist(), ['reports.xlsx'])
        rows = self._registry(archive)
        self.assertEqual([row[3] for row in rows[1:]], ['b_report'])

    def test_rejects_inverted_range(self):
        response = self.client.post(self.url, {'date_from': '2026-11-20', 'date_to': '2026-11-01'})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Дата начала позже даты окончания.')

    def test_anonymous_redirected_to_login(self):
        self.client.logout()
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 302)
