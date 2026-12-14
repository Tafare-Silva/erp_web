from django.db import transaction
from django.utils import timezone

from apps.cadastros.models import (
    Empresa,
    ItemMovimentacaoEstoque,
    MovimentacaoEstoque,
)
from apps.servicos.models import PedidoVenda

from .estoque import baixar_estoque_garantia_os, local_padrao

TRANSICOES = {
    'ABERTA': {'EM_ANALISE', 'CANCELADA'},
    'EM_ANALISE': {'AGUARDANDO_APROVACAO', 'EM_REPARO', 'CANCELADA'},
    'AGUARDANDO_APROVACAO': {'APROVADA', 'EM_REPARO', 'CANCELADA'},
    'APROVADA': {'EM_REPARO', 'NO_FORNECEDOR', 'CANCELADA'},
    'EM_REPARO': {'CONCLUIDA', 'NO_FORNECEDOR', 'CANCELADA'},
    'NO_FORNECEDOR': {'EM_REPARO', 'CONCLUIDA', 'CANCELADA'},
    'CONCLUIDA': {'ENTREGUE'},
    'ENTREGUE': set(),
    'CANCELADA': set(),
}


def _pessoa_movimento(ordem_servico):
    if ordem_servico.pessoa_id:
        return ordem_servico.pessoa
    empresa = Empresa.objects.first()
    if empresa is not None:
        return empresa.pessoa
    raise ValueError('Informe o cliente ou configure a empresa para gerar o pedido.')


@transaction.atomic
def mudar_situacao(ordem_servico, nova_situacao, usuario=None, descricao=''):
    if nova_situacao not in TRANSICOES.get(ordem_servico.situacao, set()):
        raise ValueError(
            f'A ordem de serviço não pode ir de {ordem_servico.get_situacao_display()} '
            f'para {nova_situacao}.'
        )

    anterior = ordem_servico.situacao
    ordem_servico.situacao = nova_situacao
    ordem_servico.save(update_fields=['situacao'])
    ordem_servico.registrar_evento(anterior, nova_situacao, descricao, usuario)
    return ordem_servico


@transaction.atomic
def iniciar_analise(ordem_servico, usuario=None):
    return mudar_situacao(ordem_servico, 'EM_ANALISE', usuario, 'Análise iniciada.')


@transaction.atomic
def enviar_orcamento(ordem_servico, usuario=None):
    if not ordem_servico.itens.exists():
        raise ValueError('Adicione ao menos uma peça ou serviço antes de enviar o orçamento.')
    return mudar_situacao(
        ordem_servico, 'AGUARDANDO_APROVACAO', usuario,
        'Orçamento enviado ao cliente.'
    )


@transaction.atomic
def iniciar_reparo(ordem_servico, usuario=None):
    return mudar_situacao(ordem_servico, 'EM_REPARO', usuario, 'Reparo iniciado.')


@transaction.atomic
def enviar_fornecedor(ordem_servico, usuario=None):
    return mudar_situacao(ordem_servico, 'NO_FORNECEDOR', usuario, 'Equipamento enviado ao fornecedor.')


def _criar_pedido(ordem_servico, usuario=None):
    itens = list(
        ordem_servico.itens.select_related('produto', 'local').filter(coberto_garantia=False)
    )
    if not itens:
        return None

    movimentacao = MovimentacaoEstoque.objects.create(
        pessoa=_pessoa_movimento(ordem_servico),
        vendedor=ordem_servico.vendedor,
        tipo_movimento='VE',
        vr_desconto=ordem_servico.desconto_total,
        vr_acrescimo=ordem_servico.acrescimo_total + ordem_servico.frete,
        observacao=f'Pedido gerado pela OS {ordem_servico.numero}',
        usuario_criacao=usuario,
    )

    for item in itens:
        item_movimentacao = ItemMovimentacaoEstoque.objects.create(
            movimentacao=movimentacao,
            produto=item.produto,
            local=item.local or local_padrao(item.produto),
            quantidade=-abs(item.quantidade),
            vr_unitario_bruto=item.vr_unitario,
            vr_unitario_liquido=item.vr_unitario,
            vr_desconto_total=item.vr_desconto,
            vr_acrescimo_total=0,
            observacao=f'OS {ordem_servico.numero}',
        )
        item.item_movimentacao = item_movimentacao
        item.save(update_fields=['item_movimentacao'])

    movimentacao.recalcular_totais()

    return PedidoVenda.objects.create(
        movimentacao=movimentacao,
        situacao='RASCUNHO',
        origem='OS',
        ordem_servico=ordem_servico,
        usuario_criacao=usuario,
    )


