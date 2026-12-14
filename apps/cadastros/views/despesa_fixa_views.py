"""
Views do módulo de Despesas Fixas / Operacionais (Financeiro).
Permite cadastrar despesas fixas mensais, lançar automaticamente no Contas a Pagar
e calcular o % de Despesa Operacional da empresa para precificação de produtos.
"""

from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.cadastros.models import (
    CentroCusto,
    DespesaFixa,
    Empresa,
    Pessoa,
    PlanoContas,
    TipoPagamento,
)


def _dec(val, default='0'):
    try:
        s = str(val if val is not None else default).strip().replace(',', '.')
        return Decimal(s) if s else Decimal(default)
    except (InvalidOperation, ValueError):
        return Decimal(default)


@login_required
def despesas_fixas_list(request):
    empresa = Empresa.objects.select_related('pessoa').first()
    parametros = empresa.obter_parametros_custo_operacional() if empresa else {
        'total_despesas_fixas': Decimal('0.00'),
        'faturamento_medio_informado': Decimal('0.00'),
        'faturamento_ultimos_30d': Decimal('0.00'),
        'faturamento_base': Decimal('0.00'),
        'percentual_despesa_operacional': Decimal('0.00'),
        'origem_despesa_operacional': 'MANUAL_PADRAO',
        'percentual_imposto_venda': Decimal('0.00'),
        'percentual_taxa_cartao': Decimal('0.00'),
    }

    despesas = DespesaFixa.objects.select_related(
        'fornecedor', 'tipo_pagamento', 'plano_contas', 'centro_custo'
    ).order_by('-ativo', 'dia_vencimento', 'descricao')

    hoje = timezone.localdate()
    mes_atual = f'{hoje.year:04d}-{hoje.month:02d}'

    return render(request, 'cadastros/financeiro/despesas_fixas.html', {
        'empresa': empresa,
        'parametros': parametros,
        'despesas': despesas,
        'categorias': DespesaFixa.CATEGORIA_CHOICES,
        'fornecedores': Pessoa.objects.filter(inativo=False).order_by('nome')[:300],
        'tipos_pagamento': TipoPagamento.objects.filter(ativo=True).order_by('tipo_pagamento'),
        'planos_contas': PlanoContas.objects.all().order_by('nome')[:200],
        'centros_custo': CentroCusto.objects.all().order_by('nome')[:200],
        'mes_atual': mes_atual,
    })


@login_required
@require_POST
@transaction.atomic
def despesa_fixa_salvar(request):
    pk = request.POST.get('pk') or None
    despesa = get_object_or_404(DespesaFixa, pk=pk) if pk else DespesaFixa()

    descricao = (request.POST.get('descricao') or '').strip()
    if not descricao:
        messages.error(request, 'Informe a descrição da despesa fixa.')
        return redirect('cadastros:despesas_fixas')

    valor = _dec(request.POST.get('valor_mensal'), '0')
    if valor <= 0:
        messages.error(request, 'Informe um valor mensal maior que zero.')
        return redirect('cadastros:despesas_fixas')

    try:
        dia = max(1, min(31, int(request.POST.get('dia_vencimento') or 10)))
    except ValueError:
        dia = 10

    despesa.descricao = descricao[:150]
    despesa.categoria = request.POST.get('categoria') or 'OUTRAS'
    despesa.valor_mensal = valor
    despesa.dia_vencimento = dia
    despesa.fornecedor_id = request.POST.get('fornecedor') or None
    despesa.tipo_pagamento_id = request.POST.get('tipo_pagamento') or None
    despesa.plano_contas_id = request.POST.get('plano_contas') or None
    despesa.centro_custo_id = request.POST.get('centro_custo') or None
    despesa.observacoes = (request.POST.get('observacoes') or '').strip()
    despesa.ativo = request.POST.get('ativo', 'on') in ('on', '1', 'true', 'True')
    despesa.save()

    lancar_agora = request.POST.get('lancar_mes_atual') in ('on', '1', 'true', 'True')
    if lancar_agora and despesa.ativo:
        hoje = timezone.localdate()
        try:
            _, criado = despesa.gerar_titulo_mensal(hoje.year, hoje.month, usuario=request.user)
            if criado:
                messages.success(
                    request,
                    f'Despesa "{despesa.descricao}" salva e lançada automaticamente no Contas a Pagar ({hoje.month:02d}/{hoje.year})!'
                )
            else:
                messages.info(
                    request,
                    f'Despesa "{despesa.descricao}" salva. O título de {hoje.month:02d}/{hoje.year} já existia no Contas a Pagar.'
                )
            return redirect('cadastros:despesas_fixas')
        except Exception as exc:
            messages.warning(request, f'Despesa salva, mas não foi possível lançar no Contas a Pagar: {exc}')
            return redirect('cadastros:despesas_fixas')

    messages.success(request, f'Despesa fixa "{despesa.descricao}" salva com sucesso!')
    return redirect('cadastros:despesas_fixas')


@login_required
@require_POST
def despesa_fixa_toggle(request, pk):
    despesa = get_object_or_404(DespesaFixa, pk=pk)
    despesa.ativo = not despesa.ativo
    despesa.save(update_fields=['ativo'])
    status_txt = 'ativada' if despesa.ativo else 'inativada'
    messages.success(request, f'Despesa "{despesa.descricao}" {status_txt}.')
    return redirect('cadastros:despesas_fixas')


