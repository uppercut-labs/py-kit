import { EventEmitter } from "node:events";

type Transform = (value: number) => number;

export const double = (value: number): number => value * 2; // expect: D014
export const triple: Transform = (value: number): number => value * 3;
export const half = function (value: number): number { // expect: D014
  return value / 2;
};
function outer(values: readonly number[]): readonly number[] {
  const local = (value: number): number => value + 1;
  const wordy: readonly number[] = values.map((value: number): number => { // expect: D014
    return local(value);
  });
  return wordy.map((value: number): number => {
    // Whole seconds, because the player shows no fractions.
    return Math.floor(value);
  });
}

function identity<T>(value: T): T {
  return value;
}
function count<T>(values: readonly T[]): number { // expect: D019
  return values.length;
}
async function decode<T>(text: string): Promise<T> { // expect: D019
  throw new Error(text);
}
function makeStore<T>(): Map<string, T> {
  return new Map<string, T>();
}
function subscribe<T>(listener: (payload: T) => void): void {
  void listener.length;
}
function pick<T, K extends keyof T>(value: T, key: K): T[K] {
  return value[key];
}

class Formatter { // expect: D020
  format(value: number): string {
    return value.toFixed(2);
  }
}
class Connection {
  #isOpen: boolean = false;
  open(): void {
    this.#isOpen = true;
    void this.connect();
    void this.wait(); // expect: D022
  }
  async connect(): Promise<void> {
    try {
      await work();
    } catch (error) {
      report(error);
    }
  }
  async wait(): Promise<void> {
    await work();
  }
}
class Bus extends EventEmitter {}
class TaskManager { // review: D020
  readonly tasks: readonly string[] = [];
}

declare function work(): Promise<void>;
declare function report(error: unknown): void;
async function guarded(): Promise<void> {
  try {
    await work();
  } catch (error) {
    report(error);
  }
}
async function partly(): Promise<void> {
  await work();
  try {
    await work();
  } catch (error) {
    report(error);
  }
}
function start(): void {
  void work(); // expect: D022
  void work().then((): void => report("done")); // expect: D022
  void work().catch(report);
  void work().catch(report).finally((): void => report("done"));
  void work().then((): void => report("done"), report);
  void guarded();
  void partly(); // review: D022
  const settled: Promise<void> = work().then((): void => {}, report);
  void settled.then((): void => report("done")); // review: D022
  const pending: Promise<void> = work().then((): void => {});
  void pending.then((): void => report("done")); // expect: D022
  void (async (): Promise<void> => {
    try {
      await work();
    } catch (error) {
      report(error);
    }
  })();
}
function saveNext(): void {
  const next: Promise<void> = previous.then(save);
  void next.finally(close); // expect: D022
}
function savePrevious(): void {
  const previous: Promise<void> = next.then(save);
  void previous.finally(close); // expect: D022
}
export { Bus, Connection, Formatter, TaskManager, count, decode, identity, makeStore, outer, pick, saveNext, savePrevious, start, subscribe };
