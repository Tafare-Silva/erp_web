"""
Testes automatizados de Despesas Fixas (Financeiro), Custo Real de Produto,
Ponto de Equilíbrio, Lucratividade Líquida e captura automática na Entrada de Compra.
"""

from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from apps.cadastros.models import (
    DespesaFixa,
    Divisao,
    Empresa,
    Marca,
    NCM,
    Pessoa,
    Produto,
    TituloFinanceiro,
    Unidade,
)

User = get_user_model()


class CustoRealDespesasFixasTest(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='gestor_erp', password='123', is_staff=True)
        self.client.force_login(self.user)

        self.pessoa_emp = Pessoa.objects.create(
            nome='LOJA TESTE LTDA',
            tipo_pessoa='J',
            cpf_cnpj='05297851000161',
        )
        self.empresa = Empresa.objects.create(
            pessoa=self.pessoa_emp,
            nome_fantasia='Loja Teste',
            faturamento_medio_mensal=Decimal('50000.00'),
            percentual_imposto_venda_padrao=Decimal('6.00'),
            percentual_taxa_cartao_padrao=Decimal('2.00'),
        )

        self.un = Unidade.objects.create(nome='Unidade', simbolo='UN')
        self.div = Divisao.objects.create(codigo='1', nome='Geral')
        self.marca = Marca.objects.create(nome='Padrao')
        self.ncm = NCM.objects.create(ncm='87088000', nome='Peca', descricao='Peca automotiva')

        # Exemplo real do usuário: produto NF R$ 100 + ST R$ 18 + Frete R$ 7 = Custo Real R$ 125
        self.produto = Produto.objects.create(
            nome='Amortecedor Dianteiro',
            divisao=self.div,
            marca=self.marca,
            ncm=self.ncm,
            unidade_venda=self.un,
            custo_referencia=Decimal('100.0000'),
            custo_impostos_compra=Decimal('18.0000'),
            custo_frete=Decimal('7.0000'),
            custo_outras_despesas=Decimal('0.0000'),
            preco_venda=Decimal('220.0000'),
        )

    def test_01_despesas_fixas_calculo_percentual_e_contas_a_pagar(self):
        # Cadastra Aluguel (3000) + Folha/Energia (7000) = R$ 10.000 / R$ 50.000 = 20,00% Desp. Operacional
        d1 = DespesaFixa.objects.create(
            descricao='Aluguel da Loja', categoria='ALUGUEL',
            valor_mensal=Decimal('3000.00'), dia_vencimento=5, ativo=True,
        )
        d2 = DespesaFixa.objects.create(
            descricao='Folha e Energia', categoria='PESSOAL',
            valor_mensal=Decimal('7000.00'), dia_vencimento=10, ativo=True,
        )

        params = self.empresa.obter_parametros_custo_operacional()
        self.assertEqual(params['total_despesas_fixas'], Decimal('10000.00'))
        self.assertEqual(params['percentual_despesa_operacional'], Decimal('20.00'))
        self.assertEqual(params['origem_despesa_operacional'], 'CALCULADO_DESPESAS_FIXAS')

        # Lançar em lote no Contas a Pagar para 2026-12 (sem duplicar ao rodar 2x)
        resp = self.client.post(reverse('cadastros:despesas_fixas_lancar_mes'), {'competencia': '2026-12'})
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(TituloFinanceiro.objects.filter(tipo='P', numero_documento__startswith='DF-').count(), 2)

        # Segunda chamada não pode duplicar
        self.client.post(reverse('cadastros:despesas_fixas_lancar_mes'), {'competencia': '2026-12'})
        self.assertEqual(TituloFinanceiro.objects.filter(tipo='P', numero_documento__startswith='DF-').count(), 2)

        d1.refresh_from_db()
        d2.refresh_from_db()
        self.assertEqual(d1.ultimo_mes_lancado, '2026-12')
        self.assertEqual(d2.ultimo_mes_lancado, '2026-12')

    def test_02_precificacao_custo_real_ponto_equilibrio_e_lucro_liquido(self):
        DespesaFixa.objects.create(
            descricao='Despesas Operacionais Totais',
            valor_mensal=Decimal('10000.00'),  # 20% sobre 50.000
            dia_vencimento=10,
            ativo=True,
        )
        calc = self.produto.calcular_precificacao(self.empresa)

        # Custo Real = 100 + 18 + 7 = 125.00
        self.assertEqual(calc['custo_nf'], Decimal('100.00'))
        self.assertEqual(calc['custo_real'], Decimal('125.00'))
        # Encargos = 20% (Op) + 6% (Imp) + 2% (Taxa) = 28% -> Divisor = 0.72
        # Ponto de Equilíbrio = 125 / 0.72 = 173.61
        self.assertEqual(calc['perc_encargos_total'], Decimal('28.00'))
        self.assertEqual(calc['ponto_equilibrio'], Decimal('173.61'))
        # Lucro Bruto = 220 - 100 = 120.00
        self.assertEqual(calc['lucro_bruto_valor'], Decimal('120.00'))
        # Custos sobre venda 220: Op=44.00, Imp=13.20, Taxa=4.40 -> Custo Total = 125 + 61.60 = 186.60
        # Lucro Líquido = 220 - 186.60 = 33.40 (15.18%)
        self.assertEqual(calc['lucro_liquido_valor'], Decimal('33.40'))
        self.assertEqual(calc['lucro_liquido_perc'], Decimal('15.18'))

    def test_03_views_despesas_fixas_e_form_produto_com_botao(self):
        resp_df = self.client.get(reverse('cadastros:despesas_fixas'))
        self.assertEqual(resp_df.status_code, 200)
        self.assertContains(resp_df, 'Despesas Fixas')

        # Criar despesa fixa já lançando no Contas a Pagar
        resp_save = self.client.post(reverse('cadastros:despesa_fixa_salvar'), {
            'descricao': 'Internet Fibra',
            'categoria': 'SISTEMA_INTERNET',
            'valor_mensal': '150.00',
            'dia_vencimento': '15',
            'ativo': 'on',
            'lancar_mes_atual': '1',
        })
        self.assertEqual(resp_save.status_code, 302)
        self.assertTrue(DespesaFixa.objects.filter(descricao='Internet Fibra').exists())
        self.assertTrue(TituloFinanceiro.objects.filter(tipo='P', historico__icontains='Internet Fibra').exists())

        # Tela de edição de produto exibe o botão e o modal de Custo Real
        resp_prod = self.client.get(reverse('cadastros:produto_update', args=[self.produto.pk_chave]))
        self.assertEqual(resp_prod.status_code, 200)
        self.assertContains(resp_prod, 'Análise de Custo Real, Ponto de Equilíbrio e Lucratividade Líquida')
        self.assertContains(resp_prod, 'Aplicar p/ todos os produtos')

        # API de padrão global aplica % em todos os produtos
        import json
        resp_api = self.client.post(
            reverse('cadastros:api_despesas_fixas_parametros'),
            data=json.dumps({
                'percentual_despesa_operacional': 22.5,
                'percentual_imposto_venda': 6.0,
                'percentual_taxa_cartao': 2.5,
                'forcar_manual': True,
                'aplicar_todos_produtos': True,
            }),
            content_type='application/json',
        )
        self.assertEqual(resp_api.status_code, 200)
        self.empresa.refresh_from_db()
        params = self.empresa.obter_parametros_custo_operacional()
        self.assertEqual(params['percentual_despesa_operacional'], Decimal('22.50'))
