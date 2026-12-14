"""
Popula serviços fiscais padrão (LC 116 / cTribNac) mais utilizados em oficinas e assistências técnicas.
Uso: python manage.py seed_servicos_fiscais
"""

from decimal import Decimal
from django.core.management.base import BaseCommand

from apps.fiscal.models import ServicoFiscal

SERVICOS_PADRAO = [
    ('MEC-1401', 'Manutenção e reparação de veículos automotores e máquinas', '140101', '120013100', Decimal('2.00')),
    ('ASS-1401', 'Assistência técnica e manutenção de equipamentos eletrônicos e eletrodomésticos', '140101', '120013200', Decimal('2.00')),
    ('REC-1402', 'Recondicionamento de motores e peças', '140301', '120013100', Decimal('2.00')),
    ('INF-0107', 'Suporte técnico em informática, instalação e manutenção de computadores', '010701', '115021000', Decimal('2.00')),
    ('INS-1406', 'Instalação e montagem de aparelhos, máquinas e equipamentos', '140601', '120021000', Decimal('2.00')),
    ('ELE-1401', 'Serviços elétricos automotivos e mecânicos em geral', '140101', '120013100', Decimal('2.00')),
    ('LAV-1401', 'Lubrificação, limpeza, revisão e troca de óleo', '140101', '120013100', Decimal('2.00')),
]


class Command(BaseCommand):
    help = 'Popula tabela de Serviços Fiscais (LC 116 / Padrão Nacional NFS-e).'

    def handle(self, *args, **options):
        criados = 0
        for cod, desc, c_trib_nac, c_nbs, aliq in SERVICOS_PADRAO:
            _, created = ServicoFiscal.objects.update_or_create(
                codigo=cod,
                defaults={
                    'descricao': desc,
                    'c_trib_nac': c_trib_nac,
                    'c_nbs': c_nbs,
                    'aliquota_iss': aliq,
                    'cst_ibs_cbs': '000',
                    'c_class_trib': '000001',
                    'ativo': True,
                },
            )
            if created:
                criados += 1
        self.stdout.write(self.style.SUCCESS(f'Serviços fiscais atualizados ({criados} novos).'))
