import json
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib.auth.decorators import login_required
from django.views.generic import ListView, DetailView
from django.http import JsonResponse, HttpResponse, Http404
from django.contrib import messages
from django.db import transaction
from django.db.models import Q
from datetime import datetime
from django.utils import timezone

from .models import NFe, CertificadoDigital, NFeEvento, NFeItem, NFePagamento
from .services import NFeService
from apps.cadastros.models import MovimentacaoEstoque, Empresa, Pessoa, Produto, TipoPagamento


class NFeListView(LoginRequiredMixin, ListView):
    model = NFe
    template_name = 'fiscal/nfe_list.html'
    context_object_name = 'notas'
    paginate_by = 50

    def get_queryset(self):
        qs = NFe.objects.select_related('destinatario', 'empresa').order_by('-data_emissao')
        status = self.request.GET.get('status')
        modelo = self.request.GET.get('modelo')
        cliente = self.request.GET.get('cliente', '').strip()
        dt_ini = self.request.GET.get('dt_ini', '').strip()
        dt_fim = self.request.GET.get('dt_fim', '').strip()

        if status:
            qs = qs.filter(status=status)
        if modelo:
            qs = qs.filter(modelo=modelo)
        if cliente:
            qs = qs.filter(
                Q(destinatario__nome__icontains=cliente) |
                Q(destinatario__cpf_cnpj__icontains=cliente)
            )
        if dt_ini:
            qs = qs.filter(data_emissao__date__gte=dt_ini)
        if dt_fim:
            qs = qs.filter(data_emissao__date__lte=dt_fim)
        return qs

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['status_filter'] = self.request.GET.get('status', '')
        context['modelo_filter'] = self.request.GET.get('modelo', '')
        context['cliente_filter'] = self.request.GET.get('cliente', '')
        context['dt_ini_filter'] = self.request.GET.get('dt_ini', '')
        context['dt_fim_filter'] = self.request.GET.get('dt_fim', '')
        context['empresa'] = Empresa.objects.first()
        context['total_autorizadas'] = NFe.objects.filter(status='AUTORIZADO').count()
        context['total_pendentes'] = NFe.objects.filter(status__in=['VALIDADO', 'DIGITACAO']).count()
        context['total_rejeitadas'] = NFe.objects.filter(status__in=['REJEITADO', 'DENEGADO']).count()
        context['total_canceladas'] = NFe.objects.filter(status='CANCELADO').count()
        return context


class NFeDetailView(LoginRequiredMixin, DetailView):
    model = NFe
    template_name = 'fiscal/nfe_detail.html'
    context_object_name = 'nota'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['itens'] = self.object.itens.select_related('produto').all()
        context['pagamentos'] = self.object.pagamentos.select_related('tipo_pagamento').all()
        context['eventos'] = self.object.eventos.all()
        from django.conf import settings
        context['debug'] = settings.DEBUG
        return context


@login_required
def emitir_nfe_da_venda(request, pk):
    """Emite NF-e ou NFC-e diretamente de uma venda."""
    venda = get_object_or_404(MovimentacaoEstoque.objects.select_related('pessoa'), pk_chave=pk)
    modelo = request.POST.get('modelo', '55')

    if request.method != 'POST':
        return JsonResponse({'erro': 'Método inválido'}, status=400)

    try:
        nfe = NFeService.criar_nfe_da_venda(venda.pk_chave, usuario=request.user, modelo=modelo)

        if nfe.status == 'VALIDADO':
            nfe = NFeService.autorizar_nfe(nfe.pk)
            if nfe.status == 'AUTORIZADO':
                messages.success(request, f'NF-e #{nfe.numero} autorizada com sucesso na SEFAZ!')
            else:
                messages.warning(request, f'NF-e #{nfe.numero}: {nfe.status} - {nfe.mensagem_retorno}')

        return redirect('fiscal:nfe_detail', pk=nfe.pk)
    except Exception as e:
        messages.error(request, f'Erro ao emitir NF-e: {str(e)}')
        return redirect('cadastros:venda_list')


@login_required
def nfe_create(request):
    """Tela de criação de NF-e a partir de uma venda."""
    vendas = MovimentacaoEstoque.objects.filter(
        tipo_movimento__in=['VE', 'PV']
    ).select_related('pessoa').order_by('-pk_chave')[:50]

    if request.method == 'POST':
        mov_id = request.POST.get('movimentacao_id')
        modelo = request.POST.get('modelo', '55')
        if mov_id:
            try:
                nfe = NFeService.criar_nfe_da_venda(int(mov_id), usuario=request.user, modelo=modelo)
                messages.success(request, f'{nfe.get_modelo_display()} #{nfe.numero} criada com sucesso!')
                return redirect('fiscal:nfe_detail', pk=nfe.pk)
            except Exception as e:
                messages.error(request, f'Erro ao criar nota fiscal: {str(e)}')

    return render(request, 'fiscal/nfe_create.html', {
        'vendas': vendas,
    })


