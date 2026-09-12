from django.urls import path

from . import views

urlpatterns = [
    path("brands/", views.BrandListView.as_view(), name="brand-list"),
    path("upload-configs/", views.UploadConfigListView.as_view(), name="upload-config-list"),
    path(
        "gross-earning-rates/",
        views.GrossEarningRateListView.as_view(),
        name="gross-earning-rate-list",
    ),
    path(
        "gross-earning-rates/preview/",
        views.GrossEarningRatePreviewView.as_view(),
        name="gross-earning-rate-preview",
    ),
    path(
        "gross-earning-rates/change/",
        views.GrossEarningRateChangeView.as_view(),
        name="gross-earning-rate-change",
    ),
    path(
        "gross-earning-rates/<int:rate_id>/",
        views.GrossEarningRateDetailView.as_view(),
        name="gross-earning-rate-detail",
    ),
]
