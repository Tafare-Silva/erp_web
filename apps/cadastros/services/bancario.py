"""
Serviços de Conciliação Bancária:
- Parser OFX (SGML 1.x e XML 2.x de bancos brasileiros)
- Parser CSV flexível (delimitador ; ou ,, datas BR/ISO, valores BR/US)
- Conciliação automática por valor exato e proximidade de data
- Conciliação manual e criação de lançamento bancário direto do extrato
"""

import csv
import hashlib
import io
import re
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation

from django.db import transaction
from django.utils import timezone

from apps.cadastros.models import ExtratoBancarioItem, MovimentacaoBancaria


def _dec(val) -> Decimal:
    s = str(val or '0').strip()
    if not s:
        return Decimal('0.00')
    # Trata formato brasileiro 1.234,56 vs americano 1234.56
    if ',' in s and '.' in s:
        if s.rfind(',') > s.rfind('.'):
            s = s.replace('.', '').replace(',', '.')
        else:
            s = s.replace(',', '')
    elif ',' in s:
        s = s.replace(',', '.')
    s = re.sub(r'[^0-9.\-]', '', s)
    try:
        return Decimal(s).quantize(Decimal('0.01'))
    except (InvalidOperation, ValueError):
        return Decimal('0.00')


def _parse_data_flex(s: str) -> date | None:
    s = (s or '').strip()
    if not s:
        return None
    # OFX: YYYYMMDD ou YYYYMMDDHHMMSS[-3:BRT]
    m_ofx = re.match(r'^(\d{4})(\d{2})(\d{2})', s)
    if m_ofx:
        try:
            return date(int(m_ofx.group(1)), int(m_ofx.group(2)), int(m_ofx.group(3)))
        except ValueError:
            pass
    for fmt in ('%d/%m/%Y', '%Y-%m-%d', '%d-%m-%Y', '%d/%m/%y'):
        try:
            return datetime.strptime(s[:10], fmt).date()
        except ValueError:
            continue
    return None


def parse_extrato_ofx(conteudo_bytes: bytes) -> list[dict]:
    """Extrai lançamentos <STMTTRN> de arquivos OFX 1.x (SGML) e 2.x (XML)."""
    try:
        texto = conteudo_bytes.decode('utf-8')
    except UnicodeDecodeError:
        texto = conteudo_bytes.decode('latin-1', errors='ignore')

    blocos = re.findall(r'<STMTTRN>(.*?)</STMTTRN>', texto, flags=re.IGNORECASE | re.DOTALL)
    if not blocos:
        # Alguns bancos não fecham </STMTTRN> em OFX SGML puro
        partes = re.split(r'<STMTTRN>', texto, flags=re.IGNORECASE)[1:]
        blocos = [re.split(r'</BANKTRANLIST>|</STMTTRN>', p, flags=re.IGNORECASE)[0] for p in partes]

    itens = []
    for idx, bloco in enumerate(blocos, 1):
        def _tag(nome):
            m = re.search(rf'<{nome}>([^<\r\n]+)', bloco, flags=re.IGNORECASE)
            return m.group(1).strip() if m else ''

        dt = _parse_data_flex(_tag('DTPOSTED') or _tag('DTUSER'))
        val = _dec(_tag('TRNAMT'))
        if not dt or val == 0:
            continue

        trntype = _tag('TRNTYPE').upper()
        if val < 0 or trntype in ('DEBIT', 'PAYMENT', 'FEE', 'SRVCHG', 'ATM', 'POS', 'CHECK'):
            tipo = 'D'
        else:
            tipo = 'C'
        valor_abs = abs(val)

        memo = _tag('MEMO') or _tag('NAME') or trntype or 'Lançamento bancário'
        fitid = _tag('FITID')
        if not fitid:
            raw_key = f'OFX|{dt.isoformat()}|{tipo}|{valor_abs:.2f}|{memo}|{idx}'
            fitid = hashlib.sha1(raw_key.encode('utf-8')).hexdigest()[:32]

        itens.append({
            'fitid': fitid[:120],
            'data_lancamento': dt,
            'tipo': tipo,
            'valor': valor_abs,
            'descricao': memo[:255],
        })
    return itens


def parse_extrato_csv(conteudo_bytes: bytes) -> list[dict]:
    """Extrai lançamentos de extratos bancários CSV (padrões BB, Inter, Itaú, Bradesco, Sicoob, etc.)."""
    try:
        texto = conteudo_bytes.decode('utf-8-sig')
    except UnicodeDecodeError:
        texto = conteudo_bytes.decode('latin-1', errors='ignore')

    linhas = [ln for ln in texto.splitlines() if ln.strip()]
    if not linhas:
        return []

    delim = ';' if linhas[0].count(';') >= linhas[0].count(',') else ','
    reader = csv.reader(io.StringIO('\n'.join(linhas)), delimiter=delim)
    rows = list(reader)
    if not rows:
        return []

    # Detecta índices de colunas pelo cabeçalho ou por posição padrão (Data, Descrição, Valor)
    header = [c.strip().lower() for c in rows[0]]
    tem_header = any(k in ' '.join(header) for k in ('data', 'valor', 'descri', 'hist', 'lanç', 'lanc'))
    start_idx = 1 if tem_header else 0

    col_data = next((i for i, h in enumerate(header) if 'data' in h), 0)
    col_desc = next((i for i, h in enumerate(header) if any(k in h for k in ('descri', 'hist', 'lanç', 'lanc', 'memo'))), 1)
    col_val = next((i for i, h in enumerate(header) if 'valor' in h), 2)
    col_tipo = next((i for i, h in enumerate(header) if 'tipo' in h or 'd/c' in h or 'dc' == h), None)

    itens = []
    for idx, row in enumerate(rows[start_idx:], 1):
        if len(row) <= max(col_data, col_val):
            continue
        dt = _parse_data_flex(row[col_data])
        val = _dec(row[col_val])
        if not dt or val == 0:
            continue

        desc = (row[col_desc].strip() if col_desc < len(row) else '') or 'Lançamento CSV'
        if col_tipo is not None and col_tipo < len(row):
            t_raw = row[col_tipo].strip().upper()
            tipo = 'D' if t_raw.startswith('D') or val < 0 else 'C'
        else:
            tipo = 'D' if val < 0 else 'C'

        valor_abs = abs(val)
        raw_key = f'CSV|{dt.isoformat()}|{tipo}|{valor_abs:.2f}|{desc}|{idx}'
        fitid = hashlib.sha1(raw_key.encode('utf-8')).hexdigest()[:32]

        itens.append({
            'fitid': fitid,
            'data_lancamento': dt,
            'tipo': tipo,
            'valor': valor_abs,
            'descricao': desc[:255],
        })
    return itens