@login_required
@require_POST
def despesa_fixa_excluir(request, pk):
    despesa = get_object_or_404(DespesaFixa, pk=pk)
    nome = despesa.descricao
    despesa.delete()
    messages.success(request, f'Despesa "{nome}" excluída.')
    return redirect('cadastros:despesas_fixas')


@login_required
@require_POST
@transaction.atomic
def despesas_fixas_lancar_mes(request):
    """Lança todas as despesas fixas ativas no Contas a Pagar para a competência AAAA-MM."""
    comp = (request.POST.get('competencia') or '').strip()
    hoje = timezone.localdate()
    try:
        ano, mes = (int(comp.split('-')[0]), int(comp.split('-')[1])) if '-' in comp else (hoje.year, hoje.month)
        if not (1 <= mes <= 12):
            raise ValueError()
    except Exception:
        ano, mes = hoje.year, hoje.month

    ativas = DespesaFixa.objects.filter(ativo=True).select_related('fornecedor', 'tipo_pagamento', 'plano_contas', 'centro_custo')
    if not ativas.exists():
        messages.warning(request, 'Não há despesas fixas ativas para lançar.')
        return redirect('cadastros:despesas_fixas')

    criados = 0
    ja_existiam = 0
    for d in ativas:
        _, criado = d.gerar_titulo_mensal(ano, mes, usuario=request.user)
        if criado:
            criados += 1
        else:
            ja_existiam += 1

    if criados:
        messages.success(
            request,
            f'{criados} despesa(s) fixa(s) lançada(s) no Contas a Pagar para {mes:02d}/{ano}'
            + (f' ({ja_existiam} já lançada(s) anteriormente).' if ja_existiam else '.')
        )
    else:
        messages.info(request, f'Todas as {ja_existiam} despesas fixas ativas já estavam lançadas em {mes:02d}/{ano}.')
    return redirect('cadastros:despesas_fixas')


@login_required
@require_POST
def despesas_fixas_salvar_parametros(request):
    """Salva parâmetros de rateio operacional e encargos padrão da Empresa."""
    empresa = Empresa.objects.first()
    if not empresa:
        messages.error(request, 'Nenhuma empresa cadastrada.')
        return redirect('cadastros:despesas_fixas')

    empresa.faturamento_medio_mensal = max(Decimal('0.00'), _dec(request.POST.get('faturamento_medio_mensal'), '0'))
    empresa.percentual_despesa_operacional_padrao = max(Decimal('0.00'), _dec(request.POST.get('percentual_despesa_operacional_padrao'), '0'))
    empresa.percentual_imposto_venda_padrao = max(Decimal('0.00'), _dec(request.POST.get('percentual_imposto_venda_padrao'), '0'))
    empresa.percentual_taxa_cartao_padrao = max(Decimal('0.00'), _dec(request.POST.get('percentual_taxa_cartao_padrao'), '0'))
    empresa.save(update_fields=[
        'faturamento_medio_mensal',
        'percentual_despesa_operacional_padrao',
        'percentual_imposto_venda_padrao',
        'percentual_taxa_cartao_padrao',
    ])
    messages.success(request, 'Parâmetros de despesa operacional e encargos padrão atualizados!')
    return redirect('cadastros:despesas_fixas')


@login_required
@require_POST
def api_salvar_parametros_globais_precificacao(request):
    """API JSON: define % de Despesa Operacional, Imposto e Taxa como padrão global para todos os produtos."""
    import json
    from django.http import JsonResponse
    from apps.cadastros.models import Produto

    empresa = Empresa.objects.first()
    if not empresa:
        return JsonResponse({'ok': False, 'erro': 'Nenhuma empresa cadastrada.'}, status=400)

    try:
        dados = json.loads(request.body or '{}')
    except ValueError:
        dados = request.POST

    perc_op = max(Decimal('0.00'), _dec(dados.get('percentual_despesa_operacional'), '0'))
    perc_imp = max(Decimal('0.00'), _dec(dados.get('percentual_imposto_venda'), '0'))
    perc_taxa = max(Decimal('0.00'), _dec(dados.get('percentual_taxa_cartao'), '0'))

    empresa.percentual_despesa_operacional_padrao = perc_op
    empresa.percentual_imposto_venda_padrao = perc_imp
    empresa.percentual_taxa_cartao_padrao = perc_taxa
    # Se o usuário definiu um % manual global, zera faturamento_medio_mensal para esse % prevalecer em todos os produtos
    if dados.get('forcar_manual', True):
        empresa.faturamento_medio_mensal = Decimal('0.00')
    empresa.save(update_fields=[
        'faturamento_medio_mensal',
        'percentual_despesa_operacional_padrao',
        'percentual_imposto_venda_padrao',
        'percentual_taxa_cartao_padrao',
    ])

    if dados.get('aplicar_todos_produtos', False):
        Produto.objects.all().update(
            percentual_despesa_operacional=None,
            percentual_imposto_venda=None,
            percentual_comissao_taxa=None,
        )

    return JsonResponse({
        'ok': True,
        'percentual_despesa_operacional': float(perc_op),
        'percentual_imposto_venda': float(perc_imp),
        'percentual_taxa_cartao': float(perc_taxa),
        'mensagem': f'Padrão global salvo ({perc_op:.2f}% desp. operacional, {perc_imp:.2f}% imposto, {perc_taxa:.2f}% taxa) e aplicado a todos os produtos!',
    })
