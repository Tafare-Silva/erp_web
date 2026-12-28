"""
Cliente e adaptador de emissão NF-e (55) / NFC-e (65) via Spedy API (docs.spedy.com.br).

Mantém 100% do motor tributário próprio do ERP (ICMS/CSOSN, PIS, COFINS, IPI, rateios),
enviando os valores já calculados para a Spedy transmitir à SEFAZ como Software House.
"""

from datetime import timezone as dt_timezone
from decimal import Decimal
import json
import logging
import time

from django.utils import timezone
import requests

from apps.fiscal.models import NFe

logger = logging.getLogger(__name__)

SPEDY_SANDBOX_URL = 'https://sandbox-api.spedy.com.br/v1'
SPEDY_PROD_URL = 'https://api.spedy.com.br/v1'

FINALIDADE_PARA_SPEDY = {
    1: 'normal',
    2: 'complement',
    3: 'adjustment',
    4: 'devolution',
    5: 'credit',
    6: 'debit',
}

SEFAZ_PAGAMENTO_PARA_SPEDY = {
    1: 'money',
    2: 'cheque',
    3: 'creditCard',
    4: 'debitCard',
    5: 'storeCredit',
    10: 'foodVoucher',
    11: 'mealVoucher',
    12: 'giftCard',
    13: 'fuelVoucher',
    15: 'billetBank',
    16: 'bankDeposit',
    17: 'pix',
    18: 'bankTransfer',
    19: 'cashback',
    90: 'noPayment',
    91: 'deferredPayment',
    99: 'other',
}


class SpedyError(Exception):
    """Erro de comunicação ou validação retornado pela Spedy API."""


def _somente_digitos(valor) -> str:
    return ''.join(ch for ch in str(valor or '') if ch.isdigit())


def _f(valor, casas=2) -> float:
    d = Decimal(str(valor or 0))
    return float(round(d, casas))


class SpedyClient:
    """Cliente HTTP REST para a Spedy API v1."""

    def __init__(self, api_key: str, homologacao: bool = True, timeout: int = 30):
        self.api_key = (api_key or '').strip()
        if not self.api_key:
            raise SpedyError('Spedy API Key (X-Api-Key) não configurada na Empresa.')
        self.homologacao = homologacao
        self.base_url = SPEDY_SANDBOX_URL if homologacao else SPEDY_PROD_URL
        self.timeout = timeout

    def _headers(self, accept: str = 'application/json') -> dict:
        return {
            'X-Api-Key': self.api_key,
            'Content-Type': 'application/json',
            'Accept': accept,
        }

    @staticmethod
    def endpoint_por_modelo(modelo: str) -> str:
        return 'consumer-invoices' if str(modelo) == '65' else 'product-invoices'

    def _request(self, method: str, path: str, json_data=None, accept: str = 'application/json'):
        url = f'{self.base_url}/{path.lstrip("/")}'
        resp = requests.request(
            method=method,
            url=url,
            headers=self._headers(accept=accept),
            json=json_data,
            timeout=self.timeout,
        )
        if resp.status_code >= 400:
            try:
                err_body = resp.json()
                msg = (
                    err_body.get('message')
                    or err_body.get('error')
                    or err_body.get('title')
                    or str(err_body)
                )
            except ValueError:
                msg = resp.text[:400] or f'HTTP {resp.status_code}'
            raise SpedyError(f'Spedy HTTP {resp.status_code}: {msg}')

        if accept != 'application/json':
            return resp.content
        if not resp.content:
            return {}
        return resp.json()

    def emitir(self, modelo: str, payload: dict) -> dict:
        ep = self.endpoint_por_modelo(modelo)
        return self._request('POST', ep, json_data=payload)

    def consultar(self, modelo: str, spedy_id: str) -> dict:
        ep = self.endpoint_por_modelo(modelo)
        return self._request('GET', f'{ep}/{spedy_id}')

    def cancelar(self, modelo: str, spedy_id: str, justificativa: str) -> dict:
        ep = self.endpoint_por_modelo(modelo)
        return self._request('DELETE', f'{ep}/{spedy_id}', json_data={'reason': justificativa})

    def baixar_xml(self, modelo: str, spedy_id: str) -> bytes:
        ep = self.endpoint_por_modelo(modelo)
        return self._request('GET', f'{ep}/{spedy_id}/xml', accept='application/xml')

    def baixar_pdf(self, modelo: str, spedy_id: str) -> bytes:
        ep = self.endpoint_por_modelo(modelo)
        return self._request('GET', f'{ep}/{spedy_id}/pdf', accept='application/pdf')


