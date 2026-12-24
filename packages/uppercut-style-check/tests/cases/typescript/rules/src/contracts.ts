import { z } from "zod";

type Score = { readonly points: number };
type Handler = (value: string) => void;
declare function read(name: string): string;
declare function legacy(): any;

const lives = 3; // expect: D001
const score: Score = { points: 1 };
const { points } = score; // expect: D001
const { points: total }: Score = score;
const routes = { home: "/" } as const satisfies Record<string, string>;
const sizes = [1, 2] as const;
const settings = { theme: "dark" };
type Settings = typeof settings;
const profile = z.object({ name: z.string() });
const loaded = await import("./loaded");

function area(width: number, height) { // expect: D001
  return width * height;
}
function sized(width: number, height: number): number {
  for (const side of [width, height]) {
    void side.toFixed().length;
  }
  try {
    return width * height;
  } catch (error) {
    return 0;
  }
}
for (let index = 0; index < 2; index += 1) {} // expect: D001

class Timer {
  private startedAt = 0; // expect: D001
  private endedAt: number;
  readonly mode = "slow" as const;
  readonly stop = (): void => {};
  constructor(endedAt: number) {
    this.endedAt = endedAt;
  }
  get length() { // expect: D001
    return this.endedAt - this.startedAt;
  }
  set length(value: number) {
    this.endedAt = value;
  }
  reset(): void {}
}

interface Clock {
  now(): number;
  wait(seconds): void; // expect: D001
}

const handler: Handler = (value) => read(value); // expect: D015
const names: readonly string[] = ["a"].map((name: string) => read(name)); // expect: D015
const typed: readonly string[] = ["a"].map((name: string): string => read(name));
const isText: readonly unknown[] = names.filter((name: unknown): name is string => typeof name === "string");
export type { Settings };
export { Timer, area, handler, isText, lives, loaded, names, points, profile, routes, sized, sizes, total, typed };
export type { Clock };
