import json
from decimal import Decimal

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from apps.cadastros.models import Empresa, Produto
from apps.servicos.forms import OrcamentoForm, OrcamentoItemForm
from apps.servicos.models import ItemOrcamento, Orcamento, PedidoVenda
from apps.servicos.services.numeracao import proximo_numero
from apps.servicos.services.orcamento import converter_em_pedido
from apps.servicos.services.pedido import cancelar_pedido, confirmar_pedido


def _empresa():
    return Empresa.objects.first()


@login_required
def orcamento_list(request):
    orcamentos = Orcamento.objects.select_related('pessoa', 'vendedor')
    termo = request.GET.get('q', '').strip()
    situacao = request.GET.get('situacao', '').strip()
    data_ini = request.GET.get('data_ini', '').strip()
    data_fim = request.GET.get('data_fim', '').strip()

    if termo:
        orcamentos = orcamentos.filter(
            Q(numero__icontains=termo)
            | Q(pessoa__nome__icontains=termo)
            | Q(nome_cliente__icontains=termo)
            | Q(cpf_cnpj_cliente__icontains=termo)
        )
    if situacao:
        orcamentos = orcamentos.filter(situacao=situacao)
    if data_ini:
        orcamentos = orcamentos.filter(data_emissao__gte=data_ini)
    if data_fim:
        orcamentos = orcamentos.filter(data_emissao__lte=data_fim)

    paginator = Paginator(orcamentos.order_by('-pk_chave'), 30)
    page_obj = paginator.get_page(request.GET.get('page'))

    return render(request, 'servicos/orcamento_list.html', {
        'page_obj': page_obj,
        'orcamentos': page_obj.object_list,
        'situacoes': Orcamento.SITUACAO_CHOICES,
        'filtros': {
            'q': termo,
            'situacao': situacao,
            'data_ini': data_ini,
            'data_fim': data_fim,
        },
    })


def _serializar_itens_orcamento(orcamento) -> str:
    if not orcamento or not orcamento.pk:
        return '[]'
    dados = []
    for it in orcamento.itens.select_related('produto').all():
        dados.append({
            'produto_id': it.produto_id,
            'descricao': it.descricao or (it.produto.nome if it.produto_id else ''),
            'quantidade': float(it.quantidade or 1),
            'vr_unitario': float(it.vr_unitario or 0),
            'vr_desconto': float(it.vr_desconto or 0),
        })
    return json.dumps(dados)


def _salvar_itens_orcamento(orcamento, itens_raw: list):
    if not isinstance(itens_raw, list):
        return
    orcamento.itens.all().delete()
    for idx, row in enumerate(itens_raw, 1):
        pid = row.get('produto_id')
        if not pid:
            continue
        prod = Produto.objects.filter(pk_chave=pid).first()
        if not prod:
            continue
        qtd = max(Decimal('0.0001'), _dec_pedido(row.get('quantidade'), '1'))
        v_unit = max(Decimal('0.00'), _dec_pedido(row.get('vr_unitario'), str(prod.preco_venda or 0)))
        v_desc = max(Decimal('0.00'), _dec_pedido(row.get('vr_desconto'), '0'))
        ItemOrcamento.objects.create(
            orcamento=orcamento,
            produto=prod,
            descricao=(row.get('descricao') or prod.nome)[:255],
            quantidade=qtd,
            vr_unitario=v_unit,
            vr_desconto=v_desc,
            ordem=idx,
        )


@login_required
def orcamento_create(request):
    if request.method == 'POST':
        form = OrcamentoForm(request.POST)
        if form.is_valid():
            with transaction.atomic():
                orcamento = form.save(commit=False)
                orcamento.numero = proximo_numero('ORC')
                orcamento.usuario_criacao = request.user
                orcamento.save()
                if 'itens_json' in request.POST:
                    itens_raw = json.loads(request.POST.get('itens_json') or '[]')
                    _salvar_itens_orcamento(orcamento, itens_raw)
            messages.success(request, f'Orçamento {orcamento.numero} criado com sucesso.')
            return redirect('servicos:orcamento_detail', pk=orcamento.pk_chave)
    else:
        form = OrcamentoForm()

    return render(request, 'servicos/orcamento_form.html', {
        'form': form,
        'titulo': 'Novo orçamento',
        'orcamento': None,
        'itens_json': request.POST.get('itens_json') or '[]' if request.method == 'POST' else '[]',
    })


