"""
Fachada principal de serviços da NFS-e (Padrão Nacional — SEFIN Nacional / ADN).
"""

import json
import logging
from decimal import Decimal
from urllib.parse import quote

from django.conf import settings
from django.core.mail import EmailMessage
from django.db import transaction
from django.db.models import Max
from django.utils import timezone
from lxml import etree

from apps.cadastros.models import Empresa
from apps.fiscal.models import NFSe, ServicoFiscal
from apps.servicos.models import OrdemServico
from .builder_dps import (
    NS_NFSE,
    assinar_xml_nfse,
    build_dps_xml,
    compactar_xml_gzip_b64,
    descompactar_xml_gzip_b64,
    gerar_id_dps,
    validar_xml_nfse,
)
from .builder_eventos import build_evento_cancelamento_nfse
from .calculator import calcular_tributos_nfse
from .client import NFSeNationalClient
from .danfse import obter_danfse_pdf
from .endpoints import get_nfse_endpoints

logger = logging.getLogger(__name__)


class NFSeService:

    @staticmethod
    def _proximo_numero_dps(empresa, serie_dps: str) -> int:
        max_db = NFSe.objects.filter(empresa=empresa, serie_dps=str(serie_dps)).aggregate(Max('numero_dps'))['numero_dps__max'] or 0
        return max(max_db, int(empresa.ultimo_numero_dps or 0)) + 1

    @staticmethod
    def _codigo_municipio_empresa(empresa) -> str:
        if empresa.cidade_sede_id:
            return str(empresa.cidade_sede.codigo_ibge).zfill(7)
        return '4101101'  # Andirá/PR fallback

    @staticmethod
    @transaction.atomic
    def criar_nfse_da_os(ordem_servico_id: int, servico_fiscal_id: int | None = None, usuario=None) -> NFSe:
        """
        Cria uma NFS-e considerando exclusivamente os itens do tipo SERVICO (mão de obra)
        de uma Ordem de Serviço (separado da NF-e/NFC-e das peças).
        """
        ordem = OrdemServico.objects.select_related('pessoa').prefetch_related('itens__servico_fiscal').get(pk=ordem_servico_id)
        if not ordem.pessoa_id:
            raise ValueError('A Ordem de Serviço precisa ter um cliente (tomador) informado.')

        existente = NFSe.objects.filter(
            ordem_servico=ordem,
            status__in=['AUTORIZADO', 'ENVIADO'],
        ).first()
        if existente:
            raise ValueError(f'A OS {ordem.numero} já possui NFS-e #{existente.numero_nfse or existente.numero_dps} ({existente.get_status_display()}).')

        itens_serv = [i for i in ordem.itens.all() if i.tipo == 'SERVICO' and not i.coberto_garantia]
        if not itens_serv:
            raise ValueError('Esta Ordem de Serviço não possui itens de Serviço / Mão de Obra cobráveis.')

        total_serv = sum((Decimal(str(i.vr_total or 0)) for i in itens_serv), Decimal('0.00'))
        if total_serv <= 0:
            raise ValueError('O valor total dos serviços na OS precisa ser maior que zero.')

        empresa = Empresa.objects.select_related('pessoa', 'cidade_sede', 'servico_fiscal_padrao').first()
        if not empresa:
            raise ValueError('Nenhuma empresa cadastrada.')

        serv_fiscal = None
        if servico_fiscal_id:
            serv_fiscal = ServicoFiscal.objects.filter(pk=servico_fiscal_id).first()
        if serv_fiscal is None:
            serv_fiscal = next((i.servico_fiscal for i in itens_serv if i.servico_fiscal_id), None)
        if serv_fiscal is None:
            serv_fiscal = empresa.servico_fiscal_padrao or ServicoFiscal.objects.filter(ativo=True).first()

        linhas_disc = [
            f'Referente a Ordem de Servico {ordem.numero} - {ordem.equipamento_descricao}',
        ]
        for i in itens_serv:
            linhas_disc.append(f'- {i.descricao} ({i.quantidade:g}x R$ {i.vr_unitario:.2f}) = R$ {i.vr_total:.2f}')

        serie = str(empresa.serie_dps or '1')
        numero_dps = NFSeService._proximo_numero_dps(empresa, serie)
        c_mun = NFSeService._codigo_municipio_empresa(empresa)
        id_dps = gerar_id_dps(c_mun, empresa.pessoa.cpf_cnpj, serie, numero_dps)

        nfse = NFSe(
            empresa=empresa,
            ordem_servico=ordem,
            tomador=ordem.pessoa,
            servico_fiscal=serv_fiscal,
            ambiente=empresa.ambiente_destino or 'H',
            serie_dps=serie,
            numero_dps=numero_dps,
            id_dps=id_dps,
            data_competencia=timezone.localdate(),
            codigo_municipio_prestacao=c_mun,
            c_trib_nac=serv_fiscal.c_trib_nac if serv_fiscal else '140101',
            c_trib_mun=serv_fiscal.c_trib_mun if serv_fiscal else '',
            c_nbs=serv_fiscal.c_nbs if serv_fiscal else '',
            discriminacao='\n'.join(linhas_disc),
            regime_especial=empresa.regime_especial_tributacao or '0',
            valor_servicos=total_serv,
            aliquota_iss=serv_fiscal.aliquota_iss if serv_fiscal else Decimal('2.00'),
            iss_retido=serv_fiscal.iss_retido_padrao if serv_fiscal else False,
            status='DIGITACAO',
        )
        calcular_tributos_nfse(nfse, servico_fiscal=serv_fiscal)
        nfse.save()
        nfse.xml_dps_enviado = build_dps_xml(nfse).decode('utf-8')
        nfse.save(update_fields=['xml_dps_enviado'])
        return nfse

    @staticmethod
    @transaction.atomic
    def criar_nfse_manual(
        empresa,
        tomador,
        discriminacao: str,
        valor_servicos,
        servico_fiscal=None,
        valor_desconto=0,
        aliquota_iss=None,
        iss_retido: bool = False,
        codigo_municipio_prestacao: str | None = None,
        data_competencia=None,
    ) -> NFSe:
        serie = str(empresa.serie_dps or '1')
        numero_dps = NFSeService._proximo_numero_dps(empresa, serie)
        c_mun = (codigo_municipio_prestacao or NFSeService._codigo_municipio_empresa(empresa)).zfill(7)[:7]
        id_dps = gerar_id_dps(c_mun, empresa.pessoa.cpf_cnpj, serie, numero_dps)

        nfse = NFSe(
            empresa=empresa,
            tomador=tomador,
            servico_fiscal=servico_fiscal,
            ambiente=empresa.ambiente_destino or 'H',
            serie_dps=serie,
            numero_dps=numero_dps,
            id_dps=id_dps,
            data_competencia=data_competencia or timezone.localdate(),
            codigo_municipio_prestacao=c_mun,
            c_trib_nac=servico_fiscal.c_trib_nac if servico_fiscal else '140101',
            c_trib_mun=servico_fiscal.c_trib_mun if servico_fiscal else '',
            c_nbs=servico_fiscal.c_nbs if servico_fiscal else '',
            discriminacao=discriminacao.strip(),
            regime_especial=empresa.regime_especial_tributacao or '0',
            valor_servicos=Decimal(str(valor_servicos or 0)),
            valor_desconto=Decimal(str(valor_desconto or 0)),
            aliquota_iss=Decimal(str(aliquota_iss)) if aliquota_iss not in (None, '') else (servico_fiscal.aliquota_iss if servico_fiscal else Decimal('2.00')),
            iss_retido=bool(iss_retido),
            status='DIGITACAO',
        )
        calcular_tributos_nfse(nfse, servico_fiscal=servico_fiscal)
        nfse.save()
        nfse.xml_dps_enviado = build_dps_xml(nfse).decode('utf-8')
        nfse.save(update_fields=['xml_dps_enviado'])
        return nfse

    @staticmethod
    @transaction.atomic
    def emitir_nfse(nfse_id: int) -> NFSe:
        """Gera/assina DPS, compacta em GZip+Base64 e transmite à API SEFIN Nacional."""
        nfse = NFSe.objects.select_related(
            'empresa__pessoa', 'empresa__certificado_digital', 'empresa__cidade_sede', 'tomador'
        ).get(pk=nfse_id)

        if nfse.status == 'AUTORIZADO':
            return nfse

        xml_raw = build_dps_xml(nfse)
        xml_assinado = assinar_xml_nfse(xml_raw, empresa=nfse.empresa, tag_alvo='infDPS')
        ok_xsd, erros_xsd = validar_xml_nfse(xml_assinado, 'DPS_v1.02.xsd')
        if not ok_xsd:
            nfse.xml_dps_enviado = xml_assinado.decode('utf-8')
            nfse.status = 'REJEITADO'
            nfse.codigo_erro = 'XSD'
            nfse.mensagem_retorno = 'Erro local no esquema XML DPS v1.02: ' + ' | '.join(erros_xsd[:3])
            nfse.save(update_fields=['xml_dps_enviado', 'status', 'codigo_erro', 'mensagem_retorno'])
            raise ValueError(nfse.mensagem_retorno)
        dps_b64 = compactar_xml_gzip_b64(xml_assinado)

        nfse.xml_dps_enviado = xml_assinado.decode('utf-8')
        nfse.status = 'ENVIADO'
        nfse.save(update_fields=['xml_dps_enviado', 'status'])

        status_code, body = NFSeNationalClient.emitir_dps(nfse.empresa, dps_b64, ambiente=nfse.ambiente)
        nfse.xml_retorno = json.dumps(body, ensure_ascii=False)

        if status_code in (200, 201) and (body.get('nfseXmlGZipB64') or body.get('chaveAcesso')):
            nfse.chave_acesso = body.get('chaveAcesso', '') or nfse.chave_acesso
            xml_aut = descompactar_xml_gzip_b64(body.get('nfseXmlGZipB64', ''))
            if xml_aut:
                nfse.xml_nfse_autorizada = xml_aut
                try:
                    root = etree.fromstring(xml_aut.encode('utf-8'))
                    ns = {'ns': NS_NFSE}
                    nfse.numero_nfse = root.findtext('.//ns:infNFSe/ns:nNFSe', '', ns) or nfse.numero_nfse
                    if not nfse.chave_acesso:
                        inf_el = root.find('.//ns:infNFSe', ns)
                        if inf_el is not None:
                            nfse.chave_acesso = (inf_el.get('Id') or '').replace('NFS', '')
                except Exception:
                    pass
            nfse.status = 'AUTORIZADO'
            nfse.data_autorizacao = timezone.now()
            nfse.codigo_erro = ''
            nfse.mensagem_retorno = 'NFS-e autorizada pela SEFIN Nacional.'
        else:
            erros = body.get('erros') or []
            if erros and isinstance(erros, list):
                primeiro = erros[0] if isinstance(erros[0], dict) else {'Descricao': str(erros[0])}
                nfse.codigo_erro = str(primeiro.get('Codigo') or primeiro.get('codigo') or status_code)[:30]
                nfse.mensagem_retorno = ' | '.join(
                    f"[{e.get('Codigo', '')}] {e.get('Descricao', e)}" if isinstance(e, dict) else str(e)
                    for e in erros
                )
            else:
                nfse.codigo_erro = str(status_code)
                nfse.mensagem_retorno = body.get('mensagem') or body.get('raw') or f'HTTP {status_code}'
            nfse.status = 'REJEITADO'

        nfse.save(update_fields=[
            'chave_acesso', 'numero_nfse', 'xml_nfse_autorizada', 'xml_retorno',
            'status', 'data_autorizacao', 'codigo_erro', 'mensagem_retorno',
        ])
        return nfse

    @staticmethod
    @transaction.atomic
    def cancelar_nfse(nfse_id: int, justificativa: str, codigo_motivo: str = '1') -> NFSe:
        nfse = NFSe.objects.select_related('empresa__pessoa', 'empresa__certificado_digital').get(pk=nfse_id)
        if nfse.status != 'AUTORIZADO':
            raise ValueError('Apenas NFS-e autorizadas podem ser canceladas.')
        just = (justificativa or '').strip()
        if len(just) < 15:
            raise ValueError('Justificativa deve ter no mínimo 15 caracteres.')

        xml_ev = build_evento_cancelamento_nfse(nfse, just, codigo_motivo=codigo_motivo)
        xml_ev_ass = assinar_xml_nfse(xml_ev, empresa=nfse.empresa, tag_alvo='infPedReg')
        ev_b64 = compactar_xml_gzip_b64(xml_ev_ass)

        status_code, body = NFSeNationalClient.registrar_evento(nfse.empresa, nfse.chave_acesso, ev_b64, ambiente=nfse.ambiente)
        if status_code in (200, 201):
            nfse.status = 'CANCELADO'
            nfse.data_cancelamento = timezone.now()
            nfse.justificativa_cancelamento = just
            nfse.mensagem_retorno = 'NFS-e cancelada na SEFIN Nacional.'
            nfse.save(update_fields=['status', 'data_cancelamento', 'justificativa_cancelamento', 'mensagem_retorno'])
            return nfse

        raise ValueError(f'SEFIN Nacional rejeitou cancelamento (HTTP {status_code}): {body}')

    @staticmethod
    def consultar_convenio_municipio(empresa, codigo_ibge: str | None = None) -> dict:
        c_mun = codigo_ibge or NFSeService._codigo_municipio_empresa(empresa)
        amb = 'P' if str(empresa.ambiente_destino).upper() in ('P', '1') else 'H'
        status_code, body = NFSeNationalClient.consultar_convenio_municipio(empresa, c_mun, ambiente=amb)
        res = {'http_status': status_code, 'codigo_ibge': c_mun, 'dados': body}
        if amb == 'H' and status_code != 200:
            st_prod, body_prod = NFSeNationalClient.consultar_convenio_municipio(empresa, c_mun, ambiente='P')
            res['producao_http_status'] = st_prod
            res['dados_producao'] = body_prod
        return res

    @staticmethod
    def montar_link_whatsapp(nfse) -> str:
        emp = nfse.empresa
        nome_emp = emp.nome_fantasia or emp.razao_social
        fone = ''.join(filter(str.isdigit, (nfse.tomador.celular_principal or nfse.tomador.telefone_fixo or '')))
        if fone and not fone.startswith('55') and len(fone) in (10, 11):
            fone = '55' + fone
        urls = get_nfse_endpoints(nfse.ambiente)
        linhas = [
            f'*{nome_emp}*',
            f'NFS-e: *{nfse.numero_nfse or f"DPS {nfse.numero_dps}"}* ({nfse.get_status_display()})',
            f'Tomador: {nfse.tomador.nome}',
            f'Valor dos Serviços: R$ {nfse.valor_servicos:.2f}',
            f'Valor Líquido: *R$ {nfse.valor_liquido:.2f}*',
        ]
        if nfse.chave_acesso:
            linhas.append(f'Chave: {nfse.chave_acesso}')
            linhas.append(f'Consulta: {urls["portal_consulta"]}/?chave={nfse.chave_acesso}')
        texto = quote('\n'.join(linhas))
        return f'https://wa.me/{fone}?text={texto}' if fone else f'https://wa.me/?text={texto}'

    @staticmethod
    def enviar_email_nfse(nfse, destinatario_email: str | None = None) -> bool:
        destino = (destinatario_email or nfse.tomador.email_nfe or nfse.tomador.email or '').strip()
        if not destino:
            raise ValueError('Tomador não possui e-mail cadastrado.')

        pdf_bytes = obter_danfse_pdf(nfse)
        xml_str = nfse.xml_oficial
        num = nfse.numero_nfse or f'DPS-{nfse.numero_dps}'

        email = EmailMessage(
            subject=f'NFS-e {num} - {nfse.empresa.nome_fantasia or nfse.empresa.razao_social}',
            body=(
                f'Olá {nfse.tomador.nome},\n\n'
                f'Segue em anexo a Nota Fiscal de Serviços Eletrônica (NFS-e {num}) '
                f'no valor líquido de R$ {nfse.valor_liquido:.2f}.\n\n'
                f'Atenciosamente,\n{nfse.empresa.nome_fantasia or nfse.empresa.razao_social}'
            ),
            from_email=getattr(settings, 'DEFAULT_FROM_EMAIL', None),
            to=[destino],
        )
        email.attach(f'DANFSE-{num}.pdf', pdf_bytes, 'application/pdf')
        if xml_str:
            email.attach(f'NFSe-{num}.xml', xml_str.encode('utf-8'), 'application/xml')
        email.send(fail_silently=False)
        return True

    @staticmethod
    @transaction.atomic
    def importar_xml_nfse_autorizada(nfse_id: int, xml_bytes: bytes) -> NFSe:
        """
        Modo MEI / Emissão Assistida (Portal gov.br):
        Importa o XML oficial da NFS-e baixado no Portal Nacional (nfse.gov.br/EmissorNacional),
        extrai número, chave de acesso e marca a NFS-e como AUTORIZADO.
        """
        nfse = NFSe.objects.get(pk=nfse_id)
        if not xml_bytes:
            raise ValueError('Selecione o arquivo XML da NFS-e.')

        try:
            root = etree.fromstring(xml_bytes)
        except etree.XMLSyntaxError as exc:
            raise ValueError(f'Arquivo XML inválido: {exc}')

        # Busca ignorando namespace para compatibilidade com variações do Portal Nacional
        inf = root.find('.//{*}infNFSe')
        if inf is None and root.tag.endswith('infNFSe'):
            inf = root
        if inf is None:
            raise ValueError('O XML enviado não parece ser uma NFS-e Nacional (tag <infNFSe> não encontrada).')

        chave = (inf.get('Id') or '').replace('NFS', '').strip()
        numero = (inf.findtext('{*}nNFSe') or '').strip()
        cod_ver = (inf.findtext('{*}cVerif') or '').strip()

        if not numero and not chave:
            raise ValueError('Não foi possível identificar o número ou a chave de acesso no XML.')

        nfse.xml_nfse_autorizada = xml_bytes.decode('utf-8', errors='replace')
        nfse.chave_acesso = chave[:60] or nfse.chave_acesso
        nfse.numero_nfse = numero[:30] or nfse.numero_nfse
        if cod_ver:
            nfse.codigo_verificacao = cod_ver[:60]
        nfse.status = 'AUTORIZADO'
        nfse.data_autorizacao = timezone.now()
        nfse.codigo_erro = ''
        nfse.mensagem_retorno = 'NFS-e importada do Portal Nacional (Modo MEI / gov.br).'
        nfse.save(update_fields=[
            'xml_nfse_autorizada', 'chave_acesso', 'numero_nfse', 'codigo_verificacao',
            'status', 'data_autorizacao', 'codigo_erro', 'mensagem_retorno',
        ])
        return nfse

    @staticmethod
    @transaction.atomic
    def confirmar_emissao_manual_mei(
        nfse_id: int, numero_nfse: str, chave_acesso: str = '', codigo_verificacao: str = ''
    ) -> NFSe:
        """
        Modo MEI / Emissão Assistida: confirma manualmente uma NFS-e emitida no Portal gov.br
        informando o número e opcionalmente a chave de acesso de 50 caracteres.
        """
        nfse = NFSe.objects.get(pk=nfse_id)
        num = (numero_nfse or '').strip()[:30]
        chave = (chave_acesso or '').strip()[:60]
        if not num and not chave:
            raise ValueError('Informe ao menos o Número da NFS-e ou a Chave de Acesso.')

        if num:
            nfse.numero_nfse = num
        if chave:
            nfse.chave_acesso = chave
        if codigo_verificacao:
            nfse.codigo_verificacao = codigo_verificacao.strip()[:60]
        nfse.status = 'AUTORIZADO'
        nfse.data_autorizacao = nfse.data_autorizacao or timezone.now()
        nfse.codigo_erro = ''
        nfse.mensagem_retorno = 'NFS-e confirmada manualmente (Modo MEI / Portal gov.br).'
        nfse.save(update_fields=[
            'numero_nfse', 'chave_acesso', 'codigo_verificacao',
            'status', 'data_autorizacao', 'codigo_erro', 'mensagem_retorno',
        ])
        return nfse