def _serializar_nfe_para_edicao(nfe) -> str:
    import json
    cli_data = None
    if nfe.destinatario_id and nfe.destinatario:
        p = nfe.destinatario
        end = p.enderecos.first()
        cidade_uf = f'{end.cidade.nome}/{end.cidade.estado.uf}' if end and end.cidade_id and end.cidade.estado_id else ''
        cli_data = {
            'id': p.pk,
            'nome': p.nome,
            'cpf_cnpj': p.cpf_cnpj or '---',
            'ie': getattr(p, 'rg_ie', '') or getattr(p, 'inscricao_estadual', '') or '',
            'cidade_uf': cidade_uf,
        }
    transp_data = None
    if nfe.transportadora_id and nfe.transportadora:
        t = nfe.transportadora
        transp_data = {'id': t.pk, 'text': f'{t.nome} — {t.cpf_cnpj or "---"}'}

    pgto = nfe.pagamentos.first()
    itens_data = []
    for it in nfe.itens.all().order_by('numero_item'):
        itens_data.append({
            'produto_id': it.produto_id,
            'descricao': it.nome,
            'unidade': it.unidade or 'UN',
            'quantidade': float(it.quantidade or 1),
            'valor_unitario': float(it.valor_unitario or 0),
            'valor_desconto': float(it.valor_desconto or 0),
            'ncm': it.ncm or '00000000',
            'cest': it.cest or '0000000',
            'cfop': it.cfop or '5102',
            'origem': str(it.origem or '0'),
            'csosn': it.csosn or '',
            'cst_icms': it.cst_icms or '',
            'aliquota_icms': float(it.aliquota_icms or 0),
            'cst_pis': it.cst_pis or '49',
            'aliquota_pis': float(it.aliquota_pis or 0),
            'cst_cofins': it.cst_cofins or '49',
            'aliquota_cofins': float(it.aliquota_cofins or 0),
            'cst_ipi': it.cst_ipi or '',
            'c_enq_ipi': it.c_enq_ipi or '999',
            'aliquota_ipi': float(it.aliquota_ipi or 0),
            'salvar_fiscal_produto': False,
        })

    return json.dumps({
        'modelo': str(nfe.modelo or '55'),
        'serie': int(nfe.serie or 1),
        'natureza_operacao': nfe.natureza_operacao or 'VENDA DE MERCADORIA',
        'finalidade': str(nfe.finalidade or 1),
        'presenca_comprador': str(nfe.presenca_comprador if nfe.presenca_comprador is not None else 1),
        'consumo_final': bool(nfe.consumo_final),
        'chave_nfe_referenciada': nfe.chave_nfe_referenciada or '',
        'informacoes_adicionais': nfe.informacoes_adicionais or '',
        'modalidade_frete': str(nfe.modalidade_frete if nfe.modalidade_frete is not None else 9),
        'volumes': int(nfe.volumes or 0),
        'especie': nfe.especie or '',
        'peso_bruto': float(nfe.peso_bruto or 0),
        'peso_liquido': float(nfe.peso_liquido or 0),
        'cliente': cli_data,
        'transportadora': transp_data,
        'tipo_pagamento_id': str(pgto.tipo_pagamento_id) if pgto and pgto.tipo_pagamento_id else '',
        'valor_pagamento': f'{float(pgto.valor):.2f}' if pgto else f'{float(nfe.valor_total or 0):.2f}',
        'itens': itens_data,
    })


@login_required
@transaction.atomic
def nfe_create_manual(request):
    return _nfe_manual_form(request, nfe=None)


@login_required
@transaction.atomic
def nfe_edit(request, pk):
    nfe = get_object_or_404(
        NFe.objects.select_related('destinatario', 'transportadora').prefetch_related('itens', 'pagamentos'),
        pk=pk,
    )
    if nfe.status not in ('DIGITACAO', 'VALIDADO', 'REJEITADO'):
        messages.error(request, f'A nota #{nfe.numero} ({nfe.get_status_display()}) não pode mais ser editada.')
        return redirect('fiscal:nfe_detail', pk=nfe.pk)
    return _nfe_manual_form(request, nfe=nfe)


