from django.conf import settings
from django.contrib import admin
from django.contrib.auth import views as auth_views
from django.urls import path, include

from kino import auth_views as kino_auth_views

# Zamiast include('django.contrib.auth.urls') wystawiamy tylko to, czego używamy.
urlpatterns = [
    path(settings.ADMIN_URL, admin.site.urls),
    path('', include('kino.urls')),
    path('accounts/password_reset/', kino_auth_views.ThrottledPasswordResetView.as_view(), name='password_reset'),
    path('accounts/password_reset/done/',
         auth_views.PasswordResetDoneView.as_view(template_name='registration/password_reset_done.html'),
         name='password_reset_done'),
    path('accounts/reset/<uidb64>/<token>/', kino_auth_views.LoggedPasswordResetConfirmView.as_view(),
         name='password_reset_confirm'),
    path('accounts/reset/done/',
         auth_views.PasswordResetCompleteView.as_view(template_name='registration/password_reset_complete.html'),
         name='password_reset_complete'),
    path('accounts/password_change/', kino_auth_views.SessionAwarePasswordChangeView.as_view(),
         name='password_change'),
    path('accounts/password_change/done/',
         auth_views.PasswordChangeDoneView.as_view(template_name='registration/password_change_done.html'),
         name='password_change_done'),
]

handler403 = 'kino.views.permission_denied'
