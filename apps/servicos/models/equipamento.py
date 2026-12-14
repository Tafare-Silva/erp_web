from django.db import models

from apps.cadastros.models import Pessoa


class Equipamento(models.Model):
    TIPO_CHOICES = [
        ('COMPUTADOR', 'Computador'),
        ('NOTEBOOK', 'Notebook'),
        ('IMPRESSORA', 'Impressora'),
        ('CELULAR', 'Celular'),
        ('TABLET', 'Tablet'),
        ('ELETRODOMESTICO', 'Eletrodoméstico'),
        ('MAQUINA', 'Máquina'),
        ('VEICULO', 'Veículo'),
        ('OUTRO', 'Outro'),
    ]

    pk_chave = models.AutoField(primary_key=True, verbose_name='Código')
    pessoa = models.ForeignKey(
        Pessoa, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='equipamentos', verbose_name='Cliente'
    )
    tipo = models.CharField(
        max_length=20, choices=TIPO_CHOICES, default='OUTRO', verbose_name='Tipo'
    )
    descricao = models.CharField(max_length=200, verbose_name='Descrição')
    marca = models.CharField(max_length=120, blank=True, null=True, verbose_name='Marca')
    modelo = models.CharField(max_length=120, blank=True, null=True, verbose_name='Modelo')
    numero_serie = models.CharField(max_length=120, blank=True, null=True, verbose_name='Número de série')
    cor = models.CharField(max_length=80, blank=True, null=True, verbose_name='Cor')
    acessorios = models.TextField(blank=True, null=True, verbose_name='Acessórios')
    observacoes = models.TextField(blank=True, null=True, verbose_name='Observações')
    ativo = models.BooleanField(default=True, verbose_name='Ativo')
    data_criacao = models.DateTimeField(auto_now_add=True, verbose_name='Criado em')
    data_alteracao = models.DateTimeField(auto_now=True, verbose_name='Alterado em')

    class Meta:
        db_table = 'servicos_equipamento'
        verbose_name = 'Equipamento'
        verbose_name_plural = 'Equipamentos'
        ordering = ['descricao', 'pk_chave']

    def __str__(self):
        return self.descricao

    def save(self, *args, **kwargs):
        if not self.descricao:
            self.descricao = ' '.join(
                parte for parte in (self.marca, self.modelo) if parte
            ) or self.numero_serie or 'Equipamento'
        super().save(*args, **kwargs)

    @property
    def descricao_completa(self):
        partes = [self.descricao]
        if self.numero_serie:
            partes.append(f'S/N {self.numero_serie}')
        return ' · '.join(partes)
