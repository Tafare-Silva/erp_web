"""
Comando reutilizável para migrar dados do ERP Delphi (PostgreSQL) para o ERP Web (Django).

Uso:
    python manage.py migrar_delphi --host localhost --port 5433 --dbname estilo_novo --user postgres --password 123 --dry-run
    python manage.py migrar_delphi --host localhost --port 5433 --dbname estilo_novo --user postgres --password 123 --somente-com-estoque --vencimento-desde 2024-01-01
"""

from datetime import date
from decimal import Decimal
import unicodedata

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
import psycopg2

from apps.cadastros.models import (
    CentroCusto,
    Cidade,
    CodigoBarras,
    Divisao,
    EnderecoPessoa,
    ItemMovimentacaoEstoque,
    LocalEstoque,
    Marca,
    MovimentacaoEstoque,
    NCM,
    Pessoa,
    PlanoContas,
    Produto,
    TipoPagamento,
    TituloFinanceiro,
    Unidade,
)


def _norm(txt) -> str:
    if not txt:
        return ''
    s = unicodedata.normalize('NFD', str(txt)).encode('ascii', 'ignore').decode('ascii')
    return ' '.join(s.upper().strip().split())


def _digits(txt) -> str:
    return ''.join(ch for ch in str(txt or '') if ch.isdigit())


def _dec(val, default='0.00') -> Decimal:
    try:
        if val is None or val == '':
            return Decimal(default)
        return Decimal(str(val))
    except Exception:
        return Decimal(default)


