"""
Testes automatizados do módulo NFS-e (Padrão Nacional — SEFIN Nacional / ADN).
"""

from datetime import date, datetime, timedelta, timezone as dt_tz
from decimal import Decimal

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from lxml import etree

from apps.cadastros.models import (
    Cidade,
    Divisao,
    Empresa,
    Estado,
    Marca,
    NCM,
    Pessoa,
    Produto,
    Unidade,
)
from apps.fiscal.models import ClassificacaoTributariaRTC, NFSe, ServicoFiscal, TabelaAliquotaRTC
from apps.fiscal.nfse.builder_dps import (
    NS_NFSE,
    assinar_xml_nfse,
    build_dps_xml,
    compactar_xml_gzip_b64,
    descompactar_xml_gzip_b64,
    gerar_id_dps,
    validar_xml_nfse,
)
from apps.fiscal.nfse.builder_eventos import build_evento_cancelamento_nfse
from apps.fiscal.nfse.calculator import calcular_tributos_nfse
from apps.fiscal.nfse.danfse import gerar_danfse_local_pdf
from apps.fiscal.nfse.services import NFSeService
from apps.servicos.models import ItemOrdemServico, OrdemServico

User = get_user_model()


def _gerar_chave_e_cert_teste():
    """Gera par chave privada RSA-2048 + certificado X.509 autoassinado em memória."""
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = issuer = x509.Name([
        x509.NameAttribute(NameOID.COUNTRY_NAME, 'BR'),
        x509.NameAttribute(NameOID.ORGANIZATION_NAME, 'EMPRESA TESTE NFSE'),
        x509.NameAttribute(NameOID.COMMON_NAME, 'EMPRESA TESTE NFSE:05297851000161'),
    ])
    now = datetime.now(dt_tz.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=365))
        .sign(key, hashes.SHA256())
    )
    return key, cert


