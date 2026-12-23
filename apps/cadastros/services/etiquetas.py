"""
Gerador vetorial de Etiquetas de Produto e Gôndola em PDF (ReportLab + Code128).
Suporta bobinas térmicas (Argox, Elgin, Zebra — 1, 2 ou 3 colunas) e folhas A4 (Pimaco),
com todas as medidas configuráveis em milímetros pelo usuário.
"""

from decimal import Decimal
from io import BytesIO

from reportlab.graphics.barcode import code128
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas

from apps.cadastros.models import ModeloEtiqueta


MODELOS_PADRAO = [
    {
        'nome': 'Térmica 3 Colunas (33x22mm — Argox/Elgin/Zebra)',
        'tipo': 'PRODUTO',
        'padrao': True,
        'largura_pagina_mm': Decimal('106.00'),
        'altura_pagina_mm': Decimal('25.00'),
        'colunas': 3,
        'linhas_por_pagina': 1,
        'largura_etiqueta_mm': Decimal('33.00'),
        'altura_etiqueta_mm': Decimal('22.00'),
        'margem_esquerda_mm': Decimal('1.50'),
        'margem_topo_mm': Decimal('1.50'),
        'espaco_horizontal_mm': Decimal('2.00'),
        'espaco_vertical_mm': Decimal('3.00'),
        'exibir_preco': True,
        'exibir_codigo_barras': True,
        'exibir_grade': True,
        'exibir_nome_empresa': False,
    },
    {
        'nome': 'Térmica 2 Colunas (50x30mm)',
        'tipo': 'PRODUTO',
        'padrao': False,
        'largura_pagina_mm': Decimal('106.00'),
        'altura_pagina_mm': Decimal('33.00'),
        'colunas': 2,
        'linhas_por_pagina': 1,
        'largura_etiqueta_mm': Decimal('50.00'),
        'altura_etiqueta_mm': Decimal('30.00'),
        'margem_esquerda_mm': Decimal('2.00'),
        'margem_topo_mm': Decimal('1.50'),
        'espaco_horizontal_mm': Decimal('2.00'),
        'espaco_vertical_mm': Decimal('3.00'),
        'exibir_preco': True,
        'exibir_codigo_barras': True,
        'exibir_grade': True,
        'exibir_nome_empresa': False,
    },
    {
        'nome': 'Gôndola Térmica (100x30mm — 1 Coluna)',
        'tipo': 'GONDOLA',
        'padrao': True,
        'largura_pagina_mm': Decimal('104.00'),
        'altura_pagina_mm': Decimal('33.00'),
        'colunas': 1,
        'linhas_por_pagina': 1,
        'largura_etiqueta_mm': Decimal('100.00'),
        'altura_etiqueta_mm': Decimal('30.00'),
        'margem_esquerda_mm': Decimal('2.00'),
        'margem_topo_mm': Decimal('1.50'),
        'espaco_horizontal_mm': Decimal('0.00'),
        'espaco_vertical_mm': Decimal('3.00'),
        'exibir_preco': True,
        'exibir_codigo_barras': True,
        'exibir_grade': True,
        'exibir_nome_empresa': False,
    },
    {
        'nome': 'Folha A4 Pimaco (3x10 — 63,5x25,4mm)',
        'tipo': 'PRODUTO',
        'padrao': False,
        'largura_pagina_mm': Decimal('210.00'),
        'altura_pagina_mm': Decimal('297.00'),
        'colunas': 3,
        'linhas_por_pagina': 10,
        'largura_etiqueta_mm': Decimal('63.50'),
        'altura_etiqueta_mm': Decimal('25.40'),
        'margem_esquerda_mm': Decimal('7.00'),
        'margem_topo_mm': Decimal('13.00'),
        'espaco_horizontal_mm': Decimal('2.50'),
        'espaco_vertical_mm': Decimal('0.00'),
        'exibir_preco': True,
        'exibir_codigo_barras': True,
        'exibir_grade': True,
        'exibir_nome_empresa': False,
    },
]


def garantir_modelos_padrao():
    """Garante os 4 modelos padrão de etiqueta caso ainda não existam."""
    if ModeloEtiqueta.objects.exists():
        return
    for cfg in MODELOS_PADRAO:
        ModeloEtiqueta.objects.get_or_create(nome=cfg['nome'], defaults=cfg)


def _truncar_texto(c, texto: str, font_name: str, font_size: float, max_width: float) -> str:
    txt = (texto or '').strip()
    if not txt:
        return ''
    if c.stringWidth(txt, font_name, font_size) <= max_width:
        return txt
    while len(txt) > 3 and c.stringWidth(txt + '...', font_name, font_size) > max_width:
        txt = txt[:-1]
    return txt.rstrip() + '...'


