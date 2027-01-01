from django.urls import path

from . import views, views_api

app_name = "archive"

urlpatterns = [
    path("login/", views.login_view, name="login"),
    path("logout/", views.logout_view, name="logout"),
    path("", views.home, name="home"),
    path("batch/<int:batch_id>/", views.batch_detail, name="batch_detail"),

    path("api/batches/", views_api.api_batch_list, name="api_batch_list"),
    path("api/batches/create/", views_api.api_batch_create, name="api_batch_create"),
    path("api/batches/<int:batch_id>/", views_api.api_batch_detail, name="api_batch_detail"),
    path("api/batches/<int:batch_id>/paste/", views_api.api_batch_paste, name="api_batch_paste"),
    path("api/batches/<int:batch_id>/upload-pdf/",
         views_api.api_batch_upload_pdf,
         name="api_batch_upload_pdf"),
    path("api/batches/<int:batch_id>/close/", views_api.api_batch_close, name="api_batch_close"),
    path("api/batches/<int:batch_id>/delete/", views_api.api_batch_delete, name="api_batch_delete"),
]
