import json
from datetime import datetime
from decimal import Decimal, InvalidOperation
from urllib.parse import quote

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.cadastros.models import Empresa, Pessoa, Produto, TipoPagamento
from apps.servicos.forms import OrdemServicoAnexoForm, OrdemServicoItemForm
from apps.servicos.models import Equipamento, ItemOrdemServico, OrdemServico
from apps.servicos.services.faturamento import faturar_os
from apps.servicos.services.numeracao import proximo_numero
from apps.servicos.services.ordem_servico import (
    aprovar_orcamento,
    cancelar_os,
    concluir_os,
    entregar_os,
    enviar_fornecedor,
    enviar_orcamento,
    iniciar_analise,
    iniciar_reparo,
)

SITUACOES_SIMPLES = [
    ('ABERTA', 'Aberta'),
    ('EM_ANALISE', 'Em orçamento'),
    ('APROVADA', 'Aprovada'),
    ('EM_REPARO', 'Em execução'),
    ('CONCLUIDA', 'Concluída'),
    ('ENTREGUE', 'Entregue'),
    ('CANCELADA', 'Cancelada'),
]

SITUACOES_VALIDAS = {code for code, _ in OrdemServico.SITUACAO_CHOICES}


def _empresa():
    return Empresa.objects.first()


def _dec(val, default='0.00') -> Decimal:
    try:
        s = str(val if val not in (None, '') else default).replace(',', '.')
        return Decimal(s)
    except (InvalidOperation, TypeError, ValueError):
        return Decimal(default)


def _montar_link_whatsapp(ordem) -> str:
    """Monta link wa.me com resumo limpo da OS/orçamento, itens e valor total."""
    empresa = _empresa()
    nome_emp = (empresa.nome_fantasia or empresa.razao_social) if empresa else 'Nossa Oficina'
    fone = ''
    if ordem.pessoa_id:
        fone = ''.join(filter(str.isdigit, (ordem.pessoa.celular_principal or ordem.pessoa.telefone_fixo or '')))
        if fone and not fone.startswith('55') and len(fone) in (10, 11):
            fone = '55' + fone

    linhas = [
        f'*{nome_emp}*',
        f'Ordem de Serviço: *{ordem.numero}* ({ordem.get_situacao_display()})',
        f'Cliente: {ordem.cliente_nome}',
        f'Equipamento/Veículo: {ordem.equipamento_descricao}',
    ]
    if ordem.km_entrada:
        linhas.append(f'KM: {ordem.km_entrada}')
    if ordem.defeito_relatado:
        linhas.append(f'Defeito/Solicitação: {ordem.defeito_relatado[:200]}')

    itens = list(ordem.itens.all())
    if itens:
        linhas.append('')
        linhas.append('*Itens / Serviços:*')
        for item in itens:
            tag = 'Peça' if item.tipo == 'PECA' else 'Serviço'
            linhas.append(f'- [{tag}] {item.descricao} ({item.quantidade:g}x R$ {item.vr_unitario:.2f}) = R$ {item.vr_total:.2f}')

    if ordem.desconto_total and ordem.desconto_total > 0:
        linhas.append(f'Desconto: - R$ {ordem.desconto_total:.2f}')
    linhas.append(f'*Total: R$ {ordem.total_cliente:.2f}*')

    if ordem.data_previsao:
        linhas.append(f'Previsão de entrega: {ordem.data_previsao:%d/%m/%Y}')

    texto = quote('\n'.join(linhas))
    return f'https://wa.me/{fone}?text={texto}' if fone else f'https://wa.me/?text={texto}'


def _validar_desconto_os(user, ordem, itens_raw: list):
    """Valida se o desconto total (itens + geral) respeita o limite do perfil do usuário."""
    from apps.core.security_audit import validar_desconto_usuario
    if ordem.esta_faturada:
        bruto = (ordem.valor_pecas or Decimal('0.00')) + (ordem.valor_servicos or Decimal('0.00'))
        desc_itens = Decimal('0.00')
    else:
        bruto = Decimal('0.00')
        desc_itens = Decimal('0.00')
        for row in itens_raw:
            qtd = max(Decimal('0.0001'), _dec(row.get('quantidade'), '1'))
            vr_unit = max(Decimal('0.00'), _dec(row.get('vr_unitario'), '0'))
            vr_desc = max(Decimal('0.00'), _dec(row.get('vr_desconto'), '0'))
            bruto += qtd * vr_unit
            desc_itens += vr_desc
    ok_desc, msg_desc = validar_desconto_usuario(user, bruto, desc_itens + (ordem.desconto_total or Decimal('0.00')))
    if not ok_desc:
        raise ValueError(msg_desc)


