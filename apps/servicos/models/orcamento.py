from decimal import Decimal

from django.db import models
from django.utils import timezone

from apps.cadastros.models import Pessoa, Produto, ProdutoVariacao, TipoPagamento

ZERO = Decimal('0.00')


class Orcamento(models.Model):
    SITUACAO_CHOICES = [
        ('RASCUNHO', 'Rascunho'),
        ('ENVIADO', 'Enviado'),
        ('APROVADO', 'Aprovado'),
        ('REPROVADO', 'Reprovado'),
        ('EXPIRADO', 'Expirado'),
        ('CONVERTIDO', 'Convertido'),
    ]

    CONDICAO_CHOICES = [
        ('AV', 'À Vista'),
        ('AP', 'À Prazo'),
    ]

    TIPO_DESCONTO_CHOICES = [
        ('R$', 'R$'),
        ('%', '%'),
    ]

    MODALIDADE_FRETE_CHOICES = [
        ('9', 'Sem frete'),
        ('0', 'Contratação do emitente'),
        ('1', 'Contratação do destinatário'),
        ('2', 'Contratação de terceiros'),
    ]

    pk_chave = models.AutoField(primary_key=True, verbose_name='Código')
    numero = models.CharField(max_length=20, unique=True, editable=False, verbose_name='Número')
    pessoa = models.ForeignKey(
        Pessoa, on_delete=models.PROTECT, null=True, blank=True,
        related_name='orcamentos', verbose_name='Cliente'
    )
    cliente_nao_identificado = models.BooleanField(
        default=False, verbose_name='Cliente não identificado'
    )
    nome_cliente = models.CharField(max_length=255, blank=True, null=True, verbose_name='Nome do cliente')
    cpf_cnpj_cliente = models.CharField(max_length=18, blank=True, null=True, verbose_name='CPF/CNPJ do cliente')
    vendedor = models.ForeignKey(
        Pessoa, on_delete=models.PROTECT, null=True, blank=True,
        related_name='orcamentos_vendidos', limit_choices_to={'vendedor': True},
        verbose_name='Vendedor'
    )
    data_emissao = models.DateField(default=timezone.localdate, verbose_name='Data de emissão')
    data_validade = models.DateField(null=True, blank=True, verbose_name='Data de validade')
    situacao = models.CharField(
        max_length=20, choices=SITUACAO_CHOICES, default='RASCUNHO', verbose_name='Situação'
    )
    forma_pagamento = models.ForeignKey(
        TipoPagamento, on_delete=models.PROTECT, null=True, blank=True,
        verbose_name='Forma de pagamento'
    )
    condicao_pagamento = models.CharField(
        max_length=2, choices=CONDICAO_CHOICES, default='AV', verbose_name='Condição de pagamento'
    )
    parcelas = models.PositiveIntegerField(default=1, verbose_name='Parcelas')
    primeiro_vencimento = models.DateField(null=True, blank=True, verbose_name='Primeiro vencimento')
    intervalo_dias = models.PositiveIntegerField(default=30, verbose_name='Intervalo entre parcelas (dias)')
    desconto_total = models.DecimalField(
        max_digits=14, decimal_places=2, default=0, verbose_name='Desconto no total'
    )
    tipo_desconto_total = models.CharField(
        max_length=2, choices=TIPO_DESCONTO_CHOICES, default='R$', verbose_name='Tipo de desconto'
    )
    acrescimo_total = models.DecimalField(
        max_digits=14, decimal_places=2, default=0, verbose_name='Acréscimo total'
    )
    frete = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='Valor do frete')
    modalidade_frete = models.CharField(
        max_length=1, choices=MODALIDADE_FRETE_CHOICES, default='9', verbose_name='Modalidade do frete'
    )
    transportadora = models.ForeignKey(
        Pessoa, on_delete=models.PROTECT, null=True, blank=True,
        related_name='orcamentos_transportados', limit_choices_to={'transportador': True},
        verbose_name='Transportadora'
    )
    observacoes = models.TextField(blank=True, null=True, verbose_name='Observações')
    observacoes_internas = models.TextField(blank=True, null=True, verbose_name='Observações internas')
    enviado_em = models.DateTimeField(null=True, blank=True, verbose_name='Enviado em')
    aprovado_em = models.DateTimeField(null=True, blank=True, verbose_name='Aprovado em')
    convertido_em = models.DateTimeField(null=True, blank=True, verbose_name='Convertido em')
    usuario_criacao = models.ForeignKey(
        'auth.User', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='orcamentos_criados', verbose_name='Usuário'
    )
    data_criacao = models.DateTimeField(auto_now_add=True, verbose_name='Criado em')
    data_alteracao = models.DateTimeField(auto_now=True, verbose_name='Alterado em')

    class Meta:
        db_table = 'servicos_orcamento'
        verbose_name = 'Orçamento'
        verbose_name_plural = 'Orçamentos'
        ordering = ['-pk_chave']

    def __str__(self):
        return f'{self.numero} - {self.cliente_nome}'

    @property
    def cliente_nome(self):
        if self.pessoa_id:
            return self.pessoa.nome
        return self.nome_cliente or 'Consumidor'

    @property
    def cliente_documento(self):
        if self.pessoa_id:
            return self.pessoa.cpf_cnpj or ''
        return self.cpf_cnpj_cliente or ''

    @property
    def subtotal(self):
        return sum((item.vr_total for item in self.itens.all()), ZERO)

    @property
    def desconto_calculado(self):
        if self.tipo_desconto_total == '%':
            return (self.subtotal * self.desconto_total / Decimal('100')).quantize(Decimal('0.01'))
        return self.desconto_total

    @property
    def total(self):
        return (self.subtotal + self.acrescimo_total + self.frete - self.desconto_calculado).quantize(Decimal('0.01'))

    @property
    def vencido(self):
        return bool(self.data_validade and self.data_validade < timezone.localdate())

    @property
    def pode_converter(self):
        return self.situacao == 'APROVADO' and not self.vencido and not hasattr(self, 'pedido')


