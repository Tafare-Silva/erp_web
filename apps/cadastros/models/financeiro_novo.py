from django.db import models
from django.contrib.auth.models import User
from decimal import Decimal
from .pessoa import Pessoa
from .financeiro import PlanoContas, CentroCusto, ContaBancaria
from .tipo_pagamento import TipoPagamento

class TituloFinanceiro(models.Model):
    """
    Modelo base para Contas a Pagar e Contas a Receber.
    """
    TIPO_CHOICES = [
        ('P', 'A Pagar'),
        ('R', 'A Receber'),
    ]
    
    SITUACAO_CHOICES = [
        ('ABERTO', 'Aberto'),
        ('PAGO', 'Pago/Liquidado'),
        ('CANCELADO', 'Cancelado'),
        ('ATRASADO', 'Atrasado'),
        ('PARCIAL', 'Pago Parcial'),
    ]

    pk_chave = models.AutoField(primary_key=True)
    tipo = models.CharField(max_length=1, choices=TIPO_CHOICES, verbose_name='Tipo')
    pessoa = models.ForeignKey(
        Pessoa, on_delete=models.PROTECT, 
        related_name='titulos_financeiros',
        verbose_name='Pessoa (Cliente/Fornecedor)'
    )
    
    data_operacao = models.DateField(auto_now_add=True, verbose_name='Data de Operação')
    data_emissao = models.DateField(null=True, blank=True, verbose_name='Data de Emissão')
    data_vencimento = models.DateField(verbose_name='Data de Vencimento')
    data_pagamento = models.DateField(null=True, blank=True, verbose_name='Data de Pagamento')
    
    numero_documento = models.CharField(max_length=50, verbose_name='Número do Documento')
    parcela = models.IntegerField(default=1, verbose_name='Parcela')
    total_parcelas = models.IntegerField(default=1, verbose_name='Total de Parcelas')
    
    valor_documento = models.DecimalField(max_digits=14, decimal_places=2, verbose_name='Valor do Documento')
    valor_desconto = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='Desconto')
    valor_juros = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='Juros/Multa')
    valor_pago = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='Valor Pago')
    valor_saldo = models.DecimalField(max_digits=14, decimal_places=2, verbose_name='Saldo')
    
    situacao = models.CharField(max_length=20, choices=SITUACAO_CHOICES, default='ABERTO', verbose_name='Situação')
    
    tipo_pagamento = models.ForeignKey(
        TipoPagamento, on_delete=models.PROTECT, 
        null=True, blank=True,
        verbose_name='Tipo de Pagamento'
    )
    plano_contas = models.ForeignKey(
        PlanoContas, on_delete=models.PROTECT,
        null=True, blank=True,
        verbose_name='Plano de Contas'
    )
    centro_custo = models.ForeignKey(
        CentroCusto, on_delete=models.PROTECT,
        null=True, blank=True,
        verbose_name='Centro de Custo'
    )
    conta_bancaria = models.ForeignKey(
        ContaBancaria, on_delete=models.PROTECT,
        null=True, blank=True,
        verbose_name='Conta Bancária'
    )
    
    movimentacao_estoque = models.ForeignKey(
        'cadastros.MovimentacaoEstoque', 
        on_delete=models.SET_NULL, 
        null=True, blank=True,
        related_name='titulos_financeiros',
        verbose_name='Movimentação de Origem'
    )
    
    historico = models.TextField(null=True, blank=True, verbose_name='Histórico/Observação')
    observacoes_baixa = models.TextField(null=True, blank=True, verbose_name='Observações da Baixa')
    
    usuario_criacao = models.ForeignKey(
        User, on_delete=models.PROTECT,
        null=True, blank=True,
        verbose_name='Usuário'
    )

    class Meta:
        db_table = 'titulos_financeiros'
        verbose_name = 'Título Financeiro'
        verbose_name_plural = 'Títulos Financeiros'
        ordering = ['data_vencimento', 'pk_chave']

    def __str__(self):
        return f"{self.get_tipo_display()} - {self.numero_documento} ({self.parcela}/{self.total_parcelas}) - {self.pessoa.nome}"

    @property
    def is_vencido(self):
        from datetime import date
        if self.situacao in ['ABERTO', 'PARCIAL', 'ATRASADO'] and self.data_vencimento and self.data_vencimento < date.today():
            return True
        return False

    @property
    def dias_atraso(self):
        from datetime import date
        if self.is_vencido:
            return (date.today() - self.data_vencimento).days
        return 0

    def save(self, *args, **kwargs):
        if self.valor_pago is None:
            self.valor_pago = Decimal('0.00')
        if not self.valor_saldo and self.valor_saldo != 0:
            total_devido = (self.valor_documento or Decimal('0.00')) + (self.valor_juros or Decimal('0.00')) - (self.valor_desconto or Decimal('0.00'))
            self.valor_saldo = max(Decimal('0.00'), total_devido - self.valor_pago)
        super().save(*args, **kwargs)


