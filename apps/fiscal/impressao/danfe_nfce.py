"""
DANFE-NFC-e (Modelo 65) — Cupom térmico 80mm com QR Code oficial.
Compatível com emissão normal e Contingência Off-line (tpEmis=9).
"""

import io
from decimal import Decimal

import qrcode
from lxml import etree
from reportlab.lib.colors import black
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import Image, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from apps.fiscal.xml.qrcode_nfce import gerar_url_qrcode_nfce

LARGURA_BOBINA = 80 * mm
MARGEM = 3 * mm
LARGURA_UTIL = LARGURA_BOBINA - 2 * MARGEM

FORMAS_PAGAMENTO = {
    1: 'Dinheiro', 2: 'Cheque', 3: 'Cartão de Crédito', 4: 'Cartão de Débito',
    5: 'Crédito Loja', 10: 'Vale Alimentação', 11: 'Vale Refeição',
    12: 'Vale Presente', 13: 'Vale Combustível', 15: 'Boleto Bancário',
    16: 'Depósito Bancário', 17: 'PIX', 18: 'Transferência',
    19: 'Fidelidade/Cashback', 20: 'PIX Estático', 90: 'Sem Pagamento', 99: 'Outros',
}


def _fmt_brl(valor) -> str:
    d = Decimal(str(valor or 0))
    s = f'{d:,.2f}'
    return s.replace(',', 'X').replace('.', ',').replace('X', '.')


def _fmt_chave(chave: str) -> str:
    c = ''.join(filter(str.isdigit, chave or ''))
    return ' '.join(c[i:i + 4] for i in range(0, len(c), 4))


def _style(size=7, bold=False, align=0):
    return ParagraphStyle(
        'nfce',
        fontName='Helvetica-Bold' if bold else 'Helvetica',
        fontSize=size,
        leading=size * 1.25,
        alignment=align,
        textColor=black,
        spaceBefore=0,
        spaceAfter=1,
    )


def _extrair_url_qrcode_do_xml(nfe) -> tuple[str, str]:
    xml_src = nfe.xml_oficial
    if xml_src:
        try:
            root = etree.fromstring(xml_src.encode('utf-8'))
            ns = {'ns': 'http://www.portalfiscal.inf.br/nfe'}
            qr = root.findtext('.//ns:infNFeSupl/ns:qrCode', '', ns)
            url = root.findtext('.//ns:infNFeSupl/ns:urlChave', '', ns)
            if qr:
                return qr.strip(), (url or '').strip()
        except Exception:
            pass
    return gerar_url_qrcode_nfce(nfe)


def _gerar_imagem_qrcode(conteudo: str, tamanho_mm: float = 36.0) -> Image:
    qr = qrcode.QRCode(version=None, error_correction=qrcode.constants.ERROR_CORRECT_M, box_size=4, border=1)
    qr.add_data(conteudo)
    qr.make(fit=True)
    img = qr.make_image(fill_color='black', back_color='white')
    buf = io.BytesIO()
    img.save(buf, format='PNG')
    buf.seek(0)
    return Image(buf, width=tamanho_mm * mm, height=tamanho_mm * mm)


