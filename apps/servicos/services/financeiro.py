from datetime import timedelta
from decimal import Decimal, ROUND_HALF_UP

from django.utils import timezone

from apps.cadastros.models import (
    Caixa,
    Empresa,
    MovimentacaoCaixa,
    TituloFinanceiro,
)

CENTAVO = Decimal('0.01')


def _origem_pedido(pedido):
    return pedido.orcamento or pedido.ordem_servico


def _calcular_parcelas(valor_total, quantidade):
    if quantidade < 1:
        quantidade = 1
    base = (valor_total / quantidade).quantize(CENTAVO, rounding=ROUND_HALF_UP)
    valores = [base] * quantidade
    valores[-1] = valor_total - base * (quantidade - 1)
    return valores


def gerar_titulos_pedido(pedido, usuario=None):
    movimentacao = pedido.movimentacao
    total = abs(movimentacao.vr_total_liquido or Decimal('0'))
    if total <= 0:
        return []

    origem = _origem_pedido(pedido)
    forma = pedido.forma_pagamento or (getattr(origem, 'forma_pagamento', None) if origem else None)
    condicao = pedido.condicao_pagamento or (getattr(origem, 'condicao_pagamento', 'AV') if origem else 'AV')
    parcelas = pedido.parcelas or (getattr(origem, 'parcelas', 1) if origem else 1)
    primeiro_vencimento = pedido.primeiro_vencimento or (getattr(origem, 'primeiro_vencimento', None) if origem else None)
    intervalo = pedido.intervalo_dias or (getattr(origem, 'intervalo_dias', 30) if origem else 30)

    empresa = Empresa.objects.first()
    plano_contas = empresa.plano_contas_receita_venda if empresa else None
    centro_custo = empresa.centro_custo_venda if empresa else None

    a_prazo = condicao == 'AP'
    if forma is not None:
        a_prazo = a_prazo or forma.situacoes_permitidas == 'AP' or 'CREDI' in (forma.tipo_pagamento or '').upper()

    titulos = []
    if a_prazo:
        vencimento_base = primeiro_vencimento or timezone.localdate()
        valores = _calcular_parcelas(total, parcelas)
        for indice, valor in enumerate(valores, start=1):
            titulos.append(TituloFinanceiro.objects.create(
                tipo='R',
                pessoa=movimentacao.pessoa,
                data_vencimento=vencimento_base + timedelta(days=intervalo * (indice - 1)),
                numero_documento=f'PV{pedido.pk_chave}',
                parcela=indice,
                total_parcelas=parcelas,
                valor_documento=valor,
                valor_saldo=valor,
                situacao='ABERTO',
                tipo_pagamento=forma,
                plano_contas=plano_contas,
                centro_custo=centro_custo,
                movimentacao_estoque=movimentacao,
                usuario_criacao=usuario,
            ))
        return titulos

    hoje = timezone.localdate()
    titulo = TituloFinanceiro.objects.create(
        tipo='R',
        pessoa=movimentacao.pessoa,
        data_vencimento=primeiro_vencimento or hoje,
        data_pagamento=hoje,
        numero_documento=f'PV{pedido.pk_chave}',
        valor_documento=total,
        valor_pago=total,
        valor_saldo=Decimal('0.00'),
        situacao='PAGO',
        tipo_pagamento=forma,
        plano_contas=plano_contas,
        centro_custo=centro_custo,
        movimentacao_estoque=movimentacao,
        usuario_criacao=usuario,
    )
    titulos.append(titulo)

    if forma is not None and usuario is not None and usuario.is_authenticated:
        caixa = Caixa.objects.filter(usuario=usuario, aberto=True).first()
        if caixa is not None:
            MovimentacaoCaixa.objects.create(
                caixa=caixa,
                tipo_operacao='E',
                valor=total,
                tipo_pagamento=forma,
                titulo_financeiro=titulo,
                historico=f'Recebimento Pedido #{pedido.pk_chave}',
            )
    return titulos


def estornar_titulos_pedido(pedido):
    return TituloFinanceiro.objects.filter(
        movimentacao_estoque=pedido.movimentacao,
    ).exclude(situacao='CANCELADO').update(situacao='CANCELADO')
