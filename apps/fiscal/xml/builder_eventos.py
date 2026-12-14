"""
Builders XML para Eventos (Cancelamento 110111, Carta de Correção 110110),
Inutilização de Numeração (inutNFe v4.00) e Consultas SEFAZ (consSitNFe, consReciNFe, consStatServ).
"""

from django.utils import timezone
from lxml import etree

from apps.fiscal.sefaz.endpoints import UF_PARA_CODIGO

NS_NFE = 'http://www.portalfiscal.inf.br/nfe'
AMBIENTE_NFE = {'H': '2', 'P': '1'}

CONDICAO_USO_CCE = (
    'A Carta de Correcao e disciplinada pelo paragrafo 1o-A do art. 7o do Convenio S/N, '
    'de 15 de dezembro de 1970 e pode ser utilizada para regularizacao de erro ocorrido na '
    'emissao de documento fiscal, desde que o erro nao esteja relacionado com: '
    'I - as variaveis que determinam o valor do imposto tais como: base de calculo, aliquota, '
    'diferenca de preco, quantidade, valor da operacao ou da prestacao; '
    'II - a correcao de dados cadastrais que implique mudanca do remetente ou do destinatario; '
    'III - a data de emissao ou de saida.'
)


def _digits(val) -> str:
    return ''.join(filter(str.isdigit, str(val or '')))


def build_evento_cancelamento(nfe, justificativa: str, sequencia: int = 1) -> bytes:
    """Gera XML <evento> de Cancelamento (tpEvento=110111) com Id=ID110111{chNFe}{nSeq:02d}."""
    empresa = nfe.empresa
    c_orgao = UF_PARA_CODIGO.get((empresa.uf_web_service_nfe or 'PR').upper(), '41')
    tp_amb = AMBIENTE_NFE.get(empresa.ambiente_destino, '2')
    cnpj = _digits(empresa.pessoa.cpf_cnpj)[-14:].zfill(14)
    seq_str = f'{int(sequencia):02d}'

    evento = etree.Element(f'{{{NS_NFE}}}evento', attrib={'versao': '1.00'}, nsmap={None: NS_NFE})
    inf = etree.SubElement(
        evento, f'{{{NS_NFE}}}infEvento',
        attrib={'Id': f'ID110111{nfe.chave_acesso}{seq_str}'}
    )
    etree.SubElement(inf, f'{{{NS_NFE}}}cOrgao').text = c_orgao
    etree.SubElement(inf, f'{{{NS_NFE}}}tpAmb').text = tp_amb
    etree.SubElement(inf, f'{{{NS_NFE}}}CNPJ').text = cnpj
    etree.SubElement(inf, f'{{{NS_NFE}}}chNFe').text = nfe.chave_acesso
    etree.SubElement(inf, f'{{{NS_NFE}}}dhEvento').text = timezone.localtime(timezone.now()).isoformat(timespec='seconds')
    etree.SubElement(inf, f'{{{NS_NFE}}}tpEvento').text = '110111'
    etree.SubElement(inf, f'{{{NS_NFE}}}nSeqEvento').text = str(int(sequencia))
    etree.SubElement(inf, f'{{{NS_NFE}}}verEvento').text = '1.00'

    det = etree.SubElement(inf, f'{{{NS_NFE}}}detEvento', attrib={'versao': '1.00'})
    etree.SubElement(det, f'{{{NS_NFE}}}descEvento').text = 'Cancelamento'
    etree.SubElement(det, f'{{{NS_NFE}}}nProt').text = str(nfe.protocolo)
    etree.SubElement(det, f'{{{NS_NFE}}}xJust').text = justificativa.strip()[:255]

    return etree.tostring(evento, xml_declaration=False, encoding='UTF-8')


def build_evento_cce(nfe, correcao: str, sequencia: int = 1) -> bytes:
    """Gera XML <evento> de Carta de Correção Eletrônica (tpEvento=110110)."""
    empresa = nfe.empresa
    c_orgao = UF_PARA_CODIGO.get((empresa.uf_web_service_nfe or 'PR').upper(), '41')
    tp_amb = AMBIENTE_NFE.get(empresa.ambiente_destino, '2')
    cnpj = _digits(empresa.pessoa.cpf_cnpj)[-14:].zfill(14)
    seq_str = f'{int(sequencia):02d}'

    evento = etree.Element(f'{{{NS_NFE}}}evento', attrib={'versao': '1.00'}, nsmap={None: NS_NFE})
    inf = etree.SubElement(
        evento, f'{{{NS_NFE}}}infEvento',
        attrib={'Id': f'ID110110{nfe.chave_acesso}{seq_str}'}
    )
    etree.SubElement(inf, f'{{{NS_NFE}}}cOrgao').text = c_orgao
    etree.SubElement(inf, f'{{{NS_NFE}}}tpAmb').text = tp_amb
    etree.SubElement(inf, f'{{{NS_NFE}}}CNPJ').text = cnpj
    etree.SubElement(inf, f'{{{NS_NFE}}}chNFe').text = nfe.chave_acesso
    etree.SubElement(inf, f'{{{NS_NFE}}}dhEvento').text = timezone.localtime(timezone.now()).isoformat(timespec='seconds')
    etree.SubElement(inf, f'{{{NS_NFE}}}tpEvento').text = '110110'
    etree.SubElement(inf, f'{{{NS_NFE}}}nSeqEvento').text = str(int(sequencia))
    etree.SubElement(inf, f'{{{NS_NFE}}}verEvento').text = '1.00'

    det = etree.SubElement(inf, f'{{{NS_NFE}}}detEvento', attrib={'versao': '1.00'})
    etree.SubElement(det, f'{{{NS_NFE}}}descEvento').text = 'Carta de Correcao'
    etree.SubElement(det, f'{{{NS_NFE}}}xCorrecao').text = correcao.strip()[:1000]
    etree.SubElement(det, f'{{{NS_NFE}}}xCondUso').text = CONDICAO_USO_CCE

    return etree.tostring(evento, xml_declaration=False, encoding='UTF-8')


