import { execFile, execSync, spawn } from "node:child_process";
import { readFile } from "node:fs/promises";

/** @typedef {string} PlayerId */ // expect: JS008
/** @typedef {"slow" | "fast"} Mode */
/** @typedef {Object} Options
 * @property {string} name
 */
/** @typedef {{ kind: "ok" } | { kind: "failed" }} Result */

/**
 * Adds two numbers.
 */
export function add(left, right) { // expect: JS002
  return left + right;
}
/**
 * @param {number} left
 * @param right
 * @returns {number}
 */
export function subtract(left, right) { // expect: JS002
  return left - right;
}
/** @param {number} left @param {number} right @returns {number} */
export function multiply(left, right) {
  return left * right;
}
/** @type {(value: number) => number} */
export function negate(value) {
  return -value;
}
/**
 * @param {Object} options
 * @param {string} options.name
 * @returns {string}
 */
export function greet({ name }) {
  return name;
}
/** @param {Object} options @returns {void} */ // expect: JS003
export function open(options) {}
/** @param {Function} run @returns {Promise<any>} */ // expect: JS003
export async function later(run) {}
/** @param {Object<string, "any" | "Function">} table @returns {void} */
export function look(table) {}

const limit = 3; // expect: JS003
/** @type {number} */
const width = 4;
const height = /** @type {number} */ (width);
const loaded = await import("./loaded.mjs");
const run = () => {}; // expect: JS003, JS012
/** @type {() => void} */
const stop = () => {};
/** @type {readonly number[]} */
const doubled = [1, 2].map((value) => value * 2);
/** @type {readonly number[]} */
const tripled = [1, 2].map((value) => { // expect: JS012
  return value * 3;
});
for (const value of doubled) {
  console.log(value);
}
for (let index = 0; index < 2; index += 1) {}

/** @type {string[]} */
const lines = []; // expect: JS005
lines.push("a");
/** @type {string[]} */
let rows = [];
rows.push("a");
/** @type {{ push: (path: string) => void }} */
const router = loaded.router;
router.push("/");

/** @param {Result} result @returns {string} */
export function label(result) {
  switch (result.kind) { // expect: JS007
    case "ok":
      return "fine";
  }
  return "";
}

/** @type {Options} */
const hoped = JSON.parse("{}"); // expect: JS010
/** @type {unknown} */
const raw = JSON.parse("{}");
/** @type {string} */
const cast = /** @type {Options} */ (JSON.parse("{}")).name; // expect: JS010

export class Formatter { // expect: JS013
  /** @param {number} value @returns {string} */
  format(value) {
    return String(value);
  }
}
export class Counter {
  count = 0; // expect: JS003
  /** @type {number} */
  step = 1;
  next() { // expect: JS002
    return this.count + this.step;
  }
}

void readFile("a"); // expect: JS016
void readFile("a").catch(console.error);

// @ts-ignore // expect: JS023
readFile();

execSync(`git show ${cast}`); // expect: JS025
execSync("git show " + cast); // expect: JS025
execSync("git status");
execSync("git " + "status");
execFile("git", ["show", cast]);
spawn("git", ["show", cast], { shell: true }); // expect: JS025
spawn("npm", ["run", "build"], { shell: true });
/(a)/.exec(`b${cast}`);

/** @type {string} */
const user_name = "Done 🎉"; // expect: JS026, JS029
export * from "./loaded.mjs"; // expect: JS026
export default add; // expect: JS026
export { height, hoped, limit, raw, rows, run, stop, tripled, user_name };