def _salvar_itens_os(ordem, itens_raw: list):
    """Sincroniza os itens enviados pela tela unificada (peças da tabela Produto + serviços livres)."""
    if ordem.esta_faturada:
        return
    ordem.itens.all().delete()
    for idx, row in enumerate(itens_raw, 1):
        tipo = 'SERVICO' if str(row.get('tipo', 'PECA')).upper() == 'SERVICO' else 'PECA'
        descricao = str(row.get('descricao') or '').strip()
        produto_id = row.get('produto_id') or None
        produto = Produto.objects.filter(pk_chave=produto_id).first() if produto_id else None

        if not descricao and produto is not None:
            descricao = produto.nome
        if not descricao:
            continue

        qtd = max(Decimal('0.0001'), _dec(row.get('quantidade'), '1'))
        vr_unit = max(Decimal('0.00'), _dec(row.get('vr_unitario'), '0'))
        vr_desc = max(Decimal('0.00'), _dec(row.get('vr_desconto'), '0'))

        ItemOrdemServico.objects.create(
            ordem_servico=ordem,
            tipo=tipo,
            produto=produto,
            descricao=descricao[:255],
            quantidade=qtd,
            vr_unitario=vr_unit,
            vr_desconto=vr_desc,
            coberto_garantia=bool(row.get('coberto_garantia', False)),
            ordem=idx,
        )


def _serializar_itens_os(ordem) -> str:
    if not ordem or not ordem.pk:
        return '[]'
    dados = []
    for item in ordem.itens.select_related('produto').all():
        dados.append({
            'tipo': item.tipo,
            'produto_id': item.produto_id,
            'descricao': item.descricao,
            'quantidade': float(item.quantidade),
            'vr_unitario': float(item.vr_unitario),
            'vr_desconto': float(item.vr_desconto),
            'coberto_garantia': item.coberto_garantia,
        })
    return json.dumps(dados)


def _contexto_formulario_os(ordem=None):
    tecnicos = Pessoa.objects.filter(funcionario=True, inativo=False).order_by('nome')
    return {
        'ordem': ordem,
        'situacoes': SITUACOES_SIMPLES,
        'tipos_equipamento': Equipamento.TIPO_CHOICES,
        'tecnicos': tecnicos,
        'itens_json': _serializar_itens_os(ordem),
        'pessoa_selecionada': ordem.pessoa if (ordem and ordem.pessoa_id) else None,
        'equipamento_selecionado': ordem.equipamento if (ordem and ordem.equipamento_id) else None,
    }


def _aplicar_dados_post_os(ordem, post, usuario):
    pessoa_id = post.get('pessoa') or None
    if not pessoa_id:
        raise ValueError('Selecione o cliente da Ordem de Serviço.')
    ordem.pessoa = get_object_or_404(Pessoa, pk=pessoa_id)

    equip_tipo = post.get('equipamento_tipo') or 'VEICULO'
    ordem.equipamento_tipo = equip_tipo if equip_tipo in ('VEICULO', 'EQUIPAMENTO', 'OUTRO') else 'EQUIPAMENTO'

    equip_id = post.get('equipamento') or None
    ordem.equipamento = Equipamento.objects.filter(pk=equip_id).first() if equip_id else None

    ordem.placa = (post.get('placa') or '').strip().upper()[:10]
    ordem.ano_veiculo = (post.get('ano_veiculo') or '').strip()[:10]
    ordem.km_entrada = (post.get('km_entrada') or '').strip()[:20]
    ordem.marca = (post.get('marca') or '').strip()[:120] or None
    ordem.modelo = (post.get('modelo') or '').strip()[:120] or None
    ordem.numero_serie = (post.get('numero_serie') or '').strip()[:120] or None
    ordem.acessorios = (post.get('acessorios') or '').strip() or None

    defeito = (post.get('defeito_relatado') or '').strip()
    if not defeito:
        raise ValueError('Descreva o defeito relatado ou a solicitação do cliente.')
    ordem.defeito_relatado = defeito
    ordem.diagnostico = (post.get('diagnostico') or '').strip() or None
    ordem.solucao = (post.get('solucao') or '').strip() or None
    ordem.observacoes = (post.get('observacoes') or '').strip() or None

    tecnico_id = post.get('tecnico') or None
    ordem.tecnico = Pessoa.objects.filter(pk=tecnico_id).first() if tecnico_id else None

    data_prev = (post.get('data_previsao') or '').strip()
    if data_prev:
        try:
            ordem.data_previsao = datetime.strptime(data_prev[:10], '%Y-%m-%d').date()
        except ValueError:
            ordem.data_previsao = None
    else:
        ordem.data_previsao = None

    ordem.desconto_total = max(Decimal('0.00'), _dec(post.get('desconto_total'), '0'))

    nova_sit = post.get('situacao') or 'ABERTA'
    if nova_sit not in SITUACOES_VALIDAS:
        nova_sit = 'ABERTA'

    sit_anterior = ordem.situacao if ordem.pk else ''
    ordem.situacao = nova_sit
    if nova_sit == 'CONCLUIDA' and not ordem.data_conclusao:
        ordem.data_conclusao = timezone.now()
    if nova_sit == 'ENTREGUE' and not ordem.data_entrega:
        ordem.data_entrega = timezone.now()

    return sit_anterior, nova_sit