@login_required
def orcamento_detail(request, pk):
    orcamento = get_object_or_404(
        Orcamento.objects.select_related('pessoa', 'vendedor', 'forma_pagamento', 'transportadora'),
        pk=pk,
    )
    pedido = getattr(orcamento, 'pedido', None)
    from urllib.parse import quote
    from django.urls import reverse
    from apps.core.views_portal import gerar_token_portal

    portal_url = request.build_absolute_uri(
        reverse('core:portal_orcamento', args=[gerar_token_portal('orcamento', orcamento.pk_chave)])
    )
    tel_cli = ''
    if orcamento.pessoa:
        tel_raw = orcamento.pessoa.celular_principal or orcamento.pessoa.telefone_fixo or ''
        tel_cli = ''.join(c for c in tel_raw if c.isdigit())
        if tel_cli and not tel_cli.startswith('55'):
            tel_cli = f'55{tel_cli}'
    msg_wa = quote(
        f'Olá! Segue o link do seu Orçamento {orcamento.numero} '
        f'(R$ {orcamento.valor_total:.2f}) para visualização e aprovação em 1 clique:\n{portal_url}'
    )
    portal_whatsapp_url = f'https://wa.me/{tel_cli}?text={msg_wa}' if tel_cli else f'https://wa.me/?text={msg_wa}'

    return render(request, 'servicos/orcamento_detail.html', {
        'orcamento': orcamento,
        'itens': orcamento.itens.select_related('produto', 'variacao'),
        'pedido': pedido,
        'form_item': OrcamentoItemForm(),
        'pode_editar': orcamento.situacao != 'CONVERTIDO',
        'situacoes': Orcamento.SITUACAO_CHOICES,
        'portal_url': portal_url,
        'portal_whatsapp_url': portal_whatsapp_url,
    })


@login_required
def orcamento_update(request, pk):
    orcamento = get_object_or_404(Orcamento, pk=pk)
    if orcamento.situacao == 'CONVERTIDO':
        messages.error(request, 'Orçamento convertido não pode ser editado.')
        return redirect('servicos:orcamento_detail', pk=pk)

    if request.method == 'POST':
        form = OrcamentoForm(request.POST, instance=orcamento)
        if form.is_valid():
            with transaction.atomic():
                orcamento = form.save(commit=False)
                if orcamento.situacao == 'ENVIADO' and not orcamento.enviado_em:
                    orcamento.enviado_em = timezone.now()
                if orcamento.situacao == 'APROVADO' and not orcamento.aprovado_em:
                    orcamento.aprovado_em = timezone.now()
                orcamento.save()
                if 'itens_json' in request.POST:
                    itens_raw = json.loads(request.POST.get('itens_json') or '[]')
                    _salvar_itens_orcamento(orcamento, itens_raw)
            messages.success(request, 'Orçamento atualizado.')
            return redirect('servicos:orcamento_detail', pk=pk)
    else:
        form = OrcamentoForm(instance=orcamento)

    return render(request, 'servicos/orcamento_form.html', {
        'form': form,
        'titulo': f'Editar orçamento {orcamento.numero}',
        'orcamento': orcamento,
        'itens_json': _serializar_itens_orcamento(orcamento),
    })


@login_required
def orcamento_item_add(request, pk):
    orcamento = get_object_or_404(Orcamento, pk=pk)
    if orcamento.situacao == 'CONVERTIDO':
        messages.error(request, 'Orçamento convertido não pode ser alterado.')
        return redirect('servicos:orcamento_detail', pk=pk)

    if request.method == 'POST':
        form = OrcamentoItemForm(request.POST)
        if form.is_valid():
            item = form.save(commit=False)
            item.orcamento = orcamento
            if not item.ordem:
                item.ordem = orcamento.itens.count() + 1
            item.save()
            messages.success(request, 'Item adicionado ao orçamento.')
        else:
            messages.error(request, 'Não foi possível adicionar o item: ' + form.errors.as_text())
    return redirect('servicos:orcamento_detail', pk=pk)


@login_required
def orcamento_item_remove(request, pk, item_pk):
    orcamento = get_object_or_404(Orcamento, pk=pk)
    if orcamento.situacao == 'CONVERTIDO':
        messages.error(request, 'Orçamento convertido não pode ser alterado.')
        return redirect('servicos:orcamento_detail', pk=pk)

    item = get_object_or_404(orcamento.itens, pk=item_pk)
    if request.method == 'POST':
        item.delete()
        messages.success(request, 'Item removido.')
    return redirect('servicos:orcamento_detail', pk=pk)


