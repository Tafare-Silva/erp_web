"""
Operações completas contra a SEFAZ (NF-e 55 e NFC-e 65):
- Autorização síncrona + consulta automática de recibo assíncrono (NFeRetAutorizacao4)
- Contingência Off-line NFC-e (tpEmis=9) com QR Code offline (digVal) e retransmissão
- Cancelamento (110111), Carta de Correção (110110) e Inutilização (inutNFe)
- Consulta Situação e Status do Serviço
"""

import logging
import time
from lxml import etree

from django.db import transaction
from django.utils import timezone

from apps.fiscal.models import LoteNFe, NFe, NFeEvento, NFeInutilizacao
from apps.fiscal.xml.builder_eventos import (
    build_consulta_recibo,
    build_consulta_situacao,
    build_evento_cancelamento,
    build_evento_cce,
    build_inutilizacao,
    build_status_servico,
    wrap_env_evento,
)
from apps.fiscal.xml.builder_nfe import build_nfe_xml
from apps.fiscal.xml.qrcode_nfce import gerar_url_qrcode_nfce
from apps.fiscal.xml.signer import assinar_xml, montar_nfe_proc, montar_proc_evento
from apps.fiscal.xml.validator import validar_xml
from .client import (
    CSTATS_AUTORIZADO,
    CSTATS_EVENTO_OK,
    CSTATS_INUTILIZACAO_OK,
    CSTATS_LOTE_RECEBIDO,
    SefazClient,
    classificar_cstat_autorizacao,
)
from .endpoints import get_sefaz_urls

logger = logging.getLogger(__name__)

NS_NFE = 'http://www.portalfiscal.inf.br/nfe'
NS_DS = 'http://www.w3.org/2000/09/xmldsig#'
NS_MAP = {'ns': NS_NFE, 'ds': NS_DS}


def gerar_e_assinar_nfe(nfe, validar_xsd: bool = True) -> bytes:
    """
    Gera o XML <NFe>, assina <infNFe> com Certificado A1 e, no caso de NFC-e (65),
    insere <infNFeSupl> na posição exigida pelo XSD (entre <infNFe> e <Signature>),
    inclusive calculando digVal para Contingência Off-line (tpEmis=9).
    """
    is_nfce = str(nfe.modelo) == '65'
    is_offline = is_nfce and int(nfe.tipo_emissao or 1) == 9

    # Gera sem infNFeSupl se for offline (pois precisa do DigestValue da assinatura)
    xml_raw = build_nfe_xml(nfe, incluir_supl_nfce=(is_nfce and not is_offline))
    xml_assinado = assinar_xml(xml_raw, empresa=nfe.empresa, tag_alvo='infNFe')

    if is_offline:
        root = etree.fromstring(xml_assinado)
        dig_val_el = root.find('.//ds:DigestValue', NS_MAP)
        dig_val = (dig_val_el.text or '').strip() if dig_val_el is not None else ''
        url_qr, url_chave = gerar_url_qrcode_nfce(nfe, digest_value_b64=dig_val)

        supl = etree.Element(f'{{{NS_NFE}}}infNFeSupl', nsmap={None: NS_NFE})
        qr_el = etree.SubElement(supl, f'{{{NS_NFE}}}qrCode')
        qr_el.text = etree.CDATA(url_qr)
        etree.SubElement(supl, f'{{{NS_NFE}}}urlChave').text = url_chave

        # Insere <infNFeSupl> imediatamente antes de <Signature>
        sig_el = root.find(f'{{{NS_DS}}}Signature')
        if sig_el is not None:
            sig_el.addprevious(supl)
        else:
            root.append(supl)
        xml_assinado = etree.tostring(root, xml_declaration=False, encoding='UTF-8')

    if validar_xsd:
        validar_xml(xml_assinado, tipo='nfe')

    return xml_assinado


def montar_envi_nfe(xml_nfe_assinado: bytes, id_lote: int | str, sincrono: bool = True, validar_xsd: bool = True) -> bytes:
    envi = etree.Element(f'{{{NS_NFE}}}enviNFe', attrib={'versao': '4.00'}, nsmap={None: NS_NFE})
    etree.SubElement(envi, f'{{{NS_NFE}}}idLote').text = str(id_lote)
    etree.SubElement(envi, f'{{{NS_NFE}}}indSinc').text = '1' if sincrono else '0'
    envi.append(etree.fromstring(xml_nfe_assinado))
    xml_lote = etree.tostring(envi, xml_declaration=False, encoding='UTF-8')
    if validar_xsd:
        validar_xml(xml_lote, tipo='enviNFe')
    return xml_lote


