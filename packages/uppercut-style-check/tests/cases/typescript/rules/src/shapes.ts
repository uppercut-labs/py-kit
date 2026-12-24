import type { Base } from "./base";

interface Point { // expect: D005
  x: number;
  y: number;
}
interface Named extends Base { // review: D005
  name: string;
}
interface Analyzer {
  analyze(text: string): string;
}
interface Hooks {
  label: string;
  onStart: () => void;
}
interface Capability {
  clock: Clock;
}
interface Sized {
  size: number;
}
class Box implements Sized {
  size: number;
  constructor(size: number) {
    this.size = size;
  }
}
interface Clock {
  now(): number;
}
declare global {
  interface Window {
    version: string;
  }
}

export type Result = { kind: "ok" } | { kind: "failed"; reason: string }; // expect: D006
export type ReadResult = Readonly<{ kind: "ok" }> | Readonly<{ kind: "failed" }>; // expect: D006
type Three = { kind: "a" } | { kind: "b" } | { kind: "c" }; // expect: D006
type Local = { ok: true } | { ok: false }; // review: D006
type Ok = { readonly kind: "ok" };
type Failed = { readonly kind: "failed" };
type Named2 = Ok | Failed | null;
type OneInline = Ok | { readonly kind: "late" };

enum Rarity { Common, Rare } // expect: D009
declare enum External { One }
type PlayerId = string; // expect: D010
type Mode = "slow" | "fast";
type ReplayId = `replay_${string}`;

declare function assertNever(value: never): never;

function label(result: Named2 & {}): string {
  switch (result.kind) { // expect: D007
    case "ok":
      return "fine";
    case "failed":
      return "failed";
  }
}
function complete(result: Ok | Failed): string {
  switch (result.kind) {
    case "ok":
      return "fine";
    case "failed":
      return "failed";
    default:
      return assertNever(result);
  }
}
function after(result: Ok | Failed): string {
  switch (result.kind) {
    case "ok":
      return "fine";
  }
  return assertNever(result);
}
function partial(result: Ok | Failed): string {
  switch (result.kind) {
    case "ok":
      return "fine";
    default: // review: D007
      return "other";
  }
}
function syntax(node: { readonly kind: number }): string {
  switch (node.kind) {
    case Rarity.Common:
      return "common";
  }
  return "";
}
export type { Analyzer, Capability, External, Hooks, Local, Mode, Named, OneInline, PlayerId, Point, ReplayId, Three };
export { Box, after, complete, label, partial, syntax };