def _nfe_manual_form(request, nfe=None):
    import json
    from decimal import Decimal
    from apps.cadastros.models import NCM
    from apps.fiscal.engine.calculator import recalcular_totais_nfe

    empresa = Empresa.objects.select_related('pessoa', 'cidade_sede__estado').first()
    tipos_pagamento = TipoPagamento.objects.filter(ativo=True).order_by('tipo_pagamento')
    editando = nfe is not None

    if request.method == 'POST':
        try:
            if not empresa:
                messages.error(request, 'Nenhuma empresa cadastrada')
                return redirect('fiscal:nfe_list')

            destinatario_id = request.POST.get('destinatario')
            modelo = request.POST.get('modelo', '55')
            if not destinatario_id and modelo == '55':
                messages.error(request, 'Selecione o destinatário para emitir NF-e (modelo 55).')
                return render(request, 'fiscal/nfe_create_manual.html', {
                    'tipos_pagamento': tipos_pagamento,
                    'empresa': empresa,
                    'nfe': nfe,
                    'nfe_init_json': _serializar_nfe_para_edicao(nfe) if editando else 'null',
                })

            serie = int(request.POST.get('serie') or (empresa.serie_nfce if modelo == '65' else empresa.serie_nfe) or 1)
            natureza = (request.POST.get('natureza_operacao') or 'VENDA DE MERCADORIA').strip()
            transp_id = request.POST.get('transportadora')
            chave_ref = ''.join(filter(str.isdigit, request.POST.get('chave_nfe_referenciada') or ''))[:44]

            if editando:
                nfe.destinatario_id = int(destinatario_id) if destinatario_id and str(destinatario_id).isdigit() else None
                nfe.modelo = modelo
                nfe.serie = serie
                nfe.natureza_operacao = natureza
                nfe.finalidade = int(request.POST.get('finalidade', 1))
                nfe.chave_nfe_referenciada = chave_ref
                nfe.consumo_final = request.POST.get('consumo_final') == 'on'
                nfe.presenca_comprador = int(request.POST.get('presenca_comprador', 1))
                nfe.informacoes_adicionais = (request.POST.get('informacoes_adicionais') or '').strip()
                nfe.modalidade_frete = int(request.POST.get('modalidade_frete', 9))
                nfe.transportadora_id = int(transp_id) if transp_id and str(transp_id).isdigit() else None
                nfe.volumes = int(request.POST.get('volumes', 0) or 0)
                nfe.especie = request.POST.get('especie', '')[:60]
                nfe.peso_bruto = Decimal(str(request.POST.get('peso_bruto', 0) or 0))
                nfe.peso_liquido = Decimal(str(request.POST.get('peso_liquido', 0) or 0))
                nfe.codigo_erro = ''
                nfe.mensagem_retorno = ''
                nfe.save()
                nfe.itens.all().delete()
                nfe.pagamentos.all().delete()
            else:
                ultima_nfe = NFe.objects.filter(empresa=empresa, modelo=modelo, serie=serie).order_by('-numero').first()
                novo_numero = (ultima_nfe.numero or 0) + 1 if ultima_nfe else 1

                cnf_val = NFeService.gerar_cnf()
                chave = NFeService.gerar_chave_acesso(
                    empresa, datetime.now().year, datetime.now().month,
                    empresa.pessoa.cpf_cnpj, modelo, serie, novo_numero, 1, cnf_val
                )

                nfe = NFe.objects.create(
                    movimentacao=None,
                    empresa=empresa,
                    destinatario_id=int(destinatario_id) if destinatario_id and str(destinatario_id).isdigit() else None,
                    modelo=modelo,
                    serie=serie,
                    numero=novo_numero,
                    chave_acesso=chave,
                    natureza_operacao=natureza,
                    finalidade=int(request.POST.get('finalidade', 1)),
                    chave_nfe_referenciada=chave_ref,
                    consumo_final=request.POST.get('consumo_final') == 'on',
                    presenca_comprador=int(request.POST.get('presenca_comprador', 1)),
                    informacoes_adicionais=(request.POST.get('informacoes_adicionais') or '').strip(),
                    status='DIGITACAO',
                    valor_total=0,
                    data_emissao=timezone.now(),
                    modalidade_frete=int(request.POST.get('modalidade_frete', 9)),
                    transportadora_id=int(transp_id) if transp_id and str(transp_id).isdigit() else None,
                    volumes=int(request.POST.get('volumes', 0) or 0),
                    especie=request.POST.get('especie', '')[:60],
                    peso_bruto=Decimal(str(request.POST.get('peso_bruto', 0) or 0)),
                    peso_liquido=Decimal(str(request.POST.get('peso_liquido', 0) or 0)),
                )

            itens_json_raw = request.POST.get('itens_json', '').strip()
            itens_criados = []

            if itens_json_raw:
                itens_payload = json.loads(itens_json_raw)
                if not itens_payload:
                    raise ValueError('Adicione pelo menos um produto à nota fiscal.')
                for idx, row in enumerate(itens_payload, 1):
                    prod = Produto.objects.get(pk=int(row['produto_id']))
                    qtd = max(Decimal('0.0001'), Decimal(str(row.get('quantidade') or 1)))
                    v_unit = max(Decimal('0.00'), Decimal(str(row.get('valor_unitario') or 0)))
                    v_desc = max(Decimal('0.00'), Decimal(str(row.get('valor_desconto') or 0)))
                    v_total = (qtd * v_unit).quantize(Decimal('0.01'))

                    ncm_val = ''.join(filter(str.isdigit, str(row.get('ncm') or ''))) or (prod.ncm.ncm if prod.ncm else '00000000')
                    cest_val = ''.join(filter(str.isdigit, str(row.get('cest') or ''))) or (prod.cest or '0000000')
                    cfop_val = ''.join(filter(str.isdigit, str(row.get('cfop') or ''))) or (prod.cfop_venda_estadual or '5102')
                    cst_val = str(row.get('cst_icms') or '').strip()
                    csosn_val = str(row.get('csosn') or '').strip()
                    origem_val = str(row.get('origem') if row.get('origem') is not None else (prod.origem or '0')).strip()
                    aliq_icms = Decimal(str(row.get('aliquota_icms') or 0))

                    cst_final = cst_val or csosn_val or ''
                    base_liq = max(Decimal('0.00'), v_total - v_desc)
                    tributa_icms = cst_final not in ('40', '41', '60', '102', '103', '300', '400', '500', '')
                    bc_icms = base_liq if tributa_icms and aliq_icms > 0 else Decimal('0.00')
                    vl_icms = (bc_icms * aliq_icms / Decimal('100')).quantize(Decimal('0.01'))

                    cst_pis = str(row.get('cst_pis') or '49').strip()
                    aliq_pis = Decimal(str(row.get('aliquota_pis') or 0))
                    bc_pis = base_liq if aliq_pis > 0 else Decimal('0.00')
                    vl_pis = (bc_pis * aliq_pis / Decimal('100')).quantize(Decimal('0.01'))

                    cst_cofins = str(row.get('cst_cofins') or '49').strip()
                    aliq_cofins = Decimal(str(row.get('aliquota_cofins') or 0))
                    bc_cofins = base_liq if aliq_cofins > 0 else Decimal('0.00')
                    vl_cofins = (bc_cofins * aliq_cofins / Decimal('100')).quantize(Decimal('0.01'))

                    cst_ipi = str(row.get('cst_ipi') or '').strip()
                    c_enq_ipi = str(row.get('c_enq_ipi') or '999').strip()[:3]
                    aliq_ipi = Decimal(str(row.get('aliquota_ipi') or 0))
                    bc_ipi = base_liq if cst_ipi and aliq_ipi > 0 else Decimal('0.00')
                    vl_ipi = (bc_ipi * aliq_ipi / Decimal('100')).quantize(Decimal('0.01'))

                    item = NFeItem.objects.create(
                        nfe=nfe,
                        produto=prod,
                        numero_item=idx,
                        codigo_produto=str(prod.pk_chave),
                        ean=getattr(prod, 'codigo_barras', '') or 'SEM GTIN',
                        nome=(row.get('descricao') or prod.nome)[:120],
                        ncm=ncm_val.zfill(8)[:8],
                        cest=cest_val.zfill(7)[:7],
                        cfop=cfop_val[:4],
                        unidade=(row.get('unidade') or (prod.unidade_venda.simbolo if prod.unidade_venda else 'UN'))[:6],
                        quantidade=qtd,
                        valor_unitario=v_unit,
                        valor_total=v_total,
                        valor_desconto=v_desc,
                        cst_icms=cst_val,
                        csosn=csosn_val,
                        origem=origem_val,
                        aliquota_icms=aliq_icms,
                        base_calculo_icms=bc_icms,
                        valor_icms=vl_icms,
                        cst_pis=cst_pis,
                        aliquota_pis=aliq_pis,
                        base_calculo_pis=bc_pis,
                        valor_pis=vl_pis,
                        cst_cofins=cst_cofins,
                        aliquota_cofins=aliq_cofins,
                        base_calculo_cofins=bc_cofins,
                        valor_cofins=vl_cofins,
                        cst_ipi=cst_ipi,
                        c_enq_ipi=c_enq_ipi,
                        aliquota_ipi=aliq_ipi,
                        base_calculo_ipi=bc_ipi,
                        valor_ipi=vl_ipi,
                    )
                    itens_criados.append(item)

                    if row.get('salvar_fiscal_produto'):
                        upd_prod = ['cfop_venda_estadual', 'origem', 'cst_icms', 'aliquota_icms', 'cest']
                        prod.cfop_venda_estadual = cfop_val[:4]
                        prod.origem = origem_val[:1]
                        prod.cst_icms = cst_val or csosn_val or prod.cst_icms
                        prod.aliquota_icms = aliq_icms
                        prod.cest = cest_val.zfill(7)[:7]
                        ncm_obj = NCM.objects.filter(ncm=ncm_val.zfill(8)[:8]).first()
                        if ncm_obj:
                            prod.ncm = ncm_obj
                            upd_prod.append('ncm')
                        prod.save(update_fields=upd_prod)
            else:
                produtos = request.POST.getlist('produto_id')
                quantidades = request.POST.getlist('quantidade')
                valores = request.POST.getlist('valor_unitario')
                cfops = request.POST.getlist('cfop')
                ncms = request.POST.getlist('ncm')
                csts = request.POST.getlist('cst_icms')
                csosns = request.POST.getlist('csosn')
                origens = request.POST.getlist('origem')
                aliq_icms_list = request.POST.getlist('aliquota_icms')

                for i in range(len(produtos)):
                    if not produtos[i]:
                        continue
                    prod = Produto.objects.get(pk=int(produtos[i]))
                    qtd = Decimal(str(quantidades[i] if i < len(quantidades) else 1))
                    v_unit = Decimal(str(valores[i] if i < len(valores) else 0))
                    v_total = qtd * v_unit
                    cfop_val = cfops[i] if i < len(cfops) else (prod.cfop_venda_estadual or '5102')
                    ncm_val = ncms[i] if i < len(ncms) else (prod.ncm.ncm if prod.ncm else '00000000')
                    cst_val = csts[i] if i < len(csts) else (prod.cst_icms or '')
                    csosn_val = csosns[i] if i < len(csosns) else ''
                    origem_val = origens[i] if i < len(origens) else (prod.origem or '0')
                    aliq_val = Decimal(str(aliq_icms_list[i] if i < len(aliq_icms_list) else 0))

                    cst_final = cst_val or csosn_val or ''
                    base_calc = v_total if cst_final not in ('40', '41', '60', '103', '300', '400', '500') else 0
                    valor_icms = v_total * aliq_val / 100 if cst_final not in ('40', '41', '60', '103', '300', '400', '500') else 0

                    item = NFeItem.objects.create(
                        nfe=nfe,
                        produto=prod,
                        numero_item=i + 1,
                        codigo_produto=str(prod.pk_chave),
                        ean='SEM GTIN',
                        nome=prod.nome[:120],
                        ncm=ncm_val,
                        cfop=cfop_val,
                        unidade=prod.unidade_venda.simbolo if prod.unidade_venda else 'UN',
                        quantidade=qtd,
                        valor_unitario=v_unit,
                        valor_total=v_total,
                        cst_icms=cst_val,
                        aliquota_icms=aliq_val,
                        base_calculo_icms=base_calc,
                        valor_icms=valor_icms,
                        origem=origem_val,
                        csosn=csosn_val,
                    )
                    itens_criados.append(item)

            recalcular_totais_nfe(nfe, itens=itens_criados, salvar=True)

            tipo_pgto_id = request.POST.get('tipo_pagamento')
            valor_pgto = request.POST.get('valor_pagamento')
            if int(nfe.finalidade or 1) in (3, 4):
                NFePagamento.objects.create(
                    nfe=nfe,
                    tipo_pagamento=None,
                    forma_pagamento=90,
                    valor=Decimal('0.00'),
                )
            else:
                tp_obj = TipoPagamento.objects.filter(pk_tipo_pagamento=tipo_pgto_id).first() if tipo_pgto_id else TipoPagamento.objects.filter(ativo=True).first()
                forma_sefaz = int(getattr(tp_obj, 'forma_pagamento_nfe', None) or 1)
                val_pg_dec = Decimal(str(valor_pgto)) if valor_pgto else nfe.valor_total
                NFePagamento.objects.create(
                    nfe=nfe,
                    tipo_pagamento=tp_obj,
                    forma_pagamento=forma_sefaz,
                    valor=val_pg_dec,
                )

            xml_bytes = NFeService.gerar_xml_nfe(nfe)
            nfe.xml_enviado = xml_bytes.decode('utf-8')
            nfe.status = 'VALIDADO'
            nfe.save(update_fields=['xml_enviado', 'status'])

            if request.POST.get('acao') == 'transmitir':
                nfe = NFeService.autorizar_nfe(nfe.pk)
                if nfe.status == 'AUTORIZADO':
                    messages.success(request, f'{nfe.get_modelo_display()} #{nfe.numero} autorizada com sucesso!')
                else:
                    messages.warning(request, f'{nfe.get_modelo_display()} #{nfe.numero} criada ({nfe.get_status_display()}): {nfe.mensagem_retorno}')
            else:
                messages.success(request, f'{nfe.get_modelo_display()} #{nfe.numero} salva e validada!')
            return redirect('fiscal:nfe_detail', pk=nfe.pk)

        except Exception as e:
            import traceback
            traceback.print_exc()
            messages.error(request, f'Erro: {str(e)}')

    return render(request, 'fiscal/nfe_create_manual.html', {
        'tipos_pagamento': tipos_pagamento,
        'empresa': empresa,
        'nfe': nfe,
        'nfe_init_json': _serializar_nfe_para_edicao(nfe) if editando else 'null',
    })


