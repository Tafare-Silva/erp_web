"""
Testes automatizados de NF-e de Devolução (Compra e Venda com seleção por item/quantidade + XSD PL_010i)
e Pacote Contador (.ZIP mensal).
"""

import io
import zipfile
from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from apps.cadastros.models import (
    Cidade,
    Divisao,
    Empresa,
    EnderecoPessoa,
    Estado,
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
from apps.fiscal.models import (
    NFe,
    NFeItem,
    NFSe,
    NotaEntradaFiscal,
    NotaEntradaFiscalItem,
)
from apps.fiscal.services import NFeService
from apps.fiscal.services_devolucao_pacote import (
    gerar_nfe_devolucao_compra,
    gerar_nfe_devolucao_venda,
    gerar_pacote_contador_zip,
)
from apps.fiscal.xml.validator import validar_xml

User = get_user_model()


class DevolucaoEPacoteContadorTest(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='dev_tester', password='123', is_staff=True)
        self.client.force_login(self.user)

        self.uf = Estado.objects.create(nome='Paraná', uf='PR', codigo_ibge=41)
        self.cidade = Cidade.objects.create(nome='Andirá', codigo_ibge=4101101, estado=self.uf)

        self.pessoa_emp = Pessoa.objects.create(
            nome='BLANJOS AUTO PECAS LTDA',
            tipo_pessoa='J',
            cpf_cnpj='05297851000161',
            rg_ie='9026624565',
            indicador_ie='1',
        )
        EnderecoPessoa.objects.create(
            pessoa=self.pessoa_emp, logradouro='Rua Sergipe', numero='55',
            bairro='Centro', cep='86380000', cidade=self.cidade,
        )
        self.local = LocalEstoque.objects.create(local='PRINCIPAL', descricao='Principal')
        self.empresa = Empresa.objects.create(
            pessoa=self.pessoa_emp,
            nome_fantasia='Blanjos Peças',
            cidade_sede=self.cidade,
            uf_web_service_nfe='PR',
            ambiente_destino='H',
            crt_nfe=1,
            local_padrao=self.local,
        )

        self.fornecedor = Pessoa.objects.create(
            nome='DISTRIBUIDORA PARANA LTDA',
            tipo_pessoa='J',
            cpf_cnpj='11222333000181',
            rg_ie='9011223344',
            indicador_ie='1',
            fornecedor=True,
        )
        EnderecoPessoa.objects.create(
            pessoa=self.fornecedor, logradouro='Av Brasil', numero='100',
            bairro='Centro', cep='80020310', cidade=self.cidade,
        )
        self.cliente = Pessoa.objects.create(
            nome='JOAO COMPRADOR',
            tipo_pessoa='F',
            cpf_cnpj='12345678909',
            cliente=True,
        )

        self.un = Unidade.objects.create(nome='Unidade', simbolo='UN')
        self.div = Divisao.objects.create(codigo='1', nome='Peças')
        self.marca = Marca.objects.create(nome='Bosch')
        self.ncm = NCM.objects.create(ncm='87088000', nome='Amortecedor', descricao='Peça')

        self.prod1 = Produto.objects.create(
            nome='Amortecedor Dianteiro', divisao=self.div, marca=self.marca,
            ncm=self.ncm, unidade_venda=self.un, preco_venda=Decimal('200.00'),
        )
        self.prod2 = Produto.objects.create(
            nome='Filtro de Ar', divisao=self.div, marca=self.marca,
            ncm=self.ncm, unidade_venda=self.un, preco_venda=Decimal('50.00'),
        )
        SaldoEstoque.objects.create(produto=self.prod1, local=self.local, quantidade=Decimal('10.00'))
        SaldoEstoque.objects.create(produto=self.prod2, local=self.local, quantidade=Decimal('20.00'))

        # Cria Entrada de Compra com 2 itens + XML de entrada completo
        self.chave_entrada = '41261211222333000181550010000005001123456789'
        self.mov_entrada = MovimentacaoEstoque.objects.create(
            pessoa=self.fornecedor,
            tipo_movimento='CO',
            nro_documento='500',
            serie='1',
            chave_nfe=self.chave_entrada,
            cfop='1403',
            local=self.local,
            vr_total_bruto=Decimal('1400.00'),
            vr_total_liquido=Decimal('1400.00'),
        )
        self.im1 = ItemMovimentacaoEstoque.objects.create(
            movimentacao=self.mov_entrada, produto=self.prod1, local=self.local,
            quantidade=Decimal('10.00'), vr_unitario_bruto=Decimal('100.00'),
            vr_unitario_liquido=Decimal('100.00'), vr_total_bruto=Decimal('1000.00'),
            vr_total_liquido=Decimal('1000.00'),
        )
        self.im2 = ItemMovimentacaoEstoque.objects.create(
            movimentacao=self.mov_entrada, produto=self.prod2, local=self.local,
            quantidade=Decimal('20.00'), vr_unitario_bruto=Decimal('20.00'),
            vr_unitario_liquido=Decimal('20.00'), vr_total_bruto=Decimal('400.00'),
            vr_total_liquido=Decimal('400.00'),
        )
        self.nota_ent = NotaEntradaFiscal.objects.create(
            movimentacao=self.mov_entrada,
            chave_nfe=self.chave_entrada,
            numero='500',
            serie='1',
            data_emissao=date.today(),
            valor_nf=Decimal('1400.00'),
            valor_icms=Decimal('120.00'),
            xml_completo='<nfeProc><NFe/></nfeProc>',
        )
        NotaEntradaFiscalItem.objects.create(
            nota_entrada=self.nota_ent, item_movimentacao=self.im1, numero_item=1,
            nome_produto='Amortecedor Dianteiro', ncm='87088000', cfop_entrada='1403',
            unidade='UN', quantidade=Decimal('10.00'), valor_unitario=Decimal('100.00'),
            valor_total=Decimal('1000.00'), bc_icms=Decimal('1000.00'), aliq_icms=Decimal('12.00'),
            valor_icms=Decimal('120.00'), bc_icms_st=Decimal('1400.00'), aliq_icms_st=Decimal('18.00'),
            valor_icms_st=Decimal('132.00'), valor_ipi=Decimal('50.00'),
        )
        NotaEntradaFiscalItem.objects.create(
            nota_entrada=self.nota_ent, item_movimentacao=self.im2, numero_item=2,
            nome_produto='Filtro de Ar', ncm='87088000', cfop_entrada='1102',
            unidade='UN', quantidade=Decimal('20.00'), valor_unitario=Decimal('20.00'),
            valor_total=Decimal('400.00'),
        )

    def test_01_devolucao_parcial_compra_por_item_e_xsd_pl010i(self):
        # Tentar devolver quantidade maior que a nota (15 > 10) deve falhar
        with self.assertRaises(ValueError):
            gerar_nfe_devolucao_compra(
                self.mov_entrada.pk_chave,
                [{'item_mov_id': self.im1.id, 'quantidade': Decimal('15')}],
            )

        # Devolve apenas 3 unidades do item 1 (de 10) e ignora item 2
        nfe_dev = gerar_nfe_devolucao_compra(
            self.mov_entrada.pk_chave,
            [{'item_mov_id': self.im1.id, 'quantidade': Decimal('3')}],
            justificativa='3 amortecedores com defeito',
            usuario=self.user,
        )
        self.assertEqual(nfe_dev.finalidade, 4)
        self.assertEqual(nfe_dev.chave_nfe_referenciada, self.chave_entrada)
        self.assertEqual(nfe_dev.itens.count(), 1)

        item_dev = nfe_dev.itens.first()
        self.assertEqual(item_dev.quantidade, Decimal('3.0000'))
        self.assertEqual(item_dev.cfop, '5411')  # Devolução compra ST interna
        # 30% dos impostos originais (120 * 0.3 = 36.00 ICMS; 132 * 0.3 = 39.60 ST; 50 * 0.3 = 15.00 IPI)
        self.assertEqual(item_dev.valor_icms, Decimal('36.00'))
        self.assertEqual(item_dev.valor_icms_st, Decimal('39.60'))
        self.assertEqual(item_dev.valor_ipi, Decimal('15.00'))

        # Estoque do prod1 caiu de 10 para 7; prod2 continuou 20
        self.assertEqual(SaldoEstoque.objects.get(produto=self.prod1, local=self.local).quantidade, Decimal('7.0000'))
        self.assertEqual(SaldoEstoque.objects.get(produto=self.prod2, local=self.local).quantidade, Decimal('20.0000'))

        # XML assinado tem <finNFe>4</finNFe> e <NFref><refNFe> e passa 100% no XSD PL_010i
        from apps.fiscal.tests.test_fiscal_completo import _criar_pfx_teste
        from apps.fiscal.models import CertificadoDigital
        from apps.fiscal.xml.signer import assinar_xml
        from django.core.files.base import ContentFile
        from datetime import timedelta

        pfx = _criar_pfx_teste('1234')
        cert = CertificadoDigital.objects.create(
            empresa=self.empresa, tipo='A1', arquivo=ContentFile(pfx, name='t.pfx'),
            senha='1234', validade_inicio=date.today() - timedelta(days=1),
            validade_fim=date.today() + timedelta(days=365), emissor='Teste', cnpj='05297851000161', ativo=True,
        )
        self.empresa.certificado_digital = cert
        self.empresa.save(update_fields=['certificado_digital'])

        xml_bytes = assinar_xml(NFeService.gerar_xml_nfe(nfe_dev), self.empresa)
        xml_str = xml_bytes.decode('utf-8')
        self.assertIn('<finNFe>4</finNFe>', xml_str)
        self.assertIn(f'<refNFe>{self.chave_entrada}</refNFe>', xml_str)
        self.assertTrue(validar_xml(xml_bytes, 'nfe'))

    def test_02_devolucao_parcial_venda_via_view(self):
        nfe_venda = NFe.objects.create(
            empresa=self.empresa, destinatario=self.cliente, modelo='55', serie=1, numero=100,
            chave_acesso='41261205297851000161550010000001001123456780',
            natureza_operacao='VENDA', tipo_operacao=1, id_dest=1, finalidade=1,
            consumo_final=True, status='AUTORIZADO', valor_total=Decimal('250.00'),
        )
        it_v = NFeItem.objects.create(
            nfe=nfe_venda, produto=self.prod2, numero_item=1, codigo_produto='2',
            nome='Filtro de Ar', ncm='87088000', cfop='5102', unidade='UN',
            quantidade=Decimal('5.00'), valor_unitario=Decimal('50.00'), valor_total=Decimal('250.00'),
            csosn='102',
        )
        # Devolve 2 unidades de 5 via view
        resp = self.client.post(
            reverse('fiscal:nfe_devolucao_venda', args=[nfe_venda.pk]),
            {
                f'sel_{it_v.id}': '1',
                f'qtd_{it_v.id}': '2',
                'justificativa': 'Cliente devolveu 2 filtros',
            },
        )
        self.assertEqual(resp.status_code, 302)
        nfe_dev = NFe.objects.filter(finalidade=4, chave_nfe_referenciada=nfe_venda.chave_acesso).first()
        self.assertIsNotNone(nfe_dev)
        self.assertEqual(nfe_dev.tipo_operacao, 0)  # Entrada
        self.assertEqual(nfe_dev.itens.first().quantidade, Decimal('2.0000'))
        self.assertEqual(nfe_dev.itens.first().cfop, '1202')
        # Estoque do prod2 subiu de 20 para 22
        self.assertEqual(SaldoEstoque.objects.get(produto=self.prod2, local=self.local).quantidade, Decimal('22.0000'))

    def test_03_pacote_contador_zip_mensal(self):
        hoje = date.today()
        NFe.objects.create(
            empresa=self.empresa, destinatario=self.cliente, modelo='55', serie=1, numero=200,
            chave_acesso='41261205297851000161550010000002001123456781',
            natureza_operacao='VENDA', tipo_operacao=1, id_dest=1, finalidade=1,
            status='AUTORIZADO', valor_total=Decimal('500.00'), xml_autorizado='<nfeProc><NFe/></nfeProc>',
        )
        NFSe.objects.create(
            empresa=self.empresa, tomador=self.cliente, serie_dps='1', numero_dps=1,
            id_dps='DPS410110120529785100016100001000000000000001',
            data_competencia=hoje, valor_servicos=Decimal('300.00'), valor_liquido=Decimal('300.00'),
            status='AUTORIZADO', chave_acesso='410110122052978510001610000000000001',
            xml_nfse_autorizada='<NFSe/>',
        )

        zip_bytes, stats = gerar_pacote_contador_zip(hoje.year, hoje.month)
        self.assertEqual(stats['nfe'], 1)
        self.assertEqual(stats['nfse'], 1)
        self.assertEqual(stats['entradas'], 1)

        with zipfile.ZipFile(io.BytesIO(zip_bytes), 'r') as zf:
            nomes = zf.namelist()
            self.assertTrue(any(n.startswith('01_NFe_Saida/') for n in nomes))
            self.assertTrue(any(n.startswith('03_NFSe_Servicos/') for n in nomes))
            self.assertTrue(any(n.startswith('04_Entradas_Compras/') for n in nomes))
            self.assertIn(f'RESUMO_FISCAL_{hoje.year:04d}_{hoje.month:02d}.csv', nomes)

        # Testa download pela view
        resp_dl = self.client.post(
            reverse('fiscal:pacote_contador'),
            {'mes': hoje.strftime('%Y-%m'), 'acao': 'baixar'},
        )
        self.assertEqual(resp_dl.status_code, 200)
        self.assertEqual(resp_dl['Content-Type'], 'application/zip')
