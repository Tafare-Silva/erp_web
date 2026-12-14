"""
Builder XML da DPS (Declaração de Prestação de Serviço) no Padrão Nacional da NFS-e (v1.00),
assinatura XMLDSig em <infDPS> e empacotamento GZip + Base64 (dpsXmlGZipB64).
"""

import base64
import gzip
import os
from decimal import Decimal
from django.utils import timezone
from lxml import etree
from signxml import XMLSigner, methods
from signxml.util import namespaces as sg_namespaces

from apps.cadastros.models import EnderecoPessoa
from apps.fiscal.xml.signer import carregar_certificado_empresa

NS_NFSE = 'http://www.sped.fazenda.gov.br/nfse'
SCHEMAS_DIR = os.path.join(os.path.dirname(__file__), 'schemas')


class _NFSeSigner(XMLSigner):
    def check_deprecated_methods(self):
        pass


def _digits(v) -> str:
    return ''.join(filter(str.isdigit, str(v or '')))


def _d2(v) -> str:
    return f'{Decimal(str(v or 0)):.2f}'


def _sub(parent, tag: str, text=None, attrs=None):
    el = etree.SubElement(parent, f'{{{NS_NFSE}}}{tag}')
    if text is not None:
        el.text = str(text)
    if attrs:
        for k, val in attrs.items():
            el.set(k, str(val))
    return el


def gerar_id_dps(codigo_municipio: str, cnpj: str, serie: str | int, numero_dps: int) -> str:
    """
    Formato oficial Padrão Nacional (45 caracteres):
    DPS + cLocEmi(7) + tpInsc(1: 2=CNPJ) + nInsc(14) + serie(5) + nDPS(15)
    """
    c_mun = _digits(codigo_municipio).zfill(7)[:7]
    cnpj_14 = _digits(cnpj)[-14:].zfill(14)
    serie_5 = _digits(serie).zfill(5)[:5]
    num_15 = str(int(numero_dps)).zfill(15)[:15]
    return f'DPS{c_mun}2{cnpj_14}{serie_5}{num_15}'


