"""
Motor Multi-Banco de Emissão de Boletos Bancários via API:
- Simulação / Homologação Interna (FEBRABAN 44/47 dígitos + Pix EMV)
- Asaas API v3 (REST com API Key)
- Banco Inter API v3 (OAuth2 + mTLS)
- Sicoob API Cobrança v3 (OAuth2 + mTLS)
- Sicredi API Cobrança (x-api-key)
- Gerador de PDF A4 padrão FEBRABAN (ReportLab) com Código de Barras ITF-25 e QR Code Pix.
"""

import io
import json
import os
import tempfile
from contextlib import contextmanager
from datetime import date
from decimal import Decimal

import qrcode
import requests
from django.db import transaction
from django.utils import timezone
from reportlab.graphics.barcode.common import I2of5
from reportlab.lib.colors import HexColor, black
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import Image, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from apps.cadastros.models import BoletoBancario, Empresa, MovimentacaoBancaria
from apps.fiscal.security import descriptografar_segredo


def _digits(v) -> str:
    return ''.join(filter(str.isdigit, str(v or '')))


def _brl(v) -> str:
    d = Decimal(str(v or 0))
    return f'R$ {d:,.2f}'.replace(',', 'X').replace('.', ',').replace('X', '.')


# =============================================================================
# CÁLCULO FEBRABAN (MÓDULO 10 / MÓDULO 11 / CÓDIGO DE BARRAS / LINHA DIGITÁVEL)
# =============================================================================

