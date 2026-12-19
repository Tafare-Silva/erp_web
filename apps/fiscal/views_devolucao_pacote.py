"""
Views de NF-e de Devolução (Compra e Venda, com seleção de itens e quantidades)
e Pacote Contador (.zip mensal com XMLs + envio por e-mail).
"""

import calendar
from datetime import date
from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render

from apps.cadastros.models import Empresa, MovimentacaoEstoque
from .models import NFe, NFSe, NotaEntradaFiscal
from .services_devolucao_pacote import (
    enviar_pacote_contador_email,
    gerar_nfe_devolucao_compra,
    gerar_nfe_devolucao_venda,
    gerar_pacote_contador_zip,
    listar_itens_entrada_devolucao,
)


def _dec(val, default='0'):
    try:
        s = str(val if val is not None else default).strip().replace(',', '.')
        return Decimal(s) if s else Decimal(default)
    except (InvalidOperation, ValueError):
        return Decimal(default)


@login_required
def devolucao_entrada_view(request, mov_pk):
    """Tela para selecionar itens e quantidades de uma Entrada de Compra para gerar NF-e de Devolução."""
    mov, nota_entrada, itens = listar_itens_entrada_devolucao(mov_pk)

    if request.method == 'POST':
        justificativa = (request.POST.get('justificativa') or '').strip()
        itens_sel = []
        for it in itens:
            iid = it['item_mov_id']
            if request.POST.get(f'sel_{iid}') in ('on', '1', 'true'):
                qtd_dev = _dec(request.POST.get(f'qtd_{iid}'), '0')
                if qtd_dev > 0:
                    itens_sel.append({'item_mov_id': iid, 'quantidade': qtd_dev})
        try:
            nfe_dev = gerar_nfe_devolucao_compra(
                mov_pk, itens_sel, justificativa=justificativa, usuario=request.user
            )
            messages.success(
                request,
                f'NF-e de Devolução #{nfe_dev.numero} criada com {nfe_dev.itens.count()} item(ns)! '
                f'Confira os dados e clique em Transmitir para SEFAZ.'
            )
            return redirect('fiscal:nfe_detail', pk=nfe_dev.pk)
        except Exception as exc:
            messages.error(request, f'Erro ao gerar devolução: {exc}')

    return render(request, 'fiscal/devolucao_form.html', {
        'tipo_devolucao': 'COMPRA',
        'titulo': f'Devolução de Compra — Entrada NF {mov.nro_documento or mov.pk_chave}',
        'participante': mov.pessoa,
        'chave_referencia': (nota_entrada.chave_nfe if nota_entrada else mov.chave_nfe) or '',
        'itens': itens,
        'voltar_url': 'cadastros:listar_entradas',
    })


@login_required
def devolucao_venda_view(request, nfe_pk):
    """Tela para selecionar itens e quantidades de uma NF-e/NFC-e de Saída para gerar NF-e de Devolução."""
    nfe_orig = get_object_or_404(
        NFe.objects.select_related('destinatario').prefetch_related('itens'),
        pk=nfe_pk,
    )
    itens = [
        {
            'item_mov_id': it.id,
            'numero_item': it.numero_item,
            'produto_id': it.produto_id,
            'nome': it.nome,
            'ncm': it.ncm,
            'cfop_orig': it.cfop,
            'unidade': it.unidade,
            'quantidade_max': Decimal(str(it.quantidade or 0)),
            'valor_unitario': Decimal(str(it.valor_unitario or 0)),
            'valor_icms': Decimal(str(it.valor_icms or 0)),
            'valor_icms_st': Decimal(str(it.valor_icms_st or 0)),
            'valor_ipi': Decimal(str(it.valor_ipi or 0)),
            'tem_dados_xml': True,
        }
        for it in nfe_orig.itens.all().order_by('numero_item')
    ]

    if request.method == 'POST':
        justificativa = (request.POST.get('justificativa') or '').strip()
        itens_sel = []
        for it in itens:
            iid = it['item_mov_id']
            if request.POST.get(f'sel_{iid}') in ('on', '1', 'true'):
                qtd_dev = _dec(request.POST.get(f'qtd_{iid}'), '0')
                if qtd_dev > 0:
                    itens_sel.append({'nfe_item_id': iid, 'quantidade': qtd_dev})
        try:
            nfe_dev = gerar_nfe_devolucao_venda(
                nfe_pk, itens_sel, justificativa=justificativa, usuario=request.user
            )
            messages.success(
                request,
                f'NF-e de Devolução de Venda #{nfe_dev.numero} criada com {nfe_dev.itens.count()} item(ns)! '
                f'Confira os dados e clique em Transmitir para SEFAZ.'
            )
            return redirect('fiscal:nfe_detail', pk=nfe_dev.pk)
        except Exception as exc:
            messages.error(request, f'Erro ao gerar devolução de venda: {exc}')

    return render(request, 'fiscal/devolucao_form.html', {
        'tipo_devolucao': 'VENDA',
        'titulo': f'Devolução de Venda — {nfe_orig.get_modelo_display()} #{nfe_orig.numero}',
        'participante': nfe_orig.destinatario,
        'chave_referencia': nfe_orig.chave_acesso,
        'itens': itens,
        'nfe_origem': nfe_orig,
        'voltar_url': 'fiscal:nfe_detail',
        'voltar_pk': nfe_orig.pk,
    })