def _extrair_prot_nfe(xml_retorno: str):
    root = etree.fromstring(xml_retorno.encode('utf-8'))
    prot = root.find('.//ns:protNFe', NS_MAP)
    if prot is not None:
        inf = prot.find('ns:infProt', NS_MAP)
        if inf is not None:
            return {
                'cStat': inf.findtext('ns:cStat', '', NS_MAP),
                'xMotivo': inf.findtext('ns:xMotivo', '', NS_MAP),
                'nProt': inf.findtext('ns:nProt', '', NS_MAP),
                'prot_xml': etree.tostring(prot, encoding='unicode'),
            }
    return None


@transaction.atomic
def autorizar_nfe(nfe_id: int, validar_xsd: bool = True) -> NFe:
    from apps.fiscal.services import NFeService

    nfe = NFe.objects.select_related(
        'empresa__pessoa', 'empresa__certificado_digital', 'empresa__cidade_sede__estado', 'destinatario'
    ).prefetch_related('itens__produto', 'pagamentos', 'duplicatas').get(pk=nfe_id)

    empresa = nfe.empresa
    if not empresa.certificado_digital:
        raise ValueError('Vincule um certificado digital A1 ativo à empresa antes de emitir.')

    # Atualiza data_emissao se não estiver em contingência offline (contingência preserva dhEmi original)
    if not nfe.em_contingencia and nfe.status not in ('AUTORIZADO', 'CANCELADO'):
        agora = timezone.now()
        if abs((agora - nfe.data_emissao).total_seconds()) > 180:
            mes_ant, ano_ant = nfe.data_emissao.month, nfe.data_emissao.year
            nfe.data_emissao = agora
            update_fields = ['data_emissao']
            if mes_ant != agora.month or ano_ant != agora.year:
                cnf = nfe.chave_acesso[35:43] if len(nfe.chave_acesso) >= 43 else NFeService.gerar_cnf()
                nfe.chave_acesso = NFeService.gerar_chave_acesso(
                    empresa, agora.year, agora.month,
                    empresa.pessoa.cpf_cnpj, nfe.modelo, nfe.serie, nfe.numero, nfe.tipo_emissao, cnf
                )
                update_fields.append('chave_acesso')
            nfe.save(update_fields=update_fields)

    if nfe.em_contingencia and nfe.xml_enviado:
        xml_assinado = nfe.xml_enviado.encode('utf-8')
    else:
        xml_assinado = gerar_e_assinar_nfe(nfe, validar_xsd=validar_xsd)

    lote_xml = montar_envi_nfe(xml_assinado, id_lote=nfe.pk, sincrono=True, validar_xsd=validar_xsd)
    urls = get_sefaz_urls(empresa.uf_web_service_nfe, empresa.ambiente_destino, nfe.modelo)

    lote, _ = LoteNFe.objects.get_or_create(
        empresa=empresa,
        numero_lote=nfe.pk,
        defaults={'status': 'ENVIADO'},
    )
    nfe.lote = lote
    nfe.xml_enviado = xml_assinado.decode('utf-8')
    nfe.status = 'ENVIADO'
    nfe.data_envio = timezone.now()
    nfe.save(update_fields=['lote', 'xml_enviado', 'status', 'data_envio'])

    try:
        ret_xml = SefazClient.enviar_soap(urls['autorizacao'], 'nfeAutorizacaoLote', lote_xml, empresa)
        lote.xml_retorno = ret_xml
        lote.save(update_fields=['xml_retorno'])
        return _processar_retorno_autorizacao(nfe, xml_assinado, ret_xml, urls)
    except Exception as exc:
        nfe.status = 'CONTINGENCIA' if nfe.em_contingencia else 'REJEITADO'
        nfe.mensagem_retorno = f'Erro comunicação SEFAZ: {exc}'
        nfe.save(update_fields=['status', 'mensagem_retorno'])
        raise


