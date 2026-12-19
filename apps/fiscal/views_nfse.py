"""
Views do módulo de NFS-e (Padrão Nacional — SEFIN Nacional / ADN).
"""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Q
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from apps.cadastros.models import Empresa, Pessoa
from apps.fiscal.models import NFSe, ServicoFiscal
from apps.fiscal.nfse.danfse import obter_danfse_pdf
from apps.fiscal.nfse.services import NFSeService


@login_required
def nfse_list(request):
    qs = NFSe.objects.select_related('empresa', 'tomador', 'ordem_servico', 'servico_fiscal')
    q = (request.GET.get('q') or '').strip()
    status = (request.GET.get('status') or '').strip()
    if q:
        qs = qs.filter(
            Q(numero_nfse__icontains=q)
            | Q(chave_acesso__icontains=q)
            | Q(tomador__nome__icontains=q)
            | Q(discriminacao__icontains=q)
        )
    if status:
        qs = qs.filter(status=status)

    paginator = Paginator(qs.order_by('-pk'), 25)
    page_obj = paginator.get_page(request.GET.get('page'))
    return render(request, 'fiscal/nfse_list.html', {
        'page_obj': page_obj,
        'notas': page_obj.object_list,
        'status_choices': NFSe.STATUS_CHOICES,
        'filtros': {'q': q, 'status': status},
        'empresa': Empresa.objects.select_related('cidade_sede__estado').first(),
    })


@login_required
def nfse_create(request):
    empresa = Empresa.objects.select_related('pessoa', 'cidade_sede').first()
    servicos = ServicoFiscal.objects.filter(ativo=True).order_by('codigo')
    clientes = Pessoa.objects.filter(cliente=True, inativo=False).order_by('nome')[:200]

    if request.method == 'POST':
        if not empresa:
            messages.error(request, 'Nenhuma empresa cadastrada.')
            return redirect('fiscal:nfse_list')
        try:
            tomador = get_object_or_404(Pessoa, pk=request.POST.get('tomador'))
            serv_id = request.POST.get('servico_fiscal') or None
            serv = ServicoFiscal.objects.filter(pk=serv_id).first() if serv_id else None
            discriminacao = (request.POST.get('discriminacao') or '').strip()
            if not discriminacao:
                raise ValueError('Informe a discriminação do serviço.')
            valor_serv = request.POST.get('valor_servicos') or '0'
            valor_desc = request.POST.get('valor_desconto') or '0'
            aliq_iss = request.POST.get('aliquota_iss')
            iss_retido = request.POST.get('iss_retido') in ('on', '1', 'true')
            c_mun = (request.POST.get('codigo_municipio_prestacao') or '').strip() or None

            nfse = NFSeService.criar_nfse_manual(
                empresa=empresa,
                tomador=tomador,
                discriminacao=discriminacao,
                valor_servicos=valor_serv,
                servico_fiscal=serv,
                valor_desconto=valor_desc,
                aliquota_iss=aliq_iss,
                iss_retido=iss_retido,
                codigo_municipio_prestacao=c_mun,
            )
            messages.success(request, f'NFS-e (DPS #{nfse.numero_dps}) criada! Confira os dados e clique em Transmitir.')
            return redirect('fiscal:nfse_detail', pk=nfse.pk)
        except Exception as exc:
            messages.error(request, f'Erro ao criar NFS-e: {exc}')

    return render(request, 'fiscal/nfse_form.html', {
        'empresa': empresa,
        'servicos': servicos,
        'clientes': clientes,
    })


@login_required
@require_POST
def nfse_da_os(request, os_pk):
    """Cria (e opcionalmente transmite) a NFS-e referente apenas aos serviços/mão de obra de uma OS."""
    serv_id = request.POST.get('servico_fiscal_id') or None
    transmitir = request.POST.get('transmitir') in ('1', 'true', 'on')
    try:
        nfse = NFSeService.criar_nfse_da_os(os_pk, servico_fiscal_id=serv_id, usuario=request.user)
        if transmitir:
            nfse = NFSeService.emitir_nfse(nfse.pk)
            if nfse.is_autorizada:
                messages.success(request, f'NFS-e #{nfse.numero_nfse} autorizada com sucesso na SEFIN Nacional!')
            else:
                messages.warning(request, f'NFS-e DPS #{nfse.numero_dps}: {nfse.status} — {nfse.mensagem_retorno}')
        else:
            messages.success(request, f'NFS-e (DPS #{nfse.numero_dps}) gerada a partir dos serviços da OS! Clique em Transmitir quando desejar.')
        return redirect('fiscal:nfse_detail', pk=nfse.pk)
    except Exception as exc:
        messages.error(request, f'Erro ao gerar NFS-e da OS: {exc}')
        return redirect('servicos:os_detail', pk=os_pk)


