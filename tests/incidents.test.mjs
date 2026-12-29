import test from "node:test";
import assert from "node:assert/strict";
import {queueIncidents} from "../control_plane/static/incidents.mjs";

const job = {job_id: 1, status: "running", alert_flags: ["stall"]};
test("one incident per job across flags and queues", () => {
  const alerts = [{job_id: 1, flag: "stall"}, {job_id: 1, flag: "offline"}];
  const {current} = queueIncidents({jobs: [job, job], alerts});
  assert.deepEqual(current, [{job, flags: ["stall", "offline"]}]);
});
test("protected failures stay visible", () => {
  const jobs = [{job_id: 1, status: "failed"}];
  assert.equal(queueIncidents({jobs}).history.length, 1);
  assert.equal(queueIncidents({jobs, leases: [{job_id: 1}]}).current.length, 1);
  jobs[0].device_quarantine = true;
  assert.equal(queueIncidents({jobs}).current.length, 1);
});
test("completed jobs drop stale warnings", () => {
  assert.deepEqual(queueIncidents({jobs: [{...job, status: "completed"}]}), {current: [], history: []});
});
