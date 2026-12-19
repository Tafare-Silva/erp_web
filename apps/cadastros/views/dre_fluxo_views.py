"""
Views do painel executivo: DRE Gerencial Automática + Fluxo de Caixa Projetado (30/60/90 dias).
"""

import calendar
import csv
import json
from datetime import date, datetime

from django.contrib.auth.decorators import login_required
from django.http import HttpResponse
from django.shortcuts import render

from apps.cadastros.services.dre_fluxo import (
    calcular_dre_gerencial,
    calcular_fluxo_caixa_projetado,
    calcular_historico_dre_mensal,
)


def _parse_periodo(request):
    hoje = date.today()
    mes_param = (request.GET.get('mes') or '').strip()
    if mes_param and '-' in mes_param:
        try:
            ano, mes = int(mes_param.split('-')[0]), int(mes_param.split('-')[1])
            d_ini = date(ano, mes, 1)
            d_fim = date(ano, mes, calendar.monthrange(ano, mes)[1])
            return d_ini, d_fim, f'{ano:04d}-{mes:02d}'
        except Exception:
            pass

    ini_str = (request.GET.get('data_ini') or '').strip()
    fim_str = (request.GET.get('data_fim') or '').strip()
    if ini_str and fim_str:
        try:
            d_ini = datetime.strptime(ini_str[:10], '%Y-%m-%d').date()
            d_fim = datetime.strptime(fim_str[:10], '%Y-%m-%d').date()
            return d_ini, d_fim, d_ini.strftime('%Y-%m')
        except ValueError:
            pass

    d_ini = date(hoje.year, hoje.month, 1)
    d_fim = date(hoje.year, hoje.month, calendar.monthrange(hoje.year, hoje.month)[1])
    return d_ini, d_fim, hoje.strftime('%Y-%m')


@login_required
def dre_fluxo_dashboard(request):
    aba = request.GET.get('aba', 'dre')
    if aba not in ('dre', 'fluxo'):
        aba = 'dre'

    try:
        horizonte = int(request.GET.get('horizonte', 30))
    except ValueError:
        horizonte = 30
    if horizonte not in (30, 60, 90):
        horizonte = 30

    data_ini, data_fim, mes_ref = _parse_periodo(request)
    dre = calcular_dre_gerencial(data_ini, data_fim)
    historico_dre = calcular_historico_dre_mensal(meses=6, referencia=data_fim)
    fluxo = calcular_fluxo_caixa_projetado(horizonte_dias=horizonte)

    fluxo_chart = [
        {
            'data': item['data'].strftime('%d/%m'),
            'entrada': float(item['entrada_prev'] if item['eh_futuro'] else item['entrada_real']),
            'saida': float(item['saida_prev'] if item['eh_futuro'] else item['saida_real']),
            'saldo': float(item['saldo_projetado']),
            'futuro': item['eh_futuro'],
        }
        for item in fluxo['linha_tempo']
    ]

    return render(request, 'cadastros/financeiro/dre_fluxo.html', {
        'aba': aba,
        'horizonte': horizonte,
        'mes_ref': mes_ref,
        'data_ini': data_ini.isoformat(),
        'data_fim': data_fim.isoformat(),
        'dre': dre,
        'historico_dre_json': json.dumps(historico_dre),
        'fluxo': fluxo,
        'fluxo_chart_json': json.dumps(fluxo_chart),
    })


@login_required
def dre_exportar_csv(request):
    data_ini, data_fim, _ = _parse_periodo(request)
    dre = calcular_dre_gerencial(data_ini, data_fim)

    resp = HttpResponse(content_type='text/csv; charset=utf-8')
    resp['Content-Disposition'] = f'attachment; filename="DRE_{data_ini}_{data_fim}.csv"'
    resp.write('\ufeff')
    w = csv.writer(resp, delimiter=';')
    w.writerow(['Linha DRE Gerencial', 'Valor (R$)'])
    w.writerow(['(+) Receita Bruta Produtos', f'{dre["receita_produtos_bruta"]:.2f}'])
    w.writerow(['(+) Receita Serviços (OS / NFS-e)', f'{dre["receita_servicos"]:.2f}'])
    w.writerow(['(=) Receita Bruta Total', f'{dre["receita_bruta_total"]:.2f}'])
    w.writerow(['(-) Descontos e Devoluções', f'{(dre["descontos_vendas"] + dre["devolucoes"]):.2f}'])
    w.writerow(['(-) Impostos sobre Faturamento', f'{dre["impostos_faturamento"]:.2f}'])
    w.writerow(['(=) Receita Líquida', f'{dre["receita_liquida"]:.2f}'])
    w.writerow(['(-) CMV (Custo Real Mercadorias Vendidas)', f'{dre["cmv_total"]:.2f}'])
    w.writerow(['(=) Lucro Bruto', f'{dre["lucro_bruto"]:.2f}'])
    w.writerow(['(-) Despesas Operacionais', f'{dre["despesas_operacionais"]:.2f}'])
    for cat in dre['detalhe_despesas']:
        w.writerow([f'   • {cat["categoria"]}', f'{cat["valor"]:.2f}'])
    w.writerow(['(=) Resultado Operacional (EBITDA)', f'{dre["resultado_operacional"]:.2f}'])
    w.writerow(['(+/-) Resultado Financeiro', f'{dre["resultado_financeiro"]:.2f}'])
    w.writerow(['(=) Lucro Líquido do Período', f'{dre["lucro_liquido"]:.2f}'])
    return resp