def _montar_receiver(nfe: NFe) -> dict | None:
    dest = nfe.destinatario
    if not dest:
        return None
    doc = _somente_digitos(dest.cpf_cnpj)
    if str(nfe.modelo) == '65' and len(doc) not in (11, 14):
        return None

    receiver = {
        'name': (dest.nome or 'Consumidor Final')[:60],
    }
    if doc:
        receiver['federalTaxNumber'] = doc
    ie_raw = getattr(dest, 'rg_ie', '') or getattr(dest, 'inscricao_estadual', '') or ''
    ie_digits = _somente_digitos(ie_raw)
    if ie_digits and len(doc) == 14 and 'ISENT' not in str(ie_raw).upper():
        receiver['stateTaxNumber'] = ie_digits
    if getattr(dest, 'email', None):
        receiver['email'] = dest.email.strip()

    if str(nfe.modelo) == '55':
        from apps.fiscal.xml.builder_nfe import _get_endereco
        ender = _get_endereco(dest)
        uf_sigla = ''
        cidade_nome = ''
        if ender and getattr(ender, 'cidade_id', None) and ender.cidade:
            cidade_nome = ender.cidade.nome or ''
            if ender.cidade.estado_id and ender.cidade.estado:
                uf_sigla = getattr(ender.cidade.estado, 'uf', '') or ''
        cep = _somente_digitos(getattr(ender, 'cep', '') if ender else '')
        receiver['address'] = {
            'street': (getattr(ender, 'logradouro', '') if ender else 'Não informado')[:60] or 'Não informado',
            'number': (getattr(ender, 'numero', '') if ender else 'S/N')[:20] or 'S/N',
            'district': (getattr(ender, 'bairro', '') if ender else 'Centro')[:60] or 'Centro',
            'postalCode': cep.zfill(8)[:8] if cep else '00000000',
            'city': {
                'name': cidade_nome or 'Curitiba',
                'state': (uf_sigla or 'PR').upper()[:2],
            },
        }
    return receiver


def _montar_taxes_item(item) -> dict:
    origem = int(item.origem or 0)
    if item.csosn:
        icms = {
            'origin': origem,
            'csosn': int(item.csosn),
        }
    else:
        icms = {
            'origin': origem,
            'cst': str(item.cst_icms or '00').zfill(2),
            'rate': _f(item.aliquota_icms, 2),
            'baseAmount': _f(item.base_calculo_icms, 2),
            'amount': _f(item.valor_icms, 2),
        }

    pis = {'cst': str(item.cst_pis or '49').zfill(2)}
    if Decimal(str(item.valor_pis or 0)) > 0 or Decimal(str(item.aliquota_pis or 0)) > 0:
        pis['rate'] = _f(item.aliquota_pis, 2)
        pis['baseAmount'] = _f(item.base_calculo_pis, 2)
        pis['amount'] = _f(item.valor_pis, 2)

    cofins = {'cst': str(item.cst_cofins or '49').zfill(2)}
    if Decimal(str(item.valor_cofins or 0)) > 0 or Decimal(str(item.aliquota_cofins or 0)) > 0:
        cofins['rate'] = _f(item.aliquota_cofins, 2)
        cofins['baseAmount'] = _f(item.base_calculo_cofins, 2)
        cofins['amount'] = _f(item.valor_cofins, 2)

    taxes = {
        'icms': icms,
        'pis': pis,
        'cofins': cofins,
    }
    if item.cst_ipi and (Decimal(str(item.valor_ipi or 0)) > 0 or Decimal(str(item.aliquota_ipi or 0)) > 0):
        ipi = {
            'cst': str(item.cst_ipi).zfill(2),
            'classificationCode': (getattr(item, 'c_enq_ipi', None) or '999')[:3],
            'rate': _f(item.aliquota_ipi, 2),
            'baseAmount': _f(item.base_calculo_ipi, 2),
            'amount': _f(item.valor_ipi, 2),
        }
        taxes['ipi'] = ipi
    return taxes