def _processar_retorno_autorizacao(nfe: NFe, xml_assinado: bytes, ret_xml: str, urls: dict) -> NFe:
    prot_info = _extrair_prot_nfe(ret_xml)

    # Se não veio protNFe (lote assíncrono cStat=103), consulta NFeRetAutorizacao4
    if prot_info is None:
        root = etree.fromstring(ret_xml.encode('utf-8'))
        ret_envi = root.find('.//ns:retEnviNFe', NS_MAP)
        if ret_envi is not None:
            c_stat = ret_envi.findtext('ns:cStat', '', NS_MAP)
            x_motivo = ret_envi.findtext('ns:xMotivo', '', NS_MAP)
            n_rec = ret_envi.findtext('.//ns:nRec', '', NS_MAP)
            if c_stat in CSTATS_LOTE_RECEBIDO and n_rec:
                time.sleep(2)
                xml_cons_rec = build_consulta_recibo(nfe.empresa, n_rec)
                ret_rec = SefazClient.enviar_soap(urls['retorno'], 'nfeRetAutorizacaoLote', xml_cons_rec, nfe.empresa)
                prot_info = _extrair_prot_nfe(ret_rec)
                if prot_info is not None:
                    ret_xml = ret_rec
            if prot_info is None:
                nfe.codigo_erro = c_stat
                nfe.mensagem_retorno = x_motivo or 'Retorno SEFAZ sem protocolo.'
                nfe.protocolo = n_rec
                nfe.status = classificar_cstat_autorizacao(c_stat)
                nfe.xml_retorno = ret_xml
                nfe.save(update_fields=['codigo_erro', 'mensagem_retorno', 'protocolo', 'status', 'xml_retorno'])
                return nfe

    if prot_info is None:
        nfe.status = 'REJEITADO'
        nfe.mensagem_retorno = f'Retorno SEFAZ não reconhecido: {ret_xml[:500]}'
        nfe.xml_retorno = ret_xml
        nfe.save(update_fields=['status', 'mensagem_retorno', 'xml_retorno'])
        return nfe

    c_stat = prot_info['cStat']
    nfe.codigo_erro = '' if c_stat in CSTATS_AUTORIZADO else c_stat
    nfe.protocolo = prot_info['nProt']
    nfe.mensagem_retorno = prot_info['xMotivo']
    nfe.status = classificar_cstat_autorizacao(c_stat)
    nfe.xml_retorno = ret_xml

    if c_stat in CSTATS_AUTORIZADO:
        nfe.data_autorizacao = timezone.now()
        try:
            nfe_proc = montar_nfe_proc(xml_assinado, prot_info['prot_xml'])
            nfe.xml_autorizado = nfe_proc.decode('utf-8')
        except Exception as exc:
            logger.warning('Falha ao montar nfeProc para NFe %s: %s', nfe.pk, exc)

    nfe.save(update_fields=[
        'codigo_erro', 'protocolo', 'mensagem_retorno', 'status',
        'data_autorizacao', 'xml_retorno', 'xml_autorizado',
    ])
    return nfe


