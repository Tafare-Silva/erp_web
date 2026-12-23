from decimal import Decimal
from django.core.exceptions import ValidationError
from django.db import models

from apps.fiscal.security import criptografar_segredo, descriptografar_segredo


class CertificadoDigital(models.Model):
    TIPO_CHOICES = [
        ('A1', 'A1 (Arquivo)'),
        ('A3', 'A3 (Token/Cartão)'),
    ]

    empresa = models.ForeignKey(
        'cadastros.Empresa', on_delete=models.CASCADE,
        related_name='certificados', verbose_name='Empresa'
    )
    tipo = models.CharField(max_length=2, choices=TIPO_CHOICES, default='A1')
    arquivo = models.FileField(
        upload_to='certificados/', null=True, blank=True,
        verbose_name='Arquivo PFX/P12'
    )
    senha = models.CharField(max_length=512, verbose_name='Senha do Certificado')
    validade_inicio = models.DateField(verbose_name='Início Validade')
    validade_fim = models.DateField(verbose_name='Fim Validade')
    emissor = models.CharField(max_length=255, blank=True, verbose_name='Emissor')
    cnpj = models.CharField(max_length=18, verbose_name='CNPJ do Certificado')
    ativo = models.BooleanField(default=True, verbose_name='Ativo')

    class Meta:
        db_table = 'certificados_digitais'
        verbose_name = 'Certificado Digital'
        verbose_name_plural = 'Certificados Digitais'
        ordering = ['-validade_fim']

    def __str__(self):
        return f'{self.cnpj} - {self.get_tipo_display()}'

    @property
    def senha_texto(self) -> str:
        return descriptografar_segredo(self.senha or '')

    def save(self, *args, **kwargs):
        if self.senha:
            self.senha = criptografar_segredo(self.senha)
        super().save(*args, **kwargs)

    def clean(self):
        if self.validade_fim and self.validade_inicio and self.validade_fim < self.validade_inicio:
            raise ValidationError('Data fim deve ser posterior à data início')


class ClassificacaoTributariaRTC(models.Model):
    """
    Tabela de Classificação Tributária da Reforma Tributária (NT 2025.002 — CST_IBSCBS + cClassTrib).
    """
    cst = models.CharField(max_length=3, verbose_name='CST IBS/CBS')
    c_class_trib = models.CharField(max_length=6, unique=True, verbose_name='cClassTrib')
    descricao = models.CharField(max_length=255, verbose_name='Descrição')
    p_red_ibs = models.DecimalField(max_digits=7, decimal_places=4, default=0, verbose_name='% Redução IBS')
    p_red_cbs = models.DecimalField(max_digits=7, decimal_places=4, default=0, verbose_name='% Redução CBS')
    ind_tributado = models.BooleanField(default=True, verbose_name='Gera gIBSCBS')
    ind_diferimento = models.BooleanField(default=False, verbose_name='Permite Diferimento')
    ind_monofasico = models.BooleanField(default=False, verbose_name='Monofásico')
    ativo = models.BooleanField(default=True, verbose_name='Ativo')

    class Meta:
        db_table = 'fiscal_classificacao_rtc'
        verbose_name = 'Classificação Tributária RTC (IBS/CBS)'
        verbose_name_plural = 'Classificações Tributárias RTC (IBS/CBS)'
        ordering = ['cst', 'c_class_trib']

    def __str__(self):
        return f'{self.cst} / {self.c_class_trib} - {self.descricao[:60]}'


class TabelaAliquotaRTC(models.Model):
    """
    Alíquotas de referência da Reforma Tributária por ano de vigência, UF e Município.
    Em 2026 (ano-teste LC 214/2025): CBS = 0,9000%, IBS UF = 0,1000%, IBS Mun = 0,0000%.
    """
    ano_vigencia = models.IntegerField(verbose_name='Ano de Vigência')
    uf = models.CharField(max_length=2, blank=True, default='', verbose_name='UF (vazio = padrão nacional)')
    codigo_ibge_municipio = models.CharField(
        max_length=7, blank=True, default='',
        verbose_name='Código IBGE Município (opcional)'
    )
    aliquota_cbs = models.DecimalField(max_digits=7, decimal_places=4, default=Decimal('0.9000'), verbose_name='Alíquota CBS (%)')
    aliquota_ibs_uf = models.DecimalField(max_digits=7, decimal_places=4, default=Decimal('0.1000'), verbose_name='Alíquota IBS UF (%)')
    aliquota_ibs_mun = models.DecimalField(max_digits=7, decimal_places=4, default=Decimal('0.0000'), verbose_name='Alíquota IBS Município (%)')
    ativo = models.BooleanField(default=True, verbose_name='Ativo')

    class Meta:
        db_table = 'fiscal_aliquotas_rtc'
        verbose_name = 'Alíquota Reforma Tributária (IBS/CBS)'
        verbose_name_plural = 'Alíquotas Reforma Tributária (IBS/CBS)'
        unique_together = [['ano_vigencia', 'uf', 'codigo_ibge_municipio']]
        ordering = ['-ano_vigencia', 'uf', 'codigo_ibge_municipio']

    def __str__(self):
        escopo = self.codigo_ibge_municipio or self.uf or 'BR'
        return f'{self.ano_vigencia} [{escopo}] CBS {self.aliquota_cbs}% | IBS UF {self.aliquota_ibs_uf}% | Mun {self.aliquota_ibs_mun}%'


class LoteNFe(models.Model):
    STATUS_CHOICES = [
        ('DIGITACAO', 'Em Digitação'),
        ('ASSINADO', 'Assinado'),
        ('ENVIADO', 'Enviado para SEFAZ'),
        ('AUTORIZADO', 'Autorizado'),
        ('REJEITADO', 'Rejeitado'),
        ('CANCELADO', 'Cancelado'),
    ]

    empresa = models.ForeignKey(
        'cadastros.Empresa', on_delete=models.PROTECT,
        related_name='lotes_nfe', verbose_name='Empresa'
    )
    numero_lote = models.IntegerField(verbose_name='Número do Lote')
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='DIGITACAO')
    data_criacao = models.DateTimeField(auto_now_add=True, verbose_name='Data Criação')
    xml_retorno = models.TextField(blank=True, verbose_name='XML Retorno SEFAZ')
    protocolo = models.CharField(max_length=50, blank=True, verbose_name='Protocolo')
    mensagem_retorno = models.TextField(blank=True, verbose_name='Mensagem Retorno')

    class Meta:
        db_table = 'lotes_nfe'
        verbose_name = 'Lote NF-e'
        verbose_name_plural = 'Lotes NF-e'
        ordering = ['-data_criacao']
        unique_together = [['empresa', 'numero_lote']]

    def __str__(self):
        return f'Lote {self.numero_lote} - {self.get_status_display()}'


