from django.contrib import admin
from django.contrib.admin import TabularInline

from .models import News, NewsGalleryItem, Notification, NotificationNpa
from django.utils.html import format_html
from parler.admin import TranslatableAdmin


@admin.register(NotificationNpa)
class NotificationNPAAdmin(TranslatableAdmin):
    list_display = ['name', 'file', 'language_column']
    fieldsets = (
        (None, {
            'fields': ('name', 'file'),
        }),
    )


class NewsGalleryItemAdminInline(TabularInline):
    extra = 1
    model = NewsGalleryItem
    fields = ('file_news', )


@admin.register(News)
class NewsAdmin(TranslatableAdmin):
    list_display = ['name', 'language_column']
    inlines = (NewsGalleryItemAdminInline,)
    fieldsets = (
        (None, {
            'fields': ('name', 'description', 'full_description', 'cover', 'get_image', 'created_at'),
        }),
    )
    readonly_fields = ('get_image', 'created_at')

    class Media:
        js = ('js/admin_cover_preview.js',)

    def get_image(self, obj):
        if not obj or not obj.cover:
            return '—'
        return format_html('<img src="{}" width="200" height="150">', obj.cover.url)

    get_image.short_description = 'Изображение Обложки'


@admin.register(Notification)
class NotificationAdmin(TranslatableAdmin):
    list_display = ['name', 'language_column']
    fieldsets = (
        (None, {
            'fields': ('name', 'description', 'notification_npa', 'created_at'),
        }),
    )
    readonly_fields = ('created_at',)