@transaction.atomic
def emitir_nfce_contingencia_offline(nfe_id: int, justificativa: str, validar_xsd: bool = True) -> NFe:
    """
    Emite NFC-e (modelo 65) em Contingência Off-line (tpEmis=9), recalculando chave de acesso,
    assinando XML, gerando QR Code offline com DigestValue e deixando pronta para impressão imediata.
    """
    from apps.fiscal.services import NFeService

    nfe = NFe.objects.select_related(
        'empresa__pessoa', 'empresa__certificado_digital', 'empresa__cidade_sede__estado', 'destinatario'
    ).prefetch_related('itens__produto', 'pagamentos').get(pk=nfe_id)

    if str(nfe.modelo) != '65':
        raise ValueError('Contingência off-line (tpEmis=9) é permitida apenas para NFC-e (modelo 65).')
    if nfe.status in ('AUTORIZADO', 'CANCELADO'):
        raise ValueError('Nota já finalizada não pode entrar em contingência.')

    just = (justificativa or 'Indisponibilidade temporaria de conexao com a SEFAZ').strip()
    if len(just) < 15:
        raise ValueError('Justificativa de contingência deve ter no mínimo 15 caracteres.')

    agora = timezone.now()
    nfe.tipo_emissao = 9
    nfe.em_contingencia = True
    nfe.dh_contingencia = agora
    nfe.justificativa_contingencia = just[:255]
    nfe.data_emissao = agora

    cnf = nfe.chave_acesso[35:43] if len(nfe.chave_acesso) >= 43 else NFeService.gerar_cnf()
    nfe.chave_acesso = NFeService.gerar_chave_acesso(
        nfe.empresa, agora.year, agora.month,
        nfe.empresa.pessoa.cpf_cnpj, '65', nfe.serie, nfe.numero, 9, cnf
    )

    xml_assinado = gerar_e_assinar_nfe(nfe, validar_xsd=validar_xsd)
    nfe.xml_enviado = xml_assinado.decode('utf-8')
    nfe.status = 'CONTINGENCIA'
    nfe.mensagem_retorno = 'Emitida em Contingência Off-line (aguardando transmissão à SEFAZ em até 24h).'
    nfe.save(update_fields=[
        'tipo_emissao', 'em_contingencia', 'dh_contingencia', 'justificativa_contingencia',
        'data_emissao', 'chave_acesso', 'xml_enviado', 'status', 'mensagem_retorno',
    ])
    return nfe


def retransmitir_contingencias_pendentes(empresa=None) -> list[dict]:
    """Retransmite todas as NFC-e emitidas em contingência offline pendentes de autorização."""
    qs = NFe.objects.filter(modelo='65', status='CONTINGENCIA').order_by('data_emissao')
    if empresa is not None:
        qs = qs.filter(empresa=empresa)

    resultados = []
    for nota in qs:
        try:
            atualizada = autorizar_nfe(nota.pk)
            resultados.append({
                'nfe_id': nota.pk,
                'numero': nota.numero,
                'status': atualizada.status,
                'mensagem': atualizada.mensagem_retorno,
            })
        except Exception as exc:
            resultados.append({
                'nfe_id': nota.pk,
                'numero': nota.numero,
                'status': 'ERRO',
                'mensagem': str(exc),
            })
    return resultados


@transaction.atomic
def cancelar_nfe(nfe_id: int, justificativa: str, validar_xsd: bool = True) -> NFe:
    nfe = NFe.objects.select_related('empresa__pessoa', 'empresa__certificado_digital').get(pk=nfe_id)
    if nfe.status != 'AUTORIZADO':
        raise ValueError('Apenas notas com status AUTORIZADO podem ser canceladas.')
    if not nfe.protocolo:
        raise ValueError('Nota sem protocolo de autorização não pode ser cancelada.')
    just = (justificativa or '').strip()
    if len(just) < 15:
        raise ValueError('Justificativa de cancelamento deve ter no mínimo 15 caracteres.')

    xml_ev = build_evento_cancelamento(nfe, just, sequencia=1)
    xml_ev_assinado = assinar_xml(xml_ev, empresa=nfe.empresa, tag_alvo='infEvento')
    lote_ev = wrap_env_evento(xml_ev_assinado, id_lote=nfe.pk)
    if validar_xsd:
        validar_xml(lote_ev, tipo='envEventoCancNFe')

    urls = get_sefaz_urls(nfe.empresa.uf_web_service_nfe, nfe.empresa.ambiente_destino, nfe.modelo)
    ret_xml = SefazClient.enviar_soap(urls['evento'], 'nfeRecepcaoEvento', lote_ev, nfe.empresa)
    _processar_retorno_evento(nfe, xml_ev_assinado, ret_xml, tipo='CANCELAMENTO', justificativa=just, sequencia=1)
    return nfe


