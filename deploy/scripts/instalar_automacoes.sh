#!/usr/bin/env bash
set -euo pipefail

# Instala as rotinas agendadas (cron) para todos os clientes em /var/www/clientes/*:
# - Busca automática de Notas Destinadas (DistribuicaoDFe) a cada 1 hora
# - Alerta de Certificado Digital A1 vencendo (30, 15, 5 dias) diariamente às 08:00
# - Disparo agendado da Régua de Cobrança diariamente às 08:30
#
# Uso: sudo ./deploy/scripts/instalar_automacoes.sh

if [ "$EUID" -ne 0 ]; then
  echo "ERRO: execute como root (sudo)."
  exit 1
fi

RUNNER="/usr/local/bin/erp_rodar_comando_todos.sh"
CRON_FILE="/etc/cron.d/erp_automacoes"

cat <<'EOF' > "$RUNNER"
#!/usr/bin/env bash
set -euo pipefail

CMD="${1:-}"
if [ -z "$CMD" ]; then
  echo "Uso: $0 <comando_manage_py>"
  exit 1
fi

APP_DIR="/var/www/erp/app"
VENV_DIR="/var/www/erp/venv"
CLIENTS_DIR="/var/www/clientes"

for marker in "$CLIENTS_DIR"/*/.erp_managed; do
  [ -e "$marker" ] || continue
  client_dir="$(dirname "$marker")"
  slug="$(basename "$client_dir")"
  env_file="${client_dir}/.env"
  echo "[$(date '+%Y-%m-%d %H:%M:%S')] [$slug] manage.py $CMD"
  sudo -u ubuntu bash -c "
    set -a; source '${env_file}'; set +a
    cd '${APP_DIR}'
    '${VENV_DIR}/bin/python' manage.py ${CMD}
  " || echo "[$(date '+%Y-%m-%d %H:%M:%S')] [$slug] AVISO: falha em ${CMD}"
done
EOF

chmod +x "$RUNNER"

cat <<EOF > "$CRON_FILE"
SHELL=/bin/bash
PATH=/usr/local/sbin:/usr/local/bin:/sbin:/bin:/usr/sbin:/usr/bin

# Busca automática de Notas Destinadas (SEFAZ DistribuicaoDFe) a cada 1 hora
5 * * * * root ${RUNNER} sync_dfe_automatico >> /var/log/erp_automacoes.log 2>&1

# Alerta diário de Certificados Digitais A1 vencendo (30, 15 e 5 dias) às 08:00
0 8 * * * root ${RUNNER} verificar_certificados_a1 >> /var/log/erp_automacoes.log 2>&1

# Disparo agendado da Régua de Cobrança diariamente às 08:30
30 8 * * * root ${RUNNER} disparar_regua_cobranca >> /var/log/erp_automacoes.log 2>&1
EOF

chmod 644 "$CRON_FILE"
echo ">> Automações instaladas em ${CRON_FILE} (logs em /var/log/erp_automacoes.log)."