class NFe(models.Model):
    MODELO_CHOICES = [
        ('55', 'NF-e (55)'),
        ('65', 'NFC-e (65)'),
    ]

    TIPO_EMISSAO_CHOICES = [
        (1, 'Normal'),
        (2, 'Contingência FS-IA'),
        (3, 'Contingência SCAN'),
        (4, 'Contingência EPEC'),
        (5, 'Contingência FS-DA'),
        (6, 'Contingência SVC-AN'),
        (7, 'Contingência SVC-RS'),
        (9, 'Contingência Off-line NFC-e'),
    ]

    STATUS_CHOICES = [
        ('DIGITACAO', 'Em Digitação'),
        ('VALIDADO', 'Validado'),
        ('ASSINADO', 'Assinado'),
        ('ENVIADO', 'Enviado para SEFAZ'),
        ('CONTINGENCIA', 'Emitida em Contingência'),
        ('AUTORIZADO', 'Autorizado'),
        ('REJEITADO', 'Rejeitado'),
        ('CANCELADO', 'Cancelado'),
        ('DENEGADO', 'Denegado'),
        ('CCE', 'Carta de Correção'),
    ]

    ID_DEST_CHOICES = [
        (1, '1 - Operação Interna'),
        (2, '2 - Operação Interestadual'),
        (3, '3 - Operação com Exterior'),
    ]

    movimentacao = models.ForeignKey(
        'cadastros.MovimentacaoEstoque', on_delete=models.PROTECT,
        related_name='notas_fiscais', verbose_name='Movimentação Origem',
        null=True, blank=True
    )
    empresa = models.ForeignKey(
        'cadastros.Empresa', on_delete=models.PROTECT,
        related_name='notas_fiscais', verbose_name='Empresa'
    )
    destinatario = models.ForeignKey(
        'cadastros.Pessoa', on_delete=models.PROTECT,
        related_name='notas_fiscais_recebidas', verbose_name='Destinatário',
        null=True, blank=True
    )
    lote = models.ForeignKey(
        LoteNFe, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='notas', verbose_name='Lote'
    )

    modelo = models.CharField(max_length=2, choices=MODELO_CHOICES, default='55', verbose_name='Modelo')
    serie = models.IntegerField(default=1, verbose_name='Série')
    numero = models.IntegerField(verbose_name='Número')
    chave_acesso = models.CharField(max_length=44, unique=True, verbose_name='Chave de Acesso')
    tipo_emissao = models.IntegerField(choices=TIPO_EMISSAO_CHOICES, default=1, verbose_name='Tipo Emissão')
    natureza_operacao = models.CharField(max_length=255, verbose_name='Natureza da Operação')
    tipo_operacao = models.IntegerField(
        choices=[(0, '0 - Entrada'), (1, '1 - Saída (venda)'), (2, '2 - Entrada (legado)')],
        default=1, verbose_name='Tipo de Operação'
    )
    id_dest = models.IntegerField(choices=ID_DEST_CHOICES, default=1, verbose_name='Destino da Operação (idDest)')
    finalidade = models.IntegerField(
        choices=[
            (1, 'Normal'), (2, 'Complementar'), (3, 'Ajuste'), (4, 'Devolução'),
            (5, 'Nota de Crédito (RTC)'), (6, 'Nota de Débito (RTC)'),
        ],
        default=1, verbose_name='Finalidade'
    )
    chave_nfe_referenciada = models.CharField(
        max_length=44, blank=True, default='',
        verbose_name='Chave NF-e Referenciada (NFref)',
        help_text='Chave de 44 dígitos da NF-e de origem em notas de devolução/ajuste/complementar'
    )
    consumo_final = models.BooleanField(default=False, verbose_name='Consumo Final')
    presenca_comprador = models.IntegerField(
        choices=[
            (0, 'Não se aplica'), (1, 'Presencial'), (2, 'Internet'), (3, 'Teleatendimento'),
            (4, 'NFC-e entrega em domicílio'), (5, 'Presencial fora do estabelecimento'), (9, 'Outros')
        ],
        default=1, verbose_name='Presença do Comprador'
    )
    ind_intermed = models.CharField(
        max_length=1, blank=True, default='',
        verbose_name='Indicador de Intermediador (0=Sem, 1=Terceiros)'
    )
    c_mun_fg_ibs = models.CharField(
        max_length=7, blank=True, default='',
        verbose_name='Município Fato Gerador IBS (cMunFGIBS)'
    )

    # Contingência
    em_contingencia = models.BooleanField(default=False, verbose_name='Emitida em Contingência')
    dh_contingencia = models.DateTimeField(null=True, blank=True, verbose_name='Data/Hora Entrada Contingência')
    justificativa_contingencia = models.CharField(max_length=255, blank=True, default='', verbose_name='Justificativa Contingência')

    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='DIGITACAO', verbose_name='Status')
    provedor_emissao = models.CharField(
        max_length=20, blank=True, default='',
        verbose_name='Provedor Utilizado'
    )
    id_externo_provedor = models.CharField(
        max_length=120, blank=True, default='',
        verbose_name='ID Externo no Provedor'
    )
    protocolo = models.CharField(max_length=50, blank=True, verbose_name='Protocolo SEFAZ')
    xml_enviado = models.TextField(blank=True, verbose_name='XML Enviado (Assinado)')
    xml_retorno = models.TextField(blank=True, verbose_name='XML Retorno SEFAZ')
    xml_autorizado = models.TextField(blank=True, verbose_name='XML Protocolado (nfeProc)')
    xml_danfe = models.TextField(blank=True, verbose_name='XML DANFE')
    mensagem_retorno = models.TextField(blank=True, verbose_name='Mensagem Retorno')
    codigo_erro = models.CharField(max_length=10, blank=True, verbose_name='Código Erro')

    data_emissao = models.DateTimeField(auto_now_add=True, verbose_name='Data Emissão')
    data_envio = models.DateTimeField(null=True, blank=True, verbose_name='Data Envio')
    data_autorizacao = models.DateTimeField(null=True, blank=True, verbose_name='Data Autorização')
    data_cancelamento = models.DateTimeField(null=True, blank=True, verbose_name='Data Cancelamento')
    justificativa_cancelamento = models.TextField(blank=True, verbose_name='Justificativa Cancelamento')

    # Totais tributos legados
    valor_total = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='Valor Total (vNF)')
    valor_base_calculo_icms = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='BC ICMS')
    valor_icms = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='Valor ICMS')
    valor_icms_deson = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='ICMS Desonerado')
    valor_fcp = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='Valor FCP')
    valor_base_calculo_icms_st = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='BC ICMS ST')
    valor_icms_st = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='Valor ICMS ST')
    valor_fcp_st = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='Valor FCP ST')
    valor_fcp_uf_dest = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='FCP UF Destino')
    valor_icms_uf_dest = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='ICMS UF Destino (DIFAL)')
    valor_icms_uf_remet = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='ICMS UF Remetente')
    valor_total_produtos = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='Total Produtos')
    valor_frete = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='Valor Frete')
    valor_seguro = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='Valor Seguro')
    valor_desconto = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='Valor Desconto')
    valor_outras_despesas = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='Outras Despesas')
    valor_ipi = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='Valor IPI')
    valor_pis = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='Valor PIS')
    valor_cofins = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='Valor COFINS')
    valor_troco = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='Valor Troco')
    valor_aprox_tributos = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='Valor Aprox. Tributos (IBPT)')

    # Totais Reforma Tributária (NT 2025.002 — IBS / CBS / IS)
    valor_bc_ibs_cbs = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='BC IBS/CBS')
    valor_ibs_uf = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='Total IBS UF')
    valor_ibs_mun = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='Total IBS Município')
    valor_ibs = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='Total IBS')
    valor_cbs = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='Total CBS')
    valor_is = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='Total Imposto Seletivo (IS)')
    valor_nf_tot = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='Valor Total NF (vNFTot RTC)')

    informacoes_adicionais = models.TextField(blank=True, verbose_name='Informações Adicionais')

    # ── Transporte / Frete ──
    modalidade_frete = models.IntegerField(
        choices=[
            (0, '0 - Contratação Frete por conta Emitente'),
            (1, '1 - Contratação Frete por conta Destinatário'),
            (2, '2 - Contratação Frete por conta Terceiros'),
            (3, '3 - Transporte Próprio por conta Remetente'),
            (4, '4 - Transporte Próprio por conta Destinatário'),
            (9, '9 - Sem Ocorrência de Transporte'),
        ],
        default=9, verbose_name='Modalidade do Frete'
    )
    transportadora = models.ForeignKey(
        'cadastros.Pessoa', on_delete=models.PROTECT,
        related_name='notas_fiscais_transporte', verbose_name='Transportadora',
        null=True, blank=True
    )
    volumes = models.DecimalField(max_digits=6, decimal_places=0, default=0, verbose_name='Quantidade de Volumes')
    especie = models.CharField(
        max_length=60, blank=True, verbose_name='Espécie',
        help_text='Ex.: CAIXA, PALLET, SACO'
    )
    peso_bruto = models.DecimalField(max_digits=14, decimal_places=3, default=0, verbose_name='Peso Bruto (kg)')
    peso_liquido = models.DecimalField(max_digits=14, decimal_places=3, default=0, verbose_name='Peso Líquido (kg)')

    class Meta:
        db_table = 'nfe'
        verbose_name = 'NF-e / NFC-e'
        verbose_name_plural = 'NF-e / NFC-e'
        ordering = ['-data_emissao']
        unique_together = [['empresa', 'modelo', 'serie', 'numero']]

    def __str__(self):
        dest_nome = self.destinatario.nome if self.destinatario_id else 'Consumidor Final'
        return f'{self.get_modelo_display()} #{self.numero} - {dest_nome}'

    @property
    def is_nfce(self):
        return self.modelo == '65'

    @property
    def is_autorizada(self):
        return self.status == 'AUTORIZADO'

    @property
    def xml_oficial(self):
        return self.xml_autorizado or self.xml_enviado or self.xml_retorno or ''


