"""
Views do Módulo de Etiquetas (Avulsas, por Nota de Compra, Gôndola e Configuração de Medidas).
"""

import json
from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from apps.cadastros.models import (
    Empresa,
    ModeloEtiqueta,
    MovimentacaoEstoque,
    Produto,
)
from apps.cadastros.services.etiquetas import (
    garantir_modelos_padrao,
    gerar_pdf_etiquetas,
)


def _dec(val, default='0'):
    try:
        return Decimal(str(val).replace(',', '.').strip())
    except (InvalidOperation, ValueError, TypeError):
        return Decimal(default)


def _serializar_itens_nota(mov: MovimentacaoEstoque) -> list[dict]:
    itens = []
    for it in mov.itens.select_related('produto').all():
        p = it.produto
        qtd = max(1, int(round(abs(float(it.quantidade or 1)))))
        itens.append({
            'produto_id': p.pk_chave,
            'codigo': str(p.pk_chave),
            'nome': p.nome,
            'preco': float(p.preco_venda or 0),
            'tamanho': p.tamanho or '',
            'cor': p.cor or '',
            'quantidade': qtd,
        })
    return itens


@login_required
def etiquetas_index(request):
    garantir_modelos_padrao()
    modelos = list(ModeloEtiqueta.objects.all())
    notas_compra = list(
        MovimentacaoEstoque.objects.filter(tipo_movimento='CO')
        .select_related('pessoa')
        .order_by('-data', '-pk_chave')[:50]
    )

    entrada_id = request.GET.get('entrada_id')
    itens_iniciais = []
    nota_selecionada_id = ''
    if entrada_id and str(entrada_id).isdigit():
        mov = MovimentacaoEstoque.objects.filter(pk_chave=int(entrada_id), tipo_movimento='CO').first()
        if mov:
            itens_iniciais = _serializar_itens_nota(mov)
            nota_selecionada_id = str(mov.pk_chave)

    modelos_json = json.dumps([
        {
            'id': m.pk,
            'nome': m.nome,
            'tipo': m.tipo,
            'padrao': m.padrao,
            'largura_pagina_mm': float(m.largura_pagina_mm),
            'altura_pagina_mm': float(m.altura_pagina_mm),
            'colunas': m.colunas,
            'linhas_por_pagina': m.linhas_por_pagina,
            'largura_etiqueta_mm': float(m.largura_etiqueta_mm),
            'altura_etiqueta_mm': float(m.altura_etiqueta_mm),
            'margem_esquerda_mm': float(m.margem_esquerda_mm),
            'margem_topo_mm': float(m.margem_topo_mm),
            'espaco_horizontal_mm': float(m.espaco_horizontal_mm),
            'espaco_vertical_mm': float(m.espaco_vertical_mm),
            'exibir_preco': m.exibir_preco,
            'exibir_codigo_barras': m.exibir_codigo_barras,
            'exibir_grade': m.exibir_grade,
            'exibir_nome_empresa': m.exibir_nome_empresa,
        }
        for m in modelos
    ])

    return render(request, 'cadastros/etiquetas/index.html', {
        'modelos': modelos,
        'modelos_json': modelos_json,
        'notas_compra': notas_compra,
        'itens_iniciais_json': json.dumps(itens_iniciais),
        'nota_selecionada_id': nota_selecionada_id,
    })


@login_required
def etiquetas_api_buscar_notas(request):
    from django.db.models import Q
    q = (request.GET.get('q') or '').strip()
    qs = MovimentacaoEstoque.objects.filter(tipo_movimento='CO').select_related('pessoa')
    if q:
        filtro = Q(nro_documento__icontains=q) | Q(pessoa__nome__icontains=q) | Q(chave_nfe__icontains=q)
        if q.isdigit():
            filtro = filtro | Q(pk_chave=int(q))
        qs = qs.filter(filtro)
    notas = []
    for n in qs.order_by('-data', '-pk_chave')[:15]:
        notas.append({
            'id': n.pk_chave,
            'nro_documento': n.nro_documento or str(n.pk_chave),
            'fornecedor': n.pessoa.nome if n.pessoa_id else 'Fornecedor não informado',
            'data': n.data.strftime('%d/%m/%Y') if n.data else '',
            'total': float(abs(n.vr_total_liquido or 0)),
        })
    return JsonResponse({'notas': notas})


@login_required
def etiquetas_api_nota(request, mov_pk):
    mov = get_object_or_404(MovimentacaoEstoque, pk_chave=mov_pk, tipo_movimento='CO')
    return JsonResponse({
        'sucesso': True,
        'nota_id': mov.pk_chave,
        'fornecedor': mov.pessoa.nome if mov.pessoa_id else '',
        'nro_documento': mov.nro_documento or str(mov.pk_chave),
        'itens': _serializar_itens_nota(mov),
    })


