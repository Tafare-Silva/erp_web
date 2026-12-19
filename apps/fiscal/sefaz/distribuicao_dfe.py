"""
Serviço SEFAZ Ambiente Nacional (AN):
- NFeDistribuicaoDFe (busca automática de NF-e emitidas contra o CNPJ por NSU ou Chave)
- Manifestação do Destinatário (Ciência 210210, Confirmação 210200, Desconhecimento 210220, Não Realizada 210240)
"""

import base64
import gzip
import logging
from datetime import datetime
from decimal import Decimal
from lxml import etree

from django.db import transaction
from django.utils import timezone

from apps.core.security_audit import registrar_auditoria
from apps.fiscal.models import ControleDistribuicaoDFe, NFeDestinada
from apps.fiscal.sefaz.client import SefazClient
from apps.fiscal.sefaz.endpoints import UF_PARA_CODIGO
from apps.fiscal.xml.signer import assinar_xml

logger = logging.getLogger(__name__)

NFE_NS = 'http://www.portalfiscal.inf.br/nfe'
NS_MAP = {'ns': NFE_NS}

ENDPOINTS_DFE = {
    'P': 'https://www1.nfe.fazenda.gov.br/NFeDistribuicaoDFe/NFeDistribuicaoDFe.asmx',
    'H': 'https://hom1.nfe.fazenda.gov.br/NFeDistribuicaoDFe/NFeDistribuicaoDFe.asmx',
}

ENDPOINTS_EVENTO_AN = {
    'P': 'https://www.nfe.fazenda.gov.br/NFeRecepcaoEvento4/NFeRecepcaoEvento4.asmx',
    'H': 'https://hom.nfe.fazenda.gov.br/NFeRecepcaoEvento4/NFeRecepcaoEvento4.asmx',
}

EVENTOS_MANIFESTACAO = {
    'CIENCIA': ('210210', 'Ciencia da Operacao'),
    'CONFIRMACAO': ('210200', 'Confirmacao da Operacao'),
    'DESCONHECIMENTO': ('210220', 'Desconhecimento da Operacao'),
    'NAO_REALIZADA': ('210240', 'Operacao nao Realizada'),
}


def _limpar_doc(doc: str) -> str:
    return ''.join(c for c in (doc or '') if c.isdigit())


def _parse_dt(val: str):
    if not val:
        return None
    try:
        return datetime.fromisoformat(val)
    except ValueError:
        return None


def _build_dist_dfe_xml(empresa, ult_nsu: str | None = None, chave_acesso: str | None = None) -> bytes:
    tp_amb = '1' if empresa.ambiente_destino == 'P' else '2'
    uf = (empresa.uf_web_service_nfe or 'PR').upper()
    c_uf = UF_PARA_CODIGO.get(uf, '41')
    doc = _limpar_doc(empresa.pessoa.cpf_cnpj if empresa.pessoa_id else '')

    root = etree.Element('distDFeInt', xmlns=NFE_NS, versao='1.01')
    etree.SubElement(root, 'tpAmb').text = tp_amb
    etree.SubElement(root, 'cUFAutor').text = c_uf
    if len(doc) == 11:
        etree.SubElement(root, 'CPF').text = doc
    else:
        etree.SubElement(root, 'CNPJ').text = doc.zfill(14)

    if chave_acesso:
        cons = etree.SubElement(root, 'consChNFe')
        etree.SubElement(cons, 'chNFe').text = _limpar_doc(chave_acesso)
    else:
        dist = etree.SubElement(root, 'distNSU')
        nsu_fmt = str(int(ult_nsu or 0)).zfill(15)
        etree.SubElement(dist, 'ultNSU').text = nsu_fmt

    return etree.tostring(root, encoding='utf-8', xml_declaration=False)