@transaction.atomic
def enviar_cce(nfe_id: int, correcao: str, validar_xsd: bool = True) -> NFeEvento:
    nfe = NFe.objects.select_related('empresa__pessoa', 'empresa__certificado_digital').get(pk=nfe_id)
    if str(nfe.modelo) != '55':
        raise ValueError('Carta de Correção (CC-e) é permitida apenas para NF-e (modelo 55).')
    if nfe.status != 'AUTORIZADO':
        raise ValueError('Apenas NF-e autorizadas podem receber Carta de Correção.')
    texto = (correcao or '').strip()
    if len(texto) < 15:
        raise ValueError('Texto da Carta de Correção deve ter no mínimo 15 caracteres.')

    proxima_seq = nfe.eventos.filter(tipo='CCE', codigo_status__in=list(CSTATS_EVENTO_OK)).count() + 1
    if proxima_seq > 20:
        raise ValueError('Limite máximo de 20 Cartas de Correção por NF-e atingido.')

    xml_ev = build_evento_cce(nfe, texto, sequencia=proxima_seq)
    xml_ev_assinado = assinar_xml(xml_ev, empresa=nfe.empresa, tag_alvo='infEvento')
    lote_ev = wrap_env_evento(xml_ev_assinado, id_lote=nfe.pk)
    if validar_xsd:
        validar_xml(lote_ev, tipo='envCCe')

    urls = get_sefaz_urls(nfe.empresa.uf_web_service_nfe, nfe.empresa.ambiente_destino, '55')
    ret_xml = SefazClient.enviar_soap(urls['evento'], 'nfeRecepcaoEvento', lote_ev, nfe.empresa)
    return _processar_retorno_evento(
        nfe, xml_ev_assinado, ret_xml, tipo='CCE', justificativa=texto, sequencia=proxima_seq
    )


def _processar_retorno_evento(
    nfe: NFe, xml_ev_assinado: bytes, ret_xml: str, tipo: str, justificativa: str, sequencia: int
) -> NFeEvento:
    root = etree.fromstring(ret_xml.encode('utf-8'))
    ret_ev = root.find('.//ns:retEvento', NS_MAP)
    inf = ret_ev.find('ns:infEvento', NS_MAP) if ret_ev is not None else root.find('.//ns:infEvento', NS_MAP)
    if inf is None:
        raise ValueError(f'Retorno de evento não reconhecido pela SEFAZ: {ret_xml[:400]}')

    c_stat = inf.findtext('ns:cStat', '', NS_MAP)
    x_motivo = inf.findtext('ns:xMotivo', '', NS_MAP)
    n_prot = inf.findtext('ns:nProt', '', NS_MAP)

    xml_proc = ''
    if c_stat in CSTATS_EVENTO_OK and ret_ev is not None:
        try:
            xml_proc = montar_proc_evento(xml_ev_assinado, etree.tostring(ret_ev, encoding='unicode')).decode('utf-8')
        except Exception:
            pass

    evento = NFeEvento.objects.create(
        nfe=nfe,
        tipo=tipo,
        sequencia=sequencia,
        protocolo=n_prot,
        codigo_status=c_stat,
        mensagem_retorno=x_motivo,
        xml_enviado=xml_ev_assinado.decode('utf-8'),
        xml_retorno=ret_xml,
        xml_proc=xml_proc,
        justificativa=justificativa,
        numero_cce=sequencia if tipo == 'CCE' else None,
        correcao_cce=justificativa if tipo == 'CCE' else '',
    )

    if tipo == 'CANCELAMENTO' and c_stat in CSTATS_EVENTO_OK:
        nfe.status = 'CANCELADO'
        nfe.data_cancelamento = timezone.now()
        nfe.justificativa_cancelamento = justificativa
        nfe.mensagem_retorno = x_motivo
        nfe.save(update_fields=['status', 'data_cancelamento', 'justificativa_cancelamento', 'mensagem_retorno'])
    elif c_stat not in CSTATS_EVENTO_OK:
        raise ValueError(f'SEFAZ rejeitou evento ({c_stat}): {x_motivo}')

    return evento