@login_required
def os_dashboard(request):
    por_situacao = {
        linha['situacao']: linha['total']
        for linha in OrdemServico.objects.values('situacao').annotate(total=Count('pk_chave'))
    }
    abertas = OrdemServico.objects.exclude(situacao__in=['ENTREGUE', 'CANCELADA'])
    atrasadas = abertas.filter(data_previsao__lt=timezone.localdate())

    distribuicao = [
        {'situacao': value, 'label': label, 'total': por_situacao.get(value, 0)}
        for value, label in SITUACOES_SIMPLES
    ]

    return render(request, 'servicos/os_dashboard.html', {
        'por_situacao': por_situacao,
        'distribuicao': distribuicao,
        'abertas': abertas.select_related('pessoa', 'produto').order_by('data_previsao')[:10],
        'atrasadas': atrasadas.select_related('pessoa', 'produto').order_by('data_previsao')[:10],
        'total_abertas': abertas.count(),
        'total_atrasadas': atrasadas.count(),
        'situacoes': SITUACOES_SIMPLES,
        'today': timezone.localdate(),
    })


@login_required
def os_list(request):
    ordens = OrdemServico.objects.select_related(
        'pessoa', 'equipamento', 'produto', 'veiculo', 'tecnico', 'movimentacao_faturamento'
    ).prefetch_related('itens')

    termo = request.GET.get('q', '').strip()
    situacao = request.GET.get('situacao', '').strip()
    tipo_obj = request.GET.get('tipo_obj', '').strip()
    data_ini = request.GET.get('data_ini', '').strip()
    data_fim = request.GET.get('data_fim', '').strip()

    if termo:
        ordens = ordens.filter(
            Q(numero__icontains=termo)
            | Q(pessoa__nome__icontains=termo)
            | Q(placa__icontains=termo)
            | Q(veiculo__placa__icontains=termo)
            | Q(marca__icontains=termo)
            | Q(modelo__icontains=termo)
            | Q(numero_serie__icontains=termo)
            | Q(defeito_relatado__icontains=termo)
            | Q(equipamento__descricao__icontains=termo)
        )
    if situacao:
        ordens = ordens.filter(situacao=situacao)
    if tipo_obj in ('VEICULO', 'EQUIPAMENTO'):
        ordens = ordens.filter(equipamento_tipo=tipo_obj)
    if data_ini:
        ordens = ordens.filter(data_abertura__date__gte=data_ini)
    if data_fim:
        ordens = ordens.filter(data_abertura__date__lte=data_fim)

    contadores = {
        row['situacao']: row['total']
        for row in OrdemServico.objects.values('situacao').annotate(total=Count('pk_chave'))
    }

    paginator = Paginator(ordens.order_by('-pk_chave'), 25)
    page_obj = paginator.get_page(request.GET.get('page'))

    return render(request, 'servicos/os_list.html', {
        'page_obj': page_obj,
        'ordens': page_obj.object_list,
        'situacoes': SITUACOES_SIMPLES,
        'contadores': contadores,
        'filtros': {
            'q': termo,
            'situacao': situacao,
            'tipo_obj': tipo_obj,
            'data_ini': data_ini,
            'data_fim': data_fim,
        },
    })