def _enviar_dist_dfe_soap(empresa, xml_dist_bytes: bytes) -> str:
    amb = 'P' if empresa.ambiente_destino == 'P' else 'H'
    url = ENDPOINTS_DFE[amb]
    xml_str = xml_dist_bytes.decode('utf-8') if isinstance(xml_dist_bytes, bytes) else xml_dist_bytes
    wsdl_ns = 'http://www.portalfiscal.inf.br/nfe/wsdl/NFeDistribuicaoDFe'

    envelope = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<soap12:Envelope xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
        'xmlns:xsd="http://www.w3.org/2001/XMLSchema" '
        'xmlns:soap12="http://www.w3.org/2003/05/soap-envelope">'
        '<soap12:Body>'
        f'<nfeDistDFeInteresse xmlns="{wsdl_ns}">'
        f'<nfeDadosMsg>{xml_str}</nfeDadosMsg>'
        '</nfeDistDFeInteresse>'
        '</soap12:Body>'
        '</soap12:Envelope>'
    )
    headers = {
        'Content-Type': f'application/soap+xml; charset=utf-8; action="{wsdl_ns}/nfeDistDFeInteresse"',
    }
    with SefazClient._sessao_mtls(empresa) as session:
        resp = session.post(url, data=envelope.encode('utf-8'), headers=headers, timeout=60)
        resp.raise_for_status()
        return resp.text


def processar_retorno_dist_dfe(empresa, ret_xml: str, atualiza_nsu: bool = True) -> dict:
    """
    Processa o XML de retorno retDistDFeInt (produção, homologação ou mock de teste),
    descompactando os docZip e salvando/atualizando NFeDestinada.
    """
    root = etree.fromstring(ret_xml.encode('utf-8'))
    ret_dist = root.find('.//ns:retDistDFeInt', NS_MAP)
    if ret_dist is None and root.tag.endswith('retDistDFeInt'):
        ret_dist = root
    if ret_dist is None:
        raise ValueError(f'Retorno DistribuicaoDFe inválido: {ret_xml[:300]}')

    c_stat = ret_dist.findtext('ns:cStat', '', NS_MAP)
    x_motivo = ret_dist.findtext('ns:xMotivo', '', NS_MAP)
    ult_nsu = ret_dist.findtext('ns:ultNSU', '', NS_MAP)
    max_nsu = ret_dist.findtext('ns:maxNSU', '', NS_MAP)

    controle, _ = ControleDistribuicaoDFe.objects.get_or_create(empresa=empresa)
    if atualiza_nsu and ult_nsu:
        controle.ultimo_nsu = ult_nsu.zfill(15)
    if max_nsu:
        controle.max_nsu = max_nsu.zfill(15)
    controle.ultima_consulta = timezone.now()
    controle.ultimo_cstat = c_stat
    controle.ultimo_motivo = x_motivo[:255]
    controle.save()

    novas = 0
    atualizadas = 0

    for doc_zip in ret_dist.findall('.//ns:docZip', NS_MAP):
        nsu_item = (doc_zip.get('NSU') or '').zfill(15)
        schema = doc_zip.get('schema') or ''
        b64 = (doc_zip.text or '').strip()
        if not b64:
            continue

        try:
            xml_bytes = gzip.decompress(base64.b64decode(b64))
            doc_root = etree.fromstring(xml_bytes)
        except Exception as exc:
            logger.warning('Falha ao descompactar docZip NSU %s: %s', nsu_item, exc)
            continue

        tag = etree.QName(doc_root).localname

        if tag == 'resNFe':
            ch_nfe = doc_root.findtext('ns:chNFe', '', NS_MAP)
            if not ch_nfe:
                continue
            cnpj_emit = doc_root.findtext('ns:CNPJ', '', NS_MAP) or doc_root.findtext('ns:CPF', '', NS_MAP)
            nome_emit = doc_root.findtext('ns:xNome', '', NS_MAP)
            ie_emit = doc_root.findtext('ns:IE', '', NS_MAP)
            dh_emi = _parse_dt(doc_root.findtext('ns:dhEmi', '', NS_MAP))
            v_nf = Decimal(doc_root.findtext('ns:vNF', '0', NS_MAP) or '0')
            c_sit = doc_root.findtext('ns:cSitNFe', '1', NS_MAP) or '1'

            _, created = NFeDestinada.objects.update_or_create(
                empresa=empresa,
                chave_acesso=ch_nfe,
                defaults={
                    'nsu': nsu_item,
                    'schema': schema,
                    'cnpj_emitente': cnpj_emit[:14],
                    'nome_emitente': nome_emit[:200],
                    'ie_emitente': ie_emit[:20],
                    'serie': ch_nfe[22:25] if len(ch_nfe) == 44 else '',
                    'numero_nf': str(int(ch_nfe[25:34])) if len(ch_nfe) == 44 else '',
                    'data_emissao': dh_emi,
                    'valor_total': v_nf,
                    'situacao_nfe': c_sit[:2],
                },
            )
            if created:
                novas += 1
            else:
                atualizadas += 1

        elif tag in ('nfeProc', 'NFe'):
            inf_nfe = doc_root.find('.//ns:infNFe', NS_MAP)
            if inf_nfe is None:
                continue
            ch_nfe = (inf_nfe.get('Id') or '').replace('NFe', '')
            if not ch_nfe:
                ch_nfe = doc_root.findtext('.//ns:chNFe', '', NS_MAP)
            if not ch_nfe:
                continue

            emit = inf_nfe.find('ns:emit', NS_MAP)
            ide = inf_nfe.find('ns:ide', NS_MAP)
            icms_tot = inf_nfe.find('.//ns:ICMSTot', NS_MAP)

            cnpj_emit = ''
            nome_emit = ''
            ie_emit = ''
            if emit is not None:
                cnpj_emit = emit.findtext('ns:CNPJ', '', NS_MAP) or emit.findtext('ns:CPF', '', NS_MAP)
                nome_emit = emit.findtext('ns:xNome', '', NS_MAP)
                ie_emit = emit.findtext('ns:IE', '', NS_MAP)

            n_nf = ide.findtext('ns:nNF', '', NS_MAP) if ide is not None else ''
            serie = ide.findtext('ns:serie', '', NS_MAP) if ide is not None else ''
            dh_emi = _parse_dt(ide.findtext('ns:dhEmi', '', NS_MAP)) if ide is not None else None
            v_nf = Decimal(icms_tot.findtext('ns:vNF', '0', NS_MAP) or '0') if icms_tot is not None else Decimal('0')

            xml_texto = xml_bytes.decode('utf-8', errors='replace')
            _, created = NFeDestinada.objects.update_or_create(
                empresa=empresa,
                chave_acesso=ch_nfe,
                defaults={
                    'nsu': nsu_item,
                    'schema': schema,
                    'cnpj_emitente': cnpj_emit[:14],
                    'nome_emitente': nome_emit[:200],
                    'ie_emitente': ie_emit[:20],
                    'numero_nf': n_nf[:15],
                    'serie': serie[:5],
                    'data_emissao': dh_emi,
                    'valor_total': v_nf,
                    'xml_completo': xml_texto,
                },
            )
            if created:
                novas += 1
            else:
                atualizadas += 1

    return {
        'c_stat': c_stat,
        'x_motivo': x_motivo,
        'ult_nsu': controle.ultimo_nsu,
        'max_nsu': controle.max_nsu,
        'novas': novas,
        'atualizadas': atualizadas,
    }


