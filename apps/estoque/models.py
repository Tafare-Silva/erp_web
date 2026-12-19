"""
Models de Estoque - Reutiliza models do app cadastros e define Inventário/Balanço.
"""
from decimal import Decimal
from django.contrib.auth.models import User
from django.db import models

from apps.cadastros.models import (
    LocalEstoque,
    SaldoEstoque,
    MovimentacaoEstoque,
    ItemMovimentacaoEstoque,
    TipoMovimentacao,
    Produto,
)


class InventarioEstoque(models.Model):
    """Sessão de contagem física / balanço de estoque por local."""
    STATUS_CHOICES = [
        ('ABERTO', 'Em Contagem'),
        ('CONCLUIDO', 'Concluído (Ajustado)'),
        ('CANCELADO', 'Cancelado'),
    ]

    codigo = models.CharField(max_length=20, unique=True, verbose_name='Código')
    local = models.ForeignKey(
        LocalEstoque, on_delete=models.PROTECT,
        related_name='inventarios', verbose_name='Local de Estoque'
    )
    status = models.CharField(
        max_length=15, choices=STATUS_CHOICES, default='ABERTO', verbose_name='Status'
    )
    observacao = models.CharField(max_length=255, blank=True, default='', verbose_name='Observação')
    usuario_criacao = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='inventarios_criados', verbose_name='Criado por'
    )
    criado_em = models.DateTimeField(auto_now_add=True)
    concluido_em = models.DateTimeField(null=True, blank=True)
    usuario_conclusao = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='inventarios_concluidos', verbose_name='Concluído por'
    )

    class Meta:
        db_table = 'estoque_inventarios'
        verbose_name = 'Inventário de Estoque'
        verbose_name_plural = 'Inventários de Estoque'
        ordering = ['-criado_em']

    def __str__(self):
        return f'{self.codigo} ({self.local.local})'


class ItemInventarioEstoque(models.Model):
    """Item contado dentro de um InventarioEstoque."""
    inventario = models.ForeignKey(
        InventarioEstoque, on_delete=models.CASCADE,
        related_name='itens', verbose_name='Inventário'
    )
    produto = models.ForeignKey(
        Produto, on_delete=models.PROTECT,
        related_name='itens_inventario', verbose_name='Produto'
    )
    estoque_sistema = models.DecimalField(
        max_digits=14, decimal_places=4, default=Decimal('0'),
        verbose_name='Saldo no Sistema'
    )
    estoque_contado = models.DecimalField(
        max_digits=14, decimal_places=4, null=True, blank=True,
        verbose_name='Quantidade Contada'
    )
    diferenca = models.DecimalField(
        max_digits=14, decimal_places=4, default=Decimal('0'),
        verbose_name='Diferença (Contado - Sistema)'
    )
    ajustado = models.BooleanField(default=False, verbose_name='Ajustado')
    atualizado_em = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'estoque_inventario_itens'
        verbose_name = 'Item de Inventário'
        verbose_name_plural = 'Itens de Inventário'
        unique_together = ('inventario', 'produto')
        ordering = ['produto__nome']

    def recalcular_diferenca(self):
        if self.estoque_contado is None:
            self.diferenca = Decimal('0')
        else:
            self.diferenca = self.estoque_contado - self.estoque_sistema


__all__ = [
    'LocalEstoque',
    'SaldoEstoque',
    'MovimentacaoEstoque',
    'ItemMovimentacaoEstoque',
    'TipoMovimentacao',
    'InventarioEstoque',
    'ItemInventarioEstoque',
]