class NFeItem(models.Model):
    nfe = models.ForeignKey(
        NFe, on_delete=models.CASCADE,
        related_name='itens', verbose_name='NF-e'
    )
    item_movimentacao = models.ForeignKey(
        'cadastros.ItemMovimentacaoEstoque', on_delete=models.PROTECT,
        related_name='itens_nfe', null=True, blank=True,
        verbose_name='Item Movimentação'
    )
    produto = models.ForeignKey(
        'cadastros.Produto', on_delete=models.PROTECT,
        related_name='itens_nfe', verbose_name='Produto'
    )
    veiculo = models.ForeignKey(
        'veiculos.Veiculo', on_delete=models.PROTECT,
        related_name='itens_nfe', null=True, blank=True,
        verbose_name='Veículo'
    )
    numero_item = models.IntegerField(verbose_name='Nº Item')
    codigo_produto = models.CharField(max_length=60, verbose_name='Código Produto')
    ean = models.CharField(max_length=14, blank=True, default='SEM GTIN', verbose_name='EAN')
    nome = models.CharField(max_length=255, verbose_name='Nome')
    ncm = models.CharField(max_length=8, verbose_name='NCM')
    cest = models.CharField(max_length=7, default='0000000', verbose_name='CEST')
    c_benef = models.CharField(max_length=10, blank=True, default='', verbose_name='cBenef')
    cfop = models.CharField(max_length=4, verbose_name='CFOP')
    unidade = models.CharField(max_length=6, verbose_name='Unidade')
    quantidade = models.DecimalField(max_digits=14, decimal_places=4, verbose_name='Quantidade')
    valor_unitario = models.DecimalField(max_digits=14, decimal_places=6, verbose_name='Valor Unitário')
    valor_total = models.DecimalField(max_digits=14, decimal_places=2, verbose_name='Valor Total')
    valor_desconto = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='Desconto')
    valor_frete = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='Frete')
    valor_seguro = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='Seguro')
    valor_outras = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='Outras Despesas')
    informacoes_adicionais = models.CharField(max_length=500, blank=True, verbose_name='Info Adicionais')

    # ICMS
    origem = models.CharField(max_length=1, default='0', verbose_name='Origem')
    cst_icms = models.CharField(max_length=3, blank=True, default='', verbose_name='CST ICMS')
    csosn = models.CharField(max_length=4, blank=True, default='', verbose_name='CSOSN')
    modalidade_bc_icms = models.IntegerField(default=3, verbose_name='Modalidade BC ICMS')
    reducao_bc_icms = models.DecimalField(max_digits=5, decimal_places=2, default=0, verbose_name='% Redução BC ICMS')
    aliquota_icms = models.DecimalField(max_digits=5, decimal_places=2, default=0, verbose_name='Aliq ICMS %')
    base_calculo_icms = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='BC ICMS')
    valor_icms = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='Valor ICMS')

    # Crédito Simples Nacional (CSOSN 101 / 201)
    aliquota_credito_sn = models.DecimalField(max_digits=5, decimal_places=2, default=0, verbose_name='pCredSN (%)')
    valor_credito_sn = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='vCredICMSSN')

    # ICMS-ST
    modalidade_bc_icms_st = models.IntegerField(default=4, verbose_name='Modalidade BC ICMS-ST')
    aliquota_mva = models.DecimalField(max_digits=6, decimal_places=2, default=0, verbose_name='MVA (%)')
    reducao_bc_icms_st = models.DecimalField(max_digits=5, decimal_places=2, default=0, verbose_name='% Redução BC ST')
    base_calculo_icms_st = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='BC ICMS ST')
    aliquota_icms_st = models.DecimalField(max_digits=5, decimal_places=2, default=0, verbose_name='Aliq ICMS ST %')
    valor_icms_st = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='Valor ICMS ST')

    # FCP / Desoneração / DIFAL
    base_calculo_fcp = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='BC FCP')
    aliquota_fcp = models.DecimalField(max_digits=5, decimal_places=2, default=0, verbose_name='Aliq FCP %')
    valor_fcp = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='Valor FCP')
    base_calculo_fcp_st = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='BC FCP ST')
    aliquota_fcp_st = models.DecimalField(max_digits=5, decimal_places=2, default=0, verbose_name='Aliq FCP ST %')
    valor_fcp_st = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='Valor FCP ST')
    valor_icms_deson = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='Valor ICMS Desonerado')
    motivo_desoneracao = models.CharField(max_length=2, blank=True, default='', verbose_name='Motivo Desoneração')

    base_calculo_uf_dest = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='BC UF Dest (DIFAL)')
    aliquota_fcp_uf_dest = models.DecimalField(max_digits=5, decimal_places=2, default=0, verbose_name='Aliq FCP UF Dest %')
    aliquota_icms_uf_dest = models.DecimalField(max_digits=5, decimal_places=2, default=0, verbose_name='Aliq ICMS UF Dest %')
    aliquota_icms_inter = models.DecimalField(max_digits=5, decimal_places=2, default=0, verbose_name='Aliq Interestadual %')
    valor_fcp_uf_dest = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='Valor FCP UF Dest')
    valor_icms_uf_dest = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='Valor ICMS UF Dest')
    valor_icms_uf_remet = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='Valor ICMS UF Remet')

    # PIS
    cst_pis = models.CharField(max_length=2, blank=True, default='', verbose_name='CST PIS')
    aliquota_pis = models.DecimalField(max_digits=5, decimal_places=4, default=0, verbose_name='Aliq PIS %')
    base_calculo_pis = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='BC PIS')
    valor_pis = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='Valor PIS')

    # COFINS
    cst_cofins = models.CharField(max_length=2, blank=True, default='', verbose_name='CST COFINS')
    aliquota_cofins = models.DecimalField(max_digits=5, decimal_places=4, default=0, verbose_name='Aliq COFINS %')
    base_calculo_cofins = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='BC COFINS')
    valor_cofins = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='Valor COFINS')

    # IPI
    cst_ipi = models.CharField(max_length=2, blank=True, default='', verbose_name='CST IPI')
    c_enq_ipi = models.CharField(max_length=3, blank=True, default='999', verbose_name='cEnq IPI')
    aliquota_ipi = models.DecimalField(max_digits=5, decimal_places=2, default=0, verbose_name='Aliq IPI %')
    base_calculo_ipi = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='BC IPI')
    valor_ipi = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='Valor IPI')

    # Reforma Tributária (NT 2025.002 — IBS / CBS / IS)
    cst_ibs_cbs = models.CharField(max_length=3, blank=True, default='', verbose_name='CST IBS/CBS')
    c_class_trib = models.CharField(max_length=6, blank=True, default='', verbose_name='cClassTrib')
    base_calculo_ibs_cbs = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='BC IBS/CBS')
    aliquota_ibs_uf = models.DecimalField(max_digits=7, decimal_places=4, default=0, verbose_name='pIBSUF (%)')
    reducao_ibs_uf = models.DecimalField(max_digits=7, decimal_places=4, default=0, verbose_name='pRedAliq IBS UF (%)')
    valor_ibs_uf = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='vIBSUF')
    aliquota_ibs_mun = models.DecimalField(max_digits=7, decimal_places=4, default=0, verbose_name='pIBSMun (%)')
    reducao_ibs_mun = models.DecimalField(max_digits=7, decimal_places=4, default=0, verbose_name='pRedAliq IBS Mun (%)')
    valor_ibs_mun = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='vIBSMun')
    valor_ibs = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='vIBS')
    aliquota_cbs = models.DecimalField(max_digits=7, decimal_places=4, default=0, verbose_name='pCBS (%)')
    reducao_cbs = models.DecimalField(max_digits=7, decimal_places=4, default=0, verbose_name='pRedAliq CBS (%)')
    valor_cbs = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='vCBS')

    cst_is = models.CharField(max_length=3, blank=True, default='', verbose_name='CST IS')
    c_class_trib_is = models.CharField(max_length=6, blank=True, default='', verbose_name='cClassTrib IS')
    base_calculo_is = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='BC IS')
    aliquota_is = models.DecimalField(max_digits=7, decimal_places=4, default=0, verbose_name='pIS (%)')
    valor_is = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='vIS')

    class Meta:
        db_table = 'nfe_itens'
        verbose_name = 'Item NF-e'
        verbose_name_plural = 'Itens NF-e'
        ordering = ['numero_item']

    def __str__(self):
        return f'{self.numero_item} - {self.nome}'


