"""
Geração de URL do QR Code da NFC-e (modelo 65) — Versão 2.00 (Online e Contingência Off-line tpEmis=9).
Conforme Manual de Especificações Técnicas do DANFE NFC-e e QR Code (SEFAZ-PR e demais UFs).
"""

import hashlib
from decimal import Decimal
from django.utils import timezone

from apps.fiscal.sefaz.endpoints import get_nfce_qrcode_urls

AMBIENTE_NFE = {'H': '2', 'P': '1'}


def gerar_url_qrcode_nfce(nfe, digest_value_b64: str = '') -> tuple[str, str]:
    """
    Retorna (url_qrcode, url_chave) para preenchimento de <infNFeSupl>.
    - Online (tpEmis != 9):
      {url}?p={chNFe}|2|{tpAmb}|{cIdToken}|{cHashQRCode}
    - Contingência Off-line (tpEmis == 9):
      {url}?p={chNFe}|2|{tpAmb}|{diaEmi}|{vNF}|{digValHex}|{cIdToken}|{cHashQRCode}
    """
    empresa = nfe.empresa
    uf = (empresa.uf_web_service_nfe or 'PR').upper()
    amb_cod = AMBIENTE_NFE.get(empresa.ambiente_destino, '2')
    urls = get_nfce_qrcode_urls(uf, empresa.ambiente_destino)
    base_qr = urls['qrcode']
    url_chave = urls['consulta']

    csc = (empresa.csc or '').strip()
    csc_id = str(empresa.csc_id or '1').strip().lstrip('0') or '1'

    if int(nfe.tipo_emissao or 1) == 9:
        local_dt = timezone.localtime(nfe.data_emissao)
        dia_emi = f'{local_dt.day:02d}'
        v_nf = f'{Decimal(str(nfe.valor_total or 0)):.2f}'
        dig_val_hex = digest_value_b64.encode('utf-8').hex() if digest_value_b64 else ''
        parametros = f'{nfe.chave_acesso}|2|{amb_cod}|{dia_emi}|{v_nf}|{dig_val_hex}|{csc_id}'
    else:
        parametros = f'{nfe.chave_acesso}|2|{amb_cod}|{csc_id}'

    c_hash = hashlib.sha1(f'{parametros}{csc}'.encode('utf-8')).hexdigest().upper()
    return f'{base_qr}?p={parametros}|{c_hash}', url_chave