def _desenhar_etiqueta_produto(c, x, y, w, h, item, modelo, nome_empresa=''):
    """Desenha 1 etiqueta de produto na posição (x, y) (canto inferior esquerdo em pt)."""
    pad = 1.5 * mm
    inner_w = max(10, w - 2 * pad)
    top = y + h - pad

    # Nome da empresa (opcional, bem pequeno)
    if modelo.exibir_nome_empresa and nome_empresa:
        fs_emp = max(4.0, min(5.2, h * 0.072))
        c.setFont('Helvetica-Bold', fs_emp)
        c.drawString(x + pad, top - fs_emp, _truncar_texto(c, nome_empresa.upper(), 'Helvetica-Bold', fs_emp, inner_w))
        top -= (fs_emp + 1.2)

    # Descrição do produto (fonte compacta para caber mais texto sem cortar)
    fs_desc = max(4.6, min(6.2, h * 0.090))
    c.setFont('Helvetica-Bold', fs_desc)
    desc_raw = (item['nome'] or '').strip()
    if c.stringWidth(desc_raw, 'Helvetica-Bold', fs_desc) <= inner_w:
        c.drawString(x + pad, top - fs_desc, desc_raw)
        top -= (fs_desc + 1.3)
    else:
        # Quebra em até 2 linhas curtas para evitar corte prematuro
        palavras = desc_raw.split()
        linha1 = ''
        idx_p = 0
        while idx_p < len(palavras):
            cand = (linha1 + ' ' + palavras[idx_p]).strip()
            if c.stringWidth(cand, 'Helvetica-Bold', fs_desc) <= inner_w:
                linha1 = cand
                idx_p += 1
            else:
                break
        if not linha1:
            linha1 = _truncar_texto(c, desc_raw, 'Helvetica-Bold', fs_desc, inner_w)
            linha2 = ''
        else:
            resto = ' '.join(palavras[idx_p:])
            linha2 = _truncar_texto(c, resto, 'Helvetica-Bold', fs_desc, inner_w) if resto else ''
        c.drawString(x + pad, top - fs_desc, linha1)
        top -= (fs_desc + 1.0)
        if linha2:
            c.drawString(x + pad, top - fs_desc, linha2)
            top -= (fs_desc + 1.2)

    # Grade (Tamanho e Cor bem pequenos — somente se houver!)
    if modelo.exibir_grade:
        partes = []
        if item.get('tamanho'):
            partes.append(f"Tam: {item['tamanho']}")
        if item.get('cor'):
            partes.append(f"Cor: {item['cor']}")
        if partes:
            fs_grade = max(4.2, min(5.4, h * 0.075))
            c.setFont('Helvetica', fs_grade)
            grade_txt = _truncar_texto(c, ' · '.join(partes), 'Helvetica', fs_grade, inner_w)
            c.drawString(x + pad, top - fs_grade, grade_txt)
            top -= (fs_grade + 1.0)

    # Preço de venda compacto
    if modelo.exibir_preco:
        fs_preco = max(5.8, min(8.5, h * 0.125))
        c.setFont('Helvetica-Bold', fs_preco)
        preco_fmt = f"R$ {Decimal(str(item['preco'])):.2f}".replace('.', ',')
        c.drawRightString(x + w - pad, top - fs_preco, preco_fmt)
        top -= (fs_preco + 1.2)

    # Código de barras Code128 gerado a partir do código do produto
    if modelo.exibir_codigo_barras:
        codigo = str(item['codigo']).strip()
        espaco_disp = max(5 * mm, top - (y + pad + 5.0))
        bar_h = min(espaco_disp, max(4.8 * mm, h * 0.27))
        bar_w = 0.23 * mm
        bc = code128.Code128(codigo, barHeight=bar_h, barWidth=bar_w, quiet=False)
        if bc.width > inner_w:
            bar_w = bar_w * (inner_w / bc.width) * 0.96
            bc = code128.Code128(codigo, barHeight=bar_h, barWidth=bar_w, quiet=False)
        bx = x + (w - bc.width) / 2.0
        by = y + pad + 5.0
        bc.drawOn(c, bx, by)

        c.setFont('Helvetica', 4.8)
        c.drawCentredString(x + w / 2.0, y + pad, codigo)