class NFePagamento(models.Model):
    nfe = models.ForeignKey(
        NFe, on_delete=models.CASCADE,
        related_name='pagamentos', verbose_name='NF-e'
    )
    tipo_pagamento = models.ForeignKey(
        'cadastros.TipoPagamento', on_delete=models.PROTECT,
        verbose_name='Tipo Pagamento', null=True, blank=True
    )
    ind_pag = models.CharField(
        max_length=1, choices=[('0', '0 - À vista'), ('1', '1 - A prazo')],
        default='0', verbose_name='Indicador Forma Pagamento'
    )
    forma_pagamento = models.IntegerField(
        verbose_name='Forma Pagamento NF-e',
        help_text='01=Dinheiro, 02=Cheque, 03=Cartão Crédito, 04=Cartão Débito, '
                  '05=Crédito Loja, 10=Vale Alimentação, 11=Vale Refeição, '
                  '12=Vale Presente, 13=Vale Combustível, 14=Duplicata Mercantil, '
                  '15=Boleto, 16=Depósito, 17=PIX Dinâmico, 18=Transferência, '
                  '19=Fidelidade, 20=PIX Estático, 90=Sem pagamento, 99=Outros'
    )
    descricao_pagamento = models.CharField(max_length=60, blank=True, default='', verbose_name='Descrição (xPag se tPag=99)')
    valor = models.DecimalField(max_digits=14, decimal_places=2, verbose_name='Valor')
    integracao_pagamento = models.CharField(
        max_length=1, choices=[('N', 'NFC-e integrada'), ('O', 'Outros')],
        default='O'
    )
    tp_integra = models.CharField(
        max_length=1, choices=[('', 'Não informado'), ('1', '1 - Integrado (TEF/POS)'), ('2', '2 - Não integrado')],
        blank=True, default='', verbose_name='Tipo Integração Cartão/PIX'
    )
    cnpj_intermediador = models.CharField(max_length=18, blank=True, verbose_name='CNPJ Credenciadora/Intermediador')
    bandeira = models.CharField(max_length=50, blank=True, verbose_name='Bandeira Cartão (01..99)')
    codigo_autorizacao = models.CharField(max_length=20, blank=True, default='', verbose_name='Código Autorização (cAut)')

    class Meta:
        db_table = 'nfe_pagamentos'
        verbose_name = 'Pagamento NF-e'
        verbose_name_plural = 'Pagamentos NF-e'

    def __str__(self):
        return f'tPag={str(self.forma_pagamento).zfill(2)} - R$ {self.valor}'


