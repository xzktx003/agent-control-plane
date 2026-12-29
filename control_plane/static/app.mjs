import {queueIncidents} from "./incidents.mjs";

const find = selector => document.querySelector(selector);
function line(parent, text, buttons = {}) {
  const row = document.createElement("li");
  row.textContent = text + " ";
  for (const [label, payload] of Object.entries(buttons)) {
    const button = document.createElement("button");
    button.textContent = label;
    button.onclick = () => update(payload);
    row.append(button);
  }
  find(parent).append(row);
}

function render(state) {
  for (const id of ["#bots", "#jobs", "#incidents"]) find(id).replaceChildren();
  for (const field of ["bot", "queue"]) {
    const select = document.forms[0].elements[field];
    const previous = select.value;
    const names = Object.keys(state[field + "s"]);
    select.replaceChildren(...names.map(name => new Option(name, name)));
    if (names.includes(previous)) select.value = previous;
  }
  const f = state.fleet;
  find("#fleet").textContent = `${f.active_bots}/${f.bots} active bots · ${f.pending_bots} awaiting approval · ${f.unread} unread · ${f.leased_slots}/${f.slots} slots held · ${f.uncertain.length} uncertain`;
  for (const [bot, {approvals, active, unread}] of Object.entries(state.bots)) {
    const actions = unread.length ? {"Mark read": {action: "read", bot, through_id: Math.max(...unread)}} : {};
    line("#bots", `${bot} · ${approvals.length} pending · ${active.length} active · ${unread.length} unread`, actions);
  }
  for (const {job_id, title, bot, queue, slots, priority, status, actions, version} of state.jobs) {
    const held = state.leases.filter(l => l.job_id === job_id).map(l => l.slot);
    line("#jobs", `#${job_id} ${title} · ${bot} · ${queue} × ${slots} · P${priority} · ${status} ${held.join(", ")}`,
      Object.fromEntries(actions.map(action => [action, {action, job_id, version}])));
  }
  for (const [group, entries] of Object.entries(queueIncidents(state))) {
    for (const {job, flags} of entries) line("#incidents", `${group} · #${job.job_id} ${job.title} ${flags.join(", ")}`);
  }
}

async function update(payload) {
  const alert = find("[role=alert]");
  alert.textContent = "";
  try {
    if (payload) {
      const response = await fetch("/api/action", {method: "POST",
        headers: {"Content-Type": "application/json"}, body: JSON.stringify(payload)});
      if (!response.ok) alert.textContent = await response.json();
    }
    render(await (await fetch("/api/state")).json());
  } catch {
    alert.textContent = "Connection error. Refresh before retrying.";
  }
}

find("form").onsubmit = event => {
  event.preventDefault();
  const values = Object.fromEntries(new FormData(event.target));
  update({...values, action: "submit", slots: Number(values.slots), priority: Number(values.priority)});
};
find("#tick").onclick = () => update({action: "tick"});
find("#refresh").onclick = () => update();
update();
