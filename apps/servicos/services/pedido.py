from django.db import transaction
from django.utils import timezone

from .estoque import baixar_estoque_movimentacao, estornar_estoque_movimentacao
from .financeiro import estornar_titulos_pedido, gerar_titulos_pedido


@transaction.atomic
def confirmar_pedido(pedido, usuario=None):
    if pedido.situacao != 'RASCUNHO':
        raise ValueError('Somente pedidos em rascunho podem ser confirmados.')

    gerar_titulos_pedido(pedido, usuario=usuario)
    baixar_estoque_movimentacao(pedido.movimentacao, usuario=usuario)

    pedido.situacao = 'CONFIRMADO'
    pedido.confirmado_em = timezone.now()
    pedido.save(update_fields=['situacao', 'confirmado_em'])
    return pedido


@transaction.atomic
def cancelar_pedido(pedido, usuario=None):
    if pedido.situacao == 'CANCELADO':
        return pedido

    if pedido.situacao == 'CONFIRMADO':
        estornar_titulos_pedido(pedido)
        estornar_estoque_movimentacao(pedido.movimentacao)

    pedido.situacao = 'CANCELADO'
    pedido.cancelado_em = timezone.now()
    pedido.save(update_fields=['situacao', 'cancelado_em'])
    return pedido
