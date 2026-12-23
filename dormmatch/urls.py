from django.urls import path
from .views import HomePageView, WaitlistPageView, SolodormPageView, AboutusPageView, SoloDormDetailView, SuccessPageView, BookingStatusListView, WaitlistDormDetailView
from . import escrow_views

urlpatterns = [
    path("", HomePageView.as_view(), name="home"),
    path("waitlist/", WaitlistPageView.as_view(), name="waitlist"),
    path("waitlist/<int:pk>/", WaitlistDormDetailView.as_view(), name="waitlist_detail"),
    path("solodorm/", SolodormPageView.as_view(), name="solodorm"), 
    path("aboutus/", AboutusPageView.as_view(), name="aboutus"), 
    path('solodorm/<int:pk>/', SoloDormDetailView.as_view(), name='solo_detail'),
    path("success/", SuccessPageView.as_view(template_name="success.html"), name="success"),
    path('booking-status/', BookingStatusListView.as_view(), name='booking-status'),
    # DormEscrow (phase 5): the browser submits; these verify the tx hash on Stellar.
    path('escrow/pods/<int:pk>/hold/', escrow_views.hold_seat, name='escrow_hold_seat'),
    path('escrow/bookings/<int:pk>/deposit/', escrow_views.confirm_deposit, name='escrow_confirm_deposit'),
    path('escrow/bookings/<int:pk>/refund/', escrow_views.confirm_refund, name='escrow_confirm_refund'),
    path('escrow/rooms/<int:pk>/open-pod/', escrow_views.confirm_open_pod, name='escrow_open_pod'),
    path('escrow/pods/<int:pk>/release/', escrow_views.confirm_release, name='escrow_release'),
    path('escrow/pods/<int:pk>/cancel/', escrow_views.confirm_cancel, name='escrow_cancel'),
    path('operator/pods/', escrow_views.operator_pods, name='operator_pods'),
    path('escrow/monitor/run/', escrow_views.monitor_run, name='escrow_monitor_run'),
    path('feedback/', escrow_views.submit_feedback, name='tester_feedback'),
    path('operator/progress/', escrow_views.operator_progress, name='operator_progress'),
    path('operator/transactions.csv', escrow_views.transactions_csv, name='transactions_csv'),
    path('operator/feedback.csv', escrow_views.feedback_csv, name='feedback_csv'),
]

