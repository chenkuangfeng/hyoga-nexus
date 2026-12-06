## ADDED Requirements

### Requirement: 执行中补充消息只共享一个 Run 回答

执行中的补充指令 SHALL 经现有 steer 通道继续当前 Run，在完整工具交换边界消费并持久保存为用户消息。聊天投影 SHALL 保留所有用户输入，并且每个 Run 仅展示一个完整回答和一份事件流；实时与重新载入后的归属 SHALL 一致。不同 Run 的相同正文 SHALL NOT 被合并。

#### Scenario: 工具执行中追加指令
- **WHEN** 用户在同一 Run 的工具执行期间追加一条或多条指令
- **THEN** 补充消息保留输入顺序，当前 Run 的唯一回答位于最后一条补充消息之后，不重复播放完整事件流

#### Scenario: 重新打开含补充消息的历史
- **WHEN** 历史含同 Run 的 assistant、tool、user_steer、assistant 消息
- **THEN** 仅生成一个 Run 回答，合并各阶段文本和引用；事件尚未加载时也不出现重复回答

### Requirement: 流式回复在工具链底部

同一 Run 中的助手正文 SHALL 固定于工具链和实时进度之后，后续工具插在正文前。正文保持各模型回复之间的顺序，流式和历史复用同一布局。流式正文 SHALL 完整显示已渲染文字，不对尾部做渐隐处理。