class Caixa(models.Model):
    """
    Controle de abertura e fechamento de caixa.
    """
    pk_chave = models.AutoField(primary_key=True)
    data_abertura = models.DateTimeField(auto_now_add=True, verbose_name='Data de Abertura')
    data_fechamento = models.DateTimeField(null=True, blank=True, verbose_name='Data de Fechamento')
    
    valor_abertura = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='Valor de Abertura')
    valor_fechamento = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True, verbose_name='Valor de Fechamento')
    
    usuario = models.ForeignKey(User, on_delete=models.PROTECT, verbose_name='Usuário')
    aberto = models.BooleanField(default=True, verbose_name='Caixa Aberto')

    class Meta:
        db_table = 'caixas'
        verbose_name = 'Caixa'
        verbose_name_plural = 'Caixas'
        ordering = ['-data_abertura']

    def __str__(self):
        status = "Aberto" if self.aberto else "Fechado"
        return f"Caixa #{self.pk_chave} - {self.usuario.username} ({status})"


class MovimentacaoCaixa(models.Model):
    """
    Registros individuais de entradas e saídas no caixa.
    """
    TIPO_OPERACAO = [
        ('E', 'Entrada'),
        ('S', 'Saída'),
    ]

    pk_chave = models.AutoField(primary_key=True)
    caixa = models.ForeignKey(Caixa, on_delete=models.CASCADE, related_name='movimentacoes', verbose_name='Caixa')
    data_movimento = models.DateTimeField(auto_now_add=True, verbose_name='Data')
    
    tipo_operacao = models.CharField(max_length=1, choices=TIPO_OPERACAO, verbose_name='Tipo Operação')
    valor = models.DecimalField(max_digits=14, decimal_places=2, verbose_name='Valor')
    
    tipo_pagamento = models.ForeignKey(TipoPagamento, on_delete=models.PROTECT, verbose_name='Tipo de Pagamento')
    titulo_financeiro = models.ForeignKey(
        TituloFinanceiro, on_delete=models.SET_NULL, 
        null=True, blank=True,
        verbose_name='Título Relacionado'
    )
    
    historico = models.CharField(max_length=255, verbose_name='Histórico')

    class Meta:
        db_table = 'movimentacoes_caixa'
        verbose_name = 'Movimentação de Caixa'
        verbose_name_plural = 'Movimentações de Caixa'
        ordering = ['data_movimento']