@login_required
def api_buscar_clientes(request):
    term = request.GET.get('q', '').strip()
    pessoas = Pessoa.objects.filter(cliente=True, inativo=False).prefetch_related('enderecos__cidade__estado')
    if term:
        pessoas = pessoas.filter(
            Q(nome__icontains=term) | Q(cpf_cnpj__icontains=term)
        )
    pessoas = pessoas.order_by('nome')[:25]
    results = []
    for p in pessoas:
        end = p.enderecos.first()
        cidade_uf = f'{end.cidade.nome}/{end.cidade.estado.uf}' if end and end.cidade_id and end.cidade.estado_id else ''
        results.append({
            'id': p.pk,
            'nome': p.nome,
            'cpf_cnpj': p.cpf_cnpj or '---',
            'ie': getattr(p, 'rg_ie', '') or getattr(p, 'inscricao_estadual', '') or '',
            'cidade_uf': cidade_uf,
            'text': f'{p.nome} — {p.cpf_cnpj or "---"}',
        })
    return JsonResponse({'results': results})


@login_required
def api_buscar_transportadoras(request):
    term = request.GET.get('q', '').strip()
    pessoas = Pessoa.objects.filter(transportador=True, inativo=False)
    if term:
        pessoas = pessoas.filter(
            Q(nome__icontains=term) | Q(cpf_cnpj__icontains=term)
        )
    pessoas = pessoas.order_by('nome')[:25]
    results = [{'id': p.pk, 'nome': p.nome, 'cpf_cnpj': p.cpf_cnpj or '---', 'text': f'{p.nome} — {p.cpf_cnpj or "---"}'} for p in pessoas]
    return JsonResponse({'results': results})


