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

  # 仅管理明确启用策略的 NAS。备份清单最后发布，散件不计入保留数。
  retention=0
  if [[ -f .retain-releases && -n $old ]]; then
    retention=1
    stamp=$(date +%Y%m%d%H%M%S)
    backup="pre-$3-$stamp"
    previous=$(remote_docker inspect -f '{{.Image}}' "$old")
    [[ $previous =~ ^sha256:[0-9a-f]{64}$ && $3 =~ ^[0-9a-f]{8}$ ]]
    # 仅适用于 install-pg.sh 部署，避免误备份其他数据库。
    grep -Eq '^GUANLAN_DATABASE_URL=postgresql://guanlan:[^@]+@host[.]docker[.]internal:15432/guanlan$' .env
    [[ $(remote_docker port guanlan-pg 5432/tcp) == *:15432 ]]
    for ext in dump tar sha256; do
      [[ ! -e $backup.$ext && ! -L $backup.$ext ]] || exit 1
    done
  fi

  backup_release() (
    set -euo pipefail
    tmp=$(mktemp -d .backup.XXXXXXXX)
    trap 'rm -f -- "$tmp/db" "$tmp/warehouse" "$tmp/sums"; rmdir "$tmp"' EXIT
    remote_docker exec guanlan-pg pg_dump -U guanlan -Fc --no-owner --exclude-table-data=access_key guanlan > "$tmp/db"
    remote_docker exec -i guanlan-pg pg_restore -f /dev/null < "$tmp/db"
    remote_docker run --rm --network none --mount type=bind,src=/home/data/guanlan/warehouse,dst=/data,readonly \
      --entrypoint tar "$previous" -C /data -cf - . > "$tmp/warehouse"
    tar tf "$tmp/warehouse" >/dev/null
    mv "$tmp/db" "$backup.dump"
    mv "$tmp/warehouse" "$backup.tar"
    sha256sum "$backup.dump" "$backup.tar" > "$tmp/sums"
    mv "$tmp/sums" "$backup.sha256"
    echo "备份完成 $backup"
  )

  rotate_releases() {
    local file base tag
    # 新组在轮换时仍须完整，校验失败保留所有旧组。
    sha256sum -c "$backup.sha256" || return 0
    # 按文件名末尾的时间戳倒序。只允许清单精确对应本组的两个普通文件。
    for file in $(printf '%s\n' pre-*.sha256 | grep -E '^pre-[0-9a-f]{8}-[0-9]{14}\.sha256$' | sort -t- -k3,3r); do
      base=${file%.sha256}
      [[ -f $file && ! -L $file && -f $base.dump && ! -L $base.dump && -f $base.tar && ! -L $base.tar ]] || continue
      [[ $(sha256sum "$base.dump" "$base.tar") == "$(cat "$file")" ]] || {
        echo "保留校验异常的备份 $base" >&2
        continue
      }
      if [[ ${base##*-} < $stamp ]]; then
        rm -- "$base.dump" "$base.tar" "$file" || echo "备份清理失败 $base" >&2
      fi
    done
    [[ -n ${rollback:-} ]] || return 0
    while read -r tag; do
      [[ $tag =~ ^guanlan-app:before-[0-9a-f]{8}(-[0-9]{14})?$ && $tag != "$rollback" ]] || continue
      remote_docker image rm "$tag" || echo "保留未能清理的镜像 $tag" >&2
    done < <(remote_docker image ls --filter "label=$label=production" --format '{{.Repository}}:{{.Tag}}')
  }

  # 旧容器在新镜像加载和数据库连通性检查期间继续运行。
  prune_images() {
    remote_docker image prune -f --filter "label=$label=production" ||
      echo "观澜悬空镜像清理失败" >&2
  }
  if [[ $2 != reuse ]]; then
    remote_docker load
  fi
  current=$(remote_docker image inspect -f '{{.Id}}' "$image")
  [[ $2 == reuse || $current == "$2" || $current == "$4" ]] || exit 1
  if ((retention)) && [[ $previous != "$current" ]]; then
    rollback="guanlan-app:before-$3-$stamp"
    remote_docker tag "$previous" "$rollback"
  fi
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
    if ((retention)); then
      # 单独执行以保留 errexit，只有迁移前的备份失败才安全重启旧服务。
      trap 'remote_docker start "$old" || true' EXIT
      backup_release
      trap - EXIT
    fi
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
      if ((retention)); then rotate_releases; fi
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
  run_remote "$bind" reuse "${commit:0:8}" reuse </dev/null
else
  image=guanlan-app:production
  metadata=$(mktemp)
  trap 'rm -f "$metadata"' EXIT
  git -C .. archive "$commit:guanlan" |
    docker buildx build --platform "$platform" --load --metadata-file "$metadata" --label guanlan.deployment=production -t "$image" -
  image_id=$(docker image inspect -f '{{.Id}}' "$image")
  [[ $image_id =~ ^sha256:[0-9a-f]{64}$ ]] || exit 1
  # 旧版 Docker load 报告配置摘要，新版可能报告清单摘要。
  config_id=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["containerimage.config.digest"])' "$metadata")
  [[ $config_id =~ ^sha256:[0-9a-f]{64}$ ]] || exit 1
  docker save "$image" | gzip -1 | run_remote "$bind" "$image_id" "${commit:0:8}" "$config_id"
  # 本地只构建 production，替换标签后旧版变为悬空镜像。
  docker image prune -f --filter "label=guanlan.deployment=production" ||
    echo "本机观澜旧镜像清理失败" >&2
fi
echo "首次部署请初始化账号：ssh -t -p $port $target sudo docker exec -it guanlan-app python -m guanlan init"
if [[ $bind == 127.0.0.1 ]]; then
  echo "建立隧道后访问 http://127.0.0.1:18710"
  echo "ssh -p $port -N -L 18710:127.0.0.1:8710 $target"
else
  echo "访问 http://$bind:8710"
fi
