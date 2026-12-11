from django.urls import path
from . import views

app_name = 'vacios'

urlpatterns = [
    path('', views.vacios_dashboard_view, name='dashboard'),
    path('<int:pk>/', views.vacio_detalle_view, name='vacio_detalle'),
]
