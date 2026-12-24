from django.urls import path
from . import views, views_nfse, views_devolucao_pacote, views_dfe

app_name = 'fiscal'

urlpatterns = [
    path('nfe/', views.NFeListView.as_view(), name='nfe_list'),
    path('nfe/novo/', views.nfe_create, name='nfe_create'),
    path('nfe/<int:pk>/', views.NFeDetailView.as_view(), name='nfe_detail'),
    path('nfe/<int:pk>/editar/', views.nfe_edit, name='nfe_edit'),
    path('nfe/<int:pk>/autorizar/', views.nfe_autorizar, name='nfe_autorizar'),
    path('nfe/<int:pk>/cancelar/', views.nfe_cancelar, name='nfe_cancelar'),
    path('nfe/<int:pk>/cce/', views.nfe_cce, name='nfe_cce'),
    path('nfe/<int:pk>/xml/', views.nfe_download_xml, name='nfe_download_xml'),
    path('nfe/<int:nfe_pk>/devolucao/', views_devolucao_pacote.devolucao_venda_view, name='nfe_devolucao_venda'),
    path('entrada/<int:mov_pk>/devolucao/', views_devolucao_pacote.devolucao_entrada_view, name='nfe_devolucao_entrada'),
    path('pacote-contador/', views_devolucao_pacote.pacote_contador_view, name='pacote_contador'),
    # Notas Destinadas (SEFAZ DistribuicaoDFe & Manifestação)
    path('destinadas/', views_dfe.dfe_destinadas_list, name='dfe_destinadas_list'),
    path('destinadas/buscar/', views_dfe.dfe_buscar_sefaz, name='dfe_buscar_sefaz'),
    path('destinadas/<int:pk>/manifestar/', views_dfe.dfe_manifestar, name='dfe_manifestar'),
    path('destinadas/<int:pk>/xml/', views_dfe.dfe_baixar_xml, name='dfe_baixar_xml'),
    path('destinadas/<int:pk>/importada/', views_dfe.dfe_marcar_importada, name='dfe_marcar_importada'),
    path('nfe/<int:pk>/danfe/', views.nfe_danfe, name='nfe_danfe'),
    path('nfe/<int:pk>/simular-autorizar/', views.nfe_simular_autorizar, name='nfe_simular_autorizar'),
    path('api/buscar-clientes/', views.api_buscar_clientes, name='api_buscar_clientes'),
    path('api/buscar-transportadoras/', views.api_buscar_transportadoras, name='api_buscar_transportadoras'),
    path('api/buscar-produtos-fiscal/', views.api_buscar_produtos_fiscal, name='api_buscar_produtos_fiscal'),
    path('nfe/enviar-lote/', views.nfe_enviar_lote, name='nfe_enviar_lote'),
    path('nfe/consultar/<int:pk>/', views.nfe_consultar_status, name='nfe_consultar_status'),
    path('nfe/<int:pk>/reabrir/', views.nfe_reabrir, name='nfe_reabrir'),
    path('nfe/testar-sefaz/', views.nfe_testar_sefaz, name='nfe_testar_sefaz'),

    path('certificados/', views.CertificadoListView.as_view(), name='certificado_list'),
    path('certificados/novo/', views.certificado_create, name='certificado_create'),
    path('certificados/<int:pk>/', views.certificado_detail, name='certificado_detail'),

    path('api/buscar-venda/', views.api_buscar_venda, name='api_buscar_venda'),
    path('api/emitir-nfe/', views.api_emitir_nfe, name='api_emitir_nfe'),
    path('api/parse-certificado/', views.api_parse_certificado, name='api_parse_certificado'),

    path('nfe/novo/manual/', views.nfe_create_manual, name='nfe_create_manual'),
    path('venda/<int:pk>/emitir-nfe/', views.emitir_nfe_da_venda, name='emitir_nfe_da_venda'),

    path('inutilizacoes/', views.nfe_inutilizar, name='nfe_inutilizar'),
    path('nfe/<int:pk>/contingencia/', views.nfce_contingencia, name='nfce_contingencia'),
    path('contingencias/retransmitir/', views.nfce_retransmitir_contingencias, name='nfce_retransmitir_contingencias'),

    # NFS-e (Padrão Nacional)
    path('nfse/', views_nfse.nfse_list, name='nfse_list'),
    path('nfse/nova/', views_nfse.nfse_create, name='nfse_create'),
    path('nfse/consultar-municipio/', views_nfse.nfse_consultar_municipio, name='nfse_consultar_municipio'),
    path('nfse/<int:pk>/', views_nfse.nfse_detail, name='nfse_detail'),
    path('nfse/<int:pk>/emitir/', views_nfse.nfse_emitir, name='nfse_emitir'),
    path('nfse/<int:pk>/importar-portal/', views_nfse.nfse_importar_portal, name='nfse_importar_portal'),
    path('nfse/<int:pk>/cancelar/', views_nfse.nfse_cancelar, name='nfse_cancelar'),
    path('nfse/<int:pk>/danfse/', views_nfse.nfse_danfse, name='nfse_danfse'),
    path('nfse/<int:pk>/xml/', views_nfse.nfse_xml, name='nfse_xml'),
    path('nfse/<int:pk>/email/', views_nfse.nfse_email, name='nfse_email'),
    path('os/<int:os_pk>/emitir-nfse/', views_nfse.nfse_da_os, name='nfse_da_os'),
]
