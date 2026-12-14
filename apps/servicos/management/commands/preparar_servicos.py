from django.core.management.base import BaseCommand
from django.utils import timezone

from apps.servicos.models import SequenciaDocumento


class Command(BaseCommand):
    help = 'Cria as sequências de numeração de orçamentos e OS do ano corrente.'

    def handle(self, *args, **options):
        ano = timezone.localdate().year
        for tipo, label in SequenciaDocumento.TIPO_CHOICES:
            sequencia, criada = SequenciaDocumento.objects.get_or_create(
                tipo=tipo, ano=ano
            )
            estado = 'criada' if criada else 'já existia'
            self.stdout.write(
                self.style.SUCCESS(
                    f'Sequência {label} {ano}: {estado} (último {sequencia.ultimo_numero}).'
                )
            )