def consultar_distribuicao_dfe(empresa, nsu: str | None = None, chave_acesso: str | None = None) -> dict:
    """Consulta a SEFAZ Ambiente Nacional para buscar NF-e destinadas ao CNPJ da empresa."""
    controle, _ = ControleDistribuicaoDFe.objects.get_or_create(empresa=empresa)
    ult_nsu = nsu if nsu is not None else controle.ultimo_nsu
    xml_req = _build_dist_dfe_xml(empresa, ult_nsu=ult_nsu, chave_acesso=chave_acesso)
    ret_xml = _enviar_dist_dfe_soap(empresa, xml_req)
    res = processar_retorno_dist_dfe(empresa, ret_xml, atualiza_nsu=(chave_acesso is None))
    registrar_auditoria(
        acao='TRANSMISSAO',
        modulo='FISCAL',
        descricao=(
            f'DistribuicaoDFe consultada ({empresa.nome_fantasia}): '
            f'cStat {res["c_stat"]} - {res["novas"]} nova(s), {res["atualizadas"]} atualizada(s).'
        ),
        modelo='ControleDistribuicaoDFe',
        objeto_id=controle.pk,
    )
    return res


def _build_evento_manifestacao(empresa, chave_acesso: str, tipo_evento: str, justificativa: str = '') -> bytes:
    tp_ev, desc_ev = EVENTOS_MANIFESTACAO[tipo_evento]
    tp_amb = '1' if empresa.ambiente_destino == 'P' else '2'
    doc = _limpar_doc(empresa.pessoa.cpf_cnpj if empresa.pessoa_id else '').zfill(14)
    dh_ev = timezone.localtime().strftime('%Y-%m-%dT%H:%M:%S%z')
    if len(dh_ev) >= 5 and dh_ev[-5] in ('+', '-') and ':' not in dh_ev[-5:]:
        dh_ev = f'{dh_ev[:-2]}:{dh_ev[-2:]}'

    ev = etree.Element('evento', xmlns=NFE_NS, versao='1.00')
    inf = etree.SubElement(ev, 'infEvento', Id=f'ID{tp_ev}{chave_acesso}01')
    etree.SubElement(inf, 'cOrgao').text = '91'  # Ambiente Nacional
    etree.SubElement(inf, 'tpAmb').text = tp_amb
    etree.SubElement(inf, 'CNPJ').text = doc
    etree.SubElement(inf, 'chNFe').text = chave_acesso
    etree.SubElement(inf, 'dhEvento').text = dh_ev
    etree.SubElement(inf, 'tpEvento').text = tp_ev
    etree.SubElement(inf, 'nSeqEvento').text = '1'
    etree.SubElement(inf, 'verEvento').text = '1.00'

    det = etree.SubElement(inf, 'detEvento', versao='1.00')
    etree.SubElement(det, 'descEvento').text = desc_ev
    if tp_ev == '210240':
        etree.SubElement(det, 'xJust').text = (justificativa or '').strip()

    return etree.tostring(ev, encoding='utf-8', xml_declaration=False)


