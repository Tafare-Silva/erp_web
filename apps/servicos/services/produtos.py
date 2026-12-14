from decimal import Decimal

from apps.cadastros.models import Divisao, Marca, NCM, Produto, Unidade

NOME_MAO_DE_OBRA = 'MÃO DE OBRA'


def obter_produto_mao_de_obra():
    produto = Produto.objects.filter(
        tipo_produto='SERVICO', nome__iexact=NOME_MAO_DE_OBRA
    ).first()
    if produto is not None:
        return produto

    marca = Marca.objects.order_by('nome').first()
    divisao = Divisao.objects.order_by('nome').first()
    unidade = Unidade.objects.order_by('nome').first()
    ncm = NCM.objects.filter(ncm='00000000').first() or NCM.objects.order_by('ncm').first()

    if not all((marca, divisao, unidade, ncm)):
        raise ValueError(
            'Não foi possível criar o serviço padrão "MÃO DE OBRA". '
            'Cadastre um produto do tipo Serviço chamado "MÃO DE OBRA" '
            'ou preencha marca, divisão, NCM e unidade no cadastro de produtos.'
        )

    produto, _ = Produto.objects.get_or_create(
        nome=NOME_MAO_DE_OBRA,
        tipo_produto='SERVICO',
        defaults={
            'marca': marca,
            'divisao': divisao,
            'ncm': ncm,
            'unidade_venda': unidade,
            'preco_venda': Decimal('0'),
            'controla_estoque': False,
            'permite_compra': False,
            'permite_venda': True,
        },
    )
    return produto
