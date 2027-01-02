# 行情与指标文件仓库

## 范围

12 项采集数据和技术评分仅存于 Parquet。迁移 020 从原表导出，021 锁定全部模板，确认无数据后删除模板及其附属对象、旧视图 `current_bar` 和变动触发函数。出现 `nonempty_template_*` 时先保护现场并核对误写数据；不会强制清空或级联删除其他依赖。回退到 020 重建空结构，回退到 019 按文件清单恢复原表。迁移 024 将估值、交易状态、技术评分按年导出，核对分区和整表行数后删除原表。回退至 023 时按清单恢复三表。其他 89 项包括行情快照、盘口快照和复权因子仍写 PostgreSQL。

| 证券内分区 | 数据集 |
| --- | --- |
| 年 | 日线、技术指标、筹码分布、估值、交易状态、技术评分 |
| 月 | 分钟、港股分钟、盘前分钟、逐笔成交、分时成交明细、盘口档位、集合竞价 |

[warehouse.py](../../backend/src/guanlan/warehouse.py) 通过 `parquet_store` 中的库标识隔离不同仓库。部署参数 `GUANLAN_WAREHOUSE_DIR` 默认指向工作目录下的 `data/warehouse`，生产环境建议配置独立绝对路径，仅允许运行账号访问。迁移、API、后台任务必须共享同一目录，禁止多个独立恢复副本共用同一路径。Compose 在 migrate 和 api 间共享 warehouse 卷。

若 `parquet_store` 行缺失，首次以默认读已提交事务打开仓库时会加锁复查。空文件清单生成新的独立标识，不扫描或删除旧文件。有清单时按文件 ID、大小和 SHA-256 核对目录，只有唯一完整匹配才恢复原标识。首次校验可能耗时。多个标识、多个匹配或无匹配时停止，核对仓库挂载、数据库与同批备份，勿清空清单或手工填随机标识。固定快照不执行修复，仓库清理要求已有唯一标识。

## 交易状态年度文件

交易状态与日线共用单股年度发布逻辑。每个证券每年独占一个有效文件，修改与删除仅核对该分区版本。采集批次大小不影响文件归属。

迁移 053 需停写并预留拆分空间。迁移锁定清单，逐股拆分已有共享文件、校验行数并恢复文件唯一约束，已有单股文件保持不变。旧文件由仓库清理流程回收。回退到 052 后仍可读取单股文件。

## 读写与故障

- `parquet_file` 按逻辑表、证券、分区起始日唯一，记录文件 ID、SHA-256、行数、大小、最新业务日和修改时间。文件为 ZSTD 压缩的 Parquet。日期、时间、整数使用原生类型。无定长约束的 PostgreSQL numeric 以十进制文本保留精度，直接用 DuckDB 分析需按口径转 DECIMAL，JSON 按文本往返。
- `Settings.db()` 返回的连接只将普通 `execute` 发往 PostgreSQL。十三项逻辑名称在 PostgreSQL 中没有常驻或临时关系。使用 `facts` 按证券和日期筛选文件清单，DuckDB 直接执行查询。使用 `merge` 批量写入、`remove` 清理单股。Python 字段契约来自 `COLUMNS` 和采集字典。清单、任务、水位、计数和记录编号序列保留在 PostgreSQL。
- 跨库存取只组合必要结果。例如先取授权证券和交易日历，再关联 DuckDB 返回的行情摘要或缺失日期。指标与选股共享 DuckDB 窗口计算，均线及布林带只使用已完成的历史窗口，MACD、KDJ、RSI 和筹码通过 DuckDB 注册的 Python 函数复用递推规则。
- 参考 daily_stock_analysis 的 [save_daily_data](https://github.com/ZhuLinsen/daily_stock_analysis/blob/5c1671db/src/storage.py#L4270) 按证券和交易日批量合并。保留观澜的单位与分母成组更新、跨源非空补充规则。DuckDB 只在写入时加载受影响分区，由 MERGE 返回实际变更的记录，提交前只重写这些分区，文件先落盘，再在业务事务中切换清单和水位。并发覆盖同一旧文件时后提交者失败，需重跑对应任务。
- 回滚或删除后旧文件不再参与新查询。运行 `uv run --locked python -m guanlan vacuum-parquet` 等待在途读写结束，清理当前仓库无引用的文件。清理前旧文件仍占磁盘，彻底删除个人记录后应执行此命令。数据监控统计有效文件容量，数据库容量只计 PostgreSQL。

## 备份与恢复

本机按 [README](../../README.md#备份与恢复) 停写后操作。脚本从 dump 读取清单，复制被引用的文件并核验摘要，目标仓库 ID 已存在时拒绝覆盖。旧版 dump 无清单，恢复后运行迁移。若恢复文件后 pg_restore 失败，重试应使用新的空目录。

Compose 在观澜目录停写后，保持 db 运行，使用受保护的新备份目录。恢复时使用全新的空卷与原主密钥，先启动 db 并等待就绪，再恢复数据库和文件，最后启动服务。

```sh
# 导出
umask 077
docker compose stop api
docker compose exec -T db pg_dump -U guanlan -Fc --exclude-table-data=access_key guanlan > guanlan.dump
docker compose run --rm --no-deps -T migrate tar -C /app/data/warehouse -cf - . > warehouse.tar

# 新环境恢复
docker compose exec -T db pg_restore --single-transaction -U guanlan -d guanlan < guanlan.dump
docker compose run --rm --no-deps -T migrate tar -C /app/data/warehouse -xf - < warehouse.tar
docker compose up -d
```

卷备份会包含未清理的旧文件。备份与主密钥分开安全保管。