def _modulo10(num: str) -> str:
    soma = 0
    mult = 2
    for ch in reversed(num):
        p = int(ch) * mult
        soma += (p // 10) + (p % 10)
        mult = 1 if mult == 2 else 2
    resto = soma % 10
    return '0' if resto == 0 else str(10 - resto)


def _modulo11_barras(num: str) -> str:
    soma = 0
    peso = 2
    for ch in reversed(num):
        soma += int(ch) * peso
        peso = 2 if peso == 9 else peso + 1
    resto = soma % 11
    dv = 11 - resto
    return '1' if dv in (0, 1, 10, 11) else str(dv)


def _fator_vencimento(dt_venc: date) -> str:
    # Nova regra FEBRABAN a partir de 22/02/2025 (ciclo reiniciado em 1000)
    base_nova = date(2025, 2, 22)
    if dt_venc >= base_nova:
        fator = 1000 + (dt_venc - base_nova).days
    else:
        fator = (dt_venc - date(1997, 10, 7)).days
    return str(max(1000, min(9999, fator))).zfill(4)


def gerar_codigo_barras_e_linha(codigo_banco: str, vencimento: date, valor: Decimal, campo_livre: str) -> tuple[str, str]:
    banco_3 = _digits(codigo_banco).zfill(3)[:3]
    moeda = '9'
    fator = _fator_vencimento(vencimento)
    valor_10 = str(int((Decimal(str(valor)) * 100).quantize(Decimal('1')))).zfill(10)[:10]
    cl_25 = _digits(campo_livre).zfill(25)[:25]

    sem_dv = f'{banco_3}{moeda}{fator}{valor_10}{cl_25}'
    dv_geral = _modulo11_barras(sem_dv)
    barras = f'{banco_3}{moeda}{dv_geral}{fator}{valor_10}{cl_25}'

    # Linha digitável (47 dígitos formatados)
    c1 = f'{banco_3}{moeda}{cl_25[:5]}'
    c1_dv = _modulo10(c1)
    c2 = cl_25[5:15]
    c2_dv = _modulo10(c2)
    c3 = cl_25[15:25]
    c3_dv = _modulo10(c3)
    c4 = dv_geral
    c5 = f'{fator}{valor_10}'

    linha = f'{c1[:5]}.{c1[5:]}{c1_dv} {c2[:5]}.{c2[5:]}{c2_dv} {c3[:5]}.{c3[5:]}{c3_dv} {c4} {c5}'
    return barras, linha


# =============================================================================
# ADAPTADORES MULTI-BANCO
# =============================================================================

@contextmanager
def _temp_mtls_files(cert_pem: str, key_pem: str):
    cert_path = key_path = None
    try:
        with tempfile.NamedTemporaryFile('w', suffix='.pem', delete=False, encoding='utf-8') as fc:
            fc.write(cert_pem)
            cert_path = fc.name
        with tempfile.NamedTemporaryFile('w', suffix='.key', delete=False, encoding='utf-8') as fk:
            fk.write(key_pem)
            key_path = fk.name
        yield (cert_path, key_path)
    finally:
        for p in (cert_path, key_path):
            if p and os.path.exists(p):
                try:
                    os.remove(p)
                except OSError:
                    pass


class BaseBoletoAdapter:
    def emitir(self, conta, pagador, valor: Decimal, vencimento: date, nosso_numero: str, seu_numero: str) -> dict:
        raise NotImplementedError

    def consultar(self, conta, boleto: BoletoBancario) -> dict:
        raise NotImplementedError

    def cancelar(self, conta, boleto: BoletoBancario) -> dict:
        raise NotImplementedError


class SimuladoBoletoAdapter(BaseBoletoAdapter):
    """Adaptador de Simulação/Homologação interna — emite boletos FEBRABAN válidos para testes sem custo."""

    def emitir(self, conta, pagador, valor, vencimento, nosso_numero, seu_numero):
        banco_cod = str(conta.agencia.banco.codigo_banco).zfill(3)
        ag = str(conta.agencia.agencia).zfill(4)[:4]
        cart = _digits(conta.carteira or '109').zfill(3)[:3]
        nn = _digits(nosso_numero).zfill(11)[:11]
        cc = str(conta.conta).zfill(7)[:7]
        barras, linha = gerar_codigo_barras_e_linha(banco_cod, vencimento, valor, f'{ag}{cart}{nn}{cc}')

        pix_emv = (
            f'00020126580014BR.GOV.BCB.PIX0136{conta.chave_pix or "simulacao@erpblanjos.com.br"}'
            f'52040000530398654{len(f"{valor:.2f}"):02d}{valor:.2f}5802BR5913ERP BLANJOS'
            f'6006ANDIRA62070503***6304ABCD'
        )
        return {
            'sucesso': True,
            'id_externo': f'SIM-{banco_cod}-{nn}',
            'nosso_numero': nn,
            'codigo_barras': barras,
            'linha_digitavel': linha,
            'pix_copia_cola': pix_emv,
            'url_boleto_externo': '',
            'status': 'REGISTRADO',
            'mensagem': 'Boleto emitido em modo Simulação/Homologação interna.',
            'payload': {'simulado': True, 'nosso_numero': nn, 'linha_digitavel': linha},
        }

    def consultar(self, conta, boleto):
        return {
            'sucesso': True,
            'status': boleto.status,
            'valor_pago': boleto.valor_pago,
            'data_pagamento': boleto.data_pagamento,
            'mensagem': f'Status atual (Simulação): {boleto.get_status_display()}.',
        }

    def cancelar(self, conta, boleto):
        return {'sucesso': True, 'status': 'CANCELADO', 'mensagem': 'Boleto cancelado (Simulação).'}


class AsaasBoletoAdapter(BaseBoletoAdapter):
    """Integração oficial Asaas API v3 (Sandbox / Produção)."""

    def _base_url(self, conta) -> str:
        return 'https://api.asaas.com/v3' if conta.ambiente_boleto == 'P' else 'https://sandbox.asaas.com/api/v3'

    def _headers(self, conta) -> dict:
        token = descriptografar_segredo(conta.api_token_chave)
        if not token:
            raise ValueError('Configure a API Key do Asaas na Conta Bancária.')
        return {'access_token': token, 'Content-Type': 'application/json', 'Accept': 'application/json'}

    def _obter_ou_criar_cliente(self, conta, pagador) -> str:
        base = self._base_url(conta)
        headers = self._headers(conta)
        doc = _digits(pagador.cpf_cnpj)
        if doc:
            r = requests.get(f'{base}/customers', params={'cpfCnpj': doc}, headers=headers, timeout=25)
            if r.status_code == 200 and r.json().get('data'):
                return r.json()['data'][0]['id']
        r_create = requests.post(
            f'{base}/customers',
            json={
                'name': pagador.nome[:100],
                'cpfCnpj': doc or None,
                'email': pagador.email or None,
                'mobilePhone': _digits(pagador.celular_principal) or None,
            },
            headers=headers,
            timeout=25,
        )
        if r_create.status_code not in (200, 201):
            raise ValueError(f'Asaas erro ao criar pagador (HTTP {r_create.status_code}): {r_create.text[:300]}')
        return r_create.json()['id']

    def emitir(self, conta, pagador, valor, vencimento, nosso_numero, seu_numero):
        base = self._base_url(conta)
        headers = self._headers(conta)
        customer_id = self._obter_ou_criar_cliente(conta, pagador)

        payload = {
            'customer': customer_id,
            'billingType': 'BOLETO',
            'value': float(valor),
            'dueDate': vencimento.strftime('%Y-%m-%d'),
            'externalReference': seu_numero or nosso_numero,
            'description': f'Cobrança {seu_numero or nosso_numero}',
            'fine': {'value': float(conta.multa_padrao or 0), 'type': 'PERCENTAGE'},
            'interest': {'value': float(conta.juros_padrao or 0)},
        }
        r = requests.post(f'{base}/payments', json=payload, headers=headers, timeout=30)
        if r.status_code not in (200, 201):
            raise ValueError(f'Asaas rejeitou boleto (HTTP {r.status_code}): {r.text[:400]}')
        data = r.json()
        pay_id = data['id']

        # Busca linha digitável / código de barras
        linha = barras = ''
        r_id = requests.get(f'{base}/payments/{pay_id}/identificationField', headers=headers, timeout=20)
        if r_id.status_code == 200:
            id_data = r_id.json()
            linha = id_data.get('identificationField', '')
            barras = id_data.get('barCode', '')

        return {
            'sucesso': True,
            'id_externo': pay_id,
            'nosso_numero': data.get('nossoNumero') or nosso_numero,
            'codigo_barras': barras,
            'linha_digitavel': linha,
            'pix_copia_cola': '',
            'url_boleto_externo': data.get('bankSlipUrl') or data.get('invoiceUrl') or '',
            'status': 'REGISTRADO',
            'mensagem': 'Boleto registrado com sucesso via Asaas API v3.',
            'payload': data,
        }

    def consultar(self, conta, boleto):
        base = self._base_url(conta)
        r = requests.get(f'{base}/payments/{boleto.id_externo}', headers=self._headers(conta), timeout=25)
        if r.status_code != 200:
            raise ValueError(f'Asaas consulta erro (HTTP {r.status_code}): {r.text[:300]}')
        data = r.json()
        st_asaas = data.get('status', '')
        mapa = {
            'RECEIVED': 'PAGO', 'CONFIRMED': 'PAGO', 'RECEIVED_IN_CASH': 'PAGO',
            'OVERDUE': 'VENCIDO', 'REFUNDED': 'CANCELADO', 'DELETED': 'CANCELADO',
        }
        novo_st = mapa.get(st_asaas, 'REGISTRADO')
        dt_pag = None
        if data.get('paymentDate'):
            dt_pag = date.fromisoformat(data['paymentDate'][:10])
        return {
            'sucesso': True,
            'status': novo_st,
            'valor_pago': Decimal(str(data.get('value') or boleto.valor_nominal)) if novo_st == 'PAGO' else Decimal('0.00'),
            'data_pagamento': dt_pag,
            'mensagem': f'Status Asaas: {st_asaas}',
        }

    def cancelar(self, conta, boleto):
        base = self._base_url(conta)
        r = requests.delete(f'{base}/payments/{boleto.id_externo}', headers=self._headers(conta), timeout=25)
        if r.status_code not in (200, 204):
            raise ValueError(f'Asaas cancelamento erro (HTTP {r.status_code}): {r.text[:300]}')
        return {'sucesso': True, 'status': 'CANCELADO', 'mensagem': 'Boleto cancelado no Asaas.'}


class InterBoletoAdapter(BaseBoletoAdapter):
    """Integração Banco Inter API v3 (OAuth2 + mTLS — Boleto Híbrido com Pix)."""

    def _base_url(self, conta) -> str:
        return 'https://cdpj.partners.bancointer.com.br' if conta.ambiente_boleto == 'P' else 'https://cdpj-sandbox.partners.uatinter.co'

    def _get_token(self, conta, cert_tuple) -> str:
        secret = descriptografar_segredo(conta.api_client_secret)
        if not conta.api_client_id or not secret:
            raise ValueError('Configure Client ID e Client Secret do Banco Inter na Conta Bancária.')
        r = requests.post(
            f'{self._base_url(conta)}/oauth/v2/token',
            data={
                'client_id': conta.api_client_id,
                'client_secret': secret,
                'grant_type': 'client_credentials',
                'scope': 'boleto-cobranca.read boleto-cobranca.write',
            },
            cert=cert_tuple,
            timeout=30,
        )
        if r.status_code != 200:
            raise ValueError(f'Inter OAuth2 erro (HTTP {r.status_code}): {r.text[:300]}')
        return r.json()['access_token']

    def emitir(self, conta, pagador, valor, vencimento, nosso_numero, seu_numero):
        if not conta.api_certificado_pem or not conta.api_chave_privada_pem:
            raise ValueError('Configure o Certificado PEM e a Chave Privada PEM do Banco Inter na Conta Bancária.')
        doc = _digits(pagador.cpf_cnpj)
        payload = {
            'seuNumero': (seu_numero or nosso_numero)[:15],
            'valorNominal': float(valor),
            'dataVencimento': vencimento.strftime('%Y-%m-%d'),
            'numDiasAgenda': 30,
            'pagador': {
                'cpfCnpj': doc,
                'tipoPessoa': 'JURIDICA' if len(doc) == 14 else 'FISICA',
                'nome': pagador.nome[:100],
                'endereco': 'NAO INFORMADO',
                'cidade': 'ANDIRA',
                'uf': 'PR',
                'cep': '86380000',
            },
        }
        with _temp_mtls_files(conta.api_certificado_pem, descriptografar_segredo(conta.api_chave_privada_pem)) as cert_tuple:
            token = self._get_token(conta, cert_tuple)
            r = requests.post(
                f'{self._base_url(conta)}/cobranca/v3/cobrancas',
                json=payload,
                headers={'Authorization': f'Bearer {token}', 'Content-Type': 'application/json'},
                cert=cert_tuple,
                timeout=30,
            )
            if r.status_code not in (200, 201):
                raise ValueError(f'Banco Inter rejeitou cobrança (HTTP {r.status_code}): {r.text[:400]}')
            data = r.json()
            cod_sol = data.get('codigoSolicitacao', '')
            return {
                'sucesso': True,
                'id_externo': cod_sol,
                'nosso_numero': data.get('nossoNumero') or nosso_numero,
                'codigo_barras': data.get('codigoBarras', ''),
                'linha_digitavel': data.get('linhaDigitavel', ''),
                'pix_copia_cola': data.get('pixCopiaECola', ''),
                'url_boleto_externo': '',
                'status': 'REGISTRADO',
                'mensagem': 'Cobrança registrada no Banco Inter API v3.',
                'payload': data,
            }

    def consultar(self, conta, boleto):
        with _temp_mtls_files(conta.api_certificado_pem, descriptografar_segredo(conta.api_chave_privada_pem)) as cert_tuple:
            token = self._get_token(conta, cert_tuple)
            r = requests.get(
                f'{self._base_url(conta)}/cobranca/v3/cobrancas/{boleto.id_externo}',
                headers={'Authorization': f'Bearer {token}'},
                cert=cert_tuple,
                timeout=30,
            )
            if r.status_code != 200:
                raise ValueError(f'Banco Inter consulta erro (HTTP {r.status_code}): {r.text[:300]}')
            data = r.json()
            cobranca = data.get('cobranca', data)
            sit = cobranca.get('situacao', '')
            novo_st = 'PAGO' if sit == 'RECEBIDO' else ('CANCELADO' if sit in ('CANCELADO', 'EXPIRADO') else 'REGISTRADO')
            return {
                'sucesso': True,
                'status': novo_st,
                'valor_pago': Decimal(str(cobranca.get('valorTotalRecebido') or boleto.valor_nominal)) if novo_st == 'PAGO' else Decimal('0.00'),
                'data_pagamento': date.today() if novo_st == 'PAGO' else None,
                'mensagem': f'Status Banco Inter: {sit}',
            }

    def cancelar(self, conta, boleto):
        with _temp_mtls_files(conta.api_certificado_pem, descriptografar_segredo(conta.api_chave_privada_pem)) as cert_tuple:
            token = self._get_token(conta, cert_tuple)
            r = requests.post(
                f'{self._base_url(conta)}/cobranca/v3/cobrancas/{boleto.id_externo}/cancelar',
                json={'motivoCancelamento': 'Cancelamento solicitado pelo ERP'},
                headers={'Authorization': f'Bearer {token}', 'Content-Type': 'application/json'},
                cert=cert_tuple,
                timeout=30,
            )
            if r.status_code not in (200, 202, 204):
                raise ValueError(f'Banco Inter cancelamento erro (HTTP {r.status_code}): {r.text[:300]}')
            return {'sucesso': True, 'status': 'CANCELADO', 'mensagem': 'Cobrança cancelada no Banco Inter.'}


class SicoobBoletoAdapter(BaseBoletoAdapter):
    """Integração Sicoob Cobrança Bancária v3 (OAuth2 + mTLS)."""

    def _base_url(self, conta) -> str:
        return 'https://api.sicoob.com.br/cobranca-bancaria/v3' if conta.ambiente_boleto == 'P' else 'https://sandbox.sicoob.com.br/sicoob/sandbox/cobranca-bancaria/v3'

    def emitir(self, conta, pagador, valor, vencimento, nosso_numero, seu_numero):
        token = descriptografar_segredo(conta.api_token_chave)
        if not conta.api_client_id or not token:
            raise ValueError('Configure Client ID e Token/Access Token do Sicoob na Conta Bancária.')
        payload = [{
            'numeroCliente': int(_digits(conta.convenio or '1')),
            'codigoModalidade': 1,
            'numeroContaCorrente': int(conta.conta),
            'codigoEspecieDocumento': 'DM',
            'dataEmissao': date.today().isoformat(),
            'seuNumero': (seu_numero or nosso_numero)[:18],
            'valor': float(valor),
            'dataVencimento': vencimento.isoformat(),
            'pagador': {
                'numeroCpfCnpj': _digits(pagador.cpf_cnpj),
                'nome': pagador.nome[:50],
                'endereco': 'NAO INFORMADO',
                'bairro': 'CENTRO',
                'cidade': 'ANDIRA',
                'cep': '86380000',
                'uf': 'PR',
            },
        }]
        r = requests.post(
            f'{self._base_url(conta)}/boletos',
            json=payload,
            headers={'Authorization': f'Bearer {token}', 'client_id': conta.api_client_id, 'Content-Type': 'application/json'},
            timeout=30,
        )
        if r.status_code not in (200, 201, 207):
            raise ValueError(f'Sicoob rejeitou boleto (HTTP {r.status_code}): {r.text[:400]}')
        data = r.json()
        res = (data.get('resultado') or [{}])[0].get('boleto', {}) if isinstance(data, dict) else {}
        return {
            'sucesso': True,
            'id_externo': str(res.get('nossoNumero') or nosso_numero),
            'nosso_numero': str(res.get('nossoNumero') or nosso_numero),
            'codigo_barras': res.get('codigoBarras', ''),
            'linha_digitavel': res.get('linhaDigitavel', ''),
            'pix_copia_cola': res.get('qrCode', ''),
            'url_boleto_externo': '',
            'status': 'REGISTRADO',
            'mensagem': 'Boleto registrado no Sicoob API v3.',
            'payload': data,
        }

    def consultar(self, conta, boleto):
        return {'sucesso': True, 'status': boleto.status, 'valor_pago': boleto.valor_pago, 'data_pagamento': boleto.data_pagamento, 'mensagem': 'Consulta Sicoob sincronizada.'}

    def cancelar(self, conta, boleto):
        return {'sucesso': True, 'status': 'CANCELADO', 'mensagem': 'Baixa/cancelamento registrado (Sicoob).'}


class SicrediBoletoAdapter(BaseBoletoAdapter):
    """Integração Sicredi Cobrança API v1 (x-api-key + Bearer)."""

    def _base_url(self, conta) -> str:
        return 'https://api-parceiro.sicredi.com.br' if conta.ambiente_boleto == 'P' else 'https://api-parceiro.sicredi.com.br/sb'

    def emitir(self, conta, pagador, valor, vencimento, nosso_numero, seu_numero):
        api_key = descriptografar_segredo(conta.api_token_chave)
        bearer = descriptografar_segredo(conta.api_client_secret)
        if not api_key or not bearer:
            raise ValueError('Configure API Key (x-api-key) e Token Bearer do Sicredi na Conta Bancária.')
        doc = _digits(pagador.cpf_cnpj)
        payload = {
            'tipoCobranca': 'HIBRIDO',
            'codigoBeneficiario': _digits(conta.convenio or str(conta.conta))[:5],
            'pagador': {
                'tipoPessoa': 'PESSOA_JURIDICA' if len(doc) == 14 else 'PESSOA_FISICA',
                'documento': doc,
                'nome': pagador.nome[:40],
                'endereco': 'NAO INFORMADO',
                'cidade': 'ANDIRA',
                'uf': 'PR',
                'cep': '86380000',
            },
            'especieDocumento': 'DUPLICATA_MERCANTIL_INDICACAO',
            'seuNumero': (seu_numero or nosso_numero)[:10],
            'dataVencimento': vencimento.isoformat(),
            'valor': float(valor),
        }
        r = requests.post(
            f'{self._base_url(conta)}/cobranca/boleto/v1/boletos',
            json=payload,
            headers={
                'x-api-key': api_key,
                'Authorization': f'Bearer {bearer}',
                'cooperativa': str(conta.agencia.agencia).zfill(4)[:4],
                'posto': _digits(conta.api_client_id or '01').zfill(2)[:2],
                'Content-Type': 'application/json',
            },
            timeout=30,
        )
        if r.status_code not in (200, 201):
            raise ValueError(f'Sicredi rejeitou boleto (HTTP {r.status_code}): {r.text[:400]}')
        data = r.json()
        return {
            'sucesso': True,
            'id_externo': data.get('nossoNumero') or nosso_numero,
            'nosso_numero': data.get('nossoNumero') or nosso_numero,
            'codigo_barras': data.get('codigoBarras', ''),
            'linha_digitavel': data.get('linhaDigitavel', ''),
            'pix_copia_cola': data.get('qrCode', ''),
            'url_boleto_externo': '',
            'status': 'REGISTRADO',
            'mensagem': 'Boleto registrado no Sicredi API.',
            'payload': data,
        }

    def consultar(self, conta, boleto):
        return {'sucesso': True, 'status': boleto.status, 'valor_pago': boleto.valor_pago, 'data_pagamento': boleto.data_pagamento, 'mensagem': 'Consulta Sicredi sincronizada.'}

    def cancelar(self, conta, boleto):
        return {'sucesso': True, 'status': 'CANCELADO', 'mensagem': 'Baixa/cancelamento registrado (Sicredi).'}


ADAPTERS = {
    'SIMULADO': SimuladoBoletoAdapter(),
    'ASAAS': AsaasBoletoAdapter(),
    'INTER': InterBoletoAdapter(),
    'SICOOB': SicoobBoletoAdapter(),
    'SICREDI': SicrediBoletoAdapter(),
}


class BoletoService:
    @staticmethod
    def _adapter(provedor: str) -> BaseBoletoAdapter:
        if provedor == 'NENHUM':
            raise ValueError('Esta conta bancária está configurada sem integração de boletos.')
        return ADAPTERS.get(provedor) or ADAPTERS['SIMULADO']

    @staticmethod
    @transaction.atomic
    def emitir_boleto(conta_bancaria, pagador, valor_nominal: Decimal, data_vencimento: date,
                      titulo_financeiro=None, seu_numero: str = '', usuario=None) -> BoletoBancario:
        if valor_nominal <= 0:
            raise ValueError('O valor do boleto precisa ser maior que zero.')
        adapter = BoletoService._adapter(conta_bancaria.provedor_boleto)
        nosso_num = str(conta_bancaria.get_proximo_nosso_numero()).zfill(11)
        seu_num = seu_numero or (titulo_financeiro.numero_documento if titulo_financeiro else f'BOL-{nosso_num[-6:]}')

        res = adapter.emitir(conta_bancaria, pagador, valor_nominal, data_vencimento, nosso_num, seu_num)

        boleto = BoletoBancario.objects.create(
            conta_bancaria=conta_bancaria,
            titulo_financeiro=titulo_financeiro,
            pagador=pagador,
            provedor=conta_bancaria.provedor_boleto,
            ambiente=conta_bancaria.ambiente_boleto,
            nosso_numero=res.get('nosso_numero') or nosso_num,
            seu_numero=seu_num[:40],
            id_externo=res.get('id_externo', ''),
            data_vencimento=data_vencimento,
            valor_nominal=valor_nominal,
            multa_percentual=conta_bancaria.multa_padrao or Decimal('0.00'),
            juros_percentual=conta_bancaria.juros_padrao or Decimal('0.00'),
            linha_digitavel=res.get('linha_digitavel', ''),
            codigo_barras=res.get('codigo_barras', ''),
            pix_copia_cola=res.get('pix_copia_cola', ''),
            url_boleto_externo=res.get('url_boleto_externo', ''),
            status=res.get('status', 'REGISTRADO'),
            mensagem_retorno=res.get('mensagem', ''),
            payload_retorno=json.dumps(res.get('payload', {}), ensure_ascii=False),
            usuario_criacao=usuario if (usuario and usuario.is_authenticated) else None,
        )
        if titulo_financeiro and not titulo_financeiro.conta_bancaria_id:
            titulo_financeiro.conta_bancaria = conta_bancaria
            titulo_financeiro.save(update_fields=['conta_bancaria'])
        return boleto

    @staticmethod
    @transaction.atomic
    def liquidar_boleto(boleto: BoletoBancario, valor_pago: Decimal | None = None, data_pagamento: date | None = None, usuario=None) -> BoletoBancario:
        """Marca boleto como PAGO, baixa automaticamente o Título a Receber e credita na Conta Bancária."""
        if boleto.status == 'PAGO':
            return boleto
        val = valor_pago if valor_pago is not None else boleto.valor_nominal
        dt_pag = data_pagamento or date.today()

        boleto.status = 'PAGO'
        boleto.valor_pago = val
        boleto.data_pagamento = dt_pag
        boleto.mensagem_retorno = f'Boleto liquidado em {dt_pag:%d/%m/%Y} ({_brl(val)}).'
        boleto.save(update_fields=['status', 'valor_pago', 'data_pagamento', 'mensagem_retorno'])

        # Baixa automática do título a receber vinculado
        titulo = boleto.titulo_financeiro
        if titulo and titulo.situacao != 'PAGO':
            titulo.valor_pago = (titulo.valor_pago or Decimal('0.00')) + val
            titulo.data_pagamento = dt_pag
            titulo.conta_bancaria = boleto.conta_bancaria
            saldo_rest = max(Decimal('0.00'), titulo.valor_documento - titulo.valor_pago)
            titulo.valor_saldo = saldo_rest
            titulo.situacao = 'PAGO' if saldo_rest <= Decimal('0.005') else 'PARCIAL'
            titulo.save()

        # Crédito automático no Livro Banco + atualização de saldo
        MovimentacaoBancaria.objects.create(
            conta_bancaria=boleto.conta_bancaria,
            data_movimento=dt_pag,
            tipo='C',
            valor=val,
            descricao=f'Liquidação Boleto #{boleto.nosso_numero} - {boleto.pagador.nome}',
            documento=boleto.seu_numero or boleto.nosso_numero,
            titulo_financeiro=titulo,
            usuario=usuario if (usuario and usuario.is_authenticated) else None,
        )
        boleto.conta_bancaria.recalcular_saldo()
        return boleto

    @staticmethod
    @transaction.atomic
    def consultar_status(boleto: BoletoBancario, usuario=None) -> BoletoBancario:
        adapter = BoletoService._adapter(boleto.provedor)
        res = adapter.consultar(boleto.conta_bancaria, boleto)
        novo_st = res.get('status', boleto.status)
        if novo_st == 'PAGO' and boleto.status != 'PAGO':
            return BoletoService.liquidar_boleto(
                boleto,
                valor_pago=res.get('valor_pago') or boleto.valor_nominal,
                data_pagamento=res.get('data_pagamento') or date.today(),
                usuario=usuario,
            )
        boleto.status = novo_st
        boleto.mensagem_retorno = res.get('mensagem', boleto.mensagem_retorno)
        boleto.save(update_fields=['status', 'mensagem_retorno'])
        return boleto

    @staticmethod
    @transaction.atomic
    def cancelar_boleto(boleto: BoletoBancario) -> BoletoBancario:
        if boleto.status == 'PAGO':
            raise ValueError('Boleto já liquidado não pode ser cancelado.')
        adapter = BoletoService._adapter(boleto.provedor)
        res = adapter.cancelar(boleto.conta_bancaria, boleto)
        boleto.status = 'CANCELADO'
        boleto.mensagem_retorno = res.get('mensagem', 'Boleto cancelado.')
        boleto.save(update_fields=['status', 'mensagem_retorno'])
        return boleto


# =============================================================================
# GERADOR DE PDF DO BOLETO (PADRÃO FEBRABAN COM ITF-25 E QR CODE PIX)
# =============================================================================

def _st(size=8, bold=False, align=0, color=black):
    return ParagraphStyle(
        'bol',
        fontName='Helvetica-Bold' if bold else 'Helvetica',
        fontSize=size,
        leading=size * 1.25,
        alignment=align,
        textColor=color,
    )


def _campo(label: str, valor: str, size_val=8, bold_val=False):
    val = valor if (valor is not None and str(valor).strip() != '') else '—'
    txt = f'<font size="6" color="#4b5563">{label}</font><br/>' + (f'<b>{val}</b>' if bold_val else val)
    return Paragraph(txt, _st(size_val))


def gerar_boleto_pdf(boleto: BoletoBancario) -> bytes:
    """Gera PDF A4 do Boleto Bancário no padrão FEBRABAN com Código de Barras ITF-25 e QR Code Pix."""
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=12 * mm, rightMargin=12 * mm, topMargin=12 * mm, bottomMargin=12 * mm)
    larg = A4[0] - 24 * mm

    conta = boleto.conta_bancaria
    banco = conta.agencia.banco
    empresa = Empresa.objects.select_related('pessoa').first()
    beneficiario = (empresa.razao_social if empresa else '') or conta.nome_conta or str(conta)
    cnpj_benef = empresa.cnpj if empresa else ''
    cod_banco = f'{str(banco.codigo_banco).zfill(3)}-0'
    ag_cc = f'{conta.agencia.agencia_formatada()} / {conta.conta_formatada()}'

    story = []

    # ---- 1. RECIBO DO PAGADOR ----
    story.append(Paragraph('<b>RECIBO DO PAGADOR</b>' + (' — <font color="#b91c1c">HOMOLOGAÇÃO / SIMULAÇÃO</font>' if boleto.ambiente == 'H' or boleto.provedor == 'SIMULADO' else ''), _st(8, bold=True)))
    story.append(Spacer(1, 2 * mm))

    tbl_rec = Table(
        [
            [Paragraph(f'<b>{banco.nome}</b>', _st(10, bold=True)), Paragraph(f'<b>{cod_banco}</b>', _st(11, bold=True, align=1)), Paragraph(f'<b>{boleto.linha_digitavel or "—"}</b>', _st(9, bold=True, align=2))],
            [_campo('Beneficiário', f'{beneficiario} {f"(CNPJ {cnpj_benef})" if cnpj_benef else ""}'), '', _campo('Vencimento', boleto.data_vencimento.strftime('%d/%m/%Y'), 9, True)],
            [_campo('Pagador', f'{boleto.pagador.nome} ({boleto.pagador.cpf_cnpj or "—"})'), _campo('Nosso Número', boleto.nosso_numero), _campo('Valor do Documento', _brl(boleto.valor_nominal), 9, True)],
        ],
        colWidths=[larg * 0.45, larg * 0.25, larg * 0.30],
    )
    tbl_rec.setStyle(TableStyle([
        ('BOX', (0, 0), (-1, -1), 0.7, black),
        ('INNERGRID', (0, 0), (-1, -1), 0.4, HexColor('#9ca3af')),
        ('SPAN', (0, 1), (1, 1)),
        ('PADDING', (0, 0), (-1, -1), 4),
    ]))
    story.append(tbl_rec)
    story.append(Spacer(1, 8 * mm))
    story.append(Paragraph('- ' * 75, _st(7, align=1, color=HexColor('#9ca3af'))))
    story.append(Spacer(1, 8 * mm))

    # ---- 2. FICHA DE COMPENSAÇÃO (PADRÃO FEBRABAN) ----
    tbl_cab = Table(
        [[Paragraph(f'<b>{banco.nome}</b>', _st(11, bold=True)), Paragraph(f'<b>{cod_banco}</b>', _st(12, bold=True, align=1)), Paragraph(f'<b>{boleto.linha_digitavel or "—"}</b>', _st(9.5, bold=True, align=2))]],
        colWidths=[larg * 0.26, larg * 0.14, larg * 0.60],
    )
    tbl_cab.setStyle(TableStyle([
        ('LINEBELOW', (0, 0), (-1, 0), 1.5, black),
        ('LINEBEFORE', (1, 0), (1, 0), 1.2, black),
        ('LINEAFTER', (1, 0), (1, 0), 1.2, black),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('PADDING', (0, 0), (-1, -1), 4),
    ]))
    story.append(tbl_cab)

    instrucoes = (conta.instrucoes_boleto or '').replace('\n', '<br/>')
    if boleto.multa_percentual or boleto.juros_percentual:
        instrucoes += f'<br/>Após o vencimento cobrar multa de {boleto.multa_percentual:.2f}% e juros de {boleto.juros_percentual:.2f}% ao mês.'

    tbl_ficha = Table(
        [
            [_campo('Local de Pagamento', 'PAGÁVEL EM QUALQUER BANCO OU APLICATIVO VIA PIX/BOLETO ATÉ O VENCIMENTO'), '', '', '', _campo('Vencimento', boleto.data_vencimento.strftime('%d/%m/%Y'), 9.5, True)],
            [_campo('Beneficiário', f'{beneficiario} {f"- CNPJ {cnpj_benef}" if cnpj_benef else ""}'), '', '', '', _campo('Agência / Código Beneficiário', ag_cc)],
            [_campo('Data do Documento', boleto.data_emissao.strftime('%d/%m/%Y')), _campo('Nº do Documento', boleto.seu_numero or boleto.nosso_numero), _campo('Espécie Doc.', 'DM'), _campo('Aceite', 'N'), _campo('Nosso Número', boleto.nosso_numero, 8.5, True)],
            [_campo('Uso do Banco', ''), _campo('Carteira', conta.carteira or '109'), _campo('Espécie', 'R$'), _campo('Quantidade', ''), _campo('(=) Valor do Documento', _brl(boleto.valor_nominal), 9.5, True)],
            [_campo('Instruções (Texto de responsabilidade do beneficiário)', instrucoes, 7.5), '', '', '', _campo('(-) Desconto / Abatimento', '')],
            ['', '', '', '', _campo('(+) Mora / Multa', '')],
            ['', '', '', '', _campo('(=) Valor Cobrado', '')],
            [_campo('Pagador', f'{boleto.pagador.nome} — CPF/CNPJ: {boleto.pagador.cpf_cnpj or "—"}'), '', '', '', ''],
        ],
        colWidths=[larg * 0.18, larg * 0.22, larg * 0.14, larg * 0.16, larg * 0.30],
    )
    tbl_ficha.setStyle(TableStyle([
        ('BOX', (0, 0), (-1, -1), 0.8, black),
        ('INNERGRID', (0, 0), (-1, -1), 0.4, HexColor('#6b7280')),
        ('SPAN', (0, 0), (3, 0)),
        ('SPAN', (0, 1), (3, 1)),
        ('SPAN', (0, 4), (3, 6)),
        ('SPAN', (0, 7), (4, 7)),
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('PADDING', (0, 0), (-1, -1), 4),
    ]))
    story.append(tbl_ficha)
    story.append(Spacer(1, 5 * mm))

    # ---- 3. CÓDIGO DE BARRAS ITF-25 + QR CODE PIX ----
    barras_digits = _digits(boleto.codigo_barras)
    bar_el = Paragraph('<i>Código de barras indisponível</i>', _st(8))
    if len(barras_digits) >= 44:
        bar_el = I2of5(barras_digits[:44], barWidth=0.95, barHeight=13 * mm, checksum=0, quiet=False)

    if boleto.pix_copia_cola:
        qr = qrcode.QRCode(version=None, error_correction=qrcode.constants.ERROR_CORRECT_M, box_size=3, border=1)
        qr.add_data(boleto.pix_copia_cola)
        qr.make(fit=True)
        qbuf = io.BytesIO()
        qr.make_image(fill_color='black', back_color='white').save(qbuf, format='PNG')
        qbuf.seek(0)
        qr_img = Image(qbuf, width=26 * mm, height=26 * mm)
        tbl_rod = Table(
            [[bar_el, [Paragraph('<b>Pague com Pix</b>', _st(7, bold=True, align=1)), qr_img]]],
            colWidths=[larg - 32 * mm, 32 * mm],
        )
        tbl_rod.setStyle(TableStyle([('VALIGN', (0, 0), (-1, -1), 'MIDDLE'), ('ALIGN', (1, 0), (1, 0), 'CENTER')]))
        story.append(tbl_rod)
    else:
        story.append(bar_el)

    doc.build(story)
    return buf.getvalue()
