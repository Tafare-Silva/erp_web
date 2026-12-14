"""
Cliente SOAP 1.2 com mTLS (Certificado Digital A1) para comunicação direta com os WebServices da SEFAZ.
"""

import logging
import os
import re
import tempfile
from contextlib import contextmanager

from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat
from django.conf import settings
from requests import Session
import urllib3

from apps.fiscal.xml.signer import carregar_certificado_empresa
from .endpoints import SOAP_NS

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

logger = logging.getLogger(__name__)

# Códigos cStat oficiais SEFAZ (Manual de Orientação do Contribuinte)
CSTATS_AUTORIZADO = {'100', '150'}
CSTATS_DENEGADO = {'110', '301', '302', '303'}
CSTATS_LOTE_RECEBIDO = {'103', '104', '105'}
CSTATS_EVENTO_OK = {'135', '136', '155'}
CSTATS_INUTILIZACAO_OK = {'102'}


def classificar_cstat_autorizacao(c_stat: str) -> str:
    """Mapeia o código cStat retornado pela SEFAZ para o status interno do model NFe."""
    c_stat = str(c_stat or '').strip()
    if c_stat in CSTATS_AUTORIZADO:
        return 'AUTORIZADO'
    if c_stat in CSTATS_DENEGADO:
        return 'DENEGADO'
    if c_stat in CSTATS_LOTE_RECEBIDO:
        return 'ENVIADO'
    return 'REJEITADO'


def limpar_xml_soap(xml_data: bytes | str) -> str:
    xml_str = xml_data.decode('utf-8') if isinstance(xml_data, bytes) else str(xml_data)
    xml_str = xml_str.lstrip('\ufeff')
    if '?>' in xml_str:
        xml_str = xml_str.split('?>', 1)[1]
    xml_str = re.sub(r'>\s+<', '><', xml_str)
    return xml_str.strip()


class SefazClient:
    """Cliente HTTP/SOAP 1.2 para transmissão de documentos fiscais à SEFAZ."""

    @staticmethod
    @contextmanager
    def _sessao_mtls(empresa):
        private_key, certificate = carregar_certificado_empresa(empresa)
        tmp_key = tempfile.NamedTemporaryFile(delete=False, suffix='.pem')
        tmp_cert = tempfile.NamedTemporaryFile(delete=False, suffix='.pem')
        session = Session()
        try:
            tmp_key.write(private_key.private_bytes(
                encoding=Encoding.PEM,
                format=PrivateFormat.TraditionalOpenSSL,
                encryption_algorithm=NoEncryption(),
            ))
            tmp_key.close()
            tmp_cert.write(certificate.public_bytes(Encoding.PEM))
            tmp_cert.close()

            session.cert = (tmp_cert.name, tmp_key.name)
            # Permite configurar bundle CA ICP-Brasil via settings.FISCAL_SEFAZ_CA_BUNDLE
            # ou desabilitar explicitamente em dev via FISCAL_SEFAZ_VERIFY_SSL=False
            ca_bundle = getattr(settings, 'FISCAL_SEFAZ_CA_BUNDLE', None)
            verify_ssl = getattr(settings, 'FISCAL_SEFAZ_VERIFY_SSL', False)
            session.verify = ca_bundle if ca_bundle else verify_ssl
            yield session
        finally:
            session.close()
            for path in (tmp_key.name, tmp_cert.name):
                try:
                    os.unlink(path)
                except OSError:
                    pass

    @classmethod
    def enviar_soap(cls, url: str, soap_action: str, xml_bytes: bytes | str, empresa, timeout: int = 60) -> str:
        soap_url = url.replace('?wsdl', '').replace('?WSDL', '')
        xml_limpo = limpar_xml_soap(xml_bytes)
        soap_ns = SOAP_NS.get(soap_action, f'http://www.portalfiscal.inf.br/nfe/wsdl/{soap_action}')

        # Padrão SOAP 1.2 exigido pela NF-e 4.00
        envelope = (
            '<?xml version="1.0" encoding="utf-8"?>'
            '<soap12:Envelope xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
            'xmlns:xsd="http://www.w3.org/2001/XMLSchema" '
            'xmlns:soap12="http://www.w3.org/2003/05/soap-envelope">'
            '<soap12:Body>'
            f'<nfeDadosMsg xmlns="{soap_ns}">{xml_limpo}</nfeDadosMsg>'
            '</soap12:Body>'
            '</soap12:Envelope>'
        )

        headers = {
            'Content-Type': f'application/soap+xml; charset=utf-8; action="{soap_ns}/{soap_action}"',
        }

        logger.debug('SEFAZ SOAP REQUEST [%s] -> %s', soap_action, soap_url)
        with cls._sessao_mtls(empresa) as session:
            resp = session.post(soap_url, data=envelope.encode('utf-8'), headers=headers, timeout=timeout)
            logger.debug('SEFAZ SOAP RESPONSE [%s] status=%s', soap_action, resp.status_code)
            resp.raise_for_status()
            return resp.text
