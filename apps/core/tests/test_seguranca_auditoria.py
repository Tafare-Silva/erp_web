"""
Testes automatizados de Controle de Permissões por Perfil, Ocultação de Custos,
Limites de Desconto e Log de Auditoria Automático.
"""

import json
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse

from apps.cadastros.models import (
    Divisao,
    Marca,
    NCM,
    Pessoa,
    Produto,
    TipoPagamento,
    Unidade,
)
from apps.core.models import LogAuditoria, PerfilAcesso, UsuarioPerfil
from apps.core.security_audit import validar_desconto_usuario
from apps.servicos.models import OrdemServico

User = get_user_model()


class SegurancaAuditoriaTest(TestCase):
    def setUp(self):
        call_command('seed_perfis_padrao')

        self.admin_user = User.objects.create_user(
            username='admin_sec', password='123', is_superuser=True, is_staff=True
        )
        self.vendedor_user = User.objects.create_user(
            username='vendedor_sec', password='123'
        )
        self.perfil_vendedor = PerfilAcesso.objects.get(nome='Vendedor')
        # Garante configurações explícitas para o teste
        self.perfil_vendedor.pode_financeiro = False
        self.perfil_vendedor.pode_fiscal = False
        self.perfil_vendedor.pode_ver_custo_lucro = False
        self.perfil_vendedor.pode_cancelar_excluir = False
        self.perfil_vendedor.pode_config_usuarios = False
        self.perfil_vendedor.pode_os = True
        self.perfil_vendedor.pode_comercial = True
        self.perfil_vendedor.pode_produtos_ver = True
        self.perfil_vendedor.desconto_maximo_percentual = Decimal('5.00')
        self.perfil_vendedor.save()

        UsuarioPerfil.objects.create(
            usuario=self.vendedor_user,
            perfil=self.perfil_vendedor,
            ativo=True,
        )

        self.un = Unidade.objects.create(nome='Unidade', simbolo='UN')
        self.div = Divisao.objects.create(codigo='1', nome='Geral')
        self.marca = Marca.objects.create(nome='Padrao')
        self.ncm = NCM.objects.create(ncm='87088000', nome='Peca', descricao='Peca')

        self.produto = Produto.objects.create(
            nome='Filtro de Oleo',
            divisao=self.div,
            marca=self.marca,
            ncm=self.ncm,
            unidade_venda=self.un,
            custo_referencia=Decimal('25.0000'),
            preco_venda=Decimal('100.0000'),
        )
        self.cliente = Pessoa.objects.create(
            nome='Cliente Teste Seguranca',
            tipo_pessoa='F',
            cliente=True,
        )
        self.tipo_pgto = TipoPagamento.objects.create(
            tipo_pagamento='DINHEIRO',
            nome='Dinheiro',
            ativo=True,
            tipos_titulos_permitidos='DI',
        )

    def test_01_bloqueio_modulos_e_acoes_destrutivas_com_auditoria(self):
        self.client.force_login(self.vendedor_user)

        # Financeiro bloqueado
        resp_fin = self.client.get(reverse('cadastros:dre_fluxo'))
        self.assertEqual(resp_fin.status_code, 302)

        # Fiscal bloqueado
        resp_fisc = self.client.get('/fiscal/')
        self.assertEqual(resp_fisc.status_code, 302)

        # Ação destrutiva (excluir/cancelar) bloqueada
        resp_exc = self.client.post(f'/cadastros/produtos/{self.produto.pk_chave}/excluir/')
        self.assertEqual(resp_exc.status_code, 302)

        # Logs de acesso negado devem estar registrados
        negados = LogAuditoria.objects.filter(
            usuario=self.vendedor_user,
            acao='ACESSO_NEGADO',
        )
        self.assertGreaterEqual(negados.count(), 3)

    def test_02_oculta_custo_e_lucratividade_para_perfil_sem_permissao(self):
        self.perfil_vendedor.pode_produtos_editar = True
        self.perfil_vendedor.save()
        url_prod = reverse('cadastros:produto_update', args=[self.produto.pk_chave])

        self.client.force_login(self.vendedor_user)
        resp_vend = self.client.get(url_prod)
        self.assertEqual(resp_vend.status_code, 200)
        html_vend = resp_vend.content.decode('utf-8')
        self.assertNotIn('Custo de Referência', html_vend)
        self.assertNotIn('Custo Real &amp; Lucro', html_vend)

        self.client.force_login(self.admin_user)
        resp_adm = self.client.get(url_prod)
        self.assertEqual(resp_adm.status_code, 200)
        html_adm = resp_adm.content.decode('utf-8')
        self.assertIn('Custo de Referência', html_adm)

    def test_03_limite_desconto_pdv_e_os(self):
        ok, _ = validar_desconto_usuario(self.vendedor_user, Decimal('100.00'), Decimal('5.00'))
        self.assertTrue(ok)
        ok_over, msg = validar_desconto_usuario(self.vendedor_user, Decimal('100.00'), Decimal('10.00'))
        self.assertFalse(ok_over)
        self.assertIn('5.00%', msg)

        self.client.force_login(self.vendedor_user)

        # PDV com desconto de R$ 15,00 em R$ 100,00 (15% > 5%) deve retornar 403
        payload_pdv = {
            'tipo_movimento': 'VENDA',
            'cliente_id': self.cliente.pk,
            'desconto_geral': 15,
            'tipo_desconto_geral': 'valor',
            'itens': [{
                'produto_id': self.produto.pk_chave,
                'quantidade': 1,
                'preco': 100,
                'desconto': 0,
                'tipoDesconto': 'valor',
            }],
            'pagamentos': [{'tipo_id': self.tipo_pgto.pk_tipo_pagamento, 'valor': 85}],
        }
        resp_pdv = self.client.post(
            reverse('cadastros:pdv_finalizar'),
            data=json.dumps(payload_pdv),
            content_type='application/json',
        )
        self.assertEqual(resp_pdv.status_code, 403)
        self.assertIn('limite', resp_pdv.json().get('erro', '').lower())

        # OS com desconto de R$ 20,00 em R$ 100,00 (20% > 5%) deve ser rejeitada
        qtd_os_antes = OrdemServico.objects.count()
        resp_os = self.client.post(reverse('servicos:os_create'), data={
            'pessoa': self.cliente.pk,
            'defeito_relatado': 'Troca de filtro',
            'situacao': 'ABERTA',
            'desconto_total': '20.00',
            'itens_json': json.dumps([{
                'tipo': 'PECA',
                'produto_id': self.produto.pk_chave,
                'descricao': self.produto.nome,
                'quantidade': '1',
                'vr_unitario': '100.00',
                'vr_desconto': '0.00',
            }]),
        })
        self.assertEqual(resp_os.status_code, 200)
        self.assertEqual(OrdemServico.objects.count(), qtd_os_antes)

    def test_04_auditoria_automatica_e_telas_seguranca(self):
        LogAuditoria.objects.all().delete()

        # Login registra evento LOGIN
        self.assertTrue(self.client.login(username='admin_sec', password='123'))
        self.assertTrue(
            LogAuditoria.objects.filter(usuario=self.admin_user, acao='LOGIN').exists()
        )

        # Criação, Edição e Exclusão de Produto registram auditoria automática
        p = Produto.objects.create(
            nome='Velas Ignição',
            divisao=self.div,
            marca=self.marca,
            ncm=self.ncm,
            unidade_venda=self.un,
            preco_venda=Decimal('45.00'),
        )
        p.preco_venda = Decimal('50.00')
        p.save()
        p.delete()

        self.assertTrue(LogAuditoria.objects.filter(acao='CRIACAO', modelo='Produto').exists())
        self.assertTrue(LogAuditoria.objects.filter(acao='EDICAO', modelo='Produto').exists())
        self.assertTrue(LogAuditoria.objects.filter(acao='EXCLUSAO', modelo='Produto').exists())

        # Telas de Segurança e Auditoria acessíveis ao Admin
        self.assertEqual(self.client.get(reverse('core:seguranca_perfis')).status_code, 200)
        self.assertEqual(self.client.get(reverse('core:auditoria_list')).status_code, 200)

        # Bloqueadas para Vendedor
        self.client.force_login(self.vendedor_user)
        self.assertEqual(self.client.get(reverse('core:seguranca_perfis')).status_code, 302)
        self.assertEqual(self.client.get(reverse('core:auditoria_list')).status_code, 302)
