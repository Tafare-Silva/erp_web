from django.db import transaction
from django.utils import timezone

from apps.cadastros.models import (
    Empresa,
    ItemMovimentacaoEstoque,
    LocalEstoque,
    MovimentacaoEstoque,
    Pessoa,
)
from apps.servicos.models import PedidoVenda

from .estoque import local_padrao


def _cliente_para_venda(orcamento):
    if orcamento.pessoa_id:
        return orcamento.pessoa

    if orcamento.cpf_cnpj_cliente:
        documento = orcamento.cpf_cnpj_cliente.strip()
        pessoa = Pessoa.objects.filter(cpf_cnpj=documento).first()
        if pessoa is not None:
            return pessoa

    empresa = Empresa.objects.first()
    if empresa is not None:
        if empresa.consumidor_final_id:
            return empresa.consumidor_final
        if empresa.cliente_padrao_id:
            return empresa.cliente_padrao

    consumidor, _ = Pessoa.objects.get_or_create(
        nome='CONSUMIDOR',
        defaults={'cpf_cnpj': '000.000.000-00', 'cliente': True},
    )
    return consumidor


@transaction.atomic
def converter_em_pedido(orcamento, usuario=None):
    if orcamento.situacao != 'APROVADO':
        raise ValueError('O orçamento precisa estar aprovado para ser convertido.')
    if orcamento.vencido:
        raise ValueError('O orçamento está vencido. Atualize a validade e reaprove.')
    if hasattr(orcamento, 'pedido'):
        raise ValueError('Este orçamento já foi convertido em pedido.')

    itens = list(orcamento.itens.select_related('produto', 'variacao'))
    if not itens:
        raise ValueError('Adicione ao menos um item ao orçamento.')

    empresa = Empresa.objects.first()
    cliente = _cliente_para_venda(orcamento)
    local = local_padrao()

    movimentacao = MovimentacaoEstoque.objects.create(
        pessoa=cliente,
        vendedor=orcamento.vendedor,
        tipo_movimento='VE',
        vr_desconto=orcamento.desconto_calculado,
        vr_acrescimo=orcamento.acrescimo_total + orcamento.frete,
        observacao=orcamento.observacoes_internas or orcamento.observacoes,
        usuario_criacao=usuario,
    )

    for item in itens:
        ItemMovimentacaoEstoque.objects.create(
            movimentacao=movimentacao,
            produto=item.produto,
            local=local,
            quantidade=-abs(item.quantidade),
            vr_unitario_bruto=item.vr_unitario,
            vr_unitario_liquido=item.vr_unitario,
            vr_desconto_total=item.vr_desconto,
            vr_acrescimo_total=item.vr_acrescimo,
            observacao=item.observacao,
        )

    movimentacao.recalcular_totais()

    pedido = PedidoVenda.objects.create(
        movimentacao=movimentacao,
        situacao='RASCUNHO',
        origem='ORCAMENTO',
        orcamento=orcamento,
        forma_pagamento=orcamento.forma_pagamento,
        condicao_pagamento=orcamento.condicao_pagamento or 'AV',
        parcelas=orcamento.parcelas or 1,
        primeiro_vencimento=orcamento.primeiro_vencimento,
        intervalo_dias=orcamento.intervalo_dias or 30,
        frete=orcamento.frete or 0,
        transportadora=orcamento.transportadora,
        observacoes=orcamento.observacoes or '',
        observacoes_internas=orcamento.observacoes_internas or '',
        usuario_criacao=usuario,
    )

    orcamento.situacao = 'CONVERTIDO'
    orcamento.convertido_em = timezone.now()
    orcamento.save(update_fields=['situacao', 'convertido_em'])
    return pedido
