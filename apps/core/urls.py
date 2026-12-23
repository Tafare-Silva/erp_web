"""
URLs do Core.
"""

from django.urls import path
from .views import HomeView
from . import views_seguranca, views_portal, views_pwa

app_name = 'core'

urlpatterns = [
    path('', HomeView.as_view(), name='home'),
    # PWA Infraestrutura
    path('manifest.json', views_pwa.manifest_json_view, name='manifest_json'),
    path('sw.js', views_pwa.service_worker_view, name='service_worker'),
    path('offline/', views_pwa.offline_view, name='offline'),
    # App Mobile Profissional (/m/)
    path('m/', views_pwa.mobile_home_view, name='mobile_home'),
    path('m/condicional/', views_pwa.mobile_condicional_view, name='mobile_condicional'),
    path('m/condicionais/', views_pwa.mobile_condicionais_list_view, name='mobile_condicionais_list'),
    path('m/pedido/', views_pwa.mobile_pedido_view, name='mobile_pedido'),
    path('m/pedidos/', views_pwa.mobile_pedidos_list_view, name='mobile_pedidos_list'),
    path('m/os/', views_pwa.mobile_os_list_view, name='mobile_os_list'),
    path('m/os/<int:pk>/', views_pwa.mobile_os_detail_view, name='mobile_os_detail'),
    path('m/financeiro/', views_pwa.mobile_financeiro_view, name='mobile_financeiro'),
    path('m/financeiro/titulo/<int:pk>/', views_pwa.mobile_titulo_detail_view, name='mobile_titulo_detail'),
    # Segurança & Auditoria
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
