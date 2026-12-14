"""
Builder de Eventos da NFS-e Padrão Nacional (Cancelamento e101101).
"""

from django.utils import timezone
from lxml import etree

from .builder_dps import NS_NFSE, _digits, _sub


def build_evento_cancelamento_nfse(nfse, justificativa: str, codigo_motivo: str = '1') -> bytes:
    """
    Gera XML <pedRegEvento versao="1.02"> para Cancelamento de NFS-e (e101101).
    cMotivo: 1=Erro na Emissão, 2=Serviço não Prestado, 9=Outros.
    """
    chave = (nfse.chave_acesso or '').strip()
    if not chave:
        raise ValueError('NFS-e sem chave de acesso não pode ser cancelada.')

    tp_amb = '1' if nfse.ambiente == 'P' else '2'
    cnpj = _digits(nfse.empresa.pessoa.cpf_cnpj)[-14:].zfill(14)
    ev_id = f'PRE{chave}101101'

    root = etree.Element(f'{{{NS_NFSE}}}pedRegEvento', attrib={'versao': '1.02'}, nsmap={None: NS_NFSE})
    inf = _sub(root, 'infPedReg', attrs={'Id': ev_id})
    _sub(inf, 'tpAmb', tp_amb)
    _sub(inf, 'verAplic', 'ERPBlanjos_2.0')
    _sub(inf, 'dhEvento', timezone.localtime(timezone.now()).isoformat(timespec='seconds'))
    _sub(inf, 'CNPJAutor', cnpj)
    _sub(inf, 'chNFSe', chave)

    e101101 = _sub(inf, 'e101101')
    _sub(e101101, 'xDesc', 'Cancelamento de NFS-e')
    _sub(e101101, 'cMotivo', str(codigo_motivo or '1'))
    _sub(e101101, 'xMotivo', justificativa.strip()[:255])

    return etree.tostring(root, pretty_print=False, xml_declaration=True, encoding='UTF-8')
