import json

from django.contrib.auth.decorators import login_required
from django.db.models import Q, Sum
from django.http import JsonResponse
from django.views.decorators.http import require_POST

from apps.cadastros.models import Pessoa, Produto
from apps.servicos.models import Equipamento, OrdemServico


@login_required
def buscar_produtos(request):
    termo = request.GET.get('q', '').strip()
    tipo = request.GET.get('tipo', '').strip()

    produtos = Produto.objects.filter(permite_venda=True, inativo=False)
    if termo:
        produtos = produtos.filter(
            Q(nome__icontains=termo)
            | Q(codigo__icontains=termo)
            | Q(referencia__icontains=termo)
            | Q(referencia_fabrica__icontains=termo)
            | Q(codigos_barras__codigo_barras__icontains=termo)
        ).distinct()
    if tipo == 'SERVICO':
        produtos = produtos.filter(tipo_produto='SERVICO')
    elif tipo == 'PECA':
        produtos = produtos.exclude(tipo_produto='SERVICO')

    produtos = (
        produtos.select_related('unidade_venda')
        .annotate(estoque_atual=Sum('saldos_estoque__quantidade'))
        .order_by('nome')[:20]
    )

    resultados = []
    for produto in produtos:
        resultados.append({
            'id': produto.pk_chave,
            'nome': produto.nome,
            'codigo': produto.codigo or '',
            'referencia': produto.referencia or '',
            'preco': str(produto.preco_venda),
            'estoque': float(produto.estoque_atual or 0),
            'unidade': produto.unidade_venda.nome if produto.unidade_venda_id else '',
            'tipo_produto': produto.tipo_produto,
            'controla_estoque': produto.controla_estoque,
            'variacoes': [
                {
                    'id': variacao.pk,
                    'descricao': variacao.descricao,
                    'preco': str(variacao.preco_venda) if variacao.preco_venda is not None else '',
                }
                for variacao in produto.variacoes.filter(ativo=True)
            ],
        })
    return JsonResponse({'results': resultados})


@login_required
def buscar_clientes(request):
    termo = request.GET.get('q', '').strip()
    if len(termo) < 2:
        return JsonResponse({'results': []})

    pessoas = Pessoa.objects.filter(
        Q(nome__icontains=termo) | Q(cpf_cnpj__icontains=termo),
        cliente=True,
        inativo=False,
    ).order_by('nome')[:15]

    return JsonResponse({
        'results': [
            {
                'id': pessoa.chave,
                'nome': pessoa.nome,
                'cpf_cnpj': pessoa.cpf_cnpj or '',
                'telefone': pessoa.celular_principal or pessoa.telefone_fixo or '',
            }
            for pessoa in pessoas
        ]
    })


@login_required
def buscar_equipamentos(request):
    termo = request.GET.get('q', '').strip()
    pessoa_id = request.GET.get('pessoa_id', '').strip()

    equipamentos = Equipamento.objects.filter(ativo=True).select_related('pessoa')
    if pessoa_id:
        equipamentos = equipamentos.filter(pessoa_id=pessoa_id)
    if termo:
        equipamentos = equipamentos.filter(
            Q(descricao__icontains=termo)
            | Q(marca__icontains=termo)
            | Q(modelo__icontains=termo)
            | Q(numero_serie__icontains=termo)
        )
    else:
        equipamentos = equipamentos.order_by('-pk_chave')

    return JsonResponse({
        'results': [
            {
                'id': equipamento.pk_chave,
                'descricao': equipamento.descricao,
                'tipo': equipamento.tipo,
                'tipo_display': equipamento.get_tipo_display(),
                'marca': equipamento.marca or '',
                'modelo': equipamento.modelo or '',
                'numero_serie': equipamento.numero_serie or '',
                'pessoa_id': equipamento.pessoa_id,
                'pessoa_nome': equipamento.pessoa.nome if equipamento.pessoa_id else '',
            }
            for equipamento in equipamentos[:20]
        ]
    })


@login_required
@require_POST
def criar_equipamento(request):
    try:
        dados = json.loads(request.body or '{}')
    except ValueError:
        return JsonResponse({'erro': 'Dados inválidos.'}, status=400)

    descricao = (dados.get('descricao') or '').strip()
    marca = (dados.get('marca') or '').strip()
    modelo = (dados.get('modelo') or '').strip()
    numero_serie = (dados.get('numero_serie') or '').strip()
    if not descricao:
        descricao = ' '.join(parte for parte in (marca, modelo) if parte) or numero_serie
    if not descricao:
        return JsonResponse({'erro': 'Informe a descrição do equipamento.'}, status=400)

    pessoa = None
    pessoa_id = dados.get('pessoa_id')
    if pessoa_id:
        pessoa = Pessoa.objects.filter(chave=pessoa_id).first()

    equipamento = Equipamento.objects.create(
        pessoa=pessoa,
        tipo=dados.get('tipo') or 'OUTRO',
        descricao=descricao,
        marca=marca or None,
        modelo=modelo or None,
        numero_serie=numero_serie or None,
        cor=(dados.get('cor') or '').strip() or None,
        acessorios=(dados.get('acessorios') or '').strip() or None,
        observacoes=(dados.get('observacoes') or '').strip() or None,
    )

    return JsonResponse({
        'sucesso': True,
        'equipamento': {
            'id': equipamento.pk_chave,
            'descricao': equipamento.descricao,
            'tipo': equipamento.tipo,
            'tipo_display': equipamento.get_tipo_display(),
            'marca': equipamento.marca or '',
            'modelo': equipamento.modelo or '',
            'numero_serie': equipamento.numero_serie or '',
            'pessoa_id': equipamento.pessoa_id,
            'pessoa_nome': equipamento.pessoa.nome if equipamento.pessoa_id else '',
        },
    })


