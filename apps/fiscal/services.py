"""
Fachada pública do módulo fiscal (NFeService).
Mantém 100% de compatibilidade com views e APIs existentes, delegando para a nova arquitetura modular:
- apps/fiscal/engine/  (Motor Tributário + Reforma Tributária IBS/CBS/IS)
- apps/fiscal/xml/     (Builder v4.00 + NT 2025.002, Assinatura XMLDSig, Validador XSD PL_010i)
- apps/fiscal/sefaz/   (Cliente SOAP 1.2 mTLS, Autorização, Contingência NFC-e, Cancelamento, CC-e, Inutilização)
"""

import logging
import random
import re
from datetime import datetime
from decimal import Decimal

from cryptography.hazmat.primitives.serialization import pkcs12
from cryptography.x509.oid import NameOID
from django.db import transaction
from django.utils import timezone

from apps.cadastros.models import (
    Empresa,
    MovimentacaoEstoque,
    TipoPagamento,
    TituloFinanceiro,
)
from .engine.calculator import (
    calcular_item_tributos,
    ratear_valores_acessorios,
    recalcular_totais_nfe,
)
from .engine.resolver import determinar_id_dest, obter_uf_pessoa
from .models import NFe, NFeItem, NFePagamento
from .sefaz.endpoints import UF_PARA_CODIGO
from .sefaz.operations import (
    autorizar_nfe as _autorizar_nfe,
    cancelar_nfe as _cancelar_nfe,
    consultar_situacao_nfe,
    consultar_status_servico,
    emitir_nfce_contingencia_offline as _emitir_contingencia,
    enviar_cce as _enviar_cce,
    inutilizar_numeracao as _inutilizar_numeracao,
    retransmitir_contingencias_pendentes as _retransmitir_contingencias,
)
from .xml.builder_nfe import build_nfe_xml
from .xml.signer import assinar_xml as _assinar_xml
from .xml.validator import validar_xml

logger = logging.getLogger(__name__)