class NFeDuplicata(models.Model):
    nfe = models.ForeignKey(
        NFe, on_delete=models.CASCADE,
        related_name='duplicatas', verbose_name='NF-e'
    )
    numero = models.CharField(max_length=60, verbose_name='Número da Duplicata (nDup)')
    data_vencimento = models.DateField(verbose_name='Vencimento (dVenc)')
    valor = models.DecimalField(max_digits=14, decimal_places=2, verbose_name='Valor (vDup)')

    class Meta:
        db_table = 'nfe_duplicatas'
        verbose_name = 'Duplicata NF-e'
        verbose_name_plural = 'Duplicatas NF-e'
        ordering = ['data_vencimento', 'numero']

    def __str__(self):
        return f'Dup {self.numero} - {self.data_vencimento:%d/%m/%Y} - R$ {self.valor}'


class NFeEvento(models.Model):
    TIPO_CHOICES = [
        ('CANCELAMENTO', 'Cancelamento'),
        ('CCE', 'Carta de Correção'),
    ]

    nfe = models.ForeignKey(
        NFe, on_delete=models.CASCADE,
        related_name='eventos', verbose_name='NF-e'
    )
    tipo = models.CharField(max_length=20, choices=TIPO_CHOICES, verbose_name='Tipo Evento')
    sequencia = models.IntegerField(default=1, verbose_name='Sequência')
    protocolo = models.CharField(max_length=50, blank=True, verbose_name='Protocolo')
    codigo_status = models.CharField(max_length=10, blank=True, default='', verbose_name='cStat')
    mensagem_retorno = models.TextField(blank=True, default='', verbose_name='xMotivo')
    data_evento = models.DateTimeField(auto_now_add=True, verbose_name='Data Evento')
    xml_enviado = models.TextField(blank=True, verbose_name='XML Enviado')
    xml_retorno = models.TextField(blank=True, verbose_name='XML Retorno')
    xml_proc = models.TextField(blank=True, default='', verbose_name='XML Protocolado (procEventoNFe)')
    justificativa = models.TextField(verbose_name='Justificativa')
    numero_cce = models.IntegerField(null=True, blank=True, verbose_name='Nº CCE')
    correcao_cce = models.TextField(blank=True, verbose_name='Correção')

    class Meta:
        db_table = 'nfe_eventos'
        verbose_name = 'Evento NF-e'
        verbose_name_plural = 'Eventos NF-e'
        ordering = ['-data_evento']

    def __str__(self):
        return f'{self.get_tipo_display()} #{self.sequencia} - {self.nfe.chave_acesso}'


class NFeInutilizacao(models.Model):
    STATUS_CHOICES = [
        ('PENDENTE', 'Pendente'),
        ('HOMOLOGADO', 'Homologado (cStat=102)'),
        ('REJEITADO', 'Rejeitado'),
    ]

    empresa = models.ForeignKey(
        'cadastros.Empresa', on_delete=models.PROTECT,
        related_name='inutilizacoes_nfe', verbose_name='Empresa'
    )
    modelo = models.CharField(max_length=2, choices=NFe.MODELO_CHOICES, default='55', verbose_name='Modelo')
    serie = models.IntegerField(default=1, verbose_name='Série')
    ano = models.IntegerField(verbose_name='Ano (2 ou 4 dígitos)')
    numero_inicial = models.IntegerField(verbose_name='Número Inicial')
    numero_final = models.IntegerField(verbose_name='Número Final')
    justificativa = models.CharField(max_length=255, verbose_name='Justificativa (mín. 15 caracteres)')
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='PENDENTE', verbose_name='Status')
    protocolo = models.CharField(max_length=50, blank=True, default='', verbose_name='Protocolo SEFAZ')
    codigo_status = models.CharField(max_length=10, blank=True, default='', verbose_name='cStat')
    mensagem_retorno = models.TextField(blank=True, default='', verbose_name='Mensagem Retorno')
    xml_enviado = models.TextField(blank=True, default='', verbose_name='XML Enviado')
    xml_retorno = models.TextField(blank=True, default='', verbose_name='XML Retorno')
    data_inutilizacao = models.DateTimeField(auto_now_add=True, verbose_name='Data Inutilização')

    class Meta:
        db_table = 'nfe_inutilizacoes'
        verbose_name = 'Inutilização de Numeração'
        verbose_name_plural = 'Inutilizações de Numeração'
        ordering = ['-data_inutilizacao']

    def __str__(self):
        return f'Inut Mod {self.modelo} Série {self.serie} ({self.numero_inicial}-{self.numero_final}) [{self.status}]'