@login_required
@transaction.atomic
def os_create(request):
    if request.method == 'POST':
        ordem = OrdemServico(usuario_criacao=request.user)
        try:
            _, nova_sit = _aplicar_dados_post_os(ordem, request.POST, request.user)
            itens_raw = json.loads(request.POST.get('itens_json') or '[]')
            _validar_desconto_os(request.user, ordem, itens_raw)
            ordem.numero = proximo_numero('OS')
            ordem.save()

            _salvar_itens_os(ordem, itens_raw)

            ordem.registrar_evento('', nova_sit, 'OS aberta.', request.user)
            messages.success(request, f'OS {ordem.numero} aberta com sucesso!')
            return redirect('servicos:os_detail', pk=ordem.pk_chave)
        except ValueError as exc:
            messages.error(request, str(exc))
        except Exception as exc:
            messages.error(request, f'Erro ao salvar OS: {exc}')

    ctx = _contexto_formulario_os(None)
    ctx['titulo'] = 'Nova Ordem de Serviço'
    return render(request, 'servicos/os_form.html', ctx)


@login_required
@transaction.atomic
def os_update(request, pk):
    ordem = get_object_or_404(OrdemServico.objects.select_related('pessoa', 'equipamento', 'tecnico'), pk=pk)
    if ordem.situacao == 'CANCELADA':
        messages.error(request, 'OS cancelada não pode ser editada.')
        return redirect('servicos:os_detail', pk=pk)

    if request.method == 'POST':
        try:
            sit_anterior, nova_sit = _aplicar_dados_post_os(ordem, request.POST, request.user)
            itens_raw = json.loads(request.POST.get('itens_json') or '[]') if not ordem.esta_faturada else []
            _validar_desconto_os(request.user, ordem, itens_raw)
            ordem.save()

            if not ordem.esta_faturada:
                _salvar_itens_os(ordem, itens_raw)

            if sit_anterior != nova_sit:
                ordem.registrar_evento(sit_anterior, nova_sit, 'Status alterado na edição.', request.user)

            messages.success(request, f'OS {ordem.numero} atualizada com sucesso!')
            return redirect('servicos:os_detail', pk=ordem.pk_chave)
        except ValueError as exc:
            messages.error(request, str(exc))
        except Exception as exc:
            messages.error(request, f'Erro ao atualizar OS: {exc}')

    ctx = _contexto_formulario_os(ordem)
    ctx['titulo'] = f'Editar OS {ordem.numero}'
    return render(request, 'servicos/os_form.html', ctx)


@login_required
def os_detail(request, pk):
    ordem = get_object_or_404(
        OrdemServico.objects.select_related(
            'pessoa', 'equipamento', 'produto', 'veiculo', 'tecnico',
            'vendedor', 'forma_pagamento', 'movimentacao_faturamento',
        ),
        pk=pk,
    )
    itens = list(ordem.itens.select_related('produto', 'variacao', 'local').all())
    tem_pecas = any(i.tipo == 'PECA' and i.produto_id for i in itens)
    itens_servicos = [i for i in itens if i.tipo == 'SERVICO']
    tem_servicos = len(itens_servicos) > 0
    tipos_pagamento = TipoPagamento.objects.filter(ativo=True).order_by('tipo_pagamento')

    # NFS-e vinculada a esta OS (prioriza ativa/não cancelada)
    from apps.fiscal.models import NFSe, ServicoFiscal
    nfses_os = list(NFSe.objects.filter(ordem_servico=ordem).order_by('-data_emissao'))
    nfse_os_ativa = next((n for n in nfses_os if n.status != 'CANCELADO'), None)
    nfse_os = nfse_os_ativa or (nfses_os[0] if nfses_os else None)
    servicos_fiscais = ServicoFiscal.objects.filter(ativo=True).order_by('c_trib_nac', 'descricao')

    # Histórico do mesmo veículo (placa) ou equipamento (nº série)
    historico_qs = OrdemServico.objects.none()
    if ordem.placa:
        historico_qs = OrdemServico.objects.filter(placa__iexact=ordem.placa).exclude(pk=ordem.pk)
    elif ordem.numero_serie:
        historico_qs = OrdemServico.objects.filter(numero_serie__iexact=ordem.numero_serie).exclude(pk=ordem.pk)

    from django.urls import reverse
    from apps.core.views_portal import gerar_token_portal
    portal_url = request.build_absolute_uri(
        reverse('core:portal_os', args=[gerar_token_portal('os', ordem.pk_chave)])
    )
    whatsapp_url = _montar_link_whatsapp(ordem)
    if portal_url:
        from urllib.parse import quote
        msg_portal = '\nAcompanhe sua OS e baixe 2ª via pelo link: ' + portal_url
        whatsapp_url = f"{whatsapp_url}{quote(msg_portal)}"

    return render(request, 'servicos/os_detail.html', {
        'ordem': ordem,
        'itens': itens,
        'itens_pecas': [i for i in itens if i.tipo == 'PECA'],
        'itens_servicos': itens_servicos,
        'tem_pecas': tem_pecas,
        'tem_servicos': tem_servicos,
        'nfse_os': nfse_os,
        'nfse_os_ativa': nfse_os_ativa,
        'servicos_fiscais': servicos_fiscais,
        'eventos': ordem.eventos.select_related('usuario').order_by('-data')[:15],
        'anexos': ordem.anexos.select_related('usuario'),
        'situacoes': SITUACOES_SIMPLES,
        'tipos_pagamento': tipos_pagamento,
        'whatsapp_url': whatsapp_url,
        'portal_url': portal_url,
        'historico_objeto': historico_qs.select_related('pessoa').order_by('-data_abertura')[:5],
        'pode_editar': ordem.situacao != 'CANCELADA',
        'hoje': timezone.localdate().isoformat(),
    })