class NFeService:

    @staticmethod
    def gerar_cnf() -> str:
        return ''.join(random.choices('0123456789', k=8))

    @staticmethod
    def _calcular_dv_mod11(numero: str) -> int:
        soma = 0
        peso = 2
        for ch in reversed(numero):
            soma += int(ch) * peso
            peso += 1
            if peso > 9:
                peso = 2
        resto = soma % 11
        return 0 if resto < 2 else 11 - resto

    @staticmethod
    def gerar_chave_acesso(empresa, ano, mes, cnpj, modelo, serie, numero, tp_emissao, cnf) -> str:
        uf = UF_PARA_CODIGO.get((empresa.uf_web_service_nfe or 'PR').upper(), '41')
        cnpj_digits = ''.join(filter(str.isdigit, cnpj or ''))[-14:].zfill(14)
        num = str(numero).zfill(9)
        serie_str = str(serie).zfill(3)
        tipo_emissao = str(tp_emissao).zfill(1)
        cnf_str = str(cnf).zfill(8)
        ano_mes = f'{str(ano)[-2:]}{str(mes).zfill(2)}'

        chave = f'{uf}{ano_mes}{cnpj_digits}{str(modelo).zfill(2)}{serie_str}{num}{tipo_emissao}{cnf_str}'
        dv = NFeService._calcular_dv_mod11(chave)
        return f'{chave}{dv}'

    @staticmethod
    def gerar_xml_nfe(nfe) -> bytes:
        return build_nfe_xml(nfe)

    @staticmethod
    def assinar_xml(xml_bytes, empresa, tag_alvo=None) -> bytes:
        return _assinar_xml(xml_bytes, empresa=empresa, tag_alvo=tag_alvo)

    @staticmethod
    def validar_xml_nfe(xml_bytes, tipo='nfe') -> bool:
        return validar_xml(xml_bytes, tipo=tipo)

    @staticmethod
    def calcular_e_salvar_tributos_nfe(nfe, frete=0, seguro=0, desconto=0, outras=0):
        """Aplica o motor tributário completo (ICMS/ST/FCP/DIFAL + PIS/COFINS/IPI + IBS/CBS/IS) a todos os itens."""
        itens = list(nfe.itens.select_related('produto__divisao_impostos_saida', 'produto__ncm').all())
        ratear_valores_acessorios(
            itens,
            frete_total=Decimal(str(frete or 0)),
            seguro_total=Decimal(str(seguro or 0)),
            desconto_total=Decimal(str(desconto or 0)),
            outras_total=Decimal(str(outras or 0)),
        )
        for item in itens:
            calcular_item_tributos(nfe, item)
            item.save()
        recalcular_totais_nfe(nfe, itens=itens, salvar=True)
        return nfe

    @staticmethod
    def criar_nfe_da_venda(
        movimentacao_id,
        usuario=None,
        modelo='55',
        serie=None,
        modalidade_frete=9,
        volumes=0,
        especie='',
        peso_bruto=0,
        peso_liquido=0,
        pagamentos_pdv=None,
    ) -> NFe:
        modelo = str(modelo or '55')
        mov = MovimentacaoEstoque.objects.select_related('pessoa', 'vendedor').prefetch_related(
            'itens__produto__divisao_impostos_saida', 'itens__produto__ncm', 'itens__produto__unidade_venda'
        ).get(pk=movimentacao_id)

        # Impede emissão duplicada para a mesma venda e mesmo modelo
        nota_ativa = NFe.objects.filter(
            movimentacao=mov,
            modelo=modelo,
            status__in=['AUTORIZADO', 'CONTINGENCIA', 'ENVIADO'],
        ).first()
        if nota_ativa:
            raise ValueError(
                f'A venda #{mov.pk_chave} já possui {nota_ativa.get_modelo_display()} '
                f'#{nota_ativa.numero} ({nota_ativa.get_status_display()}).'
            )

        empresa = Empresa.objects.select_related(
            'pessoa', 'cidade_sede__estado', 'divisao_impostos_saida_padrao'
        ).first()
        if not empresa:
            raise ValueError('Nenhuma empresa cadastrada.')

        if serie is None:
            serie = empresa.serie_nfe if modelo == '55' else empresa.serie_nfce

        ultima_nfe = NFe.objects.filter(empresa=empresa, modelo=modelo, serie=serie).order_by('-numero').first()
        novo_numero = (ultima_nfe.numero or 0) + 1 if ultima_nfe else 1

        agora = timezone.now()
        cnf_value = NFeService.gerar_cnf()
        chave = NFeService.gerar_chave_acesso(
            empresa, agora.year, agora.month,
            empresa.pessoa.cpf_cnpj, modelo, serie, novo_numero, 1, cnf_value
        )

        # Na NFC-e (65), se o cliente não tiver CPF/CNPJ válido (ex: Consumidor Final genérico), omite destinatário
        destinatario = mov.pessoa
        if modelo == '65' and destinatario is not None:
            doc_dest = ''.join(filter(str.isdigit, str(destinatario.cpf_cnpj or '')))
            if len(doc_dest) not in (11, 14):
                destinatario = None

        uf_emit = (empresa.uf_web_service_nfe or 'PR').upper()
        uf_dest = obter_uf_pessoa(destinatario) or uf_emit
        id_dest = determinar_id_dest(uf_emit, uf_dest, modelo=modelo)

        itens_mov = list(mov.itens.all())
        if not itens_mov:
            raise ValueError('A venda selecionada não possui itens.')

        with transaction.atomic():
            nfe = NFe.objects.create(
                movimentacao=mov,
                empresa=empresa,
                destinatario=destinatario,
                modelo=modelo,
                serie=serie,
                numero=novo_numero,
                chave_acesso=chave,
                natureza_operacao='VENDA DE MERCADORIA',
                id_dest=id_dest,
                finalidade=1,
                consumo_final=(modelo == '65' or getattr(mov.pessoa, 'consumidor_final', True)),
                presenca_comprador=1,
                status='DIGITACAO',
                data_emissao=agora,
                modalidade_frete=9 if modelo == '65' else modalidade_frete,
                volumes=volumes,
                especie=(especie or '')[:60],
                peso_bruto=peso_bruto,
                peso_liquido=peso_liquido,
            )

            itens_criados = []
            for idx, item_mov in enumerate(itens_mov, 1):
                prod = item_mov.produto
                qtd = abs(Decimal(str(item_mov.quantidade_fiscal or item_mov.quantidade or 0)))
                v_unit = abs(Decimal(str(item_mov.vr_unitario_liquido_fiscal or item_mov.vr_unitario_bruto or 0)))
                v_tot = abs(Decimal(str(item_mov.vr_total_bruto or (qtd * v_unit))))
                v_desc = abs(Decimal(str(getattr(item_mov, 'vr_desconto_total', 0) or 0)))
                v_acresc = abs(Decimal(str(getattr(item_mov, 'vr_acrescimo_total', 0) or 0)))

                item = NFeItem(
                    nfe=nfe,
                    item_movimentacao=item_mov,
                    produto=prod,
                    numero_item=idx,
                    codigo_produto=str(prod.pk_chave),
                    ean=getattr(prod, 'codigo_barras', '') or 'SEM GTIN',
                    nome=prod.nome[:120],
                    ncm=prod.ncm.ncm if prod.ncm else '00000000',
                    cest=prod.cest or '0000000',
                    cfop='',
                    unidade=prod.unidade_venda.simbolo if prod.unidade_venda else 'UN',
                    quantidade=qtd,
                    valor_unitario=v_unit,
                    valor_total=v_tot,
                    valor_desconto=v_desc,
                    valor_outras=v_acresc,
                    origem=prod.origem or '0',
                )
                itens_criados.append(item)

            # Rateia desconto/acréscimo do cabeçalho da venda caso não tenham vindo nos itens
            desc_itens = sum((i.valor_desconto for i in itens_criados), Decimal('0.00'))
            acresc_itens = sum((i.valor_outras for i in itens_criados), Decimal('0.00'))
            desc_cab = abs(Decimal(str(mov.vr_desconto or 0)))
            acresc_cab = abs(Decimal(str(mov.vr_acrescimo or 0)))
            if desc_cab > desc_itens or acresc_cab > acresc_itens:
                ratear_valores_acessorios(
                    itens_criados,
                    desconto_total=max(desc_cab, desc_itens),
                    outras_total=max(acresc_cab, acresc_itens),
                )

            for item in itens_criados:
                calcular_item_tributos(nfe, item)
                item.save()

            recalcular_totais_nfe(nfe, itens=itens_criados, salvar=True)

            # Pagamentos: prioridade para pagamentos_pdv (PDV) -> TituloFinanceiro -> Dinheiro padrão
            tipo_padrao = TipoPagamento.objects.filter(forma_pagamento_nfe=1).first() or TipoPagamento.objects.first()
            if pagamentos_pdv:
                soma_pg = Decimal('0.00')
                for p in pagamentos_pdv:
                    tp = p.get('tipo') or tipo_padrao
                    cod_sefaz = int(getattr(tp, 'forma_pagamento_nfe', None) or 99)
                    val_pg = abs(Decimal(str(p.get('liquido') or p.get('valor') or 0)))
                    if val_pg <= 0:
                        continue
                    soma_pg += val_pg
                    NFePagamento.objects.create(
                        nfe=nfe,
                        tipo_pagamento=tp,
                        forma_pagamento=cod_sefaz,
                        valor=val_pg,
                        integracao_pagamento='O',
                    )
                if soma_pg > nfe.valor_total:
                    nfe.valor_troco = (soma_pg - nfe.valor_total).quantize(Decimal('0.01'))
                    nfe.save(update_fields=['valor_troco'])
            else:
                titulos = TituloFinanceiro.objects.filter(movimentacao_estoque=mov)
                if titulos.exists():
                    soma_tit = Decimal('0.00')
                    for t in titulos:
                        tipo_pg = t.tipo_pagamento or tipo_padrao
                        codigo_sefaz = 1
                        if tipo_pg and tipo_pg.forma_pagamento_nfe:
                            try:
                                codigo_sefaz = int(tipo_pg.forma_pagamento_nfe)
                            except (ValueError, TypeError):
                                codigo_sefaz = 1
                        val_pg = abs(Decimal(str(t.valor_documento or 0)))
                        soma_tit += val_pg
                        NFePagamento.objects.create(
                            nfe=nfe,
                            tipo_pagamento=tipo_pg,
                            forma_pagamento=codigo_sefaz,
                            valor=val_pg,
                        )
                    if soma_tit > nfe.valor_total:
                        nfe.valor_troco = (soma_tit - nfe.valor_total).quantize(Decimal('0.01'))
                        nfe.save(update_fields=['valor_troco'])
                else:
                    NFePagamento.objects.create(
                        nfe=nfe,
                        tipo_pagamento=tipo_padrao,
                        forma_pagamento=1,
                        valor=nfe.valor_total,
                    )

            xml_bytes = build_nfe_xml(nfe)
            nfe.xml_enviado = xml_bytes.decode('utf-8')
            nfe.status = 'VALIDADO'
            nfe.save(update_fields=['xml_enviado', 'status'])

            mov.emitir_nfe = True
            mov.tipo_documento_fiscal = modelo
            mov.chave_nfe = nfe.chave_acesso
            mov.nro_documento = str(nfe.numero)
            mov.serie = str(nfe.serie)
            mov.save(update_fields=['emitir_nfe', 'tipo_documento_fiscal', 'chave_nfe', 'nro_documento', 'serie'])

        return nfe

    # ===================== OPERAÇÕES SEFAZ / PROVEDOR =====================

    @staticmethod
    def _usar_spedy(nfe: NFe) -> bool:
        if nfe.provedor_emissao == 'SPEDY' and nfe.id_externo_provedor:
            return True
        return getattr(nfe.empresa, 'provedor_fiscal', 'SEFAZ_DIRETO') == 'SPEDY'

    @staticmethod
    def autorizar_nfe(nfe_id: int) -> NFe:
        nfe = NFe.objects.select_related('empresa').get(pk=nfe_id)
        if NFeService._usar_spedy(nfe):
            from .spedy import spedy_autorizar_nfe
            return spedy_autorizar_nfe(nfe_id)
        return _autorizar_nfe(nfe_id)

    @staticmethod
    def emitir_nfce_contingencia(nfe_id: int, justificativa: str) -> NFe:
        return _emitir_contingencia(nfe_id, justificativa)

    @staticmethod
    def retransmitir_contingencias(empresa=None) -> list[dict]:
        return _retransmitir_contingencias(empresa=empresa)

    @staticmethod
    def cancelar_nfe(nfe_id: int, justificativa: str) -> NFe:
        nfe = NFe.objects.select_related('empresa').get(pk=nfe_id)
        if nfe.provedor_emissao == 'SPEDY' and nfe.id_externo_provedor:
            from .spedy import spedy_cancelar_nfe
            return spedy_cancelar_nfe(nfe_id, justificativa)
        return _cancelar_nfe(nfe_id, justificativa)

    @staticmethod
    def enviar_cce(nfe_id: int, correcao: str):
        return _enviar_cce(nfe_id, correcao)

    @staticmethod
    def inutilizar_numeracao(empresa, modelo, serie, ano, numero_inicial, numero_final, justificativa):
        return _inutilizar_numeracao(empresa, modelo, serie, ano, numero_inicial, numero_final, justificativa)

    @staticmethod
    def consultar_status_sefaz(nfe_id: int) -> dict:
        nfe = NFe.objects.select_related('empresa').get(pk=nfe_id)
        if nfe.provedor_emissao == 'SPEDY' and nfe.id_externo_provedor:
            from .spedy import spedy_consultar_nfe
            return spedy_consultar_nfe(nfe_id)
        return consultar_situacao_nfe(nfe_id)

    @staticmethod
    def testar_conexao_sefaz(empresa, modelo='55') -> dict:
        return consultar_status_servico(empresa, modelo=modelo)

    @staticmethod
    def enviar_lote():
        """Autoriza individualmente as notas pendentes (status VALIDADO) de forma síncrona."""
        notas = list(NFe.objects.filter(status='VALIDADO').order_by('pk'))
        if not notas:
            raise ValueError('Nenhuma NF-e pendente de envio.')
        resultados = []
        for nota in notas:
            try:
                resultados.append(_autorizar_nfe(nota.pk))
            except Exception as exc:
                logger.warning('Falha ao enviar NF-e #%s no lote: %s', nota.numero, exc)
        return resultados

    # ===================== PARSE CERTIFICADO =====================

    @staticmethod
    def parse_certificado_pfx(arquivo_bytes: bytes, senha: str) -> dict:
        try:
            _pk, certificate, _extra = pkcs12.load_key_and_certificates(
                arquivo_bytes, senha.encode('utf-8')
            )
        except Exception as exc:
            raise ValueError(f'Erro ao ler certificado: {exc}') from exc

        if certificate is None:
            raise ValueError('Certificado não encontrado no arquivo PFX/P12.')

        not_valid_before = certificate.not_valid_before_utc
        not_valid_after = certificate.not_valid_after_utc

        cert_subject = certificate.subject
        org_name = cert_subject.get_attributes_for_oid(NameOID.ORGANIZATION_NAME)
        common_name = cert_subject.get_attributes_for_oid(NameOID.COMMON_NAME)

        cnpj = ''
        if common_name:
            match = re.search(r'\d{14}', common_name[0].value)
            if match:
                cnpj = match.group(0)
        if not cnpj and org_name:
            cnpj = org_name[0].value

        issuer_org = certificate.issuer.get_attributes_for_oid(NameOID.ORGANIZATION_NAME)
        emissor = issuer_org[0].value if issuer_org else str(certificate.issuer)

        return {
            'cnpj': cnpj,
            'validade_inicio': not_valid_before.date().isoformat(),
            'validade_fim': not_valid_after.date().isoformat(),
            'emissor': emissor,
        }