@transaction.atomic
def inutilizar_numeracao(
    empresa,
    modelo: str,
    serie: int,
    ano: int,
    numero_inicial: int,
    numero_final: int,
    justificativa: str,
    validar_xsd: bool = True,
) -> NFeInutilizacao:
    just = (justificativa or '').strip()
    if len(just) < 15:
        raise ValueError('Justificativa de inutilização deve ter no mínimo 15 caracteres.')
    if int(numero_final) < int(numero_inicial):
        raise ValueError('Número final deve ser maior ou igual ao número inicial.')

    xml_inut = build_inutilizacao(empresa, modelo, serie, ano, numero_inicial, numero_final, just)
    xml_assinado = assinar_xml(xml_inut, empresa=empresa, tag_alvo='infInut')
    if validar_xsd:
        validar_xml(xml_assinado, tipo='inutNFe')

    inut = NFeInutilizacao.objects.create(
        empresa=empresa,
        modelo=str(modelo),
        serie=int(serie),
        ano=int(ano),
        numero_inicial=int(numero_inicial),
        numero_final=int(numero_final),
        justificativa=just,
        status='PENDENTE',
        xml_enviado=xml_assinado.decode('utf-8'),
    )

    urls = get_sefaz_urls(empresa.uf_web_service_nfe, empresa.ambiente_destino, modelo)
    ret_xml = SefazClient.enviar_soap(urls['inutilizacao'], 'nfeInutilizacaoNF', xml_assinado, empresa)

    root = etree.fromstring(ret_xml.encode('utf-8'))
    inf = root.find('.//ns:infInut', NS_MAP)
    c_stat = inf.findtext('ns:cStat', '', NS_MAP) if inf is not None else ''
    x_motivo = inf.findtext('ns:xMotivo', '', NS_MAP) if inf is not None else ret_xml[:300]
    n_prot = inf.findtext('ns:nProt', '', NS_MAP) if inf is not None else ''

    inut.codigo_status = c_stat
    inut.mensagem_retorno = x_motivo
    inut.protocolo = n_prot
    inut.xml_retorno = ret_xml
    inut.status = 'HOMOLOGADO' if c_stat in CSTATS_INUTILIZACAO_OK else 'REJEITADO'
    inut.save(update_fields=['codigo_status', 'mensagem_retorno', 'protocolo', 'xml_retorno', 'status'])
    return inut


def consultar_situacao_nfe(nfe_id: int) -> dict:
    nfe = NFe.objects.select_related('empresa__pessoa', 'empresa__certificado_digital').get(pk=nfe_id)
    empresa = nfe.empresa
    xml_cons = build_consulta_situacao(empresa, nfe.chave_acesso)
    validar_xml(xml_cons, tipo='consSitNFe')
    urls = get_sefaz_urls(empresa.uf_web_service_nfe, empresa.ambiente_destino, nfe.modelo)
    try:
        ret_xml = SefazClient.enviar_soap(urls['consulta'], 'nfeConsultaNF', xml_cons, empresa)
        root = etree.fromstring(ret_xml.encode('utf-8'))
        prot = root.find('.//ns:protNFe/ns:infProt', NS_MAP)
        if prot is not None:
            return {
                'cStat': prot.findtext('ns:cStat', '', NS_MAP),
                'xMotivo': prot.findtext('ns:xMotivo', '', NS_MAP),
                'nProt': prot.findtext('ns:nProt', '', NS_MAP),
            }
        ret_sit = root.find('.//ns:retConsSitNFe', NS_MAP)
        if ret_sit is not None:
            return {
                'cStat': ret_sit.findtext('ns:cStat', '', NS_MAP),
                'xMotivo': ret_sit.findtext('ns:xMotivo', '', NS_MAP),
                'nProt': '',
            }
        return {'cStat': '999', 'xMotivo': 'Retorno não reconhecido'}
    except Exception as exc:
        return {'cStat': '999', 'xMotivo': f'Erro comunicação: {exc}'}


def consultar_status_servico(empresa, modelo: str = '55') -> dict:
    xml_cons = build_status_servico(empresa)
    validar_xml(xml_cons, tipo='consStatServ')
    urls = get_sefaz_urls(empresa.uf_web_service_nfe, empresa.ambiente_destino, modelo)
    try:
        ret_xml = SefazClient.enviar_soap(urls['status'], 'nfeStatusServicoNF', xml_cons, empresa)
        root = etree.fromstring(ret_xml.encode('utf-8'))
        return {
            'cStat': root.findtext('.//ns:cStat', '', NS_MAP),
            'xMotivo': root.findtext('.//ns:xMotivo', '', NS_MAP),
            'dhRecbto': root.findtext('.//ns:dhRecbto', '', NS_MAP),
            'tMed': root.findtext('.//ns:tMed', '', NS_MAP),
        }
    except Exception as exc:
        return {'cStat': 'ERRO', 'xMotivo': str(exc)[:300]}