class NotaEntradaFiscal(models.Model):
    """
    Espelho fiscal completo do XML de entrada (compra) vinculado à MovimentacaoEstoque.
    Preserva o XML original e todos os totais de impostos para apuração e futura Nota de Devolução (finNFe=4).
    """
    movimentacao = models.OneToOneField(
        'cadastros.MovimentacaoEstoque', on_delete=models.CASCADE,
        related_name='nota_entrada_fiscal', verbose_name='Movimentação de Estoque'
    )
    chave_nfe = models.CharField(max_length=44, db_index=True, verbose_name='Chave NF-e')
    modelo = models.CharField(max_length=2, default='55', verbose_name='Modelo')
    numero = models.CharField(max_length=20, blank=True, default='', verbose_name='Número')
    serie = models.CharField(max_length=10, blank=True, default='', verbose_name='Série')
    data_emissao = models.DateField(null=True, blank=True, verbose_name='Data Emissão')
    natureza_operacao = models.CharField(max_length=255, blank=True, default='', verbose_name='Natureza da Operação')
    uf_emitente = models.CharField(max_length=2, blank=True, default='', verbose_name='UF Emitente')
    xml_completo = models.TextField(blank=True, default='', verbose_name='XML Completo da Compra')

    # Totais fiscais extraídos do XML
    valor_produtos = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    valor_desconto = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    valor_frete = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    valor_seguro = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    valor_outras = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    valor_bc_icms = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    valor_icms = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    valor_icms_deson = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    valor_fcp = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    valor_bc_icms_st = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    valor_icms_st = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    valor_fcp_st = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    valor_ipi = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    valor_pis = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    valor_cofins = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    valor_nf = models.DecimalField(max_digits=14, decimal_places=2, default=0)

    # Reforma Tributária (NT 2025.002)
    valor_bc_ibs_cbs = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    valor_ibs = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    valor_cbs = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    valor_is = models.DecimalField(max_digits=14, decimal_places=2, default=0)

    criado_em = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'fiscal_nota_entrada'
        verbose_name = 'Nota Fiscal de Entrada (XML)'
        verbose_name_plural = 'Notas Fiscais de Entrada (XML)'

    def __str__(self):
        return f'Entrada NF {self.numero} - Chave {self.chave_nfe}'


class NotaEntradaFiscalItem(models.Model):
    """Impostos e metadados fiscais de cada item da NF-e de entrada (base para devolução e crédito)."""
    nota_entrada = models.ForeignKey(
        NotaEntradaFiscal, on_delete=models.CASCADE,
        related_name='itens', verbose_name='Nota de Entrada'
    )
    item_movimentacao = models.OneToOneField(
        'cadastros.ItemMovimentacaoEstoque', on_delete=models.CASCADE,
        related_name='dados_fiscais_entrada', null=True, blank=True,
        verbose_name='Item da Movimentação'
    )
    numero_item = models.IntegerField(default=1)
    codigo_produto_fornecedor = models.CharField(max_length=60, blank=True, default='')
    ean = models.CharField(max_length=14, blank=True, default='')
    nome_produto = models.CharField(max_length=255, blank=True, default='')
    ncm = models.CharField(max_length=8, blank=True, default='')
    cest = models.CharField(max_length=7, blank=True, default='')
    cfop_xml = models.CharField(max_length=4, blank=True, default='')
    cfop_entrada = models.CharField(max_length=4, blank=True, default='')
    unidade = models.CharField(max_length=10, blank=True, default='UN')
    quantidade = models.DecimalField(max_digits=14, decimal_places=4, default=0)
    valor_unitario = models.DecimalField(max_digits=14, decimal_places=6, default=0)
    valor_total = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    valor_desconto = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    valor_frete = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    valor_seguro = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    valor_outras = models.DecimalField(max_digits=14, decimal_places=2, default=0)

    # ICMS / ST / FCP
    origem = models.CharField(max_length=1, blank=True, default='0')
    cst_icms = models.CharField(max_length=4, blank=True, default='')
    mod_bc_icms = models.CharField(max_length=2, blank=True, default='3')
    p_red_bc_icms = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    bc_icms = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    aliq_icms = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    valor_icms = models.DecimalField(max_digits=14, decimal_places=2, default=0)

    bc_icms_st = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    aliq_icms_st = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    valor_icms_st = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    aliq_mva = models.DecimalField(max_digits=6, decimal_places=2, default=0)
    p_red_bc_icms_st = models.DecimalField(max_digits=5, decimal_places=2, default=0)

    bc_fcp = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    aliq_fcp = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    valor_fcp = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    bc_fcp_st = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    aliq_fcp_st = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    valor_fcp_st = models.DecimalField(max_digits=14, decimal_places=2, default=0)

    # IPI / PIS / COFINS
    cst_ipi = models.CharField(max_length=2, blank=True, default='')
    c_enq_ipi = models.CharField(max_length=3, blank=True, default='999')
    bc_ipi = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    aliq_ipi = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    valor_ipi = models.DecimalField(max_digits=14, decimal_places=2, default=0)

    cst_pis = models.CharField(max_length=2, blank=True, default='')
    bc_pis = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    aliq_pis = models.DecimalField(max_digits=7, decimal_places=4, default=0)
    valor_pis = models.DecimalField(max_digits=14, decimal_places=2, default=0)

    cst_cofins = models.CharField(max_length=2, blank=True, default='')
    bc_cofins = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    aliq_cofins = models.DecimalField(max_digits=7, decimal_places=4, default=0)
    valor_cofins = models.DecimalField(max_digits=14, decimal_places=2, default=0)

    # Reforma Tributária (NT 2025.002)
    cst_ibs_cbs = models.CharField(max_length=3, blank=True, default='')
    c_class_trib = models.CharField(max_length=6, blank=True, default='')
    bc_ibs_cbs = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    valor_ibs = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    valor_cbs = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    cst_is = models.CharField(max_length=3, blank=True, default='')
    c_class_trib_is = models.CharField(max_length=6, blank=True, default='')
    valor_is = models.DecimalField(max_digits=14, decimal_places=2, default=0)

    class Meta:
        db_table = 'fiscal_nota_entrada_itens'
        verbose_name = 'Item da Nota Fiscal de Entrada'
        verbose_name_plural = 'Itens da Nota Fiscal de Entrada'
        ordering = ['numero_item']

    def __str__(self):
        return f'Item {self.numero_item} - {self.nome_produto[:40]}'


