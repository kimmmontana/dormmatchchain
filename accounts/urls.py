from django.contrib.auth.views import LogoutView
from django.urls import path

from . import views

urlpatterns = [
    path('login/', views.CustomLoginView.as_view(), name='login'),
    path('signup/', views.SignUpView.as_view(), name='signup'),
    path('logout/', LogoutView.as_view(), name='logout'),
    path('wallet/challenge/', views.wallet_challenge, name='wallet_challenge'),
    path('wallet/verify/', views.wallet_verify, name='wallet_verify'),
]
