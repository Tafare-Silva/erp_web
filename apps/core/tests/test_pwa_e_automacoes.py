"""
Testes automatizados do PWA Mobile Profissional (/m/, manifest, sw.js, OS com foto,
Pedido com limite de desconto, Financeiro/Despesas e permissões) e das 3 Automações Agendadas
(DistribuicaoDFe 1h, Alerta Certificado A1 30/15/5 dias e Régua de Cobrança).
"""

import json
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core import mail
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.cadastros.models import (
    Divisao,
    Empresa,
    LocalEstoque,
    Marca,
    NCM,
    Pessoa,
    Produto,
    TituloFinanceiro,
    Unidade,
)
from apps.core.models import LogAutomacao, PerfilAcesso, UsuarioPerfil
from apps.fiscal.models import CertificadoDigital, ControleDistribuicaoDFe
from apps.servicos.models import OrdemServico, OrdemServicoAnexo, PedidoVenda

User = get_user_model()


class PwaMobileEAutomacoesTest(TestCase):
    def setUp(self):
        call_command('seed_perfis_padrao')

        self.admin = User.objects.create_user(
            username='admin_pwa', password='123', is_superuser=True, is_staff=True
        )
        self.vendedor = User.objects.create_user(username='vend_pwa', password='123')
        perfil_v = PerfilAcesso.objects.get(nome='Vendedor')
        perfil_v.pode_financeiro = False
        perfil_v.pode_comercial = True
        perfil_v.pode_os = True
        perfil_v.desconto_maximo_percentual = Decimal('5.00')
        perfil_v.save()
        UsuarioPerfil.objects.create(usuario=self.vendedor, perfil=perfil_v, ativo=True)

        self.pessoa_emp = Pessoa.objects.create(
            nome='BLANJOS TESTE LTDA',
            tipo_pessoa='J',
            cpf_cnpj='05297851000161',
            email='admin@blanjos.com',
        )
        self.empresa = Empresa.objects.create(
            pessoa=self.pessoa_emp,
            nome_fantasia='Blanjos Teste',
        )
        self.cliente = Pessoa.objects.create(
            nome='Cliente Mobile',
            tipo_pessoa='F',
            cliente=True,
            email='cli@mobile.com',
            celular_principal='43999990000',
        )
        self.local = LocalEstoque.objects.create(local='Matriz', ativo=True)
        self.un = Unidade.objects.create(nome='Unidade', simbolo='UN')
        self.div = Divisao.objects.create(codigo='1', nome='Geral')
        self.marca = Marca.objects.create(nome='Padrao')
        self.ncm = NCM.objects.create(ncm='61091000', nome='Item', descricao='Item')
        self.produto = Produto.objects.create(
            nome='Camisa Polo Azul',
            divisao=self.div,
            marca=self.marca,
            ncm=self.ncm,
            unidade_venda=self.un,
            preco_venda=Decimal('100.00'),
        )

    def test_01_manifest_sw_e_offline_publicos(self):
        self.client.logout()
        r_man = self.client.get('/manifest.json')
        self.assertEqual(r_man.status_code, 200)
        self.assertIn('application/manifest+json', r_man['Content-Type'])
        self.assertEqual(json.loads(r_man.content)['start_url'], '/m/')

        r_sw = self.client.get('/sw.js')
        self.assertEqual(r_sw.status_code, 200)
        self.assertEqual(r_sw['Service-Worker-Allowed'], '/')

        r_off = self.client.get('/offline/')
        self.assertEqual(r_off.status_code, 200)

    def test_02_mobile_home_e_permissoes_por_perfil(self):
        # Admin vê saldo bancário e acessa financeiro mobile
        self.client.force_login(self.admin)
        r_adm = self.client.get(reverse('core:mobile_home'))
        self.assertEqual(r_adm.status_code, 200)
        self.assertIn('Saldo em Bancos', r_adm.content.decode('utf-8'))
        self.assertEqual(self.client.get(reverse('core:mobile_financeiro')).status_code, 200)

        # Vendedor não vê saldo bancário e é bloqueado no financeiro mobile
        self.client.force_login(self.vendedor)
        r_vend = self.client.get(reverse('core:mobile_home'))
        self.assertEqual(r_vend.status_code, 200)
        self.assertNotIn('Saldo em Bancos', r_vend.content.decode('utf-8'))
        self.assertEqual(self.client.get(reverse('core:mobile_financeiro')).status_code, 302)

    def test_03_mobile_pedido_desconto_os_foto_e_despesa(self):
        # Pedido mobile respeita limite de desconto do vendedor (5%)
        self.client.force_login(self.vendedor)
        r_over = self.client.post(
            reverse('core:mobile_pedido'),
            data=json.dumps({
                'cliente_id': self.cliente.pk,
                'desconto_total': '20.00',
                'itens': [{'produto_id': self.produto.pk_chave, 'quantidade': 1, 'preco': 100}],
            }),
            content_type='application/json',
        )
        self.assertEqual(r_over.status_code, 403)

        r_ok = self.client.post(
            reverse('core:mobile_pedido'),
            data=json.dumps({
                'cliente_id': self.cliente.pk,
                'desconto_total': '5.00',
                'itens': [{'produto_id': self.produto.pk_chave, 'quantidade': 1, 'preco': 100}],
            }),
            content_type='application/json',
        )
        self.assertEqual(r_ok.status_code, 200)
        self.assertTrue(r_ok.json()['sucesso'])
        self.assertEqual(PedidoVenda.objects.count(), 1)

        # OS Mobile com foto pela câmera
        foto = SimpleUploadedFile('avaria.jpg', b'\xff\xd8\xff\xe0testjpeg', content_type='image/jpeg')
        r_os = self.client.post(reverse('core:mobile_os_list'), data={
            'pessoa': self.cliente.pk,
            'equipamento_tipo': 'VEICULO',
            'placa': 'ABC1D23',
            'defeito_relatado': 'Arranhão no para-choque',
            'fotos': [foto],
        })
        self.assertEqual(r_os.status_code, 302)
        ordem = OrdemServico.objects.first()
        self.assertIsNotNone(ordem)
        self.assertEqual(OrdemServicoAnexo.objects.filter(ordem_servico=ordem).count(), 1)

        # Lançamento de despesa rápida pelo Financeiro Mobile (Admin)
        self.client.force_login(self.admin)
        r_desp = self.client.post(reverse('core:mobile_financeiro'), data={
            'descricao': 'Combustivel Entrega',
            'valor': '85.50',
            'data_vencimento': timezone.localdate().isoformat(),
        })
        self.assertEqual(r_desp.status_code, 302)
        self.assertTrue(
            TituloFinanceiro.objects.filter(tipo='P', numero_documento='Combustivel Entrega').exists()
        )

    def test_04_automacoes_certificado_dfe_e_regua_sem_duplicidade(self):
        hoje = timezone.localdate()
        cert = CertificadoDigital.objects.create(
            empresa=self.empresa,
            tipo='A1',
            cnpj='05297851000161',
            validade_inicio=hoje - timedelta(days=300),
            validade_fim=hoje + timedelta(days=10),
            ativo=True,
        )
        self.empresa.certificado_digital = cert
        self.empresa.save(update_fields=['certificado_digital'])

        # Banner de certificado vencendo aparece no Mobile para Admin
        self.client.force_login(self.admin)
        r_home = self.client.get(reverse('core:mobile_home'))
        self.assertIn('vence em 10 dia(s)', r_home.content.decode('utf-8'))

        # Comando verificar_certificados_a1 envia 1 vez e não duplica na 2ª execução
        mail.outbox.clear()
        call_command('verificar_certificados_a1')
        self.assertEqual(len(mail.outbox), 1)
        call_command('verificar_certificados_a1')
        self.assertEqual(len(mail.outbox), 1)

        # Comando sync_dfe_automatico consulta 1x e respeita trava de 60 min na 2ª
        with patch('apps.core.management.commands.sync_dfe_automatico.consultar_distribuicao_dfe') as mock_dfe:
            mock_dfe.return_value = {'c_stat': '138', 'novas': 1, 'atualizadas': 0}
            call_command('sync_dfe_automatico')
            self.assertEqual(mock_dfe.call_count, 1)

            ControleDistribuicaoDFe.objects.update_or_create(
                empresa=self.empresa,
                defaults={'ultima_consulta': timezone.now()},
            )
            call_command('sync_dfe_automatico')
            self.assertEqual(mock_dfe.call_count, 1)

        # Comando disparar_regua_cobranca dispara e não duplica no mesmo dia
        TituloFinanceiro.objects.create(
            tipo='R',
            pessoa=self.cliente,
            numero_documento='REGUA-AUTO-1',
            data_emissao=hoje - timedelta(days=5),
            data_vencimento=hoje,
            valor_documento=Decimal('120.00'),
            valor_saldo=Decimal('120.00'),
            situacao='ABERTO',
        )
        mail.outbox.clear()
        call_command('disparar_regua_cobranca')
        self.assertEqual(len(mail.outbox), 1)
        call_command('disparar_regua_cobranca')
        self.assertEqual(len(mail.outbox), 1)
        self.assertTrue(LogAutomacao.objects.filter(tipo='REGUA_COBRANCA', sucesso=True).exists())

    def test_05_mobile_listagens_filtros_desconto_item_e_titulo_detail(self):
        self.client.force_login(self.admin)
        hoje = timezone.localdate()

        # 1. Cria condicional e verifica listagem/filtros mobile
        r_cond = self.client.post(
            reverse('cadastros:condicional_criar'),
            data=json.dumps({
                'cliente_id': self.cliente.pk,
                'vendedor_id': self.cliente.pk,
                'itens': [{'produto_id': self.produto.pk_chave, 'quantidade': 1, 'preco': 100}],
            }),
            content_type='application/json',
        )
        self.assertEqual(r_cond.status_code, 200)
        cond_id = r_cond.json()['condicional_id']

        r_cond_list = self.client.get(
            reverse('core:mobile_condicionais_list')
            + f'?status=ABERTO&numero={cond_id}&cliente=Cliente&data_ini={hoje.isoformat()}'
        )
        self.assertEqual(r_cond_list.status_code, 200)
        self.assertIn(f'Condicional #{cond_id}', r_cond_list.content.decode('utf-8'))

        # 2. Pedido mobile com desconto por item e listagem
        r_ped = self.client.post(
            reverse('core:mobile_pedido'),
            data=json.dumps({
                'cliente_id': self.cliente.pk,
                'desconto_total': '0',
                'itens': [{'produto_id': self.produto.pk_chave, 'quantidade': 2, 'preco': 100, 'desconto': 15}],
            }),
            content_type='application/json',
        )
        self.assertEqual(r_ped.status_code, 200)
        data_ped = r_ped.json()
        self.assertTrue(data_ped['sucesso'])
        self.assertIn('wa.me', data_ped['whatsapp_url'])

        r_ped_list = self.client.get(reverse('core:mobile_pedidos_list') + '?cliente=Cliente')
        self.assertEqual(r_ped_list.status_code, 200)
        self.assertIn(data_ped['numero'], r_ped_list.content.decode('utf-8'))

        # 3. Financeiro filtros + Detalhes do título + Baixa rápida
        tit = TituloFinanceiro.objects.create(
            tipo='R',
            pessoa=self.cliente,
            numero_documento='TIT-MOB-1',
            data_emissao=hoje,
            data_vencimento=hoje,
            valor_documento=Decimal('250.00'),
            valor_saldo=Decimal('250.00'),
            situacao='ABERTO',
        )
        r_fin = self.client.get(
            reverse('core:mobile_financeiro')
            + f'?aba=receber&q=Cliente&data_ini={hoje.isoformat()}&data_fim={hoje.isoformat()}'
        )
        self.assertEqual(r_fin.status_code, 200)
        self.assertIn('TIT-MOB-1', r_fin.content.decode('utf-8'))

        url_det = reverse('core:mobile_titulo_detail', args=[tit.pk_chave])
        self.assertEqual(self.client.get(url_det).status_code, 200)
        r_baixa = self.client.post(url_det, data={'acao': 'baixar', 'valor_pago': '250.00'})
        self.assertEqual(r_baixa.status_code, 302)
        tit.refresh_from_db()
        self.assertEqual(tit.situacao, 'PAGO')
        self.assertEqual(tit.valor_saldo, Decimal('0.00'))