def gerar_danfe_nfce_pdf(nfe) -> bytes:
    """Gera o PDF do DANFE-NFC-e (80mm) com altura dinâmica e QR Code."""
    itens = list(nfe.itens.all())
    pagamentos = list(nfe.pagamentos.all())
    altura_estimada = (145 + len(itens) * 7 + len(pagamentos) * 4) * mm

    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=(LARGURA_BOBINA, altura_estimada),
        leftMargin=MARGEM,
        rightMargin=MARGEM,
        topMargin=MARGEM,
        bottomMargin=MARGEM,
    )

    st_center_b = _style(8, bold=True, align=1)
    st_center = _style(6.5, bold=False, align=1)
    st_center_sm = _style(6, bold=False, align=1)
    st_left = _style(6.5, bold=False, align=0)
    st_left_b = _style(6.5, bold=True, align=0)
    st_right = _style(6.5, bold=False, align=2)
    st_right_b = _style(7, bold=True, align=2)

    empresa = nfe.empresa
    emit = empresa.pessoa
    story = []

    # Cabeçalho Emitente
    story.append(Paragraph((empresa.nome_fantasia or emit.nome or 'EMPRESA')[:60], st_center_b))
    story.append(Paragraph(f'CNPJ: {emit.cpf_cnpj or ""}  IE: {emit.rg_ie or ""}', st_center))
    if empresa.endereco:
        story.append(Paragraph(f'{empresa.endereco} - {empresa.cidade}', st_center_sm))
    story.append(Spacer(1, 2 * mm))
    story.append(Paragraph('<b>DANFE NFC-e - Documento Auxiliar da Nota Fiscal de Consumidor Eletrônica</b>', st_center))

    if empresa.ambiente_destino == 'H':
        story.append(Spacer(1, 1.5 * mm))
        story.append(Paragraph('<b>EMITIDA EM AMBIENTE DE HOMOLOGAÇÃO - SEM VALOR FISCAL</b>', st_center))

    if nfe.em_contingencia or int(nfe.tipo_emissao or 1) == 9:
        story.append(Spacer(1, 1.5 * mm))
        story.append(Paragraph('<b>EMITIDA EM CONTINGÊNCIA</b><br/>Pendente de autorização pela SEFAZ', st_center))

    story.append(Spacer(1, 2 * mm))

    # Tabela de Itens
    dados_itens = [[
        Paragraph('<b>ITEM / DESCRIÇÃO</b>', st_left_b),
        Paragraph('<b>QTD x UN</b>', st_right),
        Paragraph('<b>TOTAL</b>', st_right),
    ]]
    for item in itens:
        dados_itens.append([
            Paragraph(f'{item.numero_item:03d} {item.nome[:34]}', st_left),
            Paragraph(f'{Decimal(str(item.quantidade)):.2f}x{_fmt_brl(item.valor_unitario)}', st_right),
            Paragraph(_fmt_brl(item.valor_total), st_right),
        ])

    tbl = Table(dados_itens, colWidths=[LARGURA_UTIL * 0.50, LARGURA_UTIL * 0.28, LARGURA_UTIL * 0.22])
    tbl.setStyle(TableStyle([
        ('LINEABOVE', (0, 0), (-1, 0), 0.5, black),
        ('LINEBELOW', (0, 0), (-1, 0), 0.5, black),
        ('LINEBELOW', (0, -1), (-1, -1), 0.5, black),
        ('LEFTPADDING', (0, 0), (-1, -1), 1),
        ('RIGHTPADDING', (0, 0), (-1, -1), 1),
        ('TOPPADDING', (0, 0), (-1, -1), 1.5),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 1.5),
    ]))
    story.append(tbl)
    story.append(Spacer(1, 1.5 * mm))

    # Totais
    linhas_tot = [
        ('Qtd. total de itens', str(len(itens))),
        ('Valor total dos produtos', f'R$ {_fmt_brl(nfe.valor_total_produtos)}'),
    ]
    if Decimal(str(nfe.valor_desconto or 0)) > 0:
        linhas_tot.append(('Descontos', f'- R$ {_fmt_brl(nfe.valor_desconto)}'))
    linhas_tot.append(('<b>VALOR A PAGAR</b>', f'<b>R$ {_fmt_brl(nfe.valor_total)}</b>'))

    for pg in pagamentos:
        desc_pg = FORMAS_PAGAMENTO.get(int(pg.forma_pagamento or 1), f'Forma {pg.forma_pagamento}')
        linhas_tot.append((desc_pg, f'R$ {_fmt_brl(pg.valor)}'))
    if Decimal(str(nfe.valor_troco or 0)) > 0:
        linhas_tot.append(('Troco', f'R$ {_fmt_brl(nfe.valor_troco)}'))

    tbl_tot = Table(
        [[Paragraph(k, st_left), Paragraph(v, st_right_b if '<b>' in k else st_right)] for k, v in linhas_tot],
        colWidths=[LARGURA_UTIL * 0.62, LARGURA_UTIL * 0.38],
    )
    tbl_tot.setStyle(TableStyle([
        ('LEFTPADDING', (0, 0), (-1, -1), 1),
        ('RIGHTPADDING', (0, 0), (-1, -1), 1),
        ('TOPPADDING', (0, 0), (-1, -1), 1),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 1),
    ]))
    story.append(tbl_tot)

    # Tributos Reforma Tributária (IBS / CBS / IS) quando presentes
    if any(Decimal(str(v or 0)) > 0 for v in (nfe.valor_ibs, nfe.valor_cbs, nfe.valor_is)):
        story.append(Spacer(1, 1.5 * mm))
        story.append(Paragraph(
            f'Tributos RTC (LC 214/2025): IBS R$ {_fmt_brl(nfe.valor_ibs)} | '
            f'CBS R$ {_fmt_brl(nfe.valor_cbs)}'
            + (f' | IS R$ {_fmt_brl(nfe.valor_is)}' if Decimal(str(nfe.valor_is or 0)) > 0 else ''),
            st_center_sm,
        ))

    # Consulta e Chave de Acesso
    url_qr, url_chave = _extrair_url_qrcode_do_xml(nfe)
    story.append(Spacer(1, 2 * mm))
    story.append(Paragraph(f'Consulte pela Chave de Acesso em:<br/>{url_chave}', st_center_sm))
    story.append(Paragraph(f'<b>{_fmt_chave(nfe.chave_acesso)}</b>', st_center_sm))
    story.append(Spacer(1, 1.5 * mm))

    # Consumidor
    if nfe.destinatario_id:
        story.append(Paragraph(
            f'CONSUMIDOR: {nfe.destinatario.cpf_cnpj or ""} - {nfe.destinatario.nome[:35]}',
            st_center_sm,
        ))
    else:
        story.append(Paragraph('CONSUMIDOR NÃO IDENTIFICADO', st_center_sm))

    # Série / Número / Protocolo
    dt_emi = nfe.data_emissao.strftime('%d/%m/%Y %H:%M:%S') if nfe.data_emissao else ''
    story.append(Paragraph(
        f'NFC-e nº {nfe.numero} Série {nfe.serie:03d} — {dt_emi}',
        st_center_sm,
    ))
    if nfe.protocolo:
        dt_aut = nfe.data_autorizacao.strftime('%d/%m/%Y %H:%M:%S') if nfe.data_autorizacao else ''
        story.append(Paragraph(f'Protocolo de Autorização: {nfe.protocolo} {dt_aut}', st_center_sm))

    # QR Code
    story.append(Spacer(1, 2 * mm))
    qr_img = _gerar_imagem_qrcode(url_qr, tamanho_mm=34.0)
    qr_tbl = Table([[qr_img]], colWidths=[LARGURA_UTIL])
    qr_tbl.setStyle(TableStyle([('ALIGN', (0, 0), (-1, -1), 'CENTER')]))
    story.append(qr_tbl)

    doc.build(story)
    return buf.getvalue()
