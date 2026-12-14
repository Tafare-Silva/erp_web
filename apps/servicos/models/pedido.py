from decimal import Decimal
from django.db import models

from apps.cadastros.models import MovimentacaoEstoque, Pessoa, TipoPagamento


class PedidoVenda(models.Model):
    SITUACAO_CHOICES = [
        ('RASCUNHO', 'Rascunho'),
        ('CONFIRMADO', 'Confirmado'),
        ('CANCELADO', 'Cancelado'),
    ]

    ORIGEM_CHOICES = [
        ('ORCAMENTO', 'Orçamento'),
        ('OS', 'Ordem de Serviço'),
        ('PDV', 'PDV'),
        ('MANUAL', 'Manual'),
    ]

    CONDICAO_CHOICES = [
        ('AV', 'À Vista'),
        ('AP', 'À Prazo'),
    ]

    MODALIDADE_FRETE_CHOICES = [
        (0, '0 - Por conta do Emitente (CIF)'),
        (1, '1 - Por conta do Destinatário (FOB)'),
        (2, '2 - Por conta de Terceiros'),
        (9, '9 - Sem Frete / Retirada'),
    ]

    pk_chave = models.AutoField(primary_key=True, verbose_name='Código')
    movimentacao = models.OneToOneField(
        MovimentacaoEstoque, on_delete=models.CASCADE,
        related_name='pedido', verbose_name='Movimentação'
    )
    situacao = models.CharField(
        max_length=20, choices=SITUACAO_CHOICES, default='RASCUNHO', verbose_name='Situação'
    )
    origem = models.CharField(
        max_length=20, choices=ORIGEM_CHOICES, default='MANUAL', verbose_name='Origem'
    )
    orcamento = models.OneToOneField(
        'servicos.Orcamento', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='pedido', verbose_name='Orçamento'
    )
    ordem_servico = models.OneToOneField(
        'servicos.OrdemServico', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='pedido', verbose_name='Ordem de Serviço'
    )

    # Condições comerciais detalhadas
    forma_pagamento = models.ForeignKey(
        TipoPagamento, on_delete=models.SET_NULL, null=True, blank=True,
        verbose_name='Forma de Pagamento'
    )
    condicao_pagamento = models.CharField(
        max_length=2, choices=CONDICAO_CHOICES, default='AV', verbose_name='Condição'
    )
    parcelas = models.PositiveIntegerField(default=1, verbose_name='Parcelas')
    primeiro_vencimento = models.DateField(null=True, blank=True, verbose_name='1º Vencimento')
    intervalo_dias = models.PositiveIntegerField(default=30, verbose_name='Intervalo (dias)')

    # Transporte / Entrega
    frete = models.DecimalField(max_digits=14, decimal_places=2, default=Decimal('0.00'), verbose_name='Frete')
    modalidade_frete = models.IntegerField(
        choices=MODALIDADE_FRETE_CHOICES, default=9, verbose_name='Modalidade do Frete'
    )
    transportadora = models.ForeignKey(
        Pessoa, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='pedidos_transportados', verbose_name='Transportadora'
    )
    data_entrega_prevista = models.DateField(null=True, blank=True, verbose_name='Previsão de Entrega')

    observacoes = models.TextField(blank=True, default='', verbose_name='Observações (Impressas no Pedido)')
    observacoes_internas = models.TextField(blank=True, default='', verbose_name='Observações Internas')

    confirmado_em = models.DateTimeField(null=True, blank=True, verbose_name='Confirmado em')
    cancelado_em = models.DateTimeField(null=True, blank=True, verbose_name='Cancelado em')
    usuario_criacao = models.ForeignKey(
        'auth.User', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='pedidos_criados', verbose_name='Usuário'
    )
    data_criacao = models.DateTimeField(auto_now_add=True, verbose_name='Criado em')

    class Meta:
        db_table = 'servicos_pedido_venda'
        verbose_name = 'Pedido de Venda'
        verbose_name_plural = 'Pedidos de Venda'
        ordering = ['-pk_chave']

    def __str__(self):
        return f'Pedido #{self.pk_chave} - {self.movimentacao.pessoa.nome}'

    @property
    def numero_formatado(self):
        return f'PV-{self.pk_chave:05d}'

    @property
    def subtotal_itens(self):
        return abs(self.movimentacao.vr_total_bruto or Decimal('0.00'))

    @property
    def total(self):
        return abs(self.movimentacao.vr_total_liquido or Decimal('0.00'))

    @property
    def pode_editar(self):
        return self.situacao == 'RASCUNHO'

    @property
    def pode_confirmar(self):
        return self.situacao == 'RASCUNHO'

    @property
    def pode_cancelar(self):
        return self.situacao in ('RASCUNHO', 'CONFIRMADO')
