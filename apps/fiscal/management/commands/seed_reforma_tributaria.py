"""
Popula tabelas da Reforma Tributária (NT 2025.002 — CST_IBSCBS, cClassTrib e alíquotas 2026/2027).
Uso: python manage.py seed_reforma_tributaria
"""

from decimal import Decimal
from django.core.management.base import BaseCommand

from apps.fiscal.models import ClassificacaoTributariaRTC, TabelaAliquotaRTC


CLASSIFICACOES_RTC = [
    ('000', '000001', 'Situações tributadas integralmente pelo IBS e CBS', Decimal('0'), Decimal('0'), True, False, False),
    ('010', '010001', 'Tributação com alíquotas uniformes', Decimal('0'), Decimal('0'), True, False, False),
    ('200', '200001', 'Alíquota reduzida em 100% (Cesta Básica Nacional / Alíquota Zero)', Decimal('100'), Decimal('100'), True, False, False),
    ('200', '200003', 'Alíquota reduzida em 60% (Saúde, Educação, Agropecuária, Cultura)', Decimal('60'), Decimal('60'), True, False, False),
    ('200', '200004', 'Alíquota reduzida em 30% (Profissões regulamentadas)', Decimal('30'), Decimal('30'), True, False, False),
    ('400', '400001', 'Isenção de IBS e CBS', Decimal('0'), Decimal('0'), False, False, False),
    ('410', '410001', 'Imunidade e não incidência de IBS e CBS', Decimal('0'), Decimal('0'), False, False, False),
    ('510', '510001', 'Diferimento de IBS e CBS', Decimal('0'), Decimal('0'), True, True, False),
    ('550', '550001', 'Suspensão de IBS e CBS', Decimal('0'), Decimal('0'), False, False, False),
    ('620', '620001', 'Tributação monofásica sobre combustíveis', Decimal('0'), Decimal('0'), True, False, True),
    ('800', '800001', 'Transferência de crédito', Decimal('0'), Decimal('0'), False, False, False),
    ('810', '810001', 'Ajuste de IBS na ZFM', Decimal('0'), Decimal('0'), False, False, False),
]

ALIQUOTAS_RTC = [
    (2026, '', '', Decimal('0.9000'), Decimal('0.1000'), Decimal('0.0000')),
    (2026, 'PR', '', Decimal('0.9000'), Decimal('0.1000'), Decimal('0.0000')),
    (2027, '', '', Decimal('8.8000'), Decimal('0.0500'), Decimal('0.0500')),
    (2027, 'PR', '', Decimal('8.8000'), Decimal('0.0500'), Decimal('0.0500')),
]


class Command(BaseCommand):
    help = 'Popula tabelas de classificação tributária e alíquotas da Reforma Tributária (NT 2025.002).'

    def handle(self, *args, **options):
        criadas_cls = 0
        for cst, c_class, desc, red_ibs, red_cbs, ind_trib, ind_dif, ind_mono in CLASSIFICACOES_RTC:
            _, created = ClassificacaoTributariaRTC.objects.update_or_create(
                c_class_trib=c_class,
                defaults={
                    'cst': cst,
                    'descricao': desc,
                    'p_red_ibs': red_ibs,
                    'p_red_cbs': red_cbs,
                    'ind_tributado': ind_trib,
                    'ind_diferimento': ind_dif,
                    'ind_monofasico': ind_mono,
                    'ativo': True,
                },
            )
            if created:
                criadas_cls += 1

        criadas_aliq = 0
        for ano, uf, mun, cbs, ibs_uf, ibs_mun in ALIQUOTAS_RTC:
            _, created = TabelaAliquotaRTC.objects.update_or_create(
                ano_vigencia=ano,
                uf=uf,
                codigo_ibge_municipio=mun,
                defaults={
                    'aliquota_cbs': cbs,
                    'aliquota_ibs_uf': ibs_uf,
                    'aliquota_ibs_mun': ibs_mun,
                    'ativo': True,
                },
            )
            if created:
                criadas_aliq += 1

        self.stdout.write(self.style.SUCCESS(
            f'Tabelas RTC atualizadas: {criadas_cls} classificações criadas, {criadas_aliq} faixas de alíquota criadas.'
        ))
