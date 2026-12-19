"""
Views de Inteligência de Estoque (Curva ABC + Sugestão de Compras)
e Inventário / Balanço de Estoque (com leitor de código de barras e ajuste automático).
"""

import csv
import json
from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.db.models import Q
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.cadastros.models import (
    Empresa,
    ItemMovimentacaoEstoque,
    LocalEstoque,
    MovimentacaoEstoque,
    Pessoa,
    Produto,
    SaldoEstoque,
)
from apps.core.security_audit import registrar_auditoria
from .inteligencia import calcular_curva_abc_e_reposicao
from .models import InventarioEstoque, ItemInventarioEstoque


def _dec(val, default='0'):
    try:
        return Decimal(str(val).replace(',', '.').strip())
    except (InvalidOperation, ValueError, TypeError):
        return Decimal(default)


@login_required
def curva_abc_view(request):
    dias_analise = request.GET.get('dias_analise') or 90
    dias_cobertura = request.GET.get('dias_cobertura') or 30
    curva = (request.GET.get('curva') or '').strip().upper()
    risco = (request.GET.get('risco') or '').strip().upper()
    q = (request.GET.get('q') or '').strip()

    dados = calcular_curva_abc_e_reposicao(
        dias_analise=dias_analise,
        dias_cobertura=dias_cobertura,
        filtro_curva=curva,
        filtro_risco=risco,
        filtro_busca=q,
    )
    dados.update({
        'filtro_curva': curva,
        'filtro_risco': risco,
        'filtro_busca': q,
    })
    return render(request, 'estoque/curva_abc.html', dados)


@login_required
def curva_abc_csv_view(request):
    dias_analise = request.GET.get('dias_analise') or 90
    dias_cobertura = request.GET.get('dias_cobertura') or 30
    curva = (request.GET.get('curva') or '').strip().upper()
    risco = (request.GET.get('risco') or '').strip().upper()
    q = (request.GET.get('q') or '').strip()
    somente_sugestao = request.GET.get('somente_sugestao') == '1'

    dados = calcular_curva_abc_e_reposicao(
        dias_analise=dias_analise,
        dias_cobertura=dias_cobertura,
        filtro_curva=curva,
        filtro_risco=risco,
        filtro_busca=q,
    )
    itens = dados['itens']
    if somente_sugestao:
        itens = [i for i in itens if i['sugestao_compra'] > 0]

    resp = HttpResponse(content_type='text/csv; charset=utf-8')
    resp['Content-Disposition'] = 'attachment; filename="sugestao_compras_curva_abc.csv"'
    resp.write('\ufeff')
    writer = csv.writer(resp, delimiter=';')
    writer.writerow([
        'Classe ABC', 'Produto', 'Marca', 'Unidade', 'Qtd Vendida',
        'Faturamento (R$)', 'Participacao (%)', 'Giro Diario',
        'Estoque Atual', 'Estoque Minimo', 'Dias p/ Zerar',
        'Risco', 'Sugestao Compra', 'Custo Unitario (R$)', 'Investimento Estimado (R$)',
    ])
    for item in itens:
        writer.writerow([
            item['classe'],
            item['nome'],
            item['marca'],
            item['unidade'],
            f"{item['qtd_vendida']:.2f}",
            f"{item['faturamento']:.2f}",
            f"{item['participacao_pct']:.2f}",
            f"{item['giro_diario']:.2f}",
            f"{item['estoque_atual']:.2f}",
            f"{item['estoque_minimo']:.2f}",
            item['dias_para_zerar'] if item['dias_para_zerar'] is not None else '-',
            item['risco'],
            f"{item['sugestao_compra']:.0f}",
            f"{item['custo_unitario']:.2f}",
            f"{item['custo_estimado_compra']:.2f}",
        ])
    return resp


@login_required
def inventario_list_view(request):
    inventarios = InventarioEstoque.objects.select_related('local', 'usuario_criacao').all()
    locais = LocalEstoque.objects.filter(ativo=True).order_by('local')
    return render(request, 'estoque/inventario_list.html', {
        'inventarios': inventarios,
        'locais': locais,
    })