@login_required
def api_buscar_produtos_fiscal(request):
    term = request.GET.get('q', '').strip()
    if not term:
        return JsonResponse({'results': []})

    produtos = Produto.objects.filter(inativo=False).select_related(
        'ncm', 'unidade_venda', 'divisao_impostos_saida'
    )

    if term.isdigit():
        produtos = produtos.filter(
            Q(pk_chave=int(term)) | Q(codigo=term) | Q(codigos_barras__codigo_barras__icontains=term)
        )
    else:
        produtos = produtos.filter(
            Q(nome__icontains=term) | Q(codigo__icontains=term) | Q(referencia_fabrica__icontains=term)
        )

    produtos = produtos.distinct().order_by('nome')[:20]

    empresa = Empresa.objects.first()
    simples = getattr(empresa, 'crt_nfe', 1) == 1

    results = []
    for p in produtos:
        cb = p.codigos_barras.first()
        cod_barras = cb.codigo_barras if cb else ''
        div = getattr(p, 'divisao_impostos_saida', None)

        csosn_padrao = ''
        cst_padrao = p.cst_icms or ''
        if simples:
            csosn_padrao = getattr(div, 'csosn_icms', None) or (cst_padrao if len(cst_padrao) == 3 else '102')
            cst_padrao = ''
        elif not cst_padrao:
            cst_padrao = getattr(div, 'cst_icms', None) or '00'

        results.append({
            'id': p.pk_chave,
            'nome': p.nome,
            'ncm': p.ncm.ncm if p.ncm else '00000000',
            'cest': p.cest or '0000000',
            'cfop': (getattr(div, 'cfop_estadual', None) or p.cfop_venda_estadual or '5102'),
            'cst': cst_padrao,
            'csosn': csosn_padrao,
            'aliq': float(p.aliquota_icms or 0),
            'cst_pis': getattr(div, 'cst_pis', None) or '49',
            'aliq_pis': float(getattr(div, 'aliquota_pis', 0) or 0),
            'cst_cofins': getattr(div, 'cst_cofins', None) or '49',
            'aliq_cofins': float(getattr(div, 'aliquota_cofins', 0) or 0),
            'cst_ipi': getattr(div, 'cst_ipi', None) or '',
            'aliq_ipi': float(getattr(div, 'aliquota_ipi', 0) or 0),
            'c_enq_ipi': '999',
            'preco': float(p.preco_venda or 0),
            'codigo_barras': cod_barras,
            'unidade': p.unidade_venda.simbolo if p.unidade_venda else 'UN',
            'origem': str(p.origem or '0'),
        })

    return JsonResponse({'results': results})


