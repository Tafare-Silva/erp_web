"""
DANFSe v2.0 — Documento Auxiliar da NFS-e (Padrão Nacional).
Baixa o PDF oficial da API Nacional quando disponível ou gera PDF A4 local
fiel ao leiaute oficial DANFSe v2.0 com QR Code de verificação.
"""

import io
from decimal import Decimal

import qrcode
from django.utils import timezone
from reportlab.lib.colors import HexColor, black
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import Image, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from apps.cadastros.models import EnderecoPessoa
from .client import NFSeNationalClient
from .endpoints import get_nfse_endpoints

BORDA = HexColor('#374151')
BORDA_SUAVE = HexColor('#9ca3af')
CINZA_FUNDO = HexColor('#f9fafb')
VERDE_NFSE = HexColor('#15803d')
AZUL_NFSE = HexColor('#0369a1')
VERMELHO_HOM = HexColor('#b91c1c')


def _digits(v) -> str:
    return ''.join(filter(str.isdigit, str(v or '')))


def _fmt_doc(v) -> str:
    d = _digits(v)
    if len(d) == 14:
        return f'{d[:2]}.{d[2:5]}.{d[5:8]}/{d[8:12]}-{d[12:]}'
    if len(d) == 11:
        return f'{d[:3]}.{d[3:6]}.{d[6:9]}-{d[9:]}'
    return v or '-'


def _fmt_cep(v) -> str:
    d = _digits(v)
    if len(d) == 8:
        return f'{d[:2]}.{d[2:5]}-{d[5:]}'
    return v or '-'


def _fmt_ibge(v) -> str:
    d = _digits(v)
    if len(d) == 7:
        return f'{d[:2]}.{d[2:]}'
    return v or '-'


def _fmt_ctrib(v) -> str:
    d = _digits(v)
    if len(d) == 6:
        return f'{d[:2]}.{d[2:4]}.{d[4:]}'
    return v or '-'


def _fmt_nbs(v) -> str:
    d = _digits(v)
    if len(d) == 9:
        return f'{d[0]}.{d[1:5]}.{d[5:7]}.{d[7:]}'
    return v or '-'


def _brl(v) -> str:
    d = Decimal(str(v or 0))
    return f'R$ {d:,.2f}'.replace(',', 'X').replace('.', ',').replace('X', '.')


def _pct(v) -> str:
    d = Decimal(str(v or 0))
    return f'{d:.2f}%'.replace('.', ',')


def _st(size=7.5, bold=False, align=0, color=black, leading=None):
    return ParagraphStyle(
        'danfse_v2',
        fontName='Helvetica-Bold' if bold else 'Helvetica',
        fontSize=size,
        leading=leading or (size * 1.25),
        alignment=align,
        textColor=color,
    )


def _campo(label: str, valor: str, size_val: float = 7.5, bold_val: bool = False) -> Paragraph:
    val = valor if (valor is not None and str(valor).strip() != '') else '-'
    return Paragraph(
        f'<font size="6" color="#4b5563">{label}</font><br/>'
        f'<b>{val}</b>' if bold_val else f'<font size="6" color="#4b5563">{label}</font><br/>{val}',
        _st(size_val, bold=False),
    )


def _qr_image(url: str, size_mm: float = 22.0) -> Image:
    qr = qrcode.QRCode(version=None, error_correction=qrcode.constants.ERROR_CORRECT_M, box_size=4, border=1)
    qr.add_data(url)
    qr.make(fit=True)
    img = qr.make_image(fill_color='black', back_color='white')
    buf = io.BytesIO()
    img.save(buf, format='PNG')
    buf.seek(0)
    return Image(buf, width=size_mm * mm, height=size_mm * mm)


def _obter_endereco(pessoa):
    if not pessoa:
        return None
    try:
        return pessoa.endereco_principal_rel.endereco
    except (EnderecoPessoa.DoesNotExist, AttributeError):
        return pessoa.enderecos.select_related('cidade__estado').first()


