"""
Portal Público do Cliente (acesso por link único sem senha via WhatsApp).
Permite acompanhar OS em tempo real, aprovar/recusar Orçamento com 1 clique
e baixar 2ª via de DANFE, DANFSe e Boletos Bancários.
"""

from django.core.signing import BadSignature, Signer
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from apps.cadastros.models import BoletoBancario, Empresa, TituloFinanceiro
from apps.core.security_audit import registrar_auditoria
from apps.fiscal.models import NFe, NFSe
from apps.servicos.models import Orcamento, OrdemServico


def gerar_token_portal(tipo: str, pk: int) -> str:
    """Gera token assinado permanente e seguro para URL pública."""
    signer = Signer(salt=f'portal-cliente-{tipo}', sep='.')
    return signer.sign(str(pk))


def validar_token_portal(tipo: str, token: str) -> int:
    """Valida token do portal e retorna o ID numérico ou levanta Http404."""
    signer = Signer(salt=f'portal-cliente-{tipo}', sep='.')
    try:
        raw = signer.unsign(token)
        return int(raw)
    except (BadSignature, ValueError, TypeError):
        raise Http404('Link do portal inválido ou expirado.')


def _obter_empresa():
    try:
        return Empresa.objects.select_related('pessoa').first()
    except Exception:
        return None


def _documentos_os(ordem: OrdemServico):
    """Retorna NF-e, NFS-e e Boletos autorizados/emitidos vinculados à OS."""
    nfes = []
    boletos = []
    if ordem.movimentacao_faturamento_id:
        for nfe in NFe.objects.filter(
            movimentacao_id=ordem.movimentacao_faturamento_id,
            status__in=['AUTORIZADO', 'CONTINGENCIA'],
        ).order_by('-pk'):
            nfes.append({
                'obj': nfe,
                'token': gerar_token_portal('danfe', nfe.pk),
            })

        titulos_ids = list(
            TituloFinanceiro.objects.filter(
                movimentacao_estoque_id=ordem.movimentacao_faturamento_id
            ).values_list('pk_chave', flat=True)
        )
        if titulos_ids:
            for bol in BoletoBancario.objects.filter(
                titulo_financeiro_id__in=titulos_ids,
                status__in=['REGISTRADO', 'VENCIDO', 'PAGO'],
            ).select_related('conta_bancaria__agencia__banco').order_by('data_vencimento'):
                boletos.append({
                    'obj': bol,
                    'token': gerar_token_portal('boleto', bol.pk_chave),
                })

    nfses = []
    for nfse in NFSe.objects.filter(
        ordem_servico=ordem,
        status='AUTORIZADO',
    ).order_by('-pk'):
        nfses.append({
            'obj': nfse,
            'token': gerar_token_portal('danfse', nfse.pk),
        })

    return nfes, nfses, boletos


def portal_os_view(request, token):
    pk = validar_token_portal('os', token)
    ordem = get_object_or_404(
        OrdemServico.objects.select_related('pessoa', 'equipamento', 'veiculo', 'tecnico'),
        pk_chave=pk,
    )
    mensagem_feedback = None
    erro_feedback = None

    if request.method == 'POST':
        acao = (request.POST.get('acao') or '').strip().lower()
        obs_cliente = (request.POST.get('observacao_cliente') or '').strip()
        if ordem.situacao in ('ABERTA', 'EM_ANALISE', 'AGUARDANDO_APROVACAO'):
            sit_ant = ordem.situacao
            if acao == 'aprovar':
                ordem.situacao = 'APROVADA'
                ordem.save(update_fields=['situacao'])
                desc = 'Orçamento aprovado pelo cliente via Portal Público.'
                if obs_cliente:
                    desc += f' Obs.: {obs_cliente}'
                ordem.registrar_evento(sit_ant, 'APROVADA', desc)
                registrar_auditoria(
                    acao='EDICAO',
                    modulo='SERVICOS',
                    descricao=f'OS {ordem.numero}: {desc}',
                    modelo='OrdemServico',
                    objeto_id=ordem.pk_chave,
                )
                mensagem_feedback = 'OS aprovada com sucesso! Nossa equipe dará andamento ao serviço.'
            elif acao == 'recusar':
                ordem.situacao = 'EM_ANALISE'
                ordem.save(update_fields=['situacao'])
                desc = 'Cliente solicitou revisão / recusou via Portal Público.'
                if obs_cliente:
                    desc += f' Motivo: {obs_cliente}'
                ordem.registrar_evento(sit_ant, 'EM_ANALISE', desc)
                registrar_auditoria(
                    acao='EDICAO',
                    modulo='SERVICOS',
                    descricao=f'OS {ordem.numero}: {desc}',
                    modelo='OrdemServico',
                    objeto_id=ordem.pk_chave,
                )
                mensagem_feedback = 'Sua solicitação de revisão foi enviada para nossa equipe.'
        else:
            erro_feedback = 'Esta OS não está mais aguardando aprovação.'

    itens = list(ordem.itens.select_related('produto').all())
    itens_pecas = [i for i in itens if i.tipo == 'PECA']
    itens_servicos = [i for i in itens if i.tipo == 'SERVICO']
    eventos = list(ordem.eventos.order_by('-data')[:15])
    nfes, nfses, boletos = _documentos_os(ordem)

    etapas = [
        ('ABERTA', 'Aberta'),
        ('EM_ANALISE', 'Em Orçamento'),
        ('APROVADA', 'Aprovada'),
        ('EM_REPARO', 'Em Execução'),
        ('CONCLUIDA', 'Concluída'),
        ('ENTREGUE', 'Entregue'),
    ]
    ordem_etapas = {cod: idx for idx, (cod, _) in enumerate(etapas)}
    sit_map = ordem.situacao
    if sit_map == 'AGUARDANDO_APROVACAO':
        sit_map = 'EM_ANALISE'
    elif sit_map == 'NO_FORNECEDOR':
        sit_map = 'EM_REPARO'
    etapa_atual_idx = ordem_etapas.get(sit_map, 0)

    return render(request, 'core/portal_os.html', {
        'empresa': _obter_empresa(),
        'ordem': ordem,
        'itens_pecas': itens_pecas,
        'itens_servicos': itens_servicos,
        'eventos': eventos,
        'nfes': nfes,
        'nfses': nfses,
        'boletos': boletos,
        'etapas': etapas,
        'etapa_atual_idx': etapa_atual_idx,
        'pode_aprovar': ordem.situacao in ('ABERTA', 'EM_ANALISE', 'AGUARDANDO_APROVACAO'),
        'mensagem_feedback': mensagem_feedback,
        'erro_feedback': erro_feedback,
    })