@login_required
def buscar_equipamento(request, pk):
    equipamento = Equipamento.objects.filter(pk=pk).select_related('pessoa').first()
    if equipamento is None:
        return JsonResponse({'erro': 'Equipamento não encontrado.'}, status=404)
    return JsonResponse({
        'equipamento': {
            'id': equipamento.pk_chave,
            'descricao': equipamento.descricao,
            'tipo': equipamento.tipo,
            'tipo_display': equipamento.get_tipo_display(),
            'marca': equipamento.marca or '',
            'modelo': equipamento.modelo or '',
            'numero_serie': equipamento.numero_serie or '',
            'pessoa_id': equipamento.pessoa_id,
            'pessoa_nome': equipamento.pessoa.nome if equipamento.pessoa_id else '',
        }
    })


@login_required
def historico_objeto(request):
    """Retorna o histórico de OS anteriores pela placa do veículo, nº de série ou equipamento."""
    placa = (request.GET.get('placa') or '').strip().upper().replace('-', '')
    numero_serie = (request.GET.get('numero_serie') or '').strip()
    equipamento_id = (request.GET.get('equipamento_id') or '').strip()
    excluir_os_id = (request.GET.get('excluir_os_id') or '').strip()

    if not placa and not numero_serie and not equipamento_id:
        return JsonResponse({'results': []})

    qs = OrdemServico.objects.select_related('pessoa', 'tecnico')
    filtro = Q()
    if placa and len(placa) >= 4:
        filtro |= Q(placa__iexact=placa) | Q(placa__icontains=placa) | Q(veiculo__placa__iexact=placa)
    if numero_serie and len(numero_serie) >= 3:
        filtro |= Q(numero_serie__iexact=numero_serie) | Q(equipamento__numero_serie__iexact=numero_serie)
    if equipamento_id.isdigit():
        filtro |= Q(equipamento_id=int(equipamento_id))

    if not filtro:
        return JsonResponse({'results': []})

    qs = qs.filter(filtro)
    if excluir_os_id.isdigit():
        qs = qs.exclude(pk=int(excluir_os_id))

    resultados = []
    for os_obj in qs.order_by('-data_abertura')[:10]:
        resultados.append({
            'id': os_obj.pk_chave,
            'numero': os_obj.numero,
            'data': os_obj.data_abertura.strftime('%d/%m/%Y') if os_obj.data_abertura else '',
            'cliente': os_obj.cliente_nome,
            'situacao': os_obj.get_situacao_display(),
            'defeito': (os_obj.defeito_relatado or '')[:100],
            'solucao': (os_obj.solucao or '')[:100],
            'km': os_obj.km_entrada or '',
            'total': float(os_obj.total_cliente),
        })
    return JsonResponse({'results': resultados})


@login_required
@require_POST
def criar_cliente_rapido(request):
    """Cadastro rápido de Cliente (Pessoa) direto da OS, Orçamento ou Pedido de Venda."""
    try:
        dados = json.loads(request.body or '{}')
    except ValueError:
        return JsonResponse({'erro': 'Dados inválidos.'}, status=400)

    nome = (dados.get('nome') or '').strip()
    if not nome:
        return JsonResponse({'erro': 'Informe o nome do cliente.'}, status=400)

    cpf_cnpj = ''.join(filter(str.isdigit, str(dados.get('cpf_cnpj') or '')))
    celular = (dados.get('celular') or dados.get('telefone') or '').strip()[:20]
    email = (dados.get('email') or '').strip()[:150]

    if cpf_cnpj:
        existente = Pessoa.objects.filter(cpf_cnpj=cpf_cnpj).first()
        if existente:
            if not existente.cliente:
                existente.cliente = True
                existente.save(update_fields=['cliente'])
            return JsonResponse({
                'sucesso': True,
                'ja_existia': True,
                'cliente': {
                    'id': existente.chave,
                    'nome': existente.nome,
                    'cpf_cnpj': existente.cpf_cnpj or '',
                    'telefone': existente.celular_principal or existente.telefone_fixo or '',
                },
            })

    tipo_pessoa = 'J' if len(cpf_cnpj) == 14 else 'F'
    pessoa = Pessoa.objects.create(
        nome=nome[:255],
        tipo_pessoa=tipo_pessoa,
        cpf_cnpj=cpf_cnpj or None,
        celular_principal=celular or None,
        email=email or None,
        cliente=True,
        inativo=False,
    )
    return JsonResponse({
        'sucesso': True,
        'cliente': {
            'id': pessoa.chave,
            'nome': pessoa.nome,
            'cpf_cnpj': pessoa.cpf_cnpj or '',
            'telefone': pessoa.celular_principal or pessoa.telefone_fixo or '',
        },
    })