@login_required
@require_POST
@transaction.atomic
def inventario_create_view(request):
    local_id = request.POST.get('local_id')
    escopo = request.POST.get('escopo') or 'COM_SALDO'
    observacao = (request.POST.get('observacao') or '').strip()

    local = get_object_or_404(LocalEstoque, pk=local_id)
    ultimo = InventarioEstoque.objects.order_by('-pk').first()
    prox_num = (ultimo.pk + 1) if ultimo else 1
    codigo = f'INV-{prox_num:04d}'

    inv = InventarioEstoque.objects.create(
        codigo=codigo,
        local=local,
        observacao=observacao,
        usuario_criacao=request.user,
    )

    saldos = {
        s.produto_id: s.quantidade
        for s in SaldoEstoque.objects.filter(local=local)
    }
    produtos_qs = Produto.objects.filter(inativo=False).order_by('nome')
    if escopo == 'COM_SALDO':
        ids_com_saldo = [pid for pid, q in saldos.items() if q != 0]
        if ids_com_saldo:
            produtos_qs = produtos_qs.filter(pk_chave__in=ids_com_saldo)

    itens_bulk = []
    for prod in produtos_qs[:1500]:
        saldo_sis = saldos.get(prod.pk_chave, Decimal('0'))
        itens_bulk.append(ItemInventarioEstoque(
            inventario=inv,
            produto=prod,
            estoque_sistema=saldo_sis,
        ))
    if itens_bulk:
        ItemInventarioEstoque.objects.bulk_create(itens_bulk)

    messages.success(request, f'Inventário {inv.codigo} criado com {len(itens_bulk)} produto(s).')
    return redirect('estoque:inventario_detail', pk=inv.pk)


@login_required
def inventario_detail_view(request, pk):
    inv = get_object_or_404(InventarioEstoque.objects.select_related('local'), pk=pk)
    itens = list(inv.itens.select_related('produto', 'produto__unidade_venda').all())

    contados = sum(1 for i in itens if i.estoque_contado is not None)
    divergentes = sum(1 for i in itens if i.estoque_contado is not None and i.diferenca != 0)

    return render(request, 'estoque/inventario_detail.html', {
        'inventario': inv,
        'itens': itens,
        'total_itens': len(itens),
        'contados': contados,
        'divergentes': divergentes,
    })


@login_required
@require_POST
def inventario_contar_api(request, pk):
    inv = get_object_or_404(InventarioEstoque, pk=pk)
    if inv.status != 'ABERTO':
        return JsonResponse({'erro': 'Inventário já está encerrado.'}, status=400)

    try:
        payload = json.loads(request.body.decode('utf-8')) if request.content_type == 'application/json' else request.POST
    except Exception:
        payload = request.POST

    item_id = payload.get('item_id')
    termo = (payload.get('termo') or '').strip()
    modo = (payload.get('modo') or 'definir').strip()
    quantidade = _dec(payload.get('quantidade'), '1')
    if quantidade < 0:
        return JsonResponse({'erro': 'Quantidade não pode ser negativa.'}, status=400)

    item = None
    if item_id:
        item = inv.itens.select_related('produto').filter(pk=item_id).first()
    elif termo:
        # Busca exata por código de barras (EAN) ou pk ou nome
        item = inv.itens.select_related('produto').filter(
            Q(produto__codigos_barras__codigo_barras__iexact=termo)
            | Q(produto__referencia_fabrica__iexact=termo)
            | Q(produto__nome__icontains=termo)
        ).first()

        # Se o produto existe no catálogo mas ainda não estava na lista deste inventário, adiciona na hora
        if not item:
            prod = Produto.objects.filter(inativo=False).filter(
                Q(codigos_barras__codigo_barras__iexact=termo)
                | Q(referencia_fabrica__iexact=termo)
                | Q(nome__icontains=termo)
            ).first()
            if prod:
                saldo_obj = SaldoEstoque.objects.filter(produto=prod, local=inv.local).first()
                saldo_sis = saldo_obj.quantidade if saldo_obj else Decimal('0')
                item = ItemInventarioEstoque.objects.create(
                    inventario=inv,
                    produto=prod,
                    estoque_sistema=saldo_sis,
                )

    if not item:
        return JsonResponse({'erro': 'Produto não encontrado para contagem.'}, status=404)

    if modo == 'somar':
        atual = item.estoque_contado or Decimal('0')
        item.estoque_contado = atual + quantidade
    else:
        item.estoque_contado = quantidade

    item.recalcular_diferenca()
    item.save(update_fields=['estoque_contado', 'diferenca', 'atualizado_em'])

    return JsonResponse({
        'sucesso': True,
        'item': {
            'id': item.pk,
            'produto_id': item.produto_id,
            'nome': item.produto.nome,
            'estoque_sistema': float(item.estoque_sistema),
            'estoque_contado': float(item.estoque_contado),
            'diferenca': float(item.diferenca),
        }
    })