class NFSeTestCase(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='nfse_tester', password='123', is_staff=True)
        self.client.force_login(self.user)

        self.uf = Estado.objects.create(nome='Paraná', uf='PR', codigo_ibge=41)
        self.cidade = Cidade.objects.create(nome='Andirá', codigo_ibge=4101101, estado=self.uf)

        self.pessoa_emp = Pessoa.objects.create(
            nome='OFICINA ANDIRA LTDA',
            tipo_pessoa='J',
            cpf_cnpj='05297851000161',
            rg_ie='9026624565',
            email='fiscal@oficinaandira.com.br',
        )
        self.servico_fiscal = ServicoFiscal.objects.create(
            codigo='14.01',
            c_trib_nac='140101',
            c_nbs='120013100',
            descricao='Manutenção e reparação de veículos automotores',
            aliquota_iss=Decimal('3.00'),
            aliquota_inss=Decimal('0.00'),
            aliquota_ir=Decimal('0.00'),
            cst_ibs_cbs='000',
            c_class_trib='000001',
            ativo=True,
        )
        self.empresa = Empresa.objects.create(
            pessoa=self.pessoa_emp,
            nome_fantasia='Oficina Andirá',
            cidade_sede=self.cidade,
            uf_web_service_nfe='PR',
            ambiente_destino='H',
            crt_nfe=1,
            serie_dps='1',
            ultimo_numero_dps=0,
            servico_fiscal_padrao=self.servico_fiscal,
            habilitar_reforma_tributaria=True,
        )

        self.cliente_pessoa = Pessoa.objects.create(
            nome='JOAO DA SILVA',
            tipo_pessoa='F',
            cpf_cnpj='12345678909',
            email='joao@cliente.com.br',
        )

        # Alíquotas RTC 2026 para teste de IBS/CBS
        ClassificacaoTributariaRTC.objects.get_or_create(
            c_class_trib='000001',
            defaults={'cst': '000', 'descricao': 'Tributação integral', 'p_red_ibs': Decimal('0'), 'p_red_cbs': Decimal('0')},
        )
        TabelaAliquotaRTC.objects.get_or_create(
            ano_vigencia=2026,
            uf='PR',
            codigo_ibge_municipio='',
            defaults={'aliquota_cbs': Decimal('0.9000'), 'aliquota_ibs_uf': Decimal('0.1000'), 'aliquota_ibs_mun': Decimal('0.0000')},
        )

        # Produto para item PECA na OS
        self.unidade = Unidade.objects.create(nome='Unidade', simbolo='UN')
        self.divisao = Divisao.objects.create(codigo='1', nome='Peças')
        self.marca = Marca.objects.create(nome='Bosch')
        self.ncm = NCM.objects.create(ncm='87088000', nome='Filtro', descricao='Filtro automotivo')
        self.produto = Produto.objects.create(
            nome='Filtro de Óleo',
            unidade_venda=self.unidade,
            divisao=self.divisao,
            marca=self.marca,
            ncm=self.ncm,
            preco_venda=Decimal('60.00'),
        )

        # Ordem de Serviço mista (PECA + SERVICO)
        self.os = OrdemServico.objects.create(
            pessoa=self.cliente_pessoa,
            equipamento_tipo='VEICULO',
            placa='ABC1D23',
            marca='Fiat',
            modelo='Strada',
            defeito_relatado='Troca de óleo e revisão de freios',
            situacao='CONCLUIDA',
        )
        ItemOrdemServico.objects.create(
            ordem_servico=self.os,
            tipo='PECA',
            produto=self.produto,
            descricao='Filtro de Óleo',
            quantidade=Decimal('2.00'),
            vr_unitario=Decimal('60.00'),
            vr_total=Decimal('120.00'),
        )
        ItemOrdemServico.objects.create(
            ordem_servico=self.os,
            tipo='SERVICO',
            descricao='Mão de obra troca de óleo e revisão',
            servico_fiscal=self.servico_fiscal,
            quantidade=Decimal('1.00'),
            vr_unitario=Decimal('250.00'),
            vr_total=Decimal('250.00'),
        )
        ItemOrdemServico.objects.create(
            ordem_servico=self.os,
            tipo='SERVICO',
            descricao='Alinhamento (garantia - não cobrar)',
            quantidade=Decimal('1.00'),
            vr_unitario=Decimal('100.00'),
            vr_total=Decimal('100.00'),
            coberto_garantia=True,
        )

    def test_01_calculo_tributos_iss_retencoes_e_reforma(self):
        nfse = NFSe(
            empresa=self.empresa,
            tomador=self.cliente_pessoa,
            serie_dps='1',
            numero_dps=1,
            id_dps=gerar_id_dps('4101101', '05297851000161', '1', 1),
            data_competencia=date(2026, 6, 15),
            codigo_municipio_prestacao='4101101',
            valor_servicos=Decimal('1000.00'),
            valor_desconto=Decimal('100.00'),
            aliquota_iss=Decimal('3.00'),
            iss_retido=True,
            valor_ir=Decimal('13.50'),
            valor_inss=Decimal('99.00'),
        )
        calcular_tributos_nfse(nfse, self.servico_fiscal, ano_referencia=2026)

        self.assertEqual(nfse.base_calculo, Decimal('900.00'))
        self.assertEqual(nfse.valor_iss, Decimal('27.00'))
        # Líquido = 900 - 27 (ISS retido) - 13.50 (IR) - 99.00 (INSS) = 760.50
        self.assertEqual(nfse.valor_liquido, Decimal('760.50'))
        # IBS/CBS 2026 (0.10% IBS UF + 0.90% CBS sobre 900.00 no SN)
        self.assertEqual(nfse.valor_ibs, Decimal('0.90'))
        self.assertEqual(nfse.valor_cbs, Decimal('8.10'))

    def test_02_criar_nfse_da_os_separa_servicos_de_pecas(self):
        nfse = NFSeService.criar_nfse_da_os(self.os.pk_chave)

        # Apenas R$ 250,00 (exclui R$ 120 de peças e R$ 100 de serviço em garantia)
        self.assertEqual(nfse.valor_servicos, Decimal('250.00'))
        self.assertEqual(nfse.c_trib_nac, '140101')
        self.assertEqual(nfse.codigo_municipio_prestacao, '4101101')
        self.assertIn('Mão de obra troca de óleo', nfse.discriminacao)
        self.assertNotIn('Filtro de Óleo', nfse.discriminacao)
        self.assertNotIn('garantia', nfse.discriminacao)

        # Bloqueia duplicidade se já autorizada
        nfse.status = 'AUTORIZADO'
        nfse.numero_nfse = '202600001'
        nfse.save()
        with self.assertRaises(ValueError):
            NFSeService.criar_nfse_da_os(self.os.pk_chave)

    def test_03_xml_dps_assinatura_xmldsig_e_gzip(self):
        nfse = NFSeService.criar_nfse_da_os(self.os.pk_chave)
        dps_bytes = build_dps_xml(nfse)
        dps_el = etree.fromstring(dps_bytes)

        inf_dps = dps_el.find(f'{{{NS_NFSE}}}infDPS')
        self.assertIsNotNone(inf_dps)
        self.assertEqual(inf_dps.get('Id'), nfse.id_dps)
        self.assertEqual(len(nfse.id_dps), 45)  # "DPS" + 42 dígitos

        # Verifica assinatura XMLDSig e validação no XSD oficial v1.02
        key, cert = _gerar_chave_e_cert_teste()
        xml_assinado_bytes = assinar_xml_nfse(dps_bytes, tag_alvo='infDPS', private_key=key, certificate=cert)
        ok_xsd, errs_xsd = validar_xml_nfse(xml_assinado_bytes, 'DPS_v1.02.xsd')
        self.assertTrue(ok_xsd, f'Erros XSD DPS v1.02: {errs_xsd}')
        xml_assinado = xml_assinado_bytes.decode('utf-8')
        self.assertIn('<Signature', xml_assinado)
        self.assertIn(f'URI="#{nfse.id_dps}"', xml_assinado)

        # Verifica round-trip GZip + Base64
        b64 = compactar_xml_gzip_b64(xml_assinado_bytes)
        descompactado = descompactar_xml_gzip_b64(b64)
        self.assertEqual(descompactado, xml_assinado)

        # Verifica parse válido
        parsed = etree.fromstring(descompactado.encode('utf-8'))
        self.assertTrue(parsed.tag.endswith('DPS'))

    def test_04_evento_cancelamento_e101101_e_assinatura(self):
        nfse = NFSeService.criar_nfse_da_os(self.os.pk_chave)
        nfse.chave_acesso = '41011012205297851000161000000000000000000000000001'
        nfse.save()

        ped_bytes = build_evento_cancelamento_nfse(
            nfse, justificativa='Serviço cancelado a pedido do cliente', codigo_motivo='1'
        )
        ped_el = etree.fromstring(ped_bytes)
        inf_ped = ped_el.find(f'{{{NS_NFSE}}}infPedReg')
        self.assertIsNotNone(inf_ped)
        self.assertTrue(inf_ped.get('Id', '').startswith('PRE'))

        key, cert = _gerar_chave_e_cert_teste()
        xml_ev_bytes = assinar_xml_nfse(ped_bytes, tag_alvo='infPedReg', private_key=key, certificate=cert)
        ok_xsd, errs_xsd = validar_xml_nfse(xml_ev_bytes, 'pedRegEvento_v1.02.xsd')
        self.assertTrue(ok_xsd, f'Erros XSD Evento v1.02: {errs_xsd}')
        xml_evento = xml_ev_bytes.decode('utf-8')
        self.assertIn('e101101', xml_evento)
        self.assertIn('<Signature', xml_evento)

    def test_05_danfse_pdf_local(self):
        nfse = NFSeService.criar_nfse_da_os(self.os.pk_chave)
        nfse.status = 'AUTORIZADO'
        nfse.numero_nfse = '20260000042'
        nfse.chave_acesso = '41011012205297851000161000000000000000000000000042'
        nfse.save()

        pdf_bytes = gerar_danfse_local_pdf(nfse)
        self.assertTrue(pdf_bytes.startswith(b'%PDF'))
        self.assertGreater(len(pdf_bytes), 1500)

    def test_06_views_nfse_e_integracao_os(self):
        # OS detail exibe botão de Emitir NFS-e Serviços
        resp_os = self.client.get(reverse('servicos:os_detail', args=[self.os.pk_chave]))
        self.assertEqual(resp_os.status_code, 200)
        self.assertContains(resp_os, 'Emitir NFS-e Serviços')

        # POST na view nfse_da_os gera NFS-e e redireciona para detalhe
        resp_post = self.client.post(
            reverse('fiscal:nfse_da_os', args=[self.os.pk_chave]),
            {'servico_fiscal_id': str(self.servico_fiscal.pk)},
        )
        self.assertEqual(resp_post.status_code, 302)
        nfse = NFSe.objects.filter(ordem_servico=self.os).first()
        self.assertIsNotNone(nfse)

        # Lista, detalhe, DANFSE PDF e XML
        self.assertEqual(self.client.get(reverse('fiscal:nfse_list')).status_code, 200)
        self.assertEqual(self.client.get(reverse('fiscal:nfse_detail', args=[nfse.pk])).status_code, 200)
        resp_pdf = self.client.get(reverse('fiscal:nfse_danfse', args=[nfse.pk]))
        self.assertEqual(resp_pdf.status_code, 200)
        self.assertEqual(resp_pdf['Content-Type'], 'application/pdf')
        self.assertTrue(resp_pdf.content.startswith(b'%PDF'))

        # Agora OS detail exibe card da NFS-e gerada
        resp_os2 = self.client.get(reverse('servicos:os_detail', args=[self.os.pk_chave]))
        self.assertContains(resp_os2, 'Abrir NFS-e')

    def test_07_modo_mei_emissao_assistida_e_importacao_xml_portal(self):
        from django.core.files.uploadedfile import SimpleUploadedFile

        nfse = NFSeService.criar_nfse_da_os(self.os.pk_chave)
        # Sem certificado digital cadastrado na empresa, tela exibe botão e painel Modo MEI
        resp_det = self.client.get(reverse('fiscal:nfse_detail', args=[nfse.pk]))
        self.assertEqual(resp_det.status_code, 200)
        self.assertContains(resp_det, 'Emitir no Portal gov.br (MEI)')
        self.assertContains(resp_det, 'Modo MEI / Emissão Assistida')

        # Importa XML baixado do Portal Nacional da NFS-e
        xml_portal = (
            b'<?xml version="1.0" encoding="utf-8"?>'
            b'<NFSe xmlns="http://www.sped.fazenda.gov.br/nfse" versao="1.02">'
            b'<infNFSe Id="NFS41011012259684926000196000000000003026113514896323">'
            b'<nNFSe>30</nNFSe><cVerif>ABC123</cVerif>'
            b'</infNFSe></NFSe>'
        )
        uploaded = SimpleUploadedFile('nfse_30.xml', xml_portal, content_type='application/xml')
        resp_imp = self.client.post(
            reverse('fiscal:nfse_importar_portal', args=[nfse.pk]),
            {'xml_nfse': uploaded},
        )
        self.assertEqual(resp_imp.status_code, 302)
        nfse.refresh_from_db()
        self.assertEqual(nfse.status, 'AUTORIZADO')
        self.assertEqual(nfse.numero_nfse, '30')
        self.assertEqual(nfse.chave_acesso, '41011012259684926000196000000000003026113514896323')
        self.assertEqual(nfse.codigo_verificacao, 'ABC123')

        # Testa também confirmação manual (número + chave) sem subir XML
        nfse2 = NFSeService.criar_nfse_da_os(self.os.pk_chave) if False else NFSe.objects.create(
            empresa=self.empresa,
            tomador=self.cliente_pessoa,
            serie_dps='1',
            numero_dps=99,
            id_dps=gerar_id_dps('4101101', '05297851000161', '1', 99),
            data_competencia=date(2026, 12, 19),
            valor_servicos=Decimal('100.00'),
            valor_liquido=Decimal('100.00'),
            discriminacao='Servico teste MEI',
        )
        resp_man = self.client.post(
            reverse('fiscal:nfse_importar_portal', args=[nfse2.pk]),
            {'numero_nfse': '31', 'chave_acesso': '41011012259684926000196000000000003126120000000001'},
        )
        self.assertEqual(resp_man.status_code, 302)
        nfse2.refresh_from_db()
        self.assertEqual(nfse2.status, 'AUTORIZADO')
        self.assertEqual(nfse2.numero_nfse, '31')