@login_required
def nfe_cancelar(request, pk):
    nfe = get_object_or_404(NFe, pk=pk)
    if nfe.status not in ('AUTORIZADO',):
        messages.error(request, 'Apenas NF-e autorizadas podem ser canceladas.')
        return redirect('fiscal:nfe_detail', pk=pk)

    if request.method == 'POST':
        justificativa = request.POST.get('justificativa', '').strip()
        if len(justificativa) < 15:
            messages.error(request, 'Justificativa deve ter no mínimo 15 caracteres.')
        else:
            try:
                NFeService.cancelar_nfe(pk, justificativa)
                messages.success(request, 'NF-e cancelada com sucesso!')
                return redirect('fiscal:nfe_detail', pk=pk)
            except Exception as e:
                messages.error(request, f'Erro ao cancelar: {str(e)}')

    return render(request, 'fiscal/nfe_cancelar.html', {'nota': nfe})


@login_required
def nfe_cce(request, pk):
    nfe = get_object_or_404(NFe, pk=pk)
    if request.method == 'POST':
        correcao = request.POST.get('correcao', '').strip()
        if len(correcao) < 15:
            messages.error(request, 'Correção deve ter no mínimo 15 caracteres.')
        else:
            try:
                evento = NFeService.enviar_cce(pk, correcao)
                messages.success(
                    request,
                    f'Carta de Correção #{evento.sequencia} registrada na SEFAZ! Protocolo: {evento.protocolo}',
                )
                return redirect('fiscal:nfe_detail', pk=pk)
            except Exception as e:
                messages.error(request, f'Erro ao transmitir Carta de Correção: {str(e)}')

    return render(request, 'fiscal/nfe_cce.html', {'nota': nfe})


@login_required
def nfe_download_xml(request, pk):
    nfe = get_object_or_404(NFe, pk=pk)
    xml_content = nfe.xml_oficial
    sufixo = 'procNFe' if nfe.xml_autorizado else 'nfe'
    response = HttpResponse(xml_content, content_type='application/xml')
    response['Content-Disposition'] = f'attachment; filename="{nfe.chave_acesso}-{sufixo}.xml"'
    return response


@login_required
def nfe_autorizar(request, pk):
    if request.method != 'POST':
        return JsonResponse({'erro': 'Método inválido'}, status=400)
    try:
        nfe = NFeService.autorizar_nfe(pk)
        if nfe.status == 'AUTORIZADO':
            return JsonResponse({
                'sucesso': True,
                'status': nfe.status,
                'protocolo': nfe.protocolo,
                'mensagem': 'NF-e autorizada com sucesso!'
            })
        elif nfe.status == 'DENEGADO':
            return JsonResponse({
                'sucesso': False,
                'status': nfe.status,
                'erro': nfe.mensagem_retorno or 'NF-e denegada pela SEFAZ'
            })
        else:
            return JsonResponse({
                'sucesso': False,
                'status': nfe.status,
                'erro': nfe.mensagem_retorno or 'NF-e rejeitada pela SEFAZ'
            })
    except Exception as e:
        import traceback
        traceback.print_exc()
        return JsonResponse({
            'sucesso': False,
            'status': 'ERRO',
            'erro': str(e)
        }, status=500)


@login_required
def nfe_simular_autorizar(request, pk):
    from django.conf import settings
    if not settings.DEBUG:
        raise Http404
    nfe = get_object_or_404(NFe, pk=pk)
    if nfe.status == 'VALIDADO':
        nfe.status = 'AUTORIZADO'
        nfe.protocolo = '999999999999999'
        nfe.data_autorizacao = datetime.now()
        nfe.save(update_fields=['status', 'protocolo', 'data_autorizacao'])
        messages.success(request, 'NF-e simulada como autorizada.')
    else:
        messages.warning(request, 'NF-e precisa estar VALIDADO para simular autorização.')
    return redirect('fiscal:nfe_detail', pk=pk)


@login_required
def nfe_danfe(request, pk):
    nfe = get_object_or_404(
        NFe.objects.select_related(
            'empresa__pessoa', 'destinatario', 'empresa__certificado_digital',
            'empresa__cidade_sede__estado',
        ).prefetch_related('itens', 'pagamentos'),
        pk=pk
    )
    from django.conf import settings
    if nfe.status in ('AUTORIZADO', 'CONTINGENCIA'):
        pass
    elif nfe.status == 'VALIDADO' and settings.DEBUG:
        pass
    else:
        messages.error(request, 'NF-e precisa estar autorizada (ou em contingência NFC-e) para gerar DANFE.')
        return redirect('fiscal:nfe_detail', pk=pk)

    if nfe.provedor_emissao == 'SPEDY' and nfe.id_externo_provedor:
        try:
            from .spedy import spedy_baixar_pdf_nfe
            pdf_bytes = spedy_baixar_pdf_nfe(nfe)
            prefixo = 'DANFE-NFCE' if nfe.is_nfce else 'DANFE'
            filename = f'{prefixo}-{nfe.numero}-{nfe.chave_acesso}.pdf'
            response = HttpResponse(pdf_bytes, content_type='application/pdf')
            response['Content-Disposition'] = f'inline; filename="{filename}"'
            return response
        except Exception:
            pass

    if nfe.is_nfce:
        from .impressao.danfe_nfce import gerar_danfe_nfce_pdf
        pdf_bytes = gerar_danfe_nfce_pdf(nfe)
        filename = f'DANFE-NFCE-{nfe.numero}-{nfe.chave_acesso}.pdf'
    else:
        from .danfe import gerar_danfe
        pdf_bytes = gerar_danfe(nfe)
        filename = f'DANFE-{nfe.numero}-{nfe.chave_acesso}.pdf'
    response = HttpResponse(pdf_bytes, content_type='application/pdf')
    response['Content-Disposition'] = f'inline; filename="{filename}"'
    return response


