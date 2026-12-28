#!/usr/bin/env bash
# 从本机发送已提交的观澜源码。远端使用固定项目名，使不同发布目录复用同一组卷。
set -euo pipefail

deploy_remote() {
  umask 077
  export GUANLAN_BIND_IP=$1
  cd "$HOME/guanlan-prod"
  [[ $2 =~ ^release\.[a-zA-Z0-9]+$ && -f $2/.deploy-managed && ! -L $2 ]] || exit 2
  release=$PWD/$2
  builder=
  # 清理本次失败的上传。已切换到 current 的目录需保留以便排查启动故障。
  cleanup_release() {
    if [[ -n $builder ]]; then
      docker buildx rm "$builder" || echo "请检查构建器 $builder" >&2
    fi
    if [[ ! $release -ef $HOME/guanlan-prod/current ]]; then
      rm -rf -- "$release"
    fi
  }
  trap cleanup_release EXIT
  exec 9>.deploy.lock
  flock -n 9 || { echo "已有发布正在执行" >&2; exit 1; }
  previous=$(readlink current || true)
  mkdir -p inbox
  docker compose version
  volumes=$(docker volume ls --format '{{.Name}}')
  if [[ ! -f .env ]]; then
    if grep -Eq '^guanlan-prod_(pgdata|warehouse)$' <<<"$volumes"; then
      echo "已有数据卷，请先恢复 ~/guanlan-prod/.env" >&2
      exit 1
    fi
    python3 "$release/scripts/init_env.py"
  fi
  cd "$release"
  ln -s ../inbox inbox
  ln -s ../.env .env
  compose() { docker compose -p guanlan-prod -f compose.yaml "$@"; }
  compose config -q
  # 独立构建器随发布销毁，避免清理共用 Docker 主机上其他项目的缓存。
  builder=$(docker buildx create --driver docker-container)
  docker buildx build --builder "$builder" --load --label guanlan.ssh-project=guanlan-prod \
    -t guanlan-prod-api:latest -t guanlan-prod-migrate:latest .
  docker buildx rm "$builder"
  builder=
  compose up -d --wait --no-recreate db
  compose stop api
  compose up -d --no-build --force-recreate --no-deps migrate
  migration=$(compose ps -aq migrate)
  [[ $(docker wait "$migration") == 0 ]] || { compose logs migrate; exit 1; }
  compose up -d --no-build --no-deps --force-recreate api
  ln -sfnT "$release" ../current
  # 只删除脚本标记的上一版；旧版脚本创建的目录或个人目录保持原样。
  if [[ ${previous##*/} =~ ^release\.[a-zA-Z0-9]+$ &&
        ${previous%/*} == "$HOME/guanlan-prod" && $previous != "$release" &&
        ! -L $previous && -f $previous/.deploy-managed ]]; then
    rm -rf -- "$previous"
  fi
  docker image prune -f --filter 'label=guanlan.ssh-project=guanlan-prod' || echo "旧镜像清理失败" >&2
  for attempt in {1..30}; do
    if compose exec -T api python -c 'import json,urllib.request; assert json.load(urllib.request.urlopen("http://127.0.0.1:8710/health",timeout=3))["status"]=="ok"' 2>/dev/null; then
      owners=$(compose exec -T db psql -U guanlan -d guanlan -Atc 'SELECT count(*) FROM owner_account')
      if [[ $owners == 0 ]]; then
        compose exec api python -m guanlan init
      fi
      echo "观澜已启动，监听 $GUANLAN_BIND_IP:8710"
      return
    fi
    sleep 2
  done
  compose logs --tail 30 api >&2
  exit 1
}

if [[ ${1:-} == --remote ]]; then
  deploy_remote "$2" "$3"
  exit
fi

target=${GUANLAN_SSH_TARGET:-192.168.10.88}
port=${GUANLAN_SSH_PORT:-22}
bind=127.0.0.1
case ${1:-} in
  --lan) bind=${GUANLAN_LAN_IP:-192.168.10.88}
    [[ $bind =~ ^[0-9]{1,3}(\.[0-9]{1,3}){3}$ ]] || exit 2 ;;
  --help|-h) echo "GUANLAN_SSH_TARGET=用户@192.168.10.88 GUANLAN_SSH_PORT=22 $0 [--lan]"; exit ;;
  "") ;;
  *) echo "参数错误，使用 --help 查看用法" >&2; exit 2 ;;
esac
[[ $# -le 1 && $target != -* && $port =~ ^[0-9]{1,5}$ && 10#$port -ge 1 && 10#$port -le 65535 ]] || exit 2
cd "$(dirname "$0")/.."
commit=$(git rev-parse HEAD)
echo "发布 $commit 到 $target"
release=$(git -C .. archive "$commit:guanlan" | ssh -p "$port" "$target" '
  set -eu
  umask 077
  mkdir -p ~/guanlan-prod
  cd ~/guanlan-prod
  dir=$(mktemp -d release.XXXXXXXX)
  if tar -xf - -C "$dir" && touch "$dir/.deploy-managed"; then
    echo "$dir"
  else
    rm -rf -- "$dir"
    exit 1
  fi')
[[ $release =~ ^release\.[a-zA-Z0-9]+$ ]] || exit 1
ssh -t -p "$port" "$target" "cd ~/guanlan-prod/$release && bash scripts/deploy.sh --remote $bind $release"
if [[ $bind == 127.0.0.1 ]]; then
  echo "建立隧道后访问 http://127.0.0.1:18710"
  echo "ssh -p $port -N -L 18710:127.0.0.1:8710 $target"
else
  echo "访问 http://$bind:8710"
fi
