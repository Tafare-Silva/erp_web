"""
Motor Gerencial da DRE (Demonstração do Resultado do Exercício)
e do Fluxo de Caixa Projetado (30 / 60 / 90 dias).
"""

import calendar
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal

from django.db.models import Sum

from apps.cadastros.models import (
    ContaBancaria,
    DespesaFixa,
    Empresa,
    ItemMovimentacaoEstoque,
    MovimentacaoBancaria,
    MovimentacaoEstoque,
    TituloFinanceiro,
)
from apps.fiscal.models import NFe, NFSe


def _q2(v) -> Decimal:
    return Decimal(str(v or 0)).quantize(Decimal('0.01'))


def _add_months(dt: date, months: int) -> date:
    m = dt.month - 1 + months
    y = dt.year + m // 12
    m = m % 12 + 1
    d = min(dt.day, calendar.monthrange(y, m)[1])
    return date(y, m, d)


def calcular_dre_gerencial(data_ini: date, data_fim: date) -> dict:
    """
    Calcula a DRE Gerencial por competência para o período [data_ini, data_fim]:
    Receita Bruta (Produtos + Serviços)
    (-) Deduções / Descontos / Devoluções / Impostos sobre Faturamento
    (=) Receita Líquida
    (-) CMV (Custo Real de Aquisição das mercadorias vendidas)
    (=) Lucro Bruto
    (-) Despesas Operacionais (Contas a Pagar operacionais agrupadas por Plano de Contas)
    (=) Resultado Operacional (EBITDA)
    (+/-) Resultado Financeiro (Descontos obtidos - Juros/Multas pagas)
    (=) Lucro Líquido do Exercício
    """
    empresa = Empresa.objects.first()

    # 1. Receita Bruta de Vendas (MovimentacaoEstoque tipo VE)
    vendas = list(
        MovimentacaoEstoque.objects.filter(
            tipo_movimento='VE',
            data__range=(data_ini, data_fim),
        )
    )
    receita_produtos_bruta = sum((abs(_q2(v.vr_total_bruto)) for v in vendas), Decimal('0.00'))
    descontos_vendas = sum((abs(_q2(v.vr_desconto)) for v in vendas), Decimal('0.00'))
    acrescimos_vendas = sum((abs(_q2(v.vr_acrescimo)) for v in vendas), Decimal('0.00'))

    # Devoluções de venda (DV)
    devolucoes = MovimentacaoEstoque.objects.filter(
        tipo_movimento='DV',
        data__range=(data_ini, data_fim),
    ).aggregate(t=Sum('vr_total_liquido'))['t'] or Decimal('0.00')
    devolucoes = abs(_q2(devolucoes))

    # Receita de Serviços (NFS-e autorizadas no período; se não houver, soma serviços de OS faturadas)
    nfses_aut = NFSe.objects.filter(
        status='AUTORIZADO',
        data_competencia__range=(data_ini, data_fim),
    )
    receita_servicos = _q2(nfses_aut.aggregate(t=Sum('valor_servicos'))['t'])
    iss_nfse = _q2(nfses_aut.aggregate(t=Sum('valor_iss'))['t'])

    from apps.servicos.models import OrdemServico
    os_faturadas = OrdemServico.objects.filter(
        situacao='FATURADA',
        faturada_em__date__range=(data_ini, data_fim),
    ).prefetch_related('itens')
    serv_os_sem_nfse = Decimal('0.00')
    nfse_os_ids = set(nfses_aut.exclude(ordem_servico_id__isnull=True).values_list('ordem_servico_id', flat=True))
    for os_obj in os_faturadas:
        if os_obj.pk_chave not in nfse_os_ids:
            serv_os_sem_nfse += _q2(os_obj.total_servicos)
    receita_servicos = _q2(receita_servicos + serv_os_sem_nfse)

    receita_bruta_total = _q2(receita_produtos_bruta + acrescimos_vendas + receita_servicos)

    # 2. Impostos sobre Faturamento (NF-e/NFC-e autorizadas + ISS NFS-e, ou % padrão da Empresa como estimativa)
    nfes_aut = NFe.objects.filter(
        status='AUTORIZADO',
        data_emissao__date__range=(data_ini, data_fim),
    )
    impostos_nfe = Decimal('0.00')
    if nfes_aut.exists():
        agg = nfes_aut.aggregate(
            icms=Sum('valor_icms'),
            ipi=Sum('valor_ipi'),
            pis=Sum('valor_pis'),
            cofins=Sum('valor_cofins'),
            ibs=Sum('valor_ibs'),
            cbs=Sum('valor_cbs'),
        )
        impostos_nfe = sum((_q2(v) for v in agg.values()), Decimal('0.00'))

    impostos_faturamento = _q2(impostos_nfe + iss_nfse)
    origem_impostos = 'Documentos Fiscais Autorizados'
    if impostos_faturamento == 0 and empresa and Decimal(str(empresa.percentual_imposto_venda_padrao or 0)) > 0:
        perc_imp = Decimal(str(empresa.percentual_imposto_venda_padrao))
        base_est = max(Decimal('0.00'), receita_bruta_total - descontos_vendas - devolucoes)
        impostos_faturamento = _q2(base_est * perc_imp / Decimal('100'))
        origem_impostos = f'Estimativa ({perc_imp:.2f}% padrão da empresa)'

    deducoes_total = _q2(descontos_vendas + devolucoes + impostos_faturamento)
    receita_liquida = _q2(receita_bruta_total - deducoes_total)

    # 3. CMV (Custo da Mercadoria Vendida) baseado no Custo Real de Aquisição de cada produto vendido
    itens_venda = (
        ItemMovimentacaoEstoque.objects.filter(
            movimentacao__tipo_movimento='VE',
            movimentacao__data__range=(data_ini, data_fim),
        )
        .select_related('produto')
    )
    cmv_total = Decimal('0.00')
    for it in itens_venda:
        qtd = abs(Decimal(str(it.quantidade or 0)))
        custo_unit = it.produto.custo_aquisicao_real if it.produto_id else Decimal('0.00')
        cmv_total += qtd * custo_unit
    cmv_total = _q2(cmv_total)

    lucro_bruto = _q2(receita_liquida - cmv_total)
    margem_bruta_perc = _q2((lucro_bruto / receita_liquida * Decimal('100')) if receita_liquida > 0 else 0)

    # 4. Despesas Operacionais (Títulos a Pagar por competência de vencimento, excluindo compras de estoque)
    titulos_desp = (
        TituloFinanceiro.objects.filter(
            tipo='P',
            data_vencimento__range=(data_ini, data_fim),
        )
        .exclude(situacao='CANCELADO')
        .exclude(movimentacao_estoque__tipo_movimento='CO')
        .select_related('plano_contas')
    )

    por_categoria = defaultdict(Decimal)
    despesas_operacionais = Decimal('0.00')
    juros_pagos = Decimal('0.00')
    descontos_obtidos = Decimal('0.00')

    for t in titulos_desp:
        val = _q2(t.valor_documento)
        despesas_operacionais += val
        juros_pagos += _q2(t.valor_juros)
        descontos_obtidos += _q2(t.valor_desconto)
        nome_cat = t.plano_contas.nome if t.plano_contas_id else 'Despesas Gerais / Sem Plano de Contas'
        por_categoria[nome_cat] += val

    despesas_operacionais = _q2(despesas_operacionais)
    detalhe_despesas = sorted(
        [{'categoria': k, 'valor': _q2(v)} for k, v in por_categoria.items()],
        key=lambda x: x['valor'],
        reverse=True,
    )

    # Referência de Despesas Fixas ativas cadastradas (caso ainda não lançadas no Contas a Pagar)
    despesas_fixas_cadastradas = _q2(
        DespesaFixa.objects.filter(ativo=True).aggregate(t=Sum('valor_mensal'))['t']
    )

    resultado_operacional = _q2(lucro_bruto - despesas_operacionais)

    # Resultado Financeiro (Juros recebidos - Juros pagos + Descontos obtidos)
    titulos_rec_fin = TituloFinanceiro.objects.filter(
        tipo='R',
        data_pagamento__range=(data_ini, data_fim),
    ).exclude(situacao='CANCELADO')
    juros_recebidos = _q2(titulos_rec_fin.aggregate(t=Sum('valor_juros'))['t'])
    resultado_financeiro = _q2(juros_recebidos + descontos_obtidos - juros_pagos)

    lucro_liquido = _q2(resultado_operacional + resultado_financeiro)
    margem_liquida_perc = _q2((lucro_liquido / receita_liquida * Decimal('100')) if receita_liquida > 0 else 0)

    return {
        'data_ini': data_ini,
        'data_fim': data_fim,
        'receita_produtos_bruta': _q2(receita_produtos_bruta + acrescimos_vendas),
        'receita_servicos': receita_servicos,
        'receita_bruta_total': receita_bruta_total,
        'descontos_vendas': descontos_vendas,
        'devolucoes': devolucoes,
        'impostos_faturamento': impostos_faturamento,
        'origem_impostos': origem_impostos,
        'deducoes_total': deducoes_total,
        'receita_liquida': receita_liquida,
        'cmv_total': cmv_total,
        'lucro_bruto': lucro_bruto,
        'margem_bruta_perc': margem_bruta_perc,
        'despesas_operacionais': despesas_operacionais,
        'detalhe_despesas': detalhe_despesas,
        'despesas_fixas_cadastradas': despesas_fixas_cadastradas,
        'resultado_operacional': resultado_operacional,
        'juros_recebidos': juros_recebidos,
        'juros_pagos': juros_pagos,
        'descontos_obtidos': descontos_obtidos,
        'resultado_financeiro': resultado_financeiro,
        'lucro_liquido': lucro_liquido,
        'margem_liquida_perc': margem_liquida_perc,
    }


