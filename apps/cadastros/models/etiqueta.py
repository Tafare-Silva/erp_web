"""
Modelo configurável de Etiquetas de Produto e Gôndola (medidas em milímetros).
"""

from decimal import Decimal
from django.db import models


class ModeloEtiqueta(models.Model):
    TIPO_CHOICES = [
        ('PRODUTO', 'Etiqueta de Produto'),
        ('GONDOLA', 'Etiqueta de Gôndola / Prateleira'),
    ]

    nome = models.CharField(max_length=120, unique=True, verbose_name='Nome do Modelo')
    tipo = models.CharField(max_length=15, choices=TIPO_CHOICES, default='PRODUTO', verbose_name='Tipo')
    padrao = models.BooleanField(default=False, verbose_name='Padrão do Tipo')

    # Dimensões da página / bobina (mm)
    largura_pagina_mm = models.DecimalField(max_digits=6, decimal_places=2, default=Decimal('106.00'), verbose_name='Largura Página/Rolo (mm)')
    altura_pagina_mm = models.DecimalField(max_digits=6, decimal_places=2, default=Decimal('25.00'), verbose_name='Altura Página/Avanço (mm)')

    # Grade de etiquetas por página (linhas_por_pagina=1 para bobina térmica contínua)
    colunas = models.PositiveIntegerField(default=3, verbose_name='Colunas')
    linhas_por_pagina = models.PositiveIntegerField(default=1, verbose_name='Linhas por Página (1 = Rolo Térmico)')

    # Dimensões de cada etiqueta (mm)
    largura_etiqueta_mm = models.DecimalField(max_digits=6, decimal_places=2, default=Decimal('33.00'), verbose_name='Largura Etiqueta (mm)')
    altura_etiqueta_mm = models.DecimalField(max_digits=6, decimal_places=2, default=Decimal('22.00'), verbose_name='Altura Etiqueta (mm)')

    # Margens e espaçamentos (mm)
    margem_esquerda_mm = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal('2.00'), verbose_name='Margem Esquerda (mm)')
    margem_topo_mm = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal('1.50'), verbose_name='Margem Topo (mm)')
    espaco_horizontal_mm = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal('2.00'), verbose_name='Espaço Horizontal (mm)')
    espaco_vertical_mm = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal('3.00'), verbose_name='Espaço Vertical / Avanço (mm)')

    # Campos opcionais
    exibir_preco = models.BooleanField(default=True, verbose_name='Exibir Preço de Venda')
    exibir_codigo_barras = models.BooleanField(default=True, verbose_name='Exibir Código de Barras')
    exibir_grade = models.BooleanField(default=True, verbose_name='Exibir Tamanho e Cor (se preenchido)')
    exibir_nome_empresa = models.BooleanField(default=False, verbose_name='Exibir Nome da Empresa')

    criado_em = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'cadastros_modelos_etiqueta'
        verbose_name = 'Modelo de Etiqueta'
        verbose_name_plural = 'Modelos de Etiqueta'
        ordering = ['-tipo', '-padrao', 'nome']

    def __str__(self):
        return f'{self.nome} ({self.largura_etiqueta_mm}x{self.altura_etiqueta_mm}mm)'
