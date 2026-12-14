from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from apps.cadastros.models import (
    Empresa,
    ItemMovimentacaoEstoque,
    LocalEstoque,
    MovimentacaoEstoque,
    SaldoEstoque,
)


def local_padrao(produto=None):
    if produto is not None and produto.local_padrao_id:
        return produto.local_padrao
    empresa = Empresa.objects.first()
    if empresa is not None and empresa.local_padrao_id:
        return empresa.local_padrao
    return LocalEstoque.objects.filter(ativo=True).first() or LocalEstoque.objects.first()


def _permite_estoque_negativo(produto):
    if produto.permitir_estoque_negativo:
        return True
    empresa = Empresa.objects.first()
    return bool(empresa and empresa.configuracao_estoque_negativo == 1)


@transaction.atomic
def baixar_estoque_movimentacao(movimentacao, usuario=None):
    if movimentacao.estoque_baixado:
        return 0

    processados = 0
    for item in movimentacao.itens.select_related('produto', 'local'):
        produto = item.produto
        if not produto.controla_estoque or produto.tipo_produto == 'SERVICO':
            continue
        if item.quantidade >= 0:
            continue

        local = item.local or local_padrao(produto)
        if local is None:
            raise ValueError(f'Não há local de estoque definido para o produto {produto.nome}.')

        saldo, _ = SaldoEstoque.objects.select_for_update().get_or_create(
            produto=produto,
            local=local,
            defaults={'quantidade': Decimal('0')},
        )
        quantidade = abs(item.quantidade)
        if saldo.quantidade < quantidade and not _permite_estoque_negativo(produto):
            raise ValueError(
                f'Estoque insuficiente de {produto.nome} em {local.local}. '
                f'Disponível: {saldo.quantidade} | Necessário: {quantidade}'
            )
        saldo.quantidade -= quantidade
        saldo.save()
        processados += 1

    movimentacao.estoque_baixado = True
    movimentacao.save(update_fields=['estoque_baixado'])
    return processados


@transaction.atomic
def estornar_estoque_movimentacao(movimentacao):
    if not movimentacao.estoque_baixado:
        return 0

    processados = 0
    for item in movimentacao.itens.select_related('produto', 'local'):
        produto = item.produto
        if not produto.controla_estoque or produto.tipo_produto == 'SERVICO':
            continue
        if item.quantidade >= 0:
            continue

        local = item.local or local_padrao(produto)
        if local is None:
            continue
        saldo, _ = SaldoEstoque.objects.select_for_update().get_or_create(
            produto=produto,
            local=local,
            defaults={'quantidade': Decimal('0')},
        )
        saldo.quantidade += abs(item.quantidade)
        saldo.save()
        processados += 1

    movimentacao.estoque_baixado = False
    movimentacao.save(update_fields=['estoque_baixado'])
    return processados


@transaction.atomic
def baixar_estoque_garantia_os(ordem_servico, usuario=None):
    itens = ordem_servico.itens.filter(
        coberto_garantia=True,
        estoque_baixado=False,
    ).exclude(produto__tipo_produto='SERVICO')

    if not itens.exists():
        return 0

    empresa = Empresa.objects.first()
    pessoa = ordem_servico.pessoa or (empresa.pessoa if empresa else None)
    if pessoa is None:
        raise ValueError('Informe o cliente ou configure a empresa para baixar peças em garantia.')

    movimentacao = MovimentacaoEstoque.objects.create(
        pessoa=pessoa,
        tipo_movimento='AJ',
        observacao=f'Baixa de peças em garantia da OS {ordem_servico.numero}',
        usuario_criacao=usuario,
    )

    processados = 0
    for item in itens.select_related('produto', 'local'):
        local = item.local or local_padrao(item.produto)
        item_movimentacao = ItemMovimentacaoEstoque.objects.create(
            movimentacao=movimentacao,
            produto=item.produto,
            local=local,
            quantidade=-abs(item.quantidade),
            vr_unitario_bruto=Decimal('0'),
            vr_unitario_liquido=Decimal('0'),
            vr_total_bruto=Decimal('0'),
            vr_total_liquido=Decimal('0'),
            observacao=f'Garantia da OS {ordem_servico.numero}',
        )
        item.estoque_baixado = True
        item.data_baixa = timezone.localdate()
        item.item_movimentacao = item_movimentacao
        item.save(update_fields=['estoque_baixado', 'data_baixa', 'item_movimentacao'])
        processados += 1

    movimentacao.recalcular_totais()
    baixar_estoque_movimentacao(movimentacao, usuario=usuario)
    return processados