def _formatar_endereco(ender) -> str:
    if not ender:
        return '-'
    partes = [ender.logradouro or '']
    if ender.numero:
        partes.append(ender.numero)
    if ender.complemento:
        partes.append(ender.complemento)
    if ender.bairro:
        partes.append(ender.bairro)
    return ', '.join(p for p in partes if p) or '-'


def gerar_danfse_local_pdf(nfse) -> bytes:
    """Gera DANFSe v2.0 em PDF A4 fiel ao leiaute oficial do Padrão Nacional."""
    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=A4,
        leftMargin=9 * mm,
        rightMargin=9 * mm,
        topMargin=8 * mm,
        bottomMargin=8 * mm,
    )
    larg = A4[0] - 18 * mm

    empresa = nfse.empresa
    prest = empresa.pessoa
    tomador = nfse.tomador
    end_prest = _obter_endereco(prest)
    end_toma = _obter_endereco(tomador)

    mun_prest_nome = (
        f'{empresa.cidade_sede.nome} / {empresa.cidade_sede.estado.uf}'
        if empresa.cidade_sede_id and empresa.cidade_sede.estado_id
        else (f'{getattr(empresa, "cidade", "") or ""} / {empresa.uf_web_service_nfe or "PR"}'.strip(' /') or '-')
    )
    mun_toma_nome = (
        f'{end_toma.cidade.nome} / {end_toma.cidade.estado.uf}'
        if end_toma and end_toma.cidade_id and end_toma.cidade.estado_id
        else '-'
    )
    cep_prest = _fmt_cep(end_prest.cep if end_prest else getattr(empresa, 'cep', ''))
    cep_toma = _fmt_cep(end_toma.cep if end_toma else '')
    ibge_prest = _fmt_ibge(empresa.cidade_sede.codigo_ibge if empresa.cidade_sede_id else nfse.codigo_municipio_prestacao)
    ibge_toma = _fmt_ibge(end_toma.cidade.codigo_ibge if end_toma and end_toma.cidade_id else '')

    urls = get_nfse_endpoints(nfse.ambiente)
    consulta_url = f"{urls['portal_consulta']}/?chave={nfse.chave_acesso}" if nfse.chave_acesso else urls['portal_consulta']

    dt_emi = timezone.localtime(nfse.data_emissao or timezone.now())
    dt_aut = timezone.localtime(nfse.data_autorizacao) if nfse.data_autorizacao else dt_emi

    story = []

    # ── 1. Cabeçalho DANFSe v2.0 ────────────────────────────────────────────────
    logo_txt = Paragraph(
        '<font size="16" color="#15803d"><b>NFS</b></font><font size="16" color="#0369a1"><b>e</b></font> '
        '<font size="7" color="#374151">Nota Fiscal de<br/>Serviço eletrônica</font>',
        _st(8),
    )
    titulo_centro = Paragraph(
        '<b>DANFSe v2.0</b><br/><font size="8">Documento Auxiliar da NFS-e</font>',
        _st(10, bold=False, align=1),
    )
    tp_amb_num = '1' if nfse.ambiente == 'P' else '2'
    amb_txt = (
        f'<b>Município:</b> {mun_prest_nome.replace(" / ", " - ")}<br/>'
        f'Ambiente Gerador: 2<br/>'
        f'Tipo de Ambiente: {tp_amb_num}'
        + (' <font color="#b91c1c"><b>(HOMOLOGAÇÃO)</b></font>' if nfse.ambiente == 'H' else '')
    )
    tbl_top = Table(
        [[logo_txt, titulo_centro, Paragraph(amb_txt, _st(7, align=0))]],
        colWidths=[larg * 0.28, larg * 0.42, larg * 0.30],
    )
    tbl_top.setStyle(TableStyle([
        ('BOX', (0, 0), (-1, -1), 0.7, BORDA),
        ('LINEAFTER', (0, 0), (1, 0), 0.4, BORDA_SUAVE),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('PADDING', (0, 0), (-1, -1), 5),
    ]))
    story.append(tbl_top)

    # ── 2. Chave de Acesso + Metadados + QR Code ────────────────────────────────
    col_esq_w = larg * 0.76
    col_qr_w = larg * 0.24

    sub_meta = Table(
        [
            [
                _campo('CHAVE DE ACESSO DA NFS-e', nfse.chave_acesso or '(Aguardando autorização)', 7.5, bold_val=True),
                '',
                '',
            ],
            [
                _campo('NÚMERO DA NFS-e', nfse.numero_nfse or '-', 8, bold_val=True),
                _campo('COMPETÊNCIA DA NFS-e', nfse.data_competencia.strftime('%d/%m/%Y'), 7.5),
                _campo('DATA E HORA DA EMISSÃO DA NFS-e', dt_aut.strftime('%d/%m/%Y %H:%M:%S'), 7.5),
            ],
            [
                _campo('NÚMERO DA DPS', str(nfse.numero_dps), 7.5),
                _campo('SÉRIE DA DPS', str(nfse.serie_dps), 7.5),
                _campo('DATA E HORA DA EMISSÃO DA DPS', dt_emi.strftime('%d/%m/%Y %H:%M:%S'), 7.5),
            ],
            [
                _campo('EMITENTE DA NFS-e', 'Prestador', 7.5),
                _campo('SITUAÇÃO DA NFS-e', nfse.get_status_display(), 7.5),
                _campo('FINALIDADE', 'Regular', 7.5),
            ],
        ],
        colWidths=[col_esq_w * 0.30, col_esq_w * 0.30, col_esq_w * 0.40],
    )
    sub_meta.setStyle(TableStyle([
        ('SPAN', (0, 0), (2, 0)),
        ('PADDING', (0, 0), (-1, -1), 3),
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
    ]))

    qr_cell = [
        _qr_image(consulta_url, 22.0),
        Spacer(1, 1.5 * mm),
        Paragraph(
            'A autenticidade desta NFS-e pode ser verificada pela leitura deste código QR ou pela consulta da chave de acesso no portal nacional da NFS-e',
            _st(5.8, align=0, color=HexColor('#374151')),
        ),
    ]
    tbl_meta = Table([[sub_meta, qr_cell]], colWidths=[col_esq_w, col_qr_w])
    tbl_meta.setStyle(TableStyle([
        ('BOX', (0, 0), (-1, -1), 0.7, BORDA),
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('ALIGN', (1, 0), (1, 0), 'CENTER'),
        ('PADDING', (0, 0), (-1, -1), 3),
    ]))
    story.append(tbl_meta)

    # ── 3. PRESTADOR / FORNECEDOR ───────────────────────────────────────────────
    crt = empresa.crt_nfe or 1
    sn_txt = (
        'Optante - Microempreendedor Individual (MEI)' if crt == 4
        else ('Optante - Microempresa ou Empresa de Pequeno Porte (ME/EPP)' if crt in (1, 2) else 'Não Optante')
    )
    reg_sn_txt = 'Regime de apuração dos tributos pelo SN' if crt in (1, 2) else '-'

    tbl_prest = Table(
        [
            [
                Paragraph('<b>PRESTADOR / FORNECEDOR</b>', _st(7, bold=True)),
                _campo('CNPJ / CPF / NIF', _fmt_doc(prest.cpf_cnpj), 7.5),
                _campo('Indicador Municipal (Inscrição)', prest.ins_municipal or '-', 7.5),
                _campo('Telefone', prest.celular_principal or prest.telefone_fixo or '-', 7.5),
            ],
            [
                _campo('Nome / Nome Empresarial', prest.nome, 7.5, bold_val=True),
                '',
                _campo('Município / Sigla UF', mun_prest_nome, 7.5),
                _campo('Código IBGE / CEP', f'{ibge_prest} / {cep_prest}', 7.5),
            ],
            [
                _campo('Endereço', _formatar_endereco(end_prest) if end_prest else (getattr(empresa, 'endereco', '') or '-'), 7.5),
                '',
                _campo('E-mail', prest.email_nfe or prest.email or '-', 7.5),
                '',
            ],
            [
                _campo('Simples Nacional na Data de Competência', sn_txt, 7),
                '',
                _campo('Regime de Apuração Tributária pelo SN', reg_sn_txt, 7),
                '',
            ],
        ],
        colWidths=[larg * 0.28, larg * 0.22, larg * 0.28, larg * 0.22],
    )
    tbl_prest.setStyle(TableStyle([
        ('BOX', (0, 0), (-1, -1), 0.7, BORDA),
        ('SPAN', (0, 1), (1, 1)),
        ('SPAN', (0, 2), (1, 2)),
        ('SPAN', (2, 2), (3, 2)),
        ('SPAN', (0, 3), (1, 3)),
        ('SPAN', (2, 3), (3, 3)),
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('PADDING', (0, 0), (-1, -1), 3.5),
    ]))
    story.append(tbl_prest)

    # ── 4. TOMADOR / ADQUIRENTE ─────────────────────────────────────────────────
    tbl_toma = Table(
        [
            [
                Paragraph('<b>TOMADOR / ADQUIRENTE</b>', _st(7, bold=True)),
                _campo('CNPJ / CPF / NIF', _fmt_doc(tomador.cpf_cnpj), 7.5),
                _campo('Indicador Municipal (Inscrição)', tomador.ins_municipal or '-', 7.5),
                _campo('Telefone', tomador.celular_principal or tomador.telefone_fixo or '-', 7.5),
            ],
            [
                _campo('Nome / Nome Empresarial', tomador.nome, 7.5, bold_val=True),
                '',
                _campo('Município / Sigla UF', mun_toma_nome, 7.5),
                _campo('Código IBGE / CEP', f'{ibge_toma} / {cep_toma}', 7.5),
            ],
            [
                _campo('Endereço', _formatar_endereco(end_toma), 7.5),
                '',
                _campo('E-mail', tomador.email_nfe or tomador.email or '-', 7.5),
                '',
            ],
        ],
        colWidths=[larg * 0.28, larg * 0.22, larg * 0.28, larg * 0.22],
    )
    tbl_toma.setStyle(TableStyle([
        ('BOX', (0, 0), (-1, -1), 0.7, BORDA),
        ('SPAN', (0, 1), (1, 1)),
        ('SPAN', (0, 2), (1, 2)),
        ('SPAN', (2, 2), (3, 2)),
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('PADDING', (0, 0), (-1, -1), 3.5),
    ]))
    story.append(tbl_toma)

    # Destinatário e Intermediário (como no modelo oficial)
    for aviso in (
        'DESTINATÁRIO DA OPERAÇÃO NÃO IDENTIFICADO NA NFS-e',
        'INTERMEDIÁRIO DA OPERAÇÃO NÃO IDENTIFICADO NA NFS-e',
    ):
        t_av = Table([[Paragraph(aviso, _st(7, align=1))]], colWidths=[larg])
        t_av.setStyle(TableStyle([
            ('BOX', (0, 0), (-1, -1), 0.5, BORDA),
            ('PADDING', (0, 0), (-1, -1), 2.5),
        ]))
        story.append(t_av)

    # ── 5. SERVIÇO PRESTADO ─────────────────────────────────────────────────────
    desc_item_lc = nfse.servico_fiscal.descricao if nfse.servico_fiscal_id else 'Prestação de Serviços'
    disc_html = (nfse.discriminacao or '-').replace('\n', '<br/>')
    tbl_serv = Table(
        [
            [
                Paragraph('<b>SERVIÇO PRESTADO</b>', _st(7, bold=True)),
                _campo('Código de Tributação Nacional/Municipal', f'{_fmt_ctrib(nfse.c_trib_nac)} / {nfse.c_trib_mun or "-"}', 7.5),
                _campo('Código da NBS', _fmt_nbs(nfse.c_nbs) if nfse.c_nbs else '-', 7.5),
                _campo('Local da Prestação / Sigla UF / País', f'{mun_prest_nome} / -', 7.5),
            ],
            [
                Paragraph(desc_item_lc, _st(7.5)),
                '', '', '',
            ],
            [
                _campo('Descrição do Serviço', disc_html, 7.5),
                '', '', '',
            ],
        ],
        colWidths=[larg * 0.24, larg * 0.28, larg * 0.22, larg * 0.26],
    )
    tbl_serv.setStyle(TableStyle([
        ('BOX', (0, 0), (-1, -1), 0.7, BORDA),
        ('SPAN', (0, 1), (3, 1)),
        ('SPAN', (0, 2), (3, 2)),
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('PADDING', (0, 0), (-1, -1), 3.5),
    ]))
    story.append(tbl_serv)

    # ── 6. TRIBUTAÇÃO MUNICIPAL (ISSQN) ─────────────────────────────────────────
    aliq_iss_txt = _pct(nfse.aliquota_iss) if Decimal(str(nfse.aliquota_iss or 0)) > 0 else '-'
    v_iss_txt = _brl(nfse.valor_iss) if Decimal(str(nfse.valor_iss or 0)) > 0 else '-'
    tbl_iss = Table(
        [
            [
                Paragraph('<b>TRIBUTAÇÃO MUNICIPAL (ISSQN)</b>', _st(7, bold=True)),
                _campo('Tipo de Tributação do ISSQN', 'Operação Tributável', 7.5),
                _campo('Município / Sigla UF / País de Incidência do ISSQN', f'{mun_prest_nome} / -', 7.5),
                '',
            ],
            [
                _campo('BC ISSQN', _brl(nfse.base_calculo) if not nfse.optante_simples_nacional else '-', 7.5),
                _campo('Alíquota Aplicada', aliq_iss_txt, 7.5),
                _campo('Retenção do ISSQN', 'Retido pelo Tomador' if nfse.iss_retido else 'Não Retido', 7.5),
                _campo('ISSQN Apurado', v_iss_txt, 7.5),
            ],
        ],
        colWidths=[larg * 0.25, larg * 0.25, larg * 0.25, larg * 0.25],
    )
    tbl_iss.setStyle(TableStyle([
        ('BOX', (0, 0), (-1, -1), 0.7, BORDA),
        ('SPAN', (2, 0), (3, 0)),
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('PADDING', (0, 0), (-1, -1), 3.5),
    ]))
    story.append(tbl_iss)

    # ── 7. TRIBUTAÇÃO FEDERAL (EXCETO CBS) ──────────────────────────────────────
    cs_ret = Decimal(str(nfse.valor_csll or 0)) + Decimal(str(nfse.valor_pis or 0)) + Decimal(str(nfse.valor_cofins or 0))
    tbl_fed = Table(
        [
            [
                Paragraph('<b>TRIBUTAÇÃO FEDERAL (EXCETO CBS)</b>', _st(7, bold=True)),
                _campo('IRRF', _brl(nfse.valor_ir) if Decimal(str(nfse.valor_ir or 0)) > 0 else '-', 7.5),
                _campo('Contribuição Previdenciária - Retida', _brl(nfse.valor_inss) if Decimal(str(nfse.valor_inss or 0)) > 0 else '-', 7.5),
                _campo('Contribuições Sociais - Retidas', _brl(cs_ret) if cs_ret > 0 else '-', 7.5),
            ],
            [
                _campo('PIS - Débito Apuração Própria', _brl(nfse.valor_pis) if Decimal(str(nfse.valor_pis or 0)) > 0 else '-', 7.5),
                _campo('COFINS - Débito Apuração Própria', _brl(nfse.valor_cofins) if Decimal(str(nfse.valor_cofins or 0)) > 0 else '-', 7.5),
                _campo('Descrição Contrib. Sociais - Retidas', '-', 7.5),
                '',
            ],
        ],
        colWidths=[larg * 0.28, larg * 0.22, larg * 0.25, larg * 0.25],
    )
    tbl_fed.setStyle(TableStyle([
        ('BOX', (0, 0), (-1, -1), 0.7, BORDA),
        ('SPAN', (2, 1), (3, 1)),
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('PADDING', (0, 0), (-1, -1), 3.5),
    ]))
    story.append(tbl_fed)

    # ── 8. TRIBUTAÇÃO IBS/CBS ───────────────────────────────────────────────────
    tem_rtc = bool(nfse.cst_ibs_cbs or Decimal(str(nfse.valor_ibs or 0)) > 0 or Decimal(str(nfse.valor_cbs or 0)) > 0)
    cst_cls = f'{nfse.cst_ibs_cbs} / {nfse.c_class_trib}' if tem_rtc else '- / -'
    bc_rtc = _brl(nfse.base_calculo_ibs_cbs) if tem_rtc else '-'
    aliq_ibs_str = f'{_pct(nfse.aliquota_ibs_uf)} / {_pct(nfse.aliquota_ibs_mun)}' if tem_rtc else '- / -'
    v_ibs = Decimal(str(nfse.valor_ibs or 0))
    v_cbs = Decimal(str(nfse.valor_cbs or 0))

    tbl_rtc = Table(
        [
            [
                Paragraph('<b>TRIBUTAÇÃO IBS/CBS</b>', _st(7, bold=True)),
                _campo('CST / cClassTrib', cst_cls, 7.5),
                _campo('Indicador de Operação / Código IBGE Incidência / Município / UF', f'- / {ibge_prest} / {mun_prest_nome}', 7),
                '',
            ],
            [
                _campo('Exclusões e Reduções da Base de Cálculo', _brl(0), 7),
                _campo('Base de Cálculo Após Exclusões e Reduções', bc_rtc, 7),
                _campo('Red. Alíquota IBS / Red. Alíquota CBS', '- / - / -', 7),
                _campo('Alíquota - IBS UF / IBS Mun', aliq_ibs_str, 7),
            ],
            [
                _campo('Alíq. Efetiva Municipal - IBS', _pct(nfse.aliquota_ibs_mun) if tem_rtc else '-', 7),
                _campo('Valor Apurado Municipal - IBS', '-', 7),
                _campo('Alíq. Efetiva Estadual - IBS', _pct(nfse.aliquota_ibs_uf) if tem_rtc else '-', 7),
                _campo('Valor Apurado Estadual - IBS', _brl(v_ibs) if v_ibs > 0 else '-', 7),
            ],
            [
                _campo('Valor Total Apurado - IBS', _brl(v_ibs) if v_ibs > 0 else '-', 7),
                _campo('Alíquota - CBS', _pct(nfse.aliquota_cbs) if tem_rtc else '-', 7),
                _campo('Alíquota Efetiva - CBS', _pct(nfse.aliquota_cbs) if tem_rtc else '-', 7),
                _campo('Valor Total Apurado - CBS', _brl(v_cbs) if v_cbs > 0 else '-', 7),
            ],
        ],
        colWidths=[larg * 0.25, larg * 0.25, larg * 0.25, larg * 0.25],
    )
    tbl_rtc.setStyle(TableStyle([
        ('BOX', (0, 0), (-1, -1), 0.7, BORDA),
        ('SPAN', (2, 0), (3, 0)),
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('PADDING', (0, 0), (-1, -1), 3.5),
    ]))
    story.append(tbl_rtc)

    # ── 9. VALOR TOTAL DA NFS-e ─────────────────────────────────────────────────
    tot_ret = (
        (Decimal(str(nfse.valor_iss or 0)) if nfse.iss_retido else Decimal('0.00'))
        + Decimal(str(nfse.valor_inss or 0))
        + Decimal(str(nfse.valor_ir or 0))
        + Decimal(str(nfse.valor_pis or 0))
        + Decimal(str(nfse.valor_cofins or 0))
        + Decimal(str(nfse.valor_csll or 0))
    )
    tot_rtc = v_ibs + v_cbs
    tbl_tot = Table(
        [
            [
                Paragraph('<b>VALOR TOTAL DA NFS-e</b>', _st(7, bold=True)),
                _campo('VALOR DA OPERAÇÃO / SERVIÇO', _brl(nfse.valor_servicos), 8, bold_val=True),
                _campo('Desconto Incondicionado', _brl(nfse.valor_desconto) if Decimal(str(nfse.valor_desconto or 0)) > 0 else '-', 7.5),
                _campo('Desconto Condicionado', '-', 7.5),
            ],
            [
                _campo('Total das Retenções (ISSQN / Federais)', _brl(tot_ret) if tot_ret > 0 else '-', 7.5),
                _campo('VALOR LÍQUIDO DA NFS-e', _brl(nfse.valor_liquido), 8.5, bold_val=True),
                _campo('Total do IBS/CBS', _brl(tot_rtc), 7.5),
                _campo('VALOR LÍQUIDO DA NFS-e + IBS/CBS', _brl(Decimal(str(nfse.valor_liquido or 0)) + tot_rtc) if tot_rtc > 0 else _brl(0), 7.5),
            ],
        ],
        colWidths=[larg * 0.26, larg * 0.26, larg * 0.24, larg * 0.24],
    )
    tbl_tot.setStyle(TableStyle([
        ('BOX', (0, 0), (-1, -1), 0.7, BORDA),
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('PADDING', (0, 0), (-1, -1), 3.5),
    ]))
    story.append(tbl_tot)

    # ── 10. INFORMAÇÕES COMPLEMENTARES ──────────────────────────────────────────
    inf_comp = (
        f'<b>INFORMAÇÕES COMPLEMENTARES</b><br/>'
        f'Totais aproximados dos Tributos cfe. Lei nº 12.741/2012: '
        f'Federais: {_brl(v_cbs) if v_cbs > 0 else "-"}; '
        f'Estaduais: {_brl(v_ibs) if v_ibs > 0 else "-"}; '
        f'Municipais: {_brl(nfse.valor_iss) if Decimal(str(nfse.valor_iss or 0)) > 0 else "-"};'
    )
    if nfse.ambiente == 'H':
        inf_comp += '<br/><font color="#b91c1c"><b>EMITIDA EM AMBIENTE DE PRODUÇÃO RESTRITA (HOMOLOGAÇÃO) — SEM VALIDADE FISCAL.</b></font>'
    tbl_inf = Table([[Paragraph(inf_comp, _st(7))]], colWidths=[larg])
    tbl_inf.setStyle(TableStyle([
        ('BOX', (0, 0), (-1, -1), 0.7, BORDA),
        ('PADDING', (0, 0), (-1, -1), 4),
    ]))
    story.append(tbl_inf)

    story.append(Spacer(1, 14 * mm))

    # ── 11. Canhoto de Recebimento ──────────────────────────────────────────────
    num_chave = f'{nfse.numero_nfse or nfse.numero_dps} / {nfse.chave_acesso or "-"}'
    tbl_canhoto = Table(
        [[
            _campo('DATA CIENTIFICAÇÃO:', '____/____/________', 7),
            _campo('IDENTIFICAÇÃO E ASSINATURA', '', 7),
            _campo('Nº NFS-e / CHAVE NFS-e', num_chave, 6.8),
        ]],
        colWidths=[larg * 0.24, larg * 0.26, larg * 0.50],
    )
    tbl_canhoto.setStyle(TableStyle([
        ('BOX', (0, 0), (-1, -1), 0.7, BORDA),
        ('INNERGRID', (0, 0), (-1, -1), 0.5, BORDA),
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('PADDING', (0, 0), (-1, -1), 4),
    ]))
    story.append(tbl_canhoto)

    doc.build(story)
    return buf.getvalue()


def obter_danfse_pdf(nfse) -> bytes:
    """
    Obtém o PDF da DANFSE:
    1. Tenta baixar o PDF oficial da API Nacional (ADN) quando já houver chave_acesso.
    2. Caso contrário (ou em indisponibilidade / rascunho), gera o PDF local fiel à DANFSe v2.0.
    """
    if nfse.chave_acesso and nfse.status in ('AUTORIZADO', 'CANCELADO'):
        pdf_oficial = NFSeNationalClient.baixar_danfse_oficial(
            nfse.empresa, nfse.chave_acesso, ambiente=nfse.ambiente
        )
        if pdf_oficial:
            return pdf_oficial
    return gerar_danfse_local_pdf(nfse)
