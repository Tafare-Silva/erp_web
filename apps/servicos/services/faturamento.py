"""
Serviço de Faturamento em 1 clique da Ordem de Serviço:
- Gera MovimentacaoEstoque (VE) com as peças/produtos para emissão direta de NF-e (55) ou NFC-e (65)
- Baixa SaldoEstoque das peças utilizadas
- Gera Contas a Receber (TituloFinanceiro tipo='R') pelo valor total da OS (peças + serviços - desconto)
"""

from datetime import timedelta
from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from apps.cadastros.models import (
    Empresa,
    ItemMovimentacaoEstoque,
    LocalEstoque,
    MovimentacaoEstoque,
    SaldoEstoque,
    TipoPagamento,
    TituloFinanceiro,
)


def _local_padrao(produto=None):
    if produto is not None and getattr(produto, 'local_padrao_id', None):
        return produto.local_padrao
    empresa = Empresa.objects.select_related('local_padrao').first()
    if empresa and empresa.local_padrao_id:
        return empresa.local_padrao
    return LocalEstoque.objects.first()


@transaction.atomic
def faturar_os(
    ordem,
    usuario=None,
    forma_pagamento_id=None,
    parcelas: int = 1,
    primeiro_vencimento=None,
    ja_pago: bool = False,
) -> dict:
    """
    Fatura uma Ordem de Serviço em 1 clique:
    1) Validações básicas
    2) Cria MovimentacaoEstoque (VE) e baixa estoque das peças com produto vinculado
    3) Gera Contas a Receber (TituloFinanceiro tipo='R') pelo total da OS (peças + serviços)
    4) Atualiza status/vínculo da OS e registra histórico
    """
    if ordem.esta_faturada:
        raise ValueError(f'A OS {ordem.numero} já foi faturada (Venda #{ordem.movimentacao_faturamento_id}).')
    if ordem.situacao == 'CANCELADA':
        raise ValueError('Não é possível faturar uma OS cancelada.')
    if not ordem.pessoa_id:
        raise ValueError('Selecione o cliente na OS antes de faturar.')

    itens = list(ordem.itens.select_related('produto', 'local').all())
    if not itens:
        raise ValueError('Adicione pelo menos um produto ou serviço na OS antes de faturar.')

    total_cobrar = ordem.total_cliente
    if total_cobrar <= Decimal('0.00'):
        raise ValueError('O valor total da OS precisa ser maior que zero para faturar.')

    empresa = Empresa.objects.select_related(
        'plano_contas_receita_venda', 'centro_custo_venda', 'local_padrao'
    ).first()
    hoje = timezone.localdate()

    # 1. Movimentação de Venda (VE) para peças (pronta para NF-e / NFC-e)
    pecas = [i for i in itens if i.tipo == 'PECA' and i.produto_id and not i.coberto_garantia]
    local_default = _local_padrao()

    mov = MovimentacaoEstoque.objects.create(
        pessoa=ordem.pessoa,
        vendedor=ordem.vendedor,
        tipo_movimento='VE',
        local=local_default,
        vr_desconto=ordem.desconto_total or Decimal('0.00'),
        vr_acrescimo=(ordem.acrescimo_total or Decimal('0.00')) + (ordem.frete or Decimal('0.00')),
        observacao=f'Faturamento da OS {ordem.numero} - {ordem.equipamento_descricao}',
        usuario_criacao=usuario,
        estoque_baixado=bool(pecas),
    )

    for peca in pecas:
        local_item = peca.local or _local_padrao(peca.produto)
        qtd_abs = abs(Decimal(str(peca.quantidade or 0)))
        if qtd_abs <= 0:
            continue

        item_mov = ItemMovimentacaoEstoque.objects.create(
            movimentacao=mov,
            produto=peca.produto,
            local=local_item,
            quantidade=-qtd_abs,
            vr_unitario_bruto=peca.vr_unitario,
            vr_unitario_liquido=peca.vr_unitario,
            vr_desconto_total=peca.vr_desconto or Decimal('0.00'),
            vr_acrescimo_total=Decimal('0.00'),
            vr_total_bruto=-(qtd_abs * peca.vr_unitario),
            vr_total_liquido=-(peca.vr_total),
            observacao=f'OS {ordem.numero}',
        )

        # Baixa de estoque se ainda não baixado
        if not peca.estoque_baixado and local_item is not None and getattr(peca.produto, 'controla_estoque', True):
            saldo, _ = SaldoEstoque.objects.get_or_create(
                produto=peca.produto,
                local=local_item,
                defaults={'quantidade': Decimal('0.0000')},
            )
            saldo.quantidade -= qtd_abs
            saldo.save(update_fields=['quantidade'])

        peca.estoque_baixado = True
        peca.data_baixa = hoje
        peca.item_movimentacao = item_mov
        peca.save(update_fields=['estoque_baixado', 'data_baixa', 'item_movimentacao'])

    if pecas:
        mov.recalcular_totais()
    else:
        mov.vr_total_bruto = -total_cobrar
        mov.vr_total_liquido = -total_cobrar
        mov.save(update_fields=['vr_total_bruto', 'vr_total_liquido'])

    # 2. Contas a Receber (TituloFinanceiro tipo='R') pelo valor total da OS
    tipo_pg = None
    if forma_pagamento_id:
        tipo_pg = TipoPagamento.objects.filter(pk=forma_pagamento_id).first()
    if tipo_pg is None and ordem.forma_pagamento_id:
        tipo_pg = ordem.forma_pagamento
    if tipo_pg is None:
        tipo_pg = TipoPagamento.objects.filter(ativo=True).first()

    qtd_parcelas = max(1, int(parcelas or ordem.parcelas or 1))
    venc_base = primeiro_vencimento or ordem.primeiro_vencimento or hoje
    intervalo = int(ordem.intervalo_dias or 30)

    valor_base = (total_cobrar / qtd_parcelas).quantize(Decimal('0.01'))
    diferenca = total_cobrar - (valor_base * qtd_parcelas)

    titulos_criados = []
    for idx in range(1, qtd_parcelas + 1):
        val_parc = valor_base + (diferenca if idx == qtd_parcelas else Decimal('0.00'))
        venc_parc = venc_base + timedelta(days=intervalo * (idx - 1))
        pago_agora = bool(ja_pago and qtd_parcelas == 1)
        titulo = TituloFinanceiro.objects.create(
            tipo='R',
            pessoa=ordem.pessoa,
            data_emissao=hoje,
            data_vencimento=venc_parc,
            data_pagamento=hoje if pago_agora else None,
            numero_documento=f'{ordem.numero}/{idx}',
            parcela=idx,
            total_parcelas=qtd_parcelas,
            valor_documento=val_parc,
            valor_pago=val_parc if pago_agora else Decimal('0.00'),
            valor_saldo=Decimal('0.00') if pago_agora else val_parc,
            situacao='PAGO' if pago_agora else 'ABERTO',
            tipo_pagamento=tipo_pg,
            plano_contas=empresa.plano_contas_receita_venda if empresa else None,
            centro_custo=empresa.centro_custo_venda if empresa else None,
            movimentacao_estoque=mov,
            historico=f'Faturamento OS {ordem.numero} ({ordem.equipamento_descricao})',
            usuario_criacao=usuario if (usuario and usuario.is_authenticated) else None,
        )
        titulos_criados.append(titulo)

    # 3. Atualiza a OS
    situacao_ant = ordem.situacao
    ordem.movimentacao_faturamento = mov
    ordem.faturada_em = timezone.now()
    if tipo_pg:
        ordem.forma_pagamento = tipo_pg
    if ordem.situacao in ('ABERTA', 'EM_ANALISE', 'AGUARDANDO_APROVACAO', 'APROVADA', 'EM_REPARO', 'NO_FORNECEDOR'):
        ordem.situacao = 'CONCLUIDA'
        if not ordem.data_conclusao:
            ordem.data_conclusao = timezone.now()
    ordem.save(update_fields=['movimentacao_faturamento', 'faturada_em', 'forma_pagamento', 'situacao', 'data_conclusao'])

    ordem.registrar_evento(
        situacao_ant,
        ordem.situacao,
        f'OS faturada: Venda #{mov.pk_chave}, {len(pecas)} peça(s) baixada(s) e {len(titulos_criados)} título(s) a receber (R$ {total_cobrar:.2f}).',
        usuario,
    )

    return {
        'movimentacao': mov,
        'titulos': titulos_criados,
        'tem_pecas': bool(pecas),
    }
