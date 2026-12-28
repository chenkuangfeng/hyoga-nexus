#!/usr/bin/env bash
# 在默认 Docker 网桥上为观澜初始化独立 PostgreSQL，不覆盖现有配置或数据。
set -euo pipefail
umask 077
cd "$HOME/guanlan-prod"
exec 9>.deploy.lock
flock -n 9 || { echo "已有发布正在执行" >&2; exit 1; }
root=/home/data/guanlan
[[ -d $root && ! -L $root && -O $root && ! -L $root/postgres ]] || exit 1
# 默认仅允许复用已初始化的 16 版集群，避免路径错误时悄悄新建空库。
if [[ ${1:-} == --init ]]; then
  volumes=$(sudo -n docker volume ls -q)
  if [[ -e $root/postgres ]] || grep -qx guanlan_pg16 <<<"$volumes"; then
    echo "检测到已有数据，请先确认迁移状态" >&2
    exit 1
  fi
  mkdir -m 700 "$root/postgres"
elif [[ $# == 0 ]]; then
  sudo -n docker run --rm --mount "type=bind,src=$root/postgres,dst=/pg,readonly" postgres:16-alpine \
    sh -ec 'test "$(cat /pg/PG_VERSION)" = 16 && test -s /pg/global/pg_control'
else
  exit 2
fi
gateway=$(sudo -n docker network inspect bridge -f '{{(index .IPAM.Config 0).Gateway}}')
[[ $gateway == 172.17.0.1 ]] || { echo "网桥地址已变化，请检查"; exit 1; }
containers=$(sudo -n docker ps -a --format '{{.Names}}')
if grep -qx guanlan-pg <<<"$containers"; then
  echo "已有容器，请检查，未覆盖"
  exit 1
fi
[[ -z $(ss -H -lnt 'sport = :15432') ]] || exit 1
password=$(sed -nE 's|^GUANLAN_DATABASE_URL=postgresql://guanlan:([0-9a-f]{48})@host\.docker\.internal:15432/guanlan$|\1|p' .env)
[[ $password =~ ^[0-9a-f]{48}$ ]] && grep -Eq '^GUANLAN_MASTER_KEY=[A-Za-z0-9_-]{43}=$' .env || { echo "配置不匹配"; exit 1; }
tmp=$(mktemp)
trap 'rm -f "$tmp"' EXIT
printf 'POSTGRES_PASSWORD=%s\n' "$password" > "$tmp"
sudo -n docker run -d --name guanlan-pg --restart unless-stopped \
  --env-file "$tmp" -e POSTGRES_DB=guanlan -e POSTGRES_USER=guanlan \
  --log-driver json-file --log-opt max-size=5m --log-opt max-file=3 \
  --mount "type=bind,src=$root/postgres,dst=/var/lib/postgresql/data" -p "$gateway:15432:5432" \
  --health-cmd='pg_isready -h 127.0.0.1 -U guanlan -d guanlan' \
  --health-interval=15s --health-timeout=5s --health-retries=5 postgres:16-alpine
for i in {1..45}; do
  if sudo -n docker exec guanlan-pg pg_isready -h 127.0.0.1 -U guanlan -d guanlan >/dev/null; then
    printf '%s\n' "$password" | sudo -n docker run --rm -i --add-host host.docker.internal:host-gateway postgres:16-alpine \
      sh -ec 'read -r PGPASSWORD; export PGPASSWORD; psql -h host.docker.internal -p 15432 -U guanlan -d guanlan -c "SELECT current_database(), version()"'
    echo "观澜 PostgreSQL 已就绪"
    exit 0
  fi
  sleep 2
done
echo "启动超时，请检查 sudo -n docker logs guanlan-pg" >&2
exit 1
