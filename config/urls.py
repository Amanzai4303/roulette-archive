import os

from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path

admin_path = os.getenv("DJANGO_ADMIN_PATH", "admin/").strip("/")

urlpatterns = [
    path(f"{admin_path}/", admin.site.urls),
    path("", include("archive.urls")),
]
if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
