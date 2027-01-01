import { useMutation, useQueryClient } from "@tanstack/react-query";
import { App, Button, Popconfirm } from "antd";
import { request } from "../../api";

/** 服务端判定清理资格，确认时只提交一条任务编号。 */
export function DeleteFailedRun({ id, label }: { id: number; label: string }) {
  const client = useQueryClient();
  const { message } = App.useApp();
  const remove = useMutation({
    mutationFn: () => request<{ id: number }>("quant/runs/" + id, "DELETE"),
    onSuccess: (row) => {
      if (row) message.success("已删除失败记录 #" + row.id);
    },
    onError: (e) => message.error(e.message),
    onSettled: () => client.invalidateQueries({ queryKey: ["quant"] }),
  });
  return (
    <Popconfirm
      title={"删除" + label + " #" + id + "？"}
      description="仅删除本条失败记录，删除后无法恢复。"
      okText="确认删除"
      cancelText="取消"
      okButtonProps={{ danger: true, loading: remove.isPending }}
      onConfirm={() => remove.mutateAsync().catch(() => undefined)}
    >
      <Button danger disabled={remove.isPending}>
        删除
      </Button>
    </Popconfirm>
  );
}
