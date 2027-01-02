import { SyncOutlined } from "@ant-design/icons";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Alert, Button, Flex, Tag, Tooltip } from "antd";
import { request } from "../../api";

type Scope = { market: string; day: string; window: number };
type Result = {
  total: number;
  institutions: number;
  source: string;
  directory_day: string | null;
  counts?: Partial<
    Record<
      | "created"
      | "updated"
      | "protected"
      | "unchanged"
      | "conflicts"
      | "unknown",
      number
    >
  >;
  kinds?: Record<string, number>;
};

/** 整个市场窗口共用识别操作，切换范围后不把旧结果显示在新窗口。 */
export function useRecognition(scope: Scope, disabled: boolean) {
  const client = useQueryClient();
  const action = useMutation({
    mutationFn: (input: Scope) =>
      request<Result>("dragon/recognize", "POST", input),
    onSuccess: async () => {
      await Promise.all([
        client.invalidateQueries({ queryKey: ["workbench", "overview"] }),
        client.invalidateQueries({ queryKey: ["dragon"] }),
      ]);
    },
  });
  const input = action.variables;
  const current =
    input?.market === scope.market &&
    input.day === scope.day &&
    input.window === scope.window;
  const result = current && action.data;
  const counts = result && (result.counts ?? {});
  const button = (
    <Tooltip title="识别所选市场和日期窗口的全部席位，不受关键词和页签限制。保留人工标注，仅下载公开名录。">
      <Button
        type="primary"
        icon={<SyncOutlined />}
        disabled={!scope.day || disabled}
        loading={action.isPending}
        onClick={() => action.mutate(scope)}
      >
        识别并更新席位
      </Button>
    </Tooltip>
  );
  const feedback =
    current && action.error ? (
      <Alert type="error" showIcon message={action.error.message} />
    ) : result && counts ? (
      <Alert
        showIcon
        closable
        onClose={() => action.reset()}
        type={
          result.source.includes("失败") || !result.total
            ? "warning"
            : "success"
        }
        message={`${scope.market} · 截至 ${scope.day} · ${result.total} 个席位代码，新增 ${counts.created ?? 0}，更新 ${counts.updated ?? 0}，保留 ${(counts.unchanged ?? 0) + (counts.protected ?? 0)}，冲突 ${counts.conflicts ?? 0}，未匹配 ${counts.unknown ?? 0}`}
        description={
          <Flex align="center" gap={6} wrap>
            {Object.entries(result.kinds ?? {}).map(([kind, n]) => (
              <Tag key={kind}>
                {kind} {n}
              </Tag>
            ))}
            <span>匿名机构参与 {result.institutions} 只股票</span>
            <span>
              · {result.source} {result.directory_day}
            </span>
          </Flex>
        }
      />
    ) : null;
  return { button, feedback };
}
