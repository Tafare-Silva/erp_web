"""
Testes automatizados do módulo Dados Bancários, Baixas com Banco,
Conciliação Bancária (OFX/CSV + matching automático) e Boletos Bancários via API.
"""

import json
from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from apps.cadastros.models import (
    AgenciaBancaria,
    Banco,
    BoletoBancario,
    ContaBancaria,
    ExtratoBancarioItem,
    MovimentacaoBancaria,
    Pessoa,
    TituloFinanceiro,
)
from apps.cadastros.services.bancario import (
    conciliar_item_extrato,
    executar_conciliacao_automatica,
    importar_extrato_arquivo,
)
from apps.cadastros.services.boletos import BoletoService, gerar_boleto_pdf

User = get_user_model()


class BancarioConciliacaoBoletosTest(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='fin_tester', password='123', is_staff=True)
        self.client.force_login(self.user)

        self.banco = Banco.objects.create(codigo_banco=77, nome='Banco Inter')
        self.agencia = AgenciaBancaria.objects.create(banco=self.banco, agencia=1, nome_agencia='Matriz')
        self.conta = ContaBancaria.objects.create(
            agencia=self.agencia,
            conta=123456,
            digito='7',
            nome_conta='Inter Empresa',
            saldo_inicial=Decimal('1000.00'),
            saldo_atual=Decimal('1000.00'),
            carteira='112',
            provedor_boleto='SIMULADO',
            ambiente_boleto='H',
            chave_pix='05297851000161',
            multa_padrao=Decimal('2.00'),
            juros_padrao=Decimal('1.00'),
        )
        self.cliente = Pessoa.objects.create(
            nome='CLIENTE BOLETO LTDA',
            tipo_pessoa='J',
            cpf_cnpj='11222333000181',
            cliente=True,
        )
        self.fornecedor = Pessoa.objects.create(
            nome='FORNECEDOR PECAS LTDA',
            tipo_pessoa='J',
            cpf_cnpj='99888777000166',
            fornecedor=True,
        )

    def test_01_baixa_com_selecao_banco_e_estorno_recalcula_saldo(self):
        titulo_pagar = TituloFinanceiro.objects.create(
            tipo='P',
            pessoa=self.fornecedor,
            data_emissao=date(2026, 12, 10),
            data_vencimento=date(2026, 12, 15),
            numero_documento='NF-500',
            valor_documento=Decimal('250.00'),
            valor_saldo=Decimal('250.00'),
            situacao='ABERTO',
        )

        # Baixa escolhendo a conta bancária -> saldo deve ir de 1000.00 para 750.00
        resp = self.client.post(
            reverse('cadastros:titulo_baixar', args=[titulo_pagar.pk_chave]),
            data=json.dumps({
                'valor_pago': '250.00',
                'data_pagamento': '2026-12-13',
                'conta_bancaria_id': self.conta.id,
                'lancar_caixa': False,
            }),
            content_type='application/json',
        )
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json()['sucesso'])

        self.conta.refresh_from_db()
        self.assertEqual(self.conta.saldo_atual, Decimal('750.00'))
        self.assertEqual(MovimentacaoBancaria.objects.filter(conta_bancaria=self.conta, tipo='D').count(), 1)

        # Estorno remove movimentação bancária e restaura saldo para 1000.00
        resp_est = self.client.post(reverse('cadastros:titulo_estornar', args=[titulo_pagar.pk_chave]))
        self.assertEqual(resp_est.status_code, 200)
        self.conta.refresh_from_db()
        self.assertEqual(self.conta.saldo_atual, Decimal('1000.00'))
        self.assertEqual(MovimentacaoBancaria.objects.filter(conta_bancaria=self.conta).count(), 0)

    def test_02_conciliacao_ofx_csv_e_matching_automatico(self):
        # Cria uma movimentação no Livro Banco (crédito R$ 400 em 13/12/2026)
        mov = MovimentacaoBancaria.objects.create(
            conta_bancaria=self.conta,
            data_movimento=date(2026, 12, 13),
            tipo='C',
            valor=Decimal('400.00'),
            descricao='Recebimento cliente',
        )
        self.conta.recalcular_saldo()

        # Importa extrato OFX com 2 lançamentos: +400.00 (bate com mov) e -19.90 (tarifa nova)
        ofx_bytes = b"""OFXHEADER:100
<OFX><BANKMSGSRSV1><STMTTRNRS><STMTRS><BANKTRANLIST>
<STMTTRN><TRNTYPE>CREDIT<DTPOSTED>20261213120000<TRNAMT>400.00<FITID>FIT001<MEMO>PIX RECEBIDO CLIENTE</STMTTRN>
<STMTTRN><TRNTYPE>DEBIT<DTPOSTED>20261213150000<TRNAMT>-19.90<FITID>FIT002<MEMO>TARIFA MANUTENCAO CONTA</STMTTRN>
</BANKTRANLIST></STMTRS></STMTTRNRS></BANKMSGSRSV1></OFX>"""

        res = importar_extrato_arquivo(self.conta, 'extrato.ofx', ofx_bytes)
        self.assertEqual(res['importados'], 2)
        self.assertEqual(res['duplicados'], 0)

        # Reimportação não duplica
        res2 = importar_extrato_arquivo(self.conta, 'extrato.ofx', ofx_bytes)
        self.assertEqual(res2['importados'], 0)
        self.assertEqual(res2['duplicados'], 2)

        # Conciliação automática casa o lançamento de R$ 400.00
        auto = executar_conciliacao_automatica(self.conta)
        self.assertEqual(auto, 1)
        mov.refresh_from_db()
        self.assertTrue(mov.conciliado)

        # Tarifa de R$ 19.90 fica pendente; cria lançamento no ERP e concilia
        tarifa = ExtratoBancarioItem.objects.get(conta_bancaria=self.conta, fitid='FIT002')
        self.assertEqual(tarifa.status, 'PENDENTE')
        conciliar_item_extrato(tarifa, criar_lancamento=True, usuario=self.user)
        tarifa.refresh_from_db()
        self.assertEqual(tarifa.status, 'CONCILIADO')
        self.conta.refresh_from_db()
        # Saldo: 1000 + 400 - 19.90 = 1380.10
        self.assertEqual(self.conta.saldo_atual, Decimal('1380.10'))

        # Testa também parser CSV brasileiro
        csv_bytes = "Data;Historico;Valor\n13/12/2026;DEPOSITO DINHEIRO;150,00\n".encode('utf-8')
        res_csv = importar_extrato_arquivo(self.conta, 'extrato.csv', csv_bytes)
        self.assertEqual(res_csv['importados'], 1)

    def test_03_emissao_boleto_api_pdf_e_liquidacao_automatica(self):
        titulo_rec = TituloFinanceiro.objects.create(
            tipo='R',
            pessoa=self.cliente,
            data_emissao=date(2026, 12, 13),
            data_vencimento=date(2026, 12, 28),
            numero_documento='FAT-2026-01',
            valor_documento=Decimal('350.00'),
            valor_saldo=Decimal('350.00'),
            situacao='ABERTO',
        )

        boleto = BoletoService.emitir_boleto(
            conta_bancaria=self.conta,
            pagador=self.cliente,
            valor_nominal=Decimal('350.00'),
            data_vencimento=date(2026, 12, 28),
            titulo_financeiro=titulo_rec,
            usuario=self.user,
        )
        self.assertEqual(boleto.status, 'REGISTRADO')
        self.assertEqual(len(boleto.codigo_barras), 44)
        self.assertTrue(len(boleto.linha_digitavel) >= 47)
        self.assertTrue(bool(boleto.pix_copia_cola))

        # PDF do boleto válido
        pdf_bytes = gerar_boleto_pdf(boleto)
        self.assertTrue(pdf_bytes.startswith(b'%PDF'))
        self.assertGreater(len(pdf_bytes), 1500)

        # Liquidação do boleto baixa título e credita na conta bancária (1000 + 350 = 1350)
        BoletoService.liquidar_boleto(boleto, usuario=self.user)
        boleto.refresh_from_db()
        titulo_rec.refresh_from_db()
        self.conta.refresh_from_db()
        self.assertEqual(boleto.status, 'PAGO')
        self.assertEqual(titulo_rec.situacao, 'PAGO')
        self.assertEqual(titulo_rec.valor_saldo, Decimal('0.00'))
        self.assertEqual(self.conta.saldo_atual, Decimal('1350.00'))

        # Views respondem 200
        for url in (
            reverse('cadastros:contas_bancarias_hub'),
            reverse('cadastros:conciliacao_bancaria'),
            reverse('cadastros:boletos_list'),
            reverse('cadastros:boleto_pdf', args=[boleto.pk_chave]),
            reverse('cadastros:contas_pagar'),
            reverse('cadastros:contas_receber'),
        ):
            r = self.client.get(url)
            self.assertEqual(r.status_code, 200, f'Falha na URL {url}')