@login_required
def nfe_enviar_lote(request):
    if request.method == 'POST':
        nfe_ids = request.POST.getlist('nfe_ids')
        for nfe_id in nfe_ids:
            try:
                nfe = NFe.objects.get(pk=nfe_id, status='VALIDADO')
                nfe = NFeService.autorizar_nfe(nfe.pk)
                nfe.refresh_from_db()
                if nfe.status == 'AUTORIZADO':
                    messages.success(request, f'NF-e #{nfe.numero} autorizada!')
                elif nfe.status == 'DENEGADO':
                    messages.error(request, f'NF-e #{nfe.numero} DENEGADA: {nfe.mensagem_retorno}')
                else:
                    messages.error(request, f'NF-e #{nfe.numero} REJEITADA: {nfe.mensagem_retorno}')
            except NFe.DoesNotExist:
                messages.warning(request, f'NF-e #{nfe_id} não está pronta para envio.')
            except Exception as e:
                messages.error(request, f'Erro na NF-e #{nfe_id}: {str(e)}')
        return redirect('fiscal:nfe_list')
    return redirect('fiscal:nfe_list')


@login_required
def nfe_testar_sefaz(request):
    from .services import NFeService
    empresa = Empresa.objects.first()
    if not empresa:
        messages.error(request, 'Nenhuma empresa cadastrada.')
        return redirect('fiscal:nfe_list')
    if not empresa.certificado_digital:
        messages.error(request, 'Configure um certificado digital na empresa.')
        return redirect('fiscal:empresa_config')
    try:
        resultado = NFeService.testar_conexao_sefaz(empresa)
        if resultado.get('cStat') == '107':
            messages.success(request, f"SEFAZ online! Status: {resultado.get('xMotivo')} | Tempo médio: {resultado.get('tMed', 'N/A')}")
        elif resultado.get('cStat') == 'ERRO':
            messages.error(request, f'Falha na conexão: {resultado.get("xMotivo")}')
        else:
            messages.info(request, f"Resposta SEFAZ: [{resultado.get('cStat')}] {resultado.get('xMotivo')}")
    except Exception as e:
        messages.error(request, f'Erro ao testar conexão: {str(e)[:200]}')
    return redirect('fiscal:nfe_list')


@login_required
def nfe_consultar_status(request, pk):
    nfe = get_object_or_404(NFe, pk=pk)
    if nfe.status in ('ENVIADO', 'AUTORIZADO', 'REJEITADO', 'CANCELADO'):
        try:
            dados = NFeService.consultar_status_sefaz(pk)
            if dados.get('cStat') != '999':
                return JsonResponse({
                    'id': nfe.pk,
                    'status': nfe.status,
                    'protocolo': nfe.protocolo,
                    'sefaz_cstat': dados['cStat'],
                    'sefaz_motivo': dados['xMotivo'],
                    'sefaz_nprot': dados['nProt'],
                })
        except Exception:
            pass
    return JsonResponse({
        'id': nfe.pk,
        'status': nfe.status,
        'protocolo': nfe.protocolo,
        'mensagem': nfe.mensagem_retorno,
    })


class CertificadoListView(LoginRequiredMixin, ListView):
    model = CertificadoDigital
    template_name = 'fiscal/certificado_list.html'
    context_object_name = 'certificados'

    def get_queryset(self):
        return CertificadoDigital.objects.filter(ativo=True).select_related('empresa')


@login_required
def certificado_create(request):
    dados = {}
    if request.method == 'POST':
        empresa = Empresa.objects.first()
        if not empresa:
            messages.error(request, 'Cadastre uma empresa primeiro.')
            return redirect('fiscal:certificado_list')

        arquivo = request.FILES.get('arquivo')
        senha = request.POST.get('senha')

        if arquivo and senha:
            try:
                parsed = NFeService.parse_certificado_pfx(
                    arquivo.read(), senha
                )
                dados = {
                    'cnpj': parsed['cnpj'],
                    'validade_inicio': parsed['validade_inicio'],
                    'validade_fim': parsed['validade_fim'],
                    'emissor': parsed['emissor'],
                }
                request.POST._mutable = True
                for k, v in dados.items():
                    if k != 'emissor':
                        request.POST[k] = v
            except Exception as e:
                messages.warning(request, f'Não foi possível ler o certificado: {str(e)}')

        try:
            CertificadoDigital.objects.create(
                empresa=empresa,
                tipo=request.POST.get('tipo', 'A1'),
                arquivo=request.FILES.get('arquivo'),
                senha=request.POST.get('senha'),
                validade_inicio=request.POST.get('validade_inicio'),
                validade_fim=request.POST.get('validade_fim'),
                cnpj=request.POST.get('cnpj'),
                emissor=dados.get('emissor', ''),
            )
            messages.success(request, 'Certificado cadastrado!')
            return redirect('fiscal:certificado_list')
        except Exception as e:
            messages.error(request, f'Erro: {str(e)}')

    return render(request, 'fiscal/certificado_form.html')


@login_required
def certificado_detail(request, pk):
    certificado = get_object_or_404(CertificadoDigital, pk=pk)
    return render(request, 'fiscal/certificado_detail.html', {
        'certificado': certificado,
    })


@login_required
def api_parse_certificado(request):
    if request.method != 'POST':
        return JsonResponse({'erro': 'Método inválido'}, status=400)

    arquivo = request.FILES.get('arquivo')
    senha = request.POST.get('senha')

    if not arquivo or not senha:
        return JsonResponse({'erro': 'Arquivo e senha são obrigatórios'}, status=400)

    try:
        dados = NFeService.parse_certificado_pfx(arquivo.read(), senha)
        return JsonResponse({'sucesso': True, 'dados': dados})
    except Exception as e:
        return JsonResponse({'erro': str(e)}, status=400)