@login_required
@require_POST
def criar_produto_rapido(request):
    """Cadastro rápido de Produto direto da OS, Orçamento ou Pedido de Venda."""
    from decimal import Decimal, InvalidOperation
    from django.db import transaction
    from apps.cadastros.models import (
        Divisao,
        Empresa,
        LocalEstoque,
        Marca,
        NCM,
        SaldoEstoque,
        Unidade,
    )

    try:
        dados = json.loads(request.body or '{}')
    except ValueError:
        return JsonResponse({'erro': 'Dados inválidos.'}, status=400)

    nome = (dados.get('nome') or '').strip()
    if not nome:
        return JsonResponse({'erro': 'Informe o nome do produto.'}, status=400)

    def _dec(val, default='0'):
        try:
            s = str(val if val is not None else default).strip().replace(',', '.')
            return Decimal(s) if s else Decimal(default)
        except (InvalidOperation, ValueError):
            return Decimal(default)

    preco_venda = max(Decimal('0.00'), _dec(dados.get('preco_venda'), '0'))
    custo_ref = max(Decimal('0.00'), _dec(dados.get('custo_referencia'), '0'))
    estoque_ini = max(Decimal('0.00'), _dec(dados.get('estoque_inicial'), '0'))
    codigo = (dados.get('codigo') or '').strip()[:50] or None
    ncm_raw = ''.join(filter(str.isdigit, str(dados.get('ncm') or '')))[:8] or '00000000'
    un_str = (dados.get('unidade') or 'UN').strip().upper()[:10] or 'UN'

    with transaction.atomic():
        empresa = Empresa.objects.select_related(
            'marca_padrao_xml', 'divisao_padrao_xml', 'unidade_venda_padrao_xml',
            'local_padrao', 'local_padrao_xml', 'divisao_impostos_saida_padrao',
        ).first()

        unidade = (
            Unidade.objects.filter(Q(simbolo__iexact=un_str) | Q(nome__iexact=un_str)).first()
            or (empresa.unidade_venda_padrao_xml if empresa else None)
            or Unidade.objects.first()
        )
        if not unidade:
            unidade = Unidade.objects.create(nome=un_str, simbolo=un_str[:3])

        marca = (empresa.marca_padrao_xml if empresa else None) or Marca.objects.first()
        if not marca:
            marca = Marca.objects.create(nome='DIVERSOS')

        divisao = (empresa.divisao_padrao_xml if empresa else None) or Divisao.objects.first()
        if not divisao:
            divisao = Divisao.objects.create(codigo='1', nome='GERAL')

        ncm_obj, _ = NCM.objects.get_or_create(
            ncm=ncm_raw.zfill(8),
            defaults={'nome': 'Geral', 'descricao': 'Cadastro rápido'},
        )

        local_padrao = (
            (empresa.local_padrao or empresa.local_padrao_xml) if empresa else None
        ) or LocalEstoque.objects.first()

        produto = Produto.objects.create(
            nome=nome[:255],
            codigo=codigo,
            marca=marca,
            divisao=divisao,
            ncm=ncm_obj,
            unidade_venda=unidade,
            preco_venda=preco_venda,
            custo_referencia=custo_ref,
            local_padrao=local_padrao,
            divisao_impostos_saida=empresa.divisao_impostos_saida_padrao if empresa else None,
            tipo_produto='REVENDA',
            permite_venda=True,
            permite_compra=True,
            controla_estoque=True,
            inativo=False,
        )

        if estoque_ini > 0 and local_padrao:
            SaldoEstoque.objects.update_or_create(
                produto=produto,
                local=local_padrao,
                defaults={'quantidade': estoque_ini},
            )

    return JsonResponse({
        'sucesso': True,
        'produto': {
            'id': produto.pk_chave,
            'nome': produto.nome,
            'codigo': produto.codigo or '',
            'referencia': produto.referencia or '',
            'preco': str(produto.preco_venda),
            'estoque': float(estoque_ini),
            'unidade': produto.unidade_venda.nome if produto.unidade_venda_id else '',
            'tipo_produto': produto.tipo_produto,
            'controla_estoque': produto.controla_estoque,
            'variacoes': [],
        },
    })
