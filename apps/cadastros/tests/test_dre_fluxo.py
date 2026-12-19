"""
Testes automatizados da DRE Gerencial Automática e Fluxo de Caixa Projetado (30/60/90d).
"""

from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from apps.cadastros.models import (
    AgenciaBancaria,
    Banco,
    ContaBancaria,
    DespesaFixa,
    Divisao,
    Empresa,
    ItemMovimentacaoEstoque,
    Marca,
    MovimentacaoEstoque,
    NCM,
    Pessoa,
    PlanoContas,
    Produto,
    TituloFinanceiro,
    Unidade,
)
from apps.cadastros.services.dre_fluxo import (
    calcular_dre_gerencial,
    calcular_fluxo_caixa_projetado,
)

User = get_user_model()


class DREFuxoProjetadoTest(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='dre_tester', password='123', is_staff=True)
        self.client.force_login(self.user)

        self.pessoa_emp = Pessoa.objects.create(nome='EMPRESA DRE LTDA', tipo_pessoa='J', cpf_cnpj='05297851000161')
        self.empresa = Empresa.objects.create(
            pessoa=self.pessoa_emp,
            nome_fantasia='Empresa DRE',
            percentual_imposto_venda_padrao=Decimal('10.00'),
        )
        self.cliente = Pessoa.objects.create(nome='CLIENTE DRE', tipo_pessoa='F', cliente=True)
        self.fornecedor = Pessoa.objects.create(nome='FORNECEDOR DRE', tipo_pessoa='J', fornecedor=True)

        self.banco = Banco.objects.create(codigo_banco=77, nome='Banco Inter')
        self.agencia = AgenciaBancaria.objects.create(banco=self.banco, agencia=1)
        self.conta = ContaBancaria.objects.create(
            agencia=self.agencia, conta=99999, nome_conta='Inter Principal',
            saldo_inicial=Decimal('2000.00'), saldo_atual=Decimal('2000.00'),
        )

        self.un = Unidade.objects.create(nome='Unidade', simbolo='UN')
        self.div = Divisao.objects.create(codigo='1', nome='Geral')
        self.marca = Marca.objects.create(nome='Padrao')
        self.ncm = NCM.objects.create(ncm='87088000', nome='Peca', descricao='Peca')
        self.produto = Produto.objects.create(
            nome='Filtro Premium', divisao=self.div, marca=self.marca, ncm=self.ncm, unidade_venda=self.un,
            custo_referencia=Decimal('40.00'), custo_impostos_compra=Decimal('5.00'), custo_frete=Decimal('5.00'),
            preco_venda=Decimal('100.00'),
        )
        self.plano_aluguel = PlanoContas.objects.create(codigo='2.1.01', nome='Aluguel e Ocupação', tipo_conta='D')

    def test_01_dre_gerencial_receita_cmv_despesas_e_lucro(self):
        hoje = date.today()
        # Venda de 10 unidades a R$ 100 = R$ 1.000,00 (CMV real = 10 * 50 = R$ 500,00)
        mov = MovimentacaoEstoque.objects.create(
            pessoa=self.cliente,
            tipo_movimento='VE',
            vr_total_bruto=Decimal('1000.00'),
            vr_desconto=Decimal('0.00'),
            vr_acrescimo=Decimal('0.00'),
            vr_total_liquido=Decimal('1000.00'),
        )
        ItemMovimentacaoEstoque.objects.create(
            movimentacao=mov, produto=self.produto, quantidade=Decimal('10.00'),
            vr_unitario_bruto=Decimal('100.00'), vr_unitario_liquido=Decimal('100.00'),
            vr_total_bruto=Decimal('1000.00'), vr_total_liquido=Decimal('1000.00'),
        )

        # Despesa operacional lançada no mês (Aluguel R$ 200,00)
        TituloFinanceiro.objects.create(
            tipo='P', pessoa=self.fornecedor, data_emissao=hoje, data_vencimento=hoje,
            numero_documento='ALUG-01', valor_documento=Decimal('200.00'), valor_saldo=Decimal('200.00'),
            plano_contas=self.plano_aluguel, situacao='ABERTO',
        )

        dre = calcular_dre_gerencial(hoje.replace(day=1), hoje)
        self.assertEqual(dre['receita_bruta_total'], Decimal('1000.00'))
        # Imposto estimado 10% = 100.00 -> Receita Líquida = 900.00
        self.assertEqual(dre['impostos_faturamento'], Decimal('100.00'))
        self.assertEqual(dre['receita_liquida'], Decimal('900.00'))
        # CMV real = 10 * (40 + 5 + 5) = 500.00 -> Lucro Bruto = 400.00
        self.assertEqual(dre['cmv_total'], Decimal('500.00'))
        self.assertEqual(dre['lucro_bruto'], Decimal('400.00'))
        # Despesa Operacional = 200.00 -> Lucro Líquido = 200.00
        self.assertEqual(dre['despesas_operacionais'], Decimal('200.00'))
        self.assertEqual(dre['lucro_liquido'], Decimal('200.00'))

    def test_02_fluxo_caixa_projetado_e_alerta_negativo(self):
        hoje = date.today()
        # Receber R$ 500 daqui a 5 dias
        TituloFinanceiro.objects.create(
            tipo='R', pessoa=self.cliente, data_emissao=hoje, data_vencimento=hoje + timedelta(days=5),
            numero_documento='REC-1', valor_documento=Decimal('500.00'), valor_saldo=Decimal('500.00'), situacao='ABERTO',
        )
        # Pagar R$ 3.000 daqui a 10 dias -> Saldo (2000 + 500 - 3000 = -500) deve disparar alerta negativo
        TituloFinanceiro.objects.create(
            tipo='P', pessoa=self.fornecedor, data_emissao=hoje, data_vencimento=hoje + timedelta(days=10),
            numero_documento='PAG-1', valor_documento=Decimal('3000.00'), valor_saldo=Decimal('3000.00'), situacao='ABERTO',
        )
        # Despesa fixa futura não lançada
        DespesaFixa.objects.create(
            descricao='Energia', valor_mensal=Decimal('100.00'),
            dia_vencimento=min(28, (hoje + timedelta(days=12)).day), ativo=True,
        )

        fluxo = calcular_fluxo_caixa_projetado(horizonte_dias=30, hoje=hoje)
        self.assertEqual(fluxo['saldo_atual_bancos'], Decimal('2000.00'))
        self.assertEqual(fluxo['total_entradas_previstas'], Decimal('500.00'))
        self.assertGreaterEqual(fluxo['total_saidas_previstas'], Decimal('3000.00'))
        self.assertIsNotNone(fluxo['primeiro_dia_negativo'])
        self.assertEqual(fluxo['primeiro_dia_negativo']['data'], hoje + timedelta(days=10))

    def test_03_views_dre_fluxo_e_csv(self):
        resp_dre = self.client.get(reverse('cadastros:dre_fluxo'))
        self.assertEqual(resp_dre.status_code, 200)
        self.assertContains(resp_dre, 'DRE Gerencial')

        resp_fluxo = self.client.get(reverse('cadastros:dre_fluxo') + '?aba=fluxo&horizonte=60')
        self.assertEqual(resp_fluxo.status_code, 200)
        self.assertContains(resp_fluxo, 'Fluxo de Caixa')

        resp_csv = self.client.get(reverse('cadastros:dre_exportar_csv'))
        self.assertEqual(resp_csv.status_code, 200)
        self.assertIn('text/csv', resp_csv['Content-Type'])