class DespesaFixa(models.Model):
    """
    Cadastro de Despesas Fixas / Operacionais mensais da empresa.
    Alimenta automaticamente o Contas a Pagar mensal e o cálculo do % de Despesa Operacional
    para formação de preço (Custo Real, Ponto de Equilíbrio e Lucratividade Líquida).
    """
    CATEGORIA_CHOICES = [
        ('ALUGUEL', 'Aluguel / Condomínio'),
        ('ENERGIA_AGUA', 'Energia / Água / Gás'),
        ('PESSOAL', 'Folha / Pró-labore / Encargos'),
        ('CONTABILIDADE', 'Contabilidade / Assessoria'),
        ('SISTEMA_INTERNET', 'Sistemas / Internet / Telefonia'),
        ('MARKETING', 'Marketing / Publicidade'),
        ('MANUTENCAO', 'Manutenção / Limpeza / Segurança'),
        ('IMPOSTOS_TAXAS', 'Impostos / Taxas Fixas'),
        ('OUTRAS', 'Outras Despesas Fixas'),
    ]

    pk_chave = models.AutoField(primary_key=True)
    descricao = models.CharField(max_length=150, verbose_name='Descrição da Despesa')
    categoria = models.CharField(max_length=30, choices=CATEGORIA_CHOICES, default='OUTRAS', verbose_name='Categoria')
    fornecedor = models.ForeignKey(
        Pessoa, on_delete=models.PROTECT,
        null=True, blank=True,
        related_name='despesas_fixas',
        verbose_name='Fornecedor / Beneficiário'
    )
    valor_mensal = models.DecimalField(max_digits=14, decimal_places=2, verbose_name='Valor Mensal (R$)')
    dia_vencimento = models.PositiveSmallIntegerField(default=10, verbose_name='Dia de Vencimento')

    tipo_pagamento = models.ForeignKey(
        TipoPagamento, on_delete=models.SET_NULL,
        null=True, blank=True,
        verbose_name='Forma de Pagamento'
    )
    plano_contas = models.ForeignKey(
        PlanoContas, on_delete=models.SET_NULL,
        null=True, blank=True,
        verbose_name='Plano de Contas'
    )
    centro_custo = models.ForeignKey(
        CentroCusto, on_delete=models.SET_NULL,
        null=True, blank=True,
        verbose_name='Centro de Custo'
    )

    ativo = models.BooleanField(default=True, verbose_name='Ativa')
    observacoes = models.TextField(blank=True, default='', verbose_name='Observações')
    ultimo_mes_lancado = models.CharField(
        max_length=7, blank=True, default='',
        verbose_name='Último Mês Lançado (AAAA-MM)'
    )
    criado_em = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'despesas_fixas'
        verbose_name = 'Despesa Fixa / Operacional'
        verbose_name_plural = 'Despesas Fixas / Operacionais'
        ordering = ['dia_vencimento', 'descricao']

    def __str__(self):
        return f'{self.descricao} (R$ {self.valor_mensal:.2f}/mês)'

    def gerar_titulo_mensal(self, ano: int, mes: int, usuario=None, pessoa_fallback=None):
        """
        Gera um TituloFinanceiro (Contas a Pagar) para a competência AAAA-MM.
        Retorna (titulo, criado_bool) evitando duplicidade pelo numero_documento.
        """
        import calendar
        from datetime import date

        competencia = f'{ano:04d}-{mes:02d}'
        num_doc = f'DF-{self.pk_chave}-{competencia}'

        existente = TituloFinanceiro.objects.filter(
            tipo='P', numero_documento=num_doc
        ).exclude(situacao='CANCELADO').first()
        if existente:
            return existente, False

        pessoa = self.fornecedor or pessoa_fallback
        if not pessoa:
            from .empresa import Empresa
            emp = Empresa.objects.select_related('pessoa').first()
            pessoa = emp.pessoa if emp else Pessoa.objects.first()
        if not pessoa:
            raise ValueError('Cadastre ao menos um fornecedor ou empresa para lançar no Contas a Pagar.')

        ultimo_dia = calendar.monthrange(ano, mes)[1]
        dia = min(max(1, int(self.dia_vencimento or 10)), ultimo_dia)
        vencimento = date(ano, mes, dia)

        titulo = TituloFinanceiro.objects.create(
            tipo='P',
            pessoa=pessoa,
            data_emissao=date.today(),
            data_vencimento=vencimento,
            numero_documento=num_doc,
            parcela=1,
            total_parcelas=1,
            valor_documento=self.valor_mensal,
            valor_pago=Decimal('0.00'),
            valor_saldo=self.valor_mensal,
            situacao='ABERTO',
            tipo_pagamento=self.tipo_pagamento,
            plano_contas=self.plano_contas,
            centro_custo=self.centro_custo,
            historico=f'Despesa Fixa [{self.get_categoria_display()}]: {self.descricao} ({mes:02d}/{ano})',
            usuario_criacao=usuario if (usuario and usuario.is_authenticated) else None,
        )
        if not self.ultimo_mes_lancado or competencia >= self.ultimo_mes_lancado:
            self.ultimo_mes_lancado = competencia
            self.save(update_fields=['ultimo_mes_lancado'])
        return titulo, True


