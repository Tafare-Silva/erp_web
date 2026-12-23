"""
Testes automatizados dos ajustes de produção:
1. TipoPagamento sem nome alternativo (sem 'None' no grid e sem 500 ao editar/excluir)
2. Pré-cadastro de produto na importação de XML com grade (tamanho, cor, coleção, gênero)
3. Devolução de condicional excluindo itens devolvidos e mantendo os não selecionados
"""

import json
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from apps.cadastros.models import (
    Divisao,
    ItemMovimentacaoEstoque,
    ItemPreVenda,
    LocalEstoque,
    Marca,
    MovimentacaoEstoque,
    NCM,
    Pessoa,
    PreVenda,
    Produto,
    TipoPagamento,
    Unidade,
)

User = get_user_model()


class AjustesProducaoTest(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='prod_tester', password='123', is_superuser=True, is_staff=True
        )
        self.client.force_login(self.user)

    def test_01_tipo_pagamento_sem_nome_alternativo_nao_da_500(self):
        tp = TipoPagamento.objects.create(
            tipo_pagamento='PIX QRCODE',
            nome=None,
            ativo=True,
        )
        resp_list = self.client.get(reverse('cadastros:tipo_pagamento_list'))
        self.assertEqual(resp_list.status_code, 200)
        html = resp_list.content.decode('utf-8')
        self.assertIn('PIX QRCODE', html)
        self.assertNotIn('>None<', html)

        resp_upd = self.client.get(reverse('cadastros:tipo_pagamento_update', args=[tp.pk_tipo_pagamento]))
        self.assertEqual(resp_upd.status_code, 200)

        resp_del = self.client.get(reverse('cadastros:tipo_pagamento_delete', args=[tp.pk_tipo_pagamento]))
        self.assertEqual(resp_del.status_code, 200)

    def test_02_pre_cadastro_xml_com_grade_tamanho_cor_colecao_genero(self):
        Unidade.objects.create(nome='Unidade', simbolo='UN')
        Marca.objects.create(nome='Padrao')
        Divisao.objects.create(codigo='1', nome='Vestuario')
        NCM.objects.create(ncm='61091000', nome='Camiseta', descricao='Camiseta')

        resp = self.client.post(
            '/cadastros/entradas/cadastrar-produtos/',
            data=json.dumps({
                'produtos': [{
                    'numero_item': 1,
                    'nome': 'Camiseta Basica',
                    'ncm': '61091000',
                    'unidade': 'UN',
                    'marca': 'Padrao',
                    'divisao': 'Vestuario',
                    'tamanho': 'M',
                    'cor': 'Preto',
                    'colecao': 'Inverno 2026',
                    'genero': 'Masculino',
                    'valor_unitario': '35.00',
                    'preco_venda': '79.90',
                }]
            }),
            content_type='application/json',
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertTrue(data['sucesso'])

        prod = Produto.objects.get(pk_chave=data['produtos'][0]['produto_id'])
        self.assertEqual(prod.tamanho, 'M')
        self.assertEqual(prod.cor, 'Preto')
        self.assertEqual(prod.colecao, 'Inverno 2026')
        self.assertEqual(prod.genero, 'Masculino')

    def test_03_devolucao_condicional_remove_devolvidos_e_mantem_restantes(self):
        local = LocalEstoque.objects.create(local='Loja', ativo=True)
        cliente = Pessoa.objects.create(nome='Maria Condicional', tipo_pessoa='F', cliente=True)
        un = Unidade.objects.create(nome='Unidade', simbolo='UN')
        div = Divisao.objects.create(codigo='1', nome='Geral')
        marca = Marca.objects.create(nome='Padrao')
        ncm = NCM.objects.create(ncm='61091000', nome='Roupas', descricao='Roupas')

        prod_a = Produto.objects.create(
            nome='Vestido Floral', divisao=div, marca=marca, ncm=ncm, unidade_venda=un, preco_venda=Decimal('150.00')
        )
        prod_b = Produto.objects.create(
            nome='Jaqueta Jeans', divisao=div, marca=marca, ncm=ncm, unidade_venda=un, preco_venda=Decimal('200.00')
        )

        mov = MovimentacaoEstoque.objects.create(
            pessoa=cliente, tipo_movimento='PV', local=local,
            vr_total_bruto=Decimal('-350.00'), vr_total_liquido=Decimal('-350.00'),
        )
        vendedor = Pessoa.objects.create(nome='Vendedor Cond', tipo_pessoa='F', vendedor=True, funcionario=True)
        pv = PreVenda.objects.create(movimentacao=mov, vendedor=vendedor, efetivada=False)

        item_a = ItemMovimentacaoEstoque.objects.create(
            movimentacao=mov, produto=prod_a, local=local,
            quantidade=Decimal('-1.00'), vr_unitario_bruto=Decimal('150.00'), vr_unitario_liquido=Decimal('150.00'),
            vr_total_bruto=Decimal('-150.00'), vr_total_liquido=Decimal('-150.00'),
        )
        ItemPreVenda.objects.create(pre_venda=pv, item_movimentacao=item_a, vendedor=vendedor, quantidade_devolvida=Decimal('0'))

        item_b = ItemMovimentacaoEstoque.objects.create(
            movimentacao=mov, produto=prod_b, local=local,
            quantidade=Decimal('-1.00'), vr_unitario_bruto=Decimal('200.00'), vr_unitario_liquido=Decimal('200.00'),
            vr_total_bruto=Decimal('-200.00'), vr_total_liquido=Decimal('-200.00'),
        )
        ItemPreVenda.objects.create(pre_venda=pv, item_movimentacao=item_b, vendedor=vendedor, quantidade_devolvida=Decimal('0'))

        # Devolve item_a (card vermelho) e mantém item_b (card verde sem selecionar) no condicional
        resp = self.client.post(
            reverse('cadastros:condicional_processar', args=[mov.pk_chave]),
            data=json.dumps({
                'selecionados': [],
                'nao_selecionados': [{'item_id': item_b.id, 'condicional_id': mov.pk_chave}],
                'devolvidos': [{'item_id': item_a.id, 'qtd': 1, 'condicional_id': mov.pk_chave}],
            }),
            content_type='application/json',
        )
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json()['sucesso'])

        # item_a foi excluído e não reaparece; item_b permanece no condicional
        self.assertFalse(ItemMovimentacaoEstoque.objects.filter(id=item_a.id).exists())
        self.assertTrue(ItemMovimentacaoEstoque.objects.filter(id=item_b.id).exists())

        resp_tela = self.client.get(reverse('cadastros:condicional_devolucao', args=[mov.pk_chave]))
        self.assertEqual(resp_tela.status_code, 200)
        html = resp_tela.content.decode('utf-8')
        self.assertNotIn('Vestido Floral', html)
        self.assertIn('Jaqueta Jeans', html)

        # Testa também a criação de condicional via endpoint /condicionais/criar/ (usado pelo Mobile e PDV)
        resp_criar = self.client.post(
            reverse('cadastros:condicional_criar'),
            data=json.dumps({
                'cliente_id': cliente.pk,
                'vendedor_id': vendedor.pk,
                'itens': [{'produto_id': prod_a.pk_chave, 'quantidade': 2, 'preco': 150.00}],
            }),
            content_type='application/json',
        )
        self.assertEqual(resp_criar.status_code, 200)
        self.assertTrue(resp_criar.json()['sucesso'])

    def test_04_orcamento_direto_com_produtos_e_bancario_unificado(self):
        from apps.cadastros.models import Banco
        from apps.servicos.models import Orcamento

        cliente = Pessoa.objects.create(nome='Cliente Orcamento', tipo_pessoa='F', cliente=True)
        un = Unidade.objects.create(nome='Unidade', simbolo='UN')
        div = Divisao.objects.create(codigo='1', nome='Geral')
        marca = Marca.objects.create(nome='Padrao')
        ncm = NCM.objects.create(ncm='61091000', nome='Item', descricao='Item')
        prod = Produto.objects.create(
            nome='Produto Orc', divisao=div, marca=marca, ncm=ncm, unidade_venda=un, preco_venda=Decimal('120.00')
        )

        # Orçamento criado já com produtos na mesma tela
        r_orc = self.client.post(reverse('servicos:orcamento_create'), data={
            'pessoa': cliente.pk,
            'nome_cliente': cliente.nome,
            'data_emissao': '2026-12-23',
            'situacao': 'RASCUNHO',
            'condicao_pagamento': 'AV',
            'parcelas': '1',
            'intervalo_dias': '30',
            'desconto_total': '0',
            'tipo_desconto_total': 'R$',
            'acrescimo_total': '0',
            'frete': '0',
            'modalidade_frete': '9',
            'itens_json': json.dumps([{
                'produto_id': prod.pk_chave,
                'descricao': prod.nome,
                'quantidade': 2,
                'vr_unitario': 120.00,
                'vr_desconto': 10.00,
            }]),
        })
        self.assertEqual(r_orc.status_code, 302)
        orc = Orcamento.objects.first()
        self.assertIsNotNone(orc)
        self.assertEqual(orc.itens.count(), 1)
        self.assertEqual(orc.total, Decimal('230.00'))
        r_det = self.client.get(reverse('servicos:orcamento_detail', args=[orc.pk_chave]))
        self.assertEqual(r_det.status_code, 200)

        # Bancos pré-cadastrados e redirect unificado de Agências/Contas
        r_hub = self.client.get(reverse('cadastros:contas_bancarias_hub'))
        self.assertEqual(r_hub.status_code, 200)
        self.assertGreaterEqual(Banco.objects.count(), 16)
        self.assertEqual(self.client.get(reverse('cadastros:agencia_list')).status_code, 302)
        self.assertEqual(self.client.get(reverse('cadastros:conta_list')).status_code, 302)