class ItemOrcamento(models.Model):
    orcamento = models.ForeignKey(
        Orcamento, on_delete=models.CASCADE, related_name='itens', verbose_name='Orçamento'
    )
    produto = models.ForeignKey(
        Produto, on_delete=models.PROTECT, related_name='itens_orcamento', verbose_name='Produto'
    )
    variacao = models.ForeignKey(
        ProdutoVariacao, on_delete=models.PROTECT, null=True, blank=True,
        related_name='itens_orcamento', verbose_name='Variação'
    )
    descricao = models.CharField(max_length=255, verbose_name='Descrição')
    unidade = models.CharField(max_length=20, blank=True, null=True, verbose_name='Unidade')
    quantidade = models.DecimalField(max_digits=14, decimal_places=4, default=1, verbose_name='Quantidade')
    vr_unitario = models.DecimalField(max_digits=14, decimal_places=4, default=0, verbose_name='Valor unitário')
    vr_desconto = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='Desconto')
    vr_acrescimo = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='Acréscimo')
    vr_total = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='Total')
    ordem = models.PositiveIntegerField(default=0, verbose_name='Ordem')
    observacao = models.TextField(blank=True, null=True, verbose_name='Observação')

    class Meta:
        db_table = 'servicos_item_orcamento'
        verbose_name = 'Item de Orçamento'
        verbose_name_plural = 'Itens de Orçamento'
        ordering = ['ordem', 'id']

    def __str__(self):
        return f'{self.descricao} ({self.quantidade})'

    def save(self, *args, **kwargs):
        if self.produto_id:
            if not self.descricao:
                self.descricao = self.produto.nome
            if not self.unidade and self.produto.unidade_venda_id:
                self.unidade = self.produto.unidade_venda.nome
        if not self.vr_unitario and self.produto_id:
            if self.variacao_id and self.variacao.preco_venda is not None:
                self.vr_unitario = self.variacao.preco_venda
            else:
                self.vr_unitario = self.produto.preco_venda
        self.vr_total = (
            self.quantidade * self.vr_unitario - self.vr_desconto + self.vr_acrescimo
        ).quantize(Decimal('0.01'))
        super().save(*args, **kwargs)