class MovimentacaoBancaria(models.Model):
    """
    Livro Banco / Extrato interno de cada Conta Bancária.
    Alimentado automaticamente nas baixas de Contas a Pagar/Receber com banco selecionado
    ou por lançamentos manuais/transferências.
    """
    TIPO_CHOICES = [
        ('C', 'Crédito (Entrada)'),
        ('D', 'Débito (Saída)'),
    ]

    pk_chave = models.AutoField(primary_key=True)
    conta_bancaria = models.ForeignKey(
        ContaBancaria, on_delete=models.PROTECT,
        related_name='movimentacoes_bancarias',
        verbose_name='Conta Bancária'
    )
    data_movimento = models.DateField(verbose_name='Data do Movimento')
    tipo = models.CharField(max_length=1, choices=TIPO_CHOICES, verbose_name='Tipo')
    valor = models.DecimalField(max_digits=14, decimal_places=2, verbose_name='Valor (R$)')
    descricao = models.CharField(max_length=255, verbose_name='Descrição / Histórico')
    documento = models.CharField(max_length=80, blank=True, default='', verbose_name='Nº Documento')

    titulo_financeiro = models.ForeignKey(
        TituloFinanceiro, on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name='movimentacoes_bancarias',
        verbose_name='Título Vinculado'
    )
    conciliado = models.BooleanField(default=False, verbose_name='Conciliado')
    data_conciliacao = models.DateTimeField(null=True, blank=True, verbose_name='Data Conciliação')
    usuario = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, verbose_name='Usuário')
    criado_em = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'movimentacoes_bancarias'
        verbose_name = 'Movimentação Bancária'
        verbose_name_plural = 'Movimentações Bancárias'
        ordering = ['-data_movimento', '-pk_chave']

    def __str__(self):
        sinal = '+' if self.tipo == 'C' else '-'
        return f'{self.data_movimento:%d/%m/%Y} {sinal}R$ {self.valor:.2f} - {self.descricao[:40]}'


class ExtratoBancarioItem(models.Model):
    """
    Linha de extrato bancário importado via arquivo OFX ou CSV para Conciliação Bancária.
    """
    STATUS_CHOICES = [
        ('PENDENTE', 'Pendente'),
        ('CONCILIADO', 'Conciliado'),
        ('IGNORADO', 'Ignorado'),
    ]

    pk_chave = models.AutoField(primary_key=True)
    conta_bancaria = models.ForeignKey(
        ContaBancaria, on_delete=models.CASCADE,
        related_name='itens_extrato',
        verbose_name='Conta Bancária'
    )
    fitid = models.CharField(max_length=120, verbose_name='ID Único Extrato (FITID/Hash)')
    data_lancamento = models.DateField(verbose_name='Data Lançamento')
    tipo = models.CharField(max_length=1, choices=MovimentacaoBancaria.TIPO_CHOICES, verbose_name='Tipo')
    valor = models.DecimalField(max_digits=14, decimal_places=2, verbose_name='Valor (R$)')
    descricao = models.CharField(max_length=255, verbose_name='Descrição no Extrato')
    status = models.CharField(max_length=15, choices=STATUS_CHOICES, default='PENDENTE', verbose_name='Status')
    movimentacao_bancaria = models.ForeignKey(
        MovimentacaoBancaria, on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name='extratos_conciliados',
        verbose_name='Movimentação Conciliada'
    )
    importado_em = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'extrato_bancario_itens'
        verbose_name = 'Item de Extrato Bancário'
        verbose_name_plural = 'Itens de Extrato Bancário'
        unique_together = [['conta_bancaria', 'fitid']]
        ordering = ['-data_lancamento', '-pk_chave']

    def __str__(self):
        return f'{self.data_lancamento:%d/%m/%Y} {self.tipo} R$ {self.valor:.2f} ({self.status})'


