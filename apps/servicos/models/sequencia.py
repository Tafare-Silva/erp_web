from django.db import models, transaction
from django.utils import timezone


class SequenciaDocumento(models.Model):
    TIPO_CHOICES = [
        ('ORC', 'Orçamento'),
        ('OS', 'Ordem de Serviço'),
        ('PV', 'Pedido de Venda'),
    ]

    tipo = models.CharField(max_length=3, choices=TIPO_CHOICES, verbose_name='Tipo')
    ano = models.PositiveIntegerField(verbose_name='Ano')
    ultimo_numero = models.PositiveIntegerField(default=0, verbose_name='Último número')

    class Meta:
        db_table = 'servicos_sequencia_documento'
        verbose_name = 'Sequência de Documento'
        verbose_name_plural = 'Sequências de Documentos'
        unique_together = [['tipo', 'ano']]
        ordering = ['tipo', '-ano']

    def __str__(self):
        return f'{self.tipo}-{self.ano}: {self.ultimo_numero}'

    @classmethod
    def proximo_numero(cls, tipo, ano=None):
        ano = ano or timezone.localdate().year
        with transaction.atomic():
            sequencia, _ = cls.objects.select_for_update().get_or_create(
                tipo=tipo, ano=ano
            )
            sequencia.ultimo_numero += 1
            sequencia.save(update_fields=['ultimo_numero'])
            return f'{tipo}-{ano}-{sequencia.ultimo_numero:04d}'
