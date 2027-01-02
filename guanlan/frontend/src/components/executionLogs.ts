import { useQueries } from "@tanstack/react-query";
import { progressOptions } from "./JobProgress";
import type { DatasetProgress, Job } from "../types";

/** 只合并同一任务的同名指标。跨轮相加按执行项计量，避免误报为不同股票。 */
function datasetRows(rows?: DatasetProgress[] | null): DatasetProgress[] {
  const result = new Map<string, DatasetProgress>();
  for (const row of rows ?? []) {
    const current = result.get(row.dataset);
    if (!current) {
      result.set(row.dataset, {
        ...row,
        skip_reasons: { ...row.skip_reasons },
        issues: (row.issues ?? []).map((issue) => ({ ...issue })),
      });
      continue;
    }
    if (row.current || row.checking != null) {
      current.current = row.current;
      current.checking = row.checking;
      current.step = row.step;
      current.provider = row.provider;
      current.retries = row.retries;
      current.status_day = row.status_day;
      current.batch_done = row.batch_done;
      current.batch_size = row.batch_size;
      current.days_done = row.days_done;
      current.days_total = row.days_total;
    }
    current.messages = [
      ...(current.messages ?? []),
      ...(row.messages ?? []),
    ].slice(-10);
    current.unit = "项";
    current.total += row.total;
    if (current.written != null || row.written != null)
      current.written = (current.written ?? 0) + (row.written ?? 0);
    current.success += row.success;
    current.failed += row.failed;
    current.skipped += row.skipped;
    const reasons = (current.skip_reasons ??= {});
    for (const [key, count] of Object.entries(row.skip_reasons ?? {}))
      reasons[key] = (reasons[key] ?? 0) + count;
    current.restored = (current.restored ?? 0) + (row.restored ?? 0);
    current.seconds = Math.round((current.seconds + row.seconds) * 100) / 100;
    for (const issue of row.issues ?? []) {
      const prior = current.issues.find(
        (item) =>
          item.provider === issue.provider && item.reason === issue.reason,
      );
      if (!prior) current.issues.push({ ...issue });
      else {
        prior.count += issue.count;
        if (issue.details)
          prior.details = [...(prior.details ?? []), ...issue.details];
      }
    }
  }
  return [...result.values()];
}

/** 旧日志可能仅有逐股结果，按指标累计最终状态，不把换源成功记为失败。 */
function legacyMetrics(job: Job) {
  const metrics = new Map<string, DatasetProgress>();
  for (const item of job.result ?? []) {
    const dataset =
      item.dataset?.trim() ||
      item.symbol?.split(" · ")[1]?.trim() ||
      (job.kind === "daily"
        ? "日线"
        : job.kind === "preview"
          ? "历史预览"
          : item.symbol);
    if (!dataset) continue;
    let row = metrics.get(dataset);
    if (!row) {
      row = {
        dataset,
        phase: null,
        unit: "项",
        total: 0,
        success: 0,
        failed: 0,
        skipped: 0,
        seconds: NaN,
        issues: [],
      };
      metrics.set(dataset, row);
    }
    row.total++;
    if (item.written != null) row.written = (row.written ?? 0) + item.written;
    if (item.error) {
      row.failed++;
      const issue = row.issues.find((i) => i.reason === item.error);
      if (issue) issue.count++;
      else row.issues.push({ reason: item.error, provider: null, count: 1 });
    } else if (item.skipped) {
      row.skipped++;
      const reasons = (row.skip_reasons ??= {});
      reasons[item.skipped] = (reasons[item.skipped] ?? 0) + 1;
    } else row.success++;
  }
  return [...metrics.values()];
}

/** 订阅运行中任务的共享快照。只合并同一次执行内的同名指标。 */
export function useLogRows(jobs: Job[]) {
  const active = jobs.filter((j) => ["queued", "running"].includes(j.state));
  const snapshots = useQueries({
    queries: active.map((j) => progressOptions(j.id, true)),
  });
  const live = new Map(active.map((j, i) => [j.id, snapshots[i].data]));
  return jobs.flatMap((source) => {
    const update = live.get(source.id);
    const job = update
      ? { ...source, state: update.state, progress: update.progress }
      : source;
    const progress = update?.dataset_progress ?? job.dataset_progress;
    const metrics = progress?.length
      ? datasetRows(progress)
      : legacyMetrics(job);
    if (!metrics.length && job.datasets?.length)
      for (const dataset of job.datasets)
        metrics.push({
          dataset,
          phase: null,
          unit: "项",
          total: 0,
          success: 0,
          skipped: 0,
          failed: 0,
          seconds: 0,
          issues: [],
        });
    // 单任务轮询返回全部指标，仍须沿用列表接口给出的计划范围。
    const visible =
      job.dataset_plans && job.plan_codes?.length === 1
        ? metrics.filter(
            (metric) =>
              job.dataset_plans?.[metric.dataset] === job.plan_codes?.[0],
          )
        : metrics;
    return (visible.length ? visible : [undefined]).map((metric, i) => {
      const plan = metric && job.dataset_plans?.[metric.dataset];
      return {
        job: plan ? { ...job, plan_codes: [plan] } : job,
        metric,
        first: i === 0,
      };
    });
  });
}
