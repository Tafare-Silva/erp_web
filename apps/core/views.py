import json
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth.mixins import LoginRequiredMixin
from django.db.models import Sum, Q, Value
from django.db.models.functions import Coalesce
from django.utils import timezone
from django.views.generic import TemplateView

from apps.cadastros.models import (
    ContaBancaria, Produto, ItemMovimentacaoEstoque, Empresa, MovimentacaoEstoque, TituloFinanceiro,
)
from apps.servicos.models import Orcamento, OrdemServico


class HomeView(LoginRequiredMixin, TemplateView):
    """Página inicial do sistema com resumos."""
    template_name = 'core/home.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)

        hoje = timezone.localdate()
        inicio_mes = hoje.replace(day=1)

        total_produtos = Produto.objects.filter(inativo=False).count()

        # Vendas no mês
        vendas_mes_qs = MovimentacaoEstoque.objects.filter(
            tipo_movimento='VE',
            data__gte=inicio_mes,
            data__lte=hoje,
        )
        total_vendas_mes = abs(vendas_mes_qs.aggregate(t=Sum('vr_total_liquido'))['t'] or Decimal('0'))
        qtd_vendas_mes = vendas_mes_qs.count()
        ticket_medio = (total_vendas_mes / qtd_vendas_mes) if qtd_vendas_mes else Decimal('0')

        # Vendas hoje
        vendas_hoje = abs(MovimentacaoEstoque.objects.filter(
            tipo_movimento='VE', data=hoje,
        ).aggregate(t=Sum('vr_total_liquido'))['t'] or Decimal('0'))

        # Títulos a receber / pagar em aberto
        a_receber = TituloFinanceiro.objects.filter(
            tipo='R', situacao__in=['ABERTO', 'ATRASADO', 'PARCIAL'],
        ).aggregate(t=Sum('valor_saldo'))['t'] or Decimal('0')

        a_pagar = TituloFinanceiro.objects.filter(
            tipo='P', situacao__in=['ABERTO', 'ATRASADO', 'PARCIAL'],
        ).aggregate(t=Sum('valor_saldo'))['t'] or Decimal('0')

        # Inadimplência (a receber vencido)
        inadimplencia = TituloFinanceiro.objects.filter(
            tipo='R', situacao__in=['ABERTO', 'ATRASADO', 'PARCIAL'],
            data_vencimento__lt=hoje,
        ).aggregate(t=Sum('valor_saldo'))['t'] or Decimal('0')

        # Itens em estoque
        total_estoque_itens = ItemMovimentacaoEstoque.objects.aggregate(
            total=Sum('quantidade')
        )['total'] or 0

        # Gráfico: vendas dos últimos 14 dias
        inicio_graf = hoje - timedelta(days=13)
        vendas_por_dia = (
            MovimentacaoEstoque.objects
            .filter(tipo_movimento='VE', data__gte=inicio_graf, data__lte=hoje)
            .values('data')
            .annotate(total=Sum('vr_total_liquido'))
            .order_by('data')
        )
        mapa = {v['data']: abs(v['total'] or 0) for v in vendas_por_dia}
        labels, valores = [], []
        for i in range(14):
            d = inicio_graf + timedelta(days=i)
            labels.append(d.strftime('%d/%m'))
            valores.append(float(mapa.get(d, 0)))

        chart_vendas = json.dumps({
            'labels': labels,
            'valores': valores,
        })

        ultimas_movimentacoes = ItemMovimentacaoEstoque.objects.select_related(
            'movimentacao', 'produto', 'local'
        ).order_by('-movimentacao__data_criacao')[:8]

        try:
            empresa = Empresa.objects.select_related('pessoa').first()
        except Exception:
            empresa = None

        # Contas Bancárias (Saldo Consolidado)
        contas_bancarias = list(
            ContaBancaria.objects.select_related('agencia__banco')[:6]
        )
        saldo_bancos_total = sum((c.saldo_atual or Decimal('0')) for c in contas_bancarias)

        # Contas vencendo hoje
        qs_rec_hoje = TituloFinanceiro.objects.filter(
            tipo='R', situacao__in=['ABERTO', 'ATRASADO', 'PARCIAL'], data_vencimento=hoje,
        )
        receber_hoje_valor = qs_rec_hoje.aggregate(t=Sum('valor_saldo'))['t'] or Decimal('0')
        receber_hoje_qtd = qs_rec_hoje.count()

        qs_pag_hoje = TituloFinanceiro.objects.filter(
            tipo='P', situacao__in=['ABERTO', 'ATRASADO', 'PARCIAL'], data_vencimento=hoje,
        )
        pagar_hoje_valor = qs_pag_hoje.aggregate(t=Sum('valor_saldo'))['t'] or Decimal('0')
        pagar_hoje_qtd = qs_pag_hoje.count()

        # OS & Orçamentos em aberto
        os_abertas_qtd = OrdemServico.objects.exclude(
            situacao__in=['ENTREGUE', 'CANCELADA']
        ).count()
        os_aguardando_aprovacao_qtd = OrdemServico.objects.filter(
            situacao__in=['EM_ANALISE', 'AGUARDANDO_APROVACAO']
        ).count()
        orcamentos_abertos_qtd = Orcamento.objects.filter(
            situacao__in=['RASCUNHO', 'ENVIADO']
        ).count()

        # Alertas de estoque baixo
        alertas_estoque = []
        prods_min = Produto.objects.filter(
            inativo=False, estoque_minimo__gt=0
        ).annotate(
            saldo_calc=Coalesce(Sum('itens_movimentacao__quantidade'), Value(Decimal('0')))
        ).order_by('saldo_calc')[:12]
        for prod in prods_min:
            if (prod.saldo_calc or Decimal('0')) <= prod.estoque_minimo:
                alertas_estoque.append({
                    'pk': prod.pk_chave,
                    'nome': prod.nome,
                    'estoque_atual': prod.saldo_calc or Decimal('0'),
                    'estoque_minimo': prod.estoque_minimo,
                })
                if len(alertas_estoque) >= 6:
                    break

        # Comparativo Mensal (Últimos 6 meses: Receitas x Despesas)
        meses_labels, meses_receitas, meses_despesas = [], [], []
        ano_ref, mes_ref = hoje.year, hoje.month
        meses_calc = []
        for _ in range(6):
            meses_calc.append((ano_ref, mes_ref))
            mes_ref -= 1
            if mes_ref == 0:
                mes_ref = 12
                ano_ref -= 1
        meses_calc.reverse()

        for ano_m, mes_m in meses_calc:
            meses_labels.append(f'{mes_m:02d}/{str(ano_m)[2:]}')
            rec_ve = abs(MovimentacaoEstoque.objects.filter(
                tipo_movimento='VE', data__year=ano_m, data__month=mes_m,
            ).aggregate(t=Sum('vr_total_liquido'))['t'] or Decimal('0'))
            desp_tit = TituloFinanceiro.objects.filter(
                tipo='P', data_vencimento__year=ano_m, data_vencimento__month=mes_m,
            ).exclude(situacao='CANCELADO').aggregate(t=Sum('valor_documento'))['t'] or Decimal('0')
            meses_receitas.append(float(rec_ve))
            meses_despesas.append(float(desp_tit))

        chart_mensal = json.dumps({
            'labels': meses_labels,
            'receitas': meses_receitas,
            'despesas': meses_despesas,
        })

        context.update({
            'titulo': 'Dashboard - ERP Web',
            'hoje': hoje,
            'total_produtos': total_produtos,
            'total_estoque_itens': int(total_estoque_itens) if total_estoque_itens else 0,
            'total_vendas_mes': total_vendas_mes,
            'qtd_vendas_mes': qtd_vendas_mes,
            'ticket_medio': ticket_medio,
            'vendas_hoje': vendas_hoje,
            'a_receber': a_receber,
            'a_pagar': a_pagar,
            'inadimplencia': inadimplencia,
            'chart_vendas': chart_vendas,
            'chart_mensal': chart_mensal,
            'ultimas_movimentacoes': ultimas_movimentacoes,
            'empresa': empresa,
            'contas_bancarias': contas_bancarias,
            'saldo_bancos_total': saldo_bancos_total,
            'receber_hoje_valor': receber_hoje_valor,
            'receber_hoje_qtd': receber_hoje_qtd,
            'pagar_hoje_valor': pagar_hoje_valor,
            'pagar_hoje_qtd': pagar_hoje_qtd,
            'os_abertas_qtd': os_abertas_qtd,
            'os_aguardando_aprovacao_qtd': os_aguardando_aprovacao_qtd,
            'orcamentos_abertos_qtd': orcamentos_abertos_qtd,
            'alertas_estoque': alertas_estoque,
        })

        return context