def build_dps_xml(nfse) -> bytes:
    """Constrói o XML <DPS versao="1.00"> conforme leiaute oficial do Padrão Nacional."""
    empresa = nfse.empresa
    prest_pessoa = empresa.pessoa
    tomador = nfse.tomador

    c_loc_emi = (
        str(empresa.cidade_sede.codigo_ibge).zfill(7)
        if empresa.cidade_sede_id
        else _digits(nfse.codigo_municipio_prestacao or '4101101').zfill(7)
    )
    tp_amb = '1' if nfse.ambiente == 'P' else '2'
    id_dps = nfse.id_dps or gerar_id_dps(c_loc_emi, prest_pessoa.cpf_cnpj, nfse.serie_dps, nfse.numero_dps)

    root = etree.Element(f'{{{NS_NFSE}}}DPS', attrib={'versao': '1.02'}, nsmap={None: NS_NFSE})
    inf = _sub(root, 'infDPS', attrs={'Id': id_dps})

    local_dt = timezone.localtime(nfse.data_emissao or timezone.now())
    _sub(inf, 'tpAmb', tp_amb)
    _sub(inf, 'dhEmi', local_dt.isoformat(timespec='seconds'))
    _sub(inf, 'verAplic', 'ERPBlanjos_2.0')
    _sub(inf, 'serie', str(nfse.serie_dps or '1'))
    _sub(inf, 'nDPS', str(int(nfse.numero_dps)))
    _sub(inf, 'dCompet', nfse.data_competencia.strftime('%Y-%m-%d'))
    _sub(inf, 'tpEmit', '1')  # 1 = Prestador
    _sub(inf, 'finNFSe', '0')  # 0 = NFS-e regular (v1.02)
    _sub(inf, 'cLocEmi', c_loc_emi)

    # ---- Prestador ----
    prest = _sub(inf, 'prest')
    _sub(prest, 'CNPJ', _digits(prest_pessoa.cpf_cnpj)[-14:].zfill(14))
    if prest_pessoa.ins_municipal:
        _sub(prest, 'IM', _digits(prest_pessoa.ins_municipal)[:15])
    reg_trib = _sub(prest, 'regTrib')
    crt = empresa.crt_nfe or 1
    if crt == 4:
        op_sn = '2'  # MEI
    elif crt in (1, 2):
        op_sn = '3'  # ME / EPP Simples Nacional
    else:
        op_sn = '1'  # Não Optante
    _sub(reg_trib, 'opSimpNac', op_sn)
    if op_sn == '3':
        _sub(reg_trib, 'regApTribSN', '1')  # Regime de apuração dos tributos federais e municipal pelo SN
    _sub(reg_trib, 'regEspTrib', str(nfse.regime_especial or empresa.regime_especial_tributacao or '0'))

    # ---- Tomador ----
    toma = _sub(inf, 'toma')
    doc_toma = _digits(tomador.cpf_cnpj)
    if len(doc_toma) == 11:
        _sub(toma, 'CPF', doc_toma)
    elif len(doc_toma) >= 12:
        _sub(toma, 'CNPJ', doc_toma[-14:].zfill(14))
    _sub(toma, 'xNome', (tomador.nome or 'TOMADOR')[:150])

    try:
        ender = tomador.endereco_principal_rel.endereco
    except (EnderecoPessoa.DoesNotExist, AttributeError):
        ender = tomador.enderecos.select_related('cidade__estado').first()

    if ender is not None:
        end_el = _sub(toma, 'end')
        end_nac = _sub(end_el, 'endNac')
        _sub(end_nac, 'cMun', str(ender.cidade.codigo_ibge).zfill(7))
        cep = _digits(ender.cep)
        if cep:
            _sub(end_nac, 'CEP', cep.zfill(8)[:8])
        _sub(end_el, 'xLgr', (ender.logradouro or 'NAO INFORMADO')[:255])
        _sub(end_el, 'nro', (ender.numero or 'S/N')[:60])
        if ender.complemento:
            _sub(end_el, 'xCpl', ender.complemento[:156])
        _sub(end_el, 'xBairro', (ender.bairro or 'CENTRO')[:60])

    email_toma = tomador.email_nfe or tomador.email
    if email_toma:
        _sub(toma, 'email', email_toma.strip()[:80])

    _sub(inf, 'indDest', '0')  # 0 = Destinatário é o próprio tomador (v1.02)

    # ---- Serviço ----
    serv = _sub(inf, 'serv')
    loc_prest = _sub(serv, 'locPrest')
    _sub(loc_prest, 'cLocPrestacao', _digits(nfse.codigo_municipio_prestacao or c_loc_emi).zfill(7)[:7])

    c_serv = _sub(serv, 'cServ')
    _sub(c_serv, 'cTribNac', _digits(nfse.c_trib_nac or '140101').zfill(6)[:6])
    if nfse.c_trib_mun:
        _sub(c_serv, 'cTribMun', str(nfse.c_trib_mun)[:20])
    if nfse.c_nbs:
        _sub(c_serv, 'cNBS', _digits(nfse.c_nbs)[:9])
    _sub(c_serv, 'xDescServ', (nfse.discriminacao or 'Prestacao de servicos').strip()[:2000])

    # ---- Valores ----
    valores = _sub(inf, 'valores')
    v_serv_prest = _sub(valores, 'vServPrest')
    _sub(v_serv_prest, 'vServ', _d2(nfse.valor_servicos))

    if Decimal(str(nfse.valor_desconto or 0)) > 0:
        v_desc = _sub(valores, 'vDescCondIncond')
        _sub(v_desc, 'vDescIncond', _d2(nfse.valor_desconto))

    if Decimal(str(nfse.valor_deducoes or 0)) > 0:
        v_ded = _sub(valores, 'vDedRed')
        _sub(v_ded, 'vDR', _d2(nfse.valor_deducoes))

    trib = _sub(valores, 'trib')
    trib_mun = _sub(trib, 'tribMun')
    _sub(trib_mun, 'tribISSQN', '1')  # 1 = Operação tributável
    _sub(trib_mun, 'tpRetISSQN', '2' if nfse.iss_retido else '1')  # 1=Não retido, 2=Retido pelo tomador
    if not nfse.optante_simples_nacional or nfse.iss_retido:
        if Decimal(str(nfse.aliquota_iss or 0)) > 0:
            _sub(trib_mun, 'pAliq', _d2(nfse.aliquota_iss))

    # Retenções federais (quando houver)
    tem_fed = any(
        Decimal(str(v or 0)) > 0
        for v in (nfse.valor_inss, nfse.valor_ir, nfse.valor_csll, nfse.valor_pis, nfse.valor_cofins)
    )
    if tem_fed:
        trib_fed = _sub(trib, 'tribFed')
        if Decimal(str(nfse.valor_pis or 0)) > 0 or Decimal(str(nfse.valor_cofins or 0)) > 0:
            pc = _sub(trib_fed, 'piscofins')
            _sub(pc, 'CST', '01')
            _sub(pc, 'vBCPisCofins', _d2(nfse.base_calculo))
            _sub(pc, 'vPis', _d2(nfse.valor_pis))
            _sub(pc, 'vCofins', _d2(nfse.valor_cofins))
            _sub(pc, 'tpRetPisCofins', '1')
        if Decimal(str(nfse.valor_ir or 0)) > 0:
            _sub(trib_fed, 'vRetIRRF', _d2(nfse.valor_ir))
        if Decimal(str(nfse.valor_csll or 0)) > 0:
            _sub(trib_fed, 'vRetCSLL', _d2(nfse.valor_csll))
        if Decimal(str(nfse.valor_inss or 0)) > 0:
            _sub(trib_fed, 'vRetCP', _d2(nfse.valor_inss))

    tot_trib = _sub(trib, 'totTrib')
    if nfse.optante_simples_nacional:
        _sub(tot_trib, 'pTotTribSN', _d2(nfse.aliquota_iss or Decimal('6.00')))
    else:
        _sub(tot_trib, 'indTotTrib', '0')

    return etree.tostring(root, pretty_print=False, xml_declaration=True, encoding='UTF-8')


