"""
Testes automatizados da Régua de Cobrança (WhatsApp / E-mail) e
Comissões de Vendedores e Técnicos com fechamento no Contas a Pagar.
"""

from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core import mail
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.cadastros.models import (
    LocalEstoque,
    MovimentacaoEstoque,
    Pessoa,
    TituloFinanceiro,
)
from apps.cadastros.services.cobranca_comissoes import (
    calcular_comissoes_periodo,
    listar_regua_cobranca,
)
from apps.servicos.models import ItemOrdemServico, OrdemServico

User = get_user_model()


class CobrancaComissoesTest(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='fin_regua', password='123', is_superuser=True, is_staff=True
        )
        self.client.force_login(self.user)

        self.local = LocalEstoque.objects.create(local='Matriz', ativo=True)
        self.cliente = Pessoa.objects.create(
            nome='Cliente Cobranca',
            tipo_pessoa='F',
            cliente=True,
            celular_principal='43999991111',
            email='cliente@teste.com',
        )
        self.vendedor = Pessoa.objects.create(
            nome='Carlos Vendedor',
            tipo_pessoa='F',
            vendedor=True,
            funcionario=True,
        )
        self.tecnico = Pessoa.objects.create(
            nome='Marcos Tecnico',
            tipo_pessoa='F',
            funcionario=True,
        )

    def test_01_regua_cobranca_faixas_whatsapp_e_email(self):
        hoje = timezone.localdate()
        t_atraso = TituloFinanceiro.objects.create(
            tipo='R',
            pessoa=self.cliente,
            numero_documento='FAT-01',
            data_emissao=hoje - timedelta(days=10),
            data_vencimento=hoje - timedelta(days=2),
            valor_documento=Decimal('200.00'),
            valor_saldo=Decimal('200.00'),
            situacao='ABERTO',
        )
        TituloFinanceiro.objects.create(
            tipo='R',
            pessoa=self.cliente,
            numero_documento='FAT-02',
            data_emissao=hoje - timedelta(days=5),
            data_vencimento=hoje,
            valor_documento=Decimal('150.00'),
            valor_saldo=Decimal('150.00'),
            situacao='ABERTO',
        )
        TituloFinanceiro.objects.create(
            tipo='R',
            pessoa=self.cliente,
            numero_documento='FAT-03',
            data_emissao=hoje,
            data_vencimento=hoje + timedelta(days=2),
            valor_documento=Decimal('300.00'),
            valor_saldo=Decimal('300.00'),
            situacao='ABERTO',
        )

        res = listar_regua_cobranca(dias_antecedencia=3)
        self.assertEqual(len(res['faixas']['atrasados']), 1)
        self.assertEqual(len(res['faixas']['vencendo_hoje']), 1)
        self.assertEqual(len(res['faixas']['vencendo_em_breve']), 1)
        self.assertIn('https://wa.me/5543999991111', res['faixas']['atrasados'][0]['whatsapp_url'])

        # Tela e envio de e-mail
        resp_view = self.client.get(reverse('cadastros:regua_cobranca'))
        self.assertEqual(resp_view.status_code, 200)
        self.assertIn('FAT-01', resp_view.content.decode('utf-8'))

        resp_email = self.client.post(
            reverse('cadastros:regua_enviar_email', args=[t_atraso.pk_chave]),
            data={'mensagem': 'Lembrete de fatura atrasada'},
        )
        self.assertEqual(resp_email.status_code, 302)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ['cliente@teste.com'])

    def test_02_comissoes_vendas_os_e_gerar_contas_a_pagar(self):
        hoje = timezone.localdate()
        MovimentacaoEstoque.objects.create(
            pessoa=self.cliente,
            vendedor=self.vendedor,
            tipo_movimento='VE',
            local=self.local,
            data=hoje,
            vr_total_liquido=Decimal('-1000.00'),
        )
        os_obj = OrdemServico.objects.create(
            numero='OS-COM-1',
            pessoa=self.cliente,
            tecnico=self.tecnico,
            defeito_relatado='Revisao',
            situacao='CONCLUIDA',
        )
        ItemOrdemServico.objects.create(
            ordem_servico=os_obj,
            tipo='SERVICO',
            descricao='Mao de obra revisao',
            quantidade=Decimal('1.00'),
            vr_unitario=Decimal('500.00'),
        )

        res = calcular_comissoes_periodo(
            data_ini=hoje.replace(day=1),
            data_fim=hoje,
            perc_venda=Decimal('3.00'),
            perc_servico=Decimal('10.00'),
        )
        mapa = {row['pessoa'].pk: row for row in res['linhas']}
        self.assertEqual(mapa[self.vendedor.pk]['total_comissao'], Decimal('30.00'))
        self.assertEqual(mapa[self.tecnico.pk]['total_comissao'], Decimal('50.00'))

        # Tela e geração no Contas a Pagar
        resp_view = self.client.get(reverse('cadastros:comissoes'))
        self.assertEqual(resp_view.status_code, 200)
        self.assertIn('Carlos Vendedor', resp_view.content.decode('utf-8'))

        doc_ref = mapa[self.vendedor.pk]['doc_ref']
        resp_gerar = self.client.post(reverse('cadastros:comissao_gerar_pagar'), data={
            'pessoa_id': self.vendedor.pk,
            'valor': '30.00',
            'doc_ref': doc_ref,
            'data_vencimento': hoje.isoformat(),
        })
        self.assertEqual(resp_gerar.status_code, 302)
        self.assertTrue(
            TituloFinanceiro.objects.filter(
                tipo='P', pessoa=self.vendedor, numero_documento=doc_ref, valor_documento=Decimal('30.00')
            ).exists()
        )
