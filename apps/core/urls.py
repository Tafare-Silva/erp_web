"""
URLs do Core.
"""

from django.urls import path
from .views import HomeView
from . import views_seguranca, views_portal

app_name = 'core'

urlpatterns = [
    path('', HomeView.as_view(), name='home'),
    path('seguranca/perfis/', views_seguranca.seguranca_perfis_view, name='seguranca_perfis'),
    path('seguranca/perfis/salvar/', views_seguranca.perfil_salvar_view, name='perfil_salvar'),
    path('seguranca/usuarios/salvar/', views_seguranca.usuario_salvar_view, name='usuario_salvar'),
    path('seguranca/auditoria/', views_seguranca.auditoria_list_view, name='auditoria_list'),
    # Portal Público do Cliente (link único via WhatsApp, sem senha)
    path('portal/os/<str:token>/', views_portal.portal_os_view, name='portal_os'),
    path('portal/orcamento/<str:token>/', views_portal.portal_orcamento_view, name='portal_orcamento'),
    path('portal/danfe/<str:token>/', views_portal.portal_danfe_pdf, name='portal_danfe_pdf'),
    path('portal/danfse/<str:token>/', views_portal.portal_danfse_pdf, name='portal_danfse_pdf'),
    path('portal/boleto/<str:token>/', views_portal.portal_boleto_pdf, name='portal_boleto_pdf'),
]
