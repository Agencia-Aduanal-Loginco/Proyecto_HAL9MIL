from django.urls import path
from . import views, webhook

app_name = 'vacios'

urlpatterns = [
    path('', views.vacios_dashboard_view, name='dashboard'),
    path('metricas/', views.vacios_dashboard_metricas_view, name='metricas'),
    path('<int:pk>/', views.vacio_detalle_view, name='vacio_detalle'),
    path('inbound/', webhook.sendgrid_inbound_webhook, name='inbound_webhook'),
]
