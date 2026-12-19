"""
Testes automatizados de Busca Automática de NF-e na SEFAZ (DistribuicaoDFe),
descompactação de docZip (resNFe / nfeProc), Manifestação do Destinatário e telas.
"""

import base64
import gzip
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from apps.cadastros.models import Empresa, Pessoa
from apps.core.models import LogAuditoria
from apps.fiscal.models import ControleDistribuicaoDFe, NFeDestinada
from apps.fiscal.sefaz.distribuicao_dfe import (
    manifestar_destinatario,
    processar_retorno_dist_dfe,
)

User = get_user_model()


def _gzip_b64(xml_str: str) -> str:
    return base64.b64encode(gzip.compress(xml_str.encode('utf-8'))).decode('ascii')


class DistribuicaoDFeTest(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='dfe_tester', password='123', is_superuser=True, is_staff=True
        )
        self.client.force_login(self.user)

        self.pessoa_emp = Pessoa.objects.create(
            nome='LOJA DESTINATARIA LTDA',
            tipo_pessoa='J',
            cpf_cnpj='05297851000161',
        )
        self.empresa = Empresa.objects.create(
            pessoa=self.pessoa_emp,
            nome_fantasia='Loja Destinataria',
            ambiente_destino='H',
            uf_web_service_nfe='PR',
        )

        self.chave_res = '41261211222333000181550010000001011000001015'
        self.chave_proc = '41261299888777000166550010000002021000002028'

        self.xml_res = f"""<resNFe xmlns="http://www.portalfiscal.inf.br/nfe" versao="1.01">
            <chNFe>{self.chave_res}</chNFe>
            <CNPJ>11222333000181</CNPJ>
            <xNome>FORNECEDOR RESUMO LTDA</xNome>
            <IE>9012345678</IE>
            <dhEmi>2026-12-19T10:00:00-03:00</dhEmi>
            <tpNF>1</tpNF>
            <vNF>450.75</vNF>
            <digVal>abc=</digVal>
            <dhRecbto>2026-12-19T10:01:00-03:00</dhRecbto>
            <nProt>141260000000101</nProt>
            <cSitNFe>1</cSitNFe>
        </resNFe>"""

        self.xml_proc = f"""<nfeProc xmlns="http://www.portalfiscal.inf.br/nfe" versao="4.00">
            <NFe>
                <infNFe Id="NFe{self.chave_proc}" versao="4.00">
                    <ide><serie>1</serie><nNF>202</nNF><dhEmi>2026-12-19T11:30:00-03:00</dhEmi></ide>
                    <emit><CNPJ>99888777000166</CNPJ><xNome>DISTRIBUIDORA COMPLETA SA</xNome><IE>9087654321</IE></emit>
                    <total><ICMSTot><vNF>1250.00</vNF></ICMSTot></total>
                </infNFe>
            </NFe>
        </nfeProc>"""

        self.ret_dfe_xml = f"""<retDistDFeInt xmlns="http://www.portalfiscal.inf.br/nfe" versao="1.01">
            <tpAmb>2</tpAmb>
            <verAplic>1.0.0</verAplic>
            <cStat>138</cStat>
            <xMotivo>Documento localizado</xMotivo>
            <dhResp>2026-12-19T12:00:00-03:00</dhResp>
            <ultNSU>000000000000012</ultNSU>
            <maxNSU>000000000000012</maxNSU>
            <loteDistDFeInt>
                <docZip NSU="000000000000011" schema="resNFe_v1.01.xsd">{_gzip_b64(self.xml_res)}</docZip>
                <docZip NSU="000000000000012" schema="procNFe_v4.00.xsd">{_gzip_b64(self.xml_proc)}</docZip>
            </loteDistDFeInt>
        </retDistDFeInt>"""

    def test_01_processar_retorno_resnfe_e_procnfe_com_gzip(self):
        res = processar_retorno_dist_dfe(self.empresa, self.ret_dfe_xml)
        self.assertEqual(res['c_stat'], '138')
        self.assertEqual(res['novas'], 2)
        self.assertEqual(res['ult_nsu'], '000000000000012')

        controle = ControleDistribuicaoDFe.objects.get(empresa=self.empresa)
        self.assertEqual(controle.ultimo_nsu, '000000000000012')

        n_res = NFeDestinada.objects.get(empresa=self.empresa, chave_acesso=self.chave_res)
        self.assertEqual(n_res.nome_emitente, 'FORNECEDOR RESUMO LTDA')
        self.assertEqual(n_res.valor_total, Decimal('450.75'))
        self.assertEqual(n_res.numero_nf, '101')
        self.assertFalse(n_res.tem_xml_completo)

        n_proc = NFeDestinada.objects.get(empresa=self.empresa, chave_acesso=self.chave_proc)
        self.assertEqual(n_proc.nome_emitente, 'DISTRIBUIDORA COMPLETA SA')
        self.assertEqual(n_proc.valor_total, Decimal('1250.00'))
        self.assertTrue(n_proc.tem_xml_completo)

    def test_02_manifestacao_destinatario_ciencia_e_confirmacao(self):
        dfe = NFeDestinada.objects.create(
            empresa=self.empresa,
            chave_acesso=self.chave_res,
            nome_emitente='FORNECEDOR RESUMO LTDA',
            valor_total=Decimal('450.75'),
        )

        # Valida justificativa obrigatória em NAO_REALIZADA
        with self.assertRaises(ValueError):
            manifestar_destinatario(dfe, 'NAO_REALIZADA', justificativa='curta')

        ret_evento_xml = """<retEnvEvento xmlns="http://www.portalfiscal.inf.br/nfe" versao="1.00">
            <idLote>1</idLote>
            <tpAmb>2</tpAmb>
            <cStat>128</cStat>
            <xMotivo>Lote de Evento Processado</xMotivo>
            <retEvento versao="1.00">
                <infEvento>
                    <cStat>135</cStat>
                    <xMotivo>Evento registrado e vinculado a NF-e</xMotivo>
                    <nProt>891260000001234</nProt>
                </infEvento>
            </retEvento>
        </retEnvEvento>"""

        with patch('apps.fiscal.sefaz.distribuicao_dfe.assinar_xml', side_effect=lambda xml, **kw: xml), \
             patch('apps.fiscal.sefaz.distribuicao_dfe.SefazClient.enviar_soap', return_value=ret_evento_xml), \
             patch('apps.fiscal.sefaz.distribuicao_dfe.consultar_distribuicao_dfe') as mock_cons:
            res = manifestar_destinatario(dfe, 'CONFIRMACAO')

        self.assertEqual(res['c_stat'], '135')
        dfe.refresh_from_db()
        self.assertEqual(dfe.manifestacao, 'CONFIRMACAO')
        self.assertEqual(dfe.protocolo_manifestacao, '891260000001234')
        mock_cons.assert_called_once()
        self.assertTrue(
            LogAuditoria.objects.filter(modelo='NFeDestinada', objeto_id=str(dfe.pk)).exists()
        )

    def test_03_views_notas_destinadas_e_download_xml(self):
        with patch('apps.fiscal.sefaz.distribuicao_dfe._enviar_dist_dfe_soap', return_value=self.ret_dfe_xml):
            resp_buscar = self.client.post(reverse('fiscal:dfe_buscar_sefaz'))
        self.assertEqual(resp_buscar.status_code, 302)

        resp_list = self.client.get(reverse('fiscal:dfe_destinadas_list'))
        self.assertEqual(resp_list.status_code, 200)
        html = resp_list.content.decode('utf-8')
        self.assertIn('FORNECEDOR RESUMO LTDA', html)
        self.assertIn('DISTRIBUIDORA COMPLETA SA', html)

        n_proc = NFeDestinada.objects.get(empresa=self.empresa, chave_acesso=self.chave_proc)
        resp_xml = self.client.get(reverse('fiscal:dfe_baixar_xml', args=[n_proc.pk]))
        self.assertEqual(resp_xml.status_code, 200)
        self.assertIn('application/xml', resp_xml['Content-Type'])
        self.assertIn('DISTRIBUIDORA COMPLETA SA', resp_xml.content.decode('utf-8'))
