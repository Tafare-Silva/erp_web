from django.contrib import admin

from .models import (
    ItemOrcamento,
    ItemOrdemServico,
    Orcamento,
    OrdemServico,
    OrdemServicoAnexo,
    OrdemServicoEvento,
    PedidoVenda,
    SequenciaDocumento,
)


class ItemOrcamentoInline(admin.TabularInline):
    model = ItemOrcamento
    extra = 0


@admin.register(Orcamento)
class OrcamentoAdmin(admin.ModelAdmin):
    list_display = ('numero', 'cliente_nome', 'data_emissao', 'data_validade', 'situacao', 'total')
    list_filter = ('situacao', 'data_emissao')
    search_fields = ('numero', 'pessoa__nome', 'nome_cliente', 'cpf_cnpj_cliente')
    readonly_fields = ('numero', 'convertido_em', 'data_criacao', 'data_alteracao')
    inlines = [ItemOrcamentoInline]


class ItemOrdemServicoInline(admin.TabularInline):
    model = ItemOrdemServico
    extra = 0


class OrdemServicoEventoInline(admin.TabularInline):
    model = OrdemServicoEvento
    extra = 0
    readonly_fields = ('situacao_anterior', 'situacao_nova', 'descricao', 'usuario', 'data')


class OrdemServicoAnexoInline(admin.TabularInline):
    model = OrdemServicoAnexo
    extra = 0


@admin.register(OrdemServico)
class OrdemServicoAdmin(admin.ModelAdmin):
    list_display = ('numero', 'cliente_nome', 'equipamento_descricao', 'situacao', 'tecnico', 'data_abertura')
    list_filter = ('situacao', 'tipo', 'equipamento_tipo', 'garantia')
    search_fields = ('numero', 'pessoa__nome', 'numero_serie', 'marca', 'modelo', 'veiculo__placa')
    readonly_fields = (
        'numero', 'data_abertura', 'data_conclusao', 'data_entrega',
        'data_criacao', 'data_alteracao',
    )
    inlines = [ItemOrdemServicoInline, OrdemServicoEventoInline, OrdemServicoAnexoInline]


@admin.register(PedidoVenda)
class PedidoVendaAdmin(admin.ModelAdmin):
    list_display = ('pk_chave', 'situacao', 'origem', 'pessoa_nome', 'total_pedido', 'data_criacao')
    list_filter = ('situacao', 'origem')
    search_fields = ('movimentacao__pessoa__nome', 'orcamento__numero', 'ordem_servico__numero')
    readonly_fields = ('data_criacao',)

    @admin.display(description='Cliente')
    def pessoa_nome(self, obj):
        return obj.movimentacao.pessoa.nome

    @admin.display(description='Total')
    def total_pedido(self, obj):
        return obj.total


@admin.register(SequenciaDocumento)
class SequenciaDocumentoAdmin(admin.ModelAdmin):
    list_display = ('tipo', 'ano', 'ultimo_numero')
    list_filter = ('tipo', 'ano')
