from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.test import TestCase

from apps.cadastros.models import (
    Cidade,
    Divisao,
    Empresa,
    EnderecoPessoa,
    Estado,
    Marca,
    NCM,
    Pessoa,
    Produto,
    Unidade,
)
from apps.fiscal.models import NFe, NFeItem, NFePagamento
from apps.fiscal.services import NFeService
from apps.fiscal.spedy.client import montar_payload_spedy


class SpedyProviderTest(TestCase):
    def setUp(self):
        self.estado, _ = Estado.objects.get_or_create(uf='PR', defaults={'nome': 'Paraná', 'codigo_ibge': 41})
        self.cidade, _ = Cidade.objects.get_or_create(
            codigo_ibge=4101101,
            defaults={'nome': 'Andirá', 'estado': self.estado},
        )
        self.pessoa_emp = Pessoa.objects.create(
            nome='Empresa Teste PR',
            cpf_cnpj='12345678000199',
            tipo_pessoa='J',
        )
        EnderecoPessoa.objects.create(
            pessoa=self.pessoa_emp,
            logradouro='Av Goias',
            numero='857',
            bairro='Centro',
            cep='86380000',
            cidade=self.cidade,
        )
        self.empresa = Empresa.objects.create(
            pessoa=self.pessoa_emp,
            nome_fantasia='Empresa Teste PR',
            crt_nfe=1,
            uf_web_service_nfe='PR',
            ambiente_destino='2',
            cidade_sede=self.cidade,
            provedor_fiscal='SPEDY',
            spedy_api_key='spedy_sandbox_key_123',
        )
        self.cliente = Pessoa.objects.create(
            nome='Cliente Teste PR',
            cpf_cnpj='11144477735',
            tipo_pessoa='F',
        )
        EnderecoPessoa.objects.create(
            pessoa=self.cliente,
            logradouro='Rua Principal',
            numero='100',
            bairro='Centro',
            cep='86380000',
            cidade=self.cidade,
        )
        self.nfe = NFe.objects.create(
            empresa=self.empresa,
            destinatario=self.cliente,
            modelo='55',
            serie=1,
            numero=1,
            chave_acesso='41261212345678000199550010000000011000000010',
            natureza_operacao='VENDA DE MERCADORIA',
            consumo_final=True,
            valor_total=Decimal('150.00'),
            valor_total_produtos=Decimal('150.00'),
        )
        marca, _ = Marca.objects.get_or_create(nome='Genérica')
        divisao, _ = Divisao.objects.get_or_create(nome='Geral')
        unidade, _ = Unidade.objects.get_or_create(simbolo='UN')
        ncm, _ = NCM.objects.get_or_create(ncm='61091000', defaults={'descricao': 'Camisetas'})
        self.produto = Produto.objects.create(
            nome='Produto Motor Próprio',
            marca=marca,
            divisao=divisao,
            unidade_venda=unidade,
            ncm=ncm,
            preco_venda=Decimal('150.00'),
        )
        NFeItem.objects.create(
            nfe=self.nfe,
            produto=self.produto,
            numero_item=1,
            codigo_produto='10',
            nome='Produto Motor Próprio',
            ncm='61091000',
            cfop='5102',
            unidade='UN',
            quantidade=Decimal('1.0000'),
            valor_unitario=Decimal('150.0000'),
            valor_total=Decimal('150.00'),
            origem='0',
            csosn='102',
            cst_pis='49',
            cst_cofins='49',
        )
        NFePagamento.objects.create(nfe=self.nfe, forma_pagamento=17, valor=Decimal('150.00'))

    def test_01_motor_proprio_mantido_por_padrao(self):
        self.empresa.provedor_fiscal = 'SEFAZ_DIRETO'
        self.empresa.save(update_fields=['provedor_fiscal'])
        self.nfe.refresh_from_db()
        self.assertFalse(NFeService._usar_spedy(self.nfe))

    def test_02_montar_payload_preserva_tributos_do_motor_proprio(self):
        payload = montar_payload_spedy(self.nfe)
        self.assertEqual(payload['receiver']['federalTaxNumber'], '11144477735')
        self.assertEqual(payload['payments'][0]['method'], 'pix')
        self.assertEqual(payload['items'][0]['cfop'], 5102)
        self.assertEqual(payload['items'][0]['taxes']['icms']['csosn'], 102)

    @patch('apps.fiscal.spedy.client.requests.request')
    def test_03_autorizar_consultar_e_cancelar_via_spedy(self, mock_req):
        def fake_request(method, url, headers=None, json=None, timeout=30):
            resp = MagicMock()
            resp.status_code = 200
            if method == 'POST' and url.endswith('/v1/product-invoices'):
                resp.content = b'{"id": "spedy-uuid-1", "status": "enqueued"}'
                resp.json.return_value = {'id': 'spedy-uuid-1', 'status': 'enqueued'}
            elif method == 'GET' and url.endswith('/v1/product-invoices/spedy-uuid-1'):
                resp.content = b'{"id": "spedy-uuid-1", "status": "authorized"}'
                resp.json.return_value = {
                    'id': 'spedy-uuid-1',
                    'status': 'authorized',
                    'protocol': '141260000123456',
                    'accessKey': '41261212345678000199550010000000011000000019',
                }
            elif method == 'GET' and url.endswith('/v1/product-invoices/spedy-uuid-1/xml'):
                resp.content = b'<nfeProc>OK</nfeProc>'
            elif method == 'DELETE' and url.endswith('/v1/product-invoices/spedy-uuid-1'):
                resp.content = b'{"id": "spedy-uuid-1", "status": "canceled"}'
                resp.json.return_value = {'id': 'spedy-uuid-1', 'status': 'canceled'}
            else:
                resp.status_code = 404
                resp.content = b'{}'
            return resp

        mock_req.side_effect = fake_request

        nfe_aut = NFeService.autorizar_nfe(self.nfe.pk)
        self.assertEqual(nfe_aut.status, 'AUTORIZADO')
        self.assertEqual(nfe_aut.provedor_emissao, 'SPEDY')
        self.assertEqual(nfe_aut.id_externo_provedor, 'spedy-uuid-1')
        self.assertEqual(nfe_aut.protocolo, '141260000123456')
        self.assertEqual(nfe_aut.xml_autorizado, '<nfeProc>OK</nfeProc>')

        res_cons = NFeService.consultar_status_sefaz(self.nfe.pk)
        self.assertTrue(res_cons['sucesso'])

        nfe_canc = NFeService.cancelar_nfe(self.nfe.pk, 'Cancelamento de teste homologacao Spedy')
        self.assertEqual(nfe_canc.status, 'CANCELADO')

    def test_04_nfe_create_manual_com_itens_json_e_salvar_fiscal_produto(self):
        import json
        from django.contrib.auth import get_user_model
        from django.urls import reverse

        User = get_user_model()
        user = User.objects.create_user(username='fiscal_tester', password='123', is_superuser=True, is_staff=True)
        self.client.force_login(user)

        self.cliente.cliente = True
        self.cliente.save(update_fields=['cliente'])

        r_get = self.client.get(reverse('fiscal:nfe_create_manual'))
        self.assertEqual(r_get.status_code, 200)

        r_cli = self.client.get(reverse('fiscal:api_buscar_clientes'), {'q': 'Cliente'})
        self.assertEqual(r_cli.status_code, 200)
        self.assertTrue(any(c['id'] == self.cliente.pk for c in r_cli.json()['results']))

        r_prod = self.client.get(reverse('fiscal:api_buscar_produtos_fiscal'), {'q': 'Produto'})
        self.assertEqual(r_prod.status_code, 200)
        self.assertTrue(any(p['id'] == self.produto.pk_chave for p in r_prod.json()['results']))

        r_post = self.client.post(reverse('fiscal:nfe_create_manual'), {
            'destinatario': str(self.cliente.pk),
            'modelo': '55',
            'serie': '2',
            'natureza_operacao': 'DEVOLUCAO DE COMPRA',
            'finalidade': '4',
            'chave_nfe_referenciada': '41261212345678000199550010000009991000000990',
            'presenca_comprador': '1',
            'consumo_final': 'on',
            'modalidade_frete': '9',
            'acao': 'salvar',
            'itens_json': json.dumps([{
                'produto_id': self.produto.pk_chave,
                'descricao': self.produto.nome,
                'unidade': 'UN',
                'quantidade': 2,
                'valor_unitario': 50.00,
                'valor_desconto': 5.00,
                'ncm': '61091000',
                'cest': '0000000',
                'cfop': '5405',
                'origem': '0',
                'csosn': '500',
                'cst_icms': '',
                'aliquota_icms': 0,
                'cst_pis': '49',
                'aliquota_pis': 0,
                'cst_cofins': '49',
                'aliquota_cofins': 0,
                'cst_ipi': '',
                'c_enq_ipi': '999',
                'aliquota_ipi': 0,
                'salvar_fiscal_produto': True,
            }]),
        })
        self.assertEqual(r_post.status_code, 302)
        nfe_nova = NFe.objects.exclude(pk=self.nfe.pk).first()
        self.assertIsNotNone(nfe_nova)
        self.assertEqual(nfe_nova.finalidade, 4)
        self.assertEqual(nfe_nova.chave_nfe_referenciada, '41261212345678000199550010000009991000000990')
        self.assertEqual(nfe_nova.itens.count(), 1)
        item_novo = nfe_nova.itens.first()
        self.assertEqual(item_novo.cfop, '5405')
        self.assertEqual(item_novo.csosn, '500')
        self.produto.refresh_from_db()
        self.assertEqual(self.produto.cfop_venda_estadual, '5405')

    def test_05_spedy_regra_696_e_editar_nfe_rejeitada(self):
        import json
        from django.contrib.auth import get_user_model
        from django.urls import reverse

        # Regra 696: não contribuinte com consumo_final=False deve ir com isFinalCustomer=True
        self.nfe.consumo_final = False
        self.nfe.status = 'REJEITADO'
        self.nfe.save(update_fields=['consumo_final', 'status'])
        payload = montar_payload_spedy(self.nfe)
        self.assertTrue(payload['isFinalCustomer'])

        # Quando possui CNPJ + IE, envia stateTaxNumber
        self.cliente.cpf_cnpj = '98765432000188'
        self.cliente.rg_ie = '9026624565'
        self.cliente.save(update_fields=['cpf_cnpj', 'rg_ie'])
        payload_ie = montar_payload_spedy(self.nfe)
        self.assertEqual(payload_ie['receiver']['stateTaxNumber'], '9026624565')
        self.assertFalse(payload_ie['isFinalCustomer'])

        User = get_user_model()
        user = User.objects.create_user(username='edit_tester', password='123', is_superuser=True, is_staff=True)
        self.client.force_login(user)

        r_det = self.client.get(reverse('fiscal:nfe_detail', args=[self.nfe.pk]))
        self.assertEqual(r_det.status_code, 200)
        self.assertIn('Editar Nota', r_det.content.decode('utf-8'))

        r_edit_get = self.client.get(reverse('fiscal:nfe_edit', args=[self.nfe.pk]))
        self.assertEqual(r_edit_get.status_code, 200)

        r_edit_post = self.client.post(reverse('fiscal:nfe_edit', args=[self.nfe.pk]), {
            'destinatario': str(self.cliente.pk),
            'modelo': '55',
            'serie': '1',
            'natureza_operacao': 'DEVOLUCAO DE COMPRA',
            'finalidade': '4',
            'chave_nfe_referenciada': '41261212345678000199550010000009991000000990',
            'presenca_comprador': '1',
            'consumo_final': 'on',
            'modalidade_frete': '9',
            'acao': 'salvar',
            'itens_json': json.dumps([{
                'produto_id': self.produto.pk_chave,
                'descricao': self.produto.nome,
                'unidade': 'UN',
                'quantidade': 1,
                'valor_unitario': 150.00,
                'valor_desconto': 0,
                'ncm': '61091000',
                'cest': '0000000',
                'cfop': '5202',
                'origem': '0',
                'csosn': '102',
                'cst_icms': '',
                'aliquota_icms': 0,
                'cst_pis': '49',
                'aliquota_pis': 0,
                'cst_cofins': '49',
                'aliquota_cofins': 0,
                'cst_ipi': '',
                'c_enq_ipi': '999',
                'aliquota_ipi': 0,
            }]),
        })
        self.assertEqual(r_edit_post.status_code, 302)
        nfe_nova_ref = self.nfe
        nfe_nova_ref.refresh_from_db()
        self.assertEqual(nfe_nova_ref.status, 'VALIDADO')
        self.assertEqual(nfe_nova_ref.itens.first().cfop, '5202')
        self.assertTrue(nfe_nova_ref.consumo_final)
        payload_dev = montar_payload_spedy(nfe_nova_ref)
        self.assertEqual(payload_dev['purposeType'], 'devolution')
        self.assertEqual(payload_dev['payments'], [{'method': 'noPayment', 'amount': 0.0}])
        self.assertEqual(
            payload_dev['referencedDocuments'],
            [{'accessKey': '41261212345678000199550010000009991000000990'}],
        )
