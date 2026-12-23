"""
Testes automatizados do Módulo de Etiquetas:
- Modelos configuráveis em milímetros (padrões + personalizado)
- Impressão avulsa (com e sem grade tamanho/cor) com código de barras Code128
- Impressão a partir de Nota de Compra (quantidades exatas vs Modo Gôndola = 1 por item)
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
    ModeloEtiqueta,
    MovimentacaoEstoque,
    NCM,
    Pessoa,
    Produto,
    Unidade,
)

User = get_user_model()


class ModuloEtiquetasTest(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='etiq_tester', password='123', is_superuser=True, is_staff=True
        )
        self.client.force_login(self.user)

        self.un = Unidade.objects.create(nome='Unidade', simbolo='UN')
        self.div = Divisao.objects.create(codigo='1', nome='Geral')
        self.marca = Marca.objects.create(nome='Padrao')
        self.ncm = NCM.objects.create(ncm='61091000', nome='Item', descricao='Item')
        self.local = LocalEstoque.objects.create(local='Matriz', ativo=True)
        self.fornecedor = Pessoa.objects.create(nome='Fornecedor Roupas', tipo_pessoa='J', fornecedor=True)

        self.prod_com_grade = Produto.objects.create(
            nome='Camiseta Basica Algodao',
            divisao=self.div,
            marca=self.marca,
            ncm=self.ncm,
            unidade_venda=self.un,
            preco_venda=Decimal('79.90'),
            tamanho='M',
            cor='Preto',
        )
        self.prod_sem_grade = Produto.objects.create(
            nome='Filtro de Ar Motor',
            divisao=self.div,
            marca=self.marca,
            ncm=self.ncm,
            unidade_venda=self.un,
            preco_venda=Decimal('45.00'),
            tamanho=None,
            cor=None,
        )

    def test_01_tela_modelos_padrao_e_personalizado(self):
        resp = self.client.get(reverse('cadastros:etiquetas_index'))
        self.assertEqual(resp.status_code, 200)
        self.assertGreaterEqual(ModeloEtiqueta.objects.count(), 4)

        resp_save = self.client.post(reverse('cadastros:etiquetas_modelo_salvar'), data={
            'nome': 'Etiqueta Personalizada 40x25',
            'tipo': 'PRODUTO',
            'largura_pagina_mm': '84',
            'altura_pagina_mm': '28',
            'colunas': '2',
            'linhas_por_pagina': '1',
            'largura_etiqueta_mm': '40',
            'altura_etiqueta_mm': '25',
            'margem_esquerda_mm': '1',
            'margem_topo_mm': '1.5',
            'espaco_horizontal_mm': '2',
            'espaco_vertical_mm': '3',
            'exibir_preco': 'on',
            'exibir_codigo_barras': 'on',
            'exibir_grade': 'on',
        })
        self.assertEqual(resp_save.status_code, 302)
        self.assertTrue(ModeloEtiqueta.objects.filter(nome='Etiqueta Personalizada 40x25').exists())

    def test_02_imprimir_avulsa_e_gondola_por_nota_de_compra(self):
        # Cria nota de compra com 5 unidades de um item e 3 de outro
        mov = MovimentacaoEstoque.objects.create(
            pessoa=self.fornecedor,
            tipo_movimento='CO',
            local=self.local,
            data=timezone.localdate(),
            nro_documento='NF-7788',
        )
        ItemMovimentacaoEstoque.objects.create(
            movimentacao=mov, produto=self.prod_com_grade, local=self.local,
            quantidade=Decimal('5.00'), vr_unitario_bruto=Decimal('30.00'), vr_unitario_liquido=Decimal('30.00'),
        )
        ItemMovimentacaoEstoque.objects.create(
            movimentacao=mov, produto=self.prod_sem_grade, local=self.local,
            quantidade=Decimal('3.00'), vr_unitario_bruto=Decimal('20.00'), vr_unitario_liquido=Decimal('20.00'),
        )

        # API de busca de notas por número/fornecedor
        r_busca = self.client.get(reverse('cadastros:etiquetas_api_buscar_notas') + '?q=7788')
        self.assertEqual(r_busca.status_code, 200)
        self.assertEqual(len(r_busca.json()['notas']), 1)

        # API da nota retorna quantidades exatas (5 e 3)
        r_api = self.client.get(reverse('cadastros:etiquetas_api_nota', args=[mov.pk_chave]))
        self.assertEqual(r_api.status_code, 200)
        itens_api = r_api.json()['itens']
        self.assertEqual(len(itens_api), 2)
        self.assertEqual(itens_api[0]['quantidade'], 5)
        self.assertEqual(itens_api[1]['quantidade'], 3)

        # PDF Produto (com grade + sem grade)
        r_pdf = self.client.post(reverse('cadastros:etiquetas_imprimir_pdf'), data={
            'modo_gondola': '0',
            'itens_json': json.dumps(itens_api),
        })
        self.assertEqual(r_pdf.status_code, 200)
        self.assertEqual(r_pdf['Content-Type'], 'application/pdf')
        self.assertTrue(r_pdf.content.startswith(b'%PDF'))

        # PDF Modo Gôndola (1 etiqueta por item da nota)
        r_gond = self.client.post(reverse('cadastros:etiquetas_imprimir_pdf'), data={
            'modo_gondola': '1',
            'itens_json': json.dumps(itens_api),
        })
        self.assertEqual(r_gond.status_code, 200)
        self.assertEqual(r_gond['Content-Type'], 'application/pdf')
        self.assertTrue(r_gond.content.startswith(b'%PDF'))