@login_required
def orcamento_status(request, pk):
    orcamento = get_object_or_404(Orcamento, pk=pk)
    if request.method == 'POST':
        nova = request.POST.get('situacao', '').strip()
        permitidas = {choice[0] for choice in Orcamento.SITUACAO_CHOICES}
        if orcamento.situacao == 'CONVERTIDO':
            messages.error(request, 'Orçamento convertido não pode ter a situação alterada.')
        elif nova not in permitidas or nova == 'CONVERTIDO':
            messages.error(request, 'Situação inválida.')
        else:
            orcamento.situacao = nova
            if nova == 'ENVIADO':
                orcamento.enviado_em = timezone.now()
            if nova == 'APROVADO':
                orcamento.aprovado_em = timezone.now()
            orcamento.save(update_fields=['situacao', 'enviado_em', 'aprovado_em'])
            messages.success(request, f'Situação alterada para {orcamento.get_situacao_display()}.')
    return redirect('servicos:orcamento_detail', pk=pk)


@login_required
def orcamento_converter(request, pk):
    orcamento = get_object_or_404(Orcamento, pk=pk)
    if request.method == 'POST':
        try:
            pedido = converter_em_pedido(orcamento, usuario=request.user)
            messages.success(request, f'Orçamento convertido no pedido #{pedido.pk_chave}.')
            return redirect('servicos:pedido_detail', pk=pedido.pk_chave)
        except ValueError as exc:
            messages.error(request, str(exc))
    return redirect('servicos:orcamento_detail', pk=pk)


@login_required
def orcamento_excluir(request, pk):
    orcamento = get_object_or_404(Orcamento, pk=pk)
    if request.method == 'POST':
        if orcamento.situacao == 'CONVERTIDO':
            messages.error(request, 'Orçamento convertido não pode ser excluído.')
        else:
            numero = orcamento.numero
            orcamento.delete()
            messages.success(request, f'Orçamento {numero} excluído.')
            return redirect('servicos:orcamento_list')
    return redirect('servicos:orcamento_detail', pk=pk)


@login_required
def orcamento_print(request, pk, modelo='completa'):
    orcamento = get_object_or_404(
        Orcamento.objects.select_related('pessoa', 'vendedor', 'forma_pagamento', 'transportadora'),
        pk=pk,
    )
    return render(request, 'servicos/orcamento_print.html', {
        'orcamento': orcamento,
        'itens': orcamento.itens.select_related('produto', 'variacao'),
        'empresa': _empresa(),
        'modelo': modelo,
    })


@login_required
def pedido_list(request):
    pedidos = PedidoVenda.objects.select_related(
        'movimentacao', 'movimentacao__pessoa', 'movimentacao__vendedor',
        'forma_pagamento', 'orcamento', 'ordem_servico',
    )
    termo = request.GET.get('q', '').strip()
    situacao = request.GET.get('situacao', '').strip()
    if termo:
        filtro = Q(movimentacao__pessoa__nome__icontains=termo) | Q(observacoes__icontains=termo)
        if termo.isdigit():
            filtro |= Q(pk_chave=int(termo))
        pedidos = pedidos.filter(filtro)
    if situacao:
        pedidos = pedidos.filter(situacao=situacao)

    paginator = Paginator(pedidos.order_by('-pk_chave'), 25)
    page_obj = paginator.get_page(request.GET.get('page'))
    return render(request, 'servicos/pedido_list.html', {
        'page_obj': page_obj,
        'pedidos': page_obj.object_list,
        'situacoes': PedidoVenda.SITUACAO_CHOICES,
        'filtro_situacao': situacao,
        'filtro_q': termo,
    })


def _dec_pedido(val, default='0.00'):
    from decimal import Decimal, InvalidOperation
    try:
        return Decimal(str(val if val not in (None, '') else default).replace(',', '.'))
    except (InvalidOperation, TypeError, ValueError):
        return Decimal(default)


def _parse_date_opt(val):
    from datetime import datetime
    s = (val or '').strip()
    if not s:
        return None
    try:
        return datetime.strptime(s[:10], '%Y-%m-%d').date()
    except ValueError:
        return None


