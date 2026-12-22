from decouple import config
from django.utils import timezone
from .security_audit import obter_permissoes_usuario


def _obter_alerta_certificado(user, perms):
    if not user or not getattr(user, 'is_authenticated', False):
        return None
    if not (perms.get('pode_fiscal') or perms.get('pode_config_usuarios')):
        return None
    try:
        from apps.fiscal.models import CertificadoDigital
        cert = CertificadoDigital.objects.filter(ativo=True).order_by('validade_fim').first()
        if not cert or not cert.validade_fim:
            return None
        dias = (cert.validade_fim - timezone.localdate()).days
        if dias < 0:
            return {
                'vencido': True,
                'dias': dias,
                'mensagem': f'Certificado A1 ({cert.cnpj}) VENCIDO há {abs(dias)} dia(s)! Renove para continuar emitindo NF.',
            }
        if dias <= 30:
            return {
                'vencido': False,
                'dias': dias,
                'mensagem': f'Atenção: Certificado A1 ({cert.cnpj}) vence em {dias} dia(s) ({cert.validade_fim.strftime("%d/%m/%Y")}).',
            }
    except Exception:
        return None
    return None


def branding(request):
    name = config('BRAND_NAME', default='Blanjos Sistemas')
    short_name = config('BRAND_SHORT_NAME', default='')
    if not short_name:
        short_name = name.replace(' Sistemas', '').strip() or name
    user = getattr(request, 'user', None)
    perms = obter_permissoes_usuario(user)
    return {
        'brand_name': name,
        'brand_short_name': short_name,
        'brand_tagline': config('BRAND_TAGLINE', default='Gestão Inteligente'),
        'brand_logo_url': config('BRAND_LOGO_URL', default='').strip() or '/static/img/logo_blanjos.png',
        'brand_color': config('BRAND_COLOR', default='#0F1E36'),
        'permissoes_usuario': perms,
        'alerta_certificado_a1': _obter_alerta_certificado(user, perms),
    }