class BoletoBancario(models.Model):
    """
    Registro de Boleto Bancário emitido via API (Simulado, Asaas, Inter, Sicoob, Sicredi).
    """
    STATUS_CHOICES = [
        ('REGISTRADO', 'Registrado / Em Aberto'),
        ('PAGO', 'Liquidado / Pago'),
        ('VENCIDO', 'Vencido'),
        ('CANCELADO', 'Cancelado / Baixado'),
        ('ERRO', 'Erro na Emissão'),
    ]

    pk_chave = models.AutoField(primary_key=True)
    conta_bancaria = models.ForeignKey(
        ContaBancaria, on_delete=models.PROTECT,
        related_name='boletos',
        verbose_name='Conta Bancária'
    )
    titulo_financeiro = models.ForeignKey(
        TituloFinanceiro, on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name='boletos',
        verbose_name='Título a Receber'
    )
    pagador = models.ForeignKey(
        Pessoa, on_delete=models.PROTECT,
        related_name='boletos_pagador',
        verbose_name='Pagador (Cliente)'
    )
    provedor = models.CharField(max_length=20, default='SIMULADO', verbose_name='Provedor API')
    ambiente = models.CharField(max_length=1, default='H', verbose_name='Ambiente')

    nosso_numero = models.CharField(max_length=40, verbose_name='Nosso Número')
    seu_numero = models.CharField(max_length=40, blank=True, default='', verbose_name='Seu Número / Documento')
    id_externo = models.CharField(max_length=120, blank=True, default='', db_index=True, verbose_name='ID Externo API')

    data_emissao = models.DateField(auto_now_add=True, verbose_name='Data Emissão')
    data_vencimento = models.DateField(verbose_name='Data Vencimento')
    data_pagamento = models.DateField(null=True, blank=True, verbose_name='Data Pagamento')

    valor_nominal = models.DecimalField(max_digits=14, decimal_places=2, verbose_name='Valor Nominal (R$)')
    valor_pago = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='Valor Pago (R$)')
    multa_percentual = models.DecimalField(max_digits=5, decimal_places=2, default=0, verbose_name='Multa (%)')
    juros_percentual = models.DecimalField(max_digits=5, decimal_places=2, default=0, verbose_name='Juros (% a.m.)')

    linha_digitavel = models.CharField(max_length=80, blank=True, default='', verbose_name='Linha Digitável')
    codigo_barras = models.CharField(max_length=60, blank=True, default='', verbose_name='Código de Barras')
    pix_copia_cola = models.TextField(blank=True, default='', verbose_name='Pix Copia e Cola')
    url_boleto_externo = models.URLField(max_length=500, blank=True, default='', verbose_name='URL PDF Externo')

    status = models.CharField(max_length=15, choices=STATUS_CHOICES, default='REGISTRADO', verbose_name='Status')
    mensagem_retorno = models.TextField(blank=True, default='', verbose_name='Mensagem Retorno API')
    payload_retorno = models.TextField(blank=True, default='', verbose_name='Payload JSON Retorno')
    usuario_criacao = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    criado_em = models.DateTimeField(auto_now_add=True)
    atualizado_em = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'boletos_bancarios'
        verbose_name = 'Boleto Bancário'
        verbose_name_plural = 'Boletos Bancários'
        ordering = ['-criado_em']

    def __str__(self):
        return f'Boleto #{self.nosso_numero} - {self.pagador.nome} (R$ {self.valor_nominal:.2f})'
