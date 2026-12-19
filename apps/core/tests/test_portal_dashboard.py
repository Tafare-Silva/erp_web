"""
Testes automatizados do Portal Público do Cliente (OS, Orçamento 1-clique,
2ª via de Boleto/NF) e do Dashboard Executivo Completo.
"""

from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.cadastros.models import (
    AgenciaBancaria,
    Banco,
    BoletoBancario,
    ContaBancaria,
    Divisao,
    Empresa,
    LocalEstoque,
    Marca,
    MovimentacaoEstoque,
    NCM,
    Pessoa,
    Produto,
    TituloFinanceiro,
    Unidade,
)
from apps.core.models import LogAuditoria
from apps.core.views_portal import gerar_token_portal
from apps.fiscal.models import NFSe
from apps.servicos.models import ItemOrcamento, ItemOrdemServico, Orcamento, OrdemServico

User = get_user_model()


class PortalEDashboardExecutivoTest(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user(
            username='admin_portal', password='123', is_superuser=True, is_staff=True
        )
        self.pessoa_emp = Pessoa.objects.create(
            nome='OFICINA MODELO LTDA',
            tipo_pessoa='J',
            cpf_cnpj='05297851000161',
        )
        self.empresa = Empresa.objects.create(
            pessoa=self.pessoa_emp,
            nome_fantasia='Oficina Modelo',
        )
        self.cliente = Pessoa.objects.create(
            nome='João da Silva',
            tipo_pessoa='F',
            cpf_cnpj='11122233344',
            cliente=True,
            celular_principal='43999998888',
        )
        self.un = Unidade.objects.create(nome='Unidade', simbolo='UN')
        self.div = Divisao.objects.create(codigo='1', nome='Geral')
        self.marca = Marca.objects.create(nome='Padrao')
        self.ncm = NCM.objects.create(ncm='87088000', nome='Peca', descricao='Peca')
        self.local = LocalEstoque.objects.create(local='Matriz')
        self.produto = Produto.objects.create(
            nome='Pastilha de Freio',
            divisao=self.div,
            marca=self.marca,
            ncm=self.ncm,
            unidade_venda=self.un,
            preco_venda=Decimal('180.00'),
            estoque_minimo=Decimal('5.00'),
        )

    def test_01_portal_os_publico_sem_login_e_aprovacao(self):
        ordem = OrdemServico.objects.create(
            numero='OS-9001',
            pessoa=self.cliente,
            defeito_relatado='Barulho no freio dianteiro',
            situacao='AGUARDANDO_APROVACAO',
        )
        ItemOrdemServico.objects.create(
            ordem_servico=ordem,
            tipo='PECA',
            produto=self.produto,
            descricao=self.produto.nome,
            quantidade=Decimal('1.00'),
            vr_unitario=Decimal('180.00'),
        )

        # Sem login
        self.client.logout()
        token = gerar_token_portal('os', ordem.pk_chave)
        url = reverse('core:portal_os', args=[token])

        resp = self.client.get(url)
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode('utf-8')
        self.assertIn('OS-9001', html)
        self.assertIn('Pastilha de Freio', html)

        # Aprovação em 1 clique pelo cliente
        resp_post = self.client.post(url, data={
            'acao': 'aprovar',
            'observacao_cliente': 'Pode trocar hoje',
        })
        self.assertEqual(resp_post.status_code, 200)
        ordem.refresh_from_db()
        self.assertEqual(ordem.situacao, 'APROVADA')
        self.assertTrue(ordem.eventos.filter(situacao_nova='APROVADA').exists())

        # Token adulterado retorna 404
        resp_404 = self.client.get(reverse('core:portal_os', args=['token-invalido-123']))
        self.assertEqual(resp_404.status_code, 404)

    def test_02_portal_orcamento_publico_aprovacao_1_clique(self):
        orc = Orcamento.objects.create(
            numero='ORC-5001',
            pessoa=self.cliente,
            situacao='ENVIADO',
        )
        ItemOrcamento.objects.create(
            orcamento=orc,
            produto=self.produto,
            descricao=self.produto.nome,
            quantidade=Decimal('2.00'),
            vr_unitario=Decimal('180.00'),
        )

        self.client.logout()
        token = gerar_token_portal('orcamento', orc.pk_chave)
        url = reverse('core:portal_orcamento', args=[token])

        resp = self.client.get(url)
        self.assertEqual(resp.status_code, 200)
        self.assertIn('ORC-5001', resp.content.decode('utf-8'))

        resp_post = self.client.post(url, data={'acao': 'aprovar'})
        self.assertEqual(resp_post.status_code, 200)
        orc.refresh_from_db()
        self.assertEqual(orc.situacao, 'APROVADO')
        self.assertIsNotNone(orc.aprovado_em)
        self.assertTrue(
            LogAuditoria.objects.filter(modelo='Orcamento', objeto_id=str(orc.pk_chave)).exists()
        )

    def test_03_portal_os_com_2_via_boleto_e_nfse(self):
        mov = MovimentacaoEstoque.objects.create(
            pessoa=self.cliente,
            tipo_movimento='VE',
            local=self.local,
            vr_total_liquido=Decimal('180.00'),
        )
        ordem = OrdemServico.objects.create(
            numero='OS-9002',
            pessoa=self.cliente,
            defeito_relatado='Revisão geral',
            situacao='CONCLUIDA',
            movimentacao_faturamento=mov,
        )
        banco = Banco.objects.create(codigo_banco=1, nome='Banco do Brasil')
        ag = AgenciaBancaria.objects.create(banco=banco, agencia=1234, nome_agencia='Centro')
        conta = ContaBancaria.objects.create(
            agencia=ag, nome_conta='Conta Principal', conta=56789, digito='1',
            saldo_inicial=Decimal('1500.00'), saldo_atual=Decimal('1500.00'),
        )
        titulo = TituloFinanceiro.objects.create(
            tipo='R',
            pessoa=self.cliente,
            movimentacao_estoque=mov,
            numero_documento='OS-9002',
            data_emissao=timezone.localdate(),
            data_vencimento=timezone.localdate(),
            valor_documento=Decimal('180.00'),
            valor_saldo=Decimal('180.00'),
        )
        boleto = BoletoBancario.objects.create(
            titulo_financeiro=titulo,
            conta_bancaria=conta,
            pagador=self.cliente,
            nosso_numero='00001234',
            seu_numero='OS-9002',
            data_vencimento=timezone.localdate(),
            valor_nominal=Decimal('180.00'),
            linha_digitavel='00190.00009 01234.567890 00000.000017 1 99990000018000',
            status='REGISTRADO',
        )
        NFSe.objects.create(
            empresa=self.empresa,
            tomador=self.cliente,
            ordem_servico=ordem,
            serie_dps='1',
            numero_dps=101,
            id_dps='DPS410110120529785100016100001000000000000101',
            numero_nfse='20260000101',
            data_competencia=timezone.localdate(),
            discriminacao='Serviço de revisão',
            valor_servicos=Decimal('180.00'),
            valor_liquido=Decimal('180.00'),
            status='AUTORIZADO',
        )

        self.client.logout()
        url_os = reverse('core:portal_os', args=[gerar_token_portal('os', ordem.pk_chave)])
        resp = self.client.get(url_os)
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode('utf-8')
        self.assertIn('2ª Via Boleto PDF', html)
        self.assertIn('DANFSe', html)

        # Download público do PDF do boleto
        url_bol = reverse('core:portal_boleto_pdf', args=[gerar_token_portal('boleto', boleto.pk_chave)])
        resp_bol = self.client.get(url_bol)
        self.assertEqual(resp_bol.status_code, 200)
        self.assertEqual(resp_bol['Content-Type'], 'application/pdf')

    def test_04_dashboard_executivo_bancos_vencimentos_estoque(self):
        banco = Banco.objects.create(codigo_banco=341, nome='Itau')
        ag = AgenciaBancaria.objects.create(banco=banco, agencia=1, nome_agencia='Ag 0001')
        ContaBancaria.objects.create(
            agencia=ag, nome_conta='Itau Movimento', conta=11122, digito='3',
            saldo_inicial=Decimal('2500.00'), saldo_atual=Decimal('2500.00'),
        )
        TituloFinanceiro.objects.create(
            tipo='R',
            pessoa=self.cliente,
            numero_documento='PARC-HOJE',
            data_emissao=timezone.localdate(),
            data_vencimento=timezone.localdate(),
            valor_documento=Decimal('320.00'),
            valor_saldo=Decimal('320.00'),
        )

        self.client.force_login(self.admin)
        resp = self.client.get(reverse('core:home'))
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode('utf-8')
        self.assertIn('Saldo Bancos', html)
        self.assertIn('Itau Movimento', html)
        self.assertEqual(resp.context['saldo_bancos_total'], Decimal('2500.00'))
        self.assertIn('Vencendo Hoje', html)
        self.assertIn('Alerta Estoque Mínimo', html)
        self.assertIn('Pastilha de Freio', html)
        self.assertIn('Comparativo Mensal', html)