@login_required
def pacote_contador_view(request):
    """Tela do Pacote Contador: prévia mensal, download .ZIP e envio por e-mail ao contador."""
    hoje = date.today()
    mes_param = (request.GET.get('mes') or request.POST.get('mes') or '').strip()
    try:
        ano, mes = (int(mes_param.split('-')[0]), int(mes_param.split('-')[1])) if '-' in mes_param else (hoje.year, hoje.month)
        if not (1 <= mes <= 12):
            raise ValueError()
    except Exception:
        ano, mes = hoje.year, hoje.month

    if request.method == 'POST':
        acao = request.POST.get('acao', 'baixar')
        if acao == 'email':
            email_dest = (request.POST.get('email_contador') or '').strip()
            try:
                stats = enviar_pacote_contador_email(ano, mes, email_dest)
                messages.success(
                    request,
                    f'Pacote Fiscal {mes:02d}/{ano:04d} ({stats["total_documentos"]} documentos) enviado para {email_dest}!'
                )
            except Exception as exc:
                messages.error(request, f'Erro ao enviar e-mail ao contador: {exc}')
            return redirect(f'{request.path}?mes={ano:04d}-{mes:02d}')
        else:
            zip_bytes, _ = gerar_pacote_contador_zip(ano, mes)
            resp = HttpResponse(zip_bytes, content_type='application/zip')
            resp['Content-Disposition'] = f'attachment; filename="Pacote_Fiscal_{ano:04d}_{mes:02d}.zip"'
            return resp

    d_ini = date(ano, mes, 1)
    d_fim = date(ano, mes, calendar.monthrange(ano, mes)[1])

    qtd_nfe = NFe.objects.filter(modelo='55', status='AUTORIZADO', data_emissao__date__range=(d_ini, d_fim)).count()
    qtd_nfce = NFe.objects.filter(modelo='65', status='AUTORIZADO', data_emissao__date__range=(d_ini, d_fim)).count()
    qtd_nfse = NFSe.objects.filter(status='AUTORIZADO', data_competencia__range=(d_ini, d_fim)).count()
    qtd_entradas = NotaEntradaFiscal.objects.filter(data_emissao__range=(d_ini, d_fim)).count()
    qtd_canc = (
        NFe.objects.filter(status='CANCELADO', data_emissao__date__range=(d_ini, d_fim)).count()
        + NFSe.objects.filter(status='CANCELADO', data_competencia__range=(d_ini, d_fim)).count()
    )

    empresa = Empresa.objects.select_related('pessoa').first()
    email_padrao = (empresa.resp_tec_email if empresa and empresa.resp_tec_email else '') or (empresa.pessoa.email if empresa and empresa.pessoa_id else '') or ''

    return render(request, 'fiscal/pacote_contador.html', {
        'mes_ref': f'{ano:04d}-{mes:02d}',
        'ano': ano,
        'mes': mes,
        'qtd_nfe': qtd_nfe,
        'qtd_nfce': qtd_nfce,
        'qtd_nfse': qtd_nfse,
        'qtd_entradas': qtd_entradas,
        'qtd_canc': qtd_canc,
        'total_docs': qtd_nfe + qtd_nfce + qtd_nfse + qtd_entradas + qtd_canc,
        'email_padrao': email_padrao,
    })