class ServicoFiscal(models.Model):
    """
    Cadastro de Serviços Padrão para emissão de NFS-e (Padrão Nacional — LC 116/2003 + NBS + IBS/CBS).
    """
    codigo = models.CharField(max_length=20, unique=True, verbose_name='Código Interno')
    descricao = models.CharField(max_length=255, verbose_name='Descrição do Serviço')
    c_trib_nac = models.CharField(
        max_length=6, verbose_name='Código Tributação Nacional (LC 116)',
        help_text='6 dígitos conforme Tabela Padrão Nacional. Ex: 140101 (Manutenção de veículos/máquinas)'
    )
    c_trib_mun = models.CharField(max_length=20, blank=True, default='', verbose_name='Código Tributação Municipal')
    c_nbs = models.CharField(max_length=9, blank=True, default='', verbose_name='Código NBS (9 dígitos)')
    aliquota_iss = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal('2.00'), verbose_name='Alíquota ISS (%)')
    iss_retido_padrao = models.BooleanField(default=False, verbose_name='ISS Retido por Padrão')

    # Retenções federais padrão (opcionais)
    aliquota_inss = models.DecimalField(max_digits=5, decimal_places=2, default=0, verbose_name='INSS (%)')
    aliquota_ir = models.DecimalField(max_digits=5, decimal_places=2, default=0, verbose_name='IRRF (%)')
    aliquota_pis = models.DecimalField(max_digits=5, decimal_places=2, default=0, verbose_name='PIS Retido (%)')
    aliquota_cofins = models.DecimalField(max_digits=5, decimal_places=2, default=0, verbose_name='COFINS Retido (%)')
    aliquota_csll = models.DecimalField(max_digits=5, decimal_places=2, default=0, verbose_name='CSLL Retida (%)')

    # Reforma Tributária (IBS / CBS)
    cst_ibs_cbs = models.CharField(max_length=3, blank=True, default='000', verbose_name='CST IBS/CBS')
    c_class_trib = models.CharField(max_length=6, blank=True, default='000001', verbose_name='cClassTrib')

    valor_padrao = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='Valor Padrão (R$)')
    ativo = models.BooleanField(default=True, verbose_name='Ativo')

    class Meta:
        db_table = 'fiscal_servicos'
        verbose_name = 'Serviço Fiscal (NFS-e)'
        verbose_name_plural = 'Serviços Fiscais (NFS-e)'
        ordering = ['codigo', 'descricao']

    def __str__(self):
        return f'{self.c_trib_nac} - {self.descricao[:60]}'


class NFSe(models.Model):
    """
    Nota Fiscal de Serviços Eletrônica (Padrão Nacional — SEFIN Nacional / ADN).
    """
    STATUS_CHOICES = [
        ('DIGITACAO', 'Em Digitação'),
        ('ENVIADO', 'Enviada à SEFIN Nacional'),
        ('AUTORIZADO', 'Autorizada'),
        ('REJEITADO', 'Rejeitada'),
        ('CANCELADO', 'Cancelada'),
    ]

    AMBIENTE_CHOICES = [
        ('H', 'Produção Restrita (Homologação)'),
        ('P', 'Produção'),
    ]

    empresa = models.ForeignKey(
        'cadastros.Empresa', on_delete=models.PROTECT,
        related_name='nfses', verbose_name='Empresa Prestadora'
    )
    ordem_servico = models.ForeignKey(
        'servicos.OrdemServico', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='nfses', verbose_name='Ordem de Serviço Origem'
    )
    tomador = models.ForeignKey(
        'cadastros.Pessoa', on_delete=models.PROTECT,
        related_name='nfses_tomadas', verbose_name='Tomador (Cliente)'
    )
    servico_fiscal = models.ForeignKey(
        ServicoFiscal, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='nfses', verbose_name='Serviço Fiscal'
    )

    ambiente = models.CharField(max_length=1, choices=AMBIENTE_CHOICES, default='H', verbose_name='Ambiente')
    serie_dps = models.CharField(max_length=5, default='1', verbose_name='Série DPS')
    numero_dps = models.IntegerField(verbose_name='Número DPS')
    id_dps = models.CharField(max_length=60, unique=True, verbose_name='ID DPS')

    chave_acesso = models.CharField(max_length=60, blank=True, default='', db_index=True, verbose_name='Chave de Acesso NFS-e')
    numero_nfse = models.CharField(max_length=30, blank=True, default='', verbose_name='Número NFS-e')
    codigo_verificacao = models.CharField(max_length=60, blank=True, default='', verbose_name='Código de Verificação')

    data_competencia = models.DateField(verbose_name='Data de Competência')
    data_emissao = models.DateTimeField(auto_now_add=True, verbose_name='Data de Emissão')
    data_autorizacao = models.DateTimeField(null=True, blank=True, verbose_name='Data de Autorização')
    data_cancelamento = models.DateTimeField(null=True, blank=True, verbose_name='Data de Cancelamento')
    justificativa_cancelamento = models.TextField(blank=True, default='', verbose_name='Justificativa Cancelamento')

    # Local e classificação do serviço
    codigo_municipio_prestacao = models.CharField(max_length=7, default='4101101', verbose_name='IBGE Município Prestação')
    c_trib_nac = models.CharField(max_length=6, default='140101', verbose_name='cTribNac (LC 116)')
    c_trib_mun = models.CharField(max_length=20, blank=True, default='', verbose_name='cTribMun')
    c_nbs = models.CharField(max_length=9, blank=True, default='', verbose_name='cNBS')
    discriminacao = models.TextField(verbose_name='Discriminação do Serviço')

    optante_simples_nacional = models.BooleanField(default=True, verbose_name='Optante Simples Nacional')
    regime_especial = models.CharField(max_length=2, default='0', verbose_name='Regime Especial Tributação')

    # Valores e Tributos
    valor_servicos = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='Valor dos Serviços')
    valor_deducoes = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='Deduções')
    valor_desconto = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='Desconto Incondicionado')
    base_calculo = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='Base de Cálculo ISS')
    aliquota_iss = models.DecimalField(max_digits=5, decimal_places=2, default=0, verbose_name='Alíquota ISS (%)')
    valor_iss = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='Valor ISS')
    iss_retido = models.BooleanField(default=False, verbose_name='ISS Retido na Fonte')

    valor_inss = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='INSS Retido')
    valor_ir = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='IRRF Retido')
    valor_csll = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='CSLL Retida')
    valor_pis = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='PIS Retido')
    valor_cofins = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='COFINS Retido')
    valor_liquido = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='Valor Líquido NFS-e')

    # Reforma Tributária (IBS / CBS)
    cst_ibs_cbs = models.CharField(max_length=3, blank=True, default='', verbose_name='CST IBS/CBS')
    c_class_trib = models.CharField(max_length=6, blank=True, default='', verbose_name='cClassTrib')
    base_calculo_ibs_cbs = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='BC IBS/CBS')
    aliquota_ibs_uf = models.DecimalField(max_digits=7, decimal_places=4, default=0, verbose_name='pIBSUF (%)')
    aliquota_ibs_mun = models.DecimalField(max_digits=7, decimal_places=4, default=0, verbose_name='pIBSMun (%)')
    aliquota_cbs = models.DecimalField(max_digits=7, decimal_places=4, default=0, verbose_name='pCBS (%)')
    valor_ibs = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='Valor IBS')
    valor_cbs = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='Valor CBS')

    # Retorno SEFIN Nacional & XMLs
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='DIGITACAO', verbose_name='Status')
    codigo_erro = models.CharField(max_length=30, blank=True, default='', verbose_name='Código Erro')
    mensagem_retorno = models.TextField(blank=True, default='', verbose_name='Mensagem Retorno')
    xml_dps_enviado = models.TextField(blank=True, default='', verbose_name='XML DPS Assinado')
    xml_nfse_autorizada = models.TextField(blank=True, default='', verbose_name='XML NFS-e Autorizada')
    xml_retorno = models.TextField(blank=True, default='', verbose_name='Retorno API SEFIN Nacional')

    class Meta:
        db_table = 'fiscal_nfse'
        verbose_name = 'NFS-e (Serviços)'
        verbose_name_plural = 'NFS-e (Serviços)'
        ordering = ['-data_emissao']
        unique_together = [['empresa', 'serie_dps', 'numero_dps']]

    def __str__(self):
        num = self.numero_nfse or f'DPS {self.numero_dps}'
        return f'NFS-e {num} - {self.tomador.nome}'

    @property
    def is_autorizada(self):
        return self.status == 'AUTORIZADO'

    @property
    def xml_oficial(self):
        return self.xml_nfse_autorizada or self.xml_dps_enviado or ''