@transaction.atomic
def aprovar_orcamento(ordem_servico, usuario=None, aprovado_por='', forma_aprovacao=''):
    if ordem_servico.situacao != 'AGUARDANDO_APROVACAO':
        raise ValueError('A OS precisa estar aguardando aprovação para ser aprovada.')

    pedido = ordem_servico.pedido if hasattr(ordem_servico, 'pedido') else None
    if pedido is None:
        pedido = _criar_pedido(ordem_servico, usuario=usuario)

    anterior = ordem_servico.situacao
    ordem_servico.situacao = 'APROVADA'
    ordem_servico.aprovado_por = aprovado_por or ''
    ordem_servico.aprovado_em = timezone.now()
    ordem_servico.forma_aprovacao = forma_aprovacao or ''
    ordem_servico.save(update_fields=[
        'situacao', 'aprovado_por', 'aprovado_em', 'forma_aprovacao',
    ])
    ordem_servico.registrar_evento(
        anterior, 'APROVADA',
        f'Orçamento aprovado. Pedido gerado: {pedido.pk_chave if pedido else "nenhum"}.',
        usuario,
    )
    return pedido


@transaction.atomic
def concluir_os(ordem_servico, usuario=None, resultado=None, diagnostico='', solucao=''):
    if ordem_servico.situacao not in ('EM_REPARO', 'NO_FORNECEDOR'):
        raise ValueError('A OS precisa estar em reparo ou no fornecedor para ser concluída.')

    ordem_servico.resultado = resultado or ordem_servico.resultado
    ordem_servico.diagnostico = diagnostico or ordem_servico.diagnostico
    ordem_servico.solucao = solucao or ordem_servico.solucao
    ordem_servico.data_conclusao = timezone.now()
    ordem_servico.save(update_fields=['resultado', 'diagnostico', 'solucao', 'data_conclusao'])

    baixar_estoque_garantia_os(ordem_servico, usuario=usuario)

    anterior = ordem_servico.situacao
    ordem_servico.situacao = 'CONCLUIDA'
    ordem_servico.save(update_fields=['situacao'])
    ordem_servico.registrar_evento(anterior, 'CONCLUIDA', 'OS concluída.', usuario)
    return ordem_servico


@transaction.atomic
def entregar_os(ordem_servico, usuario=None):
    if ordem_servico.situacao != 'CONCLUIDA':
        raise ValueError('A OS precisa estar concluída para ser entregue.')

    anterior = ordem_servico.situacao
    ordem_servico.situacao = 'ENTREGUE'
    ordem_servico.data_entrega = timezone.now()
    ordem_servico.save(update_fields=['situacao', 'data_entrega'])
    ordem_servico.registrar_evento(anterior, 'ENTREGUE', 'Equipamento entregue ao cliente.', usuario)
    return ordem_servico


@transaction.atomic
def cancelar_os(ordem_servico, usuario=None, motivo=''):
    if not ordem_servico.pode_cancelar:
        raise ValueError('Esta OS não pode mais ser cancelada.')
    if hasattr(ordem_servico, 'pedido') and ordem_servico.pedido.situacao != 'CANCELADO':
        raise ValueError('Cancele o pedido gerado antes de cancelar a OS.')

    anterior = ordem_servico.situacao
    ordem_servico.situacao = 'CANCELADA'
    ordem_servico.cancelado_motivo = motivo or ''
    ordem_servico.save(update_fields=['situacao', 'cancelado_motivo'])
    ordem_servico.registrar_evento(anterior, 'CANCELADA', motivo or 'OS cancelada.', usuario)
    return ordem_servico