@login_required
@require_POST
def os_mudar_status(request, pk):
    """Altera diretamente o status da OS sem burocracia, registrando histórico."""
    ordem = get_object_or_404(OrdemServico, pk=pk)
    nova_sit = (request.POST.get('situacao') or '').strip()
    if nova_sit not in SITUACOES_VALIDAS:
        messages.error(request, 'Status inválido.')
        return redirect('servicos:os_detail', pk=pk)

    anterior = ordem.situacao
    if anterior != nova_sit:
        ordem.situacao = nova_sit
        update_fields = ['situacao']
        if nova_sit == 'CONCLUIDA' and not ordem.data_conclusao:
            ordem.data_conclusao = timezone.now()
            update_fields.append('data_conclusao')
        if nova_sit == 'ENTREGUE' and not ordem.data_entrega:
            ordem.data_entrega = timezone.now()
            update_fields.append('data_entrega')
        ordem.save(update_fields=update_fields)
        ordem.registrar_evento(anterior, nova_sit, 'Alteração rápida de status.', request.user)
        messages.success(request, f'Status da OS {ordem.numero} alterado para {ordem.get_situacao_display()}.')

    next_url = request.POST.get('next')
    if next_url:
        return redirect(next_url)
    return redirect('servicos:os_detail', pk=pk)


@login_required
@require_POST
def os_faturar(request, pk):
    """Fatura a OS em 1 clique: baixa estoque das peças, gera Venda (VE) e Contas a Receber."""
    ordem = get_object_or_404(OrdemServico, pk=pk)
    forma_id = request.POST.get('forma_pagamento_id') or None
    parcelas = int(request.POST.get('parcelas') or 1)
    ja_pago = request.POST.get('ja_pago') in ('on', '1', 'true', 'True')
    venc_str = (request.POST.get('primeiro_vencimento') or '').strip()
    primeiro_venc = None
    if venc_str:
        try:
            primeiro_venc = datetime.strptime(venc_str[:10], '%Y-%m-%d').date()
        except ValueError:
            primeiro_venc = None

    try:
        res = faturar_os(
            ordem,
            usuario=request.user,
            forma_pagamento_id=forma_id,
            parcelas=parcelas,
            primeiro_vencimento=primeiro_venc,
            ja_pago=ja_pago,
        )
        msg = (
            f'OS {ordem.numero} faturada! Venda #{res["movimentacao"].pk_chave} gerada '
            f'e {len(res["titulos"])} título(s) lançado(s) no Contas a Receber.'
        )
        messages.success(request, msg)
    except ValueError as exc:
        messages.error(request, str(exc))
    except Exception as exc:
        messages.error(request, f'Erro ao faturar OS: {exc}')

    return redirect('servicos:os_detail', pk=pk)


