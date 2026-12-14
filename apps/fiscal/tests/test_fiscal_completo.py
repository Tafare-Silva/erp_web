"""
Suíte automatizada completa do módulo fiscal:
- Motor de cálculo (Simples Nacional, Lucro Presumido, Lucro Real, ST, FCP, DIFAL, IPI, PIS/COFINS)
- Reforma Tributária (NT 2025.002 — IBS UF/Mun, CBS, IS, reduções, totais IBSCBSTot/ISTot/vNFTot)
- Geração XML v4.00 + Assinatura XMLDSig real + Validação XSD oficial (PL_010i)
- NF-e (55), NFC-e (65) Online, NFC-e Contingência Off-line (tpEmis=9), Cancelamento, CC-e, Inutilização e nfeProc
- Impressão DANFE-NFC-e térmico 80mm com QR Code
- Segurança de credenciais e classificação de cStat
"""

from datetime import datetime, timedelta, timezone as dt_timezone
from decimal import Decimal

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import pkcs12
from cryptography.x509.oid import NameOID
from django.core.files.base import ContentFile
from django.test import TestCase
from django.utils import timezone
from lxml import etree

from apps.cadastros.models import (
    Cidade,
    Divisao,
    Empresa,
    EnderecoPessoa,
    Estado,
    ItemMovimentacaoEstoque,
    Marca,
    MovimentacaoEstoque,
    NCM,
    Pessoa,
    Produto,
    TipoPagamento,
    Unidade,
)
from apps.fiscal.engine.calculator import (
    calcular_item_tributos,
    ratear_valores_acessorios,
    recalcular_totais_nfe,
)
from apps.fiscal.impressao.danfe_nfce import gerar_danfe_nfce_pdf
from apps.fiscal.models import (
    CertificadoDigital,
    ClassificacaoTributariaRTC,
    NFe,
    NFeItem,
    NFePagamento,
    TabelaAliquotaRTC,
)
from apps.fiscal.security import ENC_PREFIX, criptografar_segredo, descriptografar_segredo
from apps.fiscal.sefaz.client import classificar_cstat_autorizacao
from apps.fiscal.sefaz.operations import gerar_e_assinar_nfe, montar_envi_nfe
from apps.fiscal.services import NFeService
from apps.fiscal.xml.builder_eventos import (
    build_evento_cancelamento,
    build_evento_cce,
    build_inutilizacao,
    wrap_env_evento,
)
from apps.fiscal.xml.signer import assinar_xml, montar_nfe_proc
from apps.fiscal.xml.validator import validar_xml


def _criar_pfx_teste(senha: str = 'teste123') -> bytes:
    """Gera um certificado PFX/P12 RSA-2048 autoassinado em memória para testes de assinatura XMLDSig."""
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = issuer = x509.Name([
        x509.NameAttribute(NameOID.COUNTRY_NAME, 'BR'),
        x509.NameAttribute(NameOID.ORGANIZATION_NAME, 'EMPRESA TESTE LTDA'),
        x509.NameAttribute(NameOID.COMMON_NAME, 'EMPRESA TESTE:12345678000199'),
    ])
    now = datetime.now(dt_timezone.utc)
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
    return pkcs12.serialize_key_and_certificates(
        name=b'teste',
        key=key,
        cert=cert,
        cas=None,
        encryption_algorithm=serialization.BestAvailableEncryption(senha.encode('utf-8')),
    )


