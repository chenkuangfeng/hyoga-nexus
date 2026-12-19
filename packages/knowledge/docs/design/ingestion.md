# 解析、图库与 FAQ 导入

## 解析引擎配置与探测

`nexus_knowledge.ingest.engines` 注册外部引擎的实际调用与可用性探测，`nexus_platform.knowledge.parsers` 负责空间配置、
权限、脱敏和目录合并。`engine_list()` 只根据必填配置判断“是否已填写”；`checked_engine_list()` 在此之上按需调用
`probe()`，由受控 HTTP 客户端访问外部服务。管理端草稿测试走 `check_config()`：校验 owner/admin 与未知字段，
用已保存密钥填充六星占位，合并草稿后探测，但不写入数据库。

探测语义对齐 WeKnora：MinerU 优先 `GET /v1/health` 并检查 `status=ok`，V1 服务再用 `/v1/parse/jobs` 验证鉴权，
旧版服务回退 `/docs`；MinerU Cloud 以空文件批次请求区分无效密钥与可达性；PaddleOCR-VL 以 `GET /layout-parsing`
的 5xx 判断不可用；PaddleOCR-VL Cloud 仅验证 Token 是否存在。内置、纯文本和 AnyDoc 直接返回进程内可用。

## 图库契约

`nexus_knowledge.images` 是图库的唯一声明来源：

- `GALLERY_BUILTIN_ATTRIBUTES` 描述资产自身字段（caption、ocr_text、created_at、updated_at、is_enabled）。
- `IMAGE_ATTR_REGISTRY` 同时生成 `system` 源；extent / presence 默认可筛选，`internal` 属性只供预处理调度，
  默认不进入筛选面板。
- `resolve_gallery_config()` 按 source → system → KB → user 合并使用方式，返回 `attribute_sources`、
  `attributes`、`mode` 与 `status`。Nexus 当前从 `users.preferences.gallery` 读取用户层，system/KB 层已预留。
- `constrain_gallery_filter()` 在接口层裁剪客户端搜索/排序/筛选字段；不合法字段静默丢弃，与 WeKnora 一致。
- `media.list_images()` 默认搜索 caption + ocr_text，默认按 created_at 倒序；属性缺失视为未观测，不因筛选
  或裁决被强制隐藏。

## FAQ 导入结果

`faq.import_entries()` 在同步导入后把最后一次结果写入 `knowledge_bases.settings['faq_last_import_result']`，
包含成功/失败计数、阻塞条目、导入模式、导入时间与 `display_status`。`last_import_result()` 将其整理成 WeKnora
进度形状，`set_import_result_display()` 只切换 `open` / `close`。这样前端刷新后仍能通过
`/faq/import/last-result` 恢复结果卡片，关闭操作也落库。