@login_required
@require_POST
def etiquetas_imprimir_pdf(request):
    garantir_modelos_padrao()
    modelo_id = request.POST.get('modelo_id')
    modo_gondola = request.POST.get('modo_gondola') == '1'
    itens_raw = json.loads(request.POST.get('itens_json') or '[]')

    if not itens_raw:
        messages.error(request, 'Adicione pelo menos um produto para gerar etiquetas.')
        return redirect('cadastros:etiquetas_index')

    modelo = ModeloEtiqueta.objects.filter(pk=modelo_id).first()
    if not modelo:
        tipo_alvo = 'GONDOLA' if modo_gondola else 'PRODUTO'
        modelo = ModeloEtiqueta.objects.filter(tipo=tipo_alvo).first() or ModeloEtiqueta.objects.first()

    ids = [int(i['produto_id']) for i in itens_raw if i.get('produto_id')]
    mapa_prod = {p.pk_chave: p for p in Produto.objects.filter(pk_chave__in=ids)}

    itens_pdf = []
    for row in itens_raw:
        pid = row.get('produto_id')
        if not pid or int(pid) not in mapa_prod:
            continue
        p = mapa_prod[int(pid)]
        qtd = 1 if modo_gondola else max(1, int(row.get('quantidade') or 1))
        itens_pdf.append({
            'codigo': str(p.pk_chave),
            'nome': p.nome,
            'preco': p.preco_venda or Decimal('0.00'),
            'tamanho': p.tamanho or '',
            'cor': p.cor or '',
            'quantidade': qtd,
        })

    if not itens_pdf:
        messages.error(request, 'Nenhum produto válido selecionado.')
        return redirect('cadastros:etiquetas_index')

    emp = Empresa.objects.select_related('pessoa').first()
    nome_emp = (emp.nome_fantasia or emp.pessoa.nome) if emp else ''

    pdf_bytes = gerar_pdf_etiquetas(modelo, itens_pdf, nome_empresa=nome_emp)
    resp = HttpResponse(pdf_bytes, content_type='application/pdf')
    resp['Content-Disposition'] = 'inline; filename="etiquetas.pdf"'
    return resp


@login_required
@require_POST
def etiquetas_modelo_salvar(request):
    modelo_id = request.POST.get('modelo_id') or None
    nome = (request.POST.get('nome') or '').strip()
    if not nome:
        messages.error(request, 'Informe o nome do modelo de etiqueta.')
        return redirect('cadastros:etiquetas_index')

    defaults = {
        'nome': nome[:120],
        'tipo': request.POST.get('tipo') if request.POST.get('tipo') in ('PRODUTO', 'GONDOLA') else 'PRODUTO',
        'largura_pagina_mm': max(Decimal('20'), _dec(request.POST.get('largura_pagina_mm'), '106')),
        'altura_pagina_mm': max(Decimal('10'), _dec(request.POST.get('altura_pagina_mm'), '25')),
        'colunas': max(1, int(request.POST.get('colunas') or 1)),
        'linhas_por_pagina': max(1, int(request.POST.get('linhas_por_pagina') or 1)),
        'largura_etiqueta_mm': max(Decimal('15'), _dec(request.POST.get('largura_etiqueta_mm'), '33')),
        'altura_etiqueta_mm': max(Decimal('10'), _dec(request.POST.get('altura_etiqueta_mm'), '22')),
        'margem_esquerda_mm': max(Decimal('0'), _dec(request.POST.get('margem_esquerda_mm'), '1.5')),
        'margem_topo_mm': max(Decimal('0'), _dec(request.POST.get('margem_topo_mm'), '1.5')),
        'espaco_horizontal_mm': max(Decimal('0'), _dec(request.POST.get('espaco_horizontal_mm'), '2')),
        'espaco_vertical_mm': max(Decimal('0'), _dec(request.POST.get('espaco_vertical_mm'), '3')),
        'exibir_preco': request.POST.get('exibir_preco') == 'on',
        'exibir_codigo_barras': request.POST.get('exibir_codigo_barras') == 'on',
        'exibir_grade': request.POST.get('exibir_grade') == 'on',
        'exibir_nome_empresa': request.POST.get('exibir_nome_empresa') == 'on',
    }

    if modelo_id and str(modelo_id).isdigit():
        ModeloEtiqueta.objects.filter(pk=int(modelo_id)).update(**defaults)
        messages.success(request, f'Modelo "{nome}" atualizado com sucesso!')
    else:
        ModeloEtiqueta.objects.update_or_create(nome=defaults['nome'], defaults=defaults)
        messages.success(request, f'Modelo "{nome}" salvo com sucesso!')

    return redirect('cadastros:etiquetas_index')


@login_required
@require_POST
def etiquetas_modelo_excluir(request, pk):
    if ModeloEtiqueta.objects.count() <= 1:
        messages.warning(request, 'Mantenha pelo menos 1 modelo de etiqueta cadastrado.')
    else:
        ModeloEtiqueta.objects.filter(pk=pk).delete()
        messages.success(request, 'Modelo de etiqueta excluído.')
    return redirect('cadastros:etiquetas_index')
