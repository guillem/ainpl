import { readFileSync } from "node:fs";

const args = process.argv.slice(2);
const mode = ["--worker", "--once"].includes(args[0]) ? args.shift() : "bare";
const metrics = args[0] === "--metrics";
if (metrics) args.shift();
const [path, name, ...raw] = args;

function send(message) {
  process.stdout.write(JSON.stringify(message) + "\n");
}

async function main() {
  const module = new WebAssembly.Module(readFileSync(path));
  const instance = new WebAssembly.Instance(module);
  let decisions = 0;

  function decide(seq, name, values) {
    if (!Number.isSafeInteger(seq) || seq !== decisions + 1
        || !["book_result", "cancel_plan"].includes(name)
        || !Array.isArray(values) || values.length !== 3
        || !values.every(x => Number.isInteger(x) && (x | 0) === x)
        || ![0, 1].includes(values[2])) {
      throw new Error("invalid reservation decision request");
    }
    const exported = instance.exports[name];
    const start = metrics ? process.hrtime.bigint() : 0n;
    const result = exported(...values);
    const compute_ns = metrics ? Number(process.hrtime.bigint() - start) : null;
    if (!Number.isInteger(result)) throw new Error("policy did not return an integer");
    decisions++;
    if (mode === "bare") console.log(result);
    else send({ event: "result", seq, decisions, result, compute_ns });
  }

  if (mode !== "bare") {
    send({ event: "ready", pid: process.pid, modules: 1, instances: 1 });
  }
  if (mode === "--worker") {
    const { createInterface } = await import("node:readline");
    const requests = createInterface({input: process.stdin, crlfDelay: Infinity});
    try {
      for await (const line of requests) {
        const { seq, name, args } = JSON.parse(line);
        decide(seq, name, args);
      }
    } finally {
      requests.close();
    }
  } else {
    decide(1, name, raw.map(Number));
  }
}

try {
  await main();
} catch (error) {
  if (mode === "bare") throw error;
  send({ event: "failure", detail: String(error) });
  process.exitCode = 1;
}
