import type { Job } from "../types";

/** 仅按后端派发标识合并。没有标识的旧任务与研究日志独立显示。 */
export function groupExecutions(jobs: Job[]): Job[] {
  const batches = new Map<number, Job[]>();
  for (const job of jobs) {
    const key = job.batch_id ?? job.id;
    const batch = batches.get(key) ?? [];
    batch.push(job);
    batches.set(key, batch);
  }
  return Array.from(batches.values(), (batch) => {
    if (batch.length === 1) return batch[0];
    const subtasks = batch.sort((a, b) => a.id - b.id);
    const states = new Set(subtasks.map((j) => j.state));
    const state = states.has("running")
      ? "running"
      : states.has("queued")
        ? "queued"
        : states.size === 1
          ? subtasks[0].state
          : "partial";
    return {
      ...subtasks[0],
      id: subtasks[0].batch_id!,
      subtasks,
      state,
      created: new Date(Math.min(...batch.map((j) => Date.parse(j.created)))).toISOString(),
      finished_at: batch.every((j) => j.finished_at)
        ? new Date(Math.max(...batch.map((j) => Date.parse(j.finished_at!)))).toISOString()
        : null,
      dataset_progress: null,
      result: null,
      error: null,
    };
  });
}
