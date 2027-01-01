# 发布脚本的本地和 NAS 共用函数。远端只传递前两个函数，以 remote_docker 执行。
# 占用来自 Docker 引擎，含同机其他项目，不能按标签显示大小直接相加。
release_usage() {
  local side=$1 when=$2 cli=$3
  echo "$side $when Docker 空间（整机）" >&2
  "$cli" system df --format '{{.Type}} {{.Size}}' >&2 ||
    echo "$side 空间统计不可用" >&2
}

# 仅移除观澜受管版本标签，回滚版本与备份开关相互独立。
release_images() {
  local cli=$1 keep=$2 tag tags count=0
  tags=$("$cli" image ls --filter label=guanlan.deployment=production --format '{{.Repository}}:{{.Tag}}') ||
    { echo "无法读取镜像清单，跳过轮换" >&2; return 0; }
  while read -r tag; do
    [[ $tag =~ ^guanlan-app:([0-9a-f]{8}|[0-9a-f]{40}|before-[0-9a-f]{8}(-[0-9]{14})?)$ ]] || continue
    [[ $tag != "$keep" ]] || continue
    if "$cli" image rm "$tag"; then
      count=$((count+1))
    else
      echo "保留未能清理的镜像 $tag" >&2
    fi
  done <<< "$tags"
  echo "已移除 $count 个观澜旧版本标签，以下为悬空镜像回收结果"
  "$cli" image prune -f --filter label=guanlan.deployment=production ||
    echo "观澜悬空镜像清理失败" >&2
}

# 显式指定专用构建器，不切换用户默认构建器，也不回退到共享缓存。
prepare_builder() {
  if ! docker buildx inspect "$builder" >/dev/null 2>&1; then
    docker buildx create --name "$builder" --driver docker-container >/dev/null
  fi
  docker buildx inspect "$builder" | grep -Eq '^Driver:[[:space:]]+docker-container[[:space:]]*$' ||
    { echo "观澜构建器类型不匹配，停止发布" >&2; return 1; }
  docker buildx prune --help | grep -q -- '--max-used-space' ||
    { echo "本机 Buildx 需要支持 --max-used-space" >&2; return 1; }
}

# 元数据缺少配置摘要时，仅读取本次构建输出。旧 Docker 加载镜像可能返回配置摘要。
release_config_digest() {
  python3 - "$1" "$2" "$3" <<'PY'
import json
import re
import sys
from pathlib import Path

metadata, log, local = sys.argv[1:]
data = json.loads(Path(metadata).read_text())
config = data.get("containerimage.config.digest")
if not config:
    matches = set(re.findall(r"exporting config (sha256:[0-9a-f]{64})\b", Path(log).read_text(errors="replace")))
    if len(matches) == 1:
        config = matches.pop()
if not config or local not in (config, data.get("containerimage.digest")):
    sys.exit("本次构建摘要缺失或与本地镜像不一致，停止发布")
print(config)
PY
}

# 只在 NAS 已健康时执行。输出 BuildKit 实际回收量，活跃空间可能暂时超过目标。
finish_local_release() {
  release_images docker ""
  echo "观澜构建缓存回收结果（目标 5 GB）"
  docker buildx prune --builder "$builder" --max-used-space 5GB --force ||
    echo "观澜缓存回收失败，未清理共享构建器" >&2
  echo "观澜构建缓存（发布后）"
  docker buildx du --builder "$builder" | tail -n 3 || echo "缓存统计不可用" >&2
  release_usage 本地 发布后 docker
}
