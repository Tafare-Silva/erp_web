"""
Testes automatizados do módulo de Ordens de Serviço (refatorado):
- Abertura unificada (Veículo/Equipamento + Peças da tabela Produto + Serviços livres)
- Alteração direta de status
- API de histórico por placa / nº série
- Faturamento em 1 clique (baixa de estoque + MovimentacaoEstoque VE + Contas a Receber)
- Renderização das telas (os_list, os_form, os_detail com WhatsApp, os_print)
"""

import json
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from apps.cadastros.models import (
    Divisao,
    LocalEstoque,
    Marca,
    NCM,
    Pessoa,
    Produto,
    SaldoEstoque,
    TipoPagamento,
    TituloFinanceiro,
    Unidade,
)
from apps.servicos.models import OrdemServico
from apps.servicos.services.faturamento import faturar_os


class OrdemServicoUnificadaTest(TestCase):

    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_user(username='tecnico_teste', password='123')
        cls.un = Unidade.objects.create(nome='Unidade', simbolo='UN')
        cls.div = Divisao.objects.create(codigo='1', nome='Peças')
        cls.marca = Marca.objects.create(nome='Bosch')
        cls.ncm = NCM.objects.create(ncm='87088000', nome='Peça', descricao='Peça automotiva')
        cls.local = LocalEstoque.objects.create(local='OFICINA', descricao='Oficina')
        cls.tp_pix = TipoPagamento.objects.create(tipo_pagamento='PIX', nome='PIX', forma_pagamento_nfe=17, ativo=True)

        cls.cliente = Pessoa.objects.create(
            nome='CARLOS MENDES',
            cpf_cnpj='12345678901',
            celular_principal='41999998888',
            cliente=True,
        )
        cls.peca = Produto.objects.create(
            nome='Filtro de Óleo Motor',
            divisao=cls.div,
            marca=cls.marca,
            ncm=cls.ncm,
            unidade_venda=cls.un,
            preco_venda=Decimal('60.00'),
            local_padrao=cls.local,
            controla_estoque=True,
        )

    def setUp(self):
        self.client.force_login(self.user)
        SaldoEstoque.objects.update_or_create(
            produto=self.peca,
            local=self.local,
            defaults={'quantidade': Decimal('10.0000')},
        )

    def test_fluxo_completo_os_unificada_historico_whatsapp_e_faturamento(self):
        itens_payload = [
            {
                'tipo': 'PECA',
                'produto_id': self.peca.pk_chave,
                'descricao': self.peca.nome,
                'quantidade': 2,
                'vr_unitario': 60.0,
                'vr_desconto': 0,
            },
            {
                'tipo': 'SERVICO',
                'produto_id': None,
                'descricao': 'Troca de óleo e revisão geral',
                'quantidade': 1,
                'vr_unitario': 150.0,
                'vr_desconto': 0,
            },
        ]

        # 1. Abertura unificada na tela única
        resp = self.client.post(reverse('servicos:os_create'), {
            'pessoa': self.cliente.chave,
            'situacao': 'ABERTA',
            'equipamento_tipo': 'VEICULO',
            'placa': 'abc1d23',
            'marca': 'Fiat',
            'modelo': 'Uno 1.0',
            'ano_veiculo': '2021',
            'km_entrada': '82500',
            'defeito_relatado': 'Barulho no motor e troca de óleo',
            'desconto_total': '20.00',
            'itens_json': json.dumps(itens_payload),
        })
        self.assertEqual(resp.status_code, 302)
        ordem = OrdemServico.objects.first()
        self.assertIsNotNone(ordem)
        self.assertEqual(ordem.placa, 'ABC1D23')
        self.assertEqual(ordem.itens.count(), 2)
        self.assertEqual(ordem.total_pecas, Decimal('120.00'))
        self.assertEqual(ordem.total_servicos, Decimal('150.00'))
        self.assertEqual(ordem.total_cliente, Decimal('250.00'))  # 120 + 150 - 20

        # 2. Mudança direta de status
        resp_st = self.client.post(reverse('servicos:os_mudar_status', args=[ordem.pk_chave]), {
            'situacao': 'EM_REPARO',
        })
        self.assertEqual(resp_st.status_code, 302)
        ordem.refresh_from_db()
        self.assertEqual(ordem.situacao, 'EM_REPARO')

        # 3. API de histórico por placa
        resp_hist = self.client.get(reverse('servicos:api_historico_objeto'), {'placa': 'ABC1D23'})
        self.assertEqual(resp_hist.status_code, 200)
        hist_data = resp_hist.json()['results']
        self.assertEqual(len(hist_data), 1)
        self.assertEqual(hist_data[0]['numero'], ordem.numero)

        # 4. Detalhe da OS com link do WhatsApp e listagem
        resp_det = self.client.get(reverse('servicos:os_detail', args=[ordem.pk_chave]))
        self.assertEqual(resp_det.status_code, 200)
        self.assertContains(resp_det, 'https://wa.me/5541999998888')
        resp_list = self.client.get(reverse('servicos:os_list'))
        self.assertEqual(resp_list.status_code, 200)
        self.assertContains(resp_list, 'ABC1D23')

        # 4b. Impressão da OS com peças, serviços, subtotais separados e total geral
        resp_print = self.client.get(reverse('servicos:os_print', args=[ordem.pk_chave, 'os']))
        self.assertEqual(resp_print.status_code, 200)
        self.assertContains(resp_print, 'Produtos / Peças')
        self.assertContains(resp_print, 'Serviços / Mão de Obra')
        self.assertContains(resp_print, 'Total de Peças (Produtos):')
        self.assertContains(resp_print, 'Total de Serviços (Mão de Obra):')
        self.assertContains(resp_print, 'TOTAL GERAL:')

        # 5. Faturamento em 1 clique (baixa estoque + Venda + Contas a Receber)
        res = faturar_os(
            ordem,
            usuario=self.user,
            forma_pagamento_id=self.tp_pix.pk_tipo_pagamento,
            parcelas=2,
            ja_pago=False,
        )
        ordem.refresh_from_db()
        self.assertTrue(ordem.esta_faturada)
        self.assertEqual(ordem.situacao, 'CONCLUIDA')
        self.assertTrue(res['tem_pecas'])

        # Estoque baixou de 10 para 8 (2 filtros)
        saldo = SaldoEstoque.objects.get(produto=self.peca, local=self.local)
        self.assertEqual(saldo.quantidade, Decimal('8.0000'))

        # 2 títulos no Contas a Receber somando R$ 250,00
        titulos = TituloFinanceiro.objects.filter(movimentacao_estoque=res['movimentacao'], tipo='R')
        self.assertEqual(titulos.count(), 2)
        self.assertEqual(sum(t.valor_documento for t in titulos), Decimal('250.00'))

        # Bloqueia faturamento duplicado
        with self.assertRaises(ValueError):
            faturar_os(ordem, usuario=self.user)

    def test_pedido_venda_detalhado_confirmacao_e_impressao_a4(self):
        from apps.servicos.models import PedidoVenda

        itens = [{
            'produto_id': self.peca.pk_chave,
            'quantidade': 3,
            'vr_unitario': 60.0,
            'vr_desconto': 10.0,
        }]
        resp = self.client.post(reverse('servicos:pedido_create'), {
            'pessoa': self.cliente.chave,
            'condicao_pagamento': 'AP',
            'forma_pagamento': self.tp_pix.pk_tipo_pagamento,
            'parcelas': 2,
            'intervalo_dias': 30,
            'frete': '25.00',
            'modalidade_frete': '0',
            'desconto_total': '5.00',
            'observacoes': 'Entregar no período da manhã',
            'itens_json': json.dumps(itens),
        })
        self.assertEqual(resp.status_code, 302)
        pedido = PedidoVenda.objects.first()
        self.assertIsNotNone(pedido)
        self.assertEqual(pedido.situacao, 'RASCUNHO')
        self.assertEqual(pedido.parcelas, 2)
        self.assertEqual(pedido.frete, Decimal('25.00'))
        # 3*60 - 10 (item) - 5 (geral) + 25 (frete) = 190.00
        self.assertEqual(pedido.total, Decimal('190.00'))

        # Impressão A4 e listagem
        resp_print = self.client.get(reverse('servicos:pedido_print', args=[pedido.pk_chave]))
        self.assertEqual(resp_print.status_code, 200)
        self.assertContains(resp_print, 'PEDIDO DE VENDA')
        self.assertContains(resp_print, 'TOTAL DO PEDIDO:')
        self.assertContains(resp_print, 'Entregar no período da manhã')

        resp_list = self.client.get(reverse('servicos:pedido_list'), {'q': 'CARLOS'})
        self.assertEqual(resp_list.status_code, 200)
        self.assertContains(resp_list, pedido.numero_formatado)

        # Confirmar pedido -> baixa 3 unidades (10 -> 7) e cria 2 títulos a receber somando 190.00
        resp_conf = self.client.post(reverse('servicos:pedido_confirmar', args=[pedido.pk_chave]))
        self.assertEqual(resp_conf.status_code, 302)
        pedido.refresh_from_db()
        self.assertEqual(pedido.situacao, 'CONFIRMADO')

        saldo = SaldoEstoque.objects.get(produto=self.peca, local=self.local)
        self.assertEqual(saldo.quantidade, Decimal('7.0000'))

        titulos = TituloFinanceiro.objects.filter(movimentacao_estoque=pedido.movimentacao, tipo='R')
        self.assertEqual(titulos.count(), 2)
        self.assertEqual(sum(t.valor_documento for t in titulos), Decimal('190.00'))

    def test_cadastro_rapido_cliente_e_produto_e_teclado_nas_telas(self):
        # 1. API de cadastro rápido de cliente
        resp_cli = self.client.post(
            reverse('servicos:api_cliente_criar'),
            data=json.dumps({
                'nome': 'MARIA OLIVEIRA',
                'cpf_cnpj': '98765432100',
                'celular': '43998887766',
                'email': 'maria@teste.com',
            }),
            content_type='application/json',
        )
        self.assertEqual(resp_cli.status_code, 200)
        data_cli = resp_cli.json()
        self.assertTrue(data_cli['sucesso'])
        self.assertEqual(data_cli['cliente']['nome'], 'MARIA OLIVEIRA')
        self.assertTrue(Pessoa.objects.filter(chave=data_cli['cliente']['id'], cliente=True).exists())

        # 2. API de cadastro rápido de produto
        resp_prod = self.client.post(
            reverse('servicos:api_produto_criar'),
            data=json.dumps({
                'nome': 'Pastilha de Freio Dianteira',
                'preco_venda': '145.50',
                'custo_referencia': '80.00',
                'estoque_inicial': '5',
                'unidade': 'UN',
            }),
            content_type='application/json',
        )
        self.assertEqual(resp_prod.status_code, 200)
        data_prod = resp_prod.json()
        self.assertTrue(data_prod['sucesso'])
        self.assertEqual(data_prod['produto']['nome'], 'Pastilha de Freio Dianteira')
        self.assertEqual(Decimal(data_prod['produto']['preco']), Decimal('145.5000'))
        self.assertEqual(data_prod['produto']['estoque'], 5.0)

        # 3. Formulários de OS, Pedido e Orçamento renderizam navegação por teclado + botões + Novo
        for url_name in ('servicos:os_create', 'servicos:pedido_create', 'servicos:orcamento_create'):
            resp = self.client.get(reverse(url_name))
            self.assertEqual(resp.status_code, 200)
            self.assertContains(resp, '+ Novo Cliente')
            self.assertContains(resp, 'keydown.arrow-down')
            self.assertContains(resp, 'erpQuickModalsApp')
