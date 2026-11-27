#!/usr/bin/env bash
# Генерирует случайные секреты в k8s/secrets/generated/*.env (в Git не попадают). Повторный запуск не перезаписывает
# существующие файлы (иначе пароли разойдутся с уже созданными БД); --force — перезаписать.
. "$(dirname "$0")/common.sh"
DIR="$ROOT/k8s/secrets/generated"
mkdir -p "$DIR"
rnd() { python3 -c "import secrets,sys; print(secrets.token_hex(int(sys.argv[1])))" "$1" 2>/dev/null || openssl rand -hex "$1"; }
put() {  # файл ключ значение
  local f="$DIR/$1.env"
  if [[ -f "$f" && "${FORCE:-}" != 1 ]]; then echo "  есть: $f"; return; fi
  printf '%s=%s\n' "$2" "$3" > "$f"; chmod 600 "$f"; echo "  создан: $f"
}
[[ "${1:-}" == "--force" ]] && FORCE=1
step "Секреты EventHub"
if [[ ! -f "$DIR/shared.env" || "${FORCE:-}" == 1 ]]; then
  printf 'JWT_SECRET=%s\nREDIS_PASSWORD=%s\n' "$(rnd 32)" "$(rnd 16)" > "$DIR/shared.env"; chmod 600 "$DIR/shared.env"; echo "  создан: $DIR/shared.env"
else echo "  есть: $DIR/shared.env"; fi
put admin ADMIN_PASSWORD "${ADMIN_PASSWORD:-Adm-$(rnd 6)}"
for db in $DBS; do put "$db-db" DATABASE_PASSWORD "$(rnd 16)"; done
echo
echo "Администратор: admin@eventhub.local / $(cut -d= -f2- "$DIR/admin.env")"
