# 行情与指标文件仓库

## 范围

迁移 020 把十项数据从原表按证券和日期导出，行数校验通过后清空并重命名原表为 `template_*`。模板只提供字段、约束、默认值和索引。其他 95 项，包括行情快照、盘口快照和复权因子，仍写 PostgreSQL。采集频率、授权和快照覆盖规则保持不变。

| 证券内分区 | 数据集 |
| --- | --- |
| 年 | 日线、技术指标、筹码分布 |
| 月 | 分钟、港股分钟、盘前分钟、逐笔成交、分时成交明细、盘口档位、集合竞价 |

[warehouse.py](../../backend/src/guanlan/warehouse.py) 通过 `parquet_store` 中的库标识隔离不同仓库。部署参数 `GUANLAN_WAREHOUSE_DIR` 默认指向工作目录下的 `data/warehouse`，生产环境建议配置独立绝对路径，仅允许运行账号访问。迁移、API、后台任务必须共享同一目录，禁止多个独立恢复副本共用同一路径。Compose 在 migrate 和 api 间共享 warehouse 卷。

## 读写与故障

- `parquet_file` 按逻辑表、证券、分区起始日唯一，记录文件 ID、SHA-256、行数、大小、最新业务日和修改时间。文件为 ZSTD 压缩的 Parquet。日期、时间、整数使用原生类型。无定长约束的 PostgreSQL numeric 以十进制文本保留精度，直接用 DuckDB 分析需按口径转 DECIMAL，JSON 按文本往返。
- 数据浏览先按任务授权证券和日期选择清单，再由 DuckDB 按市场、日期和采集对象筛选分页。跨表查询和增量合并通过 Settings.db() 返回的连接执行。连接按内部 SQL 引用创建事务临时表，DuckDB 读文件后通过 COPY 载入，增量采集限定证券与涉及的日期分区。未指定范围的关联查询可能装载完整数据集，需要预留临时磁盘。不能绕过连接直接对模板写入。
- 参考 daily_stock_analysis 的 [save_daily_data](https://github.com/ZhuLinsen/daily_stock_analysis/blob/5c1671db/src/storage.py#L4270) 按证券和交易日批量合并。保留观澜的单位与分母成组更新、跨源非空补充规则。变动触发器标记受影响分区，提交前只重写这些分区，文件先落盘，再在业务事务中切换清单和水位。并发覆盖同一旧文件时后提交者失败，需重跑对应任务。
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
