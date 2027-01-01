# 通过 SSH 发布观澜

本机用 Python 3、Bash、flock、Git、gzip、SSH 和支持 `prune --max-used-space` 的 Docker Buildx 构建当前 HEAD 的观澜镜像。服务器只需 Linux、Bash、flock 和 Docker，常驻一个 `guanlan-app` 容器，包含页面、API、Worker 和调度器。数据库使用已安装的 PostgreSQL。

## 首次配置

登录服务器，确认 SSH 用户在非交互会话可以执行 `sudo -n docker info`。镜像通过 SSH 标准输入传输，不能在传输中输入 sudo 密码。Docker 管理权限等同主机管理员权限，仅使用可信部署账号。

在服务器创建配置文件，已有文件直接编辑，保留原库对应的主密钥。

```bash
mkdir -p -m 700 ~/guanlan-prod
cd ~/guanlan-prod
touch .env && chmod 600 .env
vi .env
```

按 Docker env 文件格式填写，不加引号。新库可在本机 guanlan 目录用 `uv run python -m guanlan key` 生成主密钥。

```dotenv
GUANLAN_DATABASE_URL=postgresql://guanlan:替换密码@host.docker.internal:5432/guanlan
GUANLAN_MASTER_KEY=替换为主密钥
```

同机数据库使用上面的宿主机网关地址，密码中的 URL 特殊字符需百分号编码。确保目标库已创建、账号有迁移权限、PostgreSQL 监听 Docker 网关可达的地址，并仅允许所需容器网段连接。容器内的 127.0.0.1 指向容器自身。异机数据库请替换为实际内网地址。

### 生产数据目录

服务器预先创建仅部署账号可访问的 `/home/data/guanlan`（权限 700）。行情目录 `warehouse` 绑定到 `/app/data/warehouse`，属主 10001:0。部署检查实际写入权限。缺失时先创建并设置属主。

同机 PostgreSQL 16 可将 [install-pg.sh](../scripts/install-pg.sh) 上传至 `~/guanlan-prod/`。该脚本适配本机 Docker 网桥 172.17.0.1、端口 15432、账号和库名 guanlan、48 位小写十六进制密码及原有 .env。新库使用 `./install-pg.sh --init`。重建容器应先停止并移除原 PG 容器，再执行 `./install-pg.sh`，仅复用已有 `/home/data/guanlan/postgres`，挂载至 `/var/lib/postgresql/data`。外部数据库无需此脚本。

从命名卷切换时，先停止应用和数据库，保留权限离线复制两个卷到上述空目录，逐文件核对后再启动 PG 和应用。核对集群标识和业务数据后再处理旧卷。日常发布不迁移文件。

## 发布和更新

在本机仓库根目录执行，先确认目标和 SSH 主机指纹。未提交的修改不会打包。跨架构构建需要本机 Buildx 支持目标平台。

```bash
export GUANLAN_SSH_TARGET=chenkf@192.168.10.88
export GUANLAN_SSH_PORT=22
./guanlan/scripts/deploy.sh
```

首次空库发布成功后按提示执行一次初始化，交互设置工作台密码。

```bash
ssh -t -p "$GUANLAN_SSH_PORT" "$GUANLAN_SSH_TARGET" sudo docker exec -it guanlan-app python -m guanlan init
```

按提示建立 SSH 隧道并访问 http://127.0.0.1:18710 。可信局域网可用 `GUANLAN_LAN_IP=192.168.10.88 ./guanlan/scripts/deploy.sh --lan` 指定服务器监听地址，端口 8710。HTTP 无加密，优先使用隧道。

更新重复发布命令。只需重建应用容器时可执行 `GUANLAN_REUSE_IMAGE=1 ./guanlan/scripts/deploy.sh --lan`，复用服务器镜像并同时监听局域网和本机地址。新镜像加载并确认数据库可连接后，停止旧容器，临时容器执行迁移，再启动应用并检查健康。默认不备份。启用下述策略后，备份失败会重启旧容器并中止升级。迁移失败时旧服务保持停止，排除故障后重新发布。

## 空间管理

服务器无需保存源码和镜像压缩包，加载时仍需容纳新旧镜像和 Docker 解压临时空间。健康检查成功后清理带 `guanlan.deployment=production` 标签的悬空镜像。临时容器退出即删除，应用日志按 10 MB 轮转，最多 3 个文件。保留 `/home/data/guanlan` 数据目录、`~/guanlan-prod/inbox` 导入目录和配置，业务数据仍会增长。

使用同机 `guanlan-pg`（15432 端口、guanlan 用户与库名）的 NAS，在服务器执行 `touch ~/guanlan-prod/.retain-releases` 启用数据备份轮换。移除此标志可停用备份，镜像保留规则继续生效。通过本仓库脚本发布时生效，不需要定时任务。

- 升级先停旧服务，在 `~/guanlan-prod/` 生成 `pre-提交短号-时间戳` 同名的 PostgreSQL 自定义格式 `.dump`（排除 access_key 内容）和行情目录 `.tar`。读取检查后生成 `.sha256`。主密钥另行保管。恢复时先核对校验清单，数据库用 pg_restore 恢复到空库，行情包解到空仓库目录，保持 UID 10001 可读写。
- 新服务健康检查成功后保留最新一组完整且通过校验的数据库与行情备份，跳过散件、无校验清单和校验异常的文件。升级失败时不轮换，迁移后不自动回滚。

[空间管理脚本](../scripts/release_space.sh)在正常构建发布时执行以下操作。

- 首次创建 `guanlan-release` 专用构建器，使用 docker-container 驱动，需要拉取 BuildKit 镜像。后续构建可复用已安装依赖等中间结果。用户主目录下的临时元数据和构建日志随脚本退出清理。
- 本地保留 `guanlan-app:production`。NAS 换版时将旧镜像标为 `before-镜像短号-时间戳`，保留当前与上一不同版本。同镜像重启保留原回滚点。仅轮换带观澜生产标签的 `guanlan-app` 版本标签（8 或 40 位十六进制、旧版及新版 `before-` 标签）。手工保留请使用其他命名。
- 健康检查通过后对专用构建器按 5 GB 目标回收缓存。构建中的峰值和仍在使用的层可能超过目标。默认构建器的历史共享缓存保持原样。复用 NAS 镜像时跳过本地构建与清理。
- 发布前后输出两端 Docker 整机分类占用。旧标签移除数量、悬空镜像回收量和 BuildKit 缓存回收量分别报告。共享层、其他项目和同期写入都会影响大小，不能把整机差值等同于观澜回收量。清理告警不会回滚已健康的应用。
- 本地执行 `docker buildx du --builder guanlan-release` 查看专用缓存。构建器容器及其缓存卷会保留，禁止通过清理全部卷释放空间。

在服务器检查日志和占用。

```bash
sudo docker logs --tail 100 guanlan-app
sudo docker system df
```
