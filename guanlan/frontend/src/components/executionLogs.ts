import type { DatasetProgress, Job } from "../types";

const taskNames: Record<string, string> = {
  universe: "全市场行情", prices: "行情与交易", boards: "板块与指数",
  flows: "资金与榜单", reference: "基础资料", quotes: "全市场快照",
  realtime: "盘中行情", reports: "财务与估值", events: "股东与事件",
  media: "新闻与互动", macro: "宏观与汇率", cross: "跨市场与衍生品", funds: "基金与机构",
};

/** 每个实际任务独占一行，同一计划下按执行内容区分。 */
export function executionName(job: Job) {
  return taskNames[job.schedule_code ?? ""] ?? job.schedule_code ?? "";
}

/** 只合并同一任务的同名指标。跨轮相加按执行项计量，避免误报为不同股票。 */
export function datasetRows(rows?: DatasetProgress[] | null): DatasetProgress[] {
  const result = new Map<string, DatasetProgress>();
  for (const row of rows ?? []) {
    const current = result.get(row.dataset);
    if (!current) {
      result.set(row.dataset, {
        ...row,
        skip_reasons: { ...row.skip_reasons },
        issues: row.issues.map(issue => ({ ...issue })),
      });
      continue;
    }
    if (row.current || row.checking != null) {
      current.current = row.current;
      current.provider = row.provider;
      current.checking = row.checking;
      current.status_day = row.status_day;
      current.batch_size = row.batch_size;
      current.days_done = row.days_done;
      current.days_total = row.days_total;
    }
    current.unit = "项";
    current.total += row.total;
    current.success += row.success;
    current.failed += row.failed;
    current.skipped += row.skipped;
    current.restored = (current.restored ?? 0) + (row.restored ?? 0);
    current.seconds = Math.round((current.seconds + row.seconds) * 100) / 100;
    current.unknown_listing = Math.max(current.unknown_listing ?? 0, row.unknown_listing ?? 0);
    for (const [key, n] of Object.entries(row.skip_reasons ?? {})) {
      const reasons = (current.skip_reasons ??= {});
      reasons[key] = (reasons[key] ?? 0) + n;
    }
    for (const issue of row.issues) {
      const prior = current.issues.find(
        item => item.provider === issue.provider && item.reason === issue.reason,
      );
      if (!prior) current.issues.push({ ...issue });
      else {
        prior.count += issue.count;
        prior.details = [...(prior.details ?? []), ...(issue.details ?? [])];
      }
    }
  }
  return [...result.values()];
}
