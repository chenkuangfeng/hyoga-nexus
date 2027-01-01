import { Alert, Drawer, Empty, Table, Typography } from "antd";
import { useQuery } from "@tanstack/react-query";
import { request } from "../../api";

type Member = {
  business_date: string;
  stock_code: string;
  name: string | null;
  board_code: string | null;
  method: "direct" | "reverse" | "both";
};
const labels = { direct: "整板正查", reverse: "个股反查", both: "双向确认" };
const messages = {
  partial: "只覆盖截至该日已采集的股票，无法确定完整板块名单。",
  conflict: "正反查结果或板块代码存在差异，按来源列出，未确认完整性。",
  complete: "截至该日有整板正查名单。",
  empty: "授权范围内暂无成员。",
};

/** 只读截至该日的同花顺观测。区分个股反查与完整名单。 */
export function BoardMembers({
  board,
  day,
  close,
}: {
  board: { kind: string; name: string; code: string | null };
  day: string;
  close: () => void;
}) {
  const params = new URLSearchParams({
    day,
    kind: board.kind,
    subject: board.name,
  });
  if (board.code) params.set("code", board.code);
  const query = useQuery({
    queryKey: ["dragon", "board-members", params.toString()],
    queryFn: () =>
      request<{ coverage: keyof typeof messages; members: Member[] }>(
        "dragon/board-members?" + params,
      ),
  });
  const data = query.data;
  return (
    <Drawer
      open
      onClose={close}
      title={board.kind + " · " + board.name}
      width={530}
      loading={query.isLoading}
    >
      {query.isError && <Alert type="error" message="成员读取失败" />}
      {data && (
        <>
          <Typography.Paragraph>
            {day} · 同花顺 · {data.members.length} 条观测
          </Typography.Paragraph>
          <Alert
            type={data.coverage === "conflict" ? "warning" : "info"}
            message={messages[data.coverage]}
          />
          {data.members.length ? (
            <Table<Member>
              size="small"
              rowKey={(r) => r.stock_code + "/" + r.board_code}
              dataSource={data.members}
              pagination={{
                pageSize: 15,
                showSizeChanger: false,
                hideOnSinglePage: true,
              }}
              columns={[
                { title: "观测日期", dataIndex: "business_date" },
                { title: "股票代码", dataIndex: "stock_code" },
                { title: "名称", render: (_, r) => r.name ?? "—" },
                {
                  title: "板块代码",
                  render: (_, r) => r.board_code ?? "未匹配",
                },
                { title: "采集方式", render: (_, r) => labels[r.method] },
              ]}
            />
          ) : (
            <Empty description="暂无成员记录" />
          )}
        </>
      )}
    </Drawer>
  );
}
