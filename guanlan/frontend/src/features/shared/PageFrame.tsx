import { PageContainer } from "@ant-design/pro-components";
import { ArrowLeftOutlined, UndoOutlined } from "@ant-design/icons";
import { Button, Flex, Tabs, Typography, type TabsProps } from "antd";
import type { ReactNode } from "react";
import "./list-page.css";

export type PageProps = {
  title: string;
  className?: string;
  actions?: ReactNode;
  tags?: ReactNode;
  description?: ReactNode;
  back?: { label: string; open: () => void };
  tabs?: Pick<TabsProps, "items" | "activeKey" | "onChange">;
  filters?: ReactNode;
  onReset?: () => void;
  children: ReactNode;
};

/** 页面和页签内的查询条件共用同一布局，提交时机由业务组件决定。 */
export function FilterBar({
  label,
  onReset,
  children,
}: {
  label: string;
  onReset?: () => void;
  children: ReactNode;
}) {
  return (
    <Flex
      align="center"
      wrap
      gap={8}
      className="gl-list-filters"
      role="search"
      aria-label={label}
    >
      {children}
      {onReset && (
        <Button icon={<UndoOutlined />} onClick={onReset}>
          重置
        </Button>
      )}
    </Flex>
  );
}

/** 工作台统一页头。列表、详情、看板与设置共用身份和操作区，不改变子页面的生命周期。 */
export function PageFrame({
  title,
  className,
  actions,
  tags,
  description,
  back,
  tabs,
  filters,
  onReset,
  children,
}: PageProps) {
  return (
    <PageContainer pageHeaderRender={false} className={className}>
      <section className="gl-work-page" aria-label={title}>
        <Flex
          align="center"
          justify="space-between"
          wrap
          gap={12}
          className="gl-list-heading"
        >
          <Flex align="center" wrap gap={8} className="gl-page-identity">
            <h1>{title}</h1>
            {tags}
          </Flex>
          {(actions || back) && (
            <Flex wrap gap={8} className="gl-page-actions">
              {actions}
              {back && (
                <Button
                  type="text"
                  title={back.label}
                  aria-label={back.label}
                  icon={<ArrowLeftOutlined />}
                  onClick={back.open}
                >
                  {back.label}
                </Button>
              )}
            </Flex>
          )}
        </Flex>
        {description && (
          <Typography.Text type="secondary" className="gl-page-description">
            {description}
          </Typography.Text>
        )}
        {tabs && <Tabs size="small" className="gl-list-tabs" {...tabs} />}
        {filters && (
          <FilterBar label={title + "筛选"} onReset={onReset}>
            {filters}
          </FilterBar>
        )}
        <div className="gl-page-body">{children}</div>
      </section>
    </PageContainer>
  );
}