def _contexto_form_pedido(pedido=None):
    import json
    from apps.cadastros.models import Pessoa, TipoPagamento

    vendedores = Pessoa.objects.filter(vendedor=True, inativo=False).order_by('nome')
    transportadoras = Pessoa.objects.filter(transportador=True, inativo=False).order_by('nome')
    tipos_pagamento = TipoPagamento.objects.filter(ativo=True).order_by('tipo_pagamento')

    itens_list = []
    if pedido and pedido.pk:
        for it in pedido.movimentacao.itens.select_related('produto').all():
            itens_list.append({
                'produto_id': it.produto_id,
                'nome': it.produto.nome if it.produto_id else '',
                'codigo': it.produto.codigo or str(it.produto_id) if it.produto_id else '',
                'unidade': it.produto.unidade_venda.simbolo if (it.produto_id and it.produto.unidade_venda_id) else 'UN',
                'quantidade': float(abs(it.quantidade)),
                'vr_unitario': float(abs(it.vr_unitario_bruto)),
                'vr_desconto': float(abs(it.vr_desconto_total or 0)),
            })

    return {
        'pedido': pedido,
        'vendedores': vendedores,
        'transportadoras': transportadoras,
        'tipos_pagamento': tipos_pagamento,
        'condicoes': PedidoVenda.CONDICAO_CHOICES,
        'modalidades_frete': PedidoVenda.MODALIDADE_FRETE_CHOICES,
        'itens_json': json.dumps(itens_list),
        'cliente_selecionado': pedido.movimentacao.pessoa if (pedido and pedido.pk) else None,
        'hoje': timezone.localdate().isoformat(),
    }


