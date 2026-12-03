import io
import logging
import os
import tempfile
import zipfile

from django import forms
from django.contrib import admin
from django.core.exceptions import PermissionDenied
from django.http import FileResponse
from django.template.response import TemplateResponse
from django.urls import path
from django.utils import timezone
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font
from openpyxl.utils import get_column_letter

from accounts_app.models import Organization
from .models import Reports


logger = logging.getLogger(__name__)


class ReportsExportForm(forms.Form):
    date_from = forms.DateField(label='С даты', widget=forms.DateInput(attrs={'type': 'date'}))
    date_to = forms.DateField(label='По дату (включительно)', widget=forms.DateInput(attrs={'type': 'date'}))
    organization = forms.ModelChoiceField(
        label='Организация', queryset=Organization.objects.all(), required=False,
        empty_label='Все организации',
    )
    include_files = forms.BooleanField(label='Включить файлы отчётов', required=False, initial=True)

    def clean(self):
        cleaned = super().clean()
        date_from, date_to = cleaned.get('date_from'), cleaned.get('date_to')
        if date_from and date_to and date_from > date_to:
            raise forms.ValidationError('Дата начала позже даты окончания.')
        return cleaned


REGISTRY_HEADERS = ['ID', 'Дата создания', 'Организация', 'Название', 'Пользователь', 'Статус',
                    'Дата просмотра', 'Дата прочтения', 'Файл']
REGISTRY_WIDTHS = [8, 18, 35, 45, 30, 22, 18, 18, 50]
DATE_COLUMNS = (2, 7, 8)


def _local(dt):
    # Excel не хранит часовой пояс: пишем локальное время без tzinfo
    return timezone.localtime(dt).replace(tzinfo=None) if dt else None


def _safe_dirname(name):
    cleaned = ''.join('_' if ch in '\\/:*?"<>|' else ch for ch in name).strip()
    return cleaned or 'Без названия'


def _new_registry_sheet():
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = 'Отчёты'
    sheet.append(REGISTRY_HEADERS)
    for cell in sheet[1]:
        cell.font = Font(bold=True)
        cell.alignment = Alignment(vertical='center', wrap_text=True)
    for idx, width in enumerate(REGISTRY_WIDTHS, start=1):
        sheet.column_dimensions[get_column_letter(idx)].width = width
    sheet.freeze_panes = 'A2'
    return workbook, sheet


def build_reports_archive(queryset, include_files=True):
    """Собирает ZIP: reports.xlsx (реестр) и, при include_files, файлы по папкам организаций."""
    archive = tempfile.SpooledTemporaryFile(max_size=50 * 1024 * 1024)
    status_names = dict(Reports._meta.get_field('status').choices)
    workbook, sheet = _new_registry_sheet()

    with zipfile.ZipFile(archive, 'w', zipfile.ZIP_DEFLATED) as zipf:
        used_names = set()
        for report in queryset:
            arcname = ''
            if report.file:
                arcname = f'{_safe_dirname(report.organization.name)}/{os.path.basename(report.file.name)}'
                if arcname in used_names:
                    base, ext = os.path.splitext(arcname)
                    arcname = f'{base}_{report.pk}{ext}'
                used_names.add(arcname)
                if include_files:
                    try:
                        zipf.write(report.file.path, arcname=arcname)
                    except (OSError, ValueError):
                        logger.warning(f'Выгрузка: файл отчёта №{report.pk} не найден ({report.file.name})')
                        arcname = f'{arcname} (файл отсутствует)'
            sheet.append([
                report.pk, _local(report.created_date), report.organization.name, report.name,
                str(report.user or ''), status_names.get(report.status, report.status),
                _local(report.watched_date), _local(report.read_date), arcname,
            ])

        for column in DATE_COLUMNS:
            for (cell,) in sheet.iter_rows(min_row=2, min_col=column, max_col=column):
                cell.number_format = 'DD.MM.YYYY HH:MM'
        if sheet.max_row > 1:
            sheet.auto_filter.ref = sheet.dimensions

        registry = io.BytesIO()
        workbook.save(registry)
        zipf.writestr('reports.xlsx', registry.getvalue())

    archive.seek(0)
    return archive


class ReportsAdmin(admin.ModelAdmin):
    search_fields = ('name', 'created_date', 'user__username', 'status')
    list_display = ['created_date', 'user', 'organization', 'name', 'status']
    ordering = ['-created_date']
    list_filter = ['organization']
    fields = ['organization', 'name', 'file', 'user', 'status', 'watched_date', 'read_date']
    readonly_fields = ['id', 'user', 'status', 'watched_date', 'read_date']
    change_list_template = 'admin/reports_app/reports/change_list.html'

    def get_urls(self):
        custom = [
            path('export/', self.admin_site.admin_view(self.export_view), name='reports_app_reports_export'),
        ]
        return custom + super().get_urls()

    def export_view(self, request):
        if not self.has_view_permission(request):
            raise PermissionDenied

        form = ReportsExportForm(request.POST or None)
        if request.method == 'POST' and form.is_valid():
            data = form.cleaned_data
            queryset = (Reports.objects
                        .filter(created_date__date__gte=data['date_from'], created_date__date__lte=data['date_to'])
                        .select_related('organization', 'user')
                        .order_by('created_date'))
            if data['organization']:
                queryset = queryset.filter(organization=data['organization'])

            archive = build_reports_archive(queryset, include_files=data['include_files'])
            logger.info(f'{request.user} выгрузил отчёты за {data["date_from"]:%d.%m.%Y}–{data["date_to"]:%d.%m.%Y}'
                        f' ({data["organization"] or "все организации"}), записей: {queryset.count()}')
            filename = f'reports_{data["date_from"]:%Y-%m-%d}_{data["date_to"]:%Y-%m-%d}.zip'
            return FileResponse(archive, as_attachment=True, filename=filename, content_type='application/zip')

        context = {
            **self.admin_site.each_context(request),
            'opts': self.model._meta,
            'title': 'Выгрузка отчётов за период',
            'form': form,
        }
        return TemplateResponse(request, 'admin/reports_app/reports/export.html', context)

    def save_model(self, request, obj, form, change):
        if request.user.is_authenticated:
            obj.user = request.user
            obj.save()
        super().save_model(request, obj, form, change)

admin.site.register(Reports, ReportsAdmin)