def montar_payload_spedy(nfe: NFe) -> dict:
    """Converte uma NFe (já calculada pelo motor próprio) para o JSON da Spedy API."""
    dh = nfe.data_emissao or timezone.now()
    if timezone.is_naive(dh):
        dh = timezone.make_aware(dh, timezone.get_current_timezone())
    effective_date = dh.astimezone(dt_timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')

    receiver = _montar_receiver(nfe)
    nao_contribuinte = not (receiver and receiver.get('stateTaxNumber'))
    payload = {
        'integrationId': f'erp-{nfe.empresa_id}-{nfe.modelo}-{nfe.serie}-{nfe.numero}-{nfe.pk}',
        'effectiveDate': effective_date,
        'operationNature': (nfe.natureza_operacao or 'Venda de mercadoria')[:60],
        'isFinalCustomer': bool(nfe.consumo_final or str(nfe.modelo) == '65' or nao_contribuinte),
    }

    if str(nfe.modelo) == '55':
        tp_op = int(nfe.tipo_operacao if nfe.tipo_operacao is not None else 1)
        payload['operationType'] = 'incoming' if tp_op in (0, 2) else 'outgoing'
        payload['purposeType'] = FINALIDADE_PARA_SPEDY.get(int(nfe.finalidade or 1), 'normal')
        chave_ref = _somente_digitos(getattr(nfe, 'chave_nfe_referenciada', '') or '')
        if len(chave_ref) == 44:
            payload['referencedDocuments'] = [{'accessKey': chave_ref}]

    if receiver:
        payload['receiver'] = receiver

    if int(nfe.finalidade or 1) in (3, 4):
        payments = [{'method': 'noPayment', 'amount': 0.0}]
    else:
        payments = []
        for pg in nfe.pagamentos.all():
            payments.append({
                'method': SEFAZ_PAGAMENTO_PARA_SPEDY.get(int(pg.forma_pagamento or 99), 'other'),
                'amount': _f(pg.valor, 2),
            })
        if not payments:
            payments.append({'method': 'money', 'amount': _f(nfe.valor_total, 2)})
    payload['payments'] = payments

    items = []
    for item in nfe.itens.all().order_by('numero_item'):
        cfop_num = int(_somente_digitos(item.cfop) or 5102)
        ncm_str = _somente_digitos(item.ncm).zfill(8)[:8]
        qtd = _f(item.quantidade, 4) or 1.0
        v_unit = _f(item.valor_unitario, 4)
        v_tot = _f(item.valor_total, 2)
        entry = {
            'code': str(item.codigo_produto or item.numero_item)[:60],
            'description': (item.nome or 'Produto')[:120],
            'ncm': ncm_str,
            'cfop': cfop_num,
            'unit': (item.unidade or 'UN')[:6],
            'quantity': qtd,
            'unitAmount': v_unit,
            'unitTax': (item.unidade or 'UN')[:6],
            'quantityTax': qtd,
            'unitTaxAmount': v_unit,
            'totalAmount': v_tot,
            'taxes': _montar_taxes_item(item),
        }
        if Decimal(str(item.valor_desconto or 0)) > 0:
            entry['discountAmount'] = _f(item.valor_desconto, 2)
        items.append(entry)
    payload['items'] = items

    if nfe.informacoes_adicionais:
        payload['additionalInformation'] = nfe.informacoes_adicionais[:2000]

    return payload


def _extrair_mensagem_spedy(data: dict) -> tuple[str, str]:
    detail = data.get('processingDetail')
    if not isinstance(detail, dict):
        detail = {}
    codigo = str(
        detail.get('code')
        or detail.get('statusCode')
        or data.get('statusCode')
        or data.get('rejectionCode')
        or ''
    ).strip()[:10]
    msg = str(
        detail.get('message')
        or detail.get('reason')
        or detail.get('description')
        or detail.get('error')
        or data.get('statusReason')
        or data.get('rejectionReason')
        or data.get('message')
        or ''
    ).strip()
    if not msg and detail:
        msg = json.dumps(detail, ensure_ascii=False)
    return codigo, msg


def _aplicar_retorno_spedy(nfe: NFe, data: dict, client: SpedyClient) -> NFe:
    status_spedy = str(data.get('status') or '').strip()
    status_lower = status_spedy.lower()
    updates = [
        'provedor_emissao', 'id_externo_provedor', 'status',
        'mensagem_retorno', 'codigo_erro', 'xml_retorno',
    ]

    nfe.provedor_emissao = 'SPEDY'
    if data.get('id'):
        nfe.id_externo_provedor = str(data['id'])
    nfe.xml_retorno = json.dumps(data, ensure_ascii=False, indent=2)

    chave_ret = _somente_digitos(data.get('accessKey') or data.get('key') or '')
    if len(chave_ret) == 44 and chave_ret != nfe.chave_acesso:
        if not NFe.objects.filter(chave_acesso=chave_ret).exclude(pk=nfe.pk).exists():
            nfe.chave_acesso = chave_ret
            updates.append('chave_acesso')

    protocolo_ret = str(data.get('protocol') or data.get('authorizationProtocol') or '').strip()
    if protocolo_ret:
        nfe.protocolo = protocolo_ret[:50]
        updates.append('protocolo')

    codigo_ret, msg_ret = _extrair_mensagem_spedy(data)

    if status_lower == 'authorized':
        nfe.status = 'AUTORIZADO'
        nfe.codigo_erro = ''
        nfe.mensagem_retorno = msg_ret or 'Autorizada pela SEFAZ via Spedy.'
        if not nfe.data_autorizacao:
            nfe.data_autorizacao = timezone.now()
            updates.append('data_autorizacao')
        try:
            xml_bytes = client.baixar_xml(nfe.modelo, nfe.id_externo_provedor)
            if xml_bytes:
                nfe.xml_autorizado = xml_bytes.decode('utf-8', errors='replace')
                updates.append('xml_autorizado')
        except Exception as exc:
            logger.warning('Não foi possível baixar XML da Spedy para NF-e #%s: %s', nfe.pk, exc)
    elif status_lower == 'rejected':
        nfe.status = 'REJEITADO'
        nfe.codigo_erro = codigo_ret
        nfe.mensagem_retorno = f'[{codigo_ret}] {msg_ret}'.strip() if codigo_ret and msg_ret else (msg_ret or 'Nota rejeitada pela SEFAZ via Spedy.')
    elif status_lower == 'denied':
        nfe.status = 'DENEGADO'
        nfe.codigo_erro = codigo_ret
        nfe.mensagem_retorno = f'[{codigo_ret}] {msg_ret}'.strip() if codigo_ret and msg_ret else (msg_ret or 'Uso denegado pela SEFAZ via Spedy.')
    elif status_lower == 'canceled':
        nfe.status = 'CANCELADO'
        nfe.mensagem_retorno = msg_ret or 'Cancelada via Spedy.'
    else:
        nfe.status = 'ENVIADO'
        nfe.mensagem_retorno = msg_ret or f'Em processamento na Spedy ({status_spedy or "enqueued"}).'

    nfe.save(update_fields=list(dict.fromkeys(updates)))
    return nfe


def _client_da_nfe(nfe: NFe) -> SpedyClient:
    empresa = nfe.empresa
    homologacao = str(getattr(empresa, 'ambiente_destino', '2')) != '1'
    return SpedyClient(api_key=empresa.spedy_api_key, homologacao=homologacao)


def spedy_autorizar_nfe(nfe_id: int) -> NFe:
    nfe = NFe.objects.select_related(
        'empresa', 'destinatario'
    ).prefetch_related('itens', 'pagamentos').get(pk=nfe_id)

    client = _client_da_nfe(nfe)
    payload = montar_payload_spedy(nfe)
    resp = client.emitir(nfe.modelo, payload)
    spedy_id = str(resp.get('id') or '')
    if not spedy_id:
        raise SpedyError(f'Spedy não retornou o ID do documento: {resp}')

    nfe.provedor_emissao = 'SPEDY'
    nfe.id_externo_provedor = spedy_id
    nfe.data_envio = timezone.now()
    nfe.status = 'ENVIADO'
    nfe.save(update_fields=['provedor_emissao', 'id_externo_provedor', 'data_envio', 'status'])

    # Aguarda brevemente o processamento assíncrono na SEFAZ (até ~9s)
    ultima = resp
    for _ in range(6):
        st = str(ultima.get('status') or '').lower()
        if st in ('authorized', 'rejected', 'denied', 'canceled'):
            break
        time.sleep(1.5)
        try:
            ultima = client.consultar(nfe.modelo, spedy_id)
        except Exception as exc:
            logger.warning('Falha ao consultar Spedy %s: %s', spedy_id, exc)
            break

    return _aplicar_retorno_spedy(nfe, ultima, client)


def spedy_consultar_nfe(nfe_id: int) -> dict:
    nfe = NFe.objects.select_related('empresa').get(pk=nfe_id)
    if not nfe.id_externo_provedor:
        raise SpedyError('NF-e não possui ID externo na Spedy.')
    client = _client_da_nfe(nfe)
    data = client.consultar(nfe.modelo, nfe.id_externo_provedor)
    nfe = _aplicar_retorno_spedy(nfe, data, client)
    return {
        'sucesso': nfe.status == 'AUTORIZADO',
        'status': nfe.status,
        'protocolo': nfe.protocolo,
        'mensagem': nfe.mensagem_retorno,
    }


def spedy_cancelar_nfe(nfe_id: int, justificativa: str) -> NFe:
    just = (justificativa or '').strip()
    if len(just) < 15:
        raise ValueError('A justificativa de cancelamento deve ter no mínimo 15 caracteres.')
    nfe = NFe.objects.select_related('empresa').get(pk=nfe_id)
    if not nfe.id_externo_provedor:
        raise SpedyError('NF-e não possui ID externo na Spedy para cancelamento.')
    client = _client_da_nfe(nfe)
    client.cancelar(nfe.modelo, nfe.id_externo_provedor, just)
    nfe.status = 'CANCELADO'
    nfe.data_cancelamento = timezone.now()
    nfe.justificativa_cancelamento = just
    nfe.mensagem_retorno = 'Cancelada com sucesso via Spedy.'
    nfe.save(update_fields=['status', 'data_cancelamento', 'justificativa_cancelamento', 'mensagem_retorno'])
    return nfe


def spedy_baixar_pdf_nfe(nfe: NFe) -> bytes:
    if not nfe.id_externo_provedor:
        raise SpedyError('NF-e não possui ID externo na Spedy.')
    client = _client_da_nfe(nfe)
    return client.baixar_pdf(nfe.modelo, nfe.id_externo_provedor)