def _salvar_pedido_detalhado(request, pedido=None):
    import json
    from decimal import Decimal
    from django.db import transaction
    from apps.cadastros.models import (
        ItemMovimentacaoEstoque,
        MovimentacaoEstoque,
        Pessoa,
        Produto,
        TipoPagamento,
    )
    from apps.servicos.services.estoque import local_padrao

    post = request.POST
    cliente_id = post.get('pessoa') or None
    if not cliente_id:
        raise ValueError('Selecione o cliente do pedido.')
    cliente = get_object_or_404(Pessoa, pk=cliente_id)

    itens_raw = json.loads(post.get('itens_json') or '[]')
    itens_validos = [i for i in itens_raw if i.get('produto_id') and _dec_pedido(i.get('quantidade'), '0') > 0]
    if not itens_validos:
        raise ValueError('Adicione pelo menos um produto ao pedido de venda.')

    vendedor_id = post.get('vendedor') or None
    vendedor = Pessoa.objects.filter(pk=vendedor_id).first() if vendedor_id else None

    forma_id = post.get('forma_pagamento') or None
    forma = TipoPagamento.objects.filter(pk=forma_id).first() if forma_id else None

    transp_id = post.get('transportadora') or None
    transportadora = Pessoa.objects.filter(pk=transp_id).first() if transp_id else None

    desconto_geral = max(Decimal('0.00'), _dec_pedido(post.get('desconto_total'), '0'))
    acrescimo_geral = max(Decimal('0.00'), _dec_pedido(post.get('acrescimo_total'), '0'))
    frete = max(Decimal('0.00'), _dec_pedido(post.get('frete'), '0'))

    subtotal_bruto = Decimal('0.00')
    desconto_itens = Decimal('0.00')
    for row in itens_validos:
        prod_tmp = Produto.objects.filter(pk_chave=row['produto_id']).only('preco_venda').first()
        qtd_tmp = abs(_dec_pedido(row.get('quantidade'), '1'))
        v_unit_tmp = max(Decimal('0.00'), _dec_pedido(row.get('vr_unitario'), str(prod_tmp.preco_venda if prod_tmp else 0)))
        v_desc_tmp = max(Decimal('0.00'), _dec_pedido(row.get('vr_desconto'), '0'))
        subtotal_bruto += qtd_tmp * v_unit_tmp
        desconto_itens += v_desc_tmp

    from apps.core.security_audit import validar_desconto_usuario
    ok_desc, msg_desc = validar_desconto_usuario(request.user, subtotal_bruto, desconto_itens + desconto_geral)
    if not ok_desc:
        raise ValueError(msg_desc)
    modalidade_frete = int(post.get('modalidade_frete') or 9)
    condicao = post.get('condicao_pagamento') or 'AV'
    parcelas = max(1, int(post.get('parcelas') or 1))
    intervalo = max(1, int(post.get('intervalo_dias') or 30))
    primeiro_venc = _parse_date_opt(post.get('primeiro_vencimento'))
    data_entrega = _parse_date_opt(post.get('data_entrega_prevista'))
    obs = (post.get('observacoes') or '').strip()
    obs_int = (post.get('observacoes_internas') or '').strip()
    local = local_padrao()

    with transaction.atomic():
        if pedido is None:
            mov = MovimentacaoEstoque.objects.create(
                pessoa=cliente,
                vendedor=vendedor,
                tipo_movimento='VE',
                local=local,
                vr_desconto=desconto_geral,
                vr_acrescimo=acrescimo_geral + frete,
                observacao=obs or obs_int or 'Pedido de Venda',
                usuario_criacao=request.user,
            )
            pedido = PedidoVenda.objects.create(
                movimentacao=mov,
                situacao='RASCUNHO',
                origem='MANUAL',
                forma_pagamento=forma,
                condicao_pagamento=condicao,
                parcelas=parcelas,
                primeiro_vencimento=primeiro_venc,
                intervalo_dias=intervalo,
                frete=frete,
                modalidade_frete=modalidade_frete,
                transportadora=transportadora,
                data_entrega_prevista=data_entrega,
                observacoes=obs,
                observacoes_internas=obs_int,
                usuario_criacao=request.user,
            )
        else:
            mov = pedido.movimentacao
            mov.pessoa = cliente
            mov.vendedor = vendedor
            mov.vr_desconto = desconto_geral
            mov.vr_acrescimo = acrescimo_geral + frete
            mov.observacao = obs or obs_int or mov.observacao
            mov.save()

            pedido.forma_pagamento = forma
            pedido.condicao_pagamento = condicao
            pedido.parcelas = parcelas
            pedido.primeiro_vencimento = primeiro_venc
            pedido.intervalo_dias = intervalo
            pedido.frete = frete
            pedido.modalidade_frete = modalidade_frete
            pedido.transportadora = transportadora
            pedido.data_entrega_prevista = data_entrega
            pedido.observacoes = obs
            pedido.observacoes_internas = obs_int
            pedido.save()

            mov.itens.all().delete()

        for row in itens_validos:
            prod = get_object_or_404(Produto, pk_chave=row['produto_id'])
            qtd = abs(_dec_pedido(row.get('quantidade'), '1'))
            v_unit = max(Decimal('0.00'), _dec_pedido(row.get('vr_unitario'), str(prod.preco_venda)))
            v_desc = max(Decimal('0.00'), _dec_pedido(row.get('vr_desconto'), '0'))
            ItemMovimentacaoEstoque.objects.create(
                movimentacao=mov,
                produto=prod,
                local=prod.local_padrao or local,
                quantidade=-qtd,
                vr_unitario_bruto=v_unit,
                vr_unitario_liquido=v_unit,
                vr_desconto_total=v_desc,
                vr_acrescimo_total=Decimal('0.00'),
                observacao=f'Pedido #{pedido.pk_chave}',
            )

        mov.recalcular_totais()

    return pedido


@login_required
def pedido_create(request):
    if request.method == 'POST':
        try:
            pedido = _salvar_pedido_detalhado(request, pedido=None)
            messages.success(request, f'Pedido de Venda {pedido.numero_formatado} criado com sucesso!')
            return redirect('servicos:pedido_detail', pk=pedido.pk_chave)
        except ValueError as exc:
            messages.error(request, str(exc))
        except Exception as exc:
            messages.error(request, f'Erro ao criar pedido: {exc}')

    ctx = _contexto_form_pedido(None)
    ctx['titulo'] = 'Novo Pedido de Venda'
    return render(request, 'servicos/pedido_form.html', ctx)


