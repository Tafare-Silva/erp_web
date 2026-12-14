from django.contrib import admin
from .models import (
    CertificadoDigital,
    ClassificacaoTributariaRTC,
    LoteNFe,
    NFe,
    NFeDuplicata,
    NFeEvento,
    NFeInutilizacao,
    NFeItem,
    NFePagamento,
    NFSe,
    ServicoFiscal,
    TabelaAliquotaRTC,
)


class NFeItemInline(admin.TabularInline):
    model = NFeItem
    extra = 0
    readonly_fields = [
        'numero_item', 'codigo_produto', 'nome', 'ncm', 'cfop',
        'quantidade', 'valor_unitario', 'valor_total',
        'cst_icms', 'csosn', 'valor_icms', 'valor_icms_st',
        'cst_ibs_cbs', 'c_class_trib', 'valor_ibs', 'valor_cbs', 'valor_is',
    ]
    can_delete = False


class NFePagamentoInline(admin.TabularInline):
    model = NFePagamento
    extra = 0
    readonly_fields = ['ind_pag', 'forma_pagamento', 'valor']


class NFeDuplicataInline(admin.TabularInline):
    model = NFeDuplicata
    extra = 0
    readonly_fields = ['numero', 'data_vencimento', 'valor']


class NFeEventoInline(admin.TabularInline):
    model = NFeEvento
    extra = 0
    readonly_fields = ['tipo', 'sequencia', 'codigo_status', 'data_evento', 'protocolo', 'justificativa']


@admin.register(CertificadoDigital)
class CertificadoDigitalAdmin(admin.ModelAdmin):
    list_display = ['empresa', 'cnpj', 'tipo', 'validade_inicio', 'validade_fim', 'ativo']
    list_filter = ['tipo', 'ativo']
    search_fields = ['cnpj', 'empresa__nome_fantasia']


@admin.register(ClassificacaoTributariaRTC)
class ClassificacaoTributariaRTCAdmin(admin.ModelAdmin):
    list_display = ['cst', 'c_class_trib', 'descricao', 'p_red_ibs', 'p_red_cbs', 'ind_tributado', 'ativo']
    list_filter = ['cst', 'ind_tributado', 'ativo']
    search_fields = ['cst', 'c_class_trib', 'descricao']


@admin.register(TabelaAliquotaRTC)
class TabelaAliquotaRTCAdmin(admin.ModelAdmin):
    list_display = ['ano_vigencia', 'uf', 'codigo_ibge_municipio', 'aliquota_cbs', 'aliquota_ibs_uf', 'aliquota_ibs_mun', 'ativo']
    list_filter = ['ano_vigencia', 'uf', 'ativo']


@admin.register(LoteNFe)
class LoteNFeAdmin(admin.ModelAdmin):
    list_display = ['numero_lote', 'empresa', 'status', 'data_criacao', 'protocolo']
    list_filter = ['status']
    search_fields = ['numero_lote', 'protocolo']


@admin.register(NFeInutilizacao)
class NFeInutilizacaoAdmin(admin.ModelAdmin):
    list_display = ['empresa', 'modelo', 'serie', 'ano', 'numero_inicial', 'numero_final', 'status', 'protocolo', 'data_inutilizacao']
    list_filter = ['modelo', 'status', 'ano']
    search_fields = ['protocolo', 'justificativa']


@admin.register(NFe)
class NFeAdmin(admin.ModelAdmin):
    list_display = [
        'numero', 'serie', 'destinatario', 'modelo', 'status', 'em_contingencia',
        'valor_total', 'valor_ibs', 'valor_cbs', 'data_emissao', 'protocolo',
    ]
    list_filter = ['status', 'modelo', 'tipo_emissao', 'tipo_operacao', 'em_contingencia']
    search_fields = ['chave_acesso', 'numero', 'destinatario__nome', 'protocolo']
    date_hierarchy = 'data_emissao'
    inlines = [NFeItemInline, NFePagamentoInline, NFeDuplicataInline, NFeEventoInline]
    readonly_fields = [
        'chave_acesso', 'protocolo', 'data_emissao', 'data_envio',
        'data_autorizacao', 'xml_enviado', 'xml_retorno', 'xml_autorizado',
    ]

    fieldsets = (
        ('Identificação', {
            'fields': ('empresa', 'movimentacao', 'destinatario', 'modelo',
                       'serie', 'numero', 'chave_acesso', 'status', 'em_contingencia')
        }),
        ('Configuração', {
            'fields': ('tipo_emissao', 'natureza_operacao', 'id_dest', 'finalidade',
                       'consumo_final', 'presenca_comprador', 'ind_intermed', 'c_mun_fg_ibs')
        }),
        ('Valores (Tributos Legados)', {
            'fields': ('valor_total', 'valor_total_produtos', 'valor_frete',
                       'valor_seguro', 'valor_desconto', 'valor_outras_despesas',
                       'valor_base_calculo_icms', 'valor_icms', 'valor_icms_deson', 'valor_fcp',
                       'valor_base_calculo_icms_st', 'valor_icms_st', 'valor_fcp_st',
                       'valor_icms_uf_dest', 'valor_fcp_uf_dest',
                       'valor_ipi', 'valor_pis', 'valor_cofins', 'valor_troco')
        }),
        ('Reforma Tributária (IBS / CBS / IS)', {
            'fields': ('valor_bc_ibs_cbs', 'valor_ibs_uf', 'valor_ibs_mun',
                       'valor_ibs', 'valor_cbs', 'valor_is', 'valor_nf_tot')
        }),
        ('SEFAZ', {
            'fields': ('protocolo', 'mensagem_retorno', 'codigo_erro',
                       'data_envio', 'data_autorizacao', 'xml_autorizado', 'xml_enviado', 'xml_retorno')
        }),
        ('Cancelamento / Contingência', {
            'fields': ('data_cancelamento', 'justificativa_cancelamento',
                       'dh_contingencia', 'justificativa_contingencia')
        }),
        ('Informações', {
            'fields': ('informacoes_adicionais',)
        }),
    )


@admin.register(ServicoFiscal)
class ServicoFiscalAdmin(admin.ModelAdmin):
    list_display = ['codigo', 'c_trib_nac', 'descricao', 'aliquota_iss', 'iss_retido_padrao', 'ativo']
    list_filter = ['iss_retido_padrao', 'ativo']
    search_fields = ['codigo', 'c_trib_nac', 'descricao']


@admin.register(NFSe)
class NFSeAdmin(admin.ModelAdmin):
    list_display = ['numero_dps', 'numero_nfse', 'tomador', 'status', 'valor_servicos', 'valor_iss', 'valor_liquido', 'data_emissao']
    list_filter = ['status', 'ambiente', 'iss_retido']
    search_fields = ['chave_acesso', 'numero_nfse', 'tomador__nome', 'discriminacao']
    readonly_fields = ['id_dps', 'chave_acesso', 'numero_nfse', 'data_emissao', 'data_autorizacao', 'xml_dps_enviado', 'xml_nfse_autorizada']
