# 通过 SSH 发布观澜

本机需要 Bash、Git 和 SSH。Linux 服务器需要 Bash、tar、flock、Python 3、Docker 和支持 `up --wait` 的 Compose v2 或更高版本。SSH 用户需能直接运行 Docker，并能拉取镜像和安装构建依赖。请先核对服务器 SSH 主机指纹。

在仓库根目录运行，用户名、端口按实际修改。首次在终端交互设置工作台密码。

```bash
export GUANLAN_SSH_TARGET=chenkf@192.168.10.88
export GUANLAN_SSH_PORT=22
./guanlan/scripts/deploy.sh
```

默认使用当前 SSH 用户、192.168.10.88 和端口 22。按脚本输出建立隧道，保持终端开启，访问 http://127.0.0.1:18710 。若已在可信局域网限制来源，可在发布时加 `--lan`，直接访问 http://192.168.10.88:8710 。HTTP 无加密，优先使用隧道。其他服务器同时设置 GUANLAN_LAN_IP。每次发布都要指定所需模式。

只发送 HEAD 中的 guanlan 文件。远端独立 Compose 项目 `guanlan-prod` 不接管其他部署，不迁移开发库。首次生成的 `~/guanlan-prod/.env` 需另行安全备份。导入文件放在同级 inbox 目录。

更新时再次运行同一命令。构建完成后停止已有 API，备份数据库和行情至同级 backups 子目录，再迁移并启动服务。备份排除会话和令牌。请预留足够空间，定期转存备份和清理不用的 release 目录，保留 current 指向的版本。停服后的失败可能使服务保持停止，请检查错误和备份完整性后重试。远端查看日志可执行

```bash
cd ~/guanlan-prod/current
docker compose -p guanlan-prod logs --tail 100 api migrate
```
