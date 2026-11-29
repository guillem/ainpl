import { readFileSync } from "node:fs";

const [path, name, ...args] = process.argv.slice(2);
if (!["book_result", "cancel_plan"].includes(name) || args.length !== 3) {
  throw new Error("expected a reservation export and three i32 arguments");
}
const values = args.map(Number);
if (values.some(value => !Number.isInteger(value) || (value | 0) !== value)
    || ![0, 1].includes(values[2])) {
  throw new Error("invalid policy arguments");
}
const module = new WebAssembly.Module(readFileSync(path));
const instance = new WebAssembly.Instance(module);
const result = instance.exports[name](...values);
if (!Number.isInteger(result)) {
  throw new Error("policy did not return an integer");
}
console.log(result);
