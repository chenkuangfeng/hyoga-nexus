# provider-invisible-text Specification

## Purpose

保证 Native 发送给模型供应商的文本不因不可见 Unicode 格式控制字符被整次拒绝，同时保留规范历史和存储内容。

## Requirements

### Requirement: 发送边界清洗不可见格式字符
Native 模型适配器 MUST 在发送前移除消息内容和助手工具调用参数中的 Unicode `Cf` 字符，并保留 ZWNJ/ZWJ。

#### Scenario: 工具输出含零宽空格
- **WHEN** 工具结果或历史消息包含 U+200B 等不可见格式控制字符
- **THEN** 供应商收到的 wire 请求不含这些字符，规范历史、消息表、工具输出和轨迹快照仍保存原文

#### Scenario: 保留有意义的连接符
- **WHEN** 文本包含 ZWJ/ZWNJ 组成的 emoji 或书写序列
- **THEN** 发送边界保留 U+200C/U+200D，不改变可见结果