class Command(BaseCommand):
    help = 'Migra dados do ERP Delphi (PostgreSQL) para o ERP Web de forma idempotente.'

    def add_arguments(self, parser):
        parser.add_argument('--host', default='localhost')
        parser.add_argument('--port', type=int, default=5433)
        parser.add_argument('--dbname', required=True, help='Nome do banco PostgreSQL do Delphi')
        parser.add_argument('--user', default='postgres')
        parser.add_argument('--password', default='')
        parser.add_argument('--schema', default='', help='Schema da filial (ex: marilia). Se vazio, detecta de cadastros.empresas.')
        parser.add_argument('--somente-com-estoque', action='store_true', help='Migra apenas produtos com saldo > 0')
        parser.add_argument('--somente-movimentados', action='store_true', help='Migra apenas produtos que tiveram movimentação de estoque')
        parser.add_argument('--pular-titulos', action='store_true', help='Não migrar títulos financeiros em aberto')
        parser.add_argument('--atualizar-precos', action='store_true', help='Atualiza preco_venda e custo_referencia dos produtos já migrados')
        parser.add_argument('--vencimento-desde', default='', help='Filtra títulos em aberto com vencimento >= YYYY-MM-DD')
        parser.add_argument('--dry-run', action='store_true', help='Apenas simula e exibe contagens sem gravar')

    def handle(self, *args, **opts):
        try:
            conn = psycopg2.connect(
                host=opts['host'],
                port=opts['port'],
                dbname=opts['dbname'],
                user=opts['user'],
                password=opts['password'],
            )
        except Exception as exc:
            raise CommandError(f'Erro ao conectar no banco Delphi ({opts["dbname"]}): {exc}') from exc

        cur = conn.cursor()
        schema = (opts['schema'] or '').strip().lower()
        if not schema:
            cur.execute('SELECT nome_esquema FROM cadastros.empresas LIMIT 1')
            row = cur.fetchone()
            if not row or not row[0]:
                conn.close()
                raise CommandError('Não foi possível detectar o schema da filial em cadastros.empresas. Informe --schema.')
            schema = str(row[0]).strip().lower()

        self.stdout.write(self.style.NOTICE(f'Conectado a {opts["dbname"]} (schema filial: {schema})'))

        # 1. Diagnóstico rápido / Dry-run
        cur.execute('SELECT COUNT(*) FROM cadastros.pessoas')
        tot_pessoas = cur.fetchone()[0]
        cur.execute('SELECT COUNT(*) FROM cadastros.produtos')
        tot_produtos = cur.fetchone()[0]

        cur.execute(f"""
            SELECT "fk_produtos$produto" AS pid, SUM(quantidade) AS saldo
            FROM "{schema}".itens_movimentacao_estoque
            GROUP BY "fk_produtos$produto"
        """)
        saldos_map = {pid: _dec(saldo) for pid, saldo in cur.fetchall() if pid is not None}

        if opts['somente_com_estoque']:
            prods_alvo = {pid for pid, s in saldos_map.items() if s > 0}
            modo_prod = f'somente com estoque > 0 ({len(prods_alvo)})'
        elif opts['somente_movimentados']:
            prods_alvo = set(saldos_map.keys())
            modo_prod = f'somente movimentados ({len(prods_alvo)})'
        else:
            prods_alvo = None
            modo_prod = f'todos ({tot_produtos})'

        where_venc = ''
        params_tit = []
        if opts['vencimento_desde']:
            where_venc = 'AND t.data_vencimento >= %s'
            params_tit.append(opts['vencimento_desde'])

        cur.execute(f"""
            SELECT COUNT(*)
            FROM "{schema}".titulos t
            LEFT JOIN (SELECT DISTINCT "fk_titulos$chave_titulo" AS tid FROM "{schema}".titulos_baixa) tb
              ON tb.tid = t.pk_chave
            WHERE tb.tid IS NULL {where_venc}
        """, params_tit)
        tot_titulos_abertos = cur.fetchone()[0]

        self.stdout.write(f'  • Pessoas origem: {tot_pessoas}')
        self.stdout.write(f'  • Produtos origem: {modo_prod}')
        self.stdout.write(f'  • Saldos de estoque != 0: {sum(1 for s in saldos_map.values() if s != 0)}')
        self.stdout.write(f'  • Títulos em aberto: {0 if opts["pular_titulos"] else tot_titulos_abertos}')

        if opts['dry_run']:
            self.stdout.write(self.style.SUCCESS('[DRY-RUN] Simulação concluída. Nenhum dado foi gravado.'))
            conn.close()
            return

        # 2. Auxiliares
        self.stdout.write('Migrando cadastros auxiliares...')
        marcas_map = self._migrar_marcas(cur)
        divisoes_map = self._migrar_divisoes(cur)
        unidades_map = self._migrar_unidades(cur)
        locais_map = self._migrar_locais(cur)
        centros_map = self._migrar_centros_custo(cur)
        planos_map = self._migrar_planos_contas(cur)
        tipos_pg_map = self._migrar_tipos_pagamento(cur)

        # 3. Pessoas e Endereços
        self.stdout.write('Migrando pessoas e endereços...')
        pessoas_map = self._migrar_pessoas(cur)
        self._migrar_enderecos(cur, pessoas_map)

        # 4. Produtos, Códigos de Barras e Estoque Inicial
        self.stdout.write('Migrando produtos e códigos de barras...')
        prods_map = self._migrar_produtos(
            cur, schema, prods_alvo, marcas_map, divisoes_map, unidades_map, locais_map, pessoas_map,
            atualizar_precos=opts['atualizar_precos'],
        )
        self._migrar_codigos_barras(cur, prods_map)
        self._migrar_estoque_inicial(opts['dbname'], schema, prods_map, saldos_map, locais_map)

        # 5. Títulos Financeiros em Aberto
        if not opts['pular_titulos']:
            self.stdout.write('Migrando títulos financeiros em aberto...')
            self._migrar_titulos_abertos(
                cur, schema, opts['vencimento_desde'], pessoas_map, tipos_pg_map, planos_map, centros_map
            )

        conn.close()
        self.stdout.write(self.style.SUCCESS(f'Migração de "{opts["dbname"]}" concluída com sucesso!'))

    def _migrar_marcas(self, cur) -> dict:
        cur.execute('SELECT nome FROM cadastros.marcas WHERE nome IS NOT NULL')
        existentes = {m.nome: m for m in Marca.objects.all()}
        novas = []
        for (nome,) in cur.fetchall():
            n = str(nome).strip()[:100]
            if n and n not in existentes:
                obj = Marca(nome=n)
                novas.append(obj)
                existentes[n] = obj
        if novas:
            Marca.objects.bulk_create(novas, ignore_conflicts=True)
        return {m.nome: m for m in Marca.objects.all()}

    def _migrar_divisoes(self, cur) -> dict:
        cur.execute('SELECT codigo, nome, controla_lote, permitir_estoque_negativo FROM cadastros.divisoes WHERE nome IS NOT NULL')
        existentes = {d.nome: d for d in Divisao.objects.all()}
        for codigo, nome, ctl_lote, perm_neg in cur.fetchall():
            n = str(nome).strip()[:100]
            if n and n not in existentes:
                obj, _ = Divisao.objects.get_or_create(
                    nome=n,
                    defaults={
                        'codigo': str(codigo or n[:10])[:20],
                        'controla_lote': bool(ctl_lote),
                        'permitir_estoque_negativo': bool(perm_neg),
                    },
                )
                existentes[n] = obj
        return existentes

    def _migrar_unidades(self, cur) -> dict:
        cur.execute('SELECT nome, simbolo FROM cadastros.unidades WHERE nome IS NOT NULL')
        existentes = {u.nome: u for u in Unidade.objects.all()}
        for nome, simbolo in cur.fetchall():
            n = str(nome).strip()[:50]
            s = str(simbolo or n[:6]).strip()[:10]
            if n and n not in existentes:
                obj, _ = Unidade.objects.get_or_create(nome=n, defaults={'simbolo': s})
                existentes[n] = obj
        return existentes

    def _migrar_locais(self, cur) -> dict:
        cur.execute('SELECT nome FROM cadastros.local_estoque WHERE nome IS NOT NULL')
        existentes = {l.local: l for l in LocalEstoque.objects.all()}
        for (nome,) in cur.fetchall():
            n = str(nome).strip()[:50]
            if n and n not in existentes:
                obj, _ = LocalEstoque.objects.get_or_create(local=n, defaults={'descricao': n, 'ativo': True})
                existentes[n] = obj
        if not existentes:
            obj, _ = LocalEstoque.objects.get_or_create(local='PRINCIPAL', defaults={'descricao': 'Estoque Principal', 'ativo': True})
            existentes['PRINCIPAL'] = obj
        return existentes

    def _migrar_centros_custo(self, cur) -> dict:
        cur.execute('SELECT chave, codigo, nome FROM cadastros.centro_custos')
        mapa = {}
        for chave, codigo, nome in cur.fetchall():
            n = str(nome or f'Centro {chave}').strip()[:100]
            obj, _ = CentroCusto.objects.get_or_create(
                nome=n,
                defaults={'codigo': str(codigo or chave)[:20]},
            )
            mapa[chave] = obj
        return mapa

    def _migrar_planos_contas(self, cur) -> dict:
        cur.execute('SELECT chave, codigo, nome, tipo_conta FROM cadastros.plano_contas')
        mapa = {}
        for chave, codigo, nome, tipo_conta in cur.fetchall():
            n = str(nome or f'Conta {chave}').strip()[:100]
            tc = str(tipo_conta or 'D').strip()[:1].upper()
            if tc not in ('R', 'D'):
                tc = 'D'
            obj, _ = PlanoContas.objects.get_or_create(
                nome=n,
                defaults={'codigo': str(codigo or chave)[:20], 'tipo_conta': tc},
            )
            mapa[chave] = obj
        return mapa

    def _migrar_tipos_pagamento(self, cur) -> dict:
        cur.execute("""
            SELECT nome, forma_pagamento_nfe, prazo_padrao, qtd_parcelas_padrao, taxa_administracao
            FROM cadastros.tipo_pagamento WHERE nome IS NOT NULL
        """)
        mapa = {}
        favoritos_padrao = {'DINHEIRO', 'PIX', 'CARTÃO DE CRÉDITO', 'CARTÃO DE DÉBITO', 'CREDIARIO', 'CREDIÁRIO'}
        for nome, forma_nfe, prazo, qtd_parc, taxa in cur.fetchall():
            n = str(nome).strip()[:100]
            obj, _ = TipoPagamento.objects.get_or_create(
                tipo_pagamento=n,
                defaults={
                    'nome': n,
                    'forma_pagamento_nfe': forma_nfe or 99,
                    'prazo_padrao': prazo or 0,
                    'qtd_parcelas_padrao': qtd_parc or 1,
                    'taxa_administracao': _dec(taxa),
                    'favorito_pdv': n.upper() in favoritos_padrao,
                    'ativo': True,
                },
            )
            mapa[n] = obj
        return mapa

    def _migrar_pessoas(self, cur) -> dict:
        cur.execute("""
            SELECT chave, nome, cpf_cnpj, rg_ie, inativo, nome_fantasia, email,
                   telefone_fixo, cliente, fornecedor, usuario, motorista,
                   funcionario, celular_principal, observacoes, transportador, ins_municipal
            FROM cadastros.pessoas
            ORDER BY chave
        """)
        rows = cur.fetchall()
        por_doc = {}
        for p in Pessoa.objects.exclude(cpf_cnpj__isnull=True).exclude(cpf_cnpj=''):
            d = _digits(p.cpf_cnpj)
            if d:
                por_doc[d] = p
        por_nome = {_norm(p.nome): p for p in Pessoa.objects.all()}

        pessoas_map = {}
        criadas = 0
        novas_batch = []
        novas_chaves_delphi = []

        for row in rows:
            (chave, nome, cpf_cnpj, rg_ie, inativo, nome_fantasia, email,
             tel_fixo, cli, forn, usu, mot, func, cel, obs, transp, ins_mun) = row
            nome_limpo = str(nome or f'Pessoa {chave}').strip()[:255]
            doc_digits = _digits(cpf_cnpj)
            existente = por_doc.get(doc_digits) if doc_digits else por_nome.get(_norm(nome_limpo))
            if existente:
                pessoas_map[chave] = existente
                continue

            doc_salvar = None
            if doc_digits and doc_digits not in por_doc:
                doc_salvar = doc_digits[:18]

            tp = 'J' if len(doc_digits) == 14 else 'F'
            ie_limpo = str(rg_ie or '').strip()[:20] or None
            ind_ie = '1' if (tp == 'J' and ie_limpo and 'ISENT' not in ie_limpo.upper()) else '9'

            obj = Pessoa(
                nome=nome_limpo,
                cpf_cnpj=doc_salvar,
                rg_ie=ie_limpo,
                nome_fantasia=str(nome_fantasia or '').strip()[:255] or None,
                email=str(email or '').strip()[:254] or None,
                telefone_fixo=str(tel_fixo or '').strip()[:20] or None,
                celular_principal=str(cel or '').strip()[:20] or None,
                tipo_pessoa=tp,
                indicador_ie=ind_ie,
                inativo=bool(inativo),
                cliente=bool(cli),
                fornecedor=bool(forn),
                funcionario=bool(func),
                vendedor=bool(func),
                usuario=bool(usu),
                motorista=bool(mot),
                transportador=bool(transp),
                ins_municipal=str(ins_mun or '').strip()[:20] or None,
                observacoes=str(obs or '').strip() or None,
            )
            novas_batch.append(obj)
            novas_chaves_delphi.append((chave, doc_salvar, _norm(nome_limpo)))
            if doc_salvar:
                por_doc[doc_salvar] = obj
            por_nome[_norm(nome_limpo)] = obj

            if len(novas_batch) >= 1000:
                Pessoa.objects.bulk_create(novas_batch, ignore_conflicts=True)
                criadas += len(novas_batch)
                novas_batch = []

        if novas_batch:
            Pessoa.objects.bulk_create(novas_batch, ignore_conflicts=True)
            criadas += len(novas_batch)

        # Recarrega mapa completo com PKs reais (garante .pk salvo para todos)
        por_doc_final = {}
        por_nome_final = {}
        for p in Pessoa.objects.all():
            d = _digits(p.cpf_cnpj)
            if d:
                por_doc_final[d] = p
            por_nome_final[_norm(p.nome)] = p

        pessoas_map = {}
        for row in rows:
            chave = row[0]
            nome_limpo = str(row[1] or f'Pessoa {chave}').strip()[:255]
            doc_digits = _digits(row[2])
            p_obj = (por_doc_final.get(doc_digits) if doc_digits else None) or por_nome_final.get(_norm(nome_limpo))
            if p_obj and p_obj.pk:
                pessoas_map[chave] = p_obj

        self.stdout.write(f'  -> Pessoas mapeadas: {len(pessoas_map)} (novas inseridas: ~{criadas})')
        return pessoas_map

    def _migrar_enderecos(self, cur, pessoas_map: dict):
        cur.execute("""
            SELECT "fk_pessoas$chave", "fk_cidades$cidade", "fk_cidades$uf",
                   "fk_logradouros$logradouro", numero, complemento, "fk_bairros$bairro", cep
            FROM cadastros.endereco_principal_pessoas
        """)
        cidades_map = {
            (_norm(c.nome), (c.estado_id or '').upper()): c
            for c in Cidade.objects.select_related('estado').all()
        }
        ja_tem_end = set(EnderecoPessoa.objects.values_list('pessoa_id', flat=True))
        batch = []
        for p_chave, cid_nome, uf, logr, num, compl, bairro, cep in cur.fetchall():
            pessoa = pessoas_map.get(p_chave)
            if not pessoa or not pessoa.pk or pessoa.pk in ja_tem_end:
                continue
            cidade = cidades_map.get((_norm(cid_nome), str(uf or '').strip().upper()))
            if not cidade:
                continue
            batch.append(EnderecoPessoa(
                pessoa=pessoa,
                cep=_digits(cep).zfill(8)[:8] if _digits(cep) else '00000000',
                logradouro=str(logr or 'NÃO INFORMADO').strip()[:255],
                numero=str(num or 'S/N').strip()[:20],
                complemento=str(compl or '').strip()[:100] or None,
                bairro=str(bairro or 'CENTRO').strip()[:100],
                cidade=cidade,
            ))
            ja_tem_end.add(pessoa.pk)
            if len(batch) >= 1000:
                EnderecoPessoa.objects.bulk_create(batch, ignore_conflicts=True)
                batch = []
        if batch:
            EnderecoPessoa.objects.bulk_create(batch, ignore_conflicts=True)

    def _migrar_produtos(self, cur, schema, prods_alvo, marcas_map, divisoes_map, unidades_map, locais_map, pessoas_map, atualizar_precos=False) -> dict:
        marca_padrao = next(iter(marcas_map.values()), None) or Marca.objects.get_or_create(nome='DIVERSOS')[0]
        div_padrao = next(iter(divisoes_map.values()), None) or Divisao.objects.get_or_create(nome='GERAL', defaults={'codigo': 'GER'})[0]
        un_padrao = unidades_map.get('UNIDADE') or Unidade.objects.filter(simbolo='UN').first() or Unidade.objects.get_or_create(nome='UNIDADE', defaults={'simbolo': 'UN'})[0]
        local_padrao = next(iter(locais_map.values()), None)
        ncm_padrao = NCM.objects.filter(ncm='00000000').first() or NCM.objects.first() or NCM.objects.create(ncm='00000000', descricao='Padrão')
        ncms_map = {n.ncm: n for n in NCM.objects.all()}

        # Verifica se o schema possui as funções obter_preco_venda e obter_custo_produto do Delphi
        cur.execute("""
            SELECT routine_name FROM information_schema.routines
            WHERE routine_schema = %s AND routine_name IN ('obter_preco_venda', 'obter_custo_produto')
        """, (schema,))
        funcoes = {r[0] for r in cur.fetchall()}
        expr_preco = f'COALESCE("{schema}".obter_preco_venda(pk_chave), preco_venda, 0)' if 'obter_preco_venda' in funcoes else 'COALESCE(preco_venda, 0)'
        expr_custo = f'COALESCE("{schema}".obter_custo_produto(pk_chave), custo_referencia, 0)' if 'obter_custo_produto' in funcoes else 'COALESCE(custo_referencia, 0)'

        select_sql = f"""
            SELECT pk_chave, nome, "fk_marcas$marca", "fk_divisoes$divisao", inativo,
                   "fk_ncm$ncm", referencia_fabrica, "fk_unidades$unidade_venda",
                   {expr_preco} AS preco_venda_calc,
                   {expr_custo} AS custo_calc,
                   "fk_local_estoque$local_padrao",
                   "fk_fornecedores$fornecedor_principal", aplicacao, pode_alterar_preco_venda,
                   cest, estoque_minimo, permitir_estoque_negativo, tamanho, cor, genero, colecao, categoria
            FROM cadastros.produtos
        """
        if prods_alvo is not None:
            if not prods_alvo:
                return {}
            cur.execute(select_sql + ' WHERE pk_chave = ANY(%s) ORDER BY pk_chave', (list(prods_alvo),))
        else:
            cur.execute(select_sql + ' ORDER BY pk_chave')

        existentes_codigo = {
            p.codigo: p
            for p in Produto.objects.exclude(codigo__isnull=True).exclude(codigo='').only('pk_chave', 'codigo', 'preco_venda', 'custo_referencia')
        }
        batch = []
        batch_update = []
        chaves_novas = []
        prods_map = {}

        for row in cur.fetchall():
            (pk_d, nome, marca_n, div_n, inativo, ncm_cod, ref_fab, un_n,
             preco_v, custo_ref, loc_n, forn_id, aplic, pode_alt,
             cest, est_min, perm_neg, tam, cor, gen, col, cat) = row

            preco_final = max(Decimal('0.00'), _dec(preco_v))
            custo_final = max(Decimal('0.00'), _dec(custo_ref))

            cod_tag = str(pk_d)
            p_exist = existentes_codigo.get(cod_tag) or existentes_codigo.get(f'DELPHI-{pk_d}')
            if p_exist:
                prods_map[pk_d] = p_exist.pk_chave
                if p_exist.codigo != cod_tag or atualizar_precos or (p_exist.preco_venda == 0 and preco_final > 0):
                    p_exist.codigo = cod_tag
                    p_exist.preco_venda = preco_final
                    p_exist.custo_referencia = custo_final
                    batch_update.append(p_exist)
                continue

            ncm_limpo = _digits(ncm_cod).zfill(8)[:8] if _digits(ncm_cod) else '00000000'
            ncm_obj = ncms_map.get(ncm_limpo, ncm_padrao)

            batch.append(Produto(
                codigo=cod_tag,
                nome=str(nome or f'Produto {pk_d}').strip()[:255],
                marca=marcas_map.get(str(marca_n or '').strip(), marca_padrao),
                divisao=divisoes_map.get(str(div_n or '').strip(), div_padrao),
                unidade_venda=unidades_map.get(str(un_n or '').strip(), un_padrao),
                ncm=ncm_obj,
                cest=_digits(cest).zfill(7)[:7] if _digits(cest) else '0000000',
                referencia_fabrica=str(ref_fab or '').strip()[:50] or None,
                preco_venda=preco_final,
                custo_referencia=custo_final,
                local_padrao=locais_map.get(str(loc_n or '').strip(), local_padrao),
                fornecedor_principal=pessoas_map.get(forn_id),
                aplicacao=str(aplic or '').strip() or None,
                pode_alterar_preco_venda=bool(pode_alt),
                inativo=bool(inativo),
                estoque_minimo=max(Decimal('0.00'), _dec(est_min)),
                permitir_estoque_negativo=bool(perm_neg),
                tamanho=str(tam or '').strip()[:30] or None,
                cor=str(cor or '').strip()[:50] or None,
                genero=str(gen or '').strip()[:30] or None,
                colecao=str(col or '').strip()[:50] or None,
                categoria=str(cat or '').strip()[:100] or None,
            ))
            chaves_novas.append((pk_d, cod_tag))

            if len(batch) >= 2000:
                Produto.objects.bulk_create(batch, batch_size=2000, ignore_conflicts=True)
                batch = []

        if batch:
            Produto.objects.bulk_create(batch, batch_size=2000, ignore_conflicts=True)
        if batch_update:
            Produto.objects.bulk_update(batch_update, ['codigo', 'preco_venda', 'custo_referencia'], batch_size=2000)

        if chaves_novas:
            tags = [tag for _, tag in chaves_novas]
            tag_to_pk = {}
            for i in range(0, len(tags), 5000):
                for pk_web, cod in Produto.objects.filter(codigo__in=tags[i:i + 5000]).values_list('pk_chave', 'codigo'):
                    tag_to_pk[cod] = pk_web
            for pk_d, tag in chaves_novas:
                if tag in tag_to_pk:
                    prods_map[pk_d] = tag_to_pk[tag]

        self.stdout.write(f'  -> Produtos mapeados: {len(prods_map)} (novos: {len(chaves_novas)}, preços atualizados: {len(batch_update)})')
        return prods_map

    def _migrar_codigos_barras(self, cur, prods_map: dict):
        if not prods_map:
            return
        delphi_ids = list(prods_map.keys())
        existentes = set(CodigoBarras.objects.values_list('codigo_barras', flat=True))
        batch = []
        inseridos = 0
        for i in range(0, len(delphi_ids), 10000):
            cur.execute(
                'SELECT "fk_produtos$produto", codigo_barras FROM cadastros.codigo_barras WHERE "fk_produtos$produto" = ANY(%s)',
                (delphi_ids[i:i + 10000],),
            )
            for pid_d, cb in cur.fetchall():
                cb_str = str(cb or '').strip()[:50]
                prod_web_id = prods_map.get(pid_d)
                if not cb_str or not prod_web_id or cb_str in existentes:
                    continue
                batch.append(CodigoBarras(produto_id=prod_web_id, codigo_barras=cb_str))
                existentes.add(cb_str)
                if len(batch) >= 3000:
                    CodigoBarras.objects.bulk_create(batch, batch_size=3000, ignore_conflicts=True)
                    inseridos += len(batch)
                    batch = []
        if batch:
            CodigoBarras.objects.bulk_create(batch, batch_size=3000, ignore_conflicts=True)
            inseridos += len(batch)
        self.stdout.write(f'  -> Códigos de barras inseridos: {inseridos}')

    def _migrar_estoque_inicial(self, dbname: str, schema: str, prods_map: dict, saldos_map: dict, locais_map: dict):
        tag_obs = f'[MIGRACAO DELPHI {dbname}/{schema}] Saldo inicial de estoque'
        if MovimentacaoEstoque.objects.filter(observacao=tag_obs).exists():
            self.stdout.write('  -> Saldo inicial de estoque já migrado anteriormente (pulando).')
            return

        itens_saldo = [
            (prods_map[pid_d], saldo)
            for pid_d, saldo in saldos_map.items()
            if pid_d in prods_map and saldo != 0
        ]
        if not itens_saldo:
            return

        from apps.cadastros.models import Empresa
        emp = Empresa.objects.select_related('pessoa').first()
        pessoa_mov = emp.pessoa if emp and emp.pessoa_id else Pessoa.objects.first()
        if not pessoa_mov:
            return

        local_padrao = next(iter(locais_map.values()), None)
        with transaction.atomic():
            mov = MovimentacaoEstoque.objects.create(
                pessoa=pessoa_mov,
                tipo_movimento='BA',
                local=local_padrao,
                observacao=tag_obs,
            )
            batch = [
                ItemMovimentacaoEstoque(
                    movimentacao=mov,
                    produto_id=prod_id,
                    local=local_padrao,
                    quantidade=saldo,
                    vr_unitario_bruto=Decimal('0.00'),
                    vr_unitario_liquido=Decimal('0.00'),
                    vr_total_bruto=Decimal('0.00'),
                    vr_total_liquido=Decimal('0.00'),
                )
                for prod_id, saldo in itens_saldo
            ]
            ItemMovimentacaoEstoque.objects.bulk_create(batch, batch_size=2000)
        self.stdout.write(f'  -> Saldo inicial lançado para {len(itens_saldo)} produto(s) (Mov #{mov.pk_chave}).')

    def _migrar_titulos_abertos(self, cur, schema, venc_desde, pessoas_map, tipos_pg_map, planos_map, centros_map):
        where_venc = ''
        params = []
        if venc_desde:
            where_venc = 'AND t.data_vencimento >= %s'
            params.append(venc_desde)

        cur.execute(f"""
            SELECT t.pk_chave, t.tipo_titulo, t.data_operacao, t.data_vencimento,
                   t."fk_pessoas__pessoa", t.valor, t.documento,
                   t."fk_centro_custos__centro_custos", t."fk_plano_contas__plano_contas",
                   t.observacoes, t."fk_tipo_pagamento$nome", t.parcela
            FROM "{schema}".titulos t
            LEFT JOIN (SELECT DISTINCT "fk_titulos$chave_titulo" AS tid FROM "{schema}".titulos_baixa) tb
              ON tb.tid = t.pk_chave
            WHERE tb.tid IS NULL {where_venc}
            ORDER BY t.pk_chave
        """, params)

        existentes_tags = set(
            TituloFinanceiro.objects.filter(historico__startswith='[DELPHI #')
            .values_list('historico', flat=True)
        )
        batch = []
        inseridos = 0
        hoje = date.today()

        for row in cur.fetchall():
            (pk_t, tipo_t, dt_op, dt_venc, p_id, valor, doc, cc_id, pc_id, obs, tp_nome, parcela) = row
            pessoa = pessoas_map.get(p_id)
            if not pessoa:
                continue
            val_dec = max(Decimal('0.00'), _dec(valor))
            if val_dec <= 0:
                continue

            hist = f'[DELPHI #{pk_t}] {str(obs or "").strip()}'[:255]
            if hist in existentes_tags:
                continue

            tipo_norm = 'R' if str(tipo_t or '').strip().upper() == 'R' else 'P'
            parc_num = 1
            tot_parc = 1
            if parcela and '/' in str(parcela):
                partes = str(parcela).split('/')
                try:
                    parc_num = max(1, int(_digits(partes[0]) or 1))
                    tot_parc = max(parc_num, int(_digits(partes[1]) or parc_num))
                except Exception:
                    pass

            batch.append(TituloFinanceiro(
                tipo=tipo_norm,
                pessoa=pessoa,
                data_operacao=dt_op or hoje,
                data_emissao=dt_op or hoje,
                data_vencimento=dt_venc or hoje,
                numero_documento=str(doc or pk_t).strip()[:50],
                parcela=parc_num,
                total_parcelas=tot_parc,
                valor_documento=val_dec,
                valor_saldo=val_dec,
                situacao='ABERTO',
                tipo_pagamento=tipos_pg_map.get(str(tp_nome or '').strip()),
                plano_contas=planos_map.get(pc_id),
                centro_custo=centros_map.get(cc_id),
                historico=hist,
            ))
            existentes_tags.add(hist)

            if len(batch) >= 2000:
                TituloFinanceiro.objects.bulk_create(batch, batch_size=2000)
                inseridos += len(batch)
                batch = []

        if batch:
            TituloFinanceiro.objects.bulk_create(batch, batch_size=2000)
            inseridos += len(batch)

        self.stdout.write(f'  -> Títulos financeiros em aberto inseridos: {inseridos}')
