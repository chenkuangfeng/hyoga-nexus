import { useMutation, useQuery } from "@tanstack/react-query";
import { Alert, Button, Drawer, Flex, Switch, Typography, message } from "antd";
import { useState } from "react";
import { request } from "../api";
import { PlanTiming } from "./PlanTiming";
import type { Clock } from "./ScheduleConfigDrawer";

type Schedule = Pick<
  Clock,
  "enabled" | "revision" | "schedule_type" | "config"
>;
const path = "monitor/schedule";
const format = (value: string) =>
  new Date(value).toLocaleString("zh-CN", {
    timeZone: "Asia/Shanghai",
    hour12: false,
  });

/** 每次打开读取已保存的时钟，手动检查不提交未保存的配置。 */
export function QualityPlan() {
  const [open, setOpen] = useState(false);
  return (
    <>
      <Button onClick={() => setOpen(true)}>数据质量检查</Button>
      {open && <Editor close={() => setOpen(false)} />}
    </>
  );
}

function Editor({ close }: { close: () => void }) {
  const [draft, setDraft] = useState<Schedule>();
  const plan = useQuery({
    queryKey: ["quality-plan"],
    queryFn: () => request<Schedule & { next_run_at: string | null }>(path),
    refetchOnMount: "always",
  });
  const data = draft ?? plan.data;
  const preview = useQuery({
    queryKey: [
      "collection",
      "schedule-preview",
      data?.schedule_type,
      data?.config,
    ],
    enabled: !!data?.enabled,
    queryFn: () =>
      request<{ next_runs: string[] }>("schedules/preview", "POST", {
        schedule_type: data?.schedule_type,
        schedule_config: data?.config,
      }),
  });
  const save = useMutation({
    mutationFn: (p: Schedule) =>
      request(path, "PUT", {
        enabled: p.enabled,
        revision: p.revision,
        schedule_type: p.schedule_type,
        config: p.config,
      }),
    onSuccess: () => {
      message.success("已保存质量检查计划");
      close();
    },
  });
  const run = useMutation({
    mutationFn: (incremental: boolean) =>
      request(
        "monitor/check" + (incremental ? "?incremental=true" : ""),
        "POST",
      ),
    onSuccess: () => {
      message.success("已提交检查，请在数据监控查看结果");
      close();
    },
  });
  const busy = save.isPending || run.isPending;
  return (
    <Drawer
      open
      title="数据质量检查"
      width="min(640px, 100vw)"
      onClose={close}
      loading={plan.isFetching}
      footer={
        <Flex wrap gap={8} justify="end">
          <Button
            loading={run.isPending}
            disabled={busy}
            onClick={() => run.mutate(false)}
          >
            立即检查一次
          </Button>
          <Button disabled={busy} onClick={() => run.mutate(true)}>
            增量检查
          </Button>
          <Button disabled={busy} onClick={close}>
            取消
          </Button>
          <Button
            type="primary"
            loading={save.isPending}
            disabled={busy || !draft || (draft.enabled && !preview.data)}
            onClick={() => draft && save.mutate(draft)}
          >
            保存计划
          </Button>
        </Flex>
      }
    >
      <Flex vertical gap={16}>
        <Typography.Text>
          核对所有本地来源的必填字段，再按全市场日线计划检查个股，不联网。立即检查不会保存设置或改变定时时间。
        </Typography.Text>
        {plan.error ? (
          <Alert
            type="error"
            message={plan.error.message}
            action={<Button onClick={() => plan.refetch()}>重试</Button>}
          />
        ) : (
          data && (
            <>
              <Typography.Text type="secondary">
                {plan.data?.next_run_at
                  ? "已保存计划的下次执行（北京时间） " +
                    format(plan.data.next_run_at)
                  : "当前仅手动执行"}
              </Typography.Text>
              <Flex gap={8}>
                <Switch
                  aria-label="自动质量检查"
                  checked={data.enabled}
                  onChange={(enabled) =>
                    setDraft({
                      ...(enabled ? data : (plan.data ?? data)),
                      enabled,
                    })
                  }
                />
                自动检查
              </Flex>
              {data.enabled && (
                <>
                  <PlanTiming
                    plan={{ ...data, code: "quality" }}
                    onChange={(schedule_type, config) =>
                      setDraft({ ...data, schedule_type, config })
                    }
                  />
                  {preview.error ? (
                    <Alert type="warning" message="请核对调度时间或表达式" />
                  ) : (
                    preview.data && (
                      <Typography.Text type="secondary">
                        保存后预计执行（北京时间） ·{" "}
                        {preview.data.next_runs.map(format).join(" / ")}
                      </Typography.Text>
                    )
                  )}
                </>
              )}
            </>
          )
        )}
        {(save.error || run.error) && (
          <Alert
            type="error"
            message={save.error?.message ?? run.error?.message}
          />
        )}
      </Flex>
    </Drawer>
  );
}
