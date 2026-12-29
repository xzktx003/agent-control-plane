// Merge duplicate flags across queue views and distinguish unresolved failures.
export function queueIncidents({jobs = [], alerts = [], leases = []}) {
  const leased = new Set(leases.map(lease => lease.job_id));
  const records = new Map();
  for (const job of jobs) {
    const flags = records.get(job.job_id)?.flags ?? new Set();
    for (const flag of job.alert_flags ?? []) flags.add(flag);
    records.set(job.job_id, {job, flags});
  }
  for (const {job_id, flag} of alerts) {
    if (flag) records.get(job_id)?.flags.add(flag);
  }
  const current = [], history = [];
  for (const {job, flags} of records.values()) {
    const failed = job.status === "failed";
    if (!failed && (!flags.size || ["completed", "cancelled"].includes(job.status))) continue;
    const target = failed && !leased.has(job.job_id) && !job.device_quarantine ? history : current;
    target.push({job, flags: [...flags]});
  }
  return {current, history};
}