class ControleDistribuicaoDFe(models.Model):
    """Armazena o último NSU sincronizado na SEFAZ Ambiente Nacional (DistribuicaoDFe)."""
    empresa = models.OneToOneField(
        'cadastros.Empresa', on_delete=models.CASCADE,
        related_name='controle_dfe', verbose_name='Empresa'
    )
    ultimo_nsu = models.CharField(max_length=15, default='000000000000000', verbose_name='Último NSU')
    max_nsu = models.CharField(max_length=15, default='000000000000000', verbose_name='Max NSU')
    ultima_consulta = models.DateTimeField(null=True, blank=True, verbose_name='Última Consulta')
    ultimo_cstat = models.CharField(max_length=10, blank=True, default='', verbose_name='Último cStat')
    ultimo_motivo = models.CharField(max_length=255, blank=True, default='', verbose_name='Último Motivo')

    class Meta:
        db_table = 'fiscal_controle_dfe'
        verbose_name = 'Controle Distribuição DF-e'

    def __str__(self):
        return f'{self.empresa} (NSU {self.ultimo_nsu})'


class NFeDestinada(models.Model):
    """NF-e emitida contra o CNPJ da empresa e capturada via SEFAZ DistribuicaoDFe."""
    MANIFESTACAO_CHOICES = [
        ('SEM_MANIFESTACAO', 'Sem Manifestação'),
        ('CIENCIA', 'Ciência da Operação (210210)'),
        ('CONFIRMACAO', 'Confirmação da Operação (210200)'),
        ('DESCONHECIMENTO', 'Desconhecimento da Operação (210220)'),
        ('NAO_REALIZADA', 'Operação Não Realizada (210240)'),
    ]

    SITUACAO_NFE_CHOICES = [
        ('1', 'Autorizada'),
        ('2', 'Denegada'),
        ('3', 'Cancelada'),
    ]

    empresa = models.ForeignKey(
        'cadastros.Empresa', on_delete=models.CASCADE,
        related_name='nfes_destinadas', verbose_name='Empresa'
    )
    chave_acesso = models.CharField(max_length=44, db_index=True, verbose_name='Chave de Acesso')
    nsu = models.CharField(max_length=15, blank=True, default='', verbose_name='NSU')
    schema = models.CharField(max_length=40, blank=True, default='', verbose_name='Schema DF-e')

    cnpj_emitente = models.CharField(max_length=14, blank=True, default='', verbose_name='CNPJ Emitente')
    nome_emitente = models.CharField(max_length=200, blank=True, default='', verbose_name='Emitente')
    ie_emitente = models.CharField(max_length=20, blank=True, default='', verbose_name='IE Emitente')
    numero_nf = models.CharField(max_length=15, blank=True, default='', verbose_name='Número NF')
    serie = models.CharField(max_length=5, blank=True, default='', verbose_name='Série')
    data_emissao = models.DateTimeField(null=True, blank=True, verbose_name='Data Emissão')
    valor_total = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='Valor Total')
    situacao_nfe = models.CharField(
        max_length=2, choices=SITUACAO_NFE_CHOICES, default='1', verbose_name='Situação NF-e'
    )

    manifestacao = models.CharField(
        max_length=20, choices=MANIFESTACAO_CHOICES, default='SEM_MANIFESTACAO',
        verbose_name='Manifestação'
    )
    data_manifestacao = models.DateTimeField(null=True, blank=True, verbose_name='Data Manifestação')
    protocolo_manifestacao = models.CharField(max_length=30, blank=True, default='', verbose_name='Protocolo')

    xml_completo = models.TextField(blank=True, default='', verbose_name='XML Completo (procNFe)')
    importada = models.BooleanField(default=False, verbose_name='Importada para Compra')
    criado_em = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'fiscal_nfe_destinada'
        verbose_name = 'NF-e Destinada'
        verbose_name_plural = 'NF-e Destinadas'
        ordering = ['-data_emissao', '-criado_em']
        unique_together = [['empresa', 'chave_acesso']]

    def __str__(self):
        return f'NF-e {self.numero_nf or self.chave_acesso[:12]} - {self.nome_emitente}'

    @property
    def tem_xml_completo(self):
        return bool((self.xml_completo or '').strip())
