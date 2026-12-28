#!/usr/bin/env bash
# 仅本机构建。远端脚本通过命令参数传递，标准输入留给压缩镜像。
set -euo pipefail

deploy_remote() {
  set -euo pipefail
  umask 077
  cd "$HOME/guanlan-prod"
  exec 9>.deploy.lock
  flock -n 9 || { echo "已有发布正在执行" >&2; exit 1; }
  grep -q '^GUANLAN_DATABASE_URL=postgresql://' .env &&
    grep -q '^GUANLAN_MASTER_KEY=.' .env || {
      echo "请在 ~/guanlan-prod/.env 配置生产数据库和主密钥" >&2
      exit 1
    }
  remote_docker() { sudo -n docker "$@"; }
  remote_docker info >/dev/null
  name=guanlan-app
  image=guanlan-app:production
  label=guanlan.deployment
  old=$(remote_docker ps -aq --filter "name=^/${name}$")
  if [[ -n $old ]]; then
    [[ $(remote_docker inspect -f '{{index .Config.Labels "guanlan.deployment"}}' "$old") == production ]] ||
      { echo "同名容器不属于本脚本" >&2; exit 1; }
  fi
  if [[ -n $(remote_docker ps -q --filter label=com.docker.compose.project=guanlan-prod --filter label=com.docker.compose.service=api) ]]; then
    echo "请先停用旧版 Compose API" >&2
    exit 1
  fi
  if [[ $1 == check ]]; then
    remote_docker version --format '{{.Server.Os}}/{{.Server.Arch}}'
    return
  fi

  # 旧容器在新镜像加载和数据库连通性检查期间继续运行。
  prune_images() {
    remote_docker image prune -f --filter "label=$label=production" ||
      echo "观澜悬空镜像清理失败" >&2
  }
  prune_images
  if [[ $2 != reuse ]]; then
    remote_docker load
  fi
  [[ $2 == reuse || $(remote_docker image inspect -f '{{.Id}}' "$image") == "$2" ]] || exit 1
  mkdir -p -m 755 inbox
  opts=(--env-file "$PWD/.env" --add-host host.docker.internal:host-gateway
        --mount type=bind,src=/home/data/guanlan/warehouse,dst=/app/data/warehouse -v "$PWD/inbox:/app/inbox:ro")
  remote_docker run --rm "${opts[@]}" "$image" python -c '
from tempfile import TemporaryFile
from cryptography.fernet import Fernet
from guanlan.config import Settings
cfg = Settings()
Fernet(cfg.master_key.get_secret_value())
with TemporaryFile(dir=cfg.warehouse_dir):
    pass
with cfg.db() as db:
    db.execute("SELECT 1")'
  if [[ -n $old ]]; then
    remote_docker stop -t 300 "$old"
  fi
  remote_docker run --rm "${opts[@]}" "$image" alembic upgrade head
  if [[ -n $old ]]; then
    remote_docker rm "$old"
  fi
  ports=(-p 127.0.0.1:8710:8710)
  if [[ $1 != 127.0.0.1 ]]; then ports+=(-p "$1:8710:8710"); fi
  remote_docker run -d --name "$name" --restart unless-stopped --stop-timeout 300 \
    --log-driver json-file --log-opt max-size=10m --log-opt max-file=3 \
    "${ports[@]}" "${opts[@]}" "$image"
  for attempt in {1..30}; do
    if remote_docker exec "$name" python -c '
import json, urllib.request
with urllib.request.urlopen("http://127.0.0.1:8710/health", timeout=3) as response:
    raise SystemExit(json.load(response)["status"] != "ok")' 2>/dev/null; then
      prune_images
      echo "观澜已启动，监听 $1:8710"
      return
    fi
    sleep 2
  done
  remote_docker logs --tail 30 "$name" >&2
  exit 1
}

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
# 用单引号保护远端 Bash 函数内容，避免 SSH 登录 shell 展开变量。
run_remote() {
  local script
  script="$(declare -f deploy_remote)"$'\n''deploy_remote "$@"'
  ssh -p "$port" "$target" "bash -c '${script//\'/\'\\\'\'}' deploy $*"
}

platform=$(run_remote check </dev/null)
[[ $platform =~ ^linux/[a-z0-9_]+$ ]] || { echo "无法识别远端架构 $platform" >&2; exit 1; }
if [[ ${GUANLAN_REUSE_IMAGE:-0} == 1 ]]; then
  echo "复用服务器现有镜像 guanlan-app:production"
  run_remote "$bind" reuse </dev/null
else
  image=guanlan-app:production
  git -C .. archive "$commit:guanlan" |
    docker buildx build --platform "$platform" --load --label guanlan.deployment=production -t "$image" -
  image_id=$(docker image inspect -f '{{.Id}}' "$image")
  [[ $image_id =~ ^sha256:[0-9a-f]{64}$ ]] || exit 1
  docker save "$image" | gzip -1 | run_remote "$bind" "$image_id"
fi
echo "首次部署请初始化账号：ssh -t -p $port $target sudo docker exec -it guanlan-app python -m guanlan init"
if [[ $bind == 127.0.0.1 ]]; then
  echo "建立隧道后访问 http://127.0.0.1:18710"
  echo "ssh -p $port -N -L 18710:127.0.0.1:8710 $target"
else
  echo "访问 http://$bind:8710"
fi
