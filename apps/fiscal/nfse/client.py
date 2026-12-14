"""
Cliente REST com mTLS (Certificado Digital A1) para a API da NFS-e Padrão Nacional (SEFIN Nacional / ADN).
"""

import logging
import os
import tempfile
from contextlib import contextmanager

from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat
from django.conf import settings
from requests import Session
import urllib3

from apps.fiscal.xml.signer import carregar_certificado_empresa
from .endpoints import get_nfse_endpoints

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
logger = logging.getLogger(__name__)


class NFSeNationalClient:
    """Cliente HTTP/JSON + mTLS para SEFIN Nacional e ADN."""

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
            ca_bundle = getattr(settings, 'FISCAL_SEFAZ_CA_BUNDLE', None)
            verify_ssl = getattr(settings, 'FISCAL_SEFAZ_VERIFY_SSL', False)
            session.verify = ca_bundle if ca_bundle else verify_ssl
            yield session
        finally:
            session.close()
            for p in (tmp_key.name, tmp_cert.name):
                try:
                    os.unlink(p)
                except OSError:
                    pass

    @classmethod
    def emitir_dps(cls, empresa, dps_gzip_b64: str, ambiente: str | None = None) -> tuple[int, dict]:
        urls = get_nfse_endpoints(ambiente or empresa.ambiente_destino)
        with cls._sessao_mtls(empresa) as session:
            resp = session.post(
                urls['emitir'],
                json={'dpsXmlGZipB64': dps_gzip_b64},
                headers={'Accept': 'application/json', 'Content-Type': 'application/json'},
                timeout=45,
            )
            try:
                body = resp.json()
            except ValueError:
                body = {'raw': resp.text[:1000]}
            return resp.status_code, body

    @classmethod
    def consultar_nfse(cls, empresa, chave_acesso: str, ambiente: str | None = None) -> tuple[int, dict]:
        urls = get_nfse_endpoints(ambiente or empresa.ambiente_destino)
        url = urls['consultar'].format(chave=chave_acesso)
        with cls._sessao_mtls(empresa) as session:
            resp = session.get(url, headers={'Accept': 'application/json'}, timeout=30)
            try:
                body = resp.json()
            except ValueError:
                body = {'raw': resp.text[:1000]}
            return resp.status_code, body

    @classmethod
    def registrar_evento(cls, empresa, chave_acesso: str, evento_gzip_b64: str, ambiente: str | None = None) -> tuple[int, dict]:
        urls = get_nfse_endpoints(ambiente or empresa.ambiente_destino)
        url = urls['evento'].format(chave=chave_acesso)
        with cls._sessao_mtls(empresa) as session:
            resp = session.post(
                url,
                json={'pedidoRegistroEventoXmlGZipB64': evento_gzip_b64},
                headers={'Accept': 'application/json', 'Content-Type': 'application/json'},
                timeout=45,
            )
            try:
                body = resp.json()
            except ValueError:
                body = {'raw': resp.text[:1000]}
            return resp.status_code, body

    @classmethod
    def baixar_danfse_oficial(cls, empresa, chave_acesso: str, ambiente: str | None = None) -> bytes | None:
        urls = get_nfse_endpoints(ambiente or empresa.ambiente_destino)
        url = urls['danfse'].format(chave=chave_acesso)
        try:
            with cls._sessao_mtls(empresa) as session:
                resp = session.get(url, headers={'Accept': 'application/pdf'}, timeout=30)
                if resp.status_code == 200 and resp.content.startswith(b'%PDF'):
                    return resp.content
        except Exception as exc:
            logger.debug('DANFSE oficial indisponível (%s), usando gerador local.', exc)
        return None

    @classmethod
    def consultar_convenio_municipio(cls, empresa, codigo_ibge: str, ambiente: str | None = None) -> tuple[int, dict]:
        urls = get_nfse_endpoints(ambiente or empresa.ambiente_destino)
        c_mun = ''.join(filter(str.isdigit, str(codigo_ibge or ''))).zfill(7)[:7]
        url = urls['parametros_convenio'].format(c_mun=c_mun)
        with cls._sessao_mtls(empresa) as session:
            resp = session.get(url, headers={'Accept': 'application/json'}, timeout=30)
            try:
                body = resp.json()
            except ValueError:
                body = {'raw': resp.text[:1000]}
            return resp.status_code, body