@login_required
def os_item_add(request, pk):
    ordem = get_object_or_404(OrdemServico, pk=pk)
    if ordem.esta_faturada or ordem.situacao == 'CANCELADA':
        messages.error(request, 'OS faturada ou cancelada não permite alterar itens.')
        return redirect('servicos:os_detail', pk=pk)

    if request.method == 'POST':
        form = OrdemServicoItemForm(request.POST)
        if form.is_valid():
            item = form.save(commit=False)
            item.ordem_servico = ordem
            if not item.ordem:
                item.ordem = ordem.itens.count() + 1
            item.save()
            messages.success(request, 'Item adicionado à OS.')
        else:
            messages.error(request, 'Não foi possível adicionar o item: ' + form.errors.as_text())
    return redirect('servicos:os_detail', pk=pk)


@login_required
def os_item_remove(request, pk, item_pk):
    ordem = get_object_or_404(OrdemServico, pk=pk)
    if ordem.esta_faturada or ordem.situacao == 'CANCELADA':
        messages.error(request, 'OS faturada ou cancelada não permite remover itens.')
        return redirect('servicos:os_detail', pk=pk)

    item = get_object_or_404(ordem.itens, pk=item_pk)
    if request.method == 'POST':
        item.delete()
        messages.success(request, 'Item removido da OS.')
    return redirect('servicos:os_detail', pk=pk)


@login_required
def os_avancar(request, pk):
    """Compatibilidade com transições legadas."""
    ordem = get_object_or_404(OrdemServico, pk=pk)
    if request.method != 'POST':
        return redirect('servicos:os_detail', pk=pk)
    acao = request.POST.get('acao', '')
    try:
        if acao == 'iniciar_analise':
            iniciar_analise(ordem, usuario=request.user)
        elif acao == 'enviar_orcamento':
            enviar_orcamento(ordem, usuario=request.user)
        elif acao == 'aprovar':
            aprovar_orcamento(ordem, usuario=request.user)
        elif acao == 'iniciar_reparo':
            iniciar_reparo(ordem, usuario=request.user)
        elif acao == 'enviar_fornecedor':
            enviar_fornecedor(ordem, usuario=request.user)
        elif acao == 'concluir':
            concluir_os(ordem, usuario=request.user)
        elif acao == 'entregar':
            entregar_os(ordem, usuario=request.user)
        elif acao == 'cancelar':
            cancelar_os(ordem, usuario=request.user, motivo=request.POST.get('motivo', ''))
        messages.success(request, 'Situação da OS atualizada.')
    except ValueError as exc:
        messages.error(request, str(exc))
    return redirect('servicos:os_detail', pk=pk)


@login_required
def os_anexo_add(request, pk):
    ordem = get_object_or_404(OrdemServico, pk=pk)
    if request.method == 'POST':
        form = OrdemServicoAnexoForm(request.POST, request.FILES)
        if form.is_valid():
            anexo = form.save(commit=False)
            anexo.ordem_servico = ordem
            anexo.usuario = request.user
            if not anexo.nome:
                anexo.nome = anexo.arquivo.name
            anexo.save()
            messages.success(request, 'Anexo adicionado.')
        else:
            messages.error(request, 'Não foi possível anexar: ' + form.errors.as_text())
    return redirect('servicos:os_detail', pk=pk)


@login_required
def os_anexo_remove(request, pk, anexo_pk):
    ordem = get_object_or_404(OrdemServico, pk=pk)
    anexo = get_object_or_404(ordem.anexos, pk=anexo_pk)
    if request.method == 'POST':
        anexo.arquivo.delete(save=False)
        anexo.delete()
        messages.success(request, 'Anexo removido.')
    return redirect('servicos:os_detail', pk=pk)


@login_required
def os_excluir(request, pk):
    ordem = get_object_or_404(OrdemServico, pk=pk)
    if request.method == 'POST':
        if ordem.esta_faturada:
            messages.error(request, 'OS já faturada não pode ser excluída.')
        else:
            numero = ordem.numero
            ordem.delete()
            messages.success(request, f'OS {numero} excluída.')
            return redirect('servicos:os_list')
    return redirect('servicos:os_detail', pk=pk)


@login_required
def os_print(request, pk, modelo='os'):
    ordem = get_object_or_404(
        OrdemServico.objects.select_related(
            'pessoa', 'equipamento', 'veiculo', 'produto', 'tecnico', 'vendedor', 'forma_pagamento'
        ),
        pk=pk,
    )
    itens = ordem.itens.select_related('produto', 'variacao')
    return render(request, 'servicos/os_print.html', {
        'ordem': ordem,
        'itens': itens,
        'itens_produtos': itens.filter(tipo='PECA'),
        'itens_servicos': itens.filter(tipo='SERVICO'),
        'empresa': _empresa(),
        'modelo': modelo,
    })
