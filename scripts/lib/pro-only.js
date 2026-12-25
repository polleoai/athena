#!/usr/bin/env node
/**
 * pro-only.js — keep Athena's VM/GUI tests and release gates off the Max.
 *
 * The user's rule (2026-11-16, relayed by PGM): every Athena test runs on the
 * Pro, including VM/GUI runs and release gates. The Max is for heavy lifting
 * and the user's own work. Light unit tests under `ergon light` are fine.
 *
 * It refuses on the Max rather than allowing only on the Pro, because
 * scripts/vm-tests' configs also load inside the Linux and Windows VMs, whose
 * hostnames are neither. An unreadable hostname counts as the Max
 * (can't tell = refuse). There's no override: run on the Pro instead.
 *
 *   node scripts/lib/pro-only.js <what>   exit 0 off the Max, 3 on it
 *   require(".../pro-only.js").refuseOnMax(what)   throws on the Max
 */
"use strict";

const os = require("os");

// The Max's hostname(s) (`hostname -s`, lowercase) come from machines.json,
// the one place that names the machines. Rename a machine → update it there.
const MACHINES = require("./machines.json");
const MAX_HOSTS = new Set(MACHINES.max_hosts.map((h) => h.toLowerCase()));
// "-2": macOS adds a number to a Mac's own name after a clash on the network.
const shortName = (host) => host.trim().toLowerCase().replace(/\.local$/, "").replace(/-\d+$/, "");

function isMaxHost(host) {
  if (typeof host !== "string" || !host.trim()) return true;
  return MAX_HOSTS.has(shortName(host));
}

/** This machine's names. A Mac's hostname can come from the network (one answered
 *  with another name and the guard let it through), so its own fixed name is read as well. */
function machineNames() {
  const read = (f) => { try { return f(); } catch { return ""; } };
  const names = [read(() => os.hostname())];
  if (process.platform === "darwin") {
    names.push(read(() => String(require("child_process").execFileSync("/usr/sbin/scutil", ["--get", "LocalHostName"], { timeout: 5000, stdio: ["ignore", "pipe", "ignore"] })).trim()));
  }
  return names;
}

/** `hosts`: one name, or every name of this machine. One in max_hosts, or unreadable, is
 *  enough. The public copy names none, so it refuses none. */
const onMax = (hosts) => MAX_HOSTS.size > 0 && ([].concat(hosts).some(isMaxHost) || [].concat(hosts).length === 0);

function message(what) {
  return `${what}: NOT RUN on the Max. Athena's tests, VM/GUI runs and release ` +
    "gates run on the Pro (the user's rule, 2026-11-16); the Max is for heavy " +
    "lifting and the user's own work.";
}

function refuseOnMax(what, hosts = machineNames()) {
  if (onMax(hosts)) throw new Error(message(what));
}

if (require.main === module) {
  const what = process.argv[2] || "athena test";
  if (onMax(machineNames())) {
    console.error(message(what));
    process.exit(3);
  }
}

module.exports = { isMaxHost, refuseOnMax, MAX_HOSTS };