class FiscalModuloCompletoTest(TestCase):

    @classmethod
    def setUpTestData(cls):
        cls.uf_pr = Estado.objects.create(uf='PR', nome='Paraná', codigo_ibge=41)
        cls.uf_sp = Estado.objects.create(uf='SP', nome='São Paulo', codigo_ibge=35)
        cls.cid_curitiba = Cidade.objects.create(codigo_ibge=4106902, nome='Curitiba', estado=cls.uf_pr)
        cls.cid_sp = Cidade.objects.create(codigo_ibge=3550308, nome='São Paulo', estado=cls.uf_sp)

        cls.un = Unidade.objects.create(simbolo='UN', nome='Unidade')
        cls.divisao = Divisao.objects.create(codigo='1', nome='Informática')
        cls.marca = Marca.objects.create(nome='BlanjosTech')
        cls.ncm = NCM.objects.create(ncm='84713012', nome='Notebook', descricao='Computador portátil')

        # Tabelas Reforma Tributária (NT 2025.002)
        ClassificacaoTributariaRTC.objects.create(
            cst='000', c_class_trib='000001',
            descricao='Tributação integral IBS/CBS',
            p_red_ibs=Decimal('0'), p_red_cbs=Decimal('0'), ind_tributado=True,
        )
        ClassificacaoTributariaRTC.objects.create(
            cst='200', c_class_trib='200003',
            descricao='Redução de 60% IBS/CBS',
            p_red_ibs=Decimal('60'), p_red_cbs=Decimal('60'), ind_tributado=True,
        )
        TabelaAliquotaRTC.objects.create(
            ano_vigencia=2026, uf='PR', codigo_ibge_municipio='',
            aliquota_cbs=Decimal('0.9000'), aliquota_ibs_uf=Decimal('0.1000'), aliquota_ibs_mun=Decimal('0.0000'),
        )
        TabelaAliquotaRTC.objects.create(
            ano_vigencia=2026, uf='', codigo_ibge_municipio='',
            aliquota_cbs=Decimal('0.9000'), aliquota_ibs_uf=Decimal('0.1000'), aliquota_ibs_mun=Decimal('0.0000'),
        )

        # Empresa Emitente PR
        cls.pessoa_emit = Pessoa.objects.create(
            nome='BLANJOS COMERCIO DE TECNOLOGIA LTDA',
            nome_fantasia='BLANJOS ERP',
            cpf_cnpj='12345678000199',
            rg_ie='9012345678',
            tipo_pessoa='J',
            indicador_ie='1',
        )
        EnderecoPessoa.objects.create(
            pessoa=cls.pessoa_emit,
            logradouro='Rua XV de Novembro',
            numero='1000',
            bairro='Centro',
            cep='80020310',
            cidade=cls.cid_curitiba,
        )
        cls.empresa = Empresa.objects.create(
            pessoa=cls.pessoa_emit,
            nome_fantasia='BLANJOS ERP',
            uf_web_service_nfe='PR',
            ambiente_destino='H',
            crt_nfe=1,
            regime_tributacao_federal=0,
            cidade_sede=cls.cid_curitiba,
            csc='1234567890ABCDEF1234567890ABCDEF',
            csc_id='000001',
            habilitar_reforma_tributaria=True,
            aliquota_credito_sn=Decimal('2.50'),
        )

        # Certificado A1 de teste
        pfx_bytes = _criar_pfx_teste('senha_secreta_123')
        cls.cert = CertificadoDigital.objects.create(
            empresa=cls.empresa,
            tipo='A1',
            arquivo=ContentFile(pfx_bytes, name='cert_teste.pfx'),
            senha='senha_secreta_123',
            validade_inicio=timezone.now().date() - timedelta(days=1),
            validade_fim=timezone.now().date() + timedelta(days=365),
            emissor='AC Teste',
            cnpj='12345678000199',
            ativo=True,
        )
        cls.empresa.certificado_digital = cls.cert
        cls.empresa.save(update_fields=['certificado_digital'])

        # Cliente PR e Cliente SP (não contribuinte p/ DIFAL)
        cls.cliente_pr = Pessoa.objects.create(
            nome='CLIENTE PARANA LTDA',
            cpf_cnpj='98765432000188',
            rg_ie='9087654321',
            tipo_pessoa='J',
            indicador_ie='1',
            consumidor_final=False,
        )
        EnderecoPessoa.objects.create(
            pessoa=cls.cliente_pr,
            logradouro='Av Batel',
            numero='500',
            bairro='Batel',
            cep='80420090',
            cidade=cls.cid_curitiba,
        )

        cls.cliente_sp_pf = Pessoa.objects.create(
            nome='JOAO DA SILVA CONSUMIDOR',
            cpf_cnpj='12345678901',
            tipo_pessoa='F',
            indicador_ie='9',
            consumidor_final=True,
        )
        EnderecoPessoa.objects.create(
            pessoa=cls.cliente_sp_pf,
            logradouro='Av Paulista',
            numero='1500',
            bairro='Bela Vista',
            cep='01310100',
            cidade=cls.cid_sp,
        )

        # Produto padrão
        cls.produto = Produto.objects.create(
            nome='Notebook Pro 15',
            divisao=cls.divisao,
            marca=cls.marca,
            ncm=cls.ncm,
            unidade_venda=cls.un,
            origem='0',
            cfop_venda_estadual='5102',
            cfop_venda_interestadual='6102',
            aliquota_icms=Decimal('19.50'),
            cst_ibs_cbs='000',
            c_class_trib='000001',
        )

    def _criar_nfe_base(self, modelo='55', numero=1, destinatario=None, crt=1, regime=0, id_dest=1, consumo_final=True):
        self.empresa.crt_nfe = crt
        self.empresa.regime_tributacao_federal = regime
        self.empresa.save(update_fields=['crt_nfe', 'regime_tributacao_federal'])

        agora = timezone.now()
        chave = NFeService.gerar_chave_acesso(
            self.empresa, agora.year, agora.month,
            self.empresa.pessoa.cpf_cnpj, modelo, 1, numero, 1, '12345678'
        )
        return NFe.objects.create(
            empresa=self.empresa,
            destinatario=destinatario,
            modelo=modelo,
            serie=1,
            numero=numero,
            chave_acesso=chave,
            natureza_operacao='VENDA DE MERCADORIA',
            id_dest=id_dest,
            finalidade=1,
            consumo_final=consumo_final,
            presenca_comprador=1,
            status='VALIDADO',
            data_emissao=agora,
        )

    def test_criptografia_senha_certificado(self):
        self.assertTrue(self.cert.senha.startswith(ENC_PREFIX))
        self.assertEqual(self.cert.senha_texto, 'senha_secreta_123')
        # Retrocompatibilidade com texto plano legado
        self.assertEqual(descriptografar_segredo('legado123'), 'legado123')
        enc = criptografar_segredo('nova_senha')
        self.assertEqual(descriptografar_segredo(enc), 'nova_senha')

    def test_classificacao_cstat_sefaz(self):
        self.assertEqual(classificar_cstat_autorizacao('100'), 'AUTORIZADO')
        self.assertEqual(classificar_cstat_autorizacao('150'), 'AUTORIZADO')
        self.assertEqual(classificar_cstat_autorizacao('110'), 'DENEGADO')
        self.assertEqual(classificar_cstat_autorizacao('302'), 'DENEGADO')
        self.assertEqual(classificar_cstat_autorizacao('103'), 'ENVIADO')
        self.assertEqual(classificar_cstat_autorizacao('539'), 'REJEITADO')

    def test_nfe_simples_nacional_com_reforma_tributaria_valida_xsd(self):
        nfe = self._criar_nfe_base(modelo='55', numero=101, destinatario=self.cliente_pr, crt=1, regime=0)
        item = NFeItem.objects.create(
            nfe=nfe, produto=self.produto, numero_item=1,
            codigo_produto='PROD01', ean='SEM GTIN', nome='Notebook Pro 15',
            ncm='84713012', cfop='5102', unidade='UN',
            quantidade=Decimal('2.0000'), valor_unitario=Decimal('1000.0000'), valor_total=Decimal('2000.00'),
        )
        calcular_item_tributos(nfe, item, ano_referencia=2026)
        item.save()
        recalcular_totais_nfe(nfe, itens=[item], salvar=True)
        NFePagamento.objects.create(nfe=nfe, forma_pagamento=17, valor=nfe.valor_total)

        # Verifica cálculo SN + Reforma Tributária (CBS 0.9% = 18.00, IBS UF 0.1% = 2.00)
        self.assertEqual(item.csosn, '102')
        self.assertEqual(item.cst_pis, '49')
        self.assertEqual(item.valor_cbs, Decimal('18.00'))
        self.assertEqual(item.valor_ibs_uf, Decimal('2.00'))
        self.assertEqual(nfe.valor_cbs, Decimal('18.00'))
        self.assertEqual(nfe.valor_ibs, Decimal('2.00'))
        self.assertEqual(nfe.valor_nf_tot, Decimal('2020.00'))

        # Gera XML, assina e valida contra XSD oficial PL_010i (NFe + enviNFe)
        xml_assinado = gerar_e_assinar_nfe(nfe, validar_xsd=True)
        lote_xml = montar_envi_nfe(xml_assinado, id_lote=nfe.pk, sincrono=True, validar_xsd=True)
        self.assertIn(b'<IBSCBS>', xml_assinado)
        self.assertIn(b'<IBSCBSTot>', xml_assinado)
        self.assertIn(b'<vNFTot>2020.00</vNFTot>', xml_assinado)
        self.assertIn(b'<Signature', xml_assinado)
        self.assertTrue(len(lote_xml) > 500)

        # Verifica que <Signature> é filho direto de <NFe> (não dentro de <infNFe>)
        root = etree.fromstring(xml_assinado)
        ns = {'ds': 'http://www.w3.org/2000/09/xmldsig#', 'ns': 'http://www.portalfiscal.inf.br/nfe'}
        self.assertIsNotNone(root.find('ds:Signature', ns))
        self.assertIsNone(root.find('ns:infNFe/ds:Signature', ns))

    def test_nfe_lucro_real_interestadual_difal_ipi_reducao_rtc_valida_xsd(self):
        prod_esp = Produto.objects.create(
            nome='Equipamento Medico Especial',
            divisao=self.divisao,
            marca=self.marca,
            ncm=self.ncm,
            unidade_venda=self.un,
            origem='0',
            cst_icms='00',
            cfop_venda_interestadual='6108',
            aliquota_icms=Decimal('12.00'),
            cst_ipi='50',
            c_enq_ipi='999',
            aliquota_ipi=Decimal('5.00'),
            cst_ibs_cbs='200',
            c_class_trib='200003',  # Redução 60% IBS/CBS
            cst_is='000',
            c_class_trib_is='000001',
            aliquota_is=Decimal('2.0000'),
        )
        nfe = self._criar_nfe_base(
            modelo='55', numero=102, destinatario=self.cliente_sp_pf,
            crt=3, regime=2, id_dest=2, consumo_final=True,
        )
        item = NFeItem.objects.create(
            nfe=nfe, produto=prod_esp, numero_item=1,
            codigo_produto='MED01', ean='SEM GTIN', nome='Equipamento Medico Especial',
            ncm='84713012', cfop='6108', unidade='UN',
            quantidade=Decimal('1.0000'), valor_unitario=Decimal('1000.0000'), valor_total=Decimal('1000.00'),
        )
        ratear_valores_acessorios([item], frete_total=Decimal('50.00'), desconto_total=Decimal('20.00'))
        calcular_item_tributos(nfe, item, ano_referencia=2026)
        item.save()
        recalcular_totais_nfe(nfe, itens=[item], salvar=True)
        NFePagamento.objects.create(nfe=nfe, forma_pagamento=15, valor=nfe.valor_total)

        # Verifica IPI, ICMS, DIFAL (SP 18% - PR->SP 12% = 6%), PIS/COFINS Lucro Real e IS + IBS/CBS reduzido
        self.assertGreater(item.valor_ipi, Decimal('0'))
        self.assertGreater(item.valor_icms, Decimal('0'))
        self.assertGreater(item.valor_icms_uf_dest, Decimal('0'))
        self.assertEqual(item.cst_pis, '01')
        self.assertEqual(item.aliquota_pis, Decimal('1.6500'))
        self.assertEqual(item.aliquota_cofins, Decimal('7.6000'))
        self.assertGreater(item.valor_is, Decimal('0'))
        self.assertEqual(item.reducao_cbs, Decimal('60.0000'))

        # Validação XSD PL_010i completa (incluindo IPI, ICMSUFDest, IS, IBSCBS com gRed, ISTot, IBSCBSTot)
        xml_assinado = gerar_e_assinar_nfe(nfe, validar_xsd=True)
        self.assertIn(b'<ICMSUFDest>', xml_assinado)
        self.assertIn(b'<IPI>', xml_assinado)
        self.assertIn(b'<IS>', xml_assinado)
        self.assertIn(b'<gRed>', xml_assinado)
        self.assertIn(b'<ISTot>', xml_assinado)

    def test_nfce_pr_online_sem_destinatario_e_danfe_termico(self):
        nfe = self._criar_nfe_base(modelo='65', numero=201, destinatario=None, crt=1, regime=0, id_dest=1)
        item = NFeItem.objects.create(
            nfe=nfe, produto=self.produto, numero_item=1,
            codigo_produto='PDV01', ean='SEM GTIN', nome='Mouse USB',
            ncm='84713012', cfop='5102', unidade='UN',
            quantidade=Decimal('1.0000'), valor_unitario=Decimal('80.0000'), valor_total=Decimal('80.00'),
        )
        calcular_item_tributos(nfe, item, ano_referencia=2026)
        item.save()
        recalcular_totais_nfe(nfe, itens=[item], salvar=True)
        nfe.valor_troco = Decimal('20.00')
        nfe.save(update_fields=['valor_troco'])
        NFePagamento.objects.create(nfe=nfe, forma_pagamento=1, valor=Decimal('100.00'))

        xml_assinado = gerar_e_assinar_nfe(nfe, validar_xsd=True)
        self.assertIn(b'<infNFeSupl>', xml_assinado)
        self.assertIn(b'fazenda.pr.gov.br/nfce/qrcode', xml_assinado)
        self.assertNotIn(b'<dest>', xml_assinado)
        self.assertIn(b'<vTroco>20.00</vTroco>', xml_assinado)

        # Testa geração do DANFE-NFC-e térmico 80mm com QR Code
        nfe.xml_enviado = xml_assinado.decode('utf-8')
        pdf_bytes = gerar_danfe_nfce_pdf(nfe)
        self.assertTrue(pdf_bytes.startswith(b'%PDF'))
        self.assertGreater(len(pdf_bytes), 2000)

    def test_nfce_pr_contingencia_offline_valida_xsd(self):
        nfe = self._criar_nfe_base(modelo='65', numero=202, destinatario=None, crt=1, regime=0, id_dest=1)
        item = NFeItem.objects.create(
            nfe=nfe, produto=self.produto, numero_item=1,
            codigo_produto='PDV02', ean='SEM GTIN', nome='Teclado USB',
            ncm='84713012', cfop='5102', unidade='UN',
            quantidade=Decimal('1.0000'), valor_unitario=Decimal('120.0000'), valor_total=Decimal('120.00'),
        )
        calcular_item_tributos(nfe, item, ano_referencia=2026)
        item.save()
        recalcular_totais_nfe(nfe, itens=[item], salvar=True)
        NFePagamento.objects.create(nfe=nfe, forma_pagamento=1, valor=Decimal('120.00'))

        nfe_cont = NFeService.emitir_nfce_contingencia(
            nfe.pk, 'Sem acesso a internet no caixa PDV 01'
        )
        self.assertEqual(nfe_cont.status, 'CONTINGENCIA')
        self.assertEqual(nfe_cont.tipo_emissao, 9)
        self.assertTrue(nfe_cont.em_contingencia)
        # Valida novamente o XML salvo em contingência contra nfe_v4.00.xsd
        validar_xml(nfe_cont.xml_enviado, tipo='nfe')
        self.assertIn('<dhCont>', nfe_cont.xml_enviado)
        self.assertIn('<xJust>', nfe_cont.xml_enviado)

    def test_eventos_cancelamento_cce_inutilizacao_e_nfeproc_validam_xsd(self):
        nfe = self._criar_nfe_base(modelo='55', numero=103, destinatario=self.cliente_pr, crt=1, regime=0)
        nfe.protocolo = '141260000123456'
        nfe.status = 'AUTORIZADO'
        nfe.save(update_fields=['protocolo', 'status'])
        item = NFeItem.objects.create(
            nfe=nfe, produto=self.produto, numero_item=1,
            codigo_produto='PROD03', ean='SEM GTIN', nome='Cabo HDMI',
            ncm='84713012', cfop='5102', unidade='UN',
            quantidade=Decimal('1.0000'), valor_unitario=Decimal('50.0000'), valor_total=Decimal('50.00'),
        )
        calcular_item_tributos(nfe, item, ano_referencia=2026)
        item.save()
        recalcular_totais_nfe(nfe, itens=[item], salvar=True)
        NFePagamento.objects.create(nfe=nfe, forma_pagamento=1, valor=nfe.valor_total)

        # 1. Cancelamento (110111)
        xml_canc = build_evento_cancelamento(nfe, 'Cancelamento de teste em ambiente de homologacao')
        xml_canc_ass = assinar_xml(xml_canc, empresa=self.empresa, tag_alvo='infEvento')
        lote_canc = wrap_env_evento(xml_canc_ass, id_lote=1)
        validar_xml(lote_canc, tipo='envEventoCancNFe')

        # 2. Carta de Correção (110110)
        xml_cce = build_evento_cce(nfe, 'Correcao do endereco de entrega conforme pedido do cliente')
        xml_cce_ass = assinar_xml(xml_cce, empresa=self.empresa, tag_alvo='infEvento')
        lote_cce = wrap_env_evento(xml_cce_ass, id_lote=2)
        validar_xml(lote_cce, tipo='envCCe')

        # 3. Inutilização (inutNFe v4.00)
        xml_inut = build_inutilizacao(
            self.empresa, '55', 1, 2026, 500, 505,
            'Quebra de sequencia numerica durante testes de homologacao'
        )
        xml_inut_ass = assinar_xml(xml_inut, empresa=self.empresa, tag_alvo='infInut')
        validar_xml(xml_inut_ass, tipo='inutNFe')

        # 4. nfeProc (procNFe_v4.00.xsd)
        xml_nfe_ass = gerar_e_assinar_nfe(nfe, validar_xsd=True)
        prot_mock = (
            '<protNFe xmlns="http://www.portalfiscal.inf.br/nfe" versao="4.00">'
            '<infProt><tpAmb>2</tpAmb><verAplic>PR-v4_9_25</verAplic>'
            f'<chNFe>{nfe.chave_acesso}</chNFe>'
            '<dhRecbto>2026-12-12T19:30:00-03:00</dhRecbto>'
            '<nProt>141260000123456</nProt>'
            '<digVal>AAAAAAAAAAAAAAAAAAAAAAAAAAA=</digVal>'
            '<cStat>100</cStat><xMotivo>Autorizado o uso da NF-e</xMotivo>'
            '</infProt></protNFe>'
        )
        nfe_proc = montar_nfe_proc(xml_nfe_ass, prot_mock)
        validar_xml(nfe_proc, tipo='procNFe')

    def test_criar_nfe_e_nfce_da_venda_desconto_pagamentos_e_bloqueio_duplicidade(self):
        consumidor_sem_doc = Pessoa.objects.create(
            nome='CONSUMIDOR BALCAO',
            cpf_cnpj=None,
            tipo_pessoa='F',
            consumidor_final=True,
        )
        tp_dinheiro = TipoPagamento.objects.create(
            tipo_pagamento='DINHEIRO',
            nome='Dinheiro',
            forma_pagamento_nfe=1,
        )
        mov = MovimentacaoEstoque.objects.create(
            pessoa=consumidor_sem_doc,
            tipo_movimento='VE',
            vr_total_bruto=Decimal('-200.00'),
            vr_desconto=Decimal('20.00'),
            vr_total_liquido=Decimal('-180.00'),
        )
        ItemMovimentacaoEstoque.objects.create(
            movimentacao=mov,
            produto=self.produto,
            quantidade=Decimal('-2.0000'),
            vr_unitario_bruto=Decimal('100.0000'),
            vr_total_bruto=Decimal('-200.00'),
            vr_total_liquido=Decimal('-200.00'),
        )

        # Emite NFC-e (65) com pagamento R$ 200,00 -> vNF=180.00, vTroco=20.00, sem <dest>
        nfce = NFeService.criar_nfe_da_venda(
            mov.pk_chave,
            modelo='65',
            pagamentos_pdv=[{'tipo': tp_dinheiro, 'liquido': Decimal('200.00')}],
        )
        self.assertEqual(nfce.modelo, '65')
        self.assertIsNone(nfce.destinatario)
        self.assertEqual(nfce.valor_total_produtos, Decimal('200.00'))
        self.assertEqual(nfce.valor_desconto, Decimal('20.00'))
        self.assertEqual(nfce.valor_total, Decimal('180.00'))
        self.assertEqual(nfce.valor_troco, Decimal('20.00'))
        self.assertEqual(nfce.pagamentos.count(), 1)
        gerar_e_assinar_nfe(nfce, validar_xsd=True)

        # Bloqueia emissão duplicada da mesma venda quando já está ENVIADO/AUTORIZADO/CONTINGENCIA
        nfce.status = 'AUTORIZADO'
        nfce.save(update_fields=['status'])
        with self.assertRaises(ValueError):
            NFeService.criar_nfe_da_venda(mov.pk_chave, modelo='65')

    def test_parser_entrada_xml_dvenc_impostos_completos_e_contas_a_pagar(self):
        from apps.cadastros.views.nfe_parser import NFEParser
        from apps.cadastros.models import LocalEstoque, TituloFinanceiro
        from apps.fiscal.models import NotaEntradaFiscal, NotaEntradaFiscalItem

        LocalEstoque.objects.get_or_create(local='LOJA', defaults={'descricao': 'Loja Principal'})
        xml_compra = '''<?xml version="1.0" encoding="UTF-8"?>
        <nfeProc xmlns="http://www.portalfiscal.inf.br/nfe" versao="4.00">
          <NFe>
            <infNFe Id="NFe41261212345678000199550010000005001123456789" versao="4.00">
              <ide>
                <cUF>41</cUF><cNF>12345678</cNF><natOp>VENDA MERCADORIA</natOp>
                <mod>55</mod><serie>1</serie><nNF>500</nNF>
                <dhEmi>2026-12-10T10:00:00-03:00</dhEmi><tpNF>1</tpNF>
              </ide>
              <emit>
                <CNPJ>99887766000155</CNPJ><xNome>FORNECEDOR TESTE SA</xNome>
                <enderEmit><UF>SP</UF></enderEmit>
              </emit>
              <det nItem="1">
                <prod>
                  <cProd>FORN01</cProd><cEAN>7891234567895</cEAN><xProd>PECA INDUSTRIAL</xProd>
                  <NCM>84713012</NCM><CEST>2105000</CEST><CFOP>6102</CFOP>
                  <uCom>UN</uCom><qCom>2.0000</qCom><vUnCom>500.0000</vUnCom><vProd>1000.00</vProd>
                </prod>
                <imposto>
                  <ICMS><ICMS00><orig>0</orig><CST>00</CST><modBC>3</modBC><vBC>1000.00</vBC><pICMS>12.00</pICMS><vICMS>120.00</vICMS></ICMS00></ICMS>
                  <IPI><cEnq>999</cEnq><IPITrib><CST>50</CST><vBC>1000.00</vBC><pIPI>5.00</pIPI><vIPI>50.00</vIPI></IPITrib></IPI>
                  <PIS><PISAliq><CST>01</CST><vBC>880.00</vBC><pPIS>1.65</pPIS><vPIS>14.52</vPIS></PISAliq></PIS>
                  <COFINS><COFINSAliq><CST>01</CST><vBC>880.00</vBC><pCOFINS>7.60</pCOFINS><vCOFINS>66.88</vCOFINS></COFINSAliq></COFINS>
                  <IBSCBS>
                    <CST>000</CST><cClassTrib>000001</cClassTrib>
                    <gIBSCBS>
                      <vBC>800.00</vBC>
                      <gIBSUF><pIBSUF>0.1000</pIBSUF><vIBSUF>0.80</vIBSUF></gIBSUF>
                      <gIBSMun><pIBSMun>0.0000</pIBSMun><vIBSMun>0.00</vIBSMun></gIBSMun>
                      <vIBS>0.80</vIBS>
                      <gCBS><pCBS>0.9000</pCBS><vCBS>7.20</vCBS></gCBS>
                    </gIBSCBS>
                  </IBSCBS>
                </imposto>
              </det>
              <total>
                <ICMSTot>
                  <vBC>1000.00</vBC><vICMS>120.00</vICMS><vICMSDeson>0.00</vICMSDeson>
                  <vFCP>0.00</vFCP><vBCST>0.00</vBCST><vST>0.00</vST><vFCPST>0.00</vFCPST>
                  <vFCPSTRet>0.00</vFCPSTRet><vProd>1000.00</vProd><vFrete>0.00</vFrete>
                  <vSeg>0.00</vSeg><vDesc>0.00</vDesc><vII>0.00</vII><vIPI>50.00</vIPI>
                  <vIPIDevol>0.00</vIPIDevol><vPIS>14.52</vPIS><vCOFINS>66.88</vCOFINS>
                  <vOutro>0.00</vOutro><vNF>1050.00</vNF>
                </ICMSTot>
                <IBSCBSTot>
                  <vBCIBSCBS>800.00</vBCIBSCBS>
                  <gIBS><gIBSUF><vDif>0.00</vDif><vDevTrib>0.00</vDevTrib><vIBSUF>0.80</vIBSUF></gIBSUF><gIBSMun><vDif>0.00</vDif><vDevTrib>0.00</vDevTrib><vIBSMun>0.00</vIBSMun></gIBSMun><vIBS>0.80</vIBS><vCredPres>0.00</vCredPres><vCredPresCondSus>0.00</vCredPresCondSus></gIBS>
                  <gCBS><vDif>0.00</vDif><vDevTrib>0.00</vDevTrib><vCBS>7.20</vCBS><vCredPres>0.00</vCredPres><vCredPresCondSus>0.00</vCredPresCondSus></gCBS>
                </IBSCBSTot>
              </total>
              <cobr>
                <dup><nDup>001</nDup><dVenc>2027-01-15</dVenc><vDup>525.00</vDup></dup>
                <dup><nDup>002</nDup><dVenc>2027-02-15</dVenc><vDup>525.00</vDup></dup>
              </cobr>
            </infNFe>
          </NFe>
        </nfeProc>'''

        dados = NFEParser(xml_compra).extrair_dados_nfe()
        self.assertEqual(len(dados['pagamentos']), 2)
        self.assertEqual(str(dados['pagamentos'][0]['vencimento']), '2027-01-15')
        self.assertEqual(str(dados['pagamentos'][1]['vencimento']), '2027-02-15')
        self.assertEqual(dados['totais']['total_icms'], Decimal('120.00'))
        self.assertEqual(dados['totais']['total_ibs'], Decimal('0.80'))
        self.assertEqual(dados['totais']['total_cbs'], Decimal('7.20'))

        item = dados['itens'][0]
        self.assertEqual(item['cst_icms'], '00')
        self.assertEqual(item['valor_icms'], Decimal('120.00'))
        self.assertEqual(item['valor_ipi'], Decimal('50.00'))
        self.assertEqual(item['valor_pis'], Decimal('14.52'))
        self.assertEqual(item['valor_cofins'], Decimal('66.88'))
        self.assertEqual(item['cst_ibs_cbs'], '000')
        self.assertEqual(item['valor_ibs'], Decimal('0.80'))
        self.assertEqual(item['valor_cbs'], Decimal('7.20'))