def calcular_historico_dre_mensal(meses: int = 6, referencia: date | None = None) -> list[dict]:
    """Calcula resumo da DRE dos últimos N meses para gráfico comparativo."""
    ref = (referencia or date.today()).replace(day=1)
    serie = []
    for i in range(meses - 1, -1, -1):
        ini = _add_months(ref, -i)
        fim = date(ini.year, ini.month, calendar.monthrange(ini.year, ini.month)[1])
        dre = calcular_dre_gerencial(ini, fim)
        serie.append({
            'mes': ini.strftime('%m/%Y'),
            'receita_liquida': float(dre['receita_liquida']),
            'custos_despesas': float(_q2(dre['cmv_total'] + dre['despesas_operacionais'])),
            'lucro_liquido': float(dre['lucro_liquido']),
        })
    return serie


def calcular_fluxo_caixa_projetado(horizonte_dias: int = 30, dias_passado: int = 15, hoje: date | None = None) -> dict:
    """
    Calcula o Fluxo de Caixa Realizado (últimos N dias) + Projetado (próximos 30/60/90 dias),
    combinando Saldo Bancário Atual + Contas a Receber + Contas a Pagar + Despesas Fixas futuras não lançadas.
    """
    hoje = hoje or date.today()
    horizonte_dias = int(horizonte_dias) if int(horizonte_dias) in (30, 60, 90) else 30
    d_ini = hoje - timedelta(days=dias_passado)
    d_fim = hoje + timedelta(days=horizonte_dias)

    contas_ativas = list(ContaBancaria.objects.filter(inativo=False))
    saldo_atual_bancos = _q2(sum((c.saldo_atual for c in contas_ativas), Decimal('0.00')))

    # Realizado (últimos dias_passado dias) via MovimentacaoBancaria + títulos pagos
    entradas_real = defaultdict(Decimal)
    saidas_real = defaultdict(Decimal)

    movs_real = MovimentacaoBancaria.objects.filter(data_movimento__range=(d_ini, hoje))
    for m in movs_real:
        if m.tipo == 'C':
            entradas_real[m.data_movimento] += _q2(m.valor)
        else:
            saidas_real[m.data_movimento] += _q2(m.valor)

    # Títulos pagos sem vínculo bancário (ex.: baixados no caixa)
    tits_pagos = TituloFinanceiro.objects.filter(
        data_pagamento__range=(d_ini, hoje),
        situacao__in=['PAGO', 'PARCIAL'],
        conta_bancaria__isnull=True,
    )
    for t in tits_pagos:
        if t.tipo == 'R':
            entradas_real[t.data_pagamento] += _q2(t.valor_pago)
        else:
            saidas_real[t.data_pagamento] += _q2(t.valor_pago)

    # Previsto (de hoje até d_fim) via Contas a Receber e Contas a Pagar em aberto
    entradas_prev = defaultdict(Decimal)
    saidas_prev = defaultdict(Decimal)
    docs_df_existentes = set()

    tits_abertos = TituloFinanceiro.objects.filter(
        situacao__in=['ABERTO', 'ATRASADO', 'PARCIAL'],
        data_vencimento__lte=d_fim,
    )
    vencidos_receber = Decimal('0.00')
    vencidos_pagar = Decimal('0.00')

    for t in tits_abertos:
        saldo = _q2(t.valor_saldo)
        if saldo <= 0:
            continue
        if t.numero_documento and t.numero_documento.startswith('DF-'):
            docs_df_existentes.add(t.numero_documento)
        dt_alvo = t.data_vencimento
        if dt_alvo < hoje:
            # Títulos vencidos antes de hoje são contabilizados como alerta separado (não distorcem o dia de hoje)
            if t.tipo == 'R':
                vencidos_receber += saldo
            else:
                vencidos_pagar += saldo
            continue
        if t.tipo == 'R':
            entradas_prev[dt_alvo] += saldo
        else:
            saidas_prev[dt_alvo] += saldo

    # Injeta Despesas Fixas futuras dos próximos meses do horizonte caso ainda não lançadas no Contas a Pagar
    despesas_fixas = list(DespesaFixa.objects.filter(ativo=True))
    mes_cursor = hoje.replace(day=1)
    mes_limite = d_fim.replace(day=1)
    while mes_cursor <= mes_limite:
        ano, mes = mes_cursor.year, mes_cursor.month
        ult_dia = calendar.monthrange(ano, mes)[1]
        for df in despesas_fixas:
            num_doc = f'DF-{df.pk_chave}-{ano:04d}-{mes:02d}'
            if num_doc in docs_df_existentes:
                continue
            dia = min(max(1, int(df.dia_vencimento or 10)), ult_dia)
            dt_df = date(ano, mes, dia)
            if hoje <= dt_df <= d_fim:
                saidas_prev[dt_df] += _q2(df.valor_mensal)
        mes_cursor = _add_months(mes_cursor, 1)

    # Monta linha do tempo diária
    linha_tempo = []
    saldo_acum = saldo_atual_bancos
    total_ent_prev = Decimal('0.00')
    total_sai_prev = Decimal('0.00')
    primeiro_dia_negativo = None
    menor_saldo = saldo_atual_bancos

    # Dias passados (realizado) + dias futuros (previsto)
    cursor = d_ini
    while cursor <= d_fim:
        eh_futuro = cursor >= hoje
        ent_r = _q2(entradas_real.get(cursor, 0))
        sai_r = _q2(saidas_real.get(cursor, 0))
        ent_p = _q2(entradas_prev.get(cursor, 0)) if eh_futuro else Decimal('0.00')
        sai_p = _q2(saidas_prev.get(cursor, 0)) if eh_futuro else Decimal('0.00')

        if eh_futuro:
            saldo_acum = _q2(saldo_acum + ent_p - sai_p)
            total_ent_prev += ent_p
            total_sai_prev += sai_p
            if saldo_acum < 0 and primeiro_dia_negativo is None:
                primeiro_dia_negativo = {'data': cursor, 'saldo': saldo_acum}
            if saldo_acum < menor_saldo:
                menor_saldo = saldo_acum

        if ent_r > 0 or sai_r > 0 or ent_p > 0 or sai_p > 0 or cursor == hoje or cursor == d_fim:
            linha_tempo.append({
                'data': cursor,
                'eh_futuro': eh_futuro,
                'entrada_real': ent_r,
                'saida_real': sai_r,
                'entrada_prev': ent_p,
                'saida_prev': sai_p,
                'saldo_projetado': saldo_acum if eh_futuro else saldo_atual_bancos,
            })
        cursor += timedelta(days=1)

    # Resumo por janelas (7d, 15d, 30d, 60d, 90d)
    janelas = []
    for dias_j in (7, 15, 30, 60, 90):
        if dias_j > horizonte_dias and dias_j > 30:
            continue
        lim = hoje + timedelta(days=dias_j)
        e_j = _q2(sum((v for d, v in entradas_prev.items() if hoje <= d <= lim), Decimal('0.00')))
        s_j = _q2(sum((v for d, v in saidas_prev.items() if hoje <= d <= lim), Decimal('0.00')))
        janelas.append({
            'dias': dias_j,
            'entradas': e_j,
            'saidas': s_j,
            'resultado': _q2(e_j - s_j),
            'saldo_final': _q2(saldo_atual_bancos + e_j - s_j),
        })

    return {
        'hoje': hoje,
        'horizonte_dias': horizonte_dias,
        'saldo_atual_bancos': saldo_atual_bancos,
        'total_entradas_previstas': _q2(total_ent_prev),
        'total_saidas_previstas': _q2(total_sai_prev),
        'saldo_final_projetado': _q2(saldo_atual_bancos + total_ent_prev - total_sai_prev),
        'vencidos_receber': _q2(vencidos_receber),
        'vencidos_pagar': _q2(vencidos_pagar),
        'primeiro_dia_negativo': primeiro_dia_negativo,
        'menor_saldo_projetado': _q2(menor_saldo),
        'linha_tempo': linha_tempo,
        'janelas': janelas,
    }