@login_required
def api_buscar_venda(request):
    termo = request.GET.get('q', '').strip()
    vendas = MovimentacaoEstoque.objects.filter(
        tipo_movimento__in=['VE', 'PV']
    ).select_related('pessoa').order_by('-pk_chave')

    if termo.isdigit():
        vendas = vendas.filter(pk_chave=int(termo))
    elif termo:
        vendas = vendas.filter(pessoa__nome__icontains=termo)

    data = []
    for v in vendas[:20]:
        data.append({
            'id': v.pk_chave,
            'cliente': v.pessoa.nome,
            'data': v.data.strftime('%d/%m/%Y') if v.data else '',
            'valor': float(v.vr_total_liquido or 0),
        })
    return JsonResponse({'vendas': data})


@login_required
def nfe_reabrir(request, pk):
    try:
        nfe = NFe.objects.get(pk=pk)
        if nfe.status not in ('REJEITADO', 'DENEGADO'):
            messages.error(request, f'NF-e #{nfe.numero} não está rejeitada ou denegada.')
            return redirect('fiscal:nfe_list')

        nfe.status = 'VALIDADO'
        nfe.mensagem_retorno = ''
        nfe.protocolo = ''
        nfe.xml_retorno = ''
        nfe.lote = None
        nfe.save(update_fields=['status', 'mensagem_retorno', 'protocolo', 'xml_retorno', 'lote'])

        try:
            xml = NFeService.gerar_xml_nfe(nfe)
            nfe.xml_enviado = xml.decode('utf-8')
            nfe.save(update_fields=['xml_enviado'])
        except Exception as e:
            pass

        messages.success(request, f'NF-e #{nfe.numero} reaberta. Reenvie quando estiver pronta.')
    except NFe.DoesNotExist:
        messages.error(request, 'NF-e não encontrada.')
    return redirect('fiscal:nfe_list')


@login_required
@transaction.atomic
def api_emitir_nfe(request):
    if request.method != 'POST':
        return JsonResponse({'erro': 'Método inválido'}, status=400)
    try:
        dados = json.loads(request.body)
        mov_id = dados.get('movimentacao_id')
        modelo = str(dados.get('modelo', '55'))
        if not mov_id:
            return JsonResponse({'erro': 'ID da movimentação é obrigatório'}, status=400)

        nfe = NFeService.criar_nfe_da_venda(int(mov_id), usuario=request.user, modelo=modelo)

        autorizar = dados.get('autorizar', True)
        if autorizar and nfe.status == 'VALIDADO':
            nfe = NFeService.autorizar_nfe(nfe.pk)

        return JsonResponse({
            'sucesso': True,
            'nfe_id': nfe.pk,
            'numero': nfe.numero,
            'chave': nfe.chave_acesso,
            'status': nfe.status,
        })
    except Exception as e:
        return JsonResponse({'erro': str(e)}, status=500)


@login_required
def nfe_inutilizar(request):
    """Inutiliza uma faixa de numeração de NF-e ou NFC-e na SEFAZ."""
    from datetime import date
    from apps.cadastros.models import Empresa
    from .models import NFeInutilizacao

    empresa = Empresa.objects.first()
    if request.method == 'POST':
        if not empresa:
            messages.error(request, 'Nenhuma empresa cadastrada.')
            return redirect('fiscal:nfe_list')
        try:
            modelo = request.POST.get('modelo', '55')
            serie = int(request.POST.get('serie', 1))
            ano = int(request.POST.get('ano', date.today().year))
            num_ini = int(request.POST.get('numero_inicial'))
            num_fim = int(request.POST.get('numero_final'))
            justificativa = request.POST.get('justificativa', '').strip()

            inut = NFeService.inutilizar_numeracao(
                empresa, modelo, serie, ano, num_ini, num_fim, justificativa
            )
            if inut.status == 'HOMOLOGADO':
                messages.success(
                    request,
                    f'Numeração {num_ini}-{num_fim} inutilizada com sucesso! Protocolo: {inut.protocolo}',
                )
            else:
                messages.error(request, f'Inutilização rejeitada ({inut.codigo_status}): {inut.mensagem_retorno}')
        except Exception as e:
            messages.error(request, f'Erro ao inutilizar numeração: {str(e)}')
        return redirect('fiscal:nfe_inutilizar')

    inutilizacoes = NFeInutilizacao.objects.select_related('empresa').all()[:50]
    return render(request, 'fiscal/nfe_inutilizar.html', {
        'inutilizacoes': inutilizacoes,
        'empresa': empresa,
        'ano_atual': date.today().year,
    })


@login_required
def nfce_contingencia(request, pk):
    """Coloca uma NFC-e em Contingência Off-line (tpEmis=9)."""
    if request.method != 'POST':
        return JsonResponse({'erro': 'Método inválido'}, status=400)
    justificativa = request.POST.get(
        'justificativa',
        'Indisponibilidade temporaria de comunicacao com a SEFAZ',
    )
    try:
        nfe = NFeService.emitir_nfce_contingencia(pk, justificativa)
        return JsonResponse({
            'sucesso': True,
            'status': nfe.status,
            'chave_acesso': nfe.chave_acesso,
            'mensagem': nfe.mensagem_retorno,
        })
    except Exception as e:
        return JsonResponse({'sucesso': False, 'erro': str(e)}, status=400)


@login_required
def nfce_retransmitir_contingencias(request):
    """Retransmite todas as NFC-e pendentes emitidas em contingência off-line."""
    if request.method != 'POST':
        return JsonResponse({'erro': 'Método inválido'}, status=400)
    resultados = NFeService.retransmitir_contingencias()
    autorizadas = sum(1 for r in resultados if r['status'] == 'AUTORIZADO')
    return JsonResponse({
        'sucesso': True,
        'total': len(resultados),
        'autorizadas': autorizadas,
        'resultados': resultados,
    })
