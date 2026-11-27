from django.contrib import admin
from django.urls import path
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView
from rest_framework_simplejwt.views import TokenRefreshView

from accounts import views as accounts
from warehouse import views as wh

urlpatterns = [
    path("", wh.root),
    path("health/", wh.health),
    path("admin/", admin.site.urls),
    # Auth
    path("api/auth/login/", accounts.LoginView.as_view()),
    path("api/auth/refresh/", TokenRefreshView.as_view()),
    path("api/auth/logout/", accounts.LogoutView.as_view()),
    path("api/auth/me/", accounts.MeView.as_view()),
    # Warehouse
    path("api/warehouse/", wh.WarehouseView.as_view()),
    path("api/pallets/", wh.PalletListView.as_view()),
    path("api/pallets/load/", wh.LoadView.as_view()),
    path("api/pallets/<int:pk>/", wh.PalletDetailView.as_view()),
    path("api/locations/<str:code>/unload/", wh.UnloadView.as_view()),
    path("api/movements/", wh.MovementListView.as_view()),
    path("api/shuttle/", wh.ShuttleView.as_view()),
    path("api/dashboard/summary/", wh.DashboardSummaryView.as_view()),
    path("api/dashboard/history/", wh.DashboardHistoryView.as_view()),
    # Users (admin)
    path("api/users/", accounts.UserListCreateView.as_view()),
    path("api/users/<int:pk>/", accounts.UserDetailView.as_view()),
    path("api/users/<int:pk>/reset-password/", accounts.ResetPasswordView.as_view()),
    # OpenAPI
    path("api/schema/", SpectacularAPIView.as_view(), name="schema"),
    path("api/docs/", SpectacularSwaggerView.as_view(url_name="schema")),
]