@login_required
def pedido_update(request, pk):
    pedido = get_object_or_404(
        PedidoVenda.objects.select_related('movimentacao__pessoa', 'movimentacao__vendedor'),
        pk=pk,
    )
    if not pedido.pode_editar:
        messages.error(request, 'Apenas pedidos em rascunho podem ser editados.')
        return redirect('servicos:pedido_detail', pk=pk)

    if request.method == 'POST':
        try:
            pedido = _salvar_pedido_detalhado(request, pedido=pedido)
            messages.success(request, f'Pedido {pedido.numero_formatado} atualizado com sucesso!')
            return redirect('servicos:pedido_detail', pk=pedido.pk_chave)
        except ValueError as exc:
            messages.error(request, str(exc))
        except Exception as exc:
            messages.error(request, f'Erro ao atualizar pedido: {exc}')

    ctx = _contexto_form_pedido(pedido)
    ctx['titulo'] = f'Editar Pedido {pedido.numero_formatado}'
    return render(request, 'servicos/pedido_form.html', ctx)


@login_required
def pedido_detail(request, pk):
    from urllib.parse import quote

    pedido = get_object_or_404(
        PedidoVenda.objects.select_related(
            'movimentacao', 'movimentacao__pessoa', 'movimentacao__vendedor',
            'forma_pagamento', 'transportadora', 'orcamento', 'ordem_servico',
        ),
        pk=pk,
    )
    itens = list(pedido.movimentacao.itens.select_related('produto__unidade_venda', 'local').all())

    # Link WhatsApp do pedido
    empresa = _empresa()
    nome_emp = (empresa.nome_fantasia or empresa.razao_social) if empresa else 'Nossa Empresa'
    cli = pedido.movimentacao.pessoa
    fone = ''.join(filter(str.isdigit, (cli.celular_principal or cli.telefone_fixo or '')))
    if fone and not fone.startswith('55') and len(fone) in (10, 11):
        fone = '55' + fone
    linhas = [
        f'*{nome_emp}*',
        f'Pedido de Venda: *{pedido.numero_formatado}* ({pedido.get_situacao_display()})',
        f'Cliente: {cli.nome}',
        '',
        '*Produtos:*',
    ]
    for it in itens:
        linhas.append(f'- {it.produto.nome} ({abs(it.quantidade):g}x R$ {abs(it.vr_unitario_bruto):.2f}) = R$ {abs(it.vr_total_liquido):.2f}')
    linhas.append(f'*Total do Pedido: R$ {pedido.total:.2f}*')
    whatsapp_url = f'https://wa.me/{fone}?text={quote(chr(10).join(linhas))}' if fone else f'https://wa.me/?text={quote(chr(10).join(linhas))}'

    return render(request, 'servicos/pedido_detail.html', {
        'pedido': pedido,
        'itens': itens,
        'whatsapp_url': whatsapp_url,
    })


@login_required
def pedido_print(request, pk):
    """Impressão profissional A4 do Pedido de Venda."""
    from apps.cadastros.models import EnderecoPessoa

    pedido = get_object_or_404(
        PedidoVenda.objects.select_related(
            'movimentacao', 'movimentacao__pessoa', 'movimentacao__vendedor',
            'forma_pagamento', 'transportadora', 'orcamento', 'ordem_servico',
        ),
        pk=pk,
    )
    itens = list(pedido.movimentacao.itens.select_related('produto__unidade_venda', 'local').all())
    cliente = pedido.movimentacao.pessoa
    try:
        ender_cliente = cliente.endereco_principal_rel.endereco
    except (EnderecoPessoa.DoesNotExist, AttributeError):
        ender_cliente = cliente.enderecos.select_related('cidade__estado').first()

    return render(request, 'servicos/pedido_print.html', {
        'pedido': pedido,
        'itens': itens,
        'cliente': cliente,
        'ender_cliente': ender_cliente,
        'empresa': _empresa(),
    })


@login_required
def pedido_confirmar(request, pk):
    pedido = get_object_or_404(PedidoVenda, pk=pk)
    if request.method == 'POST':
        try:
            confirmar_pedido(pedido, usuario=request.user)
            messages.success(request, f'Pedido #{pedido.pk_chave} confirmado.')
        except ValueError as exc:
            messages.error(request, str(exc))
    return redirect('servicos:pedido_detail', pk=pk)


@login_required
def pedido_cancelar(request, pk):
    pedido = get_object_or_404(PedidoVenda, pk=pk)
    if request.method == 'POST':
        try:
            cancelar_pedido(pedido, usuario=request.user)
            messages.success(request, f'Pedido #{pedido.pk_chave} cancelado.')
        except ValueError as exc:
            messages.error(request, str(exc))
    return redirect('servicos:pedido_detail', pk=pk)