def _desenhar_etiqueta_gondola(c, x, y, w, h, item, modelo, nome_empresa=''):
    """Desenha 1 etiqueta de Gôndola/Prateleira (preço grande à direita + barras à esquerda)."""
    pad = 2.2 * mm
    inner_w = max(20, w - 2 * pad)
    top = y + h - pad

    # Borda sutil para corte/visualização
    c.setLineWidth(0.3)
    c.setStrokeColorRGB(0.82, 0.84, 0.88)
    c.rect(x + 0.5, y + 0.5, w - 1, h - 1, stroke=1, fill=0)
    c.setStrokeColorRGB(0, 0, 0)

    # Descrição em destaque no topo
    fs_desc = max(7.5, min(11.0, h * 0.13))
    c.setFont('Helvetica-Bold', fs_desc)
    c.drawString(x + pad, top - fs_desc, _truncar_texto(c, item['nome'].upper(), 'Helvetica-Bold', fs_desc, inner_w))
    top -= (fs_desc + 2.0)

    # Grade discreta (se houver)
    if modelo.exibir_grade:
        partes = []
        if item.get('tamanho'):
            partes.append(f"Tam: {item['tamanho']}")
        if item.get('cor'):
            partes.append(f"Cor: {item['cor']}")
        if partes:
            c.setFont('Helvetica', 6.0)
            c.drawString(x + pad, top - 6.0, ' · '.join(partes))
            top -= 7.5

    # Preço BEM grande à direita
    if modelo.exibir_preco:
        preco_fmt = f"R$ {Decimal(str(item['preco'])):.2f}".replace('.', ',')
        fs_preco = max(12.0, min(22.0, h * 0.30))
        c.setFont('Helvetica-Bold', fs_preco)
        c.drawRightString(x + w - pad, y + pad + 3.0, preco_fmt)

    # Código de barras à esquerda (ocupando ~48% da largura)
    if modelo.exibir_codigo_barras:
        codigo = str(item['codigo']).strip()
        max_bc_w = inner_w * 0.46
        bar_h = max(7.0 * mm, min(12.0 * mm, h * 0.34))
        bar_w = 0.28 * mm
        bc = code128.Code128(codigo, barHeight=bar_h, barWidth=bar_w, quiet=False)
        if bc.width > max_bc_w:
            bar_w = bar_w * (max_bc_w / bc.width) * 0.96
            bc = code128.Code128(codigo, barHeight=bar_h, barWidth=bar_w, quiet=False)
        bc.drawOn(c, x + pad, y + pad + 6.5)
        c.setFont('Helvetica', 6.0)
        c.drawString(x + pad, y + pad + 0.5, f'Cód: {codigo}')


def gerar_pdf_etiquetas(modelo: ModeloEtiqueta, itens_lista: list[dict], nome_empresa: str = '') -> bytes:
    """
    Gera PDF pronto para impressão a partir de um ModeloEtiqueta e lista de itens:
    cada item: {'codigo': '123', 'nome': '...', 'preco': Decimal, 'tamanho': '', 'cor': '', 'quantidade': 3}
    """
    fila = []
    for it in itens_lista:
        qtd = max(0, int(it.get('quantidade') or 0))
        for _ in range(qtd):
            fila.append(it)

    buf = BytesIO()
    pw = float(modelo.largura_pagina_mm) * mm
    ph = float(modelo.altura_pagina_mm) * mm
    c = canvas.Canvas(buf, pagesize=(pw, ph))

    cols = max(1, int(modelo.colunas or 1))
    rows = max(1, int(modelo.linhas_por_pagina or 1))
    por_pagina = cols * rows

    ew = float(modelo.largura_etiqueta_mm) * mm
    eh = float(modelo.altura_etiqueta_mm) * mm
    m_esq = float(modelo.margem_esquerda_mm) * mm
    m_top = float(modelo.margem_topo_mm) * mm
    gap_h = float(modelo.espaco_horizontal_mm) * mm
    gap_v = float(modelo.espaco_vertical_mm) * mm

    for idx, item in enumerate(fila):
        pos_na_pagina = idx % por_pagina
        if idx > 0 and pos_na_pagina == 0:
            c.showPage()

        col = pos_na_pagina % cols
        row = pos_na_pagina // cols

        x = m_esq + col * (ew + gap_h)
        y = ph - m_top - eh - row * (eh + gap_v)

        if modelo.tipo == 'GONDOLA':
            _desenhar_etiqueta_gondola(c, x, y, ew, eh, item, modelo, nome_empresa=nome_empresa)
        else:
            _desenhar_etiqueta_produto(c, x, y, ew, eh, item, modelo, nome_empresa=nome_empresa)

    c.save()
    return buf.getvalue()