@transaction.atomic
def manifestar_destinatario(nfe_destinada: NFeDestinada, tipo_evento: str, justificativa: str = '') -> dict:
    """
    Envia evento de Manifestação do Destinatário para a SEFAZ Ambiente Nacional (cOrgao=91).
    """
    if tipo_evento not in EVENTOS_MANIFESTACAO:
        raise ValueError('Tipo de manifestação inválido.')
    if tipo_evento == 'NAO_REALIZADA' and len((justificativa or '').strip()) < 15:
        raise ValueError('Para Operação Não Realizada, informe justificativa com no mínimo 15 caracteres.')

    empresa = nfe_destinada.empresa
    xml_ev = _build_evento_manifestacao(empresa, nfe_destinada.chave_acesso, tipo_evento, justificativa)
    xml_assinado = assinar_xml(xml_ev, empresa=empresa, tag_alvo='infEvento')

    xml_str = xml_assinado.decode('utf-8') if isinstance(xml_assinado, bytes) else xml_assinado
    lote = (
        f'<envEvento xmlns="{NFE_NS}" versao="1.00">'
        f'<idLote>{nfe_destinada.pk}</idLote>'
        f'{xml_str}'
        '</envEvento>'
    )
    amb = 'P' if empresa.ambiente_destino == 'P' else 'H'
    ret_xml = SefazClient.enviar_soap(ENDPOINTS_EVENTO_AN[amb], 'nfeRecepcaoEvento', lote, empresa)

    root = etree.fromstring(ret_xml.encode('utf-8'))
    inf = root.find('.//ns:retEvento/ns:infEvento', NS_MAP) or root.find('.//ns:infEvento', NS_MAP)
    if inf is None:
        raise ValueError(f'Retorno de manifestação não reconhecido: {ret_xml[:300]}')

    c_stat = inf.findtext('ns:cStat', '', NS_MAP)
    x_motivo = inf.findtext('ns:xMotivo', '', NS_MAP)
    n_prot = inf.findtext('ns:nProt', '', NS_MAP)

    if c_stat not in ('135', '136', '128', '573'):
        raise ValueError(f'SEFAZ rejeitou manifestação ({c_stat}): {x_motivo}')

    nfe_destinada.manifestacao = tipo_evento
    nfe_destinada.data_manifestacao = timezone.now()
    nfe_destinada.protocolo_manifestacao = n_prot[:30]
    nfe_destinada.save(update_fields=['manifestacao', 'data_manifestacao', 'protocolo_manifestacao'])

    registrar_auditoria(
        acao='TRANSMISSAO',
        modulo='FISCAL',
        descricao=f'Manifestação {tipo_evento} registrada para chave {nfe_destinada.chave_acesso} (Prot. {n_prot}).',
        modelo='NFeDestinada',
        objeto_id=nfe_destinada.pk,
    )

    # Tenta baixar o XML completo automaticamente após Ciência ou Confirmação
    if tipo_evento in ('CIENCIA', 'CONFIRMACAO') and not nfe_destinada.tem_xml_completo:
        try:
            consultar_distribuicao_dfe(empresa, chave_acesso=nfe_destinada.chave_acesso)
        except Exception as exc:
            logger.info('XML completo ainda não disponível após manifestação: %s', exc)

    return {'c_stat': c_stat, 'x_motivo': x_motivo, 'n_prot': n_prot}