def portal_orcamento_view(request, token):
    pk = validar_token_portal('orcamento', token)
    orcamento = get_object_or_404(
        Orcamento.objects.select_related('pessoa', 'vendedor', 'forma_pagamento'),
        pk_chave=pk,
    )
    mensagem_feedback = None
    erro_feedback = None

    if request.method == 'POST':
        acao = (request.POST.get('acao') or '').strip().lower()
        obs_cliente = (request.POST.get('observacao_cliente') or '').strip()
        if orcamento.situacao in ('RASCUNHO', 'ENVIADO'):
            if acao == 'aprovar':
                orcamento.situacao = 'APROVADO'
                orcamento.aprovado_em = timezone.now()
                if obs_cliente:
                    orcamento.observacoes = ((orcamento.observacoes or '') + f'\n[Portal Cliente]: {obs_cliente}').strip()
                orcamento.save()
                registrar_auditoria(
                    acao='EDICAO',
                    modulo='COMERCIAL',
                    descricao=f'Orçamento {orcamento.numero}: aprovado pelo cliente via Portal Público.',
                    modelo='Orcamento',
                    objeto_id=orcamento.pk_chave,
                )
                mensagem_feedback = 'Orçamento aprovado com sucesso! Obrigado pela preferência.'
            elif acao == 'reprovar':
                orcamento.situacao = 'REPROVADO'
                if obs_cliente:
                    orcamento.observacoes = ((orcamento.observacoes or '') + f'\n[Recusa Cliente]: {obs_cliente}').strip()
                orcamento.save()
                registrar_auditoria(
                    acao='EDICAO',
                    modulo='COMERCIAL',
                    descricao=f'Orçamento {orcamento.numero}: recusado pelo cliente via Portal Público.',
                    modelo='Orcamento',
                    objeto_id=orcamento.pk_chave,
                )
                mensagem_feedback = 'Resposta registrada. Nossa equipe comercial entrará em contato se necessário.'
        else:
            erro_feedback = 'Este orçamento já foi respondido ou convertido.'

    itens = list(orcamento.itens.select_related('produto').all())
    return render(request, 'core/portal_orcamento.html', {
        'empresa': _obter_empresa(),
        'orcamento': orcamento,
        'itens': itens,
        'pode_aprovar': orcamento.situacao in ('RASCUNHO', 'ENVIADO'),
        'mensagem_feedback': mensagem_feedback,
        'erro_feedback': erro_feedback,
    })


def portal_danfe_pdf(request, token):
    pk = validar_token_portal('danfe', token)
    nfe = get_object_or_404(NFe, pk=pk)
    if nfe.status not in ('AUTORIZADO', 'CONTINGENCIA'):
        raise Http404('DANFE não disponível para este documento.')
    from apps.fiscal.views import nfe_danfe
    return nfe_danfe.__wrapped__(request, pk)


def portal_danfse_pdf(request, token):
    pk = validar_token_portal('danfse', token)
    nfse = get_object_or_404(NFSe.objects.select_related('empresa__pessoa', 'tomador'), pk=pk)
    if nfse.status != 'AUTORIZADO':
        raise Http404('DANFSe não disponível para este documento.')
    from apps.fiscal.views_nfse import obter_danfse_pdf
    pdf_bytes = obter_danfse_pdf(nfse)
    num = nfse.numero_nfse or f'DPS-{nfse.numero_dps}'
    resp = HttpResponse(pdf_bytes, content_type='application/pdf')
    resp['Content-Disposition'] = f'inline; filename="DANFSE-{num}.pdf"'
    return resp


def portal_boleto_pdf(request, token):
    pk = validar_token_portal('boleto', token)
    boleto = get_object_or_404(
        BoletoBancario.objects.select_related('conta_bancaria__agencia__banco', 'pagador'),
        pk_chave=pk,
    )
    if boleto.url_boleto_externo and request.GET.get('local') != '1':
        return redirect(boleto.url_boleto_externo)
    from apps.cadastros.views.bancario_views import gerar_boleto_pdf
    pdf_bytes = gerar_boleto_pdf(boleto)
    resp = HttpResponse(pdf_bytes, content_type='application/pdf')
    resp['Content-Disposition'] = f'inline; filename="boleto_{boleto.nosso_numero}.pdf"'
    return resp
