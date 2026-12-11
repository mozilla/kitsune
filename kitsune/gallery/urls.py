from django.urls import re_path
from django.views.generic.base import RedirectView

from kitsune.gallery import views
from kitsune.sumo.views import redirect_to

urlpatterns = [
    re_path(r"^$", redirect_to, {"url": "gallery.gallery"}, name="gallery.home"),
    re_path(r"^async$", views.gallery_async, name="gallery.async"),
    re_path(r"^images$", views.gallery, name="gallery.gallery"),
    # Keeps old search links working now that the gallery page searches.
    re_path(
        r"^images/search$",
        RedirectView.as_view(pattern_name="gallery.gallery", permanent=True, query_string=True),
        name="gallery.search",
    ),
    re_path(r"^images/upload$", views.upload, name="gallery.upload"),
    re_path(r"^images/cancel_draft$", views.cancel_draft, name="gallery.cancel_draft"),
    re_path(r"^image/upload_async$", views.upload_async, name="gallery.upload_async"),
    re_path(
        r"^image/(?P<media_id>\d+)/delete$",
        views.delete_media,
        name="gallery.delete_media",
    ),
    re_path(
        r"^image/(?P<media_id>\d+)/edit$",
        views.edit_media,
        name="gallery.edit_media",
    ),
    re_path(r"^image/(?P<media_id>\d+)$", views.media, name="gallery.media"),
]
