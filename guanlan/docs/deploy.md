# 通过 SSH 发布观澜

本机需要 Bash、Git 和 SSH。Linux 服务器需要 Bash、tar、flock、Python 3、Docker、Buildx 和支持 `up --wait` 的 Compose v2 或更高版本。SSH 用户需能直接运行 Docker，并能拉取镜像和安装构建依赖。请先核对服务器 SSH 主机指纹。

在仓库根目录运行，用户名、端口按实际修改。首次在终端交互设置工作台密码。

```bash
export GUANLAN_SSH_TARGET=chenkf@192.168.10.88
export GUANLAN_SSH_PORT=22
./guanlan/scripts/deploy.sh
```

默认使用当前 SSH 用户、192.168.10.88 和端口 22。按脚本输出建立隧道，保持终端开启，访问 http://127.0.0.1:18710 。若已在可信局域网限制来源，可在发布时加 `--lan`，直接访问 http://192.168.10.88:8710 。HTTP 无加密，优先使用隧道。其他服务器同时设置 GUANLAN_LAN_IP。每次发布都要指定所需模式。

只发送 HEAD 中的 guanlan 文件。远端独立 Compose 项目 `guanlan-prod` 不接管其他部署，不迁移开发库。首次生成的 `~/guanlan-prod/.env` 需另行安全备份。导入文件放在同级 inbox 目录。

更新时再次运行同一命令。API 和迁移共用一次构建。临时构建器在构建后移除，每次重新下载依赖，构建期间仍需临时空间。切换版本后清理上一份带 `.deploy-managed` 标记的源码和本项目带标签的悬空镜像，不清理其他项目或历史备份。

发布时停止 API 后直接迁移，**不自动备份数据库或行情**。迁移失败可能保持停服，无法靠发布脚本回滚数据。数据卷和运行日志仍会增长。旧脚本遗留的目录、异常中断的上传及缓存可能需要单独检查。登录服务器后可查看占用。

```bash
du -sh ~/guanlan-prod/*
docker system df
```

远端查看日志可执行

```bash
cd ~/guanlan-prod/current
docker compose -p guanlan-prod logs --tail 100 api migrate
```
