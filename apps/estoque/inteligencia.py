"""
Motor de Inteligência de Estoque: Curva ABC (80/15/5), Giro Diário,
Previsão de Ruptura (dias para zerar) e Sugestão Automática de Compras.
"""

from datetime import timedelta
from decimal import Decimal
import math

from django.db.models import Sum, Value
from django.db.models.functions import Coalesce
from django.utils import timezone

from apps.cadastros.models import ItemMovimentacaoEstoque, Produto, SaldoEstoque


def calcular_curva_abc_e_reposicao(
    dias_analise: int = 90,
    dias_cobertura: int = 30,
    filtro_curva: str = '',
    filtro_risco: str = '',
    filtro_busca: str = '',
) -> dict:
    """
    Calcula Curva ABC por faturamento no período e sugestão de compras para cobertura desejada.
    """
    dias_analise = max(1, min(365, int(dias_analise or 90)))
    dias_cobertura = max(1, min(180, int(dias_cobertura or 30)))
    hoje = timezone.localdate()
    data_ini = hoje - timedelta(days=dias_analise - 1)

    # Vendas (VE) por produto no período
    vendas_qs = (
        ItemMovimentacaoEstoque.objects
        .filter(
            movimentacao__tipo_movimento='VE',
            movimentacao__data__gte=data_ini,
            movimentacao__data__lte=hoje,
        )
        .values('produto_id')
        .annotate(
            qtd_vendida=Coalesce(Sum('quantidade'), Value(Decimal('0'))),
            valor_vendido=Coalesce(Sum('vr_total_liquido'), Value(Decimal('0'))),
        )
    )
    mapa_vendas = {}
    for row in vendas_qs:
        pid = row['produto_id']
        qtd = abs(row['qtd_vendida'] or Decimal('0'))
        val = abs(row['valor_vendido'] or Decimal('0'))
        mapa_vendas[pid] = {'qtd': qtd, 'valor': val}

    # Saldo atual consolidado por produto
    saldos_qs = (
        SaldoEstoque.objects
        .values('produto_id')
        .annotate(saldo=Coalesce(Sum('quantidade'), Value(Decimal('0'))))
    )
    mapa_saldo = {r['produto_id']: (r['saldo'] or Decimal('0')) for r in saldos_qs}

    produtos = list(
        Produto.objects.filter(inativo=False)
        .select_related('marca', 'unidade_venda')
        .order_by('nome')
    )

    faturamento_total = sum((v['valor'] for v in mapa_vendas.values()), Decimal('0'))
    linhas = []
    for p in produtos:
        v = mapa_vendas.get(p.pk_chave, {'qtd': Decimal('0'), 'valor': Decimal('0')})
        qtd_v = v['qtd']
        val_v = v['valor']
        est_atual = mapa_saldo.get(p.pk_chave, Decimal('0'))
        est_min = p.estoque_minimo or Decimal('0')
        custo_unit = p.custo_real_aquisicao if hasattr(p, 'custo_real_aquisicao') else (p.custo_referencia or Decimal('0'))

        giro_diario = (qtd_v / Decimal(dias_analise)) if qtd_v > 0 else Decimal('0')
        if giro_diario > 0:
            dias_para_zerar = int(est_atual / giro_diario) if est_atual > 0 else 0
        else:
            dias_para_zerar = None

        necessidade_cobertura = giro_diario * Decimal(dias_cobertura)
        alvo_estoque = max(necessidade_cobertura, est_min)
        falta = alvo_estoque - est_atual
        sugestao_compra = Decimal(math.ceil(falta)) if falta > 0 else Decimal('0')
        custo_estimado = (sugestao_compra * (custo_unit or Decimal('0'))).quantize(Decimal('0.01'))

        if est_atual <= 0 and (giro_diario > 0 or est_min > 0):
            risco = 'CRITICO'
        elif dias_para_zerar is not None and dias_para_zerar <= 7:
            risco = 'CRITICO'
        elif (dias_para_zerar is not None and dias_para_zerar <= 15) or (est_min > 0 and est_atual <= est_min):
            risco = 'ATENCAO'
        else:
            risco = 'OK'

        linhas.append({
            'produto': p,
            'pk': p.pk_chave,
            'nome': p.nome,
            'marca': p.marca.nome if p.marca_id else '',
            'unidade': p.unidade_venda.simbolo if p.unidade_venda_id else 'UN',
            'qtd_vendida': qtd_v,
            'faturamento': val_v,
            'giro_diario': giro_diario,
            'estoque_atual': est_atual,
            'estoque_minimo': est_min,
            'dias_para_zerar': dias_para_zerar,
            'sugestao_compra': sugestao_compra,
            'custo_unitario': custo_unit or Decimal('0'),
            'custo_estimado_compra': custo_estimado,
            'risco': risco,
            'participacao_pct': Decimal('0'),
            'acumulado_pct': Decimal('0'),
            'classe': 'C',
        })

    # Ordena por faturamento decrescente para classificar Curva ABC
    linhas.sort(key=lambda x: (x['faturamento'], x['qtd_vendida']), reverse=True)
    acumulado = Decimal('0')
    contagem_classes = {'A': 0, 'B': 0, 'C': 0}
    contagem_risco = {'CRITICO': 0, 'ATENCAO': 0, 'OK': 0}
    investimento_sugerido = Decimal('0')

    for item in linhas:
        if faturamento_total > 0 and item['faturamento'] > 0:
            part = (item['faturamento'] / faturamento_total) * Decimal('100')
            acumulado += part
            item['participacao_pct'] = part.quantize(Decimal('0.01'))
            item['acumulado_pct'] = min(Decimal('100.00'), acumulado.quantize(Decimal('0.01')))
            if acumulado <= Decimal('80.00'):
                item['classe'] = 'A'
            elif acumulado <= Decimal('95.00'):
                item['classe'] = 'B'
            else:
                item['classe'] = 'C'
        else:
            item['classe'] = 'C'

        contagem_classes[item['classe']] += 1
        contagem_risco[item['risco']] += 1
        investimento_sugerido += item['custo_estimado_compra']

    # Filtros opcionais para exibição
    filtrados = linhas
    if filtro_curva in ('A', 'B', 'C'):
        filtrados = [i for i in filtrados if i['classe'] == filtro_curva]
    if filtro_risco in ('CRITICO', 'ATENCAO', 'OK'):
        filtrados = [i for i in filtrados if i['risco'] == filtro_risco]
    if filtro_busca:
        q_low = filtro_busca.strip().lower()
        filtrados = [
            i for i in filtrados
            if q_low in i['nome'].lower()
            or q_low in i['marca'].lower()
            or q_low in (i['produto'].referencia_fabrica or '').lower()
        ]

    return {
        'itens': filtrados,
        'total_produtos': len(linhas),
        'faturamento_total': faturamento_total,
        'investimento_sugerido': investimento_sugerido,
        'contagem_classes': contagem_classes,
        'contagem_risco': contagem_risco,
        'dias_analise': dias_analise,
        'dias_cobertura': dias_cobertura,
        'data_ini': data_ini,
        'hoje': hoje,
    }
