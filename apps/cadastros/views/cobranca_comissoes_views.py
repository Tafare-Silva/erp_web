"""
Views de Régua de Cobrança (WhatsApp / E-mail) e Comissões de Vendedores/Técnicos.
"""

from datetime import datetime
from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.cadastros.models import Pessoa, TituloFinanceiro
from apps.cadastros.services.cobranca_comissoes import (
    calcular_comissoes_periodo,
    enviar_email_cobranca,
    gerar_titulo_comissao_pagar,
    listar_regua_cobranca,
)


def _dec(val, default='0'):
    try:
        return Decimal(str(val).replace(',', '.').strip())
    except (InvalidOperation, ValueError, TypeError):
        return Decimal(default)


def _parse_date(val, default):
    if not val:
        return default
    try:
        return datetime.strptime(val[:10], '%Y-%m-%d').date()
    except ValueError:
        return default


@login_required
def regua_cobranca_view(request):
    dias = int(request.GET.get('dias') or 3)
    dados = listar_regua_cobranca(request=request, dias_antecedencia=dias)
    return render(request, 'cadastros/financeiro/regua_cobranca.html', dados)


@login_required
@require_POST
def regua_enviar_email_view(request, pk):
    titulo = get_object_or_404(TituloFinanceiro.objects.select_related('pessoa'), pk_chave=pk)
    mensagem = (request.POST.get('mensagem') or '').strip()
    if not mensagem:
        mensagem = f'Lembrete de pagamento referente ao documento {titulo.numero_documento or titulo.pk_chave}.'
    ok, msg = enviar_email_cobranca(titulo, mensagem)
    if ok:
        messages.success(request, msg)
    else:
        messages.error(request, msg)
    return redirect('cadastros:regua_cobranca')


@login_required
def comissoes_view(request):
    hoje = timezone.localdate()
    data_ini = _parse_date(request.GET.get('data_ini'), hoje.replace(day=1))
    data_fim = _parse_date(request.GET.get('data_fim'), hoje)
    perc_venda = _dec(request.GET.get('perc_venda'), '3.00')
    perc_servico = _dec(request.GET.get('perc_servico'), '10.00')

    dados = calcular_comissoes_periodo(
        data_ini=data_ini,
        data_fim=data_fim,
        perc_venda=perc_venda,
        perc_servico=perc_servico,
    )
    return render(request, 'cadastros/financeiro/comissoes.html', dados)


@login_required
@require_POST
def comissao_gerar_pagar_view(request):
    pessoa = get_object_or_404(Pessoa, pk=request.POST.get('pessoa_id'))
    valor = _dec(request.POST.get('valor'), '0')
    doc_ref = (request.POST.get('doc_ref') or '').strip()
    venc = _parse_date(request.POST.get('data_vencimento'), timezone.localdate())

    ok, msg = gerar_titulo_comissao_pagar(
        pessoa=pessoa,
        valor=valor,
        doc_ref=doc_ref,
        data_vencimento=venc,
        usuario=request.user,
    )
    if ok:
        messages.success(request, msg)
    else:
        messages.warning(request, msg)
    return redirect('cadastros:comissoes')