def wrap_env_evento(xml_evento_assinado: bytes | str, id_lote: int | str) -> bytes:
    if isinstance(xml_evento_assinado, str):
        xml_evento_assinado = xml_evento_assinado.encode('utf-8')
    env = etree.Element(f'{{{NS_NFE}}}envEvento', attrib={'versao': '1.00'}, nsmap={None: NS_NFE})
    etree.SubElement(env, f'{{{NS_NFE}}}idLote').text = str(id_lote)
    env.append(etree.fromstring(xml_evento_assinado))
    return etree.tostring(env, xml_declaration=False, encoding='UTF-8')


def build_inutilizacao(
    empresa,
    modelo: str,
    serie: int,
    ano: int,
    numero_inicial: int,
    numero_final: int,
    justificativa: str,
) -> bytes:
    """
    Gera XML <inutNFe versao="4.00"> com Id=ID{cUF}{AA}{CNPJ}{mod}{serie:03d}{nNFIni:09d}{nNFFin:09d}.
    """
    c_uf = UF_PARA_CODIGO.get((empresa.uf_web_service_nfe or 'PR').upper(), '41')
    tp_amb = AMBIENTE_NFE.get(empresa.ambiente_destino, '2')
    cnpj = _digits(empresa.pessoa.cpf_cnpj)[-14:].zfill(14)
    ano_2 = str(ano)[-2:].zfill(2)
    mod_2 = str(modelo).zfill(2)
    serie_3 = str(int(serie)).zfill(3)
    ini_9 = str(int(numero_inicial)).zfill(9)
    fin_9 = str(int(numero_final)).zfill(9)
    inut_id = f'ID{c_uf}{ano_2}{cnpj}{mod_2}{serie_3}{ini_9}{fin_9}'

    root = etree.Element(f'{{{NS_NFE}}}inutNFe', attrib={'versao': '4.00'}, nsmap={None: NS_NFE})
    inf = etree.SubElement(root, f'{{{NS_NFE}}}infInut', attrib={'Id': inut_id})
    etree.SubElement(inf, f'{{{NS_NFE}}}tpAmb').text = tp_amb
    etree.SubElement(inf, f'{{{NS_NFE}}}xServ').text = 'INUTILIZAR'
    etree.SubElement(inf, f'{{{NS_NFE}}}cUF').text = c_uf
    etree.SubElement(inf, f'{{{NS_NFE}}}ano').text = ano_2
    etree.SubElement(inf, f'{{{NS_NFE}}}CNPJ').text = cnpj
    etree.SubElement(inf, f'{{{NS_NFE}}}mod').text = mod_2
    etree.SubElement(inf, f'{{{NS_NFE}}}serie').text = str(int(serie))
    etree.SubElement(inf, f'{{{NS_NFE}}}nNFIni').text = str(int(numero_inicial))
    etree.SubElement(inf, f'{{{NS_NFE}}}nNFFin').text = str(int(numero_final))
    etree.SubElement(inf, f'{{{NS_NFE}}}xJust').text = justificativa.strip()[:255]

    return etree.tostring(root, xml_declaration=False, encoding='UTF-8')


def build_consulta_situacao(empresa, chave_acesso: str) -> bytes:
    cons = etree.Element(f'{{{NS_NFE}}}consSitNFe', attrib={'versao': '4.00'}, nsmap={None: NS_NFE})
    etree.SubElement(cons, f'{{{NS_NFE}}}tpAmb').text = AMBIENTE_NFE.get(empresa.ambiente_destino, '2')
    etree.SubElement(cons, f'{{{NS_NFE}}}xServ').text = 'CONSULTAR'
    etree.SubElement(cons, f'{{{NS_NFE}}}chNFe').text = chave_acesso
    return etree.tostring(cons, xml_declaration=False, encoding='UTF-8')


def build_consulta_recibo(empresa, numero_recibo: str) -> bytes:
    cons = etree.Element(f'{{{NS_NFE}}}consReciNFe', attrib={'versao': '4.00'}, nsmap={None: NS_NFE})
    etree.SubElement(cons, f'{{{NS_NFE}}}tpAmb').text = AMBIENTE_NFE.get(empresa.ambiente_destino, '2')
    etree.SubElement(cons, f'{{{NS_NFE}}}nRec').text = str(numero_recibo)
    return etree.tostring(cons, xml_declaration=False, encoding='UTF-8')


def build_status_servico(empresa) -> bytes:
    c_uf = UF_PARA_CODIGO.get((empresa.uf_web_service_nfe or 'PR').upper(), '41')
    cons = etree.Element(f'{{{NS_NFE}}}consStatServ', attrib={'versao': '4.00'}, nsmap={None: NS_NFE})
    etree.SubElement(cons, f'{{{NS_NFE}}}tpAmb').text = AMBIENTE_NFE.get(empresa.ambiente_destino, '2')
    etree.SubElement(cons, f'{{{NS_NFE}}}cUF').text = c_uf
    etree.SubElement(cons, f'{{{NS_NFE}}}xServ').text = 'STATUS'
    return etree.tostring(cons, xml_declaration=False, encoding='UTF-8')