@transaction.atomic
def importar_extrato_arquivo(conta_bancaria, nome_arquivo: str, conteudo_bytes: bytes) -> dict:
    """Importa arquivo OFX ou CSV para ExtratoBancarioItem evitando duplicidades por FITID."""
    ext = (nome_arquivo or '').lower()
    if ext.endswith('.ofx') or b'<OFX>' in conteudo_bytes[:1000].upper() or b'<STMTTRN>' in conteudo_bytes.upper():
        parsed = parse_extrato_ofx(conteudo_bytes)
    else:
        parsed = parse_extrato_csv(conteudo_bytes)

    importados = 0
    duplicados = 0
    for item in parsed:
        _, created = ExtratoBancarioItem.objects.get_or_create(
            conta_bancaria=conta_bancaria,
            fitid=item['fitid'],
            defaults={
                'data_lancamento': item['data_lancamento'],
                'tipo': item['tipo'],
                'valor': item['valor'],
                'descricao': item['descricao'],
                'status': 'PENDENTE',
            },
        )
        if created:
            importados += 1
        else:
            duplicados += 1

    return {'importados': importados, 'duplicados': duplicados, 'total_lido': len(parsed)}


@transaction.atomic
def executar_conciliacao_automatica(conta_bancaria, tolerancia_dias: int = 3) -> int:
    """
    Concilia automaticamente itens PENDENTES do extrato bancário com MovimentacaoBancaria
    não conciliadas da mesma conta, mesmo tipo (C/D), mesmo valor exato e data dentro de +-tolerancia_dias.
    """
    pendentes = list(
        ExtratoBancarioItem.objects.filter(conta_bancaria=conta_bancaria, status='PENDENTE')
        .order_by('data_lancamento', 'pk_chave')
    )
    conciliados = 0
    agora = timezone.now()

    for ext_item in pendentes:
        d_ini = ext_item.data_lancamento - timedelta(days=tolerancia_dias)
        d_fim = ext_item.data_lancamento + timedelta(days=tolerancia_dias)
        candidatos = list(
            MovimentacaoBancaria.objects.filter(
                conta_bancaria=conta_bancaria,
                conciliado=False,
                tipo=ext_item.tipo,
                valor=ext_item.valor,
                data_movimento__range=(d_ini, d_fim),
            ).order_by('data_movimento')
        )
        if len(candidatos) == 1:
            mov = candidatos[0]
            mov.conciliado = True
            mov.data_conciliacao = agora
            mov.save(update_fields=['conciliado', 'data_conciliacao'])

            ext_item.status = 'CONCILIADO'
            ext_item.movimentacao_bancaria = mov
            ext_item.save(update_fields=['status', 'movimentacao_bancaria'])
            conciliados += 1

    return conciliados


@transaction.atomic
def conciliar_item_extrato(ext_item: ExtratoBancarioItem, movimentacao_id: int | None = None, criar_lancamento: bool = False, usuario=None):
    """Vincula manualmente um item do extrato a uma MovimentacaoBancaria ou cria o lançamento no Livro Banco."""
    agora = timezone.now()
    if criar_lancamento:
        mov = MovimentacaoBancaria.objects.create(
            conta_bancaria=ext_item.conta_bancaria,
            data_movimento=ext_item.data_lancamento,
            tipo=ext_item.tipo,
            valor=ext_item.valor,
            descricao=ext_item.descricao,
            documento=ext_item.fitid[:40],
            conciliado=True,
            data_conciliacao=agora,
            usuario=usuario if (usuario and usuario.is_authenticated) else None,
        )
        ext_item.conta_bancaria.recalcular_saldo()
    elif movimentacao_id:
        mov = MovimentacaoBancaria.objects.get(pk_chave=movimentacao_id, conta_bancaria=ext_item.conta_bancaria)
        mov.conciliado = True
        mov.data_conciliacao = agora
        mov.save(update_fields=['conciliado', 'data_conciliacao'])
    else:
        raise ValueError('Informe uma movimentação existente ou marque para criar lançamento.')

    ext_item.status = 'CONCILIADO'
    ext_item.movimentacao_bancaria = mov
    ext_item.save(update_fields=['status', 'movimentacao_bancaria'])
    return mov