@login_required
@require_POST
@transaction.atomic
def inventario_concluir_view(request, pk):
    inv = get_object_or_404(InventarioEstoque.objects.select_related('local'), pk=pk)
    if inv.status != 'ABERTO':
        messages.error(request, 'Este inventário já foi encerrado.')
        return redirect('estoque:inventario_detail', pk=inv.pk)

    itens_ajuste = [
        i for i in inv.itens.select_related('produto').all()
        if i.estoque_contado is not None and i.diferenca != 0
    ]

    ajustados_qtd = 0
    if itens_ajuste:
        emp = Empresa.objects.select_related('pessoa').first()
        pessoa_mov = emp.pessoa if (emp and emp.pessoa_id) else Pessoa.objects.first()
        if pessoa_mov is None:
            pessoa_mov = Pessoa.objects.create(nome='AJUSTE DE INVENTARIO', tipo_pessoa='J')

        mov = MovimentacaoEstoque.objects.create(
            pessoa=pessoa_mov,
            local=inv.local,
            tipo_movimento='AJ',
            data=timezone.localdate(),
            nro_documento=inv.codigo,
            observacao=f'Ajuste automático de Inventário {inv.codigo} ({inv.local.local})',
            usuario_criacao=request.user,
        )
        for item in itens_ajuste:
            saldo, _ = SaldoEstoque.objects.select_for_update().get_or_create(
                produto=item.produto,
                local=inv.local,
                defaults={'quantidade': Decimal('0')},
            )
            saldo.quantidade = item.estoque_contado
            saldo.save(update_fields=['quantidade'])

            custo = item.produto.custo_referencia or Decimal('0')
            ItemMovimentacaoEstoque.objects.create(
                movimentacao=mov,
                produto=item.produto,
                local=inv.local,
                quantidade=item.diferenca,
                vr_unitario_bruto=custo,
                vr_unitario_liquido=custo,
                vr_total_bruto=custo * abs(item.diferenca),
                vr_total_liquido=custo * abs(item.diferenca),
                observacao=f'Balanço {inv.codigo}: sistema {item.estoque_sistema} -> contado {item.estoque_contado}',
            )
            item.ajustado = True
            item.save(update_fields=['ajustado'])
            ajustados_qtd += 1

    inv.status = 'CONCLUIDO'
    inv.concluido_em = timezone.now()
    inv.usuario_conclusao = request.user
    inv.save(update_fields=['status', 'concluido_em', 'usuario_conclusao'])

    registrar_auditoria(
        acao='EDICAO',
        modulo='ESTOQUE',
        descricao=f'Inventário {inv.codigo} concluído ({ajustados_qtd} ajuste(s) aplicados em {inv.local.local}).',
        modelo='InventarioEstoque',
        objeto_id=inv.pk,
    )
    messages.success(
        request,
        f'Inventário {inv.codigo} concluído! {ajustados_qtd} divergência(s) ajustada(s) no estoque.',
    )
    return redirect('estoque:inventario_detail', pk=inv.pk)