def assinar_xml_nfse(xml_bytes: bytes | str, empresa=None, tag_alvo: str = 'infDPS', private_key=None, certificate=None) -> bytes:
    """Assina <infDPS> ou <infPedReg> com XMLDSig (enveloped) usando o Certificado A1 da empresa."""
    if private_key is None or certificate is None:
        private_key, certificate = carregar_certificado_empresa(empresa)
    if isinstance(xml_bytes, str):
        xml_bytes = xml_bytes.encode('utf-8')

    root = etree.fromstring(xml_bytes)
    alvo = root.find(f'{{{NS_NFSE}}}{tag_alvo}')
    if alvo is None:
        raise ValueError(f'Elemento <{tag_alvo}> não encontrado no XML NFS-e.')
    ref_id = alvo.get('Id')
    if not ref_id:
        raise ValueError(f'Atributo Id ausente em <{tag_alvo}>.')

    signer = _NFSeSigner(
        method=methods.enveloped,
        signature_algorithm='rsa-sha1',
        digest_algorithm='sha1',
        c14n_algorithm='http://www.w3.org/TR/2001/REC-xml-c14n-20010315',
    )
    signer.namespaces = {None: sg_namespaces.ds}
    signed_root = signer.sign(root, key=private_key, cert=[certificate], reference_uri=f'#{ref_id}')

    sig_tag = f'{{{sg_namespaces.ds}}}Signature'
    sig = signed_root.find(sig_tag)
    if sig is not None:
        signed_root.remove(sig)
        signed_root.append(sig)

    return etree.tostring(signed_root, xml_declaration=True, encoding='UTF-8')


def compactar_xml_gzip_b64(xml_bytes: bytes | str) -> str:
    """Compacta XML em GZip e codifica em Base64 conforme especificação da API SEFIN Nacional."""
    raw = xml_bytes.encode('utf-8') if isinstance(xml_bytes, str) else xml_bytes
    gz = gzip.compress(raw)
    return base64.b64encode(gz).decode('ascii')


def descompactar_xml_gzip_b64(b64_str: str) -> str:
    """Descompacta resposta XML GZip+Base64 retornada pela API SEFIN Nacional."""
    if not b64_str:
        return ''
    raw = gzip.decompress(base64.b64decode(b64_str))
    return raw.decode('utf-8')


def validar_xml_nfse(xml_bytes: bytes | str, schema_name: str = 'DPS_v1.02.xsd') -> tuple[bool, list[str]]:
    """Valida XML NFS-e/DPS/Evento contra o schema XSD oficial v1.02."""
    schema_path = os.path.join(SCHEMAS_DIR, schema_name)
    if not os.path.exists(schema_path):
        return True, []
    if isinstance(xml_bytes, str):
        xml_bytes = xml_bytes.encode('utf-8')
    xsd = etree.XMLSchema(etree.parse(schema_path))
    doc = etree.fromstring(xml_bytes)
    ok = xsd.validate(doc)
    erros = [f'Linha {e.line}: {e.message}' for e in xsd.error_log] if not ok else []
    return ok, erros