@login_required
def nfse_detail(request, pk):
    nfse = get_object_or_404(
        NFSe.objects.select_related('empresa__pessoa', 'empresa__certificado_digital', 'tomador', 'ordem_servico', 'servico_fiscal'),
        pk=pk,
    )
    tem_certificado = bool(nfse.empresa.certificado_digital_id and nfse.empresa.certificado_digital.ativo)
    portal_emissor_url = (
        'https://www.nfse.gov.br/EmissorNacional'
        if nfse.ambiente == 'P'
        else 'https://www.producaorestrita.nfse.gov.br/EmissorNacional'
    )
    return render(request, 'fiscal/nfse_detail.html', {
        'nfse': nfse,
        'whatsapp_url': NFSeService.montar_link_whatsapp(nfse),
        'tem_certificado': tem_certificado,
        'portal_emissor_url': portal_emissor_url,
    })


@login_required
@require_POST
def nfse_importar_portal(request, pk):
    """Modo MEI (Portal gov.br): importa XML da NFS-e emitida no portal ou confirma número/chave manualmente."""
    xml_file = request.FILES.get('xml_nfse')
    try:
        if xml_file:
            nfse = NFSeService.importar_xml_nfse_autorizada(pk, xml_file.read())
            messages.success(request, f'XML importado! NFS-e #{nfse.numero_nfse or nfse.numero_dps} marcada como Autorizada.')
        else:
            numero_nfse = request.POST.get('numero_nfse', '')
            chave_acesso = request.POST.get('chave_acesso', '')
            nfse = NFSeService.confirmar_emissao_manual_mei(pk, numero_nfse=numero_nfse, chave_acesso=chave_acesso)
            messages.success(request, f'NFS-e #{nfse.numero_nfse or nfse.numero_dps} confirmada como Autorizada (Modo MEI)!')
    except Exception as exc:
        messages.error(request, f'Erro ao importar/confirmar NFS-e: {exc}')
    return redirect('fiscal:nfse_detail', pk=pk)


@login_required
@require_POST
def nfse_emitir(request, pk):
    try:
        nfse = NFSeService.emitir_nfse(pk)
        if nfse.is_autorizada:
            messages.success(request, f'NFS-e #{nfse.numero_nfse} autorizada na SEFIN Nacional!')
        else:
            messages.error(request, f'SEFIN Nacional ({nfse.codigo_erro}): {nfse.mensagem_retorno}')
    except Exception as exc:
        messages.error(request, f'Erro ao transmitir NFS-e: {exc}')
    return redirect('fiscal:nfse_detail', pk=pk)


@login_required
@require_POST
def nfse_cancelar(request, pk):
    justificativa = (request.POST.get('justificativa') or '').strip()
    motivo = request.POST.get('codigo_motivo') or '1'
    try:
        NFSeService.cancelar_nfse(pk, justificativa, codigo_motivo=motivo)
        messages.success(request, 'NFS-e cancelada com sucesso na SEFIN Nacional!')
    except Exception as exc:
        messages.error(request, f'Erro ao cancelar NFS-e: {exc}')
    return redirect('fiscal:nfse_detail', pk=pk)


@login_required
def nfse_danfse(request, pk):
    nfse = get_object_or_404(NFSe.objects.select_related('empresa__pessoa', 'tomador'), pk=pk)
    pdf_bytes = obter_danfse_pdf(nfse)
    num = nfse.numero_nfse or f'DPS-{nfse.numero_dps}'
    resp = HttpResponse(pdf_bytes, content_type='application/pdf')
    resp['Content-Disposition'] = f'inline; filename="DANFSE-{num}.pdf"'
    return resp


@login_required
def nfse_xml(request, pk):
    nfse = get_object_or_404(NFSe, pk=pk)
    num = nfse.numero_nfse or f'DPS-{nfse.numero_dps}'
    resp = HttpResponse(nfse.xml_oficial, content_type='application/xml')
    resp['Content-Disposition'] = f'attachment; filename="NFSe-{num}.xml"'
    return resp


@login_required
@require_POST
def nfse_email(request, pk):
    nfse = get_object_or_404(NFSe.objects.select_related('empresa__pessoa', 'tomador'), pk=pk)
    destino = (request.POST.get('email') or '').strip() or None
    try:
        NFSeService.enviar_email_nfse(nfse, destinatario_email=destino)
        messages.success(request, 'NFS-e (PDF + XML) enviada por e-mail com sucesso!')
    except Exception as exc:
        messages.error(request, f'Erro ao enviar e-mail: {exc}')
    return redirect('fiscal:nfse_detail', pk=pk)


@login_required
def nfse_consultar_municipio(request):
    empresa = Empresa.objects.select_related('pessoa', 'certificado_digital', 'cidade_sede').first()
    if not empresa:
        return JsonResponse({'erro': 'Nenhuma empresa cadastrada.'}, status=400)
    c_mun = (request.GET.get('codigo_ibge') or '').strip() or None
    try:
        res = NFSeService.consultar_convenio_municipio(empresa, codigo_ibge=c_mun)
        return JsonResponse({'sucesso': True, **res})
    except Exception as exc:
        return JsonResponse({'sucesso': False, 'erro': str(exc)}, status=400)
