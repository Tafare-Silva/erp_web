import json
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from apps.cadastros.models import (
    Cidade,
    Empresa,
    EnderecoPessoa,
    Estado,
    Pessoa,
    TipoPagamento,
    TituloFinanceiro,
)
from apps.fiscal.spedy.client import montar_payload_spedy
from apps.veiculos.models import MarcaVeiculo, ModeloVeiculo, Veiculo, VendaVeiculo
from apps.veiculos.services import emitir_nota_compra

User = get_user_model()


class VeiculosRefatoracaoTest(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='veic_tester', password='123', is_superuser=True, is_staff=True
        )
        self.client.force_login(self.user)

        self.estado, _ = Estado.objects.get_or_create(uf='PR', defaults={'nome': 'Paraná', 'codigo_ibge': 41})
        self.cidade, _ = Cidade.objects.get_or_create(
            codigo_ibge=4101101, defaults={'nome': 'Andirá', 'estado': self.estado}
        )
        self.pessoa_emp = Pessoa.objects.create(
            nome='Garagem Teste PR', cpf_cnpj='55444333000122', tipo_pessoa='J'
        )
        EnderecoPessoa.objects.create(
            pessoa=self.pessoa_emp, logradouro='Av Principal', numero='10',
            bairro='Centro', cep='86380000', cidade=self.cidade
        )
        self.empresa = Empresa.objects.create(
            pessoa=self.pessoa_emp, nome_fantasia='Garagem Teste PR',
            crt_nfe=1, uf_web_service_nfe='PR', ambiente_destino='2', cidade_sede=self.cidade
        )
        self.dono_recibo = Pessoa.objects.create(
            nome='João do Recibo', cpf_cnpj='22233344455', tipo_pessoa='F', fornecedor=True
        )
        EnderecoPessoa.objects.create(
            pessoa=self.dono_recibo, logradouro='Rua A', numero='1',
            bairro='Centro', cep='86380000', cidade=self.cidade
        )
        self.cliente = Pessoa.objects.create(
            nome='Maria Compradora', cpf_cnpj='66677788899', tipo_pessoa='F', cliente=True
        )
        EnderecoPessoa.objects.create(
            pessoa=self.cliente, logradouro='Rua B', numero='2',
            bairro='Centro', cep='86380000', cidade=self.cidade
        )

        self.marca = MarcaVeiculo.objects.create(nome='Honda')
        self.modelo = ModeloVeiculo.objects.create(marca=self.marca, nome='Civic EXL', ano_modelo=2022)
        self.veiculo = Veiculo.objects.create(
            chassi='93HFC2670NZ100001',
            renavam='12345678901',
            placa='ABC1D23',
            marca=self.marca,
            modelo=self.modelo,
            cor='Prata',
            ano_fabricacao=2021,
            ano_modelo=2022,
            kilometragem=35000,
            dono_recibo=self.dono_recibo,
            valor_custo=Decimal('95000.00'),
            despesas_preparacao=Decimal('2000.00'),
            preco_venda=Decimal('112000.00'),
            status='EM_ESTOQUE',
        )

        self.tp_pix = TipoPagamento.objects.create(tipo_pagamento='PIX', forma_pagamento_nfe=17, ativo=True)
        self.tp_fin = TipoPagamento.objects.create(tipo_pagamento='Financiamento', forma_pagamento_nfe=99, ativo=True)

    def test_01_emitir_nota_compra_entrada_pelo_dono_recibo(self):
        res = emitir_nota_compra(self.veiculo.pk, usuario=self.user)
        self.veiculo.refresh_from_db()
        nfe = self.veiculo.nfe_compra
        self.assertIsNotNone(nfe)
        self.assertEqual(res['nfe'], nfe.pk)
        self.assertEqual(nfe.tipo_operacao, 0)
        self.assertEqual(nfe.destinatario, self.dono_recibo)
        self.assertEqual(nfe.itens.first().cfop, '1102')
        self.assertEqual(nfe.valor_total, Decimal('95000.00'))
        self.assertEqual(montar_payload_spedy(nfe)['operationType'], 'incoming')
        self.assertTrue(TituloFinanceiro.objects.filter(tipo='P', pessoa=self.dono_recibo).exists())

    def test_02_venda_multi_pagamento_com_troca_nova_e_telas(self):
        self.assertEqual(self.client.get(reverse('veiculos:dashboard')).status_code, 200)
        self.assertEqual(self.client.get(reverse('veiculos:veiculo_list')).status_code, 200)
        self.assertEqual(self.client.get(reverse('veiculos:venda_create_veiculo', args=[self.veiculo.pk])).status_code, 200)

        r_post = self.client.post(reverse('veiculos:venda_create'), {
            'veiculo_id': str(self.veiculo.pk),
            'cliente_id': str(self.cliente.pk),
            'valor_venda': '110000.00',
            'desconto': '2000.00',
            'data_venda': '2026-12-28',
            'troca_modo': 'novo',
            'valor_troca': '40000.00',
            'troca_novo_json': json.dumps({
                'placa': 'XYZ9W88',
                'chassi': '9BWZZZ377VT004251',
                'renavam': '99887766554',
                'marca_nome': 'Volkswagen',
                'modelo_nome': 'Gol 1.6 MSI',
                'ano_fabricacao': 2019,
                'ano_modelo': 2020,
                'cor': 'Branco',
            }),
            'pagamentos_json': json.dumps([
                {'tipo_pagamento_id': self.tp_pix.pk_tipo_pagamento, 'valor': 30000.00, 'parcelas': 1, 'primeiro_vencimento': '2026-12-28', 'observacao': 'PIX entrada'},
                {'tipo_pagamento_id': self.tp_fin.pk_tipo_pagamento, 'valor': 40000.00, 'parcelas': 2, 'primeiro_vencimento': '2027-01-28', 'observacao': 'Banco BV'},
            ]),
            'gerar_nfe': 'on',
            'acao': 'salvar',
        })
        self.assertEqual(r_post.status_code, 302)

        venda = VendaVeiculo.objects.first()
        self.assertIsNotNone(venda)
        self.assertEqual(venda.valor_venda, Decimal('110000.00'))
        self.assertEqual(venda.pagamentos.count(), 2)
        self.assertEqual(venda.lucro_operacao, Decimal('13000.00'))  # 110k - (95k + 2k)

        self.veiculo.refresh_from_db()
        self.assertEqual(self.veiculo.status, 'VENDIDO')

        # Veículo de troca entrou no estoque com dono_recibo = cliente
        self.assertIsNotNone(venda.veiculo_troca)
        self.assertEqual(venda.veiculo_troca.status, 'EM_ESTOQUE')
        self.assertEqual(venda.veiculo_troca.dono_recibo, self.cliente)
        self.assertEqual(venda.veiculo_troca.valor_custo, Decimal('40000.00'))

        # NF-e de venda com exatamente 3 pagamentos (PIX + Financiamento + Troca)
        self.assertIsNotNone(venda.nfe_venda)
        self.assertEqual(venda.nfe_venda.tipo_operacao, 1)
        self.assertEqual(venda.nfe_venda.pagamentos.count(), 3)
        self.assertEqual(montar_payload_spedy(venda.nfe_venda)['operationType'], 'outgoing')

        # Títulos financeiros: 1 PIX + 2 Financiamento = 3
        self.assertEqual(TituloFinanceiro.objects.filter(tipo='R', movimentacao_estoque=venda.movimentacao).count(), 3)

        # Telas de detalhe, lista e impressão A4
        self.assertEqual(self.client.get(reverse('veiculos:venda_list')).status_code, 200)
        self.assertEqual(self.client.get(reverse('veiculos:venda_detail', args=[venda.pk])).status_code, 200)
        self.assertEqual(self.client.get(reverse('veiculos:venda_print', args=[venda.pk])).status_code, 200)

        # Cancelamento devolve veículo ao estoque e cancela títulos
        r_canc = self.client.post(reverse('veiculos:venda_cancelar', args=[venda.pk]))
        self.assertEqual(r_canc.status_code, 302)
        venda.refresh_from_db()
        self.veiculo.refresh_from_db()
        self.assertEqual(venda.status, 'CANCELADA')
        self.assertEqual(self.veiculo.status, 'EM_ESTOQUE')
        self.assertEqual(
            TituloFinanceiro.objects.filter(movimentacao_estoque=venda.movimentacao, situacao='CANCELADO').count(),
            3,
        )
