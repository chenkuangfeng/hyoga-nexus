import { PageContainer } from "@ant-design/pro-components";
import { Button, Flex, Tabs, Typography, type TabsProps } from "antd";
import { UndoOutlined } from "@ant-design/icons";
import type { ReactNode } from "react";
import "./list-page.css";

type ListProps = {
  title: string;
  className?: string;
  actions?: ReactNode;
  tabs: Pick<TabsProps, "items" | "activeKey" | "onChange">;
  filters?: ReactNode;
  onReset?: () => void;
  children: ReactNode;
};

/** 共享列表布局。业务方控制页签、查询与重置，操作区不触发隐式刷新。 */
export function ListPage({
  title,
  className,
  actions,
  tabs,
  filters,
  onReset,
  children,
}: ListProps) {
  return (
    <PageContainer pageHeaderRender={false} className={className}>
      <section className="gl-list-page" aria-label={title}>
        <Flex
          align="center"
          justify="space-between"
          wrap
          gap={12}
          className="gl-list-heading"
        >
          <h1>{title}</h1>
          {actions && (
            <Flex wrap gap={8}>
              {actions}
            </Flex>
          )}
        </Flex>
        <Tabs size="small" className="gl-list-tabs" {...tabs} />
        {filters && (
          <Flex
            align="center"
            wrap
            gap={8}
            className="gl-list-filters"
            role="search"
            aria-label={title + "筛选"}
          >
            {filters}
            {onReset && (
              <Button icon={<UndoOutlined />} onClick={onReset}>
                重置
              </Button>
            )}
          </Flex>
        )}
        {children}
      </section>
    </PageContainer>
  );
}

/** 用当前结果数量标识表格，附加信息仅说明本次数据范围。 */
export function ListSummary({
  count,
  unit,
  children,
}: {
  count: number;
  unit: string;
  children?: ReactNode;
}) {
  return (
    <Flex align="center" wrap gap={12} className="gl-list-summary">
      <span>
        共 <strong>{count}</strong> {unit}
      </span>
      {children && (
        <Typography.Text type="secondary">{children}</Typography.Text>
      )}
    </Flex>
  );
}
