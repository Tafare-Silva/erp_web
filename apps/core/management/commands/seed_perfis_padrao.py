from decimal import Decimal
from django.core.management.base import BaseCommand

from apps.core.models import PerfilAcesso


PERFIS_PADRAO = [
    {
        'nome': 'Administrador',
        'descricao': 'Acesso completo a todos os módulos, custos, auditoria e usuários.',
        'pode_comercial': True, 'pode_os': True, 'pode_produtos_ver': True, 'pode_produtos_editar': True,
        'pode_ver_custo_lucro': True, 'pode_estoque': True, 'pode_compras': True, 'pode_financeiro': True,
        'pode_fiscal': True, 'pode_relatorios': True, 'pode_config_usuarios': True,
        'pode_cancelar_excluir': True, 'desconto_maximo_percentual': Decimal('100.00'),
    },
    {
        'nome': 'Gerente',
        'descricao': 'Acesso operacional, financeiro e fiscal completo (sem gestão de perfis/usuários).',
        'pode_comercial': True, 'pode_os': True, 'pode_produtos_ver': True, 'pode_produtos_editar': True,
        'pode_ver_custo_lucro': True, 'pode_estoque': True, 'pode_compras': True, 'pode_financeiro': True,
        'pode_fiscal': True, 'pode_relatorios': True, 'pode_config_usuarios': False,
        'pode_cancelar_excluir': True, 'desconto_maximo_percentual': Decimal('30.00'),
    },
    {
        'nome': 'Caixa / PDV',
        'descricao': 'Opera PDV, Vendas e NFC-e; sem acesso a custos, lucro ou financeiro gerencial.',
        'pode_comercial': True, 'pode_os': False, 'pode_produtos_ver': True, 'pode_produtos_editar': False,
        'pode_ver_custo_lucro': False, 'pode_estoque': False, 'pode_compras': False, 'pode_financeiro': False,
        'pode_fiscal': True, 'pode_relatorios': False, 'pode_config_usuarios': False,
        'pode_cancelar_excluir': False, 'desconto_maximo_percentual': Decimal('5.00'),
    },
    {
        'nome': 'Vendedor',
        'descricao': 'Orçamentos, Pedidos de Venda e consulta de produtos (sem ver custos nem financeiro).',
        'pode_comercial': True, 'pode_os': False, 'pode_produtos_ver': True, 'pode_produtos_editar': False,
        'pode_ver_custo_lucro': False, 'pode_estoque': True, 'pode_compras': False, 'pode_financeiro': False,
        'pode_fiscal': False, 'pode_relatorios': False, 'pode_config_usuarios': False,
        'pode_cancelar_excluir': False, 'desconto_maximo_percentual': Decimal('10.00'),
    },
    {
        'nome': 'Técnico / Oficina',
        'descricao': 'Acesso às Ordens de Serviço e consulta de peças/estoque (sem financeiro nem custos).',
        'pode_comercial': False, 'pode_os': True, 'pode_produtos_ver': True, 'pode_produtos_editar': False,
        'pode_ver_custo_lucro': False, 'pode_estoque': True, 'pode_compras': False, 'pode_financeiro': False,
        'pode_fiscal': False, 'pode_relatorios': False, 'pode_config_usuarios': False,
        'pode_cancelar_excluir': False, 'desconto_maximo_percentual': Decimal('5.00'),
    },
    {
        'nome': 'Financeiro',
        'descricao': 'Contas a Pagar/Receber, Despesas Fixas, Bancos, Conciliação, Boletos, DRE e Relatórios.',
        'pode_comercial': False, 'pode_os': False, 'pode_produtos_ver': True, 'pode_produtos_editar': False,
        'pode_ver_custo_lucro': True, 'pode_estoque': False, 'pode_compras': True, 'pode_financeiro': True,
        'pode_fiscal': True, 'pode_relatorios': True, 'pode_config_usuarios': False,
        'pode_cancelar_excluir': True, 'desconto_maximo_percentual': Decimal('100.00'),
    },
]


class Command(BaseCommand):
    help = 'Cria os perfis de acesso padrão do ERP.'

    def handle(self, *args, **options):
        criados = 0
        for dados in PERFIS_PADRAO:
            _, created = PerfilAcesso.objects.get_or_create(nome=dados['nome'], defaults=dados)
            if created:
                criados += 1
        self.stdout.write(self.style.SUCCESS(f'Perfis padrão verificados ({criados} novos criados).'))
