"""
Testes automatizados de Inteligência de Estoque (Curva ABC + Sugestão de Compras)
e Inventário / Balanço de Estoque com ajuste automático.
"""

import json
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.cadastros.models import (
    Divisao,
    ItemMovimentacaoEstoque,
    LocalEstoque,
    Marca,
    MovimentacaoEstoque,
    NCM,
    Pessoa,
    Produto,
    SaldoEstoque,
    Unidade,
)
from apps.estoque.inteligencia import calcular_curva_abc_e_reposicao
from apps.estoque.models import InventarioEstoque

User = get_user_model()


class EstoqueInteligenciaInventarioTest(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='est_tester', password='123', is_superuser=True, is_staff=True
        )
        self.client.force_login(self.user)

        self.un = Unidade.objects.create(nome='Unidade', simbolo='UN')
        self.div = Divisao.objects.create(codigo='1', nome='Geral')
        self.marca = Marca.objects.create(nome='Padrao')
        self.ncm = NCM.objects.create(ncm='87088000', nome='Peca', descricao='Peca')
        self.local = LocalEstoque.objects.create(local='Principal', ativo=True)
        self.cliente = Pessoa.objects.create(nome='Cliente Balcao', tipo_pessoa='F', cliente=True)

        self.prod_a = Produto.objects.create(
            nome='Kit Embreagem Premium',
            referencia_fabrica='KIT-001',
            divisao=self.div,
            marca=self.marca,
            ncm=self.ncm,
            unidade_venda=self.un,
            custo_referencia=Decimal('300.00'),
            preco_venda=Decimal('600.00'),
            estoque_minimo=Decimal('5.00'),
        )
        self.prod_b = Produto.objects.create(
            nome='Correia Dentada',
            referencia_fabrica='COR-002',
            divisao=self.div,
            marca=self.marca,
            ncm=self.ncm,
            unidade_venda=self.un,
            custo_referencia=Decimal('50.00'),
            preco_venda=Decimal('100.00'),
            estoque_minimo=Decimal('2.00'),
        )
        self.prod_c = Produto.objects.create(
            nome='Parafuso Roda',
            referencia_fabrica='PAR-003',
            divisao=self.div,
            marca=self.marca,
            ncm=self.ncm,
            unidade_venda=self.un,
            custo_referencia=Decimal('5.00'),
            preco_venda=Decimal('10.00'),
            estoque_minimo=Decimal('10.00'),
        )

    def test_01_curva_abc_giro_e_sugestao_compras(self):
        SaldoEstoque.objects.create(produto=self.prod_a, local=self.local, quantidade=Decimal('2.00'))
        SaldoEstoque.objects.create(produto=self.prod_b, local=self.local, quantidade=Decimal('20.00'))
        SaldoEstoque.objects.create(produto=self.prod_c, local=self.local, quantidade=Decimal('50.00'))

        mov = MovimentacaoEstoque.objects.create(
            pessoa=self.cliente,
            tipo_movimento='VE',
            local=self.local,
            data=timezone.localdate(),
        )
        # Produto A = R$ 6.000 (10 un) -> Classe A (~94% acumulado -> 1º item entra em A se <=80, ou testamos com 5 itens)
        # Vamos registrar A=600, B=300, C=100 -> Total 1000 => A=60% (Classe A), B=90% (Classe B), C=100% (Classe C)
        ItemMovimentacaoEstoque.objects.create(
            movimentacao=mov, produto=self.prod_a, local=self.local,
            quantidade=Decimal('-15.00'), vr_unitario_bruto=Decimal('40.00'), vr_unitario_liquido=Decimal('40.00'),
            vr_total_bruto=Decimal('-600.00'), vr_total_liquido=Decimal('-600.00'),
        )
        ItemMovimentacaoEstoque.objects.create(
            movimentacao=mov, produto=self.prod_b, local=self.local,
            quantidade=Decimal('-3.00'), vr_unitario_bruto=Decimal('100.00'), vr_unitario_liquido=Decimal('100.00'),
            vr_total_bruto=Decimal('-300.00'), vr_total_liquido=Decimal('-300.00'),
        )
        ItemMovimentacaoEstoque.objects.create(
            movimentacao=mov, produto=self.prod_c, local=self.local,
            quantidade=Decimal('-10.00'), vr_unitario_bruto=Decimal('10.00'), vr_unitario_liquido=Decimal('10.00'),
            vr_total_bruto=Decimal('-100.00'), vr_total_liquido=Decimal('-100.00'),
        )

        res = calcular_curva_abc_e_reposicao(dias_analise=30, dias_cobertura=30)
        mapa = {i['pk']: i for i in res['itens']}

        self.assertEqual(mapa[self.prod_a.pk_chave]['classe'], 'A')
        self.assertEqual(mapa[self.prod_b.pk_chave]['classe'], 'B')
        self.assertEqual(mapa[self.prod_c.pk_chave]['classe'], 'C')
        self.assertEqual(mapa[self.prod_a.pk_chave]['risco'], 'CRITICO')
        self.assertGreater(mapa[self.prod_a.pk_chave]['sugestao_compra'], Decimal('0'))

        # Views e exportação CSV
        resp_html = self.client.get(reverse('estoque:curva_abc'))
        self.assertEqual(resp_html.status_code, 200)
        self.assertIn('Kit Embreagem Premium', resp_html.content.decode('utf-8'))

        resp_csv = self.client.get(reverse('estoque:curva_abc_csv') + '?somente_sugestao=1')
        self.assertEqual(resp_csv.status_code, 200)
        self.assertIn('text/csv', resp_csv['Content-Type'])
        self.assertIn('Kit Embreagem Premium', resp_csv.content.decode('utf-8'))

    def test_02_inventario_contagem_bip_e_ajuste_automatico(self):
        SaldoEstoque.objects.create(produto=self.prod_a, local=self.local, quantidade=Decimal('10.00'))

        # Abre inventário
        resp_create = self.client.post(reverse('estoque:inventario_create'), data={
            'local_id': self.local.pk,
            'escopo': 'COM_SALDO',
            'observacao': 'Balanço Prateleira 1',
        })
        self.assertEqual(resp_create.status_code, 302)
        inv = InventarioEstoque.objects.first()
        self.assertIsNotNone(inv)
        self.assertEqual(inv.status, 'ABERTO')

        # Bipagem rápida (+1 e depois +11 -> total 12 contado vs 10 sistema => +2 de sobra)
        url_contar = reverse('estoque:inventario_contar_api', args=[inv.pk])
        r1 = self.client.post(
            url_contar,
            data=json.dumps({'termo': 'KIT-001', 'quantidade': 1, 'modo': 'somar'}),
            content_type='application/json',
        )
        self.assertEqual(r1.status_code, 200)
        self.assertEqual(r1.json()['item']['estoque_contado'], 1.0)

        r2 = self.client.post(
            url_contar,
            data=json.dumps({'termo': 'KIT-001', 'quantidade': 11, 'modo': 'somar'}),
            content_type='application/json',
        )
        self.assertEqual(r2.status_code, 200)
        self.assertEqual(r2.json()['item']['estoque_contado'], 12.0)
        self.assertEqual(r2.json()['item']['diferenca'], 2.0)

        # Concluir inventário e ajustar saldo automaticamente
        resp_conc = self.client.post(reverse('estoque:inventario_concluir', args=[inv.pk]))
        self.assertEqual(resp_conc.status_code, 302)

        inv.refresh_from_db()
        self.assertEqual(inv.status, 'CONCLUIDO')

        saldo = SaldoEstoque.objects.get(produto=self.prod_a, local=self.local)
        self.assertEqual(saldo.quantidade, Decimal('12.00'))
        self.assertTrue(MovimentacaoEstoque.objects.filter(tipo_movimento='AJ', nro_documento=inv.codigo).exists())
