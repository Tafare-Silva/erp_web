"""
Assinatura digital XMLDSig (enveloped, RSA-SHA1 / SHA1 / C14N 1.0) conforme padrão SEFAZ NF-e 4.00,
além da montagem de documentos protocolados (nfeProc e procEventoNFe).
"""

from datetime import date
from lxml import etree
from cryptography.hazmat.primitives.serialization import pkcs12
from signxml import XMLSigner, methods
from signxml.util import namespaces as sg_namespaces

from apps.fiscal.security import descriptografar_segredo

NS_NFE = 'http://www.portalfiscal.inf.br/nfe'


class _SEFAZXMLSigner(XMLSigner):
    """Subclasse do XMLSigner que permite RSA-SHA1 exigido pelo Manual de Orientação do Contribuinte (MOC)."""

    def check_deprecated_methods(self):
        pass


def carregar_certificado_empresa(empresa):
    """Carrega chave privada e certificado X.509 do CertificadoDigital A1 vinculado à empresa."""
    cert_obj = empresa.certificado_digital
    if not cert_obj:
        raise ValueError('Nenhum certificado digital vinculado à empresa.')
    if not cert_obj.arquivo:
        raise ValueError('Certificado digital sem arquivo PFX/P12.')
    if not cert_obj.ativo:
        raise ValueError('Certificado digital está inativo.')
    if cert_obj.validade_fim < date.today():
        raise ValueError(f'Certificado digital vencido em {cert_obj.validade_fim:%d/%m/%Y}.')

    cert_obj.arquivo.seek(0)
    pfx_bytes = cert_obj.arquivo.read()
    senha = descriptografar_segredo(cert_obj.senha or '')

    try:
        private_key, certificate, _extra = pkcs12.load_key_and_certificates(
            pfx_bytes, senha.encode('utf-8')
        )
    except Exception as exc:
        raise ValueError(f'Erro ao ler certificado PFX/P12: {exc}') from exc

    if certificate is None or private_key is None:
        raise ValueError('Certificado ou chave privada não encontrados no arquivo PFX/P12.')

    return private_key, certificate


def assinar_xml(
    xml_bytes: bytes | str,
    empresa=None,
    tag_alvo: str | None = None,
    private_key=None,
    certificate=None,
) -> bytes:
    """
    Assina um XML fiscal (NFe, evento ou inutNFe) posicionando <Signature> exatamente
    como irmão da tag assinada (ex: dentro de <NFe> após <infNFe>/<infNFeSupl>,
    dentro de <evento> após <infEvento>, ou dentro de <inutNFe> após <infInut>).
    """
    if private_key is None or certificate is None:
        if empresa is None:
            raise ValueError('Informe empresa ou (private_key, certificate) para assinar o XML.')
        private_key, certificate = carregar_certificado_empresa(empresa)

    if isinstance(xml_bytes, str):
        xml_bytes = xml_bytes.encode('utf-8')

    root = etree.fromstring(xml_bytes)

    # Detecta automaticamente a tag alvo caso não informada
    candidatos = [tag_alvo] if tag_alvo else ['infNFe', 'infEvento', 'infInut']
    alvo = None
    for nome_tag in candidatos:
        alvo = root.find(f'{{{NS_NFE}}}{nome_tag}')
        if alvo is not None:
            break

    if alvo is None:
        raise ValueError(f'Elemento assinável ({", ".join(candidatos)}) não encontrado no XML.')

    ref_id = alvo.get('Id')
    if not ref_id:
        raise ValueError(f'Atributo Id não encontrado em <{etree.QName(alvo).localname}>.')

    signer = _SEFAZXMLSigner(
        method=methods.enveloped,
        signature_algorithm='rsa-sha1',
        digest_algorithm='sha1',
        c14n_algorithm='http://www.w3.org/TR/2001/REC-xml-c14n-20010315',
    )
    signer.namespaces = {None: sg_namespaces.ds}

    signed_root = signer.sign(
        root,
        key=private_key,
        cert=[certificate],
        reference_uri=f'#{ref_id}',
    )

    # Garante que <Signature> seja o último filho direto do elemento raiz (<NFe>, <evento>, <inutNFe>)
    sig_tag = f'{{{sg_namespaces.ds}}}Signature'
    signature = signed_root.find(sig_tag)
    if signature is None:
        signature = signed_root.find(f'.//{sig_tag}')
        if signature is not None:
            signature.getparent().remove(signature)
            signed_root.append(signature)
    else:
        # Move para o final de signed_root (após infNFeSupl no caso de NFC-e)
        signed_root.remove(signature)
        signed_root.append(signature)

    return etree.tostring(signed_root, xml_declaration=False, encoding='UTF-8')


def montar_nfe_proc(xml_nfe_assinado: bytes | str, xml_prot_nfe: bytes | str) -> bytes:
    """
    Monta o XML oficial de distribuição (nfeProc v4.00) combinando <NFe> assinado + <protNFe>.
    """
    if isinstance(xml_nfe_assinado, str):
        xml_nfe_assinado = xml_nfe_assinado.encode('utf-8')
    if isinstance(xml_prot_nfe, str):
        xml_prot_nfe = xml_prot_nfe.encode('utf-8')

    nfe_elem = etree.fromstring(xml_nfe_assinado)
    if etree.QName(nfe_elem).localname != 'NFe':
        found = nfe_elem.find(f'.//{{{NS_NFE}}}NFe')
        if found is None:
            raise ValueError('Elemento <NFe> não encontrado para montagem do nfeProc.')
        nfe_elem = found

    prot_root = etree.fromstring(xml_prot_nfe)
    if etree.QName(prot_root).localname == 'protNFe':
        prot_elem = prot_root
    else:
        prot_elem = prot_root.find(f'.//{{{NS_NFE}}}protNFe')
        if prot_elem is None:
            raise ValueError('Elemento <protNFe> não encontrado no retorno da SEFAZ.')

    proc = etree.Element(f'{{{NS_NFE}}}nfeProc', attrib={'versao': '4.00'}, nsmap={None: NS_NFE})
    proc.append(nfe_elem)
    proc.append(prot_elem)
    return etree.tostring(proc, xml_declaration=True, encoding='UTF-8')


def montar_proc_evento(xml_evento_assinado: bytes | str, xml_ret_evento: bytes | str) -> bytes:
    """
    Monta o XML protocolado de evento (procEventoNFe v1.00) combinando <evento> + <retEvento>.
    """
    if isinstance(xml_evento_assinado, str):
        xml_evento_assinado = xml_evento_assinado.encode('utf-8')
    if isinstance(xml_ret_evento, str):
        xml_ret_evento = xml_ret_evento.encode('utf-8')

    ev_root = etree.fromstring(xml_evento_assinado)
    ev_elem = ev_root if etree.QName(ev_root).localname == 'evento' else ev_root.find(f'.//{{{NS_NFE}}}evento')
    if ev_elem is None:
        raise ValueError('Elemento <evento> não encontrado.')

    ret_root = etree.fromstring(xml_ret_evento)
    ret_elem = ret_root if etree.QName(ret_root).localname == 'retEvento' else ret_root.find(f'.//{{{NS_NFE}}}retEvento')
    if ret_elem is None:
        raise ValueError('Elemento <retEvento> não encontrado.')

    proc = etree.Element(f'{{{NS_NFE}}}procEventoNFe', attrib={'versao': '1.00'}, nsmap={None: NS_NFE})
    proc.append(ev_elem)
    proc.append(ret_elem)
    return etree.tostring(proc, xml_declaration=True, encoding='UTF-8')
