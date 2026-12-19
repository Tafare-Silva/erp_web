"""
Views de Notas Destinadas (SEFAZ DistribuicaoDFe & Manifestação do Destinatário).
"""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from apps.cadastros.models import Empresa
from apps.fiscal.models import ControleDistribuicaoDFe, NFeDestinada
from apps.fiscal.sefaz.distribuicao_dfe import (
    consultar_distribuicao_dfe,
    manifestar_destinatario,
)


def _empresa_ativa(request):
    empresa_id = request.GET.get('empresa_id') or request.POST.get('empresa_id')
    if empresa_id:
        return Empresa.objects.filter(pk=empresa_id).first()
    return Empresa.objects.select_related('pessoa').first()


@login_required
def dfe_destinadas_list(request):
    empresa = _empresa_ativa(request)
    empresas = Empresa.objects.select_related('pessoa').all()
    controle = ControleDistribuicaoDFe.objects.filter(empresa=empresa).first() if empresa else None

    qs = NFeDestinada.objects.filter(empresa=empresa) if empresa else NFeDestinada.objects.none()
    q = (request.GET.get('q') or '').strip()
    manif = (request.GET.get('manifestacao') or '').strip()
    if q:
        qs = qs.filter(
            Q(nome_emitente__icontains=q)
            | Q(cnpj_emitente__icontains=q)
            | Q(chave_acesso__icontains=q)
            | Q(numero_nf__icontains=q)
        )
    if manif:
        qs = qs.filter(manifestacao=manif)

    return render(request, 'fiscal/dfe_destinadas_list.html', {
        'empresa': empresa,
        'empresas': empresas,
        'controle': controle,
        'notas': qs[:150],
        'filtro_q': q,
        'filtro_manifestacao': manif,
        'manifestacao_choices': NFeDestinada.MANIFESTACAO_CHOICES,
    })


@login_required
@require_POST
def dfe_buscar_sefaz(request):
    empresa = _empresa_ativa(request)
    if not empresa:
        messages.error(request, 'Nenhuma empresa configurada.')
        return redirect('fiscal:dfe_destinadas_list')

    try:
        res = consultar_distribuicao_dfe(empresa)
        messages.success(
            request,
            f'SEFAZ ({res["c_stat"]}): {res["x_motivo"]} | '
            f'{res["novas"]} nova(s), {res["atualizadas"]} atualizada(s). Último NSU: {res["ult_nsu"]}.',
        )
    except Exception as exc:
        messages.error(request, f'Erro ao consultar DistribuicaoDFe na SEFAZ: {exc}')

    return redirect('fiscal:dfe_destinadas_list')


@login_required
@require_POST
def dfe_manifestar(request, pk):
    dfe = get_object_or_404(NFeDestinada.objects.select_related('empresa__pessoa'), pk=pk)
    tipo_evento = (request.POST.get('tipo_evento') or '').strip().upper()
    justificativa = (request.POST.get('justificativa') or '').strip()

    try:
        res = manifestar_destinatario(dfe, tipo_evento=tipo_evento, justificativa=justificativa)
        messages.success(
            request,
            f'Manifestação registrada ({res["c_stat"]}): {res["x_motivo"]} (Prot. {res["n_prot"]}).',
        )
    except Exception as exc:
        messages.error(request, f'Erro ao manifestar NF-e: {exc}')

    return redirect('fiscal:dfe_destinadas_list')


@login_required
def dfe_baixar_xml(request, pk):
    dfe = get_object_or_404(NFeDestinada.objects.select_related('empresa__pessoa'), pk=pk)
    if not dfe.tem_xml_completo:
        try:
            consultar_distribuicao_dfe(dfe.empresa, chave_acesso=dfe.chave_acesso)
            dfe.refresh_from_db()
        except Exception as exc:
            messages.error(request, f'XML completo não disponível: {exc}')
            return redirect('fiscal:dfe_destinadas_list')

    if not dfe.tem_xml_completo:
        messages.warning(
            request,
            'A SEFAZ ainda retornou apenas o resumo (resNFe). Registre a Ciência ou Confirmação da Operação primeiro.',
        )
        return redirect('fiscal:dfe_destinadas_list')

    resp = HttpResponse(dfe.xml_completo.encode('utf-8'), content_type='application/xml; charset=utf-8')
    resp['Content-Disposition'] = f'attachment; filename="NFe-{dfe.chave_acesso}.xml"'
    return resp


@login_required
@require_POST
def dfe_marcar_importada(request, pk):
    dfe = get_object_or_404(NFeDestinada, pk=pk)
    dfe.importada = True
    dfe.save(update_fields=['importada'])
    messages.success(request, f'NF-e {dfe.numero_nf or dfe.chave_acesso[:12]} marcada como importada.')
    return redirect('fiscal:dfe_destinadas_list')
