from django.contrib import admin
from .models import DocValue, Batch, Entry


@admin.register(DocValue)
class DocValueAdmin(admin.ModelAdmin):
    list_display = ("doc", "a", "b", "value")
    list_filter = ("doc",)
    search_fields = ("a", "b", "value")
    ordering = ("doc", "a", "b")
    list_per_page = 100


class EntryInline(admin.TabularInline):
    model = Entry
    extra = 0
    fields = ("position", "kind", "a", "b")
    ordering = ("position",)


@admin.register(Batch)
class BatchAdmin(admin.ModelAdmin):
    list_display = ("date", "label", "is_closed", "created_at")
    list_filter = ("is_closed", "date")
    search_fields = ("label",)
    inlines = [EntryInline]


@admin.register(Entry)
class EntryAdmin(admin.ModelAdmin):
    list_display = ("id", "batch", "position", "kind", "a", "b")
    list_filter = ("kind",)
    ordering = ("-batch__date", "batch", "position")
